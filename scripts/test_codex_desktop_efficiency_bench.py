#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/codex_desktop_efficiency_bench.py."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_desktop_efficiency_bench as bench  # noqa: E402


class CodexDesktopEfficiencyBenchTests(unittest.TestCase):
    def test_offline_no_live_and_out_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            sdir = root / "sessions"
            sdir.mkdir()
            out_f = root / "bench.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench.main([
                    "--root", str(root),
                    "--sessions-dir", str(sdir),
                    "--no-live", "--json", "--out", str(out_f),
                ])
            self.assertEqual(rc, 0)
            doc = json.loads(buf.getvalue())
            self.assertEqual(doc["schemaVersion"], "awx.codex-desktop-eff-bench.v1")
            self.assertTrue(out_f.is_file())
            self.assertNotIn("liveMeasurements", doc)

    def test_batch_exec_helper(self):
        root = Path(__file__).resolve().parents[1]
        res = bench._bench_batch_exec(root)
        self.assertGreaterEqual(res["serialCallsBefore"], 5)
        self.assertEqual(res["batchCallsAfter"], 1)


class HeadlessReuseAuditTests(unittest.TestCase):
    """uaw:codex-bg-exec-reuse measured audit metrics (offline fixtures only)."""

    def _root(self, td):
        root = Path(td)
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        return root

    def test_win_spawn_coverage_counts(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._root(td)
            (root / "scripts" / "a.py").write_text(
                "import subprocess\n"
                "subprocess.run(['x'], capture_output=True)\n"
                "subprocess.run(\n"
                "    ['y'], creationflags=subprocess.CREATE_NO_WINDOW)\n"
                "subprocess.Popen(['z'], **headless_popen_kwargs())\n",
                encoding="utf-8")
            res = bench._audit_win_spawn_coverage(root)
            self.assertEqual(res["filesScanned"], 1)
            self.assertEqual(res["spawnSites"], 3)
            self.assertEqual(res["coveredSites"], 2)
            self.assertEqual(res["missingSites"], 1)
            self.assertEqual(res["mode"], "measured")
            self.assertEqual(res["topMissingFiles"],
                             [{"file": "a.py", "sites": 1}])

    def test_ps_hide_coverage_and_codex_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._root(td)
            (root / "scripts" / "x.ps1").write_text(
                "Start-Process foo -WindowStyle Hidden\n"
                "Start-Process bar\n", encoding="utf-8")
            (root / "a.bat").write_text(
                "@echo off\n"
                'if "%CODEX_THREAD_ID%"=="" pause\n'
                "start /b x.exe\n"
                "start y.exe\n", encoding="utf-8")
            (root / "b.bat").write_text("@echo off\necho hi\n",
                                        encoding="utf-8")
            res = bench._audit_ps_hide_coverage(root)
            self.assertEqual(res["ps1Files"], 1)
            self.assertEqual(res["batFiles"], 2)
            self.assertEqual(res["spawnSites"], 4)
            self.assertEqual(res["hiddenSites"], 2)
            self.assertEqual(res["missingSites"], 2)
            self.assertEqual(res["codexThreadGuard"]["withGuard"], 1)
            self.assertEqual(res["codexThreadGuard"]["missingGuard"], 1)
            self.assertEqual(res["mode"], "measured")

    def test_logical_lines_joins_continuations(self):
        lines = ["Start-Process foo `", "-WindowStyle Hidden", "echo done"]
        joined = bench._logical_lines(lines, "`")
        self.assertEqual(joined[0],
                         "Start-Process foo -WindowStyle Hidden")

    def test_trace_readiness_temp_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._root(td)
            res = bench._audit_trace_readiness(root)
            self.assertTrue(res["writableProbe"])
            self.assertIsNone(res["probeError"])
            self.assertTrue(res["logsDir"])
            self.assertFalse(res["tracesJsonl"])
            self.assertEqual(res["mode"], "measured")

    def test_hidden_spawn_kwargs_shape(self):
        kw = bench._hidden_spawn_kwargs()
        self.assertIsInstance(kw, dict)
        if os.name == "nt":
            self.assertIn("creationflags", kw)

    def test_no_live_skips_headless_audit(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._root(td)
            sdir = root / "sessions"
            sdir.mkdir()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bench.main([
                    "--root", str(root), "--sessions-dir", str(sdir),
                    "--no-live", "--json",
                ])
            self.assertEqual(rc, 0)
            doc = json.loads(buf.getvalue())
            self.assertNotIn("liveMeasurements", doc)


if __name__ == "__main__":
    unittest.main()
