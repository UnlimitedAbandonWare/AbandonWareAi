#!/usr/bin/env python3
"""Reversible daily maintenance for old documentation backup files on Windows."""

import argparse
import fnmatch
import hashlib
import importlib.util
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from itertools import chain
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import time
from uuid import uuid4

from copy_residue_cleanup import KEEP_NAME_RE, sha256_file
import awx_notebook_source_directive_canary as native_files
from selfimprove.common import _file_identity, _owned_temp


ROOT = Path(__file__).resolve().parents[1]
STATE = "data/agent-handoff/doc-maintenance-20261113/runtime"
CONFIG = "configs/doc-maintenance.json"
KST = timezone(timedelta(hours=9))
BACKUP_NAME = re.compile(r".+(?:\.preimage\.md|\.md\.bak(?:[.-][0-9-]+)?|\.md\.backup)$", re.I)
LOOP_DIR = re.compile(r"loop-\d{8}-\d{6}-[a-z0-9][a-z0-9-]*", re.I)
SENSITIVE = re.compile(r"(?:\.env|secret|token|credential|password|auth|keypair|apikey)", re.I)
PROTECTED = re.compile(r"(?:^\.|agents|skill|instruction|prompt)", re.I)
REFERENCE_DIRS = ("docs", "scripts", "configs", ".agents", ".codex", "data/agent-handoff")
REFERENCE_SUFFIXES = {".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".py", ".ps1", ".bat", ".cmd", ".sh"}
RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{12}")
SCAN_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ARCHIVE_ROOT_RE = re.compile(r"[A-Za-z]:[\\/][^<>\"|?*]+")
SCAN_DIR_DENY = {"main", "app", "src", "build", ".git", "node_modules", ".agents",
                 ".codex", ".windsurf", "data", "backups"}
SCAN_DIR_DENY_EXACT = {"docs/kb", "scripts", "configs", "tools"}
WALK_PRUNE = {"node_modules", "__pycache__", "venv", ".git", ".gradle", "build"}
PACKET = {
    "objective": "Review a synthetic daily documentation maintenance policy for safety.",
    "code": "A local job selects old untracked documentation backup files, requires a clean reference and lease check, and records SHA-256 before a same-volume rename into quarantine.",
    "constraints": ["Review this synthetic policy only. Request no files, tools, credentials or changes."],
    "acceptance": ["Identify one additional edge case for archive and restore verification."],
}
RATE_LIMIT_RECEIPT_RE = re.compile(r"(?:rate.?limit|\b429\b|cooldown|usage.?limit|quota)", re.I)
POLICY_RECEIPT_RE = re.compile(
    r"(?:paid_ultrafast|promotion_expired|exact_swe2_model_evidence|model_catalog|"
    r"unsupported_model|cloud_session|free_window|managed_free_model|catalog_probe)", re.I)


class Blocked(RuntimeError):
    pass


def atomic_json(path, value):
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def config(root):
    path = local_path(root, CONFIG)
    if not plain_stat(path, regular=True):
        raise Blocked("config-not-regular")
    value = json.loads(path.read_text(encoding="utf-8"))
    limits = {"minimumAgeDays": (7, 3650), "maximumFilesPerRun": (1, 50),
              "maximumBytesPerRun": (1, 50 * 1024 * 1024)}
    for key, (low, high) in limits.items():
        number = value.get(key)
        if type(number) is not int or not low <= number <= high:
            raise Blocked("invalid-" + key)
    if type(value.get("enableFreeDevinReview")) is not bool:
        raise Blocked("invalid-enableFreeDevinReview")
    archive_root = value.get("archiveRoot")
    if archive_root is not None and (
            not isinstance(archive_root, str) or not ARCHIVE_ROOT_RE.fullmatch(archive_root)):
        raise Blocked("invalid-archiveRoot")
    scans = value.get("residueScans", [])
    if not isinstance(scans, list) or len(scans) > 16:
        raise Blocked("invalid-residueScans")
    for scan in scans:
        if not isinstance(scan, dict):
            raise Blocked("invalid-residueScan")
        ident = scan.get("id")
        if not isinstance(ident, str) or not SCAN_ID.fullmatch(ident):
            raise Blocked("invalid-residueScan-id")
        directory = scan.get("dir")
        if not isinstance(directory, str) or "\\" in directory:
            raise Blocked("invalid-residueScan-dir")
        parts = () if directory == "." else PurePosixPath(directory).parts
        if (directory != "." and (PurePosixPath(directory).as_posix() != directory or not parts)
                or any(part in ("..", "") or ":" in part or part.endswith((" ", "."))
                       for part in parts)
                or (parts and (parts[0].casefold() in SCAN_DIR_DENY
                               or directory in SCAN_DIR_DENY_EXACT
                               or any(SENSITIVE.search(part) for part in parts)))):
            raise Blocked("residueScan-dir-denied")
        scan["_parts"] = parts
        defaults = {"maxDepth": 4, "minAgeDays": value["minimumAgeDays"], "maxScan": 20000}
        for key, (low, high) in {"maxDepth": (0, 12), "minAgeDays": (1, 3650),
                                 "maxScan": (1, 200000)}.items():
            number = scan.get(key)
            if number is None:
                number = scan[key] = defaults[key]
            if type(number) is not int or not low <= number <= high:
                raise Blocked("invalid-residueScan-" + key)
        names = scan.get("names")
        if names is not None and (not isinstance(names, list) or len(names) > 32
                                  or any(not isinstance(g, str) or not 0 < len(g) <= 64
                                         or any(c in g for c in '<>|"') or "/" in g or "\\" in g
                                         for g in names)):
            raise Blocked("invalid-residueScan-names")
        if type(scan.get("includeZeroByte", False)) is not bool:
            raise Blocked("invalid-residueScan-includeZeroByte")
    value["devinCutoffKst"] = date.fromisoformat(value["devinCutoffKst"])
    return value


def plain_stat(path, *, regular=False):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return None
    if regular and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        return None
    return info


def plain_readable_regular(path):
    """Validate a read-only reference file: must be regular and non-reparse, permitting NTFS hardlinks."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info


def ensure_not_paused(state_dir=None):
    """Abort maintenance planning/moves immediately when operator pause env or PAUSE file is active."""
    if str(os.environ.get("AWX_DOC_MAINTENANCE_PAUSED") or "").strip().lower() in {"1", "true", "yes", "on"}:
        raise Blocked("operator-paused")
    target_dir = Path(state_dir) if state_dir is not None else (ROOT / STATE)
    pause_path = target_dir / "PAUSE"
    try:
        if pause_path.exists() or pause_path.is_symlink():
            raise Blocked("operator-paused")
    except OSError as error:
        raise Blocked("operator-paused") from error


def local_path(root, relative):
    path = PurePosixPath(relative)
    if path.is_absolute() or not path.parts or path.as_posix() != relative:
        raise Blocked("invalid-relative-path")
    current = root
    for part in path.parts:
        if part == ".." or ":" in part or "\\" in part or part.endswith((" ", ".")):
            raise Blocked("invalid-relative-path")
        current /= part
        try:
            if plain_stat(current) is None:
                raise Blocked("linked-path")
        except FileNotFoundError:
            continue
    return current


def candidate_path(relative):
    path = PurePosixPath(relative)
    if any(PROTECTED.search(part) or SENSITIVE.search(part) for part in path.parts):
        return False
    if KEEP_NAME_RE.match(path.name):
        return False
    if not BACKUP_NAME.fullmatch(path.name):
        return False
    return (path.parts[:2] == ("docs", "kb") and len(path.parts) == 3) or (
        len(path.parts) == 3 and path.parts[0] == "backups" and LOOP_DIR.fullmatch(path.parts[1])
    )


def tracked_paths(root):
    git_args = (["ls-files", "-z"], ["ls-tree", "-rz", "--name-only", "HEAD"])
    output = b"".join(subprocess.check_output(
        ["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=30
    ) for args in git_args)
    return {name.decode("utf-8").casefold() for name in output.split(b"\0") if name}


def candidate_files(root):
    kb = local_path(root, "docs/kb")
    backups = local_path(root, "backups")
    directories = [kb] if kb.is_dir() else []
    if backups.is_dir():
        for index, child in enumerate(backups.iterdir(), 1):
            if index > 2000:
                raise Blocked("candidate-directory-limit")
            if LOOP_DIR.fullmatch(child.name) and plain_stat(child) and child.is_dir():
                directories.append(child)
    count = 0
    for directory in directories:
        for path in directory.iterdir():
            count += 1
            if count > 20000:
                raise Blocked("candidate-scan-limit")
            if candidate_path(path.relative_to(root).as_posix()):
                info = plain_stat(path, regular=True)
                if info:
                    yield path, info


def raise_walk_error(error):
    raise error


def reference_files(root, *, onerror=raise_walk_error):
    for path in root.iterdir():
        if path.suffix.lower() in REFERENCE_SUFFIXES and not SENSITIVE.search(path.name):
            yield path
    for rel in REFERENCE_DIRS:
        base = local_path(root, rel)
        if not base.is_dir():
            continue
        # Handoff names are checked at the top level only. Their child trees contain
        # archived data and private run output, not the active instruction corpus.
        if rel == "data/agent-handoff":
            for path in base.iterdir():
                if path.name in {"DOT_MEMORY_PACK.md", "GROK_DOT_CHANNEL.md",
                                 "GROK_INBOX_FOR_DOT.md", "DOT_OUTBOX.md"}:
                    yield path
            continue
        for directory, children, files in os.walk(base, onerror=onerror):
            parent = Path(directory)
            keep = []
            for name in children:
                if SENSITIVE.search(name) or name.casefold() in {"node_modules", "__pycache__", "venv"}:
                    continue
                try:
                    safe = plain_stat(parent / name) is not None
                except FileNotFoundError:
                    safe = False
                if safe:
                    keep.append(name)
            children[:] = keep
            for name in files:
                path = parent / name
                if path.suffix.lower() not in REFERENCE_SUFFIXES:
                    continue
                if SENSITIVE.search(name):
                    continue
                yield path


def referenced(root, candidates, *, onerror=raise_walk_error, denied=None):
    if not candidates:
        return set()
    pending = {path.name.casefold() for path in candidates}
    names = set()
    seen = set()
    total_bytes = 0
    for index, path in enumerate(chain(reference_files(root, onerror=onerror), candidates), 1):
        if index > 20000:
            raise Blocked("reference-file-limit")
        if path in seen:
            continue
        seen.add(path)
        info = plain_readable_regular(path)
        if info is None:
            raise Blocked("reference-path-unsafe")
        total_bytes += info.st_size
        if info.st_size > 8 * 1024 * 1024 or total_bytes > 128 * 1024 * 1024:
            raise Blocked("reference-byte-limit")
        try:
            raw = path.read_bytes()
        except PermissionError as error:
            if denied is None:
                raise Blocked("reference-read-denied") from error
            denied.add(path)
            continue
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
        folded = raw.decode(encoding, errors="replace").casefold()
        found = {name for name in pending if name != path.name.casefold() and name in folded}
        names.update(found)
        pending.difference_update(found)
        if not pending:
            break
    return names


def lease_environment():
    # PowerShell 7's module search path can hide Windows PowerShell 5.1 cmdlets.
    # Let the child rebuild its own defaults; the parent environment is unchanged.
    return {key: value for key, value in os.environ.items() if key.casefold() != "psmodulepath"}


def lease_conflicts(root, paths):
    if not paths:
        return set()
    args = [sys.executable, "-B", str(ROOT / "scripts/agent_scope_lease.py"), "--root", str(root),
            "check", "--strict", "--json"]
    for path in paths:
        args.extend(("--path", path))
    result = subprocess.run(args, capture_output=True, timeout=45, check=False, env=lease_environment())
    if result.returncode not in (0, 7):
        raise Blocked("lease-evidence-unavailable")
    envelope = json.loads(result.stdout)
    evidence = envelope["leaseConflict"]
    if envelope.get("advisories") or envelope.get("allowed") != evidence["allowed"]:
        raise Blocked("ownership-advisory-or-incomplete-evidence")
    conflicts = {path.casefold() for path in evidence["conflictingPaths"]}
    if (evidence["allowed"] != (result.returncode == 0)
            or (result.returncode == 7 and (not conflicts or evidence["reason"] != "source-target-overlap"))):
        raise Blocked("lease-evidence-unavailable")
    return conflicts


@contextmanager
def target_lease(root, state, paths):
    """Use the shared coordinator's atomic target lease, bound to this process."""
    topic = "doc-maint-" + uuid4().hex
    manifest = local_path(state, topic + ".json")
    targets = []
    for relative in paths:
        path = local_path(root, relative)
        if path.exists() and not plain_stat(path, regular=True):
            raise Blocked("unsafe-lease-target")
        targets.append({"path": relative, "sha256": sha256_file(path) if path.exists() else None})
    atomic_json(manifest, {"targets": targets})
    helper = Path(__file__).resolve().parents[1] / "__patch_drop__/source_edit_session.ps1"
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(helper), "-Root", str(root), "-Topic", topic, "-OwnerId", topic, "-Json"]
    receipt = None
    try:
        result = subprocess.run(command + ["-Action", "begin", "-TargetManifest", str(manifest),
                                "-OwnerProcessId", str(os.getpid()), "-TtlMinutes", "5"],
                                capture_output=True, timeout=75, check=False, env=lease_environment())
        for line in result.stdout.decode("utf-8-sig", errors="replace").splitlines():
            if line.startswith("{"):
                candidate = json.loads(line)
                if candidate.get("acquired") is True:
                    receipt = candidate
        if result.returncode or receipt is None:
            raise Blocked("target-lease-not-acquired")
        yield
    finally:
        if receipt is not None:
            result = subprocess.run(command + ["-Action", "end", "-LeaseFingerprint", receipt["fingerprint"]],
                                    capture_output=True, timeout=75, check=False, env=lease_environment())
            if result.returncode:
                raise Blocked("owned-lease-release-unconfirmed")
        manifest.unlink(missing_ok=True)


