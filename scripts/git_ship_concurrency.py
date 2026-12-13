#!/usr/bin/env python3
"""Concurrency helpers for selected-path git-ship commits.

The module keeps scanning in a temporary GIT_INDEX_FILE, serializes ship and
daily autocommit lanes, joins source-lease and central-claim ownership data,
and publishes selected index entries without disturbing foreign staging.
"""
from __future__ import annotations

from datetime import datetime, timezone
import errno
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
MAIN_LOCK_REL = "var/git-ship-main/main.lock"
LOCK_PATHS = (SHIP_LOCK_REL, DAILY_LOCK_REL)
_PROCESS_ACTIVE_LOCKS: dict[tuple[str, str], int] = {}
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

    def __init__(self, message="", *, lock_path=None, category=None, diagnostics=None):
        super().__init__(message)
        self.lock_path = lock_path
        self.category = category
        self.diagnostics = diagnostics


class GitConcurrencyError(Exception):
    """Bounded concurrency-helper failure with a public reason code."""

    def __init__(self, reason: str, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def _lock_root_key(root: Path) -> str:
    return os.path.normcase(str(root))


def _assert_regular_lock_target(path: Path) -> None:
    if os.path.lexists(path) and (_has_reparse_bit(path) or not path.is_file()):
        raise PermissionError(f"linked-or-unsafe-lock-path:{path}")


def _open_windows_fd(path, access, sharing, disposition, flags, *, follow_reparse=False):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create_file.restype = wintypes.HANDLE
    set_handle_information = kernel32.SetHandleInformation
    set_handle_information.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    set_handle_information.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    attrs = 0x80 if follow_reparse else (0x80 | 0x00200000)
    handle = create_file(str(path), access, sharing, None, disposition, attrs, None)
    if handle in (None, 0, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not set_handle_information(handle, 1, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return msvcrt.open_osfhandle(handle, flags | getattr(os, "O_NOINHERIT", 0))
    except (OSError, ValueError):
        close_handle(handle)
        raise


def _fdopen_noninheritable(fd, mode):
    try:
        os.set_inheritable(fd, False)
        return os.fdopen(fd, mode)
    except (OSError, ValueError):
        os.close(fd)
        raise


def _open_lock_file(path: Path):
    _assert_regular_lock_target(path)
    if os.name == "nt":
        # FILE_SHARE_READ keeps the PowerShell FileShare.None writer excluded.
        fd = _open_windows_fd(path, 0x80000000 | 0x40000000, 0x00000001, 4, os.O_RDWR)
        if _has_reparse_bit(path):
            os.close(fd)
            raise PermissionError(f"linked-or-unsafe-lock-path:{path}")
    else:
        open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(path, open_flags, 0o666)
    return _fdopen_noninheritable(fd, "r+b")


def _lock_one_byte(handle) -> None:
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


def owner_sidecar_path(lock_path: Path) -> Path:
    return Path(f"{lock_path}.owner.json")


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def replace_metadata(temporary: Path, target: Path) -> None:
    """Publish an atomic snapshot, allowing brief read handles to drain on Windows."""
    deadline = time.monotonic() + 0.2
    while True:
        try:
            os.replace(temporary, target)
            return
        except OSError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _atomic_owner_write(path, owner):
    sidecar = owner_sidecar_path(path)
    _assert_regular_lock_target(sidecar)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         prefix=sidecar.name + ".", dir=path.parent) as handle:
            temporary = Path(handle.name)
            json.dump(owner, handle, separators=(",", ":"))
        replace_metadata(temporary, sidecar)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_owner(path, handle=None):
    sidecar = owner_sidecar_path(path)
    try:
        if os.path.lexists(sidecar) and (_has_reparse_bit(sidecar) or not sidecar.is_file()):
            return {}
        if os.name == "nt":
            # Permit other readers and the native scheduler's metadata operations.
            fd = _open_windows_fd(sidecar, 0x80000000, 7, 3, os.O_RDONLY)
            with _fdopen_noninheritable(fd, "rb") as reader:
                owner = json.load(reader)
        else:
            owner = json.loads(sidecar.read_bytes())
        return owner if isinstance(owner, dict) else {}
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return {}
    try:
        _assert_regular_lock_target(path)
        if handle is None:
            if os.name == "nt":
                fd = _open_windows_fd(path, 0x80000000, 7, 3, os.O_RDONLY)
            else:
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with _fdopen_noninheritable(fd, "rb") as reader:
                owner = json.load(reader)
        else:
            handle.seek(0)
            owner = json.loads(handle.read())
        return owner if isinstance(owner, dict) else {}
    except (OSError, ValueError):
        return {}


def _positive_int(value):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def _owner_state(owner):
    pid = _positive_int(owner.get("pid"))
    if (pid is None or owner.get("releasedAtUtc") is not None
            or (owner.get("hostHash") and owner["hostHash"] != _machine_host_hash())):
        return "unknown"
    state, start = _pid_state(pid)
    recorded = _positive_int(owner.get("pidStart"))
    if state == "exited" or (state == "alive" and recorded and start and recorded != start):
        return "dead"
    if state != "alive":
        return "unknown"
    if (recorded and start == recorded) or (os.name != "nt" and recorded is None and start is None):
        return "alive"
    try:
        acquired = datetime.fromisoformat(owner["acquiredAtUtc"].replace("Z", "+00:00"))
        if 0 <= (datetime.now(timezone.utc) - acquired).total_seconds() <= 2:
            return "alive"
    except (KeyError, AttributeError, TypeError, ValueError):
        pass
    return "unknown"


def _lock_diagnostics(rel, owner, *, contended=False, contended_s=0.0, waited_s=0.0, category=None):
    pid = _positive_int(owner.get("pid"))
    if category is None:
        state = _owner_state(owner)
        if contended:
            if state == "alive" and pid != os.getpid():
                category = "active_owner"
            elif state == "dead" and contended_s >= 3.0:
                category = "lingering_child_handle"
            else:
                category = "sharing_violation"
        elif state == "dead" and pid != os.getpid():
            category = "orphan_lock"
    return {"lockPath": rel, "category": category, "ownerPid": pid,
            "ownerStage": owner.get("stage"), "ownerAcquiredAtUtc": owner.get("acquiredAtUtc"),
            "waitedSeconds": round(waited_s, 3)}


def _permission_denied(exc, *, locking=False):
    winerror = getattr(exc, "winerror", None)
    if winerror in (32, 33):
        return False
    if winerror == 5 or isinstance(exc, IsADirectoryError):
        return True
    # msvcrt.locking can report contention as EACCES without a Win32 code.
    return isinstance(exc, PermissionError) and (os.name != "nt" or not locking)


def _try_lock(path):
    try:
        handle = _open_lock_file(path)
    except OSError as exc:
        if _permission_denied(exc):
            return None, "permission_denied"
        if getattr(exc, "winerror", None) in (32, 33):
            return None, "sharing_violation"
        raise
    try:
        _lock_one_byte(handle)
    except OSError as exc:
        handle.close()
        if _permission_denied(exc, locking=True):
            return None, "permission_denied"
        if (getattr(exc, "winerror", None) in (None, 32, 33)
                and getattr(exc, "errno", None) in (None, errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK)):
            return None, "sharing_violation"
        raise
    return handle, None


def inspect_lock_state(root, rel):
    """Probe the OS lock and report owner metadata without changing it."""
    root = Path(root).resolve()
    path = root / rel
    if _PROCESS_ACTIVE_LOCKS.get((_lock_root_key(root), rel)) == os.getpid():
        return _lock_diagnostics(rel, {**_read_owner(path), "pid": os.getpid()},
                                 category="same_process_duplicate")
    try:
        exists = path.exists()
    except OSError as exc:
        if not _permission_denied(exc):
            raise
        return _lock_diagnostics(rel, _read_owner(path), category="permission_denied")
    if not exists:
        return _lock_diagnostics(rel, {}, category=None)
    handle, failure = _try_lock(path)
    try:
        return _lock_diagnostics(rel, _read_owner(path, handle),
                                 contended=failure == "sharing_violation",
                                 category="permission_denied" if failure == "permission_denied" else None)
    finally:
        if handle is not None:
            _unlock_one_byte(handle)
            handle.close()


def inspect_locks(root, *, lock_paths=None):
    """Return diagnostics for the first lock that currently blocks acquisition."""
    fallback = {}
    targets = tuple(str(p).replace("\\", "/") for p in (lock_paths or LOCK_PATHS))
    for rel in targets:
        diag = inspect_lock_state(root, rel)
        if diag["category"] not in (None, "orphan_lock"):
            return diag
        if not fallback or (fallback["category"] is None and diag["category"] == "orphan_lock"):
            fallback = diag
    return fallback


class ShipLock:
    """Cross-process mutex covering ship, daily, or branch-scoped lock paths."""

    def __init__(self, root, timeout_s: float = 30.0, *, lock_paths=None):
        self.root = Path(root).resolve()
        self.timeout_s = max(0.0, float(timeout_s))
        self.lock_paths = tuple(str(p).replace("\\", "/") for p in (lock_paths or LOCK_PATHS))
        self.paths = tuple(self.root / rel for rel in self.lock_paths)
        self.handles = []
        self.acquired = False
        self._acquiring = False
        self._owners = {}
        self.waited_s = 0.0
        self.recovered_orphans = []
        self.stage = "lock"
        self.wait_report_interval_s = 5.0
        self.on_wait = None
        self.mode = "one-click"
        self.agent = "git-ship-easy"
        self.command = None

    def configure(self, *, on_wait=None, wait_report_interval_s: float = 5.0,
                  stage: str = "lock", mode: str = "one-click", agent: str = "git-ship-easy",
                  command: str | None = None):
        self.on_wait = on_wait
        self.wait_report_interval_s = max(0.0, float(wait_report_interval_s))
        self.stage, self.mode, self.agent, self.command = stage, mode, agent, command
        return self

    def _write_owner_metadata(self, handle, rel, path):
        previous = _read_owner(path, handle)
        pid = _positive_int(previous.get("pid"))
        if pid != os.getpid() and _owner_state(previous) == "dead":
            self.recovered_orphans.append({"lockPath": rel, "deadPid": pid,
                                           "deadPidStart": previous.get("pidStart"),
                                           "acquiredAtUtc": previous.get("acquiredAtUtc"),
                                           "previousStage": previous.get("stage")})
        now = _utc_now()
        owner = {"schemaVersion": SCHEMA, "path": rel, "pid": os.getpid(),
                 "pidStart": _current_process_start(), "hostHash": _machine_host_hash(),
                 "agent": self.agent, "mode": self.mode, "command": self.command,
                 "stage": self.stage, "acquiredAtUtc": now, "heartbeatAtUtc": now,
                 "releasedAtUtc": None}
        payload = json.dumps(owner, separators=(",", ":")).encode("utf-8")
        _atomic_owner_write(path, owner)
        self._owners[rel] = owner
        handle.seek(0)
        handle.write(payload)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())

    def _acquire_path(self, rel, path, started, pending_handles, pending_owners):
        key = (_lock_root_key(self.root), rel)
        contention_started = None
        next_report = started
        deadline = started + self.timeout_s
        path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            if _PROCESS_ACTIVE_LOCKS.get(key) == os.getpid():
                diag = _lock_diagnostics(rel, {**_read_owner(path), "pid": os.getpid()}, waited_s=self.waited_s,
                                         category="same_process_duplicate")
                raise ShipLockTimeout(f"same-process-duplicate-lock:{rel}", lock_path=rel,
                                      category=diag["category"], diagnostics=diag)
            handle, failure = _try_lock(path)
            if handle is not None:
                pending_handles.append((rel, key, handle))
                _PROCESS_ACTIVE_LOCKS[key] = os.getpid()
                if contention_started is not None:
                    self.waited_s = time.monotonic() - started
                self._write_owner_metadata(handle, rel, path)
                pending_owners[rel] = self._owners[rel]
                return
            if failure == "permission_denied":
                raise PermissionError(path)
            now = time.monotonic()
            if contention_started is None:
                contention_started = now
            contended_s = now - contention_started
            self.waited_s = now - started
            diag = _lock_diagnostics(rel, _read_owner(path), contended=True,
                                     contended_s=contended_s, waited_s=self.waited_s)
            category = diag["category"]
            lingering = category == "lingering_child_handle"
            stop_at = min(deadline, contention_started + 4.0) if lingering else deadline
            if self.on_wait is not None and now >= next_report and now < stop_at:
                self.on_wait(diag)
                next_report = now + self.wait_report_interval_s
            if now >= stop_at:
                reason = "ship-lock-lingering-handle" if lingering else "ship-lock-timeout"
                raise ShipLockTimeout(f"{reason}:{rel}", lock_path=rel,
                                      category=category, diagnostics=diag)
            time.sleep(min(0.05, stop_at - now))

    def _release_entries(self, entries, owners_map):
        for rel, key, handle in reversed(entries):
            owner = owners_map.pop(rel, None)
            if owner is not None:
                now = _utc_now()
                owner.update(stage="released", releasedAtUtc=now, heartbeatAtUtc=now)
                try:
                    _atomic_owner_write(self.root / rel, owner)
                except OSError:
                    pass
            _PROCESS_ACTIVE_LOCKS.pop(key, None)
            _unlock_one_byte(handle)
            try:
                handle.close()
            except OSError:
                pass

    def acquire(self):
        if self.acquired or self._acquiring:
            rel = self.lock_paths[0]
            diag = _lock_diagnostics(rel, {**_read_owner(self.root / rel), "pid": os.getpid()},
                                     waited_s=self.waited_s, category="same_process_duplicate")
            raise ShipLockTimeout(f"same-process-duplicate-lock:{rel}", lock_path=rel,
                                  category="same_process_duplicate", diagnostics=diag)
        started = time.monotonic()
        self.waited_s = 0.0
        self.recovered_orphans = []
        self._acquiring = True
        pending_handles = []
        pending_owners = {}
        try:
            for rel, path in zip(self.lock_paths, self.paths):
                try:
                    self._acquire_path(rel, path, started, pending_handles, pending_owners)
                except OSError as exc:
                    if not _permission_denied(exc):
                        raise
                    diag = _lock_diagnostics(rel, _read_owner(path), waited_s=self.waited_s,
                                             category="permission_denied")
                    raise GitConcurrencyError("ship-lock-permission-denied", lockPath=rel,
                                              category="permission_denied", diagnostics=diag) from exc
            self.handles = [handle for _rel, _key, handle in pending_handles]
            self.acquired = True
            return self
        except BaseException:
            self._release_entries(pending_handles, self._owners)
            raise
        finally:
            self._acquiring = False

    def update_stage(self, stage: str) -> None:
        self.stage = stage
        now = _utc_now()
        for rel, owner in self._owners.items():
            owner.update(stage=stage, heartbeatAtUtc=now)
            _atomic_owner_write(self.root / rel, owner)

    def release(self) -> None:
        entries = [(rel, (_lock_root_key(self.root), rel), handle)
                   for rel, handle in zip(self.lock_paths, self.handles)]
        self._release_entries(entries, self._owners)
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
    pid = _positive_int(pid)
    if pid is None:
        return "unknown", None
    try:
        import central_exec_coordinator as coord
        return coord.pid_state(pid)
    except Exception:
        if os.name == "nt":
            return "unknown", None
        try:
            os.kill(pid, 0)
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


def load_unified_ownership(root, task_id=None, agent=None, timeout=20, *, allow_writer_fence: bool = False) -> dict:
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
        blocked = lease_blocked | scope_claim_blocked | coord_blocked
        result.update({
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
        auth = central.get("portAuth") or {}
        fence = bool(auth.get("fenceWriters") and (not task_id or auth.get("worker") != agent))
        if fence:
            result["writerFence"] = True
            result["fenceOwner"] = {"worker": auth.get("worker"), "pid": auth.get("pid"),
                                    "pidStart": auth.get("pidStart"),
                                    "hostHash": auth.get("hostHash"),
                                    "acquiredAtUtc": auth.get("acquiredAt"),
                                    "expiresAtUtc": auth.get("expiresAt")}
            if not allow_writer_fence:
                raise GitConcurrencyError("coordinator-writer-fence")
        if time.monotonic() - started > max(0.1, float(timeout)):
            raise GitConcurrencyError("ownership-timeout")
        result.update(ok=True, state="writer-fence-advisory" if fence else "ok")
    except GitConcurrencyError as exc:
        result.update(state=exc.reason, error=exc.reason)
    except Exception as exc:
        result.update(state="ownership-unavailable", error=type(exc).__name__)
    return result


def wait_for_ownership(root, ownership_fn, *, timeout_s: float = 120.0, poll_s: float = 2.0,
                       on_wait=None) -> dict:
    """Wait only for a writer fence held by an observed live process on this host."""
    deadline = time.monotonic() + timeout_s
    own = ownership_fn(root)
    while not own.get("ok") and own.get("state") == "coordinator-writer-fence":
        remaining = deadline - time.monotonic()
        owner = own.get("fenceOwner")
        if remaining <= 0 or not isinstance(owner, dict):
            break
        owner_host = owner.get("hostHash")
        if not owner_host or owner_host != _machine_host_hash():
            break
        pid = _positive_int(owner.get("pid"))
        if pid is None:
            break
        state, ticks = _pid_state(pid)
        if state != "alive":
            break
        recorded_start = _positive_int(owner.get("pidStart"))
        if recorded_start is None or ticks is None or int(ticks) != recorded_start:
            break
        if on_wait is not None:
            on_wait(own)
        time.sleep(min(max(0.0, poll_s), remaining))
        own = ownership_fn(root)
    return own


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


def _prepare_candidate(g, root, index_file, old_head: str | None, paths: list[str], *,
                       read_entries: bool = True) -> dict[bytes, bytes]:
    _git_out_bytes(g, root, ["read-tree", old_head] if old_head else ["read-tree", "--empty"],
                   index_file=index_file)
    entries = _index_entries(g, root, index_file) if read_entries else None
    targets = []
    for path in paths:
        target = root / path
        if os.path.lexists(target):
            if _has_reparse_bit(target) or not target.is_file():
                raise GitConcurrencyError("unsafe-path", path=path)
            targets.append(path)
        else:
            if entries is None:
                entries = _index_entries(g, root, index_file) if old_head else {}
            if _path_bytes(path) in entries:
                targets.append(path)
    _stage_paths_in_index(g, root, index_file, targets)
    return entries or {}


def _run_isolated_staged_guard(g, root: Path, index_file: Path, staged_paths: list[str]) -> list[dict]:
    if not staged_paths:
        return []
    by_hash = {}
    for path in staged_paths:
        try:
            raw = path.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise GitConcurrencyError("isolated-guard-path-unencodable") from exc
        by_hash[hashlib.sha256(raw).hexdigest()] = path
    import git_ship as ship
    if not ship.GUARD_SCRIPT.is_file():
        raise GitConcurrencyError("isolated-guard-missing")
    env = _git_env(index_file)
    exe_path = Path(_git_exe(g))
    if exe_path.is_absolute() and exe_path.is_file():
        env["PATH"] = str(exe_path.parent) + os.pathsep + env.get("PATH", "")
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(ship.GUARD_SCRIPT), "--root", str(root)],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitConcurrencyError("isolated-guard-timeout") from exc
    except OSError as exc:
        raise GitConcurrencyError("isolated-guard-unavailable") from exc
    if proc.returncode not in (0, 1):
        raise GitConcurrencyError("isolated-guard-failed")
    try:
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        verdict = json.loads(lines[-1])
    except (IndexError, ValueError) as exc:
        raise GitConcurrencyError("isolated-guard-output-unreadable") from exc
    if not isinstance(verdict, dict):
        raise GitConcurrencyError("isolated-guard-output-unreadable")
    ok_val = verdict.get("ok")
    if type(ok_val) is not bool:
        raise GitConcurrencyError("isolated-guard-output-unreadable")
    if proc.returncode == 0:
        raw_findings = verdict.get("findings")
        if (ok_val is not True or verdict.get("schema") != "awx.git-staged-scan.v1"
                or not isinstance(raw_findings, list) or raw_findings):
            raise GitConcurrencyError("isolated-guard-output-unreadable")
        return []
    if ok_val is True:
        raise GitConcurrencyError("isolated-guard-failed")
    if "findings" not in verdict and "schema" not in verdict:
        reason = verdict.get("reason")
        clean_reason = reason.strip() if isinstance(reason, str) else ""
        if clean_reason and re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", clean_reason):
            raise GitConcurrencyError(clean_reason)
        raise GitConcurrencyError("isolated-guard-failed")
    raw_findings = verdict.get("findings")
    if (verdict.get("schema") != "awx.git-staged-scan.v1"
            or not isinstance(raw_findings, list) or not raw_findings):
        raise GitConcurrencyError("isolated-guard-output-unreadable")
    mapped = []
    for item in raw_findings:
        if not isinstance(item, dict):
            raise GitConcurrencyError("isolated-guard-output-unreadable")
        path_hash = item.get("pathHash")
        if not isinstance(path_hash, str) or not HEX64.fullmatch(path_hash):
            raise GitConcurrencyError("isolated-guard-path-unresolved")
        path = by_hash.get(path_hash.lower())
        if path is None:
            raise GitConcurrencyError("isolated-guard-path-unresolved")
        raw_rule = item.get("rule")
        if not isinstance(raw_rule, str) or not raw_rule.strip():
            raise GitConcurrencyError("isolated-guard-output-unreadable")
        mapped.append({"path": path, "rule": raw_rule.strip()})
    return mapped


def _dependency_holds(paths, held, groups):
    if not held or not groups:
        return {}
    import git_ship_scope as scope

    eligible = set(paths) | held
    groups_by_path = {}
    for group in groups:
        members = scope._normalized_paths(group) & eligible
        for path in members:
            groups_by_path.setdefault(path, []).append(members)

    blocked = set(held)
    pending = list(held)
    while pending:
        for members in groups_by_path.pop(pending.pop(), ()):
            newly_blocked = members - blocked
            members.clear()  # Every member points to the same set, so expand it only once.
            blocked.update(newly_blocked)
            pending.extend(newly_blocked)
    return dict.fromkeys(sorted(blocked - held, key=str.casefold), "dependency-group-held")


def scan_in_isolated_index(g, root, paths, max_mb: float = 2.0, *, dependency_groups=None) -> dict:
    """Scan selected paths in a private index and report linked holds when supplied.

    diffFindingsComplete describes the diff scanner's cap independently of the
    template, junk, and full-blob checks.
    """
    root = Path(root).resolve()
    try:
        selected = normalize_repo_paths(paths)
    except ValueError as exc:
        return {"ok": False, "reason": "invalid-selected-path", "error": str(exc),
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": [], "guard": []}
    try:
        import git_ship as ship
        with tempfile.TemporaryDirectory(prefix="awx-ship-scan-index-") as tmp:
            index_file = Path(tmp) / "index"
            old_head = _head_sha(g, root)
            _prepare_candidate(g, root, index_file, old_head, selected, read_entries=False)
            adapter = _IsolatedGitAdapter(g, root, index_file)
            diff_text = adapter.out(["-c", "core.quotePath=false", "diff", "--cached", "--unified=0"])
            findings = ship._scan_added(diff_text, "staged")
            diff_complete = len(findings) < ship.MAX_FINDINGS
            real_paths = {row["path"] for row in findings if row["class"] == "real"}
            import git_ship_scope as ship_scope
            max_bytes = int(float(max_mb) * 1024 * 1024)
            for tpl_path in selected:
                if (tpl_path not in real_paths and ship_scope.is_env_template(tpl_path)
                        and (root / tpl_path).is_file()):
                    tpl_rule = ship_scope.scan_env_template_file(root / tpl_path, max_bytes)
                    if tpl_rule:
                        findings.append({"path": tpl_path, "rule": tpl_rule, "class": "real"})
            counts = {"real": 0, "fake": 0, "word": 0}
            for finding in findings:
                counts[finding["class"]] += 1
            junk = ship.find_junk(adapter, float(max_mb))
            staged_data = _git_out_bytes(g, root, ["diff", "--cached", "--name-only", "-z"],
                                         index_file=index_file)
            staged_paths = sorted((item.decode("utf-8", "surrogateescape")
                                   for item in _paths_from_nul(staged_data)), key=str.casefold)
            guard = _run_isolated_staged_guard(g, root, index_file, staged_paths)
            dependency_holds = {}
            if dependency_groups:
                held = {row["path"] for row in findings if row["class"] == "real"}
                held.update(row["path"] for row in (*junk, *guard))
                dependency_holds = _dependency_holds(selected, held.intersection(selected), dependency_groups)
            return {
                "ok": counts["real"] == 0 and not guard,
                "schemaVersion": SCHEMA,
                "scope": "isolated-index",
                "counts": counts,
                "findings": findings,
                "diffFindingsComplete": diff_complete,
                "junk": junk,
                "junkCount": len(junk),
                "guard": guard,
                "guardCount": len(guard),
                "dependencyHolds": dependency_holds,
                "stagedPaths": staged_paths,
                "selectedPaths": selected,
                "isolatedIndex": True,
                "sharedIndexTouched": False,
            }
    except GitConcurrencyError as exc:
        return {"ok": False, "reason": exc.reason, "error": exc.reason,
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": [], "guard": []}
    except Exception as exc:
        return {"ok": False, "reason": "isolated-scan-failed", "error": type(exc).__name__,
                "counts": {"real": 0, "fake": 0, "word": 0}, "findings": [], "junk": [], "guard": []}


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


def _defer_commit_paths(stable, changed, held, result, dependency_groups, *, reason=None):
    removed = set(held)
    deferred = set(changed) | removed
    dependency_holds = _dependency_holds(stable, deferred, dependency_groups)
    if reason or dependency_holds:
        reasons = result.setdefault("deferredReasons", {})
        if reason:
            reasons.update(dict.fromkeys(held, reason))
        reasons.update(dependency_holds)
    removed.update(dependency_holds)
    deferred.update(dependency_holds)
    stable = [path for path in stable if path not in removed]
    changed = sorted(deferred, key=str.casefold)
    result.update(deferredPaths=changed, stablePaths=stable)
    return changed, stable


def safe_commit_paths(g, root, paths, pre_hashes, message: str, lock_wait_fn=None,
                      max_retries: int = 30, wait_s: float = 3.0, *, before_commit=None,
                      dependency_groups=None, approved_blobs=None) -> dict:
    """Commit unchanged selected worktree paths while deferring TOCTOU drift.

    Scanning/staging happen in a private index. The shared index is updated only
    by an atomic publication that preserves every foreign staged entry; no shared
    intent-to-add entries are needed, so no shared reset is needed on rollback.
    When dependency groups are supplied, a deferred path also defers its linked
    selected paths before the next staging attempt.
    """
    root = Path(root).resolve()
    try:
        selected = normalize_repo_paths(paths)
        pre = _normalize_hashes(pre_hashes)
        dependency_groups = tuple(tuple(group or ()) for group in (dependency_groups or ()))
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
    result = _result_base(selected, pre, changed, selected)
    changed, stable = _defer_commit_paths(selected, [], changed, result, dependency_groups)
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
                changed, stable = _defer_commit_paths(stable, changed, drift, result, dependency_groups)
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
                changed, stable = _defer_commit_paths(stable, changed, newly_staged, result,
                                                      dependency_groups, reason="staged-or-unmerged")
                if not stable:
                    result.update(deferred="staged-or-unmerged", foreignStagingPreserved=True)
                    return result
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
                    changed, stable = _defer_commit_paths(stable, changed, drift, result, dependency_groups)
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
                wanted = {_path_bytes(path) for path in stable}
                foreign = {path: row for path, row in before.items() if path not in wanted}
                selected_entries = _index_entries(g, root, candidate)
                if approved_blobs is not None:
                    for path in stable:
                        key = _path_bytes(path)
                        entry = selected_entries.get(key, b"").partition(b"\t")[0].split()
                        prior_mode = before.get(key, b"100644").partition(b" ")[0]
                        if (len(entry) != 3 or prior_mode not in (b"100644", b"100755") or entry[0] != prior_mode
                                or entry[1].decode("ascii") != approved_blobs.get(path)):
                            raise GitConcurrencyError("approved-content-changed")
                if original is None:
                    _git_out_bytes(g, root, ["read-tree", "--empty"], index_file=publication)
                else:
                    publication.write_bytes(original)
                updates = []
                for path in stable:
                    key = _path_bytes(path)
                    row = selected_entries.get(key)
                    updates.append((row if row else b"0 " + b"0" * 40 + b"\t" + key) + b"\0")
                _git_out_bytes(g, root, ["update-index", "-z", "--index-info"],
                               index_file=publication, data=b"".join(updates))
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
