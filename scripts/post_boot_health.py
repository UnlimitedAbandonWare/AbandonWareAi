#!/usr/bin/env python3
"""post_boot_health.py — read-only post-boot service and port ownership probe.

Verifies the four parts of a Windows process identity that survive a reboot
inspection: PID, startTime, executable, and an expected command substring.
The probe also checks TCP listeners, HTTP readiness endpoints, and process-only
bridges/agents across the four demo-1 startup tiers.

The script never starts, stops, kills, or mutates a service.  It performs one
bounded probe per endpoint (no auth retry) and emits either a compact text
report or ``--json``.

Exit codes:
  0  every selected service is healthy or an on-demand/on-task inactive service
  1  the probe itself could not inspect the system
  2  a selected service needs attention (including cold start, timeout,
     auth hold, identity failure, missing listener/process, or port conflict)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:  # psutil is already used by scripts/agent_proc_inspect.py on this host.
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - exercised only on minimal hosts
    psutil = None  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "post-boot-health/v1"
JSON_PRESENT = "<present>"
AUTH_HOLD_HTTP = {401, 403, 429}

STATUS_HEALTHY = "healthy"
STATUS_COLD = "cold_start_pending"
STATUS_TIMEOUT = "timeout"
STATUS_AUTH = "auth_hold"
STATUS_FOREIGN = "foreign_port_conflict"
STATUS_LISTENER_MISSING = "listener_missing"
STATUS_PROCESS_MISSING = "process_missing"
STATUS_HTTP_ERROR = "http_error"
STATUS_IDENTITY_UNVERIFIED = "identity_unverified"
STATUS_ON_DEMAND_INACTIVE = "on_demand_inactive"
STATUS_ON_TASK_INACTIVE = "on_task_inactive"
STATUS_PROBE_ERROR = "probe_error"
STATUS_HOLD_MANUAL_STOP = "HOLD_MANUAL_STOP"
STATUS_HOLD_FATAL = "HOLD_FATAL"

FAILURE_STATUSES = {
    STATUS_FOREIGN,
    STATUS_AUTH,
    STATUS_TIMEOUT,
    STATUS_LISTENER_MISSING,
    STATUS_PROCESS_MISSING,
    STATUS_HTTP_ERROR,
    STATUS_IDENTITY_UNVERIFIED,
    STATUS_PROBE_ERROR,
    STATUS_HOLD_FATAL,
}
INACTIVE_STATUSES = {STATUS_ON_DEMAND_INACTIVE, STATUS_ON_TASK_INACTIVE, STATUS_HOLD_MANUAL_STOP}

OAUTH_KEEPALIVE_RECEIPT = REPO_ROOT / "var" / "chatgpt-oauth-keepalive.json"
OAUTH_RECEIPT_FRESH_SECONDS = 8 * 3600
RESTART_GUARD_RECOVERY_STATE = REPO_ROOT / "var" / "post-boot-recovery" / "restart-guard-state.json"
RESTART_GUARD_HUB_STATE = REPO_ROOT / "var" / "post-boot-restart-guard" / "state.json"
RESTART_GUARD_STATE_PATHS = (RESTART_GUARD_RECOVERY_STATE, RESTART_GUARD_HUB_STATE)
DEVIN_DISPATCH_LAST_WATCH = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\last-watch.json")
DEVIN_SUB_TICK_RUNTIME = Path(r"C:\Users\nninn\grokbot-tools\devin-sub\tick-runtime.json")
DEVIN_DISPATCH_TASK_NAMES = ("DevinDispatchWatch", "DevinSubTick")
DEVIN_DISPATCH_WATCH_FRESH_SECONDS = 15 * 60

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|bearer\s+)[:=\s]*([A-Za-z0-9_\-\.]{8,})"
)


@dataclass(frozen=True)
class HttpProbeSpec:
    name: str
    url: str
    expected_status: int = 200
    json_expectations: tuple[tuple[str, Any], ...] = ()
    timeout: float = 2.5


@dataclass(frozen=True)
class ServiceSpec:
    key: str
    label: str
    tier: int
    required: bool
    ports: tuple[int, ...] = ()
    exe_names: tuple[str, ...] = ()
    command_any: tuple[str, ...] = ()
    command_all: tuple[str, ...] = ()
    command_regex: str | None = None
    http: tuple[HttpProbeSpec, ...] = ()
    process_only: bool = False
    on_demand: bool = False
    on_task: bool = False
    shared_owner: bool = True
    tcp_connect: bool = True
    startup_grace_sec: int = 180
    runtime_receipt: str | None = None
    notes: str = ""


def _spec(**kwargs: Any) -> ServiceSpec:
    return ServiceSpec(**kwargs)


# Tier classification mirrors the post-boot fleet contract:
# Tier 1 critical, Tier 2 high, Tier 3 on-demand, Tier 4 on-task.
SERVICES: tuple[ServiceSpec, ...] = (
    _spec(
        key="spring-main",
        label="Spring Boot main 18180-18182",
        tier=1,
        required=True,
        ports=(18180, 18181, 18182),
        exe_names=("java.exe", "javaw.exe"),
        command_any=("g2-runtime\\runs\\main-",),
        http=(
            HttpProbeSpec("main-chat", "http://127.0.0.1:18180/chat"),
            HttpProbeSpec(
                "actuator-health",
                "http://127.0.0.1:18181/actuator/health",
                json_expectations=(("status", "UP"),),
            ),
            HttpProbeSpec("actuator-info", "http://127.0.0.1:18181/actuator/info"),
        ),
        startup_grace_sec=420,
        runtime_receipt="run/g2-runtime/main.json",
        notes="main /chat, actuator health/info, and display listener share one JVM owner",
    ),
    _spec(
        key="caddy-gateway",
        label="Caddy HTTP/HTTPS 80/443",
        tier=1,
        required=True,
        ports=(80, 443),
        exe_names=("caddy.exe",),
        command_any=("abandonwareai.kro.kr",),
        http=(HttpProbeSpec("public-chat", "https://abandonwareai.kro.kr/chat", timeout=4.0),),
        startup_grace_sec=240,
        notes="TLS is verified by the default system certificate context; certificates are never ignored",
    ),
    _spec(
        key="ollama-embed-11435",
        label="Ollama embedding instance 11435",
        tier=1,
        required=True,
        ports=(11435,),
        exe_names=("ollama.exe",),
        command_any=("serve",),
        http=(HttpProbeSpec("ollama-tags", "http://127.0.0.1:11435/api/tags", json_expectations=(("models", JSON_PRESENT),)),),
        startup_grace_sec=240,
    ),
    _spec(
        key="oauth-keepalive",
        label="Unified OAuth keepalive",
        tier=1,
        required=True,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("chatgpt_oauth_keepalive.py", "post_boot_oauth_keepalive.ps1"),
        process_only=True,
        startup_grace_sec=240,
        notes="process-only authentication maintenance lane",
    ),
    _spec(
        key="spring-dev",
        label="Spring Boot dev 18190-18192",
        tier=2,
        required=True,
        ports=(18190, 18191, 18192),
        exe_names=("java.exe", "javaw.exe"),
        command_any=("g2-runtime\\runs\\dev-",),
        http=(
            HttpProbeSpec("dev-chat", "http://127.0.0.1:18190/chat"),
            HttpProbeSpec(
                "dev-actuator-health",
                "http://127.0.0.1:18191/actuator/health",
                json_expectations=(("status", "UP"),),
            ),
            HttpProbeSpec("dev-actuator-info", "http://127.0.0.1:18191/actuator/info"),
        ),
        startup_grace_sec=420,
        runtime_receipt="run/g2-runtime/dev.json",
    ),
    _spec(
        key="grok-bot",
        label="Grok Bot",
        tier=2,
        required=True,
        exe_names=("grok bot.exe",),
        command_any=("grok bot.exe",),
        process_only=True,
        startup_grace_sec=240,
    ),
    _spec(
        key="codex-desktop",
        label="Codex Desktop/CLI",
        tier=2,
        required=True,
        exe_names=("codex.exe", "codex"),
        command_any=("codex",),
        process_only=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="grok-telegram-bridge",
        label="GrokTelegramBridge",
        tier=2,
        required=True,
        exe_names=("python.exe", "pythonw.exe"),
        command_regex=r"(?:^|\s)-m\s+bridge(?:\s|$)",
        process_only=True,
        startup_grace_sec=300,
        notes="official bridge identity marker is python -m bridge",
    ),
    _spec(
        key="devin",
        label="Devin CLI/Desktop",
        tier=2,
        required=True,
        exe_names=("devin.exe", "devin"),
        command_any=("devin",),
        process_only=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="devin-dispatch-watch",
        label="Devin dispatch watch",
        tier=2,
        required=True,
        exe_names=("powershell.exe", "pwsh.exe"),
        command_all=("devin_dispatch.ps1", "-watch"),
        process_only=True,
        startup_grace_sec=240,
    ),
    _spec(
        key="hermes-gateway",
        label="Hermes gateway",
        tier=3,
        required=False,
        exe_names=("python.exe", "pythonw.exe"),
        command_all=("hermes_cli", "gateway", "run"),
        process_only=True,
        on_demand=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="openclaw-gateway",
        label="OpenClaw gateway 18789/18791",
        tier=3,
        required=False,
        ports=(18789, 18791),
        exe_names=("node.exe",),
        command_all=("openclaw", "gateway"),
        on_demand=True,
        startup_grace_sec=180,
        notes="TCP ownership only: idle HTTP GET can legitimately hang on this gateway",
    ),
    _spec(
        key="memhub",
        label="MemHub 18790",
        tier=3,
        required=False,
        ports=(18790,),
        exe_names=("node.exe",),
        command_any=("memhub",),
        http=(HttpProbeSpec("memhub-health", "http://127.0.0.1:18790/health"),),
        on_demand=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="rationale-hub",
        label="RationaleHub 18310",
        tier=3,
        required=False,
        ports=(18310,),
        exe_names=("python.exe", "pythonw.exe"),
        command_all=("rationale_hub", "hub_server.py"),
        http=(HttpProbeSpec("rationale-healthz", "http://127.0.0.1:18310/healthz"),),
        on_demand=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="ollama-main-11434",
        label="Ollama default instance 11434",
        tier=3,
        required=False,
        ports=(11434,),
        exe_names=("ollama.exe",),
        command_any=("serve",),
        http=(HttpProbeSpec("ollama-tags", "http://127.0.0.1:11434/api/tags", json_expectations=(("models", JSON_PRESENT),)),),
        on_demand=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="ollama-gpu-11438",
        label="Ollama RTX3090 instance 11438",
        tier=3,
        required=False,
        ports=(11438,),
        exe_names=("ollama.exe",),
        command_any=("serve",),
        http=(HttpProbeSpec("ollama-tags", "http://127.0.0.1:11438/api/tags", json_expectations=(("models", JSON_PRESENT),)),),
        on_demand=True,
        startup_grace_sec=180,
    ),
    _spec(
        key="awx-mcp-http",
        label="AWX MCP HTTP 8765",
        tier=3,
        required=False,
        ports=(8765,),
        exe_names=("python.exe", "pythonw.exe"),
        command_any=("awx_mcp_http_server.py",),
        on_demand=True,
        startup_grace_sec=120,
    ),
    _spec(
        key="uaw-autolearn",
        label="UAW AutoLearn",
        tier=4,
        required=False,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("uaw_autolearn", "autolearn"),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="exa-mcp",
        label="Exa/MCP task lane",
        tier=4,
        required=False,
        exe_names=("node.exe", "python.exe", "pythonw.exe"),
        command_any=("exa-mcp", "exa_mcp", "mcp-server-exa"),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="playwright",
        label="Playwright task lane",
        tier=4,
        required=False,
        exe_names=("node.exe", "python.exe", "pythonw.exe"),
        command_any=("playwright",),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="memhub-waverunner",
        label="MemHubWaveRunner",
        tier=4,
        required=False,
        exe_names=("node.exe", "python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("memhubwaverunner", "memhub-wave", "waverunner"),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="hashverify",
        label="HashVerify",
        tier=4,
        required=False,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("hashverify", "hv_auto.py"),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="sandboxdoctor",
        label="Codex SandboxDoctor",
        tier=4,
        required=False,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("sandboxdoctor", "sandbox_doctor"),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="mouse-nudge",
        label="mouse_nudge",
        tier=4,
        required=False,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("mouse_nudge",),
        process_only=True,
        on_task=True,
    ),
    _spec(
        key="doc-refresh",
        label="Documentation refresh",
        tier=4,
        required=False,
        exe_names=("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"),
        command_any=("documentationrefresh", "docrefresh", "doc_refresh"),
        process_only=True,
        on_task=True,
    ),
)

SERVICE_CATALOG = {spec.key: spec for spec in SERVICES}


class ProbeUnavailable(RuntimeError):
    """The host inspection lane itself is unavailable."""


def mask_sensitive(text: str) -> str:
    return _SECRET_RE.sub(r"\1: ***MASKED***", text or "")


def compact_command(text: str, max_len: int = 180) -> str:
    compacted = " ".join(mask_sensitive(text).split())
    if len(compacted) > max_len:
        return compacted[:max_len] + "..."
    return compacted


def norm_text(value: str) -> str:
    return (value or "").lower().replace("/", "\\")


def exe_basename(value: str) -> str:
    return norm_text(value).replace("/", "\\").rsplit("\\", 1)[-1]


def iso_utc(timestamp: float | int | None) -> str | None:
    if not timestamp:
        return None
    try:
        return dt.datetime.fromtimestamp(float(timestamp), tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_CIM_PROCESS_PS = (
    "$rows=@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
    "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate); "
    "if ($rows.Count -eq 0) { '[]' } else { $rows | ConvertTo-Json -Compress -Depth 2 }"
)


def parse_cim_date(value: Any) -> float | None:
    """Parse PowerShell 5.1 ConvertTo-Json Date(...) milliseconds as UTC epoch seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000.0 if float(value) > 100000000000 else float(value)
    text = str(value)
    match = re.match(r"^/Date\((-?\d+)(?:[+-]\d{4})?\)/$", text)
    if match:
        return int(match.group(1)) / 1000.0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _cim_process_rows(timeout: float = 8.0) -> list[dict[str, Any]]:
    """Read Win32_Process through CIM.

    psutil's per-process command-line scan can stall for many minutes on this
    host when one of the hundreds of Windows processes refuses PEB inspection.
    A single CIM query is bounded and normally completes in well under a second.
    """
    if os.name != "nt":
        return []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _CIM_PROCESS_PS]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeUnavailable("cim-process-query-timeout") from exc
    except OSError as exc:
        raise ProbeUnavailable(f"cim-process-query-{type(exc).__name__}") from exc
    if completed.returncode != 0 or not completed.stdout.strip():
        raise ProbeUnavailable("cim-process-query-empty-or-failed")
    try:
        payload = json.loads(completed.stdout)
    except ValueError as exc:
        raise ProbeUnavailable("cim-process-query-json-invalid") from exc
    if isinstance(payload, Mapping):
        payload = [payload]
    if not isinstance(payload, list):
        raise ProbeUnavailable("cim-process-query-json-shape")
    rows: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        try:
            pid = int(item.get("ProcessId") or 0)
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        command_line = str(item.get("CommandLine") or "")
        executable = str(item.get("ExecutablePath") or "")
        errors = {}
        if not executable:
            errors["exe"] = "Unavailable"
        if not command_line:
            errors["cmdline"] = "Unavailable"
        rows.append({
            "pid": pid,
            "ppid": int(item.get("ParentProcessId") or 0),
            "name": str(item.get("Name") or ""),
            "exe": executable,
            "cmdline": command_line,
            "cwd": "",
            "create_time": parse_cim_date(item.get("CreationDate")) or 0.0,
            "errors": errors,
            "inspectionSource": "win32-cim",
        })
    return rows


