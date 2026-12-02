#!/usr/bin/env python3
"""python_worker_probe.py — ephemeral isolated Python worker probe.

The probe starts a short-lived child copy of this script as a stdlib
``http.server`` worker bound by the operating system to ``127.0.0.1:0``.
It measures startup/readiness, `/healthz` latency, graceful stdin-triggered
shutdown, and stop-plus-replacement reload turnaround.  The worker never
binds a fixed or protected port and exits when its stdin pipe closes, so a
parent exit cannot leave a permanent daemon behind.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = Path(__file__).resolve()
NEVER_BIND_PORTS = frozenset({80, 443, 18180, 18181, 18190, 18310})
AUTH_STATUSES = frozenset({401, 403, 429})
DEFAULT_HUB_URL = "http://127.0.0.1:18310/healthz"
MAX_BODY_BYTES = 8192


class ProbeError(RuntimeError):
    """Structured probe failure with a stable machine-readable reason."""

    def __init__(self, reason: str, message: str, details: Optional[dict] = None):
        super().__init__(message)
        self.reason = reason
        self.details = details or {}

    def as_dict(self) -> dict:
        return {"reason": self.reason, "message": str(self), "details": self.details}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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
        raise ProbeError("invalid-health-url", f"health URL must be absolute http(s): {url!r}")
    if not _loopback_host(parsed.hostname):
        raise ProbeError(
            "non-loopback-url",
            "worker and hub probes are limited to loopback URLs",
            {"host": parsed.hostname},
        )
    return str(url)


def _fetch_json(url: str, timeout: float = 2.0) -> dict:
    checked_url = validate_loopback_url(url)
    opener = urllib.request.build_opener(_NoRedirect)
    started = time.monotonic()
    body = b""
    try:
        with opener.open(checked_url, timeout=float(timeout)) as response:
            body = response.read(MAX_BODY_BYTES + 1)
            status = int(response.status)
        error = None
        error_type = None
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            body = exc.read(MAX_BODY_BYTES + 1)
        except Exception:
            body = b""
        error = None
        error_type = None
    except Exception as exc:
        status = None
        error = f"{type(exc).__name__}: {exc}"
        error_type = type(exc).__name__
    elapsed_ms = int((time.monotonic() - started) * 1000)
    truncated = len(body) > MAX_BODY_BYTES
    body = body[:MAX_BODY_BYTES]
    decoded = None
    json_error = None
    if body:
        try:
            decoded = json.loads(body.decode("utf-8", errors="replace"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            json_error = type(exc).__name__
    return {
        "ok": status == 200,
        "status": status,
        "url": checked_url,
        "elapsedMs": elapsed_ms,
        "bodyBytes": len(body),
        "bodySha256": hashlib.sha256(body).hexdigest() if body else None,
        "bodyTruncated": truncated,
        "json": decoded,
        "jsonError": json_error,
        "error": error,
        "errorType": error_type,
    }


def summarize_fetch(fetch: dict) -> dict:
    """Return response metadata without exposing raw body values."""
    summary = {
        "ok": bool(fetch.get("ok")),
        "status": fetch.get("status"),
        "url": fetch.get("url"),
        "elapsedMs": fetch.get("elapsedMs"),
        "bodyBytes": fetch.get("bodyBytes"),
        "bodySha256": fetch.get("bodySha256"),
        "bodyTruncated": bool(fetch.get("bodyTruncated")),
    }
    if fetch.get("error"):
        summary["error"] = fetch.get("error")
        summary["errorType"] = fetch.get("errorType")
    if fetch.get("jsonError"):
        summary["jsonError"] = fetch.get("jsonError")
    decoded = fetch.get("json")
    if isinstance(decoded, dict):
        summary["jsonKeys"] = sorted(str(key) for key in decoded.keys())[:12]
        if isinstance(decoded.get("ok"), bool):
            summary["jsonOk"] = decoded["ok"]
    elif decoded is not None:
        summary["jsonType"] = type(decoded).__name__
    if summary.get("status") in AUTH_STATUSES:
        summary["authStatus"] = True
    return summary


def probe_hub(url: str = DEFAULT_HUB_URL, timeout: float = 2.0) -> dict:
    """Probe a loopback hub health endpoint exactly once, read-only."""
    try:
        fetch = _fetch_json(url, timeout=timeout)
    except ProbeError as exc:
        return {"ok": False, "readOnly": True, "attempts": 1, "error": exc.reason, "details": exc.details}
    summary = summarize_fetch(fetch)
    summary["readOnly"] = True
    summary["attempts"] = 1
    if summary.get("status") in AUTH_STATUSES:
        summary["authNoRetry"] = True
    return summary


class _WorkerHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            body = json.dumps({
                "ok": True,
                "pid": os.getpid(),
                "port": self.server.server_address[1],
                "token": self.server.worker_token,
            }, sort_keys=True).encode("utf-8")
            status = 200
        else:
            body = b"not found"
            status = 404
        self.send_response(status)
        self.send_header("Content-Type", "application/json" if status == 200 else "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def _atomic_write_json(path: Path, payload: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def run_worker(ready_file: Path, token: str) -> int:
    """Run the transient worker until stdin receives a line or reaches EOF."""
    server = None
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _WorkerHandler)
        server.timeout = 0.1
        server.worker_token = token
        host, port = server.server_address[:2]
        _atomic_write_json(Path(ready_file), {
            "ok": True,
            "host": host,
            "pid": os.getpid(),
            "port": port,
            "token": token,
        })
        stop_requested = threading.Event()

        def watch_stdin():
            try:
                sys.stdin.readline()
            except Exception:
                pass
            stop_requested.set()

        watcher = threading.Thread(target=watch_stdin, name="python-worker-probe-stdin", daemon=True)
        watcher.start()
        while not stop_requested.is_set():
            server.handle_request()
        return 0
    except Exception as exc:
        print(f"worker-error {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            try:
                server.server_close()
            except Exception:
                pass


def _tail_file(path: Path, max_chars: int = 800) -> str:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return ""
    return data[-max_chars * 2:].decode("utf-8", errors="replace")[-max_chars:]


def _close_stdin(proc: subprocess.Popen, send_stop: bool = False) -> None:
    pipe = proc.stdin
    if pipe is None or pipe.closed:
        return
    try:
        if send_stop and proc.poll() is None:
            pipe.write("stop\n")
            pipe.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    try:
        pipe.close()
    except (BrokenPipeError, OSError, ValueError):
        pass


def _force_cleanup_process(proc: subprocess.Popen) -> None:
    try:
        _close_stdin(proc, send_stop=True)
        if proc.poll() is None:
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
    except Exception:
        pass


def _process_failure_details(proc: subprocess.Popen, stdout_path: Path, stderr_path: Path) -> dict:
    return {
        "exitCode": proc.poll(),
        "stdoutTail": _tail_file(stdout_path),
        "stderrTail": _tail_file(stderr_path),
    }


def _wait_for_ready(proc: subprocess.Popen, ready_path: Path, token: str, deadline: float,
                    started: float, stdout_path: Path, stderr_path: Path) -> dict:
    while True:
        if proc.poll() is not None:
            raise ProbeError(
                "worker-exited",
                f"worker exited before writing readiness state (exit {proc.returncode})",
                _process_failure_details(proc, stdout_path, stderr_path),
            )
        if ready_path.exists():
            try:
                state = json.loads(ready_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ProbeError(
                    "ready-file-invalid",
                    f"worker readiness file is invalid: {type(exc).__name__}",
                    {"readyFile": str(ready_path)},
                )
            port = state.get("port")
            if state.get("token") != token:
                raise ProbeError("ready-token-mismatch", "worker readiness token did not match", {})
            if int(state.get("pid") or 0) != int(proc.pid):
                raise ProbeError(
                    "ready-pid-mismatch",
                    "worker readiness PID did not match the spawned child PID",
                    {"readyPid": state.get("pid"), "childPid": proc.pid},
                )
            if state.get("host") != "127.0.0.1" or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ProbeError(
                    "ready-endpoint-invalid",
                    "worker readiness state did not describe a loopback ephemeral TCP port",
                    {"state": {key: state.get(key) for key in ("host", "port")}},
                )
            if port in NEVER_BIND_PORTS:
                raise ProbeError(
                    "protected-port-bound",
                    "ephemeral worker unexpectedly bound a protected port",
                    {"port": port, "neverBindPorts": sorted(NEVER_BIND_PORTS)},
                )
            state["readyMs"] = int((time.monotonic() - started) * 1000)
            return state
        if time.monotonic() >= deadline:
            raise ProbeError(
                "ready-timeout",
                "timed out waiting for the worker readiness file",
                _process_failure_details(proc, stdout_path, stderr_path),
            )
        time.sleep(0.02)


def _worker_python_executable() -> str:
    base = getattr(sys, "_base_executable", None)
    if base and Path(base).is_file():
        return str(base)
    return sys.executable


def _start_worker(temp_root: Path, label: str, timeout_s: float) -> dict:
    token = uuid.uuid4().hex
    ready_path = temp_root / f"{label}.ready.json"
    stdout_path = temp_root / f"{label}.stdout.log"
    stderr_path = temp_root / f"{label}.stderr.log"
    argv = [
        _worker_python_executable(),
        "-B",
        str(SCRIPT_PATH),
        "--worker",
        "--ready-file",
        str(ready_path),
        "--token",
        token,
    ]
    started = time.monotonic()
    deadline = started + float(timeout_s)
    try:
        with stdout_path.open("wb") as stdout_log, stderr_path.open("wb") as stderr_log:
            proc = subprocess.Popen(
                argv,
                cwd=str(PROJECT_ROOT),
                stdin=subprocess.PIPE,
                stdout=stdout_log,
                stderr=stderr_log,
                text=True,
                close_fds=True,
            )
    except Exception as exc:
        raise ProbeError(
            "worker-start-failed",
            f"failed to start worker child: {type(exc).__name__}: {exc}",
            {"errorType": type(exc).__name__},
        )
    try:
        state = _wait_for_ready(proc, ready_path, token, deadline, started, stdout_path, stderr_path)
    except Exception:
        _force_cleanup_process(proc)
        raise
    return {
        "proc": proc,
        "token": token,
        "pid": int(proc.pid),
        "port": int(state["port"]),
        "readyMs": int(state["readyMs"]),
        "startedAt": started,
        "deadline": deadline,
        "stdoutPath": stdout_path,
        "stderrPath": stderr_path,
    }


def _wait_for_worker_health(handle: dict) -> dict:
    proc = handle["proc"]
    url = f"http://127.0.0.1:{handle['port']}/healthz"
    attempts = 0
    last_summary = None
    while True:
        if proc.poll() is not None:
            raise ProbeError(
                "worker-exited",
                f"worker exited before /healthz verification (exit {proc.returncode})",
                _process_failure_details(proc, handle["stdoutPath"], handle["stderrPath"]),
            )
        remaining = handle["deadline"] - time.monotonic()
        if remaining <= 0:
            raise ProbeError(
                "health-timeout",
                "timed out waiting for ephemeral worker /healthz HTTP 200",
                {"lastProbe": last_summary},
            )
        fetch = _fetch_json(url, timeout=min(1.0, max(0.1, remaining)))
        attempts += 1
        last_summary = summarize_fetch(fetch)
        if fetch.get("status") in AUTH_STATUSES:
            raise ProbeError(
                "health-auth-error",
                "ephemeral worker health endpoint returned 401/403/429; not retrying",
                {"lastProbe": last_summary},
            )
        decoded = fetch.get("json")
        if fetch.get("status") == 200 and isinstance(decoded, dict) and decoded.get("ok") is True:
            if decoded.get("token") == handle["token"] and int(decoded.get("pid") or 0) == int(proc.pid):
                last_summary["attempts"] = attempts
                last_summary["timeToHealthMs"] = int((time.monotonic() - handle["startedAt"]) * 1000)
                last_summary["workerVerified"] = True
                return last_summary
            raise ProbeError(
                "health-identity-mismatch",
                "health response did not match the spawned worker PID/token",
                {"lastProbe": last_summary},
            )
        if fetch.get("status") is not None:
            raise ProbeError(
                "health-unexpected-response",
                "ephemeral worker returned an unexpected health response",
                {"lastProbe": last_summary},
            )
        time.sleep(min(0.05, max(0.01, handle["deadline"] - time.monotonic())))


def _stop_worker(handle: dict, timeout_s: float) -> dict:
    proc = handle["proc"]
    started = time.monotonic()
    if proc.poll() is None:
        _close_stdin(proc, send_stop=True)
    try:
        exit_code = proc.wait(timeout=float(timeout_s))
    except subprocess.TimeoutExpired:
        _force_cleanup_process(proc)
        raise ProbeError(
            "stop-timeout",
            f"worker PID {proc.pid} did not stop gracefully within {float(timeout_s)} seconds",
            {"pid": proc.pid, "timeoutS": float(timeout_s)},
        )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    result = {
        "ok": exit_code == 0,
        "pid": int(proc.pid),
        "exitCode": int(exit_code),
        "graceful": exit_code == 0,
        "elapsedMs": elapsed_ms,
        "stdoutTail": _tail_file(handle["stdoutPath"]),
        "stderrTail": _tail_file(handle["stderrPath"]),
    }
    if exit_code != 0:
        raise ProbeError(
            "worker-exit-nonzero",
            f"worker PID {proc.pid} exited with code {exit_code} during graceful stop",
            result,
        )
    return result


def run_probe(timeout_s: float = 8.0, stop_timeout_s: float = 5.0,
              include_hub: bool = False, hub_url: str = DEFAULT_HUB_URL) -> dict:
    """Measure one ephemeral worker start, graceful stop, and replacement reload."""
    result = {
        "schemaVersion": "python-worker-probe.v1",
        "ok": False,
        "constraints": {
            "bind": "127.0.0.1:0",
            "neverBindPorts": sorted(NEVER_BIND_PORTS),
            "permanentDaemon": False,
        },
        "hub": {"requested": bool(include_hub)},
    }
    with tempfile.TemporaryDirectory(prefix="python-worker-probe-") as temp_name:
        temp_root = Path(temp_name)
        active = []
        try:
            first = _start_worker(temp_root, "initial", timeout_s)
            active.append(first)
            first_health = _wait_for_worker_health(first)

            reload_started = time.monotonic()
            first_stop = _stop_worker(first, stop_timeout_s)
            active.remove(first)

            replacement = _start_worker(temp_root, "reload", timeout_s)
            active.append(replacement)
            replacement_health = _wait_for_worker_health(replacement)
            reload_turnaround_ms = int((time.monotonic() - reload_started) * 1000)
            replacement_stop = _stop_worker(replacement, stop_timeout_s)
            active.remove(replacement)

            result["timingsMs"] = {
                "startup": first_health["timeToHealthMs"],
                "health": first_health["elapsedMs"],
                "gracefulStop": first_stop["elapsedMs"],
                "reloadTurnaround": reload_turnaround_ms,
            }
            result["worker"] = {
                "initial": {
                    "pid": first["pid"],
                    "port": first["port"],
                    "readyMs": first["readyMs"],
                    "health": first_health,
                },
                "stop": first_stop,
                "reload": {
                    "pid": replacement["pid"],
                    "port": replacement["port"],
                    "readyMs": replacement["readyMs"],
                    "health": replacement_health,
                    "cleanupStop": replacement_stop,
                },
            }
            result["ok"] = True
        except ProbeError as exc:
            result["error"] = exc.as_dict()
        finally:
            for handle in reversed(active):
                _force_cleanup_process(handle["proc"])
    if include_hub:
        hub = probe_hub(hub_url)
        hub["requested"] = True
        result["hub"] = hub
    return result


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="measure ephemeral isolated Python worker health and reload")
    parser.add_argument("--timeout-s", type=float, default=8.0, help="startup/health timeout per worker")
    parser.add_argument("--stop-timeout-s", type=float, default=5.0, help="graceful stop timeout per worker")
    parser.add_argument("--probe-hub", action="store_true", help="also probe 127.0.0.1:18310/healthz once, read-only")
    parser.add_argument("--hub-url", default=DEFAULT_HUB_URL, help=argparse.SUPPRESS)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--token", default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.worker:
        if not args.ready_file or not args.token:
            _emit({"ok": False, "reason": "worker-args-required"})
            return 2
        return run_worker(Path(args.ready_file), args.token)
    if args.timeout_s <= 0 or args.stop_timeout_s <= 0:
        _emit({"ok": False, "reason": "invalid-timeout"})
        return 2
    try:
        result = run_probe(
            timeout_s=args.timeout_s,
            stop_timeout_s=args.stop_timeout_s,
            include_hub=args.probe_hub,
            hub_url=args.hub_url,
        )
    except Exception as exc:
        result = {
            "schemaVersion": "python-worker-probe.v1",
            "ok": False,
            "error": {"reason": "internal-error", "message": f"{type(exc).__name__}: {exc}", "details": {}},
        }
    _emit(result)
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
