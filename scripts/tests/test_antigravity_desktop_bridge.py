#!/usr/bin/env python3
"""test_antigravity_desktop_bridge.py - Unit tests for Antigravity Desktop Bridge."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import antigravity_desktop_bridge as bridge


class TestAntigravityDesktopBridge(unittest.TestCase):
    def test_get_recent_sessions_structure(self):
        with TemporaryDirectory() as directory:
            brain = Path(directory)
            logs = brain / "fixture-session" / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            (logs / "transcript.jsonl").write_text(
                '{"type":"USER_INPUT","content":"synthetic note"}\n', encoding="utf-8"
            )
            with patch.object(bridge, "BRAIN_DIR", brain):
                sessions = bridge.get_recent_sessions(limit=2)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["session_id"], "fixture-session")
        self.assertEqual(sessions[0]["prompt_count"], 1)
        self.assertIn("modified_time", sessions[0])

    @patch("subprocess.run")
    def test_desktop_injection_refuses_both_paste_and_submit(self, mock_run):
        mock_run.return_value.stdout = "SUCCESS: synthetic window\n"
        for press_enter in (False, True):
            with self.subTest(press_enter=press_enter):
                result = bridge.inject_into_antigravity_desktop("synthetic input", press_enter)
                self.assertFalse(result["copied_to_clipboard"])
                self.assertFalse(result["desktop_injected"])
                self.assertEqual(result["reason"], "antigravity_automation_disabled")
        mock_run.assert_not_called()

    @patch("subprocess.run")
    def test_legacy_inject_command_fails_closed(self, mock_run):
        output = StringIO()
        command = ["bridge", "inject", "--text", "synthetic input", "--press-enter"]
        with patch.object(sys, "argv", command), redirect_stdout(output):
            self.assertEqual(bridge.main(), 2)
        self.assertIn("antigravity_automation_disabled", output.getvalue())
        self.assertNotIn("synthetic input", output.getvalue())
        mock_run.assert_not_called()

    @patch("subprocess.run")
    def test_trigger_auto_devin(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Devin Launched Successfully\n"
        mock_proc.stderr = ""
        mock_run.return_value = mock_proc

        res = bridge.trigger_auto_devin("test-topic", "test goal", "test_file.py")
        self.assertTrue(res["success"])
        self.assertEqual(res["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