class SystemProbe:
    """Live system adapter.  Tests replace this object with a fake."""

    def __init__(self, psutil_module: Any = None) -> None:
        self.psutil = psutil_module if psutil_module is not None else psutil
        self._cim_cache: dict[int, dict[str, Any]] = {}

    def listeners(self, ports: Iterable[int]) -> list[dict[str, Any]]:
        if self.psutil is None:
            raise ProbeUnavailable("psutil-unavailable")
        wanted = {int(port) for port in ports}
        try:
            connections = self.psutil.net_connections(kind="tcp")
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            raise ProbeUnavailable(f"net-connections-{type(exc).__name__}") from exc
        rows: list[dict[str, Any]] = []
        for conn in connections:
            try:
                if conn.status != "LISTEN" or not conn.laddr:
                    continue
                port = int(conn.laddr.port)
                if port in wanted:
                    rows.append({"port": port, "address": conn.laddr.ip, "pid": int(conn.pid or 0)})
            except (AttributeError, TypeError, ValueError):
                continue
        return rows

    def _augment_java_cwd(self, record: dict[str, Any]) -> None:
        """Fill cwd only for Java owners; dev uses a relative @../java.args command."""
        if self.psutil is None or record.get("cwd"):
            return
        executable = exe_basename(str(record.get("exe") or record.get("name") or ""))
        if executable not in {"java.exe", "javaw.exe"}:
            return
        try:
            record["cwd"] = self.psutil.Process(int(record["pid"])).cwd()
        except Exception as exc:  # noqa: BLE001
            record.setdefault("errors", {})["cwd"] = type(exc).__name__

    def process(self, pid: int) -> dict[str, Any] | None:
        if not pid:
            return None
        cached = self._cim_cache.get(int(pid))
        if cached is not None:
            record = dict(cached)
            record["errors"] = dict(cached.get("errors") or {})
            self._augment_java_cwd(record)
            return record
        if self.psutil is None:
            return None
        try:
            proc = self.psutil.Process(int(pid))
        except Exception:
            return None
        record = {"pid": int(pid), "errors": {}}
        getters = {
            "ppid": proc.ppid,
            "name": proc.name,
            "exe": proc.exe,
            "cmdline": proc.cmdline,
            "cwd": proc.cwd,
            "create_time": proc.create_time,
        }
        for field, getter in getters.items():
            try:
                value = getter()
                if field == "cmdline":
                    value = " ".join(str(part) for part in (value or []))
                record[field] = value
            except Exception as exc:  # noqa: BLE001 - preserve bounded error class only
                record[field] = "" if field != "create_time" else 0.0
                record["errors"][field] = type(exc).__name__
        return record

    def _scan_processes_psutil(self) -> list[dict[str, Any]]:
        if self.psutil is None:
            raise ProbeUnavailable("psutil-unavailable")
        rows: list[dict[str, Any]] = []
        attrs = ["pid", "ppid", "name", "exe", "cmdline", "create_time"]
        try:
            iterator = self.psutil.process_iter(attrs=attrs)
            for proc in iterator:
                info = dict(proc.info or {})
                pid = int(info.get("pid") or getattr(proc, "pid", 0) or 0)
                if pid <= 0:
                    continue
                cmdline = info.get("cmdline")
                errors = {}
                if cmdline is None:
                    errors["cmdline"] = "Unavailable"
                rows.append({
                    "pid": pid,
                    "ppid": int(info.get("ppid") or 0),
                    "name": str(info.get("name") or ""),
                    "exe": str(info.get("exe") or ""),
                    "cmdline": " ".join(str(part) for part in (cmdline or [])),
                    "cwd": "",
                    "create_time": float(info.get("create_time") or 0.0),
                    "errors": errors,
                    "inspectionSource": "psutil-scan",
                })
        except Exception as exc:  # noqa: BLE001
            raise ProbeUnavailable(f"process-iter-{type(exc).__name__}") from exc
        return rows

    def scan_processes(self) -> list[dict[str, Any]]:
        if os.name == "nt":
            rows = _cim_process_rows()
        else:
            rows = self._scan_processes_psutil()
        for row in rows:
            self._augment_java_cwd(row)
        self._cim_cache = {int(row["pid"]): dict(row) for row in rows}
        return rows

    def boot_time(self) -> float | None:
        if self.psutil is None:
            return None
        try:
            return float(self.psutil.boot_time())
        except Exception:
            return None

    def tcp_connect(self, host: str, port: int, timeout: float = 0.75) -> dict[str, Any]:
        started = time.monotonic()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                pass
            return {"ok": True, "elapsedMs": int((time.monotonic() - started) * 1000)}
        except (socket.timeout, TimeoutError):
            return {"ok": False, "kind": "timeout", "elapsedMs": int((time.monotonic() - started) * 1000)}
        except OSError as exc:
            return {
                "ok": False,
                "kind": "connect_error",
                "error": type(exc).__name__,
                "errno": getattr(exc, "errno", None),
                "elapsedMs": int((time.monotonic() - started) * 1000),
            }

    def file_info(self, path: str | Path) -> dict[str, Any]:
        candidate = Path(path)
        result: dict[str, Any] = {"path": str(candidate), "exists": False, "json": None, "error": None}
        try:
            stat = candidate.stat()
        except FileNotFoundError:
            return result
        except OSError as exc:
            result["error"] = "stat-" + type(exc).__name__
            return result
        if not candidate.is_file():
            result["error"] = "not-a-file"
            return result
        result.update({
            "exists": True,
            "mtimeEpoch": float(stat.st_mtime),
            "mtime": iso_utc(stat.st_mtime),
            "sizeBytes": int(stat.st_size),
        })
        try:
            with candidate.open("rb") as stream:
                raw = stream.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                result["error"] = "json-oversized"
                return result
            result["json"] = json.loads(raw.decode("utf-8-sig"))
        except (OSError, UnicodeError, ValueError) as exc:
            result["error"] = "json-" + type(exc).__name__
        return result

    def scheduled_task(self, name: str) -> dict[str, Any]:
        if os.name != "nt":
            return {"exists": False, "error": "scheduled-task-unsupported-os"}
        safe_name = str(name).replace("'", "''")
        command = (
            f"$t=Get-ScheduledTask -TaskName '{safe_name}' -ErrorAction SilentlyContinue; "
            "if($null -eq $t){[pscustomobject]@{exists=$false} | ConvertTo-Json -Compress}else{"
            "$i=$t | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue; "
            "$lr=$null; if($i -and $i.LastRunTime -and $i.LastRunTime.Year -gt 2000){$lr=$i.LastRunTime.ToUniversalTime().ToString('o')}; "
            "$nr=$null; if($i -and $i.NextRunTime -and $i.NextRunTime.Year -gt 2000){$nr=$i.NextRunTime.ToUniversalTime().ToString('o')}; "
            "$enabled=$true; if($null -ne $t.Settings){$enabled=[bool]$t.Settings.Enabled}; "
            "[pscustomobject]@{exists=$true;state=[string]$t.State;enabled=$enabled;lastResult=$i.LastTaskResult;lastRunTime=$lr;nextRunTime=$nr} | ConvertTo-Json -Compress}"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            completed = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=creationflags,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"exists": False, "error": "scheduled-task-" + type(exc).__name__}
        if completed.returncode != 0 or not completed.stdout.strip():
            return {"exists": False, "error": "scheduled-task-query-failed"}
        try:
            payload = json.loads(completed.stdout)
        except ValueError:
            return {"exists": False, "error": "scheduled-task-json-invalid"}
        if not isinstance(payload, dict):
            return {"exists": False, "error": "scheduled-task-json-shape"}
        payload["taskName"] = str(name)
        return payload

    def http(self, url: str, timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"User-Agent": "post-boot-health/1.0"})
        started = time.monotonic()
        status = None
        body = b""
        error_kind = None
        error = None
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed probe URLs
                status = int(getattr(response, "status", response.getcode()))
                body = response.read(32768)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            error = f"HTTP {exc.code}"
            try:
                body = exc.read(32768)
            except Exception:
                body = b""
        except (socket.timeout, TimeoutError) as exc:
            error_kind = "timeout"
            error = type(exc).__name__
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            reason_text = str(reason).lower()
            if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in reason_text:
                error_kind = "timeout"
            else:
                error_kind = "connect_error"
            error = compact_command(str(reason), 160)
        except ssl.SSLError as exc:
            error_kind = "tls_error"
            error = compact_command(str(exc), 160)
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            error_kind = "probe_error"
            error = type(exc).__name__
        elapsed = int((time.monotonic() - started) * 1000)
        parsed_json = None
        if body:
            try:
                parsed_json = json.loads(body.decode("utf-8", errors="replace"))
            except (UnicodeDecodeError, ValueError):
                parsed_json = None
        return {
            "url": url,
            "status": status,
            "errorKind": error_kind,
            "error": error,
            "elapsedMs": elapsed,
            "json": parsed_json,
            "bodyExcerpt": compact_command(body.decode("utf-8", errors="replace")[:500], 180),
        }


