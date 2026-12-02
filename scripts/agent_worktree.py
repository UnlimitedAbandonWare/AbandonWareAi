"""Manage clean, owned role worktrees alongside the existing debug-isolation tools.

Usage: python -B scripts/agent_worktree.py new codex sol | list | remove codex sol
    | repair codex sol
JSON output; exit 0 success, 1 refused/failed operation, 2 argument error.
No snapshots, ports, commits, branch deletion, pruning or remote operations.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from owned_file_lock import OwnerLockBusy, owned_file_lock

DEFAULT_ROOT = Path(r"C:\AbandonWare\worktrees\agents")
GONGSA_ROOT = Path(r"D:\auto\공사\worktrees")
GONGSA_LANES_ROOT = Path(r"D:\auto\공사\lanes")
SCHEMA = "awx.agent-worktree.v1"
PATCH_SCHEMA = "awx.worktree-patch.v1"
AMBIENT_GIT_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)
INDEX_LOCK_TIMEOUT = 600.0
INDEX_LOCK_POLL = 30.0
_SECRET_PATH_RE = re.compile(
    r"(?i)(^|/)(\.env[^/]*|[^/]*secret[^/]*|[^/]*token[^/]*|auth\.json|"
    r"[^/]*credential[^/]*|[^/]*\.(pem|key|p12|pfx|jks|keystore)|\.git(?:/|$))"
)
_WINDOWS_BAD_PATH_CHARS = re.compile(r'[:<>"|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAME = re.compile(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)")


def resolve_root(root_arg: str | Path | None = None, pool: str | None = None) -> Path:
    """Resolve explicit worktree root, named pool (default|gongsa), or env override."""
    if root_arg:
        return Path(root_arg)
    selected = (pool or "").strip().lower()
    if selected == "gongsa":
        return GONGSA_ROOT
    if selected == "default":
        return DEFAULT_ROOT
    env_root = os.environ.get("AWX_WORKTREE_ROOT", "").strip()
    return Path(env_root) if env_root else DEFAULT_ROOT


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _file_state_matches(path: Path, expected_sha: str | None) -> bool:
    if _sha256_file(path) != expected_sha:
        return False
    return expected_sha is not None or not os.path.lexists(path)


def _canon_relpath(raw: str) -> str:
    original = str(raw or "")
    if not original or original != original.strip():
        raise WorktreeError("invalid-allowed-path")
    text = original.strip().strip("\"'").replace("\\", "/")
    if not text or os.path.isabs(text):
        raise WorktreeError("invalid-allowed-path")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise WorktreeError("invalid-allowed-path")
    if any(_WINDOWS_BAD_PATH_CHARS.search(part) or _WINDOWS_RESERVED_NAME.match(part)
           or part.endswith((" ", ".")) for part in parts):
        raise WorktreeError("invalid-allowed-path")
    rel = "/".join(parts)
    if _SECRET_PATH_RE.search(rel):
        raise WorktreeError("secret-or-git-path-rejected")
    return rel


def _within_allowed(rel_path: str, allowed: list[str]) -> bool:
    low = rel_path.casefold()
    return any(low == item.casefold() or low.startswith(item.casefold() + "/") for item in allowed)


class WorktreeError(RuntimeError):
    """Refuse an unsafe or incomplete operation with a credential-free reason."""


@contextmanager
def _canonical_source_lease(repo: Path, targets: list[dict], reserve_paths: list[str]):
    """Keep the existing Desktop source guard held across integration and rollback."""
    from agent_scope_lease import ScopeError, run_ps

    topic = f"gongsa-integrate-{uuid4().hex}"
    with tempfile.TemporaryDirectory(prefix="awx-gongsa-scope-") as directory:
        manifest = Path(directory) / "targets.json"
        manifest.write_text(json.dumps({"targets": targets, "reservePaths": reserve_paths}),
                            encoding="utf-8")
        options = {"topic": topic, "owner": topic}
        try:
            begin = run_ps(repo, "begin", **options, manifest=manifest, want_json=True,
                           owner_process_id=os.getpid())
        except (ScopeError, OSError) as exc:
            raise WorktreeError("canonical-source-lease-unavailable") from exc
        if begin.returncode != 0:
            raise WorktreeError("canonical-source-lease-blocked")
        fingerprint = None
        state = {"topic": topic, "released": False}
        completed = False
        try:
            try:
                receipt = json.loads(begin.stdout.splitlines()[-1])
                if not isinstance(receipt, dict):
                    raise ValueError("not a lease receipt")
                value = receipt.get("fingerprint")
                if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
                    fingerprint = value
                paths = {path.replace("\\", "/").casefold() for path in receipt.get("writePaths", [])}
                expected = {row["path"].casefold() for row in targets}
                if (receipt.get("schema") != "awx.source-edit-acquired.v1"
                        or receipt.get("acquired") is not True or receipt.get("topic") != topic
                        or Path(receipt["root"]).resolve() != repo or paths != expected
                        or fingerprint is None):
                    raise WorktreeError("canonical-source-lease-receipt-invalid")
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                raise WorktreeError("canonical-source-lease-receipt-invalid") from exc
            if run_ps(repo, "verify", **options, manifest=manifest,
                      fingerprint=fingerprint).returncode != 0:
                raise WorktreeError("canonical-source-lease-unverified")
            yield state
            completed = True
        except ScopeError as exc:
            raise WorktreeError("canonical-source-lease-unavailable") from exc
        finally:
            failure = sys.exc_info()[1]
            try:
                ended = run_ps(repo, "end", **options, fingerprint=fingerprint,
                               release_disposition="complete" if completed else "abort")
                state["released"] = ended.returncode == 0
            except (ScopeError, OSError):
                pass
            if not state["released"] and failure is not None:
                failure.add_note("canonical-source-lease-release-unconfirmed:" + topic)


def _is_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _check_path(path: Path) -> None:
    for part in (path, *path.parents):
        if os.path.lexists(part) and _is_reparse(part):
            raise WorktreeError("reparse-path")


def _name(value: str) -> str:
    value = value.lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) or len(value) > 64:
        raise WorktreeError("invalid-agent-or-role")
    return value


@dataclass
class Worktrees:
    """Bind operations to one repository and an explicit external worktree root."""

    repo: Path
    root: Path = DEFAULT_ROOT

    def __post_init__(self) -> None:
        self.repo = Path(self.repo).resolve(strict=True)
        self.root = Path(os.path.abspath(self.root))
        _check_path(self.root)
        self.common = Path(self._git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
        top = Path(self._git("rev-parse", "--show-toplevel").strip()).resolve()
        if top != self.repo or self.root == self.repo or self.root.is_relative_to(self.repo) or self.common.is_relative_to(self.root):
            raise WorktreeError("unsafe-root")
        self.registry = self.common / "awx-agent-worktrees"
        self.owner = getpass.getuser()

    def _git(self, *args: str, repo: Path | None = None) -> str:
        env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
        env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
        result = subprocess.run(["git", "-c", "core.quotepath=false", "--no-optional-locks", "-C", str(repo or self.repo), *args],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                                env=env)
        if result.returncode:
            # Git errors can quote hooks, config or paths; keep raw stderr private.
            raise WorktreeError(f"git-failed:{args[0]}:{result.returncode}")
        return result.stdout

    def _identity(self, agent: str, role: str) -> dict:
        agent, role = _name(agent), _name(role)
        slug = f"{agent}-{role}"
        path = self.root / slug
        _check_path(path)
        if path.parent != self.root:
            raise WorktreeError("unsafe-root")
        return {"schemaVersion": SCHEMA, "agent": agent, "role": role, "owner": self.owner,
                "path": str(path), "branch": f"codex/agent/{slug}", "commonDir": str(self.common)}

    def _record_path(self, identity: dict) -> Path:
        record = self.registry / f"{identity['agent']}-{identity['role']}.json"
        _check_path(record)
        return record

    def _read_record(self, identity: dict) -> dict:
        record = self._record_path(identity)
        if not record.is_file():
            raise WorktreeError("ownership-record-missing")
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise WorktreeError("ownership-record-invalid") from exc
        if not isinstance(data, dict) or any(data.get(key) != value for key, value in identity.items()):
            raise WorktreeError("ownership-mismatch")
        return data

    def _save(self, identity: dict, record: dict) -> None:
        path = self._record_path(identity)
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        _check_path(temp)
        created = False
        try:
            with temp.open("x", encoding="utf-8") as stream:
                created = True
                json.dump(record, stream, indent=2)
                stream.write("\n")
            os.replace(temp, path)
        finally:
            if created and temp.exists():
                temp.unlink()

    @contextmanager
    def _lock(self):
        _check_path(self.registry)
        self.registry.mkdir(exist_ok=True)
        lock = self.registry / "manager.lock"
        try:
            with owned_file_lock(lock):
                yield
        except OwnerLockBusy as exc:
            raise WorktreeError("manager-busy") from exc

    def _wait_locks(self, locks: set[Path]) -> None:
        start = time.monotonic()
        while any(os.path.lexists(lock) for lock in locks):
            if time.monotonic() - start >= INDEX_LOCK_TIMEOUT:
                raise WorktreeError("index-lock-timeout")
            time.sleep(INDEX_LOCK_POLL)

    def _wait_for_index(self, repo: Path) -> None:
        """Wait only on the index of the given worktree/repo, never the main
        checkout's index: worktree add/remove do not take the main index.lock."""
        index = Path(self._git("rev-parse", "--path-format=absolute", "--git-path", "index", repo=repo).strip())
        self._wait_locks({Path(str(index) + ".lock")})

    def _wait_for_worktree_index(self, path: Path) -> None:
        """For `worktree add`: wait only on index locks inside admin dirs that
        match this worktree's basename (incl. stale <name>N leftovers)."""
        admin = self.common / "worktrees"
        locks = {entry / "index.lock" for entry in admin.glob(f"{path.name}*")} if admin.is_dir() else set()
        self._wait_locks(locks)

    def _registered(self) -> dict:
        records = {}
        for block in self._git("worktree", "list", "--porcelain", "-z").split("\0\0"):
            fields = block.strip("\0").split("\0")
            values = dict(field.partition(" ")[::2] for field in fields if field)
            if "worktree" in values:
                records[os.path.normcase(os.path.abspath(values["worktree"]))] = values
        return records

    def _validate_live(self, identity: dict) -> dict:
        path = Path(identity["path"])
        _check_path(path)
        row = self._registered().get(os.path.normcase(str(path)))
        if row is None or not path.is_dir():
            raise WorktreeError("worktree-not-registered")
        if row.get("branch") != "refs/heads/" + identity["branch"]:
            raise WorktreeError("branch-mismatch")
        if "locked" in row:
            raise WorktreeError("locked-worktree")
        common = Path(self._git("rev-parse", "--path-format=absolute", "--git-common-dir", repo=path).strip()).resolve()
        top = Path(self._git("rev-parse", "--show-toplevel", repo=path).strip()).resolve()
        if common != self.common or top != path:
            raise WorktreeError("repository-mismatch")
        return row

    def new(self, agent: str, role: str) -> dict:
        """Create at HEAD or reuse a verified owned tree without changing its files."""
        identity = self._identity(agent, role)
        with self._lock():
            return self._new_locked(identity)

    def _repair(self, identity: dict, record: dict) -> dict:
        """Resolve a FAILED record: adopt a live registered tree as ACTIVE, or
        prune it back to REMOVED (branch retained) so `new` can retry."""
        path = Path(identity["path"])
        key = os.path.normcase(str(path))
        if key in self._registered():
            try:
                self._validate_live(identity)
            except WorktreeError as exc:
                raise WorktreeError(f"failed-leftover-path:{exc}") from exc
            record["base"] = self._git("rev-parse", "HEAD", repo=path).strip()
            record["state"] = "ACTIVE"
            record["repairedAt"] = datetime.now(timezone.utc).isoformat()
            self._save(identity, record)
            return record
        if path.exists():
            # Unregistered leftover from a failed add: reclaim only a provably
            # empty directory; anything with content needs a human, never us.
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
            else:
                raise WorktreeError("failed-leftover-path:unregistered-leftover")
        branch_ref = "refs/heads/" + identity["branch"]
        branch_exists = branch_ref in self._git("for-each-ref", "--format=%(refname)", branch_ref).splitlines()
        record["state"] = "REMOVED"
        record["repairPruned"] = True
        record["branchRetained"] = branch_exists
        record["repairedAt"] = datetime.now(timezone.utc).isoformat()
        self._save(identity, record)
        return record

    def _drift(self, record: dict) -> dict:
        """base-vs-HEAD drift signal so pinned-behind trees stop being silent."""
        base = record.get("base")
        if not base:
            return {}
        head = self._git("rev-parse", "HEAD").strip()
        try:
            behind = int(self._git("rev-list", "--count", f"{base}..HEAD").strip())
        except (WorktreeError, ValueError):
            return {"head": head, "baseVsHead": "unresolved"}
        return {"head": head, "baseBehindHead": behind,
                "baseVsHead": "current" if behind == 0 else "behind"}

    def _new_locked(self, identity: dict) -> dict:
        path = Path(identity["path"])
        record_path = self._record_path(identity)
        registered = self._registered()
        key = os.path.normcase(str(path))
        record = self._read_record(identity) if record_path.exists() else None
        if record is not None and record.get("state") == "FAILED":
            record = self._repair(identity, record)
        if path.exists() or key in registered:
            if record is None:
                raise WorktreeError("unowned-path")
            if record.get("state") != "ACTIVE":
                raise WorktreeError("incomplete-creation")
            self._validate_live(identity)
            return {**record, "status": "REUSED", **self._drift(record)}
        refs = self._git("for-each-ref", "--format=%(refname)", "refs/heads/" + identity["branch"]).splitlines()
        branch_exists = "refs/heads/" + identity["branch"] in refs
        if branch_exists and record is None:
            raise WorktreeError("unowned-branch")
        if record is not None and record.get("state") != "REMOVED":
            raise WorktreeError("incomplete-creation")
        if record is not None and not branch_exists and not record.get("repairPruned"):
            raise WorktreeError("owned-branch-missing")
        self._wait_for_worktree_index(path)
        _check_path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        record = {**identity, "base": self._git("rev-parse", "HEAD").strip(), "state": "CREATING",
                  "createdAt": datetime.now(timezone.utc).isoformat()}
        self._save(identity, record)
        try:
            if branch_exists:
                self._git("worktree", "add", "--", str(path), identity["branch"])
            else:
                self._git("worktree", "add", "-b", identity["branch"], "--", str(path), record["base"])
            self._validate_live(identity)
            record["base"] = self._git("rev-parse", "HEAD", repo=path).strip()
            record["state"] = "ACTIVE"
            self._save(identity, record)
        except (WorktreeError, OSError, subprocess.SubprocessError):
            record["state"] = "FAILED"
            self._save(identity, record)
            raise
        return {**record, "status": "CREATED"}

    def list(self) -> dict:
        """List owned records and their current registration without writing state."""
        _check_path(self.registry)
        registered = self._registered()
        rows = []
        if self.registry.is_dir():
            for file in sorted(self.registry.glob("*.json")):
                _check_path(file)
                try:
                    record = json.loads(file.read_text(encoding="utf-8"))
                    rec_path = str(record.get("path") or "").strip()
                    if rec_path and os.path.normcase(os.path.abspath(str(Path(rec_path).parent))) != os.path.normcase(str(self.root)):
                        continue
                    identity = self._identity(record["agent"], record["role"])
                    record = self._read_record(identity)
                except (KeyError, ValueError, WorktreeError) as exc:
                    raise WorktreeError("invalid-registry-record") from exc
                record["registered"] = os.path.normcase(record["path"]) in registered
                if record.get("state") in ("ACTIVE", "FAILED"):
                    record.update(self._drift(record))
                rows.append(record)
        return {"schemaVersion": SCHEMA, "root": str(self.root), "worktrees": rows}

    def repair(self, agent: str, role: str) -> dict:
        """Resolve a FAILED record: adopt a live tree or prune to REMOVED."""
        identity = self._identity(agent, role)
        with self._lock():
            record = self._read_record(identity)
            if record.get("state") != "FAILED":
                raise WorktreeError("nothing-to-repair")
            record = self._repair(identity, record)
            return {**record, "status": "REPAIRED-" + record["state"]}

    def remove(self, agent: str, role: str) -> dict:
        """Remove only this owner's clean registered tree, preserving its branch."""
        identity = self._identity(agent, role)
        with self._lock():
            record = self._read_record(identity)
            if record.get("state") != "ACTIVE":
                raise WorktreeError("worktree-not-active")
            path = Path(identity["path"])
            if self.repo.is_relative_to(path) or Path.cwd().resolve().is_relative_to(path):
                raise WorktreeError("executing-worktree")
            self._validate_live(identity)
            self._wait_for_index(path)
            if self._git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching", repo=path):
                raise WorktreeError("dirty-worktree")
            # Git provides a final dirty/locked check. Never force or manually delete.
            self._validate_live(identity)
            self._git("worktree", "remove", "--", str(path))
            record["state"] = "REMOVED"
            self._save(identity, record)
            return {**record, "status": "REMOVED", "branchRetained": True}

    def pool_status(self) -> dict:
        """Summarize active/removed/failed worktrees and reuse eligibility for this root."""
        listing = self.list()
        rows = listing.get("worktrees") or []
        by_state: dict[str, int] = {}
        reusable: list[str] = []
        behind_count = 0
        for row in rows:
            st = str(row.get("state") or "UNKNOWN")
            by_state[st] = by_state.get(st, 0) + 1
            if int(row.get("baseBehindHead") or 0) > 0:
                behind_count += 1
            if st == "ACTIVE" and row.get("registered"):
                wt_path = Path(row["path"])
                if wt_path.is_dir() and not self._git(
                    "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching", repo=wt_path
                ):
                    reusable.append(f"{row['agent']}-{row['role']}")
        return {
            "schemaVersion": SCHEMA,
            "root": str(self.root),
            "total": len(rows),
            "byState": by_state,
            "behindHeadCount": behind_count,
            "reusableClean": reusable,
            "worktrees": rows,
        }

    def _canonical_diff_clean(self, commit: str, rel: str, *, cached: bool = False) -> bool:
        env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
        env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
        command = ["git", "-c", "core.quotepath=false", "--no-optional-locks", "-C", str(self.repo), "diff"]
        if cached:
            command.append("--cached")
        command.extend(["--quiet", commit, "--", rel])
        result = subprocess.run(command, capture_output=True, timeout=60, env=env)
        return result.returncode == 0

    def _canonical_matches_base(self, commit: str, rel: str, base_present: bool) -> bool:
        canon_file = self.repo / rel
        if os.path.lexists(canon_file) != base_present:
            return False
        return (self._canonical_diff_clean(commit, rel)
                and self._canonical_diff_clean(commit, rel, cached=True))

    def sync(self, agent: str, role: str) -> dict:
        """Sync a provably clean ACTIVE worktree to canonical HEAD without discarding ahead commits."""
        identity = self._identity(agent, role)
        with self._lock():
            record = self._read_record(identity)
            if record.get("state") != "ACTIVE":
                raise WorktreeError("worktree-not-active")
            path = Path(identity["path"])
            self._validate_live(identity)
            self._wait_for_index(path)
            if self._git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching", repo=path):
                raise WorktreeError("dirty-worktree")
            head = self._git("rev-parse", "HEAD").strip()
            current = self._git("rev-parse", "HEAD", repo=path).strip()
            if current != head:
                env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
                env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
                anc = subprocess.run(
                    ["git", "--no-optional-locks", "-C", str(self.repo), "merge-base", "--is-ancestor", current, head],
                    capture_output=True, timeout=60, env=env,
                )
                if anc.returncode != 0:
                    raise WorktreeError("worktree-branch-ahead")
                self._git("reset", "--hard", head, repo=path)
            record["base"] = self._git("rev-parse", "HEAD", repo=path).strip()
            record["syncedAt"] = datetime.now(timezone.utc).isoformat()
            self._save(identity, record)
            return {**record, "status": "SYNCED" if current != head else "ALREADY_CURRENT", "head": head}

    def export_patch(self, agent: str, role: str, allowed_paths: list[str], out_dir: str | Path) -> dict:
        """Export scoped changes + canonical preimage SHA-256 manifest for selective integration."""
        if not allowed_paths:
            raise WorktreeError("allowed-paths-required")
        allowed = sorted({_canon_relpath(p) for p in allowed_paths})
        identity = self._identity(agent, role)
        record = self._read_record(identity)
        if record.get("state") != "ACTIVE":
            raise WorktreeError("worktree-not-active")
        wt_path = Path(identity["path"])
        self._validate_live(identity)

        raw_status = self._git("status", "--porcelain=v1", "-z", "--untracked-files=all", repo=wt_path)
        changed_rel: list[str] = []
        tokens = [t for t in raw_status.split("\0") if t]
        idx = 0
        while idx < len(tokens):
            entry = tokens[idx]
            code = entry[:2]
            rel = entry[3:].replace("\\", "/")
            if "R" in code or "C" in code:
                idx += 1
                if idx < len(tokens):
                    changed_rel.append(tokens[idx].replace("\\", "/"))
            changed_rel.append(rel)
            idx += 1
        changed_rel = sorted(set(changed_rel))

        drift = [p for p in changed_rel if not _within_allowed(p, allowed)]
        if drift:
            raise WorktreeError("scope-drift:" + ",".join(drift[:5]))

        out_path = Path(out_dir).resolve()
        _check_path(out_path)
        out_path.mkdir(parents=True, exist_ok=True)
        base_commit = self._git("rev-parse", "HEAD", repo=wt_path).strip()
        files_meta = []
        payload_dir = out_path / "files"
        for rel in changed_rel:
            canon_raw = self.repo / rel
            wt_raw = wt_path / rel
            _check_path(canon_raw)
            _check_path(wt_raw)
            canon_file = canon_raw.resolve()
            wt_file = wt_raw.resolve()
            if not canon_file.is_relative_to(self.repo) or not wt_file.is_relative_to(wt_path):
                raise WorktreeError("path-escape-rejected")
            env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
            env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
            in_base = subprocess.run(
                ["git", "--no-optional-locks", "-C", str(self.repo), "cat-file", "-e", f"{base_commit}:{rel}"],
                capture_output=True, timeout=60, env=env,
            ).returncode == 0
            diverged = not self._canonical_matches_base(base_commit, rel, in_base)
            pre_sha = _sha256_file(canon_file)
            post_sha = _sha256_file(wt_file)
            action = "delete" if post_sha is None else ("create" if not in_base and not os.path.lexists(canon_file) else "modify")
            if post_sha is not None:
                dst = payload_dir / rel
                _check_path(dst)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wt_file, dst)
                if _sha256_file(dst) != post_sha:
                    raise WorktreeError(f"payload-copy-mismatch:{rel}")
            files_meta.append({
                "path": rel,
                "action": action,
                "canonicalDivergedAtExport": diverged,
                "canonicalPreimageSha256": pre_sha,
                "worktreePostimageSha256": post_sha,
            })

        diff_text = self._git("diff", "--no-ext-diff", "HEAD", "--", *allowed, repo=wt_path)
        patch_file = out_path / "changes.patch"
        patch_file.write_text(diff_text, encoding="utf-8")
        manifest = {
            "schemaVersion": PATCH_SCHEMA,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "agent": identity["agent"],
            "role": identity["role"],
            "branch": identity["branch"],
            "worktreePath": str(wt_path),
            "canonicalRoot": str(self.repo),
            "baseCommit": base_commit,
            "allowedPaths": allowed,
            "patchFile": str(patch_file),
            "files": files_meta,
        }
        manifest_file = out_path / "manifest.json"
        manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"schemaVersion": PATCH_SCHEMA, "status": "EXPORTED", "manifest": str(manifest_file),
                "patchFile": str(patch_file), "changedCount": len(files_meta), "files": files_meta}

    def apply_patch(self, manifest_path: str | Path, backup_dir: str | Path, *,
                    dry_run: bool = False, reserve_paths: list[str] | None = None) -> dict:
        """Selectively integrate an exported patch after preimage SHA-256 verification and backup."""
        m_file = Path(manifest_path).resolve(strict=True)
        _check_path(m_file)
        manifest = json.loads(m_file.read_text(encoding="utf-8-sig"))
        if manifest.get("schemaVersion") != PATCH_SCHEMA:
            raise WorktreeError("invalid-patch-manifest")
        origin = manifest.get("canonicalRoot")
        if not isinstance(origin, str) or Path(origin).resolve() != self.repo:
            raise WorktreeError("canonical-root-mismatch")
        reservations = sorted({_canon_relpath(path) for path in reserve_paths or []})
        raw_allowed = manifest.get("allowedPaths")
        if (not isinstance(raw_allowed, list) or not raw_allowed
                or any(not isinstance(path, str) for path in raw_allowed)):
            raise WorktreeError("invalid-patch-manifest")
        allowed = sorted({_canon_relpath(path) for path in raw_allowed})
        files = manifest.get("files")
        if not isinstance(files, list):
            raise WorktreeError("invalid-patch-manifest")
        payload_dir = m_file.parent / "files"
        payload_root = payload_dir.resolve()
        b_dir = Path(backup_dir).resolve()
        _check_path(b_dir)

        def _collect_verified() -> list[tuple[str, Path, Path, str | None, str | None]]:
            base_commit = manifest.get("baseCommit")
            if self._git("rev-parse", "HEAD").strip() != base_commit:
                raise WorktreeError("canonical-base-changed")
            rows = []
            for entry in files:
                if not isinstance(entry, dict):
                    raise WorktreeError("invalid-patch-manifest")
                rel = _canon_relpath(entry.get("path"))
                if not _within_allowed(rel, allowed):
                    raise WorktreeError("patch-path-out-of-scope:" + rel)
                canon_raw = self.repo / rel
                _check_path(canon_raw)
                canon_file = canon_raw.resolve()
                if not canon_file.is_relative_to(self.repo):
                    raise WorktreeError("path-escape-rejected")
                if entry.get("canonicalDivergedAtExport"):
                    raise WorktreeError(f"canonical-preimage-changed:{rel}")
                if not self._canonical_diff_clean(base_commit, rel, cached=True):
                    raise WorktreeError(f"canonical-index-changed:{rel}")
                if not self._canonical_diff_clean(base_commit, rel):
                    raise WorktreeError(f"canonical-preimage-changed:{rel}")
                exp_pre = entry.get("canonicalPreimageSha256")
                if not _file_state_matches(canon_file, exp_pre):
                    raise WorktreeError(f"canonical-preimage-changed:{rel}")
                exp_post = entry.get("worktreePostimageSha256")
                src_raw = payload_dir / rel
                _check_path(src_raw)
                src_payload = src_raw.resolve()
                if not src_payload.is_relative_to(payload_root):
                    raise WorktreeError("path-escape-rejected")
                if exp_post is not None:
                    if not src_payload.is_file() or _sha256_file(src_payload) != exp_post:
                        raise WorktreeError(f"payload-hash-mismatch:{rel}")
                rows.append((rel, canon_file, src_payload, exp_pre, exp_post))
            return rows

        if dry_run:
            verified = _collect_verified()
            return {"schemaVersion": PATCH_SCHEMA, "status": "DRY_RUN_OK", "manifest": str(m_file),
                    "appliedCount": len(verified), "files": [v[0] for v in verified]}

        source_lease = None
        with self._lock(), ExitStack() as leases:
            self._wait_for_index(self.repo)
            verified = _collect_verified()
            if verified:
                targets = [{"path": row[0], "sha256": row[3]} for row in verified]
                source_lease = leases.enter_context(_canonical_source_lease(self.repo, targets, reservations))
                if self._git("rev-parse", "HEAD").strip() != manifest.get("baseCommit"):
                    raise WorktreeError("canonical-base-changed")
            b_dir.mkdir(parents=True, exist_ok=True)
            undo_log: list[tuple[str, Path, Path | None, str | None]] = []
            applied: list[dict] = []
            try:
                for rel, canon_file, src_payload, exp_pre, exp_post in verified:
                    if not _file_state_matches(canon_file, exp_pre):
                        raise WorktreeError(f"canonical-preimage-changed:{rel}")
                    bak_path = None
                    if canon_file.exists():
                        bak_path = b_dir / rel
                        _check_path(bak_path)
                        bak_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(canon_file, bak_path)
                        if _sha256_file(bak_path) != exp_pre:
                            raise WorktreeError(f"backup-preimage-mismatch:{rel}")
                    if not _file_state_matches(canon_file, exp_pre):
                        raise WorktreeError(f"canonical-preimage-changed:{rel}")
                    if exp_post is None:
                        if canon_file.exists():
                            canon_file.unlink()
                    else:
                        canon_file.parent.mkdir(parents=True, exist_ok=True)
                        with tempfile.NamedTemporaryFile(dir=canon_file.parent, delete=False) as handle:
                            tmp = Path(handle.name)
                        try:
                            shutil.copy2(src_payload, tmp)
                            if _sha256_file(tmp) != exp_post:
                                raise WorktreeError(f"payload-hash-mismatch:{rel}")
                            if not _file_state_matches(canon_file, exp_pre):
                                raise WorktreeError(f"canonical-preimage-changed:{rel}")
                            os.replace(tmp, canon_file)
                        finally:
                            tmp.unlink(missing_ok=True)
                    undo_log.append((rel, canon_file, bak_path, exp_post))
                    if not _file_state_matches(canon_file, exp_post):
                        raise WorktreeError(f"postimage-verify-failed:{rel}")
                    applied.append({"path": rel, "canonicalPreimageSha256": exp_pre,
                                    "canonicalPostimageSha256": exp_post})
            except Exception as exc:
                rollback_conflicts = []
                for rel, canon_file, bak_path, written_sha in reversed(undo_log):
                    try:
                        if not _file_state_matches(canon_file, written_sha):
                            rollback_conflicts.append(rel)
                        elif bak_path is not None:
                            shutil.copy2(bak_path, canon_file)
                        elif bak_path is None and os.path.lexists(canon_file):
                            canon_file.unlink()
                    except OSError:
                        rollback_conflicts.append(rel)
                if rollback_conflicts:
                    raise WorktreeError("canonical-rollback-incomplete:" + ",".join(rollback_conflicts)) from exc
                raise
        result = {"schemaVersion": PATCH_SCHEMA, "status": "APPLIED", "manifest": str(m_file),
                  "backupDir": str(b_dir), "appliedCount": len(applied), "files": applied}
        if source_lease is not None:
            result["sourceLease"] = source_lease
            if not source_lease["released"]:
                result["status"] = "APPLIED_LEASE_RELEASE_UNCONFIRMED"
        return result


