#!/usr/bin/env python3
"""Offline unit tests for scripts/agy_fanout.py.

Coverage:
  * worker/admission guards - cmd_launch early exits (nested worker origin,
    empty request, file scope, lane subset, verify window, DEDUPED exit 4),
    run_lanes bounds (BLOCKED_auth propagation, dispatch_in_progress retry
    cap, CPU_WAIT retry, STOP cancel, dry-run ledger skip)
  * single-registration dedupe - ledger_recent 6 h window, dryRun exclusion,
    corrupt-ledger fail-closed, reserve_request first-wins
  * safe status digestion - decode_output, parse_dispatch_output,
    auth_failure, dispatch_result classification, cmd_status, resolve_run,
    matching_process, find_devin_run, verify fail-fast, wait_dispatch,
    write_cmd, brief builders

Everything is offline: powershell/WMI/subprocess boundaries (ps_json,
spawn_outside_job, procs, alive, launch_lane) are stubbed or never reached.
"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agy_fanout as af


def launch_args(**kw):
    base = dict(text="please review scripts/x.py", text_file=None, files="",
                only="A,B,S", sol_sandbox="read-only", verify_sec=90,
                dry_run=False)
    base.update(kw)
    return SimpleNamespace(**base)


class FanoutPathsMixin:
    """Point every filesystem root agy_fanout uses at a temp tree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state_dir = root / "var" / "agy-fanout"
        self.state_dir.mkdir(parents=True)
        self.jobs_dir = self.state_dir / "jobs"
        self.ledger_path = self.state_dir / "ledger.jsonl"
        self.here_dir = root / "here"
        self.here_dir.mkdir(parents=True)
        for name, value in (("STATE", self.state_dir), ("JOBS", self.jobs_dir),
                            ("LEDGER", self.ledger_path),
                            ("DEVIN_RUNS", root / "devin-runs"),
                            ("CODEX_RUNS", root / "codex-runs"),
                            ("DEVIN_SUB_RUNS", root / "devin-sub-runs"),
                            ("HERE", self.here_dir)):
            p = mock.patch.object(af, name, value)
            p.start()
            self.addCleanup(p.stop)


class DecodeAndMiscTests(FanoutPathsMixin, unittest.TestCase):
    def test_decode_output_utf16_bom(self):
        self.assertEqual(af.decode_output("한글".encode("utf-16")), "한글")

    def test_decode_output_utf8_sig_and_cp949(self):
        self.assertEqual(af.decode_output(b"\xef\xbb\xbfhi"), "hi")
        self.assertEqual(af.decode_output("가".encode("cp949")), "가")

    def test_decode_output_invalid_bytes_replaced_not_raised(self):
        out = af.decode_output(b"\x80\x81\x82")
        self.assertIsInstance(out, str)

    def test_fsize_missing_and_present(self):
        p = Path(self.tmp.name) / "x.bin"
        self.assertEqual(af.fsize(p), -1)
        p.write_bytes(b"abc")
        self.assertEqual(af.fsize(p), 3)

    def test_encoded_script_roundtrip(self):
        import base64
        raw = base64.b64decode(af.encoded_script("Write-Output 'hi'"))
        self.assertEqual(raw.decode("utf-16-le"), "Write-Output 'hi'")


class BriefTests(FanoutPathsMixin, unittest.TestCase):
    def test_devin_impl_brief_lists_allowed_files(self):
        brief = af.devin_brief("JOB1", "B", "fix the parser",
                               ["scripts/a.py", "docs/b.md"])
        self.assertIn("PASTE_DEVIN_agyfan-JOB1-B", brief)
        self.assertIn("scripts/a.py", brief)
        self.assertIn("docs/b.md", brief)
        self.assertIn("result.md", brief)
        self.assertIn("수정 허용", brief)
        self.assertIn("fix the parser", brief)

    def test_devin_brief_lane_b_without_files_is_proposal_only(self):
        brief = af.devin_brief("JOB1", "B", "maybe change x", [])
        self.assertIn("PROPOSAL-ONLY", brief)
        self.assertIn("파일 수정 금지", brief)

    def test_devin_brief_lane_a_always_research(self):
        brief = af.devin_brief("JOB1", "A", "analyze", ["scripts/a.py"])
        self.assertIn("분석/보고 레인", brief)
        self.assertNotIn("scripts/a.py", brief)

    def test_codex_brief_reflects_sandbox_and_lane_split(self):
        brief = af.codex_brief("JOB9", "verify design", ["scripts/a.py"],
                               "workspace-write")
        self.assertIn("PASTE_CODEX_agyfan-JOB9-S", brief)
        self.assertIn("workspace-write", brief)
        self.assertIn("devin-a", brief)
        self.assertIn("devin-b", brief)
        self.assertIn("SOL 6.1", brief)


