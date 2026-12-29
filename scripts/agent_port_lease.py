#!/usr/bin/env python3
"""Owner-scoped dynamic port lease for parallel agent servers.

Contract: port.acquire -> process.start -> health.check -> debug.trace
-> verify -> process.stop -> port.release.

Stops and releases only the pid and lease recorded for the same owner and
session. Meta Display ports 18180-18182 are never bound or killed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "awx.agent-port-lease.v1"
TRACE_SCHEMA = "awx.agent-port-trace.v1"
LAUNCH_RECEIPT_SCHEMA = "awx.launch-receipt.v1"
PORT_INDEX_SCHEMA = "awx.agent-port-index.v1"
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
CONTRACT = (
    "port.acquire",
    "process.start",
    "health.check",
    "debug.trace",
    "verify",
    "process.stop",
    "port.release",
)
PROTECTED_PORTS = frozenset({
    80, 443, 3000, 3306, 7474, 7687,
    11434, 11435, 11437, 11438,
    18180, 18181, 18182,
    18190, 18191, 18192,
    18290, 18310, 18789, 18790, 18791,
    19950, 19951, 19952,
    25080, 25081, 25082, 25083,
})
DEFAULT_RANGE = (25000, 25999)
ACTIVE_STATES = frozenset({"reserved", "starting", "running", "unhealthy"})
RETRYABLE = frozenset({
    "port-conflict",
    "occupied-foreign",
    "start-failed",
    "http-unreachable",
    "http-failed",
    "timeout",
})
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|authorization|bearer)\b\s*[=:]\s*\S+"
)
TRACE_KEYS = (
    "traceId", "leaseId", "owner", "session", "service", "port", "pid",
    "startedAt", "endedAt", "endStatus", "httpStatus", "exceptionType",
    "cause", "phase", "attempt",
)


class LeaseError(Exception):
    def __init__(self, cause, exit_code=2):
        super().__init__(cause)
        self.cause = cause
        self.exit_code = exit_code


def utc_now():
    return datetime.now(timezone.utc)


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


def parse_iso(text):
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        # nmb1110: best-effort — unparseable timestamp maps to None; holds_port
        # then errs toward still-holding, the conservative direction.
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def require_id(value, label):
    if not isinstance(value, str) or not ID_RE.match(value):
        raise LeaseError(f"invalid-{label}")
    return value


def redact(text):
    return SECRET_RE.sub(lambda match: match.group(1) + "=<redacted>", text or "")


def substitute(text, values):
    out = str(text)
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def new_id(prefix):
    return prefix + hashlib.sha256(os.urandom(16)).hexdigest()[:12]


def _norm_exe_path(raw):
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    return os.path.normcase(os.path.abspath(text))


def _norm_root_key(path):
    return os.path.normcase(os.path.abspath(str(path))).replace("\\", "/").rstrip("/")


def _is_link_or_reparse(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
    )


def _verify_jailed_regular_file(base_dir, raw_target):
    try:
        raw_str = str(raw_target or "").strip()
        if not raw_str:
            return None
        norm_raw = raw_str.replace("\\", "/")
        if any(seg == ".." for seg in norm_raw.split("/") if seg):
            return None
        base_abs = Path(os.path.abspath(str(base_dir)))
        target_abs = Path(os.path.abspath(raw_str))
        base_st = os.lstat(base_abs)
    except (OSError, TypeError, ValueError):
        return None
    if _is_link_or_reparse(base_st) or not stat.S_ISDIR(base_st.st_mode):
        return None
    base_norm = os.path.normcase(str(base_abs)).rstrip("\\/")
    target_norm = os.path.normcase(str(target_abs))
    if not target_norm.startswith(base_norm + os.sep):
        return None
    rel = target_abs.as_posix()[len(base_abs.as_posix().rstrip("/")) + 1:]
    parts = [p for p in rel.split("/") if p]
    if not parts:
        return None
    cur = base_abs
    for idx, part in enumerate(parts):
        if part in (".", "..") or ":" in part:
            return None
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError:
            return None
        if _is_link_or_reparse(st):
            return None
        if idx < len(parts) - 1:
            if not stat.S_ISDIR(st.st_mode):
                return None
        elif not stat.S_ISREG(st.st_mode):
            return None
    try:
        resolved_base = base_abs.resolve(strict=True)
        resolved_cur = cur.resolve(strict=True)
    except OSError:
        return None
    rb_norm = os.path.normcase(str(resolved_base)).rstrip("\\/")
    rc_norm = os.path.normcase(str(resolved_cur))
    if not rc_norm.startswith(rb_norm + os.sep):
        return None
    return cur


def result(ok, cause=None, exit_code=0, **extra):
    body = {
        "schemaVersion": SCHEMA,
        "ok": bool(ok),
        "cause": cause,
        "exitCode": exit_code if not ok else 0,
        "contract": list(CONTRACT),
    }
    body.update(extra)
    return body


def _nmb_warn(func, exc, detail=None):
    """Surface a swallowed best-effort failure on stderr; never touches stdout."""
    try:
        message = ((str(detail) + ": ") if detail else "") + (str(exc) or "")
        line = "[NMB] " + str(func) + ": " + type(exc).__name__ + ": " + message[:80]
        print(redact(line), file=sys.stderr)
    except Exception:
        pass


class AgentPortLease:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.store = self.root / "var" / "agent-port-lease"
        self._allocation = threading.local()

    def lease_path(self, lease_id):
        require_id(lease_id, "lease")
        return self.store / "leases" / (lease_id + ".json")

    def log_path(self, lease_id):
        require_id(lease_id, "lease")
        return self.store / "logs" / (lease_id + ".log")

    @contextmanager
    def allocation_lock(self):
        self.store.mkdir(parents=True, exist_ok=True)
        handle = open(self.store / "alloc.lock", "a+b")
        locked = False
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                deadline = time.monotonic() + 8
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        # nmb1110: best-effort — expected lock contention; the
                        # deadline path raises alloc-lock-busy, never hides it.
                        if time.monotonic() >= deadline:
                            raise LeaseError("alloc-lock-busy", 3)
                        time.sleep(0.02)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                locked = True
            # Both acquire and release use the same bind probe. Keep its sockets
            # through the durable write, then close before unlocking. A concurrent
            # read-only probe must never join another thread's allocation.
            with ExitStack() as sockets:
                self._allocation.sockets = sockets
                try:
                    yield
                finally:
                    del self._allocation.sockets
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    # nmb1110: best-effort — unlock failure is harmless; the
                    # handle is still closed on the next line.
                    pass
            handle.close()

    def _bind_probe(self, family, bind_host, port):
        probe = socket.socket(family, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            if family == socket.AF_INET6 and hasattr(socket, "IPV6_V6ONLY"):
                probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            probe.bind((bind_host, int(port)))
            return probe
        except BaseException:
            probe.close()
            raise

    def _hold_exclusive_probes(self, port):
        probes = []
        try:
            probes.append(self._bind_probe(socket.AF_INET, "0.0.0.0", port))
            if getattr(socket, "has_ipv6", False):
                try:
                    probes.append(self._bind_probe(socket.AF_INET6, "::", port))
                except OSError as exc:
                    # Only fail if an IPv6 listener actually occupies the port;
                    # hosts without IPv6 stack enabled report WSAEAFNOSUPPORT (10047).
                    if getattr(exc, "winerror", None) not in (10047, 97):
                        raise
            return probes
        except OSError:
            for p in probes:
                p.close()
            return None

    def port_bindable(self, port):
        try:
            probes = self._hold_exclusive_probes(int(port))
            if probes is None:
                return False
            stack = getattr(self._allocation, "sockets", None)
            for p in probes:
                if stack is None:
                    p.close()
                else:
                    stack.callback(p.close)
            return True
        except OSError:
            # nmb1110: best-effort — probe contract: bind failure IS the answer
            # (port occupied), not a hidden error.
            return False

    def _inspect_listeners(self, port):
        if "listen_owners" in self.__dict__:
            raw = self.listen_owners(port) or []
            return True, sorted({int(x) for x in raw if x is not None})
        if "listen_owner" in self.__dict__:
            single = self.listen_owner(port)
            return True, ([int(single)] if single is not None else [])
        if os.name != "nt":
            return True, []
        target_port = ":" + str(int(port))
        pids = set()
        for idx, proto in enumerate(("tcp", "tcpv6")):
            try:
                completed = subprocess.run(
                    ["netstat", "-ano", "-p", proto],
                    capture_output=True, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                if idx == 0:
                    _nmb_warn("listen_owner", exc)
                    return False, []
                return False, sorted(pids)
            rc = getattr(completed, "returncode", 0)
            if isinstance(rc, int) and rc != 0:
                return False, (sorted(pids) if idx > 0 else [])
            decoded = (completed.stdout or b"").decode("utf-8", errors="replace")
            for line in decoded.splitlines():
                parts = line.split()
                if len(parts) < 5 or parts[3].upper() != "LISTENING" or not parts[1].endswith(target_port):
                    continue
                try:
                    pids.add(int(parts[-1]))
                except ValueError:
                    continue
        return True, sorted(pids)

    def listen_owners(self, port):
        if os.name != "nt":
            return []
        target_port = ":" + str(int(port))
        pids = set()
        for idx, proto in enumerate(("tcp", "tcpv6")):
            try:
                completed = subprocess.run(
                    ["netstat", "-ano", "-p", proto],
                    capture_output=True, timeout=5, check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                if idx == 0:
                    _nmb_warn("listen_owner", exc)
                    return []
                continue
            decoded = (completed.stdout or b"").decode("utf-8", errors="replace")
            for line in decoded.splitlines():
                parts = line.split()
                if len(parts) < 5 or parts[3].upper() != "LISTENING" or not parts[1].endswith(target_port):
                    continue
                try:
                    pids.add(int(parts[-1]))
                except ValueError:
                    # nmb1110: one malformed row must not hide the real occupant.
                    continue
        return sorted(pids)

    def _owned_pid_tree(self, root_pid, root_create_time=None, *, direct_only=False):
        """Return PIDs in the live descendant tree rooted at root_pid, creation-time fenced."""
        owned = {int(root_pid)}
        if os.name != "nt":
            return owned
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel.Process32FirstW.restype = wintypes.BOOL
        kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel.Process32NextW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]

        snap = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            return owned
        by_parent = {}
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok_row = kernel.Process32FirstW(snap, ctypes.byref(entry))
            while ok_row:
                by_parent.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
                ok_row = kernel.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snap)

        base_ct = root_create_time
        if base_ct is None:
            ident = self.process_identity(root_pid)
            base_ct = None if ident is None else ident.get("createTime")
        queue = [(int(root_pid), base_ct)]
        while queue:
            ppid, pct = queue.pop(0)
            for cpid in by_parent.get(ppid, ()):
                if cpid <= 4 or cpid in owned:
                    continue
                c_ident = self.process_identity(cpid)
                cct = None if c_ident is None else c_ident.get("createTime")
                if cct is not None and (pct is None or int(cct) >= int(pct)):
                    owned.add(cpid)
                    if not direct_only:
                        queue.append((cpid, cct))
        return owned

    def listen_owner(self, port):
        owners = self.listen_owners(port)
        return owners[0] if owners else None

    def _probe_process(self, pid):
        pid = int(pid)
        if "process_identity" in self.__dict__:
            ident = self.process_identity(pid)
            if ident is None:
                return {"status": "exited", "pid": pid, "createTime": None, "exe": None, "reason": "not-found"}
            return {
                "status": "alive",
                "pid": pid,
                "createTime": ident.get("createTime"),
                "exe": _norm_exe_path(ident.get("exe")),
                "reason": None,
            }
        if pid <= 4 or pid == os.getpid():
            return {"status": "unknown", "pid": pid, "createTime": None, "exe": None, "reason": "protected-pid"}
        if os.name != "nt":
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return {"status": "exited", "pid": pid, "createTime": None, "exe": None, "reason": "no-such-pid"}
            except PermissionError:
                return {"status": "unknown", "pid": pid, "createTime": None, "exe": None, "reason": "access-denied"}
            except OSError:
                return {"status": "exited", "pid": pid, "createTime": None, "exe": None, "reason": "oserror"}
            return {"status": "alive", "pid": pid, "createTime": None, "exe": None, "reason": None}
        import ctypes
        from ctypes import wintypes

        filetime = ctypes_filetime()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(filetime), ctypes.POINTER(filetime),
            ctypes.POINTER(filetime), ctypes.POINTER(filetime),
        ]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL

        handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err == 87:
                return {"status": "exited", "pid": pid, "createTime": None, "exe": None, "reason": "no-such-pid"}
            return {
                "status": "unknown", "pid": pid, "createTime": None, "exe": None,
                "reason": "access-denied" if err == 5 else f"open-error-{err}",
            }
        try:
            wait_rc = kernel.WaitForSingleObject(handle, 0)
            if wait_rc == 0x00000000:
                return {"status": "exited", "pid": pid, "createTime": None, "exe": None, "reason": "signaled"}
            if wait_rc != 0x00000102:
                return {"status": "unknown", "pid": pid, "createTime": None, "exe": None, "reason": f"wait-{wait_rc}"}
            created, exited = filetime(), filetime()
            kernel_time, user_time = filetime(), filetime()
            ok = kernel.GetProcessTimes(
                handle, ctypes.byref(created), ctypes.byref(exited),
                ctypes.byref(kernel_time), ctypes.byref(user_time),
            )
            if not ok:
                return {"status": "unknown", "pid": pid, "createTime": None, "exe": None, "reason": "times-failed"}
            create_time = (created.dwHighDateTime << 32) | created.dwLowDateTime
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            exe_norm = None
            if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                exe_norm = _norm_exe_path(buf.value)
            return {
                "status": "alive",
                "pid": pid,
                "createTime": int(create_time),
                "exe": exe_norm,
                "reason": None,
            }
        finally:
            kernel.CloseHandle(handle)

    def process_identity(self, pid):
        pid = int(pid)
        if pid <= 4 or pid == os.getpid():
            return None
        probe = self._probe_process(pid)
        if probe.get("status") != "alive":
            return None
        out = {"pid": pid, "createTime": probe.get("createTime")}
        if probe.get("exe"):
            out["exe"] = probe["exe"]
        return out

    def _terminate_verified_tree_win32(self, root_pid, expected_ct, expected_exe=None):
        import ctypes
        from ctypes import wintypes

        filetime = ctypes_filetime()
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(filetime), ctypes.POINTER(filetime),
            ctypes.POINTER(filetime), ctypes.POINTER(filetime),
        ]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.TerminateProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL

        access = 0x0001 | 0x1000 | 0x00100000
        root_handle = kernel.OpenProcess(access, False, int(root_pid))
        if not root_handle:
            err = ctypes.get_last_error()
            if err == 87:
                return "already-exited"
            return "access-denied"
        try:
            wait_rc = kernel.WaitForSingleObject(root_handle, 0)
            if wait_rc == 0:
                return "already-exited"
            if wait_rc != 0x0102:
                return "access-denied"
            created, exited = filetime(), filetime()
            ktime, utime = filetime(), filetime()
            if not kernel.GetProcessTimes(
                root_handle, ctypes.byref(created), ctypes.byref(exited),
                ctypes.byref(ktime), ctypes.byref(utime),
            ):
                return "access-denied"
            actual_ct = int((created.dwHighDateTime << 32) | created.dwLowDateTime)
            if actual_ct != int(expected_ct):
                return "pid-reused"
            if expected_exe:
                buf = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(buf))
                if not kernel.QueryFullProcessImageNameW(root_handle, 0, buf, ctypes.byref(size)):
                    return "identity-unproven"
                if _norm_exe_path(buf.value) != _norm_exe_path(expected_exe):
                    return "pid-reused"
            # Ancestry is not a task receipt. Never terminate a descendant
            # (a daemon, shared builder or re-used PID) via this root lease.
            if self._owned_pid_tree(root_pid, expected_ct) != {int(root_pid)}:
                return "descendant-owner-unproven"
            if not kernel.TerminateProcess(root_handle, 1):
                return "already-exited" if kernel.WaitForSingleObject(root_handle, 0) == 0 else "access-denied"
            return "terminated-handle"
        finally:
            kernel.CloseHandle(root_handle)

    def kill_process(self, pid):
        pid = int(pid)
        if pid <= 4 or pid == os.getpid():
            raise LeaseError("refuse-protected-pid", 3)
        if os.name == "nt":
            raise LeaseError("identity-unproven", 3)
        os.kill(pid, 15)
        return "sigterm"

    def holds_port(self, lease, now=None):
        # An interrupted verify has no proven shutdown. Keep its reservation
        # until the recorded owner explicitly resolves it, regardless of TTL.
        if lease.get("state") == "cleanup_pending" or (lease.get("state") == "failed" and lease.get("pid")):
            return True
        if lease.get("state") not in ACTIVE_STATES:
            return False
        expires = parse_iso(lease.get("expiresAt"))
        if expires is None:
            return True
        return expires > (now or utc_now())

    def list_leases(self, *, strict=False):
        folder = self.store / "leases"
        found = []
        if not strict and not folder.is_dir():
            return found
        try:
            paths = sorted(p for p in folder.iterdir() if p.match("apl-*.json"))
        except FileNotFoundError:
            return found
        for path in paths:
            try:
                lease = json.loads(path.read_text(encoding="utf-8"))
                if strict and (not isinstance(lease, dict) or not isinstance(lease.get("state"), str)
                               or not lease.get("owner") or lease.get("leaseId") != path.stem):
                    raise ValueError("incomplete-lease")
                found.append(lease)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                if strict:
                    raise
                _nmb_warn("list_leases", exc, detail=path.name)
                continue
        return found

    def load_lease(self, lease_id):
        path = self.lease_path(lease_id)
        if not path.is_file():
            raise LeaseError("lease-not-found", 3)
        return json.loads(path.read_text(encoding="utf-8"))

    def save_lease(self, lease):
        path = self.lease_path(lease["leaseId"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(lease, ensure_ascii=True, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def append_trace(self, trace):
        for key in TRACE_KEYS:
            trace.setdefault(key, None)
        trace["schemaVersion"] = TRACE_SCHEMA
        path = self.store / "traces.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(trace, ensure_ascii=True) + "\n")
        return trace

    def read_traces(self):
        path = self.store / "traces.jsonl"
        if not path.is_file():
            return []
        data = path.read_bytes()
        if len(data) > 8_000_000:
            data = data[-8_000_000:]
            data = data.split(b"\n", 1)[-1]
        rows = []
        warned = False
        for line in data.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                if not warned:
                    _nmb_warn("read_traces", exc)
                    warned = True
                continue
        return rows

    def _owned(self, lease, owner, session):
        return lease.get("owner") == owner and lease.get("session") == session

    def _current_boot_ticks(self):
        override = getattr(self, "_boot_ticks_override", None)
        if override is not None:
            return int(override)
        if os.name == "nt":
            try:
                import ctypes
                uptime = ctypes.windll.kernel32.GetTickCount64
                uptime.restype = ctypes.c_ulonglong
                return int(round(time.time() - uptime() / 1000.0))
            except (OSError, AttributeError):
                return 0
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("btime "):
                        return int(line.split()[1])
        except OSError:
            pass
        return 0

    def _same_boot(self, recorded, current):
        if recorded is None or current is None:
            return True
        return abs(int(recorded) - int(current)) <= 10

    def _same_process(self, pid, expected_create_time):
        if not pid:
            return False
        ident = self.process_identity(int(pid))
        if ident is None:
            return False
        if expected_create_time is not None and ident.get("createTime") is not None:
            return int(ident["createTime"]) == int(expected_create_time)
        return True

    def _next_generation(self, logical_key):
        key = str(logical_key or "default")
        gen_path = self.store / "generations.json"
        gen_path.parent.mkdir(parents=True, exist_ok=True)
        counters = {}
        if gen_path.is_file():
            try:
                data = json.loads(gen_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise LeaseError("generation-store-corrupt", 3) from exc
            if not isinstance(data, dict):
                raise LeaseError("generation-store-corrupt", 3)
            for v in data.values():
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise LeaseError("generation-store-corrupt", 3)
            counters = data
        next_val = int(counters.get(key) or 0) + 1
        counters[key] = next_val
        tmp = gen_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(counters, ensure_ascii=True, indent=2), encoding="utf-8")
        os.replace(tmp, gen_path)
        return next_val

    def _record_port_index(self, lease_id, port, owner, now):
        idx_path = self.store / "port-index.json"
        idx_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {"schemaVersion": PORT_INDEX_SCHEMA, "entries": {}}
        if idx_path.is_file():
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise LeaseError("port-index-corrupt", 3) from exc
            if not isinstance(loaded, dict) or not isinstance(loaded.get("entries", {}), dict):
                raise LeaseError("port-index-corrupt", 3)
            doc = loaded
            doc.setdefault("entries", {})
        doc["schemaVersion"] = PORT_INDEX_SCHEMA
        doc["entries"][str(lease_id)] = {
            "port": int(port),
            "owner": str(owner),
            "recordedAt": iso(now),
        }
        tmp = idx_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=True, indent=2), encoding="utf-8")
        os.replace(tmp, idx_path)

    def _quarantined_corrupt_ports(self):
        folder = self.store / "leases"
        if not folder.is_dir():
            return set()
        idx_entries = {}
        idx_path = self.store / "port-index.json"
        if idx_path.is_file():
            try:
                idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
                if isinstance(idx_doc, dict) and isinstance(idx_doc.get("entries"), dict):
                    idx_entries = idx_doc["entries"]
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass
        quarantined = set()
        for path in sorted(folder.glob("apl-*.json")):
            corrupt = False
            raw_port = None
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(doc, dict):
                    corrupt = True
                else:
                    raw_port = doc.get("port")
                    if not doc.get("state") or not doc.get("leaseId") or raw_port is None or isinstance(raw_port, bool):
                        corrupt = True
            except (OSError, UnicodeError, json.JSONDecodeError):
                corrupt = True
            if corrupt:
                if raw_port is not None and not isinstance(raw_port, bool):
                    try:
                        p_int = int(raw_port)
                        if 1 <= p_int <= 65535:
                            quarantined.add(p_int)
                    except (TypeError, ValueError):
                        pass
                idx_row = idx_entries.get(path.stem)
                if isinstance(idx_row, dict) and idx_row.get("port") is not None:
                    try:
                        quarantined.add(int(idx_row["port"]))
                    except (TypeError, ValueError):
                        pass
                continue
            state_val = doc.get("state")
            pid_val = doc.get("pid")
            try:
                p_doc = int(raw_port)
            except (TypeError, ValueError):
                continue
            if not 1 <= p_doc <= 65535:
                continue
            # Contradictory terminal record still carrying a PID or expired active record awaiting reap
            if state_val in {"stopped", "released", "expired", "failed"} and pid_val is not None:
                quarantined.add(p_doc)
            elif state_val in {"starting", "running", "unhealthy"} and pid_val is not None and not self.holds_port(doc):
                quarantined.add(p_doc)
        return quarantined

    def _sandbox_held_ports(self, now):
        sandbox_file = self.store.parent / "multiagent-sandbox" / "allocations.json"
        if not sandbox_file.is_file():
            return set()
        try:
            doc = json.loads(sandbox_file.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise LeaseError("sandbox-store-unreadable", 3) from exc
        if not isinstance(doc, dict):
            raise LeaseError("sandbox-store-unreadable", 3)
        held = set()
        for alloc in doc.get("allocations") or []:
            if not isinstance(alloc, dict):
                continue
            exp = parse_iso(alloc.get("expiresAt"))
            if exp is not None and exp <= now:
                continue
            for p in alloc.get("ports") or []:
                try:
                    held.add(int(p))
                except (TypeError, ValueError):
                    continue
        return held

    def _check_expected_generation(self, lease, expected_generation):
        if expected_generation is None:
            return None
        current = lease.get("generation")
        if current is None or str(current) != str(expected_generation):
            return result(False, "stale-generation", 3, lease=self._public_lease(lease))
        return None

    def _public_lease(self, lease):
        now = utc_now()
        state = lease.get("state")
        if state in ACTIVE_STATES and not self.holds_port(lease, now):
            state = "expired"
        out = {
            "leaseId": lease.get("leaseId"),
            "owner": lease.get("owner"),
            "session": lease.get("session"),
            "service": lease.get("service"),
            "port": lease.get("port"),
            "pid": lease.get("pid"),
            "state": state,
            "startedAt": lease.get("startedAt"),
            "endedAt": lease.get("endedAt"),
            "expiresAt": lease.get("expiresAt"),
            "killAllowed": bool(lease.get("killAllowed")),
            "cause": lease.get("cause"),
            "logPath": lease.get("logPath"),
            "tracePath": "var/agent-port-lease/traces.jsonl",
        }
        for opt in ("generation", "bootTicks", "logicalService", "taskId", "buildHash", "bindMode"):
            if lease.get(opt) is not None:
                out[opt] = lease.get(opt)
        return out

    def acquire(self, owner, session, service="agent-server", port_range=DEFAULT_RANGE,
                port=None, ttl_seconds=1800, extra_protected=(),
                logical_service=None, task_id=None, build_hash=None):
        owner = require_id(owner, "owner")
        session = require_id(session, "session")
        service = require_id(service, "service")
        if ttl_seconds < 30 or ttl_seconds > 86400:
            raise LeaseError("ttl-out-of-range")
        protected = set(PROTECTED_PORTS)
        protected.update(int(item) for item in extra_protected)
        lo, hi = port_range
        if lo < 1 or hi > 65535 or hi < lo or hi - lo > 2000:
            raise LeaseError("port-range")
        with self.allocation_lock():
            now = utc_now()
            taken = set()
            for lease in self.list_leases():
                if ((lease.get("state") == "cleanup_pending" or (lease.get("state") == "failed" and lease.get("pid")))
                        and self._owned(lease, owner, session)
                        and lease.get("service") == service):
                    return result(False, "cleanup-pending", 3,
                                  lease=self._public_lease(lease))
                if self.holds_port(lease, now):
                    taken.add(int(lease["port"]))
            taken.update(self._quarantined_corrupt_ports())
            taken.update(self._sandbox_held_ports(now))
            skipped = []
            chosen = None
            candidates = [int(port)] if port is not None else list(range(int(lo), int(hi) + 1))
            for candidate in candidates:
                if candidate in protected:
                    skipped.append({"port": candidate, "cause": "protected-port", "occupantPid": None})
                    continue
                if candidate in taken:
                    skipped.append({"port": candidate, "cause": "lease-held", "occupantPid": None})
                    continue
                if not self.port_bindable(candidate):
                    owner_overridden = "listen_owner" in self.__dict__ and "listen_owners" not in self.__dict__
                    owners_found = (
                        [x for x in [self.listen_owner(candidate)] if x is not None]
                        if owner_overridden
                        else self.listen_owners(candidate)
                    )
                    skipped.append({
                        "port": candidate,
                        "cause": "occupied-foreign",
                        "occupantPid": owners_found[0] if owners_found else None,
                        "occupantPids": owners_found,
                    })
                    continue
                chosen = candidate
                break
            if chosen is None:
                cause = "protected-port" if port is not None and int(port) in protected else (
                    "occupied-foreign" if port is not None else "no-free-port"
                )
                self.append_trace(self._trace(
                    None, owner, session, service, port, None, "acquire", "refused", cause,
                ))
                return result(False, cause, 3, skipped=skipped[:20], owner=owner, session=session)
            logic_key = logical_service or service
            lease = {
                "schemaVersion": SCHEMA,
                "leaseId": new_id("apl-"),
                "owner": owner,
                "session": session,
                "service": service,
                "logicalService": logic_key,
                "generation": self._next_generation(logic_key),
                "bootTicks": self._current_boot_ticks(),
                "bindMode": "fixed" if port is not None else "reserved",
                "taskId": task_id,
                "buildHash": build_hash,
                "port": chosen,
                "pid": None,
                "processCreateTime": None,
                "killAllowed": False,
                "state": "reserved",
                "cause": None,
                "startedAt": iso(now),
                "endedAt": None,
                "expiresAt": iso(now + timedelta(seconds=int(ttl_seconds))),
                "logPath": None,
                "argvRedacted": [],
                "attempt": 1,
            }
            self._record_port_index(lease["leaseId"], chosen, owner, now)
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, service, chosen, None, "acquire", "ok", None,
            ))
            return result(
                True, lease=self._public_lease(lease), skipped=skipped[:20],
                traceId=trace["traceId"], owner=owner, session=session, port=chosen,
            )

    def _trace(self, lease, owner, session, service, port, pid, phase, end_status, cause,
               http_status=None, exception_type=None, attempt=1, started_at=None,
               log_start=None, log_end=None):
        now = iso(utc_now())
        return {
            "traceId": new_id("trc-"),
            "leaseId": None if lease is None else lease.get("leaseId"),
            "owner": owner,
            "session": session,
            "service": service,
            "port": port,
            "pid": pid,
            "startedAt": started_at or now,
            "endedAt": now,
            "endStatus": end_status,
            "httpStatus": http_status,
            "exceptionType": exception_type,
            "cause": cause,
            "phase": phase,
            "attempt": attempt,
            "logOffsetStart": log_start,
            "logOffsetEnd": log_end,
        }

    def _require_owned(self, lease_id, owner, session):
        owner = require_id(owner, "owner")
        session = require_id(session, "session")
        lease = self.load_lease(lease_id)
        if not self._owned(lease, owner, session):
            raise LeaseError("owner-mismatch", 3)
        return lease

    def release(self, owner, session, lease_id, *, expired_only=False, expected_generation=None):
        try:
            return self._release_owned(owner, session, lease_id, expired_only=expired_only,
                                       expected_generation=expected_generation)
        except LeaseError as exc:
            return result(False, exc.cause, exc.exit_code)

    def _release_owned(self, owner, session, lease_id, *, expired_only=False, expected_generation=None):
        with self.allocation_lock():
            lease = self._require_owned(lease_id, owner, session)
            stale = self._check_expected_generation(lease, expected_generation)
            if stale is not None:
                return stale
            if lease.get("state") == "cleanup_pending":
                return result(False, "cleanup-pending", 3, lease=self._public_lease(lease))
            if lease.get("pid") or lease.get("state") in {"running", "starting", "unhealthy"}:
                return result(False, "process-still-running", 3, lease=self._public_lease(lease))
            if lease.get("state") == "released":
                # A reconciler racing close must not claim another release.
                return result(not expired_only, "already-released", 3 if expired_only else 0,
                              lease=self._public_lease(lease), alreadyReleased=True)
            if expired_only:
                if lease.get("state") not in {"stopped", "expired"}:
                    expires = parse_iso(lease.get("expiresAt"))
                    if expires is None or expires >= utc_now():
                        return result(False, "lease-heartbeat-live-or-unverified", 3, lease=self._public_lease(lease))
            if lease.get("launcherPid"):
                # The venv launcher normally exits when its interpreter exits.
                # Observe it only. A reused or unobservable PID is never targeted.
                deadline = time.monotonic() + 1
                while True:
                    parent = self._probe_process(lease["launcherPid"])
                    if parent.get("status") == "exited":
                        break
                    if (parent.get("status") != "alive" or time.monotonic() >= deadline
                            or parent.get("createTime") != lease.get("launcherPidStart")):
                        return result(False, "launcher-exit-unconfirmed", 3, lease=self._public_lease(lease))
                    time.sleep(0.025)
            # Keep exclusive IPv4/IPv6 binds until the release is durable.
            # No listener alone is insufficient (reservation or TIME_WAIT).
            if not self.port_bindable(int(lease["port"])):
                return result(False, "port-release-unconfirmed", 3, lease=self._public_lease(lease))
            lease["state"] = "released"
            lease["endedAt"] = iso(utc_now())
            lease["cause"] = None
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
                "release", "released", None,
            ))
            return result(True, lease=self._public_lease(lease), traceId=trace["traceId"])

    def heartbeat(self, owner, session, lease_id, ttl_seconds=1800, expected_generation=None):
        if ttl_seconds < 30 or ttl_seconds > 86400:
            raise LeaseError("ttl-out-of-range")
        with self.allocation_lock():
            lease = self._require_owned(lease_id, owner, session)
            stale = self._check_expected_generation(lease, expected_generation)
            if stale is not None:
                return stale
            if lease.get("state") not in ACTIVE_STATES:
                return result(False, "lease-not-active", 3, lease=self._public_lease(lease))
            lease["expiresAt"] = iso(utc_now() + timedelta(seconds=int(ttl_seconds)))
            self.save_lease(lease)
            return result(True, lease=self._public_lease(lease))

    def _stop_locked(self, lease, owner, session):
        # Pending verification cleanup must never enter the force-stop path.
        if lease.get("state") == "cleanup_pending":
            return result(False, "cleanup-pending", 3, lease=self._public_lease(lease))
        pid = lease.get("pid")
        if lease.get("state") in {"stopped", "released"} and not pid:
            return result(True, lease=self._public_lease(lease), alreadyStopped=True)
        if lease.get("state") == "starting" or (not pid and lease.get("state") in {"running", "unhealthy"}):
            return result(False, "process-identity-unknown", 3, lease=self._public_lease(lease))
        if not pid:
            lease["state"] = "stopped"
            lease["killAllowed"] = False
            lease["endedAt"] = iso(utc_now())
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), None,
                "stop", "stopped", "process-missing",
            ))
            return result(True, cause="process-missing", lease=self._public_lease(lease),
                          traceId=trace["traceId"])
        boot = self._current_boot_ticks()
        if not boot or not lease.get("bootTicks") or not self._same_boot(lease["bootTicks"], boot):
            return result(False, "boot-unverified", 3, lease=self._public_lease(lease))
        if lease.get("port") in PROTECTED_PORTS or lease.get("state") not in {"running", "unhealthy", "failed"}:
            return result(False, "identity-unproven", 3, lease=self._public_lease(lease))
        probe = self._probe_process(pid)
        if probe.get("status") == "exited":
            lease["state"] = "stopped"
            lease["pid"] = None
            lease["killAllowed"] = False
            lease["endedAt"] = iso(utc_now())
            lease["cause"] = "process-missing"
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "stopped", "process-missing",
            ))
            return result(True, cause="process-missing", lease=self._public_lease(lease),
                          traceId=trace["traceId"])
        if probe.get("status") != "alive":
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "refused", "process-identity-unknown", exception_type="process-identity-unknown",
            ))
            return result(False, "process-identity-unknown", 3,
                          lease=self._public_lease(lease), traceId=trace["traceId"])
        expected = lease.get("processCreateTime")
        if not lease.get("killAllowed") or expected is None or probe.get("createTime") != expected:
            cause = "identity-unproven" if not lease.get("killAllowed") or expected is None else "pid-reused"
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "refused", cause, exception_type=cause,
            ))
            return result(False, cause, 3, lease=self._public_lease(lease), traceId=trace["traceId"])
        expected_exe = lease.get("processExe")
        if expected_exe:
            live_exe = probe.get("exe")
            if not live_exe:
                trace = self.append_trace(self._trace(
                    lease, owner, session, lease.get("service"), lease.get("port"), pid,
                    "stop", "refused", "identity-unproven", exception_type="identity-unproven",
                ))
                return result(False, "identity-unproven", 3,
                              lease=self._public_lease(lease), traceId=trace["traceId"])
            if _norm_exe_path(expected_exe) != _norm_exe_path(live_exe):
                trace = self.append_trace(self._trace(
                    lease, owner, session, lease.get("service"), lease.get("port"), pid,
                    "stop", "refused", "pid-reused", exception_type="pid-reused",
                ))
                return result(False, "pid-reused", 3,
                              lease=self._public_lease(lease), traceId=trace["traceId"])
        port = lease.get("port")
        if port is not None:
            complete, owners_found = self._inspect_listeners(int(port))
            if not complete:
                trace = self.append_trace(self._trace(
                    lease, owner, session, lease.get("service"), port, pid,
                    "stop", "refused", "listener-ownership-unproven",
                    exception_type="listener-ownership-unproven",
                ))
                return result(False, "listener-ownership-unproven", 3,
                              lease=self._public_lease(lease), traceId=trace["traceId"])
            if owners_found:
                foreign_listeners = [lp for lp in owners_found if int(lp) != int(pid)]
                if foreign_listeners:
                    trace = self.append_trace(self._trace(
                        lease, owner, session, lease.get("service"), port, pid,
                        "stop", "refused", "ambiguous-listener",
                        exception_type="ambiguous-listener",
                    ))
                    return result(
                        False, "ambiguous-listener", 3,
                        lease=self._public_lease(lease), traceId=trace["traceId"],
                        occupantPids=owners_found,
                    )
        again = self._probe_process(pid)
        if again.get("status") == "exited":
            lease["state"] = "stopped"
            lease["pid"] = None
            lease["killAllowed"] = False
            lease["endedAt"] = iso(utc_now())
            lease["cause"] = None
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "stopped", None,
            ))
            return result(True, lease=self._public_lease(lease), traceId=trace["traceId"], stoppedPid=pid)
        if (again.get("status") != "alive"
                or again.get("createTime") != expected
                or (expected_exe and _norm_exe_path(again.get("exe")) != _norm_exe_path(expected_exe))):
            cause = "process-identity-unknown" if again.get("status") != "alive" else "pid-reused"
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "refused", cause, exception_type=cause,
            ))
            return result(False, cause, 3, lease=self._public_lease(lease),
                          traceId=trace["traceId"])
        if os.name == "nt":
            term_outcome = self._terminate_verified_tree_win32(pid, expected, expected_exe)
            if term_outcome not in ("terminated-handle", "already-exited"):
                mapped = "process-identity-unknown" if term_outcome == "access-denied" else term_outcome
                trace = self.append_trace(self._trace(
                    lease, owner, session, lease.get("service"), lease.get("port"), pid,
                    "stop", "refused", mapped, exception_type=mapped,
                ))
                return result(False, mapped, 3, lease=self._public_lease(lease), traceId=trace["traceId"])
        else:
            self.kill_process(pid)
        deadline = time.monotonic() + 3
        while True:
            current = self._probe_process(pid)
            if current.get("status") == "exited":
                break
            if current.get("status") != "alive" or current.get("createTime") != expected:
                return result(False, "stop-unconfirmed", 4, lease=self._public_lease(lease))
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if current.get("status") != "exited":
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), pid,
                "stop", "failed", "stop-failed", exception_type="StopFailed",
            ))
            return result(False, "stop-failed", 4, lease=self._public_lease(lease),
                          traceId=trace["traceId"])
        lease["state"] = "stopped"
        lease["pid"] = None
        lease["killAllowed"] = False
        lease["endedAt"] = iso(utc_now())
        lease["cause"] = None
        self.save_lease(lease)
        trace = self.append_trace(self._trace(
            lease, owner, session, lease.get("service"), lease.get("port"), pid,
            "stop", "stopped", None,
        ))
        return result(True, lease=self._public_lease(lease), traceId=trace["traceId"], stoppedPid=pid)

    def stop(self, owner, session, lease_id, expected_generation=None, *, expected_snapshot=None):
        try:
            with self.allocation_lock():
                lease = self._require_owned(lease_id, owner, session)
                stale = self._check_expected_generation(lease, expected_generation)
                if stale is not None:
                    return stale
                if expected_snapshot is not None:
                    fields = ("leaseId", "generation", "bootTicks", "taskId", "service", "port",
                              "pid", "processCreateTime", "processExe")
                    if any(lease.get(k) != expected_snapshot.get(k) for k in fields):
                        return result(False, "lease-changed", 3, lease=self._public_lease(lease))
                return self._stop_locked(lease, owner, session)
        except LeaseError as exc:
            return result(False, exc.cause, exc.exit_code)

    def close(self, owner, session, lease_id, expected_generation=None, *, expected_snapshot=None):
        stopped = self.stop(owner, session, lease_id, expected_generation=expected_generation,
                            expected_snapshot=expected_snapshot)
        if not stopped["ok"]:
            return stopped
        generation = stopped["lease"].get("generation")
        released = self.release(owner, session, lease_id, expected_generation=generation)
        released["stopped"] = stopped
        return released

    def http_probe(self, url, timeout):
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = int(response.status)
                ok = 200 <= status < 300
                return {
                    "ok": ok,
                    "httpStatus": status,
                    "cause": None if ok else "http-failed",
                    "exceptionType": None if ok else "HTTPError",
                }
        except urllib.error.HTTPError as exc:
            return {
                "ok": False, "httpStatus": int(exc.code), "cause": "http-failed",
                "exceptionType": "HTTPError",
            }
        except urllib.error.URLError as exc:
            reason = exc.reason
            timed_out = isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower()
            return {
                "ok": False,
                "httpStatus": None,
                "cause": "timeout" if timed_out else "http-unreachable",
                "exceptionType": type(reason).__name__ if reason is not None else "URLError",
            }
        except (TimeoutError, socket.timeout):
            return {"ok": False, "httpStatus": None, "cause": "timeout", "exceptionType": "TimeoutError"}

    def _health_url(self, template, port):
        url = substitute(template, {"port": int(port)})
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "http" or host not in {"127.0.0.1", "localhost"}:
            raise LeaseError("health-url-not-loopback")
        if parsed.port != int(port):
            raise LeaseError("health-url-port")
        return url

    def _log_size(self, lease_id):
        path = self.log_path(lease_id)
        if not path.is_file():
            return 0
        return path.stat().st_size

    def _log_text(self, lease_id, start=0, end=None):
        path = self.log_path(lease_id)
        if not path.is_file():
            return ""
        data = path.read_bytes()
        start = max(0, int(start or 0))
        end = len(data) if end is None else min(len(data), int(end))
        return redact(data[start:end].decode("utf-8", errors="replace"))

    def _classify_exit(self, excerpt, code):
        lowered = excerpt.lower()
        if (
            "address already in use" in lowered
            or "eaddrinuse" in lowered
            or "10048" in lowered
            or "only one usage of each socket address" in lowered
        ):
            return "port-conflict", "AddressInUse"
        return "start-failed", "Exit_" + str(code)

    def start(self, owner, session, lease_id, argv, health_url="http://127.0.0.1:{port}/",
              health_timeout=5, cwd=None, expected_generation=None):
        if not argv or not all(isinstance(item, str) and item for item in argv):
            raise LeaseError("command-required")
        started_at = iso(utc_now())
        with self.allocation_lock():
            lease = self._require_owned(lease_id, owner, session)
            stale = self._check_expected_generation(lease, expected_generation)
            if stale is not None:
                return stale
            if lease.get("state") != "reserved":
                return result(False, "lease-not-reserved", 3, lease=self._public_lease(lease))
            boot = self._current_boot_ticks()
            if not boot or not lease.get("bootTicks") or not self._same_boot(lease["bootTicks"], boot):
                return result(False, "boot-unverified", 3, lease=self._public_lease(lease))
            snap_gen = lease.get("generation")
            port = int(lease["port"])
            url = self._health_url(health_url, port)
            lease["state"] = "starting"
            self.save_lease(lease)
            values = {
                "port": port,
                "lease": lease["leaseId"],
                "owner": owner,
                "session": session,
                "service": lease.get("service"),
            }
            expanded = [substitute(item, values) for item in argv]
            log_path = self.log_path(lease["leaseId"])
            log_path.parent.mkdir(parents=True, exist_ok=True)
            work = Path(cwd) if cwd else self.root
            if not work.is_dir():
                lease["state"] = "failed"
                lease["cause"] = "cwd-missing"
                self.save_lease(lease)
                return result(False, "cwd-missing", 2, lease=self._public_lease(lease))
        log_start = self._log_size(lease["leaseId"])
        env = os.environ.copy()
        env.update({
            "AWX_AGENT_PORT": str(port),
            "AWX_AGENT_LEASE": lease["leaseId"],
            "AWX_AGENT_OWNER": owner,
            "AWX_AGENT_SESSION": session,
            "AWX_AGENT_SERVICE": lease.get("service") or "",
            "PYTHONUNBUFFERED": "1",
        })
        flags = {}
        if os.name == "nt":
            flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            log_handle = open(log_path, "ab", buffering=0)
            try:
                proc = subprocess.Popen(
                    expanded,
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    cwd=str(work),
                    env=env,
                    **flags,
                )
            finally:
                log_handle.close()
        except OSError as exc:
            with self.allocation_lock():
                lease = self.load_lease(lease_id)
                if not self._owned(lease, owner, session):
                    raise LeaseError("owner-mismatch", 3) from exc
                stale_exc = self._check_expected_generation(lease, expected_generation)
                if stale_exc is not None or lease.get("generation") != snap_gen:
                    return result(False, "stale-generation", 3, lease=self._public_lease(lease))
                lease["state"] = "failed"
                lease["cause"] = "start-failed"
                lease["endedAt"] = iso(utc_now())
                self.save_lease(lease)
                trace = self.append_trace(self._trace(
                    lease, owner, session, lease.get("service"), port, None, "start",
                    "failed", "start-failed", exception_type=type(exc).__name__,
                    started_at=started_at, log_start=log_start, log_end=self._log_size(lease_id),
                ))
            return result(False, "start-failed", 4, lease=self._public_lease(lease),
                          traceId=trace["traceId"], exceptionType=type(exc).__name__)
        identity = self.process_identity(proc.pid)
        with self.allocation_lock():
            lease = self.load_lease(lease_id)
            if (self._owned(lease, owner, session) and lease.get("generation") == snap_gen
                    and lease.get("state") == "starting" and not lease.get("pid")):
                lease["pid"] = int(proc.pid)
                lease["processCreateTime"] = None if identity is None else identity.get("createTime")
                lease["processExe"] = None if identity is None else identity.get("exe")
                lease["killAllowed"] = identity is not None and identity.get("createTime") is not None
                lease["argvRedacted"] = [redact(item)[:180] for item in expanded]
                lease["logPath"] = "var/agent-port-lease/logs/" + lease["leaseId"] + ".log"
                self.save_lease(lease)
        probe = self._wait_healthy(proc, url, float(health_timeout), lease_id)
        child_receipt = None
        if os.name == "nt" and proc.poll() is None:
            complete, observed_owners = self._inspect_listeners(port)
            # CPython's Windows venv redirector waits for a separate interpreter.
            # Record the one listener while the original Popen is still live.
            base = _norm_exe_path(getattr(sys, "_base_executable", None))
            launcher = _norm_exe_path(sys.executable)
            if (complete and len(observed_owners) == 1 and observed_owners[0] != proc.pid
                    and sys.prefix != sys.base_prefix and base and base != launcher
                    and identity and identity.get("exe") == launcher
                    and _norm_exe_path(expanded[0]) == launcher):
                issued = self.issue_launch_receipt(owner, session, proc, port, lease["service"],
                                                   task_id=lease.get("taskId") or lease_id,
                                                   listener_pid=observed_owners[0])
                candidate = issued.get("receipt") or {}
                if (issued["ok"] and candidate.get("exe")
                        and candidate["launcherPidStart"] == identity.get("createTime")
                        and candidate["pid"] in self._owned_pid_tree(proc.pid, identity["createTime"], direct_only=True)):
                    try:
                        # Windows reports the resolved image path. The venv's
                        # interpreter path may reach the same file via a junction.
                        if os.path.samefile(candidate["exe"], base):
                            child_receipt = candidate
                    except OSError:
                        pass  # No file identity means no delegated stop.
            if probe["ok"] and (not complete or not observed_owners or not identity):
                probe.update(ok=False, cause="listener-ownership-unproven", exceptionType="ListenerProbeIncomplete")
            elif probe["ok"] and not child_receipt and set(observed_owners) != {int(proc.pid)}:
                probe.update(ok=False, cause="foreign-port-hijack", exceptionType="ForeignListenerError")
        elif os.name == "nt" and probe["ok"]:
            probe.update(ok=False, cause="process-missing", exceptionType="ProcessExited")
        if proc.poll() is None:
            # Lease stop uses pid plus create time. Drop this handle so the
            # starter can exit without reaping a server that is still in use.
            proc.returncode = 0
        log_end = self._log_size(lease_id)
        with self.allocation_lock():
            lease = self.load_lease(lease_id)
            if not self._owned(lease, owner, session):
                raise LeaseError("owner-mismatch", 3)
            stale_after = self._check_expected_generation(lease, expected_generation)
            if stale_after is not None or lease.get("generation") != snap_gen:
                # The PID may now be in use by a different task. Keep the original
                # launch evidence, never target a stale PID or a replacement lease.
                return result(False, "stale-generation", 3, lease=self._public_lease(lease),
                              cleanup="HOLD", launchPid=proc.pid)
            if lease.get("state") != "starting" or lease.get("pid") != proc.pid:
                return result(False, "lease-changed", 3, lease=self._public_lease(lease),
                              cleanup="HOLD", launchPid=proc.pid)
            if child_receipt:
                lease.update(pid=child_receipt["pid"], processCreateTime=child_receipt["pidStart"],
                             processExe=child_receipt["exe"], receiptId=child_receipt["receiptId"],
                             launcherPid=child_receipt["launcherPid"],
                             launcherPidStart=child_receipt["launcherPidStart"])
            lease["state"] = "running" if probe["ok"] else "failed"
            lease["cause"] = probe.get("cause")
            if not probe["ok"]:
                lease["endedAt"] = iso(utc_now())
            self.save_lease(lease)
            if not probe["ok"] and lease.get("pid"):
                stopped = self._stop_locked(lease, owner, session)
                lease = self.load_lease(lease_id)
                if stopped["ok"]:
                    lease["state"] = "failed"
                    lease["cause"] = probe.get("cause")
                    self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), port, proc.pid, "health",
                "ok" if probe["ok"] else ("timeout" if probe.get("cause") == "timeout" else "failed"),
                probe.get("cause"), http_status=probe.get("httpStatus"),
                exception_type=probe.get("exceptionType"), started_at=started_at,
                log_start=log_start, log_end=log_end,
            ))
        return result(
            probe["ok"], None if probe["ok"] else probe.get("cause"),
            0 if probe["ok"] else 4,
            lease=self._public_lease(lease), traceId=trace["traceId"],
            httpStatus=probe.get("httpStatus"), exceptionType=probe.get("exceptionType"),
            healthUrl=url,
        )

    def _wait_healthy(self, proc, url, timeout, lease_id):
        deadline = time.monotonic() + max(0.2, timeout)
        last = {"ok": False, "cause": "timeout", "exceptionType": "TimeoutError", "httpStatus": None}
        while True:
            code = proc.poll()
            if code is not None:
                excerpt = self._log_text(lease_id)
                cause, exception_type = self._classify_exit(excerpt[-4000:], code)
                return {"ok": False, "cause": cause, "exceptionType": exception_type, "httpStatus": None}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return last
            last = self.http_probe(url, timeout=min(0.5, remaining))
            if last["ok"] or last["cause"] == "http-failed":
                return last
            if time.monotonic() >= deadline:
                last = dict(last)
                last["cause"] = "timeout"
                last["exceptionType"] = last.get("exceptionType") or "TimeoutError"
                return last
            time.sleep(0.1)

    def health(self, owner, session, lease_id, health_url="http://127.0.0.1:{port}/", timeout=3,
               expected_generation=None):
        with self.allocation_lock():
            lease = self._require_owned(lease_id, owner, session)
            stale = self._check_expected_generation(lease, expected_generation)
            if stale is not None:
                return stale
            snap_gen = lease.get("generation")
            snap_pid = lease.get("pid")
            snap_ct = lease.get("processCreateTime")
            url = self._health_url(health_url, int(lease["port"]))
        probe = self.http_probe(url, float(timeout))
        with self.allocation_lock():
            current = self.load_lease(lease_id)
            if not self._owned(current, owner, session):
                raise LeaseError("owner-mismatch", 3)
            stale_after = self._check_expected_generation(current, expected_generation)
            if stale_after is not None:
                return stale_after
            if (current.get("generation") != snap_gen
                    or current.get("pid") != snap_pid
                    or current.get("processCreateTime") != snap_ct):
                return result(False, "stale-generation", 3, lease=self._public_lease(current))
            lease = current
            end_status = "ok" if probe["ok"] else ("timeout" if probe["cause"] == "timeout" else "failed")
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
                "health", end_status, probe.get("cause"), http_status=probe.get("httpStatus"),
                exception_type=probe.get("exceptionType"),
            ))
            if not probe["ok"] and lease.get("state") == "running":
                lease["state"] = "unhealthy"
                lease["cause"] = probe.get("cause")
                self.save_lease(lease)
            return result(
                probe["ok"], None if probe["ok"] else probe.get("cause"), 0 if probe["ok"] else 4,
                lease=self._public_lease(lease), traceId=trace["traceId"],
                httpStatus=probe.get("httpStatus"), exceptionType=probe.get("exceptionType"),
            )

    def verify(self, owner, session, lease_id, argv=None, health_url="http://127.0.0.1:{port}/",
               timeout=5, expected_generation=None):
        with self.allocation_lock():
            lease = self._require_owned(lease_id, owner, session)
            stale = self._check_expected_generation(lease, expected_generation)
            if stale is not None:
                return stale
            snap_gen = lease.get("generation")
            snap_pid = lease.get("pid")
            snap_ct = lease.get("processCreateTime")
        if not argv:
            health_kwargs = {"health_url": health_url, "timeout": timeout}
            if expected_generation is not None:
                health_kwargs["expected_generation"] = expected_generation
            probed = self.health(owner, session, lease_id, **health_kwargs)
            if probed.get("cause") == "stale-generation":
                return probed
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
                "verify", "ok" if probed["ok"] else "failed", probed.get("cause"),
                http_status=probed.get("httpStatus"), exception_type=probed.get("exceptionType"),
            ))
            probed["traceId"] = trace["traceId"]
            probed["verifyMode"] = "health-confirm"
            return probed
        values = {
            "port": lease.get("port"),
            "lease": lease["leaseId"],
            "owner": owner,
            "session": session,
        }
        expanded = [substitute(item, values) for item in argv]
        try:
            completed = subprocess.run(
                expanded, cwd=str(self.root), capture_output=True,
                timeout=float(timeout), check=False,
            )
        except subprocess.TimeoutExpired:
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
                "verify", "timeout", "timeout", exception_type="TimeoutExpired",
            ))
            return result(False, "timeout", 4, lease=self._public_lease(lease), traceId=trace["traceId"],
                          exceptionType="TimeoutExpired", verifyMode="command")
        except OSError as exc:
            trace = self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
                "verify", "failed", "verify-failed", exception_type=type(exc).__name__,
            ))
            return result(False, "verify-failed", 4, lease=self._public_lease(lease),
                          traceId=trace["traceId"], exceptionType=type(exc).__name__,
                          verifyMode="command")
        with self.allocation_lock():
            current = self.load_lease(lease_id)
            if not self._owned(current, owner, session):
                raise LeaseError("owner-mismatch", 3)
            stale_after = self._check_expected_generation(current, expected_generation)
            if stale_after is not None:
                return stale_after
            if (current.get("generation") != snap_gen
                    or current.get("pid") != snap_pid
                    or current.get("processCreateTime") != snap_ct):
                return result(False, "stale-generation", 3, lease=self._public_lease(current))
            lease = current
        ok = completed.returncode == 0
        cause = None if ok else "verify-failed"
        trace = self.append_trace(self._trace(
            lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
            "verify", "ok" if ok else "failed", cause,
            exception_type=None if ok else "Exit_" + str(completed.returncode),
        ))
        return result(ok, cause, 0 if ok else 4, lease=self._public_lease(lease),
                      traceId=trace["traceId"], verifyMode="command",
                      exceptionType=None if ok else "Exit_" + str(completed.returncode))

    def trace_add(self, owner, session, lease_id, http_status=None, end_status="recorded",
                  exception_type=None, cause=None, phase="request"):
        lease = self._require_owned(lease_id, owner, session)
        offset = self._log_size(lease_id)
        trace = self.append_trace(self._trace(
            lease, owner, session, lease.get("service"), lease.get("port"), lease.get("pid"),
            phase, end_status, cause, http_status=http_status, exception_type=exception_type,
            log_start=offset, log_end=offset,
        ))
        return result(True, trace=trace, traceId=trace["traceId"])

    def trace_query(self, owner=None, session=None, lease_id=None, trace_id=None, cause=None):
        rows = []
        for row in self.read_traces():
            if owner and row.get("owner") != owner:
                continue
            if session and row.get("session") != session:
                continue
            if lease_id and row.get("leaseId") != lease_id:
                continue
            if trace_id and row.get("traceId") != trace_id:
                continue
            if cause and row.get("cause") != cause:
                continue
            rows.append({key: row.get(key) for key in TRACE_KEYS})
        return result(True, traces=rows[-200:], count=len(rows))

    def diagnose(self, action, owner, session, lease_id=None, trace_id=None, lines=80,
                 follow_seconds=0, window_bytes=4000):
        if action == "trace":
            return self.trace_query(owner=owner, session=session, trace_id=trace_id, lease_id=lease_id)
        require_id(owner or "", "owner")
        require_id(session or "", "session")
        if action == "tail":
            lease = self._require_owned(lease_id, owner, session)
            return self._tail(lease, int(lines), float(follow_seconds))
        if action == "around":
            return self._around(owner, session, lease_id, trace_id, int(window_bytes))
        raise LeaseError("diagnose-action")

    def _tail(self, lease, lines, follow_seconds):
        path = self.log_path(lease["leaseId"])
        collected = []
        deadline = time.monotonic() + max(0.0, follow_seconds)

        def snapshot():
            if not path.is_file():
                return []
            text = redact(path.read_text(encoding="utf-8", errors="replace"))
            return text.splitlines()[-lines:]

        collected = snapshot()
        while time.monotonic() < deadline:
            time.sleep(0.2)
            collected = snapshot()
        return result(
            True, lease=self._public_lease(lease), lines=collected,
            logPath=lease.get("logPath"), followedSeconds=follow_seconds,
        )

    def _around(self, owner, session, lease_id, trace_id, window_bytes):
        matches = self.trace_query(owner=owner, session=session, lease_id=lease_id, trace_id=trace_id)
        chosen = None
        for row in self.read_traces():
            if trace_id and row.get("traceId") != trace_id:
                continue
            if lease_id and row.get("leaseId") != lease_id:
                continue
            if owner and row.get("owner") != owner:
                continue
            if session and row.get("session") != session:
                continue
            chosen = row
            if trace_id:
                break
        if chosen is None:
            return result(False, "trace-not-found", 3, traces=matches["traces"])
        target = chosen.get("leaseId")
        if target:
            require_id(target, "lease")
            start = chosen.get("logOffsetStart")
            end = chosen.get("logOffsetEnd")
            if start is None:
                start = 0
            pad_start = max(0, int(start) - window_bytes)
            pad_end = None if end is None else int(end) + window_bytes
            excerpt = self._log_text(target, pad_start, pad_end)[:8000]
        else:
            excerpt = ""
        return result(True, trace={key: chosen.get(key) for key in TRACE_KEYS}, excerpt=excerpt)

    def status(self, owner=None, session=None):
        rows = []
        for lease in self.list_leases():
            if owner and lease.get("owner") != owner:
                continue
            if session and lease.get("session") != session:
                continue
            rows.append(self._public_lease(lease))
        return result(True, leases=rows, count=len(rows), store="var/agent-port-lease")

    def reap(self, owner, session, expected_generation=None):
        owner = require_id(owner, "owner")
        session = require_id(session, "session")
        closed = []
        skipped = []
        for lease in self.list_leases():
            if not self._owned(lease, owner, session):
                continue
            if lease.get("state") not in ACTIVE_STATES or self.holds_port(lease):
                continue
            # Expiry alone cannot authorize a stop. Recheck heartbeat and
            # generation under the allocation lock before returning a vacancy.
            generation = expected_generation if expected_generation is not None else lease.get("generation")
            outcome = self.release(owner, session, lease["leaseId"], expired_only=True,
                                   expected_generation=generation)
            (closed if outcome["ok"] else skipped).append({
                "leaseId": lease["leaseId"],
                "port": lease.get("port"),
                "cause": outcome.get("cause"),
            })
        return result(True, closed=closed, skipped=skipped)

    def issue_launch_receipt(self, owner, session, proc, port, service="agent-server",
                             logical_service=None, task_id=None, build_hash=None, listener_pid=None):
        owner = require_id(owner, "owner")
        session = require_id(session, "session")
        service = require_id(service, "service")
        port = int(port)
        if not 1 <= port <= 65535:
            raise LeaseError("port-range")
        if port in PROTECTED_PORTS:
            return result(False, "protected-port", 3, owner=owner, session=session, port=port)
        if not isinstance(proc, subprocess.Popen) or proc.poll() is not None:
            return result(False, "process-missing", 3, owner=owner, session=session, port=port)
        launcher_probe = self._probe_process(proc.pid)
        if launcher_probe.get("status") != "alive" or launcher_probe.get("createTime") is None:
            return result(False, "process-missing", 3, owner=owner, session=session, port=port)
        owned_tree = self._owned_pid_tree(proc.pid, launcher_probe["createTime"])
        complete, listeners = self._inspect_listeners(port)
        if not complete:
            return result(False, "listener-ownership-unproven", 3, owner=owner, session=session, port=port)
        foreign_listeners = [lp for lp in listeners if lp not in owned_tree]
        if foreign_listeners:
            return result(False, "ambiguous-listener", 3, owner=owner, session=session,
                          port=port, occupantPids=listeners)
        if listener_pid is not None:
            target_pid = int(listener_pid)
            if target_pid not in owned_tree or target_pid not in listeners:
                return result(False, "listener-pid-mismatch", 3, owner=owner, session=session,
                              port=port, occupantPids=listeners)
        else:
            owned_listeners = [lp for lp in listeners if lp in owned_tree]
            if len(owned_listeners) == 1:
                target_pid = owned_listeners[0]
            elif int(proc.pid) in owned_listeners:
                target_pid = int(proc.pid)
            elif len(owned_listeners) > 1:
                return result(False, "ambiguous-listener", 3, owner=owner, session=session,
                              port=port, occupantPids=listeners)
            else:
                return result(False, "listener-pid-mismatch", 3, owner=owner, session=session,
                              port=port, occupantPids=listeners)
        target_probe = self._probe_process(target_pid)
        if target_probe.get("status") != "alive" or target_probe.get("createTime") is None:
            return result(False, "process-missing", 3, owner=owner, session=session, port=port)
        receipt_id = new_id("rcpt-")
        rcpt_dir = self.store / "receipts"
        rcpt_dir.mkdir(parents=True, exist_ok=True)
        rcpt_path = rcpt_dir / (receipt_id + ".json")
        receipt_doc = {
            "schemaVersion": LAUNCH_RECEIPT_SCHEMA,
            "receiptId": receipt_id,
            "rootKey": _norm_root_key(self.root),
            "owner": owner,
            "session": session,
            "service": service,
            "logicalService": logical_service or service,
            "taskId": task_id,
            "buildHash": build_hash,
            "port": port,
            "pid": int(target_pid),
            "launcherPid": int(proc.pid),
            "pidStart": int(target_probe["createTime"]),
            "launcherPidStart": int(launcher_probe["createTime"]),
            "exe": target_probe.get("exe"),
            "issuedAt": iso(utc_now()),
        }
        tmp = rcpt_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(receipt_doc, ensure_ascii=True, indent=2), encoding="utf-8")
        os.replace(tmp, rcpt_path)
        return result(
            True, receiptId=receipt_id, receiptPath=str(rcpt_path),
            receipt=receipt_doc, pid=int(target_pid), port=port,
        )

    def _load_trusted_launch_receipt(self, raw_receipt):
        if isinstance(raw_receipt, dict) or not isinstance(raw_receipt, (str, os.PathLike)):
            return None, "receipt-untrusted"
        raw_text = str(raw_receipt).strip()
        if not raw_text:
            return None, "receipt-untrusted"
        candidate = Path(raw_text)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        try:
            root_st = os.lstat(self.root)
        except OSError:
            return None, "receipt-untrusted"
        if _is_link_or_reparse(root_st) or not stat.S_ISDIR(root_st.st_mode):
            return None, "receipt-untrusted"
        receipts_dir = self.store / "receipts"
        g2_dir = self.root / "run" / "g2-runtime"
        jailed_path = None
        kind = None
        cand_norm = os.path.normcase(os.path.abspath(str(candidate)))
        rcpt_base_norm = os.path.normcase(os.path.abspath(str(receipts_dir))).rstrip("\\/")
        g2_base_norm = os.path.normcase(os.path.abspath(str(g2_dir))).rstrip("\\/")
        if cand_norm.startswith(rcpt_base_norm + os.sep):
            if not Path(cand_norm).name.startswith("rcpt-") or not Path(cand_norm).name.endswith(".json"):
                return None, "receipt-untrusted"
            # Walk EVERY ancestor component starting from self.root (including var/agent-port-lease/receipts)
            jailed_path = _verify_jailed_regular_file(self.root, candidate)
            if jailed_path is None:
                try:
                    exists_plain = os.path.lexists(candidate)
                except OSError:
                    exists_plain = False
                return None, ("receipt-untrusted" if exists_plain else "receipt-invalid")
            kind = "issued"
        elif cand_norm.startswith(g2_base_norm + os.sep):
            # Walk EVERY ancestor component starting from self.root (including run and run/g2-runtime)
            jailed_path = _verify_jailed_regular_file(self.root, candidate)
            if jailed_path is None:
                try:
                    exists_plain = os.path.lexists(candidate)
                except OSError:
                    exists_plain = False
                return None, ("receipt-untrusted" if exists_plain else "receipt-invalid")
            rel_g2 = jailed_path.relative_to(Path(os.path.abspath(str(g2_dir)))).as_posix()
            if rel_g2 not in ("main.json", "dev.json", "candidate.json") and not (
                rel_g2.startswith("runs/") and rel_g2.endswith("/process.json") and rel_g2.count("/") == 2
            ):
                return None, "receipt-untrusted"
            kind = "g2-runtime"
        else:
            return None, "receipt-untrusted"
        try:
            st1 = os.lstat(jailed_path)
            raw_bytes = jailed_path.read_bytes()
            st2 = os.lstat(jailed_path)
        except OSError:
            return None, "receipt-invalid"
        if (_is_link_or_reparse(st1) or _is_link_or_reparse(st2)
                or st1.st_size != st2.st_size or st1.st_mtime_ns != st2.st_mtime_ns):
            return None, "receipt-untrusted"
        try:
            doc = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError):
            return None, "receipt-invalid"
        if not isinstance(doc, dict):
            return None, "receipt-invalid"
        doc = dict(doc)
        doc["_trustedKind"] = kind
        doc["_trustedPath"] = str(jailed_path)
        return doc, None

    def register_bound(self, owner, session, port, pid, service="agent-server",
                       ttl_seconds=1800, extra_protected=(), logical_service=None,
                       task_id=None, build_hash=None, launch_receipt=None):
        owner = require_id(owner, "owner")
        session = require_id(session, "session")
        service = require_id(service, "service")
        port = int(port)
        pid = int(pid)
        if not 1 <= port <= 65535:
            raise LeaseError("port-range")
        if ttl_seconds < 30 or ttl_seconds > 86400:
            raise LeaseError("ttl-out-of-range")
        protected = set(PROTECTED_PORTS)
        protected.update(int(item) for item in extra_protected)
        if launch_receipt is None:
            return result(False, "receipt-required", 3, port=port, owner=owner, session=session)
        if port in protected:
            self.append_trace(self._trace(
                None, owner, session, service, port, pid, "register-bound", "refused", "protected-port",
            ))
            return result(False, "protected-port", 3, owner=owner, session=session, port=port)
        receipt_doc, rcpt_err = self._load_trusted_launch_receipt(launch_receipt)
        if rcpt_err is not None:
            self.append_trace(self._trace(
                None, owner, session, service, port, pid, "register-bound", "refused", rcpt_err,
            ))
            return result(False, rcpt_err, 3, port=port, owner=owner, session=session)
        trusted_kind = receipt_doc.get("_trustedKind")
        receipt_id = receipt_doc.get("receiptId") or Path(receipt_doc["_trustedPath"]).stem
        if trusted_kind == "issued":
            if (receipt_doc.get("schemaVersion") != LAUNCH_RECEIPT_SCHEMA
                    or receipt_doc.get("rootKey") != _norm_root_key(self.root)
                    or receipt_doc.get("owner") != owner
                    or receipt_doc.get("session") != session):
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
            if receipt_doc.get("taskId") is not None and task_id is not None and receipt_doc.get("taskId") != task_id:
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
        elif trusted_kind == "g2-runtime":
            if receipt_doc.get("role") not in ("main", "dev", "candidate") or not _norm_exe_path(receipt_doc.get("exe")):
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
        try:
            r_pid = int(receipt_doc.get("pid"))
            r_port = int(receipt_doc.get("port"))
            r_start = int(receipt_doc.get("pidStart"))
        except (TypeError, ValueError):
            return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
        with self.allocation_lock():
            now = utc_now()
            taken = set()
            for existing in self.list_leases():
                if (task_id and existing.get("state") in ACTIVE_STATES
                        and self._owned(existing, owner, session)
                        and existing.get("taskId") == task_id):
                    if (int(existing.get("port") or -1) == port
                            and int(existing.get("pid") or -1) == pid
                            and r_pid == pid and r_port == port):
                        if self._same_process(pid, existing.get("processCreateTime")):
                            return result(True, lease=self._public_lease(existing),
                                          duplicateDelivery=True, owner=owner, session=session, port=port)
                    return result(False, "duplicate-task-conflict", 3,
                                  lease=self._public_lease(existing), port=port)
                if existing.get("state") in ACTIVE_STATES and existing.get("receiptId") == receipt_id:
                    if (self._owned(existing, owner, session)
                            and int(existing.get("port") or -1) == port
                            and int(existing.get("pid") or -1) == pid
                            and self._same_process(pid, existing.get("processCreateTime"))):
                        return result(True, lease=self._public_lease(existing),
                                      duplicateDelivery=True, owner=owner, session=session, port=port)
                    return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
                if self.holds_port(existing, now):
                    taken.add(int(existing["port"]))
            if r_pid != pid or r_port != port:
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
            taken.update(self._quarantined_corrupt_ports())
            taken.update(self._sandbox_held_ports(now))
            if port in taken:
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid, "register-bound", "refused", "lease-held",
                ))
                return result(False, "lease-held", 3, owner=owner, session=session, port=port)
            probe = self._probe_process(pid)
            if probe.get("status") == "unknown":
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid, "register-bound", "refused", "process-identity-unknown",
                ))
                return result(False, "process-identity-unknown", 3, owner=owner, session=session, port=port)
            if probe.get("status") != "alive" or probe.get("createTime") is None:
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid, "register-bound", "refused", "process-missing",
                ))
                return result(False, "process-missing", 3, owner=owner, session=session, port=port)
            if r_start != int(probe["createTime"]):
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
            r_exe = _norm_exe_path(receipt_doc.get("exe"))
            live_exe = _norm_exe_path(probe.get("exe"))
            if r_exe and (not live_exe or r_exe != live_exe):
                return result(False, "receipt-mismatch", 3, owner=owner, session=session, port=port)
            complete, owners_found = self._inspect_listeners(port)
            if not complete:
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid,
                    "register-bound", "refused", "listener-ownership-unproven",
                ))
                return result(False, "listener-ownership-unproven", 3,
                              owner=owner, session=session, port=port)
            owned_tree = self._owned_pid_tree(pid, probe["createTime"])
            if pid not in owners_found:
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid, "register-bound", "refused", "listener-pid-mismatch",
                ))
                return result(False, "listener-pid-mismatch", 3,
                              owner=owner, session=session, port=port, occupantPids=owners_found)
            foreign_listeners = [lp for lp in owners_found if lp not in owned_tree]
            if foreign_listeners:
                self.append_trace(self._trace(
                    None, owner, session, service, port, pid, "register-bound", "refused", "ambiguous-listener",
                ))
                return result(False, "ambiguous-listener", 3,
                              owner=owner, session=session, port=port, occupantPids=owners_found)
            logic_key = logical_service or service
            lease = {
                "schemaVersion": SCHEMA,
                "leaseId": new_id("apl-"),
                "owner": owner,
                "session": session,
                "service": service,
                "logicalService": logic_key,
                "generation": self._next_generation(logic_key),
                "bootTicks": self._current_boot_ticks(),
                "bindMode": "ephemeral",
                "taskId": task_id,
                "buildHash": build_hash,
                "receiptId": receipt_id,
                "port": port,
                "pid": pid,
                "processCreateTime": probe.get("createTime"),
                "processExe": live_exe,
                "killAllowed": True,
                "state": "running",
                "cause": None,
                "startedAt": iso(now),
                "endedAt": None,
                "expiresAt": iso(now + timedelta(seconds=int(ttl_seconds))),
                "logPath": None,
                "argvRedacted": [],
                "attempt": 1,
            }
            self._record_port_index(lease["leaseId"], port, owner, now)
            self.save_lease(lease)
            trace = self.append_trace(self._trace(
                lease, owner, session, service, port, pid, "register-bound", "running", None,
            ))
            return result(
                True, lease=self._public_lease(lease), traceId=trace["traceId"],
                owner=owner, session=session, port=port,
            )

    def reap_stale(self, owner=None, session=None, expected_generation=None):
        with self.allocation_lock():
            now = utc_now()
            cur_boot = self._current_boot_ticks()
            folder = self.store / "leases"
            reaped = []
            preserved_cleanup = []
            quarantined = []
            skipped = []
            if not folder.is_dir():
                return result(True, reaped=reaped, preservedCleanupPending=preserved_cleanup,
                              quarantined=quarantined, skipped=skipped)
            for path in sorted(folder.glob("apl-*.json")):
                try:
                    lease = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    quarantined.append({"file": path.name, "cause": "corrupt-lease", "error": type(exc).__name__})
                    continue
                if not isinstance(lease, dict):
                    quarantined.append({"file": path.name, "cause": "corrupt-lease"})
                    continue
                if owner and lease.get("owner") != owner:
                    continue
                if session and lease.get("session") != session:
                    continue
                state = lease.get("state")
                if state == "cleanup_pending":
                    preserved_cleanup.append({
                        "leaseId": lease.get("leaseId"),
                        "port": lease.get("port"),
                        "owner": lease.get("owner"),
                    })
                    continue
                if state not in ACTIVE_STATES:
                    continue
                pid = lease.get("pid")
                boot_mismatch = bool(cur_boot and lease.get("bootTicks")
                                     and not self._same_boot(lease.get("bootTicks"), cur_boot))
                if state == "starting" or (not pid and state != "reserved"):
                    skipped.append({"leaseId": lease.get("leaseId"), "cause": "launch-unconfirmed"})
                    continue
                pid_dead = pid is not None and self._probe_process(pid).get("status") == "exited"
                if pid is not None and not pid_dead:
                    skipped.append({"leaseId": lease.get("leaseId"), "cause": "owner-live-or-unverified"})
                    continue
                ttl_expired = not self.holds_port(lease, now)
                if not (boot_mismatch or pid_dead or ttl_expired):
                    continue
                if expected_generation is not None:
                    cur_gen = lease.get("generation")
                    if cur_gen is None or str(cur_gen) != str(expected_generation):
                        skipped.append({"leaseId": lease.get("leaseId"), "cause": "stale-generation"})
                        continue
                port = lease.get("port")
                if type(port) is not int or not 1 <= port <= 65535 or port in PROTECTED_PORTS:
                    skipped.append({"leaseId": lease.get("leaseId"), "cause": "invalid-or-protected-port"})
                    continue
                if lease.get("launcherPid") and self._probe_process(lease["launcherPid"]).get("status") != "exited":
                    skipped.append({"leaseId": lease.get("leaseId"), "cause": "launcher-exit-unconfirmed"})
                    continue
                complete, live_owners = self._inspect_listeners(port)
                if not complete or live_owners or not self.port_bindable(port):
                    quarantined.append({
                        "leaseId": lease.get("leaseId"), "port": port, "occupantPids": live_owners,
                        "cause": "occupied-foreign" if live_owners else "port-release-unconfirmed",
                    })
                    continue
                lease["state"] = "released"
                lease["pid"] = None
                lease["killAllowed"] = False
                lease["endedAt"] = iso(now)
                lease["cause"] = "stale-reaped"
                self.save_lease(lease)
                self.append_trace(self._trace(
                    lease, lease.get("owner"), lease.get("session"), lease.get("service"),
                    port, pid, "reap-stale", "released", "stale-reaped",
                ))
                reaped.append({
                    "leaseId": lease.get("leaseId"),
                    "port": port,
                    "previousPid": pid,
                    "reason": "boot-mismatch" if boot_mismatch else ("pid-dead" if pid_dead else "expired"),
                })
            return result(True, reaped=reaped, preservedCleanupPending=preserved_cleanup,
                          quarantined=quarantined, skipped=skipped)

    def _record_cleanup_pending(self, owner, session, snapshot, exception_type=None,
                                cause="verify-interrupted", phase="verify"):
        with self.allocation_lock():
            lease = self._require_owned(snapshot["leaseId"], owner, session)
            if snapshot.get("state") not in {"running", "unhealthy"}:
                raise LeaseError("lease-changed", 3)
            identity_fields = ("leaseId", "owner", "session", "service", "port", "taskId",
                               "generation", "bootTicks", "processCreateTime", "processExe")
            if any(lease.get(key) != snapshot.get(key) for key in identity_fields):
                raise LeaseError("lease-changed", 3)
            if lease.get("state") in {"running", "unhealthy"}:
                if lease.get("pid") != snapshot.get("pid"):
                    raise LeaseError("lease-changed", 3)
            elif (phase != "close" or lease.get("state") not in {"stopped", "released"}
                  or lease.get("pid") is not None):
                raise LeaseError("lease-changed", 3)
            if phase == "close":
                # A partial close may already have cleared the live PID. Keep
                # its original identity as evidence, never as a stop target.
                lease["cleanupSnapshot"] = {
                    "pid": snapshot.get("pid"),
                    "processCreateTime": snapshot.get("processCreateTime"),
                }
            lease["state"] = "cleanup_pending"
            lease["cause"] = cause
            self.save_lease(lease)
            self.append_trace(self._trace(
                lease, owner, session, lease.get("service"), lease.get("port"),
                lease.get("pid"), phase, "cleanup_pending", cause,
                exception_type=exception_type,
            ))
            return self._public_lease(lease)

    def _close_for_retry(self, owner, session, snapshot):
        error = None
        cause = "cleanup-unconfirmed"
        try:
            closed = self.close(owner, session, snapshot["leaseId"], expected_snapshot=snapshot)
            if isinstance(closed, dict) and closed.get("ok") is True:
                returned = closed.get("lease")
                current = self._require_owned(snapshot["leaseId"], owner, session)
                fields = ("leaseId", "owner", "session", "service", "port", "generation", "bootTicks", "taskId")
                if (isinstance(returned, dict)
                        and returned.get("state") == current.get("state") == "released"
                        and "pid" in returned and "pid" in current
                        and returned.get("pid") is None and current.get("pid") is None
                        and all(returned.get(k) == current.get(k) == snapshot.get(k) for k in fields)
                        and current.get("processCreateTime") == snapshot.get("processCreateTime")):
                    return closed
            elif isinstance(closed, dict) and closed.get("ok") is False:
                # Only known reason codes can enter the persisted diagnostic.
                reason = closed.get("cause")
                cause = reason if isinstance(reason, str) and reason in {
                    "stop-failed", "pid-reused", "identity-unproven", "owner-mismatch",
                    "process-still-running", "cleanup-pending", "lease-not-found",
                } else "cleanup-failed"
        except BaseException as exc:
            error = exc
            cause = "cleanup-exception"
        pending = None
        recorded = False
        try:
            pending = self._record_cleanup_pending(
                owner, session, snapshot, None if error is None else type(error).__name__,
                cause=cause, phase="close",
            )
            recorded = True
        except BaseException as record_error:
            try:
                print("cleanup-pending-record-failed: " + type(record_error).__name__, file=sys.stderr)
            except BaseException:
                # nmb1110: best-effort — preserve the original close exception
                # even with closed output.
                pass  # Preserve the original close exception even with closed output.
            if error is None and not isinstance(record_error, Exception):
                raise
        if error is not None:
            raise error
        # Even a failed pending write must not fall through to another spawn.
        return result(False, "cleanup-pending", 4, lease=pending,
                      cleanupCause=cause, cleanupRecorded=recorded)

    def run(self, owner, session, service, argv, port_range=DEFAULT_RANGE, attempts=3,
            health_url="http://127.0.0.1:{port}/", health_timeout=5, verify_argv=None,
            verify_timeout=5, keep=False, ttl_seconds=1800, cwd=None):
        if attempts < 1 or attempts > 8:
            raise LeaseError("attempts-out-of-range")
        if not argv:
            raise LeaseError("command-required")
        attempt_rows = []
        last = None
        for number in range(1, int(attempts) + 1):
            acquired = self.acquire(
                owner, session, service=service, port_range=port_range, ttl_seconds=ttl_seconds,
            )
            acquired["attempt"] = number
            acquired["phase"] = "port.acquire"
            if not acquired["ok"]:
                attempt_rows.append(acquired)
                last = acquired
                if acquired.get("cause") not in RETRYABLE and acquired.get("cause") != "no-free-port":
                    break
                continue
            lease_id = acquired["lease"]["leaseId"]
            generation = acquired["lease"]["generation"]
            try:
                started = self.start(
                    owner, session, lease_id, argv, health_url=health_url,
                    health_timeout=health_timeout, cwd=cwd, expected_generation=generation,
                )
            except LeaseError as exc:
                returned = self.release(owner, session, lease_id, expected_generation=generation)
                return result(False, exc.cause, exc.exit_code, attempts=attempt_rows, kept=False,
                              cleanup="RELEASED" if returned["ok"] else "HOLD", lease=returned.get("lease"))
            started["attempt"] = number
            started["phase"] = "health.check"
            started["skipped"] = acquired.get("skipped")
            attempt_rows.append(started)
            last = started
            if not started["ok"]:
                returned = self.release(owner, session, lease_id, expected_generation=generation)
                if not returned["ok"]:
                    return result(False, started.get("cause"), 4, attempts=attempt_rows, kept=False,
                                  cleanup="HOLD", cleanupCause=returned.get("cause"), lease=returned.get("lease"))
                if started.get("cause") in RETRYABLE and number < attempts:
                    continue
                break
            snapshot = self._require_owned(lease_id, owner, session)
            if (snapshot.get("generation") != generation
                    or snapshot.get("pid") != started["lease"].get("pid")):
                return result(False, "lease-changed", 3, attempts=attempt_rows, cleanup="HOLD", kept=False)
            try:
                verified = self.verify(
                    owner, session, lease_id, argv=verify_argv, health_url=health_url,
                    timeout=verify_timeout, expected_generation=generation,
                )
            except BaseException as exc:
                try:
                    self._record_cleanup_pending(owner, session, snapshot, type(exc).__name__)
                except Exception as record_error:
                    # Preserve the original exception, without logging either
                    # exception message or issuing any process stop/release.
                    try:
                        print("cleanup-pending-record-failed: " + type(record_error).__name__,
                              file=sys.stderr)
                    except Exception:
                        pass  # Closed diagnostic output must not mask the original.
                raise
            verified["attempt"] = number
            verified["phase"] = "verify"
            attempt_rows.append(verified)
            last = verified
            if not verified["ok"]:
                closed = self._close_for_retry(owner, session, snapshot)
                if not closed["ok"]:
                    return result(
                        False, closed.get("cause"), closed.get("exitCode", 4),
                        attempts=attempt_rows, kept=False, lease=closed.get("lease"),
                        cleanup="HOLD", cleanupCause=closed.get("cleanupCause"),
                        cleanupRecorded=closed.get("cleanupRecorded"),
                    )
                if number < attempts:
                    continue
                break
            if keep:
                return result(
                    True, lease=self.load_public(owner, session, lease_id),
                    attempts=attempt_rows, kept=True, cleanup="RETAINED", traceId=verified.get("traceId"),
                )
            closed = self.close(owner, session, lease_id, expected_snapshot=snapshot)
            return result(
                closed["ok"], None if closed["ok"] else closed.get("cause"),
                0 if closed["ok"] else closed.get("exitCode", 4),
                attempts=attempt_rows, kept=False, lease=closed.get("lease"),
                cleanup="RELEASED" if closed["ok"] else "HOLD",
                traceId=verified.get("traceId"),
            )
        cause = None if last is None else last.get("cause")
        return result(False, cause or "retries-exhausted", 4, attempts=attempt_rows, kept=False,
                      cleanup="RELEASED" if any(r.get("phase") == "health.check" for r in attempt_rows) else "RETAINED")

    def load_public(self, owner, session, lease_id):
        return self._public_lease(self._require_owned(lease_id, owner, session))


def list_port_owners(store_dir: str | Path | None = None, *, include_v2: bool = False, strict=False) -> list[dict]:
    """Read the ownership fields of leases that currently hold their ports."""
    tool = AgentPortLease(Path(__file__).resolve().parent.parent)
    if store_dir is not None:
        tool.store = Path(store_dir)
    now = utc_now()
    fields = ("port", "owner", "session", "service", "pid", "state", "leaseId")
    v2_fields = ("generation", "logicalService", "bindMode", "buildHash", "bootTicks")
    rows = []
    for lease in tool.list_leases(strict=strict):
        if not (isinstance(lease, dict) and tool.holds_port(lease, now)):
            continue
        row = {**{key: lease.get(key) for key in fields}, "expiresAtUtc": lease.get("expiresAt")}
        if include_v2:
            for key in v2_fields:
                if lease.get(key) is not None:
                    row[key] = lease.get(key)
        rows.append(row)
    return rows


def lookup_port_owner(port: int, store_dir: str | Path | None = None, *, include_v2: bool = False) -> dict | None:
    """Return the active lease's owner record, or None if the port is unleased."""
    return next((row for row in list_port_owners(store_dir, include_v2=include_v2) if row["port"] == port), None)


