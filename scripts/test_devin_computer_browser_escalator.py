#!/usr/bin/env python3
"""test_devin_computer_browser_escalator.py — Unit tests for the 3-stage escalator."""

import json
from datetime import datetime
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from scripts.devin_computer_browser_escalator import ComputerBrowserEscalator


class TestComputerBrowserEscalator(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.handoff_dir = Path(self.temp_dir.name) / "handoff"
        self.escalator = ComputerBrowserEscalator(handoff_dir=self.handoff_dir)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_status_inspection(self):
        status = self.escalator.check_tier_status()
        self.assertIn("tier1_computer_use", status)
        self.assertIn("tier2_virtual_browser", status)
        self.assertIn("tier3_admin_relay", status)
        self.assertEqual(status["tier1_computer_use"]["default_model"], "gpt-6.2-sol")
        self.assertEqual(status["tier1_computer_use"]["reasoning_effort"], "ultra")

    @patch.object(ComputerBrowserEscalator, "execute_computer_use_attempt")
    def test_stage_1_computer_use_success(self, mock_computer):
        mock_computer.return_value = (True, "RESULT: PASS UI clicked", "", 0)
        res = self.escalator.run_escalation_lifecycle(goal="UI 버튼 클릭", max_computer_retries=2)
        self.assertEqual(res["overall_status"], "PASS")
        self.assertEqual(res["final_stage"], "STAGE_1_COMPUTER_USE")
        self.assertEqual(len(res["history"]), 1)

    def test_stage_1_requires_task_result_instead_of_wrapper_banner(self):
        banner = "[CODEX SOL 6.2 ULTRA SUCCESS]\n--- Output ---\n"
        with patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 0, banner + "The window was occluded.", "")
            self.assertFalse(self.escalator.execute_computer_use_attempt("Click composer", 1)[0])
            child.return_value = CompletedProcess([], 0, banner + "Clicked composer.\nRESULT: PASS\n", "")
            self.assertTrue(self.escalator.execute_computer_use_attempt("Click composer", 1)[0])

    @patch.object(ComputerBrowserEscalator, "execute_admin_elevation")
    @patch.object(ComputerBrowserEscalator, "execute_computer_use_attempt")
    def test_verified_stage_1_does_not_run_recovery_for_diagnostic_text(self, mock_computer, mock_admin):
        mock_computer.return_value = (True, "Recovered from access denied.\nRESULT: PASS", "", 0)
        mock_admin.return_value = (True, "recovered", "", 0)
        result = self.escalator.run_escalation_lifecycle(goal="Check composer", max_computer_retries=1)
        self.assertEqual(result["overall_status"], "PASS")
        mock_admin.assert_not_called()

    @patch.object(ComputerBrowserEscalator, "execute_browser_fallback")
    @patch.object(ComputerBrowserEscalator, "execute_computer_use_attempt")
    def test_stage_2_browser_fallback_after_computer_retries(self, mock_computer, mock_browser):
        # Computer use fails twice
        mock_computer.return_value = (False, "", "Coordinate miss, window occluded", 1)
        # Browser fallback succeeds
        mock_browser.return_value = (True, "[VIRTUAL BROWSER RESOLVED] DOM element found", "", 0)

        res = self.escalator.run_escalation_lifecycle(goal="버튼 클릭", max_computer_retries=2)
        self.assertEqual(res["overall_status"], "PASS")
        self.assertEqual(res["final_stage"], "STAGE_2_VIRTUAL_BROWSER")
        self.assertEqual(len(res["history"]), 3)  # 2 computer attempts + 1 browser attempt
        self.assertEqual(res["history"][0]["stage"], "STAGE_1_COMPUTER_USE")
        self.assertEqual(res["history"][1]["stage"], "STAGE_1_COMPUTER_USE")
        self.assertEqual(res["history"][2]["stage"], "STAGE_2_VIRTUAL_BROWSER")

    def test_stage_2_rejects_unobserved_goals_without_launching_a_probe(self):
        with patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 0, '{"verdict":"PLANNED"}', "")
            result = self.escalator.run_escalation_lifecycle(
                goal="Check SSE terminal", max_computer_retries=0,
                elevate_on_permission_error=False,
            )
        self.assertEqual(result["overall_status"], "FAIL")
        self.assertFalse(result["history"][-1]["success"])
        child.assert_not_called()

    def test_stage_2_accepts_only_a_matching_observed_chat_check(self):
        target = "https://abandonwareai.kro.kr/chat"
        proof = {"verdict": "PASS", "check": "chat-ui", "url": target,
                 "httpStatus": 200, "composerInteraction": True, "sendVisible": True,
                 "blockedRequests": 0}
        cases = [
            (0, proof, True),
            (9, proof, False),
            (0, {**proof, "verdict": "PLANNED"}, False),
            (0, {**proof, "url": "http://127.0.0.1:18180/chat"}, False),
            (0, {**proof, "composerInteraction": False}, False),
            (0, {**proof, "blockedRequests": -1}, False),
            (0, {"httpStatus": 200}, False),
        ]
        for exit_code, payload, expected in cases:
            with self.subTest(exit_code=exit_code, payload=payload):
                with patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
                     patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
                    child.return_value = CompletedProcess([], exit_code, json.dumps(payload), "")
                    result = self.escalator.run_escalation_lifecycle(
                        goal="Check composer interaction", url=target,
                        max_computer_retries=0, browser_check="chat-ui",
                        elevate_on_permission_error=False,
                    )
                self.assertEqual(result["overall_status"], "PASS" if expected else "FAIL")
                self.assertEqual(child.call_args.args[0][-2:], ["--chat-ui-smoke", target])
                if expected:
                    self.assertEqual(json.loads(result["final_output"]), proof)

    @patch.object(ComputerBrowserEscalator, "execute_admin_elevation")
    @patch.object(ComputerBrowserEscalator, "execute_browser_fallback")
    def test_stage_2_permission_error_does_not_elevate(self, mock_browser, mock_admin):
        mock_browser.return_value = (False, "", "Access denied", 9)
        mock_admin.return_value = (True, "recovered", "", 0)
        result = self.escalator.run_escalation_lifecycle(goal="Check composer", max_computer_retries=0)
        self.assertEqual(result["overall_status"], "FAIL")
        self.assertEqual(result["final_exit_code"], 9)
        mock_admin.assert_not_called()

    def test_same_second_runs_keep_distinct_receipts(self):
        with patch("scripts.devin_computer_browser_escalator.dt.datetime") as clock:
            clock.now.return_value = datetime(2026, 1, 1, 12, 0, 0)
            first = self.escalator.run_escalation_lifecycle(goal="First check", max_computer_retries=0)
            second = self.escalator.run_escalation_lifecycle(goal="Second check", max_computer_retries=0)
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(len(list(self.handoff_dir.glob("*/receipt.json"))), 2)

    def test_rejected_url_is_omitted_from_stage_2_receipt(self):
        marker = "unapproved-query-value"
        url = "https://abandonwareai.kro.kr/chat?probe=" + marker
        with patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 2, '{"verdict":"FAIL"}', "")
            result = self.escalator.run_escalation_lifecycle(
                goal="Check composer", url=url, max_computer_retries=0, browser_check="chat-ui",
            )
        self.assertEqual(result["overall_status"], "FAIL")
        self.assertNotIn(marker, json.dumps(result))
        receipt = next(self.handoff_dir.glob("*/receipt.json"))
        self.assertNotIn(marker, receipt.read_text(encoding="utf-8"))
        child.assert_not_called()

    @patch.object(ComputerBrowserEscalator, "execute_admin_elevation")
    @patch.object(ComputerBrowserEscalator, "execute_computer_use_attempt")
    def test_stage_3_admin_elevation_trigger(self, mock_computer, mock_admin):
        # Computer use fails with permission error
        mock_computer.return_value = (False, "", "Access is denied (0x80070005) Requires elevation", 5)
        mock_admin.return_value = (True, '{"exit_code": 0, "is_admin": true}', "", 0)

        res = self.escalator.run_escalation_lifecycle(
            goal="서비스 재시작", max_computer_retries=1, elevate_on_permission_error=True
        )
        self.assertIn("STAGE_3_ADMIN_ELEVATION", [h["stage"] for h in res["history"]])
        # Receipt file exists
        receipts = list(self.handoff_dir.glob("*/receipt.json"))
        self.assertTrue(len(receipts) > 0)

    def test_scope_eligibility_separates_allowlist_from_public_playwright(self):
        allowlist = Path(self.temp_dir.name) / "allowlist.txt"
        allowlist.write_text("http://localhost\nhttp://127.0.0.1\n", encoding="utf-8")
        esc = ComputerBrowserEscalator(handoff_dir=self.handoff_dir, allowlist_path=allowlist)
        with patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"):
            local_sel = esc.select_browser_runtime("http://127.0.0.1:18180/chat", goal="Check local /chat")
            self.assertTrue(local_sel["antigravity_browser"]["eligible"])
            self.assertTrue(local_sel["playwright"]["eligible"])

            pub_sel = esc.select_browser_runtime("https://abandonwareai.kro.kr/chat", goal="Check public /chat")
            self.assertFalse(pub_sel["antigravity_browser"]["eligible"])
            self.assertEqual(pub_sel["antigravity_browser"]["blocked_reason"], "origin_not_in_allowlist")
            self.assertTrue(pub_sel["playwright"]["eligible"])
            self.assertEqual(pub_sel["selected_runtime"], "playwright")


if __name__ == "__main__":
    unittest.main()
