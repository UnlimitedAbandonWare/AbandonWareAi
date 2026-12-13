#!/usr/bin/env python3
r"""grok_telegram_vibe.py - vibe-coding no-approval enablement + service restart.

Objective (PASTE_DEVIN_grok-telegram-vibe_20261111-2121):
  1. Install the project permission grant at
     C:\Users\nninn\grokbot-tools\grok-telegram\work\.grok\config.toml
     ([permission] allow rules: pre-approved tool classes that satisfy the
     authorization pipeline before the prompt policy, per Grok Build 1.0.77
     docs/user-guide/22-permissions-and-safety.md "How a tool call is
     authorized" step 2). The bridge argv stays --permission-mode default,
     so no forbidden bypass flag is ever passed and the bridge test pin
     (test_d0 argv tuple) stays green.
     Folder trust still gates project rules (same doc, Managing
     Permissions): the grant activates when the owner trusts the folder.
  2. Restart the bridge service: stop the verified instance through the
     managed launcher, then start exactly one owned instance
     through launch\Start-GrokTelegramBridge.ps1 (mock or live).

Usage:
  python -B scripts/grok_telegram_vibe.py apply
  python -B scripts/grok_telegram_vibe.py restart [--mode mock|live]
  python -B scripts/grok_telegram_vibe.py verify
  python -B scripts/grok_telegram_vibe.py status
  python -B scripts/grok_telegram_vibe.py all [--mode mock|live]
  python -B scripts/grok_telegram_vibe.py full [--mode mock|live]  # alias of all
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

BRIDGE_ROOT = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram")
WORK_DIR = BRIDGE_ROOT / "work"
LAUNCH_DIR = BRIDGE_ROOT / "launch"
START_PS1 = LAUNCH_DIR / "Start-GrokTelegramBridge.ps1"
STOP_PS1 = LAUNCH_DIR / "Stop-GrokTelegramBridge.ps1"
GROK_EXE = Path.home() / ".grok" / "bin" / "grok.exe"
STORE_ROOT = Path(os.environ.get("GROK_TELEGRAM_STORE_DIR", "")).resolve() \
    if os.environ.get("GROK_TELEGRAM_STORE_DIR") else \
    Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "GrokTelegramBridge"
RUN_FILE = STORE_ROOT / "run" / "bridge-instance.json"
HEARTBEAT_FILE = STORE_ROOT / "run" / "bridge-heartbeat.json"
JOURNAL_FILE = STORE_ROOT / "bridge-journal.jsonl"
AUTOLEARN_SETTINGS_FILE = STORE_ROOT / "autolearn-monitor-settings.json"
PERMISSION_CONFIG = WORK_DIR / ".grok" / "config.toml"
RULE_BREAKER_BASE_URL = "http://127.0.0.1:18290"
HEARTBEAT_FRESH_SECONDS = 120.0

# Fixed bridge/RB journal states. Unknown values are collapsed before they can
# reach status output, so a corrupt or future journal line cannot become a
# side channel for user data.
_JOURNAL_STATES = frozenset({
    "RECEIVED", "STARTED", "DONE", "DENIED", "IGNORED", "REFUSED", "BUSY",
    "STOPPED", "SEND_STARTED", "SENT", "DELIVERY_UNKNOWN", "INTERRUPTED",
    "ERROR", "RB_PENDING", "RB_CHECK_ONCE", "RB_SUBMIT_REJECTED",
    "RB_STATUS_UNCONFIRMED", "RB_SEND_STARTED", "RB_SENT",
    "RB_DELIVERY_UNKNOWN",
})
_AUTH_OR_RATE_LIMIT = frozenset({401, 403, 429})

# [permission] allow rules satisfy the tool-call authorization pipeline
# before the prompt policy step; deny rules always win, so the destructive
# list stays blocked even under the grant. No bypass/always-approve flag or
# mode is set anywhere.
PERMISSION_TOML = """\
# GrokBot vibe-coding grant (installed by grok_telegram_vibe.py / absorb).
# allow rules approve matching tool calls before the prompt-policy step, so
# --permission-mode default never waits on a headless DM for these tools.
# deny always wins over allow.
[permission]
allow = [
  "Read",
  "Grep",
  "Edit",
  "Write",
  "Bash",
]
deny = [
  "Bash(git push *)",
  "Bash(git reset *)",
  "Bash(git clean *)",
  "Bash(git commit --all*)",
  "Bash(git commit -a*)",
  "Bash(rm -rf *)",
  "Bash(rmdir *)",
  "Bash(del *)",
  "Bash(Remove-Item -Recurse*)",
  "Bash(format *)",
  "Bash(reg delete*)",
  "Bash(shutdown*)",
  "Read(**/.env)",
  "Read(**/.env.*)",
  "Read(**/auth.json)",
  "Read(**/*.dpapi)",
  "Read(**/.secrets/**)",
  "Edit(**/.env)",
  "Edit(**/auth.json)",
  "Edit(**/*.dpapi)",
  "Write(**/.env)",
  "Write(**/auth.json)",
  "Write(**/*.dpapi)",
]
"""


def _utf8_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def apply_permission_grant() -> dict:
    """Idempotent install of work\\.grok\\config.toml permission rules."""
    result = {"status": "ok", "path": str(PERMISSION_CONFIG)}
    if PERMISSION_CONFIG.is_file():
        existing = PERMISSION_CONFIG.read_text(encoding="utf-8")
        if "[permission]" in existing:
            result["changed"] = False
            result["note"] = "grant already installed"
            return result
        backup = PERMISSION_CONFIG.with_name(
            "config.toml.bak-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(PERMISSION_CONFIG, backup)
        result["backup"] = str(backup)
        merged = existing.rstrip() + "\n\n" + PERMISSION_TOML
        _utf8_write(PERMISSION_CONFIG, merged)
        result["changed"] = True
        return result
    _utf8_write(PERMISSION_CONFIG, PERMISSION_TOML)
    result["changed"] = True
    return result


def _read_run_file() -> dict:
    try:
        return json.loads(RUN_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def _find_bridge_pids() -> list[dict]:
    """Report possible bridge processes for diagnostics only."""
    out = []
    query = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
        "-match '-m\\s+bridge(\\s|$)' } | Select-Object ProcessId, "
        "Name | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    raw = proc.stdout.strip()
    if not raw:
        return out
    try:
        data = json.loads(raw)
    except ValueError:
        return out
    for item in (data if isinstance(data, list) else [data]):
        if item.get("ProcessId"):
            out.append({
                "pid": int(item["ProcessId"]),
                "name": item.get("Name", ""),
            })
    return out


def _run_ps(script: Path, args: list[str], extra_env: dict | None = None,
            timeout: int = 120) -> dict:
    # Redirect through temp files, not pipes: a detached grandchild (e.g.
    # `python -m bridge` spawned by the launcher) inherits pipe handles and
    # keeps them open, so communicate() would block past the timeout forever.
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8",
                                errors="replace") as out, \
            tempfile.TemporaryFile(mode="w+t", encoding="utf-8",
                                   errors="replace") as err:
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                stdout=out, stderr=err, timeout=timeout, env=env,
            )
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = -1
        out.seek(0)
        err.seek(0)
        return {
            "exit": code,
            "stdout": out.read()[-4000:],
            "stderr": err.read()[-2000:],
        }


def current_mode() -> str:
    mode = (_read_run_file().get("mode") or "").strip().lower()
    return mode if mode in ("mock", "live") else "mock"


def stop_bridge() -> dict:
    """Delegate termination to the launcher that verifies instance ownership."""
    report = {"orphans_killed": [], "launcher_stop": None}
    if STOP_PS1.is_file():
        report["launcher_stop"] = _run_ps(STOP_PS1, [])
    report["remaining"] = [p["pid"] for p in _find_bridge_pids()]
    return report


def _clear_manual_stop_latch() -> dict:
    """Owner-initiated restart acknowledges Stop ps1's manual_stop latch
    (Stop-GrokTelegramBridge.ps1 writes recovery-disabled.json on every stop;
    Start refuses while it or its .pending remnant exists). Never touches
    bridge-hold.json (401/403/quota evidence) or recovery-state.json
    (crash backoff) - those need explicit owner ack, not auto-clear."""
    cleared = []
    for name in ("recovery-disabled.json", "recovery-disabled.json.pending"):
        p = RUN_FILE.parent / name
        try:
            if p.is_file():
                p.unlink()
                cleared.append(name)
        except OSError:
            pass
    return {"cleared": cleared}


def start_bridge(mode: str) -> dict:
    latch = _clear_manual_stop_latch()
    args = ["-Run", "-Mode", mode]
    env = {"GROK_TELEGRAM_LIVE_APPROVED": "yes"} if mode == "live" else None
    out = _run_ps(START_PS1, args, extra_env=env, timeout=120)
    out["manual_stop_latch"] = latch
    return out


def restart_bridge(mode: str | None = None) -> dict:
    mode = mode or current_mode()
    stop = stop_bridge()
    if (stop["launcher_stop"] or {}).get("exit") != 0:
        return {"mode": mode, "stop": stop, "start_exit": None,
                "start_stdout_tail": "", "owned_instance": None}
    start = start_bridge(mode)
    deadline = time.monotonic() + 20
    owned = None
    while time.monotonic() < deadline:
        rec = _read_run_file()
        pid = rec.get("pid")
        if isinstance(pid, int):
            chk = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) "
                 "{'alive'} else {'dead'}"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=15,
            )
            if chk.stdout.strip() == "alive":
                owned = {"pid": pid, "mode": rec.get("mode")}
                break
        time.sleep(1.0)
    return {"mode": mode, "stop": stop, "start_exit": start["exit"],
            "start_stdout_tail": start["stdout"][-1200:],
            "owned_instance": owned}


def inspect_work_dir() -> dict:
    """grok inspect --json in work/ - no model call, offline."""
    if not GROK_EXE.is_file() or not WORK_DIR.is_dir():
        return {"error": "grok_exe_or_work_dir_missing"}
    proc = subprocess.run(
        [str(GROK_EXE), "inspect", "--json"],
        cwd=str(WORK_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    m = re.search(r"\{.*\}", proc.stdout, re.DOTALL)
    if not m:
        return {"error": "inspect_unparsed", "exit": proc.returncode}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {"error": "inspect_json_error"}
    perms = data.get("permissions", {})
    sources = data.get("configSources", {}).get("layers", [])
    return {
        "projectTrusted": data.get("projectTrusted"),
        "permissions_loaded": perms.get("loaded"),
        "permission_sources": perms.get("sources"),
        "config_project": [s.get("path") for s in sources
                           if s.get("role") == "project"],
    }


def _parse_utc(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timestamp_age(parsed: datetime | None, now: datetime) -> float | None:
    if parsed is None:
        return None
    return round(max(0.0, (now - parsed).total_seconds()), 1)


def _timestamp_fresh(parsed: datetime | None, now: datetime) -> bool:
    if parsed is None:
        return False
    age = (now - parsed).total_seconds()
    return -5.0 <= age <= HEARTBEAT_FRESH_SECONDS


def heartbeat_health(run_record: dict | None = None,
                     now: datetime | None = None) -> dict:
    """Privacy-safe heartbeat freshness; the nonce value itself is never emitted."""
    now = now or datetime.now(timezone.utc)
    run_record = _read_run_file() if run_record is None else run_record
    out = {
        "present": False,
        "fresh": False,
        "freshness_threshold_s": HEARTBEAT_FRESH_SECONDS,
        "state": "missing",
        "consecutive_errors": 0,
        "age_seconds": None,
        "last_poll_ok_age_seconds": None,
        "last_poll_ok_fresh": False,
        "pid_matches_run_file": None,
        "nonce_format_valid": False,
        "status": "degraded",
        "reasons": ["heartbeat_missing"],
        "warnings": [],
    }
    try:
        data = json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8-sig"))
    except OSError:
        return out
    except ValueError:
        out["reasons"] = ["heartbeat_invalid_json"]
        return out
    if not isinstance(data, dict):
        out["reasons"] = ["heartbeat_invalid_shape"]
        return out

    utc = _parse_utc(data.get("utc"))
    last_poll = _parse_utc(data.get("last_poll_ok_utc"))
    state = data.get("state")
    errors = data.get("consecutive_errors")
    heartbeat_pid = data.get("pid") if type(data.get("pid")) is int else None
    run_pid = run_record.get("pid") if type(run_record.get("pid")) is int else None
    nonce = data.get("nonce")

    out.update({
        "present": True,
        "fresh": _timestamp_fresh(utc, now),
        "state": state if state in {"starting", "polling", "backoff", "exiting"} else "unknown",
        "consecutive_errors": errors if type(errors) is int and errors >= 0 else 0,
        "age_seconds": _timestamp_age(utc, now),
        "last_poll_ok_age_seconds": _timestamp_age(last_poll, now),
        "last_poll_ok_fresh": _timestamp_fresh(last_poll, now),
        "nonce_format_valid": isinstance(nonce, str) and bool(re.fullmatch(r"[0-9a-f]{32}", nonce)),
    })
    if heartbeat_pid is not None:
        out["pid"] = heartbeat_pid
    if utc is not None:
        out["utc"] = data.get("utc")
    if last_poll is not None:
        out["last_poll_ok_utc"] = data.get("last_poll_ok_utc")
    if run_pid is not None and heartbeat_pid is not None:
        out["pid_matches_run_file"] = heartbeat_pid == run_pid

    reasons = []
    warnings = []
    if not out["fresh"]:
        reasons.append("heartbeat_stale" if utc is not None else "heartbeat_time_invalid")
    if out["pid_matches_run_file"] is False:
        reasons.append("heartbeat_pid_mismatch")
    if out["state"] == "polling" and not out["last_poll_ok_fresh"]:
        warnings.append("poll_success_stale" if last_poll is not None else "poll_success_missing")
    if out["consecutive_errors"]:
        warnings.append("poll_errors_present")
    out["reasons"] = reasons
    out["warnings"] = warnings
    out["status"] = "ok" if not reasons else "degraded"
    return out


def _safe_journal_state(value) -> str:
    state = str(value or "ERROR")
    return state if state in _JOURNAL_STATES else "UNKNOWN_STATE"


def journal_health(path: Path | None = None) -> dict:
    """Count durable journal states without exposing update/user/chat/run ids or text."""
    path = JOURNAL_FILE if path is None else path
    transition_counts: dict[str, int] = {}
    latest: dict[int, str] = {}
    lines = malformed = invalid_records = 0
    read_error = None
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                lines += 1
                try:
                    record = json.loads(line)
                except ValueError:
                    malformed += 1
                    continue
                if not isinstance(record, dict) or type(record.get("update_id")) is not int:
                    invalid_records += 1
                    continue
                state = _safe_journal_state(record.get("state"))
                transition_counts[state] = transition_counts.get(state, 0) + 1
                latest[record["update_id"]] = state
    except FileNotFoundError:
        read_error = "missing"
    except UnicodeDecodeError:
        read_error = "undecodable"
    except OSError:
        read_error = "unreadable"

    latest_counts: dict[str, int] = {}
    for state in latest.values():
        latest_counts[state] = latest_counts.get(state, 0) + 1
    orphaned = {
        "RECEIVED": latest_counts.get("RECEIVED", 0),
        "SEND_STARTED": latest_counts.get("SEND_STARTED", 0),
    }
    return {
        "file_present": read_error != "missing",
        "read_error": read_error,
        "lines": lines,
        "malformed_lines": malformed,
        "invalid_records": invalid_records,
        "updates": len(latest),
        "transition_counts": dict(sorted(transition_counts.items())),
        "latest_state_counts": dict(sorted(latest_counts.items())),
        "orphaned": orphaned,
        "orphaned_total": sum(orphaned.values()),
        "redacted": True,
        "redaction": "counts_only_no_ids_or_text",
    }


def poller_health(processes: list[dict] | None = None,
                  run_record: dict | None = None) -> dict:
    processes = _find_bridge_pids() if processes is None else processes
    run_record = _read_run_file() if run_record is None else run_record
    pids = sorted({p["pid"] for p in processes if type(p.get("pid")) is int})
    run_pid = run_record.get("pid") if type(run_record.get("pid")) is int else None
    matches = run_pid in pids if run_pid is not None else False
    reasons = []
    if not pids:
        status_value = "none"
        reasons.append("bridge_poller_not_found")
    elif len(pids) > 1:
        status_value = "degraded"
        reasons.append("multiple_bridge_pollers")
    elif not matches:
        status_value = "degraded"
        reasons.append("bridge_pid_mismatch_run_file" if run_pid is not None else "run_file_pid_missing")
    else:
        status_value = "ok"
    return {
        "single_poller": len(pids) == 1,
        "owned_single_poller": len(pids) == 1 and matches,
        "poller_count": len(pids),
        "pids": pids,
        "run_file_pid_present": run_pid is not None,
        "pid_matches_run_file": matches if run_pid is not None else None,
        "status": status_value,
        "reasons": reasons,
    }


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_route(path: str, *, method: str = "GET", body: dict | None = None,
                 headers: dict | None = None, timeout: float = 1.5) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(RULE_BREAKER_BASE_URL + path, data=data, method=method,
                      headers=headers or {})
    if data is not None:
        request.add_header("Content-Type", "application/json")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    status_code = None
    payload = b""
    transport_error = None
    try:
        with opener.open(request, timeout=timeout) as response:
            status_code = response.status
            payload = response.read(4097)
    except HTTPError as exc:
        status_code = exc.code
        try:
            payload = exc.read(4097)
        finally:
            exc.close()
    except TimeoutError:
        transport_error = "timeout"
    except URLError as exc:
        transport_error = "timeout" if isinstance(exc.reason, TimeoutError) else "network_error"
    except (OSError, HTTPException):
        transport_error = "network_error"

    parsed = None
    invalid_json = False
    if payload and len(payload) <= 4096:
        try:
            parsed = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            invalid_json = True
    elif len(payload) > 4096:
        invalid_json = True
    return {
        "http_status": status_code,
        "body": parsed if isinstance(parsed, dict) else None,
        "invalid_json": invalid_json,
        "transport_error": transport_error,
    }


def _classify_route_probe(path: str, probe: dict, method: str) -> dict:
    status_code = probe.get("http_status")
    entry = {
        "method": method,
        "http_status": status_code,
        "route_present": status_code != 404 if status_code is not None else False,
        "readiness": "unreachable",
        "probe": "read-only-get" if method == "GET" else "invalid-body-validation-no-submit",
    }
    if probe.get("transport_error"):
        entry["detail"] = probe["transport_error"]
        return entry
    if status_code in _AUTH_OR_RATE_LIMIT:
        entry.update(route_present=True, readiness="auth_or_rate_limited", detail="no_retry_required")
        return entry
    if status_code == 404:
        entry.update(readiness="not_found", detail="route_missing_or_hidden")
        return entry
    if status_code is None:
        return entry

    if path == "/health":
        body = probe.get("body")
        if status_code == 200 and isinstance(body, dict) and body.get("ok") is True:
            engine_ready = body.get("ready") is True
            entry.update({
                "readiness": "ready" if engine_ready else "degraded",
                "detail": "health_ready" if engine_ready else "engine_dependencies_not_ready",
                "engine_ready": engine_ready,
                "positive_ready": body.get("positiveReady") is True,
                "neutral_ready": body.get("neutralReady") is True,
            })
        elif probe.get("invalid_json"):
            entry.update(readiness="invalid_response", detail="non_json_or_oversized_response")
        else:
            entry.update(readiness="unexpected_status", detail="unexpected_health_status")
        return entry

    if status_code == 400:
        entry.update(readiness="ready", detail="input_validation_reached_without_run")
    elif status_code in {200, 201, 202}:
        entry.update(readiness="unexpected_status", detail="validation_probe_unexpectedly_accepted")
    elif status_code in {409, 503}:
        entry.update(readiness="degraded", detail="route_reached_but_busy")
    elif probe.get("invalid_json"):
        entry.update(readiness="invalid_response", detail="non_json_or_oversized_response")
    else:
        entry.update(readiness="unexpected_status", detail="unexpected_validation_status")
    return entry


def rule_breaker_route_readiness(prober=None) -> dict:
    """Probe route existence without submitting a valid run or conversation."""
    prober = prober or _probe_route
    specs = [
        ("/health", "GET", None, {}),
        ("/runs/local-analysis", "POST", {}, {}),
        ("/runs/telegram-chat", "POST", {}, {"x-rb-cancel-capability": "0" * 64}),
    ]
    routes = {}
    for path, method, body, headers in specs:
        routes[path] = _classify_route_probe(
            path, prober(path, method=method, body=body, headers=headers), method)
    return {
        "base_url": RULE_BREAKER_BASE_URL,
        "ready": all(route.get("readiness") == "ready" for route in routes.values()),
        "routes": routes,
    }


def autolearn_report_health(path: Path | None = None) -> dict:
    """Read persisted AutoLearn periodic Telegram report state (default OFF, DOT-separated)."""
    path = AUTOLEARN_SETTINGS_FILE if path is None else path
    out = {
        "settings_present": False,
        "periodic_report_enabled": False,
        "default_periodic_report": "off",
        "dot_risk_owner": "agy_dot_risk_guard",
        "adaptive_check_intervals_min": {"anomaly": 30, "unresolved": 60, "steady": 120},
        "read_error": None,
    }
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return out
    except (OSError, ValueError):
        out["settings_present"] = path.exists()
        out["read_error"] = "invalid_or_unreadable"
        return out
    if not isinstance(data, dict):
        out["settings_present"] = True
        out["read_error"] = "invalid_shape"
        return out
    out["settings_present"] = True
    if type(data.get("periodicReportEnabled")) is bool:
        out["periodic_report_enabled"] = data["periodicReportEnabled"]
    elif type(data.get("enabled")) is bool:
        out["periodic_report_enabled"] = data["enabled"]
    return out


def operational_diagnostics(run_record: dict | None = None,
                            processes: list[dict] | None = None) -> dict:
    run_record = _read_run_file() if run_record is None else run_record
    processes = _find_bridge_pids() if processes is None else processes
    return {
        "heartbeat": heartbeat_health(run_record),
        "journal_health": journal_health(),
        "poller": poller_health(processes, run_record),
        "route_readiness": rule_breaker_route_readiness(),
        "autolearn_report": autolearn_report_health(),
    }


def status() -> dict:
    run_record = _read_run_file()
    processes = _find_bridge_pids()
    return {
        "run_file": run_record,
        "bridge_processes": processes,
        "permission_config": PERMISSION_CONFIG.is_file(),
        "inspect": inspect_work_dir(),
        **operational_diagnostics(run_record, processes),
    }


def _route_failure_labels(route_readiness: dict) -> list[str]:
    routes = route_readiness.get("routes", {}) if isinstance(route_readiness, dict) else {}
    labels = []
    for path in ("/health", "/runs/local-analysis", "/runs/telegram-chat"):
        entry = routes.get(path, {}) if isinstance(routes, dict) else {}
        readiness = entry.get("readiness", "unknown") if isinstance(entry, dict) else "unknown"
        if readiness != "ready":
            labels.append(f"{path}:{readiness}")
    return labels


def _classification(st: dict, bridge_ok: bool, hold: bool) -> dict:
    blocking: list[str] = []
    warnings: list[str] = []
    if not st["permission_config"]:
        blocking.append("permission_grant_missing")
    if not bridge_ok:
        blocking.append("bridge_not_alive_or_drained")
    if hold:
        blocking.append("hold_latch_present")

    poller = st.get("poller", {})
    if poller.get("status") == "degraded":
        blocking.extend(poller.get("reasons", []))

    heartbeat = st.get("heartbeat", {})
    if st.get("bridge_processes"):
        if heartbeat.get("status") != "ok":
            blocking.extend(heartbeat.get("reasons", ["heartbeat_unverified"]))
        warnings.extend(heartbeat.get("warnings", []))
    elif heartbeat.get("present") and heartbeat.get("pid_matches_run_file") is False:
        warnings.append("stale_heartbeat_pid_mismatch")

    route_labels = _route_failure_labels(st.get("route_readiness", {}))
    if (st.get("run_file", {}).get("mode") or "").lower() == "live":
        blocking.extend("rule_breaker_route_not_ready:" + label for label in route_labels)
    else:
        warnings.extend("rule_breaker_route_not_ready:" + label for label in route_labels)

    journal = st.get("journal_health", {})
    orphaned = journal.get("orphaned", {}) if isinstance(journal, dict) else {}
    if journal.get("orphaned_total"):
        warnings.append(
            "orphaned_journal_states:RECEIVED=%d,SEND_STARTED=%d" %
            (orphaned.get("RECEIVED", 0), orphaned.get("SEND_STARTED", 0)))
    if journal.get("malformed_lines") or journal.get("invalid_records"):
        warnings.append("journal_malformed_or_invalid_records")
    if journal.get("read_error") == "unreadable":
        warnings.append("journal_unreadable")

    components = {
        "permission_grant": "ok" if st["permission_config"] else "missing",
        "bridge_process": "ok" if bridge_ok else "degraded",
        "heartbeat": heartbeat.get("status", "unknown") if st.get("bridge_processes") else "not_required_without_live_poller",
        "poller": poller.get("status", "unknown"),
        "route_readiness": "ready" if st.get("route_readiness", {}).get("ready") else "degraded",
        "journal": "warning" if journal.get("orphaned_total") or journal.get("malformed_lines") else "ok",
    }
    return {
        "status": "degraded" if blocking else "ok",
        "degraded_reasons": blocking,
        "warnings": warnings,
        "components": components,
    }


def check_status() -> dict:
    """ok = grant installed AND last launch clean AND no hold latch.
    Mock-mode `--loop` drains the fixture once then exits 0 by design, so a
    clean drain record counts the same as a live bridge process. Diagnostic
    blocking reasons are explicit; historical orphaned journal states remain
    warnings because they describe already-interrupted old updates."""
    st = status()
    rec = st["run_file"]
    bridge_ok = bool(st["bridge_processes"])
    if not bridge_ok and isinstance(rec.get("pid"), int):
        try:
            tail = Path(rec.get("stdoutLog") or "").read_text(
                encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            tail = ""
        bridge_ok = '"DRAINED"' in tail and '"ok": true' in tail
    hold = (RUN_FILE.parent / "bridge-hold.json").is_file()
    classification = _classification(st, bridge_ok, hold)
    return {"status": classification["status"],
            "bridge_alive": bool(st["bridge_processes"]),
            "hold_latch": hold,
            "degraded_reasons": classification["degraded_reasons"],
            "warnings": classification["warnings"],
            "classification": classification,
            **st}


def main() -> int:
    parser = argparse.ArgumentParser(description="Grok-Telegram vibe ops")
    parser.add_argument("action",
                        choices=["apply", "restart", "verify", "status", "all",
                                 "full"],
                        nargs="?", default="all")
    parser.add_argument("--mode", choices=["mock", "live"], default=None)
    args = parser.parse_args()

    out: dict = {"action": args.action}
    if args.action in ("apply", "all", "full"):
        out["apply"] = apply_permission_grant()
    if args.action in ("restart", "all", "full"):
        out["restart"] = restart_bridge(args.mode)
    if args.action in ("verify", "all", "full"):
        out["inspect"] = inspect_work_dir()
        out["permission_config"] = PERMISSION_CONFIG.is_file()
        out.update(operational_diagnostics())
    if args.action == "status":
        out.update(check_status())
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if "restart" in out and out["restart"]["start_exit"] != 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
