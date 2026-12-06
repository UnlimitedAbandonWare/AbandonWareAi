import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_hubs_ctl.ps1'
CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'hubs.json'
EXPECTED_HUBS = ['MemHub', 'MemHubWaveRunner', 'GrokBot-RationaleHub']
POWERSHELL = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


def write_json(path, obj):
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        json.dump(obj, handle, indent=2)
        handle.write('\n')


def legacy_task_xml(name):
    user = r'DESKTOP-M5NOV6K\nninn'
    if name == 'GrokBot-RationaleHub':
        logon_type = 'InteractiveToken'
        triggers = (
            '    <LogonTrigger><UserId>%s</UserId></LogonTrigger>\n'
            '    <TimeTrigger><StartBoundary>2026-11-10T11:55:56+09:00</StartBoundary>'
            '<Repetition><Interval>PT5M</Interval><StopAtDurationEnd>true</StopAtDurationEnd></Repetition></TimeTrigger>'
        ) % xml_escape(user)
        command = r'C:\AbandonWare\demo-1\demo-1\src\scripts\rationale_hub\run_hub.ps1'
    else:
        logon_type = 'S4U'
        triggers = (
            '    <BootTrigger />\n'
            '    <LogonTrigger><UserId>%s</UserId></LogonTrigger>'
        ) % xml_escape(user)
        if name == 'MemHub':
            command = r'C:\Users\nninn\grokbot-tools\memhub\scripts\supervisor.ps1'
        else:
            command = r'C:\AbandonWare\demo-1\demo-1\src\var\memhub\scripts\wave-runner.ps1'
    arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s"' % command
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><URI>\\%s</URI></RegistrationInfo>
  <Principals><Principal id="Author"><UserId>%s</UserId><LogonType>%s</LogonType></Principal></Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <RestartOnFailure><Count>999</Count><Interval>PT1M</Interval></RestartOnFailure>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
  </Settings>
  <Triggers>
%s
  </Triggers>
  <Actions Context="Author"><Exec><Command>%s</Command><Arguments>%s</Arguments></Exec></Actions>
