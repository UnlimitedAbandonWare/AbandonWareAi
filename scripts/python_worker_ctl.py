#!/usr/bin/env python3
"""python_worker_ctl.py — PID-verified controller for isolated Python HTTP workers.

The controller can inspect any local worker port read-only, but mutating operations
are deliberately limited to non-core ephemeral/dynamic ports.  A stop requires the
listener PID, its process creation time, and at least one command-line identity
token; all three are re-read immediately before termination.  Core Spring/Caddy
ports are never mutated, and 18310 is inspect-only for rationale-hub health checks.

CLI examples:
  python -B scripts/python_worker_ctl.py status --port 18310
  python -B scripts/python_worker_ctl.py health --port 18310
  python -B scripts/python_worker_ctl.py start --port 49200 --label test --log-dir var/tmp -- python temp_worker.py 49200 marker
  python -B scripts/python_worker_ctl.py stop --port 49200 --pid 1234 --create-time 1760000000.1 --cmd-contains temp_worker.py --cmd-contains marker
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Iterable, Mapping, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

try:
    import psutil
except ImportError:  # pragma: no cover - reported as a runtime dependency error
    psutil = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROTECTED_PORTS = frozenset({
    80, 443,
    18180, 18181, 18182,
    18190, 18191, 18192,
    19950, 19951, 19952,
    25080, 25081, 25082, 25083,
})
READ_ONLY_PORTS = frozenset({18310})
MUTATION_FORBIDDEN_PORTS = PROTECTED_PORTS | READ_ONLY_PORTS
DEFAULT_IDENTITY_TOLERANCE_S = 2.0
DEFAULT_PORT_LOCK_TIMEOUT_S = 30.0
AUTH_STATUSES = frozenset({401, 403, 429})

SECRET_MASK_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|bearer\s+)[:=\s]*([A-Za-z0-9_\-\.]{8,})"
)
PYTHON_EXE_RE = re.compile(r"^(?:py|python|pythonw)(?:\d(?:\.\d+)?)?(?:\.exe)?$", re.I)
LABEL_SAFE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class WorkerCtlError(RuntimeError):
    """Structured controller failure with a stable machine-readable reason."""

    def __init__(self, reason: str, message: str, details: Optional[dict] = None):
        super().__init__(message)
        self.reason = reason
        self.details = details or {}

    def as_dict(self) -> dict:
        return {"ok": False, "reason": self.reason, "error": str(self), "details": self.details}


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    create_time: float
    cmdline: tuple[str, ...]
    exe: str = ""
    name: str = ""

    def as_dict(self) -> dict:
        return {
            "pid": self.pid,
            "create_time": self.create_time,
            "cmdline": [mask_sensitive(part) for part in self.cmdline],
            "cmdlineSummary": compact_cmdline(self.cmdline),
            "exe": self.exe,
            "name": self.name,
        }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def mask_sensitive(text: str) -> str:
    return SECRET_MASK_RE.sub(r"\1: ***MASKED***", str(text))


def compact_cmdline(cmdline: Sequence[str], max_len: int = 240) -> str:
    joined = mask_sensitive(" ".join(str(part) for part in (cmdline or ())))
    if len(joined) > max_len:
        return joined[:max_len] + "..."
    return joined


def _require_psutil():
    if psutil is None:
        raise WorkerCtlError("psutil-missing", "psutil is required for PID/port identity verification")
    return psutil


def validate_port(port: int) -> int:
    try:
        value = int(port)
    except (TypeError, ValueError):
        raise WorkerCtlError("invalid-port", f"port is not an integer: {port!r}")
    if not 1 <= value <= 65535:
        raise WorkerCtlError("invalid-port", f"port outside 1..65535: {value}")
    return value


def ensure_mutable_port(port: int) -> int:
    value = validate_port(port)
    if value in PROTECTED_PORTS:
        raise WorkerCtlError(
            "protected-port",
            f"port {value} belongs to Spring/Caddy core infrastructure and is never mutated",
            {"port": value, "protectedPorts": sorted(PROTECTED_PORTS)},
        )
    if value in READ_ONLY_PORTS:
        raise WorkerCtlError(
            "read-only-port",
            f"port {value} is inspect-only; use status/health without stop or restart",
            {"port": value, "readOnlyPorts": sorted(READ_ONLY_PORTS)},
        )
    return value


def process_identity(pid: int) -> ProcessIdentity:
    ps = _require_psutil()
    try:
        pid_value = int(pid)
    except (TypeError, ValueError):
        raise WorkerCtlError("invalid-pid", f"PID is not an integer: {pid!r}")
    if pid_value <= 0:
        raise WorkerCtlError("invalid-pid", f"PID must be positive: {pid_value}")
    try:
        proc = ps.Process(pid_value)
        with proc.oneshot():
            return ProcessIdentity(
                pid=pid_value,
                create_time=float(proc.create_time()),
                cmdline=tuple(str(part) for part in (proc.cmdline() or ())),
                exe=str(proc.exe() or ""),
                name=str(proc.name() or ""),
            )
    except ps.NoSuchProcess:
        raise WorkerCtlError("process-missing", f"PID {pid_value} does not exist", {"pid": pid_value})
    except (ps.AccessDenied, ps.ZombieProcess) as exc:
        raise WorkerCtlError(
            "process-inaccessible",
            f"PID {pid_value} cannot be inspected safely: {type(exc).__name__}",
            {"pid": pid_value, "errorType": type(exc).__name__},
        )


def _norm_match_text(text: str) -> str:
    value = str(text).replace("/", "\\")
    return value.lower() if os.name == "nt" else value


def _clean_tokens(cmd_contains: Iterable[str]) -> tuple[str, ...]:
    return tuple(str(token) for token in (cmd_contains or ()) if str(token))


def evaluate_identity(
    identity: ProcessIdentity,
    *,
    expected_pid: Optional[int],
    expected_create_time: Optional[float],
    cmd_contains: Iterable[str],
    tolerance_s: float = DEFAULT_IDENTITY_TOLERANCE_S,
) -> dict:
    tokens = _clean_tokens(cmd_contains)
    mismatches = []
    if expected_pid is None or expected_create_time is None or not tokens:
        mismatches.append("identity-fields-required")
    else:
        try:
            pid_expected = int(expected_pid)
        except (TypeError, ValueError):
            pid_expected = -1
        if identity.pid != pid_expected:
            mismatches.append("pid-mismatch")
        try:
            create_expected = float(expected_create_time)
        except (TypeError, ValueError):
            create_expected = float("nan")
        if create_expected != create_expected or abs(identity.create_time - create_expected) > float(tolerance_s):
            mismatches.append("creation-time-mismatch")
        joined = _norm_match_text(" ".join(identity.cmdline))
        parts = [_norm_match_text(part) for part in identity.cmdline]
        for token in tokens:
            needle = _norm_match_text(token)
            if needle not in joined and needle not in parts:
                mismatches.append(f"cmdline-token-missing:{token}")
    return {
        "ok": not mismatches,
        "mismatches": mismatches,
        "pid": identity.pid,
        "create_time": identity.create_time,
        "tokens": list(tokens),
    }


def _pythonish_executable(value: str) -> bool:
    base = os.path.basename(str(value or "").replace("/", "\\"))
    return bool(PYTHON_EXE_RE.match(base))


def is_python_identity(identity: ProcessIdentity) -> bool:
    candidates = [identity.name, identity.exe]
    if identity.cmdline:
        candidates.append(identity.cmdline[0])
    return any(_pythonish_executable(candidate) for candidate in candidates)


def self_chain() -> set[int]:
    chain = {os.getpid()}
    if psutil is None:
        return chain
    try:
        proc = psutil.Process()
        while True:
            parent = proc.parent()
            if parent is None:
                break
            chain.add(parent.pid)
            proc = parent
    except Exception:
        pass
    return chain


def listener_rows(port: int) -> list[dict]:
    ps = _require_psutil()
    port_value = validate_port(port)
    try:
        connections = ps.net_connections("tcp")
    except Exception as exc:
        raise WorkerCtlError(
            "port-inspect-failed",
            f"cannot inspect TCP listeners: {type(exc).__name__}: {exc}",
            {"port": port_value, "errorType": type(exc).__name__},
        )
    rows = []
    for conn in connections:
        if conn.status != "LISTEN" or not conn.laddr:
            continue
        lport = getattr(conn.laddr, "port", None)
        if lport is None and isinstance(conn.laddr, tuple) and len(conn.laddr) >= 2:
            lport = conn.laddr[1]
        if int(lport or 0) != port_value:
            continue
        address = getattr(conn.laddr, "ip", None)
        if address is None and isinstance(conn.laddr, tuple) and conn.laddr:
            address = conn.laddr[0]
        rows.append({"port": port_value, "address": str(address or ""), "pid": int(conn.pid or 0)})
    return sorted(rows, key=lambda row: (row["pid"], row["address"]))


def listener_pids(port: int) -> list[int]:
    return sorted({row["pid"] for row in listener_rows(port) if row["pid"] > 0})


def port_owner_pid(port: int) -> Optional[int]:
    owners = listener_pids(port)
    if len(owners) > 1:
        raise WorkerCtlError(
            "ambiguous-port-owner",
            f"port {port} has multiple distinct listener PIDs; refusing to choose one",
            {"port": port, "owners": owners},
        )
    return owners[0] if owners else None


def verify_worker_owner(
    port: int,
    *,
    expected_pid: Optional[int],
    expected_create_time: Optional[float],
    cmd_contains: Iterable[str],
    tolerance_s: float = DEFAULT_IDENTITY_TOLERANCE_S,
) -> ProcessIdentity:
    port_value = ensure_mutable_port(port)
    owner = port_owner_pid(port_value)
    if owner is None:
        raise WorkerCtlError("port-free", f"port {port_value} has no listener", {"port": port_value})
    expected_pid_value = None
    if expected_pid is not None:
        try:
            expected_pid_value = int(expected_pid)
        except (TypeError, ValueError):
            raise WorkerCtlError(
                "identity-required",
                f"expected PID is not an integer: {expected_pid!r}",
                {"port": port_value},
            )
    if expected_pid_value is not None and owner != expected_pid_value:
        raise WorkerCtlError(
            "port-owner-mismatch",
            f"port {port_value} owner PID {owner} does not match expected PID {expected_pid_value}",
            {"port": port_value, "ownerPid": owner, "expectedPid": expected_pid_value},
        )
    identity = process_identity(owner)
    verdict = evaluate_identity(
        identity,
        expected_pid=expected_pid,
        expected_create_time=expected_create_time,
        cmd_contains=cmd_contains,
        tolerance_s=tolerance_s,
    )
    if not verdict["ok"]:
        raise WorkerCtlError(
            "identity-mismatch",
            "process identity did not match the required PID + creation-time + command-line fingerprint",
            {"port": port_value, "mismatches": verdict["mismatches"], "identity": identity.as_dict()},
        )
    if identity.pid in self_chain():
        raise WorkerCtlError(
            "self-or-ancestor",
            "refusing to terminate this controller or one of its ancestors",
            {"pid": identity.pid},
        )
    if not is_python_identity(identity):
        raise WorkerCtlError(
            "not-python-worker",
            "verified listener is not a Python interpreter process",
            {"pid": identity.pid, "identity": identity.as_dict()},
        )
    return identity


def _loopback_host(host: str) -> bool:
    value = (host or "").strip().strip("[]").lower()
    if value in {"localhost", "::1"}:
        return True
    if value.startswith("127."):
        try:
            parts = [int(part) for part in value.split(".")]
            return len(parts) == 4 and parts[0] == 127 and all(0 <= part <= 255 for part in parts)
        except ValueError:
            return False
    return False


def validate_loopback_url(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise WorkerCtlError("invalid-health-url", f"health URL must be absolute http(s): {url!r}")
    if not _loopback_host(parsed.hostname):
        raise WorkerCtlError(
            "non-loopback-url",
            "worker health checks are limited to loopback URLs",
            {"host": parsed.hostname},
        )
    return str(url)


def probe_health(url: str, timeout: float = 2.0) -> dict:
    checked_url = validate_loopback_url(url)
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    started = time.monotonic()
    try:
        with opener.open(checked_url, timeout=float(timeout)) as response:
            body = response.read(4097)
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            body = exc.read(4097)
        except Exception:
            body = b""
    except Exception as exc:
        return {
            "ok": False,
            "status": None,
            "url": checked_url,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsedMs": int((time.monotonic() - started) * 1000),
        }
    body_sha = hashlib.sha256(body).hexdigest() if body else None
    result = {
        "ok": status == 200,
        "status": status,
        "url": checked_url,
        "bodySha256": body_sha,
        "bodyBytes": len(body),
        "elapsedMs": int((time.monotonic() - started) * 1000),
    }
    if status in AUTH_STATUSES:
        result["authStatus"] = True
    return result


def wait_for_healthz(url: str, timeout: float = 10.0, process: Optional[subprocess.Popen] = None) -> dict:
    deadline = time.monotonic() + float(timeout)
    last = None
    while True:
        if process is not None and process.poll() is not None:
            raise WorkerCtlError(
                "worker-exited",
                f"started worker exited before /healthz became healthy (exit {process.returncode})",
                {"exitCode": process.returncode, "lastProbe": last},
            )
        last = probe_health(url, timeout=min(2.0, max(0.2, deadline - time.monotonic())))
        if last["ok"] and last["status"] == 200:
            return last
        if last.get("status") in AUTH_STATUSES:
            raise WorkerCtlError(
                "health-auth-error",
                "health endpoint returned 401/403/429; not retrying that endpoint",
                {"lastProbe": last},
            )
        if time.monotonic() >= deadline:
            raise WorkerCtlError(
                "health-timeout",
                "timed out waiting for /healthz HTTP 200",
                {"timeoutS": float(timeout), "lastProbe": last},
            )
        time.sleep(min(0.15, max(0.02, deadline - time.monotonic())))


def wait_for_port_drain(port: int, timeout: float = 10.0) -> dict:
    port_value = validate_port(port)
    deadline = time.monotonic() + float(timeout)
    rows = listener_rows(port_value)
    while rows:
        if time.monotonic() >= deadline:
            raise WorkerCtlError(
                "port-drain-timeout",
                f"port {port_value} still has a listener after the stop timeout",
                {"port": port_value, "listeners": rows, "timeoutS": float(timeout)},
            )
        time.sleep(min(0.1, max(0.02, deadline - time.monotonic())))
        rows = listener_rows(port_value)
    return {"ok": True, "port": port_value, "drained": True}


@contextmanager
def port_operation_lock(port: int, timeout_s: float = DEFAULT_PORT_LOCK_TIMEOUT_S):
    """Per-port byte-range single-flight lock preventing concurrent start/stop/restart races."""
    port_value = ensure_mutable_port(port)
    lock_dir = PROJECT_ROOT / "var" / "python-workerctl" / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f"port-{port_value}.lock"
    handle = open(lock_path, "a+b")
    locked = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() < 1:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + max(0.1, float(timeout_s))
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise WorkerCtlError(
                            "port-lock-busy",
                            f"port {port_value} lifecycle lock is busy",
                            {"port": port_value, "timeoutS": float(timeout_s)},
                        )
                    time.sleep(0.02)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            locked = True
        yield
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
                pass
        handle.close()


def _validate_start_inputs(
    port_value: int,
    command: Sequence[str],
    log_dir: Optional[os.PathLike | str],
    label: Optional[str],
    health_url: Optional[str],
) -> tuple[list[str], Path, Path, str]:
    if isinstance(command, (str, bytes)) or not command:
        raise WorkerCtlError("invalid-command", "command must be a non-empty argv sequence")
    argv = [str(part) for part in command]
    if not _pythonish_executable(argv[0]):
        raise WorkerCtlError(
            "not-python-command",
            "worker start command must invoke a Python interpreter directly",
            {"executable": os.path.basename(argv[0])},
        )
    log_root = Path(log_dir) if log_dir is not None else PROJECT_ROOT / "var" / "python-workerctl"
    try:
        log_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkerCtlError(
            "log-dir-unwritable",
            f"cannot create worker log directory {log_root}: {exc}",
            {"logDir": str(log_root), "errorType": type(exc).__name__},
        )
    safe_label = _sanitize_label(label or f"worker-{port_value}")
    stdout_path = log_root / f"{safe_label}.stdout.log"
    stderr_path = log_root / f"{safe_label}.stderr.log"
    url = health_url or f"http://127.0.0.1:{port_value}/healthz"
    validate_loopback_url(url)
    return argv, stdout_path, stderr_path, url


def _stop_verified_worker_locked(
    port_value: int,
    *,
    expected_pid: Optional[int],
    expected_create_time: Optional[float],
    cmd_contains: Iterable[str],
    timeout: float = 10.0,
    tolerance_s: float = DEFAULT_IDENTITY_TOLERANCE_S,
) -> dict:
    if expected_pid is None or expected_create_time is None or not _clean_tokens(cmd_contains):
        raise WorkerCtlError(
            "identity-required",
            "stop requires expected_pid, expected_create_time, and at least one command-line token",
            {"port": port_value},
        )
    deadline = time.monotonic() + float(timeout)

    def remaining() -> float:
        return max(0.1, deadline - time.monotonic())

    identity = verify_worker_owner(
        port_value,
        expected_pid=expected_pid,
        expected_create_time=expected_create_time,
        cmd_contains=cmd_contains,
        tolerance_s=tolerance_s,
    )
    ps = _require_psutil()
    termination = "already-exited"
    try:
        proc = ps.Process(identity.pid)
        verify_worker_owner(
            port_value,
            expected_pid=expected_pid,
            expected_create_time=expected_create_time,
            cmd_contains=cmd_contains,
            tolerance_s=tolerance_s,
        )
        proc.terminate()
        termination = "terminate"
        try:
            proc.wait(timeout=min(3.0, remaining()))
        except ps.TimeoutExpired:
            verify_worker_owner(
                port_value,
                expected_pid=expected_pid,
                expected_create_time=expected_create_time,
                cmd_contains=cmd_contains,
                tolerance_s=tolerance_s,
            )
            proc.kill()
            termination = "kill"
            proc.wait(timeout=remaining())
    except ps.NoSuchProcess:
        termination = "already-exited"
    except ps.TimeoutExpired:
        raise WorkerCtlError(
            "stop-timeout",
            f"PID {identity.pid} did not exit within {float(timeout)} seconds",
            {"pid": identity.pid, "timeoutS": float(timeout)},
        )
    drain = wait_for_port_drain(port_value, timeout=remaining())
    return {
        "ok": True,
        "port": port_value,
        "pid": identity.pid,
        "create_time": identity.create_time,
        "termination": termination,
        "portDrained": bool(drain["drained"]),
    }


def stop_verified_worker(
    port: int,
    *,
    expected_pid: Optional[int],
    expected_create_time: Optional[float],
    cmd_contains: Iterable[str],
    timeout: float = 10.0,
    tolerance_s: float = DEFAULT_IDENTITY_TOLERANCE_S,
) -> dict:
    port_value = ensure_mutable_port(port)
    if expected_pid is None or expected_create_time is None or not _clean_tokens(cmd_contains):
        raise WorkerCtlError(
            "identity-required",
            "stop requires expected_pid, expected_create_time, and at least one command-line token",
            {"port": port_value},
        )
    with port_operation_lock(port_value):
        return _stop_verified_worker_locked(
            port_value,
            expected_pid=expected_pid,
            expected_create_time=expected_create_time,
            cmd_contains=cmd_contains,
            timeout=timeout,
            tolerance_s=tolerance_s,
        )


def _sanitize_label(label: str) -> str:
    value = LABEL_SAFE_RE.sub("_", str(label or "worker")).strip("._")
    return value or "worker"


def _spawn_kwargs() -> dict:
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        return {"creationflags": flags}
    return {"start_new_session": True}


def _cleanup_started_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except Exception:
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        except Exception:
            pass


def _release_detached_popen(proc: subprocess.Popen) -> None:
    try:
        proc._child_created = False
    except Exception:
        pass


def _same_or_child_of_launcher(owner_pid: int, launcher_pid: int) -> bool:
    if owner_pid == launcher_pid:
        return True
    ps = _require_psutil()
    try:
        owner = ps.Process(owner_pid)
        if int(owner.ppid()) == int(launcher_pid):
            return True
        seen = {owner_pid}
        parent = owner.parent()
        while parent is not None and parent.pid not in seen:
            if parent.pid == launcher_pid:
                return True
            seen.add(parent.pid)
            parent = parent.parent()
    except Exception:
        return False
    return False


def _start_command_tokens(argv: Sequence[str]) -> tuple[str, ...]:
    return tuple(str(part) for part in argv[1:] if str(part))


def _started_owner_identity(port: int, proc: subprocess.Popen, argv: Sequence[str]) -> ProcessIdentity:
    owners = listener_pids(port)
    if len(owners) != 1:
        raise WorkerCtlError(
            "start-owner-unverified",
            f"started worker did not produce exactly one listener on port {port}",
            {"port": port, "owners": owners, "launcherPid": proc.pid},
        )
    identity = process_identity(owners[0])
    tokens = _start_command_tokens(argv)
    missing = []
    joined = _norm_match_text(" ".join(identity.cmdline))
    parts = [_norm_match_text(part) for part in identity.cmdline]
    for token in tokens:
        needle = _norm_match_text(token)
        if needle not in joined and needle not in parts:
            missing.append(token)
    related = _same_or_child_of_launcher(identity.pid, proc.pid)
    if missing or not related or not is_python_identity(identity):
        raise WorkerCtlError(
            "start-owner-unverified",
            "port owner after start is not verifiably the launched Python worker",
            {
                "port": port,
                "ownerPid": identity.pid,
                "launcherPid": proc.pid,
                "missingCommandTokens": missing,
                "launcherRelated": related,
                "python": is_python_identity(identity),
                "identity": identity.as_dict(),
            },
        )
    return identity


def _start_worker_locked(
    port_value: int,
    argv: list[str],
    stdout_path: Path,
    stderr_path: Path,
    url: str,
    *,
    cwd: Optional[os.PathLike | str] = None,
    health_timeout: float = 10.0,
    env: Optional[Mapping[str, str]] = None,
) -> dict:
    existing = listener_rows(port_value)
    if existing:
        raise WorkerCtlError(
            "port-in-use",
            f"port {port_value} already has a listener; use restart with a verified identity",
            {"port": port_value, "listeners": existing},
        )
    merged_env = None
    if env is not None:
        merged_env = os.environ.copy()
        merged_env.update({str(key): str(value) for key, value in env.items()})
    try:
        with stdout_path.open("ab", buffering=0) as stdout_log, stderr_path.open("ab", buffering=0) as stderr_log:
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd or PROJECT_ROOT),
                env=merged_env,
                stdin=subprocess.DEVNULL,
                stdout=stdout_log,
                stderr=stderr_log,
                close_fds=True,
                **_spawn_kwargs(),
            )
    except Exception as exc:
        raise WorkerCtlError(
            "start-failed",
            f"failed to start worker: {type(exc).__name__}: {exc}",
            {"errorType": type(exc).__name__},
        )
    try:
        health = wait_for_healthz(url, timeout=health_timeout, process=proc)
        identity = _started_owner_identity(port_value, proc, argv)
    except Exception:
        _cleanup_started_process(proc)
        raise
    _release_detached_popen(proc)
    return {
        "ok": True,
        "port": port_value,
        "pid": identity.pid,
        "launcherPid": proc.pid,
        "identity": identity.as_dict(),
        "command": [mask_sensitive(part) for part in argv],
        "cwd": str(cwd or PROJECT_ROOT),
        "stdoutLog": str(stdout_path),
        "stderrLog": str(stderr_path),
        "health": health,
    }


def start_worker(
    command: Sequence[str],
    *,
    port: int,
    log_dir: Optional[os.PathLike | str] = None,
    label: Optional[str] = None,
    cwd: Optional[os.PathLike | str] = None,
    health_url: Optional[str] = None,
    health_timeout: float = 10.0,
    env: Optional[Mapping[str, str]] = None,
) -> dict:
    port_value = ensure_mutable_port(port)
    argv, stdout_path, stderr_path, url = _validate_start_inputs(
        port_value, command, log_dir, label, health_url
    )
    with port_operation_lock(port_value):
        return _start_worker_locked(
            port_value,
            argv,
            stdout_path,
            stderr_path,
            url,
            cwd=cwd,
            health_timeout=health_timeout,
            env=env,
        )


def restart_worker(
    port: int,
    command: Sequence[str],
    *,
    expected_pid: Optional[int] = None,
    expected_create_time: Optional[float] = None,
    cmd_contains: Iterable[str] = (),
    log_dir: Optional[os.PathLike | str] = None,
    label: Optional[str] = None,
    cwd: Optional[os.PathLike | str] = None,
    health_url: Optional[str] = None,
    stop_timeout: float = 10.0,
    health_timeout: float = 10.0,
    tolerance_s: float = DEFAULT_IDENTITY_TOLERANCE_S,
    env: Optional[Mapping[str, str]] = None,
) -> dict:
    port_value = ensure_mutable_port(port)
    argv, stdout_path, stderr_path, url = _validate_start_inputs(
        port_value, command, log_dir, label, health_url
    )
    with port_operation_lock(port_value):
        owners = listener_pids(port_value)
        if len(owners) > 1:
            raise WorkerCtlError(
                "ambiguous-port-owner",
                f"port {port_value} has multiple distinct listener PIDs; refusing to choose one",
                {"port": port_value, "owners": owners},
            )
        if owners:
            stopped = _stop_verified_worker_locked(
                port_value,
                expected_pid=expected_pid,
                expected_create_time=expected_create_time,
                cmd_contains=cmd_contains,
                timeout=stop_timeout,
                tolerance_s=tolerance_s,
            )
        else:
            stopped = {"ok": True, "port": port_value, "state": "port-free", "portDrained": True}
        started = _start_worker_locked(
            port_value,
            argv,
            stdout_path,
            stderr_path,
            url,
            cwd=cwd,
            health_timeout=health_timeout,
            env=env,
        )
        return {"ok": True, "port": port_value, "stopped": stopped, "started": started}


def status_report(port: int, health_url: Optional[str] = None, timeout: float = 2.0) -> dict:
    port_value = validate_port(port)
    rows = listener_rows(port_value)
    owners = []
    for pid in sorted({row["pid"] for row in rows if row["pid"] > 0}):
        try:
            identity = process_identity(pid)
            row = identity.as_dict()
            row["python"] = is_python_identity(identity)
            row["selfOrAncestor"] = pid in self_chain()
            owners.append(row)
        except WorkerCtlError as exc:
            owners.append({"pid": pid, "error": exc.reason, "errorType": exc.reason})
    url = health_url or f"http://127.0.0.1:{port_value}/healthz"
    health = probe_health(url, timeout=timeout)
    return {
        "ok": True,
        "port": port_value,
        "protected": port_value in PROTECTED_PORTS,
        "readOnly": port_value in READ_ONLY_PORTS,
        "listeners": rows,
        "owners": owners,
        "health": health,
    }


start_detached_worker = start_worker
stop_worker = stop_verified_worker
restart_isolated_worker = restart_worker
inspect_worker = status_report


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _command(values: Optional[Sequence[str]]) -> list[str]:
    items = list(values or [])
    if items and items[0] == "--":
        items = items[1:]
    return items


def _error_exit(exc: WorkerCtlError) -> int:
    _emit(exc.as_dict())
    if exc.reason in {
        "protected-port",
        "read-only-port",
        "identity-required",
        "identity-mismatch",
        "port-owner-mismatch",
        "not-python-worker",
        "not-python-command",
        "self-or-ancestor",
        "non-loopback-url",
        "ambiguous-port-owner",
        "start-owner-unverified",
    }:
        return 3
    if exc.reason in {
        "port-free",
        "process-missing",
        "health-timeout",
        "health-auth-error",
        "worker-exited",
        "port-in-use",
        "port-drain-timeout",
        "stop-timeout",
    }:
        return 2
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PID-verified isolated Python HTTP worker controller")
    sub = parser.add_subparsers(dest="command_name", required=True)

    for name in ("status", "inspect"):
        item = sub.add_parser(name, help="read-only listener/process/health inspection")
        item.add_argument("--port", type=int, required=True)
        item.add_argument("--health-url", default=None)
        item.add_argument("--timeout", type=float, default=2.0)

    health = sub.add_parser("health", help="probe /healthz once and exit non-zero unless HTTP 200")
    health.add_argument("--port", type=int, default=None)
    health.add_argument("--url", default=None)
    health.add_argument("--timeout", type=float, default=2.0)

    def add_start_args(item):
        item.add_argument("--port", type=int, required=True)
        item.add_argument("--label", default=None)
        item.add_argument("--cwd", default=None)
        item.add_argument("--log-dir", default=None)
        item.add_argument("--health-url", default=None)
        item.add_argument("--health-timeout", type=float, default=10.0)

    start = sub.add_parser("start", help="start a detached worker after proving the port is free")
    add_start_args(start)
    start.add_argument("worker_command", nargs=argparse.REMAINDER)

    stop = sub.add_parser("stop", help="stop only a PID/create-time/cmdline-verified worker")
    stop.add_argument("--port", type=int, required=True)
    stop.add_argument("--pid", type=int, required=True)
    stop.add_argument("--create-time", type=float, required=True)
    stop.add_argument("--cmd-contains", action="append", required=True)
    stop.add_argument("--timeout", type=float, default=10.0)
    stop.add_argument("--identity-tolerance", type=float, default=DEFAULT_IDENTITY_TOLERANCE_S)

    restart = sub.add_parser("restart", help="verified stop, port drain wait, detached start, health verify")
    add_start_args(restart)
    restart.add_argument("--pid", type=int, default=None)
    restart.add_argument("--create-time", type=float, default=None)
    restart.add_argument("--cmd-contains", action="append", default=[])
    restart.add_argument("--stop-timeout", type=float, default=10.0)
    restart.add_argument("--identity-tolerance", type=float, default=DEFAULT_IDENTITY_TOLERANCE_S)
    restart.add_argument("worker_command", nargs=argparse.REMAINDER)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command_name in {"status", "inspect"}:
            _emit(status_report(args.port, health_url=args.health_url, timeout=args.timeout))
            return 0
        if args.command_name == "health":
            if args.url:
                url = args.url
            elif args.port:
                url = f"http://127.0.0.1:{validate_port(args.port)}/healthz"
            else:
                raise WorkerCtlError("invalid-health-url", "health requires --url or --port")
            probe = probe_health(url, timeout=args.timeout)
            _emit({"ok": bool(probe["ok"]), "health": probe})
            return 0 if probe["ok"] else 2
        if args.command_name == "start":
            _emit(start_worker(
                _command(args.worker_command),
                port=args.port,
                log_dir=args.log_dir,
                label=args.label,
                cwd=args.cwd,
                health_url=args.health_url,
                health_timeout=args.health_timeout,
            ))
            return 0
        if args.command_name == "stop":
            _emit(stop_verified_worker(
                args.port,
                expected_pid=args.pid,
                expected_create_time=args.create_time,
                cmd_contains=args.cmd_contains,
                timeout=args.timeout,
                tolerance_s=args.identity_tolerance,
            ))
            return 0
        if args.command_name == "restart":
            _emit(restart_worker(
                args.port,
                _command(args.worker_command),
                expected_pid=args.pid,
                expected_create_time=args.create_time,
                cmd_contains=args.cmd_contains,
                log_dir=args.log_dir,
                label=args.label,
                cwd=args.cwd,
                health_url=args.health_url,
                stop_timeout=args.stop_timeout,
                health_timeout=args.health_timeout,
                tolerance_s=args.identity_tolerance,
            ))
            return 0
        raise WorkerCtlError("invalid-command", f"unknown command {args.command_name}")
    except WorkerCtlError as exc:
        return _error_exit(exc)
    except Exception as exc:
        _emit({"ok": False, "reason": "internal-error", "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
