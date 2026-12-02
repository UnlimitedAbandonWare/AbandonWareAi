#!/usr/bin/env python3
"""Focused tests for scripts/git_ship_report.py.

Run only this file: python -B scripts/test_git_ship_report.py -v
"""
from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

import git_ship_report as report


LOCAL_SHA = "a" * 40
REMOTE_SHA = "b" * 40
NUMBERED_RE = re.compile(r"^\d\. ")


def sample_summary():
    return {
        "branch": "ship/report",
        "branchUrl": "https://github.com/example/demo/tree/ship/report",
        "localSha": LOCAL_SHA,
        "remoteSha": REMOTE_SHA,
        "shipped": 4,
        "shippedFiles": [
            "scripts/git_ship_report.py",
            "docs/ship.md",
            "main/java/com/example/Ship.java",
            "main/resources/application.yml",
        ],
        "commitSha": LOCAL_SHA,
        "pushed": True,
        "verified": True,
        "holds": {},
        "excludedCount": 2,
        "excluded": [
            {"path": "var/temp.log", "reason": "runtime output"},
            {"path": "large.bin", "reason": "10MB 초과"},
        ],
        "stagedThenHeld": 0,
        "unstaged": [],
        "remainingChanges": ["docs/todo.md"],
        "nextActions": ["남은 문서 변경을 검토"],
        "failedStep": None,
        "error": "",
    }


class RenderFinalSummaryTest(unittest.TestCase):
    def test_render_contains_all_eight_required_fields(self):
        text = report.render_final_summary(sample_summary())
        required = (
            "1. 최종 결과:",
            "2. 브랜치 URL:",
            "3. 로컬 SHA:",
            "4. 원격 SHA:",
            "5. 도메인별 파일 수:",
            "6. 제외된 파일/변경과 이유:",
            "7. 남은 미반영 변경:",
            "8. 다음 행동:",
        )
        for label in required:
            with self.subTest(label=label):
                self.assertIn(label, text)
        numbered = [line for line in text.splitlines() if NUMBERED_RE.match(line)]
        self.assertEqual(len(numbered), 8, text)
        self.assertIn("https://github.com/example/demo/tree/ship/report", text)
        self.assertIn(LOCAL_SHA, text)
        self.assertIn(REMOTE_SHA, text)
        for fragment in ("scripts 1개", "docs 1개", "java 1개", "resources 1개"):
            self.assertIn(fragment, text)
        self.assertIn("var/temp.log - runtime output", text)
        self.assertIn("large.bin - 10MB 초과", text)
        self.assertIn("docs/todo.md", text)
        self.assertIn("남은 문서 변경을 검토", text)

    def test_print_final_summary_uses_supplied_out(self):
        lines = []
        report.print_final_summary(sample_summary(), out=lines.append)
        self.assertEqual("\n".join(lines), report.render_final_summary(sample_summary()))
        self.assertGreaterEqual(len(lines), 8)

    def test_noop_phrasing_is_stable_and_input_is_not_mutated(self):
        summary = {
            "shipped": 0,
            "commitSha": None,
            "pushed": False,
            "verified": True,
            "holds": {},
            "excludedCount": 0,
            "excluded": [],
            "stagedThenHeld": 0,
            "unstaged": [],
            "remainingChanges": [],
            "nextActions": [],
            "failedStep": None,
            "error": "",
        }
        before = copy.deepcopy(summary)
        first = report.render_final_summary(summary)
        second = report.render_final_summary(summary)
        self.assertEqual(first, second)
        self.assertEqual(summary, before)
        self.assertIn("변경 없음", first)
        self.assertIn("5. 도메인별 파일 수: 없음", first)
        self.assertIn("6. 제외된 파일/변경과 이유: 없음", first)
        self.assertIn("7. 남은 미반영 변경: 없음", first)
        self.assertIn("8. 다음 행동: 추가 조치 없음", first)
        self.assertNotIn("None", first)


