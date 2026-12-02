"""Offline evaluator contracts; no providers, user history, or database access."""
import importlib.util
import math
from pathlib import Path
import unittest


class EvaluationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).with_name('evaluate.py')
        if not path.exists():
            cls.api = None
            return
        spec = importlib.util.spec_from_file_location('rag_eval', path)
        cls.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.api)

    def setUp(self):
        self.assertIsNotNone(self.api, 'Missing offline ranking evaluator')

    def test_metrics_use_relevant_document_count_and_unique_hits(self):
        actual = self.api.metrics(['a', 'a', 'z', 'b'], {'a': 2, 'b': 1})
        self.assertEqual(actual['recall5'], 1.0)
        self.assertEqual(actual['mrr10'], 1.0)
        self.assertAlmostEqual(actual['ndcg10'],
                               (3 + 1/math.log2(4)) / (3 + 1/math.log2(3)))

    def test_rrf_deduplicates_per_leg_preserving_first_seen_ties(self):
        self.assertEqual(self.api.rrf(['a', 'a'], ['b'], .5, 60), ['a', 'b'])

    def test_zero_weight_disables_leg(self):
        self.assertEqual(self.api.rrf(['a'], ['b'], 1, 60), ['a'])

    def test_empty_results_are_measured_as_zero(self):
        self.assertEqual(self.api.metrics([], {'a': 1})['recall10'], 0)

    def test_missing_query_is_a_data_error(self):
        with self.assertRaisesRegex(ValueError, 'missing_run'):
            self.api.evaluate([{'id': 'q', 'type': 'exact',
                                'relevance': {'a': 1}, 'evidence': ['fixture:a']}],
                              [], 'dense', .5, 60, 'production')

    def test_synthetic_or_small_set_cannot_authorize_default_change(self):
        gold = [{'id': 'q', 'type': 'exact', 'relevance': {'b': 1},
                 'evidence': ['fixture:b']}]
        run = [{'id': 'q', 'dense': ['a'], 'bm25': ['b'],
                'latencyMs': {'dense': 4, 'bm25': 2}, 'costUsd': {'dense': 0, 'bm25': 0}}]
        report = self.api.evaluate(gold, run, 'dense', .5, 60, 'synthetic')
        self.assertFalse(report['adopt'])
        self.assertEqual(report['decision'], 'EVIDENCE_NEEDED')
        self.assertEqual(report['configs']['B_bm25']['all']['recall10'], 1)
        self.assertEqual(report['configs']['A_dense']['all']['recall10'], 0)

    def test_reranker_must_not_invent_candidates(self):
        gold = [{'id': 'q', 'type': 'exact', 'relevance': {'b': 1},
                 'evidence': ['fixture:b']}]
        with self.assertRaisesRegex(ValueError, 'rerank_membership'):
            self.api.evaluate(gold, [{'id': 'q', 'dense': ['a'], 'bm25': ['b'],
                                      'reranked': ['invented']}],
                              'dense', .5, 60, 'production')

    def test_nonfinite_values_and_missing_judgments_rejected(self):
        with self.assertRaises(ValueError):
            self.api.rrf(['a'], ['b'], float('nan'), 60)
        with self.assertRaises(ValueError):
            self.api.metrics(['a'], {})

    def test_sweep_selected_on_holdout_cannot_authorize_adoption(self):
        gold = [{'id': str(i), 'type': 'mixed', 'relevance': {'r': 1},
                 'evidence': ['fixture:r']} for i in range(30)]
        runs = [{'id': str(i), 'dense': [f'd{n}' for n in range(9)] + ['r'],
                 'bm25': [f'b{n}' for n in range(9)] + ['r'], 'split': 'holdout'}
                for i in range(30)]
        report = self.api.evaluate(gold, runs, 'dense', .9, 60, 'production')
        self.assertTrue(report['winner'].startswith('D_'))
        self.assertGreaterEqual(report['deltaMrr10'], .05)
        self.assertFalse(report['adopt'], 'A holdout label cannot separate tuning from validation')

    def test_partial_rerank_coverage_is_not_measured(self):
        gold = [{'id': str(i), 'type': 'exact', 'relevance': {'a': 1},
                 'evidence': ['fixture:a']} for i in range(2)]
        runs = [{'id': '0', 'dense': ['a'], 'bm25': [], 'reranked': ['a']},
                {'id': '1', 'dense': ['a'], 'bm25': []}]
        report = self.api.evaluate(gold, runs, 'dense', .5, 60, 'production')
        self.assertEqual(report['reranker'], 'NOT_RUN')
        with self.assertRaisesRegex(ValueError, 'unmeasured_baseline'):
            self.api.evaluate(gold, runs, 'reranked', .5, 60, 'production')


if __name__ == '__main__':
    unittest.main()
