"""Tests for scripts/patch_rebase_check.py (stdlib only).

Covers the S1 failure mode: a prepared whole-file copy or stale unified diff
that would silently erase another session's foreign hunks, plus the clean
paths that must keep passing.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import patch_rebase_check as prc


BASE = "a1\na2\na3\na4\na5\na6\na7\na8\n"
FOREIGN = "a1\na2\na3\ngesture-hunk-1\ngesture-hunk-2\na4\na5\na6\na7\na8\n"          # live gained lines
STAGED_ERASES = "a1\na2-changed\na3\na4\na5\na6\na7\na8\na9-own-change\n"            # staged copy lacks them
STAGED_INTEGRATES = "a1\na2-changed\na3\ngesture-hunk-1\ngesture-hunk-2\na4\na5\na6\na7\na8\na9-own-change\n"
CONFLICT_LIVE = "a1\na2\na3-foreign-edit\na4\na5\na6\na7\na8\n"
CONFLICT_STAGED = "a1\na2\na3-own-edit\na4\na5\na6\na7\na8\n"


def _write(root: Path, name: str, text: str) -> Path:
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class FileModeTests(unittest.TestCase):
    def test_noop_passes(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            base = _write(r, "base.txt", BASE)
            staged = _write(r, "staged.txt", BASE + "own\n")
            live = _write(r, "live.txt", BASE + "own\n")
            out = prc.check_file(base, staged, live)
            self.assertEqual("pass", out["result"])
            self.assertEqual({"noop"}, {f["kind"] for f in out["findings"]})

    def test_foreign_hunk_erased_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            out = prc.check_file(_write(r, "b", BASE), _write(r, "s", STAGED_ERASES), _write(r, "l", FOREIGN))
            self.assertEqual("fail", out["result"])
            kinds = {f["kind"] for f in out["findings"]}
            self.assertIn("foreign-erased", kinds)
            self.assertTrue(any("gesture-hunk-1" in f.get("first", "") for f in out["findings"]))

    def test_same_region_conflict_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            out = prc.check_file(_write(r, "b", BASE), _write(r, "s", CONFLICT_STAGED), _write(r, "l", CONFLICT_LIVE))
            self.assertEqual("fail", out["result"])
            self.assertIn("conflict", {f["kind"] for f in out["findings"]})

    def test_integrated_foreign_lines_pass(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            out = prc.check_file(_write(r, "b", BASE), _write(r, "s", STAGED_INTEGRATES), _write(r, "l", FOREIGN))
            self.assertEqual("pass", out["result"])

    def test_missing_base_is_new_file(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            staged = _write(r, "s", "new file\ncontent\n")
            live = _write(r, "l", "new file\ncontent\n")
            out = prc.check_file(r / "no-such-base", staged, live)
            self.assertEqual("pass", out["result"])

    def test_missing_live_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            out = prc.check_file(_write(r, "b", BASE), _write(r, "s", STAGED_ERASES), r / "absent-live")
            self.assertEqual("fail", out["result"])
            self.assertIn("missing-live", {f["kind"] for f in out["findings"]})


DIFF_CLEAN = """\
--- a/src/foo.txt
+++ b/src/foo.txt
@@ -2,3 +2,4 @@
 a2
 a3
+a9
 a4
"""

DIFF_STALE = """\
--- a/src/foo.txt
+++ b/src/foo.txt
@@ -2,3 +2,4 @@
 a2
 a3-expected-old-line
+a9
 a4
"""

DIFF_WHOLE = """\
--- a/src/foo.txt
+++ b/src/foo.txt
@@ -1,8 +1,2 @@
-a1
-a2
-a3
-a4
-a5
-a6
-a7
-a8
+totally
+different
"""

DIFF_NEW = """\
--- /dev/null
+++ b/src/brand-new.txt
@@ -0,0 +1,2 @@
+n1
+n2
"""


class DiffModeTests(unittest.TestCase):
    def _tree(self, root: Path) -> Path:
        live = root / "live"
        _write(live, "src/foo.txt", BASE)
        return live

    def test_clean_hunk_passes(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            live = self._tree(r)
            out = prc.check_diff(_write(r, "p.diff", DIFF_CLEAN), live)
            self.assertEqual("pass", out["result"])

    def test_stale_context_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            live = self._tree(r)
            out = prc.check_diff(_write(r, "p.diff", DIFF_STALE), live)
            self.assertEqual("fail", out["result"])
            self.assertIn("stale-context", {f["kind"] for f in out["findings"]})

    def test_whole_file_replacement_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            live = self._tree(r)
            out = prc.check_diff(_write(r, "p.diff", DIFF_WHOLE), live)
            self.assertEqual("fail", out["result"])
            self.assertIn("whole-file-replacement", {f["kind"] for f in out["findings"]})

    def test_new_file_passes(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            live = self._tree(r)
            out = prc.check_diff(_write(r, "p.diff", DIFF_NEW), live)
            self.assertEqual("pass", out["result"])

    def test_missing_live_file_fails(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            live = r / "live"
            live.mkdir()
            out = prc.check_diff(_write(r, "p.diff", DIFF_CLEAN), live)
            self.assertEqual("fail", out["result"])
            self.assertIn("missing-live", {f["kind"] for f in out["findings"]})


class CliTests(unittest.TestCase):
    def test_cli_file_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            base = _write(r, "b", BASE)
            staged = _write(r, "s", STAGED_ERASES)
            live = _write(r, "l", FOREIGN)
            rc = prc.main(["file", "--base", str(base), "--staged", str(staged), "--live", str(live)])
            self.assertEqual(1, rc)
            rc = prc.main(["file", "--base", str(base), "--staged", str(staged), "--live", str(live), "--json"])
            self.assertEqual(1, rc)

    def test_json_shape(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            base = _write(r, "b", BASE)
            staged = _write(r, "s", STAGED_INTEGRATES)
            live = _write(r, "l", FOREIGN)
            out = prc.check_file(base, staged, live)
            json.dumps(out)  # must be JSON-serializable
            self.assertIn("mode", out)
            self.assertIn("result", out)
            self.assertIn("findings", out)


if __name__ == "__main__":
    unittest.main()
