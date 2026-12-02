#!/usr/bin/env python3
"""Contract tests for the Devin-worker service-port restart guard.

Inside a Devin worker session (AWX_EXEC_ROLE=worker, or DEVIN_RUN_ID /
AWX_AGY_WORKER_ORIGIN=devin) that lacks AWX_PORT_AUTH_TOKEN, the PreToolUse
shell hook must block direct service-port restarts/kills and point the
worker at central_exec_coordinator.py enqueue-verify. Coordinators holding
the token and non-worker sessions are unaffected.
"""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_work_guard as g  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_WORKER_VARS = ("AWX_EXEC_ROLE", "AWX_AGY_WORKER_ORIGIN", "DEVIN_RUN_ID",
                "AWX_PORT_AUTH_TOKEN")


def worker_env(**overrides):
    """Deterministic env patch: clears all worker/token vars, then applies
    the caller's overrides. Never depends on the ambient environment."""
    base = {name: "" for name in _WORKER_VARS}
    base.update(overrides)
    return patch.dict(os.environ, base)


class WorkerDetection(unittest.TestCase):
    def test_env_matrix(self):
        with worker_env():
            self.assertFalse(g.devin_worker_without_port_auth(os.environ))
        for env in ({"AWX_EXEC_ROLE": "worker"}, {"AWX_EXEC_ROLE": "WORKER"},
                    {"DEVIN_RUN_ID": "run-1"},
                    {"AWX_AGY_WORKER_ORIGIN": "devin"}):
            with worker_env(**env):
                self.assertTrue(
                    g.devin_worker_without_port_auth(os.environ), env)
        for env in ({"AWX_EXEC_ROLE": "worker",
                     "AWX_PORT_AUTH_TOKEN": "tok"},
                    {"AWX_PORT_AUTH_TOKEN": "tok"},
                    {"DEVIN_RUN_ID": "run-1", "AWX_PORT_AUTH_TOKEN": "  x "}):
            with worker_env(**env):
                self.assertFalse(
                    g.devin_worker_without_port_auth(os.environ), env)


class PortGuardKinds(unittest.TestCase):
    def test_restart_scripts(self):
        for cmd in ("Start-RAG.bat", ".\\Start-RAG.bat",
                    "cmd /c ForceRestart-RAG.bat",
                    "powershell -File .\\Close-RAG.bat",
                    "Close-Meta-Display.bat"):
            self.assertEqual("service-restart-script",
                             g.port_guard_kind(cmd), cmd)

    def test_manage_promote_dev(self):
        for cmd in ("python manage.py promote", "python -B manage.py dev",
                    "manage.py promote --target live"):
            self.assertEqual("manage-promote-dev",
                             g.port_guard_kind(cmd), cmd)

    def test_service_port_kill(self):
        for port in g.GUARDED_SERVICE_PORTS:
            cmd = ("Stop-Process -Id (Get-NetTCPConnection -LocalPort %s"
                   ").OwningProcess" % port)
            self.assertEqual("service-port-kill",
                             g.port_guard_kind(cmd), cmd)
            cmd = "netstat -ano | findstr %s & taskkill /F /PID 9" % port
            self.assertEqual("service-port-kill",
                             g.port_guard_kind(cmd), cmd)

    def test_clean_commands(self):
        for cmd in ("taskkill /F /PID 4242",
                    "Stop-Process -Id (Get-NetTCPConnection -LocalPort 29999"
                    ").OwningProcess",
                    "python manage.py check", "python manage.py runserver",
                    "python manage.py develop", "Get-Content docs/PORT.md",
                    "rg -n 18180 scripts"):
            self.assertEqual("", g.port_guard_kind(cmd), cmd)


class WorkerPortGuardHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "main" / "java").mkdir(parents=True)
        (self.root / "main" / "java" / "Foo.java").write_text("x\n")
        self.ledger = str(self.root / "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _pre(self, cmd, tool="exec", env=None, **extra):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"command": cmd}, "tool_use_id": "w1", **extra}
        with (env if env is not None else worker_env(AWX_EXEC_ROLE="worker")):
            return g.hook(self.root, event, self.ledger)

    def test_worker_blocks_restart_scripts_devin(self):
        for cmd in ("Start-RAG.bat", ".\\ForceRestart-RAG.bat",
                    "cmd /c Close-RAG.bat", "Close-Meta-Display.bat"):
            with self.subTest(cmd=cmd):
                payload, code = self._pre(cmd)
                self.assertEqual(2, code)
                self.assertEqual("block", payload["decision"])
                self.assertIn("worker-port-restart-guard", payload["reason"])
                self.assertIn("central_exec_coordinator.py", payload["reason"])
                self.assertIn("enqueue-verify", payload["reason"])
                self.assertEqual("service-restart-script",
                                 payload["verdict"]["portGuard"])

    def test_worker_blocks_restart_script_codex(self):
        payload, code = self._pre("Start-RAG.bat", tool="Bash")
        self.assertEqual(2, code)
        hso = payload["hookSpecificOutput"]
        self.assertEqual("deny", hso["permissionDecision"])
        self.assertIn("enqueue-verify", hso["permissionDecisionReason"])

    def test_worker_blocks_manage_and_port_kill(self):
        for cmd in ("python manage.py promote", "python -B manage.py dev",
                    "python -B run/g2-runtime/manage.py refresh-dev",
                    "python -B run/g2-runtime/manage.py candidate",
                    "Port-Aware-Reload.bat", "Start-Meta-Display.bat",
                    "taskkill /F /PID 9 & rem port 18180",
                    "taskkill /F /PID 9 & rem port 19950",
                    "Stop-Process -Id (Get-NetTCPConnection -LocalPort 18190"
                    ").OwningProcess"):
            with self.subTest(cmd=cmd):
                self.assertEqual(2, self._pre(cmd)[1])

    def test_worker_detection_env_variants_block(self):
        for env in (worker_env(DEVIN_RUN_ID="run-9"),
                    worker_env(AWX_AGY_WORKER_ORIGIN="devin")):
            with self.subTest(env=env):
                self.assertEqual(2, self._pre("Start-RAG.bat", env=env)[1])

    def test_coordinator_token_allows(self):
        for env in (worker_env(AWX_EXEC_ROLE="worker",
                               AWX_PORT_AUTH_TOKEN="token-1"),
                    worker_env(AWX_PORT_AUTH_TOKEN="token-1")):
            with self.subTest(env=env):
                payload, code = self._pre("Start-RAG.bat", env=env)
                self.assertEqual(0, code)
                self.assertEqual("approve", payload["decision"])

    def test_non_worker_unaffected(self):
        for cmd in ("Start-RAG.bat", "Close-RAG.bat",
                    "python manage.py promote"):
            with self.subTest(cmd=cmd):
                payload, code = self._pre(cmd, env=worker_env())
                self.assertEqual(0, code)
                self.assertEqual("approve", payload["decision"])
        payload, code = self._pre("Start-RAG.bat", tool="Bash",
                                  env=worker_env())
        self.assertEqual(0, code)
        self.assertIsNone(payload)  # codex allow = empty stdout

    def test_worker_normal_commands_unaffected(self):
        for cmd in ("Get-Content main/java/Foo.java",
                    "python manage.py check", "taskkill /F /PID 4242",
                    "rg -n guard scripts"):
            with self.subTest(cmd=cmd):
                self.assertEqual(0, self._pre(cmd)[1])

    def test_worker_normal_guard_still_applies(self):
        payload, code = self._pre("Get-Content main/java/Missing.java")
        self.assertEqual(2, code)
        self.assertIn("path-does-not-exist", payload["reason"])

    def test_post_tool_use_not_port_blocked(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Start-RAG.bat"},
                 "tool_response": {"success": True, "output": "done"}}
        with worker_env(AWX_EXEC_ROLE="worker"):
            payload, code = g.hook(self.root, event, self.ledger)
        self.assertEqual(0, code)
        self.assertNotEqual("block", (payload or {}).get("decision"))

    def test_trace_records_port_guard_reason_without_command(self):
        with worker_env(AWX_EXEC_ROLE="worker"):
            payload, code = g.hook(
                self.root,
                {"hook_event_name": "PreToolUse", "tool_name": "exec",
                 "tool_input": {"command": "Start-RAG.bat"},
                 "tool_use_id": "wt1"},
                self.ledger)
            self.assertEqual(2, code)
            self.assertEqual("block", payload["decision"])
            row = json.loads(g.trace_path(self.root)
                             .read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual("worker-port-restart-guard", row["reasonCode"])
        self.assertEqual(2, row["exit"])
        self.assertNotIn("command", row)


if __name__ == "__main__":
    unittest.main()
