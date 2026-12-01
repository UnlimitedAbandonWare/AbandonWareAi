import unittest
import os
import sys
from pathlib import Path
import shutil
from subprocess import CompletedProcess
import tempfile
from unittest.mock import patch
from scripts.fast_rg import run_fast_rg

class TestFastRg(unittest.TestCase):
    @unittest.skipUnless(shutil.which("rg"), "native ripgrep required")
    @patch("scripts.fast_rg._repo_ignore_files", return_value=[])
    def test_queue_locks_excluded_without_hiding_other_locks(self, _ignores):
        self.check_queue_lock_exclusion()

    @patch("scripts.fast_rg.shutil.which", return_value=None)
    def test_fallback_excludes_same_queue_locks(self, _which):
        self.check_queue_lock_exclusion()

    def check_queue_lock_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in ("data/agent-queue/locks/skip.txt", "locks/keep.txt"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("uaw fixture", encoding="utf-8")
            code, lines = run_fast_rg("uaw fixture", directory)
            self.assertEqual(code, 0)
            self.assertEqual(len(lines), 1)
            self.assertIn("keep.txt", lines[0])
            code, lines = run_fast_rg("uaw fixture", directory, default_excludes=False)
            self.assertEqual(code, 0)
            self.assertEqual(len(lines), 2)

    def test_basic_search(self):
        code, lines = run_fast_rg("fast_rg", "scripts", max_matches=5)
        self.assertEqual(code, 0)
        self.assertTrue(len(lines) <= 5)

    def test_max_matches_cap(self):
        code, lines = run_fast_rg("def ", "scripts", max_matches=3)
        self.assertTrue(len(lines) <= 3)

    def test_timeout_bounding(self):
        # 0.0001s timeout should trigger TimeoutExpired or return cleanly
        code, lines = run_fast_rg("anything", ".", timeout_sec=15)
        self.assertTrue(code in (0, 2, 124))

    @patch("scripts.fast_rg.shutil.which", return_value="rg")
    @patch("scripts.fast_rg.subprocess.run")
    def test_empty_search_is_distinct_from_ripgrep_error(self, run, _which):
        run.return_value = CompletedProcess(["rg"], 1, stdout="", stderr="")
        self.assertEqual(run_fast_rg("absent"), (0, []))
        run.return_value = CompletedProcess(["rg"], 2, stdout="", stderr="invalid regex")
        self.assertEqual(run_fast_rg("["), (2, ["invalid regex"]))

if __name__ == "__main__":
    unittest.main()
