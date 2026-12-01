#!/usr/bin/env python3
"""test_agent_proc_inspect.py — Unit tests for agent_proc_inspect.py.

Verifies:
1. doctor returns ok: true
2. who-owns runs without errors and returns json
3. token blowout protection (classpath compression)
4. mask_sensitive masks API keys and tokens
5. markdown format emission
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "agent_proc_inspect.py"

sys.path.insert(0, str(ROOT / "scripts"))
import agent_proc_inspect as api


class TestAgentProcInspect(unittest.TestCase):
    def test_mask_sensitive(self):
        text = "Running with api_key=sk-1234567890abcdef and secret: mySecret123"
        masked = api.mask_sensitive(text)
        self.assertNotIn("sk-1234567890abcdef", masked)
        self.assertIn("***MASKED***", masked)

    def test_compact_cmdline(self):
        cmd = ["java.exe", "-cp", "C:\\foo\\bar.jar;C:\\foo\\baz.jar", "com.example.App"]
        compact = api.compact_cmdline(cmd)
        self.assertIn("[classpath: compressed]", compact)
        self.assertNotIn("bar.jar", compact)

    def test_compact_cmdline_long_args_truncated(self):
        """25KB+ argument lists must collapse to a short summary (token blowout guard)."""
        huge_arg = "x" * 30000
        cmd = ["java.exe", "-cp", "a.jar;" * 5000 + "z.jar", "-Dprop=" + huge_arg, "App"]
        compact = api.compact_cmdline(cmd)
        self.assertLessEqual(len(compact), 200)
        self.assertTrue(compact.endswith("..."))
        self.assertNotIn(huge_arg, compact)

    def test_doctor_command(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "doctor"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertTrue(data.get("ok"))
        self.assertTrue(data.get("pex_present"))
        self.assertTrue(data.get("psutil"))

    def test_who_owns_cli(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "who-owns", "18180"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        # return code is 0 (if listening) or 2 (if free)
        self.assertIn(proc.returncode, (0, 2))
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("port"), 18180)
        self.assertIn("owners", data)

    def test_who_owns_md_format(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "who-owns", "18180", "--md"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertIn(proc.returncode, (0, 2))
        self.assertIn("Port 18180 Owner Check", proc.stdout)

    def test_ports_listen(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "ports", "--listen"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        # 0 ok / 2 conflicts found
        self.assertIn(proc.returncode, (0, 2))
        data = json.loads(proc.stdout)
        self.assertIn("ports", data)
        self.assertIn("total", data)

    def test_tree(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "tree", "--depth", "2"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.strip())

    def test_loops(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "loops"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        # 0 no findings / 2 findings detected
        self.assertIn(proc.returncode, (0, 2))
        data = json.loads(proc.stdout)
        self.assertIn("findings", data)
        self.assertIn("snaps_loaded", data)

    def test_deadpid(self):
        cmd = [sys.executable, "-B", str(SCRIPT), "deadpid"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertIn(proc.returncode, (0, 2))
        data = json.loads(proc.stdout)
        self.assertIn("ok", data)


if __name__ == "__main__":
    unittest.main()
