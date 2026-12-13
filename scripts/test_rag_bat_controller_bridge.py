import contextlib
import hashlib
import tempfile
import threading
import unittest
from pathlib import Path

import rag_bat_controller_bridge as bridge


class SandboxRuntime:
    def __init__(self):
        self.good = bridge.Build('old-hash', 'old-release')
        self.selected = bridge.Build('new-hash', 'new-release')
        self.incumbent = None
        self.actions = []
        self.fail_ready = False
        self.force_needed = False
        self.busy_port = False

    def current(self):
        return self.incumbent

    def build(self, release_id=None):
        if release_id == self.good.release_id:
            return self.good
        return self.selected

    def signal(self, record, *, force):
        self.actions.append(('signal', record['pid'], force))
        if force or not self.force_needed:
            self.incumbent = None

    def wait_exit(self, record, seconds):
        self.actions.append(('wait-exit', record['pid'], seconds))
        return self.incumbent is None

    def wait_ports(self, seconds):
        self.actions.append(('wait-ports', seconds))
        return not self.busy_port and self.incumbent is None

    def start(self, build):
        self.actions.append(('start', build.release_id))
        self.incumbent = {'pid': 51730, 'releaseId': build.release_id}
        return self.incumbent

    def ready(self, record):
        self.actions.append(('ready', record['pid']))
        return not self.fail_ready or record['releaseId'] == self.good.release_id

    def commit(self, record, build):
        self.actions.append(('commit', build.release_id))


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.launcher = self.root / 'var/rag-launcher'
        self.runtime = SandboxRuntime()
        self.synced = []
        self.audit = []

    def run_bridge(self, command, *args, **hooks):
        request = bridge.parse_args([command, '--state-root', str(self.root), *args])
        hooks.setdefault('guard_sync', lambda active, reason: self.synced.append(active))
        hooks.setdefault('audit', self.audit.append)
        return bridge.execute(request, runtime=self.runtime, **hooks)

    def test_lock_order_and_reverse_release(self):
        events = []

        @contextlib.contextmanager
        def lock(path, timeout):
            events.append(('enter', path.relative_to(self.root).as_posix()))
            yield
            events.append(('exit', path.relative_to(self.root).as_posix()))

        result = self.run_bridge('restart', lock=lock)
        self.assertTrue(result['ok'])
        sequence = ['var/rag-launcher/lifecycle.lock', 'run/g2-runtime/operation.lock',
                    'var/central-coord/state.lock', 'var/central-coord/port-authority.lock']
        self.assertEqual(events, [('enter', path) for path in sequence] +
                         [('exit', path) for path in reversed(sequence)])
        self.assertFalse((self.launcher / 'active-restart.json').exists())

    def test_duplicate_restart_is_rejected_while_first_holds_the_lock(self):
        entered, proceed = threading.Event(), threading.Event()
        start = self.runtime.start
        first = []

        def delayed(build):
            entered.set()
            if not proceed.wait(timeout=5):
                raise RuntimeError('test-timeout')
            return start(build)

        self.runtime.start = delayed
        worker = threading.Thread(target=lambda: first.append(self.run_bridge('restart')))
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            marker = bridge.read_json(self.launcher / 'active-restart.json')
            self.assertEqual(marker['target'], 'main')
            second = self.run_bridge('restart', '--lock-timeout', '0')
            self.assertEqual(second['decision'], 'RESTART_IN_PROGRESS')
            self.assertFalse(second['ok'])
        finally:
            proceed.set()
            worker.join(timeout=6)
        self.assertTrue(first[0]['ok'])
        self.assertEqual(self.runtime.actions.count(('start', 'new-release')), 1)

    def test_manual_stop_interlock_and_user_clear(self):
        for manual in (('--caller', 'user'), ('--caller', 'agent', '--manual')):
            with self.subTest(manual=manual):
                self.runtime.incumbent = {'pid': 51730}
                self.assertTrue(self.run_bridge('stop', *manual)['manualStopActive'])
                state = bridge.read_json(self.launcher / 'manual-stop.json')
                self.assertEqual(state['schema'], 'awx.rag_manual_stop.v1')
                self.assertEqual(state['pidAtStop'], 51730)
                for command in ('start', 'restart', 'reflect'):
                    result = self.run_bridge(command, '--caller', 'agent')
                    self.assertEqual(result['decision'], 'MANUAL_STOP_ACTIVE')
                    self.assertTrue(result['blocked'])
                result = self.run_bridge('start', '--caller', 'user')
                self.assertTrue(result['ok'])
                state = bridge.read_json(self.launcher / 'manual-stop.json')
                self.assertFalse(state['active'])
                self.assertTrue(state['clearedAtUtc'])
        self.assertEqual(self.synced, [True, False, True, False])

    def test_agent_stop_and_user_no_manual_leave_manual_state_absent(self):
        for args in (('--caller', 'agent'), ('--caller', 'orchestrator'), ('--no-manual',)):
            self.runtime.incumbent = {'pid': 51730}
            self.assertTrue(self.run_bridge('stop', *args)['ok'])
            self.assertFalse((self.launcher / 'manual-stop.json').exists())

    def test_legacy_guard_hold_blocks_start_and_force_override_preserves_it(self):
        guard = self.root / 'var/post-boot-restart-guard/state.json'
        bridge.write_json(guard, {'services': {'rag-backend-18180': {'status': 'HOLD_MANUAL_STOP'}}})
        self.assertEqual(self.run_bridge('start', '--caller', 'orchestrator')['decision'],
                         'MANUAL_STOP_ACTIVE')
        result = self.run_bridge('start', '--caller', 'orchestrator', '--force-override-manual-stop')
        self.assertTrue(result['ok'])
        self.assertTrue(result['manualStopActive'])
        self.assertEqual(self.synced, [])

    def test_main_manual_stop_does_not_block_dev_target_restart(self):
        bridge.write_json(self.launcher / 'manual-stop.json', {'active': True})
        guard = self.root / 'var/post-boot-restart-guard/state.json'
        bridge.write_json(guard, {'services': {'rag-backend-18180': {'status': 'HOLD_MANUAL_STOP'}}})
        dev_res = self.run_bridge('restart', '--target', 'dev', '--caller', 'orchestrator', '--reason', 'dev-reload-watch:test')
        self.assertTrue(dev_res['ok'], f"dev target must not be blocked by main manual-stop: {dev_res}")
        self.assertEqual(dev_res['decision'], 'STARTED')
        self.assertFalse(dev_res['manualStopActive'])
        bridge.write_json(self.launcher / 'dev-manual-stop.json', {'active': True})
        dev_blocked = self.run_bridge('restart', '--target', 'dev', '--caller', 'orchestrator')
        self.assertEqual(dev_blocked['decision'], 'MANUAL_STOP_ACTIVE')
        self.assertTrue(dev_blocked['blocked'])

    def test_dry_run_has_no_runtime_or_filesystem_effects(self):
        result = self.run_bridge('restart', '--build-fingerprint', 'unbuilt', '--dry-run')
        self.assertEqual(result['decision'], 'DRY_RUN')
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.runtime.actions, [])
        self.assertEqual(self.audit, [])

    def test_graceful_stop_verifies_port_release_before_force_or_start(self):
        self.runtime.incumbent = {'pid': 51730}
        self.runtime.force_needed = True
        result = self.run_bridge('restart')
        self.assertTrue(result['ok'])
        self.assertEqual(self.runtime.actions[:6], [
            ('signal', 51730, False), ('wait-exit', 51730, 20), ('wait-ports', 0),
            ('signal', 51730, True), ('wait-exit', 51730, 5), ('wait-ports', 5),
        ])
        self.assertEqual(self.runtime.actions[6], ('start', 'new-release'))

    def test_port_not_released_never_starts_or_forces_an_exited_pid(self):
        self.runtime.incumbent = {'pid': 51730}
        self.runtime.busy_port = True
        result = self.run_bridge('restart')
        self.assertEqual(result['decision'], 'PORT_NOT_RELEASED')
        self.assertEqual(self.runtime.actions, [
            ('signal', 51730, False), ('wait-exit', 51730, 20), ('wait-ports', 5),
        ])

    def test_failed_start_restores_exact_verified_good_release(self):
        last_good = self.launcher / 'last-good-build.json'
        previous = {'buildFingerprint': 'old-hash', 'releaseId': 'old-release',
                    'verifiedAtUtc': '2026-12-01T00:00:00+00:00'}
        bridge.write_json(last_good, previous)
        self.runtime.fail_ready = True
        result = self.run_bridge('restart', '--build-fingerprint', 'new-hash')
        self.assertEqual(result['decision'], 'START_FAILED_ROLLBACK')
        self.assertFalse(result['ok'])
        self.assertTrue(result['rollbackApplied'])
        self.assertEqual(self.runtime.actions[-1], ('commit', 'old-release'))
        self.assertEqual(bridge.read_json(last_good), previous)

    def test_unbuilt_fingerprint_refuses_before_stopping_incumbent(self):
        self.runtime.incumbent = {'pid': 51730}
        result = self.run_bridge('restart', '--build-fingerprint', 'unbuilt')
        self.assertEqual(result['decision'], 'STALE_BUILD')
        self.assertTrue(result['blocked'])
        self.assertEqual(self.runtime.actions, [])

    def test_exact_rag_jvm_identification(self):
        command = f'java.exe -cp "{self.root}/build/classes" com.example.lms.LmsApplication --server.port=18180'
        record = {'pid': 51730, 'port': 18180, 'role': 'main', 'created': 'synthetic',
                  'exe': r'C:\Java\java.exe', 'commandHash': hashlib.sha256(command.encode()).hexdigest()}
        process = {'ProcessId': 51730, 'ExecutablePath': record['exe'],
                   'created': record['created'], 'CommandLine': command}
        identify = bridge.identify_rag_main_process
        self.assertTrue(identify(record, process, [51730], self.root))
        self.assertFalse(identify(record, process, [51730, 51731], self.root))
        self.assertFalse(identify(record, dict(process, created='reused'), [51730], self.root))
        for name, other in [('java.exe', 'org.gradle.launcher.daemon.bootstrap.GradleDaemon'),
                            ('java.exe', 'com.intellij.idea.Main'), ('caddy.exe', command),
                            ('java.exe', 'java.exe -jar other-app.jar --server.port=18180')]:
            with self.subTest(other=other):
                exe = 'C:/tools/' + name
                altered = dict(record, exe=exe, commandHash=hashlib.sha256(other.encode()).hexdigest())
                live = dict(process, ExecutablePath=exe, CommandLine=other)
                self.assertFalse(identify(altered, live, [51730], self.root))


if __name__ == '__main__':
    unittest.main()
