#!/usr/bin/env python3
"""test_owned_windows_process.py — tests for owned_windows_process headless additions.

Covers headless_popen_kwargs flag/startupinfo shape, run_headless_traced
success/error/timeout/spawn-failure paths, NDJSON trace schema, secret
redaction, approval/HOLD signal triggers, suppression paths, a real
non-blocking signal-window spawn, and preservation of the Job class.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for entry in (str(ROOT), str(ROOT / "scripts")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import scripts.owned_windows_process as owp

WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
TRACE_KEYS = {"traceId", "runId", "pid", "cmdHead", "cwd", "durationMs", "exitCode",
              "timedOut", "errorMessage", "failureSignature", "approvalVerdict",
              "alertWindowSpawned"}


def py(*args):
    return [sys.executable, "-B", "-c", ";".join(args)]


class TestHeadlessPopenKwargs(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "Windows-only flags")
    def test_default_flags_and_startupinfo(self):
        kwargs = owp.headless_popen_kwargs()
        self.assertIsInstance(kwargs, dict)
        self.assertTrue(kwargs["creationflags"] & CREATE_NO_WINDOW)
        self.assertFalse(kwargs["creationflags"] & DETACHED_PROCESS)
        info = kwargs["startupinfo"]
        self.assertTrue(info.dwFlags & subprocess.STARTF_USESHOWWINDOW)
        self.assertEqual(info.wShowWindow, subprocess.SW_HIDE)

    @unittest.skipUnless(WINDOWS, "Windows-only flags")
    def test_detach_adds_detached_and_new_group(self):
        kwargs = owp.headless_popen_kwargs(detach=True)
        flags = kwargs["creationflags"]
        self.assertTrue(flags & CREATE_NO_WINDOW)
        self.assertTrue(flags & DETACHED_PROCESS)
        self.assertTrue(flags & CREATE_NEW_PROCESS_GROUP)

    @unittest.skipUnless(WINDOWS, "Windows-only flags")
    def test_startupinfo_not_shared_between_calls(self):
        first, second = owp.headless_popen_kwargs(), owp.headless_popen_kwargs()
        self.assertIsNot(first["startupinfo"], second["startupinfo"])

    def test_non_windows_fallback(self):
        with mock.patch.object(owp, "_WINDOWS", False):
            self.assertEqual(owp.headless_popen_kwargs(), {})
            self.assertEqual(owp.headless_popen_kwargs(detach=True),
                             {"start_new_session": True})

    @unittest.skipUnless(WINDOWS, "Windows-only flags")
    def test_kwargs_actually_capture_pipes_without_window(self):
        proc = subprocess.Popen(py("print('pipe-ok')"), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, **owp.headless_popen_kwargs())
        out, _ = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"pipe-ok", out)


class TestRunHeadlessTraced(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="owp_test_")
        self.addCleanup(self.tmp.cleanup)
        self.log_dir = Path(self.tmp.name)

    def trace_rows(self):
        path = self.log_dir / "headless_traced.ndjson"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_success_run_logs_and_trace(self):
        result = owp.run_headless_traced(py("print('hello-trace')"),
                                         log_dir=str(self.log_dir), timeout=30)
        self.assertEqual(result["exitCode"], 0)
        self.assertFalse(result["timedOut"])
        self.assertIn("hello-trace", result["stdout"])
        self.assertIsNotNone(result["pid"])
        self.assertIsInstance(result["durationMs"], int)
        self.assertFalse(result["alertWindowSpawned"])
        stdout_log = Path(result["stdoutLog"])
        self.assertTrue(stdout_log.exists())
        self.assertIn("hello-trace", stdout_log.read_text(encoding="utf-8"))
        rows = self.trace_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), TRACE_KEYS)
        self.assertEqual(rows[0]["exitCode"], 0)
        self.assertEqual(rows[0]["runId"], result["runId"])

    def test_nonzero_exit_records_failure_and_alert(self):
        with mock.patch.object(owp, "spawn_signal_window", return_value=object()) as spy:
            result = owp.run_headless_traced(
                py("import sys", "sys.stderr.write('boom-detail')", "sys.exit(3)"),
                log_dir=str(self.log_dir), timeout=30)
        self.assertEqual(result["exitCode"], 3)
        self.assertEqual(result["failureSignature"], "exit_3")
        self.assertIn("boom-detail", result["errorMessage"])
        spy.assert_called_once()
        self.assertEqual(spy.call_args[0][0], "error")
        self.assertTrue(result["alertWindowSpawned"])
        self.assertTrue(self.trace_rows()[0]["alertWindowSpawned"])

    def test_nonzero_exit_suppressed_no_window(self):
        with mock.patch.object(owp, "spawn_signal_window") as spy:
            result = owp.run_headless_traced(py("import sys", "sys.exit(2)"),
                                             log_dir=str(self.log_dir), timeout=30,
                                             suppress_ui=True)
        spy.assert_not_called()
        self.assertFalse(result["alertWindowSpawned"])
        self.assertEqual(result["failureSignature"], "exit_2")

    def test_alert_on_error_false_never_spawns(self):
        with mock.patch.object(owp, "spawn_signal_window") as spy:
            result = owp.run_headless_traced(py("import sys", "sys.exit(4)"),
                                             log_dir=str(self.log_dir), timeout=30,
                                             alert_on_error=False)
        spy.assert_not_called()
        self.assertFalse(result["alertWindowSpawned"])

    def test_timeout_kills_and_records(self):
        with mock.patch.object(owp, "spawn_signal_window", return_value=None):
            started = time.monotonic()
            result = owp.run_headless_traced(py("import time", "time.sleep(60)"),
                                             log_dir=str(self.log_dir), timeout=2)
        self.assertLess(time.monotonic() - started, 30)
        self.assertTrue(result["timedOut"])
        self.assertEqual(result["failureSignature"], "timeout")
        self.assertIn("timeout", result["errorMessage"])

    def test_spawn_error_is_captured_not_raised(self):
        result = owp.run_headless_traced(["definitely-not-a-real-binary-xyz123"],
                                         log_dir=str(self.log_dir), timeout=10,
                                         suppress_ui=True)
        self.assertEqual(result["failureSignature"], "spawn_error")
        self.assertIsNone(result["exitCode"])
        self.assertIsNone(result["pid"])
        self.assertIn("FileNotFoundError", result["errorMessage"])

    def test_approval_hold_triggers_approval_window(self):
        with mock.patch.object(owp, "spawn_signal_window", return_value=object()) as spy:
            result = owp.run_headless_traced(
                py("print('x')"), log_dir=str(self.log_dir), timeout=30,
                approval_state={"verdict": "HOLD"})
        self.assertEqual(result["exitCode"], 0)
        self.assertEqual(result["approvalVerdict"], "HOLD")
        spy.assert_called_once()
        self.assertEqual(spy.call_args[0][0], "approval")
        self.assertTrue(result["alertWindowSpawned"])

    def test_quiet_approval_does_not_signal(self):
        with mock.patch.object(owp, "spawn_signal_window") as spy:
            result = owp.run_headless_traced(
                py("print('x')"), log_dir=str(self.log_dir), timeout=30,
                approval_state={"verdict": "AUTO_APPROVED"})
        spy.assert_not_called()
        self.assertFalse(result["alertWindowSpawned"])
        self.assertEqual(result["approvalVerdict"], "AUTO_APPROVED")

    def test_secrets_redacted_in_logs_trace_and_head(self):
        secret = "abc123def456ghi789"
        cmd = py(f"print('token={secret}')") + ["--api-key", secret]
        result = owp.run_headless_traced(cmd, log_dir=str(self.log_dir), timeout=30)
        self.assertNotIn(secret, Path(result["stdoutLog"]).read_text(encoding="utf-8"))
        self.assertNotIn(secret, result["cmdHead"])
        row = self.trace_rows()[0]
        self.assertNotIn(secret, json.dumps(row))
        self.assertIn("***MASKED***", Path(result["stdoutLog"]).read_text(encoding="utf-8"))

    def test_explicit_trace_id_and_trace_path(self):
        trace_path = self.log_dir / "custom" / "trace.ndjson"
        result = owp.run_headless_traced(py("print('y')"), log_dir=str(self.log_dir),
                                         trace_id="trace-xyz", trace_path=str(trace_path),
                                         timeout=30)
        self.assertEqual(result["traceId"], "trace-xyz")
        rows = [json.loads(line) for line in
                trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(rows[0]["traceId"], "trace-xyz")

    def test_env_and_cwd_pass_through(self):
        env = dict(os.environ, OWP_MARK="marked-42")
        result = owp.run_headless_traced(
            py("import os", "print(os.environ['OWP_MARK'])"),
            cwd=self.tmp.name, env=env, log_dir=str(self.log_dir), timeout=30)
        self.assertEqual(result["exitCode"], 0)
        self.assertIn("marked-42", result["stdout"])
        self.assertEqual(result["cwd"], self.tmp.name)


class TestSpawnSignalWindow(unittest.TestCase):
    def test_suppress_param_returns_none(self):
        with mock.patch.object(owp.subprocess, "Popen") as popen:
            self.assertIsNone(owp.spawn_signal_window("error", "t", "m", suppress=True))
        popen.assert_not_called()

    def test_suppress_env_returns_none(self):
        with mock.patch.dict(os.environ, {"AWX_SUPPRESS_UI_ALERTS": "1"}):
            with mock.patch.object(owp.subprocess, "Popen") as popen:
                self.assertIsNone(owp.spawn_signal_window("error", "t", "m"))
        popen.assert_not_called()

    def test_non_windows_returns_none(self):
        with mock.patch.object(owp, "_WINDOWS", False):
            self.assertIsNone(owp.spawn_signal_window("error", "t", "m"))

    def test_missing_consoles_returns_none(self):
        with mock.patch.object(owp.subprocess, "Popen", side_effect=OSError("nope")):
            self.assertIsNone(owp.spawn_signal_window("error", "t", "m"))

    @unittest.skipUnless(WINDOWS, "Windows-only signal window")
    def test_real_window_spawns_nonblocking(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AWX_SUPPRESS_UI_ALERTS", None)
            started = time.monotonic()
            proc = owp.spawn_signal_window("error", "owp-test", "signal body text")
            try:
                self.assertIsNotNone(proc)
                self.assertIsInstance(proc.pid, int)
                self.assertLess(time.monotonic() - started, 15)
                self.assertIsNone(proc.poll())
            finally:
                if proc is not None:
                    proc.kill()
                    proc.wait(timeout=10)


class TestRedact(unittest.TestCase):
    def test_key_value_and_bearer(self):
        self.assertNotIn("tok12345678",
                         owp._redact("token=tok12345678 Bearer abcdefgh12345"))
        self.assertNotIn("abcdefgh12345",
                         owp._redact("token=tok12345678 Bearer abcdefgh12345"))

    def test_space_separated_and_sk(self):
        text = owp._redact("--token abcd1234efgh sk-ABCDEFGH1234")
        self.assertNotIn("abcd1234efgh", text)
        self.assertNotIn("sk-ABCDEFGH1234", text)

    def test_empty_and_none(self):
        self.assertEqual(owp._redact(""), "")
        self.assertIsNone(owp._redact(None))


class TestJobPreserved(unittest.TestCase):
    def test_job_api_surface_intact(self):
        for name in ("launch", "stop", "stop_and_observe", "members",
                     "active_count", "freeze_members", "close", "kill_on_close"):
            self.assertTrue(callable(getattr(owp.Job, name, None)), name)
        self.assertTrue(callable(owp.owned_endpoints))

    @unittest.skipUnless(WINDOWS, "Job objects are Windows-only")
    def test_job_create_and_close(self):
        job = owp.Job()
        self.assertTrue(job.handle)
        job.close()
        self.assertIsNone(job.handle)


if __name__ == "__main__":
    unittest.main()
