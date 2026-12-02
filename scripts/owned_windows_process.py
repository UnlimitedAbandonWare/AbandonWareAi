"""Windows process containment, bounded endpoint release checks, and headless runs."""

import ctypes
from ctypes import wintypes
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
import uuid
from contextlib import ExitStack


class BasicLimits(ctypes.Structure):
    _fields_ = [
        ("processTime", ctypes.c_int64), ("jobTime", ctypes.c_int64),
        ("flags", wintypes.DWORD), ("minWorkingSet", ctypes.c_size_t),
        ("maxWorkingSet", ctypes.c_size_t), ("activeLimit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", BasicLimits), ("ioCounters", ctypes.c_uint64 * 6),
        ("processMemory", ctypes.c_size_t), ("jobMemory", ctypes.c_size_t),
        ("peakProcess", ctypes.c_size_t), ("peakJob", ctypes.c_size_t),
    ]


class Job:
    """Keep the private, non-inheritable Job handle until cleanup is observed."""

    def __init__(self):
        self.handle = None
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
            "SetInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
            "QueryInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                 ctypes.c_void_p], wintypes.BOOL),
            "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
            "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "IsProcessInJob": (
                [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)], wintypes.BOOL),
            "WaitForSingleObject": ([wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
            "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.kernel, name)
            function.argtypes, function.restype = arguments, result
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.kill_on_close(True)
        except BaseException:
            self.close()
            raise

    def kill_on_close(self, enabled):
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000 if enabled else 0  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits),
                                                   ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())

    def launch(self, command, **options):
        # Popen owns the process handle but closes the initial thread handle.
        resume = ctypes.WinDLL("ntdll").NtResumeProcess
        resume.argtypes, resume.restype = [wintypes.HANDLE], ctypes.c_long
        flags = options.pop("creationflags", 0)
        process = subprocess.Popen(command, creationflags=flags | 0x00000004 |
                                   subprocess.CREATE_NEW_PROCESS_GROUP, **options)
        try:
            handle = int(process._handle)
            if not self.kernel.AssignProcessToJobObject(self.handle, handle):
                raise ctypes.WinError(ctypes.get_last_error())
            if resume(handle) < 0:
                raise OSError("job_resume_failed")
        except BaseException as failure:
            try:
                process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired) as stop_failure:
                raise OSError("job_suspended_launch_stop_unconfirmed") from stop_failure
            if isinstance(failure, FileNotFoundError):
                raise OSError("job_assignment_failed") from failure
            raise
        return process

    def members(self):
        capacity = 32
        while capacity <= 32768:
            class ProcessIds(ctypes.Structure):
                _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD),
                            ("pids", ctypes.c_size_t * capacity)]

            info = ProcessIds()
            success = self.kernel.QueryInformationJobObject(
                self.handle, 3, ctypes.byref(info), ctypes.sizeof(info), None)
            if success and info.assigned == info.listed <= capacity:
                return set(info.pids[:info.listed])
            if not success and ctypes.get_last_error() != 234:  # ERROR_MORE_DATA
                break
            capacity *= 2
        raise OSError("job_members_unavailable")

    def active_count(self):
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION: four LARGE_INTEGERs and four DWORDs.
        class Accounting(ctypes.Structure):
            _fields_ = [("times", ctypes.c_int64 * 4), ("pageFaults", wintypes.DWORD),
                        ("total", wintypes.DWORD), ("active", wintypes.DWORD),
                        ("terminated", wintypes.DWORD)]

        info = Accounting()
        if not self.kernel.QueryInformationJobObject(
                self.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None):
            raise OSError("job_accounting_unavailable")
        return info.active

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def freeze_members(self, handles):
        """Stop members from opening new endpoints while taking the stop snapshot."""
        suspend = ctypes.WinDLL("ntdll").NtSuspendProcess
        suspend.argtypes, suspend.restype = [wintypes.HANDLE], ctypes.c_long
        frozen = {}
        for _ in range(3):
            for pid in self.members() - frozen.keys():
                # SYNCHRONIZE | PROCESS_QUERY_INFORMATION | PROCESS_SUSPEND_RESUME
                handle = self.kernel.OpenProcess(0x100C00, False, pid)
                if not handle:
                    continue
                handles.callback(self.kernel.CloseHandle, handle)
                is_member = wintypes.BOOL()
                if not self.kernel.IsProcessInJob(handle, self.handle, ctypes.byref(is_member)) or not is_member.value:
                    continue
                if suspend(handle) >= 0:
                    frozen[pid] = handle
            if self.members() <= frozen.keys():
                return tuple(frozen.values())
        raise OSError("job_members_freeze_unconfirmed")

    def stop(self):
        """One Job termination, then verify process and endpoint release separately."""
        proof = dict(descendantsConfirmed=False, portsConfirmed=False, endpointCount=None,
                     remainingProcesses=None, reason="job_stop_unconfirmed")
        with ExitStack() as handles:
            return self.stop_and_observe(handles, proof)

    def stop_and_observe(self, handles, proof):
        frozen = endpoints = None
        try:
            frozen = self.freeze_members(handles)
        except (OSError, KeyboardInterrupt):
            proof["reason"] = "job_members_freeze_unconfirmed"
        if frozen is not None:
            try:
                endpoints = owned_endpoints(self)
                proof["endpointCount"] = len(endpoints)
            except (OSError, KeyboardInterrupt):
                proof["reason"] = "port_inventory_unavailable"
        terminated = self.kernel.TerminateJobObject(self.handle, 1)
        try:
            deadline = time.monotonic() + 8
            for handle in frozen or ():
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                observed = self.kernel.WaitForSingleObject(handle, remaining_ms)
                if observed != 0:  # WAIT_OBJECT_0
                    proof["reason"] = ("descendants_remaining" if observed == 258 and terminated
                                       else "job_exit_observation_unavailable")
                    return proof
            while True:
                proof["remainingProcesses"] = self.active_count()
                if proof["remainingProcesses"] == 0:
                    proof["descendantsConfirmed"] = frozen is not None
                    break
                if time.monotonic() >= deadline:
                    proof["reason"] = "descendants_remaining" if terminated else "job_terminate_failed"
                    return proof
                time.sleep(0.1)
        except (OSError, KeyboardInterrupt):
            proof["reason"] = "job_exit_observation_unavailable"
            return proof
        if endpoints is None:
            return proof
        try:
            wildcard_groups = {(kind, address[1]) for family, kind, address in endpoints
                               if family == socket.AF_INET6 and address[0] == "::"}
            ipv4_wildcards = {(kind, address[1]) for family, kind, address in endpoints
                              if family == socket.AF_INET and address[0] == "0.0.0.0"}
            with ExitStack() as probes:
                for family, kind, address in sorted(endpoints):
                    group = kind, address[1]
                    dual_stack = family == socket.AF_INET6 and address[0] == "::"
                    if group in wildcard_groups and not dual_stack:
                        continue
                    if family == socket.AF_INET and group in ipv4_wildcards and address[0] != "0.0.0.0":
                        continue
                    probe = probes.enter_context(socket.socket(family, kind))
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    if family == socket.AF_INET6:
                        # The OS snapshot does not expose the original dual-stack setting.
                        probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, int(not dual_stack))
                    probe.bind(address)
        except OSError as failure:
            proof["reason"] = ("owned_endpoint_busy" if getattr(failure, "winerror", None) in (10013, 10048)
                               else "owned_endpoint_probe_failed")
            return proof
        proof.update(portsConfirmed=True, reason="owned_cleanup_confirmed")
        return proof


