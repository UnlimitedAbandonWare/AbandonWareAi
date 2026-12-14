"""Local drafts must remain distinct from reviewed public AutoLearn evidence."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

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

    def test_even_g2_verified_guides_and_safe_priority_gaps_surfaced(self):
        g2_doc = self.root / 'docs/kb/even-g2-add-agent-signals-ko.md'
        g2_doc.parent.mkdir(parents=True, exist_ok=True)
        g2_doc.write_text('# Even G2 Add-Agent Signals\n', encoding='utf-8')
        gap_doc = self.root / 'docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md'
        gap_doc.parent.mkdir(parents=True, exist_ok=True)
        gap_doc.write_text('# Auto Commit Cycle\n', encoding='utf-8')

        self.report['candidates'] = [
            {'slug': 'even-g2-add-agent', 'anchor': 'docs/kb/even-g2-add-agent-signals-ko.md',
             'status': 'draft', 'accuracy': 50, 'reproducibility': 0, 'success_sessions': 2},
            {'slug': 'document-8895edb146239411e8b6b0f31f985e2e',
             'anchor': 'docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md',
             'priority': 1, 'attempt_sessions': 2, 'success_sessions': 1, 'accuracy': 50,
             'privateField': 'MUST_NOT_LEAK'},
            {'slug': 'document-11111111111111111111111111111111',
             'anchor': 'docs/agents-rules/../secret.md',
             'priority': 1, 'attempt_sessions': 1, 'success_sessions': 0, 'accuracy': 50},
        ]
        self.receipt['candidateCount'] = 3
        self.receipt['g2SourceChecks'] = [True, True, True]
        self.receipt['agentChecks'] = [True, False]
        self.write()

        st = docs.status(self.root, self.clock)
        self.assertEqual('fresh', st['state'])
        self.assertEqual(1, len(st['references']))
        self.assertEqual('even-g2-add-agent', st['references'][0]['slug'])
        self.assertEqual(1, len(st['priorityGaps']))
        self.assertEqual('docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md', st['priorityGaps'][0]['anchor'])
        self.assertEqual(1, len(st['verifiedGuides']))
        self.assertEqual('even-g2-add-agent', st['verifiedGuides'][0]['slug'])
        self.assertNotIn('MUST_NOT_LEAK', json.dumps(st))
        self.assertNotIn('secret.md', json.dumps(st))

        q = docs.query('even g2 안경 연결', root=self.root, clock=self.clock)
        self.assertEqual(1, len(q['references']))
        self.assertEqual(1, len(q['verifiedGuides']))


if __name__ == '__main__':
    unittest.main()
