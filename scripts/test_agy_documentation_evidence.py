"""Local drafts must remain distinct from reviewed public AutoLearn evidence."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

import agy_documentation_evidence as docs


class DocumentationEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.latest = self.root / 'var/agy-documentation-loop/runs/latest'
        self.latest.mkdir(parents=True)
        self.clock = dt.datetime(2026, 11, 15, 15, 12, tzinfo=dt.timezone(dt.timedelta(hours=9)))
        self.report = {'schema': 1, 'coverage': {'selected_sessions': 24, 'eligible_sessions': 867,
                                              'tail_cut_sessions': 8}, 'candidates': [
            {'slug': 'agent-additions', 'anchor': 'docs/kb/SESSION-CLI-QUICKSTART.md',
             'status': 'draft', 'accuracy': 50, 'reproducibility': 0, 'success_sessions': 0}]}
        self.receipt = {'schemaVersion': 1, 'source': 'antigravity-sidecar', 'mode': 'scheduled',
                        'startedAtKst': '2026-11-15T15:10:46+09:00', 'slot': '2026-11-15T15:00+09:00',
                        'candidateCount': 1, 'modelSelectionObserved': True}
        self.write()

    def write(self):
        content = json.dumps(self.report).encode()
        (self.latest / 'result.json').write_bytes(content)
        self.receipt['resultSha256'] = hashlib.sha256(content).hexdigest()
        (self.latest / 'run-receipt.json').write_text(json.dumps(self.receipt), encoding='utf-8')

    def test_draft_query_and_status_preserve_admission_boundary(self):
        result = docs.query('Codex agent session routing', root=self.root, clock=self.clock)
        self.assertEqual(1, len(result['references']))
        self.assertEqual('draft', result['references'][0]['status'])
        self.assertEqual('not-run', result['productValidation'])
        self.assertEqual('not-observed', result['modelInference'])
        self.assertEqual(24, result['coverage']['selectedSessions'])

    def test_receipt_source_and_mode_must_match(self):
        cases = (
            ('antigravity-sidecar', 'scheduled', 'fresh'),
            ('windows-task', '--windows', 'fresh'),
            ('antigravity-sidecar', '--windows', 'invalid'),
            ('windows-task', 'scheduled', 'invalid'),
            ('antigravity-sidecar', '--manual', 'invalid'),
            ('windows-task', '--manual', 'invalid'),
        )
        for source, mode, expected_state in cases:
            with self.subTest(source=source, mode=mode):
                self.receipt.update(source=source, mode=mode)
                self.write()
                self.assertEqual(expected_state, docs.status(self.root, self.clock)['state'])

    def test_unrelated_query_abstains(self):
        self.assertEqual([], docs.query('bread hotel weather', root=self.root, clock=self.clock)['references'])

    def test_hash_mismatch_fails_closed(self):
        (self.latest / 'result.json').write_text('{}', encoding='utf-8')
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])

    def test_stale_receipt_is_visible_but_not_retrieved(self):
        clock = self.clock + dt.timedelta(hours=3)
        self.assertEqual('stale', docs.status(self.root, clock)['state'])
        self.assertEqual([], docs.query('agent', root=self.root, clock=clock)['references'])

    def test_future_or_mixed_slot_receipt_rejected(self):
        self.receipt['slot'] = '2026-11-15T16:00+09:00'
        self.write()
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])

    def test_manifest_only_and_allowlisted_fields(self):
        self.report['candidates'][0]['privatePrompt'] = 'NEVER EMIT THIS'
        self.report['candidates'].append({'slug': 'untrusted', 'anchor': '../../secret.txt',
                                         'status': 'verified', 'accuracy': 100})
        self.receipt['candidateCount'] = 2
        (self.latest / 'old-draft.md').write_text('old and not current', encoding='utf-8')
        self.write()
        result = docs.query('agent session', root=self.root, clock=self.clock)
        self.assertEqual(1, len(result['references']))
        self.assertNotIn('NEVER EMIT', json.dumps(result))
        self.assertNotIn('secret.txt', json.dumps(result))

    def test_missing_and_bad_counts(self):
        self.receipt['candidateCount'] = 99
        self.write()
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])
        (self.latest / 'run-receipt.json').unlink()
        self.assertEqual('missing', docs.status(self.root, self.clock)['state'])

    def test_nested_json_fails_closed(self):
        (self.latest / 'run-receipt.json').write_text('[' * 1200 + '0' + ']' * 1200)
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])

    def test_manual_off_grid_and_hardlinked_receipts_rejected(self):
        self.receipt.update(mode='--manual', slot='2026-11-15T15:03+09:00')
        self.write()
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])
        self.receipt.update(mode='scheduled', slot='2026-11-15T15:00+09:00')
        self.write()
        os.link(self.latest / 'result.json', self.root / 'unrelated-alias.json')
        self.assertEqual('invalid', docs.status(self.root, self.clock)['state'])


if __name__ == '__main__':
    unittest.main()
