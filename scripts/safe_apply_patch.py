#!/usr/bin/env python3
"""safe_apply_patch — apply an isolated-verified patch as a unified diff ONLY.

Copying a whole verified file over the worktree can silently erase foreign
hunks merged since verification, so the only accepted input is a unified/git
diff. Application is: plain `git apply` per file section; when that fails, a
per-file three-way merge (patch `index` blob / HEAD as base + `git merge-file`)
that preserves foreign hunks or reports a real conflict. The git index is
never touched (`git apply --3way` itself refuses dirty worktrees), and any
failure restores only confirmed own postimages while ownership and CAS hold; otherwise it reports deferred rollback.

Exit codes:
  0 applied (or --check-only pass)
  2 usage/tool error (git missing, patch unreadable, ...)
  3 patch conflict — every target restored/untouched
  4 input is not a unified diff (whole-file overwrite refused)
  5 declared base drifted (with --strict-base or --source-lease)
  6 source ownership/preimage rejected or rollback/outcome needs reconciliation

Base drift: `--base <path=sha256>` (repeatable) or `--base-manifest <json>`
records each target's sha256 at verification time. A live mismatch prints
`STALE_BASE <path>` as a warning — or refuses under --strict-base, which is
the default whenever --source-lease is passed.

Usage:
  python -B scripts/safe_apply_patch.py --patch fix.diff [--repo .]
      [--git F:\\git\\cmd\\git.exe] [--base p=sha ...] [--base-manifest m.json]
      [--strict-base] [--check-only] [--json]

Source writes also require the caller's existing --base-manifest,
--source-lease <repo-relative lease.json>, --source-owner and
--source-fingerprint. This command never acquires/releases a lease.
--check-only and existing Markdown-artifact policy remain read-only/lease-free.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
try:
    from . import agent_scope_lease as scope, codex_work_checkpoint as checkpoint
except ImportError:
    import agent_scope_lease as scope
    import codex_work_checkpoint as checkpoint

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "awx.safe-apply-patch.v2"
DIFF_GIT = re.compile(r"^diff --git a/(\S+) b/(\S+)", re.M)
RENAME_TO = re.compile(r"^rename to (.+)$", re.M)
RENAME_FROM = re.compile(r"^rename from (.+)$", re.M)
HUNK_HDR = re.compile(r"^@@ -\d+", re.M)
OLD_NEW = re.compile(r"^--- .+\n\+\+\+ .+", re.M)
PLUS_FILE = re.compile(r"^\+\+\+ b/(\S+)", re.M)
MINUS_FILE = re.compile(r"^--- a/(\S+)", re.M)
DEV_NULL_OUT = re.compile(r"^\+\+\+ /dev/null", re.M)
DEV_NULL_IN = re.compile(r"^--- /dev/null", re.M)
INDEX_LINE = re.compile(r"^index ([0-9a-f]{6,64})\.\.[0-9a-f]{6,64}", re.M)
BINARY = re.compile(r"GIT binary patch|Binary files .+ differ")
AMBIENT_GIT_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


def clean_env():
    """Subprocess env with ambient GIT_* repo pointers removed, so a caller's
    exported GIT_DIR/GIT_INDEX_FILE can never redirect these git calls."""
    env = {k: v for k, v in os.environ.items() if k not in AMBIENT_GIT_ENV}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def find_git(explicit):
    for cand in (explicit, os.environ.get("GIT"), shutil.which("git"),
                 r"C:\Program Files\Git\cmd\git.exe",
                 r"F:\git\cmd\git.exe"):
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_unified_diff(text):
    return bool(DIFF_GIT.search(text) or (OLD_NEW.search(text) and HUNK_HDR.search(text)))


def _file_parts(text: str) -> list[str]:
    """Split plain/git file headers only outside counted unified-diff hunks."""
    lines = text.splitlines(keepends=True)
    parts, start, has_header = [], 0, False
    old_left = new_left = 0
    for index, line in enumerate(lines):
        if old_left or new_left:
            if line.startswith(" "):
                old_left -= 1
                new_left -= 1
            elif line.startswith("-"):
                old_left -= 1
            elif line.startswith("+"):
                new_left -= 1
            # Git validates malformed counts. Header-like body text stays body text.
            continue
        if line.startswith("diff --git "):
            if index > start:
                parts.append("".join(lines[start:index]))
            start, has_header = index, False
        elif line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
            if has_header:
                parts.append("".join(lines[start:index]))
                start = index
            has_header = True
        hunk = re.match(r"^@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@", line)
        if hunk:
            old_left = int(hunk.group(1) or "1")
            new_left = int(hunk.group(2) or "1")
    parts.append("".join(lines[start:]))
    return [part for part in parts if part.strip()]


def split_sections(text: str) -> list[dict]:
    """Parse one file per section, preserving header-like hunk content."""
    parts = _file_parts(text)
    sections = []
    for part in parts:
        m = DIFF_GIT.search(part)
        target = m.group(2) if m else None
        if target is None:
            m2 = PLUS_FILE.search(part)
            target = m2.group(1) if m2 else None
        rn = RENAME_TO.search(part)
        if rn:
            target = rn.group(1).strip()
        old = RENAME_FROM.search(part)
        previous = MINUS_FILE.search(part)
        source = old.group(1).strip() if old else m.group(1) if m else previous.group(1) if previous else None
        if target is None and DEV_NULL_OUT.search(part):
            target = source
        sections.append({
            "text": part,
            "target": (target or "").strip().strip('"').replace("\\", "/") or None,
            "source": (source or "").strip().strip('"').replace("\\", "/") or None,
            "isNew": bool(DEV_NULL_IN.search(part)),
            "isDelete": bool(DEV_NULL_OUT.search(part)),
            "isBinary": bool(BINARY.search(part)),
        })
    return sections


def _verified_sections(git: str, repo: Path, text: str) -> list[dict]:
    """Cross-check parsed targets against Git's non-mutating NUL path inventory."""
    sections = split_sections(text)
    for section in sections:
        if not section["target"]:
            continue  # The existing planner rejects unparseable sections without effects.
        result = subprocess.run([git, "-C", str(repo), "apply", "--numstat", "-z", "-"],
                                input=section["text"].encode("utf-8"), capture_output=True, timeout=30,
                                env=clean_env())
        checkpoint.require(result.returncode == 0, "diff-inventory-invalid")
        names = []
        for row in result.stdout.split(b"\0"):
            if not row:
                continue
            columns = row.split(b"\t", 2)
            checkpoint.require(len(columns) == 3 and columns[2], "diff-inventory-unparseable")
            names.append(columns[2].decode("utf-8"))
        checkpoint.require(names == [section["target"]], "diff-inventory-target-mismatch")
    return sections