def owned_endpoints(job):
    """Capture owned listeners and bound TCP/UDP ports, including unlistened TCP."""
    members = job.members()
    if not members:
        return set()
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        raise OSError("port_inventory_unavailable")
    try:
        # -q includes bound, non-listening TCP ports; -n prevents DNS; -o gives the PID.
        snapshot = subprocess.run([str(Path(system_root) / "System32" / "netstat.exe"), "-q", "-n", "-o"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
                                  timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        if not snapshot.strip() or not job.members() <= members:
            raise OSError("port_inventory_unavailable")
        endpoints = set()
        for row in snapshot.decode("ascii", errors="replace").splitlines():
            columns = row.split()
            if not columns or columns[0] not in ("TCP", "UDP"):
                continue
            tcp = columns[0] == "TCP"
            if len(columns) != (5 if tcp else 4) or not columns[-1].isdigit():
                raise OSError("port_inventory_unavailable")
            if int(columns[-1]) not in members:
                continue
            # A nonzero remote port identifies a connected flow. Connected flows
            # may remain in TIME_WAIT independently of local listener release.
            if tcp and columns[2].rsplit(":", 1)[-1] != "0":
                continue
            address, port_text = columns[1].rsplit(":", 1)
            port = int(port_text)
            if not 0 < port <= 65535:
                raise ValueError("invalid endpoint port")
            host, _, scope = address.strip("[]").partition("%")
            ip = ipaddress.ip_address(host)
            if ip.version == 6 and ip.ipv4_mapped is None:
                endpoint = (socket.AF_INET6, (str(ip), port, 0, int(scope or "0")))
            else:
                endpoint = (socket.AF_INET, (str(ip if ip.version == 4 else ip.ipv4_mapped), port))
            endpoints.add((endpoint[0], socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM, endpoint[1]))
        return endpoints
    except (subprocess.SubprocessError, ValueError) as failure:
        raise OSError("port_inventory_unavailable") from failure


# ---------------------------------------------------------------------------
# Unified Windows headless execution, NDJSON tracing, and signal windows.
#
# CREATE_NO_WINDOW is the only correct flag for a headless child whose pipes we
# capture: DETACHED_PROCESS severs std handles and must be reserved for daemons
# that redirect to files or DEVNULL.

_WINDOWS = os.name == "nt"
_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_NEW_CONSOLE = 0x00000010
_SUPPRESS_UI_ENV = "AWX_SUPPRESS_UI_ALERTS"

_TRACE_FIELDS = ("traceId", "runId", "pid", "cmdHead", "cwd", "durationMs", "exitCode",
                 "timedOut", "errorMessage", "failureSignature", "approvalVerdict",
                 "alertWindowSpawned")

_QUIET_APPROVALS = {"", "APPROVED", "AUTO", "AUTO_APPROVED", "ALLOW", "ALLOWED",
                    "GRANTED", "PASS", "OK", "NONE", "AUTO_APPROVE"}

_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization|credentials?)"
    r"[\"']?\s*[:=]\s*[\"']?([^\s\"',;}{]{4,})")
