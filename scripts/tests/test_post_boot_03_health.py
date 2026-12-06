import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_health.py'


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_health_candidate', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


pbh = load_module()


def listener(port, pid, address='127.0.0.1'):
    return {'port': port, 'address': address, 'pid': pid}


def process(pid, name='java.exe', exe=None, cmdline='', cwd='', age=1000.0, errors=None):
    now = time.time()
    return {
        'pid': pid,
        'ppid': 1,
        'name': name,
        'exe': exe if exe is not None else ('C:/jdk/bin/' + name),
        'cmdline': cmdline,
        'cwd': cwd,
        'create_time': now - age,
        'errors': errors or {},
    }


def http_response(status=200, json_body=None, error_kind=None, error=None, body='{}'):
    return {
        'url': '',
        'status': status,
        'errorKind': error_kind,
        'error': error,
        'elapsedMs': 3,
        'json': json_body,
        'bodyExcerpt': body,
    }


def json_file_info(payload, mtime=None):
    stamp = time.time() if mtime is None else mtime
    return {
        'exists': True,
        'json': payload,
        'mtimeEpoch': stamp,
        'mtime': dt.datetime.fromtimestamp(stamp, tz=dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
        'sizeBytes': len(json.dumps(payload or {})),
        'error': None,
    }


def utc_iso(epoch):
    return dt.datetime.fromtimestamp(epoch, tz=dt.timezone.utc).isoformat().replace('+00:00', 'Z')


class FakeProbe:
    def __init__(self, listeners=None, processes=None, http_outcomes=None, tcp_outcomes=None, boot_age=10000.0,
                 file_infos=None, scheduled_tasks=None):
        self.listener_rows = list(listeners or [])
        self.process_rows = list(processes or [])
        self.http_outcomes = dict(http_outcomes or {})
        self.tcp_outcomes = dict(tcp_outcomes or {})
        self.boot_age = boot_age
        self.file_infos = dict(file_infos or {})
        self.scheduled_tasks = dict(scheduled_tasks or {})
        self.http_calls = []
        self.tcp_calls = []
        self.listener_requests = []

    def listeners(self, ports):
        wanted = {int(port) for port in ports}
        self.listener_requests.append(sorted(wanted))
        return [row for row in self.listener_rows if int(row.get('port') or 0) in wanted]

    def scan_processes(self):
        return list(self.process_rows)

    def boot_time(self):
        return time.time() - self.boot_age

    def file_info(self, path):
        key = str(path)
        if key in self.file_infos:
            return copy.deepcopy(self.file_infos[key])
        return {'path': key, 'exists': False, 'json': None, 'error': None}

    def scheduled_task(self, name):
        return copy.deepcopy(self.scheduled_tasks.get(name, {'exists': False}))

    def tcp_connect(self, host, port, timeout=0.75):
        self.tcp_calls.append((host, port))
        return dict(self.tcp_outcomes.get(port, {'ok': True, 'elapsedMs': 1}))

    def http(self, url, timeout):
        self.http_calls.append(url)
        outcome = dict(self.http_outcomes.get(url, http_response(status=200, json_body={})))
        outcome['url'] = url
        return outcome


class PostBoot03CatalogTest(unittest.TestCase):
    def test_catalog_covers_four_tiers_and_required_post_boot_services(self):
        tiers = {spec.tier for spec in pbh.SERVICES}
        self.assertEqual({1, 2, 3, 4}, tiers)
        by_key = pbh.SERVICE_CATALOG
        self.assertEqual((18180, 18181, 18182), by_key['spring-main'].ports)
        self.assertEqual((18190, 18191, 18192), by_key['spring-dev'].ports)
        self.assertEqual((80, 443), by_key['caddy-gateway'].ports)
        self.assertEqual((11435,), by_key['ollama-embed-11435'].ports)
        self.assertEqual((11434,), by_key['ollama-main-11434'].ports)
        self.assertEqual((11438,), by_key['ollama-gpu-11438'].ports)
        self.assertTrue(by_key['ollama-main-11434'].on_demand)
        self.assertTrue(by_key['ollama-gpu-11438'].on_demand)
        self.assertEqual((18789, 18791), by_key['openclaw-gateway'].ports)
        self.assertEqual((18790,), by_key['memhub'].ports)
        self.assertEqual((18310,), by_key['rationale-hub'].ports)
        self.assertIn('hermes-gateway', by_key)
        self.assertIn('grok-telegram-bridge', by_key)
        self.assertIn('devin', by_key)
        self.assertIn('codex-desktop', by_key)

    def test_context_endpoint_contract_is_exact(self):
        by_key = pbh.SERVICE_CATALOG
        self.assertEqual('http://127.0.0.1:18310/healthz', by_key['rationale-hub'].http[0].url)
        self.assertEqual('http://127.0.0.1:18790/health', by_key['memhub'].http[0].url)
        spring_urls = [row.url for row in by_key['spring-main'].http]
        self.assertIn('http://127.0.0.1:18181/actuator/health', spring_urls)
        self.assertIn('http://127.0.0.1:18181/actuator/info', spring_urls)
        self.assertTrue(all(row.url.endswith('/api/tags') for row in by_key['ollama-embed-11435'].http))
        self.assertEqual('https://abandonwareai.kro.kr/chat', by_key['caddy-gateway'].http[0].url)

    def test_tier_filter_parser_accepts_repeated_csv_and_tier_prefix(self):
        self.assertEqual([1, 2, 4], pbh.parse_tier_filters(['1,2', 'tier4', '2']))
        self.assertEqual([1, 3, 4], pbh.parse_tier_filters(['tier1_critical', 'tier3_on_demand', 'on-task']))
        self.assertIsNone(pbh.parse_tier_filters([]))
        with self.assertRaises(ValueError):
            pbh.parse_tier_filters(['5'])
        with self.assertRaises(ValueError):
            pbh.parse_tier_filters(['not-a-tier'])


class PostBoot03HealthEvaluationTest(unittest.TestCase):
    def spring_rows(self, pid=100, age=1000.0):
        cmd = 'C:/jdk/bin/java.exe @run/g2-runtime/runs/main-20261127-test/java.args'
        proc = process(pid, cmdline=cmd, age=age)
        rows = [listener(18180, pid, '0.0.0.0'), listener(18181, pid), listener(18182, pid)]
        return rows, proc

    def spring_http(self):
        return {
            'http://127.0.0.1:18180/chat': http_response(status=200, json_body={}),
            'http://127.0.0.1:18181/actuator/health': http_response(status=200, json_body={'status': 'UP'}),
            'http://127.0.0.1:18181/actuator/info': http_response(status=200, json_body={'build': {}}),
        }

    def build_one(self, key, probe):
        report = pbh.build_report(probe=probe, service_keys=[key])
        self.assertEqual(1, len(report['services']))
        return report, report['services'][0]

    def test_verified_pid_start_time_executable_command_and_http_make_main_healthy(self):
        rows, proc = self.spring_rows(pid=100)
        probe = FakeProbe(rows, [proc], self.spring_http())

        report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        identity = service['ownerIdentity']
        self.assertEqual(100, identity['pid'])
        self.assertTrue(identity['startTime'])
        self.assertIn('java.exe', identity['executable'])
        self.assertIn('g2-runtime\\runs\\main-', identity['commandSubstringMatched'])
        self.assertEqual(['address', 'pid', 'port'], sorted(service['ports'][0]['listeners'][0].keys()))
        self.assertEqual(3, len(probe.tcp_calls))
        self.assertEqual(3, len(probe.http_calls))

    def test_foreign_executable_or_command_on_owned_port_is_conflict_and_skips_http(self):
        rows, _proc = self.spring_rows(pid=100)
        foreign = process(
            100,
            name='python.exe',
            exe='C:/python/python.exe',
            cmdline='python.exe totally-unrelated.py',
        )
        probe = FakeProbe(rows, [foreign], self.spring_http())

        report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_FOREIGN, service['status'])
        self.assertEqual(2, pbh.compute_exit_code(report))
        self.assertEqual([], probe.http_calls)
        self.assertIn('owner-executable-or-command-mismatch', service['summary'])

    def test_distinct_port_owners_for_shared_jvm_are_foreign_conflict(self):
        cmd = 'java.exe @run/g2-runtime/runs/main-a/java.args'
        first = process(100, cmdline=cmd)
        second = process(101, cmdline=cmd)
        rows = [listener(18180, 100), listener(18181, 101), listener(18182, 100)]
        probe = FakeProbe(rows, [first, second], self.spring_http())

        _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_FOREIGN, service['status'])
        self.assertTrue(any(row.get('problem') == 'expected-ports-have-no-common-owner-pid' for row in service['ports']))

    def test_old_http_timeout_is_timeout_not_cold_start(self):
        rows, proc = self.spring_rows(pid=100, age=1000.0)
        outcomes = self.spring_http()
        outcomes['http://127.0.0.1:18180/chat'] = http_response(
            status=None, error_kind='timeout', error='timed out')
        probe = FakeProbe(rows, [proc], outcomes, boot_age=10000.0)

        _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_TIMEOUT, service['status'])
        self.assertIn('main-chat: http-timeout', service['summary'])

    def test_young_process_http_timeout_is_cold_start_pending(self):
        rows, proc = self.spring_rows(pid=100, age=30.0)
        outcomes = self.spring_http()
        outcomes['http://127.0.0.1:18180/chat'] = http_response(
            status=None, error_kind='timeout', error='timed out')
        probe = FakeProbe(rows, [proc], outcomes, boot_age=10000.0)

        _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_COLD, service['status'])

    def test_http_401_403_429_are_auth_hold_and_never_retried(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                rows, proc = self.spring_rows(pid=100)
                outcomes = self.spring_http()
                outcomes['http://127.0.0.1:18180/chat'] = http_response(status=code, error=f'HTTP {code}')
                probe = FakeProbe(rows, [proc], outcomes)

                _report, service = self.build_one('spring-main', probe)

                self.assertEqual(pbh.STATUS_AUTH, service['status'])
                self.assertEqual(1, probe.http_calls.count('http://127.0.0.1:18180/chat'))
                self.assertIn(f'http-{code}-no-retry', service['summary'])

    def test_missing_critical_listener_after_boot_grace_is_listener_missing(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)

        report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_LISTENER_MISSING, service['status'])
        self.assertEqual(2, pbh.compute_exit_code(report))
        self.assertEqual([], probe.http_calls)

    def test_missing_critical_listener_during_boot_grace_is_cold_start_pending(self):
        probe = FakeProbe([], [], {}, boot_age=30.0)

        _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_COLD, service['status'])
        self.assertIn('startup grace', service['summary'])

    def test_missing_on_demand_tier3_service_is_inactive_not_failure(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)

        report, service = self.build_one('memhub', probe)

        self.assertEqual(pbh.STATUS_ON_DEMAND_INACTIVE, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_missing_on_task_tier4_service_is_inactive_not_failure(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)

        report, service = self.build_one('hashverify', probe)

        self.assertEqual(pbh.STATUS_ON_TASK_INACTIVE, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_oauth_fresh_healthy_receipt_is_healthy_without_keepalive_process(self):
        now = time.time()
        payload = {
            'schemaVersion': 'awx.chatgpt-oauth-keepalive.v1',
            'status': 'healthy',
            'atUtc': utc_iso(now - 300),
        }
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.OAUTH_KEEPALIVE_RECEIPT): json_file_info(payload, mtime=now - 300),
        })

        report, service = self.build_one('oauth-keepalive', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertTrue(service['oauthReceipt']['fresh'])
        self.assertEqual('receipt', service['oauthReceipt']['healthySource'])

    def test_oauth_stale_receipt_falls_back_to_live_keepalive_process(self):
        now = time.time()
        stale = now - (9 * 3600)
        payload = {
            'schemaVersion': 'awx.chatgpt-oauth-keepalive.v1',
            'status': 'healthy',
            'atUtc': utc_iso(stale),
        }
        keepalive = process(
            321,
            name='pythonw.exe',
            exe='C:/python/pythonw.exe',
            cmdline='pythonw.exe -B scripts/chatgpt_oauth_keepalive.py --run',
        )
        probe = FakeProbe([], [keepalive], {}, boot_age=10000.0, file_infos={
            str(pbh.OAUTH_KEEPALIVE_RECEIPT): json_file_info(payload, mtime=stale),
        })

        report, service = self.build_one('oauth-keepalive', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertFalse(service['oauthReceipt']['fresh'])
        self.assertEqual('process', service['oauthReceipt']['healthySource'])

    def test_ollama_embed_process_does_not_make_vacant_on_demand_ports_active(self):
        embed_owner = process(
            15412,
            name='ollama.exe',
            exe='C:/Users/nninn/AppData/Local/Programs/Ollama/ollama.exe',
            cmdline='ollama.exe serve',
        )
        for key in ('ollama-main-11434', 'ollama-gpu-11438'):
            with self.subTest(key=key):
                probe = FakeProbe([], [embed_owner], {}, boot_age=10000.0)

                report, service = self.build_one(key, probe)

                self.assertEqual(pbh.STATUS_ON_DEMAND_INACTIVE, service['status'])
                self.assertEqual(0, pbh.compute_exit_code(report))

    def test_devin_dispatch_watch_fresh_last_watch_is_healthy_without_live_process(self):
        now = time.time()
        payload = {'totalBriefs': 3, 'cap': 20, 'actions': []}
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.DEVIN_DISPATCH_LAST_WATCH): json_file_info(payload, mtime=now - 120),
        })

        report, service = self.build_one('devin-dispatch-watch', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertIn('last-watch-json', service['orchestrationEvidence']['positiveSources'])

    def test_devin_dispatch_watch_tick_runtime_live_pid_is_healthy(self):
        now = time.time()
        ticker = process(
            6100,
            name='python.exe',
            exe='C:/python/python.exe',
            cmdline='python.exe -B C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py tick-loop',
        )
        payload = {'pid': 6100, 'startedAt': utc_iso(now - 60)}
        probe = FakeProbe([], [ticker], {}, boot_age=10000.0, file_infos={
            str(pbh.DEVIN_SUB_TICK_RUNTIME): json_file_info(payload, mtime=now - 60),
        })

        report, service = self.build_one('devin-dispatch-watch', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertIn('devin-sub-tick-runtime', service['orchestrationEvidence']['positiveSources'])

    def test_devin_dispatch_watch_ready_scheduled_task_is_healthy(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0, scheduled_tasks={
            'DevinDispatchWatch': {'exists': True, 'state': 'Ready', 'enabled': True, 'lastResult': 0},
        })

        report, service = self.build_one('devin-dispatch-watch', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertIn('scheduled-task:DevinDispatchWatch', service['orchestrationEvidence']['positiveSources'])

    def test_memhub_health_json_pid_corroborates_limited_windows_process_inspection(self):
        unavailable = {
            'pid': 6220,
            'ppid': 1,
            'name': 'node.exe',
            'exe': '',
            'cmdline': '',
            'cwd': '',
            'create_time': time.time() - 1000,
            'errors': {'exe': 'Unavailable', 'cmdline': 'Unavailable'},
        }
        url = 'http://127.0.0.1:18790/health'
        outcomes = {
            url: http_response(status=200, json_body={'ok': True, 'name': 'memhub', 'pid': 6220, 'port': 18790}),
        }
        probe = FakeProbe([listener(18790, 6220)], [unavailable], outcomes)

        report, service = self.build_one('memhub', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(0, pbh.compute_exit_code(report))
        self.assertTrue(service['inspectionLimited'])
        self.assertTrue(service['ports'][0]['healthCorroborated'])

    def test_memhub_health_json_with_wrong_pid_does_not_hide_inspection_hold(self):
        unavailable = {
            'pid': 6220,
            'ppid': 1,
            'name': 'node.exe',
            'exe': '',
            'cmdline': '',
            'cwd': '',
            'create_time': time.time() - 1000,
            'errors': {'exe': 'Unavailable', 'cmdline': 'Unavailable'},
        }
        url = 'http://127.0.0.1:18790/health'
        outcomes = {
            url: http_response(status=200, json_body={'ok': True, 'name': 'memhub', 'pid': 9999, 'port': 18790}),
        }
        probe = FakeProbe([listener(18790, 6220)], [unavailable], outcomes)

        _report, service = self.build_one('memhub', probe)

        self.assertEqual(pbh.STATUS_AUTH, service['status'])
        self.assertNotIn('inspectionLimited', service)

    def test_restart_guard_fatal_hold_is_distinct_and_needs_attention(self):
        payload = {
            'services': {
                'chatgpt-oauth-keepalive': {
                    'status': 'HOLD_FATAL',
                    'hold': {'state': 'HOLD_FATAL', 'reason': 'auth_401', 'fatal': True},
                    'updatedAtUtc': utc_iso(time.time()),
                },
            },
        }
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.RESTART_GUARD_RECOVERY_STATE): json_file_info(payload),
        })

        report, service = self.build_one('oauth-keepalive', probe)

        self.assertEqual(pbh.STATUS_HOLD_FATAL, service['status'])
        self.assertEqual('HOLD_FATAL', service['hold']['state'])
        self.assertEqual('auth_401', service['hold']['reason'])
        self.assertEqual(2, pbh.compute_exit_code(report))

    def test_restart_guard_manual_stop_is_distinct_intentional_inactive(self):
        payload = {
            'services': {
                'devin-dispatcher': {
                    'status': 'HOLD_MANUAL_STOP',
                    'hold': {'state': 'HOLD_MANUAL_STOP', 'reason': 'manual_stop'},
                    'updatedAtUtc': utc_iso(time.time()),
                },
            },
        }
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.RESTART_GUARD_RECOVERY_STATE): json_file_info(payload),
        })

        report, service = self.build_one('devin-dispatch-watch', probe)

        self.assertEqual(pbh.STATUS_HOLD_MANUAL_STOP, service['status'])
        self.assertEqual('HOLD_MANUAL_STOP', service['hold']['state'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_bridge_fatal_hold_latch_is_distinct(self):
        payload = {'reason': 'http_429', 'kind': 'fatal', 'utc': utc_iso(time.time())}
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.bridge_run_dir() / 'bridge-hold.json'): json_file_info(payload),
        })

        report, service = self.build_one('grok-telegram-bridge', probe)

        self.assertEqual(pbh.STATUS_HOLD_FATAL, service['status'])
        self.assertEqual('http_429', service['hold']['reason'])
        self.assertEqual('bridge-hold.json', service['hold']['source'])
        self.assertEqual(2, pbh.compute_exit_code(report))

    def test_bridge_manual_stop_latch_is_distinct_intentional_inactive(self):
        payload = {'reason': 'manual_stop', 'utc': utc_iso(time.time())}
        probe = FakeProbe([], [], {}, boot_age=10000.0, file_infos={
            str(pbh.bridge_run_dir() / 'recovery-disabled.json'): json_file_info(payload),
        })

        report, service = self.build_one('grok-telegram-bridge', probe)

        self.assertEqual(pbh.STATUS_HOLD_MANUAL_STOP, service['status'])
        self.assertEqual('manual_stop', service['hold']['reason'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_process_access_denied_is_auth_hold_not_misidentified_foreign(self):
        rows, _proc = self.spring_rows(pid=100)
        denied = process(
            100,
            cmdline='',
            errors={'cmdline': 'AccessDenied'},
        )
        probe = FakeProbe(rows, [denied], self.spring_http())

        _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_AUTH, service['status'])
        self.assertIn('process-inspection-access-denied', service['summary'])

    def test_openclaw_both_tcp_ports_same_verified_node_owner_is_healthy_without_http_get(self):
        cmd = 'node.exe C:/Users/nninn/AppData/Roaming/npm/node_modules/openclaw/dist/index.js gateway --port 18789'
        proc = process(200, name='node.exe', exe='C:/Program Files/nodejs/node.exe', cmdline=cmd)
        rows = [listener(18789, 200), listener(18791, 200)]
        probe = FakeProbe(rows, [proc], {})

        report, service = self.build_one('openclaw-gateway', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual([], probe.http_calls)
        self.assertEqual([( '127.0.0.1', 18789), ('127.0.0.1', 18791)], probe.tcp_calls)
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_process_only_bridge_uses_dash_m_bridge_regex_identity(self):
        bridge = process(
            300,
            name='pythonw.exe',
            exe='C:/python/pythonw.exe',
            cmdline='pythonw.exe -m bridge --quiet',
        )
        probe = FakeProbe([], [bridge], {})

        report, service = self.build_one('grok-telegram-bridge', probe)

        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertEqual(300, service['ownerIdentity']['pid'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_process_only_required_service_missing_is_process_missing(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)

        report, service = self.build_one('grok-telegram-bridge', probe)

        self.assertEqual(pbh.STATUS_PROCESS_MISSING, service['status'])
        self.assertEqual(2, pbh.compute_exit_code(report))

    def test_blank_generic_interpreter_is_not_a_positive_process_match(self):
        blank_powershell = {
            'pid': 2764,
            'ppid': 1,
            'name': 'powershell.exe',
            'exe': '',
            'cmdline': '',
            'cwd': '',
            'create_time': time.time() - 1000,
            'errors': {'exe': 'Unavailable', 'cmdline': 'Unavailable'},
        }
        probe = FakeProbe([], [blank_powershell], {}, boot_age=10000.0)

        _report, service = self.build_one('oauth-keepalive', probe)

        self.assertEqual(pbh.STATUS_PROCESS_MISSING, service['status'])
        self.assertEqual(0, service['matchingProcessCount'])

    def test_blank_distinctive_executable_is_partial_auth_hold_not_foreign(self):
        blank_grok = {
            'pid': 24384,
            'ppid': 1,
            'name': 'Grok Bot.exe',
            'exe': '',
            'cmdline': '',
            'cwd': '',
            'create_time': time.time() - 1000,
            'errors': {'exe': 'Unavailable', 'cmdline': 'Unavailable'},
        }
        probe = FakeProbe([], [blank_grok], {}, boot_age=10000.0)

        _report, service = self.build_one('grok-bot', probe)

        self.assertEqual(pbh.STATUS_AUTH, service['status'])
        self.assertEqual(1, service['matchingProcessCount'])

    def test_identity_output_masks_secret_like_command_fragments(self):
        spec = pbh.SERVICE_CATALOG['spring-main']
        proc = process(
            100,
            cmdline='java.exe @run/g2-runtime/runs/main-x/java.args --token=abcdef123456789',
        )
        identity = pbh.assess_identity(spec, proc)
        self.assertNotIn('abcdef123456789', identity['commandExcerpt'])
        self.assertIn('***MASKED***', identity['commandExcerpt'])

    def test_blank_cim_identity_is_auth_hold_not_positive_foreign_conflict(self):
        unavailable = {
            'pid': 6220,
            'ppid': 1,
            'name': 'node.exe',
            'exe': '',
            'cmdline': '',
            'cwd': '',
            'create_time': time.time() - 1000,
            'errors': {'exe': 'Unavailable', 'cmdline': 'Unavailable'},
        }
        probe = FakeProbe([listener(18790, 6220)], [unavailable], {})

        _report, service = self.build_one('memhub', probe)

        self.assertEqual(pbh.STATUS_AUTH, service['status'])
        self.assertNotEqual(pbh.STATUS_FOREIGN, service['status'])
        self.assertIn('process-inspection-access-denied', service['summary'])

    def test_receipt_same_pid_with_older_start_time_is_pid_reuse_conflict(self):
        rows, proc = self.spring_rows(pid=100, age=10.0)
        stale_created = dt.datetime.fromtimestamp(time.time() - 1000, tz=dt.timezone.utc).isoformat().replace('+00:00', 'Z')
        probe = FakeProbe(rows, [proc], self.spring_http())

        with mock.patch.object(pbh, 'read_runtime_receipt', return_value={'pid': 100, 'created': stale_created}):
            _report, service = self.build_one('spring-main', probe)

        self.assertEqual(pbh.STATUS_FOREIGN, service['status'])
        self.assertEqual('runtime-receipt-startTime-mismatch', service.get('identityProblem'))
        self.assertEqual([], probe.http_calls)

    def test_receipt_time_parser_accepts_windows_seven_digit_fraction(self):
        epoch = pbh.parse_receipt_time('2026-11-27T09:50:59.9667620Z')
        self.assertIsNotNone(epoch)
        aligned = pbh.receipt_alignment(
            {'pid': 100, 'created': '2026-11-27T09:50:59.9667620Z'},
            {'pid': 100, 'startTimeEpoch': epoch},
        )
        self.assertEqual('aligned', aligned['alignment'])

    def _devin_probe(self):
        return FakeProbe(
            [],
            [],
            {},
            boot_age=10000.0,
            scheduled_tasks={
                'DevinDispatchWatch': {'exists': True, 'state': 'Ready', 'enabled': True, 'lastResult': 0},
            },
        )

    def test_devin_healthy_idle_with_backlog_confirm_only_is_healthy(self):
        probe = self._devin_probe()
        pool = {
            'ok': True,
            'tickerAlive': 41360,
            'states': {'NEEDS_CONFIRM': 184, 'DELIVERY_UNKNOWN': 59},
            'activeByProvider': {},
            'devin': {'hostActive': 0, 'accountPaused': False, 'nextEligibleAtUtc': None},
        }
        outcome = {'exitCode': 0, 'stdout': json.dumps(pool), 'stderr': '', 'elapsedMs': 5}
        with mock.patch.object(pbh, 'run_probe_command', return_value=outcome):
            report, service = self.build_one('devin', probe)
        self.assertEqual(pbh.STATUS_HEALTHY, service['status'])
        self.assertTrue(service.get('idleConfirmed'))
        self.assertEqual(0, service['matchingProcessCount'])
        self.assertEqual(0, pbh.compute_exit_code(report))

    def test_devin_valid_pool_hold_is_auth_hold_not_process_missing(self):
        now = time.time()
        probe = self._devin_probe()
        pool = {
            'ok': True,
            'tickerAlive': 41360,
            'states': {'PENDING': 2},
            'activeByProvider': {},
            'devin': {'hostActive': 0, 'accountPaused': True, 'nextEligibleAtUtc': utc_iso(now + 120)},
        }
        outcome = {'exitCode': 0, 'stdout': json.dumps(pool), 'stderr': '', 'elapsedMs': 5}
        with mock.patch.object(pbh, 'run_probe_command', return_value=outcome):
            report, service = self.build_one('devin', probe)
        self.assertEqual(pbh.STATUS_AUTH, service['status'])
        self.assertEqual(pbh.USABILITY_AUTH_OR_RATE_HOLD, service['classification'])
        self.assertEqual('devin-sub-pool-status', service['hold']['source'])
        self.assertNotIn(service['status'], ('foreign_port_conflict', 'timeout', 'listener_missing', 'process_missing', 'http_error', 'identity_unverified', 'probe_error'))
        self.assertEqual(2, pbh.compute_exit_code(report))

    def test_devin_expired_hold_or_pool_error_stays_process_missing(self):
        now = time.time()
        probe = self._devin_probe()
        expired_pending = {
            'ok': True,
            'tickerAlive': 41360,
            'states': {'PENDING': 1},
            'activeByProvider': {},
            'devin': {'hostActive': 0, 'accountPaused': False, 'nextEligibleAtUtc': utc_iso(now - 60)},
        }
        for outcome in (
            {'exitCode': 0, 'stdout': json.dumps(expired_pending), 'stderr': '', 'elapsedMs': 5},
            {'exitCode': 1, 'stdout': '', 'stderr': 'failed', 'elapsedMs': 5},
        ):
            with mock.patch.object(pbh, 'run_probe_command', return_value=outcome):
                report, service = self.build_one('devin', probe)
            self.assertEqual(pbh.STATUS_PROCESS_MISSING, service['status'])
            self.assertEqual(2, pbh.compute_exit_code(report))

    def test_devin_queued_runnable_work_without_process_stays_process_missing(self):
        probe = self._devin_probe()
        pool = {
            'ok': True,
            'tickerAlive': 41360,
            'states': {'DISPATCHING': 1},
            'activeByProvider': {'devin': 0},
            'devin': {'hostActive': 0, 'accountPaused': False, 'nextEligibleAtUtc': None},
        }
        outcome = {'exitCode': 0, 'stdout': json.dumps(pool), 'stderr': '', 'elapsedMs': 5}
        with mock.patch.object(pbh, 'run_probe_command', return_value=outcome):
            report, service = self.build_one('devin', probe)
        self.assertEqual(pbh.STATUS_PROCESS_MISSING, service['status'])
        self.assertEqual(2, pbh.compute_exit_code(report))

    def test_devin_incomplete_invalid_or_expired_paused_pool_rejects_idle_and_hold(self):
        now = time.time()
        probe = self._devin_probe()
        bad_payloads = [
            {'ok': True},
            {
                'ok': True,
                'states': {'PENDING': 0},
                'activeByProvider': {},
                'devin': {'hostActive': None, 'accountPaused': False, 'nextEligibleAtUtc': None},
            },
            {
                'ok': True,
                'states': {'PENDING': 'bad'},
                'activeByProvider': {},
                'devin': {'hostActive': 0, 'accountPaused': False, 'nextEligibleAtUtc': None},
            },
            {
                'ok': True,
                'states': {'PENDING': 0},
                'activeByProvider': {},
                'devin': {'hostActive': 0, 'accountPaused': True, 'nextEligibleAtUtc': utc_iso(now - 60)},
            },
            {
                'ok': True,
                'states': {'PENDING': 0},
                'activeByProvider': {},
                'devin': {'hostActive': None, 'accountPaused': False, 'nextEligibleAtUtc': utc_iso(now + 120)},
            },
            {
                'ok': True,
                'states': {'PENDING': 'bad'},
                'activeByProvider': {},
                'devin': {'hostActive': 0, 'accountPaused': False, 'nextEligibleAtUtc': utc_iso(now + 120)},
            },
        ]
        for payload in bad_payloads:
            outcome = {'exitCode': 0, 'stdout': json.dumps(payload), 'stderr': '', 'elapsedMs': 5}
            with mock.patch.object(pbh, 'run_probe_command', return_value=outcome):
                report, service = self.build_one('devin', probe)
            self.assertEqual(pbh.STATUS_PROCESS_MISSING, service['status'], payload)
            self.assertEqual(2, pbh.compute_exit_code(report))


class PostBoot03CliTest(unittest.TestCase):
    def test_json_cli_output_is_machine_readable_and_tier_filter_selects(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = pbh.main(['--json', '--tier', '3', '--service', 'memhub'], probe=probe)
        payload = json.loads(out.getvalue())
        self.assertEqual(0, code)
        self.assertEqual(pbh.SCHEMA, payload['schema'])
        self.assertEqual([3], payload['tiers'])
        self.assertEqual(['memhub'], [row['key'] for row in payload['services']])
        self.assertEqual(pbh.STATUS_ON_DEMAND_INACTIVE, payload['services'][0]['status'])

    def test_tier_filter_selects_multiple_tiers_without_live_probe(self):
        probe = FakeProbe([], [], {}, boot_age=10000.0)
        report = pbh.build_report(probe=probe, tiers=[3, 4])
        self.assertEqual({3, 4}, {row['tier'] for row in report['services']})
        keys = {row['key'] for row in report['services']}
        self.assertIn('openclaw-gateway', keys)
        self.assertIn('hashverify', keys)
        self.assertNotIn('spring-main', keys)


if __name__ == '__main__':
    unittest.main()