def ctypes_filetime():
    import ctypes
    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]
    return FILETIME


def parse_range(text):
    if not text:
        return DEFAULT_RANGE
    if "-" not in text:
        raise LeaseError("port-range")
    left, right = text.split("-", 1)
    return int(left), int(right)


def build_parser():
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--root", default=".")
    sub_shared = argparse.ArgumentParser(add_help=False)
    sub_shared.add_argument("--root", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(
        description="Lease a free loopback port for one agent session.", parents=[shared])
    sub = parser.add_subparsers(dest="action", required=True)

    def common(command):
        command.add_argument("--owner", required=True)
        command.add_argument("--session", required=True)

    acquire = sub.add_parser("acquire", parents=[sub_shared])
    common(acquire)
    acquire.add_argument("--service", default="agent-server")
    acquire.add_argument("--range", default="")
    acquire.add_argument("--port", type=int)
    acquire.add_argument("--ttl-seconds", type=int, default=1800)
    acquire.add_argument("--logical-service", default=None)
    acquire.add_argument("--task-id", default=None)
    acquire.add_argument("--build-hash", default=None)

    for name in ("release", "stop", "close", "heartbeat"):
        command = sub.add_parser(name, parents=[sub_shared])
        common(command)
        command.add_argument("--lease", required=True)
        command.add_argument("--expected-generation", default=None)
        if name == "heartbeat":
            command.add_argument("--ttl-seconds", type=int, default=1800)
        elif name == "release":
            command.add_argument("--expired-only", action="store_true",
                                 help="recheck lease expiry and port availability under the allocation lock")

    start = sub.add_parser("start", parents=[sub_shared])
    common(start)
    start.add_argument("--lease", required=True)
    start.add_argument("--health-url", default="http://127.0.0.1:{port}/")
    start.add_argument("--health-timeout", type=float, default=5)
    start.add_argument("--cwd", default="")
    start.add_argument("--expected-generation", default=None)
    start.add_argument("argv", nargs=argparse.REMAINDER)

    health = sub.add_parser("health", parents=[sub_shared])
    common(health)
    health.add_argument("--lease", required=True)
    health.add_argument("--health-url", default="http://127.0.0.1:{port}/")
    health.add_argument("--timeout", type=float, default=3)
    health.add_argument("--expected-generation", default=None)

    verify = sub.add_parser("verify", parents=[sub_shared])
    common(verify)
    verify.add_argument("--lease", required=True)
    verify.add_argument("--health-url", default="http://127.0.0.1:{port}/")
    verify.add_argument("--timeout", type=float, default=5)
    verify.add_argument("--expected-generation", default=None)
    verify.add_argument("argv", nargs=argparse.REMAINDER)

    run = sub.add_parser("run", parents=[sub_shared])
    common(run)
    run.add_argument("--service", default="agent-server")
    run.add_argument("--range", default="")
    run.add_argument("--attempts", type=int, default=3)
    run.add_argument("--health-url", default="http://127.0.0.1:{port}/")
    run.add_argument("--health-timeout", type=float, default=5)
    run.add_argument("--verify-timeout", type=float, default=5)
    run.add_argument("--ttl-seconds", type=int, default=1800)
    run.add_argument("--keep", action="store_true")
    run.add_argument("--cwd", default="")
    run.add_argument("argv", nargs=argparse.REMAINDER)

    trace = sub.add_parser("trace", parents=[sub_shared])
    trace.add_argument("trace_action", choices=("add", "query"))
    trace.add_argument("--owner", default="")
    trace.add_argument("--session", default="")
    trace.add_argument("--lease", default="")
    trace.add_argument("--trace-id", default="")
    trace.add_argument("--http-status", type=int)
    trace.add_argument("--end-status", default="recorded")
    trace.add_argument("--exception-type", default="")
    trace.add_argument("--cause", default="")
    trace.add_argument("--phase", default="request")

    diagnose = sub.add_parser("diagnose", parents=[sub_shared])
    diagnose.add_argument("diagnose_action", choices=("tail", "trace", "around"))
    diagnose.add_argument("--owner", default="")
    diagnose.add_argument("--session", default="")
    diagnose.add_argument("--lease", default="")
    diagnose.add_argument("--trace-id", default="")
    diagnose.add_argument("--lines", type=int, default=80)
    diagnose.add_argument("--follow-seconds", type=float, default=0)
    diagnose.add_argument("--window-bytes", type=int, default=4000)

    status = sub.add_parser("status", parents=[sub_shared])
    status.add_argument("--owner", default="")
    status.add_argument("--session", default="")

    reap = sub.add_parser("reap", parents=[sub_shared])
    common(reap)
    reap.add_argument("--expected-generation", default=None)

    reap_stale = sub.add_parser("reap-stale", parents=[sub_shared])
    reap_stale.add_argument("--owner", default="")
    reap_stale.add_argument("--session", default="")
    reap_stale.add_argument("--expected-generation", default=None)

    reg = sub.add_parser("register-bound", parents=[sub_shared])
    common(reg)
    reg.add_argument("--port", type=int, required=True)
    reg.add_argument("--pid", type=int, required=True)
    reg.add_argument("--service", default="agent-server")
    reg.add_argument("--ttl-seconds", type=int, default=1800)
    reg.add_argument("--logical-service", default=None)
    reg.add_argument("--task-id", default=None)
    reg.add_argument("--build-hash", default=None)
    reg.add_argument("--launch-receipt", default=None)

    sub.add_parser("contract", parents=[sub_shared])
    owner_of = sub.add_parser("owner-of", parents=[sub_shared], help="Read active port lease ownership")
    owner_of.add_argument("--port", type=int, required=True)
    owner_of.add_argument("--store-dir", type=Path)
    owner_of.add_argument("--v2", action="store_true", help="Include v2 generation/metadata fields")
    owner_of.add_argument("--json", action="store_true", help="Print JSON (the default)")
    return parser


def command_argv(items):
    argv = list(items or [])
    if argv and argv[0] == "--":
        argv = argv[1:]
    return argv


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    tool = AgentPortLease(args.root)
    if args.action == "owner-of":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        owner = lookup_port_owner(args.port, args.store_dir or tool.store, include_v2=bool(args.v2))
        print(json.dumps({"ok": True, "port": args.port, "leased": owner is not None, "owner": owner},
                         ensure_ascii=True))
        return 0
    try:
        if args.action == "contract":
            body = result(True, protectedPorts=sorted(PROTECTED_PORTS), defaultRange=list(DEFAULT_RANGE),
                          store="var/agent-port-lease")
        elif args.action == "acquire":
            body = tool.acquire(
                args.owner, args.session, service=args.service, port_range=parse_range(args.range),
                port=args.port, ttl_seconds=args.ttl_seconds,
                logical_service=args.logical_service, task_id=args.task_id, build_hash=args.build_hash,
            )
        elif args.action == "release":
            body = tool.release(args.owner, args.session, args.lease, expired_only=args.expired_only,
                                expected_generation=args.expected_generation)
        elif args.action == "heartbeat":
            body = tool.heartbeat(args.owner, args.session, args.lease, ttl_seconds=args.ttl_seconds,
                                  expected_generation=args.expected_generation)
        elif args.action == "stop":
            body = tool.stop(args.owner, args.session, args.lease,
                             expected_generation=args.expected_generation)
        elif args.action == "close":
            body = tool.close(args.owner, args.session, args.lease,
                              expected_generation=args.expected_generation)
        elif args.action == "start":
            body = tool.start(
                args.owner, args.session, args.lease, command_argv(args.argv),
                health_url=args.health_url, health_timeout=args.health_timeout,
                cwd=args.cwd or None, expected_generation=args.expected_generation,
            )
        elif args.action == "health":
            body = tool.health(
                args.owner, args.session, args.lease, health_url=args.health_url, timeout=args.timeout,
                expected_generation=args.expected_generation,
            )
        elif args.action == "verify":
            body = tool.verify(
                args.owner, args.session, args.lease, argv=command_argv(args.argv) or None,
                health_url=args.health_url, timeout=args.timeout,
                expected_generation=args.expected_generation,
            )
        elif args.action == "run":
            body = tool.run(
                args.owner, args.session, args.service, command_argv(args.argv),
                port_range=parse_range(args.range), attempts=args.attempts,
                health_url=args.health_url, health_timeout=args.health_timeout,
                verify_timeout=args.verify_timeout, keep=args.keep,
                ttl_seconds=args.ttl_seconds, cwd=args.cwd or None,
            )
        elif args.action == "trace" and args.trace_action == "add":
            body = tool.trace_add(
                args.owner, args.session, args.lease, http_status=args.http_status,
                end_status=args.end_status, exception_type=args.exception_type or None,
                cause=args.cause or None, phase=args.phase,
            )
        elif args.action == "trace":
            body = tool.trace_query(
                owner=args.owner or None, session=args.session or None,
                lease_id=args.lease or None, trace_id=args.trace_id or None,
                cause=args.cause or None,
            )
        elif args.action == "diagnose":
            body = tool.diagnose(
                args.diagnose_action, args.owner, args.session, lease_id=args.lease or None,
                trace_id=args.trace_id or None, lines=args.lines,
                follow_seconds=args.follow_seconds, window_bytes=args.window_bytes,
            )
        elif args.action == "status":
            body = tool.status(owner=args.owner or None, session=args.session or None)
        elif args.action == "reap":
            body = tool.reap(args.owner, args.session, expected_generation=args.expected_generation)
        elif args.action == "reap-stale":
            body = tool.reap_stale(owner=args.owner or None, session=args.session or None,
                                   expected_generation=args.expected_generation)
        elif args.action == "register-bound":
            body = tool.register_bound(
                args.owner, args.session, args.port, args.pid,
                service=args.service, ttl_seconds=args.ttl_seconds,
                logical_service=args.logical_service, task_id=args.task_id,
                build_hash=args.build_hash, launch_receipt=args.launch_receipt,
            )
        else:
            raise LeaseError("unknown-action")
    except LeaseError as exc:
        body = result(False, exc.cause, exc.exit_code)
    print(json.dumps(body, ensure_ascii=True))
    return int(body.get("exitCode") or 0)


if __name__ == "__main__":
    sys.exit(main())
