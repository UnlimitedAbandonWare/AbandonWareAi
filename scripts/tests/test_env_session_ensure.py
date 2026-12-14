import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'env_session_ensure.py'
AGY_SCRIPT = ROOT / 'scripts' / 'agy_fleet_hook.py'


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


ese = load_module(SCRIPT, 'env_session_ensure_under_test')
agy = load_module(AGY_SCRIPT, 'agy_fleet_hook_under_test')


def service(name, kind='tcp', ports=(), critical=False, stage='services'):
    return types.SimpleNamespace(
        name=name,
        kind=kind,
        ports=tuple(ports),
        critical=critical,
        stage=stage,
    )


def tcp_service(name='alpha-tcp', port=45901, critical=True):
    return service(name, kind='tcp', ports=(port,), critical=critical)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding='utf-8')


def utc_age(seconds=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec='seconds').replace('+00:00', 'Z')


def write_latest(root, statuses, age_seconds=0):
    write_json(root / 'var' / 'post-boot-recovery' / 'latest.json', {
        'schemaVersion': 'awx.post-boot-recovery.v1',
        'finishedAtUtc': utc_age(age_seconds),
        'stages': [{
            'name': 'health',
            'status': 'DONE',
            'detail': {'statuses': statuses},
        }],
        'services': {},
        'bridges': {},
    })


def write_oauth(root, status='healthy', age_seconds=0):
    write_json(root / 'var' / 'chatgpt-oauth-keepalive.json', {
        'schemaVersion': 'awx.chatgpt-oauth-keepalive.v1',
        'status': status,
        'atUtc': utc_age(age_seconds),
    })


def write_guard(root, rows):
    write_json(root / 'var' / 'post-boot-recovery' / 'restart-guard-state.json', {
        'schema': 'post-boot-restart-guard/v1',
        'services': rows,
    })


def write_recovery_target(root):
    script = root / 'scripts' / 'post_boot_recover.py'
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text('# test target\n', encoding='utf-8')


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def fake_socket_factory(open_ports):
    def fake_create_connection(address, timeout=0):
        _host, port = address
        if int(port) in set(open_ports):
            return FakeConnection()
        raise OSError('fixture-closed')
    return fake_create_connection


