import unittest

from scripts.swe21_vibe_eval_bench import INPUT_SCHEMA, compare


class Swe21VibeEvalTests(unittest.TestCase):
    def test_crossover_counts_deltas_percentiles_and_exclusions(self):
        def row(case, arm, elapsed=None, tokens=None):
            return {"caseId": case, "arm": arm, "elapsedMs": elapsed, "inputTokens": tokens}

        records = [
            row("a", "before", 100, 0), row("a", "after", 50, 0),
            row("b", "before", 200), row("b", "after", 150, 8),
            row("duplicate", "before"), row("duplicate", "after"), row("duplicate", "after"),
            row("unmatched", "before"),
        ]
        doc = {"schemaVersion": INPUT_SCHEMA, "sourceKind": "fixture", "rows": records}
        result = compare(doc)
        self.assertEqual(result, compare({**doc, "rows": list(reversed(records))}))
        self.assertEqual(result["sourceKind"], "fixture")
        self.assertEqual(result["arms"], {"before": 4, "after": 4})
        self.assertEqual((result["matchedCases"], result["duplicateCases"], result["unmatchedCases"]), (2, 1, 1))
        self.assertEqual(result["metrics"]["elapsedMs"], {
            "knownPairs": 2, "unknownPairs": 0, "beforeP95": 200, "afterP95": 150,
            "meanDelta": -50.0, "changePct": -33.333,
        })
        self.assertIsNone(result["metrics"]["inputTokens"]["changePct"])
        self.assertEqual(result["metrics"]["inputTokens"]["unknownPairs"], 1)
        self.assertIsNone(result["metrics"]["outputTokens"]["beforeP95"])
