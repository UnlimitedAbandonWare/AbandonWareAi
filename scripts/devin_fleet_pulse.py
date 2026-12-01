"""devin_fleet_pulse.py - one-command fleet pulse for devin-dispatch runs.

Input: <runs>/<yyyymmdd-hhmmss>[_dispatch-]_<name>[_<yyyymmdd[-hhmm]>_<hash8>]/
  start = timestamp in folder name; end = max mtime of top-level files and
  runner-output/* (clamped to [start, now]). verdict.txt / result.txt first
  word, else last STATUS:/RESULT: line in stdout.txt, else NONE.
Usage: python -B scripts/devin_fleet_pulse.py [--hours N=24] [--json]
       [--runs-dir P] [--locks-dir P] [--out-dir P] [--now "Y-M-D H:M:S"]
       [--no-write]
Always writes PULSE_<yyyymmdd-hhmm>.md (never overwrites) unless --no-write.
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re
import statistics as st
import sys

DEFAULT_RUNS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
DEFAULT_LOCKS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\locks"
DEFAULT_OUT = os.path.join("data", "agent-handoff", "toolopt1101-fleet-pulse")

TS_RE = re.compile(r"^(?:dispatch-)?(\d{8})-(\d{6})_")
STATUS_RE = re.compile(r"^\s*(?:STATUS|RESULT)\s*:\s*(\w+)", re.M)
TEST_RE = re.compile(r"(GREEN|PASS\b|BUILD SUCCESSFUL|exit[ =:]+0|tests? (ok|passed))", re.I)
SUFFIX_RE = re.compile(r"_(?:[0-9a-f]{8}|\d{8}-\d{4})$")
MAX_DUR_S = 7200.0
IDLE_GAP_MIN_S = 3600.0


def brief_key(folder):
    name = TS_RE.sub("", folder)
    for _ in range(3):
        n2 = SUFFIX_RE.sub("", name)
        if n2 == name or not n2:
            break
        name = n2
    return name


def _find(run_dir, names):
    for name in names:
        for cand in (os.path.join(run_dir, name), os.path.join(run_dir, "runner-output", name)):
            if os.path.isfile(cand):
                return cand
    return None


def _read(run_dir, name):
    cand = _find(run_dir, (name,))
    if cand is not None:
        with open(cand, encoding="utf-8", errors="ignore") as f:
            return f.read()
    return None


RL_RE = re.compile(r"rate limit|rate-limit|\b429\b|Reached free model", re.I)  # ratelimit-1101


def scan_runs(runs_dir, since, now):
    runs = []
    if not os.path.isdir(runs_dir):
        return runs
    for n in os.listdir(runs_dir):
        p = os.path.join(runs_dir, n)
        m = TS_RE.match(n)
        if not m or not os.path.isdir(p):
            continue
        t0 = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        if t0 < since or t0 > now:
            continue
        files = [os.path.join(p, f) for f in os.listdir(p) if os.path.isfile(os.path.join(p, f))]
        ro = os.path.join(p, "runner-output")
        if os.path.isdir(ro):
            files += [os.path.join(ro, f) for f in os.listdir(ro) if os.path.isfile(os.path.join(ro, f))]
        mtimes = [os.path.getmtime(p)] + [os.path.getmtime(f) for f in files]
        t1 = min(now, max(t0, dt.datetime.fromtimestamp(max(mtimes))))
        vf = _find(p, ("verdict.txt", "verdict", "result.txt", "result"))
        verdict = "NONE"
        verdict_mtime = None
        if vf is not None:
            with open(vf, encoding="utf-8", errors="ignore") as f:
                s = f.read().strip()
            verdict = s.split()[0][:20] if s else "EMPTY"
            verdict_mtime = dt.datetime.fromtimestamp(os.path.getmtime(vf))
        stdout = _read(p, "stdout.txt") or ""
        if verdict == "NONE":
            sm = STATUS_RE.findall(stdout)
            if sm:
                verdict = sm[-1].upper()[:20]
        exit_code = (_read(p, "exit_code.txt") or "").strip() or None
        started = ("meta.json", "stdout.txt", "stderr.txt", "exit_code.txt",
                   "verdict.txt", "verdict", "result.txt", "result")
        phantom = all(_find(p, (m,)) is None for m in started)
        runs.append({
            "folder": n, "brief": brief_key(n), "t0": t0, "t1": t1,
            "verdict": verdict, "exit_code": exit_code,
            "verdict_mtime": verdict_mtime, "phantom": phantom,
            "has_status": bool(STATUS_RE.search(stdout)),
            "rate_limited": bool(RL_RE.search(stdout[:2000])) and len(stdout) < 4000,
            "has_test_ev": bool(TEST_RE.search(stdout)),
        })
    runs.sort(key=lambda r: r["t0"])
    return runs


def compute(runs_all, now, hours, locks):
    win_s = hours * 3600.0
    win0 = now - dt.timedelta(hours=hours)
    n_phantom = sum(1 for r in runs_all if r["phantom"])
    runs = [r for r in runs_all if not r["phantom"]]
    verdicts = collections.Counter(r["verdict"] for r in runs)
    n = len(runs)
    durs = [(r["t1"] - r["t0"]).total_seconds() / 60.0 for r in runs]
    dur_ok = [d for d in durs if 0 < d * 60.0 < MAX_DUR_S]

    ev = []
    for r in runs:
        a2, b2 = max(r["t0"], win0), min(r["t1"], now)
        if b2 > a2:
            ev += [(a2, 1), (b2, -1)]
    ev.sort()
    c = mx = 0
    busy = area = 0.0
    last = win0
    busy_ivs = []
    iv_start = None
    for t, d in ev:
        if c > 0 and t > last:
            seg = (t - last).total_seconds()
            busy += seg
            area += c * seg
        if c == 0 and d > 0:
            iv_start = t
        c += d
        if c == 0 and iv_start is not None:
            busy_ivs.append((iv_start, t))
            iv_start = None
        mx = max(mx, c)
        last = t
    if iv_start is not None:
        busy_ivs.append((iv_start, last))

    idle = []
    prev_end = win0
    for a, b in busy_ivs:
        if (a - prev_end).total_seconds() > IDLE_GAP_MIN_S:
            idle.append({"start": prev_end.strftime("%Y-%m-%d %H:%M"),
                         "end": a.strftime("%Y-%m-%d %H:%M"),
                         "minutes": round((a - prev_end).total_seconds() / 60.0, 1)})
        prev_end = max(prev_end, b)
    if (now - prev_end).total_seconds() > IDLE_GAP_MIN_S:
        idle.append({"start": prev_end.strftime("%Y-%m-%d %H:%M"),
                     "end": now.strftime("%Y-%m-%d %H:%M"),
                     "minutes": round((now - prev_end).total_seconds() / 60.0, 1)})

    dup = collections.Counter(r["brief"] for r in runs)
    by_brief = collections.defaultdict(list)
    for r in runs:
        by_brief[r["brief"]].append(r)
    after_done = overlap = 0
    for rs in by_brief.values():
        prev_done = None
        for r in rs:
            if prev_done is not None:
                if r["t0"] >= prev_done:
                    after_done += 1
                else:
                    overlap += 1
            prev_done = r["verdict_mtime"] or r["t1"]
    pct = lambda x: round(100.0 * x / n, 1) if n else 0.0
    return {
        "window": {"hours": hours, "since": win0.strftime("%Y-%m-%d %H:%M:%S"),
                   "now": now.strftime("%Y-%m-%d %H:%M:%S")},
        "runs": {"total": n, "phantom": n_phantom, "rate_limited": sum(1 for r in runs if r.get("rate_limited"))},
        "verdicts": dict(verdicts.most_common()),
        "rates": {"status_line_pct": pct(sum(r["has_status"] for r in runs)),
                  "test_evidence_pct": pct(sum(r["has_test_ev"] for r in runs))},
        "duration_min": {
            "median": round(st.median(dur_ok), 1) if dur_ok else None,
            "mean": round(st.mean(dur_ok), 1) if dur_ok else None,
            "count": len(dur_ok), "filtered_out": len(durs) - len(dur_ok)},
        "concurrency": {"max": mx,
                        "avg_busy": round(area / busy, 2) if busy else 0.0,
                        "avg_window": round(area / win_s, 3)},
        "busy_min": round(busy / 60.0, 1),
        "busy_pct": round(100.0 * busy / win_s, 1),
        "idle_gaps_gt60m": idle,
        "reruns": {"total": after_done + overlap,
                   "after_done": after_done, "overlap": overlap,
                   "top": [[k, v] for k, v in dup.most_common(5) if v > 1]},
        "locks": locks,
    }


def render_text(p):
    d = p["duration_min"] or {}
    lines = [
        "devin fleet pulse  window=%sh  since=%s  now=%s" % (
            p["window"]["hours"], p["window"]["since"], p["window"]["now"]),
        "runs: %d (phantom: %d, rate_limited: %d)   verdicts: %s" % (
            p["runs"]["total"], p["runs"].get("phantom", 0), p["runs"].get("rate_limited", 0), p["verdicts"]),
        "STATUS-line rate: %.1f%%   test-evidence rate: %.1f%%" % (
            p["rates"]["status_line_pct"], p["rates"]["test_evidence_pct"]),
        "duration min: median=%s mean=%s (n=%d, filtered=%d)" % (
            d.get("median"), d.get("mean"), d.get("count", 0), d.get("filtered_out", 0)),
        "concurrency: max=%d avg-when-busy=%.2f avg-window=%.3f" % (
            p["concurrency"]["max"], p["concurrency"]["avg_busy"], p["concurrency"]["avg_window"]),
        "busy: %.1f min  %.1f%% of window" % (p["busy_min"], p["busy_pct"]),
        "idle gaps >60m: %s" % (p["idle_gaps_gt60m"] or "none"),
        "reruns (same brief): %d  after_done=%d overlap=%d  top=%s" % (
            p["reruns"]["total"], p["reruns"]["after_done"], p["reruns"]["overlap"],
            p["reruns"]["top"]),
        "active locks (*.json): %d" % p["locks"],
    ]
    return "\n".join(lines)


def render_md(p):
    rows = ["# Devin fleet pulse", "",
            "- window: %sh (%s -> %s)" % (p["window"]["hours"], p["window"]["since"], p["window"]["now"]),
            "- runs: **%d** (phantom: %d, rate_limited: %d)  verdicts: `%s`" % (
                p["runs"]["total"], p["runs"].get("phantom", 0), p["runs"].get("rate_limited", 0), p["verdicts"]),
            "- STATUS-line rate: %.1f%% | test-evidence rate: %.1f%%" % (
                p["rates"]["status_line_pct"], p["rates"]["test_evidence_pct"]),
            "- duration min: median=%s mean=%s n=%d filtered=%d" % (
                p["duration_min"]["median"], p["duration_min"]["mean"],
                p["duration_min"]["count"], p["duration_min"]["filtered_out"]),
            "- concurrency: max=%d avg-when-busy=%.2f avg-window=%.3f" % (
                p["concurrency"]["max"], p["concurrency"]["avg_busy"], p["concurrency"]["avg_window"]),
            "- busy: %.1f min = %.1f%% of window" % (p["busy_min"], p["busy_pct"]),
            "- idle gaps >60m: %d" % len(p["idle_gaps_gt60m"])]
    for g in p["idle_gaps_gt60m"]:
        rows.append("  - %s -> %s (%.0f min)" % (g["start"], g["end"], g["minutes"]))
    rows += ["- reruns (same brief): %d after_done=%d overlap=%d top=%s" % (
                 p["reruns"]["total"], p["reruns"]["after_done"], p["reruns"]["overlap"],
                 p["reruns"]["top"]),
             "- active locks (*.json): %d" % p["locks"], ""]
    return "\n".join(rows)


def write_pulse(out_dir, now, md):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, "PULSE_%s.md" % now.strftime("%Y%m%d-%H%M"))
    path, i = base, 1
    while os.path.exists(path):
        i += 1
        path = base[:-3] + "-%d.md" % i
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Devin dispatch fleet pulse")
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--runs-dir", default=DEFAULT_RUNS)
    ap.add_argument("--locks-dir", default=DEFAULT_LOCKS)
    ap.add_argument("--out-dir", default=DEFAULT_OUT)
    ap.add_argument("--now", default=None, help="ISO 'Y-M-D H:M:S' (tests only)")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)

    now = dt.datetime.strptime(a.now, "%Y-%m-%d %H:%M:%S") if a.now else dt.datetime.now()
    since = now - dt.timedelta(hours=a.hours)
    locks = len(glob.glob(os.path.join(a.locks_dir, "*.json"))) if os.path.isdir(a.locks_dir) else 0
    runs = scan_runs(a.runs_dir, since, now)
    p = compute(runs, now, a.hours, locks)
    if not a.no_write:
        path = write_pulse(a.out_dir, now, render_md(p))
        p["pulse_file"] = path
    print(json.dumps(p, ensure_ascii=False, default=str) if a.json else render_text(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