class WriteCmdTests(FanoutPathsMixin, unittest.TestCase):
    def test_cmd_is_ascii_and_stale_exit_removed(self):
        job = Path(self.tmp.name) / "job1"
        job.mkdir()
        stale = job / "lane-A.exit.txt"
        stale.write_text("0", encoding="utf-8")
        f, out, ex = af.write_cmd(job, "A",
                                  ["python", "-B", "tool.py", "arg with space"])
        self.assertEqual(f.name, "lane-A.cmd")
        self.assertTrue(f.is_file())
        body = f.read_bytes().decode("ascii")  # raises if non-ascii slipped in
        self.assertIn("EncodedCommand", body)
        self.assertIn("-ExecutionPolicy Bypass", body)
        self.assertFalse(ex.exists())
        self.assertEqual(out.name, "lane-A.out.txt")
        self.assertEqual(ex.name, "lane-A.exit.txt")


class WaitDispatchTests(FanoutPathsMixin, unittest.TestCase):
    def test_exit_receipt_parsed(self):
        out = Path(self.tmp.name) / "o.txt"
        ex = Path(self.tmp.name) / "e.txt"
        out.write_text("dispatcher says hi", encoding="utf-8")
        ex.write_text("3\n", encoding="utf-8")
        info = {"exitFile": str(ex), "out": str(out)}
        self.assertTrue(af.wait_dispatch(info, timeout=5))
        self.assertEqual(info["dispatchExit"], 3)
        self.assertEqual(info["dispatchOut"], "dispatcher says hi")

    def test_timeout_returns_false_and_reads_out(self):
        out = Path(self.tmp.name) / "o.txt"
        ex = Path(self.tmp.name) / "e.txt"  # never created
        out.write_text("partial", encoding="utf-8")
        info = {"exitFile": str(ex), "out": str(out)}
        self.assertFalse(af.wait_dispatch(info, timeout=0))
        self.assertEqual(info["dispatchOut"], "partial")
        self.assertNotIn("dispatchExit", info)

    def test_non_numeric_exit_content_never_counts(self):
        out = Path(self.tmp.name) / "o.txt"
        ex = Path(self.tmp.name) / "e.txt"
        out.write_text("x", encoding="utf-8")
        ex.write_text("pending", encoding="utf-8")
        info = {"exitFile": str(ex), "out": str(out)}
        with mock.patch("time.sleep"):
            self.assertFalse(af.wait_dispatch(info, timeout=0.2))
        self.assertNotIn("dispatchExit", info)