def plan(root, settings, *, now=None):
    threshold = (time.time() if now is None else now) - settings["minimumAgeDays"] * 86400
    tracked = tracked_paths(root)
    eligible = [(path, info) for path, info in candidate_files(root)
                if info.st_mtime < threshold and path.relative_to(root).as_posix().casefold() not in tracked]
    eligible.sort(key=lambda row: (row[1].st_mtime, row[0]))
    if len(eligible) > 250:
        raise Blocked("eligible-review-limit")
    denied_refs = set()

    def ref_denied(_error):
        denied_refs.add(str(getattr(_error, "filename", "") or _error))

    protected = referenced(root, {path for path, _ in eligible},
                           onerror=ref_denied, denied=denied_refs)
    pending = []
    remaining = settings["maximumBytesPerRun"]
    for path, info in eligible:
        if info.st_size <= remaining and path.name.casefold() not in protected:
            pending.append((path.relative_to(root).as_posix(), path, info))
    selected = []
    for start in range(0, len(pending), 20):
        batch = pending[start:start + 20]
        leases = lease_conflicts(root, [relative for relative, _, _ in batch])
        for relative, path, info in batch:
            if relative.casefold() in leases or info.st_size > remaining:
                continue
            selected.append({"original": relative, "size": info.st_size, "mtimeNs": info.st_mtime_ns,
                             "sha256": sha256_file(path)})
            remaining -= info.st_size
            if len(selected) == settings["maximumFilesPerRun"]:
                return selected
    return selected


