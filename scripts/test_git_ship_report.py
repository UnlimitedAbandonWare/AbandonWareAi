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
from unittest import mock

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
    def test_uninspected_scope_is_distinct_from_an_inspected_empty_scope(self):
        summary = {"scopeInspected": False, "shipped": 0, "domainCounts": {}, "excluded": [],
                   "remainingChanges": [], "error": "ship-lock-timeout", "failedStep": "lock"}
        fields = ("5. 도메인별 파일 수", "6. 제외된 파일/변경과 이유", "7. 남은 미반영 변경")
        uninspected = report.render_final_summary(summary)
        inspected = report.render_final_summary({**summary, "scopeInspected": True})
        legacy = report.render_final_summary({k: v for k, v in summary.items() if k != "scopeInspected"})
        for field in fields:
            self.assertIn(f"{field}: 미확인", uninspected)
            self.assertIn(f"{field}: 없음", inspected)
        self.assertEqual(legacy, inspected)
        self.assertEqual(legacy, report.render_final_summary({**summary, "scopeInspected": 0}))

    def test_lock_failure_renders_category_and_redacts_owner_metadata(self):
        secret = "ghp_" + "A" * 25
        failure = {"lockPath": "var/git-autocommit/daily.lock", "ownerPid": 12345,
                   "ownerStage": "push " + secret, "ownerAcquiredAtUtc": "2026-12-02T00:00:00Z",
                   "waitedSeconds": 3.5}
        for category, korean in (("active_owner", "활성 작업 대기 초과"),
                                 ("lingering_child_handle", "비정상 종료 후 파일 핸들 잔류"),
                                 ("permission_denied", "접근 권한 오류"),
                                 ("same_process_duplicate", "동일 프로세스 중복 실행"),
                                 ("sharing_violation", "파일 공유 잠금")):
            with self.subTest(category=category):
                summary = {"failedStep": "lock", "lockFailure": {**failure, "category": category}}
                rendered = report.render_final_summary(summary)
                for detail in (failure["lockPath"], korean, "PID 12345", "단계 push [redacted]",
                               failure["ownerAcquiredAtUtc"], "3.5초", "다시 실행"):
                    self.assertIn(detail, rendered)
                self.assertNotIn(secret, rendered)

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
    def test_preserves_verified_success_and_independently_records_failed_attempts(self):
        failure = {"failedStep": "lock", "scopeInspected": False, "error": "ship-lock-timeout",
                   "lockFailure": {"category": "active_owner", "ownerPid": 123}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = report.write_ship_receipt(root, sample_summary())
            success_file = root / report.LAST_SUCCESS_JSON
            failed_file = root / report.LAST_FAILED_ATTEMPT_JSON
            prior = success_file.read_bytes()
            self.assertEqual(prior, target.read_bytes())
            self.assertFalse(failed_file.exists())

            self.assertEqual(failed_file, report.write_ship_receipt(root, failure, live_foreign_lock=True))
            self.assertEqual(prior, target.read_bytes())
            saved = json.loads(failed_file.read_bytes())
            self.assertEqual("active_owner", saved["lockFailure"]["category"])
            snapshot = saved["lastSuccessfulShip"]
            self.assertEqual((LOCAL_SHA, REMOTE_SHA, True, True),
                             tuple(snapshot[k] for k in ("commitSha", "remoteSha", "pushed", "verified")))

            self.assertEqual(target, report.write_ship_receipt(root, {**failure, "error": "permission"}))
            self.assertEqual(failed_file.read_bytes(), target.read_bytes())
            self.assertEqual(prior, success_file.read_bytes())
            report.write_ship_receipt(root, {**failure, "error": "next failure"})
            self.assertEqual(snapshot, json.loads(target.read_bytes())["lastSuccessfulShip"])

    def test_unique_scope_counts_deduplicate_overlapping_scope_rows(self):
        summary = sample_summary()
        summary["excluded"] = [
            {"path": "scripts/blocked.py", "reason": "secret-scan:api-key"},
            {"path": "scripts/blocked.py", "reason": "junk-scan:cache"},
            {"path": "scripts/quarantined.py", "reason": "quarantined:bulk-delete-wave"},
        ]
        summary["holds"] = {
            "scripts/held.py": ["foreign-lease"],
            "scripts/quarantined.py": ["quarantined:bulk-delete-wave"],
        }
        summary["quarantined"] = {"scripts/quarantined.py": "quarantined:bulk-delete-wave"}
        summary["remainingChanges"] = ["scripts/held.py", "scripts/quarantined.py"]

        with tempfile.TemporaryDirectory() as tmp:
            receipt = json.loads(report.write_ship_receipt(tmp, summary).read_text(encoding="utf-8"))

        self.assertEqual(2, receipt["excludedCount"])
        self.assertEqual(2, len(receipt["excluded"]))
        self.assertEqual({"excluded": 1, "held": 1, "quarantined": 1, "total": 3},
                         receipt["uniqueScopeCounts"])
        blocked = next(row for row in receipt["excluded"] if row["path"] == "scripts/blocked.py")
        self.assertIn("secret-scan:api-key", blocked["reason"])
        self.assertIn("junk-scan:cache", blocked["reason"])

    def test_failed_and_report_write_failed_runs_preserve_last_success(self):
        failure = {"failedStep": "verify", "error": "verify-failed"}
        real_write_json = report._write_json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report.write_ship_receipt(root, sample_summary())
            success_file = root / report.LAST_SUCCESS_JSON
            prior = success_file.read_bytes()

            report.write_ship_receipt(root, failure)
            self.assertEqual(prior, success_file.read_bytes())
            failed_file = root / report.LAST_FAILED_ATTEMPT_JSON
            failed_doc = json.loads(failed_file.read_text(encoding="utf-8"))
            self.assertEqual(LOCAL_SHA, failed_doc["lastSuccessfulShip"]["commitSha"])

            failures = []

            def flaky_write(target, receipt, **kwargs):
                if Path(target).name == "last-ship.json" and not failures:
                    failures.append(str(target))
                    raise OSError("simulated report write failure")
                return real_write_json(target, receipt, **kwargs)

            with mock.patch.object(report, "_write_json", side_effect=flaky_write):
                with self.assertRaisesRegex(OSError, "simulated report write failure"):
                    report.write_ship_receipt(root, sample_summary())
            self.assertEqual(prior, success_file.read_bytes())
            failed_doc = json.loads(failed_file.read_text(encoding="utf-8"))
            self.assertEqual("receipt-write-failed", failed_doc["outcome"])
            self.assertEqual("report", failed_doc["failedStep"])
            self.assertEqual("receipt-write-failed", failed_doc["error"])
            self.assertEqual(LOCAL_SHA, failed_doc["lastSuccessfulShip"]["commitSha"])

    def test_main_receipt_dir_keeps_shared_report_keys_and_easy_receipt_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            easy_target = report.write_ship_receipt(root, sample_summary())
            easy_before = easy_target.read_bytes()

            main_target = report.write_ship_receipt(
                root, sample_summary(), receipt_dir=report.MAIN_SHIP_DIR)

            self.assertEqual(root / report.MAIN_LAST_SHIP_JSON, main_target)
            self.assertEqual(Path("var") / "git-ship-main" / "last-ship.json", report.MAIN_LAST_SHIP_JSON)
            self.assertEqual(easy_before, easy_target.read_bytes())
            self.assertTrue((root / report.MAIN_LAST_SUCCESS_JSON).is_file())
            self.assertTrue((root / report.LAST_SUCCESS_JSON).is_file())
            easy_receipt = json.loads(easy_target.read_text(encoding="utf-8"))
            main_receipt = json.loads(main_target.read_text(encoding="utf-8"))
            self.assertEqual(set(easy_receipt), set(main_receipt))
            self.assertEqual([], [key for key in report.LEGACY_KEYS if key not in main_receipt])
            for key in ("uniqueScopeCounts", "publicationStatus", "outcome",
                        "domainCounts", "remainingChanges", "nextActions"):
                self.assertIn(key, main_receipt)
            self.assertEqual(easy_receipt["uniqueScopeCounts"], main_receipt["uniqueScopeCounts"])

    def test_failed_attempt_can_create_missing_last_ship_and_migrate_legacy_success(self):
        failure = {"failedStep": "lock", "error": "ship-lock-timeout"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / report.LAST_SHIP_JSON
            self.assertEqual(target, report.write_ship_receipt(root, failure, live_foreign_lock=True))
            self.assertNotIn("lastSuccessfulShip", json.loads(target.read_bytes()))
            self.assertEqual(target.read_bytes(), (root / report.LAST_FAILED_ATTEMPT_JSON).read_bytes())
            target.write_text(json.dumps(sample_summary()), encoding="utf-8")
            report.write_ship_receipt(root, failure)
            first = json.loads(target.read_bytes())["lastSuccessfulShip"]
            report.write_ship_receipt(root, failure)
            self.assertEqual(first, json.loads(target.read_bytes())["lastSuccessfulShip"])
            self.assertEqual(LOCAL_SHA, first["localSha"])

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

    def test_noop_keeps_real_push_in_last_success_and_cookie_ansi_sanitized(self):
        failure = {
            "failedStep": "lock",
            "scopeInspected": False,
            "error": "ship-lock-timeout",
            "lockFailure": {
                "lockPath": "var/codex-assist-git-ship/ship.lock\n8. fake",
                "category": "active_owner",
                "ownerPid": 4321,
                "ownerStage": "\x1b]0;spoof-title\x07\x9d0;c1-spoof\x9c\x1b[>0c\x1b[38:2::255:0:0m\x9b31mscan\x85\r\nCookie: awx_sid=fixture_cookie_val",
                "waitedSeconds": 1.5,
            },
        }
        rendered = report.render_final_summary(failure)
        self.assertEqual(list("12345678"), re.findall(r"^([1-8])\. ", rendered, re.M))
        self.assertNotIn("fixture_cookie_val", rendered)
        self.assertNotIn("spoof-title", rendered)
        self.assertNotIn("c1-spoof", rendered)
        self.assertNotIn(">0c", rendered)
        self.assertNotIn("255:0:0m", rendered)
        self.assertNotIn("31m", rendered)
        self.assertNotIn("\x1b", rendered)
        self.assertNotIn("\x85", rendered)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Legacy last-ship.json real push + subsequent noop carrying commitSha must keep real push in last-success.json.
            (root / report.LAST_SHIP_JSON).parent.mkdir(parents=True, exist_ok=True)
            (root / report.LAST_SHIP_JSON).write_text(json.dumps(sample_summary()), encoding="utf-8")
            report.write_ship_receipt(root, {"status": "noop", "shipped": 0, "commitSha": "c" * 40,
                                             "pushed": False, "verified": True,
                                             "localSha": "c" * 40, "remoteSha": REMOTE_SHA})
            report.write_ship_receipt(root, failure, live_foreign_lock=True)
            failed = json.loads((root / report.LAST_FAILED_ATTEMPT_JSON).read_bytes())
            snap = failed["lastSuccessfulShip"]
            self.assertEqual((LOCAL_SHA, True, True), (snap["commitSha"], snap["pushed"], snap["verified"]))


if __name__ == "__main__":
    unittest.main()
