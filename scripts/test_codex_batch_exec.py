#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/codex_batch_exec.py."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_batch_exec as cbe  # noqa: E402


def _run(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = cbe.main(argv)
    return rc, out.getvalue()


class CodexBatchExecTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "a.py").write_text("l1\nl2\nl3\nl4\n", encoding="utf-8")
        (self.root / "scripts" / "b.py").write_text("x1\nx2\n", encoding="utf-8")
        (self.root / ".env.local").write_text("SECRET=123\n", encoding="utf-8")

    def test_utf8_bom_and_tail_byte_boundary(self):
        (self.root / "bom.txt").write_text("한글🙂\n", encoding="utf-8-sig")
        row = cbe.read_slice_entry("bom.txt:1", self.root, 32)
        self.assertEqual(["    1| 한글🙂"], row["lines"])
        self.assertEqual(("🙂", True), cbe._tail_bytes("한🙂", 5))
        self.assertEqual(("", True), cbe._tail_bytes("🙂", 3))

    def test_multi_slice_and_secret_block(self):
        rc, out = _run([
            "--root", str(self.root),
            "--slice", "scripts/a.py:2:3",
            "--slice", "scripts/b.py:1:2",
            "--slice", ".env.local:1:2",
        ])
        self.assertEqual(rc, 0)
        doc = json.loads(out)
        self.assertTrue(doc["ok"])
        self.assertEqual(len(doc["slices"]), 3)
        self.assertTrue(doc["slices"][0]["ok"])
        self.assertEqual(doc["slices"][0]["lines"], ["    2| l2", "    3| l3"])
        self.assertFalse(doc["slices"][2]["ok"])
        self.assertEqual(doc["slices"][2]["error"], "blocked-secret-path")

    def test_ranges_share_only_an_unchanged_file_in_one_batch(self):
        from unittest.mock import patch
        source = self.root / "scripts/a.py"
        reads = []
        original = Path.read_text

        def counted(path, *args, **kwargs):
            if path == source:
                reads.append(path)

            return original(path, *args, **kwargs)

        args = ["--root", str(self.root), "--slice", "scripts/a.py:1:1",
                "--slice", "scripts/b.py:2:2", "--slice", "scripts/a.py:3:4"]
        with patch.object(Path, "read_text", counted):
            rc, output = _run(args)
            self.assertEqual(rc, 0)
            self.assertEqual(len(reads), 1)
            self.assertEqual(json.loads(output)["slices"][2]["lines"], ["    3| l3", "    4| l4"])
            source.write_text("modified", encoding="utf-8")
            self.assertIn("modified", _run(args)[1])
            self.assertEqual(len(reads), 2)

    def test_changed_file_is_reread_between_slices(self):
        from unittest.mock import patch
        original = cbe.read_slice_entry

        def read(*args, **kwargs):
            row = original(*args, **kwargs)
            (self.root / "scripts/a.py").write_text("modified", encoding="utf-8")
            return row

        with patch.object(cbe, "read_slice_entry", read):
            _, output = _run(["--root", str(self.root), "--slice", "scripts/a.py:1",
                              "--slice", "scripts/a.py:1"])
        self.assertEqual(json.loads(output)["slices"][1]["lines"], ["    1| modified"])

    def test_exists_and_hashes_batch(self):
        rc, out = _run([
            "--root", str(self.root),
            "--exists", "scripts/a.py", "scripts/missing.py", "scripts", ".env.local",
            "--hashes", "scripts/a.py", "scripts/b.py", ".env.local",
        ])
        self.assertEqual(rc, 0)
        doc = json.loads(out)
        ex = {r["path"]: r for r in doc["exists"]}
        self.assertTrue(ex["scripts/a.py"]["exists"])
        self.assertFalse(ex["scripts/missing.py"]["exists"])
        self.assertEqual(ex["scripts"]["kind"], "dir")
        self.assertEqual(ex[".env.local"]["error"], "blocked-secret-path")
        hs = {r["path"]: r for r in doc["hashes"]}
        self.assertEqual(len(hs["scripts/a.py"]["sha256"]), 64)
        self.assertFalse(hs[".env.local"]["ok"])

    def test_compact_mode_and_empty_error(self):
        rc, out = _run(["--root", str(self.root), "--slice", "scripts/b.py:1:1", "--compact"])
        self.assertEqual(rc, 0)
        self.assertIn("=== scripts/b.py:1-1", out)
        rc2, _ = _run(["--root", str(self.root)])
        self.assertEqual(rc2, 2)

    def _write_tool(self, name, body):
        path = self.root / "scripts" / name
        path.write_text(body, encoding="utf-8")
        return path

    def test_run_tool_in_process_defaults_and_trace(self):
        self._write_tool("doc_tier_check.py",
                         "import sys\nprint('tier-ok argc=%d' % (len(sys.argv) - 1))\n")
        rc, out = _run([
            "--root", str(self.root),
            "--run-tool", "doc_tier_check",
            "--trace-out", "var/trace/nb.ndjson",
        ])
        self.assertEqual(rc, 0)
        doc = json.loads(out)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["traceId"].startswith("cbx-"))
        tool = doc["tools"][0]
        self.assertTrue(tool["ok"])
        self.assertEqual(tool["exitCode"], 0)
        self.assertEqual(tool["mode"], "in-process")
        self.assertIn("tier-ok argc=4", tool["stdout"])
        self.assertEqual(tool["argv"],
                         ["--root", str(Path(self.tmp.name).resolve()), "--max", "20"])
        self.assertTrue(tool["traceId"].endswith("-t00"))
        self.assertIsInstance(tool["durationMs"], float)
        self.assertEqual(doc["trace"]["ok"], True)
        self.assertEqual(doc["trace"]["records"], 1)
        trace_file = self.root / "var" / "trace" / "nb.ndjson"
        lines = trace_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(rec["event"], "tool")
        self.assertEqual(rec["tool"], "doc_tier_check")
        self.assertEqual(rec["exitCode"], 0)
        self.assertEqual(rec["traceId"], tool["traceId"])

    def test_run_tool_user_args_and_deny_list(self):
        self._write_tool("agents_md_budget.py",
                         "import sys\nprint('ARGV=' + '|'.join(sys.argv[1:]))\n")
        rc, out = _run([
            "--root", str(self.root),
            "--run-tool", "agents_md_budget report --json",
        ])
        self.assertEqual(rc, 0)
        tool = json.loads(out)["tools"][0]
        self.assertTrue(tool["ok"])
        self.assertIn("ARGV=report|--json", tool["stdout"])
        rc2, out2 = _run([
            "--root", str(self.root),
            "--run-tool", "agents_md_budget restore --from backup.md",
        ])
        self.assertEqual(rc2, 0)
        denied = json.loads(out2)["tools"][0]
        self.assertFalse(denied["ok"])
        self.assertTrue(denied["errorMessage"].startswith("denied-argv:"))
        self.assertIsNone(denied["exitCode"])
        self.assertIsNone(denied["mode"])

    def test_run_tool_not_allowlisted_args_required_missing(self):
        rc, out = _run(["--root", str(self.root), "--run-tool", "rm_rf -rf /"])
        self.assertEqual(rc, 0)
        tool = json.loads(out)["tools"][0]
        self.assertEqual(tool["errorMessage"], "tool-not-allowlisted")
        rc2, out2 = _run(["--root", str(self.root), "--run-tool", "vibe_test_sieve"])
        tool2 = json.loads(out2)["tools"][0]
        self.assertEqual(tool2["errorMessage"], "tool-args-required")
        rc3, out3 = _run(["--root", str(self.root), "--run-tool", "vibe_cockpit"])
        tool3 = json.loads(out3)["tools"][0]
        self.assertEqual(tool3["errorMessage"], "tool-script-missing")

    def test_run_tool_cap_exit_code_stderr_budget_compact(self):
        self._write_tool("doc_tier_check.py",
                         "import sys\nsys.stderr.write('E1\\n')\nprint('O' * 9000)\n")
        argv = ["--root", str(self.root)]
        for _ in range(9):
            argv += ["--run-tool", "doc_tier_check"]
        rc, out = _run(argv)
        self.assertEqual(rc, 2)
        self.assertIn("too-many-run-tools", out)
        rc2, out2 = _run([
            "--root", str(self.root),
            "--run-tool", "doc_tier_check", "--compact",
        ])
        self.assertEqual(rc2, 0)
        self.assertIn("\ttool\tdoc_tier_check\t", out2)
        self.assertIn("stderr| E1", out2)
        rc3, out3 = _run([
            "--root", str(self.root),
            "--run-tool", "doc_tier_check",
        ])
        self.assertEqual(rc3, 0)
        tool = json.loads(out3)["tools"][0]
        self.assertEqual(tool["exitCode"], 0)
        self.assertIn("E1", tool["stderr"])
        self.assertTrue(tool["stdoutTruncated"])
        self.assertLessEqual(len(tool["stdout"].encode("utf-8")), 4096)
        self._write_tool("doc_tier_check.py", "import sys\nsys.exit(3)\n")
        rc4, out4 = _run(["--root", str(self.root), "--run-tool", "doc_tier_check"])
        tool4 = json.loads(out4)["tools"][0]
        self.assertEqual(tool4["exitCode"], 3)
        self.assertFalse(tool4["ok"])
        self.assertEqual(tool4["mode"], "in-process")

    def test_run_tool_inprocess_crash_falls_back_to_subprocess(self):
        self._write_tool("doc_tier_check.py", "raise RuntimeError('boom')\n")
        rc, out = _run(["--root", str(self.root), "--run-tool", "doc_tier_check"])
        self.assertEqual(rc, 0)
        tool = json.loads(out)["tools"][0]
        self.assertEqual(tool["mode"], "subprocess")
        self.assertEqual(tool["exitCode"], 1)
        self.assertFalse(tool["ok"])
        self.assertIn("RuntimeError", tool["inProcessError"])
        self.assertIn("RuntimeError", tool["stderr"])

    def test_trace_out_secret_path_blocked(self):
        rc, out = _run([
            "--root", str(self.root),
            "--exists", "scripts/a.py",
            "--trace-out", ".env.trace",
        ])
        self.assertEqual(rc, 2)
        self.assertIn("blocked-secret-path", out)


if __name__ == "__main__":
    unittest.main()
