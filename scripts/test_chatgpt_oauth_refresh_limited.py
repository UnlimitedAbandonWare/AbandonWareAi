"""Offline tests for scripts/chatgpt_oauth_refresh_limited.ps1.

The helper must drive a one-shot schtasks task at /RL LIMITED so the
chatgpt-oauth refresh write runs under the normal user's token. The real
Task Scheduler is replaced by a stub .cmd so tests never touch real tasks.
Synthetic fixtures only, no secrets, no network."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PS1 = REPO / "scripts" / "chatgpt_oauth_refresh_limited.ps1"
FLOW = REPO / "scripts" / "chatgpt_oauth_flow.py"
SPEC = importlib.util.spec_from_file_location("chatgpt_oauth_flow", FLOW) \
    if FLOW.exists() else None
F = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    SPEC.loader.exec_module(F)

STUB_CMD = """@echo off
setlocal enabledelayedexpansion
echo %*>>"%STUB_LOG%"
if /i "%~1"=="/Run" (
  if defined STUB_APPLOG (echo %STUB_APPLINE%>>"%STUB_APPLOG%")
)
if /i "%~1"=="/Query" (
  set N=0
  if exist "%STUB_N%" set /p N=<"%STUB_N%"
  set /a N=N+1
  >"%STUB_N%" echo !N!
  if !N! leq %STUB_RUNPOLLS% (
    echo "H","\\\\TASK","t","Running","x","t","267009","a","c","."
  ) else (
    echo "H","\\\\TASK","t","Ready","x","t","%STUB_RESULT%","a","c","."
  )
)
exit /b 0
"""


def run_ps(args, env=None, timeout=120):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(
        ["powershell", "-NoProfile", "-File", str(PS1)] + args,
        capture_output=True, text=True, timeout=timeout, env=e,
        cwd=str(REPO))


class RefreshLimitedPlanTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(PS1.exists(), "chatgpt_oauth_refresh_limited.ps1 missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stub = self.root / "stub_schtasks.cmd"
        self.stub.write_text(STUB_CMD, encoding="ascii")
        self.stub_log = self.root / "calls.log"

    def _plan(self):
        return run_ps(["-PlanOnly", "-Root", str(self.root),
                       "-RunAsUser", "TESTDOM\\nninn",
                       "-TaskName", "awx-test-shape",
                       "-SchtasksExe", str(self.stub)],
                      env={"STUB_LOG": str(self.stub_log)})

    def test_plan_only_preserves_root(self):
        def snapshot():
            return {str(p.relative_to(self.root)):
                    p.read_bytes() if p.is_file() else None
                    for p in self.root.rglob("*")}

        for sentinel in (False, True):
            with self.subTest(sentinel=sentinel):
                if sentinel:
                    target = self.root / "var" / "awx-oauth-refresh-limited-task.cmd"
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(b"@echo task-owned sentinel\r\n")
                before = snapshot()
                result = self._plan()
                self.assertEqual(result.returncode, 0,
                                 result.stdout + result.stderr)
                self.assertEqual(snapshot(), before)
                self.assertFalse(self.stub_log.exists())

    def test_plan_only_task_shape(self):
        r = self._plan()
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        create = [line for line in out.splitlines() if "/Create" in line]
        self.assertEqual(len(create), 1, out)
        line = create[0]
        self.assertIn("/RL LIMITED", line)
        self.assertIn("/SC ONCE", line)
        self.assertIn("/RU TESTDOM\\nninn", line)
        self.assertNotIn("/RP", line)
        self.assertNotIn("password", out.lower())
        # The task payload must run the harness refresh subcommand.
        self.assertIn("chatgpt_oauth_flow.py", out)
        self.assertIn("refresh", out)
        self.assertTrue(any("/Run" in line for line in out.splitlines()), out)
        self.assertTrue(any("/Query" in line for line in out.splitlines()), out)
        self.assertTrue(any("/Delete" in line for line in out.splitlines()), out)


class RefreshLimitedFlowTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(PS1.exists(), "chatgpt_oauth_refresh_limited.ps1 missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stub = Path(self.tmp.name) / "stub_schtasks.cmd"
        self.stub.write_text(STUB_CMD, encoding="ascii")
        self.stub_log = Path(self.tmp.name) / "calls.log"
        self.stub_n = Path(self.tmp.name) / "n.txt"
        self.app_log = Path(self.tmp.name) / "refresh.log"
        self.verdict = Path(self.tmp.name) / "verdict.json"

    def env(self, result="0", runpolls="1", appline=None):
        env = {"STUB_LOG": str(self.stub_log), "STUB_N": str(self.stub_n),
               "STUB_RESULT": result, "STUB_RUNPOLLS": runpolls}
        if appline is not None:
            env["STUB_APPLOG"] = str(self.app_log)
            env["STUB_APPLINE"] = appline
        return env

    def args(self):
        return ["-Root", self.tmp.name, "-RunAsUser", "TESTDOM\\nninn",
                "-TaskName", "awx-test-flow", "-SchtasksExe", str(self.stub),
                "-LogPath", str(self.app_log), "-VerdictPath", str(self.verdict)]

    def test_success_flow_polls_and_deletes(self):
        r = run_ps(self.args(), env=self.env(result="0", runpolls="1",
                                             appline="refresh OK"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("verdict=OK", r.stdout + r.stderr)
        calls = self.stub_log.read_text(encoding="ascii")
        self.assertIn("/Create", calls)
        self.assertIn("/RL LIMITED", calls)
        self.assertIn("/RU TESTDOM\\nninn", calls)
        self.assertNotIn("/RP", calls)
        self.assertIn("/Run", calls)
        self.assertIn("/Query", calls)
        self.assertIn("/Delete", calls)

    def test_refresh_exit_code_propagates(self):
        r = run_ps(self.args(), env=self.env(result="3", runpolls="0"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("/Delete", self.stub_log.read_text(encoding="ascii"))

    def test_timeout_still_deletes(self):
        r = run_ps(self.args() + ["-TimeoutSeconds", "3"],
                   env=self.env(result="0", runpolls="999"), timeout=60)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("/Delete", self.stub_log.read_text(encoding="ascii"))

    def test_unverified_success_is_not_green(self):
        # The silent-green class behind the 2026-11-06..09 awx-keepalive ASKs:
        # a task Last Result of 0 with no "refresh OK" in the log delta must
        # never exit 0.
        r = run_ps(self.args(), env=self.env(result="0", runpolls="0"))
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("verdict=REFRESH_FAILED", r.stdout + r.stderr)
        self.assertIn("unverified_success", r.stdout + r.stderr)

    def test_invalid_grant_delta_marks_auth_required(self):
        # Task exit 0 but the run's log delta carries invalid_grant evidence:
        # the verdict is AUTH_REQUIRED and the exit code is non-zero.
        r = run_ps(self.args(),
                   env=self.env(result="0", runpolls="0",
                                appline="ERROR exit=3: token endpoint HTTP 400: invalid_grant"))
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("verdict=AUTH_REQUIRED", r.stdout + r.stderr)
        self.assertIn("invalid_grant", r.stdout + r.stderr)
        doc = json.loads(self.verdict.read_text(encoding="utf-8"))
        self.assertEqual(doc["verdict"], "AUTH_REQUIRED")
        self.assertEqual(doc["reasonCode"], "invalid_grant")
        self.assertNotEqual(doc["exitCode"], 0)
        self.assertFalse(doc["refreshVerified"])

    def test_verdict_has_no_secret_values(self):
        r = run_ps(self.args(), env=self.env(result="0", runpolls="1",
                                             appline="refresh OK"))
        out = r.stdout + r.stderr
        for marker in ("access_token", "refresh_token=", "eyJ", "Bearer "):
            self.assertNotIn(marker, out)
        doc = json.loads(self.verdict.read_text(encoding="utf-8"))
        self.assertEqual(doc["verdict"], "OK")
        self.assertTrue(doc["refreshVerified"])


class OwnerCheckPreservedTest(unittest.TestCase):
    """The fail-closed storage-protection compare must still raise on a
    staged-vs-existing security-descriptor mismatch (owner=BA vs owner=user
    was the live failure)."""

    def setUp(self):
        self.assertIsNotNone(F, "chatgpt_oauth_flow helper is not implemented")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".secrets").mkdir(parents=True, exist_ok=True)
        self.creds = self.root / ".secrets" / "chatgpt_oauth_credentials.json"
        self.creds.write_text(json.dumps({"access_token": "old"}),
                              encoding="utf-8")

    @unittest.skipUnless(os.name == "nt", "Windows SD compare only")
    def test_protection_mismatch_fails_closed(self):
        before = self.creds.read_bytes()
        original = F._windows_file_security

        def fake(path):
            return (b"SD-EXISTING-OWNER-USER" if str(path).endswith(".json")
                    else b"SD-STAGED-OWNER-BA")

        F._windows_file_security = fake
        try:
            with self.assertRaises(PermissionError) as cm:
                F._atomic_write_json(self.creds, {"access_token": "new"})
            self.assertIn("protection differs", str(cm.exception))
        finally:
            F._windows_file_security = original
        self.assertEqual(self.creds.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
