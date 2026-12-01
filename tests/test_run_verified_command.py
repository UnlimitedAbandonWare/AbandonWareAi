"""run_verified_command.python_test_counts 깨진 pytest 요약 처리 테스트 (RED→GREEN).

커버: 정상 pytest 요약 observed 유지, 말줄임/비정형 구분자 요약이
ValueError 없이 invalid 로 분류되는지 확인한다.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import run_verified_command as runner  # noqa: E402


class PytestSummaryParseTest(unittest.TestCase):
    def counts(self, log):
        return runner.python_test_counts(["pytest"], log)

    def test_valid_pytest_summary_is_observed(self):
        result = self.counts("===== 3 passed, 1 failed, 2 skipped in 0.42s =====\n")
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["counts"],
                         {"tests": 6, "failures": 1, "errors": 0, "skipped": 2})

    def test_stray_comma_summary_is_unknown_not_crash(self):
        # 'passed, in'처럼 요약 정규식에 걸리지 않는 비정형 행도 예외 없이 분류한다.
        result = self.counts("===== 5 passed, in 0.01s =====\n")
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["counts"])
        self.assertEqual(result["reason"], "missing_complete_summary")

    def test_double_space_separator_summary_is_invalid_not_crash(self):
        result = self.counts("===== 2 passed,  in 0.01s =====\n")
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["counts"])
        self.assertEqual(result["reason"], "invalid_summary_fields")


if __name__ == "__main__":
    unittest.main()
