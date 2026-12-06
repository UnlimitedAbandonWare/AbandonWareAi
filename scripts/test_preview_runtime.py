from contextlib import nullcontext
from datetime import datetime, timezone
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import preview_runtime as preview


class PreviewRuntimeTest(unittest.TestCase):
    def test_tick_records_only_preview_binding_presence(self):
        with TemporaryDirectory() as directory:
            state = Path(directory).resolve()
            fake_value = 'synthetic-value'
            mock_env = {'AWX_PREVIEW_ADMIN_PASSWORD': fake_value,
                        'AWX_PREVIEW_CHATGPT_OAUTH_OWNER_HASH': '', 'UNRELATED': 'discard'}
            expected = {'AWX_PREVIEW_ADMIN_PASSWORD': True,
                        'AWX_PREVIEW_CHATGPT_OAUTH_CREDENTIALS_FILE': False,
                        'AWX_PREVIEW_CHATGPT_OAUTH_MODELS_FILE': False,
                        'AWX_PREVIEW_CHATGPT_OAUTH_ACCOUNT_REF': False,
                        'AWX_PREVIEW_CHATGPT_OAUTH_OWNER_HASH': False,
                        'AWX_PREVIEW_GPT_SEARCH_BRAVE_API_KEY': False}
            blocker = preview.PreviewError('DEV_EXACT_TEST_RECEIPT_UNAVAILABLE')
            with patch.object(preview, 'STATE', state), patch.dict(os.environ, mock_env, clear=True), \
                    patch.object(preview, 'runtime_manager'), patch.object(preview, 'work_status', return_value={}), \
                    patch.object(preview, 'dev_release', side_effect=blocker), \
                    patch.object(preview, 'observed_server', return_value={}):
                result = preview.refresh('tick')
                self.assertEqual(result['result'], str(blocker))
                bindings = result['bindingPresence']
                self.assertEqual(bindings['present'], expected)
                self.assertIsNotNone(datetime.fromisoformat(bindings['observedAt']).utcoffset())
                for receipt in (state / 'status.json', state / 'runtime/status.json'):
                    self.assertEqual(preview.read(receipt)['bindingPresence'], bindings)
                    self.assertNotIn(fake_value, receipt.read_text(encoding='utf-8'))
                with patch.dict(os.environ, {}, clear=True):
                    self.assertEqual(preview.refresh('status')['bindingPresence'], bindings)

    def test_owner_work_summary_projects_only_observed_batch_progress(self):
        with TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            state = home / 'preview'
            state.mkdir()
            run_id = '20261204-225833-preview-prior-build-receipt-56952a'
            runs = home / 'grokbot-tools/devin-sub/runs'
            record = runs / run_id
            record.mkdir(parents=True)
            preview.write(state / 'work-status.json', {'devinIds': [run_id, '../unapproved', run_id],
                          'solReturned': 5, 'events': [{'title': 'OAuth', 'status': 'HOLD', 'private': 'omitted'}]})
            preview.write(record / 'sub-run.json', {'id': run_id, 'state': 'NEEDS_CONFIRM', 'accepted': False,
                          'fallback': {'provider': 'mcp_cli', 'credential': 'omitted'}, 'goal': 'omitted'})
            with patch.object(preview, 'STATE', state), patch.object(preview.Path, 'home', return_value=home):
                summary = preview.work_status()
            self.assertEqual(summary['devin'], {'registered': 1, 'returned': 1, 'accepted': 0, 'alternate': 1})
            self.assertEqual(summary['solReturned'], 5)
            self.assertEqual(summary['events'], [{'title': 'OAuth', 'status': 'HOLD', 'at': None}])

    def test_even_hour_kst_window_includes_midnight(self):
        now = datetime.fromisoformat('2026-12-04T14:59:59+00:00')
        current, following = preview.schedule_window(now, [0, 2, 22])
        self.assertEqual(current.isoformat(), '2026-12-04T22:00:00+09:00')
        self.assertEqual(following.isoformat(), '2026-12-05T00:00:00+09:00')
        current, following = preview.schedule_window(following, [0, 2, 22])
        self.assertEqual(current.hour, 0)
        self.assertEqual(following.hour, 2)

    def test_schedule_is_configurable_and_strict(self):
        now = datetime.now(timezone.utc)
        for invalid in ([], [24], [True], [0, 0], ['2']):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                preview.schedule_window(now, invalid)

    def test_dev_success_must_bind_to_selected_archive(self):
        with TemporaryDirectory() as directory:
            jar = Path(directory) / 'app.jar'
            jar.write_bytes(b'candidate')
            sha = preview.digest(jar)
            receipt = {'target': 'dev', 'verdict': 'PASS', 'mode': 'full',
                       'build': {'sha256': sha, 'buildId': 'build-123'},
                       'steps': [{'name': 'build', 'status': 'PASS'}, {'name': 'candidate', 'status': 'PASS'},
                                 {'name': 'browser', 'status': 'PASS'}]}
            self.assertTrue(preview.dev_pass(receipt, sha))
            for modified in (dict(receipt, target='main'), dict(receipt, mode='verify-only'),
                             dict(receipt, verdict='PARTIAL')):
                self.assertFalse(preview.dev_pass(modified, sha))
            self.assertFalse(preview.dev_pass(receipt, '0' * 64))

    def test_recovery_preserves_backup_and_can_retry(self):
        with TemporaryDirectory() as directory:
            runtime = Path(directory).resolve()
            database = runtime / 'work/db/preview.mv.db'
            database.parent.mkdir(parents=True)
            backup = runtime / 'preview-before-cutover.mv.db'
            backup.write_bytes(b'prior verified database')
            for rejected in (b'rejected first replacement', b'rejected retry'):
                database.write_bytes(rejected)
                preview.restore_database_preimage(runtime, True)
                self.assertEqual(database.read_bytes(), backup.read_bytes())

    def test_failed_first_boot_restores_absence_of_database(self):
        with TemporaryDirectory() as directory:
            runtime = Path(directory).resolve()
            database = runtime / 'work/db/preview.mv.db'
            database.parent.mkdir(parents=True)
            database.write_bytes(b'rejected first database')
            preview.restore_database_preimage(runtime, False)
            self.assertFalse(database.exists())

    def test_spring_runtime_is_pinned_to_preview_ports_and_store(self):
        flags = preview.spring_arguments(preview.PORT, Path('preview'), {})
        self.assertIn('--server.address=127.0.0.1', flags)
        self.assertIn('--awx.runtime.role=preview', flags)
        self.assertIn('--vector.store=memory', flags)
        self.assertIn('--chatgpt.oauth.enabled=false', flags)
        self.assertIn('--server.servlet.session.cookie.name=AWXPREVIEWSESSION', flags)

    def test_direct_live_gate_blocks_before_staging_and_leaves_ui_available(self):
        with TemporaryDirectory() as directory:
            state = Path(directory).resolve()
            hold = state / 'provider-hold.json'
            recorded = {'reason': 'PROVIDER_HTTP_429', 'observedAt': '2026-12-05T04:00:00+09:00'}
            preview.write(hold, recorded)
            arguments = ['preview_runtime.py', 'verify-live-local', '--jar', str(preview.ROOT / 'fixture.jar'),
                         '--sha256', 'a' * 64]
            with patch.object(preview, 'STATE', state), patch.object(sys, 'argv', arguments), \
                    patch.object(preview, 'operation_lock', side_effect=nullcontext), \
                    patch.object(preview, 'runtime_manager'), patch.object(preview, 'stage') as stage, \
                    patch.object(preview, 'verify_candidate', return_value={'status': 'UI_ONLY_PASS'}) as verify, \
                    patch('builtins.print'):
                with self.assertRaisesRegex(preview.PreviewError, '^PREVIEW_PROVIDER_AUTH_HOLD$'):
                    preview.main()
                stage.assert_not_called()
                verify.assert_not_called()
                arguments[1] = 'verify-local'
                self.assertEqual(preview.main(), 0)
                self.assertIs(verify.call_args.kwargs['ui_only'], True)
                self.assertEqual(preview.read(hold), recorded)

    def test_live_candidate_records_only_exact_terminal_provider_reasons(self):
        selection = {'sha256': 'a' * 64}
        for reason, ui_only, expected in (
            ('CHAT_HTTP_401', False, True), ('PROVIDER_HTTP_403', False, True),
            ('PROVIDER_HTTP_429', False, True), ('PROVIDER_HTTP_500', False, False),
            ('PROVIDER_HTTP_429_EXTRA', False, False), ('CHAT_HTTP_403', True, False),
        ):
            with self.subTest(reason=reason, ui_only=ui_only), TemporaryDirectory() as directory:
                state = Path(directory).resolve()
                hold = state / 'provider-hold.json'
                with patch.object(preview, 'STATE', state), patch.object(preview, 'launch'), \
                        patch.object(preview, 'stop') as stop, \
                        patch.object(preview, 'chrome_verify', side_effect=preview.PreviewError(reason)) as chrome:
                    with self.assertRaises(preview.PreviewError) as failure:
                        preview.verify_candidate(selection, MagicMock(), ui_only=ui_only)
                    self.assertEqual(str(failure.exception), reason)
                    chrome.assert_called_once()
                    stop.assert_called_once()
                self.assertEqual(hold.is_file(), expected)
                if expected:
                    recorded = preview.read(hold)
                    self.assertEqual(set(recorded), {'reason', 'observedAt'})
                    self.assertEqual(recorded['reason'], reason)
                    self.assertIsNotNone(datetime.fromisoformat(recorded['observedAt']).utcoffset())

    def test_web_only_witness_cannot_replace_selected_preview(self):
        incumbent = {'sha256': 'a' * 64, 'buildId': 'incumbent'}
        candidate = {'sha256': 'b' * 64, 'buildId': 'candidate'}
        witness = {'status': 'PASS', 'trace': {'webCount': 1, 'evidenceCount': 1, 'ragCount': 0}}
        with patch.object(preview, 'verify_candidate', return_value=witness), \
                patch.object(preview, 'stop', side_effect=preview.PreviewError('CUTOVER_STARTED')) as stop:
            with self.assertRaisesRegex(preview.PreviewError, 'PREVIEW_RAG_EVIDENCE_UNAVAILABLE'):
                preview.activate(candidate, incumbent, MagicMock())
            stop.assert_not_called()

    def test_same_verified_sha_skips_candidate_and_restart(self):
        with TemporaryDirectory() as directory:
            state = Path(directory).resolve()
            sha = 'a' * 64
            verified = {'sha256': sha, 'buildId': 'build-a', 'commit': 'b' * 40}
            preview.write(state / 'current.json', verified)
            manager = MagicMock()
            manager.listeners.return_value = []
            with patch.object(preview, 'STATE', state), patch.object(preview, 'runtime_ready', return_value=True), \
                    patch.object(preview, 'runtime_manager', return_value=manager), \
                    patch.object(preview, 'dev_release', return_value=(Path('owned.jar'), sha, 'cycle-id')), \
                    patch.object(preview, 'stage', return_value=verified), patch.object(preview, 'activate') as activate, \
                    patch.object(preview, 'observed_server', return_value={}):
                self.assertEqual(preview.refresh('tick')['result'], 'UNCHANGED')
                activate.assert_not_called()

    def test_failed_candidate_preserves_current_selection(self):
        with TemporaryDirectory() as directory:
            state = Path(directory).resolve()
            verified = {'sha256': 'a' * 64, 'buildId': 'build-a', 'commit': 'b' * 40}
            incoming = {'sha256': 'b' * 64, 'buildId': 'build-b', 'commit': 'c' * 40}
            preview.write(state / 'current.json', verified)
            manager = MagicMock()
            manager.listeners.return_value = []
            with patch.object(preview, 'STATE', state), patch.object(preview, 'runtime_ready', return_value=True), \
                    patch.object(preview, 'runtime_manager', return_value=manager), \
                    patch.object(preview, 'dev_release', return_value=(Path('owned.jar'), 'b' * 64, 'cycle-id')), \
                    patch.object(preview, 'stage', return_value=incoming), \
                    patch.object(preview, 'activate', side_effect=preview.PreviewError('PREVIEW_CHROME_GATE_FAILED')), \
                    patch.object(preview, 'observed_server', return_value={}):
                self.assertEqual(preview.refresh('tick')['result'], 'PREVIEW_CHROME_GATE_FAILED')
                self.assertEqual(preview.read(state / 'current.json'), verified)


if __name__ == '__main__':
    unittest.main()
