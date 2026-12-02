#!/usr/bin/env python3
"""fleet_orchestrator_watcher.py - unified watcher for the 11-role Devin fleet.

Tracks PASTE_DEVIN_role1..role11 briefs (Downloads) against devin-dispatch
runs (C:\\Users\\nninn\\grokbot-tools\\devin-dispatch\\runs\\<ts>_PASTE_DEVIN_
role<N>-<slug>_<hash>\\) and writes one aggregate state file:

    data/agent-handoff/FLEET_WATCHER_STATE.json

State per role: QUEUED (brief exists, no run) | RUNNING (run, no verdict) |
FINALIZING (exit recorded, verdict pending) | DONE / VERIFIED (pass verdict;
VERIFIED = verdict pass + run.json exitCode==0) | raw terminal verdict
(PARTIAL*, FAILED, BLOCKED, EXITED_UNVERIFIED, TIMEOUT*, RATE_LIMITED, ...) |
MISSING (no brief).

Propagation (--propagate): memsync note every call (kind DONE on fleet PASS,
else INFO; deduped on unchanged signature), plus one chan.py channel line when
the fleet first reaches PASS (final PASS propagation for Grok/Telegram relay).

Usage:
  python -B scripts/fleet_orchestrator_watcher.py --summary
  python -B scripts/fleet_orchestrator_watcher.py --watch --interval 60 --timeout 7200
  python -B scripts/fleet_orchestrator_watcher.py --summary --propagate
  python -B scripts/fleet_orchestrator_watcher.py --json
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RUNS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
DEFAULT_BRIEFS = os.path.join(os.path.expanduser("~"), "Downloads")
DEFAULT_STATE = os.path.join(REPO_ROOT, "data", "agent-handoff",
                             "FLEET_WATCHER_STATE.json")
MEMSYNC = os.path.join(REPO_ROOT, "scripts", "memsync.py")
CHAN = r"C:\Users\nninn\grokbot-tools\channel\chan.py"

ROLE_RE = re.compile(r"^PASTE_DEVIN_role(\d+)[-_](.*)_(\d{8})\.txt$", re.I)
RUN_RE = re.compile(r"^(?:dispatch-)?(\d{8})-(\d{6})_PASTE_DEVIN_role(\d+)-", re.I)
PASS_VERDICTS = {"DONE", "CHANNEL_DONE"}
KST = dt.timezone(dt.timedelta(hours=9))


def _now():
    return dt.datetime.now(KST)


def _read(path, limit=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit) if limit else f.read()
    except OSError:
        return None


def _read_json(path):
    raw = _read(path)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QLI
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    except (AttributeError, OSError):
        return None


def discover_briefs(briefs_dir, date, n_roles):
    roles = {}
    try:
        names = os.listdir(briefs_dir)
    except OSError:
        names = []
    for name in names:
        m = ROLE_RE.match(name)
        if not m or m.group(3) != date:
            continue
        n = int(m.group(1))
        if 1 <= n <= n_roles:
            roles[n] = {"brief": os.path.join(briefs_dir, name),
                        "brief_name": name, "slug": m.group(2)}
    return roles


def _verdict_of(run_dir):
    for cand in (os.path.join(run_dir, "verdict.txt"),
                 os.path.join(run_dir, "runner-output", "verdict.txt")):
        if os.path.isfile(cand):
            v = (_read(cand) or "").strip()
            return v.split()[0].upper() if v else "EMPTY"
    return None


def _role_runs(runs_dir):
    """role number -> [run dirs], newest timestamp first."""
    out = {}
    try:
        names = os.listdir(runs_dir)
    except OSError:
        return out
    for name in names:
        m = RUN_RE.match(name)
        p = os.path.join(runs_dir, name)
        if not m or not os.path.isdir(p):
            continue
        out.setdefault(int(m.group(3)), []).append(
            (m.group(1) + m.group(2), name, p))
    for runs in out.values():
        runs.sort(reverse=True)
    return out


def classify(role_n, briefs, role_runs):
    b = briefs.get(role_n)
    entry = {"role": role_n, "state": "MISSING", "verdict": None,
             "attempts": 0, "accepted": False}
    if b is None:
        return entry
    entry.update(brief=b["brief_name"], slug=b["slug"],
                 state="QUEUED", brief_exists=True)
    try:
        entry["queued_since"] = dt.datetime.fromtimestamp(
            os.path.getmtime(b["brief"]), KST).isoformat(timespec="seconds")
    except OSError:
        pass
    runs = role_runs.get(role_n) or []
    if not runs:
        return entry
    entry["attempts"] = len(runs)
    ts, name, run_dir = runs[0]
    run_json = _read_json(os.path.join(run_dir, "runner-output", "run.json"))
    meta = _read_json(os.path.join(run_dir, "meta.json"))
    verdict = _verdict_of(run_dir)
    exit_code = run_json.get("exitCode")
    if exit_code is None:
        ec = (_read(os.path.join(run_dir, "exit_code.txt")) or "").strip()
        exit_code = int(ec) if ec.lstrip("-").isdigit() else None
    pid = run_json.get("pid") or meta.get("pid")
    entry.update(state="RUNNING", verdict=verdict, run_dir=name,
                 run_dir_path=run_dir, run_ts=ts,
                 started_at=meta.get("startedAt") or run_json.get("startedAt"),
                 pid=pid, pid_alive=_pid_alive(pid), exit_code=exit_code,
                 run_status=run_json.get("status"))
    if verdict is None:
        if exit_code is not None or run_json.get("status") not in (None, "running"):
            entry["state"] = "FINALIZING"
        return entry
    entry["exit_code"] = exit_code
    if verdict in PASS_VERDICTS:
        entry["accepted"] = True
        entry["state"] = "VERIFIED" if exit_code == 0 else "DONE"
    else:
        entry["state"] = verdict
    return entry


def aggregate(roles):
    counts = {}
    for r in roles:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    passed = sum(1 for r in roles if r["state"] in ("DONE", "VERIFIED"))
    terminal = sum(1 for r in roles if r["verdict"] is not None)
    total = len(roles)
    if passed == total and total:
        verdict = "PASS"
    elif terminal == total and total:
        verdict = "FAIL"
    else:
        verdict = "IN_PROGRESS"
    return {"size": total, "verdict": verdict,
            "completion_pct": round(100.0 * passed / total, 1) if total else 0.0,
            "pass": passed, "verified": counts.get("VERIFIED", 0),
            "done": counts.get("DONE", 0), "running": counts.get("RUNNING", 0),
            "finalizing": counts.get("FINALIZING", 0),
            "queued": counts.get("QUEUED", 0), "missing": counts.get("MISSING", 0),
            "terminal": terminal, "states": counts}


def scan(a):
    briefs = discover_briefs(a.briefs_dir, a.date, a.roles)
    role_runs = _role_runs(a.runs_dir)
    roles = [classify(n, briefs, role_runs) for n in range(1, a.roles + 1)]
    state = {"tool": "fleet_orchestrator_watcher",
             "generated_at": _now().isoformat(timespec="seconds"),
             "fleet": aggregate(roles),
             "roles": {"role%d" % r["role"]: r for r in roles}}
    if os.path.isfile(a.state):
        prev = _read_json(a.state)
        if isinstance(prev.get("propagation"), dict):
            state["propagation"] = prev["propagation"]
    return state


def write_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def _sig(state):
    return "|".join("%s:%s" % (k, v["state"])
                    for k, v in sorted(state["roles"].items()))


def _prop_text(state):
    f = state["fleet"]
    return ("fleet-11 unified watcher: %s %d/11 pass (VERIFIED %d, DONE %d, "
            "RUNNING %d, QUEUED %d) pct=%.1f | state "
            "data/agent-handoff/FLEET_WATCHER_STATE.json" % (
                f["verdict"], f["pass"], f["verified"], f["done"],
                f["running"], f["queued"], f["completion_pct"]))[:280]


def propagate(state, a):
    """memsync note every call (deduped); channel line on first PASS."""
    prop = state.setdefault("propagation", {})
    sig = _sig(state)
    verdict = state["fleet"]["verdict"]
    text = _prop_text(state)
    out = {"signature": sig, "verdict": verdict}
    if prop.get("last_signature") == sig and not a.force:
        out["skipped"] = "unchanged_signature"
        return out
    kind = "DONE" if verdict == "PASS" else "INFO"
    try:
        p = subprocess.run([sys.executable, "-B", MEMSYNC, "note",
                            "--agent", "devin", "--kind", kind,
                            "--text", text],
                           cwd=REPO_ROOT, capture_output=True, text=True,
                           timeout=30)
        out["memsync"] = {"exit": p.returncode,
                          "out": (p.stdout or p.stderr).strip()[:200]}
    except (OSError, subprocess.TimeoutExpired) as e:
        out["memsync"] = {"exit": -1, "out": str(e)[:200]}
    if verdict == "PASS" and prop.get("pass_channel_at") is None \
            and os.path.isfile(CHAN):
        try:
            p = subprocess.run([sys.executable, CHAN, "append",
                                "--from", "devin", "--to", "grok",
                                "--kind", "DONE", "--item", text,
                                "--files", "scripts/fleet_orchestrator_watcher.py",
                                "--evidence",
                                "data/agent-handoff/FLEET_WATCHER_STATE.json"],
                               cwd=REPO_ROOT, capture_output=True, text=True,
                               timeout=30)
            out["channel"] = {"exit": p.returncode,
                              "out": (p.stdout or p.stderr).strip()[:200]}
            if p.returncode == 0:
                prop["pass_channel_at"] = _now().isoformat(timespec="seconds")
        except (OSError, subprocess.TimeoutExpired) as e:
            out["channel"] = {"exit": -1, "out": str(e)[:200]}
    prop["last_signature"] = sig
    prop["last_at"] = _now().isoformat(timespec="seconds")
    prop["last_result"] = out
    return out


def render_summary(state):
    f = state["fleet"]
    lines = ["fleet-11 watcher  %s  verdict=%s  pass=%d/11 (%.1f%%)" % (
                 state["generated_at"], f["verdict"], f["pass"],
                 f["completion_pct"]),
             "states: %s" % (f["states"],)]
    for k in sorted(state["roles"], key=lambda x: int(x[4:])):
        r = state["roles"][k]
        detail = r.get("verdict") or r.get("run_dir") or r.get("brief_name") or "-"
        lines.append("  %-7s %-18s %s" % (k, r["state"], detail))
    return "\n".join(lines)


def one_pass(a):
    state = scan(a)
    if not a.no_write:
        write_state(a.state, state)
    if a.propagate:
        propagate(state, a)
        if not a.no_write:
            write_state(a.state, state)
    return state


def main(argv=None):
    ap = argparse.ArgumentParser(description="Unified Devin-11 fleet watcher")
    ap.add_argument("--summary", action="store_true",
                    help="scan once, write state JSON, print summary")
    ap.add_argument("--json", action="store_true",
                    help="print state JSON to stdout")
    ap.add_argument("--watch", action="store_true",
                    help="loop until all roles terminal or --timeout")
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--timeout", type=float, default=7200.0)
    ap.add_argument("--propagate", action="store_true",
                    help="memsync note (and channel line on fleet PASS)")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--roles", type=int, default=11)
    ap.add_argument("--date", default=_now().strftime("%Y%m%d"))
    ap.add_argument("--runs-dir", default=DEFAULT_RUNS)
    ap.add_argument("--briefs-dir", default=DEFAULT_BRIEFS)
    ap.add_argument("--state", default=DEFAULT_STATE)
    a = ap.parse_args(argv)

    try:
        if a.watch:
            import time
            deadline = time.monotonic() + a.timeout
            state = None
            while True:
                state = one_pass(a)
                fv = state["fleet"]["verdict"]
                if fv in ("PASS", "FAIL") or time.monotonic() >= deadline:
                    break
                time.sleep(max(5.0, a.interval))
            if state["fleet"]["verdict"] == "PASS" and not a.propagate:
                propagate(state, a)  # final PASS always propagates once
                if not a.no_write:
                    write_state(a.state, state)
        else:
            state = one_pass(a)
    except OSError as e:
        print("STATUS: FAILED  (%s)" % e)
        return 1

    if a.json:
        print(json.dumps(state, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_summary(state))
        print("FLEET: %s" % state["fleet"]["verdict"])
        print("STATUS: DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
