"""Synthetic stdlib tests for scripts/grok_batch_review.py.

All fixtures are temp dirs; dispatcher calls are injected fakes, no subprocess,
no network, no repo files.
Run: python -B -m unittest scripts.test_grok_batch_review
"""
from __future__ import annotations

import builtins
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_batch_review as gbr


@contextmanager
def captured_stdout():
    """Intercept print() during a gbr.main call; yields the collected lines."""
    out = []
    real_print = builtins.print
    builtins.print = out.append
    try:
        yield out
    finally:
        builtins.print = real_print


def make_batch():
    tmp = tempfile.TemporaryDirectory()
    return tmp, Path(tmp.name)


def write_run(batch, name, exit_code=None, result=None, meta=None):
    run = batch / name
    run.mkdir(parents=True, exist_ok=True)
    (run / "meta.json").write_text(json.dumps(meta or {"ok": True}), encoding="utf-8")
    if exit_code is not None:
        (run / "exit_code.txt").write_text(str(exit_code), encoding="ascii")
    if result is not None:
        (run / "last_message.md").write_text(result, encoding="utf-8")
    return run


def write_receipt(batch, role, phase, run_dir=None, reason=None):
    out = batch / "reviews"
    out.mkdir(parents=True, exist_ok=True)
    state = {"phase": phase, "evidenceSha256": "0" * 64, "requestedModel": gbr.REVIEW_MODEL}
    if run_dir is not None:
        state["runDir"] = str(run_dir)
    if reason is not None:
        state["reason"] = reason
    (out / f"dispatch-{role}.json").write_text(json.dumps(state), encoding="utf-8")


def completed_review_dir(tmp_root):
    run = Path(tmp_root) / "review-run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "exit_code.txt").write_text("0", encoding="ascii")
    return run


