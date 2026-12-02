import unittest
from pathlib import Path
from unittest.mock import patch

import chat_patch_verify_cycle as cycle


class WriterImpactTest(unittest.TestCase):
    def context(self):
        return {'worker_id': 'coordinator', 'cfg': {'target': 'main', 'root': Path('.'),
                                                    'tickets': None}}

    def test_unrelated_foreign_claim_is_recorded_as_ignored(self):
        ctx = self.context()
        doc = {'portAuth': {'worker': 'coordinator'}, 'claims': [
            {'worker': 'docs-worker', 'paths': ['docs/wiki/example.md', 'UAW.txt', 'Abandon_X.txt']},
            {'worker': 'test-worker', 'paths': ['data/agent-handoff/notes.json',
                                               'scripts/test_unrelated_helper.py']},
        ], 'verifyQueue': [{'id': 'verify-1', 'state': 'pending'}]}
        with patch.object(cycle, 'coord', return_value=(doc, 0)), \
                patch.object(cycle, 'run_json_tool', side_effect=[
                    ({'sourceLeases': []}, 0), ({'writers': {}}, 0),
                ]), patch.object(cycle, 'mark') as mark:
            cycle.step_writer_check(ctx)
        self.assertEqual(ctx['verify_tickets'], doc['verifyQueue'])
        self.assertEqual(mark.call_args.kwargs['evidence']['nonBlockingIgnored'],
                         ['docs-worker', 'test-worker'])

    def test_unknown_and_server_paths_still_block_mixed_claims(self):
        for path in ('main/java/A.java', 'main/resources/static/a.md', 'build.gradle.custom',
                     'settings.gradle', 'Start-RAG.bat', 'Close-RAG.bat', 'ForceRestart-RAG.bat',
                     'scripts/start_rag_stack.ps1', 'scripts/stop_rag_stack.ps1',
                     'run/g2-runtime/README.md', 'scripts/post_boot_recover.py', 'scripts/git_ship.py',
                     'data/train_rag.jsonl', 'data', 'scripts', '', None, '../outside'):
            with self.subTest(path=path):
                self.assertTrue(cycle.conflicting_writer(self.context(),
                                                          {'paths': ['docs/readme.md', path]}))
        self.assertTrue(cycle.conflicting_writer(self.context(), {'paths': []}))