_SPACE_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization)\s+"
    r"([^\s\"',;}{:=]{8,})")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.=]{8,}")
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9]{8,}")


def _redact(text):
    """Mask token/secret-shaped values before they reach logs or traces."""
    if not text:
        return text
    text = _BEARER_RE.sub("Bearer ***MASKED***", text)
    text = _KEY_VALUE_SECRET_RE.sub(r"\1=***MASKED***", text)
    text = _SPACE_SECRET_RE.sub(r"\1 ***MASKED***", text)
    return _SK_KEY_RE.sub("sk-***MASKED***", text)


def _one_line(text, limit=500):
    return " ".join(str(text).split())[:limit]


def headless_popen_kwargs(detach=False):
    """Popen kwargs that keep a Windows child off the console.

    detach=False (default): CREATE_NO_WINDOW plus a hidden STARTUPINFO so the
    child opens no console window while PIPE capture keeps working.
    detach=True: also DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP for daemons
    that redirect output to files or DEVNULL (detaching severs pipes).
    """
    if not _WINDOWS:
        return {"start_new_session": True} if detach else {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", _CREATE_NO_WINDOW)
    if detach:
        flags |= getattr(subprocess, "DETACHED_PROCESS", _DETACHED_PROCESS)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", _CREATE_NEW_PROCESS_GROUP)
    info = subprocess.STARTUPINFO()
    info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
    info.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {"creationflags": flags, "startupinfo": info}


def _ui_suppressed(suppress):
    if suppress is not None:
        return bool(suppress)
    return os.environ.get(_SUPPRESS_UI_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def spawn_signal_window(kind, title, message, log_path=None, trace_id=None, suppress=None):
    """Pop one non-blocking visible alert window; returns the Popen or None.

    Never waits on the child, so vibe auto-approval and headless callers keep
    running. Returns None when suppress=True, when AWX_SUPPRESS_UI_ALERTS is
    truthy, off Windows, or when no console host can be spawned.
    """
    if _ui_suppressed(suppress) or not _WINDOWS:
        return None
    text = _redact(" | ".join(part for part in (
        f"[{kind}] {title}" if title else f"[{kind}]",
        _one_line(message),
        f"log: {log_path}" if log_path else "",
        f"trace: {trace_id}" if trace_id else "") if part))
    env = dict(os.environ)
    env["AWX_SIGNAL_TITLE"] = _one_line(f"AWX {kind}: {title or 'signal'}", 120)
    env["AWX_SIGNAL_TEXT"] = text
    flags = _CREATE_NEW_CONSOLE | _CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NoExit", "-Command",
             "try{$host.ui.RawUI.WindowTitle=$env:AWX_SIGNAL_TITLE}catch{};"
             " Write-Host $env:AWX_SIGNAL_TEXT"],
            env=env, stdin=subprocess.DEVNULL, creationflags=flags)
    except (OSError, ValueError):
        pass
    try:
        return subprocess.Popen(["cmd.exe", "/k", "echo %AWX_SIGNAL_TEXT%"],
                                env=env, stdin=subprocess.DEVNULL, creationflags=flags)
    except (OSError, ValueError):
        return None


def _cmd_head(cmd):
    if isinstance(cmd, (list, tuple)):
        text = subprocess.list2cmdline([str(part) for part in cmd])
    else:
        text = str(cmd)
    return _redact(_one_line(text, 200))


def _approval_verdict(approval_state):
    if approval_state is None:
        return None
    if isinstance(approval_state, dict):
        for key in ("verdict", "status", "decision"):
            if approval_state.get(key):
                return str(approval_state[key]).upper()
        return "HOLD"
    if isinstance(approval_state, bool):
        return "APPROVED" if approval_state else "HOLD"
    return str(approval_state).upper()