def lane_init(agent: str, role: str, *, lanes_root: str | Path | None = None) -> dict:
    """Provision an isolated temp/build/pycache/logs lane directory under D:\\auto\\공사\\lanes."""
    safe_agent = _name(str(agent or "").replace("_", "-"))
    safe_role = _name(str(role or "").replace("_", "-"))
    base = Path(lanes_root).resolve() if lanes_root else GONGSA_LANES_ROOT.resolve()
    _check_path(base)
    lane_dir = Path(os.path.abspath(base / safe_agent / safe_role))
    _check_path(lane_dir)
    if not lane_dir.is_relative_to(base):
        raise WorktreeError("path-escape-rejected")
    lane_dir.mkdir(parents=True, exist_ok=True)
    _check_path(lane_dir)
    lane_resolved = lane_dir.resolve()
    dirs = {}
    for sub_name in ("tmp", "build", "pycache", "logs"):
        sub_path = lane_resolved / sub_name
        _check_path(sub_path)
        if os.path.lexists(sub_path) and not sub_path.is_dir():
            raise WorktreeError("lane-child-not-directory")
        sub_path.mkdir(parents=True, exist_ok=True)
        _check_path(sub_path)
        sub_resolved = sub_path.resolve()
        if not sub_resolved.is_relative_to(lane_resolved):
            raise WorktreeError("path-escape-rejected")
        dirs[f"{sub_name}Dir"] = str(sub_resolved)
    meta = {
        "schemaVersion": SCHEMA,
        "status": "READY",
        "agent": safe_agent,
        "role": safe_role,
        "laneDir": str(lane_resolved),
        **dirs,
        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
    }
    meta_file = lane_resolved / "lane.json"
    _check_path(meta_file)
    if os.path.lexists(meta_file) and meta_file.is_dir():
        raise WorktreeError("lane-meta-not-file")
    tmp_meta = lane_resolved / f"lane.{os.getpid()}.tmp"
    _check_path(tmp_meta)
    tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_meta, meta_file)
    return meta


