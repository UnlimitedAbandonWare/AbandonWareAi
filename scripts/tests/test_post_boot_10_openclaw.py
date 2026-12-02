import base64
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

SCRIPT = ROOT / 'scripts' / 'post_boot_openclaw_probe.py'
CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'openclaw.json'

spec = importlib.util.spec_from_file_location('post_boot_openclaw_probe_candidate', SCRIPT)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

import startup_manifest


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def listener(port, pid, address='127.0.0.1'):
    return {'port': port, 'address': address, 'pid': pid}


def process(pid, name='node.exe', exe='C:/Program Files/nodejs/node.exe', cmdline=None, age=1000.0, errors=None):
    if cmdline is None:
        cmdline = 'node.exe C:/Users/nninn/AppData/Roaming/npm/node_modules/openclaw/dist/index.js gateway --port 18789'
    return {
        'pid': pid,
        'ppid': 1,
        'name': name,
        'exe': exe,
        'cmdline': cmdline,
        'cwd': '',
        'create_time': time.time() - age,
        'errors': errors or {},
    }


def correct_task():
    return {
        'TaskName': 'OpenClaw Gateway',
        'TaskPath': '\\',
        'State': 'Ready',
        'Hidden': True,
        'MultipleInstances': 'IgnoreNew',
        'Actions': [{
            'Execute': 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe',
            'Arguments': '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\\Users\\nninn\\.openclaw\\Start-OpenClawGatewayHidden.ps1"',
            'WorkingDirectory': 'C:\\Users\\nninn\\.openclaw',
        }],
        'Triggers': [{'Type': 'MSFT_TaskLogonTrigger', 'Enabled': True}],
    }


def handshake_timeout():
    return {
        'method': 'websocket-upgrade',
        'plainHttpGet': False,
        'ok': False,
        'responded': False,
        'httpStatus': None,
        'classification': 'no-response-timeout',
        'errorKind': 'timeout',
        'error': 'timeout',
        'elapsedMs': 150,
    }


def handshake_accepted():
    return {
        'method': 'websocket-upgrade',
        'plainHttpGet': False,
        'ok': True,
        'responded': True,
        'httpStatus': 101,
        'classification': 'websocket-accepted',
        'errorKind': None,
        'error': None,
        'elapsedMs': 3,
    }


class FakeInspector:
    def __init__(self, listeners=None, processes=None, handshakes=None, tasks=None, shortcuts=None, script_exists=True):
        self.listener_rows = list(listeners or [])
        self.process_rows = list(processes or [])
        self.handshakes = dict(handshakes or {})
        self.task_rows = list(tasks if tasks is not None else [correct_task()])
        self.shortcut_rows = list(shortcuts or [])
        self.script_exists = script_exists
        self.tcp_calls = []
        self.ws_calls = []
        self.listener_requests = []

    def listeners(self, ports):
        wanted = {int(port) for port in ports}
        self.listener_requests.append(sorted(wanted))
        return [row for row in self.listener_rows if int(row.get('port') or 0) in wanted]

    def scan_processes(self):
        return list(self.process_rows)

    def boot_time(self):
        return time.time() - 10000.0

    def tcp_connect(self, host, port, timeout=0.75):
        self.tcp_calls.append((host, int(port)))
        return {'ok': True, 'elapsedMs': 1}

    def websocket_handshake(self, host, port, timeout=1.5, path='/'):
        self.ws_calls.append((host, int(port), path))
        outcome = dict(self.handshakes.get(int(port), handshake_accepted()))
        outcome.setdefault('host', host)
        outcome.setdefault('port', int(port))
        return outcome

    def scheduled_tasks(self):
        return list(self.task_rows)

    def startup_shortcuts(self, shortcut_name):
        return list(self.shortcut_rows)

    def file_exists(self, path):
        return self.script_exists


