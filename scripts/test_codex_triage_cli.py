#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/codex_triage_cli.py."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_triage_cli as ctc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HAS_RG = shutil.which("rg") is not None


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = ctc.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class DispatchTests(unittest.TestCase):
    def test_no_args_shows_usage_exit2(self):
        code, out, _ = run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("codex_triage_cli", out)

    def test_help_exit0(self):
        code, out, _ = run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("search", out)
        self.assertIn("bat", out)

    def test_unknown_command_exit2(self):
        code, _, err = run_cli(["frobnicate"])
        self.assertEqual(code, 2)
        self.assertIn("unknown command", err)

    def test_head_opts_parsing(self):
        opts, rest = ctc._head_opts(
            ["--max-lines", "7", "--outer-timeout=9", "ports"])
        self.assertEqual(opts["max_lines"], 7)
        self.assertEqual(opts["outer_timeout"], 9.0)
        self.assertEqual(rest, ["ports"])

    def test_head_opts_clamps_max_lines(self):
        opts, _ = ctc._head_opts(["--max-lines", "99999", "x"])
        self.assertEqual(opts["max_lines"], ctc.HARD_MAX_LINES)


class TakeOptTests(unittest.TestCase):
    def test_value_forms(self):
        rest, v = ctc._take_opt(
            ["a", "--max-lines", "3", "b"], ("--max-lines",))
        self.assertEqual(rest, ["a", "b"])
        self.assertEqual(v, "3")
        rest, v = ctc._take_opt(["--max-lines=4", "x"], ("--max-lines",))
        self.assertEqual(rest, ["x"])
        self.assertEqual(v, "4")

    def test_missing_value_keeps_default(self):
        rest, v = ctc._take_opt(["a", "--max-lines"], ("--max-lines",), "D")
        self.assertEqual(rest, ["a"])
        self.assertEqual(v, "D")

    def test_unrelated_flags_pass(self):
        rest, v = ctc._take_opt(["--dry-run", "b"], ("--max-lines",))
        self.assertEqual(rest, ["--dry-run", "b"])
        self.assertIsNone(v)


class BoundedOutputTests(unittest.TestCase):
    def test_print_bounded_truncates(self):
        buf = io.StringIO()
        text = "\n".join("l%d" % i for i in range(50))
        with contextlib.redirect_stdout(buf):
            truncated = ctc._print_bounded(text, 10)
        self.assertTrue(truncated)
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 11)
        self.assertIn("TRUNCATED", lines[-1])

    def test_print_bounded_short_no_marker(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            truncated = ctc._print_bounded("a\nb", 10)
        self.assertFalse(truncated)
        self.assertNotIn("TRUNCATED", buf.getvalue())


class SearchSliceTests(unittest.TestCase):
    TARGET = "scripts/codex_triage_cli.py"

    def test_slice_numbered_lines(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "1", "--end", "3"])
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("     1|"))

    def test_slice_secret_blocked(self):
        code, out, err = run_cli(["slice", "--file", ".env"])
        self.assertEqual(code, 2)
        self.assertIn("blocked", (err + out).lower())

    @unittest.skipUnless(HAS_RG, "rg binary not on PATH")
    def test_search_passthrough(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "a.txt").write_text("hit here\n", encoding="utf-8")
            (p / ".env").write_text("hit SECRET=1\n", encoding="utf-8")
            code, out, _ = run_cli(
                ["search", "--pattern", "hit", "--path", d])
            self.assertEqual(code, 0)
            self.assertIn("a.txt", out)
            self.assertNotIn(".env", out)

    @unittest.skipUnless(HAS_RG, "rg binary not on PATH")
    def test_search_json_passthrough(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "codex_triage_cli", "--path", "scripts",
             "--json", "--max-lines", "2"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 2)