</Task>
""" % (xml_escape(name), xml_escape(user), logon_type, triggers, xml_escape(POWERSHELL), xml_escape(arguments))


def write_mock_scheduler(path):
    store = {'schema': 'mock-scheduler/v1', 'tasks': {}}
    for name in EXPECTED_HUBS:
        store['tasks'][name] = {
            'xml': legacy_task_xml(name),
            'state': 'Running',
            'enabled': True,
        }
    write_json(path, store)
    return path


def replacement_contract():
    return {
        'singleLogonTriggerOnly': True,
        'forbiddenTriggerTypes': ['BootTrigger', 'TimeTrigger'],
        'forbiddenLogonTypes': ['S4U'],
        'principalLogonType': 'InteractiveToken',
        'runLevel': 'LeastPrivilege',
        'multipleInstancesPolicy': 'IgnoreNew',
        'restartOnFailureCount': 0,
        'hidden': True,
        'startWhenAvailable': True,
        'executionTimeLimit': 'PT0S',
    }


def behavior_hub(name, healthy, directory, depends_on=None):
    needle = 'pb13-not-running-' + uuid.uuid4().hex
    return {
        'name': name,
        'taskName': name,
        'dependsOn': list(depends_on or []),
        'health': {'kind': 'static', 'healthy': bool(healthy), 'required': True},
        'launcher': {
            'execute': POWERSHELL,
            'arguments': '-NoProfile -NonInteractive -WindowStyle Hidden -Command exit 0',
            'workingDirectory': str(ROOT),
            'processMatchAny': [needle],
        },
        'schedule': {
            'replaceTask': True,
            'trigger': 'logon',
            'logonDelay': 'PT1S',
            'restartOnFailureCount': 0,
        },
    }


def write_behavior_config(path, directory, hubs, max_attempts=1):
    config = {
        'schema': 'post-boot-hubs-owner/v1',
        'version': 'test',
        'projectRoot': str(ROOT),
        'owner': {
            'script': 'scripts\\post_boot_hubs_ctl.ps1',
            'restartGuardScript': 'scripts\\post_boot_restart_guard.py',
            'restartGuardState': str(Path(directory) / 'restart-guard-state.json'),
            'stateRoot': 'state',
            'backupRoot': 'backup',
            'windowless': True,
            'retriggerError': {
                'decimal': 2147946720,
                'hex': '0x800710E0',
                'prevention': 'test',
            },
        },
        'restartGuard': {
            'maxAttempts': max_attempts,
            'windowMinutes': 30,
            'healthyClearMinutes': 10,
            'pollSeconds': 1,
            'fatalAuthCodes': [401, 403, 429],
            'preserveFatalHoldsAcrossBoots': True,
        },
        'healthPolicy': {
            'attachWhenHealthy': True,
            'attachWhenLauncherAlreadyStarting': True,
            'requireDependenciesHealthy': True,
            'verifyTimeoutSeconds': 1,
            'verifyIntervalSeconds': 1,
        },
        'replacementContract': replacement_contract(),
        'testMode': {'allowStaticHealth': True},
        'hubs': hubs,
    }
    write_json(path, config)
    return path


class TestPostBoot13Hubs(unittest.TestCase):
    def run_ctl(self, args, timeout=60):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def test_config_contract_names_health_dependencies_and_windowless_launchers(self):
        config = load_json(CONFIG)
        self.assertEqual('post-boot-hubs-owner/v1', config['schema'])
        self.assertEqual(str(ROOT), config['projectRoot'])
        self.assertEqual('scripts\\post_boot_restart_guard.py', config['owner']['restartGuardScript'])
        self.assertEqual('var\\post-boot-restart-guard\\state.json', config['owner']['restartGuardState'])
        self.assertEqual(EXPECTED_HUBS, [row['name'] for row in config['hubs']])
        hubs = {row['name']: row for row in config['hubs']}
        self.assertEqual([], hubs['MemHub']['dependsOn'])
        self.assertEqual(['MemHub'], hubs['MemHubWaveRunner']['dependsOn'])
        self.assertEqual([], hubs['GrokBot-RationaleHub']['dependsOn'])
        self.assertEqual('http://127.0.0.1:18790/health', hubs['MemHub']['health']['url'])
        self.assertEqual('http://127.0.0.1:18310/healthz', hubs['GrokBot-RationaleHub']['health']['url'])
        self.assertEqual('process', hubs['MemHubWaveRunner']['health']['kind'])
        self.assertIn('wave-runner.ps1', hubs['MemHubWaveRunner']['health']['commandLineContains'])

        contract = config['replacementContract']
        self.assertTrue(contract['singleLogonTriggerOnly'])
        self.assertEqual(['BootTrigger', 'TimeTrigger'], contract['forbiddenTriggerTypes'])
        self.assertEqual(['S4U'], contract['forbiddenLogonTypes'])
        self.assertEqual('InteractiveToken', contract['principalLogonType'])
        self.assertEqual('LeastPrivilege', contract['runLevel'])
        self.assertEqual('IgnoreNew', contract['multipleInstancesPolicy'])
        self.assertEqual(0, contract['restartOnFailureCount'])
        self.assertTrue(contract['hidden'])

        guard = config['restartGuard']
        self.assertEqual(3, guard['maxAttempts'])
        self.assertEqual(30, guard['windowMinutes'])
        self.assertEqual([401, 403, 429], guard['fatalAuthCodes'])
        self.assertNotEqual(999, guard['maxAttempts'])
        for row in config['hubs']:
            self.assertEqual(0, row['schedule']['restartOnFailureCount'], row['name'])
            self.assertEqual('logon', row['schedule']['trigger'], row['name'])
            self.assertIn('-WindowStyle Hidden', row['launcher']['arguments'], row['name'])
            self.assertEqual(2147946720, row['legacyObservation']['lastResult'], row['name'])
            self.assertEqual(999, row['legacyObservation']['restartCount'], row['name'])

    def test_script_static_safety_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for needle in ('[switch]$DryRun', '[switch]$Apply', '[switch]$Rollback', '[switch]$Ensure', '[switch]$Supervise'):
            self.assertIn(needle, text)
        for needle in (
            'attach-healthy', 'blocked-dependency', 'restart-budget-exhausted',
            'SUPERVISOR_ALREADY_ACTIVE', '0x800710E0', '2147946720', 'post_boot_hubs_ctl.ps1',
        ):
            self.assertIn(needle, text)
        self.assertLess(
            text.index('Write-FileAtomic -Path $xmlBackup'),
            text.index('Register-HubTaskXml $taskName $replacementXml'),
            'task XML backup must precede replacement registration',
        )
        self.assertIn('replacement-readback-noncompliant', text)
        self.assertIn("throw 'config-s4u-principal-forbidden'", text)
        self.assertNotIn('Unregister-ScheduledTask', text)
        self.assertNotIn('Stop-Process', text)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_powershell_parser_accepts_script(self):
        escaped = ps_quote(SCRIPT)
        command = (
            "$tokens=$null;$errors=$null;"
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped}',[ref]$tokens,[ref]$errors);"
            "if($errors.Count -gt 0){$errors | ForEach-Object { Write-Error ($_.Message) }; exit 1};"
            "Write-Output 'PARSE_OK'"
        )
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn('PARSE_OK', completed.stdout)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_dry_run_reports_legacy_overlap_without_mock_or_state_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mock_path = write_mock_scheduler(base / 'mock-scheduler.json')
            before_bytes = mock_path.read_bytes()
            state = base / 'state'
            completed = self.run_ctl(['-DryRun', '-MockSchedulerPath', mock_path, '-StateRoot', state])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertFalse(payload['mutated'])
            self.assertEqual(EXPECTED_HUBS, payload['dependencyOrder'])
            rows = {row['name']: row for row in payload['hubs']}
            self.assertEqual(set(EXPECTED_HUBS), set(rows))
            for name in EXPECTED_HUBS:
                self.assertEqual('replace', rows[name]['plannedAction'], name)
                self.assertIn('overlapping-trigger-set-0x800710E0-2147946720-risk', rows[name]['defects'], name)
                self.assertIn('unbounded-or-nonzero-restart-count-999', rows[name]['defects'], name)
                self.assertTrue(rows[name]['replacementPreviewCompliant'], name)
                self.assertEqual([], rows[name]['replacementPreviewProblems'], name)
            self.assertIn('s4u-principal-present', rows['MemHub']['defects'])
            self.assertIn('s4u-principal-present', rows['MemHubWaveRunner']['defects'])
            self.assertIn('time-trigger-present', rows['GrokBot-RationaleHub']['defects'])
            self.assertEqual(before_bytes, mock_path.read_bytes(), 'dry-run must not rewrite the mock scheduler catalog')
            self.assertFalse(state.exists(), 'dry-run must not create restart state')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_mock_apply_backs_up_and_replaces_with_single_hidden_logon_owner_tasks_then_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mock_path = write_mock_scheduler(base / 'mock-scheduler.json')
            state = base / 'state'
            backup = base / 'backup'
            completed = self.run_ctl(['-Apply', '-MockSchedulerPath', mock_path, '-StateRoot', state, '-BackupRoot', backup])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('APPLY_OK', payload['status'])
            self.assertEqual(3, payload['taskCounts']['replaced'])
            self.assertEqual(0, payload['taskCounts']['created'])
            self.assertTrue((backup / 'manifest.json').is_file())
            manifest = load_json(backup / 'manifest.json')
            self.assertEqual('completed', manifest['status'])
            self.assertEqual(3, len(manifest['tasks']))

            store = load_json(mock_path)
            for name in EXPECTED_HUBS:
                xml = store['tasks'][name]['xml']
                self.assertEqual(1, xml.count('<LogonTrigger>'), name)
                self.assertNotIn('<BootTrigger', xml, name)
                self.assertNotIn('<TimeTrigger', xml, name)
                self.assertNotIn('<RestartOnFailure>', xml, name)
                self.assertNotIn('<LogonType>S4U</LogonType>', xml, name)
                self.assertIn('<LogonType>InteractiveToken</LogonType>', xml, name)
                self.assertIn('<RunLevel>LeastPrivilege</RunLevel>', xml, name)
                self.assertIn('<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>', xml, name)
                self.assertIn('<Hidden>true</Hidden>', xml, name)
                self.assertIn('post_boot_hubs_ctl.ps1', xml, name)
                self.assertIn('-Supervise', xml, name)
                self.assertIn('-Only &quot;%s&quot;' % name, xml, name)
                self.assertIn('-WindowStyle Hidden', xml, name)
                backup_xml = (backup / 'tasks' / (name + '.xml')).read_text(encoding='utf-8')
                self.assertIn('<Count>999</Count>', backup_xml, name)
                self.assertTrue('<BootTrigger' in backup_xml or '<TimeTrigger' in backup_xml, name)

            rolled_back = self.run_ctl(['-Rollback', '-ManifestPath', backup / 'manifest.json', '-MockSchedulerPath', mock_path, '-StateRoot', state])
            self.assertEqual(0, rolled_back.returncode, rolled_back.stderr + rolled_back.stdout)
            rollback_payload = self.output_json(rolled_back)
            self.assertEqual('ROLLBACK_OK', rollback_payload['status'])
            restored = load_json(mock_path)
            self.assertIn('<BootTrigger', restored['tasks']['MemHub']['xml'])
            self.assertIn('<Count>999</Count>', restored['tasks']['MemHub']['xml'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_ensure_and_supervise_attach_healthy_without_starting_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            hub = behavior_hub('HealthyHub', True, base)
            config_path = write_behavior_config(base / 'hubs.json', base, [hub])
            state = base / 'state'
            completed = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('ENSURE_OK', payload['status'])
            self.assertEqual(1, payload['healthFirstAttachCount'])
            self.assertEqual(0, payload['startedCount'])
            self.assertEqual('attach-healthy', payload['results'][0]['action'])
            state_data = load_json(base / 'restart-guard-state.json')
            service_state = state_data['services']['HealthyHub']
            self.assertEqual([], service_state['restartEvents'])
            self.assertIsNotNone(service_state['healthySince'])
            self.assertNotIn('lastStartAtUtc', service_state)
            self.assertFalse((state / 'HealthyHub.state.json').exists(), 'central guard backend must own retry state')

            supervised = self.run_ctl([
                '-Supervise', '-Only', 'HealthyHub', '-ConfigPath', config_path,
                '-StateRoot', state, '-MaxIterations', '1', '-PollSeconds', '1',
            ])
            self.assertEqual(0, supervised.returncode, supervised.stderr + supervised.stdout)
            supervise_payload = self.output_json(supervised)
            self.assertEqual('SUPERVISE_OK', supervise_payload['status'])
            self.assertEqual('attach-healthy', supervise_payload['lastPass'][0]['action'])
            state_after = load_json(base / 'restart-guard-state.json')
            self.assertEqual([], state_after['services']['HealthyHub']['restartEvents'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_dependency_order_blocks_wave_until_memhub_healthy_and_restart_guard_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dep = behavior_hub('DepHub', False, base)
            wave = behavior_hub('WaveHub', False, base, depends_on=['DepHub'])
            config_path = write_behavior_config(base / 'hubs.json', base, [dep, wave], max_attempts=1)
            state = base / 'state'

            first = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, first.returncode, first.stderr + first.stdout)
            first_payload = self.output_json(first)
            self.assertEqual(['DepHub', 'WaveHub'], [row['name'] for row in first_payload['results']])
            self.assertEqual('started', first_payload['results'][0]['action'])
            self.assertEqual('blocked-dependency', first_payload['results'][1]['action'])
            self.assertEqual(1, first_payload['startedCount'])
            self.assertEqual(1, first_payload['dependencyBlockedCount'])

            second = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, second.returncode, second.stderr + second.stdout)
            second_payload = self.output_json(second)
            self.assertEqual('restart-hold', second_payload['results'][0]['action'])
            self.assertEqual('blocked-dependency', second_payload['results'][1]['action'])
            self.assertEqual(1, second_payload['restartHeldCount'])
            self.assertEqual(0, second_payload['startedCount'])
            guard_state = load_json(base / 'restart-guard-state.json')
            dep_state = guard_state['services']['DepHub']
            self.assertEqual('HOLD_UNRECOVERABLE', dep_state['status'])
            self.assertEqual(1, len(dep_state['restartEvents']))
            self.assertEqual('post_boot_hubs_owner', dep_state['restartEvents'][0]['reason'])
            self.assertEqual('restart_budget_exhausted', dep_state['hold']['reason'])
            self.assertEqual('HOLD_UNRECOVERABLE', dep_state['hold']['state'])
            self.assertFalse((state / 'DepHub.state.json').exists(), 'central guard backend must own retry state')

            dep['health']['healthy'] = True
            write_behavior_config(config_path, base, [dep, wave], max_attempts=1)
            third = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, third.returncode, third.stderr + third.stdout)
            third_payload = self.output_json(third)
            self.assertEqual('attach-healthy', third_payload['results'][0]['action'])
            self.assertEqual('started', third_payload['results'][1]['action'])
            self.assertEqual(1, third_payload['startedCount'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_http_401_403_429_latches_fatal_auth_hold_without_retry_across_passes(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        for code in (401, 403, 429):
            with self.subTest(http_status=code), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                current = {'status': code}

                class Handler(BaseHTTPRequestHandler):
                    def do_GET(self):
                        self.send_response(current['status'])
                        self.send_header('Content-Length', '2')
                        self.end_headers()
                        self.wfile.write(b'no')

                    def log_message(self, format, *args):
                        pass

                server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    hub = behavior_hub('AuthHoldHub', False, base)
                    hub['health'] = {
                        'kind': 'http',
                        'url': 'http://127.0.0.1:%d/health' % server.server_address[1],
                        'expectedStatus': 200,
                        'timeoutSeconds': 2,
                    }
                    config_path = write_behavior_config(base / 'hubs.json', base, [hub], max_attempts=3)
                    state = base / 'state'

                    first = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
                    self.assertEqual(0, first.returncode, first.stderr + first.stdout)
                    first_payload = self.output_json(first)
                    self.assertEqual('auth-hold', first_payload['results'][0]['action'])
                    self.assertEqual(0, first_payload['startedCount'])

                    current['status'] = 503
                    second = self.run_ctl(['-Ensure', '-ConfigPath', config_path, '-StateRoot', state])
                    self.assertEqual(0, second.returncode, second.stderr + second.stdout)
                    second_payload = self.output_json(second)
                    self.assertEqual('restart-hold', second_payload['results'][0]['action'])
                    self.assertEqual(0, second_payload['startedCount'])
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_waverunner_heartbeat_corroborates_s4u_access_limit_and_rejects_finished_or_stale(self):
        import datetime as dt

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            hub_dir = base / 'waverunner'
            (hub_dir / 'data').mkdir(parents=True, exist_ok=True)
            (hub_dir / 'logs').mkdir(parents=True, exist_ok=True)
            state_path = hub_dir / 'data' / 'wave-runner.state.json'
            log_path = hub_dir / 'logs' / 'wave-runner.log'
            write_json(state_path, {'items': {'D01': {'status': 'DONE'}}, 'final': ''})
            now_local = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            log_path.write_text(f"{now_local} D01 not started: already_ran\n", encoding='utf-8')

            hub = behavior_hub('MemHubWaveRunner', False, base)
            hub['health'] = {
                'kind': 'process',
                'processName': 'powershell.exe',
                'commandLineContains': 'pb13-waverunner-not-in-procs-' + uuid.uuid4().hex,
                'required': True,
                'simulatedProcesses': [{'ProcessId': 7488, 'CommandLine': None}],
                'heartbeatStatePath': 'data\\wave-runner.state.json',
                'heartbeatLogPath': 'logs\\wave-runner.log',
                'heartbeatMaxAgeSeconds': 300,
            }
            hub['launcher']['workingDirectory'] = str(hub_dir)
            config_path = write_behavior_config(base / 'hubs.json', base, [hub], max_attempts=2)
            state = base / 'state'

            dry_fresh = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, dry_fresh.returncode, dry_fresh.stderr + dry_fresh.stdout)
            self.assertTrue(self.output_json(dry_fresh)['hubs'][0]['health']['healthy'])

            fresh = self.run_ctl(['-Ensure', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, fresh.returncode, fresh.stderr + fresh.stdout)
            fresh_payload = self.output_json(fresh)
            self.assertEqual('attach-healthy', fresh_payload['results'][0]['action'])
            self.assertTrue(fresh_payload['results'][0]['healthy'])
            self.assertEqual(0, fresh_payload['startedCount'])

            # Readable non-matching CommandLine must stay unhealthy even if heartbeat is fresh.
            hub['health']['simulatedProcesses'] = [{'ProcessId': 7488, 'CommandLine': 'powershell.exe -File unrelated.ps1'}]
            write_behavior_config(config_path, base, [hub], max_attempts=2)
            visible_mismatch = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, visible_mismatch.returncode, visible_mismatch.stderr + visible_mismatch.stdout)
            self.assertFalse(self.output_json(visible_mismatch)['hubs'][0]['health']['healthy'])

            # Restore Null CommandLine visibility limitation, then verify all invalid heartbeat shapes are rejected.
            hub['health']['simulatedProcesses'] = [{'ProcessId': 7488, 'CommandLine': None}]
            write_behavior_config(config_path, base, [hub], max_attempts=2)

            write_json(state_path, {})
            empty_state = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, empty_state.returncode, empty_state.stderr + empty_state.stdout)
            self.assertFalse(self.output_json(empty_state)['hubs'][0]['health']['healthy'])

            for bad_items in ('not-an-object', [{'id': 1}], [{'id': 1}, {'id': 2}]):
                write_json(state_path, {'items': bad_items, 'final': ''})
                bad_items_res = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
                self.assertEqual(0, bad_items_res.returncode, bad_items_res.stderr + bad_items_res.stdout)
                self.assertFalse(self.output_json(bad_items_res)['hubs'][0]['health']['healthy'], bad_items)

            for terminal_flag in ('DONE', 'BLOCKED'):
                write_json(state_path, {'items': {'D01': {'status': 'DONE'}}, 'final': terminal_flag})
                final_res = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
                self.assertEqual(0, final_res.returncode, final_res.stderr + final_res.stdout)
                self.assertFalse(self.output_json(final_res)['hubs'][0]['health']['healthy'])

            write_json(state_path, {'items': {'D01': {'status': 'DONE'}}, 'final': ''})
            try:
                import psutil
                boot_local = dt.datetime.fromtimestamp(psutil.boot_time())
            except Exception:
                boot_local = dt.datetime(1980, 1, 2)
            old_local = (boot_local - dt.timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
            log_path.write_text(f"{old_local} D01 not started: already_ran\n", encoding='utf-8')
            old_log = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, old_log.returncode, old_log.stderr + old_log.stdout)
            self.assertFalse(self.output_json(old_log)['hubs'][0]['health']['healthy'])

            log_path.write_text(f"{now_local} D01 not started: already_ran\n", encoding='utf-8')
            hub['health']['simulateCimBootDenied'] = True
            write_behavior_config(config_path, base, [hub], max_attempts=2)
            cim_fallback = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, cim_fallback.returncode, cim_fallback.stderr + cim_fallback.stdout)
            self.assertTrue(self.output_json(cim_fallback)['hubs'][0]['health']['healthy'])
            hub['health']['simulateCimBootDenied'] = False
            write_behavior_config(config_path, base, [hub], max_attempts=2)

            log_path.unlink()
            missing_log = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, missing_log.returncode, missing_log.stderr + missing_log.stdout)
            self.assertFalse(self.output_json(missing_log)['hubs'][0]['health']['healthy'])

            finished_local = (dt.datetime.now() + dt.timedelta(seconds=2)).strftime('%Y-%m-%d %H:%M:%S')
            log_path.write_text(f"{finished_local} finished: wave DONE\n", encoding='utf-8')
            finished = self.run_ctl(['-Ensure', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, finished.returncode, finished.stderr + finished.stdout)
            finished_payload = self.output_json(finished)
            self.assertEqual('started', finished_payload['results'][0]['action'])
            self.assertEqual(1, finished_payload['startedCount'])

            stale_time = os.path.getmtime(state_path) - 900
            os.utime(state_path, (stale_time, stale_time))
            log_path.write_text(f"{now_local} D01 not started: already_ran\n", encoding='utf-8')
            stale = self.run_ctl(['-DryRun', '-Only', 'MemHubWaveRunner', '-ConfigPath', config_path, '-StateRoot', state])
            self.assertEqual(0, stale.returncode, stale.stderr + stale.stdout)
            self.assertFalse(self.output_json(stale)['hubs'][0]['health']['healthy'])


if __name__ == '__main__':
    unittest.main()