def git_bytes(git, repo, *argv):
    r = subprocess.run([git, "-C", str(repo), *argv],
                       capture_output=True, timeout=120, env=clean_env())
    return r.stdout if r.returncode == 0 else None


def base_bytes(git, repo, section, rel):
    """Exact patch base: `index <old>..` blob first, then HEAD:<rel>, then index."""
    m = INDEX_LINE.search(section)
    if m:
        blob = git_bytes(git, repo, "cat-file", "blob", m.group(1))
        if blob is not None:
            return blob
    for spec in ("HEAD:%s" % rel, ":%s" % rel):
        blob = git_bytes(git, repo, "show", spec)
        if blob is not None:
            return blob
    return None


def apply_section_to_bytes(git, tmpdir, section_text, base, rel):
    """Lay `base` at tmpdir/<rel>, apply the one-file section, return new bytes."""
    target = Path(tmpdir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if base is not None:
        target.write_bytes(base)
    r = subprocess.run([git, "-C", str(tmpdir),
                        "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                        "apply", "--verbose", "-"],
                       input=section_text.encode("utf-8"), capture_output=True, timeout=120,
                       env=clean_env())
    if r.returncode != 0:
        return None
    try:
        return target.read_bytes()
    except OSError:
        return None


def merge_file(git, tmpdir, current, base, other, tag):
    """git merge-file -p -> (merged_bytes, conflict_count). Pure file op, no repo."""
    d = Path(tmpdir) / tag
    d.mkdir(parents=True, exist_ok=True)
    cur, bas, oth = d / "cur", d / "base", d / "other"
    cur.write_bytes(current or b"")
    bas.write_bytes(base or b"")
    oth.write_bytes(other or b"")
    r = subprocess.run([git, "merge-file", "-p", "-L", "worktree", "-L", "base",
                        "-L", "patch", str(cur), str(bas), str(oth)],
                       capture_output=True, timeout=120, env=clean_env())
    if r.returncode < 0:
        return None, -1
    return r.stdout, r.returncode


def load_bases(args):
    bases = {}
    for item in args.base or []:
        if "=" in item:
            path, _, sha = item.rpartition("=")
            bases[path.replace("\\", "/")] = sha.strip().lower()
    if args.base_manifest:
        doc = json.loads(checkpoint.contents(checked_input(args.base_manifest)).decode("utf-8-sig"))
        rows = doc.get("targets", []) if isinstance(doc, dict) else \
            (doc if isinstance(doc, list) else [])
        for row in rows:
            if isinstance(row, dict) and row.get("path") and "sha256" in row:
                bases[str(row["path"]).replace("\\", "/")] = str(row["sha256"]).lower() if row["sha256"] else None
    return bases


def section_apply_check(git, repo, section_text):
    r = subprocess.run([git, "-C", str(repo), "apply", "--check", "-"],
                       input=section_text.encode("utf-8"),
                       capture_output=True, timeout=120, env=clean_env())
    return r.returncode == 0, (r.stderr or b"").decode("utf-8", "replace")


def section_apply(git, repo, section_text):
    r = subprocess.run([git, "-C", str(repo), "apply", "--verbose", "-"],
                       input=section_text.encode("utf-8"),
                       capture_output=True, timeout=120, env=clean_env())
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def checked_path(repo, relative):
    scope.canon(relative)
    parts = relative.replace("\\", "/").lower().split("/")
    checkpoint.require(not any(p.startswith((".env", ".secrets")) or p in
                               {"auth.json", "credentials.json", "id_rsa", "id_ed25519"}
                               or p.endswith((".pem", ".key", ".p12", ".pfx", ".jks")) for p in parts),
                       "protected-target")
    return checkpoint.relative_path(repo, relative)


def checked_input(value):
    path = Path(os.path.abspath(value))
    return checked_path(Path(path.anchor), path.relative_to(path.anchor).as_posix())


def owner_context(args, repo, targets):
    """Pass existing acquired identity to the existing PS1 authority, never acquire it."""
    checkpoint.require(args.source_lease and args.source_owner and args.source_fingerprint and args.base_manifest,
                       "source-owner-context-required")
    checkpoint.require(args.source_lease.startswith("__patch_drop__/source-edit-locks/") and
                       args.source_lease.endswith("/lease.json"), "source-lease-path")
    lease_path = checked_path(repo, args.source_lease)
    raw = checkpoint.contents(lease_path)
    checkpoint.require(raw is not None and sha256(raw) == args.source_fingerprint, "source-lease-drift")
    lease = json.loads(raw)
    checkpoint.require(lease.get("ownerId") == args.source_owner, "source-owner-mismatch")
    manifest_path = Path(os.path.abspath(args.base_manifest))
    checkpoint.require(manifest_path.is_relative_to(repo), "source-manifest-outside-root")
    checked_path(repo, manifest_path.relative_to(repo).as_posix())
    manifest = json.loads(checkpoint.contents(manifest_path))
    for row in manifest["targets"]:
        checked_path(repo, row["path"])
    declared = {scope.canon(r["path"]): r for r in manifest["targets"]}
    checkpoint.require(len(declared) == len(manifest["targets"]) and
                       all(scope.canon(p) in declared for p in targets), "source-target-not-declared")
    proc = scope.run_ps(repo, "verify", topic=lease["topic"], owner=args.source_owner,
                        manifest=manifest_path, fingerprint=args.source_fingerprint, want_json=True)
    checkpoint.require(proc.returncode == 0, "source-guard-" + (scope.extract_ps_reason(proc) or "rejected"))
    receipt = scope.parse_json_lines(proc.stdout) or {}
    checkpoint.require(receipt.get("allowed") is True and receipt.get("operation") == "worktree-edit"
                       and receipt.get("repositoryWideHold") is False, "source-guard-receipt-unproven")
    # The PS1 pins the original manifest. Its immutable preimage pins cannot be
    # rewritten after our first file changes. Use the existing checkpoint lease
    # check for each subsequent mutation, plus our current per-file CAS below.
    return {"lease": {"path": args.source_lease, "sha256": args.source_fingerprint,
                      "leaseId": lease.get("leaseId"), "ownerId": args.source_owner,
                      "targetPaths": lease.get("targetPaths")},
            "targets": [{"path": p} for p in targets]}


def verify_write(repo, context, expected):
    if context is not None:
        ref = context["lease"]
        checkpoint.require(sha256(checkpoint.contents(checked_path(repo, ref["path"])) or b"") == ref["sha256"],
                           "source-lease-drift")
        checkpoint.lease_check(repo, context)
    for rel, before in expected.items():
        checkpoint.require(checkpoint.contents(checked_path(repo, rel)) == before, "source-preimage-changed")


def replace_checked(repo, rel, data, context, expected):
    verify_write(repo, context, expected)
    path = checked_path(repo, rel)
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".safe-apply", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        verify_write(repo, context, expected)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def direct_postimages(git, repo, tmpdir, index, section, names, snapshot):
    stage = Path(tmpdir) / ("direct-%d" % index)
    stage.mkdir()
    # Use the same Git configuration/index attributes, with a scratch worktree.
    # Copy only applicable worktree .gitattributes (including uncommitted ones).
    for rel in names:
        parent = Path(rel).parent
        for folder in (parent, *parent.parents):
            attr = folder / ".gitattributes"
            data = checkpoint.contents(checked_path(repo, attr.as_posix()))
            if data is not None:
                destination = stage / attr
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
    for rel in names:
        if snapshot[rel] is not None:
            path = stage / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(snapshot[rel])
    git_dir = git_bytes(git, repo, "rev-parse", "--absolute-git-dir")
    if git_dir:
        preview = subprocess.run([git, "--git-dir", git_dir.decode().strip(), "--work-tree", str(stage),
                                  "-C", str(stage), "apply", "--verbose", "-"],
                                 input=section.encode("utf-8"), capture_output=True, timeout=120,
                                 env=clean_env())
        code = preview.returncode
    else:
        code, _ = section_apply(git, stage, section)
    checkpoint.require(code == 0, "direct-preview-failed")
    return {rel: checkpoint.contents(stage / rel) for rel in names}


def _main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--patch", required=True, help="unified diff file ('-' = stdin)")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--git", default=None)
    ap.add_argument("--base", action="append", help="path=sha256 recorded at verification time")
    ap.add_argument("--base-manifest", help="json {targets:[{path,sha256}]} or [{path,sha256}]")
    ap.add_argument("--strict-base", action="store_true",
                    help="refuse (exit 5) when a declared base sha no longer matches "
                         "(default when --source-lease is passed)")
    ap.add_argument("--source-lease", help="Existing repo-relative source-edit lease.json; never acquired here")
    ap.add_argument("--source-owner", help="Expected owner from the caller's acquired source workflow")
    ap.add_argument("--source-fingerprint", help="Pinned lease fingerprint from that acquisition")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    result = {"schemaVersion": SCHEMA, "applied": False, "conflicts": [],
              "staleBase": [], "targets": [], "methods": {}}

    git = find_git(args.git)
    if not git:
        result["error"] = ("git not found (tried --git, $GIT, PATH, "
                           "C:/Program Files/Git/cmd/git.exe, F:/git/cmd/git.exe)")
        return emit(result, args, 2)

    if args.patch == "-":
        text = sys.stdin.buffer.read().decode("utf-8", "replace")
    else:
        try:
            raw_patch = checkpoint.contents(checked_input(args.patch))
            if raw_patch is None:
                raise OSError("patch-unavailable")
            # Preserve the previous read_text universal-newline contract.
            text = raw_patch.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        except OSError as e:
            result["error"] = "patch unreadable: %s" % e
            return emit(result, args, 2)

    if not is_unified_diff(text):
        result["error"] = ("input is not a unified diff -- whole-file overwrite is refused; "
                           "produce a `git diff`/unified patch instead")
        return emit(result, args, 4)

    repo = checkpoint.root_path(args.repo)
    sections = _verified_sections(git, repo, text)
    targets = [s["target"] for s in sections if s["target"]]
    targets += [s["source"] for s in sections if s["source"] and s["source"] != s["target"]]
    seen = set()
    targets = [t for t in targets if not (t in seen or seen.add(t))]
    result["targets"] = targets
    if not sections or not targets:
        result["error"] = "no target files parsed from the diff"
        return emit(result, args, 2)
    checkpoint.require(len(targets) <= scope.MAX_ITEMS, "too-many-targets")
    normalized = [scope.canon(p) for p in targets]
    checkpoint.require(len(normalized) == len(set(normalized)), "target-alias")
    for rel in targets:
        checked_path(repo, rel)
    context = None
    if not args.check_only and any(not checkpoint.artifact(p) for p in targets):
        context = owner_context(args, repo, targets)
    result["sourceGuard"] = "verified" if context is not None else "not-required"

    # base-drift check (verification-time sha vs live bytes)
    bases = load_bases(args)
    for path, want in bases.items():
        live = checked_path(repo, path)
        got = sha256(checkpoint.contents(live)) if live.is_file() else None
        if got != want:
            result["staleBase"].append({"path": path, "want": want, "live": got})
    if result["staleBase"]:
        for s in result["staleBase"]:
            print("STALE_BASE %s (want=%s live=%s)"
                  % (s["path"], (s["want"] or "")[:12], (s["live"] or "missing")[:12]),
                  file=sys.stderr)
        if args.strict_base or args.source_lease:
            result["error"] = "declared base sha drifted -- re-verify the patch against live files"
            return emit(result, args, 5)

    # snapshot every target so a mid-apply failure restores byte-for-byte
    snapshot = {}
    for rel in targets:
        snapshot[rel] = checkpoint.contents(checked_path(repo, rel))

    tmpdir = tempfile.mkdtemp(prefix="sap-")
    plan = {}  # rel -> ("direct", None) | ("3way", merged_bytes) | ("delete", None)
    try:
        for i, sec in enumerate(sections):
            rel = sec["target"]
            work = repo / rel if rel else None
            if not rel:
                result["conflicts"].append({"file": "?", "line": None,
                                            "kind": "unparseable-section"})
                continue
            ok, err = section_apply_check(git, repo, sec["text"])
            if ok:
                plan[rel] = ("direct", None)
                continue
            if sec["isBinary"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "binary-unmergeable"})
                continue
            if sec["isNew"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "already-exists"
                                            if work.is_file() else "new-file-check-failed"})
                continue
            base = base_bytes(git, repo, sec["text"], rel)
            if base is None:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "no-base-blob"})
                continue
            patched = apply_section_to_bytes(git, tmpdir, sec["text"], base, rel)
            if patched is None and not sec["isDelete"]:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "base-apply-failed"})
                continue
            cur = snapshot.get(rel)
            if sec["isDelete"]:
                if cur is not None and cur != base:
                    result["conflicts"].append({"file": rel, "line": None,
                                                "kind": "delete-drifted"})
                    continue
                plan[rel] = ("delete", None)
                continue
            # merge inputs share one eol convention: blobs are LF-normalized
            # while the worktree may be CRLF; merged bytes keep cur's eol
            to_lf = lambda b: (b or b"").replace(b"\r\n", b"\n")
            merged, nconf = merge_file(git, tmpdir, to_lf(cur), to_lf(base),
                                       to_lf(patched), "f%d" % i)
            if merged is not None and nconf == 0 and cur and b"\r\n" in cur:
                merged = merged.replace(b"\n", b"\r\n")
            if merged is None or nconf > 0:
                result["conflicts"].append({"file": rel, "line": None,
                                            "kind": "3way-conflict",
                                            "hunks": nconf if nconf > 0 else None,
                                            "detail": err.strip()[:160]})
                continue
            plan[rel] = ("3way", merged)

        if result["conflicts"]:
            return emit(result, args, 3)
        result["methods"] = {rel: plan[rel][0] for rel in plan}
        if args.check_only:
            result["checkOnly"] = True
            return emit(result, args, 0)

        # Derive known postimages before source effects. Rollback may restore
        # only bytes proven to be ours, never a later foreign writer's content.
        projected = {}
        for i, sec in enumerate(sections):
            rel = sec["target"]
            method, merged = plan[rel]
            names = list(dict.fromkeys([p for p in (sec["source"], rel) if p]))
            projected[i] = (direct_postimages(git, repo, tmpdir, i, sec["text"], names, snapshot)
                            if method == "direct" else {rel: None if method == "delete" else merged})
        current, owned = dict(snapshot), {}
        applied, failed, failure_code = [], None, 3
        for i, sec in enumerate(sections):
            rel = sec["target"]
            method, merged = plan[rel]
            invoked = False
            try:
                verify_write(repo, context, current)
                invoked = True
                if method == "direct":
                    code, _ = section_apply(git, repo, sec["text"])
                    if code != 0:
                        failed = {"file": rel, "kind": "apply-failed"}
                else:
                    replace_checked(repo, rel, None if method == "delete" else merged, context, current)
            except (checkpoint.CheckpointError, OSError, subprocess.TimeoutExpired) as error:
                failed = {"file": rel, "kind": str(error).split()[0] if isinstance(error, checkpoint.CheckpointError) else "write-outcome-unknown"}
                failure_code = 6
            if invoked:
                for name, expected in projected[i].items():
                    actual = checkpoint.contents(checked_path(repo, name))
                    if actual == expected:
                        current[name] = expected
                        if actual != snapshot[name]:
                            owned[name] = expected
                    elif actual != current[name] or failed is None:
                        failed = {"file": name, "kind": "postimage-unconfirmed"}
                        failure_code = 6
            if failed:
                break
            applied.append(rel)
        if failed:
            result["conflicts"] = [failed]
            restored, deferred = [], []
            for rel, post in owned.items():
                try:
                    replace_checked(repo, rel, snapshot[rel], context, {rel: post})
                    checkpoint.require(checkpoint.contents(checked_path(repo, rel)) == snapshot[rel], "rollback-postimage-unconfirmed")
                    restored.append(rel)
                except (checkpoint.CheckpointError, OSError):
                    deferred.append(rel)
            result["restoredTargets"] = restored
            result["rollbackDeferred"] = deferred
            return emit(result, args, 6 if deferred else failure_code)

        result["applied"] = True
        result["postSha256"] = {
            rel: (sha256(checkpoint.contents(checked_path(repo, rel))) if checked_path(repo, rel).is_file() else None)
            for rel in targets}
        return emit(result, args, 0)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main(argv=None):
    try:
        return _main(argv)
    except (checkpoint.CheckpointError, scope.ScopeError, OSError, ValueError, KeyError, TypeError,
            AttributeError, IndexError, subprocess.TimeoutExpired) as error:
        reason = str(error).split()[0] if isinstance(error, (checkpoint.CheckpointError, scope.ScopeError)) else "invalid-local-evidence"
        result = {"schemaVersion": SCHEMA, "applied": False, "conflicts": [], "targets": [],
                  "sourceGuard": "rejected", "error": reason}
        from argparse import Namespace
        return emit(result, Namespace(json="--json" in (sys.argv[1:] if argv is None else argv)), 6)


def emit(result, args, code):
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if code == 0:
            word = "CHECK_OK" if result.get("checkOnly") else "APPLIED"
            methods = ",".join("%s:%s" % kv for kv in sorted((result.get("methods") or {}).items()))
            print("%s targets=%s methods=%s" % (word, ",".join(result["targets"]), methods or "-"))
        else:
            print("exit=%d %s" % (code, result.get("error", "conflict")))
            for c in result.get("conflicts", []):
                hunks = " hunks=%s" % c["hunks"] if c.get("hunks") else ""
                print("  conflict %s%s%s %s"
                      % (c["file"], ":%d" % c["line"] if c.get("line") else "", hunks, c["kind"]))
            for s in result.get("staleBase", []):
                print("  STALE_BASE %s" % s["path"])
    return code


if __name__ == "__main__":
    sys.exit(main())
