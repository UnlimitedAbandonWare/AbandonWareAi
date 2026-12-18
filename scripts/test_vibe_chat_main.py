from contextlib import ExitStack
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import DEFAULT, patch
from urllib.error import HTTPError
from zipfile import ZipFile

from test_vibe_chat_refresh import manager


class ProcessIdentityTest(unittest.TestCase):
    def setUp(self):
        self.live = {'ProcessId': 420, 'created': '2026-12-14T12:45:15.8370420Z',
                     'ExecutablePath': r'C:\jdk\bin\java.exe', 'CommandLine': 'managed-command'}
        self.record = manager.identity(self.live)
        self.native = self.enterContext(patch.object(
            manager, '_win32_process_identity',
            return_value=(self.record['exe'], self.record['commandHash']),
        ))

    def test_complete_cim_remains_authoritative(self):
        self.assertTrue(manager.same(self.live, self.record))
        self.assertFalse(manager.same({**self.live, 'CommandLine': 'another-command'}, self.record))
        self.native.assert_not_called()

    def test_incomplete_cim_is_corroborated_by_native_identity(self):
        for missing in (('ExecutablePath',), ('CommandLine',), ('ExecutablePath', 'CommandLine')):
            with self.subTest(missing=missing):
                self.native.reset_mock()
                self.assertTrue(manager.same({**self.live, **dict.fromkeys(missing)}, self.record))
                self.native.assert_called_once_with(self.record['pid'], self.record['created'])

    def test_missing_conflicting_or_reused_process_is_rejected(self):
        partial = {**self.live, 'ExecutablePath': None}
        for details in (None, ('different-path', self.record['commandHash']),
                        (self.record['exe'], 'different-hash')):
            with self.subTest(details=details):
                self.native.return_value = details
                self.assertFalse(manager.same(partial, self.record))
        self.native.reset_mock()
        self.assertFalse(manager.same({**partial, 'CommandLine': 'different-command'}, self.record))
        self.assertFalse(manager.same({**partial, 'created': '2026-12-14T12:45:16Z'}, self.record))
        self.assertFalse(manager.same(None, self.record))
        self.native.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Windows process metadata')
class NativeProcessIdentityTest(unittest.TestCase):
    def test_live_handle_must_match_creation_time(self):
        process = manager.process(os.getpid())
        self.assertTrue(all(process.get(key) for key in ('created', 'ExecutablePath', 'CommandLine')))
        image, command_hash = manager._win32_process_identity(os.getpid(), process['created'])
        expected = manager.identity(process)
        self.assertTrue(Path(image).samefile(expected['exe']))
        self.assertEqual(command_hash, expected['commandHash'])
        self.assertIsNone(manager._win32_process_identity(os.getpid(), '2000-01-01T00:00:00Z'))


class LegacyG2CliRollbackTest(unittest.TestCase):
    legacy_class = 'com/example/lms/g2/agent/cli/AgyCliBackend.class'
    order = 'awx.g2.agent.cli.order'
    safe_order = '--awx.g2.agent.cli.order=codex,devin,api'

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.base = self.root / 'runtime'
        self.release = self.base / 'releases' / 'boot-previous'
        self.release.mkdir(parents=True)
        self.vm = ['-Dfile.encoding=UTF-8', f'-D{self.order}=agy']
        self.config = {'exe': 'java', 'vm': self.vm, 'profiles': 'local,meta-display'}
        stack.enter_context(patch.multiple(manager, BASE=self.base, ROOT=self.root))
        stack.enter_context(patch.object(manager, 'listeners', return_value=[]))
        stack.enter_context(patch.object(manager, 'record_main_launch', return_value=None))
        stack.enter_context(patch.object(manager, 'launch_record', return_value={'pid': 420}))
        stack.enter_context(patch.object(manager, 'ready', return_value={'pid': 420}))
        self.launcher = stack.enter_context(patch.object(manager.subprocess, 'run',
                                                          return_value=CompletedProcess([], 0)))

    def restored_args(self, release):
        manager.restore_previous({}, release, startup_only=True)
        launch_argv = self.launcher.call_args.args[0]
        spec = manager.read(Path(launch_argv[launch_argv.index('-Spec') + 1]))
        args_file = Path(spec['argfile'])
        return [json.loads(line) for line in args_file.read_text(encoding='utf-8').splitlines()]

    def assert_fenced(self, args):
        names = (f'--{self.order}', f'-D{self.order}')
        order_args = [arg for arg in args if arg.split('=', 1)[0].split('[', 1)[0] in names]
        self.assertEqual(order_args, [self.safe_order])
        self.assertIn('-Dfile.encoding=UTF-8', args)

    def test_boot_rollback_uses_safe_order_for_exact_legacy_class(self):
        jar = self.release / 'app.jar'
        with ZipFile(jar, 'w') as archive:
            archive.writestr('BOOT-INF/classes/' + self.legacy_class, b'fixture')
        with patch.object(manager, 'verify_release', return_value={**self.config, 'kind': manager.BOOT_KIND}):
            args = self.restored_args(self.release)
        self.assert_fenced(args)
        self.assertEqual(args[args.index('-jar') + 1], jar.as_posix())
        self.assertIn('--demo.auth.proto-open=false', args)
        self.launcher.assert_called_once()

    def test_original_classpath_rollback_fences_directory_and_archive_variants(self):
        for directory in (True, False):
            with self.subTest(directory=directory):
                path = self.root / ('classes' if directory else 'classes.jar')
                if directory:
                    legacy = path / self.legacy_class
                    legacy.parent.mkdir(parents=True)
                    legacy.write_bytes(b'fixture')
                else:
                    with ZipFile(path, 'w') as archive:
                        archive.writestr(self.legacy_class, b'fixture')
                manager.save(self.base / 'source.json', {
                    **self.config, 'classpath': [str(path)], 'applicationArgs': [
                        f'--{self.order}=agy', f'--{self.order}[0]=agy', f'--{self.order}',
                        f'--{self.order}.metadata=kept', '--server.port=18180',
                    ],
                })
                args = self.restored_args(None)
                self.assert_fenced(args)
                self.assertEqual(args[args.index('-cp') + 1], path.as_posix())
                self.assertIn(f'--{self.order}.metadata=kept', args)
                self.assertIn('--server.port=18180', args)
        self.assertEqual(self.launcher.call_count, 2)

    def test_clean_boot_rollback_preserves_selected_order(self):
        with ZipFile(self.release / 'app.jar', 'w') as archive:
            archive.writestr('BOOT-INF/classes/' + self.legacy_class.replace('.class', '$Fixture.class'), b'fixture')
        order = f'-D{self.order}=devin,codex,api'
        config = {**self.config, 'kind': manager.BOOT_KIND, 'vm': [order]}
        with patch.object(manager, 'verify_release', return_value=config):
            args = self.restored_args(self.release)
        self.assertIn(order, args)
        self.assertNotIn(self.safe_order, args)
        self.launcher.assert_called_once()


class ManagedLaunchRecoveryTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.base = self.root / 'run/g2-runtime'
        self.run = self.base / 'runs/main-20261127-181000-a1b2c3'
        self.run.mkdir(parents=True)
        self.release = self.base / 'releases/boot-previous'
        self.live = {'ProcessId': 420, 'created': '2026-11-27T09:10:01.0000000Z',
                     'ExecutablePath': r'C:\jdk\bin\java.exe', 'CommandLine': 'managed-command'}
        self.receipt = manager.identity(self.live)
        self.relative_arg = self.run.joinpath('java.args').relative_to(self.root).as_posix()
        (self.run / 'java.args').write_text('managed arguments', encoding='utf-8')
        (self.run / 'java.pid').write_text('420', encoding='ascii')
        manager.save(self.run / 'launch.json', {
            'exe': self.live['ExecutablePath'], 'relativeArgfile': self.relative_arg,
        })
        manager.save(self.run / 'process.json', self.receipt)
        manager.save(self.base / 'current.json', {'pid': 321, 'release': str(self.release)})
        self.mock = stack.enter_context(patch.multiple(
            manager, BASE=self.base, ROOT=self.root, process=DEFAULT, listeners=DEFAULT,
            verify_release=DEFAULT, ready=DEFAULT, private_console=DEFAULT, stop=DEFAULT,
            start=DEFAULT, argv=DEFAULT, boot_identity=DEFAULT, main_launch_may_still_start=DEFAULT,
        ))
        self.mock['boot_identity'].return_value = 'boot-1'
        self.mock['main_launch_may_still_start'].return_value = True
        self.mock['process'].return_value = self.live
        self.mock['listeners'].return_value = [420]
        self.mock['argv'].return_value = ['java.exe', '@' + self.relative_arg]
        self.intent = self.base / 'pending-main-launch.json'
        with patch.object(manager, 'now', return_value='2026-11-27T09:10:00+00:00'):
            manager.record_main_launch(self.run, self.release, False)

    def test_resume_before_main_record_commits_only_the_proven_process(self):
        self.assertTrue(manager.main_preflight()['recoveryPending'])
        self.assertEqual(manager.ensure(), {'running': True, 'pid': 420})
        self.assertEqual(manager.read(self.base / 'main.json')['commandHash'], self.receipt['commandHash'])
        self.assertEqual(manager.read(self.base / 'current.json')['pid'], 420)
        self.assertFalse(self.intent.exists())
        self.mock['private_console'].assert_called_once()
        self.mock['start'].assert_not_called()
        self.mock['stop'].assert_not_called()

    def test_reused_pid_or_foreign_sibling_does_not_become_owned(self):
        self.live['created'] = '2026-11-27T10:10:01.0000000Z'
        with self.assertRaisesRegex(RuntimeError, 'main-launch-ownership-unproven'):
            manager.ensure()
        self.live['created'] = self.receipt['created']
        self.mock['listeners'].side_effect = ([420], [128], [420])
        with self.assertRaisesRegex(RuntimeError, 'main-launch-ownership-unproven'):
            manager.ensure()
        self.assertTrue(self.intent.exists())
        self.assertFalse((self.base / 'main.json').exists())
        self.mock['stop'].assert_not_called()

    def test_unpublished_receipt_waits_without_duplicate_launch(self):
        (self.run / 'process.json').unlink()
        (self.run / 'java.pid').unlink()
        self.mock['listeners'].return_value = []
        with self.assertRaisesRegex(RuntimeError, 'main-launch-receipt-pending'):
            manager.ensure()
        self.assertTrue(self.intent.exists())
        self.mock['start'].assert_not_called()

    def test_recovers_live_launch_even_before_pid_and_powershell_receipts(self):
        (self.run / 'java.pid').unlink()
        (self.run / 'process.json').unlink()
        self.assertEqual(manager.ensure(), {'running': True, 'pid': 420})
        self.assertTrue(manager.status()['main']['alive'])
        self.assertFalse(self.intent.exists())

    def test_abandoned_same_boot_intent_can_retry_after_workers_and_ports_are_absent(self):
        (self.run / 'process.json').unlink()
        (self.run / 'java.pid').unlink()
        self.mock['listeners'].return_value = []
        self.mock['main_launch_may_still_start'].return_value = False
        self.mock['ready'].return_value = {'pid': 421}
        self.assertEqual(manager.ensure(), {'recovered': True, 'pid': 421})
        self.assertFalse(self.intent.exists())
        self.mock['stop'].assert_not_called()

    def test_launch_intent_refuses_selection_drift_for_same_jar(self):
        manager.save(self.base / 'current.json', {'pid': 888, 'release': str(self.release)})
        with self.assertRaisesRegex(RuntimeError, 'main-launch-ownership-unproven'):
            manager.ensure()
        self.assertFalse((self.base / 'main.json').exists())

    def test_reboot_restarts_selection_after_discarding_old_boot_intent(self):
        self.mock['boot_identity'].return_value = 'boot-2'
        self.mock['listeners'].return_value = []
        (self.run / 'process.json').unlink()
        self.mock['ready'].return_value = {'pid': 421}
        self.assertEqual(manager.ensure(), {'recovered': True, 'pid': 421})
        self.assertFalse(self.intent.exists())
        self.mock['start'].assert_called_once_with('main', self.release, original=False)
        self.mock['stop'].assert_not_called()


class MainRefreshTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.base = Path(stack.enter_context(TemporaryDirectory()))
        self.old_release = self.base / 'boot-old'
        self.new_release = self.base / 'boot-new'
        self.new_release.mkdir()
        manager.save(self.new_release / 'manifest.json', {'kind': manager.BOOT_KIND})
        self.old = {'pid': 1, 'release': str(self.old_release), 'ready': True}
        self.selection = {**self.old, 'promoted': '2026-11-24T12:00:00+00:00'}
        self.build_time = '2026-11-24T12:10:00+00:00'
        self.health = {'http': 200, 'status': 'UP'}
        self.checks = {'aggregateHealth': self.health, 'assetHashes': {'public:/js/chat.js': 'asset-sha'}}
        self.new = {'pid': 2, 'checks': self.checks}
        self.restored = {'pid': 3}
        self.mock = stack.enter_context(patch.multiple(
            manager, BASE=self.base, stage_boot_jar=DEFAULT,
            verify_release=DEFAULT, process=DEFAULT,
            same=DEFAULT, listeners=DEFAULT, boot_content=DEFAULT, fetch=DEFAULT,
            candidate=DEFAULT, stop=DEFAULT, start=DEFAULT, ready=DEFAULT,
            run_browser_verify=DEFAULT,
        ))
        manager.save(self.base / 'main.json', self.old)
        self.confirm_selection()
        self.mock['stage_boot_jar'].return_value = self.new_release
        self.mock['verify_release'].return_value = {'kind': manager.BOOT_KIND}
        self.mock['same'].side_effect = lambda _, record: record['pid'] == 1
        self.mock['listeners'].return_value = [1]
        self.mock['boot_content'].side_effect = ['old', 'new']
        self.mock['fetch'].return_value = (200, b'{"status":"UP"}')
        self.mock['start'].return_value = self.new
        self.mock['ready'].side_effect = lambda runtime, **_: runtime

    def confirm_selection(self):
        manager.save(self.base / 'current.json', self.selection)

    def promote(self):
        return manager.promote(boot_jar='tested.jar', expected='sha', build_started_at=self.build_time)

    def test_boot_promotion_honors_manual_stop_before_candidate(self):
        with patch.object(manager, 'manual_stop_active', return_value=True):
            self.assertEqual(self.promote(), manager.manual_stop_response())
        self.mock['stage_boot_jar'].assert_not_called()
        self.mock['stop'].assert_not_called()

    def test_manual_stop_latched_during_candidate_keeps_incumbent(self):
        with patch.object(manager, 'manual_stop_active', side_effect=[False, True]):
            self.assertEqual(self.promote(), manager.manual_stop_response())
        self.mock['candidate'].assert_called_once()
        self.mock['stop'].assert_not_called()
        self.assertEqual(manager.read(self.base / 'current.json'), self.selection)

    def test_stale_build_refused_before_stage(self):
        self.selection['vibeBuildStartedAt'] = '2026-11-24T12:11:00+00:00'
        self.confirm_selection()
        with self.assertRaisesRegex(RuntimeError, 'stale-verified-main-build'):
            self.promote()
        self.mock['stage_boot_jar'].assert_not_called()
        self.mock['stop'].assert_not_called()

    def test_foreign_listener_refused_before_stage(self):
        self.mock['listeners'].return_value = [77]
        with self.assertRaisesRegex(RuntimeError, 'main-listener-ownership-unproven'):
            self.promote()
        self.mock['stage_boot_jar'].assert_not_called()
        self.mock['stop'].assert_not_called()

    def test_candidate_failure_keeps_main(self):
        self.mock['candidate'].side_effect = RuntimeError('candidate-failed')
        with self.assertRaisesRegex(RuntimeError, 'candidate-failed'):
            self.promote()
        self.mock['candidate'].assert_called_once_with(self.new_release, prove_chat=True)
        self.mock['stop'].assert_not_called()
        self.assertEqual(manager.read(self.base / 'current.json'), self.selection)

    def test_foreign_management_listener_appearing_during_preflight_keeps_main(self):
        self.mock['listeners'].side_effect = ([1], [1], [], [1], [70])
        with self.assertRaisesRegex(RuntimeError, 'main-listener-ownership-unproven'):
            self.promote()
        self.mock['candidate'].assert_called_once()
        self.mock['stop'].assert_not_called()

    def test_ensure_repairs_stale_pid_for_live_committed_release(self):
        self.selection['pid'] = 99
        self.confirm_selection()
        self.assertEqual(manager.ensure(), {'running': True, 'pid': 1})
        self.assertEqual(manager.read(self.base / 'current.json')['pid'], 1)
        self.mock['stop'].assert_not_called()

    def test_main_preflight_rejects_foreign_management_listener(self):
        self.mock['listeners'].side_effect = ([1], [77], [1])
        evidence = manager.main_preflight()
        self.assertEqual(evidence['verdict'], 'foreign')
        self.assertEqual(evidence['owners']['18181'], [77])
        self.mock['stop'].assert_not_called()

    def test_main_preflight_reports_a_free_triplet(self):
        self.mock['listeners'].return_value = []
        self.assertEqual(manager.main_preflight()['verdict'], 'free')
        self.mock['start'].assert_not_called()

    def test_rollback_recovers_after_restarted_pid_was_recorded(self):
        restored = {**self.old, 'pid': 3}
        manager.save(self.base / 'main.json', restored)
        manager.save(self.base / 'transaction.json', {
            'phase': 'restoring-previous', 'previousSelection': self.selection,
        })
        self.mock['same'].side_effect = lambda _, record: record['pid'] == 3
        self.mock['listeners'].side_effect = ([], [], [], [3], [3], [])
        self.assertEqual(manager.ensure(), {'recovered': True, 'pid': 3})
        self.assertEqual(manager.read(self.base / 'transaction.json')['phase'], 'rolled-back')
        self.assertEqual(manager.read(self.base / 'current.json')['pid'], 3)
        self.mock['start'].assert_not_called()
        self.mock['stop'].assert_not_called()

    def test_rollback_access_boundary_falls_back_to_local_startup_only(self):
        self.mock['start'].return_value = self.restored
        self.mock['ready'].side_effect = (RuntimeError('http-access-boundary-403'),
                                          {**self.restored, 'restoredLocally': True})
        restored = manager.restore_previous(self.selection, self.old_release)
        self.assertTrue(restored['restoredLocally'])
        self.assertEqual(self.mock['ready'].call_count, 2)
        self.mock['ready'].assert_called_with(self.restored, startup_only=True)
        self.assertTrue(manager.read(self.base / 'last-result.json')['startupOnly'])

    def test_coordinator_ancestry_rejects_a_reused_parent_pid(self):
        child = manager.os.getpid()
        redirector = child + 1
        coordinator = child + 2
        rows = {
            child: {'ProcessId': child, 'ParentProcessId': redirector, 'created':'2026-11-27T01:00:02Z'},
            redirector: {'ProcessId': redirector, 'ParentProcessId': coordinator, 'created':'2026-11-27T01:00:01Z'},
            coordinator: {'ProcessId': coordinator, 'created':'2026-11-27T01:00:00Z'},
        }
        self.mock['process'].side_effect = rows.get
        self.assertTrue(manager.coordinator_is_ancestor(coordinator))
        rows[coordinator]['created'] = '2026-11-27T01:00:03Z'
        self.assertFalse(manager.coordinator_is_ancestor(coordinator))

    def test_equivalent_rebuild_keeps_pid_and_advances_build_watermark(self):
        self.mock['boot_content'].side_effect = ['same', 'same']
        self.mock['ready'].side_effect = None
        self.mock['ready'].return_value = {**self.old, 'checks': self.checks}
        result = self.promote()
        self.assertTrue(result['unchanged'])
        self.assertEqual(result['pid'], 1)
        self.mock['candidate'].assert_not_called()
        self.mock['stop'].assert_not_called()
        self.assertEqual(manager.read(self.base / 'current.json')['vibeBuildStartedAt'], self.build_time)

    def test_changed_build_restarts_and_commits_after_readiness(self):
        result = self.promote()
        self.assertTrue(result['promoted'])
        self.assertEqual((result['port'], result['publicChatAssetSha256']), (18180, 'asset-sha'))
        self.mock['stop'].assert_called_once_with(self.old)
        self.mock['ready'].assert_called_once_with(self.new, prove_chat=True)
        committed = manager.read(self.base / 'current.json')
        self.assertEqual((committed['pid'], committed['vibeBuildStartedAt']), (2, self.build_time))

    def test_failed_main_chat_probe_restores_previous_release(self):
        def start(role, release, **_):
            if release == self.new_release:
                manager.save(self.base / 'main.json', self.new)
                return self.new
            return self.restored

        self.mock['start'].side_effect = start
        self.mock['same'].side_effect = (True, True, False, True)
        self.mock['ready'].side_effect = (RuntimeError('public-chat-readiness-failed'), self.restored)
        with self.assertRaisesRegex(RuntimeError, 'public-chat-readiness-failed'):
            self.promote()
        self.assertEqual([call.args[0]['pid'] for call in self.mock['stop'].call_args_list], [1, 2])
        self.assertEqual(self.mock['start'].call_args.args, ('main', self.old_release))
        committed = manager.read(self.base / 'current.json')
        self.assertEqual((committed['pid'], committed['release']), (3, str(self.old_release)))
        self.assertNotIn('vibeBuildStartedAt', committed)

    def test_browser_verify_receipt_attached_to_promoted_main(self):
        receipt = {'verdict': 'PASS', 'exitCode': 0, 'url': 'https://abandonwareai.kro.kr/chat'}
        self.mock['run_browser_verify'].return_value = receipt
        result = self.promote_browser()
        self.assertTrue(result['promoted'])
        self.assertEqual(result['browserVerify'], receipt)
        selection = manager.read(self.base / 'current.json')
        self.assertEqual(selection['promotionProof'], {'browserVerify': receipt, 'artifactMatch': 'same-jar'})
        self.mock['run_browser_verify'].assert_called_once_with(self.new, self.new_release)

    def test_browser_verify_omitted_keeps_result_unchanged(self):
        result = self.promote()
        self.assertNotIn('browserVerify', result)
        self.mock['run_browser_verify'].assert_not_called()

    def test_browser_verify_receipt_attached_to_unchanged_main(self):
        receipt = {'verdict': 'PASS', 'exitCode': 0}
        self.mock['boot_content'].side_effect = ['same', 'same']
        self.mock['ready'].side_effect = None
        self.mock['ready'].return_value = {**self.old, 'role': 'main', 'checks': self.checks}
        self.mock['run_browser_verify'].return_value = receipt
        result = self.promote_browser()
        self.assertTrue(result['unchanged'])
        self.assertEqual(result['browserVerify'], receipt)
        selection = manager.read(self.base / 'current.json')
        self.assertEqual(selection['promotionProof'], {'browserVerify': receipt, 'artifactMatch': 'equivalent-content'})
        self.mock['run_browser_verify'].assert_called_once_with(
            self.mock['ready'].return_value, self.old_release)

    def test_failed_browser_verify_on_new_main_rolls_back(self):
        def start(role, release, **_):
            if release == self.new_release:
                manager.save(self.base / 'main.json', self.new)
                return self.new
            return self.restored

        self.mock['start'].side_effect = start
        self.mock['same'].side_effect = (True, True, False, True)
        self.mock['ready'].side_effect = (self.new, self.restored)
        self.mock['run_browser_verify'].side_effect = RuntimeError('browser-verify-failed')
        with self.assertRaisesRegex(RuntimeError, 'browser-verify-failed'):
            self.promote_browser()
        self.assertEqual([call.args[0]['pid'] for call in self.mock['stop'].call_args_list], [1, 2])
        self.assertEqual(self.mock['start'].call_args.args, ('main', self.old_release))
        committed = manager.read(self.base / 'current.json')
        self.assertEqual((committed['pid'], committed['release']), (3, str(self.old_release)))
        self.assertNotIn('vibeBuildStartedAt', committed)

    def test_mismatched_public_jar_rolls_back_before_commit(self):
        def start(role, release, **_):
            if release == self.new_release:
                manager.save(self.base / 'main.json', self.new)
                return self.new
            return self.restored

        self.mock['start'].side_effect = start
        self.mock['same'].side_effect = (True, True, False, True)
        self.mock['ready'].side_effect = (self.new, self.restored)
        self.mock['run_browser_verify'].return_value = {'verdict': 'PASS', 'jarSha256': 'b' * 64}
        self.mock['verify_release'].return_value['jarSha256'] = 'a' * 64
        with self.assertRaisesRegex(RuntimeError, 'public-promotion-jar-mismatch'):
            manager.promote(boot_jar='tested.jar', expected='a' * 64, build_started_at=self.build_time,
                            browser_verify=True, require_exact_jar=True)
        self.assertEqual(manager.read(self.base / 'current.json')['release'], str(self.old_release))
        self.assertEqual(manager.read(self.base / 'transaction.json')['phase'], 'rolled-back')

    def promote_browser(self):
        return manager.promote(boot_jar='tested.jar', expected='sha',
                               build_started_at=self.build_time, browser_verify=True)


