#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/codex_dup_trunc_miner.py."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_dup_trunc_miner as miner  # noqa: E402


class DupTruncMinerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name)

    def _write_rollout(self, name: str, events: list[dict]) -> Path:
        p = self.sdir / name
        p.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
        return p

    def test_detects_repeats_truncs_and_err5(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        meta = {"type": "session_meta", "payload": {"source": "vscode", "timestamp": f"{today}T01:00:00Z"}}
        evs = [meta]
        for _ in range(4):
            evs.append({
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "input": "await tools.exec_command({ cmd: 'Get-Content scripts/foo.py' });",
                },
            })
        evs.append({"type": "response_item", "payload": {"type": "function_call", "name": "wait", "arguments": "{}"}})
        evs.append({
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "output": "Warning: truncated output (original token count: 12000)\nrg: x: os error 5\nExit code: 2",
            },
        })
        self._write_rollout("r1.jsonl", evs)
        rep = miner.scan_rollouts(self.sdir, days=3, max_files=10, source_filter="vscode")
        self.assertEqual(rep["filesScanned"], 1)
        self.assertEqual(rep["waitCalls"], 1)
        self.assertEqual(rep["truncatedEvents"], 1)
        self.assertEqual(rep["truncatedOriginalTokens"], 12000)
        self.assertEqual(rep["osError5Hits"], 1)
        self.assertEqual(rep["failedOutputs"], 1)
        self.assertEqual(rep["topRepeatedCommands"][0]["count"], 4)
        self.assertIn("codex_batch_exec", rep["recommendations"][0]["recommendation"])

    def test_cli_json_and_out(self):
        out_f = self.sdir / "out.json"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = miner.main(["--sessions-dir", str(self.sdir), "--json", "--out", str(out_f)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_f.is_file())
        self.assertEqual(json.loads(buf.getvalue())["filesScanned"], 0)


if __name__ == "__main__":
    unittest.main()