def _command_text(proc: Mapping[str, Any]) -> str:
    return norm_text("\n".join((str(proc.get("cmdline") or ""), str(proc.get("cwd") or ""))))


def assess_identity(spec: ServiceSpec, proc: Mapping[str, Any] | None) -> dict[str, Any]:
    """Assess PID + startTime + executable + command substring for one process."""
    if proc is None:
        return {"verdict": "missing", "problems": ["process-missing"]}
    pid = int(proc.get("pid") or 0)
    create_time = float(proc.get("create_time") or 0.0)
    raw_exe = str(proc.get("exe") or "")
    exe = raw_exe or str(proc.get("name") or "")
    cmdline = str(proc.get("cmdline") or "")
    cwd = str(proc.get("cwd") or "")
    errors = dict(proc.get("errors") or {})
    text = _command_text(proc)
    problems: list[str] = []
    matched: list[str] = []

    exe_base = exe_basename(exe)
    exe_expected = tuple(norm_text(name) for name in spec.exe_names)
    exe_ok = not exe_expected or exe_base in exe_expected
    if not exe_ok:
        problems.append("executable-mismatch")
    if not raw_exe:
        problems.append("executable-unavailable")
    if not create_time:
        problems.append("startTime-unavailable")

    command_checked = bool(spec.command_any or spec.command_all or spec.command_regex)
    command_ok = True
    if spec.command_any:
        any_matches = [item for item in spec.command_any if norm_text(item) in text]
        matched.extend(any_matches)
        if not any_matches:
            command_ok = False
    if spec.command_all:
        missing = [item for item in spec.command_all if norm_text(item) not in text]
        matched.extend(item for item in spec.command_all if item not in missing)
        if missing:
            command_ok = False
    if spec.command_regex:
        try:
            regex_ok = re.search(spec.command_regex, cmdline + "\n" + cwd, flags=re.IGNORECASE) is not None
        except re.error:
            regex_ok = False
        if regex_ok:
            matched.append(spec.command_regex)
        else:
            command_ok = False
    if command_checked and not command_ok:
        if errors.get("cmdline"):
            problems.append("command-unavailable")
        else:
            problems.append("command-substring-mismatch")

    access_errors = {field: err for field, err in errors.items() if "AccessDenied" in err}
    if exe_ok and command_ok and not problems:
        verdict = "verified"
    elif access_errors or "command-unavailable" in problems or "executable-unavailable" in problems:
        verdict = "partial"
    else:
        verdict = "mismatch"

    return {
        "verdict": verdict,
        "pid": pid,
        "startTime": iso_utc(create_time),
        "startTimeEpoch": create_time or None,
        "executable": exe,
        "executableName": exe_base,
        "commandExcerpt": compact_command(cmdline),
        "cwd": cwd,
        "commandSubstringMatched": matched,
        "inspectionErrors": errors,
        "problems": problems,
    }