def _approval_needs_signal(verdict):
    return verdict is not None and str(verdict).upper() not in _QUIET_APPROVALS


def _default_run_dir():
    path = Path(tempfile.gettempdir()) / "awx_headless_traced"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_run_logs(log_dir, run_id, stdout_text, stderr_text):
    base = Path(log_dir) if log_dir else _default_run_dir()
    base.mkdir(parents=True, exist_ok=True)
    logs = {}
    for name, text in (("stdout", stdout_text), ("stderr", stderr_text)):
        path = base / f"{run_id}.{name}.log"
        path.write_text(_redact(text), encoding="utf-8", errors="replace")
        logs[name] = str(path)
    return logs


def _append_trace(trace_path, log_dir, record):
    if trace_path:
        target = Path(trace_path)
    elif log_dir:
        target = Path(log_dir) / "headless_traced.ndjson"
    else:
        target = _default_run_dir() / "headless_traced.ndjson"
    target.parent.mkdir(parents=True, exist_ok=True)
    row = {key: record.get(key) for key in _TRACE_FIELDS}
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return str(target)


def run_headless_traced(cmd, *, cwd=None, env=None, timeout=120, trace_id=None,
                        log_dir=None, trace_path=None, alert_on_error=True,
                        approval_state=None, suppress_ui=None):
    """Run *cmd* headless, persist UTF-8 logs, and append one NDJSON trace row.

    The trace row carries traceId, runId, pid, cmdHead, cwd, durationMs,
    exitCode, timedOut, errorMessage, failureSignature, approvalVerdict and
    alertWindowSpawned; secrets are masked before they reach disk. On error
    (nonzero exit, timeout, spawn failure) or a non-quiet approval/HOLD verdict
    a single non-blocking signal window is raised unless suppressed. Returns a
    dict with the trace fields plus raw stdout/stderr text and artifact paths.
    """
    run_id = uuid.uuid4().hex[:12]
    trace_id = trace_id or f"owp-{int(time.time())}-{run_id}"
    record = {"traceId": trace_id, "runId": run_id, "pid": None,
              "cmdHead": _cmd_head(cmd), "cwd": str(cwd) if cwd else None,
              "durationMs": None, "exitCode": None, "timedOut": False,
              "errorMessage": None, "failureSignature": None,
              "approvalVerdict": _approval_verdict(approval_state),
              "alertWindowSpawned": False}
    stdout_bytes = stderr_bytes = b""
    started = time.monotonic()
    try:
        process = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, **headless_popen_kwargs(False))
    except (OSError, ValueError) as failure:
        record["errorMessage"] = _redact(f"{type(failure).__name__}: {_one_line(failure)}")
        record["failureSignature"] = "spawn_error"
    else:
        record["pid"] = process.pid
        try:
            stdout_bytes, stderr_bytes = process.communicate(timeout=timeout)
            record["exitCode"] = process.returncode
            if process.returncode:
                first = _one_line(stderr_bytes.decode("utf-8", errors="replace").strip(), 200)
                record["errorMessage"] = _redact(first) if first else f"exit_{process.returncode}"
                record["failureSignature"] = f"exit_{process.returncode}"
        except subprocess.TimeoutExpired:
            process.kill()
            stdout_bytes, stderr_bytes = process.communicate()
            record["timedOut"] = True
            record["errorMessage"] = f"timeout after {timeout}s"
            record["failureSignature"] = "timeout"
    record["durationMs"] = int((time.monotonic() - started) * 1000)

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    logs = _write_run_logs(log_dir, run_id, stdout_text, stderr_text)

    if record["failureSignature"]:
        alert_kind = "error"
    elif _approval_needs_signal(record["approvalVerdict"]):
        alert_kind = "approval"
    else:
        alert_kind = None
    if alert_on_error and alert_kind and not _ui_suppressed(suppress_ui):
        message = (f"{record['failureSignature'] or 'signal'} :: "
                   f"{record['errorMessage'] or record['cmdHead']}")
        window = spawn_signal_window(alert_kind, f"headless run {run_id}", message,
                                     log_path=logs["stderr"], trace_id=trace_id,
                                     suppress=suppress_ui)
        record["alertWindowSpawned"] = window is not None

    written = None
    try:
        written = _append_trace(trace_path, log_dir, record)
    except OSError as failure:
        record["errorMessage"] = (record["errorMessage"] or "") + f";trace_write_failed:{failure}"
    result = dict(record)
    result.update(stdout=stdout_text, stderr=stderr_text,
                  stdoutLog=logs["stdout"], stderrLog=logs["stderr"], tracePath=written)
    return result
