"""Regression tests for the supplied bakeoff's vector-space boundary."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import bakeoff as b


class VectorBoundaryTest(unittest.TestCase):
    def setUp(self):
        b.CALLS.clear()
        b.CALLS.update(api=0)
        b.DIMENSIONS, b.TASK, b.EPOCH = 0, 'document', 'unit'

    def test_mixed_document_dimensions_are_rejected(self):
        with patch.object(b, 'embed', return_value=[[1, 0], [1, 0, 0]]):
            with self.assertRaises(b.Stop):
                b.cached('ollama:unit', ['a', 'b'], None, 0)

    def test_missing_batch_vector_is_rejected(self):
        with patch.object(b, 'embed', return_value=[[1, 0]]):
            with self.assertRaises(b.Stop):
                b.cached('ollama:unit', ['a', 'b'], None, 0)

    def test_invalid_vectors_are_rejected(self):
        for vector in ([], [0, 0], [float('nan'), 1], [float('inf'), 1]):
            with self.subTest(vector=vector), patch.object(b, 'embed', return_value=[vector]):
                with self.assertRaises(b.Stop):
                    b.cached('ollama:unit', ['a'], None, 0)

    def test_api_cap_counts_only_attempted_calls(self):
        with self.assertRaises(b.Stop):
            b.embed('openai:unit', ['a'], 0)
        self.assertEqual(b.CALLS['api'], 0)

    def test_query_cache_and_task_and_epoch_identity(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'embed', return_value=[[1, 0]]) as call:
            b.TASK = 'query'
            b.cached('ollama:unit', ['same'], tmp, 0)
            b.cached('ollama:unit', ['same'], tmp, 0)
            self.assertEqual(call.call_count, 1)
            b.TASK = 'document'
            b.cached('ollama:unit', ['same'], tmp, 0)
            b.EPOCH = 'new-revision'
            b.cached('ollama:unit', ['same'], tmp, 0)
            self.assertEqual(call.call_count, 3)

    def test_invalid_cache_is_rejected_without_network(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(b, 'embed', return_value=[[1, 0]]) as call:
            b.cached('ollama:unit', ['same'], tmp, 0)
            next(Path(tmp).glob('*.json')).write_text('[0,0]', encoding='utf-8')
            with self.assertRaises(b.Stop):
                b.cached('ollama:unit', ['same'], tmp, 0)
            self.assertEqual(call.call_count, 1)

    def test_requested_cloud_dimension_is_rejected(self):
        b.DIMENSIONS = 3
        with patch.object(b, 'embed', return_value=[[1, 0]]), self.assertRaises(b.Stop):
            b.cached('openai:unit', ['a'], None, 0)

    def test_gemini_two_uses_separate_retrieval_inputs(self):
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'synthetic'}), \
             patch.object(b, 'post', return_value={'embeddings': [{'values': [1, 0]}]}) as post:
            b.TASK = 'query'
            b.embed('gemini:gemini-embedding-2', ['question'], 10)
            request = post.call_args.args[1]['requests'][0]
            self.assertEqual(request['content']['parts'][0]['text'], 'task: search result | query: question')
            self.assertNotIn('taskType', request)
            b.TASK = 'document'
            b.embed('gemini:gemini-embedding-2', ['document'], 10)
            request = post.call_args.args[1]['requests'][0]
            self.assertEqual(request['content']['parts'][0]['text'], 'title: none | text: document')

    def test_gateway_uses_its_own_key_and_openai_response_indices(self):
        with patch.dict('os.environ', {'AI_GATEWAY_API_KEY': 'synthetic'}), \
             patch.object(b, 'post', return_value={'data': [{'index': 0, 'embedding': [1, 0]}]}) as post:
            self.assertEqual(b.embed('gateway:voyage/voyage-4-large', ['document'], 10), [[1, 0]])
            self.assertEqual(post.call_args.args[0], 'https://ai-gateway.vercel.sh/v1/embeddings')
            self.assertEqual(post.call_args.args[1]['model'], 'voyage/voyage-4-large')

    def test_existing_metric_arithmetic_and_duplicate_ids(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('ir_metrics', Path.home() / 'grokbot-tools/rag-eval/ir_metrics.py')
        b.METRICS = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b.METRICS)
        result = b.metrics(['miss', 'hit', 'hit'], ['hit'])
        self.assertEqual(result['r@5'], 1)
        self.assertEqual(result['mrr@10'], .5)
        self.assertAlmostEqual(result['ndcg@10'], 1 / __import__('math').log2(3))

    def test_query_dimension_mismatch_never_becomes_a_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            chunks, golden = tmp / 'c.jsonl', tmp / 'g.jsonl'
            chunks.write_text(json.dumps({'id': 'd', 'text': 'a'}) + '\n', encoding='utf-8')
            golden.write_text(json.dumps({'q': 'a', 'gold': ['d']}) + '\n', encoding='utf-8')
            argv = ['bakeoff', '--chunks', str(chunks), '--golden', str(golden),
                    '--model', 'ollama:unit', '--cache', str(tmp / 'cache'),
                    '--cache-epoch', 'unit', '--out', str(tmp / 'output')]
            with patch('sys.argv', argv), patch.object(b, 'cached', side_effect=[[[1, 0]], [[1]]]), \
                 patch.object(b, 'print'), patch('os.getcwd', return_value=str(tmp)):
                # No successful comparison is allowed for incompatible vector spaces.
                with patch('builtins.open', wraps=open), patch('os.chdir'):
                    self.assertEqual(b.main(), 2)


if __name__ == '__main__':
    unittest.main()
