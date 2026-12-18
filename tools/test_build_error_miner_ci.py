"""Run the CI entry points against disposable inputs and isolated tool copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from zipfile import ZipFile


class MinerCiTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.logs = self.root / "build-logs"
        self.output = self.root / "output"
        self.summary = self.root / "summary"
        for module in ("build_error_miner_ci", "build_error_miner", "build_error_secret_mask"):
            shutil.copyfile(Path(__file__).with_name(module + ".py"), self.root / (module + ".py"))

    def invoke(self, *args, script="build_error_miner_ci.py", expected=0):
        self.output.write_text("", encoding="utf-8")
        env = dict(os.environ, RUNNER_TEMP=str(self.root), GITHUB_OUTPUT=str(self.output),
                   GITHUB_STEP_SUMMARY=str(self.summary))
        result = subprocess.run([sys.executable, "-B", script, *args], cwd=self.root, env=env,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(expected, result.returncode, result.stderr)
        return self.output.read_text(encoding="utf-8").strip()

    def test_optional_absent_empty_or_unrelated(self):
        self.assertEqual("", self.invoke("self-test"))
        self.assertEqual("available=false", self.invoke("detect"))
        self.logs.mkdir()
        self.assertEqual("available=false", self.invoke("detect"))
        (self.logs / "readme.bin").touch()
        self.assertEqual("available=false", self.invoke("detect"))
        self.assertIn("skipped", self.summary.read_text(encoding="utf-8"))
        self.assertFalse(list(self.root.rglob("ci_build_error_report.*")))

    def test_clean_and_error_reports_are_isolated(self):
        self.logs.mkdir()
        log = self.logs / "nested-BUILD.data"
        log.write_text("BUILD SUCCESSFUL", encoding="utf-8")
        self.assertEqual("available=true", self.invoke("detect"))
        first = self.report()
        self.assertEqual([], json.loads(first.with_suffix(".json").read_text())["summary"])
        self.assertEqual(0, first.with_suffix(".ndjson").stat().st_size)
        marker = "Z" * 24
        log.write_text("error: cannot find symbol\ntoken=" + marker, encoding="utf-8")
        second = self.report()
        self.assertNotEqual(first, second)
        self.assertEqual([{"code": "JavacCannotFindSymbol", "count": 1}],
                         json.loads(second.with_suffix(".json").read_text())["summary"])
        for path in second.parent.iterdir():
            self.assertNotIn(marker, path.read_text(encoding="utf-8"))
        log.unlink()
        self.assertEqual("", self.invoke("mine", expected=1))

    def report(self):
        output = self.invoke("mine")
        self.assertTrue(output.startswith("report_dir="))
        folder = Path(output.split("=", 1)[1])
        self.assertEqual({".json", ".ndjson", ".md", ".csv"}, {p.suffix for p in folder.iterdir()})
        return folder / "ci_build_error_report"

    def test_missing_explicit_input_is_still_an_error(self):
        self.invoke("scan", "--in", "absent", "--out", "analysis/report",
                    script="build_error_miner.py", expected=2)
        self.assertFalse((self.root / "analysis").exists())

    def test_missing_tools_cannot_skip(self):
        for name in ("build_error_miner.py", "build_error_secret_mask.py"):
            with self.subTest(name=name):
                tool = self.root / name
                tool.rename(tool.with_suffix(".absent"))
                self.assertEqual("", self.invoke("self-test", expected=1))
                tool.with_suffix(".absent").rename(tool)

    def test_corrupt_selected_zip_member_fails_instead_of_reporting_zero(self):
        self.logs.mkdir()
        archive = self.logs / "build.zip"
        with ZipFile(archive, "w") as zipped:
            zipped.writestr("sample.log", "error: cannot find symbol")
        base = self.report()
        record = json.loads(base.with_suffix(".ndjson").read_text(encoding="utf-8"))
        self.assertEqual(("zip", "JavacCannotFindSymbol"), (record["scope"], record["code"]))
        self.assertTrue(record["source"].endswith("build.zip!sample.log"))
        self.assertIn("sample.log", base.with_suffix(".md").read_text(encoding="utf-8"))
        archive.write_bytes(archive.read_bytes().replace(b"cannot", b"broken"))
        self.assertEqual("", self.invoke("mine", expected=1))

    def test_duplicate_zip_member_does_not_hide_a_finding(self):
        self.logs.mkdir()
        with ZipFile(self.logs / "build.zip", "w") as zipped, warnings.catch_warnings():
            warnings.filterwarnings("ignore", "Duplicate name", UserWarning)
            zipped.writestr("sample.log", "error: cannot find symbol")
            zipped.writestr("sample.log", "BUILD SUCCESSFUL")
        self.assertEqual("", self.invoke("mine", expected=1))

    def test_unicode_line_separator_in_name_is_not_an_ndjson_delimiter(self):
        self.logs.mkdir()
        (self.logs / "build\u2028test.log").write_text("error: cannot find symbol", encoding="utf-8")
        self.report()

    def test_reject_missing_report_invalid_summary_and_sensitive_source(self):
        self.logs.mkdir()
        (self.logs / "sample.log").write_text("error: cannot find symbol", encoding="utf-8")
        miner = self.root / "build_error_miner.py"
        original = miner.read_text(encoding="utf-8")
        for change in ('os.remove(base + ".md")',
                       'open(base + ".ndjson", "w").close()',
                       'open(base + ".ndjson", "w").write("invalid")',
                       'open(base + ".ndjson", "w").write(\'{"code":"JavacCannotFindSymbol"}\')',
                       'open(base + ".md", "w").write("# Report\\n- **JavacCannotFindSymbol**: 1\\n---\\n")',
                       'open(base + ".csv", "w").write("code,count")',
                       'open(base + ".md", "w").write("truncated")',
                       'open(base + ".json", "w").write(\'{"summary":[],"files":{},"zips":{}}\')',
                       'open(base + ".csv", "a").write("token=" + "Z" * 24)'):
            with self.subTest(change=change):
                miner.write_text(original.replace("    return 0", "    " + change + "\n    return 0"),
                                 encoding="utf-8")
                self.assertEqual("", self.invoke("mine", expected=1))
        miner.write_text(original, encoding="utf-8")
        (self.logs / "sample.log").rename(self.logs / ("token=" + "Z" * 24 + ".log"))
        self.assertEqual("", self.invoke("mine", expected=1))


if __name__ == "__main__":
    unittest.main()