class BrowserVerifyHookTest(unittest.TestCase):
    receipt = {'verdict': 'PASS', 'exitCode': 0, 'out': 'var/chat-browser-verify/x.json',
               'consoleErrors': 0, 'assetFailures': 0, 'fresh': True}

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.base = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(manager, BASE=self.base))
        self.release = self.base / 'boot-rel'
        self.release.mkdir()
        manager.save(self.release / 'manifest.json', {'kind': manager.BOOT_KIND})
        with ZipFile(self.release / 'app.jar', 'w') as archive:
            archive.writestr('BOOT-INF/classes/git.properties', 'awx.build.id=fixture-build-id\n')
        self.info = stack.enter_context(patch.object(manager, 'fetch', return_value=(
            200, b'{"awx":{"buildId":"fixture-build-id"}}')))
        self.record = {'pid': 7, 'role': 'candidate', 'port': 19950,
                       'release': str(self.release), 'ready': True}
        self.run = stack.enter_context(patch.object(manager.subprocess, 'run'))

    def completed(self, payload, code=0):
        return CompletedProcess([], code, stdout=json.dumps(payload))

    def command(self):
        return self.run.call_args.args[0]

    def test_candidate_verify_targets_loopback_with_packaged_jar(self):
        self.run.return_value = self.completed(self.receipt)
        receipt = manager.run_browser_verify(self.record, self.release)
        self.assertEqual(receipt['verdict'], 'PASS')
        args = self.command()
        self.assertEqual(args[args.index('--url') + 1], 'http://127.0.0.1:19950/chat')
        self.assertEqual(args[args.index('--boot-jar') + 1], str(self.release / 'app.jar'))
        self.assertEqual(args[args.index('--expected-build-id') + 1], 'fixture-build-id')
        self.assertEqual(receipt['jarSha256'], manager.digest(self.release / 'app.jar'))
        out = args[args.index('--out') + 1]
        self.assertTrue(out.endswith('.json'))
        self.assertIn('chat-browser-verify', out)
        self.assertEqual(self.record['browserVerify']['verdict'], 'PASS')
        saved = manager.read(self.base / 'candidate.json')
        self.assertEqual(saved['browserVerify']['verdict'], 'PASS')

    def test_main_verify_targets_public_chat(self):
        self.run.return_value = self.completed(self.receipt)
        record = {**self.record, 'role': 'main', 'port': 18180}
        manager.run_browser_verify(record, self.release)
        self.assertEqual(self.command()[self.command().index('--url') + 1],
                         'https://abandonwareai.kro.kr/chat')
        self.assertEqual(manager.read(self.base / 'main.json')['browserVerify']['verdict'], 'PASS')

    def test_main_trace_gate_requires_three_live_answers_and_mobile_history(self):
        model = 'chatgpt-oauth:test-model'
        record = {**self.record, 'role': 'main', 'port': 18180}
        live = {'status': 'PASS', 'sent': 3, 'restoredAtMobileWidth': 3, 'observedModels': [model] * 3}
        original_save = manager.save
        self.enterContext(patch.object(manager, 'ROOT', self.base))

        def report(args, **kwargs):
            original_save(Path(args[args.index('--out') + 1]), {'executionTrace': {'live': live}})
            return self.completed(self.receipt)

        self.run.side_effect = report
        receipt = manager.run_browser_verify(record, self.release, trace_live_model=model)
        self.assertIn(model, self.command())
        self.assertEqual(receipt['liveTrace'], {'status': 'PASS', 'sent': 3, 'restoredAtMobileWidth': 3})
        live = {**live, 'restoredAtMobileWidth': 2}
        with self.assertRaisesRegex(RuntimeError, 'browser-live-trace-proof-missing'):
            manager.run_browser_verify(record, self.release, trace_live_model=model)

    def test_browser_http_boundary_is_preserved_for_local_only_rollback(self):
        record = {**self.record, 'role': 'main', 'port': 18180}
        self.enterContext(patch.object(manager, 'ROOT', self.base))

        def denied(args, **kwargs):
            manager.save(Path(args[args.index('--out') + 1]), {
                'executionTrace': {'live': {'sent': 1, 'wire': [{'http': 429}]}}
            })
            return self.completed({**self.receipt, 'verdict': 'FAIL'}, code=3)

        self.run.side_effect = denied
        with self.assertRaisesRegex(RuntimeError, 'http-access-boundary-429'):
            manager.run_browser_verify(record, self.release, trace_live_model='chatgpt-oauth:limited')
        self.assertEqual(manager.read(self.base / 'access-boundary.json')['code'], 429)

    def test_wrong_local_build_id_blocks_public_verification(self):
        self.info.return_value = (200, b'{"awx":{"buildId":"stale-build-id"}}')
        with self.assertRaisesRegex(RuntimeError, 'actuator-build-id-mismatch'):
            manager.run_browser_verify(self.record, self.release)
        self.run.assert_not_called()

    def test_proven_asset_sha_is_used_when_no_boot_jar(self):
        self.run.return_value = self.completed(self.receipt)
        record = {**self.record, 'release': None,
                  'checks': {'assetHashes': {'/js/chat.js': 'a' * 64}}}
        manager.run_browser_verify(record, None)
        args = self.command()
        self.assertEqual(args[args.index('--expected-js-sha') + 1], 'a' * 64)
        self.assertNotIn('--boot-jar', args)

    def test_failed_verdict_is_fail_closed_but_receipt_kept(self):
        self.run.return_value = self.completed({**self.receipt, 'verdict': 'FAIL', 'exitCode': 3}, code=3)
        with self.assertRaisesRegex(RuntimeError, 'browser-verify-failed'):
            manager.run_browser_verify(self.record, self.release)
        self.assertEqual(self.record['browserVerify']['verdict'], 'FAIL')
        self.assertEqual(manager.read(self.base / 'candidate.json')['browserVerify']['exitCode'], 3)

    def test_unparseable_node_output_is_fail_closed(self):
        self.run.return_value = CompletedProcess([], 2, stdout='usage_error: missing_--url')
        with self.assertRaisesRegex(RuntimeError, 'browser-verify-failed'):
            manager.run_browser_verify(self.record, self.release)
        self.assertEqual(self.record['browserVerify']['verdict'], 'ERROR')

    def test_verify_runs_after_readiness_before_candidate_stop(self):
        calls = []
        with patch.multiple(manager,
                            start=DEFAULT, ready=DEFAULT, stop=DEFAULT) as mocks, \
                patch.object(manager, 'run_browser_verify',
                             side_effect=lambda r, d: calls.append('verify') or self.receipt):
            mocks['start'].return_value = self.record
            mocks['ready'].side_effect = lambda runtime, **_: runtime
            mocks['stop'].side_effect = lambda runtime: calls.append('stop')
            result = manager.candidate(self.release, browser_verify=True)
        self.assertEqual(calls, ['verify', 'stop'])
        self.assertEqual(result['browserVerify'], self.receipt)

    def test_candidate_default_skips_browser_verify(self):
        with patch.multiple(manager,
                            start=DEFAULT, ready=DEFAULT, stop=DEFAULT) as mocks, \
                patch.object(manager, 'run_browser_verify') as verify:
            mocks['start'].return_value = self.record
            mocks['ready'].side_effect = lambda runtime, **_: runtime
            result = manager.candidate(self.release)
        verify.assert_not_called()
        self.assertNotIn('browserVerify', result)

    def test_verify_browser_action_requires_live_record(self):
        record = {**self.record, 'role': 'main', 'port': 18180}
        manager.save(self.base / 'main.json', record)
        with patch.multiple(manager, process=DEFAULT, same=DEFAULT) as mocks, \
                patch.object(manager, 'run_browser_verify', return_value=self.receipt) as verify:
            mocks['same'].return_value = False
            with self.assertRaisesRegex(RuntimeError, 'runtime-identity-not-live'):
                manager.verify_browser('main')
            verify.assert_not_called()
            mocks['same'].return_value = True
            result = manager.verify_browser('main')
        self.assertEqual(result['browserVerify'], self.receipt)
        verify.assert_called_once_with(record, self.release)

    def test_verify_browser_action_without_record_fails(self):
        with self.assertRaisesRegex(RuntimeError, 'no-recorded-main-runtime'):
            manager.verify_browser('main')


