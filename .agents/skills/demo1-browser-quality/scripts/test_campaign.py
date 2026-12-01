"""Regression tests for measurement coverage and the campaign clock."""

import json
import unittest

from campaign import metrics, offsets, report_for


class CampaignContractTest(unittest.TestCase):
    def test_missing_cases_cannot_score_perfect(self):
        result = metrics(3, 2, 2, 0)
        self.assertEqual(result["status"], "NOT_RUN")
        self.assertIsNone(result["score"])
        self.assertEqual(result["coverage"], 2 / 3)

    def test_observed_failure_survives_missing_cases(self):
        result = metrics(3, 2, 1, 1)
        self.assertEqual(result["status"], "FAIL")
        self.assertIsNone(result["score"])

    def test_surplus_and_zero_cases_never_pass(self):
        for observed in (0, 3):
            self.assertNotEqual(metrics(2, observed, observed, 0)["status"], "PASS")

    def test_complete_shows_full_score(self):
        self.assertEqual(metrics(2, 2, 2, 0)["score"], 100.0)

    def test_120_minute_schedule_reserves_final_sample_runtime(self):
        self.assertEqual(offsets(7200, 1800), [0, 1800, 3600, 5400, 7080])
        self.assertEqual(offsets(0, 1800), [0])

    def test_same_number_of_wrong_checks_cannot_pass(self):
        for group, count in (("search", 5), ("g2", 6)):
            output = json.dumps({"checks": [
                {"id": f"unrelated-{number}", "passed": True} for number in range(count)
            ]})
            result = report_for(group, count, 0, output)
            self.assertEqual(result["status"], "FAIL")
            self.assertIsNone(result["score"])


if __name__ == "__main__":
    unittest.main()