class RedactionTest(unittest.TestCase):
    def assert_no_secret_patterns(self, text):
        for pattern in report.SECRET_VALUE_PATTERNS:
            self.assertIsNone(pattern.search(text), text)

    def test_secret_redaction_in_rendered_output(self):
        openai = "sk-" + "A" * 24
        groq = "gsk_" + "B" * 24
        github = "github_pat_" + "C" * 24
        slack = "xoxb-" + "D" * 12
        summary = sample_summary()
        userinfo = "user" + ":" + "pass"
        summary["branchUrl"] = (
            "https://" + userinfo + "@github.com/example/demo/tree/ship/report?token=" + github)
        summary["error"] = "api_key=" + openai + " authorization=Bearer " + slack
        summary["failedStep"] = "verify"
        summary["excluded"] = [{"path": "secret.txt", "reason": "contains " + groq}]
        summary["nextActions"] = ["rotate " + github]
        text = report.render_final_summary(summary)
        for secret in (openai, groq, github, slack, userinfo):
            self.assertNotIn(secret, text)
        self.assertIn("[redacted]", text)
        self.assert_no_secret_patterns(text)

    def test_redact_text_removes_root_absolute_path(self):
        root = Path("C:/tmp/demo-root")
        text = report.redact_text(str(root / "var" / "x.log") + " token=abc123", root=root)
        self.assertIn("<root>", text)
        self.assertNotIn(str(root), text)
        self.assertIn("token=[redacted]", text)

    def test_redact_text_handles_quoted_assignments(self):
        text = report.redact_text('"token": "abc123" password: hunter2')
        self.assertNotIn("abc123", text)
        self.assertNotIn("hunter2", text)

    def test_render_is_cp949_printable_for_windows_console(self):
        report.render_final_summary(sample_summary()).encode("cp949")

    def test_multiword_quoted_secret_and_basic_auth_redacted(self):
        text = report.redact_text(
            'password="two \\"escaped\\" secret" authorization="Basic YQ==" header="Basic QWxhZGRpbjpvcGVu"'
        )
        self.assertNotIn("two", text)
        self.assertNotIn("escaped", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("YQ==", text)
        self.assertNotIn("QWxhZGRpbjpvcGVu", text)
        self.assertIn("[redacted]", text)
        self.assert_no_secret_patterns(text)

    def test_emoji_filename_summary_is_cp949_printable(self):
        summary = sample_summary()
        summary["remainingChanges"] = ["docs/🚀-launch.md"]
        rendered = report.render_final_summary(summary)
        encoded = rendered.encode("cp949")
        self.assertIn(b"launch.md", encoded)


class WriteShipReceiptTest(unittest.TestCase):
    def assert_no_secret_patterns(self, text):
        for pattern in report.SECRET_VALUE_PATTERNS:
            self.assertIsNone(pattern.search(text), text)

    def test_write_ship_receipt_preserves_legacy_keys_and_redacts(self):
        secret = "sk-" + "Z" * 24
        summary = sample_summary()
        summary["error"] = "provider key " + secret
        summary["unstaged"] = ["held.txt"]
        before = copy.deepcopy(summary)
        with tempfile.TemporaryDirectory() as tmp:
            target = report.write_ship_receipt(tmp, summary)
            self.assertEqual(target, Path(tmp) / "var" / "git-ship-easy" / "last-ship.json")
            raw = target.read_text(encoding="utf-8")
            receipt = json.loads(raw)
            missing = [key for key in report.LEGACY_KEYS if key not in receipt]
            self.assertEqual(missing, [], receipt)
            self.assertEqual(receipt["holds"], {})
            self.assertEqual(receipt["excludedCount"], 2)
            self.assertEqual(len(receipt["excluded"]), 2)
            self.assertEqual(receipt["shipped"], 4)
            self.assertEqual(receipt["stagedThenHeld"], 0)
            self.assertEqual(receipt["unstaged"], ["held.txt"])
            self.assertEqual(receipt["commitSha"], LOCAL_SHA)
            self.assertIs(receipt["pushed"], True)
            self.assertIs(receipt["verified"], True)
            self.assertIsNone(receipt["failedStep"])
            self.assertNotIn(secret, receipt["error"])
            self.assertRegex(receipt["atUtc"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertEqual(receipt["branchUrl"], summary["branchUrl"])
            self.assertEqual(receipt["localSha"], LOCAL_SHA)
            self.assertEqual(receipt["remoteSha"], REMOTE_SHA)
            self.assertEqual(receipt["domainCounts"]["scripts"], 1)
            self.assertEqual(receipt["domainCounts"]["docs"], 1)
            self.assertEqual(receipt["remainingChanges"], ["docs/todo.md"])
            self.assertEqual(receipt["nextActions"], ["남은 문서 변경을 검토"])
            self.assertNotIn(secret, raw)
            self.assert_no_secret_patterns(raw)
            self.assertEqual(summary, before)

            first_keys = set(receipt)
            second = json.loads(report.write_ship_receipt(tmp, summary).read_text(encoding="utf-8"))
            self.assertEqual(set(second), first_keys)
            self.assertEqual([key for key in report.LEGACY_KEYS if key not in second], [])

    def test_write_ship_receipt_redacts_secret_in_dict_keys(self):
        key_secret = "ghp_" + "K" * 24
        summary = sample_summary()
        summary["holds"] = {"dir/" + key_secret: ["path name needs review"]}
        with tempfile.TemporaryDirectory() as tmp:
            target = report.write_ship_receipt(tmp, summary)
            raw = target.read_text(encoding="utf-8")
            receipt = json.loads(raw)
            self.assertNotIn(key_secret, raw)
            self.assertTrue(any("[redacted]" in key for key in receipt["holds"]), receipt["holds"])
            self.assert_no_secret_patterns(raw)

    def test_write_ship_receipt_backfills_legacy_schema_for_minimal_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = report.write_ship_receipt(tmp, {"shipped": 0, "verified": True})
            receipt = json.loads(target.read_text(encoding="utf-8"))
            missing = [key for key in report.LEGACY_KEYS if key not in receipt]
            self.assertEqual(missing, [], receipt)
            self.assertEqual(receipt["shipped"], 0)
            self.assertEqual(receipt["excludedCount"], 0)
            self.assertEqual(receipt["excluded"], [])
            self.assertEqual(receipt["unstaged"], [])
            self.assertEqual(receipt["error"], "")
            self.assertEqual(receipt["nextActions"], ["추가 조치 없음"])


if __name__ == "__main__":
    unittest.main()
