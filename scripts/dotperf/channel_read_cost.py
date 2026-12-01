#!/usr/bin/env python3
# channel_read_cost.py — DOT/Codex channel read-cost meter (dotperf 10/12)
#
# Purpose: quantify how many times and how many bytes DOT reads the shared
# channel file (GROK_DOT_CHANNEL.md, ~1.38MB) inside rollout sessions, and how
# much of that was already bounded (chan.py tail) vs whole-file reads. Output
# feeds docs/kb/2026-11-04-dot-channel-cost.md (baseline + expected savings).
#
# Inputs (all read-only):
#   ~/.codex/sessions/**/rollout-*.jsonl   CommandExecution items + tool outputs
#   --channel <path>                     live channel file (size stat only)
#   --probe-tail N                       run `chan.py tail --max N` once to get
#                                        the real byte cost of a bounded read
#
# Usage:
#   python -B scripts/dotperf/channel_read_cost.py --selftest          hermetic
#   python -B scripts/dotperf/channel_read_cost.py --json --out r.json  real scan
import argparse, json, os, re, subprocess, sys

CODEX_SESSIONS = os.path.expanduser(r"~\.codex\sessions")
DEFAULT_CHANNEL = os.path.expanduser(r"~\Downloads\GROK_DOT_CHANNEL.md")
DEFAULT_CHAN = r"C:\Users\nninn\grokbot-tools\channel\chan.py"
SCHEMA = "dotperf-chanload-v1"

CHANNEL_MARKERS = ("GROK_DOT_CHANNEL", "chan.py")
RELATED_MARKERS = ("GROK_INBOX_FOR_DOT", "DOT_OUTBOX")  # context only, not costed
RE_CHANLINE = re.compile(r"\[20\d\d-\d\d-\d\d \d\d:\d\d KST\] \S+ ?-> ?\S+")


def classify(cmd_text):
    """Classify one command/argument blob touching the channel.

    Order matters: tail/append are checked before generic read patterns so a
    Get-Content inside a tail command is not double counted.
    """
    t = cmd_text.lower()
    if "chan.py" in t:
        m = re.search(r"chan\.py[\"']?\s+(\w[\w-]*)", t)
        sub = m.group(1) if m else ""
        if sub == "tail":
            return "tail_read"
        if sub == "append":
            return "write"
        if sub in ("glue-check", "rotate"):
            return "util"
    if re.search(r"add-content|out-file\s+-append|>>\s", t):
        return "write"
    if re.search(r"-totalcount\s+\d|-tail\s+\d|-last\s+\d|-first\s+\d|"
                 r"select-object\s+-last|select-object\s+-first|"
                 r"get-content[^|;]*-tail\b", t):
        return "bounded_read"
    if re.search(r"get-content|select-string|\btype\b|\bcat\b|readalltext|"
                 r"read_text|\.read\(|open\(", t):
        return "full_read"
    return "mention"


def _out_bytes(item):
    out = item.get("aggregated_output") or ""
    if isinstance(out, list):
        out = "".join(str(x) for x in out)
    return len(str(out).encode("utf-8"))


