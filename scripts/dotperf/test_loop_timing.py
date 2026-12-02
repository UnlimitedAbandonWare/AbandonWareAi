#!/usr/bin/env python3
# test_loop_timing.py — DOT test-loop command timing + failure scanner (dotperf 6/12)
#
# Purpose: aggregate duration + failure rate per gradle/pytest/test command that
# DOT (Codex) actually ran, from read-only rollout jsonl records. Produces the
# BEFORE numbers for docs/kb/2026-11-04-dot-test-loop.md and the top-5 list of
# commands reducible to focused test runs.
#
# Input (read-only): ~/.codex/sessions/**/rollout-*.jsonl
#   response_item/custom_tool_call{name=exec}.input holds JS like
#   tools.exec_command({cmd:"..."}); the paired custom_tool_call_output text is
#   "Script completed|failed\nWall time N.N seconds\nOutput:\n{chunk json...}".
#
# Usage:
#   python -B scripts/dotperf/test_loop_timing.py --selftest      hermetic PASS/FAIL
#   python -B scripts/dotperf/test_loop_timing.py --report        markdown table
#   python -B scripts/dotperf/test_loop_timing.py --report --json --out scan.json
import argparse, datetime, json, os, re, statistics, sys

CODEX = os.path.expanduser(r"~\.codex")
SESSIONS = os.path.join(CODEX, "sessions")

# A segment counts as a test-loop run only when its VERB is a build/test
# invocation — reads, greps and ledger ops that merely name gradle/test files
# are excluded. Compound cmd lines are split on ';' and newlines first.
RE_SEG_SPLIT = re.compile(r"[;\n]+")
RE_ASSIGN_OR_HERE = re.compile(r"^\s*(?:\$[\w:.]+\s*=|@['\"]|<<)")
RE_GRADLE_RUN = re.compile(
    r"^\s*(?:&\s*)?(?:\.[\\/]|[A-Za-z]:[\\/]\S*[\\/])?gradlew(?:\.bat)?(?:\s+|$)"
    r"|^\s*gradle\s+(?:test|build|compile|clean|classes)\b", re.IGNORECASE)
RE_PYTEST_RUN = re.compile(
    r"^\s*(?:python(?:\.exe)?\s+(?:-B\s+)?(?:-m\s+)?pytest|pytest)\b",
    re.IGNORECASE)
RE_PYFILE_RUN = re.compile(
    r"^\s*python(?:\.exe)?\s+(?:-B\s+)?\S*[\\/]?test_\S*\.py\b", re.IGNORECASE)
RE_NODE_RUN = re.compile(
    r"^\s*node\s+--test\b|^\s*npm\s+(?:run\s+)?test\b", re.IGNORECASE)
# ' -- ' hands a wrapped command to a runner (run_verified_command.py,
# agent_port_lease.py start ... -- <cmd>); the tail is the real invocation.
RE_PASSTHRU = re.compile(r"\s--\s")
RE_CMD_ARG = re.compile(
    r"exec_command\(\s*\{[^{}]*?cmd\s*:\s*"
    r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)")
RE_WALL = re.compile(r"Wall time ([\d.]+) seconds")
RE_EXIT = re.compile(r'"exit_code"\s*:\s*(-?\d+)')
RE_WS = re.compile(r"\s+")
RE_VOLATILE = [
    (re.compile(r"-Pawx\.buildHostId=\S+"), "-Pawx.buildHostId=<id>"),
    (re.compile(r"--project-cache-dir\s+\S+"), "--project-cache-dir <dir>"),
    (re.compile(r"GRADLE_USER_HOME=\S+"), "GRADLE_USER_HOME=<dir>"),
]


def _unquote(js_lit):
    """cmd: JS string literal -> raw command text (best effort)."""
    if not js_lit:
        return ""
    if js_lit[0] == '"':
        try:
            return json.loads(js_lit)
        except Exception:
            return js_lit[1:-1]
    return js_lit[1:-1]


def extract_cmds(input_text):
    """All exec_command({cmd:...}) strings inside one exec input."""
    cmds = [_unquote(m.group(1)) for m in RE_CMD_ARG.finditer(input_text or "")]
    if not cmds and input_text:
        cmds = [input_text]  # fallback: whole input, flagged by caller if needed
    return [RE_WS.sub(" ", c).strip() for c in cmds if c and c.strip()]


def output_text(payload):
    t = payload.get("output")
    if isinstance(t, list):
        return "".join(x.get("text", "") for x in t if isinstance(x, dict))
    return str(t or "")