class LedgerDedupeTests(FanoutPathsMixin, unittest.TestCase):
    def seed(self, record):
        self.ledger_path.write_text(
            json.dumps(record, ensure_ascii=True) + "\n", encoding="utf-8")

    def test_missing_ledger_returns_none(self):
        self.assertIsNone(af.ledger_recent("h"))

    def test_first_reserve_wins_second_deduped(self):
        now = time.time()
        self.assertIsNone(af.reserve_request("h1", "job-1", now))
        hit = af.reserve_request("h1", "job-2", now + 1)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["job"], "job-1")
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)  # dedupe hit must not append
        rec = json.loads(lines[0])
        self.assertEqual(rec["state"], "PENDING")
        self.assertEqual(rec["hash"], "h1")

    def test_different_hash_not_deduped(self):
        af.reserve_request("h1", "job-1", time.time())
        self.assertIsNone(af.ledger_recent("h2"))
        self.assertIsNone(af.reserve_request("h2", "job-2", time.time()))

    def test_dry_run_record_does_not_dedupe(self):
        self.seed({"job": "dry", "hash": "h1", "at": af.kst(),
                   "epoch": time.time(), "state": "FINISHED",
                   "started": 0, "dryRun": True})
        self.assertIsNone(af.ledger_recent("h1"))
        self.assertIsNone(af.reserve_request("h1", "job-2", time.time()))

    def test_record_older_than_window_ignored(self):
        stale = time.time() - (af.DEDUPE_H + 1) * 3600
        self.seed({"job": "old", "hash": "h1", "at": af.kst(),
                   "epoch": stale, "state": "FINISHED", "started": 0})
        self.assertIsNone(af.ledger_recent("h1"))

    def test_recent_record_inside_window_dedupes(self):
        self.seed({"job": "new", "hash": "h1", "at": af.kst(),
                   "epoch": time.time() - 60, "state": "FINISHED",
                   "started": 0})
        self.assertEqual(af.ledger_recent("h1")["job"], "new")

    def test_latest_matching_record_wins(self):
        now = time.time()
        self.seed({"job": "first", "hash": "h1", "at": af.kst(),
                   "epoch": now, "state": "FINISHED", "started": 0})
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"job": "second", "hash": "h1", "at": af.kst(),
                                 "epoch": now, "state": "FINISHED",
                                 "started": 0}) + "\n")
        self.assertEqual(af.ledger_recent("h1")["job"], "second")

    def test_corrupt_ledger_fails_closed(self):
        self.ledger_path.write_text("{bad json\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            af.ledger_recent("h1")
        with self.assertRaises(ValueError):
            af.reserve_request("h1", "job-1", time.time())

    def test_non_dict_ledger_line_fails_closed(self):
        self.ledger_path.write_text("[1,2,3]\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            af.ledger_recent("h1")


class LaunchGuardTests(FanoutPathsMixin, unittest.TestCase):
    def run_launch(self, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = af.cmd_launch(launch_args(**kw))
        return code, buf.getvalue()

    def test_nested_worker_origin_blocked(self):
        with mock.patch.dict(os.environ, {"AWX_AGY_WORKER_ORIGIN": "devin"}):
            code, out = self.run_launch()
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED reason=nested-antigravity-worker", out)

    def test_empty_request_rejected(self):
        code, out = self.run_launch(text="   \n  ")
        self.assertEqual(code, 1)
        self.assertIn("FAILED reason=empty_request", out)

    def test_file_outside_repo_rejected(self):
        code, out = self.run_launch(files="../outside.py")
        self.assertEqual(code, 1)
        self.assertIn("FAILED reason=file_outside_repo", out)

    def test_denied_file_rejected(self):
        for name in (".env", "AGENTS.md", "scripts/my_secret_notes.py"):
            code, out = self.run_launch(files=name)
            self.assertEqual(code, 1, name)
            self.assertIn("FAILED reason=file_scope_invalid", out, name)

    def test_missing_file_rejected(self):
        code, out = self.run_launch(files="no_such_file_zzz_123.py")
        self.assertEqual(code, 1)
        self.assertIn("FAILED reason=file_scope_invalid", out)

    def test_existing_repo_file_normalized_and_deduped(self):
        seen = {}

        def fake_run_lanes(a, request, files, only, h, jid, job, epoch):
            seen["files"] = files
            return 0

        with mock.patch.object(af, "run_lanes", new=fake_run_lanes):
            code, _ = self.run_launch(
                files="scripts\\agy_fanout.py,scripts/agy_fanout.py")
        self.assertEqual(code, 0)
        self.assertEqual(seen["files"], ["scripts/agy_fanout.py"])

    def test_invalid_lane_subset_rejected(self):
        for only in ("A,X", ""):
            code, out = self.run_launch(only=only)
            self.assertEqual(code, 1, only)
            self.assertIn("FAILED reason=lanes_or_verification_window_invalid",
                          out, only)

    def test_verify_window_below_20_rejected(self):
        code, out = self.run_launch(verify_sec=19)
        self.assertEqual(code, 1)
        self.assertIn("FAILED reason=lanes_or_verification_window_invalid", out)

    def test_dedupe_hit_returns_4_without_running(self):
        with mock.patch.object(af, "reserve_request",
                               return_value={"job": "prev-job"}):
            code, out = self.run_launch()
        self.assertEqual(code, 4)
        self.assertIn("DEDUPED reason=request_reserved job=prev-job", out)

    def test_dry_run_never_reserves(self):
        ran = {}

        def fake_run_lanes(a, request, files, only, h, jid, job, epoch):
            ran["jid"] = jid
            return 0

        with mock.patch.object(af, "reserve_request") as res, \
                mock.patch.object(af, "run_lanes", new=fake_run_lanes):
            code, _ = self.run_launch(dry_run=True)
        self.assertEqual(code, 0)
        res.assert_not_called()
        self.assertIn("jid", ran)
        self.assertFalse(self.ledger_path.exists())

    def test_real_reservation_written_before_run_lanes(self):
        seen = {}

        def fake_run_lanes(a, request, files, only, h, jid, job, epoch):
            seen.update(jid=jid, job=job, h=h)
            return 0

        with mock.patch.object(af, "run_lanes", new=fake_run_lanes):
            code, _ = self.run_launch()
        self.assertEqual(code, 0)
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(rec["state"], "PENDING")
        self.assertEqual(rec["hash"], seen["h"])
        self.assertTrue(seen["job"].is_dir())
        self.assertEqual(seen["job"].name, seen["jid"])
        self.assertEqual(seen["job"].parent, self.jobs_dir)


class ParseDispatchOutputTests(unittest.TestCase):
    def test_finds_last_receipt_ignoring_noise(self):
        text = 'noise {"progress":1} mid {"ok":false,"reason":"cap"} tail'
        found, diag = af.parse_dispatch_output(text)
        self.assertEqual(found, {"ok": False, "reason": "cap"})
        self.assertIn("noise", diag)
        self.assertIn("tail", diag)

    def test_non_dict_json_not_a_receipt(self):
        found, _ = af.parse_dispatch_output('[1,2,3] {"ok":true}')
        self.assertEqual(found, {"ok": True})

    def test_last_matching_dict_wins(self):
        found, _ = af.parse_dispatch_output(
            '{"ok":false,"reason":"a"} {"ok":true,"runDir":"r"}')
        self.assertEqual(found, {"ok": True, "runDir": "r"})

    def test_malformed_brace_is_diagnostic_not_crash(self):
        found, diag = af.parse_dispatch_output('{"ok":true} {broken')
        self.assertEqual(found, {"ok": True})
        self.assertIn("{", diag)

    def test_no_json_returns_none(self):
        found, diag = af.parse_dispatch_output("plain text no braces")
        self.assertIsNone(found)
        self.assertIn("plain text", diag)

    def test_last_json_helper(self):
        self.assertIsNone(af.last_json("nothing"))
        self.assertEqual(af.last_json('x {"runDir":"/r"}'),
                         {"runDir": "/r"})


class AuthFailureTests(unittest.TestCase):
    def test_http_status_codes_in_exit(self):
        for code in (401, 403, 429):
            self.assertTrue(af.auth_failure(code, None, ""), code)

    def test_receipt_reason_and_status_fields(self):
        self.assertTrue(af.auth_failure(0, {"reason": "auth_failed"}, ""))
        self.assertTrue(af.auth_failure(0, {"reason": "ratelimit_cooldown"}, ""))
        self.assertTrue(af.auth_failure(0, {"reason": "BLOCKED_AUTH"}, ""))
        self.assertTrue(af.auth_failure(0, {"status": "429"}, ""))
        self.assertTrue(af.auth_failure(0, {"statusCode": 403}, ""))
        self.assertTrue(af.auth_failure(0, {"httpStatus": "401"}, ""))

    def test_output_text_http_mention(self):
        self.assertTrue(af.auth_failure(
            0, None, "dispatcher failed: HTTP 401 Unauthorized"))
        self.assertTrue(af.auth_failure(0, None, "statusCode=429 too many"))
        self.assertTrue(af.auth_failure(0, None, "status code: 403 forbidden"))

    def test_benign_inputs_false(self):
        self.assertFalse(af.auth_failure(
            0, {"ok": True, "reason": "started"}, "all good HTTP 200"))
        self.assertFalse(af.auth_failure(1, None, "dispatcher_exit_1"))
        self.assertFalse(af.auth_failure(0, {"reason": "cap"}, ""))


class DispatchResultTests(unittest.TestCase):
    def ln(self, exit_code, out, kind="devin", **extra):
        ln = {"lane": "A", "kind": kind, "dispatchExit": exit_code,
              "dispatchOut": out}
        ln.update(extra)
        return ln

    def test_nonzero_exit_without_auth_is_dispatcher_exit(self):
        ln = self.ln(1, "")
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "dispatcher_exit_1")

    def test_zero_exit_without_receipt_is_missing(self):
        ln = self.ln(0, "no json here")
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "dispatcher_receipt_missing")

    def test_rejected_receipt(self):
        ln = self.ln(0, '{"ok":false,"reason":"weird"}')
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "dispatcher_rejected")

    def test_cap_exit3_and_reason_cap_are_queued_cap(self):
        for code, out in ((3, '{"ok":false,"reason":"x"}'),
                          (0, '{"ok":false,"reason":"cap"}')):
            ln = self.ln(code, out)
            af.dispatch_result(ln, dry_run=False)
            self.assertEqual(ln["state"], "FAILED")
            self.assertEqual(ln["reason"], "queued_cap")

    def test_auth_reason_marks_blocked_auth(self):
        ln = self.ln(0, 'noise {"ok":false,"reason":"auth_failed"}')
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "BLOCKED_auth")

    def test_queued_with_subrunid_is_pending_and_binds_identity(self):
        ln = self.ln(0, '{"ok":true,"queued":true,"subRunId":"sub9",'
                        '"sourceBriefSha256":"abc","reason":"queued_for_slot"}')
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "PENDING")
        self.assertEqual(ln["reason"], "queued_for_slot")
        self.assertEqual(ln["subRunId"], "sub9")
        self.assertEqual(ln["sourceBriefSha256"], "abc")

    def test_devin_ok_without_started_is_unconfirmed(self):
        ln = self.ln(0, '{"ok":true,"runDir":"D:/runs/r1"}')
        af.dispatch_result(ln, dry_run=False)
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "dispatcher_start_unconfirmed")
        self.assertEqual(ln["runDir"], "D:/runs/r1")

    def test_codex_ok_receipt_leaves_state_for_verify(self):
        ln = self.ln(0, '{"ok":true,"runDir":"D:/runs/c1"}', kind="codex")
        af.dispatch_result(ln, dry_run=False)
        self.assertIsNone(ln.get("state"))
        self.assertEqual(ln["runDir"], "D:/runs/c1")

    def test_dry_run_devin_needs_dryrun_flag(self):
        ok = self.ln(0, '{"ok":true,"dryRun":true,"runDir":"D:/x"}')
        af.dispatch_result(ok, dry_run=True)
        self.assertEqual(ok["state"], "DRYRUN")
        self.assertEqual(ok["reason"], "dispatcher_preview_accepted")
        bad = self.ln(0, '{"ok":true,"runDir":"D:/x"}')
        af.dispatch_result(bad, dry_run=True)
        self.assertEqual(bad["state"], "FAILED")
        self.assertEqual(bad["reason"], "dry_run_receipt_missing")

    def test_dry_run_codex_needs_preview_flag(self):
        ok = self.ln(0, '{"ok":true,"preview":true}', kind="codex")
        af.dispatch_result(ok, dry_run=True)
        self.assertEqual(ok["state"], "DRYRUN")
        bad = self.ln(0, '{"ok":true,"dryRun":true}', kind="codex")
        af.dispatch_result(bad, dry_run=True)
        self.assertEqual(bad["state"], "FAILED")
        self.assertEqual(bad["reason"], "dry_run_receipt_missing")

    def test_failed_receipt_does_not_leak_run_dir(self):
        ln = self.ln(0, '{"ok":false,"runDir":"D:/x"}')
        af.dispatch_result(ln, dry_run=False)
        self.assertNotIn("runDir", ln)


