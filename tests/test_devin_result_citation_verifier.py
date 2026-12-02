# -*- coding: utf-8 -*-
"""Unit tests for scripts/devin_result_citation_verifier.py (stdlib only).

Covers the UAW evidence contract for devin-sub result folders:
evidence classification (file:line vs cmd exit), canonical auto-formatting,
result.json key/status/acceptance validation, result.md BREADCRUMB and
file-existence/line-range checks, --fix rewriting, and CLI exit codes.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import devin_result_citation_verifier as v  # noqa: E402


def good_obj(**kw):
    obj = {
        "status": "DONE",
        "summary": "verified the thing",
        "evidence": ["src/Foo.java:12", "python -B t.py -> exit 0"],
        "acceptance": [{"check": "unit tests", "result": "PASS",
                        "evidence": "python -B -m unittest t -> exit 0"}],
        "changedFiles": ["scripts/devin_result_citation_verifier.py"],
    }
    obj.update(kw)
    return obj


def codes(rep):
    return {x["code"] for x in rep["violations"]}


class ClassifyTest(unittest.TestCase):
    def test_file_citation_forms(self):
        for s in ("src/Foo.java:12", "a/b/c/Bar.java:10-20",
                  "Foo.java:1,3,7-9", "result.json:5",
                  r"src\a\Foo.java:5", r"C:\x\Foo.java:42"):
            self.assertEqual(v.classify_evidence(s), "file", s)

    def test_cmd_evidence_forms(self):
        for s in ("python -B t.py -> exit 0", "pytest -> exit=1",
                  "gradlew test exit code 2", "x -> exit 0 (3 pass)"):
            self.assertEqual(v.classify_evidence(s), "cmd", s)

    def test_unclassified(self):
        for s in ("ran the tests", "Foo.java", "Foo.java:abc", "", None):
            self.assertIsNone(v.classify_evidence(s), s)


class FormatTest(unittest.TestCase):
    def test_citation_normalization(self):
        cases = {
            "Foo.java:L42": "Foo.java:42",
            "Foo.java: 42": "Foo.java:42",
            "Foo.java#L12": "Foo.java:12",
            "Foo.java line 42": "Foo.java:42",
            r"src\a\Foo.java:5": "src/a/Foo.java:5",
            "(Foo.java:42)": "Foo.java:42",
            "Foo.java:1-3": "Foo.java:1-3",
        }
        for src, want in cases.items():
            self.assertEqual(v.format_evidence(src), want, src)

    def test_cmd_normalization(self):
        cases = {
            "pytest tests -> exit=0": "pytest tests -> exit 0",
            "gradlew test (exit code 1)": "gradlew test -> exit 1",
            "t.py exited 2": "t.py -> exit 2",
            "exit 2": "cmd -> exit 2",
            "x => exit 0": "x -> exit 0",
        }
        for src, want in cases.items():
            self.assertEqual(v.format_evidence(src), want, src)


class ValidateResultTest(unittest.TestCase):
    def test_good_object_passes(self):
        rep = v.validate_result(good_obj(), md_text="BREADCRUMB: t devin\n")
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])
        self.assertEqual(rep["stats"]["file"], 1)
        self.assertEqual(rep["stats"]["cmd"], 2)
        self.assertEqual(rep["stats"]["acceptance"], 1)

    def test_missing_keys(self):
        rep = v.validate_result({"status": "DONE"})
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("missing-key", codes(rep))
        self.assertEqual(len([x for x in rep["violations"]
                              if x["code"] == "missing-key"]), 4)

    def test_non_object(self):
        rep = v.validate_result([1, 2])
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("result-json-invalid", codes(rep))

    def test_status_invalid(self):
        rep = v.validate_result(good_obj(status="MAYBE"))
        self.assertIn("status-invalid", codes(rep))

    def test_status_blocked_accepted(self):
        rep = v.validate_result(good_obj(status="BLOCKED"))
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])

    def test_summary_empty(self):
        rep = v.validate_result(good_obj(summary="  "))
        self.assertIn("summary-empty", codes(rep))

    def test_evidence_empty_and_prose(self):
        rep = v.validate_result(good_obj(evidence=[]))
        self.assertIn("evidence-empty", codes(rep))
        rep = v.validate_result(good_obj(evidence=["it worked, trust me"]))
        self.assertIn("evidence-unclassified", codes(rep))

    def test_acceptance_result_invalid(self):
        acc = [{"check": "c", "result": "OK", "evidence": "x -> exit 0"}]
        rep = v.validate_result(good_obj(acceptance=acc))
        self.assertIn("acceptance-result-invalid", codes(rep))

    def test_acceptance_evidence_missing(self):
        acc = [{"check": "c", "result": "PASS", "evidence": "no proof"}]
        rep = v.validate_result(good_obj(acceptance=acc))
        self.assertIn("acceptance-evidence-missing", codes(rep))

    def test_acceptance_embedded_citation_ok(self):
        # acceptance evidence is free text; an embedded file:line still counts
        acc = [{"check": "route pick", "result": "PASS",
                "evidence": "route: HybridRetriever.java:218 기본 rrf"}]
        rep = v.validate_result(good_obj(acceptance=acc))
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])
        self.assertEqual(rep["stats"]["file"], 2)  # top-level + embedded

    def test_acceptance_embedded_exit_ok(self):
        acc = [{"check": "run", "result": "PASS",
                "evidence": "pytest finished, exit 0"}]
        rep = v.validate_result(good_obj(acceptance=acc))
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])

    def test_acceptance_notrun_reason_ok(self):
        acc = [{"check": "live test", "result": "NOT_RUN",
                "evidence": "server down"}]
        rep = v.validate_result(good_obj(status="PARTIAL", acceptance=acc))
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])

    def test_done_with_fail_acceptance_conflicts(self):
        acc = [{"check": "c", "result": "FAIL", "evidence": "x -> exit 1"}]
        rep = v.validate_result(good_obj(acceptance=acc))
        self.assertIn("status-acceptance-conflict", codes(rep))
        rep = v.validate_result(good_obj(status="PARTIAL", acceptance=acc))
        self.assertNotIn("status-acceptance-conflict", codes(rep))

    def test_changedfiles_invalid(self):
        rep = v.validate_result(good_obj(changedFiles="onefile.py"))
        self.assertIn("changedfiles-invalid", codes(rep))

    def test_breadcrumb(self):
        rep = v.validate_result(good_obj(), md_text="# report\nno crumb\n")
        self.assertIn("breadcrumb-missing", codes(rep))
        rep = v.validate_result(good_obj(), md_text="BREADCRUMB: x devin\n")
        self.assertNotIn("breadcrumb-missing", codes(rep))

    def test_md_citations_counted(self):
        md = "BREADCRUMB: x\nsee Foo.java:42 and Foo.java:10-20\n"
        rep = v.validate_result(good_obj(), md_text=md)
        self.assertEqual(rep["stats"]["md_citations"], 2)


class FileCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rcv-"))
        (self.tmp / "src").mkdir()
        (self.tmp / "src" / "Foo.java").write_text(
            "\n".join(f"line {i}" for i in range(1, 21)), encoding="utf-8")

    def test_file_missing_and_line_range(self):
        obj = good_obj(evidence=["src/Foo.java:5", "src/None.java:9",
                                 "src/Foo.java:99"])
        rep = v.validate_result(obj, root=self.tmp)
        self.assertEqual(rep["verdict"], "FAIL")
        details = {(x["code"], x["detail"].split(":")[0])
                   for x in rep["violations"]}
        self.assertIn(("file-missing", "src/None.java"), details)
        self.assertIn(("line-out-of-range", "src/Foo.java"), details)
        self.assertNotIn(("file-missing", "src/Foo.java"), details)

    def test_existing_citations_pass(self):
        obj = good_obj(evidence=["src/Foo.java:5", "src/Foo.java:10-20"])
        rep = v.validate_result(obj, root=self.tmp)
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])

    def test_no_root_skips_file_checks(self):
        obj = good_obj(evidence=["ghost/Missing.java:99"])
        rep = v.validate_result(obj, root=None)
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])


class VerifyDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rcvd-"))
        self.d = self.tmp / "run1"
        self.d.mkdir()

    def write_pair(self, obj=good_obj(), md="BREADCRUMB: t devin\n"):
        (self.d / "result.json").write_text(json.dumps(obj), encoding="utf-8")
        (self.d / "result.md").write_text(md, encoding="utf-8")

    def test_missing_json(self):
        rep = v.verify(self.d, root=None, do_fix=False)
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("result-json-missing", codes(rep))

    def test_invalid_json(self):
        (self.d / "result.json").write_text("{nope", encoding="utf-8")
        rep = v.verify(self.d, root=None, do_fix=False)
        self.assertIn("result-json-invalid", codes(rep))

    def test_missing_md(self):
        (self.d / "result.json").write_text(
            json.dumps(good_obj()), encoding="utf-8")
        rep = v.verify(self.d, root=None, do_fix=False)
        self.assertIn("result-md-missing", codes(rep))

    def test_fix_rewrites_and_repairs(self):
        self.write_pair(obj=good_obj(
            evidence=["Foo.java:L42", "pytest -> exit=0"]))
        rep = v.verify(self.d, root=None, do_fix=True)
        self.assertEqual(rep["fixed"], 2)
        self.assertEqual(rep["verdict"], "PASS", rep["violations"])
        obj = json.loads((self.d / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(obj["evidence"], ["Foo.java:42",
                                           "pytest -> exit 0"])

    def test_fix_noop_when_clean(self):
        self.write_pair()
        rep = v.verify(self.d, root=None, do_fix=True)
        self.assertEqual(rep["fixed"], 0)
        self.assertEqual(rep["verdict"], "PASS")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rcvcli-"))
        self.d = self.tmp / "run1"
        self.d.mkdir()
        (self.d / "result.json").write_text(
            json.dumps(good_obj()), encoding="utf-8")
        (self.d / "result.md").write_text("BREADCRUMB: t devin\n",
                                          encoding="utf-8")

    def test_main_pass_and_fail(self):
        self.assertEqual(v.main([str(self.d), "--no-file-check"]), 0)
        (self.d / "result.md").write_text("no crumb\n", encoding="utf-8")
        self.assertEqual(v.main([str(self.d), "--no-file-check"]), 1)

    def test_main_json_flag(self):
        self.assertEqual(v.main([str(self.d), "--no-file-check", "--json"]), 0)

    def test_main_bad_target(self):
        self.assertEqual(v.main([str(self.tmp / "nope")]), 2)

    def test_help_exits_zero(self):
        with self.assertRaises(SystemExit) as cm:
            v.main(["--help"])
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