def norm_cmd(cmd):
    """Group key: run segment with volatile per-run values collapsed."""
    c = RE_WS.sub(" ", cmd).strip().replace("\\", "/")
    for rx, sub in RE_VOLATILE:
        c = rx.sub(sub, c)
    return c[:240]


def run_segments(cmd):
    """Yield (kind, segment) for each test-loop invocation inside one cmd."""
    out = []
    for seg in RE_SEG_SPLIT.split(cmd or ""):
        for piece in RE_PASSTHRU.split(seg):
            s = piece.strip()
            if not s or RE_ASSIGN_OR_HERE.match(s):
                continue
            if RE_GRADLE_RUN.match(s):
                out.append(("gradle", s))
            elif RE_PYTEST_RUN.match(s) or RE_PYFILE_RUN.match(s):
                out.append(("pytest", s))
            elif RE_NODE_RUN.match(s):
                out.append(("node-test", s))
    return out


def scan_rollouts(root=SESSIONS, since_ts=0.0):
    """Parse rollout jsonl -> (per-command stats, run list). Read-only."""
    calls, outs = {}, {}
    for dp, _, fs in os.walk(root):
        for f in sorted(fs):
            if not f.endswith(".jsonl"):
                continue
            path = os.path.join(dp, f)
            if since_ts and os.path.getmtime(path) < since_ts:
                continue
            for line in open(path, encoding="utf-8", errors="replace"):
                if "tool_call" not in line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                pl = r.get("payload")
                if not isinstance(pl, dict):
                    continue
                pt = pl.get("type")
                if pt == "custom_tool_call" and pl.get("name") == "exec":
                    calls[pl.get("call_id")] = (
                        r.get("timestamp"), pl.get("input", ""),
                        os.path.basename(f))
                elif pt == "custom_tool_call_output":
                    outs[pl.get("call_id")] = (r.get("timestamp"),
                                               output_text(pl))
    runs = []
    for cid, (cts, inp, src) in calls.items():
        segs = []
        for c in extract_cmds(inp):
            segs.extend(run_segments(c))
        if not segs:
            continue
        ots, otxt = outs.get(cid, (None, ""))
        wm = RE_WALL.search(otxt)
        exits = [int(x) for x in RE_EXIT.findall(otxt)]
        runs.append({
            "call_id": cid, "ts": cts, "source": src,
            "segs": segs,
            "wall_s": float(wm.group(1)) if wm else None,
            "status": (otxt.split("\n", 1)[0].strip() if otxt else "no-output"),
            "exit_max": max(exits) if exits else (0 if otxt.startswith(
                "Script completed") else None),
        })
    agg = {}
    for r in runs:
        failed = (r["status"] != "Script completed"
                  or (r["exit_max"] or 0) != 0)
        for kind, seg in r["segs"]:
            k = norm_cmd(seg)
            a = agg.setdefault(k, {"kind": kind, "n": 0, "fail": 0,
                                   "wall": [], "examples": set()})
            a["n"] += 1
            if r["wall_s"] is not None:
                a["wall"].append(r["wall_s"])
            if failed:
                a["fail"] += 1
            a["examples"].add(r["source"])
    return runs, agg


def _med(v):
    return round(statistics.median(v), 1) if v else None


def report(root=SESSIONS, since_ts=0.0, top=5):
    runs, agg = scan_rollouts(root, since_ts)
    rows = []
    for k, a in agg.items():
        tot = round(sum(a["wall"]), 1)
        rows.append({"cmd": k, "kind": a["kind"], "runs": a["n"],
                     "fail": a["fail"], "wall_total_s": tot,
                     "wall_med_s": _med(a["wall"]),
                     "wall_max_s": round(max(a["wall"]), 1) if a["wall"] else None})
    rows.sort(key=lambda r: -r["wall_total_s"])
    return {"schema": "dotperf-testloop-v1", "runs": len(runs),
            "commands": len(rows), "top": rows[:top], "all": rows}


def fmt_md(rep):
    L = ["| command (normalized) | kind | runs | fail | wall_total_s | wall_med_s | wall_max_s |",
         "|---|---|---|---|---|---|---|"]
    for r in rep["all"]:
        c = r["cmd"].replace("|", "\\|")
        L.append(f"| {c} | {r['kind']} | {r['runs']} | {r['fail']} "
                 f"| {r['wall_total_s']} | {r['wall_med_s']} | {r['wall_max_s']} |")
    return "\n".join(L)