def scan_parts(scan):
    parts = scan.get("_parts")
    if parts is None:
        parts = () if scan["dir"] == "." else PurePosixPath(scan["dir"]).parts
    return parts


def residue_name_ok(scan, name, size):
    names = scan.get("names")
    if names is None:
        return True
    if any(fnmatch.fnmatchcase(name.casefold(), pattern.casefold()) for pattern in names):
        return True
    return bool(scan.get("includeZeroByte")) and size == 0


def residue_tail(scan, relative):
    parts = scan_parts(scan)
    tail = PurePosixPath(relative).parts[len(parts):]
    if not tail or (parts == () and len(tail) != 1) or len(tail) - 1 > scan["maxDepth"]:
        return None
    if any(PROTECTED.search(part) or SENSITIVE.search(part) for part in tail):
        return None
    if KEEP_NAME_RE.match(tail[-1]):
        return None
    return tail


def residue_files(root, settings, report, *, now=None):
    threshold = (time.time() if now is None else now)
    for scan in settings.get("residueScans") or []:
        stat = report[scan["id"]] = {"scanned": 0, "matched": 0, "truncated": False}
        base = root if scan_parts(scan) == () else local_path(root, scan["dir"])
        if not base.is_dir():
            continue
        cutoff = threshold - scan["minAgeDays"] * 86400

        def emit(path):
            stat["scanned"] += 1
            if stat["scanned"] > scan["maxScan"]:
                stat["truncated"] = True
                return None
            try:
                info = plain_stat(path, regular=True)
            except FileNotFoundError:
                stat["vanished"] = stat.get("vanished", 0) + 1
                return None
            if info is None or info.st_mtime >= cutoff:
                return None
            relative = path.relative_to(root).as_posix()
            if residue_tail(scan, relative) is None or not residue_name_ok(scan, path.name, info.st_size):
                return None
            stat["matched"] += 1
            return scan["id"], relative, path, info

        if scan["maxDepth"] == 0:
            try:
                children_iter = list(base.iterdir())
            except OSError:
                children_iter = []
                stat["denied"] = stat.get("denied", 0) + 1
            for path in children_iter:
                if path.is_dir():
                    continue
                row = emit(path)
                if row:
                    yield row
                if stat["truncated"]:
                    break
            continue

        def denied(_error, _stat=stat):
            _stat["denied"] = _stat.get("denied", 0) + 1

        stop = False
        for directory, children, files in os.walk(base, onerror=denied):
            parent = Path(directory)
            depth = len(parent.relative_to(base).parts)
            keep = []
            for name in children:
                if depth >= scan["maxDepth"] or SENSITIVE.search(name) or name.casefold() in WALK_PRUNE:
                    continue
                try:
                    safe = plain_stat(parent / name) is not None
                except FileNotFoundError:
                    safe = False
                    stat["vanished"] = stat.get("vanished", 0) + 1
                if safe:
                    keep.append(name)
            children[:] = keep
            for name in files:
                row = emit(parent / name)
                if row:
                    yield row
                if stat["truncated"]:
                    stop = True
                    break
            if stop:
                break


