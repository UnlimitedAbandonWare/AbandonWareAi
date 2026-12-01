#!/usr/bin/env python3
"""CT05 fresh-context contract fixtures for devin_brief_lint. Stdlib only.

이전 Devin 컨텍스트가 오염됐다고 주장하는 후속 브리프는 replaces=<run id>와
context budget <=1200자를 담아야 FIT이 GOOD이 된다. 오염 언급이 없는 브리프는
이 검사가 만들어지지 않아 그대로 통과한다."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_brief_lint as lint  # noqa: E402
from test_devin_brief_lint import GOOD  # noqa: E402

RUN_ID = "devin20-opt-20261124-w10"


def _polluted(base: str, note: str) -> str:
    """GOOD 브리프의 Acceptance 앞에 오염 주장 줄을 삽입한다 (끝 [ANTI-STOP] 보존)."""
    return base.replace("Acceptance", note + "\n\nAcceptance", 1)


POLLUTION_KO = _polluted(
    GOOD, "참고\n- 이전 Devin 컨텍스트가 오염되어 fresh Devin으로 이어간다.")
POLLUTION_EN = _polluted(
    GOOD, "Note: previous Devin context is polluted; continue in a fresh worker.")
POLLUTION_WORKER = _polluted(
    GOOD, "Note: the previous worker looks polluted; restart from scratch.")


def _with_contract(base: str, contract: str) -> str:
    return _polluted(base, contract)


class FreshContextContractTests(unittest.TestCase):
    def test_no_pollution_still_passes(self):
        result = lint.lint_text(GOOD)
        self.assertEqual(result["fit"], "GOOD")
        self.assertEqual(result["missing"], [])
        ids = [item["id"] for item in result["checks"]]
        self.assertNotIn("fresh_context_replaces", ids)
        self.assertNotIn("fresh_context_budget", ids)

    def test_pollution_ko_detected_and_fails(self):
        result = lint.lint_text(POLLUTION_KO)
        self.assertIn("fresh_context_replaces", result["missing"])
        self.assertIn("fresh_context_budget", result["missing"])
        self.assertEqual(result["fit"], "SPLIT")

    def test_pollution_en_detected_and_fails(self):
        result = lint.lint_text(POLLUTION_EN)
        self.assertIn("fresh_context_replaces", result["missing"])
        self.assertIn("fresh_context_budget", result["missing"])

    def test_pollution_worker_detected_and_fails(self):
        result = lint.lint_text(POLLUTION_WORKER)
        self.assertIn("fresh_context_replaces", result["missing"])

    def test_replaces_only_still_fails_budget(self):
        text = _with_contract(POLLUTION_KO, "replaces=%s" % RUN_ID)
        result = lint.lint_text(text)
        self.assertNotIn("fresh_context_replaces", result["missing"])
        self.assertIn("fresh_context_budget", result["missing"])
        self.assertEqual(result["fit"], "SPLIT")

    def test_budget_only_still_fails_replaces(self):
        text = _with_contract(POLLUTION_KO, "context budget 1200")
        result = lint.lint_text(text)
        self.assertIn("fresh_context_replaces", result["missing"])
        self.assertNotIn("fresh_context_budget", result["missing"])

    def test_full_contract_passes(self):
        text = _with_contract(
            POLLUTION_KO, "replaces=%s context budget 1200" % RUN_ID)
        result = lint.lint_text(text)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["fit"], "GOOD")

    def test_budget_over_1200_fails(self):
        text = _with_contract(
            POLLUTION_KO, "replaces=%s context budget 2000" % RUN_ID)
        result = lint.lint_text(text)
        self.assertIn("fresh_context_budget", result["missing"])
        self.assertEqual(result["fit"], "SPLIT")

    def test_budget_boundary_values(self):
        for budget, expect_fail in ((800, False), (1200, False), (1201, True)):
            text = _with_contract(
                POLLUTION_KO,
                "replaces=%s context budget %d" % (RUN_ID, budget))
            result = lint.lint_text(text)
            if expect_fail:
                self.assertIn("fresh_context_budget", result["missing"],
                              "budget=%d" % budget)
            else:
                self.assertNotIn("fresh_context_budget", result["missing"],
                                 "budget=%d" % budget)

    def test_korean_budget_phrase_passes(self):
        text = _with_contract(
            POLLUTION_KO, "replaces=%s 컨텍스트 예산 1000자 이내" % RUN_ID)
        result = lint.lint_text(text)
        self.assertNotIn("fresh_context_budget", result["missing"])
        self.assertEqual(result["fit"], "GOOD")

    def test_replaces_placeholder_fails(self):
        text = _with_contract(
            POLLUTION_KO, "replaces=<run id> context budget 1200")
        result = lint.lint_text(text)
        self.assertIn("fresh_context_replaces", result["missing"])

    def test_replaces_digitless_token_fails(self):
        text = _with_contract(
            POLLUTION_KO, "replaces=none context budget 800")
        result = lint.lint_text(text)
        self.assertIn("fresh_context_replaces", result["missing"])


if __name__ == "__main__":
    unittest.main()
