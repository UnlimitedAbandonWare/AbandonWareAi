#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""devin.md 큐 정리 도구: 이미 실행된 '- [ ]' PASTE_DEVIN 줄을 자동 [x] 처리.

판정 근거는 devin-dispatch runs 폴더 이름((dispatch-)?YYYYMMDD-HHMMSS_<brief>_<sha8>).
기본은 dry-run(파일을 건드리지 않음). --apply 때만 .bak-qcompact-<ts> 백업 후 쓰기.
brief 파일이 inbox(Downloads)에 없으면 'auto: brief-missing'으로 닫고,
헤더 12줄 안에 RERUN-OK가 있으면 재실행 대상이라 open 유지.
"""
import argparse
import datetime
import re
import shutil
from pathlib import Path

DEFAULT_QUEUE = r"data\agent-queue\devin.md"
DEFAULT_RUNS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
DEFAULT_INBOX = r"C:\Users\nninn\Downloads"

OPEN_LINE_RE = re.compile(r"^- \[ \]")
BRIEF_RE = re.compile(r"^- \[ \].*?(PASTE_DEVIN_[^\s|]+\.txt)")
RUN_DIR_RE = re.compile(r"^(?:dispatch-)?\d{8}-\d{6}_(.+)_[0-9a-f]{8}$")
HEADER_LINES = 12
MARK_ACTIONS = ("ran", "missing-brief")


def scan_runs(runs_dir):
    """runs 폴더 -> {brief basename(lower): 가장 최근 run dir 이름}."""
    ran = {}
    try:
        for d in Path(runs_dir).iterdir():
            m = RUN_DIR_RE.match(d.name)
            if m:
                key = m.group(1).lower()
                if key not in ran or d.name > ran[key]:
                    ran[key] = d.name
    except OSError:
        pass
    return ran


def _brief_header(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[:HEADER_LINES])
    except OSError:
        return ""


class Plan:
    def __init__(self, queue, raw, newline, items, counts):
        self.queue = queue
        self.raw = raw
        self.newline = newline
        self.items = items  # [{idx, brief, action, run_dir}]
        self.counts = counts


def scan_queue(queue, runs_dir, inbox):
    """큐 파일을 읽어 open 줄을 분류한 Plan을 돌려준다(쓰기 없음)."""
    queue = Path(queue)
    inbox = Path(inbox)
    raw = queue.read_bytes()
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    lines = raw.split(newline)
    ran = scan_runs(runs_dir)
    counts = {"open": 0, "brief": 0, "ran": 0, "missing-brief": 0,
              "rerun-ok": 0, "pending": 0}
    items = []
    for i, lb in enumerate(lines):
        s = lb.decode("utf-8", "replace")
        if not OPEN_LINE_RE.match(s):
            continue
        counts["open"] += 1
        m = BRIEF_RE.match(s)
        if not m:
            continue
        counts["brief"] += 1
        brief = m.group(1)
        base = brief[:-4].lower()
        if not (inbox / brief).exists():
            action, run_dir = "missing-brief", None
        elif base in ran:
            if "RERUN-OK" in _brief_header(inbox / brief):
                action, run_dir = "rerun-ok", ran[base]
            else:
                action, run_dir = "ran", ran[base]
        else:
            action, run_dir = "pending", None
        counts[action] += 1
        items.append({"idx": i, "brief": brief, "action": action,
                      "run_dir": run_dir})
    return Plan(queue, raw, newline, items, counts)


def apply_plan(plan):
    """Plan을 실제로 반영. 쓰기 직전 bytes가 읽은 것과 다르면 abort."""
    marks = [it for it in plan.items if it["action"] in MARK_ACTIONS]
    if not marks:
        return {"applied": 0, "aborted": False, "backup": None}
    try:
        current = plan.queue.read_bytes()
    except OSError:
        return {"applied": 0, "aborted": True, "backup": None}
    if current != plan.raw:
        return {"applied": 0, "aborted": True, "backup": None}
    lines = plan.raw.split(plan.newline)
    for it in marks:
        if it["action"] == "ran":
            tag = " | auto: ran " + it["run_dir"]
        else:
            tag = " | auto: brief-missing"
        lines[it["idx"]] = (lines[it["idx"]].replace(b"- [ ]", b"- [x]", 1)
                            + tag.encode("utf-8"))
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = str(plan.queue) + ".bak-qcompact-" + ts
    shutil.copy2(plan.queue, backup)
    plan.queue.write_bytes(plan.newline.join(lines))
    return {"applied": len(marks), "aborted": False, "backup": backup}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="devin.md의 실행 완료 open 줄을 [x]로 정리(기본 dry-run)")
    ap.add_argument("--queue", default=DEFAULT_QUEUE)
    ap.add_argument("--runs", default=DEFAULT_RUNS)
    ap.add_argument("--inbox", default=DEFAULT_INBOX)
    ap.add_argument("--apply", action="store_true",
                    help="실제로 파일을 고친다(기본 dry-run)")
    args = ap.parse_args(argv)
    try:
        plan = scan_queue(args.queue, args.runs, args.inbox)
    except OSError as e:
        print("queue unreadable:", e)
        return 2
    c = plan.counts
    print("queue :", plan.queue)
    print("open  :", c["open"], "(PASTE_DEVIN ref:", c["brief"], ")")
    print("  ran           :", c["ran"], "-> [x] | auto: ran <run dir>")
    print("  missing-brief :", c["missing-brief"],
          "-> [x] | auto: brief-missing")
    print("  rerun-ok      :", c["rerun-ok"], "(kept open)")
    print("  pending       :", c["pending"], "(kept open)")
    for it in plan.items:
        if it["action"] in MARK_ACTIONS:
            print("    line {}: {} -> {} {}".format(
                it["idx"] + 1, it["brief"], it["action"], it["run_dir"] or ""))
    if not args.apply:
        print("dry-run (no write). use --apply to mark.")
        return 0
    res = apply_plan(plan)
    if res["aborted"]:
        print("ABORT: queue changed during run, nothing written")
        return 3
    print("applied:", res["applied"], "backup:", res["backup"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
