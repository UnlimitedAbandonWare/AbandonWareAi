"""Regression tests for measurement coverage and the campaign clock."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from campaign import metrics, offsets, report_for, sample


class CampaignContractTest(unittest.TestCase):
    def test_missing_cases_cannot_score_perfect(self):
        result = metrics(3, 2, 2, 0)
        self.assertEqual(result["status"], "NOT_RUN")
        self.assertIsNone(result["score"])
        self.assertEqual(result["coverage"], 2 / 3)

    def test_observed_failure_survives_missing_cases(self):
        result = metrics(3, 2, 1, 1)
        self.assertEqual(result["status"], "FAIL")
        self.assertIsNone(result["score"])

    def test_surplus_and_zero_cases_never_pass(self):
        for observed in (0, 3):
            self.assertNotEqual(metrics(2, observed, observed, 0)["status"], "PASS")

    def test_complete_shows_full_score(self):
        self.assertEqual(metrics(2, 2, 2, 0)["score"], 100.0)

    def test_120_minute_schedule_reserves_final_sample_runtime(self):
        self.assertEqual(offsets(7200, 1800), [0, 1800, 3600, 5400, 7080])
        self.assertEqual(offsets(0, 1800), [0])

    def test_same_number_of_wrong_checks_cannot_pass(self):
        for group, count in (("search", 5), ("g2", 6)):
            output = json.dumps({"checks": [
                {"id": f"unrelated-{number}", "passed": True} for number in range(count)
            ]})
            result = report_for(group, count, 0, output)
            self.assertEqual(result["status"], "FAIL")
            self.assertIsNone(result["score"])


class ChatReceiptTest(unittest.TestCase):
    RUN_ID = "fixture-run-1"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        root_patch = patch("campaign.ROOT", root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.evidence = root / "browser-agent-fixture.json"

    @staticmethod
    def cell(scenario, verdict="PASS", observed=True):
        return {"scenario": scenario, "verdict": verdict, "observed": observed}

    @staticmethod
    def receipt(run, evidence, cells, top="PASS", suite="PASS"):
        summary = {"run": run, "evidence": {"json": str(evidence)}, "verdict": top,
                   "suites": [{"id": "fault", "verdict": suite}]}
        detail = {**summary, "schema": "awx.codex-browser-agent.v1", "mode": "offline-synthetic",
                  "dryRun": False, "suites": [{**summary["suites"][0], "cells": cells}]}
        return summary, detail

    def evaluate(self, summary, detail, code=0):
        self.evidence.write_text(json.dumps(detail), encoding="utf-8")
        return report_for("chat", 2, code, json.dumps(summary), chat_run=self.RUN_ID,
                          chat_evidence=self.evidence)

    def test_scenario_coverage_and_order(self):
        cells = [self.cell("error-late"), self.cell("cancel-late")]
        for count, top, suite, code, status in (
            (0, "PARTIAL", "NOT_RUN", 4, "NOT_RUN"),
            (1, "PARTIAL", "PARTIAL", 4, "NOT_RUN"),
            (2, "PASS", "PASS", 0, "PASS"),
            (3, "PASS", "PASS", 0, "FAIL"),
        ):
            for order in (cells, cells[::-1]):
                with self.subTest(count=count, first=order[0]["scenario"]):
                    selected = (order + order)[:count]
                    summary, detail = self.receipt(self.RUN_ID, self.evidence, selected, top, suite)
                    result = self.evaluate(summary, detail, code)
                    self.assertEqual(result["status"], status)
                    self.assertEqual(result["score"], 100.0 if count == 2 else None)

    def test_duplicate_error_late_cannot_replace_cancel_late(self):
        summary, detail = self.receipt(self.RUN_ID, self.evidence, [self.cell("error-late")] * 2)
        result = self.evaluate(summary, detail)
        self.assertEqual((result["status"], result["reason"]), ("FAIL", "chat_cell_set_invalid"))
        self.assertIsNone(result["score"])

    def test_explicit_unobserved_failure_is_fail(self):
        cells = [self.cell("error-late"), self.cell("cancel-late", "FAIL", False)]
        summary, detail = self.receipt(self.RUN_ID, self.evidence, cells, "FAIL", "FAIL")
        result = self.evaluate(summary, detail, 1)
        self.assertEqual((result["status"], result["reason"]), ("FAIL", "chat_scenario_failure"))
        self.assertEqual((result["observed"], result["passed"]), (1, 1))
        self.assertIsNone(result["score"])

    def test_mismatched_summary_cannot_read_claimed_path(self):
        for run, path, reason in (("other-run", self.evidence, "chat_run_mismatch"),
                                  (self.RUN_ID, self.evidence.with_name("other.json"), "chat_evidence_path_mismatch")):
            summary, _ = self.receipt(run, path, [])
            with self.subTest(reason=reason), patch.object(Path, "read_text") as read:
                result = report_for("chat", 2, 0, json.dumps(summary), chat_run=self.RUN_ID,
                                    chat_evidence=self.evidence)
                read.assert_not_called()
                self.assertEqual((result["status"], result["reason"]), ("FAIL", reason))
                self.assertIsNone(result["score"])

    def test_invalid_receipts_have_no_score(self):
        cells = [self.cell("error-late"), self.cell("cancel-late")]
        summary, detail = self.receipt(self.RUN_ID, self.evidence, cells)
        suite = detail["suites"][0]
        for bad, code in (
            ({**detail, "run": "other-run"}, 0),
            ({**detail, "suites": [suite, suite]}, 0),
            ({**detail, "suites": [{"id": "fault", "verdict": "PASS"}]}, 0),
            ({**detail, "suites": [{**suite, "cells": [self.cell("unrelated"), cells[0]]}]}, 0),
            ({**detail, "suites": [{**suite, "cells": [cells[0], self.cell("cancel-late", observed=False)]}]}, 0),
            ({**detail, "suites": [{**suite, "verdict": "FAIL"}]}, 0),
            ({**detail, "verdict": "PARTIAL"}, 0),
            (detail, 1),
        ):
            with self.subTest(bad=bad, code=code):
                result = self.evaluate(summary, bad, code)
                self.assertEqual(result["status"], "FAIL")
                self.assertIsNone(result["score"])
        result = self.evaluate({**summary, "verdict": "FAIL"}, detail)
        self.assertEqual((result["status"], result["score"]), ("FAIL", None))

    def test_cut_evidence_differs_from_runner_absence(self):
        summary, _ = self.receipt(self.RUN_ID, self.evidence, [])
        self.evidence.write_text('{"suites":', encoding="utf-8")
        cut = report_for("chat", 2, 0, json.dumps(summary), chat_run=self.RUN_ID, chat_evidence=self.evidence)
        self.assertEqual((cut["status"], cut["reason"], cut["score"]), ("FAIL", "chat_evidence_unreadable", None))
        unstarted = report_for("chat", 2, 127, "", chat_run=self.run)
        unknown = report_for("chat", 2, 124, "", chat_run=self.run)
        self.assertEqual((unstarted["status"], unstarted["reason"]), ("NOT_RUN", "chat_runner_not_run"))
        self.assertEqual((unknown["status"], unknown["reason"]), ("NOT_RUN", "chat_evidence_unknown"))

    def test_sample_binds_receipt_to_its_own_ledger(self):
        campaign_dir = self.evidence.parent / "campaign-fixture"
        campaign_dir.mkdir()
        cells = [self.cell("error-late"), self.cell("cancel-late")]

        def runner(_root, args):
            if "--offline-synthetic" not in args:
                return 127, "", 0
            run = args[args.index("--run") + 1]
            ledger = args[args.index("--ledger") + 1]
            path = ledger / "evidence" / self.evidence.name
            path.parent.mkdir(parents=True)
            summary, detail = self.receipt(run, path, cells)
            path.write_text(json.dumps(detail), encoding="utf-8")
            if run.endswith("-2"):
                duplicate = path.with_name("browser-agent-duplicate.json")
                duplicate.write_text(json.dumps(detail), encoding="utf-8")
            return 0, json.dumps(summary), 0

        with patch("campaign_core.run_node", side_effect=runner):
            accepted = sample(campaign_dir, Path("unused-config"), 1, 0)["results"]["chat"]
            ambiguous = sample(campaign_dir, Path("unused-config"), 2, 0)["results"]["chat"]
        self.assertEqual((accepted["status"], accepted["score"]), ("PASS", 100.0))
        self.assertEqual((ambiguous["status"], ambiguous["score"]), ("FAIL", None))


if __name__ == "__main__":
    unittest.main()
