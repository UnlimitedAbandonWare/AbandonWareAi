import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import grok_scoped_exec as scoped


class ScopedGrokTests(unittest.TestCase):
    def test_grok_cadence_wake_has_no_model_supplied_task_or_unbound_dispatch(self):
        command = scoped.PREFIX + "cadence-wake"
        event = {"toolInput": {"command": command}}
        with patch.dict(os.environ, {}, clear=True), patch.object(scoped.subprocess, "Popen") as child:
            self.assertFalse(scoped.allowed_hook_call(scoped.ROOT, event, command))
            self.assertEqual(scoped.run_action("cadence-wake", None)["reason"], "cadence_scope_missing")
            child.assert_not_called()
        with patch.dict(os.environ, {"AWX_GROK_CADENCE_TASK": "test-cadence",
                                     "AWX_GROK_CADENCE_PLAN": "a" * 64}):
            self.assertTrue(scoped.allowed_hook_call(scoped.ROOT, event, command))
            self.assertFalse(scoped.allowed_hook_call(scoped.ROOT, event, command + " foreign"))

    def test_registered_pre_hook_fences_commands_and_native_background_options(self):
        command = scoped.PREFIX + "git-status"
        registration = json.loads((scoped.ROOT / ".grok/hooks/work-guard.json").read_text())["hooks"]
        self.assertIs(registration["PreToolUse"][0]["hooks"][0]["failClosed"], True)
        wrapper = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                   str(scoped.ROOT / "scripts/agent_work_guard.ps1"), "-Grok", "-PreTool"]
        for arguments, expected in (
            ({"command": command}, 0),
            ({"command": "git push --dry-run . HEAD"}, 2),
            ({"command": "Get-Content .secrets/scoped-probe.invalid"}, 2),
            ({"command": "Remove-Item -LiteralPath scoped-probe.invalid -WhatIf"}, 2),
            ({"command": "python -c print(42)"}, 2),
            ({"command": command + " && echo unsafe-chaining"}, 2),
            ({"command": command, "cwd": "scripts"}, 2),
            ({"command": command, "cwd": "\\"}, 2),
            ({"command": command, "is_background": True}, 2),
            ({"command": command, "timeout": 0}, 2),
            ({"command": command, "timeout": "0.0"}, 2),
            ({"command": command, "block_until_ms": 0}, 2),
            ({"command": "echo wrong-command", "cmd": command}, 2),
        ):
            with self.subTest(input=arguments):
                event = {"hookEventName": "PreToolUse", "toolName": "Bash", "toolInput": arguments}
                result = subprocess.run(wrapper, input=json.dumps(event), encoding="utf-8", capture_output=True,
                                        cwd=scoped.ROOT, timeout=20,
                                        env={**os.environ, "AWX_GROK_SCOPED_EXEC": "1", "AWX_WORK_GUARD_QUIET": "1"})
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_generated_check_runs_real_child_before_follow_up(self):
        first = scoped.python_check(0)
        second = scoped.python_check(1)
        self.assertEqual((first["childExit"], first["reason"], first["result"]), (3, "check_input_zero", 41))
        self.assertEqual((second["childExit"], second["result"]), (0, 42))
        self.assertGreater(first["childPid"], 0)
        self.assertGreater(second["childPid"], 0)
        self.assertNotEqual(first["scriptSha256"], second["scriptSha256"])

    def test_status_projects_counts_and_excludes_unapproved_fields(self):
        owner_data = {"schemaVersion": "awx.git-tools.v1", "ok": True,
                      "data": {"ok": True, "changedCount": 8, "indexLock": {"present": True}, "path": "internal"}}
        self.assertEqual(scoped.owner_fields("git-status", owner_data), {"changedCount": 8, "indexLockPresent": True})

    def test_watcher_exits_on_unreadable_manifest_without_unbounded_retry(self):
        path = scoped.ROOT / scoped.ACTIONS["fleet-health"][0]
        spec = importlib.util.spec_from_file_location("watch_fixture", path)
        watcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(watcher)
        with tempfile.TemporaryDirectory() as tmp:
            missing_manifest = Path(tmp) / "missing.json"
            saved_snapshot = watcher.snapshot
            with patch.object(watcher, "snapshot", side_effect=lambda: saved_snapshot(missing_manifest)), \
                 patch.object(watcher.time, "monotonic", side_effect=[0, 3]), patch("builtins.print") as emit:
                self.assertEqual(watcher.watch(1, 1, False), 124)
        self.assertIn("WATCH_TIMEOUT", emit.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
