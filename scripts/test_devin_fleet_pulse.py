"""Offline fixture test for devin_fleet_pulse (no live runs touched).

Creates a fake runs dir:
  - 3 overlapping runs at 10:10-10:20 -> max concurrency must be 3
  - same brief 'alpha' launched twice   -> reruns must be 1
  - one later run after a 90-min hole  -> one idle gap > 60 min
  - runs under _archive/<category>/    -> counted with scanned.archive
  - embedded queue ts + run.json ISO   -> queue-wait / startup-lag pctiles
Verdict: PASS + exit 0 when every metric matches.
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devin_fleet_pulse as fp  # noqa: E402


def _mkrun(runs_dir, folder, end, verdict=None, stdout=None, phantom=False):
    d = os.path.join(runs_dir, folder)
    os.makedirs(d)
    ts = end.timestamp()
    if phantom:
        for name in ("child.ps1", "PROMPT.txt"):
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("x")
            os.utime(p, (ts, ts))
        os.utime(d, (ts, ts))
        return d
    wrote = False
    if verdict is not None:
        p = os.path.join(d, "verdict.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(verdict)
        os.utime(p, (ts, ts))
        wrote = True
    if stdout is not None:
        p = os.path.join(d, "stdout.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(stdout)
        os.utime(p, (ts, ts))
        wrote = True
    if not wrote:
        p = os.path.join(d, "meta.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write("{}")
        os.utime(p, (ts, ts))
    os.utime(d, (ts, ts))
    return d


def _t(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def main():
    fails = []

    def check(label, got, want):
        ok = got == want
        print("%s %-28s got=%r want=%r" % ("OK " if ok else "FAIL", label, got, want))
        if not ok:
            fails.append(label)

    with tempfile.TemporaryDirectory() as runs, tempfile.TemporaryDirectory() as locks, tempfile.TemporaryDirectory() as out:
        # 3 overlapping runs: alpha x2 (rerun), beta -> concurrency 3, reruns 1
        _mkrun(runs, "20261101-100000_PASTE_DEVIN_alpha_20261101_aaaa0001", _t("2026-11-01 10:20:00"),
               verdict="DONE", stdout="line\nSTATUS: DONE\nGREEN exit 0\n")
        _mkrun(runs, "20261101-100500_PASTE_DEVIN_alpha_20261101_bbbb0002", _t("2026-11-01 10:25:00"),
               verdict="PARTIAL", stdout="STATUS: PARTIAL\nPASS 3/4\n")
        _mkrun(runs, "20261101-101000_PASTE_DEVIN_beta_20261101", _t("2026-11-01 10:30:00"),
               verdict="FAILED", stdout="RESULT: FAILED\nRED exit 1\n")
        # later run after a 90-min idle hole; dispatch- prefix + hhmm suffix variant
        _mkrun(runs, "dispatch-20261101-120000_PASTE_DEVIN_gamma_20261101-1200_cccc0003",
               _t("2026-11-01 12:10:00"), verdict=None, stdout=None)
        open(os.path.join(locks, "a.json"), "w").write("{}")
        open(os.path.join(locks, "b.json"), "w").write("{}")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fp.main(["--runs-dir", runs, "--locks-dir", locks, "--out-dir", out,
                          "--hours", "4", "--now", "2026-11-01 13:10:00", "--json", "--no-write"])
        check("exit code", rc, 0)
        p = json.loads(buf.getvalue())

        check("runs", p["runs"]["total"], 4)
        check("verdict DONE", p["verdicts"].get("DONE", 0), 1)
        check("verdict PARTIAL", p["verdicts"].get("PARTIAL", 0), 1)
        check("verdict FAILED", p["verdicts"].get("FAILED", 0), 1)
        check("verdict NONE", p["verdicts"].get("NONE", 0), 1)
        check("status-line rate", p["rates"]["status_line_pct"], 75.0)
        check("test-evidence rate", p["rates"]["test_evidence_pct"], 50.0)
        check("duration median min", p["duration_min"]["median"], 20.0)
        check("duration mean min", round(p["duration_min"]["mean"], 2), 17.5)
        check("max concurrency", p["concurrency"]["max"], 3)
        check("avg conc when busy", p["concurrency"]["avg_busy"], 1.75)
        check("busy pct", p["busy_pct"], round(100.0 * 40.0 / 240.0, 1))
        check("reruns", p["reruns"]["total"], 1)
        check("locks", p["locks"], 2)
        gaps = [g for g in p["idle_gaps_gt60m"] if abs(g["minutes"] - 90.0) < 0.1]
        check("idle gap ~90min count", len(gaps), 1)

        # PULSE_<yyyymmdd-hhmm>.md written, no overwrite of an existing file
        fp.main(["--runs-dir", runs, "--locks-dir", locks, "--out-dir", out,
                 "--hours", "4", "--now", "2026-11-01 13:10:00"])
        fp.main(["--runs-dir", runs, "--locks-dir", locks, "--out-dir", out,
                 "--hours", "4", "--now", "2026-11-01 13:10:00"])
        pulses = sorted(f for f in os.listdir(out) if f.startswith("PULSE_"))
        check("pulse files (no overwrite)", len(pulses), 2)

    with tempfile.TemporaryDirectory() as runs, tempfile.TemporaryDirectory() as locks, tempfile.TemporaryDirectory() as out:
        # 2 normal runs + brief 'delta' x4: real r1, phantom stub (meta/stdout absent),
        # r2 started after r1 verdict mtime -> after_done, r3 started while r2 open -> overlap
        _mkrun(runs, "20261101-090000_PASTE_DEVIN_eps_20261101_eeee0001", _t("2026-11-01 09:30:00"),
               verdict="DONE")
        _mkrun(runs, "20261101-093000_PASTE_DEVIN_zeta_20261101_zzzz0002", _t("2026-11-01 10:00:00"),
               verdict="DONE")
        _mkrun(runs, "20261101-100000_PASTE_DEVIN_delta_20261101_dddd0001", _t("2026-11-01 10:10:00"),
               verdict="DONE")
        _mkrun(runs, "20261101-100000_PASTE_DEVIN_delta_20261101_dddd0002", _t("2026-11-01 10:00:00"),
               phantom=True)
        _mkrun(runs, "20261101-102000_PASTE_DEVIN_delta_20261101_dddd0003", _t("2026-11-01 10:40:00"),
               verdict="DONE")
        _mkrun(runs, "20261101-103000_PASTE_DEVIN_delta_20261101_dddd0004", _t("2026-11-01 10:50:00"),
               verdict="DONE")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fp.main(["--runs-dir", runs, "--locks-dir", locks, "--out-dir", out,
                          "--hours", "5", "--now", "2026-11-01 13:10:00", "--json", "--no-write"])
        check("exit code #2", rc, 0)
        p2 = json.loads(buf.getvalue())
        check("runs total (phantom excluded)", p2["runs"]["total"], 5)
        check("phantom count", p2["runs"]["phantom"], 1)
        check("reruns total", p2["reruns"]["total"], 2)
        check("rerun after_done", p2["reruns"]["after_done"], 1)
        check("rerun overlap", p2["reruns"]["overlap"], 1)
    # ratelimit-1101: short stdout with Devin free-model rate-limit error -> rate_limited
    with tempfile.TemporaryDirectory() as runs3, tempfile.TemporaryDirectory() as locks3, tempfile.TemporaryDirectory() as out3:
        _mkrun(runs3, "20261101-123153_PASTE_DEVIN_rl_20261101_abcdef12", _t("2026-11-01 12:32:00"),
               verdict="FAILED", stdout="Error: Agent error: Reached free model rate limit. Upgrade to Max\n")
        _mkrun(runs3, "20261101-120000_PASTE_DEVIN_ok_20261101_abcdef13", _t("2026-11-01 12:10:00"),
               verdict="DONE", stdout="STATUS: DONE\n")
        buf3 = io.StringIO()
        with contextlib.redirect_stdout(buf3):
            fp.main(["--runs-dir", runs3, "--locks-dir", locks3, "--out-dir", out3,
                     "--hours", "5", "--now", "2026-11-01 13:00:00", "--json", "--no-write"])
        p3 = json.loads(buf3.getvalue())
        check("rate_limited count", p3["runs"]["rate_limited"], 1)

    with tempfile.TemporaryDirectory() as runs:
        for start, end, suffix in (
            ("10:00:00", "10:45:00", "aaaa0001"),
            ("10:10:00", "10:20:00", "bbbb0002"),
            ("10:30:00", "10:35:00", "cccc0003"),
            ("10:45:00", "10:50:00", "dddd0004"),
        ):
            timestamp = start.replace(":", "")
            folder = f"20261101-{timestamp}_PASTE_DEVIN_nested_20261101_{suffix}"
            _mkrun(runs, folder, _t(f"2026-11-01 {end}"), verdict="DONE")
        now = _t("2026-11-01 11:00:00")
        rows = fp.scan_runs(runs, now - dt.timedelta(hours=1), now)
        reruns = fp.compute(rows, now, 1, 0)["reruns"]
        check("nested rerun overlaps", reruns["overlap"], 2)
        check("reruns after all finished", reruns["after_done"], 1)

    # _archive/<category>/ runs are scanned; inner folder timestamp -> queue
    # wait, runner-output/run.json startedAt (ISO UTC) -> startup lag.
    with tempfile.TemporaryDirectory() as runs5, tempfile.TemporaryDirectory() as locks5, tempfile.TemporaryDirectory() as out5:
        cat = os.path.join(runs5, "_archive", "codexsub")
        d1 = _mkrun(cat, "20261101-110000_PASTE_DEVIN_codexsub-20261101-103000-alpha_20261101_aaaa1111",
                    _t("2026-11-01 11:20:00"), verdict="DONE")
        ro = os.path.join(d1, "runner-output")
        os.makedirs(ro, exist_ok=True)
        rj = os.path.join(ro, "run.json")
        with open(rj, "w", encoding="utf-8") as f:
            json.dump({"startedAt": _t("2026-11-01 11:00:05").astimezone(dt.timezone.utc).isoformat()}, f)
        os.utime(rj, (_t("2026-11-01 11:20:00").timestamp(),) * 2)
        _mkrun(cat, "20261101-120000_PASTE_DEVIN_codexsub-20261101-114500-beta_20261101_bbbb2222",
               _t("2026-11-01 12:10:00"), verdict="PARTIAL")
        _mkrun(runs5, "20261101-130000_PASTE_DEVIN_top_20261101_cccc3333",
               _t("2026-11-01 13:05:00"), verdict="DONE")

        buf5 = io.StringIO()
        with contextlib.redirect_stdout(buf5):
            rc5 = fp.main(["--runs-dir", runs5, "--locks-dir", locks5, "--out-dir", out5,
                           "--hours", "5", "--now", "2026-11-01 14:00:00", "--json", "--no-write"])
        check("exit code #archive", rc5, 0)
        p5 = json.loads(buf5.getvalue())
        check("archive+top runs total", p5["runs"]["total"], 3)
        check("scanned archive", p5["scanned"]["archive"], 2)
        check("scanned top_level", p5["scanned"]["top_level"], 1)
        check("queue-wait count", p5["lag"]["queue_wait_min"]["count"], 2)
        check("queue-wait p50 min", p5["lag"]["queue_wait_min"]["p50"], 22.5)
        check("queue-wait max min", p5["lag"]["queue_wait_min"]["max"], 30.0)
        check("startup-lag count", p5["lag"]["startup_lag_s"]["count"], 1)
        check("startup-lag p50 s", p5["lag"]["startup_lag_s"]["p50"], 5.0)

    print("RESULT: " + ("PASS" if not fails else "FAIL %s" % fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
