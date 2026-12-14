#!/usr/bin/env python3
"""Bounded Tier 1/2 environment probe and guarded post-boot recovery trigger.

The probe deliberately uses only local sockets and redacted receipts.  It never
runs service-specific PowerShell probes, never reads credential material, and
never waits for a recovery child it spawned.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

recovery_catalog = None
recovery_catalog_attempted = False


def _get_recovery_catalog():
    """Import the large recovery module only when the fast static path is inconclusive."""
    global recovery_catalog, recovery_catalog_attempted
    if recovery_catalog_attempted:
        return recovery_catalog
    recovery_catalog_attempted = True
    try:
        import post_boot_recover as catalog
        recovery_catalog = catalog
    except Exception:  # pragma: no cover - catastrophic import failure is reported in-band
        recovery_catalog = None
    return recovery_catalog

SCHEMA = "env-session-ensure/v1"
FAST_SOCKET_TIMEOUT_CAP_SEC = 0.18
LATEST_RECEIPT_MAX_AGE_SEC = 30 * 60
# Match post_boot_health.py OAUTH_RECEIPT_FRESH_SECONDS (8h) and AWX-OAuthKeepalive PT6H schedule.
OAUTH_RECEIPT_MAX_AGE_SEC = 8 * 3600
MEMSYNC_RECEIPT_MAX_AGE_SEC = 30 * 60
LIVESTATE_RECEIPT_MAX_AGE_SEC = 24 * 3600
DEVIN_IDLE_PROBE_BUDGET_SEC = 0.12
# Match post_boot_health.py's dispatch watch freshness window and clock skew tolerance.
DEVIN_WATCH_MAX_AGE_SEC = 15 * 60
DEVIN_WATCH_FUTURE_TOLERANCE_SEC = 5 * 60
DEVIN_RECEIPT_MAX_BYTES = 256 * 1024
DEVIN_ACTIVE_INDEX_VERSION = 5
DEVIN_UNINDEXED_RUN_LIMIT = 32
DEVIN_BUSY_STATES = {"RUNNING", "DISPATCHING", "PENDING"}
HOLD_STATES = {"HOLD_MANUAL_STOP", "HOLD_FATAL"}
POSITIVE_RECEIPT_STATUSES = {
    "attached", "done", "fresh", "healthy", "ok", "ready", "recovered", "running", "success", "up",
}
NEGATIVE_RECEIPT_STATUSES = {
    "access_blocked", "blocked", "down", "error", "failed", "held", "missing", "not_run",
    "reauth_required", "stale", "transient",
}


class FastServiceSpec:
    __slots__ = ("name", "kind", "ports", "tier", "critical", "stage")

    def __init__(self, name, kind, ports=(), tier="tier2_normal", critical=False, stage="core"):
        self.name = name
        self.kind = kind
        self.ports = tuple(ports)
        self.tier = tier
        self.critical = critical
        self.stage = stage


# Static mirror of the Tier 1/2 recovery catalog used only for the all-healthy fast path.
# If any row is not healthy the larger recovery catalog is imported and remains authoritative.
STATIC_FAST_SPECS = (
    FastServiceSpec("caddy-https-443", "tcp", (443,), "tier1_critical", True),
    FastServiceSpec("rag-backend-18180", "tcp", (18180,), "tier1_critical", True),
    FastServiceSpec("ollama-embed-11435", "tcp", (11435,), "tier1_critical", True),
    FastServiceSpec("chatgpt-oauth-keepalive", "oauth", (), "tier1_critical", True),
    FastServiceSpec("spring-dev", "tcp", (18190,)),
    FastServiceSpec("memsync", "core-memsync"),
    FastServiceSpec("livestate", "core-livestate"),
    FastServiceSpec("devin-dispatcher", "core-devin"),
    FastServiceSpec("devin-sub-ticker", "devin-sub-ticker"),
    FastServiceSpec("grok-telegram-bridge", "telegram-bridge"),
)


def _read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).timestamp()


def _receipt_age_seconds(payload, path, now_epoch):
    for key in ("finishedAtUtc", "atUtc", "updatedAtUtc", "timeUtc"):
        epoch = _parse_time(payload.get(key) if isinstance(payload, dict) else None)
        if epoch is not None:
            return max(0.0, now_epoch - epoch)
    try:
        return max(0.0, now_epoch - Path(path).stat().st_mtime)
    except OSError:
        return None


def _service_specs(root):
    catalog = _get_recovery_catalog()
    if catalog is None:
        return ()
    try:
        base = tuple(catalog.default_specs())
    except Exception:
        return ()
    try:
        dropins = tuple(catalog.load_manifest_dropins(Path(root), base))
    except Exception:
        dropins = ()
    return base + dropins


def _tcp_probe_many(endpoints, timeout_sec):
    if not endpoints:
        return {}
    probe_timeout = max(0.02, min(FAST_SOCKET_TIMEOUT_CAP_SEC, float(timeout_sec or 0.5)))

    def one(item):
        key, host, port = item
        started = time.perf_counter()
        try:
            with socket.create_connection((host, int(port)), timeout=probe_timeout):
                return key, {"ok": True, "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2)}
        except OSError as exc:
            return key, {
                "ok": False,
                "error": exc.__class__.__name__,
                "elapsedMs": round((time.perf_counter() - started) * 1000.0, 2),
            }

    expanded = []
    for service, host, port in endpoints:
        key = (service, int(port))
        expanded.append((key, host, int(port)))
    workers = min(8, len(expanded))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="env-ensure-tcp") as pool:
        return dict(pool.map(one, expanded))


def _latest_health_index(latest):
    statuses = {}
    if not isinstance(latest, dict):
        return statuses
    for stage in latest.get("stages") or []:
        if not isinstance(stage, dict) or stage.get("name") != "health":
            continue
        detail = stage.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("statuses"), dict):
            for name, value in detail["statuses"].items():
                if isinstance(value, str):
                    statuses[name] = value
    for section in ("services", "bridges"):
        rows = latest.get(section)
        if not isinstance(rows, dict):
            continue
        for name, row in rows.items():
            if name in statuses or not isinstance(row, dict):
                continue
            probe = row.get("probeBefore")
            if isinstance(probe, dict) and isinstance(probe.get("status"), str):
                statuses[name] = probe["status"]
            elif row.get("status") in {"ATTACHED", "RECOVERED"}:
                statuses[name] = "healthy"
    return statuses


def _receipt_positive(payload):
    if not isinstance(payload, dict):
        return None
    value = payload.get("status", payload.get("state"))
    if not isinstance(value, str):
        return None
    lowered = value.strip().lower()
    if lowered in POSITIVE_RECEIPT_STATUSES:
        return True
    if lowered in NEGATIVE_RECEIPT_STATUSES:
        return False
    return None


def _check_oauth_receipt(root, now_epoch):
    path = Path(root) / "var" / "chatgpt-oauth-keepalive.json"
    if not path.is_file():
        return {"status": "down", "probe": "receipt", "detail": "oauth-receipt-missing"}
    payload = _read_json(path)
    if payload is None:
        return {"status": "down", "probe": "receipt", "detail": "oauth-receipt-unreadable"}
    age = _receipt_age_seconds(payload, path, now_epoch)
    if age is None:
        return {"status": "down", "probe": "receipt", "detail": "oauth-receipt-time-unknown"}
    if age > OAUTH_RECEIPT_MAX_AGE_SEC:
        return {"status": "down", "probe": "receipt", "detail": "oauth-receipt-stale", "ageSeconds": round(age, 1)}
    positive = _receipt_positive(payload)
    if positive is False:
        return {
            "status": "down",
            "probe": "receipt",
            "detail": "oauth-status-%s" % payload.get("status", payload.get("state", "negative")),
            "ageSeconds": round(age, 1),
        }
    return {"status": "healthy", "probe": "receipt", "detail": "oauth-receipt-fresh", "ageSeconds": round(age, 1)}


def _fresh_file_receipt(path, max_age, now_epoch, missing_detail, payload=None):
    path = Path(path)
    if not path.is_file():
        return {"status": "down", "probe": "receipt", "detail": missing_detail}
    if payload is not None and isinstance(payload.get("epoch"), (int, float)):
        age = max(0.0, now_epoch - float(payload["epoch"]))
    else:
        try:
            age = max(0.0, now_epoch - path.stat().st_mtime)
        except OSError:
            return {"status": "down", "probe": "receipt", "detail": missing_detail + "-time-unknown"}
    if age > max_age:
        return {"status": "down", "probe": "receipt", "detail": missing_detail + "-stale", "ageSeconds": round(age, 1)}
    return {"status": "healthy", "probe": "receipt", "detail": missing_detail + "-fresh", "ageSeconds": round(age, 1)}


def _check_memsync_receipt(root, now_epoch):
    path = Path(root) / "data" / "agent-handoff" / "shared-memory" / "heartbeat.json"
    payload = _read_json(path)
    if payload is None:
        return {"status": "down", "probe": "receipt", "detail": "memsync-heartbeat-missing"}
    return _fresh_file_receipt(path, MEMSYNC_RECEIPT_MAX_AGE_SEC, now_epoch, "memsync-heartbeat", payload)


def _check_livestate_receipt(now_epoch):
    try:
        base = recovery_catalog.tools_root() if recovery_catalog is not None else Path(os.environ.get("AWX_TOOLS_ROOT", r"C:\Users\nninn\grokbot-tools"))
    except Exception:
        base = Path(os.environ.get("AWX_TOOLS_ROOT", r"C:\Users\nninn\grokbot-tools"))
    return _fresh_file_receipt(base / "live-state" / "LIVE_STATE.md", LIVESTATE_RECEIPT_MAX_AGE_SEC, now_epoch, "livestate-receipt")


def _pid_alive_fast(pid, *, expected_start_ticks=None):
    if type(pid) not in (int, str):
        return False
    try:
        pid = int(pid)
    except ValueError:
        return False
    if not 0 < pid <= 0xFFFFFFFF:
        return False
    if expected_start_ticks is not None:
        if type(expected_start_ticks) not in (int, str):
            return False
        try:
            expected = int(expected_start_ticks)
        except ValueError:
            return False
        return _pid_start_ticks_fast(pid) == expected
    if os.name == "nt":
        alive, _ = _observe_windows_pid(pid, read_creation=False)
        return alive
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False


def _default_tools_root():
    override = os.environ.get("AWX_TOOLS_ROOT", "").strip()
    return Path(override) if override else Path.home() / "grokbot-tools"


WIN32_EPOCH_OFFSET_TICKS = 116444736000000000


def _parse_receipt_epoch(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith(" KST"):
        text = text[:-4].strip() + "+09:00"
    return _parse_time(text)


def _observe_windows_pid(pid, *, read_creation):
    """Read liveness and optional FILETIME creation ticks on the same process handle."""
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        synchronize = 0x00100000
        query_limited_information = 0x1000
        access = synchronize | query_limited_information if read_creation else synchronize
        handle = kernel32.OpenProcess(access, False, pid)
        if not handle:
            return False, None
        try:
            creation = None
            if read_creation:
                kernel32.GetProcessTimes.restype = ctypes.c_int
                kernel32.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
                times = (ctypes.c_uint64 * 4)()
                ok = kernel32.GetProcessTimes(
                    handle, ctypes.byref(times), ctypes.byref(times, 8),
                    ctypes.byref(times, 16), ctypes.byref(times, 24),
                )
                if ok and times[0] > WIN32_EPOCH_OFFSET_TICKS:
                    creation = times[0]
            if kernel32.WaitForSingleObject(handle, 0) != 0x00000102:  # WAIT_TIMEOUT
                return False, None
            return True, creation
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False, None


def _pid_start_ticks_fast(pid):
    if os.name != "nt":
        return None
    _, creation = _observe_windows_pid(pid, read_creation=True)
    return creation


def _pid_create_epoch_fast(pid):
    ticks = _pid_start_ticks_fast(pid)
    return None if ticks is None else (ticks - WIN32_EPOCH_OFFSET_TICKS) / 10_000_000.0


def _read_devin_receipt(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(DEVIN_RECEIPT_MAX_BYTES + 1)
        if len(raw) <= DEVIN_RECEIPT_MAX_BYTES:
            payload = json.loads(raw.decode("utf-8-sig"))
            if isinstance(payload, dict):
                return payload
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _devin_run_needs_ticker(record, now):
    if record["state"] in DEVIN_BUSY_STATES:
        return True
    verifies = record.get("verifies") or []
    if isinstance(verifies, list) and any(isinstance(item, dict) and item.get("state") == "RUNNING" for item in verifies):
        return True
    # The worker also stays up for a ten-minute late-verdict publication window.
    if (record["state"] == "NEEDS_CONFIRM" and record.get("verdict") == "PID_GONE_NO_VERDICT"
            and record.get("reason") in (None, "", "rate_limit_no_replay") and record.get("runDir")):
        ended = _parse_receipt_epoch(record.get("endedAt"))
        return ended is not None and 0 <= now - ended < 600
    return False


def _devin_records_busy(runs, ids, now, deadline, limit=None):
    for count, rid in enumerate(ids):
        if time.monotonic() >= deadline or (limit is not None and count >= limit):
            return None
        if not isinstance(rid, str) or not rid or rid in {".", ".."} or any(c in rid for c in "/\\:"):
            return None
        run_dir = runs / rid
        versions = (_read_devin_receipt(run_dir / "sub-run.json"), _read_devin_receipt(run_dir / "sub-run.json.replica"))
        valid = [record for record in versions if record and record.get("id") == rid
                 and isinstance(record.get("state"), str) and type(record.get("storageRevision", 0)) is int]
        if not valid:
            return None
        max_rev = max(record.get("storageRevision", 0) for record in valid)
        top_tie = [record for record in valid if record.get("storageRevision", 0) == max_rev]
        if any(_devin_run_needs_ticker(record, now) for record in top_tie):
            return True
    return False


def _devin_state_stamp(path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return -1  # The index writer also uses -1 before the run directory exists.


def _devin_state_busy(sub_root, now, deadline):
    runs = sub_root / "runs"
    index_path = sub_root / "active_index.json"
    signature = _devin_state_stamp(runs)
    index_mtime = _devin_state_stamp(index_path)
    index = _read_devin_receipt(index_path) or {}
    ids = index.get("ids")
    if index.get("version") == DEVIN_ACTIVE_INDEX_VERSION and index.get("sig") == signature and isinstance(ids, list):
        busy = _devin_records_busy(runs, ids, now, deadline)
    elif signature == -1:
        busy = False
    else:
        # A new or small queue can be checked directly while its index is unavailable.
        with os.scandir(runs) as entries:
            ids = (entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
            busy = _devin_records_busy(runs, ids, now, deadline, limit=DEVIN_UNINDEXED_RUN_LIMIT)
    if busy is False and (signature != _devin_state_stamp(runs) or index_mtime != _devin_state_stamp(index_path)):
        return None
    return busy


def _probe_idle_devin_sub(sub_root, deadline):
    row = {"status": "down", "probe": "receipt", "detail": "ticker-queue-unverified",
           "tickerProcessLive": False, "busyRunsPresent": None, "tickerOrchestrationPositive": False}
    dispatch = sub_root.parent / "devin-dispatch"
    now = time.time()
    try:
        if not (dispatch / "dispatch.config.json").is_file():
            return dict(row, detail="dispatcher-config-missing")
        busy = _devin_state_busy(sub_root, now, deadline)
        if busy is None:
            return row
        row["busyRunsPresent"] = busy
        if busy:
            return dict(row, detail="tick-runtime-missing-with-busy-runs")
        if time.monotonic() >= deadline:
            return row
    except (OSError, OverflowError):
        return row

    watch_path = dispatch / "last-watch.json"
    try:
        watch_age = now - watch_path.stat().st_mtime
    except OSError:
        return dict(row, detail="ticker-orchestration-unverified")
    if not -DEVIN_WATCH_FUTURE_TOLERANCE_SEC <= watch_age <= DEVIN_WATCH_MAX_AGE_SEC:
        return dict(row, detail="ticker-orchestration-unverified")
    if not isinstance((_read_devin_receipt(watch_path) or {}).get("actions"), list):
        return dict(row, detail="ticker-orchestration-unverified")
    return dict(row, status="healthy", detail="ticker-idle-clean", tickerOrchestrationPositive=True,
                orchestrationSource="last-watch-json", orchestrationAgeSeconds=round(max(0.0, watch_age), 1))


def _check_idle_devin_sub(sub_root):
    # A delayed filesystem read must not hold up Agent Eye or require a child process.
    deadline = time.monotonic() + DEVIN_IDLE_PROBE_BUDGET_SEC
    rows = []
    worker = Thread(target=lambda: rows.append(_probe_idle_devin_sub(sub_root, deadline)), daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()))
    if rows:
        return rows[0]
    return {"status": "down", "probe": "receipt", "detail": "ticker-idle-probe-timeout",
            "tickerProcessLive": False, "busyRunsPresent": None, "tickerOrchestrationPositive": False}


def _check_devin_sub_receipt(tools_root=None):
    env_sub = os.environ.get("DEVIN_SUB_ROOT", "").strip()
    sub_root = Path(env_sub) if env_sub else (tools_root or _default_tools_root()) / "devin-sub"
    runtime = sub_root / "tick-runtime.json"
    payload = _read_devin_receipt(runtime)
    if payload is None:
        try:
            runtime.stat()
        except FileNotFoundError:
            if not (sub_root / "devin_sub.py").is_file():
                return {"status": "down", "probe": "receipt", "detail": "devin-sub-script-missing"}
            return _check_idle_devin_sub(sub_root)
        except OSError:
            pass
        return {"status": "down", "probe": "receipt", "detail": "tick-runtime-unreadable"}
    pid = payload.get("pid")
    if type(pid) is str:
        try:
            pid = int(pid)
        except ValueError:
            pid = None
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return {"status": "down", "probe": "receipt", "detail": "tick-runtime-pid-invalid"}
    alive = _pid_alive_fast(pid)
    if alive:
        exp_ticks = payload.get("pidStart")
        if exp_ticks is None:
            exp_ticks = payload.get("startTicks")
        started_epoch = _parse_receipt_epoch(payload.get("startedAt"))
        if os.name == "nt" and exp_ticks is None and started_epoch is None:
            return {
                "status": "down",
                "probe": "receipt",
                "detail": "tickRuntimePid=%d;alive=false;startIdentityMissing=true" % pid,
            }
        if exp_ticks is not None and not _pid_alive_fast(pid, expected_start_ticks=exp_ticks):
            return {
                "status": "down",
                "probe": "receipt",
                "detail": "tickRuntimePid=%d;alive=false;pidReused=true" % pid,
            }
        if exp_ticks is None and started_epoch is not None and os.name == "nt":
            create_epoch = _pid_create_epoch_fast(pid)
            # The legacy writer truncates startedAt to whole seconds.
            if create_epoch is None or create_epoch >= started_epoch + 1:
                return {
                    "status": "down",
                    "probe": "receipt",
                    "detail": "tickRuntimePid=%d;alive=false;pidReused=%s" % (pid, "true" if create_epoch is not None else "unverified"),
                }
        if not (sub_root / "devin_sub.py").is_file():
            return {"status": "down", "probe": "receipt", "detail": "devin-sub-script-missing"}
    else:
        idle = _check_idle_devin_sub(sub_root)
        if idle.get("status") == "healthy":
            return idle
    return {
        "status": "healthy" if alive else "down",
        "probe": "receipt",
        "tickerPid": pid,
        "startedAt": payload.get("startedAt") or "",
        "tickerProcessLive": alive,
        "detail": "tickRuntimePid=%d;alive=%s" % (pid, str(alive).lower()),
    }


def _check_devin_dispatcher_receipt(latest, latest_age, now_epoch, sub):
    disp_dir = _default_tools_root() / "devin-dispatch"
    cfg_ok = (disp_dir / "dispatch.config.json").is_file() and (disp_dir / "devin_dispatch.ps1").is_file()
    if cfg_ok and sub["status"] == "healthy" and sub.get("tickerProcessLive", True):
        return {
            "status": "healthy",
            "probe": "receipt",
            "detail": "dispatcherConfig=ok;%s" % sub["detail"],
        }
    if cfg_ok:
        # The scheduled watch publishes a completed sweep independently of the ticker.
        watch_path = disp_dir / "last-watch.json"
        watch = _fresh_file_receipt(watch_path, LATEST_RECEIPT_MAX_AGE_SEC, now_epoch, "dispatcher-watch")
        if watch["status"] == "healthy" and isinstance((_read_json(watch_path) or {}).get("actions"), list):
            return watch
    return _check_latest_receipt("devin-dispatcher", latest, latest_age)


def _check_latest_receipt(service, latest, latest_age):
    if latest is None:
        return {"status": "down", "probe": "receipt", "detail": "latest-receipt-missing"}
    if latest_age is None:
        return {"status": "down", "probe": "receipt", "detail": "latest-receipt-time-unknown"}
    if latest_age > LATEST_RECEIPT_MAX_AGE_SEC:
        return {"status": "down", "probe": "receipt", "detail": "latest-receipt-stale", "ageSeconds": round(latest_age, 1)}
    status = _latest_health_index(latest).get(service)
    row = {"status": "healthy" if status == "healthy" else "down", "probe": "receipt", "ageSeconds": round(latest_age, 1)}
    row["detail"] = "latest-health-%s" % (status or "missing")
    return row


def _evaluate_services(root, specs, timeout_sec, now_epoch, *, ticker=None, oauth=None):
    deduped = []
    seen_ids = set()
    for spec in specs:
        if spec.name in seen_ids:
            continue
        seen_ids.add(spec.name)
        deduped.append(spec)
    specs = deduped
    endpoints = []
    for spec in specs:
        if spec.kind == "tcp":
            for port in spec.ports:
                endpoints.append((spec.name, "127.0.0.1", port))
    tcp = _tcp_probe_many(endpoints, timeout_sec)

    latest_path = Path(root) / "var" / "post-boot-recovery" / "latest.json"
    latest = _read_json(latest_path)
    latest_age = _receipt_age_seconds(latest or {}, latest_path, now_epoch) if latest is not None else None
    if ticker is None and any(spec.kind == "devin-sub-ticker" or spec.name == "devin-dispatcher" for spec in specs):
        ticker = _check_devin_sub_receipt()

    rows = []
    for spec in specs:
        if spec.kind == "tcp":
            checks = [tcp.get((spec.name, int(port)), {"ok": False, "error": "not-probed"}) for port in spec.ports]
            closed = [int(port) for port, check in zip(spec.ports, checks) if not check.get("ok")]
            row = {
                "status": "healthy" if spec.ports and not closed else "down",
                "probe": "socket",
                "detail": "closedPorts=%s" % closed,
                "portCount": len(spec.ports),
            }
            if checks:
                row["elapsedMs"] = round(max(float(check.get("elapsedMs") or 0.0) for check in checks), 2)
        elif spec.name == "chatgpt-oauth-keepalive":
            row = dict(oauth) if oauth is not None else _check_oauth_receipt(root, now_epoch)
        elif spec.name == "memsync":
            row = _check_memsync_receipt(root, now_epoch)
        elif spec.name == "livestate":
            row = _check_livestate_receipt(now_epoch)
        elif spec.kind == "devin-sub-ticker":
            row = dict(ticker)
        elif spec.name == "devin-dispatcher":
            row = _check_devin_dispatcher_receipt(latest, latest_age, now_epoch, ticker)
        else:
            row = _check_latest_receipt(spec.name, latest, latest_age)
        tier_name = getattr(spec, "tier", "")
        tier = {"tier1_critical": 1, "tier3_on_demand": 3, "tier4_on_task": 4}.get(
            tier_name, 1 if not tier_name and getattr(spec, "critical", False) else 2
        )
        policy = str(getattr(spec, "start_policy", "") or "").lower()
        observe_only = bool(getattr(spec, "observe_only", False))
        if spec.kind == "observed":
            row.update(probe="none", detail="no-port-readiness-probe")
        if row.get("status") != "healthy":
            if tier == 4 or policy == "on-task":
                row["status"] = "on_task_inactive"
            elif tier == 3 or policy == "on-demand":
                row["status"] = "on_demand_inactive"
            elif observe_only or spec.kind == "observed":
                row["status"] = "observed"
        row.update({
            "id": spec.name,
            "tier": tier,
            "stage": getattr(spec, "stage", ""),
            "kind": getattr(spec, "kind", ""),
        })
        rows.append(row)
    return rows


def _guard_holds(root, service_names):
    path = Path(root) / "var" / "post-boot-recovery" / "restart-guard-state.json"
    payload = _read_json(path)
    rows = payload.get("services") if isinstance(payload, dict) else None
    holds = {}
    if not isinstance(rows, dict):
        return holds
    for name in service_names:
        row = rows.get(name)
        if not isinstance(row, dict):
            continue
        manual = row.get("manualStop") if isinstance(row.get("manualStop"), dict) else {}
        hold = row.get("hold") if isinstance(row.get("hold"), dict) else {}
        state = row.get("status") if isinstance(row.get("status"), str) else ""
        hold_state = manual.get("state") or hold.get("state") or state
        if state in HOLD_STATES or hold_state in HOLD_STATES or hold.get("fatal") is True or manual:
            if hold_state in HOLD_STATES:
                resolved_state = hold_state
            elif hold.get("fatal") is True:
                resolved_state = "HOLD_FATAL"
            elif manual:
                resolved_state = "HOLD_MANUAL_STOP"
            else:
                resolved_state = state
            holds[name] = {
                "state": resolved_state,
                "reason": manual.get("reason") or hold.get("reason") or hold.get("cause") or row.get("status") or "held",
            }
    return holds


def _recover_lock_state(root):
    path = Path(root) / "var" / "post-boot-recovery" / "recover.lock"
    if not path.exists():
        return {"held": False, "state": "absent", "path": str(path)}
    try:
        with path.open("r+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    return {"held": True, "state": "held", "path": str(path)}
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    return {"held": True, "state": "held", "path": str(path)}
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        return {"held": False, "state": "unheld", "path": str(path)}
    except OSError as exc:
        return {"held": True, "state": "inspect-error-%s" % exc.__class__.__name__, "path": str(path)}


def _pythonw_executable():
    if os.name == "nt":
        candidate = Path(sys.executable).with_name("pythonw.exe")
        return str(candidate) if candidate.is_file() else "pythonw.exe"
    return sys.executable


def _spawn_recovery(root):
    script = Path(root) / "scripts" / "post_boot_recover.py"
    if not script.is_file():
        return {"spawned": False, "reason": "post-boot-recover-missing"}
    argv = [_pythonw_executable(), "-B", "scripts/post_boot_recover.py", "--watchdog-tick"]
    kwargs = {
        "cwd": str(root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except OSError as exc:
        return {"spawned": False, "reason": "spawn-%s" % exc.__class__.__name__, "argv": argv}
    return {"spawned": True, "pid": proc.pid, "argv": argv, "detached": True}


def _write_meta(root, result):
    path = Path(root) / "var" / "post-boot-recovery" / "env-session-meta.json"
    meta = {
        "schema": SCHEMA,
        "status": result.get("status"),
        "healthy": result.get("healthy"),
        "checkedAtUtc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "elapsedMs": result.get("elapsedMs"),
        "counts": result.get("counts"),
        "downServices": result.get("downServices"),
        "heldServices": result.get("heldServices"),
        "recovery": result.get("recovery"),
        "services": [
            {key: row.get(key) for key in ("id", "tier", "status", "probe", "detail")}
            for row in result.get("services", [])
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent), prefix=".env-session-meta.", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(meta, handle, ensure_ascii=True, indent=2, sort_keys=True)
            handle.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return str(path)


def ensure_environment(root=None, ensure=False, refresh_meta=False, timeout_sec=0.5):
    """Probe Tier 1/2 health and optionally trigger one detached recovery tick."""
    started = time.perf_counter()
    now_epoch = time.time()
    root_path = Path(root) if root is not None else ROOT
    try:
        root_path = root_path.resolve()
    except OSError:
        root_path = Path(root_path)

    try:
        rows = _evaluate_services(root_path, STATIC_FAST_SPECS, timeout_sec, now_epoch)
        catalog_mode = "static-fast"
        if not rows or any(row.get("status") != "healthy" for row in rows):
            specs = _service_specs(root_path)
            ticker = next((row for row in rows if row["kind"] == "devin-sub-ticker"), None)
            oauth = next((row for row in rows if row["id"] == "chatgpt-oauth-keepalive"), None)
            rows = _evaluate_services(root_path, specs, timeout_sec, now_epoch, ticker=ticker, oauth=oauth)
            catalog_mode = "recovery-catalog"
        holds = _guard_holds(root_path, [row["id"] for row in rows])
        for row in rows:
            if row["id"] in holds:
                row["hold"] = holds[row["id"]]
                if row.get("status") != "healthy":
                    row["status"] = "held"

        down = [row["id"] for row in rows if row.get("status") == "down"]
        classified = {"healthy", "down", "held", "observed", "on_demand_inactive", "on_task_inactive"}
        unknown = [row["id"] for row in rows if row.get("status") not in classified]
        held = [row["id"] for row in rows if row.get("status") == "held"]
        lock = _recover_lock_state(root_path)
        recovery = {"needed": bool(down), "spawned": False, "reason": "not-requested" if not ensure else "not-needed"}

        if not rows:
            status = "ERROR"
            recovery["reason"] = "service-catalog-empty"
        elif down:
            if not ensure:
                status = "DEGRADED"
            elif lock.get("held"):
                status = "RECOVERY_LOCKED"
                recovery["reason"] = "recover-lock-%s" % lock.get("state", "held")
            else:
                recovery = _spawn_recovery(root_path)
                recovery["needed"] = True
                status = "RECOVERY_SPAWNED" if recovery.get("spawned") else "RECOVERY_ERROR"
        elif held:
            status = "HELD"
            recovery["reason"] = "all-down-services-held"
        elif unknown:
            status = "UNKNOWN"
            recovery["reason"] = "probe-unknown-no-spawn"
        else:
            status = "HEALTHY"
            recovery["reason"] = "all-fast-tier-services-healthy"

        result = {
            "schema": SCHEMA,
            "status": status,
            "healthy": status == "HEALTHY",
            "ensure": bool(ensure),
            "refreshMeta": bool(refresh_meta),
            "timeoutSec": float(timeout_sec),
            "root": str(root_path),
            "catalogMode": catalog_mode,
            "counts": {
                "total": len(rows),
                "healthy": sum(1 for row in rows if row.get("status") == "healthy"),
                "down": len(down),
                "unknown": len(unknown),
                "held": len(held),
            },
            "downServices": down,
            "unknownServices": unknown,
            "heldServices": held,
            "lock": lock,
            "recovery": recovery,
            "services": rows,
        }
    except Exception as exc:  # fail-soft hook contract: report, never raise into a session hook
        result = {
            "schema": SCHEMA,
            "status": "ERROR",
            "healthy": False,
            "ensure": bool(ensure),
            "refreshMeta": bool(refresh_meta),
            "timeoutSec": float(timeout_sec),
            "root": str(root_path),
            "error": exc.__class__.__name__,
            "counts": {"total": 0, "healthy": 0, "down": 0, "unknown": 0, "held": 0},
            "downServices": [],
            "unknownServices": [],
            "heldServices": [],
            "services": [],
            "recovery": {"needed": False, "spawned": False, "reason": "probe-error"},
        }

    result["elapsedMs"] = round((time.perf_counter() - started) * 1000.0, 2)
    if refresh_meta:
        try:
            result["metaPath"] = _write_meta(root_path, result)
        except OSError as exc:
            result["metaError"] = exc.__class__.__name__
    result["elapsedMs"] = round((time.perf_counter() - started) * 1000.0, 2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--ensure", action="store_true", help="spawn one guarded detached recovery tick when a down service is eligible")
    parser.add_argument("--refresh-meta", action="store_true", help="refresh var/post-boot-recovery/env-session-meta.json with the redacted result")
    parser.add_argument("--timeout-sec", type=float, default=0.5, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    result = ensure_environment(ensure=args.ensure, refresh_meta=args.refresh_meta, timeout_sec=args.timeout_sec)
    if args.json:
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    else:
        print("%s healthy=%s down=%s recovery=%s elapsedMs=%s" % (
            result.get("status"), result.get("healthy"), ",".join(result.get("downServices") or []) or "-",
            result.get("recovery", {}).get("reason"), result.get("elapsedMs"),
        ))
    return 0 if result.get("status") != "ERROR" else 3


if __name__ == "__main__":
    raise SystemExit(main())
