"""test_vibe_test_sieve.py — sieve wrapper: pass/fail/huge/timeout/exit-code.

Run: python -B -m unittest scripts/test_vibe_test_sieve.py
Each case runs the tool via subprocess in a temp --log-dir; never touches the
real var/vibe-runs tree or the network.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import vibe_test_sieve  # noqa: E402

TOOL = ROOT / "scripts" / "vibe_test_sieve.py"
PY = sys.executable


def child(code):
    return [PY, "-B", "-c", code]


class SieveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vibe-sieve-test-")
        self.log_dir = Path(self.tmp.name) / "runs"

    def tearDown(self):
        self.tmp.cleanup()

    def sieve(self, args, timeout=120):
        return subprocess.run(
            [PY, "-B", str(TOOL), "--log-dir", str(self.log_dir)] + args,
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout)

    def logs(self):
        return sorted(self.log_dir.glob("*.log"))

    def test_pass_exit0_and_log(self):
        p = self.sieve(["--"] + child("print('OK')"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("exit=0", p.stdout)
        self.assertLessEqual(len(p.stdout.splitlines()), 40)
        logs = self.logs()
        self.assertEqual(len(logs), 1)
        self.assertIn("OK", logs[0].read_text(encoding="utf-8"))

    def test_fail_surfaces_error_and_exit_code(self):
        code = ("for i in range(5): print('noise', i)\n"
                "print('FAIL: test_thing (x.Test)')\n"
                "import sys; sys.exit(3)")
        p = self.sieve(["--"] + child(code))
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertIn("exit=3", p.stdout)
        self.assertIn("FAIL: test_thing", p.stdout)
        self.assertLessEqual(len(p.stdout.splitlines()), 40)

    def test_exit_code_propagates_7(self):
        p = self.sieve(["--"] + child("import sys; sys.exit(7)"))
        self.assertEqual(p.returncode, 7, p.stdout + p.stderr)
        self.assertIn("exit=7", p.stdout)

    def test_huge_output_capped_full_log_saved(self):
        code = ("for i in range(300): print('line %04d' % i)\n"
                "print('boom.py:9: error: exploded')\n"
                "for i in range(300): print('line %04d' % (300 + i))\n"
                "import sys; sys.exit(1)")
        p = self.sieve(["--"] + child(code))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertLessEqual(len(p.stdout.splitlines()), 40)
        self.assertIn("error: exploded", p.stdout)
        logs = self.logs()
        self.assertEqual(len(logs), 1)
        body = logs[0].read_text(encoding="utf-8")
        self.assertIn("line 0000", body)
        self.assertIn("line 0599", body)
        self.assertIn("error: exploded", body)

    def test_max_lines_option(self):
        code = "for i in range(200): print('row', i)"
        p = self.sieve(["--max-lines", "8", "--"] + child(code))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertLessEqual(len(p.stdout.splitlines()), 8)

    def test_quiet_pass_single_line(self):
        p = self.sieve(["--quiet-pass", "--"] + child("print('OK')"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(len(p.stdout.splitlines()), 1)
        self.assertIn("exit=0", p.stdout)

    def test_timeout_exit124_marker(self):
        p = self.sieve(["--timeout", "1", "--"] + child(
            "import time; print('begin'); time.sleep(30)"))
        self.assertEqual(p.returncode, 124, p.stdout + p.stderr)
        self.assertIn("TIMEOUT", p.stdout)
        self.assertEqual(len(self.logs()), 1)

    def test_node_assertion_error_matched(self):
        code = ("print('running suite')\n"
                "print('AssertionError: expected 1 got 2')\n"
                "import sys; sys.exit(1)")
        p = self.sieve(["--preset", "node", "--"] + child(code))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("AssertionError", p.stdout)
        self.assertIn("matched=1", p.stdout)

    def test_detect_preset(self):
        cases = [
            ([".\\gradlew.bat", "test"], "gradle"),
            (["gradle", ":app:test"], "gradle"),
            (["python", "-m", "pytest"], "python"),
            (["pytest.exe", "tests"], "python"),
            (["node", "--test", "x.js"], "node"),
            (["npm.cmd", "test"], "node"),
            (["weird-tool", "run"], "generic"),
        ]
        for argv, want in cases:
            self.assertEqual(vibe_test_sieve.detect_preset(argv), want, argv)

    def test_match_lines_patterns(self):
        lines = ["ok", "FAILURE: Build failed", "> Task :x FAILED",
                 "Traceback (most recent call last):", "all good"]
        self.assertEqual(vibe_test_sieve.match_lines(lines, "generic"),
                         [1, 2, 3])
        self.assertEqual(vibe_test_sieve.match_lines(lines, "gradle"), [1, 2])
        self.assertEqual(vibe_test_sieve.match_lines(lines, "python"), [2, 3])

    def test_small_max_lines_still_surfaces_first_error(self):
        code = ("print('AssertionError: narrow fail diagnostic')\n"
                "for i in range(12): print('routine', i)\n"
                "import sys; sys.exit(3)")
        p = self.sieve(["--max-lines", "6", "--"] + child(code))
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertLessEqual(len(p.stdout.splitlines()), 6)
        self.assertIn("narrow fail diagnostic", p.stdout)


class SolVerify2SieveRegressionTest(unittest.TestCase):
    def test_atomic_exclusive_log_and_cli_secret_redaction(self):
        from unittest import mock
        from scripts import vibe_test_sieve as mod
        with tempfile.TemporaryDirectory() as tmp:
            ldir = Path(tmp)
            real_dt = mod.datetime
            with mock.patch.object(mod, "datetime") as mock_dt:
                mock_dt.now.return_value = real_dt(2026, 11, 25, 12, 0, 0, 123000)
                argv = ["python", "-B", "--api-key", "supersecret999",
                        "TOKEN=abc987", "https://u:pw@host/p", "sk-1234567890abcdef"]
                p1 = mod.write_log(ldir, "s", argv, tmp, "now", 0.1, 0, False, "python", "ok")
                p2 = mod.write_log(ldir, "s", ["pytest", "-k", "token_count"], tmp, "now", 0.1, 0, False, "python", "ok")
            self.assertNotEqual(p1, p2)
            self.assertNotIn("supersecret999", p1.name)
            self.assertNotIn("supersecret999", mod.slugify(argv))
            body = p1.read_text(encoding="utf-8")
            for leaked in ("supersecret999", "abc987", ":pw@", "sk-1234567890abcdef"):
                self.assertNotIn(leaked, body)
            self.assertIn("token_count", p2.read_text(encoding="utf-8"))

    def test_child_output_redacts_bearer_token_in_console_and_archive(self):
        import io
        from unittest import mock
        from scripts import vibe_test_sieve as mod
        with tempfile.TemporaryDirectory() as tmp:
            child_out = "FAILED line\nAuthorization: Bearer topSecretVal123\nok\n"
            fake = mock.Mock(returncode=1, stdout=child_out)
            buf = io.StringIO()
            with mock.patch.object(mod.subprocess, "run", return_value=fake):
                with mock.patch.object(sys, "stdout", buf):
                    rc = mod.main(["--log-dir", tmp, "--", "pytest", "-q"])
            self.assertEqual(rc, 1)
            self.assertNotIn("topSecretVal123", buf.getvalue())
            logs = list(Path(tmp).glob("*.log"))
            self.assertEqual(len(logs), 1)
            self.assertNotIn("topSecretVal123", logs[0].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
