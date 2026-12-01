"""R10 acceptance: runnable synthetic input and comparable measurements."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNNER = HERE / "reproduce_engine_preparation.py"


class R10Test(unittest.TestCase):
    def load_runner(self):
        spec = importlib.util.spec_from_file_location("r10_runner", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        return runner

    def assert_safe_argument_error(self, code, out, err):
        self.assertEqual(code, 2)
        self.assertEqual(err, "")
        self.assertNotIn("SYNTHETIC_REVIEW_PRIVATE_MARKER", out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(len(out.splitlines()), 1)
        got = json.loads(out)
        self.assertEqual((got["state"], got["reason"]), ("UNKNOWN", "input_invalid"))
        self.assertFalse(got["executionAuthorized"])
        self.assertEqual(got["executionStatus"], "NOT_RUN")

    def test_invalid_arguments_in_process_reuse_safe_engine_parser(self):
        runner = self.load_runner()
        marker = "SYNTHETIC_REVIEW_PRIVATE_MARKER"
        for args in (["--unexpected", marker], [marker], ["--input=" + marker], ["--root"]):
            with self.subTest(args=args), \
                 patch("socket.socket", side_effect=AssertionError("no network")), \
                 patch("subprocess.run", side_effect=AssertionError("no dispatch")), \
                 patch.object(Path, "read_bytes", side_effect=AssertionError("no data read")), \
                 patch.object(sys, "stdout", new_callable=io.StringIO) as out, \
                 patch.object(sys, "stderr", new_callable=io.StringIO) as err:
                code = runner.main(args)
            self.assert_safe_argument_error(code, out.getvalue(), err.getvalue())

    def test_invalid_arguments_real_child_cli_do_not_echo_or_trace(self):
        code = '''
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import reproduce_engine_preparation as runner
with patch("socket.socket", side_effect=AssertionError("no network")), patch("subprocess.run", side_effect=AssertionError("no dispatch")), patch.object(Path, "read_bytes", side_effect=AssertionError("no data read")):
    sys.exit(runner.main(sys.argv[2:]))
'''
        marker = "SYNTHETIC_REVIEW_PRIVATE_MARKER"
        for args in (["--unexpected", marker], [marker], ["--input=" + marker], ["--root"]):
            with self.subTest(args=args):
                child = subprocess.run([sys.executable, "-B", "-c", code, str(HERE), *args],
                                       capture_output=True, text=True, encoding="utf-8", timeout=10)
                self.assert_safe_argument_error(child.returncode, child.stdout, child.stderr)

    def test_help_and_keyboard_interrupt_still_propagate(self):
        runner = self.load_runner()
        with patch.object(sys, "stdout", new_callable=io.StringIO) as out, \
             patch.object(sys, "stderr", new_callable=io.StringIO) as err, \
             self.assertRaises(SystemExit) as exit_result:
            runner.main(["--help"])
        self.assertEqual(exit_result.exception.code, 0)
        self.assertIn("--input", out.getvalue())
        self.assertEqual(err.getvalue(), "")
        import engine_preparation as engine
        with patch.object(engine._SafeArgumentParser, "parse_args", side_effect=KeyboardInterrupt()), \
             self.assertRaises(KeyboardInterrupt):
            runner.main([])

    def invoke(self, args):
        self.assertTrue(RUNNER.is_file(), "copyable reproduction runner is missing")
        spec = importlib.util.spec_from_file_location("r10_runner", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no dispatch")), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out:
            self.assertEqual(runner.main(["--root", str(ROOT), *args]), 0)
        return json.loads(out.getvalue())

    def test_generated_input_is_ready_metadata_with_no_authorization(self):
        doc = self.invoke(["--input"])
        sys.path.insert(0, str(ROOT / "scripts"))
        import engine_preparation as engine
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no dispatch")), \
             patch.object(sys, "stdin", io.StringIO(json.dumps(doc))), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out:
            self.assertEqual(engine.main(["--now", "1800000000"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(len(result["decisions"]), 20)
        self.assertEqual((result["evaluationCount"], result["reusedDecisions"]), (1, 19))
        for decision in result["decisions"]:
            self.assertEqual(decision["state"], "READY")
            self.assertFalse(decision["executionAuthorized"])
            self.assertEqual(decision["runtimeState"], "UNKNOWN")

    def test_measurement_preserves_30_rounds_and_actual_lookup_counts(self):
        report = self.invoke([])
        self.assertEqual(len(report["rawRounds"]), 30)
        self.assertEqual(report["executionStatus"], "NOT_RUN")
        self.assertEqual(report["proofProvenance"], "SYNTHETIC_FIXTURE")
        self.assertEqual(len(report["sourceSha256"]), 3)
        for row in report["rawRounds"]:
            self.assertEqual((row["beforeRouteLookups"], row["afterRouteLookups"]), (20, 1))
            self.assertGreaterEqual(row["beforeNs"], 0)
            self.assertGreaterEqual(row["afterNs"], 0)
        self.assertGreaterEqual(report["beforeMedianMs"], 0)
        self.assertGreaterEqual(report["afterMedianMs"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
