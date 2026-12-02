#!/usr/bin/env python3
"""Usage-limit fixtures for devin_report_gate classification. Stdlib only."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_report_gate as gate  # noqa: E402

HEAD = "외부 API: 0회\n\n## Acceptance\n\n| ID | 결과 |\n|---|---|\n| A1 | NOT_RUN |\n\n"


class UsageLimitClassTests(unittest.TestCase):
    def _judge(self, text: str):
        return gate._judge(text)

    def test_usage_limit_is_blocked_no_retry(self):
        for line in (
            "Devin run blocked by dispatcher usage limit; not retried.",
            "usage-limit reached on desktop dispatch",
            "api rate limit hit; run aborted",
        ):
            with self.subTest(line=line):
                judged = self._judge(HEAD + line + "\n")
                self.assertEqual(judged["cls"], "BLOCKED_NO_RETRY")
                self.assertIs(judged["retry"], False)

    def test_http_429_is_blocked_no_retry(self):
        for line in (
            "dispatch failed with HTTP 429",
            "HTTP/1.1 429",
            "status 429 Too Many Requests",
            "429 Too Many Requests",
            "exit code 429",
        ):
            with self.subTest(line=line):
                judged = self._judge(HEAD + line + "\n")
                self.assertEqual(judged["cls"], "BLOCKED_NO_RETRY")
                self.assertIs(judged["retry"], False)

    def test_http_401_403_are_blocked_no_retry(self):
        for line in (
            "HTTP 401 Unauthorized",
            "dispatch returned HTTP 403",
            "error 403 Forbidden",
            "401 Unauthorized",
            "Forbidden (403) from dispatcher",
        ):
            with self.subTest(line=line):
                judged = self._judge(HEAD + line + "\n")
                self.assertEqual(judged["cls"], "BLOCKED_NO_RETRY")
                self.assertIs(judged["retry"], False)

    def test_limit_class_beats_fail_mark(self):
        text = HEAD + "| A2 | FAIL |\n\nFAIL: run aborted, HTTP 429 from dispatcher\n"
        judged = self._judge(text)
        self.assertEqual(judged["cls"], "BLOCKED_NO_RETRY")
        self.assertIs(judged["retry"], False)

    def test_real_failing_test_stays_fail(self):
        text = (
            "외부 API: 0회\n\n## Acceptance\n\n| ID | 결과 |\n|---|---|\n"
            "| A1 | FAIL |\n\nFAIL: test_chat_reply expected DONE got PARTIAL\n"
        )
        judged = self._judge(text)
        self.assertEqual(judged["cls"], "FAIL")
        self.assertIs(judged["retry"], True)

    def test_clean_report_is_ok(self):
        judged = self._judge("외부 API: 0회\n\n## Acceptance\n\n| A1 | PASS |\n")
        self.assertEqual(judged["cls"], "OK")
        self.assertIs(judged["retry"], True)

    def test_scan_propagates_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "data" / "agent-handoff" / "devin-blocked"
            ledger.mkdir(parents=True)
            (ledger / "report.md").write_text(
                HEAD + "blocked: dispatcher usage limit\n", encoding="utf-8")
            old = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc).timestamp()
            for item in [ledger, *ledger.rglob("*")]:
                if item.exists():
                    os.utime(item, (old, old))
            result = gate.scan(root, hours=2, now=datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc))
            row = result["rows"][0]
            self.assertEqual(row["cls"], "BLOCKED_NO_RETRY")
            self.assertIs(row["retry"], False)
            self.assertEqual(result["blockedNoRetry"], 1)


if __name__ == "__main__":
    unittest.main()
