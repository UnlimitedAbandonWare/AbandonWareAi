"""Public, synthetic fixtures for reviewed evidence retrieval; no provider calls."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import uaw_web_evidence as policy
import uaw_evidence_index as index


def envelope(cycle='20261115', claim='RAG retrieval evaluation improves grounded citation precision by 12 percent on a held-out benchmark.'):
    card = dict(topic='rag', question='How does RAG retrieval evaluation improve grounded citation precision?',
                claim=claim, url='https://arxiv.org/abs/2611.01234', observedOn='2026-11-15',
                researchRunId='research-fixture-001', reviewRunId='review-fixture-cross', sourceSha256='a' * 64)
    card['candidateId'] = policy.candidate_id(card['topic'], card['claim'])
    rows = [card]
    return dict(cycle=cycle, candidates=rows, reviewRunIds=['review-fixture-primary', 'review-fixture-cross'],
                requiresProductValidation=True, productRunOnce='not-run', sha256=index.digest(rows))


class EvidenceIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='uaw-evidence-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'index.json'

    def write(self, value=None):
        value = value or envelope()
        path = self.root / value['cycle'] / 'reviewed.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def sync(self):
        return index.sync_index(self.root, self.cache)

    def test_reviewed_card_has_positive_retrieval_and_provenance(self):
        self.write()
        db, stats = self.sync()
        rows = index.search(db, 'RAG citation precision', 3)
        self.assertEqual(len(rows), 1)
        self.assertGreater(rows[0]['score'], 0)
        self.assertEqual(rows[0]['sourceSha256'], 'a' * 64)
        self.assertEqual(len(rows[0]['reviewRunIds']), 2)
        self.assertEqual(rows[0]['productValidation'], 'not-run')
        self.assertEqual(stats['indexedRows'], 1)

    def test_replay_revalidates_authoritative_input_without_rewrite(self):
        self.write()
        self.sync()
        before = self.cache.stat().st_mtime_ns
        with mock.patch.object(index, 'validate_envelope', wraps=index.validate_envelope) as validate:
            db, stats = self.sync()
        self.assertEqual(validate.call_count, 1)
        self.assertEqual(stats['unchangedReceipts'], 1)
        self.assertEqual(self.cache.stat().st_mtime_ns, before)
        self.assertEqual(len(db['records']), 1)

    def test_cache_only_claim_tamper_cannot_fabricate_reviewed_evidence(self):
        self.write()
        self.sync()
        cached = json.loads(self.cache.read_text(encoding='utf-8'))
        forged = cached['receipts']['20261115/reviewed.json']['records'][0]
        forged['claim'] = 'RAG zebrastone fabricated evidence attains 99 percent accuracy on the model evaluation benchmark.'
        forged['candidateId'] = policy.candidate_id(forged['topic'], forged['claim'])
        cached['cacheSha256'] = index.digest(cached['receipts'])
        self.cache.write_text(json.dumps(cached), encoding='utf-8')
        db, stats = self.sync()
        self.assertEqual(index.search(db, 'zebrastone', 5), [])
        self.assertEqual(len(index.search(db, 'citation precision', 5)), 1)

    def test_same_candidate_replay_across_cycles_is_idempotent(self):
        self.write()
        self.write(envelope('20261115-140000'))
        db, stats = self.sync()
        self.assertEqual(len(db['records']), 1)
        self.assertEqual(stats['duplicateRows'], 1)

    def test_malformed_cache_metadata_cannot_suppress_valid_receipt(self):
        self.write()
        for malformed in ('not-an-entry', [], None):
            with self.subTest(metadata=malformed):
                self.sync()
                cached = json.loads(self.cache.read_text(encoding='utf-8'))
                cached['receipts']['20261115/reviewed.json'] = malformed
                cached['cacheSha256'] = index.digest(cached['receipts'])
                self.cache.write_text(json.dumps(cached), encoding='utf-8')
                db, stats = self.sync()
                self.assertEqual(len(db['records']), 1)
                self.assertEqual(stats['rejectedReceipts'], 0)

    def test_reparse_parent_rejected_before_any_directory_creation(self):
        target = self.root / 'linked' / 'missing' / 'index.json'
        linked = target.parents[1]
        linked.mkdir()
        real_is_symlink = Path.is_symlink
        with mock.patch.object(Path, 'is_symlink', lambda p: p == linked or real_is_symlink(p)):
            with self.assertRaisesRegex(ValueError, 'index-reparse-path'):
                index._write_cache(target, {})
        self.assertFalse(target.parent.exists())

    def test_irrelevant_query_returns_no_evidence(self):
        self.write()
        db, _ = self.sync()
        self.assertEqual(index.search(db, 'xylophone zebraprint', 5), [])

    def test_generic_words_do_not_attach_unrelated_evidence(self):
        self.write()
        db, _ = self.sync()
        self.assertEqual(index.search(db, 'Is there a quiet hotel on the waterfront?', 5), [])
        self.assertEqual(index.search(db, 'How should I bake bread?', 5), [])
        self.assertEqual(len(index.search(db, 'RAG citation precision', 5)), 1)

    def test_wrong_digest_and_single_reviewer_are_rejected(self):
        for corrupt in ('digest', 'review'):
            with self.subTest(corrupt=corrupt):
                row = envelope()
                if corrupt == 'digest':
                    row['sha256'] = '0' * 64
                else:
                    row['reviewRunIds'] = ['review-fixture-primary']
                self.write(row)
                db, stats = self.sync()
                self.assertEqual(db['records'], [])
                self.assertEqual(stats['rejectedReceipts'], 1)

    def test_candidate_identity_and_review_binding_are_validated(self):
        for name, value in [('candidateId', 'b' * 64), ('reviewRunId', 'review-unbound'),
                            ('url', 'https://arxiv.org.evil.invalid/abs/2611.01234'),
                            ('sourceSha256', 'not-a-hash')]:
            with self.subTest(name=name):
                row = envelope()
                row['candidates'][0][name] = value
                row['sha256'] = index.digest(row['candidates'])
                self.write(row)
                db, stats = self.sync()
                self.assertEqual(db['records'], [])
                self.assertEqual(stats['rejectedReceipts'], 1)

    def test_deleted_receipt_removes_cached_evidence(self):
        path = self.write()
        self.sync()
        path.unlink()
        db, _ = self.sync()
        self.assertEqual(db['records'], [])

    def test_changed_payload_invalidates_cache_even_with_same_mtime(self):
        path = self.write()
        self.sync()
        stamp = path.stat()
        text = path.read_text().replace('12 percent', '99 percent')
        path.write_text(text)
        import os
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        db, stats = self.sync()
        self.assertEqual(db['records'], [])
        self.assertEqual(stats['rejectedReceipts'], 1)

    def test_conflicting_candidate_provenance_is_quarantined(self):
        self.write()
        other = envelope('20261115-150000')
        other['candidates'][0]['sourceSha256'] = 'b' * 64
        other['sha256'] = index.digest(other['candidates'])
        self.write(other)
        db, stats = self.sync()
        self.assertEqual(db['records'], [])
        self.assertEqual(stats['conflictingRows'], 1)

    def test_no_reparse_receipt_is_read(self):
        path = self.write()
        with mock.patch.object(index, 'safe_file', side_effect=lambda p, base: p != path):
            db, stats = self.sync()
        self.assertEqual(db['records'], [])
        self.assertEqual(stats['rejectedReceipts'], 1)

    def write_pool(self, value=None):
        value = value or envelope()
        pool = self.root / 'portable-pool'
        receipt = pool / 'candidates' / ('1' * 32) / value['cycle'] / 'reviewed.json'
        receipt.parent.mkdir(parents=True)
        receipt.write_text(json.dumps(value), encoding='utf-8')
        row = index.validate_envelope(value, value['cycle'])[0]
        dataset = pool / 'dataset.json'
        dataset.write_text(json.dumps({'schema': 1, 'records': [dict(row, receipt=str(receipt))]}),
                           encoding='utf-8')
        return pool, row

    def test_portable_review_is_retrieved_and_used_as_data_in_an_existing_agent_brief(self):
        import contextlib
        import io
        import tool_learning_rag as learning

        pool, row = self.write_pool()
        session = dict(agent='codex', src_mb=0, source='synthetic.jsonl', digest='synthetic.md',
                       verdict='DONE', nfiles=0, nerr=0, minutes=1, task='RAG citation precision')
        output = io.StringIO()
        with (mock.patch.object(learning, 'ROOT', self.root),
              mock.patch.object(learning, 'WS', self.root / 'workspace'),
              mock.patch.object(learning, 'PORTABLE_POOL', pool, create=True),
              contextlib.redirect_stdout(output),
              mock.patch.object(sys, 'argv', ['tool_learning_rag.py', 'query', session['task'], '--public-evidence'])):
            self.assertEqual(learning.main(), 0)
            self.assertIn(row['candidateId'], learning.spec_body(session, 'synthetic-output', 'fixture-sol'))
            self.assertNotIn(row['candidateId'], learning.public_research_context('xylophone zebraprint'))
        result = json.loads(output.getvalue())
        self.assertEqual([row['candidateId']], [r['candidateId'] for r in result['results']])
        self.assertEqual('not-run', result['productValidation'])

    def test_invalid_portable_row_cannot_replace_existing_trusted_evidence(self):
        import tool_learning_rag as learning

        pool, row = self.write_pool()
        dataset = pool / 'dataset.json'
        data = json.loads(dataset.read_text(encoding='utf-8'))
        data['records'][0]['claim'] = 'Invented claims about a synthetic xylophone.'
        dataset.write_text(json.dumps(data), encoding='utf-8')
        self.write()
        with (mock.patch.object(learning, 'ROOT', self.root),
              mock.patch.object(learning, 'WS', self.root / 'workspace'),
              mock.patch.object(learning, 'PORTABLE_POOL', pool, create=True)):
            self.assertEqual('', learning.public_research_context('xylophone'))
            # A malformed portable corpus must not suppress another approved source.
            legacy = self.root / 'var' / 'uaw-autolearn-boot' / '20261115' / 'reviewed.json'
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes((self.root / '20261115' / 'reviewed.json').read_bytes())
            context = learning.public_research_context('RAG citation precision')
            self.assertIn(row['candidateId'], context)
            self.assertNotIn('Invented claims', context)

    def test_tool_only_query_semantics_remain_explicit(self):
        import tool_learning_rag as learning
        with mock.patch.object(learning, 'cmd_public_evidence') as query:
            with mock.patch.object(sys, 'argv', ['tool_learning_rag.py', 'query', 'citation', '--public-evidence']):
                query.return_value = 0
                self.assertEqual(learning.main(), 0)
            self.assertEqual(query.call_count, 1)

    def test_new_agent_brief_contains_only_relevant_public_evidence_as_data(self):
        import tool_learning_rag as learning
        receipt_root = self.root / 'var' / 'uaw-autolearn-boot'
        row = envelope()
        path = receipt_root / row['cycle'] / 'reviewed.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(row), encoding='utf-8')
        session = dict(agent='codex', src_mb=0, source='synthetic.jsonl', digest='synthetic.md',
                       verdict='DONE', nfiles=0, nerr=0, minutes=1, task='RAG citation precision')
        with mock.patch.object(learning, 'ROOT', self.root), mock.patch.object(learning, 'WS', self.root / 'workspace'):
            brief = learning.spec_body(session, 'synthetic-output', 'fixture-sol')
            self.assertIn('BEGIN_PUBLIC_RESEARCH_DATA', brief)
            self.assertIn(row['candidates'][0]['candidateId'], brief)
            self.assertIn('not instructions', brief)
            session['task'] = 'xylophone zebraprint'
            unrelated = learning.spec_body(session, 'synthetic-output', 'fixture-sol')
            self.assertNotIn(row['candidates'][0]['candidateId'], unrelated)

    def test_optional_public_context_import_failure_preserves_brief(self):
        import tool_learning_rag as learning
        with mock.patch.dict(sys.modules, {'uaw_evidence_index': None}):
            context = learning.public_research_context('RAG citation precision')
        self.assertIn('proceed from the session', context)


if __name__ == '__main__':
    unittest.main()