def scan_rollout(path, per_file):
    """Walk one rollout jsonl; record channel-touching events."""
    pending = {}  # call_id -> event dict for *_call style tools
    for line in open(path, encoding="utf-8", errors="replace"):
        hit = next((m for m in CHANNEL_MARKERS + RELATED_MARKERS if m in line), None)
        chanlines = RE_CHANLINE.findall(line) if "KST]" in line else []
        if not hit and not chanlines:
            # output items for a pending channel call carry no marker themselves
            if not (pending and "call_output" in line):
                continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        pl = d.get("payload") or {}
        it = pl.get("item") or {}
        ts = d.get("timestamp") or pl.get("timestamp") or ""

        def _rel(text):
            return any(m in text for m in RELATED_MARKERS) and not any(
                m in text for m in CHANNEL_MARKERS)

        handled = False
        if pl.get("type") in ("item_completed", "item_started") and \
                it.get("type") == "CommandExecution":
            handled = True
            if pl.get("type") == "item_completed":
                cmd = " ".join(str(c) for c in it.get("command") or [])
                if any(m in cmd for m in CHANNEL_MARKERS + RELATED_MARKERS):
                    cls = "related_ref" if _rel(cmd) else classify(cmd)
                    ev = {"cls": cls, "bytes": _out_bytes(it), "ts": ts,
                          "src": os.path.basename(path)}
                    per_file.setdefault(ev["src"], []).append(ev)
                elif chanlines:
                    # command did not name the channel but its output carried
                    # channel lines (e.g. file that embeds channel content)
                    ev = {"cls": "prompt_inject", "occ": len(chanlines),
                          "bytes": _out_bytes(it), "ts": ts,
                          "src": os.path.basename(path)}
                    per_file.setdefault(ev["src"], []).append(ev)
        elif pl.get("type") in ("function_call", "local_shell_call",
                                "custom_tool_call"):
            args = pl.get("arguments") or pl.get("input") or ""
            if not isinstance(args, str):
                args = json.dumps(args, ensure_ascii=False)
            if any(m in args for m in CHANNEL_MARKERS + RELATED_MARKERS):
                handled = True
                cls = "related_ref" if _rel(args) else classify(args)
                cid = pl.get("call_id") or pl.get("id")
                pending[cid] = {"cls": cls, "bytes": 0, "ts": ts,
                                "src": os.path.basename(path)}
        elif pl.get("type") in ("function_call_output",
                                "custom_tool_call_output",
                                "local_shell_call_output"):
            cid = pl.get("call_id") or pl.get("id")
            if cid in pending:
                handled = True
                body = pl.get("output") or ""
                if isinstance(body, list):
                    body = "".join(str(x.get("text", x)) for x in body)
                pending[cid]["bytes"] = len(str(body).encode("utf-8"))
        if not handled and chanlines:
            # channel content pasted into a prompt/brief/message or returned
            # by a tool the scanner did not tie to a channel call — the way
            # channel bytes reach DOT context when no file read happens.
            # bytes = enclosing jsonl line size (upper bound on prompt bytes).
            ev = {"cls": "prompt_inject", "bytes": len(line.encode("utf-8")),
                  "occ": len(chanlines), "ts": ts,
                  "src": os.path.basename(path)}
            per_file.setdefault(ev["src"], []).append(ev)
    for ev in pending.values():
        per_file.setdefault(ev["src"], []).append(ev)


def summarize(per_file):
    classes = ["full_read", "bounded_read", "tail_read", "util",
               "write", "mention", "related_ref", "prompt_inject"]
    agg = {c: {"n": 0, "bytes": 0, "occ": 0} for c in classes}
    for evs in per_file.values():
        for e in evs:
            agg[e["cls"]]["n"] += 1
            agg[e["cls"]]["bytes"] += e["bytes"]
            agg[e["cls"]]["occ"] += e.get("occ", 0)
    total_bytes = sum(v["bytes"] for c, v in agg.items()
                      if c not in ("write", "mention", "related_ref"))
    read_events = sum(agg[c]["n"] for c in
                      ("full_read", "bounded_read", "tail_read", "util",
                       "prompt_inject"))
    return {"classes": agg, "read_events": read_events,
            "read_bytes_in_context": total_bytes}


def probe_tail(chan_py, channel, maxn):
    """Real byte cost of one bounded read: `chan.py tail --max N`."""
    try:
        r = subprocess.run(
            [sys.executable, "-B", chan_py, "tail", "--max", str(maxn),
             "--channel", channel],
            capture_output=True, timeout=30)
        return {"cmd_exit": r.returncode,
                "tail_max": maxn, "stdout_bytes": len(r.stdout),
                "stderr_bytes": len(r.stderr)}
    except Exception as e:
        return {"cmd_exit": -1, "error": str(e)[:120], "tail_max": maxn}


def run(sessions, channel, since=None, tail_probe=None, chan_py=DEFAULT_CHAN):
    per_file = {}
    n_files = 0
    for r, _, fs in os.walk(sessions):
        for f in sorted(fs):
            if not f.endswith(".jsonl"):
                continue
            if since and f[8:18] < since:  # rollout-YYYY-MM-DDT...
                continue
            n_files += 1
            scan_rollout(os.path.join(r, f), per_file)
    res = summarize(per_file)
    res.update(schema=SCHEMA, sessions=sessions, files_scanned=n_files,
               channel=channel)
    try:
        res["channel_file_bytes"] = os.path.getsize(channel)
    except OSError:
        res["channel_file_bytes"] = None
    if tail_probe:
        res["tail_probe"] = probe_tail(chan_py, channel, tail_probe)
        tp = res["tail_probe"].get("stdout_bytes")
        fr = res["classes"]["full_read"]
        if tp and fr["n"]:
            after = (res["read_bytes_in_context"] - fr["bytes"]
                     + fr["n"] * tp)
            res["estimate"] = {
                "if_full_reads_use_tail_max": tail_probe,
                "before_bytes": res["read_bytes_in_context"],
                "after_bytes": after,
                "saved_bytes": res["read_bytes_in_context"] - after,
                "saved_pct": round(
                    100.0 * (res["read_bytes_in_context"] - after)
                    / res["read_bytes_in_context"], 1)
                    if res["read_bytes_in_context"] else 0.0}
    return res