class RunLaneFlowTests(FanoutPathsMixin, unittest.TestCase):
    """run_lanes end-to-end minus the process boundary (launch/wait stubbed)."""

    def setUp(self):
        super().setUp()
        self.job = self.jobs_dir / "job-flow-1"
        self.job.mkdir(parents=True)
        self.calls = []
        self.outputs = []

        def fake_launch(job, lane, argv, dry_run=False):
            self.calls.append(lane)
            return {"lane": lane, "wrapperPid": 4321, "error": None,
                    "out": str(self.job / ("lane-%s.out.txt" % lane)),
                    "exitFile": str(self.job / ("lane-%s.exit.txt" % lane)),
                    "launchedAt": time.time()}

        def fake_wait(info, timeout=180):
            code, out = self.outputs.pop(0) if self.outputs else (0, "")
            info["dispatchExit"] = code
            info["dispatchOut"] = out
            return True

        for p in (mock.patch.object(af, "launch_lane", new=fake_launch),
                  mock.patch.object(af, "wait_dispatch", new=fake_wait),
                  mock.patch.object(af, "verify",
                                    new=lambda lanes, sec: lanes),
                  mock.patch.object(af, "STAGGER_SEC", 0),
                  mock.patch.object(af, "CONTENTION_WAIT_SEC", 0),
                  mock.patch("time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def args(self, dry_run=False, verify_sec=20):
        return SimpleNamespace(dry_run=dry_run, verify_sec=verify_sec,
                               sol_sandbox="read-only")

    def run_lanes(self, only, dry_run=False):
        return af.run_lanes(self.args(dry_run=dry_run), "do the thing", [],
                            set(only), "hash1", "job-flow-1", self.job,
                            time.time())

    def status_rec(self):
        return json.loads(
            (self.job / "status.json").read_text(encoding="utf-8"))

    def test_auth_failure_blocks_remaining_lanes_without_launch(self):
        self.outputs = [(0, '{"ok":false,"reason":"auth_failed"}')]
        code = self.run_lanes({"A", "B", "S"})
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, ["A"])
        states = {l["lane"]: (l["state"], l["reason"])
                  for l in self.status_rec()["lanes"]}
        for lane in ("A", "B", "S"):
            self.assertEqual(states[lane], ("FAILED", "BLOCKED_auth"), lane)
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["started"], 0)

    def test_dispatch_in_progress_retries_bounded(self):
        self.outputs = [(1, '{"ok":false,"reason":"dispatch_in_progress"}')] * 10
        with mock.patch.object(af, "CONTENTION_RETRIES", 2):
            code = self.run_lanes({"A"})
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, ["A"] * 3)
        ln = self.status_rec()["lanes"][0]
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "dispatch_in_progress_after_2_retries")

    def test_cpu_wait_retries_then_queues(self):
        self.outputs = [
            (0, '{"ok":false,"reason":"cpu_wait"}'),
            (0, '{"ok":true,"queued":true,"subRunId":"sub-9",'
                '"reason":"queued_for_slot"}'),
        ]
        code = self.run_lanes({"A"})
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, ["A", "A"])
        ln = self.status_rec()["lanes"][0]
        self.assertEqual(ln["state"], "PENDING")
        self.assertEqual(ln["reason"], "queued_for_slot")
        self.assertEqual(ln["subRunId"], "sub-9")

    def test_stop_file_cancels_before_any_launch(self):
        (self.job / "STOP").write_text("x", encoding="utf-8")
        code = self.run_lanes({"A", "B"})
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, [])
        for ln in self.status_rec()["lanes"]:
            self.assertEqual(ln["state"], "FAILED")
            self.assertEqual(ln["reason"], "cancelled_before_dispatch")

    def test_dry_run_all_accepted_returns_zero_and_skips_ledger(self):
        self.outputs = [(0, '{"ok":true,"preview":true,"runDir":"x"}')]
        code = self.run_lanes({"S"}, dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual(self.calls, ["S"])
        self.assertFalse(self.ledger_path.exists())
        rec = self.status_rec()
        self.assertTrue(rec["dryRun"])
        self.assertEqual(rec["lanes"][0]["state"], "DRYRUN")


class FindDevinRunTests(FanoutPathsMixin, unittest.TestCase):
    def test_unique_stem_match_returned(self):
        af.DEVIN_RUNS.mkdir(parents=True)
        hit = af.DEVIN_RUNS / "20260101-000000_jobA_1"
        hit.mkdir()
        self.assertEqual(af.find_devin_run("jobA", time.time()), hit)

    def test_ambiguous_matches_return_none(self):
        af.DEVIN_RUNS.mkdir(parents=True)
        (af.DEVIN_RUNS / "a_jobA_1").mkdir()
        (af.DEVIN_RUNS / "b_jobA_2").mkdir()
        self.assertIsNone(af.find_devin_run("jobA", time.time()))

    def test_future_since_excludes_fresh_dirs(self):
        af.DEVIN_RUNS.mkdir(parents=True)
        (af.DEVIN_RUNS / "a_jobA_1").mkdir()
        self.assertIsNone(af.find_devin_run("jobA", time.time() + 100))

    def test_no_match_returns_none(self):
        af.DEVIN_RUNS.mkdir(parents=True)
        self.assertIsNone(af.find_devin_run("jobA", time.time()))


class ResolveRunTests(FanoutPathsMixin, unittest.TestCase):
    def test_devin_run_dir_inside_root_accepted(self):
        rd = af.DEVIN_RUNS / "run-x"
        rd.mkdir(parents=True)
        ln = {"kind": "devin", "runDir": str(rd)}
        self.assertEqual(af.resolve_run(ln), rd.resolve())

    def test_codex_run_dir_inside_codex_root(self):
        rd = af.CODEX_RUNS / "run-c"
        rd.mkdir(parents=True)
        ln = {"kind": "codex", "runDir": str(rd)}
        self.assertEqual(af.resolve_run(ln), rd.resolve())

    def test_run_dir_outside_root_rejected(self):
        outside = Path(self.tmp.name) / "elsewhere" / "run-y"
        outside.mkdir(parents=True)
        ln = {"kind": "devin", "runDir": str(outside)}
        self.assertIsNone(af.resolve_run(ln))
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "run_dir_outside_dispatcher_root")

    def test_subrunid_with_bad_characters_rejected(self):
        ln = {"kind": "devin", "subRunId": "../evil", "brief": "b"}
        self.assertIsNone(af.resolve_run(ln))
        self.assertEqual(ln["state"], "FAILED")
        self.assertEqual(ln["reason"], "sub_identity_invalid")

    def test_subrunid_binding_mismatch_unconfirmed(self):
        rid = "sub-1"
        runs = af.DEVIN_SUB_RUNS / rid
        runs.mkdir(parents=True)
        (runs / "sub-run.json").write_text(json.dumps({
            "id": rid,
            "brief": str(Path(self.tmp.name) / "other.txt"),
            "sourceBriefSha256": "zzz", "runDir": "", "state": "X"}),
            encoding="utf-8")
        ln = {"kind": "devin", "subRunId": rid,
              "brief": str(Path(self.tmp.name) / "brief.txt"),
              "sourceBriefSha256": "yyy", "launchedAt": 0}
        self.assertIsNone(af.resolve_run(ln))
        self.assertEqual(ln["state"], "UNCONFIRMED")
        self.assertEqual(ln["reason"], "sub_binding_unconfirmed")

    def test_subrunid_bound_run_dir_returned(self):
        rid = "sub-2"
        rd = af.DEVIN_RUNS / "bound-run"
        rd.mkdir(parents=True)
        runs = af.DEVIN_SUB_RUNS / rid
        runs.mkdir(parents=True)
        brief = Path(self.tmp.name) / "brief.txt"
        (runs / "sub-run.json").write_text(json.dumps({
            "id": rid, "brief": str(brief), "sourceBriefSha256": "sha1",
            "runDir": str(rd), "state": "RUNNING"}), encoding="utf-8")
        ln = {"kind": "devin", "subRunId": rid, "brief": str(brief),
              "sourceBriefSha256": "sha1", "launchedAt": 0}
        self.assertEqual(af.resolve_run(ln), rd.resolve())
        self.assertEqual(ln["subState"], "RUNNING")
        self.assertEqual(ln["runDir"], str(rd))


