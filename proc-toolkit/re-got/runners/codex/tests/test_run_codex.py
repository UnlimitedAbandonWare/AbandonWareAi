"""Contract checks: dry-run or synthetic Python children only; stdlib only."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "run_codex.py"
MODULE_SPEC = importlib.util.spec_from_file_location("codex_runner_test", SCRIPT)
runner = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(runner)
KEYS = {
    "id", "runner", "status", "exit_code", "model", "effort", "cmd",
    "elapsed_ms", "error_class", "last_message_path",
}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="case-", dir=ROOT / "tests")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.out = self.base / "output with spaces"
        self.spec_path = self.base / "spec.json"
        self.spec = {
            "id": "test-run", "runner": "codex", "brief": "A synthetic task only.",
            "workdir": str(self.base), "timeout_s": 5, "dry_run": True,
            "out_dir": str(self.out), "cap": 20,
        }

    def invoke(self, code="pass", *, binary=None, positional=False, env=None):
        self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")
        prefix = binary if binary is not None else json.dumps([sys.executable, "-B", "-c", code])
        args = [sys.executable, "-B", str(SCRIPT)]
        args += [str(self.spec_path)] if positional else ["--spec", str(self.spec_path)]
        proc = subprocess.run(
            args + ["--codex-bin", prefix], capture_output=True, text=True,
            encoding="utf-8", timeout=15, env=env,
        )
        result = json.loads(proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(set(result), KEYS)
        self.assertEqual(proc.returncode, result["exit_code"])
        disk = json.loads((self.out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result, disk)
        self.assertLessEqual(len((self.out / "result.md").read_text().splitlines()), 30)
        return proc, result

    def test_dry_run_exact_command_prompt_and_no_child(self):
        marker = self.base / "must-not-exist"
        code = f"from pathlib import Path; Path({str(marker)!r}).touch()"
        _, result = self.invoke(code)
        self.assertEqual((result["status"], result["exit_code"]), ("dry_run", 0))
        self.assertIsNone(result["error_class"])
        self.assertIsNone(result["last_message_path"])
        self.assertFalse(marker.exists())
        self.assertEqual(result["model"], "gpt-6.1-sol")
        self.assertEqual(result["effort"], "ultra")
        self.assertEqual(result["cmd"][4:], [
            "exec", "--json", "-o", str(self.out / "last_message.txt"),
            "-m", "gpt-6.1-sol", "-c", 'model_reasoning_effort="ultra"',
            "-C", str(self.base), "--ephemeral", "-",
        ])
        self.assertEqual(json.loads((self.out / "command.json").read_text()), result["cmd"])
        final = (self.out / "final.txt").read_text(encoding="utf-8")
        self.assertIn(runner.MARKER, final)
        self.assertIn("[AWX][api-spend]", final)
        self.assertIn(self.spec["brief"], final)
        self.assertNotIn(self.spec["brief"], result["cmd"])

    def test_wrong_model_blocked(self):
        self.spec["model"] = "another-model"
        with mock.patch.object(runner, "apply_prehook") as prehook:
            self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")
            result, _ = runner.run(self.spec_path, sys.executable)
        self.assertEqual((result["status"], result["exit_code"]), ("blocked", 2))
        self.assertEqual(result["cmd"], [])
        prehook.assert_not_called()

    def test_wrong_model_cli_exit_2(self):
        self.spec["model"] = "another-model"
        _, result = self.invoke()
        self.assertEqual((result["status"], result["exit_code"]), ("blocked", 2))

    def test_wrong_effort_blocked(self):
        self.spec["effort"] = "high"
        _, result = self.invoke()
        self.assertEqual((result["status"], result["exit_code"]), ("blocked", 2))

    def test_missing_spec_file_exit_1(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--spec", str(self.base / "absent.json")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["exit_code"], 1)
        self.assertNotIn("Traceback", proc.stderr)

    def test_missing_spec_argument_exit_1(self):
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT)],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["error_class"], "schema")

    def test_malformed_spec_exit_1_without_raw_error(self):
        self.spec_path.write_text("{private-value", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--spec", str(self.spec_path)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["error_class"], "schema")
        self.assertNotIn("private-value", proc.stdout + proc.stderr)

    def test_positional_spec_and_brief_path(self):
        brief = self.base / "task.txt"
        brief.write_text("Synthetic UTF-8: \ud55c\uae00", encoding="utf-8")
        del self.spec["brief"]
        self.spec["brief_path"] = "task.txt"
        self.spec["out_dir"] = "output with spaces"
        self.spec["workdir"] = "."
        _, result = self.invoke(positional=True)
        self.assertEqual(result["status"], "dry_run")
        self.assertIn("\ud55c\uae00", (self.out / "final.txt").read_text(encoding="utf-8"))

    def test_sensitive_brief_path_is_not_read(self):
        del self.spec["brief"]
        self.spec["brief_path"] = str(self.base / ".env.shared")
        _, result = self.invoke()
        self.assertEqual((result["status"], result["error_class"]), ("blocked", "schema"))

    def test_invalid_spec_fields_blocked(self):
        for key, value in [("timeout_s", True), ("timeout_s", 0),
                           ("dry_run", "false"), ("runner", "devin")]:
            with self.subTest(key=key, value=value):
                spec = dict(self.spec, **{key: value})
                self.spec_path.write_text(json.dumps(spec), encoding="utf-8")
                result, _ = runner.run(self.spec_path, sys.executable)
                self.assertEqual((result["status"], result["exit_code"]), ("blocked", 2))

    def test_successful_fake_child_receives_prehook_on_stdin(self):
        self.spec["dry_run"] = False
        code = (
            "import sys; from pathlib import Path; "
            "prompt=sys.stdin.read(); "
            "assert '## re-got prehook' in prompt; "
            "assert 'A synthetic task only.' in prompt; "
            "Path(sys.argv[sys.argv.index('-o')+1]).write_text('FAKE SUCCESS')"
        )
        _, result = self.invoke(code)
        self.assertEqual((result["status"], result["exit_code"]), ("ok", 0))
        self.assertEqual(Path(result["last_message_path"]).read_text(), "FAKE SUCCESS")

    def test_timeout_fake_child_returns_3_without_killing(self):
        self.spec.update(dry_run=False, timeout_s=1)
        done = self.base / "self-finished.txt"
        code = (
            "import time; from pathlib import Path; time.sleep(1.5); "
            f"Path({str(done)!r}).write_text('self-finished')"
        )
        started = time.monotonic()
        _, result = self.invoke(code)
        self.assertEqual((result["status"], result["exit_code"], result["error_class"]),
                         ("timeout", 3, "timeout"))
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertLess(result["elapsed_ms"], 2000)
        deadline = time.monotonic() + 3
        while not done.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(done.is_file(), "Timeout must not terminate the synthetic child")
        # Windows retains the child's cwd handle until interpreter shutdown.
        time.sleep(0.1)

    def test_permission_codes_never_retry_or_leak_diagnostics(self):
        self.spec["dry_run"] = False
        for status in (401, 403, 429):
            with self.subTest(status=status):
                calls = self.base / f"calls-{status}"
                code = (
                    "import sys; from pathlib import Path; "
                    f"p=Path({str(calls)!r}); p.write_text(p.read_text()+'x' if p.exists() else 'x'); "
                    f"sys.stderr.write('HTTP {status} PRIVATE_DIAGNOSTIC'); sys.exit(9)"
                )
                fake_child = self.base / f"permission-child-{status}.py"
                fake_child.write_text(code, encoding="utf-8")
                proc, result = self.invoke(binary=json.dumps([sys.executable, "-B", str(fake_child)]))
                self.assertEqual((result["status"], result["exit_code"], result["error_class"]),
                                 ("blocked", 2, "permission"))
                self.assertEqual(calls.read_text(), "x")
                self.assertNotIn("PRIVATE_DIAGNOSTIC", proc.stdout + proc.stderr)
                self.assertNotIn("PRIVATE_DIAGNOSTIC", (self.out / "result.md").read_text())

    def test_permission_diagnostic_blocks_even_exit_zero(self):
        self.spec["dry_run"] = False
        _, result = self.invoke("import sys; sys.stderr.write('HTTP 403 forbidden')")
        self.assertEqual((result["status"], result["error_class"]), ("blocked", "permission"))

    def test_long_permission_diagnostic_is_not_truncated(self):
        self.spec["dry_run"] = False
        code = "import sys; sys.stderr.write('x'*70000 + '\\nHTTP 429\\n'); sys.exit(1)"
        _, result = self.invoke(code)
        self.assertEqual((result["status"], result["error_class"]), ("blocked", "permission"))

    def test_sensitive_original_path_is_rejected_before_normalization(self):
        with self.assertRaises(runner.SpecError):
            runner.checked_path(".env.shared/../spec.json", self.base)

    def test_child_failure_exit_2_and_stderr_class_mapping(self):
        self.spec["dry_run"] = False
        for message, klass, status, exit_code in [
            ("synthetic failure", "crash", "fail", 2),
            ("schema violation", "schema", "fail", 2),
            ("zombie process", "zombie", "fail", 2),
            ("operation timed out", "timeout", "timeout", 3),
            ("access denied", "permission", "blocked", 2),
        ]:
            with self.subTest(klass=klass):
                _, result = self.invoke(f"import sys; sys.stderr.write({message!r}); sys.exit(7)")
                self.assertEqual((result["status"], result["exit_code"], result["error_class"]),
                                 (status, exit_code, klass))

    def test_missing_executable_child_failure(self):
        self.spec["dry_run"] = False
        _, result = self.invoke(binary=str(self.base / "not-installed.exe"))
        self.assertEqual((result["status"], result["exit_code"], result["error_class"]),
                         ("fail", 2, "crash"))

    def test_newest_bundled_binary_selected_without_launch(self):
        appdata = self.base / "appdata"
        old = appdata / "OpenAI/Codex/bin/old/codex.exe"
        new = appdata / "OpenAI/Codex/bin/new/codex.exe"
        for path, timestamp in ((old, 100), (new, 200)):
            path.parent.mkdir(parents=True)
            path.write_text("synthetic placeholder, never launch")
            os.utime(path, (timestamp, timestamp))
        self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(appdata)}):
            result, _ = runner.run(self.spec_path)
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual(result["cmd"][0], str(new.resolve()))

    def test_fallback_idempotence_and_existing_preamble_reuse(self):
        preamble = self.base / "PREAMBLE.txt"
        preamble.write_text("SYNTHETIC EXISTING PREAMBLE", encoding="utf-8")
        once = runner.fallback_prehook("A synthetic brief", preamble)
        self.assertIn("SYNTHETIC EXISTING PREAMBLE", once)
        self.assertEqual(runner.fallback_prehook(once, preamble), once)
        self.assertEqual(once.count(runner.MARKER), 1)

    def test_absent_shared_prehook_uses_local_contract(self):
        brief, final = self.base / "brief.txt", self.base / "final.txt"
        brief.write_text("synthetic brief", encoding="utf-8")
        runner.apply_prehook(brief, final, self.base / "absent-prehook.py")
        text = final.read_text(encoding="utf-8")
        self.assertIn("[AWX][api-spend]", text)
        self.assertIn("synthetic brief", text)
        self.assertIn("401/403/429 -> permission; never retry.", text)

    def test_bare_marker_does_not_bypass_fallback(self):
        preamble = self.base / "no-dispatch-preamble"
        text = runner.fallback_prehook(runner.MARKER + "\nsynthetic task", preamble)
        self.assertIn("Never kill, suspend, or re-prioritize processes.", text)

    def test_shared_prehook_loaded_through_importlib(self):
        prehook = self.base / "synthetic_prehook.py"
        prehook.write_text(
            "from pathlib import Path\n"
            "def main(argv):\n"
            "    assert argv[-2:] == ['--runner', 'codex']\n"
            "    source = Path(argv[argv.index('--in')+1])\n"
            "    target = Path(argv[argv.index('--out')+1])\n"
            "    target.write_text('## re-got prehook\\nIMPORTED\\n' + source.read_text())\n"
            "    return 0\n", encoding="utf-8",
        )
        brief, final = self.base / "brief.txt", self.base / "final.txt"
        brief.write_text("synthetic brief", encoding="utf-8")
        runner.apply_prehook(brief, final, prehook)
        self.assertEqual(final.read_text(), "## re-got prehook\nIMPORTED\nsynthetic brief")

    def test_broken_shared_prehook_does_not_silently_fallback(self):
        prehook = self.base / "broken_prehook.py"
        prehook.write_text("def main(argv):\n    return 2\n", encoding="utf-8")
        brief, final = self.base / "brief.txt", self.base / "final.txt"
        brief.write_text("synthetic brief", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            runner.apply_prehook(brief, final, prehook)
        self.assertFalse(final.exists())

    def test_dry_run_does_not_publish_stale_answer(self):
        self.out.mkdir()
        (self.out / "last_message.txt").write_text("old answer")
        _, result = self.invoke()
        self.assertIsNone(result["last_message_path"])
        self.assertFalse((self.out / "last_message.txt").exists())


if __name__ == "__main__":
    unittest.main()