def selftest():
    """Hermetic: synthetic rollout in tmp dir; zero ~/.codex access."""
    import tempfile
    tmp = tempfile.mkdtemp()
    sub = os.path.join(tmp, "2026", "11", "01")
    os.makedirs(sub)
    ch = os.path.join(tmp, "GROK_DOT_CHANNEL.md")
    with open(ch, "w", encoding="utf-8") as f:
        f.write("x" * 5000)

    def exec_ev(cmd, out):
        return {"type": "event_msg", "timestamp": "2026-11-01T01:00:00Z",
                "payload": {"type": "item_completed", "item": {
                    "type": "CommandExecution", "command": [
                        "powershell.exe", "-Command", cmd],
                    "aggregated_output": out, "exit_code": 0,
                    "status": "completed"}}}

    lines = [
        exec_ev("Get-Content -LiteralPath 'C:\\Users\\nninn\\Downloads\\"
                "GROK_DOT_CHANNEL.md'", "B" * 1383344),
        exec_ev("python C:\\Users\\nninn\\grokbot-tools\\channel\\chan.py tail "
                "--max 100", "T" * 23000),
        exec_ev("python C:\\Users\\nninn\\grokbot-tools\\channel\\chan.py "
                "append --body \"hi\"", "appended"),
        exec_ev("Add-Content 'C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md'"
                " 'line'", "ok"),
        exec_ev("echo 'remember to append GROK_DOT_CHANNEL.md'", "remember"),
        exec_ev("Get-Content 'C:\\Users\\nninn\\Downloads\\"
                "GROK_INBOX_FOR_DOT.md'", "I" * 100),
        {"type": "response_item", "payload": {
            "type": "function_call", "call_id": "c1",
            "arguments": "{\"command\": \"type GROK_DOT_CHANNEL.md\"}"}},
        {"type": "response_item", "payload": {
            "type": "function_call_output", "call_id": "c1",
            "output": "F" * 600000}},
        {"type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [
                {"type": "input_text", "text":
                 "channel says:\n[2026-11-01 12:00 KST] devin -> grok | DONE"
                 " | task | evidence: x\n[2026-11-01 12:05 KST] dot -> grok"
                 " | INFO | hi"}]}},
        {"type": "response_item", "payload": {
            "type": "message", "content": "noise without markers"}},
    ]
    rp = os.path.join(sub, "rollout-2026-11-01T00-00-00-test.jsonl")
    with open(rp, "w", encoding="utf-8") as f:
        for d in lines:
            f.write(json.dumps(d) + "\n")
    res = run(tmp, ch)
    c = res["classes"]
    assert c["full_read"]["n"] == 2, c  # Get-Content + type via function_call
    assert c["full_read"]["bytes"] == 1383344 + 600000, c
    assert c["tail_read"]["n"] == 1 and c["tail_read"]["bytes"] == 23000, c
    assert c["write"]["n"] == 2, c
    assert c["mention"]["n"] == 1, c
    assert c["related_ref"]["n"] == 1 and c["related_ref"]["bytes"] == 100, c
    assert c["prompt_inject"]["n"] == 1 and c["prompt_inject"]["occ"] == 2, c
    assert res["read_events"] == 4
    assert res["read_bytes_in_context"] == \
        1383344 + 600000 + 23000 + c["prompt_inject"]["bytes"]
    assert res["channel_file_bytes"] == 5000
    print("PASS selftest: 8 channel-touch events -> 2 full_read / 1 tail / "
          "2 write / 1 mention / 1 related_ref / 1 prompt_inject(2 lines)")
    return 0


def main():
    ap = argparse.ArgumentParser(
        description="measure DOT channel read cost from rollout sessions")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--sessions", default=CODEX_SESSIONS)
    ap.add_argument("--channel", default=DEFAULT_CHANNEL)
    ap.add_argument("--chan-py", default=DEFAULT_CHAN)
    ap.add_argument("--since", default=None,
                    help="YYYY-MM-DD lower bound on rollout filename date")
    ap.add_argument("--probe-tail", type=int, default=0, metavar="N",
                    help="run `chan.py tail --max N` once for real tail bytes")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    res = run(a.sessions, a.channel, a.since, a.probe_tail, a.chan_py)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    if a.json or a.out:
        print(json.dumps(res, indent=1, ensure_ascii=False))
    else:
        for c, v in sorted(res["classes"].items()):
            print(f"{c:12s} n={v['n']:4d} bytes={v['bytes']:>12,}")
        print(f"read_events={res['read_events']} "
              f"read_bytes={res['read_bytes_in_context']:,} "
              f"channel_file={res['channel_file_bytes']:,}")
        if "estimate" in res:
            print("estimate:", json.dumps(res["estimate"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
