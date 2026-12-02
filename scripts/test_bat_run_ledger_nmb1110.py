#!/usr/bin/env python3
"""nmb-d05 RED tests: swallowed failures in bat_run_ledger.py must be visible.

Each test forces a failure at a classified-B swallow site and asserts the
failure reaches stderr as a `[NMB] <func>: <ExcType>: <msg>` line (return
contracts unchanged). Before the fix these sites were silent -> tests FAIL.
"""
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "bat_run_ledger", os.path.join(HERE, "bat_run_ledger.py"))
brl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brl)

KST = timezone(timedelta(hours=9))


class Nmb1110SwallowVisibilityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="batrun-nmb-")
        self.dir_p = mock.patch.object(brl, "LEDGER_DIR", self.tmp)
        self.dir_p.start()
        self.addCleanup(self.dir_p.stop)
        self.git_p = mock.patch.object(brl, "git_head", return_value="abc1234")
        self.git_p.start()
        self.addCleanup(self.git_p.stop)
        self.dirty_p = mock.patch.object(brl, "tree_dirty", return_value=False)
        self.dirty_p.start()
        self.addCleanup(self.dirty_p.stop)

    def _stderr(self):
        self._err_buf.seek(0)
        return self._err_buf.getvalue()

    def _patch_stderr(self):
        self._err_buf = io.StringIO()
        p = mock.patch("sys.stderr", self._err_buf)
        p.start()
        self.addCleanup(p.stop)

    def test_iter_records_corrupt_line_visible(self):
        """B site ~L158: non-strict iter_records must report dropped lines."""
        self._patch_stderr()
        day = brl._now_kst().strftime("%Y%m%d")
        with io.open(os.path.join(self.tmp, day + ".jsonl"), "w",
                     encoding="utf-8") as f:
            f.write('{"phase":"end","bat":"Ok.bat","exit":0,'
                    '"ts_kst":"2026-11-10T09:00:00+09:00"}\n')
            f.write('{not-json\n')
        rows = brl.iter_records(days=1)
        self.assertEqual(len(rows), 1)
        self.assertIn("[NMB] iter_records", self._stderr())

    def test_append_bad_t0_visible(self):
        """B site ~L227: malformed --t0 must not pass silently."""
        self._patch_stderr()
        rc = brl.main(["append", "--phase", "end", "--bat", "X.bat",
                       "--exit", "0", "--t0", "not-a-number"])
        self.assertEqual(rc, 0)
        self.assertIn("[NMB]", self._stderr())

    def test_backfill_malformed_dir_visible(self):
        """B site ~L420: regex-matched but unparseable run dir counted."""
        self._patch_stderr()
        src = os.path.join(self.tmp, "rag-launcher")
        os.makedirs(os.path.join(src, "20261399-999999-badmonth"))
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = brl.main(["backfill", "--from", src, "--days", "30"])
        self.assertEqual(rc, 0)
        self.assertIn("[NMB]", self._stderr())
        self.assertIn("skipped=1", buf.getvalue())

    def test_backfill_dedup_scan_corrupt_visible(self):
        """B site ~L407: corrupt existing ledger line during dedup scan."""
        self._patch_stderr()
        day = brl._now_kst().strftime("%Y%m%d")
        with io.open(os.path.join(self.tmp, day + ".jsonl"), "w",
                     encoding="utf-8") as f:
            f.write("{broken\n")
        src = os.path.join(self.tmp, "rag-launcher")
        os.makedirs(src)
        with mock.patch("sys.stdout", io.StringIO()):
            rc = brl.main(["backfill", "--from", src, "--days", "30"])
        self.assertEqual(rc, 0)
        self.assertIn("[NMB]", self._stderr())


if __name__ == "__main__":
    unittest.main(verbosity=2)