class PacketTests(unittest.TestCase):
    def test_lane_packet_hashes_result_on_zero_exit(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "20261125-120000-job", exit_code=0, result="done\n")
            row = gbr.batch_packet(batch, ["20261125-120000-job"])[0]
            self.assertEqual(row["exitCode"], 0)
            self.assertEqual(row["result"], "20261125-120000-job/last_message.md")
            self.assertEqual(len(row["sha256"]), 64)
            self.assertEqual(row["grade"] if "grade" in row else gbr.lane_grade(row), "focused")

    def test_missing_exit_code_is_not_run(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "20261125-120001-job")
            row = gbr.batch_packet(batch, ["20261125-120001-job"])[0]
            self.assertIsNone(row["exitCode"])
            self.assertIsNone(row["result"])
            self.assertEqual(gbr.lane_grade(row), "NOT_RUN")

    def test_run_id_filter_and_missing(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            write_run(batch, "run-b", exit_code=1)
            rows = gbr.batch_packet(batch, ["run-b"])
            self.assertEqual([r["run"] for r in rows], ["run-b"])
            with self.assertRaises(SystemExit):
                gbr.batch_packet(batch, ["run-c"])

    def test_non_run_dirs_skipped(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            (batch / "reviews").mkdir(exist_ok=True)
            (batch / "stray").mkdir()
            self.assertEqual([r["run"] for r in gbr.batch_packet(batch, [])], ["run-a"])


class VerdictTests(unittest.TestCase):
    def test_empty_is_hold(self):
        self.assertEqual(gbr.batch_verdict([], {})["verdict"], "HOLD")

    def test_nonzero_exit_fails(self):
        rows = [{"run": "r", "exitCode": 3, "result": None}]
        self.assertEqual(gbr.batch_verdict(rows, {})["verdict"], "FAIL")

    def test_not_run_blocks_done(self):
        rows = [{"run": "a", "exitCode": 0, "result": "a/last_message.md", "sha256": "x"},
                {"run": "b", "exitCode": None, "result": None}]
        verdict = gbr.batch_verdict(rows, {})
        self.assertEqual(verdict["verdict"], "PARTIAL")
        self.assertEqual(verdict["reason"], "lane-not-run")

    def test_all_not_run_is_hold(self):
        rows = [{"run": "a", "exitCode": None, "result": None}]
        self.assertEqual(gbr.batch_verdict(rows, {})["verdict"], "HOLD")

    def test_exit_zero_alone_is_not_pass(self):
        rows = [{"run": "a", "exitCode": 0, "result": None}]
        verdict = gbr.batch_verdict(rows, {})
        self.assertEqual(verdict["verdict"], "PARTIAL")
        self.assertEqual(verdict["reason"], "exit0-no-artifact")

    def test_pending_review_is_hold(self):
        tmp = tempfile.TemporaryDirectory()
        with tmp:
            rows = [{"run": "a", "exitCode": 0, "result": "r", "sha256": "x"}]
            receipts = {"evidence": {"phase": "submitted", "runDir": str(Path(tmp.name) / "gone")},
                        "decision": {"phase": "reserved"}}
            self.assertEqual(gbr.batch_verdict(rows, receipts)["verdict"], "HOLD")

    def test_pass_requires_completed_reviews(self):
        tmp = tempfile.TemporaryDirectory()
        with tmp:
            done = completed_review_dir(tmp.name)
            rows = [{"run": "a", "exitCode": 0, "result": "r", "sha256": "x"}]
            receipts = {role: {"phase": "submitted", "runDir": str(done)} for role in gbr.ROLES}
            verdict = gbr.batch_verdict(rows, receipts)
            self.assertEqual(verdict["verdict"], "PASS")
            self.assertEqual(verdict["reason"], "lanes-verified-reviews-complete")


class ReviewLaneTests(unittest.TestCase):
    def test_dry_run_writes_nothing(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            evidence = gbr.batch_packet(batch, [])
            plan = gbr.review_lanes(batch, evidence, Path(tmp.name), dry_run=True)
            self.assertEqual(set(plan["roles"].values()), {"dispatch"})
            self.assertFalse((batch / "reviews").exists())

    def test_dispatch_submitted_via_fake(self):
        tmp, batch = make_batch()
        with tmp:
            repo = Path(tmp.name) / "repo"
            repo.mkdir()
            write_run(batch, "run-a", exit_code=0, result="x")
            evidence = gbr.batch_packet(batch, [])
            calls = []

            def fake_dispatch(brief, tag, dispatcher, root, timeout=55):
                calls.append((Path(brief).name, tag))
                return {"ok": True, "model": gbr.REVIEW_MODEL,
                        "requestedModel": gbr.REVIEW_MODEL, "runDir": str(repo / tag)}

            plan = gbr.review_lanes(batch, evidence, repo, dispatch=fake_dispatch)
            self.assertEqual(len(calls), 2)
            for role in gbr.ROLES:
                self.assertEqual(plan["roles"][role]["phase"], "submitted")
                self.assertTrue((batch / "reviews" / f"{role}.md").is_file())
            second = gbr.review_lanes(batch, evidence, repo, dispatch=fake_dispatch)
            self.assertEqual(len(calls), 2)  # receipts exist: nothing re-dispatched
            self.assertEqual(second["roles"]["evidence"]["phase"], "submitted")

    def test_denied_and_unconfirmed_phases(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            evidence = gbr.batch_packet(batch, [])
            plan = gbr.review_lanes(
                batch, evidence, Path(tmp.name),
                dispatch=lambda *a, **k: {"ok": False, "reason": "admission"})
            self.assertEqual(plan["roles"]["evidence"]["phase"], "denied")
            self.assertEqual(plan["roles"]["decision"]["phase"], "denied")

    def test_unconfirmed_stops_later_roles(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            evidence = gbr.batch_packet(batch, [])
            plan = gbr.review_lanes(batch, evidence, Path(tmp.name), dispatch=lambda *a, **k: {})
            self.assertEqual(plan["roles"]["evidence"]["phase"], "unconfirmed")
            self.assertNotIn("decision", plan["roles"])


class CliTests(unittest.TestCase):
    def test_self_test_json(self):
        with captured_stdout() as out:
            code = gbr.main(["self-test", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out[0])
        self.assertTrue(payload["ok"])
        self.assertTrue(all(row["ok"] for row in payload["checks"]))

    def test_verdict_cli_pass(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            done = completed_review_dir(tmp.name)
            for role in gbr.ROLES:
                write_receipt(batch, role, "submitted", run_dir=done)
            with captured_stdout():
                self.assertEqual(gbr.main(["verdict", "--batch-dir", str(batch), "--json"]), 0)
            saved = json.loads((batch / "reviews" / "verdict.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["verdict"], "PASS")

    def test_verdict_cli_exit_one_on_partial(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0)
            with captured_stdout():
                self.assertEqual(gbr.main(["verdict", "--batch-dir", str(batch), "--json"]), 1)

    def test_status_cli(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            write_receipt(batch, "evidence", "denied", reason="admission")
            with captured_stdout() as out:
                code = gbr.main(["status", "--batch-dir", str(batch), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out[0])
            self.assertEqual(payload["lanes"][0]["grade"], "focused")
            self.assertEqual(payload["roles"]["evidence"], "denied")
            self.assertEqual(payload["roles"]["decision"], "missing")

    def test_review_cli_dry_run(self):
        tmp, batch = make_batch()
        with tmp:
            write_run(batch, "run-a", exit_code=0, result="x")
            with captured_stdout() as out:
                code = gbr.main(["review", "--batch-dir", str(batch), "--dry-run", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out[0])["ok"])
            self.assertFalse((batch / "reviews").exists())

    def test_review_cli_no_runs(self):
        tmp, batch = make_batch()
        with tmp:
            with captured_stdout() as out:
                code = gbr.main(["review", "--batch-dir", str(batch), "--json"])
            self.assertEqual(code, 2)
            self.assertFalse(json.loads(out[0])["ok"])


if __name__ == "__main__":
    unittest.main()
