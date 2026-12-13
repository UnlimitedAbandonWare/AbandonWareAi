#!/usr/bin/env python3
"""test_devin_computer_browser_escalator.py — Unit tests for the 3-stage escalator."""

import json
import hashlib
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
        self.assertIs(status["non_admin_default"], True)
        self.assertEqual(status["admin_elevation_policy"], "opt_in_os_admin_only")

    def test_default_and_port_conflicts_never_elevate(self):
        for error, opts in [
            ("Permission denied", {}),
            ("Port 18180 already in use", {"elevate_on_permission_error": True}),
            ("Address already in use", {"elevate_on_permission_error": True}),
        ]:
            with self.subTest(error=error), \
                 patch.object(self.escalator, "execute_computer_use_attempt", return_value=(False, "", error, 1)), \
                 patch.object(self.escalator, "execute_admin_elevation") as admin:
                self.escalator.run_escalation_lifecycle(goal="Check dashboard", max_computer_retries=1, **opts)
                admin.assert_not_called()

    def test_local_dashboard_runtime_and_redacted_receipt(self):
        url = "http://[::1]:18190/dashboard?token=synthetic-marker"
        receipt = {"verdict": "PASS", "check": "local-url",
                   "targetSha256": hashlib.sha256(url.encode()).hexdigest(), "httpStatus": 200,
                   "authState": "REUSE_VALID", "domVisible": True, "expectedTextFound": None,
                   "consoleErrorCount": 0, "pageErrorCount": 0, "generations": 0}
        with patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 0, json.dumps(receipt), "")
            result = self.escalator.run_escalation_lifecycle(
                goal="Check local dashboard", url=url, max_computer_retries=0, browser_check="local-url",
            )
            child.assert_called_once()
            self.assertEqual(child.call_args.args[0][-2:], ["--url-smoke", url])
            self.assertEqual(result["overall_status"], "PASS")
            self.assertEqual(result["eligibility"]["selected_runtime"], "playwright")
            self.assertIn("playwright", result["eligibility"]["fallback_order"])
            self.assertNotIn("synthetic-marker", json.dumps(result))
            child.return_value = CompletedProcess([], 0, json.dumps({**receipt, "domVisible": False}), "")
            self.assertFalse(self.escalator.execute_browser_fallback("", url, browser_check="local-url")[0])

    def test_local_url_check_rejects_external_and_credentials(self):
        with patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            for url in ("http://example.org:18190/dashboard", "http://user@localhost:18190/",
                        "http://localhost:18190@evil.example/", "http://localhost/dashboard"):
                with self.subTest(url=url):
                    self.assertEqual(self.escalator.select_browser_runtime(url)["status"], "unavailable")
                    self.assertFalse(self.escalator.execute_browser_fallback("", url, browser_check="local-url")[0])
            child.assert_not_called()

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
            self.assertEqual(pub_sel["antigravity_browser"]["missing_allowlist_host"], "abandonwareai.kro.kr")
            self.assertTrue(pub_sel["playwright"]["eligible"])
            self.assertEqual(pub_sel["selected_runtime"], "playwright")

    @patch.object(ComputerBrowserEscalator, "execute_computer_use_attempt")
    def test_receipt_redacts_secrets_from_subprocess_outputs(self, mock_computer):
        mock_computer.return_value = (
            True,
            "Authorization: Bearer topsecret-sol5-marker\nRESULT: PASS",
            "cookie=secret-cookie-marker",
            0,
        )
        res = self.escalator.run_escalation_lifecycle(goal="Check ui", max_computer_retries=1)
        receipt = next(self.handoff_dir.glob("*/receipt.json")).read_text(encoding="utf-8")
        summary = next(self.handoff_dir.glob("*/summary.md")).read_text(encoding="utf-8")
        self.assertNotIn("topsecret-sol5-marker", json.dumps(res))
        self.assertNotIn("topsecret-sol5-marker", receipt)
        self.assertNotIn("topsecret-sol5-marker", summary)
        self.assertNotIn("secret-cookie-marker", receipt)

    def test_cli_pass_marks_unverified_claim_and_strict_gui_proof_requires_mcp_event(self):
        status = self.escalator.check_tier_status()
        self.assertFalse(status["tier1_computer_use"]["desktop_computer_use_verified"])
        self.assertEqual(status["tier1_computer_use"]["execution_surface"], "codex_cli_exec")

        with patch.object(self.escalator, "execute_computer_use_attempt", return_value=(True, "RESULT: PASS", "", 0)):
            legacy = self.escalator.run_escalation_lifecycle(goal="Native desktop inspect", max_computer_retries=1)
            self.assertEqual(legacy["overall_status"], "PASS")
            self.assertFalse(legacy["desktop_computer_use_verified"])
            self.assertEqual(legacy["computer_use_proof_kind"], "cli_unverified_claim")
            self.assertEqual(legacy["history"][0]["execution_surface"], "codex_cli_exec")

            strict_fail = self.escalator.run_escalation_lifecycle(
                goal="Native desktop inspect", max_computer_retries=1, require_gui_proof=True,
            )
            self.assertEqual(strict_fail["overall_status"], "FAIL")
            self.assertEqual(strict_fail["blocked_reason"], "desktop_gui_receipt_unverified")
            self.assertFalse(strict_fail["desktop_computer_use_verified"])

        fake_repo = Path(self.temp_dir.name) / "repo"
        sess_dir = fake_repo / "data" / "agent-handoff" / "agy-codex" / "20261207-cua-verified"
        sess_dir.mkdir(parents=True)
        (sess_dir / "events.jsonl").write_text(
            json.dumps({
                "type": "item.completed",
                "item": {"type": "mcp_tool_call", "server": "node_repl", "tool": "js", "status": "completed"},
            }) + "\n",
            encoding="utf-8",
        )
        esc_with_repo = ComputerBrowserEscalator(repo_root=fake_repo, handoff_dir=self.handoff_dir)
        banner_out = f"[CODEX GPT-6.2-SOL SUCCESS] Session: {sess_dir}\n--- Output ---\nRESULT: PASS"
        with patch.object(esc_with_repo, "execute_computer_use_attempt", return_value=(True, banner_out, "", 0)):
            strict_ok = esc_with_repo.run_escalation_lifecycle(
                goal="Native desktop inspect", max_computer_retries=1, require_gui_proof=True,
            )
            self.assertEqual(strict_ok["overall_status"], "PASS")
            self.assertTrue(strict_ok["desktop_computer_use_verified"])
            self.assertEqual(strict_ok["computer_use_proof_kind"], "desktop_gui_receipt_verified")

    def test_single_session_computer_use_mutex_blocks_concurrent_foreground_contender(self):
        from scripts.owned_file_lock import owned_file_lock

        shared_locks = Path(self.temp_dir.name) / "shared-locks"
        shared_locks.mkdir(parents=True)
        contender = ComputerBrowserEscalator(handoff_dir=self.handoff_dir, lock_dir=shared_locks)
        with owned_file_lock(shared_locks / "computer-use-foreground.lock", timeout=0), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            res = contender.run_escalation_lifecycle(
                goal="Concurrent GUI attempt", max_computer_retries=2, require_gui_proof=True,
            )
            child.assert_not_called()
            self.assertEqual(res["overall_status"], "FAIL")
            self.assertEqual(res["final_exit_code"], 75)
            self.assertEqual(res["history"][0]["error_preview"], "computer_use_session_busy")

    def test_duplicate_task_and_circular_hop_chain_are_blocked_before_launch(self):
        from scripts.owned_file_lock import owned_file_lock

        shared_locks = Path(self.temp_dir.name) / "task-locks"
        shared_locks.mkdir(parents=True)
        esc = ComputerBrowserEscalator(handoff_dir=self.handoff_dir, lock_dir=shared_locks)

        with patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            cyc = esc.run_escalation_lifecycle(
                goal="Cyclic handoff", max_computer_retries=1, hop_chain=["agy", "codex", "agy"],
            )
            self.assertEqual(cyc["overall_status"], "FAIL")
            self.assertEqual(cyc["blocked_reason"], "circular_delegation_blocked")
            child.assert_not_called()

            with patch.dict("os.environ", {"AWX_ESCALATOR_ACTIVE": "1"}):
                reent = esc.run_escalation_lifecycle(goal="Reentrant call", max_computer_retries=1)
                self.assertEqual(reent["overall_status"], "FAIL")
                self.assertEqual(reent["blocked_reason"], "circular_delegation_blocked")
                child.assert_not_called()

            tid = "agy-cua-task-01"
            t_hash = hashlib.sha256(tid.encode("utf-8")).hexdigest()[:16]
            with owned_file_lock(shared_locks / f"task-{t_hash}.lock", timeout=0):
                dup = esc.run_escalation_lifecycle(goal="Duplicate task", max_computer_retries=1, task_id=tid)
                self.assertEqual(dup["overall_status"], "FAIL")
                self.assertEqual(dup["blocked_reason"], "duplicate_task_in_flight")
                child.assert_not_called()

    def test_browser_first_skips_cli_retries_and_preserves_continuity_envelope(self):
        url = "http://127.0.0.1:18180/chat"
        receipt = {
            "verdict": "PASS", "check": "chat-ui", "url": url,
            "httpStatus": 200, "composerInteraction": True, "sendVisible": True, "blockedRequests": 0,
        }
        with patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
             patch.object(self.escalator, "execute_computer_use_attempt") as mock_cli, \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as mock_pw:
            mock_pw.return_value = CompletedProcess([], 0, json.dumps(receipt), "")
            res = self.escalator.run_escalation_lifecycle(
                goal="Verify /chat composer fast",
                url=url,
                max_computer_retries=2,
                browser_check="chat-ui",
                browser_first=True,
                task_id="agy-codex-cua-20261207",
                owner="agy-carbon",
                commit_sha="7491f893ca8cbe4bb1ef1809d7820bb7f715ab76",
                hop_chain=["agy", "playwright"],
            )
            mock_cli.assert_not_called()
            mock_pw.assert_called_once()
            self.assertEqual(res["overall_status"], "PASS")
            self.assertEqual(res["final_stage"], "STAGE_2_VIRTUAL_BROWSER")
            self.assertEqual(res["computer_use_proof_kind"], "playwright_dom_receipt")
            self.assertEqual(res["continuity"]["task_id"], "agy-codex-cua-20261207")
            self.assertEqual(res["continuity"]["owner"], "agy-carbon")
            self.assertEqual(res["continuity"]["commit_sha"], "7491f893ca8cbe4bb1ef1809d7820bb7f715ab76")
            self.assertEqual(res["continuity"]["state"], "PASS")
            self.assertTrue(res["continuity"]["receipt_path"].startswith("<external-handoff-dir>/"))

    def test_sol05_r1_counterexamples_busy_strict_hop_and_receipt_guards(self):
        from scripts.owned_file_lock import owned_file_lock

        shared_locks = Path(self.temp_dir.name) / "r2-locks"
        shared_locks.mkdir(parents=True)
        url = "http://127.0.0.1:18180/chat"
        pw_receipt = {
            "verdict": "PASS", "check": "chat-ui", "url": url,
            "httpStatus": 200, "composerInteraction": True, "sendVisible": True, "blockedRequests": 0,
        }
        esc = ComputerBrowserEscalator(handoff_dir=self.handoff_dir, lock_dir=shared_locks)

        # (a) Foreground lock busy must NOT be overwritten by Stage 2 browser fallback PASS
        with owned_file_lock(shared_locks / "computer-use-foreground.lock", timeout=0), \
             patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 0, json.dumps(pw_receipt), "")
            busy_res = esc.run_escalation_lifecycle(
                goal="Contended GUI task", url=url, max_computer_retries=1, browser_check="chat-ui",
            )
            child.assert_not_called()
            self.assertEqual(busy_res["overall_status"], "FAIL")
            self.assertEqual(busy_res["final_exit_code"], 75)
            self.assertEqual(busy_res["blocked_reason"], "computer_use_session_busy")

        # (b & c) Inherited cyclic env hop_chain cannot be suppressed by acyclic arg; JWT/secret hops are stripped
        jwt_like = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        with patch.dict("os.environ", {"AWX_ESCALATOR_HOP_CHAIN": "agy,codex,agy"}), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            inh = esc.run_escalation_lifecycle(goal="Inherited cycle", max_computer_retries=1, hop_chain=["local"])
            self.assertEqual(inh["overall_status"], "FAIL")
            self.assertEqual(inh["blocked_reason"], "circular_delegation_blocked")
            child.assert_not_called()

        with patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            sec_hop = esc.run_escalation_lifecycle(goal="Token hop", max_computer_retries=1, hop_chain=["agy", jwt_like])
            self.assertEqual(sec_hop["overall_status"], "FAIL")
            self.assertEqual(sec_hop["blocked_reason"], "circular_delegation_blocked")
            self.assertNotIn(jwt_like.lower(), json.dumps(sec_hop).lower())
            child.assert_not_called()

        # (d1) require_gui_proof=True must NOT pass via browser_check fallback when GUI proof is false
        with patch.object(esc, "execute_computer_use_attempt", return_value=(True, "RESULT: PASS", "", 0)), \
             patch("scripts.devin_computer_browser_escalator.shutil.which", return_value="node"), \
             patch("scripts.devin_computer_browser_escalator.subprocess.run") as child:
            child.return_value = CompletedProcess([], 0, json.dumps(pw_receipt), "")
            strict_with_pw = esc.run_escalation_lifecycle(
                goal="Strict GUI with browser_check", url=url, max_computer_retries=1,
                browser_check="chat-ui", require_gui_proof=True,
            )
            child.assert_not_called()
            self.assertEqual(strict_with_pw["overall_status"], "FAIL")
            self.assertEqual(strict_with_pw["blocked_reason"], "desktop_gui_receipt_unverified")

        # (d2) Missing status, substring server name, and symlinked events.jsonl must all fail GUI receipt check
        fake_repo = Path(self.temp_dir.name) / "repo-r2"
        bad_dir = fake_repo / "data" / "agent-handoff" / "agy-codex" / "20261207-bad-events"
        bad_dir.mkdir(parents=True)
        (bad_dir / "events.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "node_repl", "tool": "js"}}),
                json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "fake_node_repl_helper", "tool": "js", "status": "completed"}}),
            ]) + "\n",
            encoding="utf-8",
        )
        esc_r2 = ComputerBrowserEscalator(repo_root=fake_repo, handoff_dir=self.handoff_dir, lock_dir=shared_locks)
        bad_banner = f"[CODEX GPT-6.2-SOL SUCCESS] Session: {bad_dir}\n--- Output ---\nRESULT: PASS"
        with patch.object(esc_r2, "execute_computer_use_attempt", return_value=(True, bad_banner, "", 0)):
            bad_res = esc_r2.run_escalation_lifecycle(goal="Strict check", max_computer_retries=1, require_gui_proof=True)
            self.assertEqual(bad_res["overall_status"], "FAIL")
            self.assertFalse(bad_res["desktop_computer_use_verified"])

        with patch("scripts.devin_computer_browser_escalator._is_link_or_reparse", side_effect=lambda p: Path(p).name == "events.jsonl"), \
             patch.object(esc_r2, "execute_computer_use_attempt", return_value=(True, bad_banner, "", 0)):
            sym_res = esc_r2.run_escalation_lifecycle(goal="Symlink check", max_computer_retries=1, require_gui_proof=True)
            self.assertEqual(sym_res["overall_status"], "FAIL")

        # Intermediate directory symlink/junction resolving inside allowed root must also fail
        nested_dir = fake_repo / "data" / "agent-handoff" / "agy-codex" / "mid_junction" / "20261207-good-inner"
        nested_dir.mkdir(parents=True)
        (nested_dir / "events.jsonl").write_text(
            json.dumps({
                "type": "item.completed",
                "item": {"type": "mcp_tool_call", "server": "node_repl", "tool": "js", "status": "completed"},
            }) + "\n",
            encoding="utf-8",
        )
        nested_banner = f"[CODEX GPT-6.2-SOL SUCCESS] Session: {nested_dir}\n--- Output ---\nRESULT: PASS"
        with patch("scripts.devin_computer_browser_escalator._is_link_or_reparse", side_effect=lambda p: Path(p).name == "mid_junction"), \
             patch.object(esc_r2, "execute_computer_use_attempt", return_value=(True, nested_banner, "", 0)):
            mid_sym_res = esc_r2.run_escalation_lifecycle(
                goal="Intermediate junction check", max_computer_retries=1, require_gui_proof=True,
            )
            self.assertEqual(mid_sym_res["overall_status"], "FAIL")
            self.assertFalse(mid_sym_res["desktop_computer_use_verified"])


if __name__ == "__main__":
    unittest.main()