GENERIC_PROCESS_NAMES = {"python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe", "node.exe", "java.exe", "javaw.exe", "cmd.exe"}


def process_matches(spec: ServiceSpec, proc: Mapping[str, Any]) -> bool:
    """Positive process-only match; unavailable evidence is never treated as a match.

    A distinctive executable (for example ``Grok Bot.exe`` or ``devin.exe``) may
    still match as a partial identity when its command line is inaccessible.
    Generic interpreters such as python/powershell/node may not: countless
    unrelated jobs share those names and brief paths often contain service words.
    """
    identity = assess_identity(spec, proc)
    if identity["verdict"] not in {"verified", "partial"}:
        return False
    problems = list(identity.get("problems") or [])
    if any(problem.endswith("mismatch") for problem in problems):
        return False
    if "command-unavailable" in problems:
        exe_name = norm_text(str(identity.get("executableName") or ""))
        return exe_name in {norm_text(name) for name in spec.exe_names} and exe_name not in GENERIC_PROCESS_NAMES
    if (spec.command_any or spec.command_all or spec.command_regex) and not identity.get("commandSubstringMatched"):
        return False
    return True


def dotted_get(value: Any, dotted_path: str) -> tuple[bool, Any]:
    current = value
    for part in dotted_path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    return True, current


def url_port(url: str) -> int | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.port:
        return int(parsed.port)
    if parsed.scheme == "https":
        return 443
    if parsed.scheme == "http":
        return 80
    return None


def parse_receipt_time(value: Any) -> float | None:
    if not value:
        return None
    text = str(value).strip()
    match = re.match(r"^(.*?\.)(\d{6})\d+(Z|[+-]\d\d:?\d\d)$", text)
    if match:
        text = match.group(1) + match.group(2) + match.group(3)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def parse_state_time(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if value else None
    if value in (None, ""):
        return None
    text = str(value).strip()
    kst = re.match(
        r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.(\d{1,7}))?\s+KST$",
        text,
        flags=re.IGNORECASE,
    )
    if kst:
        fraction = (kst.group(3) or "0")[:6].ljust(6, "0")
        try:
            return dt.datetime.fromisoformat(
                f"{kst.group(1)}T{kst.group(2)}.{fraction}+09:00"
            ).timestamp()
        except ValueError:
            return None
    return parse_receipt_time(text)


def probe_file_info(probe: SystemProbe, path: str | Path) -> dict[str, Any]:
    getter = getattr(probe, "file_info", None)
    if not callable(getter):
        return {"path": str(path), "exists": False, "json": None, "error": "file-info-unavailable"}
    try:
        info = getter(path)
    except Exception as exc:
        return {"path": str(path), "exists": False, "json": None, "error": "file-info-" + type(exc).__name__}
    if not isinstance(info, Mapping):
        return {"path": str(path), "exists": False, "json": None, "error": "file-info-invalid"}
    result = dict(info)
    result.setdefault("path", str(path))
    result.setdefault("exists", False)
    result.setdefault("json", None)
    result.setdefault("error", None)
    return result


def file_age_seconds(info: Mapping[str, Any], now: float) -> float | None:
    stamp = info.get("mtimeEpoch")
    try:
        if stamp:
            return float(now) - float(stamp)
    except (TypeError, ValueError):
        pass
    parsed = parse_state_time(info.get("mtime"))
    return float(now) - parsed if parsed else None


def fresh_enough(age_seconds: float | None, limit_seconds: float) -> bool:
    return age_seconds is not None and -300.0 <= age_seconds <= float(limit_seconds)


def assess_oauth_receipt(probe: SystemProbe, now: float) -> dict[str, Any]:
    info = probe_file_info(probe, OAUTH_KEEPALIVE_RECEIPT)
    data = info.get("json") if isinstance(info.get("json"), Mapping) else {}
    at_value = None
    for key in ("atUtc", "updatedAtUtc", "createdAtUtc", "timestampUtc", "timeUtc"):
        if data.get(key):
            at_value = data.get(key)
            break
    at_epoch = parse_state_time(at_value)
    age = float(now) - at_epoch if at_epoch else None
    fresh = fresh_enough(age, OAUTH_RECEIPT_FRESH_SECONDS)
    status = data.get("status")
    return {
        "path": str(OAUTH_KEEPALIVE_RECEIPT),
        "present": bool(info.get("exists")),
        "status": status,
        "atUtc": at_value,
        "ageSeconds": int(round(age)) if age is not None else None,
        "fresh": fresh,
        "healthy": bool(fresh and status == "healthy"),
        "healthySource": None,
        "error": info.get("error"),
    }


SERVICE_GUARD_ALIASES = {
    "spring-main": ("rag-backend-18180", "spring-main"),
    "caddy-gateway": ("caddy-https-443", "caddy-gateway"),
    "ollama-embed-11435": ("ollama-embed-11435",),
    "oauth-keepalive": ("chatgpt-oauth-keepalive", "oauth-keepalive"),
    "spring-dev": ("spring-dev",),
    "devin-dispatch-watch": ("devin-dispatcher", "devin-dispatch-watch"),
    "grok-telegram-bridge": ("grok-telegram-bridge",),
    "memhub": ("MemHub", "memhub"),
    "memhub-waverunner": ("MemHubWaveRunner", "memhub-waverunner"),
    "rationale-hub": ("GrokBot-RationaleHub", "rationale-hub"),
}


def _compact_state_text(value: Any) -> str | None:
    text = compact_command(str(value or ""), 160)
    return text or None