class MatchingProcessTests(FanoutPathsMixin, unittest.TestCase):
    def proc(self, name, cmdline, pid=100, created="2026-01-01T00:00:00"):
        return {"Name": name, "ProcessId": pid, "Created": created,
                "CommandLine": cmdline}

    def test_devin_prompt_file_quoted_match(self):
        rd = Path(self.tmp.name) / "run dir"
        cmd = 'devin.exe --prompt-file "%s" --verbose' % (rd / "PROMPT.txt")
        hit = af.matching_process({"kind": "devin"}, rd,
                                  [self.proc("devin.exe", cmd)])
        self.assertIsNotNone(hit)
        self.assertEqual(hit["ProcessId"], 100)

    def test_wrong_exe_name_ignored(self):
        rd = Path(self.tmp.name) / "run1"
        cmd = 'devin.exe --prompt-file "%s"' % (rd / "PROMPT.txt")
        self.assertIsNone(af.matching_process(
            {"kind": "devin"}, rd, [self.proc("codex.exe", cmd)]))

    def test_missing_created_ignored(self):
        rd = Path(self.tmp.name) / "run1"
        cmd = 'devin.exe --prompt-file "%s"' % (rd / "PROMPT.txt")
        proc = self.proc("devin.exe", cmd)
        del proc["Created"]
        self.assertIsNone(af.matching_process({"kind": "devin"}, rd, [proc]))

    def test_two_matches_ambiguous_none(self):
        rd = Path(self.tmp.name) / "run1"
        cmd = 'devin.exe --prompt-file "%s"' % (rd / "PROMPT.txt")
        procs = [self.proc("devin.exe", cmd, pid=1),
                 self.proc("devin.exe", cmd, pid=2)]
        self.assertIsNone(af.matching_process({"kind": "devin"}, rd, procs))

    def test_codex_output_last_message_forms(self):
        rd = Path(self.tmp.name) / "run1"
        ln = {"kind": "codex"}
        quoted = 'codex.exe exec -o "%s"' % (rd / "last_message.md")
        self.assertIsNotNone(af.matching_process(
            ln, rd, [self.proc("codex.exe", quoted)]))
        eqform = 'codex.exe exec --output-last-message=%s' % (
            rd / "last_message.md")
        self.assertIsNotNone(af.matching_process(
            ln, rd, [self.proc("codex.exe", eqform)]))

    def test_unquoted_path_without_spaces(self):
        rd = Path(self.tmp.name) / "plain"
        cmd = "devin.exe --prompt-file %s" % (rd / "PROMPT.txt")
        self.assertIsNotNone(af.matching_process(
            {"kind": "devin"}, rd, [self.proc("devin.exe", cmd)]))

    def test_different_path_no_match(self):
        rd = Path(self.tmp.name) / "run1"
        other = Path(self.tmp.name) / "other" / "PROMPT.txt"
        cmd = 'devin.exe --prompt-file "%s"' % other
        self.assertIsNone(af.matching_process(
            {"kind": "devin"}, rd, [self.proc("devin.exe", cmd)]))


