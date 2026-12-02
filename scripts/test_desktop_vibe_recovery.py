import os
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop_vibe_recovery as recovery


class RecoveryBudgetTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state_dir = Path(self.temp.name)

    def tick(self, mode='proxy'):
        return recovery.tick(mode, self.state_dir)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='TLS_READY')
    @patch.object(recovery, 'launch')
    def test_healthy_proxy_does_not_launch(self, launch, observe, boot):
        with patch.object(recovery, 'wake_main_once', return_value=False):
            self.assertEqual(self.tick()['status'], 'TLS_READY')
        launch.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='TLS_READY')
    @patch.object(recovery, 'launch')
    def test_recorded_start_is_reconciled_by_tls_ready_without_launch(self, launch, observe, boot):
        recovery.save(self.state_dir / 'proxy.json', 'proxy', 1000, 1, 'STARTED')
        with patch.object(recovery, 'wake_main_once', return_value=False) as wake:
            receipt = self.tick()
        self.assertEqual((receipt['status'], receipt['attempts']), ('TLS_READY', 0))
        launch.assert_not_called()
        wake.assert_called_once_with(self.state_dir, 1000)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', side_effect=['VACANT', 'TLS_READY'])
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    def test_tls_ready_after_started_marker_skips_a_second_proxy_launch(self, launch, observe, boot):
        with patch.object(recovery, 'wake_main_once', return_value=False) as wake:
            receipt = self.tick()
        self.assertEqual((receipt['status'], receipt['attempts']), ('TLS_READY', 0))
        launch.assert_not_called()
        wake.assert_called_once_with(self.state_dir, 1000)
        self.assertEqual(observe.call_count, 2)

    def valid_main_task_metadata(self, **changes):
        worker = recovery.ROOT / 'scripts' / 'desktop_vibe_recovery.py'
        metadata = {
            'currentUserSid': 'S-1-5-21-test',
            'userSid': 'S-1-5-21-test',
            'logonType': 'Interactive',
            'runLevel': 'Limited',
            'multipleInstances': 'IgnoreNew',
            'enabled': True,
            'actionCount': 1,
            'execute': r'C:\Python\pythonw.exe',
            'arguments': f'-B "{worker}" main',
            'workingDirectory': str(recovery.ROOT),
        }
        metadata.update(changes)
        return metadata

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='TLS_READY')
    @patch.object(recovery, 'launch')
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_first_tls_ready_transition_wakes_once_and_repeated_healthy_ticks_do_not(
            self, start, metadata, listener, proxy, launch, observe, boot):
        metadata.return_value = self.valid_main_task_metadata()
        self.assertEqual(self.tick()['status'], 'TLS_READY')
        launch.assert_not_called()
        start.assert_called_once_with()

        self.assertEqual(self.tick()['status'], 'TLS_READY')
        start.assert_called_once_with()
        launch.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_proxy_recovery_wakes_main_once_per_boot_after_tls_when_ports_vacant(
            self, start, metadata, listener, proxy, launch, observe, boot):
        metadata.return_value = self.valid_main_task_metadata()
        observe.return_value = 'PROXY_WAIT'
        with patch.object(recovery.time, 'monotonic', side_effect=[0, 31]):
            self.assertEqual(self.tick('main')['status'], 'WAIT')
        launch.assert_not_called()

        observe.return_value = 'VACANT'
        self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_called_once_with()

        observe.return_value = 'TLS_READY'
        self.assertEqual(self.tick()['status'], 'TLS_READY')
        start.assert_called_once_with()

        observe.return_value = 'VACANT'
        self.assertEqual(self.tick()['status'], 'RECOVERED')
        self.assertEqual(launch.call_count, 2)
        start.assert_called_once_with()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_partial_main_task_ownership_never_wakes(
            self, start, metadata, listener, proxy, launch, observe, boot):
        cases = (
            ('userSid', 'S-1-5-21-other'),
            ('logonType', 'S4U'),
            ('runLevel', 'Highest'),
            ('multipleInstances', 'Parallel'),
            ('enabled', False),
            ('actionCount', 2),
            ('arguments', r'-B "C:\other\desktop_vibe_recovery.py" main'),
        )
        for key, value in cases:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as isolated:
                metadata.return_value = self.valid_main_task_metadata(**{key: value})
                self.assertEqual(recovery.tick('proxy', Path(isolated))['status'], 'RECOVERED')
                start.assert_not_called()
                start.reset_mock()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_authorization_boundary_never_wakes_main(
            self, start, metadata, listener, proxy, launch, observe, boot):
        runtime = self.state_dir / 'runtime'
        runtime.mkdir()
        (runtime / 'access-boundary.json').write_text('{}', encoding='utf-8')
        metadata.return_value = self.valid_main_task_metadata()
        with patch.object(recovery, 'RUNTIME', runtime):
            self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_not_called()
        metadata.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_pending_main_launch_never_wakes_a_second_owner(
            self, start, metadata, listener, proxy, launch, observe, boot):
        runtime = self.state_dir / 'runtime'
        runtime.mkdir()
        (runtime / 'pending-main-launch.json').write_text('{}', encoding='utf-8')
        metadata.return_value = self.valid_main_task_metadata()
        with patch.object(recovery, 'RUNTIME', runtime):
            self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_not_called()
        metadata.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='VACANT')
    @patch.object(recovery, 'listener', return_value='VACANT')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_unverified_tls_recheck_never_wakes_main(
            self, start, metadata, listener, proxy, launch, observe, boot):
        metadata.return_value = self.valid_main_task_metadata()
        self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_not_called()
        metadata.assert_not_called()

    def test_original_manager_action_is_an_owned_main_task(self):
        manager = recovery.RUNTIME / 'manage.py'
        metadata = self.valid_main_task_metadata(
            execute=r'C:\Python\python.exe', arguments=f'-B "{manager}" ensure')
        self.assertTrue(recovery.owned_main_task(metadata))

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'vacant_in_listener_table', return_value=False)
    @patch.object(recovery, 'listener')
    @patch.object(recovery, 'main_task_metadata')
    @patch.object(recovery, 'start_main_task', return_value=True)
    def test_main_wake_requires_confirmed_vacancy_when_socket_probe_is_unknown(
            self, start, metadata, listener, vacant, proxy, launch, observe, boot):
        metadata.return_value = self.valid_main_task_metadata()
        listener.side_effect = ['VACANT', 'UNKNOWN', 'VACANT']
        self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_not_called()
        vacant.assert_called_once_with((18180, 18181, 18182))

        listener.side_effect = ['VACANT', 'UNKNOWN', 'VACANT']
        vacant.return_value = True
        self.assertEqual(self.tick()['status'], 'RECOVERED')
        start.assert_called_once_with()

    @patch.object(recovery, 'run_child', return_value=SimpleNamespace(returncode=0, stdout='START_REQUESTED\n'))
    def test_main_wake_uses_supported_start_scheduled_task_only(self, child):
        self.assertTrue(recovery.start_main_task())
        command = child.call_args.args[0][-1]
        self.assertIn('Start-ScheduledTask', command)
        self.assertIn('AWX-G2-Main-Recovery', command)
        self.assertNotIn('Register-ScheduledTask', command)
        self.assertNotIn('New-ScheduledTask', command)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', side_effect=['PROXY_WAIT', 'VACANT'])
    @patch.object(recovery, 'launch', return_value=('RECOVERED', None))
    @patch.object(recovery.time, 'sleep')
    def test_first_boot_waits_for_proxy_before_a_single_main_recovery(self, sleep, launch, observe, boot):
        self.assertEqual(self.tick('main')['status'], 'RECOVERED')
        launch.assert_called_once_with('main')
        sleep.assert_called_once()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='PROXY_WAIT')
    @patch.object(recovery, 'launch')
    def test_missing_proxy_keeps_retry_budget_and_does_not_repeat_boot_wait(self, launch, observe, boot):
        with patch.object(recovery.time, 'monotonic', side_effect=[0, 31]):
            first = self.tick('main')
        self.assertEqual((first['status'], first['attempts'], first['reason']), ('WAIT', 0, 'proxy-tls-not-ready'))
        self.assertEqual(self.tick('main')['status'], 'WAIT')
        self.assertEqual(observe.call_count, 2)
        launch.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='UNKNOWN')
    @patch.object(recovery, 'launch')
    def test_uncertain_probe_does_not_launch(self, launch, observe, boot):
        self.assertEqual(self.tick()['status'], 'UNKNOWN')
        launch.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='OCCUPIED_UNVERIFIED')
    @patch.object(recovery, 'launch')
    def test_occupied_proxy_is_never_replaced(self, launch, observe, boot):
        self.assertEqual(self.tick()['status'], 'OCCUPIED_UNVERIFIED')
        launch.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('FAIL', 'child-exit'))
    def test_failed_starts_are_capped_until_new_boot(self, launch, observe, boot):
        self.assertEqual(self.tick()['attempts'], 1)
        self.assertEqual(self.tick()['attempts'], 2)
        self.assertEqual(self.tick()['status'], 'RETRY_LIMIT')
        self.assertEqual(launch.call_count, 2)
        boot.return_value = 2000
        self.assertEqual(self.tick()['attempts'], 1)
        self.assertEqual(launch.call_count, 3)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('FAIL', 'child-exit'))
    def test_listener_clears_proxy_outage(self, launch, observe, boot):
        self.tick()
        self.tick()
        observe.return_value = 'TLS_READY'
        self.assertEqual(self.tick()['attempts'], 0)
        observe.return_value = 'VACANT'
        self.assertEqual(self.tick()['attempts'], 1)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('BLOCKED', 'http-access-boundary-requires-review'))
    def test_main_auth_boundary_is_not_retried(self, launch, observe, boot):
        self.assertEqual(self.tick('main')['status'], 'BLOCKED')
        observe.return_value = 'PROXY_WAIT'
        self.assertEqual(self.tick('main')['status'], 'BLOCKED')
        launch.assert_called_once_with('main')

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'launch', return_value=('RECOVERED_LOCAL_ONLY', 'http-access-boundary-requires-review'))
    def test_scheduled_worker_resumes_only_journal_bound_local_rollback(self, launch, boot):
        runtime = self.state_dir / 'runtime'
        runtime.mkdir()
        (runtime/'access-boundary.json').write_text('{}', encoding='utf-8')
        with patch.object(recovery, 'RUNTIME', runtime), patch.object(recovery, 'proxy_status') as proxy:
            self.assertEqual(self.tick('main')['status'], 'BLOCKED')
            launch.assert_not_called()
            (runtime/'transaction.json').write_text(
                '{"phase":"restoring-previous","startupOnly":true}', encoding='utf-8')
            self.assertEqual(self.tick('main')['status'], 'RECOVERED_LOCAL_ONLY')
            launch.assert_called_once_with('main')
            proxy.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='LISTENING')
    @patch.object(recovery, 'committed_main_recorded', return_value=True)
    @patch.object(recovery, 'launch', return_value=('FAIL', 'URLError'))
    def test_occupied_main_network_failure_preserves_launch_budget(self, launch, committed, observe, boot):
        self.assertEqual(self.tick('main')['attempts'], 0)
        self.assertEqual(self.tick('main')['attempts'], 0)
        observe.return_value = 'VACANT'
        self.assertEqual(self.tick('main')['attempts'], 1)
        self.assertEqual(launch.call_count, 3)

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='LISTENING')
    @patch.object(recovery, 'launch', return_value=('FAIL', 'URLError'))
    def test_managed_pid_rotation_can_recheck_health_after_network_recovers(self, launch, observe, boot):
        runtime = self.state_dir/'runtime'
        runtime.mkdir()
        (runtime/'current.json').write_text('{"release":"verified","pid":1}', encoding='utf-8')
        (runtime/'main.json').write_text(
            '{"release":"verified","pid":2,"created":"now","exe":"java.exe","commandHash":"identity"}',
            encoding='utf-8')
        with patch.object(recovery, 'RUNTIME', runtime):
            for _ in range(3):
                self.assertEqual(self.tick('main')['attempts'], 0)
            launch.return_value = ('RUNNING', None)
            self.assertEqual(self.tick('main')['status'], 'RUNNING')

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch', return_value=('WAIT', 'another-runtime-operation-active'))
    def test_operation_lock_does_not_consume_attempt(self, launch, observe, boot):
        self.assertEqual(self.tick('main')['attempts'], 0)
        self.assertEqual(self.tick('main')['status'], 'WAIT')

    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', side_effect=['VACANT', 'LISTENING'])
    def test_main_defers_when_alternate_port_is_occupied(self, listener, proxy_status):
        self.assertEqual(recovery.observe('main'), 'WAIT')

    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener', return_value='UNKNOWN')
    @patch.object(recovery, 'vacant_in_listener_table', return_value=True)
    def test_main_recovers_after_socket_timeout_with_confirmed_vacancy(self, vacant, listener, proxy):
        self.assertEqual(recovery.observe('main'), 'VACANT')
        vacant.assert_called_once_with((18180, 18181, 18182))
        vacant.return_value = False
        self.assertEqual(recovery.observe('main'), 'UNKNOWN')

    @patch.object(recovery, 'run_child', return_value=SimpleNamespace(returncode=1, stdout='true'))
    def test_listener_table_requires_a_successful_native_query(self, child):
        self.assertFalse(recovery.vacant_in_listener_table((18180, 18181, 18182)))

    @patch.object(recovery, 'run_child', return_value=SimpleNamespace(returncode=0, stdout='{"running":true}'))
    def test_gui_worker_uses_original_manager_virtualenv(self, child):
        self.assertEqual(recovery.launch('main'), ('RUNNING', None))
        argv = child.call_args.args[0]
        self.assertEqual(Path(argv[0]), Path(os.environ['LOCALAPPDATA']) /
                         'hermes/hermes-agent/venv/Scripts/python.exe')
        self.assertEqual(argv[1:], ['-B', str(recovery.RUNTIME / 'manage.py'), 'ensure'])

    def test_main_receipt_retains_port_ownership_failure(self):
        for reason in ('port-occupied-main', 'main-listener-ownership-unproven'):
            with self.subTest(reason=reason):
                child = SimpleNamespace(returncode=1, stdout=f'{{"reason":"{reason}"}}')
                self.assertEqual(recovery.main_outcome(child), ('FAIL', reason))

    def test_pending_private_launcher_is_a_wait(self):
        child = SimpleNamespace(returncode=1, stdout='{"reason":"main-launch-receipt-pending"}')
        self.assertEqual(recovery.main_outcome(child), ('WAIT', 'main-launch-receipt-pending'))

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'proxy_status', return_value='TLS_READY')
    @patch.object(recovery, 'listener')
    @patch.object(recovery, 'launch', return_value=('WAIT', 'main-launch-receipt-pending'))
    def test_main_intent_routes_staged_ports_to_manager_without_spending_attempt(self, launch, listener, proxy, boot):
        runtime = self.state_dir / 'runtime'
        runtime.mkdir()
        (runtime/'pending-main-launch.json').write_text('{}', encoding='utf-8')
        with patch.object(recovery, 'RUNTIME', runtime):
            self.assertEqual(self.tick('main')['attempts'], 0)
            self.assertEqual(self.tick('main')['status'], 'WAIT')
        self.assertEqual(launch.call_count, 2)
        listener.assert_not_called()

    @patch.object(recovery, 'boot_marker', return_value=1000)
    @patch.object(recovery, 'observe', return_value='VACANT')
    @patch.object(recovery, 'launch')
    def test_bad_state_fails_closed(self, launch, observe, boot):
        (self.state_dir / 'proxy.json').write_text('{', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.tick()
        launch.assert_not_called()

    def test_save_flushes_and_fsyncs_before_replace(self):
        target = self.state_dir / 'proxy.json'
        with patch.object(recovery.os, 'fsync', wraps=recovery.os.fsync) as fsync_mock:
            receipt = recovery.save(target, 'proxy', 1000, 0, 'TLS_READY')
        fsync_mock.assert_called_once()
        self.assertEqual(receipt['status'], 'TLS_READY')
        self.assertEqual(recovery.last_state(target, 1000), (0, 'TLS_READY'))


if __name__ == '__main__':
    unittest.main()
