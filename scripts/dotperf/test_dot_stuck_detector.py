#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dot_stuck_detector 단위 테스트 — fixture는 tempdir 생성, 실제 ~/.codex 미사용.
실행: python -B scripts/dotperf/test_dot_stuck_detector.py → PASS / exit 0."""
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dot_stuck_detector as dd  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok  %s" % name)
    else:
        print("NG  %s  %s" % (name, detail))
        FAILS.append(name)


def rec(ts, rtype, ptype, **kw):
    p = {"type": ptype}
    p.update(kw)
    return {"timestamp": ts, "type": rtype, "payload": p}


def fcall(ts, cmd, name="shell"):
    return rec(ts, "response_item", "function_call",
               name=name, arguments=json.dumps({"command": cmd}))


def fout(ts, text="ok"):
    return rec(ts, "response_item", "function_call_output", output=text)


ROWS = [
    rec("2026-10-25T00:00:00Z", "session_meta", "session_meta", id="s1"),
    rec("2026-10-25T00:00:01Z", "event_msg", "task_started", turn_id="t1"),
    fcall("2026-10-25T00:01:00Z", "git status"),          # repeat run A x3
    fcall("2026-10-25T00:01:30Z", "git status"),
    fcall("2026-10-25T00:02:00Z", "git status"),
    fcall("2026-10-25T00:02:30Z", "Get-Content a.txt"),   # 다른 호출 → run 종료
    fcall("2026-10-25T00:03:00Z", "rg foo"),              # repeat run B x5
    fcall("2026-10-25T00:03:30Z", "rg foo"),
    fcall("2026-10-25T00:04:00Z", "rg foo"),
    fcall("2026-10-25T00:04:30Z", "rg foo"),
    fcall("2026-10-25T00:05:00Z", "rg foo"),
    fout("2026-10-25T00:05:30Z"),
    fcall("2026-10-25T00:25:31Z", "git diff"),            # gap 20m → flagged
    fout("2026-10-25T00:26:00Z"),
    fcall("2026-10-25T01:06:01Z", "git diff --stat"),     # gap 40m → confirmed
    fout("2026-10-25T01:06:30Z"),
    fcall("2026-10-25T01:07:00Z", "Get-Content b.txt"),   # 읽고 멈춤 tail
    fout("2026-10-25T01:07:30Z"),                          # 마지막 = 읽기 출력
]

CLEAN = [
    rec("2026-10-25T00:00:00Z", "session_meta", "session_meta", id="s2"),
    rec("2026-10-25T00:00:01Z", "event_msg", "task_started", turn_id="t9"),
    fcall("2026-10-25T00:01:00Z", "Set-Content x.txt 'a'"),
    fout("2026-10-25T00:01:30Z"),
    rec("2026-10-25T00:02:00Z", "event_msg", "task_complete"),
]


def build(tmp):
    sdir = os.path.join(tmp, "sessions")
    os.makedirs(os.path.join(sdir, "2026", "10", "25"))
    for name, rows in (("rollout-a.jsonl", ROWS), ("rollout-b.jsonl", CLEAN)):
        with io.open(os.path.join(sdir, "2026", "10", "25", name),
                     "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    return sdir


def main():
    with tempfile.TemporaryDirectory() as tmp:
        sdir = build(tmp)
        m = dd.detect(sdir, since=None, repeat=3, repeat_confirm=5,
                      silent_min=15)
        by = m["by_pattern"]

        check("files", m["files_scanned"] == 2, m["files_scanned"])
        check("incomplete", m["incomplete_sessions"] == 1,
              m["incomplete_sessions"])
        check("sess_flagged", m["sessions_with_findings"] == 1,
              m["sessions_with_findings"])

        rc = by["repeat_command"]
        check("rep_flagged", rc["flagged"] == 2, rc)
        check("rep_confirmed", rc["confirmed"] == 1, rc)
        check("rep_precision", rc["precision"] == 0.5, rc)
        runs = sorted(f["run_len"] for f in m["findings"]
                      if f["pattern"] == "repeat_command")
        check("rep_runs", runs == [3, 5], runs)

        sg = by["silent_gap"]
        check("gap_flagged", sg["flagged"] == 2, sg)
        check("gap_confirmed", sg["confirmed"] == 1, sg)
        check("gap_precision", sg["precision"] == 0.5, sg)

        rs = by["read_and_stop"]
        check("rs_flagged", rs["flagged"] == 1, rs)
        check("rs_confirmed", rs["confirmed"] == 1, rs)
        check("rs_precision", rs["precision"] == 1.0, rs)

        check("total", m["findings_total"] == 5, m["findings_total"])

        # --since 필터: fixture보다 이후면 결과 0 (파일은 mtime 때문에 스캔되나 라인 0건)
        m2 = dd.detect(sdir, since="2026-10-26")
        check("since0", m2["findings_total"] == 0, m2["findings_total"])

        # 재현성
        j1 = json.dumps(dd.detect(sdir), sort_keys=True)
        j2 = json.dumps(dd.detect(sdir), sort_keys=True)
        check("deterministic", j1 == j2)

        # CLI --line 한 줄
        buf = io.StringIO()
        argv = ["--sessions-dir", sdir, "--since", "2026-10-25", "--line"]
        with contextlib.redirect_stdout(buf):
            rc2 = dd.main(argv)
        check("cli_rc", rc2 == 0, rc2)
        line = buf.getvalue().strip()
        check("cli_line", line.startswith("stuck-scan") and "\n" not in line,
              line)
        check("cli_line_fields", "repeat=1/2" in line and "gap=1/2" in line
              and "readstop=1/1" in line, line)

        # CLI --out 쓰기
        outp = os.path.join(tmp, "out", "scan.json")
        rc3 = dd.main(["--sessions-dir", sdir, "--out", outp, "--json"])
        check("cli_out_rc", rc3 == 0, rc3)
        with io.open(outp, encoding="utf-8") as fh:
            saved = json.load(fh)
        check("cli_out_schema", saved["schema"] == "dotperf-stuck-v1")

    print("PASS" if not FAILS else "FAIL %d: %s" % (len(FAILS), FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