class VerifyTests(FanoutPathsMixin, unittest.TestCase):
    def test_model_exited_before_verification_fails_fast(self):
        rd = af.DEVIN_RUNS / "run-1"
        rd.mkdir(parents=True)
        (rd / "exit_code.txt").write_text("1", encoding="utf-8")
        lanes = [{"lane": "A", "kind": "devin", "runDir": str(rd)}]
        with mock.patch.object(af, "procs", new=lambda *a, **k: []):
            out = af.verify(lanes, 30)
        self.assertEqual(out[0]["state"], "FAILED")
        self.assertEqual(out[0]["reason"], "model_exited_before_verification")

    def test_unresolvable_lane_times_out_to_failed(self):
        lanes = [{"lane": "Z", "kind": "devin", "stem": "nope",
                  "launchedAt": 0}]
        with mock.patch.object(af, "procs", new=lambda *a, **k: []):
            out = af.verify(lanes, 0)
        self.assertEqual(out[0]["state"], "FAILED")
        self.assertEqual(out[0]["reason"], "process_evidence_timeout")


class StatusCommandTests(FanoutPathsMixin, unittest.TestCase):
    JOB = "20260101-000000-abcdef-12345678"

    def write_status(self, lanes):
        d = self.jobs_dir / self.JOB
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text(json.dumps(
            {"job": self.JOB, "lanes": lanes}), encoding="utf-8")

    def test_invalid_job_id_rejected(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = af.cmd_status(SimpleNamespace(job="../escape"))
        self.assertEqual(code, 1)
        self.assertIn("FAILED reason=invalid_job_id", buf.getvalue())

    def test_missing_status_file_via_main(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = af.main(["status", self.JOB])
        self.assertEqual(code, 1)
        self.assertIn("FAILED", buf.getvalue())

    def test_corrupt_status_json_via_main(self):
        d = self.jobs_dir / self.JOB
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text("{bad", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = af.main(["status", self.JOB])
        self.assertEqual(code, 1)
        self.assertIn("FAILED", buf.getvalue())

    def test_status_digest_prints_lane_lines(self):
        rd = Path(self.tmp.name) / "fake-run"
        rd.mkdir()
        self.write_status([
            {"lane": "A", "kind": "devin", "state": "FAILED",
             "reason": "x", "pid": 123, "runDir": str(rd),
             "brief": "b", "evidence": {"created": "c"}},
            {"lane": "B", "kind": "codex", "state": "PENDING",
             "reason": "queued", "pid": None},
            {"lane": "S", "kind": "devin", "subRunId": "bad id!",
             "state": "PENDING", "reason": "q"},
        ])
        with mock.patch.object(af, "procs", new=lambda *a, **k: []):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = af.cmd_status(SimpleNamespace(job=self.JOB))
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("lane=A devin", out)
        self.assertIn("alive=False", out)
        self.assertIn("lane=B codex state=PENDING", out)
        self.assertIn("subRunId=bad id! state=FAILED "
                      "reason=sub_identity_invalid", out)


if __name__ == "__main__":
    unittest.main()
