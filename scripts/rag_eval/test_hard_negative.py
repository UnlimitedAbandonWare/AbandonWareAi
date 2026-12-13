#!/usr/bin/env python3
"""Focused tests for hard_negative_mine.py: mining, false-negative exclusion,
margin + confusion math, bakeoff-compatible cache key, doc folding."""
import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hard_negative_mine as HN  # noqa: E402


DOCS = [
    {'id': 'gold-1', 'title': 'embedding provider alias', 'source': 'docs/a.md',
     'text': 'embedding provider bean alias resolution fingerprint'},
    {'id': 'trap-1', 'title': 'embedding provider settings', 'source': 'docs/b.md',
     'text': 'embedding provider settings unrelated but overlapping'},
    {'id': 'dup-1', 'title': 'embedding provider alias', 'source': 'docs/a.md',
     'text': 'embedding provider bean alias resolution fingerprint'},
    {'id': 'other-1', 'title': 'billing ledger', 'source': 'docs/c.md',
     'text': 'billing ledger journal totals'},
    {'id': 'other-2', 'title': 'display lens', 'source': 'docs/d.md',
     'text': 'meta lens display transcript page'},
]
CHUNKS = [{'id': d['id'] + '#0', 'doc': d['id'], 'title': d['title'], 'text': d['text']}
          for d in DOCS]
CFG = HN.deep_merge(HN.DEFAULTS, {'mining': {'top_k': 3, 'negatives_per_question': 2}})


class TestTokenizeAndBm25(unittest.TestCase):
    def test_tokenize_korean_ascii(self):
        toks = HN.tokenize('임베딩 Provider_2!!')
        self.assertIn('임베딩', toks)
        self.assertIn('provider_2', toks)

    def test_bm25_ranks_matching_doc_first(self):
        toks = [HN.tokenize(c['text']) for c in CHUNKS]
        index = HN.bm25_index(toks)
        scores = HN.bm25_scores(HN.tokenize('billing ledger'), index)
        ranked = HN.ranked_docs(scores, [HN.doc_of_chunk(c) for c in CHUNKS])
        self.assertEqual(ranked[0][0], 'other-1')


class TestMining(unittest.TestCase):
    def _paths(self):
        # simulate per-path top-k rankings: gold-1 rank0, trap-1 rank1, dup-1 rank2
        ranked = [('gold-1', 0.9), ('trap-1', 0.8), ('dup-1', 0.7), ('other-1', 0.1)]
        return {'bm25': ranked, 'dense': ranked, 'hybrid': ranked}

    def test_mines_nongold_topk_as_trap(self):
        traps, excluded = HN.mine_for_question(
            {'gold-1'}, [DOCS[0]], self._paths(), {d['id']: d for d in DOCS}, CFG)
        ids = [t['doc_id'] for t in traps]
        self.assertIn('trap-1', ids)

    def test_false_negative_excluded(self):
        traps, excluded = HN.mine_for_question(
            {'gold-1'}, [DOCS[0]], self._paths(), {d['id']: d for d in DOCS}, CFG)
        ids = [t['doc_id'] for t in traps]
        self.assertNotIn('dup-1', ids)
        reasons = {e['doc_id']: e['reason'] for e in excluded}
        self.assertIn('dup-1', reasons)

    def test_negatives_per_question_cap(self):
        traps, _ = HN.mine_for_question(
            {'gold-1'}, [DOCS[0]], self._paths(), {d['id']: d for d in DOCS}, CFG)
        self.assertLessEqual(len(traps), CFG['mining']['negatives_per_question'])


class TestMarginConfusion(unittest.TestCase):
    def test_margin_gold_minus_trap(self):
        ranked = [('gold-1', 0.9), ('trap-1', 0.6), ('other-1', 0.1)]
        norm = HN.minmax_map(ranked)
        g, t = HN.best_gold_and_traps(norm, ranked, {'gold-1'}, ['trap-1'])
        self.assertAlmostEqual(HN.margin(g, t), 1.0 - 0.625, places=6)

    def test_margin_none_when_no_trap(self):
        ranked = [('gold-1', 0.9), ('other-1', 0.1)]
        norm = HN.minmax_map(ranked)
        g, t = HN.best_gold_and_traps(norm, ranked, {'gold-1'}, [])
        self.assertIsNone(HN.margin(g, t))

    def test_confusion_trap_above_gold(self):
        ranked = [('trap-1', 0.95), ('gold-1', 0.9), ('other-1', 0.1)]
        self.assertTrue(HN.confusion_at_k(['trap-1'], ranked, {'gold-1'}, 10))
        self.assertFalse(HN.confusion_at_k(['trap-1'], ranked, {'gold-1'}, 0))

    def test_no_confusion_when_gold_absent(self):
        ranked = [('trap-1', 0.95), ('other-1', 0.1)]
        self.assertFalse(HN.confusion_at_k(['trap-1'], ranked, {'gold-1'}, 10))


class TestCacheKey(unittest.TestCase):
    def test_cache_key_matches_bakeoff_formula(self):
        ident = json.dumps(['v2', 'gateway:cohere/embed-v5.0-pro', 1536, 'document',
                            'ep', 'hello', 'http://127.0.0.1:11435',
                            'https://api.openai.com/v1'])
        import hashlib
        expected = hashlib.sha256(ident.encode()).hexdigest()
        got = HN.cache_key('gateway:cohere/embed-v5.0-pro', 1536, 'document', 'ep',
                           'hello', 'http://127.0.0.1:11435', 'https://api.openai.com/v1')
        self.assertEqual(got, expected)
        self.assertEqual(len(got), 64)


class TestScoringHelpers(unittest.TestCase):
    def test_missing_chunk_vectors_never_cast_dense_votes(self):
        index = HN.bm25_index([['one'], ['two'], ['three'], ['four']])
        docs = ['partial', 'partial', 'absent', 'lower']
        paths = HN.score_paths(['three'], [1.0], index, [None, [0.8], None, [0.2]], docs, 0.6)
        self.assertEqual([('partial', 0.8), ('lower', 0.2)], paths['dense'])
        self.assertEqual('partial', paths['hybrid'][0][0])
        self.assertTrue(all(math.isfinite(s) for _, s in paths['hybrid']))
        self.assertIn('absent', dict(paths['hybrid']))  # lexical evidence survives
        self.assertEqual({'bm25'}, set(HN.score_paths(['one'], [1.0], index, [None] * 4, docs, 0.6)))

    def test_doc_fold_best_chunk(self):
        scores = [0.1, 0.9, 0.4]
        docids = ['a', 'a', 'b']
        ranked = HN.ranked_docs(scores, docids)
        self.assertEqual([d for d, _ in ranked], ['a', 'b'])

    def test_hybrid_weights(self):
        dense = {'a': 1.0, 'b': 0.0}
        bm25 = {'a': 0.0, 'b': 1.0}
        hyb = HN.hybrid_scores(dense, bm25, 0.75)
        self.assertEqual(hyb[0][0], 'a')
        self.assertAlmostEqual(hyb[0][1], 0.75)

    def test_minmax(self):
        m = HN.minmax_map([('a', 10.0), ('b', 0.0), ('c', 5.0)])
        self.assertAlmostEqual(m['a'], 1.0)
        self.assertAlmostEqual(m['b'], 0.0)
        self.assertAlmostEqual(m['c'], 0.5)


if __name__ == '__main__':
    unittest.main()