class ChatAssetProofTest(unittest.TestCase):
    def test_candidate_access_boundary_cannot_latch_main_recovery(self):
        with TemporaryDirectory() as tmp, patch.object(manager, 'BASE', Path(tmp)):
            boundary = HTTPError('http://127.0.0.1:19950/chat', 403, 'forbidden', {}, None)
            with patch.object(manager.urllib.request, 'urlopen', side_effect=boundary):
                with self.assertRaisesRegex(RuntimeError, 'http-access-boundary-403'):
                    manager.fetch(19951, '/actuator/info')
            with patch.object(manager.urllib.request, 'build_opener') as opener:
                opener.return_value.open.side_effect = boundary
                with self.assertRaisesRegex(RuntimeError, 'http-access-boundary-403'):
                    manager.fetch_chat('/chat', 19950)
            self.assertEqual(manager.read(Path(tmp) / 'candidate-access-boundary.json')['code'], 403)
            self.assertFalse((Path(tmp) / 'access-boundary.json').exists())

    script_url = '/js/chat.js?v=release-2'
    content = b'chat asset'

    def setUp(self):
        self.release = Path(self.enterContext(TemporaryDirectory()))
        with ZipFile(self.release / 'app.jar', 'w') as jar:
            jar.writestr('BOOT-INF/classes/templates/chat-ui.html', self.page(self.script_url))
            jar.writestr('BOOT-INF/classes/static/js/chat.js', self.content)

    def page(self, script_url):
        return f'<script defer src="{script_url}"></script><form id="chatForm"></form>'.encode()

    def test_served_chat_asset_must_match_candidate_jar(self):
        with patch.object(manager, 'fetch_chat', return_value=(200, self.content)) as fetch:
            actual = manager.prove_chat_asset(19950, self.release, self.page(self.script_url))
            self.assertEqual(actual, hashlib.sha256(self.content).hexdigest())
            fetch.assert_called_once_with(self.script_url, 19950)

    def test_public_page_with_stale_script_url_fails_before_asset_fetch(self):
        with patch.object(manager, 'fetch_chat', return_value=(200, self.content)) as fetch:
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-url-mismatch'):
                manager.prove_chat_asset(None, self.release, self.page('/js/chat.js?v=release-1'))
            fetch.assert_not_called()

    def test_public_versioned_asset_with_stale_bytes_fails(self):
        with patch.object(manager, 'fetch_chat', return_value=(200, b'wrong asset')) as fetch:
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-hash-mismatch'):
                manager.prove_chat_asset(None, self.release, self.page(self.script_url))
            fetch.assert_called_once_with(self.script_url, None)

    def test_chat_probe_does_not_follow_redirect(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response(302 if self.path == '/chat' else 200)
                self.send_header('Location', '/wrong-runtime')
                self.end_headers()

            def log_message(self, *args):
                pass

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            listener = Thread(target=server.serve_forever)
            listener.start()
            try:
                self.assertEqual(manager.fetch_chat('/chat', server.server_port), (302, b''))
                self.assertEqual(paths, ['/chat'])
            finally:
                server.shutdown()
                listener.join()


class ChatAssetGateTest(unittest.TestCase):
    chat_url = '/js/chat.js?v=release-2'
    guest_url = '/demo/nova/banner.js'
    assets = {
        '/css/chat-style.css?v=chat-style-1': b'fresh main stylesheet',
        '/css/chat-trace.css?v=trace-1': b'fresh trace stylesheet',
        '/js/fetch-wrapper.js': b'wrapper bytes',
        '/js/chat.js?v=release-2': b'fresh chat js bytes',
        '/assets/interview/interview-core.js?v=interview-1': b'interview bytes',
        guest_url: b'banner bytes',
    }

    def setUp(self):
        self.release = Path(self.enterContext(TemporaryDirectory()))
        with ZipFile(self.release / 'app.jar', 'w') as jar:
            jar.writestr('BOOT-INF/classes/templates/chat-ui.html', self.page())
            for url, body in self.assets.items():
                jar.writestr('BOOT-INF/classes/static' + url.partition('?')[0], body)

    def page(self, refs=None, external='https://cdn.example.net/ext.css?v=9'):
        tags = []
        for ref in self.assets if refs is None else refs:
            if '.css' in ref:
                tags.append(f'<link rel="stylesheet" href="{ref}">')
            else:
                tags.append(f'<script defer src="{ref}"></script>')
        tags.append(f'<link rel="stylesheet" href="{external}">')
        tags.append('<a href="/demo/nova">demo</a><form id="chatForm"></form>')
        return ''.join(tags).encode()

    def serving(self, stale=None):
        responses = dict(self.assets)
        if stale:
            responses[stale] = b'stale served bytes'

        def fetch(url, port):
            self.fetches.append(url)
            return 200, responses[url]

        self.fetches = []
        return patch.object(manager, 'fetch_chat', side_effect=fetch)

    def test_packaged_assets_verified_once_in_template_order(self):
        with self.serving():
            actual = manager.prove_chat_asset(19950, self.release, self.page())
        self.assertEqual(actual, hashlib.sha256(self.assets[self.chat_url]).hexdigest())
        self.assertEqual(self.fetches, list(self.assets))

    def test_stale_packaged_stylesheet_rejected_with_fresh_chat_js(self):
        stale = '/css/chat-trace.css?v=trace-1'
        with self.serving(stale=stale):
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-hash-mismatch'):
                manager.prove_chat_asset(None, self.release, self.page())
        self.assertEqual(self.fetches, ['/css/chat-style.css?v=chat-style-1', stale])

    def test_served_page_with_stale_html_version_fails_before_asset_fetch(self):
        page = self.page().replace(b'?v=trace-1', b'?v=trace-0')
        with patch.object(manager, 'fetch_chat', return_value=(200, b'')) as fetch:
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-url-mismatch'):
                manager.prove_chat_asset(None, self.release, page)
            fetch.assert_not_called()

    def test_served_page_dropping_packaged_reference_fails_before_asset_fetch(self):
        page = self.page(refs=[ref for ref in self.assets if not ref.startswith('/css/chat-style.css?')])
        with patch.object(manager, 'fetch_chat', return_value=(200, b'')) as fetch:
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-url-mismatch'):
                manager.prove_chat_asset(19950, self.release, page)
            fetch.assert_not_called()

    def test_disabled_guest_banner_may_be_omitted(self):
        refs = [ref for ref in self.assets if ref != self.guest_url]
        with self.serving():
            actual = manager.prove_chat_asset(None, self.release, self.page(refs))
        self.assertEqual(actual, hashlib.sha256(self.assets[self.chat_url]).hexdigest())
        self.assertEqual(self.fetches, refs)

    def test_enabled_guest_banner_must_match_packaged_bytes(self):
        with self.serving(stale=self.guest_url):
            with self.assertRaisesRegex(RuntimeError, 'chat-asset-hash-mismatch'):
                manager.prove_chat_asset(None, self.release, self.page())
        self.assertIn(self.guest_url, self.fetches)

    def test_external_stylesheet_drift_is_never_fetched_or_compared(self):
        with self.serving():
            actual = manager.prove_chat_asset(None, self.release,
                                              self.page(external='https://cdn.other.net/ext.css?v=1'))
        self.assertEqual(actual, hashlib.sha256(self.assets[self.chat_url]).hexdigest())
        self.assertEqual(self.fetches, list(self.assets))

    def test_missing_required_archive_member_fails_before_asset_fetch(self):
        release = Path(self.enterContext(TemporaryDirectory()))
        refs = list(self.assets) + ['/css/missing.css']
        with ZipFile(release / 'app.jar', 'w') as jar:
            jar.writestr('BOOT-INF/classes/templates/chat-ui.html', self.page(refs))
            for url, body in self.assets.items():
                jar.writestr('BOOT-INF/classes/static' + url.partition('?')[0], body)
        with patch.object(manager, 'fetch_chat', return_value=(200, b'')) as fetch:
            with self.assertRaisesRegex(RuntimeError, 'required-chat-asset-invalid'):
                manager.prove_chat_asset(None, release, self.page(refs))
            fetch.assert_not_called()


class ManagedDescendantAndRecordTest(unittest.TestCase):
    def test_launch_record_attaches_pid_start_and_release_jar_sha(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            run_dir = base / 'run-1'
            run_dir.mkdir(parents=True)
            argfile = run_dir / 'java.args'
            argfile.write_text('-Dfoo=bar\n', encoding='utf-8')
            manager.save(run_dir / 'process-meta.json', {'pid': 555, 'pidStart': 134000000000000000})
            release = base / 'releases' / 'boot-abc'
            release.mkdir(parents=True)
            jar_sha = 'c' * 64
            manager.save(release / 'manifest.json', {'kind': manager.BOOT_KIND, 'jarSha256': jar_sha})
            rec = manager.launch_record(
                'dev', run_dir, base, release, {'args': []},
                intent={'argHash': 'h', 'started': '2026-12-05T00:00:00Z'},
                receipt={'pid': 555, 'commandLine': 'java @java.args'},
            )
            self.assertEqual(rec['pidStart'], 134000000000000000)
            self.assertEqual(rec['jarSha256'], jar_sha)
            self.assertEqual(rec['releaseId'], 'boot-abc')

    def test_stop_cleans_verified_descendants_after_root_exit(self):
        desc = [{'pid': 9001, 'name': 'node.exe', 'startTicks': 12345}]
        rec = {'pid': 8000, 'port': None, 'commandLine': 'java'}
        with patch.object(manager, '_capture_descendants', return_value=desc), \
                patch.object(manager, 'terminate_owned_process') as term_root, \
                patch.object(manager, 'same', return_value=True), \
                patch.object(manager, 'process', side_effect=[{'ProcessId': 8000}, None]), \
                patch.object(manager, '_terminate_verified_descendants') as term_desc:
            manager.stop(rec, graceful=False)
        term_root.assert_called_once_with(rec, descendants=desc)
        term_desc.assert_called_once_with(desc)

    def test_stop_fails_when_descendant_cleanup_times_out_and_stop_main_cleans_descendants(self):
        desc = [{'pid': 9001, 'name': 'node.exe', 'startTicks': 12345}]
        rec = {'pid': 8000, 'port': None, 'commandLine': 'java'}
        with patch.object(manager, '_capture_descendants', return_value=desc), \
                patch.object(manager, 'terminate_owned_process'), \
                patch.object(manager, 'same', return_value=True), \
                patch.object(manager, 'process', side_effect=[{'ProcessId': 8000}, None]), \
                patch.object(manager, '_terminate_verified_descendants',
                             return_value=[{'pid': 9001, 'result': 'timeout'}]):
            with self.assertRaises(RuntimeError) as ctx:
                manager.stop(rec, graceful=False)
            self.assertEqual(str(ctx.exception), 'owned-descendant-stop-timeout')

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            manager.save(base / 'main.json', {'pid': 8000, 'commandLine': 'java'})
            with patch.object(manager, 'BASE', base), \
                    patch.object(manager, 'main_port_owners', side_effect=[{18180: [8000]}, {18180: []}]), \
                    patch.object(manager, 'process', side_effect=[{'ProcessId': 8000}, None]), \
                    patch.object(manager, 'same', return_value=True), \
                    patch.object(manager, '_capture_descendants', return_value=desc) as cap_desc, \
                    patch.object(manager, 'private_console'), \
                    patch.object(manager, '_terminate_verified_descendants',
                                 return_value=[{'pid': 9001, 'result': 'terminated'}]) as term_desc:
                res = manager.stop_main(dry_run=False)
            self.assertTrue(res['stopped'])
            cap_desc.assert_called_once()
            term_desc.assert_called_once_with(desc)

    def test_win32_terminate_verified_refuses_pid_reuse_and_protects_caddy(self):
        import os, subprocess, sys
        if os.name != 'nt':
            self.skipTest('Windows handle termination test')
        proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        try:
            ticks = manager._win32_start_ticks(proc.pid)
            self.assertIsNotNone(ticks)
            self.assertEqual(manager._win32_terminate_verified(proc.pid, expected_ticks=ticks + 1), 'pid-reused')
            self.assertIsNone(proc.poll())
            res = manager._terminate_verified_descendants([
                {'pid': proc.pid, 'name': 'caddy.exe', 'startTicks': ticks},
            ])
            self.assertEqual(res, [{'pid': proc.pid, 'result': 'protected-image'}])
            self.assertIsNone(proc.poll())
            self.assertEqual(manager._win32_terminate_verified(proc.pid, expected_ticks=ticks), 'terminated')
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


class RetryDescendantCleanupTest(unittest.TestCase):
    def test_stop_dev_retry_after_root_exit_and_descendant_timeout_fails_then_cleans_up(self):
        desc = [{'pid': 9101, 'name': 'node.exe', 'startTicks': 44444}]
        rec = {
            'pid': 5100,
            'role': 'dev',
            'port': 18190,
            'runId': 'dev-retry-1',
            'created': '2026-12-05T00:00:00Z',
            'commandLine': 'java',
        }
        root_alive = {'value': True}
        live_proc = {'pid': 5100, 'created': '2026-12-05T00:00:00Z', 'commandLine': 'java'}
        try:
            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                state = base / 'dev.json'
                manager.save(state, rec)
                term_seq = [
                    [{'pid': 9101, 'result': 'timeout'}],
                    [{'pid': 9101, 'result': 'timeout'}],
                    [{'pid': 9101, 'result': 'terminated'}],
                ]

                def kill_root(*_args, **_kwargs):
                    root_alive['value'] = False
                    return {'forced': False}

                with patch.object(manager, 'BASE', base), \
                        patch.object(manager, 'process', side_effect=lambda pid: live_proc if root_alive['value'] else None), \
                        patch.object(manager, 'same', side_effect=lambda p, r: bool(p)), \
                        patch.object(manager, 'private_console'), \
                        patch.object(manager, 'dev_port_owners', return_value={18190: [], 18191: [], 18192: []}), \
                        patch.object(manager, '_capture_descendants', return_value=desc), \
                        patch.object(manager, 'terminate_owned_process', side_effect=kill_root), \
                        patch.object(manager, '_terminate_verified_descendants',
                                     side_effect=lambda ds: term_seq.pop(0)):
                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_dev()
                    self.assertFalse(root_alive['value'])
                    self.assertEqual(manager.read(state).get('pendingDescendants'), desc)

                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_dev()

                    out = manager.stop_dev()
                    self.assertTrue(out['stopped'])
                    self.assertFalse(out['alreadyStopped'])
                    self.assertTrue(out['cleanedPendingDescendants'])
                    self.assertNotIn('pendingDescendants', manager.read(state))

                    idle = manager.stop_dev()
                    self.assertTrue(idle['alreadyStopped'])
        finally:
            manager._PENDING_DESCENDANTS_MEM.clear()

    def test_stop_main_retry_after_root_exit_and_descendant_timeout_fails_then_cleans_up(self):
        desc = [{'pid': 9202, 'name': 'node.exe', 'startTicks': 55555}]
        rec = {
            'pid': 5200,
            'role': 'main',
            'port': 18180,
            'runId': 'main-retry-1',
            'created': '2026-12-05T00:00:00Z',
            'commandLine': 'java',
            'ready': True,
        }
        root_alive = {'value': True}
        live_proc = {'pid': 5200, 'created': '2026-12-05T00:00:00Z', 'commandLine': 'java'}
        try:
            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                state = base / 'main.json'
                manager.save(state, rec)
                term_seq = [
                    [{'pid': 9202, 'result': 'timeout'}],
                    [{'pid': 9202, 'result': 'timeout'}],
                    [{'pid': 9202, 'result': 'terminated'}],
                ]

                def kill_root(*_args, **_kwargs):
                    root_alive['value'] = False
                    return {'forced': False}

                with patch.object(manager, 'BASE', base), \
                        patch.object(manager, 'process', side_effect=lambda pid: live_proc if root_alive['value'] else None), \
                        patch.object(manager, 'same', side_effect=lambda p, r: bool(p)), \
                        patch.object(manager, 'private_console'), \
                        patch.object(manager, 'main_port_owners', return_value={18180: [], 18181: [], 18182: []}), \
                        patch.object(manager, '_capture_descendants', return_value=desc), \
                        patch.object(manager, 'terminate_owned_process', side_effect=kill_root), \
                        patch.object(manager, '_terminate_verified_descendants',
                                     side_effect=lambda ds: term_seq.pop(0)):
                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_main(dry_run=False)
                    self.assertFalse(root_alive['value'])
                    self.assertEqual(manager.read(state).get('pendingDescendants'), desc)

                    dry = manager.stop_main(dry_run=True)
                    self.assertFalse(dry['stopped'])
                    self.assertTrue(dry['wouldStop'])
                    self.assertEqual(dry['pendingDescendants'], 1)

                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_main(dry_run=False)

                    out = manager.stop_main(dry_run=False)
                    self.assertTrue(out['stopped'])
                    self.assertFalse(out['alreadyStopped'])
                    self.assertTrue(out['cleanedPendingDescendants'])
                    self.assertNotIn('pendingDescendants', manager.read(state))

                    idle = manager.stop_main(dry_run=False)
                    self.assertTrue(idle['alreadyStopped'])
        finally:
            manager._PENDING_DESCENDANTS_MEM.clear()

    def test_stop_main_force_fallback_descendant_timeout_persists_pending_and_cleans_on_retry(self):
        desc = [{'pid': 9303, 'name': 'node.exe', 'startTicks': 66666}]
        rec = {
            'pid': 5300,
            'role': 'main',
            'port': 18180,
            'runId': 'main-force-retry-1',
            'created': '2026-12-05T00:00:00Z',
            'commandLine': 'java',
            'ready': True,
        }
        root_alive = {'value': True}
        live_proc = {'pid': 5300, 'created': '2026-12-05T00:00:00Z', 'commandLine': 'java'}
        try:
            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                state = base / 'main.json'
                manager.save(state, rec)
                term_seq = [
                    [{'pid': 9303, 'result': 'timeout'}],
                    [{'pid': 9303, 'result': 'timeout'}],
                    [{'pid': 9303, 'result': 'terminated'}],
                ]

                def force_kill_with_real_desc_check(r, descendants=None):
                    root_alive['value'] = False
                    manager._ensure_descendants_stopped(descendants)

                with patch.object(manager, 'BASE', base), \
                        patch.object(manager, 'process', side_effect=lambda pid: live_proc if root_alive['value'] else None), \
                        patch.object(manager, 'same', side_effect=lambda p, r: bool(p)), \
                        patch.object(manager, 'private_console'), \
                        patch.object(manager, 'main_port_owners', return_value={18180: [], 18181: [], 18182: []}), \
                        patch.object(manager, '_capture_descendants', return_value=desc), \
                        patch.object(manager, 'terminate_owned_process', side_effect=force_kill_with_real_desc_check), \
                        patch.object(manager, '_terminate_verified_descendants',
                                     side_effect=lambda ds: term_seq.pop(0)):
                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_main(dry_run=False, grace_seconds=0)
                    self.assertFalse(root_alive['value'])
                    self.assertEqual(manager.read(state).get('pendingDescendants'), desc)

                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_main(dry_run=False)

                    out = manager.stop_main(dry_run=False)
                    self.assertTrue(out['stopped'])
                    self.assertFalse(out['alreadyStopped'])
                    self.assertTrue(out['cleanedPendingDescendants'])
                    self.assertNotIn('pendingDescendants', manager.read(state))
        finally:
            manager._PENDING_DESCENDANTS_MEM.clear()

    def test_descendant_cleanup_refuses_when_win32_image_lookup_fails(self):
        import ctypes, os
        if os.name != 'nt':
            self.skipTest('Windows FILETIME check test')
        fake_k = type('FakeKernel32', (), {})()
        called_term = []
        fake_k.OpenProcess = lambda *a: 123
        fake_k.GetProcessTimes = lambda *a: 1
        fake_k.WaitForSingleObject = lambda *a: 1
        fake_k.QueryFullProcessImageNameW = lambda *a: 0
        fake_k.TerminateProcess = lambda *a: called_term.append(a) or 1
        fake_k.CloseHandle = lambda *a: 1
        with patch.object(ctypes, 'WinDLL', return_value=fake_k):
            res = manager._terminate_verified_descendants(
                [{'pid': 77778, 'startTicks': 12345, 'name': 'node.exe'}],
            )
        self.assertEqual(res, [{'pid': 77778, 'result': 'identity-unproven'}])
        self.assertEqual(called_term, [])

    def test_stop_main_retains_identity_unproven_descendant_until_cleaned(self):
        desc = [{'pid': 9404, 'name': 'node.exe', 'startTicks': 88888}]
        rec = {
            'pid': 5400,
            'role': 'main',
            'port': 18180,
            'runId': 'main-unproven-1',
            'created': '2026-12-05T00:00:00Z',
            'commandLine': 'java',
            'ready': True,
        }
        root_alive = {'value': True}
        live_proc = {'pid': 5400, 'created': '2026-12-05T00:00:00Z', 'commandLine': 'java'}
        try:
            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                state = base / 'main.json'
                manager.save(state, rec)
                term_seq = [
                    [{'pid': 9404, 'result': 'identity-unproven'}],
                    [{'pid': 9404, 'result': 'terminated'}],
                ]

                def kill_root(*_args, **_kwargs):
                    root_alive['value'] = False
                    return {'forced': False}

                with patch.object(manager, 'BASE', base), \
                        patch.object(manager, 'process', side_effect=lambda pid: live_proc if root_alive['value'] else None), \
                        patch.object(manager, 'same', side_effect=lambda p, r: bool(p)), \
                        patch.object(manager, 'private_console'), \
                        patch.object(manager, 'main_port_owners', return_value={18180: [], 18181: [], 18182: []}), \
                        patch.object(manager, '_capture_descendants', return_value=desc), \
                        patch.object(manager, 'terminate_owned_process', side_effect=kill_root), \
                        patch.object(manager, '_terminate_verified_descendants',
                                     side_effect=lambda ds: term_seq.pop(0)):
                    with self.assertRaisesRegex(RuntimeError, 'owned-descendant-stop-timeout'):
                        manager.stop_main(dry_run=False)
                    self.assertEqual(manager.read(state).get('pendingDescendants'), desc)

                    out = manager.stop_main(dry_run=False)
                    self.assertTrue(out['stopped'])
                    self.assertTrue(out['cleanedPendingDescendants'])
                    self.assertNotIn('pendingDescendants', manager.read(state))
        finally:
            manager._PENDING_DESCENDANTS_MEM.clear()

    def test_openprocess_access_denied_fails_closed_while_err87_is_already_exited(self):
        import ctypes, os
        from unittest.mock import Mock
        if os.name != 'nt':
            self.skipTest('Windows OpenProcess error code test')
        child = [{'pid': 77780, 'name': 'node.exe', 'startTicks': 12345}]

        def run_with_err(err_code):
            fake_k = Mock()
            fake_k.OpenProcess.return_value = 0
            fake_k.GetLastError.return_value = err_code
            with patch.object(ctypes, 'WinDLL', return_value=fake_k):
                ctypes.set_last_error(0)
                return manager._terminate_verified_descendants(child)

        self.assertEqual(run_with_err(5), [{'pid': 77780, 'result': 'identity-unproven'}])
        self.assertEqual(run_with_err(87), [{'pid': 77780, 'result': 'already-exited'}])


if __name__ == '__main__':
    unittest.main()
