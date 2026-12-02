"""Offline checks for OAuth-path-absent classification in run_verified_command.

A failed run whose own captured output declares there is no selectable OAuth
path is a policy/environment stop: verdict NOT_RUN, reason OAUTH_PATH_ABSENT.
Every other non-zero exit stays a failure. No test here launches a live
command, opens a port or touches credentials; the retry gate is exercised only
through synthetic run records and a mocked pid probe.
"""
import importlib.util
import inspect
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "runner", Path(__file__).with_name("run_verified_command.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

# Real producer lines for "no selectable OAuth path", copied as constants so
# the test never runs the producers themselves.
GENERATION_BLOCKED = (
    '{"verdict":"BLOCKED_API","run":"cba-fix","suites":['
    '{"id":"focus","verdict":"NOT_RUN","reasons":["api_blocked:no_selectable_api_model"]}]}')
OAUTH_SMOKE_NONE = ("[AWX][chatgpt-oauth][catalog] reachable=true oauthSelectable=0\n"
                    "[AWX][chatgpt-oauth] verdict=none_selectable "
                    "(rows present but not selectable - check credentials/models sync)")
OAUTH_SMOKE_ABSENT = "[AWX][chatgpt-oauth] verdict=catalog_absent"
CATALOG_DETAIL = "no selectable oauth/llmrouter candidates; default count=0"
ANSI_SIGNAL = "prefix \x1b[31mapi_blocked:no_selectable_api_model\x1b[0m suffix"
EXPLICIT_REASON = '{"verdict":"NOT_RUN","reason":"OAUTH_PATH_ABSENT"}'


def report(status="failed", exit_code=3, **fields):
    base = {"status": status, "exitCode": exit_code, "failures": []}
    base.update(fields)
    return base


class OAuthAbsentSignalsTest(unittest.TestCase):
    def test_no_selectable_oauth_path_output_is_not_run(self):
        for log in (GENERATION_BLOCKED, OAUTH_SMOKE_NONE, OAUTH_SMOKE_ABSENT,
                    CATALOG_DETAIL, ANSI_SIGNAL, EXPLICIT_REASON):
            with self.subTest(log=log[:40]):
                verdict = runner.oauth_absent_verdict(report(), log)
                self.assertIsNotNone(verdict)
                self.assertEqual(
                    (verdict["status"], verdict["verdict"], verdict["reason"]),
                    ("not_run", "NOT_RUN", "OAUTH_PATH_ABSENT"))

    def test_verdict_never_claims_pass_or_success_exit(self):
        verdict = runner.oauth_absent_verdict(report(exit_code=4), GENERATION_BLOCKED)
        self.assertNotIn(verdict["status"], ("passed",))
        self.assertEqual(verdict["verdict"], "NOT_RUN")

    def test_report_input_is_not_mutated(self):
        source = report()
        runner.oauth_absent_verdict(source, GENERATION_BLOCKED)
        self.assertEqual(source, report())


class OtherNonZeroStaysFailureTest(unittest.TestCase):
    def test_unrelated_failure_output_is_not_reclassified(self):
        for log in ("", "BUILD FAILED", "exit 2",
                    "api_blocked:all_candidates_failed",
                    "reasonCode=chatgpt_oauth_request_failed",
                    "reasonCode=chatgpt_oauth_deadline_exhausted",
                    "chatgpt_oauth_credential_unavailable",
                    '{"verdict":"NOT_RUN","reason":"port_lease:busy"}',
                    '{"verdict":"FAIL","reasons":["oauth_token_expired"]}'):
            with self.subTest(log=log[:40]):
                self.assertIsNone(runner.oauth_absent_verdict(report(exit_code=2), log))

    def test_only_failed_status_reclassifies(self):
        for status, code in (("passed", 0), ("interrupted", None),
                             ("evidence_incomplete", 0), ("launch_failed", None),
                             ("execution_unconfirmed", None), ("running", None)):
            with self.subTest(status=status):
                self.assertIsNone(runner.oauth_absent_verdict(
                    report(status=status, exit_code=code), GENERATION_BLOCKED))


class WiringTest(unittest.TestCase):
    """Static wiring: the classifier is applied before verificationExitCode."""

    def test_run_applies_classifier_in_finalize_path(self):
        source = inspect.getsource(runner.run)
        hook = source.index("oauth_absent_verdict(report")
        gate = source.index('report["verificationExitCode"]')
        self.assertLess(hook, gate)

    def test_summary_and_status_expose_verdict_fields(self):
        main_source = inspect.getsource(runner.run_status)
        self.assertIn('"verdict"', main_source)
        self.assertIn('"reason"', main_source)


class RetryGateNotWeakenedTest(unittest.TestCase):
    """claim_retry keeps its existing fences; mocks only, no live process."""

    def prior(self, directory, **fields):
        record = {"runId": "prior-run", "status": "failed", "pid": 424242,
                  "exitCode": 3, "endedAt": "2026-01-01T00:00:00+00:00",
                  "cwd": str(directory), "commandArgv": ["fixture"],
                  "commandSha256": runner.hashlib.sha256(b'["fixture"]').hexdigest()}
        record.update(fields)
        previous = Path(directory) / "previous"
        previous.mkdir()
        (previous / "run.json").write_text(json.dumps(record))
        return previous

    def test_execution_unconfirmed_prior_still_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = self.prior(directory, status="execution_unconfirmed")
            with self.assertRaises(ValueError) as held:
                runner.claim_retry(previous, ["fixture"], Path(directory),
                                   Path(directory) / "retry", "new-run")
            self.assertIn("unconfirmed", str(held.exception))

    def test_alive_prior_pid_still_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = self.prior(directory)
            with patch.object(runner, "pid_alive", return_value=True), \
                    self.assertRaises(ValueError) as held:
                runner.claim_retry(previous, ["fixture"], Path(directory),
                                   Path(directory) / "retry", "new-run")
            self.assertIn("retry-process-exit-unconfirmed", str(held.exception))

    def test_not_run_prior_is_gated_like_any_finalized_run(self):
        with tempfile.TemporaryDirectory() as directory:
            previous = self.prior(directory, status="not_run",
                                  verdict="NOT_RUN", reason="OAUTH_PATH_ABSENT")
            with patch.object(runner, "pid_alive", return_value=False):
                claim = runner.claim_retry(previous, ["fixture"], Path(directory),
                                           Path(directory) / "retry", "new-run")
            self.assertEqual(claim["previousStatus"], "not_run")
            saved = json.loads((previous / "run.json").read_text())
            self.assertEqual(saved["retryClaim"]["runId"], "new-run")


if __name__ == "__main__":
    unittest.main()