class EnvSessionEnsureTest(unittest.TestCase):
    def patched(self, root, specs, open_ports=()):
        return (
            mock.patch.object(ese, '_service_specs', return_value=tuple(specs)),
            mock.patch.object(ese.socket, 'create_connection', side_effect=fake_socket_factory(open_ports)),
        )

    def test_fast_path_all_healthy_spawns_nothing_and_stays_under_200ms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = [
                tcp_service('rag-backend-18180', 45901, critical=True),
                service('chatgpt-oauth-keepalive', kind='oauth', critical=True),
                service('memsync', kind='core-memsync', critical=False),
            ]
            write_oauth(root)
            write_latest(root, {'memsync': 'healthy'})
            write_json(root / 'data' / 'agent-handoff' / 'shared-memory' / 'heartbeat.json', {'epoch': time.time()})
            specs_patch, socket_patch = self.patched(root, specs, open_ports=(45901,))
            with specs_patch, socket_patch, mock.patch.object(ese.subprocess, 'Popen') as popen:
                result = ese.ensure_environment(root=root, ensure=True, timeout_sec=0.5)

            self.assertEqual('HEALTHY', result['status'])
            self.assertTrue(result['healthy'])
            self.assertEqual({'total': 3, 'healthy': 3, 'down': 0, 'unknown': 0, 'held': 0}, result['counts'])
            self.assertEqual('all-fast-tier-services-healthy', result['recovery']['reason'])
            self.assertFalse(result['recovery']['spawned'])
            popen.assert_not_called()
            self.assertLess(result['elapsedMs'], 200.0)
            probes = {row['id']: row['probe'] for row in result['services']}
            self.assertEqual('socket', probes['rag-backend-18180'])
            self.assertEqual('receipt', probes['chatgpt-oauth-keepalive'])
            self.assertEqual('receipt', probes['memsync'])

    def test_static_all_healthy_fast_path_avoids_large_catalog_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_oauth(root)
            write_latest(root, {
                'devin-dispatcher': 'healthy',
                'grok-telegram-bridge': 'healthy',
            })
            write_json(root / 'data' / 'agent-handoff' / 'shared-memory' / 'heartbeat.json', {'epoch': time.time()})
            tools = root / 'tools'
            (tools / 'live-state').mkdir(parents=True)
            (tools / 'live-state' / 'LIVE_STATE.md').write_text('fresh\n', encoding='utf-8')
            devin_sub = root / 'devin-sub'
            devin_sub.mkdir()
            (devin_sub / 'devin_sub.py').touch()
            write_json(devin_sub / 'tick-runtime.json', {'pid': os.getpid(), 'startedAt': utc_age(0)})
            open_ports = (443, 18180, 11435, 18190)
            env = {'AWX_TOOLS_ROOT': str(tools), 'DEVIN_SUB_ROOT': str(devin_sub)}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(ese.socket, 'create_connection', side_effect=fake_socket_factory(open_ports)), \
                    mock.patch.object(ese, '_service_specs', side_effect=AssertionError('large catalog loaded')) as specs:
                result = ese.ensure_environment(root=root, ensure=True, timeout_sec=0.5)

            self.assertEqual('HEALTHY', result['status'])
            self.assertEqual('static-fast', result['catalogMode'])
            self.assertEqual(10, result['counts']['healthy'])
            self.assertFalse(result['recovery']['spawned'])
            specs.assert_not_called()

    def test_down_service_spawns_detached_pythonw_watchdog_tick_when_unlocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recovery_target(root)
            write_guard(root, {})
            (root / 'var' / 'post-boot-recovery').mkdir(parents=True, exist_ok=True)
            (root / 'var' / 'post-boot-recovery' / 'recover.lock').write_bytes(b'')
            specs = [tcp_service('rag-backend-18180', 45901, critical=True)]
            specs_patch, socket_patch = self.patched(root, specs, open_ports=())
            proc = types.SimpleNamespace(pid=4321)
            with specs_patch, socket_patch, mock.patch.object(ese.subprocess, 'Popen', return_value=proc) as popen:
                result = ese.ensure_environment(root=root, ensure=True)

            self.assertEqual('RECOVERY_SPAWNED', result['status'])
            self.assertTrue(result['recovery']['spawned'])
            self.assertEqual(4321, result['recovery']['pid'])
            self.assertEqual(['rag-backend-18180'], result['downServices'])
            argv = popen.call_args.args[0]
            kwargs = popen.call_args.kwargs
            self.assertTrue(Path(argv[0]).name.lower() in {'pythonw.exe', 'pythonw'} or argv[0] == sys.executable)
            self.assertEqual(['-B', 'scripts/post_boot_recover.py', '--watchdog-tick'], argv[1:])
            self.assertEqual(str(root.resolve()), kwargs['cwd'])
            self.assertEqual(subprocess.DEVNULL, kwargs['stdin'])
            self.assertEqual(subprocess.DEVNULL, kwargs['stdout'])
            self.assertEqual(subprocess.DEVNULL, kwargs['stderr'])
            self.assertTrue(kwargs['close_fds'])
            if os.name == 'nt':
                flags = kwargs['creationflags']
                self.assertTrue(flags & getattr(subprocess, 'DETACHED_PROCESS', 0x00000008))
                self.assertTrue(flags & getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200))
                self.assertTrue(flags & getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000))
            else:
                self.assertTrue(kwargs['start_new_session'])

    def test_manual_stop_and_fatal_holds_skip_recovery_spawn(self):
        for hold_state in ('HOLD_MANUAL_STOP', 'HOLD_FATAL'):
            with self.subTest(hold_state=hold_state), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write_recovery_target(root)
                guard_row = {'status': hold_state}
                if hold_state == 'HOLD_MANUAL_STOP':
                    guard_row['manualStop'] = {'state': hold_state, 'reason': 'fixture-hold', 'fatal': False}
                else:
                    guard_row['hold'] = {'state': hold_state, 'reason': 'fixture-hold', 'fatal': True}
                write_guard(root, {'rag-backend-18180': guard_row})
                specs = [tcp_service('rag-backend-18180', 45901, critical=True)]
                specs_patch, socket_patch = self.patched(root, specs, open_ports=())
                with specs_patch, socket_patch, mock.patch.object(ese.subprocess, 'Popen') as popen:
                    result = ese.ensure_environment(root=root, ensure=True)

                self.assertEqual('HELD', result['status'])
                self.assertEqual(['rag-backend-18180'], result['heldServices'])
                self.assertEqual('all-down-services-held', result['recovery']['reason'])
                self.assertFalse(result['recovery']['spawned'])
                popen.assert_not_called()
                row = result['services'][0]
                self.assertEqual(hold_state, row['hold']['state'])

    def test_held_recover_lock_skips_spawn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_recovery_target(root)
            write_guard(root, {})
            state = root / 'var' / 'post-boot-recovery'
            self.assertIsNotNone(ese._get_recovery_catalog())
            specs = [tcp_service('rag-backend-18180', 45901, critical=True)]
            specs_patch, socket_patch = self.patched(root, specs, open_ports=())
            with ese.recovery_catalog.single_instance_lock(state):
                with specs_patch, socket_patch, mock.patch.object(ese.subprocess, 'Popen') as popen:
                    result = ese.ensure_environment(root=root, ensure=True)

            self.assertEqual('RECOVERY_LOCKED', result['status'])
            self.assertTrue(result['lock']['held'])
            self.assertEqual('recover-lock-held', result['recovery']['reason'])
            self.assertFalse(result['recovery']['spawned'])
            popen.assert_not_called()

    def test_stale_receipt_is_down_and_malformed_guard_is_fail_soft(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'var' / 'post-boot-recovery'
            state.mkdir(parents=True)
            (state / 'restart-guard-state.json').write_text('{not-json', encoding='utf-8')
            write_latest(root, {'devin-dispatcher': 'healthy'}, age_seconds=ese.LATEST_RECEIPT_MAX_AGE_SEC + 5)
            specs = [service('devin-dispatcher', kind='core-devin')]
            with mock.patch.object(ese, '_service_specs', return_value=tuple(specs)):
                result = ese.ensure_environment(root=root, ensure=False)
            self.assertEqual('DEGRADED', result['status'])
            self.assertEqual(['devin-dispatcher'], result['downServices'])
            self.assertEqual('latest-receipt-stale', result['services'][0]['detail'])
            self.assertNotIn('hold', result['services'][0])

    def test_devin_sub_ticker_uses_tick_runtime_pid_receipt_without_slow_process_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ticker_root = root / 'devin-sub'
            write_json(ticker_root / 'tick-runtime.json', {'pid': os.getpid(), 'startedAt': utc_age(0)})
            (ticker_root / 'devin_sub.py').touch()
            specs = [service('devin-sub-ticker', kind='devin-sub-ticker', stage='bridges')]
            with mock.patch.dict(os.environ, {'DEVIN_SUB_ROOT': str(ticker_root)}):
                with mock.patch.object(ese, '_service_specs', return_value=tuple(specs)):
                    result = ese.ensure_environment(root=root, ensure=False)
            self.assertEqual('HEALTHY', result['status'])
            self.assertEqual('receipt', result['services'][0]['probe'])
            self.assertIn('alive=true', result['services'][0]['detail'])

            write_json(ticker_root / 'tick-runtime.json', {'pid': 'not-a-pid'})
            with mock.patch.dict(os.environ, {'DEVIN_SUB_ROOT': str(ticker_root)}):
                with mock.patch.object(ese, '_service_specs', return_value=tuple(specs)):
                    result = ese.ensure_environment(root=root, ensure=False)
            self.assertEqual('DEGRADED', result['status'])
            self.assertEqual('tick-runtime-pid-invalid', result['services'][0]['detail'])

    def test_refresh_meta_writes_redacted_machine_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_oauth(root)
            write_latest(root, {'memsync': 'healthy'})
            specs = [service('chatgpt-oauth-keepalive', kind='oauth', critical=True)]
            with mock.patch.object(ese, '_service_specs', return_value=tuple(specs)):
                result = ese.ensure_environment(root=root, refresh_meta=True)
            self.assertEqual('HEALTHY', result['status'])
            meta_path = root / 'var' / 'post-boot-recovery' / 'env-session-meta.json'
            self.assertTrue(meta_path.is_file())
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            self.assertEqual(ese.SCHEMA, meta['schema'])
            self.assertEqual('HEALTHY', meta['status'])
            self.assertEqual(str(meta_path), result['metaPath'])
            self.assertNotIn('secret', json.dumps(meta).lower())

    def test_cli_json_uses_ensure_and_refresh_flags(self):
        payload = {
            'schema': ese.SCHEMA,
            'status': 'HEALTHY',
            'healthy': True,
            'elapsedMs': 1,
            'downServices': [],
            'recovery': {'reason': 'fixture'},
        }
        out = io.StringIO()
        with mock.patch.object(ese, 'ensure_environment', return_value=payload) as ensure:
            with contextlib.redirect_stdout(out):
                code = ese.main(['--json', '--ensure', '--refresh-meta'])
        self.assertEqual(0, code)
        ensure.assert_called_once_with(ensure=True, refresh_meta=True, timeout_sec=0.5)
        self.assertEqual('HEALTHY', json.loads(out.getvalue())['status'])

    def test_dedupes_oauth_and_excludes_on_demand_and_observed_from_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_oauth(root)
            write_latest(root, {'Ollama-11434': 'down', 'MemHubWaveRunner': 'unknown'})
            write_guard(root, {'grok-telegram-bridge': {'status': 'HOLD_FATAL', 'hold': {'state': 'HOLD_FATAL', 'fatal': True}}})
            specs = [
                service('chatgpt-oauth-keepalive', kind='oauth', critical=False),
                service('chatgpt-oauth-keepalive', kind='observed', critical=True),
                types.SimpleNamespace(name='Ollama-11434', kind='http', ports=(11434,), critical=False, stage='services', tier='tier3_on_demand', start_policy='on-demand', observe_only=True),
                types.SimpleNamespace(name='sandboxdoctor', kind='observed', ports=(), critical=False, stage='services', tier='tier4_on_task', start_policy='on-task', observe_only=True),
                types.SimpleNamespace(name='MemHubWaveRunner', kind='observed', ports=(), critical=False, stage='services', tier='', start_policy='', observe_only=True),
                service('grok-telegram-bridge', kind='telegram', critical=False, stage='bridges'),
            ]
            with mock.patch.object(ese, '_service_specs', return_value=tuple(specs)):
                result = ese.ensure_environment(root=root, ensure=True)
            oauth_rows = [row for row in result['services'] if row['id'] == 'chatgpt-oauth-keepalive']
            self.assertEqual(1, len(oauth_rows))
            self.assertEqual([], result['downServices'])
            self.assertEqual([], result['unknownServices'])
            self.assertEqual(['grok-telegram-bridge'], result['heldServices'])
            self.assertEqual('HELD', result['status'])
            self.assertFalse(result['recovery']['spawned'])
            by_id = {row['id']: row for row in result['services']}
            self.assertEqual('on_demand_inactive', by_id['Ollama-11434']['status'])
            self.assertEqual('on_task_inactive', by_id['sandboxdoctor']['status'])
            self.assertEqual('observed', by_id['MemHubWaveRunner']['status'])
            self.assertEqual('no-port-readiness-probe', by_id['MemHubWaveRunner']['detail'])

            write_oauth(root, age_seconds=2 * 3600)
            pt6h_specs = [service('chatgpt-oauth-keepalive', kind='oauth', critical=True)]
            with mock.patch.object(ese, '_service_specs', return_value=tuple(pt6h_specs)):
                mid_cycle = ese.ensure_environment(root=root, ensure=False)
            self.assertEqual('HEALTHY', mid_cycle['status'])
            self.assertEqual([], mid_cycle['downServices'])

            write_oauth(root, age_seconds=ese.OAUTH_RECEIPT_MAX_AGE_SEC + 60)
            with mock.patch.object(ese, '_service_specs', return_value=tuple(pt6h_specs)):
                expired = ese.ensure_environment(root=root, ensure=False)
            self.assertEqual('DEGRADED', expired['status'])
            self.assertEqual(['chatgpt-oauth-keepalive'], expired['downServices'])
            self.assertEqual('oauth-receipt-stale', expired['services'][0]['detail'])


class AgyFleetBannerTest(unittest.TestCase):
    def env_payload(self, down=()):
        return {
            'status': 'DEGRADED' if down else 'HEALTHY',
            'counts': {'total': 10, 'healthy': 10 - len(down), 'down': len(down), 'unknown': 0, 'held': 0},
            'downServices': list(down),
            'elapsedMs': 3.5,
        }

    def test_banner_integrates_env_status_non_blocking_and_stays_within_580_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(agy.env_session_ensure, 'ensure_environment', return_value=self.env_payload()) as ensure:
                banner = agy.build_session_banner(root=root)
            self.assertLessEqual(len(banner), 580)
            self.assertIn('env=HEALTHY(10/10 ok, 3.5ms).', banner)
            ensure.assert_called_once_with(root=root, ensure=False, refresh_meta=False, timeout_sec=0.2)

    def test_banner_truncates_oversize_environment_detail_to_580_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = self.env_payload(down=('x' * 1200,))
            with mock.patch.object(agy.env_session_ensure, 'ensure_environment', return_value=payload):
                banner = agy.build_session_banner(root=root)
            self.assertLessEqual(len(banner), 580)
            self.assertIn('env=DEGRADED', banner)

    def test_banner_fail_soft_when_environment_probe_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(agy.env_session_ensure, 'ensure_environment', side_effect=RuntimeError('fixture')):
                banner = agy.build_session_banner(root=root)
            self.assertLessEqual(len(banner), 580)
            self.assertIn('env=unavailable(RuntimeError).', banner)


if __name__ == '__main__':
    unittest.main()
