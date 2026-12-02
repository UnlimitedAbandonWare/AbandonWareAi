#!/usr/bin/env python3
"""Offline unit tests for scripts/grok_agy_console.ps1."""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "grok_agy_console.ps1"


class GrokAgyConsoleTest(unittest.TestCase):
    def _dry_run(self, *extra_ps_args):
        cmd = [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(SCRIPT), "-DryRun", *extra_ps_args,
        ]
        proc = subprocess.run(
            cmd, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return json.loads(proc.stdout.strip())

    def test_dry_run_enforces_codex_and_foreign_mcp_isolation(self):
        data = self._dry_run("-Inspect", "-RefreshContext")
        self.assertTrue(data["ok"])
        self.assertTrue(data["dryRun"])
        self.assertTrue(data["refreshContext"])
        self.assertEqual(data["isolatedEnv"], {
            "GROK_CODEX_SESSIONS_ENABLED": "false",
            "GROK_CURSOR_MCPS_ENABLED": "false",
            "GROK_CLAUDE_MCPS_ENABLED": "false",
        })
        self.assertEqual(data["grokArgs"], ["inspect", "--json"])

    def test_dry_run_headless_args_include_no_memory_and_tools(self):
        data = self._dry_run("-HeadlessPrompt", "Read latest context", "-Tools", "read_file,list_dir")
        self.assertIn("-p", data["grokArgs"])
        self.assertIn("Read latest context", data["grokArgs"])
        self.assertIn("--no-memory", data["grokArgs"])
        self.assertIn("--tools", data["grokArgs"])
        self.assertIn("read_file,list_dir", data["grokArgs"])

    def test_default_headless_uses_the_scoped_terminal(self):
        data = self._dry_run("-HeadlessPrompt", "Inspect commit window")
        self.assertEqual(data["isolatedEnv"]["AWX_GROK_SCOPED_EXEC"], "1")
        self.assertIn("dontAsk", data["grokArgs"])
        self.assertIn("run_terminal_command", data["grokArgs"])
        self.assertIn("MCPTool", data["grokArgs"])
        self.assertNotIn("--always-approve", data["grokArgs"])


if __name__ == "__main__":
    unittest.main()
