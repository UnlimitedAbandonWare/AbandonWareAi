import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import build_error_mitigator as mitigator


SCRIPT = Path(mitigator.__file__).resolve()


class SpringCycleRecoveryTest(unittest.TestCase):
    def test_classifies_spring_cycle_failures(self):
        cases = {
            "gradle_lock_busy": "Timeout waiting to lock execution history cache. It is currently in use.",
            "compile_error": "Execution failed for task ':compileJava'.\nerror: cannot find symbol",
            "port_in_use": "Web server failed to start. Port 25099 was already in use.",
            "stale_jar_mismatch": "STALE_BUILD_ID: artifact and live build ID mismatch",
            "jvm_startup_crash": "Error: Could not create the Java Virtual Machine.",
            "health_timeout": "debug_health_timeout",
        }
        for expected, log in cases.items():
            with self.subTest(expected=expected):
                diagnosis = mitigator.classify_spring_cycle_failure(log, 1)
                self.assertEqual(expected, diagnosis["failureClass"])
                self.assertEqual(
                    {"failureClass", "retryable", "maxRetries", "recommendedAction",
                     "recommendedCommand", "doNotRetryReason"}, set(diagnosis),
                )
                self.assertEqual(int(diagnosis["retryable"]), diagnosis["maxRetries"])
                self.assertTrue(diagnosis["recommendedAction"])

    def test_auth_status_takes_precedence_and_is_never_retried(self):
        for code, log_status in (
            (401, "HTTP/1.1 401 Unauthorized"),
            (403, "terminal_http_403"),
            (429, "httpStatus=429"),
        ):
            for log, exit_code in ((log_status, 1), ("", code)):
                with self.subTest(code=code, log=log):
                    diagnosis = mitigator.classify_spring_cycle_failure(
                        "Timeout waiting to lock cache\n" + log, exit_code
                    )
                    self.assertEqual("auth_rate_limit_no_retry", diagnosis["failureClass"])
                    self.assertIs(diagnosis["retryable"], False)
                    self.assertEqual(0, diagnosis["maxRetries"])
                    self.assertTrue(diagnosis["doNotRetryReason"])
                    self.assertIsNone(diagnosis["recommendedCommand"])

    def test_bare_source_line_number_does_not_mask_compile_error(self):
        diagnosis = mitigator.classify_spring_cycle_failure("Foo.java:429: error: cannot find symbol")
        self.assertEqual("compile_error", diagnosis["failureClass"])

    def test_unknown_failure_never_retries(self):
        diagnosis = mitigator.classify_spring_cycle_failure("unknown failure", 1)
        self.assertEqual("unknown", diagnosis["failureClass"])
        self.assertFalse(diagnosis["retryable"])

    def run_diagnose(self, *args, log=None, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--diagnose", *args],
            cwd=cwd, input=log, capture_output=True, text=True, encoding="utf-8", timeout=10,
        )

    def test_cli_diagnoses_stdin_and_does_not_echo_input(self):
        result = self.run_diagnose("--exit-code", "429", "--json", log="private-line-fixture")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("auth_rate_limit_no_retry", json.loads(result.stdout)["failureClass"])
        self.assertNotIn("private-line-fixture", result.stdout)

    def test_cli_diagnoses_file_without_writing_mitigation_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "build.log"
            log.write_text("Address already in use", encoding="utf-8")
            result = self.run_diagnose("--log-file", str(log), "--json", cwd=directory)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("port_in_use", json.loads(result.stdout)["failureClass"])
            self.assertEqual([log], list(Path(directory).iterdir()))


if __name__ == "__main__":
    unittest.main()