def residue_class_ok(settings, relative, class_id):
    scan = next((s for s in settings.get("residueScans") or [] if s["id"] == class_id), None)
    return scan is not None and residue_tail(scan, relative) is not None


def plan_residue(root, settings, *, spent_files=0, spent_bytes=0, check_leases=True, now=None):
    if not settings.get("residueScans"):
        return [], {"classes": {}, "eligible": 0}
    report = {}
    candidates = list(residue_files(root, settings, report, now=now))
    tracked = tracked_paths(root)
    eligible = [row for row in candidates if row[1].casefold() not in tracked and row[2].is_file()]
    eligible.sort(key=lambda row: (row[3].st_mtime, row[1]))
    if len(eligible) > 5000:
        eligible = eligible[:5000]
        for stat in report.values():
            stat["truncated"] = True
    denied_refs = set()

    def ref_denied(_error):
        denied_refs.add(str(getattr(_error, "filename", "") or _error))

    protected = referenced(root, {path for _, _, path, _ in eligible},
                           onerror=ref_denied, denied=denied_refs)
    report["referenceDenied"] = len(denied_refs)
    limit = settings["maximumFilesPerRun"] - spent_files
    remaining = settings["maximumBytesPerRun"] - spent_bytes
    pending = [(sid, rel, path, info) for sid, rel, path, info in eligible
               if info.st_size <= remaining and path.name.casefold() not in protected]
    selected = []
    for start in range(0, len(pending), 20):
        batch = pending[start:start + 20]
        leases = lease_conflicts(root, [rel for _, rel, _, _ in batch]) if check_leases else set()
        for sid, rel, path, info in batch:
            if len(selected) == limit:
                return selected, {"classes": report, "eligible": len(eligible)}
            if rel.casefold() in leases or info.st_size > remaining:
                continue
            selected.append({"original": rel, "size": info.st_size, "mtimeNs": info.st_mtime_ns,
                             "sha256": sha256_file(path), "class": sid})
            remaining -= info.st_size
    return selected, {"classes": report, "eligible": len(eligible)}


@contextmanager
def directory_scope(root, directory, *, exclusive=False):
    """Create/open directories relative to pinned handles, never through a junction."""
    relative = directory.relative_to(root).as_posix()
    local_path(root, relative)
    pins = []
    try:
        pins.extend(native_files._open_pinned_directory(root, writable_parent=True))
        parts = PurePosixPath(relative).parts
        for index, part in enumerate(parts):
            disposition = native_files._FILE_CREATE if exclusive and index == len(parts) - 1 else 3
            pins.append(native_files._nt_create(
                pins[-1], part, native_files._DIR_PARENT_ACCESS, disposition,
                native_files._FILE_DIRECTORY_FILE | native_files._FILE_OPEN_REPARSE_POINT
                | native_files._FILE_SYNCHRONOUS_IO_NONALERT, directory=True))
        yield
    except native_files.CanaryError as error:
        raise Blocked("unsafe-directory-path") from error
    finally:
        native_files._close_pins(pins)


@contextmanager
def run_lock(state):
    import msvcrt

    with directory_scope(ROOT, state):
        lock = local_path(state, "maintenance.lock")
        if lock.exists() and not plain_stat(lock, regular=True):
            raise Blocked("unsafe-lock")
        with lock.open("a+b") as stream:
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise Blocked("maintenance-already-running") from error
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def matches(path, entry, check_mtime=False):
    try:
        info = plain_stat(path, regular=True)
    except FileNotFoundError:
        return False
    return bool(info and info.st_size == entry["size"]
                and (not check_mtime or info.st_mtime_ns == entry["mtimeNs"])
                and sha256_file(path) == entry["sha256"])