def restart_guard_hold(spec: ServiceSpec, probe: SystemProbe) -> dict[str, Any] | None:
    aliases = []
    for name in (spec.key, *SERVICE_GUARD_ALIASES.get(spec.key, ())):
        if name not in aliases:
            aliases.append(name)
    for path in RESTART_GUARD_STATE_PATHS:
        info = probe_file_info(probe, path)
        data = info.get("json")
        if not isinstance(data, Mapping):
            continue
        services = data.get("services")
        if not isinstance(services, Mapping):
            continue
        for service_name in aliases:
            row = services.get(service_name)
            if not isinstance(row, Mapping):
                continue
            hold = row.get("hold") if isinstance(row.get("hold"), Mapping) else {}
            restart = row.get("restart") if isinstance(row.get("restart"), Mapping) else {}
            candidates = [row.get("status"), hold.get("state"), restart.get("status")]
            if hold.get("fatal") is True:
                candidates.append(STATUS_HOLD_FATAL)
            state = None
            for candidate in candidates:
                text = str(candidate or "").strip().upper()
                if text in {STATUS_HOLD_MANUAL_STOP, STATUS_HOLD_FATAL}:
                    state = text
                    break
            if not state:
                continue
            reason = hold.get("reason") or hold.get("cause") or restart.get("reason") or row.get("statusReason")
            return {
                "state": state,
                "source": "restart-guard-state.json",
                "path": str(path),
                "service": service_name,
                "reason": _compact_state_text(reason),
                "updatedAt": row.get("updatedAtUtc") or hold.get("latchedAtUtc") or hold.get("atUtc"),
            }
    return None


def bridge_store_root() -> Path:
    configured = os.environ.get("GROK_TELEGRAM_STORE_DIR", "").strip()
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "GrokTelegramBridge"
    return Path.home() / "AppData" / "Local" / "GrokTelegramBridge"


def bridge_run_dir() -> Path:
    return bridge_store_root() / "run"


def bridge_hold_evidence(probe: SystemProbe) -> dict[str, Any] | None:
    run_dir = bridge_run_dir()
    fatal_reasons = {"http_401", "http_403", "http_429", "poll_conflict", "auth_401", "forbidden_403", "rate_limit_429"}
    hold_path = run_dir / "bridge-hold.json"
    hold_info = probe_file_info(probe, hold_path)
    hold_data = hold_info.get("json") if isinstance(hold_info.get("json"), Mapping) else {}
    if hold_info.get("exists") and hold_data:
        reason = str(hold_data.get("reason") or "")
        kind = str(hold_data.get("kind") or "")
        reason_key = reason.strip().lower()
        kind_key = kind.strip().lower()
        if kind_key in {"fatal", "hold_fatal"} or reason_key in fatal_reasons:
            return {
                "state": STATUS_HOLD_FATAL,
                "source": "bridge-hold.json",
                "path": str(hold_path),
                "reason": _compact_state_text(reason or kind),
                "updatedAt": hold_data.get("utc") or hold_data.get("atUtc"),
            }
        if "manual" in reason_key or "manual" in kind_key:
            return {
                "state": STATUS_HOLD_MANUAL_STOP,
                "source": "bridge-hold.json",
                "path": str(hold_path),
                "reason": _compact_state_text(reason or kind),
                "updatedAt": hold_data.get("utc") or hold_data.get("atUtc"),
            }
    for name in ("recovery-disabled.json", "recovery-disabled.json.pending"):
        path = run_dir / name
        info = probe_file_info(probe, path)
        data = info.get("json") if isinstance(info.get("json"), Mapping) else {}
        if not info.get("exists") or not data:
            continue
        reason = str(data.get("reason") or "")
        if "manual" in reason.lower():
            return {
                "state": STATUS_HOLD_MANUAL_STOP,
                "source": name,
                "path": str(path),
                "reason": _compact_state_text(reason),
                "updatedAt": data.get("utc") or data.get("atUtc"),
            }
    return None


def service_hold_evidence(spec: ServiceSpec, probe: SystemProbe) -> dict[str, Any] | None:
    rows = []
    if spec.key == "grok-telegram-bridge":
        bridge = bridge_hold_evidence(probe)
        if bridge:
            rows.append(bridge)
    guard = restart_guard_hold(spec, probe)
    if guard:
        rows.append(guard)
    for row in rows:
        if row.get("state") == STATUS_HOLD_FATAL:
            return row
    return rows[0] if rows else None


def assess_devin_dispatch_orchestration(probe: SystemProbe, context: Mapping[str, Any]) -> dict[str, Any]:
    now = float(context["now"])
    positive_sources: list[str] = []

    last_info = probe_file_info(probe, DEVIN_DISPATCH_LAST_WATCH)
    last_age = file_age_seconds(last_info, now)
    last_json_ok = isinstance(last_info.get("json"), Mapping) and not last_info.get("error")
    last_fresh = bool(last_info.get("exists") and last_json_ok and fresh_enough(last_age, DEVIN_DISPATCH_WATCH_FRESH_SECONDS))
    if last_fresh:
        positive_sources.append("last-watch-json")
    last_watch = {
        "path": str(DEVIN_DISPATCH_LAST_WATCH),
        "present": bool(last_info.get("exists")),
        "jsonValid": last_json_ok,
        "mtimeAgeSeconds": int(round(last_age)) if last_age is not None else None,
        "fresh": last_fresh,
        "error": last_info.get("error"),
    }

    tick_info = probe_file_info(probe, DEVIN_SUB_TICK_RUNTIME)
    tick_data = tick_info.get("json") if isinstance(tick_info.get("json"), Mapping) else {}
    tick_pid = 0
    try:
        tick_pid = int(tick_data.get("pid") or 0)
    except (TypeError, ValueError):
        tick_pid = 0
    tick_proc = context.get("processesByPid", {}).get(tick_pid) if tick_pid else None
    if tick_proc is None and tick_pid:
        process_getter = getattr(probe, "process", None)
        if callable(process_getter):
            try:
                tick_proc = process_getter(tick_pid)
            except Exception:
                tick_proc = None
    tick_text = _command_text(tick_proc) if isinstance(tick_proc, Mapping) else ""
    command_match = "devin_sub.py" in tick_text and "tick-loop" in tick_text
    started_epoch = parse_state_time(tick_data.get("startedAt"))
    started_age = float(now) - started_epoch if started_epoch else None
    process_epoch = None
    if isinstance(tick_proc, Mapping):
        try:
            process_epoch = float(tick_proc.get("create_time") or 0.0) or None
        except (TypeError, ValueError):
            process_epoch = None
    start_delta = abs(started_epoch - process_epoch) if started_epoch and process_epoch else None
    started_fresh = fresh_enough(started_age, (4 * 3600) + 600)
    tick_valid = bool(tick_info.get("exists") and tick_pid and command_match and started_fresh)
    if tick_valid:
        positive_sources.append("devin-sub-tick-runtime")
    tick_runtime = {
        "path": str(DEVIN_SUB_TICK_RUNTIME),
        "present": bool(tick_info.get("exists")),
        "pid": tick_pid or None,
        "startedAt": tick_data.get("startedAt"),
        "startedAgeSeconds": int(round(started_age)) if started_age is not None else None,
        "processCommandMatch": command_match,
        "startTimeDeltaSeconds": round(start_delta, 3) if start_delta is not None else None,
        "fresh": tick_valid,
        "error": tick_info.get("error"),
    }

    task_rows = []
    task_getter = getattr(probe, "scheduled_task", None)
    for task_name in DEVIN_DISPATCH_TASK_NAMES:
        row = {"taskName": task_name, "exists": False, "error": "scheduled-task-probe-unavailable"}
        if callable(task_getter):
            try:
                queried = task_getter(task_name)
                if isinstance(queried, Mapping):
                    row = dict(queried)
                    row.setdefault("taskName", task_name)
            except Exception as exc:
                row = {"taskName": task_name, "exists": False, "error": "scheduled-task-" + type(exc).__name__}
        state = str(row.get("state") or "")
        enabled = row.get("enabled") is not False and state.lower() != "disabled"
        try:
            last_result = int(row.get("lastResult")) if row.get("lastResult") is not None else None
        except (TypeError, ValueError):
            last_result = None
        result_ok = last_result in (None, 0, 267009, 267011)
        task_positive = bool(row.get("exists") and enabled and state.lower() in {"ready", "running"} and result_ok)
        row["positive"] = task_positive
        row["lastRunAgeSeconds"] = None
        last_run_epoch = parse_state_time(row.get("lastRunTime"))
        if last_run_epoch:
            row["lastRunAgeSeconds"] = int(round(float(now) - last_run_epoch))
        if task_positive:
            positive_sources.append("scheduled-task:" + task_name)
        task_rows.append(row)

    return {
        "positiveSources": positive_sources,
        "lastWatch": last_watch,
        "devinSubTickRuntime": tick_runtime,
        "scheduledTasks": task_rows,
    }