def selftest():
    """Hermetic: synthetic rollout fixture in temp dir; no ~/.codex access."""
    import tempfile
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, "rollout-x.jsonl")

    def call(cid, cmd, ts):
        return json.dumps({"timestamp": ts, "type": "response_item",
                           "payload": {"type": "custom_tool_call", "name": "exec",
                                       "call_id": cid,
                                       "input": f'text(await tools.exec_command({{cmd:{json.dumps(cmd)}}}))'}})

    def out(cid, status, wall, code, ts):
        body = (f"{status}\nWall time {wall} seconds\nOutput:\n"
                f'{{"chunk_id":"c1","wall_time_seconds":{wall},"exit_code":{code},"output":"..."}}')
        return json.dumps({"timestamp": ts, "type": "response_item",
                           "payload": {"type": "custom_tool_call_output",
                                       "call_id": cid,
                                       "output": [{"type": "input_text",
                                                   "text": body}]}})

    recs = [
        call("a", ".\\gradlew.bat test", 1000),
        out("a", "Script completed", 612.4, 0, 1612),
        call("b", "$env:AWX='1'; Get-Content build.gradle.kts; "
                  ".\\gradlew.bat test --tests FooTest", 2000),
        out("b", "Script completed", 95.1, 0, 2095),
        call("c", ".\\gradlew.bat test", 3000),
        out("c", "Script failed", 700.0, 1, 3700),
        call("d", "python -B scripts/dotperf/test_dot_scorer.py", 4000),
        out("d", "Script completed", 12.0, 0, 4012),
        call("e", "Get-Content README.md", 5000),   # non-test: must be skipped
        out("e", "Script completed", 1.0, 0, 5001),
        # gradle named in args but not the verb -> skipped
        call("f", "rg -n 'sourceSets' build.gradle.kts; "
                  "python -B scripts/work_journal.py open --task x", 6000),
        out("f", "Script completed", 0.5, 0, 6001),
        # wrapped run: real gradle follows the ' -- ' separator
        call("g", "python -B scripts/run_verified_command.py --output x "
                  "--source y -- gradlew.bat --no-daemon test --tests Bar",
             7000),
        out("g", "Script completed", 120.0, 0, 7120),
        call("h", "node --test src/test/js/x.test.cjs", 8000),
        out("h", "Script completed", 4.2, 0, 8004),
    ]
    open(p, "w", encoding="utf-8").write("\n".join(recs) + "\n")

    runs, agg = scan_rollouts(tmp)
    assert len(runs) == 6, runs
    gradle = {k: a for k, a in agg.items() if a["kind"] == "gradle"}
    assert len(gradle) == 3, gradle
    full = next(a for k, a in gradle.items() if "--tests" not in k)
    assert full["n"] == 2 and full["fail"] == 1 and full["wall"] == [612.4, 700.0]
    focused = next(a for k, a in gradle.items() if "--tests" in k)
    assert focused["n"] == 1 and focused["fail"] == 0
    wrapped = next(a for k, a in gradle.items() if k.startswith("gradlew.bat"))
    assert wrapped["n"] == 1 and wrapped["wall"] == [120.0]
    py = next(a for k, a in agg.items() if "test_dot_scorer" in k)
    assert py["kind"] == "pytest" and py["n"] == 1
    nd = next(a for k, a in agg.items() if k.startswith("node --test"))
    assert nd["kind"] == "node-test" and nd["n"] == 1
    assert not any("work_journal" in k or "rg -n" in k for k in agg), agg.keys()
    rep = report(tmp)
    assert rep["runs"] == 6 and rep["commands"] == 5
    assert rep["top"][0]["cmd"].startswith("./gradlew.bat test")
    print("PASS selftest: 8 calls -> 6 test runs, 5 cmds, fail split ok")
    return 0


def _epoch(s):
    return datetime.datetime.fromisoformat(s).timestamp()


def main():
    ap = argparse.ArgumentParser(description="DOT test-loop command timing scan")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--sessions", default=SESSIONS)
    ap.add_argument("--since", default=None, help="YYYY-MM-DD, file mtime filter")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.report or a.json or a.out:
        rep = report(a.sessions, _epoch(a.since) if a.since else 0.0, a.top)
        txt = json.dumps(rep, indent=1, ensure_ascii=False) if a.json else fmt_md(rep)
        if a.out:
            open(a.out, "w", encoding="utf-8").write(txt + "\n")
        print(txt)
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
