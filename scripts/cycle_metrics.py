"""cycle_metrics.py - read-only per-cycle metrics for devin-dispatch runs.

One shot -> the numbers a "before -> after" cycle comparison needs:
  A) Codex session input tokens (reuses codex_session_read_stats.scan)
  B) devin.md queue open/claimed/done + free slots (maxConcurrent - locks)
  C) latest var/reload-runs run: total duration + step timestamps
  D) DevinDispatchWatch tick interval (scheduled-task trigger) + last write
Plus run-window stats (median duration, <1min runs, same-brief reruns)
reusing devin_fleet_pulse.scan_runs/compute. Writes nothing.

Usage: python -B scripts/cycle_metrics.py [--hours N=24] [--json]
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import statistics as st
import subprocess
import sys

try:
    from scripts import devin_fleet_pulse as pulse
    from scripts import devin_queue as dq
    from scripts import codex_session_read_stats as cstats
except ImportError:  # python scripts/cycle_metrics.py (sys.path[0]=scripts/)
    import devin_fleet_pulse as pulse
    import devin_queue as dq
    import codex_session_read_stats as cstats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISPATCH = r"C:\Users\nninn\grokbot-tools\devin-dispatch"
DEFAULT_RUNS = os.path.join(DISPATCH, "runs")
DEFAULT_LOCKS = os.path.join(DISPATCH, "locks")
DEFAULT_CONFIG = os.path.join(DISPATCH, "dispatch.config.json")
DEFAULT_STATE = os.path.join(DISPATCH, "state.json")
DEFAULT_QUEUE = os.path.join(ROOT, "data", "agent-queue", "devin.md")
DEFAULT_RELOAD = os.path.join(ROOT, "var", "reload-runs")
DEFAULT_TASK = "DevinDispatchWatch"

SCHTASKS_XML_5M = (
    "<Task><Triggers><TimeTrigger><Repetition>"
    "<Interval>PT5M</Interval></Repetition></TimeTrigger></Triggers></Task>")

KST = dt.timezone(dt.timedelta(hours=9))


def _iso_duration_s(text):
    m = re.search(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text or "")
    if not m:
        return None
    h, mnt, s = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mnt * 60 + s


def _watch_metrics(task_xml):
    out = {"tick_interval_s": None, "tick_duration_s": "NOT_AVAILABLE",
           "note": "per-tick processing time is not recorded by the watch"}
    if task_xml:
        iv = re.search(r"<Interval>([^<]+)</Interval>", task_xml)
        out["tick_interval_s"] = _iso_duration_s(iv.group(1)) if iv else None
    if os.path.isfile(DEFAULT_STATE):
        out["last_tick_write"] = dt.datetime.fromtimestamp(
            os.path.getmtime(DEFAULT_STATE)).strftime("%Y-%m-%d %H:%M:%S")
    return out


def _queue_metrics(queue_file, locks_dir, config_path):
    open_n = claimed_n = done_n = 0
    try:
        lines, _nl, start = dq.load(__import__("pathlib").Path(queue_file))
        for line in lines[start:]:
            if dq.OPEN_RE.match(line):
                open_n += 1
            elif dq.CLAIMED_RE.match(line):
                claimed_n += 1
            elif dq.DONE_RE.match(line):
                done_n += 1
    except OSError:
        return {"status": "NOT_AVAILABLE"}
    locks = (len(glob.glob(os.path.join(locks_dir, "*.json")))
             if os.path.isdir(locks_dir) else 0)
    max_conc = None
    try:
        with open(config_path, encoding="utf-8") as f:
            max_conc = json.load(f).get("maxConcurrent")
    except (OSError, ValueError):
        pass
    return {"open": open_n, "claimed": claimed_n, "done": done_n,
            "active_locks": locks, "max_concurrent": max_conc,
            "free_slots": max(0, max_conc - locks)
            if isinstance(max_conc, int) else None}


def _codex_session_metrics(sessions_dir, hours):
    if not sessions_dir or cstats is None or not os.path.isdir(sessions_dir):
        return {"status": "NOT_AVAILABLE",
                "reason": "sessions dir missing or stats module unavailable"}
    days = max(1, int(-(-hours // 24)))
    res = cstats.scan([sessions_dir], days)
    t = res["totals"]
    return {"status": "ok", "sessions": t["sessions"],
            "input_tokens": t["input_tokens"],
            "output_tokens": t["output_tokens"], "days": days}


def _parse_kst(s):
    m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})", s or "")
    return dt.datetime.strptime("%s %s" % m.groups(), "%Y-%m-%d %H:%M:%S") if m else None


def _reload_metrics(reload_dir):
    latest_p = os.path.join(reload_dir, "LATEST.json")
    if not os.path.isfile(latest_p):
        return {"status": "NOT_AVAILABLE", "reason": "no LATEST.json"}
    try:
        with open(latest_p, encoding="utf-8") as f:
            latest = json.load(f)
        with open(latest["result"], encoding="utf-8") as f:
            res = json.load(f)
    except (OSError, ValueError, KeyError) as e:
        return {"status": "NOT_AVAILABLE", "reason": "unreadable: %s" % e}
    t0, t1 = _parse_kst(res.get("startedAt")), _parse_kst(res.get("endedAt"))
    steps = [{"name": s.get("name"), "verdict": s.get("verdict"), "at": s.get("at")}
             for s in res.get("steps", [])]
    return {"status": "ok",
            "latest": {"requestId": res.get("requestId"),
                       "verdict": res.get("verdict"),
                       "duration_s": (t1 - t0).total_seconds() if t0 and t1 else None,
                       "step_count": len(steps), "steps": steps}}


def collect(runs_dir, queue_file, locks_dir, config_path=None,
            reload_dir=None, sessions_dir=None, now=None, hours=24.0,
            task_xml=None):
    now = now or dt.datetime.now()
    since = now - dt.timedelta(hours=hours)
    locks = (len(glob.glob(os.path.join(locks_dir, "*.json")))
             if os.path.isdir(locks_dir) else 0)
    runs = pulse.scan_runs(runs_dir, since, now)
    live = [r for r in runs if not r["phantom"]]
    durs = [(r["t1"] - r["t0"]).total_seconds() / 60.0 for r in live]
    durs = [d for d in durs if 0 < d * 60.0 < pulse.MAX_DUR_S]
    p = pulse.compute(runs, now, hours, locks)
    if task_xml is None:
        try:
            task_xml = subprocess.run(
                ["schtasks", "/query", "/tn", DEFAULT_TASK, "/xml"],
                capture_output=True, text=True, timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            task_xml = ""
    return {
        "schemaVersion": "awx.cycle-metrics.v1",
        "generated_at": now.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        "window_hours": hours,
        "runs": {"total": len(live), "phantom": len(runs) - len(live),
                 "rate_limited": sum(1 for r in live if r.get("rate_limited")),
                 "median_min": round(st.median(durs), 1) if durs else None,
                 "under_1m": sum(1 for r in live
                                 if 0 <= (r["t1"] - r["t0"]).total_seconds() < 60),
                 "reruns": p["reruns"], "verdicts": p["verdicts"]},
        "queue": _queue_metrics(queue_file, locks_dir, config_path),
        "codex_sessions": _codex_session_metrics(sessions_dir, hours),
        "reload_and_smoke": (_reload_metrics(reload_dir) if reload_dir
                             else {"status": "NOT_AVAILABLE"}),
        "dispatch_watch": _watch_metrics(task_xml),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="per-cycle devin-dispatch metrics (read-only)")
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--runs-dir", default=DEFAULT_RUNS)
    ap.add_argument("--queue-file", default=DEFAULT_QUEUE)
    ap.add_argument("--locks-dir", default=DEFAULT_LOCKS)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--reload-dir", default=DEFAULT_RELOAD)
    ap.add_argument("--sessions-dir",
                    default=os.path.expanduser(r"~\.codex\sessions"))
    ap.add_argument("--now", default=None, help="ISO 'Y-M-D H:M:S' (tests only)")
    a = ap.parse_args(argv)
    now = (dt.datetime.strptime(a.now, "%Y-%m-%d %H:%M:%S")
           if a.now else dt.datetime.now())
    res = collect(a.runs_dir, a.queue_file, a.locks_dir, a.config,
                  a.reload_dir, a.sessions_dir, now, a.hours)
    print(json.dumps(res, ensure_ascii=False, default=str)
          if a.json else json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
