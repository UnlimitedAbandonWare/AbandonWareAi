"""R7 synthetic-only CLI output contracts; no provider calls."""
import contextlib
import importlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

MARKER = "SYNTHETIC_R7_PRIVATE_MARKER"
CASES = [
    ["--now", MARKER],
    ["--now=" + MARKER],
    ["--unexpected", MARKER],
    [MARKER],
    ["--now", MARKER + "\nSYNTHETIC_SECOND_LINE"],
    ["--now"],
]


class R7CliTest(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("engine_preparation")

    def assert_safe_error(self, code, out, err):
        self.assertEqual(code, 2)
        self.assertEqual(err, "")
        self.assertNotIn(MARKER, out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual(len(out.splitlines()), 1)
        result = json.loads(out)
        self.assertEqual((result["state"], result["reason"]), ("UNKNOWN", "input_invalid"))
        self.assertFalse(result["executionAuthorized"])
        self.assertEqual(result["executionStatus"], "NOT_RUN")

    def test_invalid_arguments_in_process_are_one_safe_json_line(self):
        for args in CASES:
            with self.subTest(args=args), \
                 patch.object(sys, "stdin", io.StringIO('{"items":[{"request":{},"evidence":null}]}')), \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()) as err, \
                 patch("socket.socket", side_effect=AssertionError("no network")), \
                 patch("subprocess.run", side_effect=AssertionError("no dispatch")):
                code = self.module.main(args)
            self.assert_safe_error(code, out.getvalue(), err.getvalue())

    def test_invalid_arguments_real_child_are_one_safe_json_line(self):
        child_code = '''
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import engine_preparation
with patch("socket.socket", side_effect=AssertionError("no network")), patch("subprocess.run", side_effect=AssertionError("no dispatch")):
    sys.exit(engine_preparation.main(sys.argv[2:]))
'''
        for args in CASES:
            with self.subTest(args=args):
                child = subprocess.run([sys.executable, "-B", "-c", child_code,
                                        str(Path(self.module.__file__).parent), *args],
                                       input="{}", text=True, capture_output=True,
                                       encoding="utf-8", timeout=10)
                self.assert_safe_error(child.returncode, child.stdout, child.stderr)

    def test_help_still_exits_successfully(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()) as err, \
             self.assertRaises(SystemExit) as exit_result:
            self.module.main(["--help"])
        self.assertEqual(exit_result.exception.code, 0)
        self.assertIn("--now", out.getvalue())
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