class OneShotTcpServer:
    def __init__(self, mode):
        self.mode = mode
        self.request_text = ''
        self.error = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.sock.settimeout(2.0)
        self.port = int(self.sock.getsockname()[1])
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def _read_headers(self, conn):
        data = b''
        while b'\r\n\r\n' not in data and len(data) < 16384:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        self.request_text = data.decode('iso-8859-1', errors='replace')

    def _serve(self):
        try:
            conn, _addr = self.sock.accept()
            with conn:
                conn.settimeout(2.0)
                self._read_headers(conn)
                if self.mode == 'accept':
                    key = ''
                    for line in self.request_text.split('\r\n'):
                        if line.lower().startswith('sec-websocket-key:'):
                            key = line.split(':', 1)[1].strip()
                            break
                    accept = base64.b64encode(
                        hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode('ascii')).digest()
                    ).decode('ascii')
                    response = (
                        'HTTP/1.1 101 Switching Protocols\r\n'
                        'Upgrade: websocket\r\n'
                        'Connection: Upgrade\r\n'
                        f'Sec-WebSocket-Accept: {accept}\r\n'
                        '\r\n'
                    )
                    conn.sendall(response.encode('ascii'))
                elif self.mode == 'http-response':
                    conn.sendall(b'HTTP/1.1 426 Upgrade Required\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                elif self.mode == 'idle':
                    time.sleep(0.6)
        except (OSError, socket.timeout) as exc:
            self.error = type(exc).__name__

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=2.0)


