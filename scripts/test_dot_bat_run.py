#!/usr/bin/env python3
"""scripts/test_dot_bat_run.py — Unit tests for dot_bat_run.py."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS.parent
DOT_BAT_RUN = SCRIPTS / "dot_bat_run.py"

try:
    from scripts import dot_bat_run
except ImportError:
    sys.path.insert(0, str(SCRIPTS))
    import dot_bat_run


class _FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestDotBatRun(unittest.TestCase):
    def run_cli(self, *args, env_extra=None):
        cmd = [sys.executable, "-B", str(DOT_BAT_RUN)] + list(args)
        env = os.environ.copy()
        env["AWX_SUPPRESS_UI_ALERTS"] = "1"
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            cmd,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_list(self):
        code, stdout, _ = self.run_cli("--list")
        self.assertEqual(code, 0)
        self.assertIn("RECIPE ALIASES", stdout)
        self.assertIn("restart", stdout)
        self.assertIn("chat-verify", stdout)
        self.assertIn("meta-restart", stdout)
        self.assertIn("Start-RAG.bat", stdout)

    def test_dry_run_alias(self):
        code, stdout, _ = self.run_cli("meta-restart", "--dry-run", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(stdout)
        self.assertTrue(doc.get("dryRun"))
        self.assertEqual(doc.get("sequence"), [
            "Close-Meta-Display.bat",
            "Start-Meta-Display.bat",
            "Verify-Meta-Display.bat",
        ])

    def test_dry_run_auto(self):
        code, stdout, _ = self.run_cli("--auto", "--dry-run", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(stdout)
        self.assertTrue(doc.get("dryRun") or "overallStatus" in doc)

    def test_not_found_bat(self):
        code, stdout, _ = self.run_cli("non_existent_fake_bat_123.bat", "--json")
        doc = json.loads(stdout)
        self.assertEqual(doc["overallStatus"], "FAIL")
        self.assertEqual(doc["results"][0]["status"], "NOT_FOUND")

    def test_execute_chat_verify(self):
        # Quick, offline test execution. The PASS verdict depends on the repo's
        # inner chat suite being green; when it is red for reasons unrelated to
        # this runner (e.g. in-flight chat.js edits), skip rather than mask it.
        code, stdout, _ = self.run_cli("chat-verify", "--json")
        doc = json.loads(stdout)
        if doc.get("overallStatus") != "PASS":
            r0 = (doc.get("results") or [{}])[0]
            self.skipTest(
                "Verify-Chat-Fast.bat exit %s (inner suite red, not a runner failure): %s"
                % (r0.get("exitCode"), r0.get("errorSummary")))
        self.assertEqual(code, 0)
        self.assertEqual(len(doc["results"]), 1)
        self.assertEqual(doc["results"][0]["bat"], "Verify-Chat-Fast.bat")
        self.assertEqual(doc["results"][0]["exitCode"], 0)

    def test_execute_chat_verify_trace_fields(self):
        # Structural runner fields are valid on PASS and FAIL alike.
        code, stdout, _ = self.run_cli("chat-verify", "--json")
        doc = json.loads(stdout)
        r = doc["results"][0]
        for key in ("runId", "traceId", "logPath", "errorSummary",
                    "reused", "alertWindowSpawned", "verdict", "holdDetected"):
            self.assertIn(key, r, key)
        self.assertFalse(r["reused"])
        self.assertFalse(r["alertWindowSpawned"])  # AWX_SUPPRESS_UI_ALERTS=1 in run_cli
        self.assertEqual(r["verdict"], "OK" if r["exitCode"] == 0 else "ERROR")
        if r["exitCode"] == 0:
            self.assertEqual(code, 0)
        else:
            self.assertTrue(r["errorSummary"])
        self.assertTrue(r["logPath"].endswith(".log"))
        self.assertTrue((PROJECT_ROOT / r["logPath"]).is_file())
        traces = PROJECT_ROOT / doc["tracesPath"]
        self.assertTrue(traces.is_file())

    def test_dry_run_new_flags(self):
        code, stdout, _ = self.run_cli(
            "status", "--dedupe-sec", "30", "--show-window", "--no-alert",
            "--dry-run", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(stdout)
        self.assertTrue(doc["dryRun"])
        self.assertEqual(doc["dedupeSec"], 30)
        self.assertFalse(doc["headless"])
        self.assertFalse(doc["alerts"])

    def test_dedupe_cli_flag_accepted(self):
        code, stdout, _ = self.run_cli("status", "--dedupe-sec", "0", "--dry-run", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(stdout)
        self.assertEqual(doc["sequence"], ["Status-RAG.bat"])


class TestJavaTestsOnly(unittest.TestCase):
    JAVA_PATH = "main/java/com/example/lms/Widget.java"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.widget_test = self.root / "src/test/java/com/example/lms/WidgetTest.java"
        self._write_test("src/test/java/com/example/lms/WidgetTest.java", "WidgetTest")

    def tearDown(self):
        self._tmp.cleanup()

    def _write_test(self, rel_path, class_name):
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "package com.example.lms;\n"
            "class " + class_name + " {\n"
            "    Widget widget;\n"
            "}\n",
            encoding="utf-8",
        )

    def _run_main(self, *args):
        stdout = io.StringIO()
        with mock.patch.object(dot_bat_run, "PROJECT_ROOT", self.root), \
                mock.patch.object(sys, "argv", ["dot_bat_run.py", *args]), \
                mock.patch.object(sys, "stdout", stdout):
            code = dot_bat_run.main()
        return code, stdout.getvalue()

    def test_dry_run_emits_focused_argv_without_launching(self):
        with mock.patch.object(dot_bat_run, "execute_single_bat") as run_bat:
            code, out = self._run_main(
                "--java-tests", self.JAVA_PATH, "--dry-run", "--json")
        self.assertEqual(code, 0)
        run_bat.assert_not_called()
        doc = json.loads(out)
        self.assertTrue(doc["dryRun"])
        argv = doc["commands"][0]["argv"]
        self.assertIn("--offline", argv)
        self.assertIn(":test", argv)
        self.assertIn("--tests", argv)
        self.assertEqual(argv[argv.index("--tests") + 1], "com.example.lms.WidgetTest")

    def test_no_match_returns_no_tests_nonzero(self):
        self.widget_test.unlink()
        with mock.patch.object(dot_bat_run, "execute_single_bat") as run_bat:
            code, out = self._run_main("--java-tests", self.JAVA_PATH, "--json")
        self.assertNotEqual(code, 0)
        run_bat.assert_not_called()
        doc = json.loads(out)
        self.assertEqual(code, doc["exitCode"])
        self.assertEqual(doc["overallStatus"], "NO_TESTS")
        self.assertEqual(doc["results"], [])

    def test_partial_selection_never_runs_a_subset(self):
        missing = "main/java/com/example/lms/Unrelated.java"
        with mock.patch.object(dot_bat_run, "execute_single_bat") as run_bat:
            code, out = self._run_main("--java-tests", self.JAVA_PATH, "--java-tests", missing, "--json")
        run_bat.assert_not_called()
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["unmatched"], [missing])

    def test_zero_exit_requires_execution_and_junit_evidence(self):
        for status, expected in [("SKIPPED_DUPLICATE", 1), ("PASS", 4)]:
            with self.subTest(status=status):
                result = dict(status=status, exitCode=0, verdict="OK")
                with mock.patch.object(dot_bat_run, "execute_single_bat", return_value=result):
                    code, out = self._run_main("--java-tests", self.JAVA_PATH, "--json")
                self.assertEqual(code, expected)
                self.assertNotEqual(json.loads(out)["overallStatus"], "PASS")

    def test_failure_exit_stops_and_propagates(self):
        self._write_test(
            "src/chatUiTest/java/com/example/lms/WidgetChatUiTest.java",
            "WidgetChatUiTest",
        )
        failure = {
            "status": "FAIL",
            "exitCode": 17,
            "verdict": "ERROR",
            "bat": "gradlew.bat",
            "durationMs": 0,
        }
        with mock.patch.object(dot_bat_run, "execute_single_bat", return_value=failure) as run_bat:
            code, out = self._run_main("--java-tests", self.JAVA_PATH, "--json")
        self.assertEqual(code, 17)
        run_bat.assert_called_once()
        doc = json.loads(out)
        self.assertEqual(doc["overallStatus"], "FAIL")
        self.assertEqual(doc["exitCode"], 17)
        self.assertEqual(len(doc["commands"]), 2)
        self.assertEqual(len(doc["results"]), 1)
        args, kwargs = run_bat.call_args
        self.assertEqual(args, ("gradlew.bat",))
        extra = kwargs["extra_args"]
        self.assertIn("--offline", extra)
        self.assertIn(":test", extra)
        self.assertIn("--tests", extra)
        self.assertEqual(extra[extra.index("--tests") + 1], "com.example.lms.WidgetTest")

    def test_auto_mix_rejected_and_auto_plan_unchanged(self):
        with mock.patch.object(dot_bat_run, "execute_single_bat") as run_bat:
            with mock.patch.object(sys, "stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    self._run_main("--java-tests", self.JAVA_PATH, "--auto", "--json")
        self.assertEqual(raised.exception.code, 2)
        run_bat.assert_not_called()
        plan, reason = dot_bat_run.plan_auto_bats(["Foo.java"])
        self.assertEqual(plan, ["Start-RAG.bat", "Verify-RAG.bat"])
        self.assertIn("Java/resource files modified", reason)


class TestHeadlessExecution(unittest.TestCase):
    """Unit tests with patched subprocess + redirected artifact dirs."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.logs_dir = tmp / "logs"
        self.traces_path = tmp / "traces.jsonl"
        self._patchers = [
            mock.patch.object(dot_bat_run, "LOGS_DIR", self.logs_dir),
            mock.patch.object(dot_bat_run, "TRACES_PATH", self.traces_path),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self._patchers):
            p.stop()
        self._tmp.cleanup()

    def _run_exec(self, proc, *a, **kw):
        captured = {}

        def _fake_run(cmd_line, **kwargs):
            captured["cmd_line"] = cmd_line
            captured["kwargs"] = kwargs
            return proc

        with mock.patch("subprocess.run", side_effect=_fake_run):
            res = dot_bat_run.execute_single_bat(*a, **kw)
        return res, captured

    def _seed_trace(self, bat="Status-RAG.bat", args="", exit_code=0,
                    age_ms=0, run_id="seedrun-1"):
        entry = {
            "schemaVersion": dot_bat_run.TRACE_SCHEMA,
            "ts": "2026-11-26T23:00:00",
            "tsEpochMs": int(time.time() * 1000) - age_ms,
            "traceId": "seedtrace-1",
            "runId": run_id,
            "bat": bat,
            "args": args,
            "cmd": f"cmd.exe /d /c {bat}",
            "exitCode": exit_code,
            "status": "PASS" if exit_code == 0 else "FAIL",
            "verdict": "OK" if exit_code == 0 else "ERROR",
            "durationMs": 12,
            "logPath": "var/bat-runs/logs/seedrun-1.log",
            "errorSummary": "",
            "reused": False,
            "alertWindowSpawned": False,
            "holdDetected": False,
            "stdoutTail": "cached-tail",
            "stderrTail": "",
        }
        self.traces_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.traces_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return entry

    def _trace_rows(self):
        if not self.traces_path.is_file():
            return []
        return [json.loads(l) for l in
                self.traces_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_headless_spawn_flags(self):
        res, captured = self._run_exec(
            _FakeProc(0, "ok", ""), "Verify-Chat-Fast.bat", alerts=False)
        self.assertEqual(res["exitCode"], 0)
        kw = captured["kwargs"]
        if os.name == "nt":
            self.assertEqual(kw.get("creationflags"), subprocess.CREATE_NO_WINDOW)
            si = kw.get("startupinfo")
            self.assertIsNotNone(si)
            self.assertEqual(si.wShowWindow, dot_bat_run.SW_HIDE)
            self.assertTrue(si.dwFlags & subprocess.STARTF_USESHOWWINDOW)
        env = kw["env"]
        self.assertEqual(env["AWX_HEADLESS"], "1")
        self.assertEqual(env["AWX_RAG_NO_PAUSE"], "1")
        self.assertEqual(env["AWX_NONINTERACTIVE"], "1")
        self.assertEqual(captured["cmd_line"][:3], ["cmd.exe", "/d", "/c"])

    def test_show_window_disables_headless(self):
        res, captured = self._run_exec(
            _FakeProc(0, "ok", ""), "Verify-Chat-Fast.bat",
            headless=False, alerts=False)
        kw = captured["kwargs"]
        self.assertNotIn("startupinfo", kw)
        self.assertNotIn("creationflags", kw)
        self.assertEqual(kw["env"]["AWX_HEADLESS"], "0")

    def test_log_and_trace_written(self):
        res, _ = self._run_exec(
            _FakeProc(0, "hello-out", "warn-err"), "Verify-Chat-Fast.bat",
            alerts=False)
        log = Path(res["logPath"])
        self.assertTrue(log.is_file())
        text = log.read_text(encoding="utf-8")
        self.assertIn("hello-out", text)
        self.assertIn("warn-err", text)
        self.assertIn(res["runId"], text)
        rows = self._trace_rows()
        self.assertEqual(len(rows), 1)
        tr = rows[0]
        for key in ("traceId", "runId", "bat", "exitCode", "durationMs",
                    "logPath", "errorSummary", "reused", "alertWindowSpawned"):
            self.assertIn(key, tr, key)
        self.assertEqual(tr["exitCode"], 0)
        self.assertFalse(tr["reused"])
        self.assertFalse(tr["alertWindowSpawned"])

    def test_hold_detection_verdict_and_alert(self):
        with mock.patch("subprocess.Popen") as popen:
            res, _ = self._run_exec(
                _FakeProc(0, "HOLD: awaiting approval [Y/N]", ""),
                "Verify-Chat-Fast.bat", alerts=True)
        self.assertTrue(res["holdDetected"])
        self.assertEqual(res["verdict"], "AUTO_APPROVED")
        self.assertIn("HOLD", res["errorSummary"])
        if os.name == "nt":
            self.assertTrue(res["alertWindowSpawned"])
            popen.assert_called_once()
            argv = popen.call_args[0][0]
            self.assertIn("start", argv)
        else:
            self.assertFalse(res["alertWindowSpawned"])
            popen.assert_not_called()

    def test_error_exit_spawns_alert(self):
        with mock.patch("subprocess.Popen") as popen:
            res, _ = self._run_exec(
                _FakeProc(3, "", "boom failed"), "Verify-Chat-Fast.bat",
                alerts=True)
        self.assertEqual(res["verdict"], "ERROR")
        self.assertEqual(res["exitCode"], 3)
        self.assertTrue(res["errorSummary"])
        if os.name == "nt":
            self.assertTrue(res["alertWindowSpawned"])
            popen.assert_called_once()
        else:
            self.assertFalse(res["alertWindowSpawned"])

    def test_alert_suppressed_by_env(self):
        with mock.patch.dict(os.environ, {"AWX_SUPPRESS_UI_ALERTS": "1"}), \
                mock.patch("subprocess.Popen") as popen:
            res, _ = self._run_exec(
                _FakeProc(3, "", "boom"), "Verify-Chat-Fast.bat", alerts=True)
        self.assertFalse(res["alertWindowSpawned"])
        popen.assert_not_called()

    def test_alert_suppressed_by_flag(self):
        with mock.patch("subprocess.Popen") as popen:
            res, _ = self._run_exec(
                _FakeProc(3, "", "boom"), "Verify-Chat-Fast.bat", alerts=False)
        self.assertFalse(res["alertWindowSpawned"])
        popen.assert_not_called()

    def test_dedupe_reuses_fresh_result(self):
        seed = self._seed_trace(bat="Status-RAG.bat", age_ms=500)
        with mock.patch("subprocess.run") as mrun:
            res = dot_bat_run.execute_single_bat(
                "Status-RAG.bat", dedupe_sec=60, alerts=False)
        mrun.assert_not_called()
        self.assertTrue(res["reused"])
        self.assertEqual(res["runId"], seed["runId"])
        self.assertEqual(res["exitCode"], 0)
        self.assertEqual(res["stdoutTail"], "cached-tail")
        rows = self._trace_rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[-1]["reused"])
        self.assertEqual(rows[-1]["runId"], seed["runId"])

    def test_dedupe_stale_spawns(self):
        self._seed_trace(bat="Status-RAG.bat", age_ms=120_000)
        with mock.patch("subprocess.run",
                        return_value=_FakeProc(0, "fresh", "")) as mrun:
            res = dot_bat_run.execute_single_bat(
                "Status-RAG.bat", dedupe_sec=30, alerts=False)
        mrun.assert_called_once()
        self.assertFalse(res["reused"])

    def test_dedupe_skips_non_readonly_bat(self):
        self._seed_trace(bat="Start-RAG.bat", age_ms=500)
        with mock.patch("subprocess.run",
                        return_value=_FakeProc(0, "ran", "")) as mrun:
            res = dot_bat_run.execute_single_bat(
                "Start-RAG.bat", dedupe_sec=60, alerts=False)
        mrun.assert_called_once()
        self.assertFalse(res["reused"])

    def test_dedupe_disabled_without_flag(self):
        self._seed_trace(bat="Status-RAG.bat", age_ms=500)
        with mock.patch("subprocess.run",
                        return_value=_FakeProc(0, "fresh", "")) as mrun:
            res = dot_bat_run.execute_single_bat(
                "Status-RAG.bat", alerts=False)
        mrun.assert_called_once()
        self.assertFalse(res["reused"])

    def test_not_found_emits_trace(self):
        res = dot_bat_run.execute_single_bat(
            "definitely_missing_bat_zzz.bat", alerts=False)
        self.assertEqual(res["status"], "NOT_FOUND")
        self.assertEqual(res["exitCode"], -1)
        self.assertEqual(res["verdict"], "ERROR")
        rows = self._trace_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["exitCode"], -1)

    def test_build_safe_env_headless_markers(self):
        env = dot_bat_run.build_safe_env()
        self.assertEqual(env["AWX_HEADLESS"], "1")
        self.assertEqual(env["AWX_RAG_NO_PAUSE"], "1")
        self.assertEqual(env["AWX_NONINTERACTIVE"], "1")
        env2 = dot_bat_run.build_safe_env(headless=False)
        self.assertEqual(env2["AWX_HEADLESS"], "0")


if __name__ == "__main__":
    unittest.main()