def move_file(root, source, destination, entry, *, check_mtime=False):
    """Pin both directory chains and rename the exclusively held original object."""
    pins = []
    try:
        source = local_path(root, source.relative_to(root).as_posix())
        destination = local_path(root, destination.relative_to(root).as_posix())
        pins.extend(native_files._open_pinned_directory(source.parent))
        destination_pins = native_files._open_pinned_directory(destination.parent, writable_parent=True)
        pins.extend(destination_pins)
        with _owned_temp(source, _file_identity(source.stat())) as held:
            if held is None:
                raise Blocked("source-object-in-use")
            _, handle, descriptor = held
            info = os.fstat(descriptor)
            if (info.st_nlink != 1 or info.st_size != entry["size"]
                    or (check_mtime and info.st_mtime_ns != entry["mtimeNs"])):
                raise Blocked("source-object-changed")
            digest = hashlib.sha256()
            while chunk := os.read(descriptor, 1024 * 1024):
                digest.update(chunk)
            if digest.hexdigest() != entry["sha256"]:
                raise Blocked("source-object-changed")
            native_files._windows_rename_no_replace(handle, destination_pins[-1], destination.name)
    except native_files.CanaryError as error:
        raise Blocked("unsafe-move-path") from error
    finally:
        native_files._close_pins(pins)


def quarantine(root, state, entries):
    if not entries:
        return None
    ensure_not_paused(state)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:12]
    run = local_path(state, "quarantine/" + run_id)

    def ref_denied(_error):
        pass

    protected = referenced(root, {local_path(root, entry["original"]) for entry in entries},
                           onerror=ref_denied, denied=set())
    tracked = tracked_paths(root)
    with directory_scope(root, run, exclusive=True):
        atomic_json(run / "manifest.json", {"schemaVersion": 1, "runId": run_id, "entries": entries})
        progress = {"status": "applying", "executor": "python", "archiveId": run_id, "count": 0}
        atomic_json(local_path(state, "last-run.json"), progress)
        for entry in entries:
            ensure_not_paused(state)
            relative = entry["original"]
            if not candidate_path(relative):
                raise Blocked("invalid-candidate-path")
            source = local_path(root, relative)
            archived = local_path(run, "files/" + relative)
            if (source.name.casefold() in protected or relative.casefold() in tracked
                    or lease_conflicts(root, [relative])
                    or not matches(source, entry, check_mtime=True)):
                raise Blocked("candidate-changed-after-plan")
            with directory_scope(root, archived.parent):
                targets = [relative, archived.relative_to(root).as_posix()]
                with target_lease(root, state, targets):
                    move_file(root, source, archived, entry, check_mtime=True)
                    if not matches(archived, entry):
                        raise Blocked("archive-integrity-failure")
                    progress["count"] += 1
                    atomic_json(local_path(state, "last-run.json"), progress)
    return run_id


def restore(root, state, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise Blocked("invalid-run-id")
    run = local_path(state, "quarantine/" + run_id)
    manifest_path = local_path(run, "manifest.json")
    if not plain_stat(manifest_path, regular=True):
        raise Blocked("manifest-not-regular")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["entries"]
    if (manifest["schemaVersion"] != 1 or manifest["runId"] != run_id
            or not isinstance(entries, list) or not 1 <= len(entries) <= 50):
        raise Blocked("invalid-manifest")
    tracked = tracked_paths(root)
    restored = 0
    for entry in entries:
        relative = entry["original"]
        if not candidate_path(relative):
            raise Blocked("invalid-manifest-path")
        destination = local_path(root, relative)
        archived = local_path(run, "files/" + relative)
        if not archived.exists() and matches(destination, entry):
            continue  # Already restored, or interrupted before the archive move.
        if destination.exists() or relative.casefold() in tracked or lease_conflicts(root, [relative]):
            raise Blocked("restore-destination-in-use")
        if not matches(archived, entry):
            raise Blocked("restore-integrity-failure")
        with directory_scope(root, destination.parent):
            targets = [relative, archived.relative_to(root).as_posix()]
            with target_lease(root, state, targets):
                move_file(root, archived, destination, entry)
                if not matches(destination, entry):
                    raise Blocked("restored-integrity-failure")
        restored += 1
    return restored


def archive_root_path(root, settings):
    raw = settings.get("archiveRoot")
    if not raw:
        return None
    base = Path(raw)
    try:
        resolved = base.resolve()
    except (OSError, RuntimeError) as error:
        raise Blocked("archive-root-unavailable") from error
    if resolved != base.absolute() or not base.is_absolute():
        raise Blocked("unsafe-archive-root")
    if not Path(base.anchor).exists():
        raise Blocked("archive-root-unavailable")
    try:
        resolved.relative_to(root)
        raise Blocked("archive-root-inside-root")
    except ValueError:
        pass
    return resolved


def copy_verified(source, dest, entry):
    """Copy source onto dest through a same-dir temp; sha/size verified both ways."""
    tmp = dest.with_name("." + dest.name + "-" + uuid4().hex + ".tmp")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as src, tmp.open("xb") as out:
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != entry["sha256"]:
            raise Blocked("source-object-changed")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    info = plain_stat(dest, regular=True)
    if info is None or info.st_size != entry["size"] or sha256_file(dest) != entry["sha256"]:
        raise Blocked("archive-integrity-failure")


def archive_residue(root, state, settings, entries):
    if not entries:
        return None
    ensure_not_paused(state)
    archive_root = archive_root_path(root, settings)
    if archive_root is None:
        raise Blocked("archive-root-unconfigured")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:12]
    run = archive_root / run_id
    files_root = run / "files"
    manifest_path = run / "manifest.json"

    def ref_denied(_error):
        pass

    protected = referenced(root, {local_path(root, entry["original"]) for entry in entries},
                           onerror=ref_denied, denied=set())
    tracked = tracked_paths(root)
    if run.exists() or run.is_symlink():
        raise Blocked("archive-run-collision")
    files_root.mkdir(parents=True)
    if files_root.resolve() != files_root.absolute():
        raise Blocked("unsafe-archive-root")
    receipt_path = local_path(state, "last-run.json")
    try:
        progress = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        progress = {}
    if not isinstance(progress, dict):
        progress = {}
    progress.update({"status": "archiving-residue", "executor": "python",
                     "residueArchiveId": run_id, "residueCount": 0})
    atomic_json(receipt_path, progress)
    manifest = {"schemaVersion": 1, "kind": "residue-archive", "runId": run_id, "entries": []}
    atomic_json(manifest_path, manifest)
    for entry in entries:
        ensure_not_paused(state)
        relative = entry["original"]
        if not residue_class_ok(settings, relative, entry["class"]):
            raise Blocked("invalid-candidate-path")
        source = local_path(root, relative)
        dest = files_root.joinpath(*PurePosixPath(relative).parts)
        if (source.name.casefold() in protected or relative.casefold() in tracked
                or lease_conflicts(root, [relative])
                or not matches(source, entry, check_mtime=True)):
            raise Blocked("candidate-changed-after-plan")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            dest.parent.resolve().relative_to(files_root.resolve())
        except ValueError:
            raise Blocked("unsafe-move-path")
        with target_lease(root, state, [relative]):
            copy_verified(source, dest, entry)
            if not matches(source, entry, check_mtime=True):
                dest.unlink()
                raise Blocked("candidate-changed-during-copy")
            source.unlink()
            if source.exists():
                raise Blocked("archive-source-removal-failed")
        manifest["entries"].append({"repoRelativePath": relative, "archivedTo": dest.as_posix(),
                                    "bytes": entry["size"], "sha256": entry["sha256"],
                                    "sha256VerifiedAfterMove": True, "class": entry["class"],
                                    "mtimeNs": entry["mtimeNs"]})
        atomic_json(manifest_path, manifest)
        progress["residueCount"] += 1
        atomic_json(receipt_path, progress)
    return run_id