def main(argv: list[str] | None = None) -> int:
    """Run one bounded local operation and emit a structured, redacted result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", help="explicit worktree root directory")
    parser.add_argument("--pool", choices=("default", "gongsa"), help="named worktree pool")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    sub.add_parser("pool-status")
    for action in ("new", "remove", "repair", "sync"):
        command = sub.add_parser(action)
        command.add_argument("agent")
        command.add_argument("role")
    li = sub.add_parser("lane-init")
    li.add_argument("agent")
    li.add_argument("role")
    li.add_argument("--lanes-root", default=None)
    exp = sub.add_parser("export-patch")
    exp.add_argument("agent")
    exp.add_argument("role")
    exp.add_argument("--out", required=True)
    exp.add_argument("--allow", action="append", required=True)
    app = sub.add_parser("apply-patch")
    app.add_argument("--manifest", required=True)
    app.add_argument("--backup-dir", required=True)
    app.add_argument("--reserve-path", action="append", help="related interface path to reserve without editing")
    app.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "lane-init":
            result = lane_init(args.agent, args.role, lanes_root=args.lanes_root)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        root = resolve_root(args.root, args.pool)
        manager = Worktrees(Path(__file__).resolve().parents[1], root=root)
        if args.action == "list":
            result = manager.list()
        elif args.action == "pool-status":
            result = manager.pool_status()
        elif args.action == "export-patch":
            result = manager.export_patch(args.agent, args.role, args.allow, args.out)
        elif args.action == "apply-patch":
            result = manager.apply_patch(args.manifest, args.backup_dir, dry_run=args.dry_run,
                                         reserve_paths=args.reserve_path)
        else:
            result = getattr(manager, args.action)(args.agent, args.role)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result.get("status") == "APPLIED_LEASE_RELEASE_UNCONFIRMED" else 0
    except (WorktreeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, WorktreeError) else type(exc).__name__
        result = {"schemaVersion": SCHEMA, "status": "REFUSED", "reason": reason}
        if getattr(exc, "__notes__", None):
            result["warnings"] = exc.__notes__
        print(json.dumps(result))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