def _identity_mapping_rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, Mapping):
        return [dict(value)]
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return []


def apply_memhub_health_corroboration(result: dict[str, Any]) -> bool:
    health_row = None
    for row in result.get("http") or []:
        if row.get("name") == "memhub-health":
            health_row = row
            break
    if not health_row or health_row.get("status") != STATUS_HEALTHY or health_row.get("httpStatus") != 200:
        return False
    facts = health_row.get("jsonFacts")
    if not isinstance(facts, Mapping) or facts.get("name") != "memhub":
        return False
    try:
        health_pid = int(facts.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    if not health_pid:
        return False

    corroborated = False
    for port in result.get("ports") or []:
        owner_pids = set()
        for value in port.get("ownerPids") or []:
            try:
                owner_pids.add(int(value or 0))
            except (TypeError, ValueError):
                continue
        if health_pid not in owner_pids or port.get("status") not in {STATUS_AUTH, STATUS_IDENTITY_UNVERIFIED}:
            continue
        port["status"] = STATUS_HEALTHY
        port.pop("problem", None)
        port["healthCorroborated"] = True
        port["inspectionLimited"] = True
        for identity in _identity_mapping_rows(port.get("identity")):
            identity["inspectionLimited"] = True
        corroborated = True
    if not corroborated:
        return False

    for identity in _identity_mapping_rows(result.get("ownerIdentity")):
        identity["inspectionLimited"] = True
    result["inspectionLimited"] = True
    result["healthCorroboration"] = {"source": "memhub-health", "pid": health_pid, "name": "memhub"}
    return True


def read_runtime_receipt(spec: ServiceSpec, repo_root: Path = REPO_ROOT) -> dict[str, Any] | None:
    if not spec.runtime_receipt:
        return None
    path = repo_root / spec.runtime_receipt
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    return {
        "path": str(path),
        "pid": data.get("pid"),
        "created": data.get("created"),
        "exe": data.get("exe"),
        "ready": data.get("ready"),
        "run": data.get("run"),
    }


def receipt_alignment(receipt: dict[str, Any] | None, identity: Mapping[str, Any]) -> dict[str, Any] | None:
    if not receipt or not identity.get("pid"):
        return None
    receipt_pid = int(receipt.get("pid") or 0)
    owner_pid = int(identity.get("pid") or 0)
    result: dict[str, Any] = {"receiptPid": receipt_pid, "ownerPid": owner_pid}
    if receipt_pid != owner_pid:
        result["alignment"] = "receipt_pid_drift"
        return result
    created_epoch = parse_receipt_time(receipt.get("created"))
    owner_epoch = identity.get("startTimeEpoch")
    if created_epoch and owner_epoch:
        delta = abs(float(created_epoch) - float(owner_epoch))
        result["startTimeDeltaSec"] = round(delta, 3)
        result["alignment"] = "aligned" if delta <= 2.0 else "pid_reused_or_receipt_stale"
    else:
        result["alignment"] = "startTime_unverified"
    return result


def is_cold_start(spec: ServiceSpec, candidates: Sequence[Mapping[str, Any]], now: float, boot_time: float | None) -> bool:
    grace = float(spec.startup_grace_sec)
    for proc in candidates:
        created = float(proc.get("create_time") or 0.0)
        if created and 0 <= now - created <= grace:
            return True
    if boot_time and 0 <= now - boot_time <= grace:
        return True
    return False


def inactive_status(spec: ServiceSpec) -> str:
    return STATUS_ON_TASK_INACTIVE if spec.on_task or spec.tier == 4 else STATUS_ON_DEMAND_INACTIVE


def _dedupe_pids(rows: Iterable[Mapping[str, Any]]) -> list[int]:
    seen: list[int] = []
    for row in rows:
        pid = int(row.get("pid") or 0)
        if pid and pid not in seen:
            seen.append(pid)
    return seen


def evaluate_listener_port(
    spec: ServiceSpec,
    port: int,
    rows: list[dict[str, Any]],
    processes_by_pid: Mapping[int, Mapping[str, Any]],
    probe: SystemProbe,
    cold: bool,
) -> dict[str, Any]:
    result: dict[str, Any] = {"port": port, "listeners": rows, "status": STATUS_LISTENER_MISSING}
    if not rows:
        result["problem"] = "no-listener"
        return result

    owner_pids = _dedupe_pids(rows)
    identities = []
    for pid in owner_pids:
        identities.append(assess_identity(spec, processes_by_pid.get(pid)))
    result["ownerPids"] = owner_pids
    result["identity"] = identities[0] if len(identities) == 1 else identities

    if len(owner_pids) > 1:
        result["status"] = STATUS_FOREIGN
        result["problem"] = "multiple-distinct-owner-pids"
    elif any(identity.get("verdict") == "mismatch" for identity in identities):
        result["status"] = STATUS_FOREIGN
        result["problem"] = "owner-executable-or-command-mismatch"
    elif any(identity.get("verdict") == "missing" for identity in identities):
        result["status"] = STATUS_IDENTITY_UNVERIFIED
        result["problem"] = "owner-process-unavailable"
    elif any(identity.get("verdict") == "partial" for identity in identities):
        inspection_errors = identities[0].get("inspectionErrors") or {}
        if inspection_errors:
            result["status"] = STATUS_AUTH
            result["problem"] = "process-inspection-access-denied"
        else:
            result["status"] = STATUS_IDENTITY_UNVERIFIED
            result["problem"] = "identity-incomplete"
    else:
        result["status"] = STATUS_HEALTHY

    if spec.tcp_connect:
        tcp = probe.tcp_connect("127.0.0.1", port)
        result["tcpConnect"] = tcp
        if not tcp.get("ok") and result["status"] == STATUS_HEALTHY:
            if tcp.get("kind") == "timeout":
                result["status"] = STATUS_COLD if cold else STATUS_TIMEOUT
            else:
                result["status"] = STATUS_HTTP_ERROR
            result["problem"] = "tcp-connect-" + str(tcp.get("kind") or "failed")
    return result


def evaluate_http_probe(spec: ServiceSpec, http_spec: HttpProbeSpec, probe: SystemProbe, cold: bool, skip_reason: str | None) -> dict[str, Any]:
    if skip_reason:
        return {"name": http_spec.name, "url": http_spec.url, "status": "not_run", "reason": skip_reason}
    outcome = probe.http(http_spec.url, http_spec.timeout)
    result: dict[str, Any] = {
        "name": http_spec.name,
        "url": http_spec.url,
        "expectedStatus": http_spec.expected_status,
        "httpStatus": outcome.get("status"),
        "elapsedMs": outcome.get("elapsedMs"),
        "errorKind": outcome.get("errorKind"),
        "error": outcome.get("error"),
        "bodyExcerpt": outcome.get("bodyExcerpt"),
    }
    if spec.key == "memhub" and isinstance(outcome.get("json"), Mapping):
        json_doc = outcome["json"]
        facts = {}
        for key in ("ok", "name", "pid", "port", "version"):
            value = json_doc.get(key)
            if isinstance(value, (str, int, bool)):
                facts[key] = value
        if facts:
            result["jsonFacts"] = facts
    status_code = outcome.get("status")
    if status_code in AUTH_HOLD_HTTP:
        result["status"] = STATUS_AUTH
        result["problem"] = f"http-{status_code}-no-retry"
        return result
    if outcome.get("errorKind") == "timeout":
        result["status"] = STATUS_COLD if cold else STATUS_TIMEOUT
        result["problem"] = "http-timeout"
        return result
    if outcome.get("errorKind"):
        result["status"] = STATUS_COLD if cold else STATUS_HTTP_ERROR
        result["problem"] = str(outcome.get("errorKind"))
        return result
    if status_code != http_spec.expected_status:
        result["status"] = STATUS_COLD if cold else STATUS_HTTP_ERROR
        result["problem"] = f"unexpected-http-status-{status_code}"
        return result

    json_problems = []
    for dotted, expected in http_spec.json_expectations:
        present, value = dotted_get(outcome.get("json"), dotted)
        if not present:
            json_problems.append(f"missing-json-{dotted}")
        elif expected != JSON_PRESENT and value != expected:
            json_problems.append(f"json-{dotted}-expected-{expected!r}-got-{value!r}")
    if json_problems:
        result["status"] = STATUS_COLD if cold else STATUS_HTTP_ERROR
        result["problem"] = ";".join(json_problems)
        return result
    result["status"] = STATUS_HEALTHY
    return result


def worst_status(statuses: Iterable[str]) -> str:
    rank = {
        STATUS_HEALTHY: 0,
        "not_run": 1,
        STATUS_ON_TASK_INACTIVE: 1,
        STATUS_ON_DEMAND_INACTIVE: 1,
        STATUS_HOLD_MANUAL_STOP: 1,
        STATUS_COLD: 2,
        STATUS_HTTP_ERROR: 4,
        STATUS_LISTENER_MISSING: 5,
        STATUS_PROCESS_MISSING: 5,
        STATUS_IDENTITY_UNVERIFIED: 6,
        STATUS_TIMEOUT: 7,
        STATUS_AUTH: 8,
        STATUS_HOLD_FATAL: 8,
        STATUS_FOREIGN: 9,
        STATUS_PROBE_ERROR: 10,
    }
    values = list(statuses)
    if not values:
        return STATUS_HEALTHY
    return max(values, key=lambda item: rank.get(item, 3))


def summarize_problem(result: Mapping[str, Any]) -> str:
    problems = []
    for port in result.get("ports", []):
        if port.get("problem"):
            problems.append(f"port {port.get('port')}: {port.get('problem')}")
    for http in result.get("http", []):
        if http.get("problem"):
            problems.append(f"{http.get('name')}: {http.get('problem')}")
    identity = result.get("ownerIdentity") or {}
    for problem in identity.get("problems", []) if isinstance(identity, Mapping) else []:
        problems.append(problem)
    return "; ".join(problems[:4]) or "all probes passed"


def evaluate_service(spec: ServiceSpec, probe: SystemProbe, context: Mapping[str, Any]) -> dict[str, Any]:
    now = float(context["now"])
    boot_time = context.get("bootTimeEpoch")
    listeners_by_port = context["listenersByPort"]
    processes_by_pid = context["processesByPid"]
    all_processes = context["allProcesses"]

    matching_processes = [proc for proc in all_processes if process_matches(spec, proc)]
    if spec.key in {"ollama-main-11434", "ollama-gpu-11438"}:
        owned_pids = {
            int(row.get("pid") or 0)
            for port in spec.ports
            for row in listeners_by_port.get(port, [])
            if int(row.get("pid") or 0)
        }
        matching_processes = [proc for proc in matching_processes if int(proc.get("pid") or 0) in owned_pids]
    initial_candidates = list(matching_processes)
    for row_port in spec.ports:
        for row in listeners_by_port.get(row_port, []):
            proc = processes_by_pid.get(int(row.get("pid") or 0))
            if proc is not None:
                initial_candidates.append(proc)
    cold = is_cold_start(spec, initial_candidates, now, boot_time)

    result: dict[str, Any] = {
        "key": spec.key,
        "label": spec.label,
        "tier": spec.tier,
        "required": spec.required,
        "status": STATUS_HEALTHY,
        "ports": [],
        "http": [],
        "processOnly": spec.process_only,
        "matchingProcessCount": len(matching_processes),
        "notes": spec.notes,
    }

    hold = service_hold_evidence(spec, probe)
    if hold:
        result["hold"] = hold
        result["status"] = hold["state"]
        reason = hold.get("reason") or "operator hold"
        result["summary"] = f"{hold['state']} from {hold.get('source')}: {reason}"
        return result

    if spec.process_only:
        oauth_receipt = None
        if spec.key == "oauth-keepalive":
            oauth_receipt = assess_oauth_receipt(probe, now)
            result["oauthReceipt"] = oauth_receipt
            if oauth_receipt["healthy"]:
                oauth_receipt["healthySource"] = "receipt"
                result["status"] = STATUS_HEALTHY
                result["summary"] = "fresh healthy OAuth keepalive receipt"
                return result
        dispatch_evidence = None
        if spec.key == "devin-dispatch-watch":
            dispatch_evidence = assess_devin_dispatch_orchestration(probe, context)
            result["orchestrationEvidence"] = dispatch_evidence
            if dispatch_evidence["positiveSources"]:
                result["status"] = STATUS_HEALTHY
                result["summary"] = "dispatch orchestration evidence: " + ",".join(dispatch_evidence["positiveSources"])
                return result
        if not matching_processes:
            if spec.required:
                result["status"] = STATUS_COLD if cold else STATUS_PROCESS_MISSING
                result["summary"] = "no matching process" + ("; boot/start grace still active" if cold else "")
            else:
                result["status"] = inactive_status(spec)
                result["summary"] = "not running; tier lane is inactive until demanded"
            return result
        best = max(
            matching_processes,
            key=lambda proc: (
                assess_identity(spec, proc).get("verdict") == "verified",
                float(proc.get("create_time") or 0.0),
            ),
        )
        identity = assess_identity(spec, best)
        result["ownerIdentity"] = identity
        result["processes"] = [
            {
                "pid": proc.get("pid"),
                "startTime": iso_utc(proc.get("create_time")),
                "executable": proc.get("exe") or proc.get("name"),
                "commandExcerpt": compact_command(str(proc.get("cmdline") or "")),
            }
            for proc in sorted(matching_processes, key=lambda row: int(row.get("pid") or 0))[:5]
        ]
        if identity["verdict"] == "verified":
            result["status"] = STATUS_HEALTHY
            if oauth_receipt is not None:
                oauth_receipt["healthySource"] = "process"
        elif identity["verdict"] == "partial":
            inspection_errors = identity.get("inspectionErrors") or {}
            if inspection_errors:
                result["status"] = STATUS_AUTH
            else:
                result["status"] = STATUS_IDENTITY_UNVERIFIED
        else:
            result["status"] = STATUS_PROCESS_MISSING
        result["summary"] = summarize_problem(result)
        return result

    missing_ports: list[int] = []
    port_statuses: list[str] = []
    owner_identities: list[Mapping[str, Any]] = []
    owner_pid_sets: list[set[int]] = []
    for port in spec.ports:
        rows = list(listeners_by_port.get(port, []))
        port_result = evaluate_listener_port(spec, port, rows, processes_by_pid, probe, cold)
        result["ports"].append(port_result)
        port_statuses.append(port_result["status"])
        if not rows:
            missing_ports.append(port)
        pids = set(port_result.get("ownerPids") or [])
        if pids:
            owner_pid_sets.append(pids)
        identity_rows = port_result.get("identity")
        if isinstance(identity_rows, list):
            owner_identities.extend(identity_rows)
        elif isinstance(identity_rows, Mapping):
            owner_identities.append(identity_rows)

    if spec.shared_owner and len(owner_pid_sets) > 1:
        intersection = set.intersection(*owner_pid_sets) if owner_pid_sets else set()
        if not intersection:
            result["ports"].append({
                "port": None,
                "status": STATUS_FOREIGN,
                "problem": "expected-ports-have-no-common-owner-pid",
                "ownerPidSets": [sorted(group) for group in owner_pid_sets],
            })
            port_statuses.append(STATUS_FOREIGN)

    if owner_identities:
        unique_identities: dict[int, Mapping[str, Any]] = {}
        for identity in owner_identities:
            pid = int(identity.get("pid") or 0)
            unique_identities.setdefault(pid, identity)
        deduped_identities = list(unique_identities.values())
        result["ownerIdentity"] = deduped_identities[0] if len(deduped_identities) == 1 else deduped_identities
        first_identity = deduped_identities[0]
        receipt = read_runtime_receipt(spec)
        alignment = receipt_alignment(receipt, first_identity)
        if alignment:
            result["runtimeReceipt"] = alignment
            if alignment.get("alignment") == "pid_reused_or_receipt_stale":
                result["identityProblem"] = "runtime-receipt-startTime-mismatch"
                port_statuses.append(STATUS_FOREIGN)

    skip_reason = None
    if STATUS_FOREIGN in port_statuses:
        skip_reason = "foreign-port-conflict"
    for http_spec in spec.http:
        port = url_port(http_spec.url)
        if port in missing_ports:
            reason = "listener-missing"
        else:
            reason = skip_reason
        result["http"].append(evaluate_http_probe(spec, http_spec, probe, cold, reason))

    if spec.key == "memhub" and apply_memhub_health_corroboration(result):
        port_statuses = [row.get("status") for row in result["ports"] if row.get("status")]

    http_statuses = [row["status"] for row in result["http"] if row.get("status") != "not_run"]
    combined = worst_status(port_statuses + http_statuses)

    if STATUS_FOREIGN in port_statuses:
        final = STATUS_FOREIGN
    elif STATUS_AUTH in port_statuses + http_statuses:
        final = STATUS_AUTH
    elif STATUS_TIMEOUT in port_statuses + http_statuses:
        final = STATUS_TIMEOUT
    elif STATUS_IDENTITY_UNVERIFIED in port_statuses:
        final = STATUS_IDENTITY_UNVERIFIED
    elif missing_ports:
        if not spec.required and not matching_processes and not any(listeners_by_port.get(port) for port in spec.ports):
            final = inactive_status(spec)
        elif cold or matching_processes:
            final = STATUS_COLD if cold else STATUS_LISTENER_MISSING
        else:
            final = STATUS_LISTENER_MISSING
    elif combined == STATUS_COLD:
        final = STATUS_COLD
    elif combined in FAILURE_STATUSES:
        final = combined
    else:
        final = STATUS_HEALTHY

    # Optional services with no listener and no process are inactive rather than failures.
    if not spec.required and final in {STATUS_LISTENER_MISSING, STATUS_PROCESS_MISSING} and not matching_processes:
        final = inactive_status(spec)

    result["status"] = final
    result["summary"] = summarize_problem(result)
    if final in {STATUS_ON_DEMAND_INACTIVE, STATUS_ON_TASK_INACTIVE}:
        result["summary"] = "not running; tier lane is inactive until demanded"
    elif final == STATUS_HEALTHY and result.get("inspectionLimited"):
        result["summary"] = "healthy; process inspection limited but corroborated by memhub /health pid"
    elif final == STATUS_COLD:
        result["summary"] = "service/process or boot is inside startup grace; readiness is still pending"
    return result


def build_report(
    probe: SystemProbe | None = None,
    tiers: Iterable[int] | None = None,
    service_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    probe = probe or SystemProbe()
    tier_set = {int(tier) for tier in tiers} if tiers else None
    key_set = {str(key) for key in service_keys} if service_keys else None
    selected = [
        spec for spec in SERVICES
        if (tier_set is None or spec.tier in tier_set) and (key_set is None or spec.key in key_set)
    ]
    if not selected:
        raise ValueError("no services selected")

    now = time.time()
    ports = {port for spec in selected for port in spec.ports}
    errors: list[str] = []
    try:
        listener_rows = probe.listeners(ports)
    except ProbeUnavailable as exc:
        listener_rows = []
        errors.append(str(exc))
    try:
        all_process_rows = probe.scan_processes()
    except ProbeUnavailable as exc:
        all_process_rows = []
        errors.append(str(exc))
    processes_by_pid = {int(row.get("pid") or 0): row for row in all_process_rows if row.get("pid")}
    listeners_by_port: dict[int, list[dict[str, Any]]] = {}
    for row in listener_rows:
        listeners_by_port.setdefault(int(row["port"]), []).append(row)
    boot_time = probe.boot_time()
    context = {
        "now": now,
        "bootTimeEpoch": boot_time,
        "listenersByPort": listeners_by_port,
        "processesByPid": processes_by_pid,
        "allProcesses": all_process_rows,
    }

    rows = [evaluate_service(spec, probe, context) for spec in selected]
    by_status: dict[str, int] = {}
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
    failure_count = sum(1 for row in rows if row["status"] in FAILURE_STATUSES)
    cold_count = sum(1 for row in rows if row["status"] == STATUS_COLD)
    if errors:
        overall = STATUS_PROBE_ERROR
    elif failure_count:
        overall = "attention_required"
    elif cold_count:
        overall = STATUS_COLD
    else:
        overall = STATUS_HEALTHY
    return {
        "schema": SCHEMA,
        "generatedAt": utc_now_iso(),
        "host": socket.gethostname(),
        "bootTime": iso_utc(boot_time),
        "uptimeSeconds": int(now - boot_time) if boot_time else None,
        "tiers": sorted(tier_set or {spec.tier for spec in selected}),
        "services": rows,
        "summary": {
            "overallStatus": overall,
            "total": len(rows),
            "healthy": by_status.get(STATUS_HEALTHY, 0),
            "inactive": sum(by_status.get(status, 0) for status in INACTIVE_STATUSES),
            "coldStartPending": cold_count,
            "attention": failure_count,
            "byStatus": dict(sorted(by_status.items())),
        },
        "probeErrors": errors,
    }


def parse_tier_filters(values: Sequence[str] | None) -> list[int] | None:
    if not values:
        return None
    tiers: list[int] = []
    aliases = {
        "1": 1, "tier1": 1, "critical": 1, "tier1critical": 1,
        "2": 2, "tier2": 2, "high": 2, "tier2high": 2,
        "3": 3, "tier3": 3, "ondemand": 3, "tier3ondemand": 3,
        "4": 4, "tier4": 4, "ontask": 4, "tier4ontask": 4,
    }
    for value in values:
        for piece in str(value).split(","):
            text = re.sub(r"[_\-\s]", "", piece.strip().lower())
            if not text:
                continue
            tier = aliases.get(text)
            if tier is None:
                raise ValueError(f"tier must be 1-4 or a tier alias: {piece}")
            if tier not in tiers:
                tiers.append(tier)
    return tiers or None


def compute_exit_code(report: Mapping[str, Any]) -> int:
    if report.get("probeErrors"):
        return 1
    services = report.get("services") or []
    for row in services:
        status = row.get("status")
        if status in FAILURE_STATUSES:
            return 2
        if status == STATUS_COLD and row.get("required"):
            return 2
    return 0


def render_text(report: Mapping[str, Any]) -> str:
    summary = report.get("summary") or {}
    lines = [
        "post-boot-health {overall} services={total} healthy={healthy} inactive={inactive} cold={cold} attention={attention}".format(
            overall=summary.get("overallStatus", "unknown"),
            total=summary.get("total", 0),
            healthy=summary.get("healthy", 0),
            inactive=summary.get("inactive", 0),
            cold=summary.get("coldStartPending", 0),
            attention=summary.get("attention", 0),
        )
    ]
    for row in report.get("services") or []:
        identity = row.get("ownerIdentity") or {}
        pid = identity.get("pid") if isinstance(identity, Mapping) else None
        pid_text = f" pid={pid}" if pid else ""
        lines.append(f"[{row.get('status')}] tier{row.get('tier')} {row.get('key')}{pid_text}: {row.get('summary')}")
    for error in report.get("probeErrors") or []:
        lines.append(f"[probe_error] {error}")
    return "\n".join(lines)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument(
        "--tier",
        action="append",
        default=[],
        help="limit to tier 1-4; accepts repeated values or comma lists (example: --tier 1,2)",
    )
    parser.add_argument(
        "--service",
        action="append",
        default=[],
        help="limit to one service key; repeatable (default: all services in selected tiers)",
    )
    parser.add_argument("--list-services", action="store_true", help="list known service keys and exit")
    return parser


def main(argv: Sequence[str] | None = None, probe: SystemProbe | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.list_services:
        rows = [
            {"key": spec.key, "tier": spec.tier, "required": spec.required, "ports": list(spec.ports)}
            for spec in SERVICES
        ]
        print(json.dumps(rows if args.json else rows, ensure_ascii=False, indent=2))
        return 0
    try:
        tiers = parse_tier_filters(args.tier)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    service_keys = []
    for value in args.service:
        service_keys.extend(piece.strip() for piece in str(value).split(",") if piece.strip())
    unknown = sorted(set(service_keys) - set(SERVICE_CATALOG))
    if unknown:
        print("unknown service key(s): " + ",".join(unknown), file=sys.stderr)
        return 1
    try:
        report = build_report(probe=probe, tiers=tiers, service_keys=service_keys or None)
    except (ValueError, ProbeUnavailable) as exc:
        print(f"post-boot-health probe error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_text(report))
    return compute_exit_code(report)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