class TestPostBoot10OpenClaw(unittest.TestCase):
    def test_descriptor_hidden_singleton_ws_probe_and_no_duplicate_lnk_contract(self):
        raw = CONFIG.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), 'openclaw.json must be UTF-8 without BOM')
        config = json.loads(raw.decode('utf-8'))
        self.assertEqual('post-boot-startup-dropin/v1', config['schema'])
        self.assertEqual('2026-11-27', config['version'])
        self.assertEqual(1, len(config['services']))
        service = config['services'][0]
        self.assertEqual('openclaw-gateway', service['id'])
        self.assertEqual('OpenClaw Gateway', service['name'])
        self.assertEqual('tier3_on_demand', service['tier'])
        self.assertEqual('services', service['phase'])
        self.assertEqual(310, service['order'])
        self.assertTrue(service['enabled'])
        self.assertEqual('on-demand', service['startPolicy'])
        self.assertEqual([], service['dependsOn'])
        self.assertEqual(
            {'requiresNetwork': True, 'requiresAuth': True, 'windowless': True},
            service['conditions'],
        )
        self.assertEqual(
            [
                {'port': 18789, 'protocol': 'tcp', 'required': True, 'role': 'gateway-primary'},
                {'port': 18791, 'protocol': 'tcp', 'required': True, 'role': 'gateway-secondary'},
            ],
            service['ports'],
        )
        self.assertEqual(2, service['retry']['maxAttempts'])
        self.assertEqual(10, service['retry']['initialDelaySeconds'])
        self.assertEqual(60, service['retry']['maxDelaySeconds'])
        self.assertEqual(2, service['retry']['backoffMultiplier'])
        self.assertFalse(service['retry']['jitter'])

        launcher = service['launcher']
        self.assertEqual('powershell-hidden', launcher['kind'])
        self.assertEqual('C:/Users/nninn/.openclaw/Start-OpenClawGatewayHidden.ps1', launcher['script'])
        self.assertEqual('C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe', launcher['executable'])
        self.assertIn('-WindowStyle', launcher['arguments'])
        self.assertIn('Hidden', launcher['arguments'])
        self.assertIn('-File', launcher['arguments'])
        self.assertIn(launcher['script'], launcher['arguments'])
        self.assertEqual('hidden', launcher['windowStyle'])
        self.assertTrue(launcher['neverReadScriptContents'])
        self.assertNotIn('cmd.exe', json.dumps(launcher).lower())
        self.assertNotIn('.bat', json.dumps(launcher).lower())

        probe = service['probe']
        self.assertEqual('scripts/post_boot_openclaw_probe.py', probe['script'])
        self.assertTrue(probe['tcpConnect'])
        self.assertTrue(probe['webSocketHandshake'])
        self.assertFalse(probe['plainIdleHttpGet'])
        self.assertEqual([401, 403, 429], probe['authHttpStatusesNoRetry'])
        self.assertTrue(probe['pidIdentityRequired'])
        self.assertTrue(probe['commandLineOwnershipRequired'])

        single = service['singleInstance']
        self.assertTrue(single['reuseLiveMatchingPid'])
        self.assertTrue(single['neverKillOrModifyExistingProcess'])
        self.assertEqual(['openclaw', 'gateway'], single['commandLineMustInclude'])

        task = service['scheduledTask']
        self.assertEqual('OpenClaw Gateway', task['name'])
        self.assertEqual('IgnoreNew', task['multipleInstances'])
        self.assertTrue(task['hidden'])
        self.assertTrue(task['windowless'])
        self.assertEqual('logon', task['trigger'])
        self.assertIn('-WindowStyle Hidden', task['action']['arguments'])
        self.assertIn('Start-OpenClawGatewayHidden.ps1', task['action']['arguments'])
        self.assertEqual('C:/Users/nninn/.openclaw', task['action']['workingDirectory'])

        replaced = {row['name']: row for row in service['replaces']}
        self.assertIn('OpenClaw Gateway.lnk', replaced)
        self.assertEqual('startupShortcut', replaced['OpenClaw Gateway.lnk']['type'])
        self.assertEqual('quarantine-after-cutover', replaced['OpenClaw Gateway.lnk']['action'])
        safety = json.dumps(service['safetyInvariants']).lower()
        self.assertIn('never kill', safety)
        self.assertIn('plain idle http get', safety)
        self.assertIn('visible console', safety)
        self.assertIn('openclaw gateway.lnk', safety)

    def test_manifest_dropin_loads_with_startup_manifest_loader(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / 'configs'
            dropin_dir = config_dir / 'startup.d'
            dropin_dir.mkdir(parents=True)
            master = {
                'schema': 'post-boot-startup-manifest/v1',
                'services': [],
            }
            (config_dir / 'startup.json').write_text(json.dumps(master), encoding='utf-8')
            (dropin_dir / 'openclaw.json').write_text(CONFIG.read_text(encoding='utf-8'), encoding='utf-8')

            self.assertEqual([], startup_manifest.validate_manifest(config_dir))
            loaded = startup_manifest.load_manifest(config_dir)
            service = loaded.service_map['openclaw-gateway']
            self.assertEqual('tier3_on_demand', service.tier)
            self.assertEqual('services', service.phase)
            self.assertTrue(service.conditions.windowless)
            self.assertTrue(service.conditions.requires_network)
            self.assertTrue(service.conditions.requires_auth)
            self.assertEqual((18789, 18791), tuple(row.port for row in service.ports))
            self.assertEqual(('openclaw-gateway',), loaded.execution_order)

    def test_websocket_handshake_accepted_and_is_not_plain_idle_get(self):
        server = OneShotTcpServer('accept').start()
        try:
            outcome = mod.websocket_handshake('127.0.0.1', server.port, timeout=1.5)
        finally:
            server.close()
        self.assertIsNone(server.error)
        self.assertTrue(outcome['ok'], outcome)
        self.assertTrue(outcome['responded'])
        self.assertEqual(101, outcome['httpStatus'])
        self.assertEqual('websocket-accepted', outcome['classification'])
        self.assertTrue(outcome['secWebSocketAcceptMatched'])
        self.assertFalse(outcome['plainHttpGet'])
        lowered = server.request_text.lower()
        self.assertIn('get / http/1.1', lowered)
        self.assertIn('upgrade: websocket', lowered)
        self.assertIn('sec-websocket-key:', lowered)
        self.assertIn('sec-websocket-version: 13', lowered)

    def test_http_response_to_upgrade_is_bounded_evidence(self):
        server = OneShotTcpServer('http-response').start()
        try:
            outcome = mod.websocket_handshake('127.0.0.1', server.port, timeout=1.5)
        finally:
            server.close()
        self.assertFalse(outcome['ok'])
        self.assertTrue(outcome['responded'])
        self.assertEqual(426, outcome['httpStatus'])
        self.assertEqual('http-response', outcome['classification'])
        self.assertIsNone(outcome['errorKind'])

    def test_idle_tcp_server_handshake_timeout_is_bounded_and_not_fatal_by_itself(self):
        server = OneShotTcpServer('idle').start()
        started = time.monotonic()
        try:
            outcome = mod.websocket_handshake('127.0.0.1', server.port, timeout=0.15)
        finally:
            elapsed = time.monotonic() - started
            server.close()
        self.assertFalse(outcome['ok'])
        self.assertFalse(outcome['responded'])
        self.assertEqual('timeout', outcome['errorKind'])
        self.assertEqual('no-response-timeout', outcome['classification'])
        self.assertLess(elapsed, 1.0)

    def test_both_tcp_ports_same_verified_node_owner_is_healthy_even_if_ws_idle(self):
        proc = process(200)
        rows = [listener(18789, 200), listener(18791, 200)]
        outcomes = {18789: handshake_timeout(), 18791: handshake_timeout()}
        probe = FakeInspector(rows, [proc], outcomes)

        report = mod.build_report(inspector=probe)

        self.assertEqual(mod.pbh.STATUS_HEALTHY, report['service']['status'])
        self.assertEqual(mod.pbh.STATUS_HEALTHY, report['status'])
        self.assertEqual(0, report['exitCode'])
        self.assertEqual([( '127.0.0.1', 18789), ('127.0.0.1', 18791)], probe.tcp_calls)
        self.assertEqual([( '127.0.0.1', 18789, '/'), ('127.0.0.1', 18791, '/')], probe.ws_calls)
        self.assertEqual('pass', report['launchContract']['status'])
        self.assertTrue(all(row['plainHttpGet'] is False for row in report['webSocket']))
        self.assertFalse(hasattr(probe, 'http'), 'OpenClaw probe must not use the plain HTTP GET adapter')

    def test_auth_handshake_response_is_recorded_once_without_retry_or_failure(self):
        auth = handshake_accepted()
        auth.update({
            'ok': False,
            'httpStatus': 401,
            'classification': 'auth-hold-no-retry',
        })
        probe = FakeInspector(
            [listener(18789, 200), listener(18791, 200)],
            [process(200)],
            {18789: auth, 18791: auth},
        )

        report = mod.build_report(inspector=probe)

        self.assertEqual(0, report['exitCode'])
        self.assertEqual(1, probe.ws_calls.count(('127.0.0.1', 18789, '/')))
        self.assertEqual(1, probe.ws_calls.count(('127.0.0.1', 18791, '/')))
        self.assertEqual(['auth-hold-no-retry', 'auth-hold-no-retry'], [row['classification'] for row in report['webSocket']])

    def test_foreign_executable_or_command_on_owned_ports_is_conflict(self):
        foreign = process(
            200,
            name='python.exe',
            exe='C:/python/python.exe',
            cmdline='python.exe totally-unrelated.py',
        )
        probe = FakeInspector([listener(18789, 200), listener(18791, 200)], [foreign])

        report = mod.build_report(inspector=probe)

        self.assertEqual(mod.pbh.STATUS_FOREIGN, report['service']['status'])
        self.assertEqual(mod.pbh.STATUS_FOREIGN, report['status'])
        self.assertEqual(2, report['exitCode'])
        self.assertIn('owner-executable-or-command-mismatch', report['summary'])

    def test_distinct_port_owners_are_conflict_even_when_both_are_openclaw_processes(self):
        first = process(200)
        second = process(201)
        probe = FakeInspector([listener(18789, 200), listener(18791, 201)], [first, second])

        report = mod.build_report(inspector=probe)

        self.assertEqual(mod.pbh.STATUS_FOREIGN, report['status'])
        self.assertEqual(2, report['exitCode'])
        self.assertTrue(any(row.get('problem') == 'expected-ports-have-no-common-owner-pid' for row in report['service']['ports']))

    def test_missing_gateway_is_on_demand_inactive_when_launch_contract_is_clean(self):
        probe = FakeInspector([], [], {})

        report = mod.build_report(inspector=probe)

        self.assertEqual(mod.pbh.STATUS_ON_DEMAND_INACTIVE, report['service']['status'])
        self.assertEqual(mod.pbh.STATUS_ON_DEMAND_INACTIVE, report['status'])
        self.assertEqual(0, report['exitCode'])
        self.assertEqual([], probe.ws_calls)
        self.assertEqual(['not-run-listener-missing', 'not-run-listener-missing'], [row['classification'] for row in report['webSocket']])

    def test_duplicate_startup_shortcut_holds_even_when_gateway_is_inactive(self):
        shortcut = {
            'scope': 'user',
            'name': 'OpenClaw Gateway.lnk',
            'path': 'C:/Users/nninn/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/OpenClaw Gateway.lnk',
        }
        probe = FakeInspector([], [], {}, shortcuts=[shortcut])

        report = mod.build_report(inspector=probe)

        self.assertEqual(mod.STATUS_LAUNCH_CONTRACT_HOLD, report['status'])
        self.assertEqual(2, report['exitCode'])
        self.assertIn('duplicate-startup-shortcut', report['launchContract']['problems'])
        self.assertEqual(1, report['launchContract']['startupShortcutCount'])

    def test_duplicate_or_visible_task_action_and_wrong_singleton_settings_are_contract_problems(self):
        wrong = copy.deepcopy(correct_task())
        wrong['Hidden'] = False
        wrong['MultipleInstances'] = 'Parallel'
        wrong['Actions'][0]['Arguments'] = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\\Users\\nninn\\.openclaw\\Start-OpenClawGatewayHidden.ps1"'
        duplicate = copy.deepcopy(correct_task())
        duplicate['TaskName'] = 'OpenClaw Gateway duplicate'

        launch = mod.assess_launch_contract([wrong, duplicate], [], True)

        self.assertEqual('attention', launch['status'])
        self.assertIn('duplicate-scheduled-tasks', launch['problems'])
        self.assertIn('scheduled-task-action-not-windowless', launch['problems'])
        self.assertIn('scheduled-task-multiple-instances-not-ignorenew', launch['problems'])
        self.assertIn('task-object-not-hidden-windowless-action-still-verified', launch['warnings'])

    def test_missing_launcher_script_or_task_is_reported_without_mutation(self):
        launch = mod.assess_launch_contract([], [], False)
        self.assertEqual('attention', launch['status'])
        self.assertIn('scheduled-task-missing', launch['problems'])
        self.assertIn('launcher-script-missing', launch['problems'])

    def test_identity_output_masks_secret_like_command_fragments(self):
        secret_value = 'abcdef123456789'
        proc = process(200, cmdline='node.exe openclaw gateway --token=' + secret_value)
        probe = FakeInspector([listener(18789, 200), listener(18791, 200)], [proc])

        report = mod.build_report(inspector=probe)
        rendered = json.dumps(report, ensure_ascii=False)

        self.assertNotIn(secret_value, rendered)
        self.assertIn('***MASKED***', rendered)

    def test_json_cli_output_is_machine_readable(self):
        proc = process(200)
        probe = FakeInspector([listener(18789, 200), listener(18791, 200)], [proc])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mod.main(['--json'], inspector=probe)
        payload = json.loads(out.getvalue())

        self.assertEqual(0, code)
        self.assertEqual(mod.SCHEMA, payload['schemaVersion'])
        self.assertEqual([18789, 18791], payload['portsRequested'])
        self.assertEqual('healthy', payload['status'])
        self.assertEqual('pass', payload['launchContract']['status'])


if __name__ == '__main__':
    unittest.main()
