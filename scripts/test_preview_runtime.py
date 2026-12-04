from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import preview_runtime as preview


class PreviewRuntimeTest(unittest.TestCase):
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
