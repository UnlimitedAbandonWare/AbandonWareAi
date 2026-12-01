#!/usr/bin/env python3
"""live_system_metrics.py — lightweight live-system metrics collector for demo-1.

Collects a single structured snapshot so Telegram/status reporters can read
fresh truth instead of re-probing:

  * HTTP health of the primary surface: GET http://127.0.0.1:18180/chat
    (status code, ok == 200, latency, error class).
  * Listener owning TCP/18180 (pid + process name, when psutil is present).
  * System CPU % and RAM (total/available/used percent).
  * Process counts and working-set totals for devin.exe, codex.exe, java.exe.

Output: data/agent-handoff/LIVE_METRICS.json written atomically (tempfile +
os.replace in the same directory). psutil is preferred; without it the script
falls back to tasklist (processes), GlobalMemoryStatusEx (RAM) and typeperf
(CPU). A down server is a metric value, not a collector failure — exit 0 means
the snapshot was collected and written, read the JSON for health.

  python -B scripts/live_system_metrics.py            # collect + write + summary
  python -B scripts/live_system_metrics.py --stdout   # also print full JSON
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None

SCHEMA = "awx.live-metrics.v1"
KST = timezone(timedelta(hours=9), name="KST")
REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_REL = Path("data") / "agent-handoff" / "LIVE_METRICS.json"
CHAT_URL = "http://127.0.0.1:18180/chat"
HTTP_TIMEOUT_S = 5.0
PORT = 18180
WATCH_PROCESSES = ("devin.exe", "codex.exe", "java.exe")


def _now_kst() -> datetime:
    return datetime.now(KST)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def probe_http(url: str, timeout_s: float) -> dict:
    out = {"url": url, "status": None, "ok": False, "latencyMs": None, "error": None}
    started = time.perf_counter()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "live-system-metrics/1.0"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp.read(1024)
            out["status"] = resp.status
            out["ok"] = resp.status == 200
    except urllib.error.HTTPError as exc:
        out["status"] = exc.code
        out["error"] = f"http_error:{exc.code}"
    except urllib.error.URLError as exc:
        out["error"] = f"url_error:{exc.reason}"
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}:{exc}"
    out["latencyMs"] = round((time.perf_counter() - started) * 1000, 1)
    return out


def probe_port_listener(port: int) -> dict:
    out = {"port": port, "listening": None, "pid": None, "processName": None}
    if psutil is None:
        return out
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.laddr and conn.laddr.port == port and conn.status == "LISTEN":
                out["listening"] = True
                out["pid"] = conn.pid
                if conn.pid:
                    try:
                        out["processName"] = psutil.Process(conn.pid).name()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                return out
        out["listening"] = False
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}"
    return out


def _proc_stats_psutil(names: tuple) -> dict:
    wanted = {n.lower(): n for n in names}
    stats = {n: {"count": 0, "rssMb": 0.0} for n in names}
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            key = proc.info["name"].lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        canonical = wanted.get(key)
        if canonical is None:
            continue
        try:
            rss = proc.info["memory_info"].rss
        except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError):
            rss = 0
        stats[canonical]["count"] += 1
        stats[canonical]["rssMb"] += rss / (1024 * 1024)
    for entry in stats.values():
        entry["rssMb"] = round(entry["rssMb"], 1)
    return stats


def _proc_stats_tasklist(names: tuple) -> dict:
    stats = {n: {"count": 0, "rssMb": 0.0} for n in names}
    try:
        raw = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:
        return stats
    wanted = {n.lower(): n for n in names}
    for row in csv.reader(io.StringIO(raw)):
        if len(row) < 5:
            continue
        canonical = wanted.get(row[0].strip().lower())
        if canonical is None:
            continue
        mem_kb = row[4].replace(",", "").replace('"', "").strip()
        try:
            kb = float("".join(ch for ch in mem_kb if ch.isdigit() or ch == "."))
        except ValueError:
            kb = 0.0
        stats[canonical]["count"] += 1
        stats[canonical]["rssMb"] += kb / 1024
    for entry in stats.values():
        entry["rssMb"] = round(entry["rssMb"], 1)
    return stats


def collect_processes(names: tuple) -> dict:
    return _proc_stats_psutil(names) if psutil is not None else _proc_stats_tasklist(names)


def _system_psutil() -> dict:
    vm = psutil.virtual_memory()
    return {
        "cpuPercent": psutil.cpu_percent(interval=0.5),
        "ramTotalGb": round(vm.total / (1024 ** 3), 2),
        "ramAvailableGb": round(vm.available / (1024 ** 3), 2),
        "ramUsedPercent": vm.percent,
    }


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _system_fallback() -> dict:
    out = {"cpuPercent": None, "ramTotalGb": None, "ramAvailableGb": None, "ramUsedPercent": None}
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        out["ramTotalGb"] = round(stat.ullTotalPhys / (1024 ** 3), 2)
        out["ramAvailableGb"] = round(stat.ullAvailPhys / (1024 ** 3), 2)
        out["ramUsedPercent"] = float(stat.dwMemoryLoad)
    except Exception:
        pass
    try:
        raw = subprocess.run(
            ["typeperf", r"\Processor(_Total)\% Processor Time", "-sc", "1"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        for row in csv.reader(io.StringIO(raw)):
            if len(row) >= 2 and row[0].startswith('"'):
                out["cpuPercent"] = round(float(row[-1].strip('"')), 1)
    except Exception:
        pass
    return out


def collect_metrics() -> dict:
    started = time.perf_counter()
    metrics = {
        "schemaVersion": SCHEMA,
        "collectedAtKst": _iso(_now_kst()),
        "collectedAtUtc": _iso(datetime.now(timezone.utc)),
        "http": probe_http(CHAT_URL, HTTP_TIMEOUT_S),
        "port": probe_port_listener(PORT),
        "system": _system_psutil() if psutil is not None else _system_fallback(),
        "processes": collect_processes(WATCH_PROCESSES),
        "collector": {"psutil": psutil is not None, "durationMs": None},
    }
    metrics["collector"]["durationMs"] = round((time.perf_counter() - started) * 1000, 1)
    return metrics


def write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Collect live system metrics into LIVE_METRICS.json")
    parser.add_argument("--stdout", action="store_true", help="also print the full JSON payload")
    parser.add_argument("--out", default=None, help="override output path (default: data/agent-handoff/LIVE_METRICS.json)")
    args = parser.parse_args(argv)

    metrics = collect_metrics()
    out_path = Path(args.out) if args.out else REPO_ROOT / OUT_REL
    try:
        write_atomic(out_path, metrics)
    except OSError as exc:
        print(f"refused: cannot write {out_path}: {exc}", file=sys.stderr)
        return 1

    http = metrics["http"]
    print(
        "live-metrics wrote {path} | http {status} ({ms} ms) | cpu {cpu}% ram {ram}% free {free} GB | "
        "devin={devin} codex={codex} java={java}".format(
            path=out_path, status=http["status"], ms=http["latencyMs"],
            cpu=metrics["system"]["cpuPercent"], ram=metrics["system"]["ramUsedPercent"],
            free=metrics["system"]["ramAvailableGb"],
            devin=metrics["processes"]["devin.exe"]["count"],
            codex=metrics["processes"]["codex.exe"]["count"],
            java=metrics["processes"]["java.exe"]["count"],
        )
    )
    if args.stdout:
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