class SieveTests(unittest.TestCase):
    def test_sieve_dry_run_no_exec(self):
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "ran.txt"
            code_snippet = "open(%r,'w').write('x')" % marker.as_posix()
            code, out, _ = run_cli(
                ["sieve", "--dry-run", "--", sys.executable, "-c",
                 code_snippet])
            self.assertEqual(code, 0)
            self.assertIn("[DRY_RUN]", out)
            self.assertIn("not executed", out)
            self.assertFalse(marker.exists())

    def test_sieve_dry_run_invalid_plan(self):
        code, out, _ = run_cli(["sieve", "--dry-run"])
        self.assertEqual(code, 2)
        self.assertIn("INVALID", out)

    def test_sieve_real_pass(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run_cli(
                ["sieve", "--log-dir", d, "--", sys.executable, "-c",
                 "print('ok')"])
            self.assertEqual(code, 0)
            self.assertIn("SIEVE exit=0", out)

    def test_sieve_real_fail_passthrough(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run_cli(
                ["sieve", "--log-dir", d, "--", sys.executable, "-c",
                 "import sys; sys.exit(3)"])
            self.assertEqual(code, 3)
            self.assertIn("SIEVE exit=3", out)


class PortsTests(unittest.TestCase):
    def test_default_action_is_ports(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            code, _, _ = run_cli(["ports"])
        self.assertEqual(code, 0)
        cmd = m.call_args[0][0]
        self.assertEqual(cmd[-1], "ports")
        self.assertIn("agent_proc_inspect.py", cmd[2])

    def test_action_forwarded(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            code, _, _ = run_cli(["ports", "who-owns", "18180"])
        self.assertEqual(code, 0)
        cmd = m.call_args[0][0]
        self.assertEqual(cmd[-2:], ["who-owns", "18180"])

    def test_flags_default_to_ports_action(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            run_cli(["ports", "--md"])
        cmd = m.call_args[0][0]
        self.assertEqual(cmd[-2:], ["ports", "--md"])

    def test_unknown_action_exit2_no_spawn(self):
        with mock.patch.object(ctc, "_run_child") as m:
            code, _, err = run_cli(["ports", "bogus-action"])
        self.assertEqual(code, 2)
        self.assertIn("unknown ports action", err)
        m.assert_not_called()

    def test_max_lines_consumed_not_forwarded(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            run_cli(["ports", "--max-lines", "10", "who-owns", "1"])
        cmd, cap, _t = m.call_args[0]
        self.assertNotIn("--max-lines", cmd)
        self.assertEqual(cap, 10)

    def test_outer_timeout_forward(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            run_cli(["ports", "--outer-timeout", "5"])
        _cmd, _cap, timeout_s = m.call_args[0]
        self.assertEqual(timeout_s, 5.0)

    def test_child_output_bounded_and_exit_passed(self):
        fake = mock.Mock()
        fake.stdout = "\n".join("p%d" % i for i in range(300))
        fake.returncode = 7
        with mock.patch("subprocess.run", return_value=fake):
            code, out, _ = run_cli(["ports", "--max-lines", "5"])
        self.assertEqual(code, 7)
        lines = out.splitlines()
        self.assertEqual(len(lines), 6)
        self.assertIn("TRUNCATED", lines[-1])


class BatTests(unittest.TestCase):
    def test_bat_forwarded_verbatim(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            code, _, _ = run_cli(["bat", "verify", "--dry-run", "--json"])
        self.assertEqual(code, 0)
        cmd = m.call_args[0][0]
        self.assertIn("dot_bat_run.py", cmd[2])
        self.assertEqual(cmd[3:], ["verify", "--dry-run", "--json"])

    def test_bat_delegate_timeout_passthrough(self):
        with mock.patch.object(ctc, "_run_child", return_value=0) as m:
            run_cli(["bat", "verify", "--timeout", "5"])
        cmd = m.call_args[0][0]
        self.assertIn("--timeout", cmd)
        self.assertIn("5", cmd)

    def test_bat_exit_passthrough(self):
        with mock.patch.object(ctc, "_run_child", return_value=42):
            code, _, _ = run_cli(["bat", "verify"])
        self.assertEqual(code, 42)

    def test_bat_real_dry_run(self):
        code, out, _ = run_cli(["bat", "verify", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("[DRY_RUN]", out)


class ChildRunnerTests(unittest.TestCase):
    def test_spawn_failure_exit2(self):
        with mock.patch("subprocess.run", side_effect=OSError("nope")):
            code, _, err = run_cli(["ports"])
        self.assertEqual(code, 2)
        self.assertIn("spawn-failed", err)

    def test_outer_timeout_exit124(self):
        import subprocess as sp
        exc = sp.TimeoutExpired(cmd="x", timeout=1)
        exc.stdout = "partial\noutput"
        with mock.patch("subprocess.run", side_effect=exc):
            code, out, _ = run_cli(["ports"])
        self.assertEqual(code, 124)
        self.assertIn("outer-timeout", out)


if __name__ == "__main__":
    unittest.main()
