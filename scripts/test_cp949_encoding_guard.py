"""Unit tests for cp949_encoding_guard (Windows cp949 crash prevention)."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cp949_encoding_guard as guard  # noqa: E402


class Cp949GuardTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_detects_em_dash_in_docstring(self):
        path = self._write("bad.py", '"""Doc with em \u2014 dash."""\nprint("x")\n')
        result = guard.scan_file(path)
        self.assertEqual(result["nonCp949Count"], 1)
        self.assertIn("U+2014", result["uniqueCodepoints"])
        self.assertEqual(result["findings"][0]["kind"], "string")

    def test_classifies_comment_and_code(self):
        path = self._write("mixed.py", 'x = "\u2014"  # snow \u2603\ny = 1\n')
        result = guard.scan_file(path)
        self.assertEqual(result["nonCp949Count"], 2)
        self.assertEqual(result["kinds"]["string"], 1)
        self.assertEqual(result["kinds"]["comment"], 1)

    def test_ignores_cp949_encodable_korean(self):
        # Korean syllables are encodable in cp949 and must not flag.
        path = self._write("korean.py", '"""한글 docstring."""\nprint("한글")\n')
        result = guard.scan_file(path)
        self.assertEqual(result["nonCp949Count"], 0)

    def test_clean_ascii_file(self):
        path = self._write("ok.py", '"""Plain ASCII doc."""\nprint("ok")\n')
        self.assertEqual(guard.scan_file(path)["nonCp949Count"], 0)

    def test_fix_dry_run_leaves_file_untouched(self):
        path = self._write("fixme.py", '"""Doc \u2014 dash."""\n')
        result = guard.fix_file(path, dry_run=True)
        self.assertTrue(result["changed"])
        self.assertEqual(result["replacedTotal"], 1)
        self.assertIn("\u2014", path.read_text(encoding="utf-8"))

    def test_fix_writes_ascii_replacement(self):
        path = self._write("fixme.py", '"""Doc \u2014 dash."""\n')
        result = guard.fix_file(path, dry_run=False)
        self.assertTrue(result["changed"])
        self.assertEqual(result["remainingNonCp949"], 0)
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("\u2014", text)
        self.assertIn("-- dash", text)

    def test_fix_reports_remaining_unmapped_chars(self):
        path = self._write("partial.py", '"""Dash \u2014 and snowman \u2603."""\n')
        result = guard.fix_file(path)
        self.assertEqual(result["replacedTotal"], 1)
        self.assertEqual(result["remainingNonCp949"], 1)

    def test_scan_dir_reports_flagged_only(self):
        self._write("bad.py", '"""Em \u2014 dash."""\n')
        self._write("good.py", '"""Clean."""\n')
        report = guard.scan_dir(self.dir)
        self.assertEqual(report["filesScanned"], 2)
        self.assertEqual(report["filesFlagged"], 1)
        self.assertEqual(report["files"][0]["path"].endswith("bad.py"), True)

    def test_cli_scan_json_output(self):
        self._write("bad.py", '"""Em \u2014 dash."""\n')
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main(["scan", "--dir", str(self.dir)])
        self.assertEqual(code, 0)
        report = json.loads(buf.getvalue())
        self.assertEqual(report["filesFlagged"], 1)

    def test_cli_scan_strict_exits_nonzero(self):
        self._write("bad.py", '"""Em \u2014 dash."""\n')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(guard.main(["scan", "--dir", str(self.dir),
                                         "--strict"]), 1)

    def test_cli_fix_end_to_end(self):
        path = self._write("bad.py", '"""Em \u2014 dash."""\n')
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main(["fix", str(path)])
        self.assertEqual(code, 0)
        self.assertNotIn("\u2014", path.read_text(encoding="utf-8"))

    def test_ensure_utf8_streams(self):
        guard.ensure_utf8_streams()
        if hasattr(sys.stdout, "reconfigure"):
            self.assertIn("UTF-8", sys.stdout.encoding.upper().replace("UTF8", "UTF-8"))

    def test_ensure_utf8_streams_leaves_capture_streams_alone(self):
        # pytest's CaptureIO lives in _pytest.capture and has reconfigure();
        # mutating it crashes capture teardown (ValueError on closed file).
        touched = []

        class FakeCaptureIO(io.StringIO):
            def reconfigure(self, **kwargs):
                touched.append(kwargs)

        FakeCaptureIO.__module__ = "_pytest.capture"
        fake_out, fake_err = FakeCaptureIO(), FakeCaptureIO()
        old_out, old_err = sys.stdout, sys.stderr
        try:
            sys.stdout, sys.stderr = fake_out, fake_err
            guard.ensure_utf8_streams()
            self.assertEqual(touched, [])
            self.assertIs(sys.stdout, fake_out)
            self.assertIs(sys.stderr, fake_err)
            self.assertTrue(fake_out.writable())
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    def test_ensure_utf8_streams_reconfigures_real_stream(self):
        calls = []

        class FakeTTY:
            def reconfigure(self, **kwargs):
                calls.append(kwargs)

        old_out = sys.stdout
        try:
            sys.stdout = FakeTTY()
            guard.ensure_utf8_streams()
        finally:
            sys.stdout = old_out
        self.assertEqual(calls, [{"encoding": "utf-8", "errors": "replace"}])

    def test_ensure_utf8_streams_swallows_stream_errors(self):
        class Broken:
            def reconfigure(self, **kwargs):
                raise ValueError("I/O operation on closed file")

        old_err = sys.stderr
        try:
            sys.stderr = Broken()
            guard.ensure_utf8_streams()  # must not raise
        finally:
            sys.stderr = old_err

    def test_long_path_extended_prefix(self):
        if os.name != "nt":
            self.assertEqual(guard.long_path("a/b"), "a/b")
            return
        extended = guard.long_path("C:\\x\\y")
        self.assertTrue(extended.startswith("\\\\?\\"))
        self.assertEqual(guard.long_path(extended), extended)  # idempotent
        self.assertTrue(
            guard.long_path("\\\\server\\share\\f").startswith("\\\\?\\UNC\\"))

    def test_safe_walk_matches_names_and_recurses(self):
        (self.dir / "sub").mkdir()
        self._write("a.py", "x = 1\n")
        self._write(str(Path("sub") / "b.py"), "y = 2\n")
        self._write(str(Path("sub") / "note.txt"), "z\n")
        found = {p.name for p in guard.safe_walk(self.dir, "*.py")}
        self.assertEqual(found, {"a.py", "b.py"})
        everything = {p.name for p in guard.safe_walk(self.dir)}
        self.assertEqual(everything, {"a.py", "sub", "b.py", "note.txt"})

    def test_safe_walk_survives_max_path_tree(self):
        if os.name != "nt":
            self.skipTest("MAX_PATH regression is Windows-specific")
        deep = self.dir
        for i in range(30):
            deep = deep / ("d%02d" % i + "x" * 10)
        target = deep / "rollout-2026-01-01T00-00-00-x.jsonl"
        try:
            os.makedirs(guard.long_path(str(deep)))
            Path(guard.long_path(str(target))).write_text("{}", encoding="utf-8")
            self.assertGreater(len(str(target)), 260)
            found = [p.name for p in
                     guard.safe_walk(self.dir, "rollout-*.jsonl")]
            self.assertEqual(found, [target.name])
        finally:
            # shutil.rmtree itself dies mid-tree past MAX_PATH; remove entries
            # deepest-first through the extended-length form instead.
            doomed = sorted(guard.safe_walk(self.dir),
                            key=lambda p: len(p.parts), reverse=True)
            for p in doomed:
                extended = guard.long_path(str(p))
                try:
                    if os.path.isdir(extended) and not os.path.islink(extended):
                        os.rmdir(extended)
                    else:
                        os.unlink(extended)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
