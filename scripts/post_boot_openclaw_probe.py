#!/usr/bin/env python3
"""post_boot_openclaw_probe.py — bounded read-only OpenClaw Gateway probe.

The probe verifies the parts that survive reboot inspection for the on-demand
OpenClaw Gateway lane:

* TCP listeners on 18789/18791 and their common PID ownership
* PID/startTime/executable/command-line identity through the shared
  post_boot_health owner rules
* a bounded HTTP WebSocket Upgrade handshake; it deliberately never uses a
  plain idle HTTP GET because that endpoint can legitimately hold a GET open
* the single windowless Task Scheduler launch contract and the duplicate
  Startup .lnk exclusion

The script never starts, stops, kills, registers, disables, moves, or rewrites
anything.  It performs at most one handshake per port and never retries HTTP
401/403/429 responses.

Exit codes:
  0  healthy, cold/on-demand inactive, or otherwise within the tier-3 contract
  1  the inspection lane itself failed
  2  owner conflict or launch-contract hold needs attention
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    import post_boot_health as pbh
except ImportError:  # pragma: no cover - direct importlib loading in tests
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import post_boot_health as pbh

SCHEMA = "awx.post-boot-openclaw-probe.v1"
SERVICE_KEY = "openclaw-gateway"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORTS = (18789, 18791)
DEFAULT_TIMEOUT_SECONDS = 1.5
TASK_NAME = "OpenClaw Gateway"
LAUNCH_SCRIPT = "C:/Users/nninn/.openclaw/Start-OpenClawGatewayHidden.ps1"
LAUNCH_SCRIPT_NAME = "Start-OpenClawGatewayHidden.ps1"
DUPLICATE_SHORTCUT_NAME = "OpenClaw Gateway.lnk"
POWERSHELL_EXE = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
STATUS_LAUNCH_CONTRACT_HOLD = "launch_contract_hold"
AUTH_HOLD_HTTP = {401, 403, 429}
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def websocket_handshake(host: str, port: int, timeout: float = DEFAULT_TIMEOUT_SECONDS, path: str = "/") -> dict[str, Any]:
    """Perform one bounded HTTP WebSocket Upgrade handshake.

    This is an HTTP GET only in wire format; the required Upgrade and
    Sec-WebSocket-* headers make it a WebSocket handshake rather than the idle
    plain GET that previously timed out against the gateway.
    """
    started = time.monotonic()
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request_text = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{int(port)}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "User-Agent: post-boot-openclaw-probe/1.0\r\n"
        "\r\n"
    )
    data = b""
    error_kind = None
    error = None
    stage = "connect"
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            stage = "send"
            sock.sendall(request_text.encode("ascii"))
            stage = "receive"
            while b"\r\n\r\n" not in data and len(data) < 16384:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
    except (socket.timeout, TimeoutError) as exc:
        error_kind = "timeout"
        error = type(exc).__name__
    except OSError as exc:
        error_kind = "connect_error" if stage == "connect" else "socket_error"
        error = type(exc).__name__
    except Exception as exc:  # noqa: BLE001 - socket adapter boundary
        error_kind = "probe_error"
        error = type(exc).__name__

    elapsed_ms = int((time.monotonic() - started) * 1000)
    status = None
    headers: dict[str, str] = {}
    if data:
        header_end = data.find(b"\r\n\r\n")
        header_bytes = data[:header_end] if header_end >= 0 else data
        lines = header_bytes.decode("iso-8859-1", errors="replace").split("\r\n")
        if lines and lines[0].startswith("HTTP/"):
            parts = lines[0].split()
            if len(parts) >= 2:
                try:
                    status = int(parts[1])
                except ValueError:
                    status = None
        for line in lines[1:]:
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        if header_end < 0 and error_kind is None:
            error_kind = "incomplete_response"
            error = "header terminator not received"
    elif error_kind is None:
        error_kind = "closed_without_response"
        error = "peer closed before response headers"

    expected_accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    accept = headers.get("sec-websocket-accept", "")
    upgrade = headers.get("upgrade", "")
    accept_matched = bool(accept) and accept == expected_accept
    accepted = status == 101 and upgrade.lower() == "websocket" and accept_matched
    if accepted:
        classification = "websocket-accepted"
    elif status in AUTH_HOLD_HTTP:
        classification = "auth-hold-no-retry"
    elif status is not None:
        classification = "http-response"
    elif error_kind == "timeout":
        classification = "no-response-timeout"
    elif error_kind:
        classification = error_kind
    else:
        classification = "closed-without-response"

    return {
        "host": host,
        "port": int(port),
        "path": path,
        "method": "websocket-upgrade",
        "plainHttpGet": False,
        "ok": accepted,
        "responded": status is not None,
        "httpStatus": status,
        "upgradeHeader": upgrade or None,
        "secWebSocketAcceptMatched": accept_matched,
        "classification": classification,
        "errorKind": error_kind,
        "error": error,
        "elapsedMs": elapsed_ms,
    }


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _json_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        return [dict(payload)]
    if isinstance(payload, list):
        return [dict(row) for row in payload if isinstance(row, Mapping)]
    return []


def _powershell_json(command: str, timeout: float = 8.0) -> list[dict[str, Any]]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise pbh.ProbeUnavailable("scheduled-task-query-timeout") from exc
    except OSError as exc:
        raise pbh.ProbeUnavailable(f"scheduled-task-query-{type(exc).__name__}") from exc
    if completed.returncode != 0 or not completed.stdout.strip():
        raise pbh.ProbeUnavailable("scheduled-task-query-empty-or-failed")
    try:
        return _json_rows(json.loads(completed.stdout))
    except ValueError as exc:
        raise pbh.ProbeUnavailable("scheduled-task-query-json-invalid") from exc


class OpenClawSystemInspector(pbh.SystemProbe):
    """Live system adapter.  Tests replace this object with a fake."""

    def websocket_handshake(self, host: str, port: int, timeout: float = DEFAULT_TIMEOUT_SECONDS, path: str = "/") -> dict[str, Any]:
        return websocket_handshake(host, port, timeout=timeout, path=path)

    def scheduled_tasks(self, timeout: float = 8.0) -> list[dict[str, Any]]:
        if os.name != "nt":
            return []
        task_name = _ps_quote(TASK_NAME)
        script_name = _ps_quote(LAUNCH_SCRIPT_NAME)
        command = (
            f"$taskName = {task_name}; $scriptNeedle = {script_name}; "
            "$rows = @(Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { "
            "$actionText = @($_.Actions | ForEach-Object { $_.Execute + ' ' + $_.Arguments }) -join ' '; "
            "($_.TaskName -eq $taskName) -or ($actionText -like ('*' + $scriptNeedle + '*')) "
            "} | ForEach-Object { "
            "[pscustomobject]@{"
            "TaskName = $_.TaskName; TaskPath = $_.TaskPath; State = [string]$_.State; "
            "Hidden = [bool]$_.Settings.Hidden; MultipleInstances = [string]$_.Settings.MultipleInstances; "
            "Actions = @($_.Actions | ForEach-Object { [pscustomobject]@{Execute = $_.Execute; Arguments = $_.Arguments; WorkingDirectory = $_.WorkingDirectory} }); "
            "Triggers = @($_.Triggers | ForEach-Object { [pscustomobject]@{Type = [string]$_.CimClass.CimClassName; Enabled = [bool]$_.Enabled} }) "
            "} "
            "}); "
            "if ($rows.Count -eq 0) { '[]' } else { $rows | ConvertTo-Json -Compress -Depth 6 }"
        )
        return _powershell_json(command, timeout=timeout)

    def startup_shortcuts(self, shortcut_name: str = DUPLICATE_SHORTCUT_NAME) -> list[dict[str, Any]]:
        if os.name != "nt":
            return []
        roots = []
        appdata = os.environ.get("APPDATA")
        programdata = os.environ.get("PROGRAMDATA")
        if appdata:
            roots.append(("user", Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"))
        if programdata:
            roots.append(("common", Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "StartUp"))
        rows = []
        for scope, root in roots:
            candidate = root / shortcut_name
            try:
                exists = candidate.is_file()
            except OSError:
                exists = False
            if exists:
                rows.append({"scope": scope, "name": shortcut_name, "path": str(candidate)})
        return rows

    def file_exists(self, path: str) -> bool:
        try:
            return Path(path).is_file()
        except OSError:
            return False


def _ci_get(row: Mapping[str, Any], *names: str, default: Any = None) -> Any:
    lowered = {str(key).lower(): value for key, value in row.items()}
    for name in names:
        key = name.lower()
        if key in lowered:
            return lowered[key]
    return default


def _actions(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    rows = _ci_get(task, "Actions", "actions", default=[])
    if isinstance(rows, Mapping):
        return [rows]
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, Mapping)]
    return []


def _triggers(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    rows = _ci_get(task, "Triggers", "triggers", default=[])
    if isinstance(rows, Mapping):
        return [rows]
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, Mapping)]
    return []


def _action_text(task: Mapping[str, Any]) -> str:
    parts = []
    for action in _actions(task):
        parts.append(str(_ci_get(action, "Execute", "execute", default="") or ""))
        parts.append(str(_ci_get(action, "Arguments", "arguments", default="") or ""))
    return " ".join(parts)


def _task_summary(task: Mapping[str, Any]) -> dict[str, Any]:
    actions = []
    for action in _actions(task):
        actions.append({
            "execute": pbh.compact_command(str(_ci_get(action, "Execute", "execute", default="") or ""), 120),
            "arguments": pbh.compact_command(str(_ci_get(action, "Arguments", "arguments", default="") or ""), 180),
            "workingDirectory": str(_ci_get(action, "WorkingDirectory", "workingDirectory", default="") or ""),
        })
    return {
        "taskName": str(_ci_get(task, "TaskName", "taskName", default="") or ""),
        "taskPath": str(_ci_get(task, "TaskPath", "taskPath", default="") or ""),
        "state": str(_ci_get(task, "State", "state", default="") or ""),
        "hidden": bool(_ci_get(task, "Hidden", "hidden", default=False)),
        "multipleInstances": str(_ci_get(task, "MultipleInstances", "multipleInstances", default="") or ""),
        "actions": actions,
    }


def assess_launch_contract(
    tasks: Iterable[Mapping[str, Any]],
    startup_shortcuts: Iterable[Mapping[str, Any]],
    script_exists: bool,
) -> dict[str, Any]:
    """Assess, without mutating, the single hidden task/no-.lnk contract."""
    rows = [dict(task) for task in tasks]
    shortcuts = [dict(row) for row in startup_shortcuts]
    script_needle = LAUNCH_SCRIPT_NAME.lower()
    matching = []
    for task in rows:
        task_name = str(_ci_get(task, "TaskName", "taskName", default="") or "")
        action_text = _action_text(task).lower()
        if task_name.lower() == TASK_NAME.lower() or script_needle in action_text:
            matching.append(task)

    problems: list[str] = []
    warnings: list[str] = []
    if not matching:
        problems.append("scheduled-task-missing")
    elif len(matching) > 1:
        problems.append("duplicate-scheduled-tasks")
    if not script_exists:
        problems.append("launcher-script-missing")
    if shortcuts:
        problems.append("duplicate-startup-shortcut")

    first = matching[0] if matching else None
    windowless = False
    script_reference = False
    if first is not None:
        actions = _actions(first)
        if len(actions) != 1:
            problems.append("scheduled-task-action-count-not-single")
        action = actions[0] if actions else {}
        executable = str(_ci_get(action, "Execute", "execute", default="") or "")
        arguments = str(_ci_get(action, "Arguments", "arguments", default="") or "")
        args_compact = " ".join(arguments.lower().split())
        exe_base = pbh.exe_basename(executable)
        if exe_base != "powershell.exe":
            problems.append("scheduled-task-executable-not-powershell")
        windowless = "-windowstyle hidden" in args_compact
        if not windowless:
            problems.append("scheduled-task-action-not-windowless")
        script_reference = script_needle in args_compact
        if not script_reference:
            problems.append("scheduled-task-script-mismatch")
        multiple = str(_ci_get(first, "MultipleInstances", "multipleInstances", default="") or "")
        if multiple.lower() != "ignorenew":
            problems.append("scheduled-task-multiple-instances-not-ignorenew")
        state = str(_ci_get(first, "State", "state", default="") or "")
        if state.lower() == "disabled":
            problems.append("scheduled-task-disabled")
        triggers = _triggers(first)
        logon_enabled = any(
            bool(_ci_get(trigger, "Enabled", "enabled", default=False))
            and "logon" in str(_ci_get(trigger, "Type", "type", default="") or "").lower()
            for trigger in triggers
        )
        if not logon_enabled:
            problems.append("scheduled-task-logon-trigger-missing")
        if not bool(_ci_get(first, "Hidden", "hidden", default=False)):
            warnings.append("task-object-not-hidden-windowless-action-still-verified")

    return {
        "status": "pass" if not problems else "attention",
        "taskName": TASK_NAME,
        "script": LAUNCH_SCRIPT,
        "scriptExists": bool(script_exists),
        "matchingTaskCount": len(matching),
        "windowlessAction": windowless,
        "scriptReference": script_reference,
        "startupShortcutCount": len(shortcuts),
        "startupShortcuts": [
            {"scope": str(row.get("scope") or ""), "name": str(row.get("name") or DUPLICATE_SHORTCUT_NAME), "path": str(row.get("path") or "")}
            for row in shortcuts
        ],
        "tasks": [_task_summary(task) for task in matching[:5]],
        "problems": sorted(set(problems)),
        "warnings": warnings,
    }


def _handshake_or_error(inspector: Any, host: str, port: int, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    try:
        outcome = inspector.websocket_handshake(host, port, timeout=timeout)
        if isinstance(outcome, Mapping):
            result = dict(outcome)
        else:
            result = {"classification": "probe_error", "errorKind": "probe_error", "error": "handshake adapter returned non-object"}
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        result = {"classification": "probe_error", "errorKind": "probe_error", "error": type(exc).__name__}
    result.setdefault("host", host)
    result.setdefault("port", int(port))
    result.setdefault("method", "websocket-upgrade")
    result.setdefault("plainHttpGet", False)
    result.setdefault("elapsedMs", int((time.monotonic() - started) * 1000))
    return result


def _probe_error_report(error: str, host: str, ports: Sequence[int]) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": pbh.utc_now_iso(),
        "status": pbh.STATUS_PROBE_ERROR,
        "exitCode": 1,
        "host": host,
        "portsRequested": [int(port) for port in ports],
        "summary": error,
        "probeErrors": [error],
        "service": {"key": SERVICE_KEY, "status": pbh.STATUS_PROBE_ERROR, "ports": []},
        "webSocket": [],
        "launchContract": {"status": "probe_error", "problems": [error]},
        "notes": ["plain idle HTTP GET intentionally not used"],
    }


def build_report(
    inspector: Any = None,
    host: str = DEFAULT_HOST,
    ports: Sequence[int] = DEFAULT_PORTS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    inspector = inspector or OpenClawSystemInspector()
    selected_ports = tuple(int(port) for port in ports)
    try:
        listener_rows = inspector.listeners(selected_ports)
        process_rows = inspector.scan_processes()
        boot_time = inspector.boot_time() if hasattr(inspector, "boot_time") else None
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        return _probe_error_report(f"system-inspection-{type(exc).__name__}", host, selected_ports)

    listeners_by_port: dict[int, list[dict[str, Any]]] = {int(port): [] for port in selected_ports}
    for row in listener_rows:
        try:
            port = int(row.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if port in listeners_by_port:
            listeners_by_port[port].append(dict(row))
    processes_by_pid = {}
    for row in process_rows:
        try:
            pid = int(row.get("pid") or 0)
        except (TypeError, ValueError):
            continue
        if pid > 0:
            processes_by_pid[pid] = dict(row)

    context = {
        "now": time.time(),
        "bootTimeEpoch": boot_time,
        "listenersByPort": listeners_by_port,
        "processesByPid": processes_by_pid,
        "allProcesses": [dict(row) for row in process_rows],
    }
    try:
        service = pbh.evaluate_service(pbh.SERVICE_CATALOG[SERVICE_KEY], inspector, context)
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        return _probe_error_report(f"health-evaluation-{type(exc).__name__}", host, selected_ports)

    ws_rows = []
    for port in selected_ports:
        if not listeners_by_port.get(port):
            outcome = {
                "host": host,
                "port": int(port),
                "method": "websocket-upgrade",
                "plainHttpGet": False,
                "status": "not_run",
                "reason": "listener-missing",
                "classification": "not-run-listener-missing",
            }
        else:
            outcome = _handshake_or_error(inspector, host, port, timeout)
        ws_rows.append(outcome)
    ws_by_port = {int(row.get("port") or 0): row for row in ws_rows}
    for row in service.get("ports", []):
        port = row.get("port")
        if port in ws_by_port:
            row["webSocket"] = ws_by_port[port]

    try:
        tasks = inspector.scheduled_tasks()
        shortcuts = inspector.startup_shortcuts(DUPLICATE_SHORTCUT_NAME)
        script_exists = bool(inspector.file_exists(LAUNCH_SCRIPT))
        launch = assess_launch_contract(tasks, shortcuts, script_exists)
    except Exception as exc:  # noqa: BLE001 - adapter boundary
        launch = {
            "status": "probe_error",
            "taskName": TASK_NAME,
            "script": LAUNCH_SCRIPT,
            "problems": [f"launch-contract-inspection-{type(exc).__name__}"],
            "warnings": [],
        }

    service_status = str(service.get("status") or pbh.STATUS_PROBE_ERROR)
    launch_status = str(launch.get("status") or "probe_error")
    if service_status in pbh.FAILURE_STATUSES:
        status = service_status
    elif launch_status == "probe_error":
        status = pbh.STATUS_PROBE_ERROR
    elif launch_status != "pass":
        status = STATUS_LAUNCH_CONTRACT_HOLD
    else:
        status = service_status

    if status == pbh.STATUS_PROBE_ERROR:
        exit_code = 1
    elif status in pbh.FAILURE_STATUSES or status == STATUS_LAUNCH_CONTRACT_HOLD:
        exit_code = 2
    else:
        exit_code = 0

    ws_classifications = [f"port {row.get('port')}: {row.get('classification')}" for row in ws_rows]
    launch_problems = list(launch.get("problems") or [])
    summary_parts = []
    if service.get("summary") and service.get("summary") != "all probes passed":
        summary_parts.append(str(service.get("summary")))
    summary_parts.extend(launch_problems[:4])
    summary_parts.extend(ws_classifications[:2])

    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": pbh.utc_now_iso(),
        "status": status,
        "exitCode": exit_code,
        "host": host,
        "portsRequested": [int(port) for port in selected_ports],
        "summary": "; ".join(summary_parts) or "all probes passed",
        "service": service,
        "webSocket": ws_rows,
        "launchContract": launch,
        "notes": [
            "plain idle HTTP GET intentionally not used",
            "HTTP 401/403/429 handshake responses are recorded once and never retried",
            "read-only probe: no process, task, shortcut, or file mutation",
        ],
    }


def compute_exit_code(report: Mapping[str, Any]) -> int:
    return int(report.get("exitCode") or 0)


def format_text(report: Mapping[str, Any]) -> str:
    service = report.get("service") or {}
    owner = service.get("ownerIdentity") or {}
    if isinstance(owner, list):
        owner_text = "multiple-owner-identities"
    elif isinstance(owner, Mapping):
        owner_text = f"pid={owner.get('pid') or '-'} exe={owner.get('executableName') or '-'} verdict={owner.get('verdict') or '-'}"
    else:
        owner_text = "owner-unavailable"
    lines = [
        f"status={report.get('status')} exitCode={report.get('exitCode')}",
        f"service={service.get('status')} {owner_text}",
    ]
    for row in service.get("ports", []) if isinstance(service, Mapping) else []:
        ws = row.get("webSocket") or {}
        lines.append(
            "port {port}: {status} problem={problem} ws={ws}".format(
                port=row.get("port"),
                status=row.get("status"),
                problem=row.get("problem") or "-",
                ws=ws.get("classification") or "-",
            )
        )
    launch = report.get("launchContract") or {}
    lines.append(
        "launch={status} tasks={tasks} shortcuts={shortcuts} problems={problems}".format(
            status=launch.get("status"),
            tasks=launch.get("matchingTaskCount", "-"),
            shortcuts=launch.get("startupShortcutCount", "-"),
            problems=",".join(launch.get("problems") or []) or "-",
        )
    )
    lines.append(f"summary={report.get('summary')}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, inspector: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only OpenClaw Gateway TCP/WS/owner/launch-contract probe")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--host", default=DEFAULT_HOST, help="loopback host to probe (default: 127.0.0.1)")
    parser.add_argument("--port", dest="ports", action="append", type=int, help="port to probe; repeat for multiple ports")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="per-connection timeout seconds")
    args = parser.parse_args(argv)

    ports = tuple(args.ports or DEFAULT_PORTS)
    report = build_report(inspector=inspector, host=args.host, ports=ports, timeout=args.timeout)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(format_text(report))
    return compute_exit_code(report)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