def restore_archive(root, state, settings, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise Blocked("invalid-run-id")
    archive_root = archive_root_path(root, settings)
    if archive_root is None:
        raise Blocked("archive-root-unconfigured")
    run = archive_root / run_id
    files_root = run / "files"
    manifest_path = run / "manifest.json"
    if not plain_stat(manifest_path, regular=True):
        raise Blocked("manifest-not-regular")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["entries"]
    if (manifest["schemaVersion"] != 1 or manifest["runId"] != run_id
            or manifest.get("kind") != "residue-archive"
            or not isinstance(entries, list) or len(entries) > 50):
        raise Blocked("invalid-manifest")
    tracked = tracked_paths(root)
    restored = 0
    for entry in entries:
        relative = entry["repoRelativePath"]
        shape = {"size": entry["bytes"], "sha256": entry["sha256"]}
        expected = files_root.joinpath(*PurePosixPath(relative).parts).as_posix()
        if (not residue_class_ok(settings, relative, entry["class"])
                or entry["archivedTo"] != expected):
            raise Blocked("invalid-manifest-path")
        destination = local_path(root, relative)
        archived = Path(entry["archivedTo"])
        if not archived.exists() and matches(destination, shape):
            continue  # Already restored, or interrupted before the archive move.
        if destination.exists() or relative.casefold() in tracked or lease_conflicts(root, [relative]):
            raise Blocked("restore-destination-in-use")
        if not matches(archived, shape):
            raise Blocked("restore-integrity-failure")
        with directory_scope(root, destination.parent):
            with target_lease(root, state, [relative]):
                copy_verified(archived, destination, shape)
                if not matches(destination, shape):
                    raise Blocked("restored-integrity-failure")
                archived.unlink()
        restored += 1
    return restored


def _parse_utc_instant(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


def _load_swe21_policy_module(path):
    spec = importlib.util.spec_from_file_location("doc_maintenance_managed_swe21_policy", str(path))
    if spec is None or spec.loader is None:
        raise Blocked("managed-policy-loader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _managed_free_model_admission(disp_dir):
    policy_path = disp_dir / "swe21_policy.py"
    if not policy_path.is_file():
        return {"managed": False, "ok": True, "model": "swe-2-1-max", "reason": "unmanaged-default"}
    if not plain_stat(policy_path, regular=True):
        return {"managed": True, "ok": False, "reason": "unsafe-policy-file"}
    try:
        module = _load_swe21_policy_module(policy_path)
        policy = module.load_managed_policy()
        model = policy.get("model") if isinstance(policy, dict) else None
        admission = module.check_model_admission(model, write_alert=False)
    except Exception:
        return {"managed": True, "ok": False, "reason": "policy-probe-error"}
    if not isinstance(admission, dict):
        return {"managed": True, "ok": False, "reason": "policy-interface-invalid"}
    reason = str(admission.get("reason") or "policy-denied")
    if admission.get("ok") is not True:
        return {"managed": True, "ok": False, "reason": reason}
    requested = admission.get("requestedModel")
    allowed = getattr(module, "ALLOWED_MANAGED_MODELS", ())
    if (not isinstance(model, str) or not model.strip()
            or not isinstance(requested, str) or requested != model.strip()
            or requested not in allowed
            or admission.get("isFree") is not True
            or admission.get("costTier") != "Free"
            or admission.get("cloudSession") is not False
            or admission.get("paidFallbackBlocked") is not True
            or admission.get("requiresPolicyRecheck") is not False):
        return {"managed": True, "ok": False, "reason": "managed-free-model-unverified"}
    return {"managed": True, "ok": True, "model": requested, "reason": reason}


def _cooldown_entry_state(entry, now, scope):
    if entry is None:
        return "clear", None
    if not isinstance(entry, dict):
        return "unverified", "invalid-" + scope + "-record"
    stamp = entry.get("cooldownUntilUtc")
    if stamp in (None, ""):
        if entry.get("active") is True:
            return "cooldown", scope + "-active-without-deadline"
        return "clear", None
    due = _parse_utc_instant(stamp)
    if due is None:
        return "unverified", "invalid-" + scope + "-deadline"
    if due > now:
        return "cooldown", scope + "-cooldown"
    if str(entry.get("recoveredUntilUtc") or "") == str(stamp):
        return "clear", None
    return "recovery", scope + "-recovery-unconfirmed"


def _devin_rate_limit_gate(disp_dir, model, *, required):
    path = disp_dir / "ratelimit-cooldown.json"
    if not path.is_file():
        if required:
            return {"state": "unverified", "reason": "snapshot-unavailable"}
        return {"state": "clear", "reason": "snapshot-unmanaged"}
    if not plain_stat(path, regular=True):
        return {"state": "unverified", "reason": "unsafe-snapshot-file"}
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {"state": "unverified", "reason": "snapshot-unreadable"}
    if not isinstance(snapshot, dict) or snapshot.get("scopeVersion") != 1:
        return {"state": "unverified", "reason": "unsupported-snapshot"}
    if snapshot.get("stateUnconfirmed"):
        return {"state": "unverified", "reason": "state-unconfirmed"}
    if snapshot.get("authHold"):
        return {"state": "auth", "reason": "auth-hold"}
    now = datetime.now(timezone.utc)
    legacy_check = _cooldown_entry_state(snapshot, now, "legacy")
    if "account" in snapshot:
        if snapshot.get("account") is None:
            return {"state": "unverified", "reason": "invalid-account-record"}
        checks = [_cooldown_entry_state(snapshot.get("account"), now, "account")]
        if legacy_check[0] in ("cooldown", "unverified"):
            checks.append(legacy_check)
    else:
        checks = [legacy_check]
    models = snapshot.get("models")
    if models is not None and not isinstance(models, dict):
        return {"state": "unverified", "reason": "invalid-model-records"}
    if isinstance(models, dict):
        checks.append(_cooldown_entry_state(models.get(model), now, "model"))
    for state, reason in checks:
        if state == "unverified":
            return {"state": "unverified", "reason": reason}
    for state, reason in checks:
        if state == "cooldown":
            return {"state": "cooldown", "reason": reason}
    recovery = snapshot.get("recovery")
    if recovery is not None and not isinstance(recovery, dict):
        return {"state": "unverified", "reason": "invalid-recovery-record"}
    probe_pending = isinstance(recovery, dict) and bool(recovery.get("probePending"))
    for state, reason in checks:
        if state == "recovery":
            return {"state": "recovery", "reason": reason}
    if probe_pending:
        return {"state": "recovery", "reason": "recovery-probe-pending"}
    return {"state": "clear", "reason": "clear"}


def _cooldown_block_route(cooldown):
    if cooldown["state"] in ("cooldown", "recovery"):
        return "python-local-rate-limit-cooldown", False
    if cooldown["state"] == "auth":
        return "python-local-auth-hold", True
    return "python-local-rate-limit-unverified", True


def _safe_latch_reason(value):
    text = re.sub(r"[^A-Za-z0-9_.:-]+", "-", str(value or ""))[:96].strip("-")
    return text or "unspecified"


def _write_review_latch(path, today, route, reason):
    atomic_json(path, {"status": "pending-or-failed", "kstDate": today.isoformat(),
                       "route": route, "reason": _safe_latch_reason(reason)})


def _review_failure_classification(receipt, review_model):
    reason = str(receipt.get("reason") or "") if isinstance(receipt, dict) else ""
    if RATE_LIMIT_RECEIPT_RE.search(reason):
        return "python-local-rate-limit-cooldown", reason or "rate-limit"
    if POLICY_RECEIPT_RE.search(reason):
        return "python-local-free-window-blocked", reason
    if (isinstance(receipt, dict) and receipt.get("status") == "response_verified"
            and (receipt.get("modelId") != review_model
                 or receipt.get("catalogCostTier") != "Free"
                 or receipt.get("cloudAllowed") is not False)):
        return "python-local-free-window-blocked", "receipt-free-policy-mismatch"
    return "python-local-review-failed", reason or "review-evidence-needed"


def devin_route(state, settings, *, offline, today=None, bridge=None, invoke=subprocess.run):
    today = today or datetime.now(KST).date()
    if offline or not settings["enableFreeDevinReview"]:
        return "python-local-offline"
    if today >= settings["devinCutoffKst"]:
        return "python-local-cutoff"
    bridge = bridge or Path.home() / ".codex/skills/devin-research-delegation/scripts/devin_cli.py"
    if not bridge.is_file() or not plain_stat(bridge, regular=True):
        return "python-local-missing-bridge"
    latch = local_path(state, "devin-review-state.json")
    if latch.exists():
        if not plain_stat(latch, regular=True):
            raise Blocked("unsafe-devin-state")
        previous = json.loads(latch.read_text(encoding="utf-8"))
        if previous["status"] != "verified":
            return "python-local-review-paused"
        if previous["kstDate"] == today.isoformat():
            return "python-local-reviewed-today"
    disp_dir = Path.home() / "grokbot-tools" / "devin-dispatch"
    preliminary = _devin_rate_limit_gate(disp_dir, None, required=False)
    if preliminary["state"] != "clear":
        route, terminal = _cooldown_block_route(preliminary)
        if terminal:
            _write_review_latch(latch, today, route, preliminary["reason"])
        return route
    admission = _managed_free_model_admission(disp_dir)
    if not admission["ok"]:
        _write_review_latch(latch, today, "python-local-free-window-blocked", admission["reason"])
        return "python-local-free-window-blocked"
    review_model = admission["model"]
    cooldown = _devin_rate_limit_gate(disp_dir, review_model, required=admission["managed"])
    if cooldown["state"] != "clear":
        route, terminal = _cooldown_block_route(cooldown)
        if terminal:
            _write_review_latch(latch, today, route, cooldown["reason"])
        return route
    packet = local_path(state, "public-devin-review.json")
    atomic_json(packet, PACKET)
    _write_review_latch(latch, today, "python-local-review-failed", "invoke-started")
    try:
        result = invoke([sys.executable, "-B", str(bridge), "review", "--execute",
                         "--model", review_model, "--packet", str(packet), "--timeout", "45",
                         "--reason", "code_analysis", "--run-id", uuid4().hex],
                        capture_output=True, timeout=95, check=False)
        receipt = json.loads(result.stdout)
    except Exception as error:
        _write_review_latch(latch, today, "python-local-review-failed",
                            "bridge-" + type(error).__name__)
        return "python-local-review-failed"
    if (result.returncode != 0 or not isinstance(receipt, dict) or receipt.get("status") != "response_verified"
            or receipt.get("modelId") != review_model
            or type(receipt.get("generationRequests")) is not int or receipt.get("generationRequests") != 1
            or receipt.get("catalogCostTier") != "Free" or receipt.get("cloudAllowed") is not False):
        route, reason = _review_failure_classification(receipt, review_model)
        if (route == "python-local-review-failed" and isinstance(receipt, dict)
                and receipt.get("status") == "response_verified"
                and (type(receipt.get("generationRequests")) is not int
                     or receipt.get("generationRequests") != 1)):
            reason = "generation-request-count"
        _write_review_latch(latch, today, route, reason)
        return route
    atomic_json(latch, {"status": "verified", "kstDate": today.isoformat()})
    return "free-devin-reviewed-python-local"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--restore", metavar="RUN_ID")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    try:
        settings = config(ROOT)
        if not args.restore:
            ensure_not_paused(ROOT / STATE)
        if not args.apply and not args.restore:
            residue, residue_rep = plan_residue(ROOT, settings, check_leases=False)
            print(json.dumps({"status": "dry-run", "count": len(plan(ROOT, settings)), "writes": 0,
                              "residueCount": len(residue),
                              "residueEligible": residue_rep["eligible"],
                              "residueBytes": sum(e["size"] for e in residue),
                              "residueClasses": residue_rep["classes"],
                              "residueLeaseCheck": "deferred-to-apply"}))
            return 0
        if os.name != "nt":
            raise Blocked("windows-required-for-non-overwriting-rename")
        state = local_path(ROOT, STATE)
        with run_lock(state):
            if args.restore:
                run_id_arg = args.restore
                use_archive = (RUN_ID.fullmatch(run_id_arg) is not None
                               and not local_path(state, "quarantine/" + run_id_arg
                                                  + "/manifest.json").is_file())
                if use_archive:
                    count = restore_archive(ROOT, state, settings, run_id_arg)
                else:
                    count = restore(ROOT, state, run_id_arg)
                print(json.dumps({"status": "restored", "count": count}))
                return 0
            receipt_path = local_path(state, "last-run.json")
            atomic_json(receipt_path, {"status": "planning", "executor": "python", "archiveId": None, "count": 0})
            try:
                entries = plan(ROOT, settings)
                run_id = quarantine(ROOT, state, entries)
                residue_entries, residue_rep = plan_residue(
                    ROOT, settings, spent_files=len(entries),
                    spent_bytes=sum(e["size"] for e in entries))
                residue_run = archive_residue(ROOT, state, settings, residue_entries)
                route = ("python-local-no-candidates" if not entries and not residue_entries
                         else devin_route(state, settings, offline=args.offline))
                receipt = {"status": "applied" if entries or residue_entries else "noop",
                           "executor": "python", "count": len(entries), "archiveId": run_id,
                           "route": route, "residueCount": len(residue_entries),
                           "residueArchiveId": residue_run, "residue": residue_rep}
            except (Blocked, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                progress = json.loads(receipt_path.read_text(encoding="utf-8"))
                progress.update(status="blocked", kstTime=datetime.now(KST).isoformat(),
                                reason=str(error) if isinstance(error, Blocked) else type(error).__name__)
                atomic_json(receipt_path, progress)
                raise
            receipt["kstTime"] = datetime.now(KST).isoformat()
            atomic_json(receipt_path, receipt)
            print(json.dumps(receipt))
            return 0
    except Blocked as error:
        print(json.dumps({"status": "blocked", "reason": str(error)}), file=sys.stderr)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "blocked", "reason": type(error).__name__}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
