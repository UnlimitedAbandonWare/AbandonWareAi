"""Focused, hermetic regression tests; never invoke guards or a real runner."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("RECOVERY_SCRIPT", str(
    HERE / "agent_recovery_status.py")))
spec = importlib.util.spec_from_file_location("recovery_under_test", SCRIPT)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class ToolErrorCategoriesTest(unittest.TestCase):
    def classify_exception(self, error):
        with patch.object(recovery.subprocess, "run", side_effect=error):
            return recovery._run(["missing-tool"])[1]

    def test_missing_tool_has_distinct_redacted_reason(self):
        error = self.classify_exception(FileNotFoundError("private command"))
        self.assertEqual(error, "tool-unavailable")

    def test_access_denied_is_preserved(self):
        error = self.classify_exception(PermissionError("private command"))
        self.assertEqual(error, "access-denied")

    def test_timeout_retains_uncertain_execution(self):
        error = self.classify_exception(
            subprocess.TimeoutExpired(["private command"], 1))
        self.assertEqual(error, "execution-unknown:timeout")

    def test_empty_success_output_is_not_run_success(self):
        proc = subprocess.CompletedProcess(["x"], 0, "", "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            self.assertEqual(recovery._run(["x"]), (None, "empty-output(exit=0)"))

    def test_malformed_and_nonfinite_json_are_distinct_from_access_denial(self):
        for text in ("broken", '{"value": NaN}', '{"value": Infinity}'):
            with self.subTest(text=text):
                proc = subprocess.CompletedProcess(["x"], 0, text, "")
                with patch.object(recovery.subprocess, "run", return_value=proc):
                    self.assertEqual(recovery._run(["x"]),
                                     (None, "non-json-output(exit=0)"))

    def test_status_consumes_tool_category_without_user_confirmation_language(self):
        args = type("Args", (), {"root": str(HERE), "skip_lease_scan": False,
                                 "targets": None})()
        with patch.object(recovery, "_run", return_value=(None, "tool-unavailable")):
            out = recovery.cmd_status(args)
        self.assertEqual(out["journals"].get("errorCategory"), "TOOL_UNAVAILABLE")
        self.assertEqual(out["evidenceStatus"], "incomplete")
        self.assertFalse(any("confirmation-required" in a for a in out["nextActions"]))
        self.assertTrue(any("same-scope" in a for a in out["nextActions"]))

    def test_status_preserves_denial_and_does_not_offer_fallback(self):
        args = type("Args", (), {"root": str(HERE), "skip_lease_scan": False,
                                 "targets": None})()
        with patch.object(recovery, "_run", return_value=(None, "access-denied")):
            out = recovery.cmd_status(args)
        self.assertEqual(out["journals"].get("errorCategory"), "ACCESS_DENIED")
        self.assertTrue(any("preserve-denial" in a for a in out["nextActions"]))
        self.assertFalse(any("fallback" in a for a in out["nextActions"]))

    def test_allowed_inventory_exit_and_target_conflict_remain_visible(self):
        payload = {"sourceLeaseBlockingCount": 1, "sourceLeaseActiveCount": 1,
                   "sourceLeaseCorruptCount": 0, "sourceLeaseExpiredCount": 0,
                   "targetConflict": {"allowed": False}}
        proc = subprocess.CompletedProcess(["x"], 7, json.dumps(payload), "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            out = recovery._lease_summary(HERE, "targets.json")
        self.assertIs(out["beginAllowed"], False)
        actions = recovery._next_actions(out, {"status": "ok"}, {"status": "ok"})
        self.assertTrue(any("target-conflict" in a for a in actions))

    def test_unknown_nonzero_exit_is_not_guessed_to_be_a_usage_or_denial(self):
        proc = subprocess.CompletedProcess(["x"], 2, "", "private text")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            self.assertEqual(recovery._run(["x"]),
                             (None, "subprocess-error(exit=2)"))

    def test_reported_failure_kind_is_preserved_but_not_trusted_as_a_grant(self):
        proc = subprocess.CompletedProcess(["x"], 0,
            json.dumps({"status": "error", "reasonCode": "invalid-arguments"}), "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            self.assertEqual(recovery._run(["x"]), (None, "invalid-arguments"))

    def test_http_stop_reasons_never_suggest_another_request(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                proc = subprocess.CompletedProcess(["x"], 0,
                    json.dumps({"status": "error", "httpStatus": code}), "")
                with patch.object(recovery.subprocess, "run", return_value=proc):
                    _, error = recovery._run(["x"])
                self.assertEqual(error, "http-stop:" + str(code))
                summary = recovery._unavailable(error)
                self.assertEqual(summary["errorCategory"], "HTTP_STOP")
                self.assertEqual(summary["nextAction"], "preserve-stop:no-further-request")

    def test_structured_missing_input_remains_a_local_path_problem(self):
        proc = subprocess.CompletedProcess(["x"], 2,
            json.dumps({"status": "error", "reasonCode": "file-not-found"}), "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            data, error = recovery._run(["x"])
        self.assertIsNone(data)
        self.assertEqual(recovery._unavailable(error)["errorCategory"], "FILE_NOT_FOUND")

    def test_zero_search_matches_are_not_turned_into_an_approval_problem(self):
        payload = {"status": "ok", "matchCount": 0}
        proc = subprocess.CompletedProcess(["x"], 0, json.dumps(payload), "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            self.assertEqual(recovery._run(["x"]), (payload, None))

    def test_reported_denial_category_survives_nonzero_exit(self):
        for payload in ({"status": "denied"},
                        {"status": "error", "errorCategory": "ACCESS_DENIED"},
                        {"status": "error", "errorCategory": "HTTP_STOP"}):
            with self.subTest(payload=payload):
                proc = subprocess.CompletedProcess(["x"], 1, json.dumps(payload), "")
                with patch.object(recovery.subprocess, "run", return_value=proc):
                    _, error = recovery._run(["x"])
                self.assertIn(recovery._unavailable(error)["errorCategory"],
                              ("ACCESS_DENIED", "HTTP_STOP"))

    def test_ambiguous_json_cannot_hide_an_http_stop(self):
        proc = subprocess.CompletedProcess(["x"], 0,
            '{"status":"error","httpStatus":403,"httpStatus":200}', "")
        with patch.object(recovery.subprocess, "run", return_value=proc):
            self.assertEqual(recovery._run(["x"]), (None, "non-json-output(exit=0)"))

    def test_incomplete_evidence_keeps_the_dependent_step_waiting(self):
        args = type("Args", (), {"root": str(HERE), "skip_lease_scan": False,
                                 "targets": None})()
        with patch.object(recovery, "_run", return_value=(None, "tool-unavailable")):
            out = recovery.cmd_status(args)
        self.assertTrue(all("dependent-step-waits" in a for a in out["nextActions"]))


class RecordedRunStateTest(unittest.TestCase):
    def observe(self, observation, run_id="fixture-run"):
        output = io.StringIO()
        # A single invocation of the existing recovery CLI must not spawn a child.
        with patch.object(sys, "stdin", io.StringIO(json.dumps(observation))), \
             patch.object(recovery.subprocess, "run", side_effect=AssertionError("child spawned")), \
             patch.object(recovery.subprocess, "Popen", side_effect=AssertionError("child spawned")), \
             contextlib.redirect_stdout(output):
            try:
                code = recovery.main(["observe-run", "--run-id", run_id])
            except SystemExit as error:
                self.fail("observe-run CLI unavailable (exit=" + str(error.code) + ")")
        self.assertEqual(code, 0)
        out = json.loads(output.getvalue())
        self.assertIs(out["executionVerified"], False)
        self.assertIs(out["automaticRetry"], False)
        return out

    def test_live_matching_observation_waits_without_another_child(self):
        out = self.observe({"runId": "fixture-run", "status": "running",
                            "processState": "alive", "identityConfirmed": True})
        self.assertEqual(out["reportedRunState"], "RUNNING")
        self.assertEqual(out["nextAction"], "wait-existing-run")

    def test_absent_pid_alone_does_not_mean_not_run(self):
        out = self.observe({"runId": "fixture-run", "status": "running",
                            "processState": "dead", "identityConfirmed": True})
        self.assertEqual(out["reportedRunState"], "UNKNOWN")
        self.assertEqual(out["nextAction"], "inspect-native-run-status")

    def test_missing_identity_or_orphaned_state_remains_unknown(self):
        for observation in ({"status": "running", "processState": "alive"},
                            {"status": "orphaned", "processState": "dead"},
                            {"status": "running", "processState": "unknown"}):
            with self.subTest(observation=observation):
                out = self.observe({"runId": "fixture-run", **observation})
                self.assertEqual(out["reportedRunState"], "UNKNOWN")

    def test_explicit_unstarted_record_is_distinct_from_unknown(self):
        out = self.observe({"runId": "fixture-run", "status": "not_run",
                            "started": False, "processState": "not-started"})
        self.assertEqual(out["reportedRunState"], "NOT_RUN")
        self.assertEqual(out["nextAction"], "inspect-original-run-request")

    def test_failure_does_not_create_or_authorize_successor(self):
        out = self.observe({"runId": "fixture-run", "status": "failed",
                            "processState": "dead", "identityConfirmed": True,
                            "exitCode": 1})
        self.assertEqual(out["reportedRunState"], "FAILED")
        self.assertEqual(out["nextAction"], "inspect-original-run-request")

    def test_zero_exit_does_not_claim_tests_pass(self):
        out = self.observe({"runId": "fixture-run", "status": "completed",
                            "processState": "dead", "identityConfirmed": True,
                            "exitCode": 0, "tests": 0})
        self.assertEqual(out["reportedRunState"], "COMPLETED")
        self.assertNotIn("PASS", json.dumps(out))

    def test_wrong_run_and_conflicting_terminal_exit_remain_unknown(self):
        for observation in (
            {"runId": "different-run", "status": "running", "processState": "alive",
             "identityConfirmed": True},
            {"runId": "fixture-run", "status": "completed", "exitCode": 1,
             "processState": "dead", "identityConfirmed": True},
            {"runId": "fixture-run", "status": "failed", "exitCode": False,
             "processState": "dead", "identityConfirmed": True},
            {"runId": "fixture-run", "status": "not_run", "started": False,
             "processState": "alive"}):
            with self.subTest(observation=observation):
                self.assertEqual(self.observe(observation)["reportedRunState"], "UNKNOWN")

    def test_denied_or_http_stopped_record_stays_stopped_even_if_running(self):
        for fields in ({"errorCategory": "ACCESS_DENIED"}, {"errorCategory": "HTTP_STOP"},
                       {"status": "denied"}, {"httpStatus": 401},
                       {"httpStatus": 403}, {"httpStatus": 429}):
            with self.subTest(fields=fields):
                out = self.observe({"runId": "fixture-run", "status": "running",
                                    "processState": "alive", "identityConfirmed": True,
                                    **fields})
                self.assertEqual(out["nextAction"], "preserve-stop:no-further-request")
                self.assertEqual(out["reportedRunState"], "UNKNOWN")

    def test_invalid_or_empty_input_returns_redacted_unknown(self):
        for text in ("", "{bad", "[]", '{"x": NaN}'):
            output = io.StringIO()
            with self.subTest(text=text), patch.object(sys, "stdin", io.StringIO(text)), \
                 contextlib.redirect_stdout(output), \
                 patch.object(recovery.subprocess, "run", side_effect=AssertionError("child")):
                try:
                    code = recovery.main(["observe-run", "--run-id", "fixture-run"])
                except SystemExit as error:
                    self.fail("observe-run CLI unavailable (exit=" + str(error.code) + ")")
                self.assertEqual(code, 0)
                out = json.loads(output.getvalue())
                self.assertEqual(out["reportedRunState"], "UNKNOWN")
                self.assertNotIn("{bad", output.getvalue())

    def test_observer_does_not_echo_extra_input(self):
        out = self.observe({"runId": "fixture-run", "status": "unknown",
                            "privatePayload": "synthetic-private-value"})
        self.assertNotIn("synthetic-private-value", json.dumps(out))

    def test_never_started_terminal_observation_stays_unknown(self):
        for status, exit_code in (("completed", 0), ("failed", 7)):
            with self.subTest(status=status):
                out = self.observe({"runId": "fixture-run", "status": status,
                                    "processState": "dead", "identityConfirmed": True,
                                    "started": False, "exitCode": exit_code})
                self.assertEqual(out["reportedRunState"], "UNKNOWN")
                self.assertEqual(out["nextAction"], "inspect-native-run-status")

    def test_size_bounded_deep_json_is_redacted_unknown_in_actual_cli(self):
        text = '{"runId":"fixture-run","payload":' + '[' * 1200 + '0' + ']' * 1200 + '}'
        self.assertLess(len(text), 65536)
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), "observe-run",
                               "--run-id", "fixture-run"], input=text,
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, "deep input must return a diagnostic UNKNOWN")
        out = json.loads(proc.stdout)
        self.assertEqual(out["reportedRunState"], "UNKNOWN")
        self.assertEqual(out["nextAction"], "inspect-native-run-status")
        self.assertIs(out["executionVerified"], False)
        self.assertIs(out["automaticRetry"], False)
        self.assertEqual(proc.stderr, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
