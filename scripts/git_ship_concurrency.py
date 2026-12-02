#!/usr/bin/env python3
"""Concurrency helpers for selected-path git-ship commits.

The module keeps scanning in a temporary GIT_INDEX_FILE, serializes ship and
daily autocommit lanes, joins source-lease and central-claim ownership data,
and publishes selected index entries without disturbing foreign staging.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

SCHEMA = "awx.git-ship-concurrency.v1"
SHIP_LOCK_REL = "var/codex-assist-git-ship/ship.lock"
DAILY_LOCK_REL = "var/git-autocommit/daily.lock"
LOCK_PATHS = (SHIP_LOCK_REL, DAILY_LOCK_REL)
LOCK_PREFIX = b"awx-ship-concurrency-lock-v1:"
SAFE_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}
HEX64 = re.compile(r"^[0-9a-fA-F]{64}\Z")
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


class ShipLockTimeout(TimeoutError):
    """ship.lock/daily.lock could not be acquired inside the timeout."""


class GitConcurrencyError(Exception):
    """Bounded concurrency-helper failure with a public reason code."""

    def __init__(self, reason: str, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def _open_lock_file(path: Path):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE)
        create_file.restype = wintypes.HANDLE
        handle = create_file(str(path), 0x80000000 | 0x40000000, 0, None, 4, 0x80, None)
        invalid = ctypes.c_void_p(-1).value
        if handle in (None, 0, invalid):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDWR)
        except OSError:
            kernel32.CloseHandle(handle)
            raise
        try:
            return os.fdopen(fd, "r+b")
        except OSError:
            os.close(fd)
            raise
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    return os.fdopen(fd, "r+b")


def _lock_one_byte(handle) -> None:
    handle.seek(0, os.SEEK_END)
    if handle.tell() < 1:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_one_byte(handle) -> None:
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class ShipLock:
    """Cross-process mutex covering both the interactive ship lane and daily lane."""

    def __init__(self, root, timeout_s: float = 30.0):
        self.root = Path(root).resolve()
        self.timeout_s = max(0.0, float(timeout_s))
        self.paths = tuple(self.root / rel for rel in LOCK_PATHS)
        self.handles = []
        self.acquired = False

    def _write_owner_metadata(self, handle, rel: str) -> None:
        payload = json.dumps({
            "schemaVersion": SCHEMA,
            "pid": os.getpid(),
            "path": rel,
            "acquiredAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }, separators=(",", ":")).encode("utf-8")
        handle.seek(0)
        handle.write(payload)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())

    def acquire(self):
        if self.acquired:
            return self
        deadline = time.monotonic() + self.timeout_s
        acquired = []
        try:
            for rel, path in zip(LOCK_PATHS, self.paths):
                path.parent.mkdir(parents=True, exist_ok=True)
                while True:
                    try:
                        handle = _open_lock_file(path)
                        break
                    except OSError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ShipLockTimeout(f"ship-lock-timeout:{rel}")
                        time.sleep(min(0.05, remaining))
                while True:
                    try:
                        _lock_one_byte(handle)
                        break
                    except OSError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            handle.close()
                            raise ShipLockTimeout(f"ship-lock-timeout:{rel}")
                        time.sleep(min(0.05, remaining))
                try:
                    self._write_owner_metadata(handle, rel)
                except OSError:
                    _unlock_one_byte(handle)
                    handle.close()
                    raise
                acquired.append(handle)
            self.handles = acquired
            self.acquired = True
            return self
        except Exception:
            for handle in reversed(acquired):
                _unlock_one_byte(handle)
                handle.close()
            self.handles = []
            self.acquired = False
            raise

    def release(self) -> None:
        for handle in reversed(self.handles):
            _unlock_one_byte(handle)
            try:
                handle.close()
            except OSError:
                pass
        self.handles = []
        self.acquired = False

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def _valid_repo_path(path: str) -> bool:
    return (isinstance(path, str) and bool(path)
            and not any(ch in path for ch in "\\:*?\"<>|")
            and not any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in path)
            and all(part not in ("", ".", "..") and not part.endswith((".", " "))
                    and not PureWindowsPath(part).is_reserved() for part in path.split("/")))


def normalize_repo_path(path) -> str:
    text = str(path or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    lowered = text.lower()
    if (not _valid_repo_path(text) or Path(text).is_absolute()
            or lowered.startswith(".git/") or lowered == ".git" or "/.git/" in f"/{lowered}"):
        raise ValueError("invalid-repo-path")
    return text


def normalize_repo_paths(paths) -> list[str]:
    out = []
    seen = set()
    for raw in paths or []:
        path = normalize_repo_path(raw)
        key = path.casefold()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return sorted(out, key=str.casefold)


def _path_bytes(path: str) -> bytes:
    return path.encode("utf-8", "surrogateescape")


def _paths_from_nul(data: bytes) -> list[bytes]:
    return [item for item in data.split(b"\0") if item]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _has_reparse_bit(path: Path) -> bool:
    import stat
    info = os.lstat(path)
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & 0x400))


def hash_worktree_files(root, paths) -> dict[str, str | None]:
    """SHA-256 each selected regular worktree file; missing files are None."""
    root = Path(root).resolve()
    result = {}
    for raw in paths or []:
        path = normalize_repo_path(raw)
        target = root / path
        try:
            if not os.path.lexists(target):
                result[path] = None
                continue
            if _has_reparse_bit(target) or not target.is_file():
                raise ValueError("unsafe-path")
            result[path] = _sha256_file(target)
        except PermissionError as exc:
            raise ValueError("unreadable-path") from exc
    return result


def _normalize_hashes(pre_hashes) -> dict[str, str | None]:
    if not isinstance(pre_hashes, dict):
        raise ValueError("invalid-prehashes")
    out = {}
    for raw, value in pre_hashes.items():
        path = normalize_repo_path(raw)
        if value is not None and not HEX64.fullmatch(str(value)):
            raise ValueError("invalid-prehashes")
        out[path] = None if value is None else str(value).lower()
    return out


def _machine_host_hash() -> str:
    import platform
    name = os.environ.get("COMPUTERNAME") or platform.node() or ""
    return hashlib.sha256(name.lower().encode("utf-8")).hexdigest()


def _pid_state(pid: int):
    try:
        import central_exec_coordinator as coord
        return coord.pid_state(pid)
    except Exception:
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return "exited", None
        except PermissionError:
            return "alive", None
        except OSError:
            return "unknown", None
        return "alive", None


def _owned_live_topics(root: Path, leases: list[dict], claims: list[dict], task_id, agent) -> set[str]:
    if not task_id or not agent:
        return set()
    topics = {row["topic"] for row in claims
              if row.get("taskId") == task_id and row.get("agent") == agent
              and not row.get("released") and row.get("leaseLifecycle") == "live"
              and row.get("topic")}
    if not _valid_repo_path(str(task_id)) or "/" in str(task_id):
        return topics
    try:
        import agent_scope_lease as scope
    except Exception:
        return topics
    task_hash = hashlib.sha256(str(task_id).encode("utf-8")).hexdigest()
    for row in leases:
        topic = row.get("topic")
        if (not topic or topic in topics or row.get("lifecycle") != "live"
                or row.get("taskIdHash") != task_hash):
            continue
        try:
            claim_path = root / scope.claim_ref(str(task_id), str(topic))
            if _has_reparse_bit(claim_path) or not claim_path.is_file():
                continue
            claim = scope.load_claim(root, str(task_id), str(topic))
        except Exception:
            continue
        owner = claim.get("ownerId")
        if (isinstance(owner, str) and claim.get("agent") == agent and not claim.get("released")
                and claim.get("topic") == topic and claim.get("leaseId") == row.get("leaseId")
                and row.get("ownerHash") == hashlib.sha256(owner.encode("utf-8")).hexdigest()):
            topics.add(topic)
    return topics


def _scope_claim_rows(leases: list[dict], claim_docs: list[dict]) -> list[dict]:
    import agent_scope_lease as scope
    rows = []
    for claim in claim_docs:
        row = next((lease for lease in leases if lease.get("topic") == claim.get("topic")), None)
        rows.append({
            "taskId": claim.get("taskId"), "agent": claim.get("agent"),
            "ownerId": claim.get("ownerId"), "topic": claim.get("topic"),
            "targets": [target.get("path") for target in claim.get("targets", [])],
            "reservePaths": claim.get("reservePaths") or [],
            "features": claim.get("features") or [],
            "regions": claim.get("regions") or [],
            "released": bool(claim.get("released")),
            "leaseStatus": (row or {}).get("status") or "absent",
            "leaseLifecycle": scope.lease_lifecycle(row) if row else "absent",
        })
    return rows


def _load_scope_view(root: Path):
    import agent_scope_lease as scope
    summary = scope.lease_summary(root, use_cache=False)
    leases = []
    for item in summary.get("sourceLeases") or []:
        if isinstance(item, dict):
            row = dict(item)
            row["lifecycle"] = scope.lease_lifecycle(row)
            leases.append(row)
    claim_docs, _journals = scope._who_activity_docs(root, use_cache=False)
    claims = _scope_claim_rows(leases, [doc for doc in claim_docs if isinstance(doc, dict)])
    return summary, leases, claims


def _valid_scope_paths(paths) -> bool:
    return isinstance(paths, list) and bool(paths) and all(_valid_repo_path(str(path)) for path in paths)


def load_unified_ownership(root, task_id=None, agent=None, timeout=20) -> dict:
    """Read-only union of source leases, scope claims and central coordinator claims."""
    started = time.monotonic()
    root = Path(root).resolve()
    result = {
        "schemaVersion": SCHEMA,
        "ok": False,
        "state": "ok",
        "blocked": set(),
        "blockedPaths": [],
        "foreignLeasePaths": [],
        "foreignScopeClaimPaths": [],
        "foreignCoordinatorClaimPaths": [],
        "ownedLeaseTopics": [],
        "leaseCounts": {},
        "coordinatorClaimCount": 0,
        "writerFence": False,
    }
    try:
        _summary, leases, claims = _load_scope_view(root)
        owned_topics = _owned_live_topics(root, leases, claims, task_id, agent)
        lease_blocked = set()
        scope_claim_blocked = set()
        coord_blocked = set()
        for row in leases:
            if row.get("lifecycle") in {"stale", "archived"} or row.get("topic") in owned_topics:
                continue
            paths = row.get("targetPaths")
            if not _valid_scope_paths(paths):
                raise GitConcurrencyError("blocking-lease-without-scope")
            lease_blocked.update(str(path) for path in paths)
        for row in claims:
            if (row.get("released") or row.get("leaseLifecycle") == "stale"
                    or row.get("topic") in owned_topics):
                continue
            paths = [*row.get("targets", []), *row.get("reservePaths", [])]
            if not _valid_scope_paths(paths):
                raise GitConcurrencyError("blocking-claim-without-scope")
            scope_claim_blocked.update(str(path) for path in paths)

        import central_exec_coordinator as coord
        store = coord.Store(root / "var" / "central-coord")
        try:
            central = store.load()
            coord.reap_stale(central)
        except Exception as exc:
            raise GitConcurrencyError("coordinator-status-unavailable") from exc
        central_claims = central.get("claims")
        if not isinstance(central_claims, list):
            raise GitConcurrencyError("coordinator-status-unavailable")
        for row in central_claims:
            if not isinstance(row, dict):
                raise GitConcurrencyError("coordinator-status-unavailable")
            if (task_id and row.get("worker") == agent
                    and task_id in {row.get("runId"), row.get("taskId")}):
                continue
            paths = row.get("paths")
            if not _valid_scope_paths(paths):
                raise GitConcurrencyError("blocking-claim-without-scope")
            coord_blocked.update(str(path) for path in paths)
        auth = central.get("portAuth") or {}
        fence = bool(auth.get("fenceWriters") and (not task_id or auth.get("worker") != agent))
        if fence:
            raise GitConcurrencyError("coordinator-writer-fence")
        if time.monotonic() - started > max(0.1, float(timeout)):
            raise GitConcurrencyError("ownership-timeout")
        blocked = lease_blocked | scope_claim_blocked | coord_blocked
        result.update({
            "ok": True,
            "blocked": blocked,
            "blockedPaths": sorted(blocked, key=str.casefold),
            "foreignLeasePaths": sorted(lease_blocked, key=str.casefold),
            "foreignScopeClaimPaths": sorted(scope_claim_blocked, key=str.casefold),
            "foreignCoordinatorClaimPaths": sorted(coord_blocked, key=str.casefold),
            "ownedLeaseTopics": sorted(owned_topics, key=str.casefold),
            "leaseCounts": {
                "active": _summary.get("sourceLeaseActiveCount"),
                "expired": _summary.get("sourceLeaseExpiredCount"),
                "corrupt": _summary.get("sourceLeaseCorruptCount"),
                "blocking": _summary.get("sourceLeaseBlockingCount"),
            },
            "coordinatorClaimCount": len(central_claims),
            "writerFence": False,
        })
    except GitConcurrencyError as exc:
        result.update(state=exc.reason, error=exc.reason)
    except Exception as exc:
        result.update(state="ownership-unavailable", error=type(exc).__name__)
    return result


def _git_exe(g) -> str:
    exe = getattr(g, "exe", None) or os.environ.get("AWX_GIT_EXE") or shutil.which("git") or "git"
    return str(exe)


def _git_env(index_file=None) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(SAFE_ENV)
    if index_file is not None:
        env["GIT_INDEX_FILE"] = str(index_file)
    return env


def _stderr_tail(data: bytes, limit: int = 180) -> str:
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data or "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines)[-limit:]


def _run_git(g, root, args, index_file=None, data=None, timeout=120):
    argv = [_git_exe(g), "--no-optional-locks", "-c", "gc.auto=0",
            "-c", "maintenance.auto=false", "-C", str(root)]
    argv += [str(arg) for arg in args]
    try:
        return subprocess.run(argv, input=data, capture_output=True, timeout=timeout,
                              check=False, env=_git_env(index_file))
    except FileNotFoundError as exc:
        raise GitConcurrencyError("git-not-found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitConcurrencyError("git-timeout") from exc


def _git_text(g, root, args, index_file=None, data=None, timeout=120):
    proc = _run_git(g, root, args, index_file=index_file, data=data, timeout=timeout)
    return (proc.returncode, proc.stdout.decode("utf-8", "replace"),
            proc.stderr.decode("utf-8", "replace"))


def _git_out_text(g, root, args, index_file=None, data=None, timeout=120) -> str:
    rc, out, err = _git_text(g, root, args, index_file=index_file, data=data, timeout=timeout)
    if rc != 0:
        raise GitConcurrencyError("git-command-failed", command=str(args[0] if args else ""), detail=_stderr_tail(err))
    return out


def _git_out_bytes(g, root, args, index_file=None, data=None, timeout=120) -> bytes:
    proc = _run_git(g, root, args, index_file=index_file, data=data, timeout=timeout)
    if proc.returncode != 0:
        raise GitConcurrencyError("git-command-failed", command=str(args[0] if args else ""), detail=_stderr_tail(proc.stderr))
    return proc.stdout


def _git_dir(g, root) -> Path:
    text = _git_out_text(g, root, ["rev-parse", "--absolute-git-dir"]).strip()
    if not text:
        raise GitConcurrencyError("git-dir-unavailable")
    return Path(text)


def _head_sha(g, root) -> str | None:
    rc, out, _err = _git_text(g, root, ["rev-parse", "--verify", "HEAD"])
    return out.strip() if rc == 0 and out.strip() else None


def _index_entries(g, root, index_file=None) -> dict[bytes, bytes]:
    data = _git_out_bytes(g, root, ["ls-files", "--stage", "-z"], index_file=index_file)
    rows = {}
    for row in _paths_from_nul(data):
        try:
            meta, name = row.split(b"\t", 1)
        except ValueError as exc:
            raise GitConcurrencyError("index-entry-unreadable") from exc
        cols = meta.split()
        if len(cols) < 3 or cols[2] != b"0":
            raise GitConcurrencyError("unmerged-index")
        rows[name] = row
    return rows


class _IsolatedGitAdapter:
    def __init__(self, g, root, index_file):
        self._g = g
        self.root = str(root)
        self.exe = _git_exe(g)
        self.index_file = index_file

    def run(self, args, timeout=180, input_text=None):
        data = input_text.encode("utf-8") if isinstance(input_text, str) else input_text
        proc = _run_git(self._g, self.root, args, index_file=self.index_file,
                        data=data, timeout=timeout)
        return (proc.returncode, proc.stdout.decode("utf-8", "replace"),
                proc.stderr.decode("utf-8", "replace"))

    def out(self, args, timeout=180, input_text=None) -> str:
        rc, out, err = self.run(args, timeout=timeout, input_text=input_text)
        if rc != 0:
            raise GitConcurrencyError("git-command-failed", command=str(args[0] if args else ""), detail=_stderr_tail(err))
        return out

    def try_out(self, args, timeout=180, input_text=None):
        rc, out, _err = self.run(args, timeout=timeout, input_text=input_text)
        return out if rc == 0 else None


def _literal_pathspec_data(paths: list[str]) -> bytes:
    return b"".join(b":(literal)" + _path_bytes(path) + b"\0" for path in paths)


def _stage_paths_in_index(g, root, index_file, paths: list[str]) -> None:
    if not paths:
        return
    _git_out_bytes(g, root, ["add", "--pathspec-from-file=-", "--pathspec-file-nul"],
                   index_file=index_file, data=_literal_pathspec_data(paths))


def _prepare_candidate(g, root, index_file, old_head: str | None, paths: list[str]) -> dict[bytes, bytes]:
    _git_out_bytes(g, root, ["read-tree", old_head] if old_head else ["read-tree", "--empty"],
                   index_file=index_file)
    entries = _index_entries(g, root, index_file)
    targets = []
    for path in paths:
        target = root / path
        if os.path.lexists(target):
            if _has_reparse_bit(target) or not target.is_file():
                raise GitConcurrencyError("unsafe-path", path=path)
            targets.append(path)
        elif _path_bytes(path) in entries:
            targets.append(path)
    _stage_paths_in_index(g, root, index_file, targets)
    return entries


def scan_in_isolated_index(g, root, paths, max_mb: float = 2.0) -> dict:
    """Scan HEAD+selected worktree paths in a temporary index, never .git/index."""
    root = Path(root).resolve()
    try:
        selected = normalize_repo_paths(paths)
    except ValueError as exc:
        return {"ok": False, "reason": "invalid-selected-path", "error": str(exc),
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": []}
    try:
        import git_ship as ship
        with tempfile.TemporaryDirectory(prefix="awx-ship-scan-index-") as tmp:
            index_file = Path(tmp) / "index"
            old_head = _head_sha(g, root)
            _prepare_candidate(g, root, index_file, old_head, selected)
            adapter = _IsolatedGitAdapter(g, root, index_file)
            diff_text = adapter.out(["-c", "core.quotePath=false", "diff", "--cached", "--unified=0"])
            findings = ship._scan_added(diff_text, "staged")
            counts = {"real": 0, "fake": 0, "word": 0}
            for finding in findings:
                counts[finding["class"]] += 1
            junk = ship.find_junk(adapter, float(max_mb))
            staged_data = _git_out_bytes(g, root, ["diff", "--cached", "--name-only", "-z"],
                                         index_file=index_file)
            staged_paths = sorted((item.decode("utf-8", "surrogateescape")
                                   for item in _paths_from_nul(staged_data)), key=str.casefold)
            return {
                "ok": counts["real"] == 0,
                "schemaVersion": SCHEMA,
                "scope": "isolated-index",
                "counts": counts,
                "findings": findings,
                "junk": junk,
                "junkCount": len(junk),
                "stagedPaths": staged_paths,
                "selectedPaths": selected,
                "isolatedIndex": True,
                "sharedIndexTouched": False,
            }
    except GitConcurrencyError as exc:
        return {"ok": False, "reason": exc.reason, "error": exc.reason,
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": []}
    except Exception as exc:
        return {"ok": False, "reason": "isolated-scan-failed", "error": type(exc).__name__,
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": []}


def _current_process_start():
    state, ticks = _pid_state(os.getpid())
    return ticks if state == "alive" else None


def _new_lock_marker() -> bytes:
    start = _current_process_start() or 0
    text = f"{os.getpid()}:{int(start)}:{uuid.uuid4().hex}"
    return LOCK_PREFIX + text.encode("ascii") + b"\n"


def _parse_lock_marker(data: bytes):
    if not data.startswith(LOCK_PREFIX):
        return None
    try:
        first = data.splitlines()[0].decode("ascii")
        _prefix, pid, start, _token = first.split(":", 3)
        return int(pid), int(start)
    except (ValueError, IndexError, UnicodeDecodeError):
        return None


def _reap_dead_pid_marker(lock: Path) -> bool:
    try:
        with lock.open("rb") as handle:
            head = handle.read(192)
    except OSError:
        return False
    parsed = _parse_lock_marker(head)
    if parsed is None:
        return False
    pid, recorded_start = parsed
    state, ticks = _pid_state(pid)
    dead = state == "exited" or (state == "alive" and recorded_start and ticks
                                 and int(ticks) != int(recorded_start))
    if not dead:
        return False
    try:
        lock.unlink()
        return True
    except OSError:
        return False


def _invoke_lock_wait(fn, attempt: int, wait_s: float):
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        result = fn(attempt, wait_s)
    else:
        positional = [p for p in signature.parameters.values()
                      if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        has_varargs = any(p.kind == p.VAR_POSITIONAL for p in signature.parameters.values())
        if has_varargs or len(positional) >= 2:
            result = fn(attempt, wait_s)
        elif len(positional) == 1:
            result = fn(attempt)
        else:
            result = fn()
    if isinstance(result, (int, float)) and result > 0:
        time.sleep(float(result))
    return result is not False


def _acquire_index_lock(lock: Path, marker: bytes, lock_wait_fn, max_retries: int, wait_s: float) -> bool:
    attempts = 0
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _reap_dead_pid_marker(lock):
                continue
            if attempts >= max(0, int(max_retries)):
                return False
            attempts += 1
            if lock_wait_fn is not None:
                if not _invoke_lock_wait(lock_wait_fn, attempts, wait_s):
                    return False
            else:
                time.sleep(max(0.0, float(wait_s)))
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(marker)
                handle.flush()
                os.fsync(handle.fileno())
            return True
        except OSError:
            try:
                lock.unlink()
            except OSError:
                pass
            raise


def _read_shared_index(shared: Path) -> bytes | None:
    try:
        if not shared.exists():
            return None
        if _has_reparse_bit(shared) or not shared.is_file():
            raise GitConcurrencyError("shared-index-unsafe")
        return shared.read_bytes()
    except PermissionError as exc:
        raise GitConcurrencyError("shared-index-unreadable") from exc


def _same_foreign_entries(entries: dict[bytes, bytes], foreign: dict[bytes, bytes], wanted: set[bytes]) -> bool:
    return {path: row for path, row in entries.items() if path not in wanted} == foreign


def _verify_parent(g, root, committed: str, old_head: str | None) -> bool:
    line = _git_out_text(g, root, ["rev-list", "--parents", "-n", "1", committed]).strip()
    parts = line.split()
    parents = parts[1:] if parts and parts[0] == committed else []
    return parents == ([] if old_head is None else [old_head])


def _result_base(paths, pre, changed, stable):
    return {
        "schemaVersion": SCHEMA,
        "ok": False,
        "outcome": "deferred",
        "committed": None,
        "commit": None,
        "sha": None,
        "deferred": None,
        "deferredPaths": list(changed),
        "stablePaths": list(stable),
        "committedPaths": [],
        "selectedPaths": list(paths),
        "preimageCount": len(pre),
        "foreignStagingPreserved": False,
    }


def safe_commit_paths(g, root, paths, pre_hashes, message: str, lock_wait_fn=None,
                      max_retries: int = 30, wait_s: float = 3.0, *, before_commit=None) -> dict:
    """Commit unchanged selected worktree paths while deferring TOCTOU drift.

    Scanning/staging happen in a private index. The shared index is updated only
    by an atomic publication that preserves every foreign staged entry; no shared
    intent-to-add entries are needed, so no shared reset is needed on rollback.
    """
    root = Path(root).resolve()
    try:
        selected = normalize_repo_paths(paths)
        pre = _normalize_hashes(pre_hashes)
        if not selected:
            raise ValueError("empty-paths")
        missing_pre = [path for path in selected if path not in pre]
        if missing_pre:
            raise ValueError("toctou-preimage-missing")
        if not isinstance(message, str) or not message.strip() or "\0" in message:
            raise ValueError("invalid-message")
    except ValueError as exc:
        return {"schemaVersion": SCHEMA, "ok": False, "outcome": "deferred",
                "committed": None, "deferred": str(exc), "deferredPaths": [],
                "stablePaths": [], "committedPaths": [], "selectedPaths": [],
                "foreignStagingPreserved": False}

    try:
        current = hash_worktree_files(root, selected)
    except ValueError as exc:
        return {"schemaVersion": SCHEMA, "ok": False, "outcome": "deferred",
                "committed": None, "deferred": str(exc), "deferredPaths": selected,
                "stablePaths": [], "committedPaths": [], "selectedPaths": selected,
                "foreignStagingPreserved": False}

    changed = [path for path in selected if current.get(path) != pre.get(path)]
    stable = [path for path in selected if path not in changed]
    result = _result_base(selected, pre, changed, stable)
    if not stable:
        result.update(deferred="toctou-changed", deferredPaths=changed)
        return result

    lock_mutated_by_owner = False
    published_shared_index = False
    acquired = False
    committed = None
    try:
        directory = _git_dir(g, root)
        shared = directory / "index"
        lock = directory / "index.lock"
        marker = _new_lock_marker()
        try:
            if not _acquire_index_lock(lock, marker, lock_wait_fn, max_retries, wait_s):
                result.update(deferred="index-lock", stablePaths=stable, deferredPaths=changed)
                return result
            acquired = True

            after_wait = hash_worktree_files(root, stable)
            drift = [path for path in stable if after_wait.get(path) != pre.get(path)]
            if drift:
                changed = sorted(set(changed) | set(drift), key=str.casefold)
                stable = [path for path in stable if path not in drift]
                result.update(deferredPaths=changed, stablePaths=stable)
            if not stable:
                result.update(deferred="toctou-changed")
                return result

            original = _read_shared_index(shared)
            before = _index_entries(g, root, shared)
            old_head = _head_sha(g, root)
            staged = set(_paths_from_nul(_git_out_bytes(
                g, root, ["diff", "--cached", "--name-only", "--no-renames",
                          "--ita-visible-in-index", "-z"], index_file=shared,
            )))
            newly_staged = [path for path in stable if _path_bytes(path) in staged]
            if newly_staged:
                stable = [path for path in stable if path not in newly_staged]
                changed = sorted(set(changed) | set(newly_staged), key=str.casefold)
                result.update(deferredPaths=changed, stablePaths=stable,
                              deferredReasons=dict.fromkeys(newly_staged, "staged-or-unmerged"))
                if not stable:
                    result.update(deferred="staged-or-unmerged", foreignStagingPreserved=True)
                    return result
            wanted = {_path_bytes(path) for path in stable}
            foreign = {path: row for path, row in before.items() if path not in wanted}

            with tempfile.TemporaryDirectory(
                    prefix="awx-ship-commit-index-", ignore_cleanup_errors=True) as tmp:
                candidate = Path(tmp) / "candidate-index"
                publication = Path(tmp) / "publication-index"
                while stable:
                    if candidate.exists():
                        candidate.unlink()
                    _prepare_candidate(g, root, candidate, old_head, stable)
                    if before_commit is not None:
                        before_commit(stable)
                    post_stage = hash_worktree_files(root, stable)
                    drift = [path for path in stable if post_stage.get(path) != pre.get(path)]
                    if not drift:
                        break
                    changed = sorted(set(changed) | set(drift), key=str.casefold)
                    stable = [path for path in stable if path not in drift]
                    result.update(deferredPaths=changed, stablePaths=stable)
                if not stable:
                    result.update(deferred="toctou-changed")
                    return result

                baseline = [old_head] if old_head else []
                diff_data = _git_out_bytes(g, root, ["diff", "--cached", "--name-only", "-z", *baseline],
                                           index_file=candidate)
                if not _paths_from_nul(diff_data):
                    deferred_reason = "toctou-changed" if changed else None
                    result.update(ok=True, outcome="deferred" if changed else "noop",
                                  deferred=deferred_reason, committed=None,
                                  foreignStagingPreserved=True)
                    return result

                candidate_tree = _git_out_text(g, root, ["write-tree"], index_file=candidate).strip()
                selected_entries = _index_entries(g, root, candidate)
                if original is None:
                    _git_out_bytes(g, root, ["read-tree", "--empty"], index_file=publication)
                else:
                    publication.write_bytes(original)
                updates = b""
                for path in stable:
                    key = _path_bytes(path)
                    row = selected_entries.get(key)
                    updates += (row if row else b"0 " + b"0" * 40 + b"\t" + key) + b"\0"
                _git_out_bytes(g, root, ["update-index", "-z", "--index-info"],
                               index_file=publication, data=updates)
                publication_entries = _index_entries(g, root, publication)
                if not _same_foreign_entries(publication_entries, foreign, wanted):
                    raise GitConcurrencyError("foreign-index-publication-drift")

                if _read_shared_index(shared) != original or _index_entries(g, root, shared) != before:
                    raise GitConcurrencyError("shared-index-changed-before-commit")
                if _head_sha(g, root) != old_head:
                    raise GitConcurrencyError("head-changed-before-commit")
                proc = _run_git(g, root, ["commit", "-F", "-"], index_file=candidate,
                                data=message.encode("utf-8"), timeout=180)
                if proc.returncode != 0:
                    detail = _stderr_tail(proc.stderr)
                    reason = "index-lock" if "index.lock" in detail else "commit-failed"
                    raise GitConcurrencyError(reason, detail=detail)
                committed = _git_out_text(g, root, ["rev-parse", "HEAD"]).strip()
                if _git_out_text(g, root, ["rev-parse", "HEAD^{tree}"]).strip() != candidate_tree:
                    raise GitConcurrencyError("committed-tree-changed-by-hook", commit=committed)
                if not _verify_parent(g, root, committed, old_head):
                    raise GitConcurrencyError("head-parent-changed", commit=committed)
                if _read_shared_index(shared) != original or not lock.exists() or lock.read_bytes() != marker:
                    raise GitConcurrencyError("shared-index-changed-after-commit", commit=committed)

                publication_bytes = publication.read_bytes()
                lock_mutated_by_owner = True
                with lock.open("wb") as owned_lock:
                    owned_lock.write(publication_bytes)
                    owned_lock.flush()
                    os.fsync(owned_lock.fileno())
                os.replace(lock, shared)
                acquired = False
                after = _index_entries(g, root, shared)
                if not _same_foreign_entries(after, foreign, wanted):
                    raise GitConcurrencyError("foreign-index-changed-after-commit", commit=committed)
                if any(after.get(_path_bytes(path)) != selected_entries.get(_path_bytes(path)) for path in stable):
                    raise GitConcurrencyError("owned-index-publication-mismatch", commit=committed)

                published_shared_index = True
                outcome = "partial_committed" if changed else "committed"
                result.update(ok=True, outcome=outcome, committed=committed,
                              commit=committed, sha=committed,
                              deferred="toctou-changed" if changed else None,
                              committedPaths=list(stable),
                              stablePaths=list(stable), deferredPaths=list(changed),
                              foreignStagingPreserved=True,
                              foreignEntryCount=len(foreign),
                              tree=candidate_tree)
                return result
        finally:
            if acquired:
                try:
                    if lock.exists() and (lock_mutated_by_owner or lock.read_bytes() == marker):
                        lock.unlink()
                except OSError:
                    pass
    except GitConcurrencyError as exc:
        if published_shared_index:
            return result
        committed = exc.details.get("commit") or locals().get("committed")
        result.update(ok=False, deferred=exc.reason, committed=committed,
                      commit=committed, sha=committed,
                      errorType="GitConcurrencyError")
        if exc.details.get("detail"):
            result["detail"] = exc.details["detail"]
        if committed:
            result["outcome"] = "commit-recorded-needs-reconciliation"
        return result
    except (OSError, ValueError) as exc:
        if published_shared_index:
            return result
        committed = locals().get("committed")
        if committed:
            result.update(ok=False, deferred="index-publication-failed", committed=committed,
                          commit=committed, sha=committed,
                          outcome="commit-recorded-needs-reconciliation",
                          errorType=type(exc).__name__)
        else:
            result.update(ok=False, deferred="commit-io-or-input-error", errorType=type(exc).__name__)
        return result
