import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_task_cutover.ps1'
CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'post_boot_legacy_tasks.json'

EXPECTED_TASKS = [
    'AWX_ChatGPT_OAuth_Keepalive',
    'awx-oauth-refresh-aef5b5fde3',
    'awx-rag-limited-1f25bd92b1',
    'awx-rag-limited-cda8156ab2',
    'TriadAutoResume',
    'AWX-Continuation-20261112-194538',
    'TwinOllama-11435-3060',
    'AgyAutoTriggerTick',
    'AiDealWatcher-TlsGateway',
]
EXPECTED_SHORTCUTS = [
    'AWX ChatGPT OAuth keepalive.lnk',
    'AWX-CodexSandboxDoctor.lnk',
    'GrokTelegramBridge.lnk',
    'mouse_nudge.lnk',
    'OpenClaw Gateway.lnk',
    'AWX MCP HTTP.lnk',
]
PROTECTED_SHORTCUTS = ['OpenAI Codex.lnk', 'StickyNotes.lnk']


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


class TestPostBoot15Cutover(unittest.TestCase):
    def run_cutover(self, args):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def write_test_config(self, directory, services=None, tasks=None, shortcuts=None):
        config = {
            'schema': 'post-boot-legacy-task-cutover/v1',
            'version': 'test',
            'projectRoot': str(ROOT),
            'healthPolicy': {
                'applyRequiresAllRequiredHealthy': True,
                'postApplyVerify': True,
                'rollbackHealthGate': 'report-only',
            },
            'canonicalServices': services or [],
            'scheduledTasks': tasks or [],
            'startupShortcuts': shortcuts or [],
            'protectedStartupShortcuts': list(PROTECTED_SHORTCUTS),
            'neverTouch': ['Caddy'] + list(PROTECTED_SHORTCUTS),
        }
        path = Path(directory) / 'cutover-config.json'
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(config, handle, indent=2)
        return path

    def test_config_names_conditions_and_health_contract(self):
        config = load_json(CONFIG)
        self.assertEqual('post-boot-legacy-task-cutover/v1', config['schema'])
        tasks = {row['name']: row for row in config['scheduledTasks']}
        self.assertEqual(set(EXPECTED_TASKS), set(tasks))
        self.assertEqual('nonDemo1AndBroken', tasks['AiDealWatcher-TlsGateway']['condition'])
        for name in EXPECTED_TASKS:
            if name != 'AiDealWatcher-TlsGateway':
                self.assertEqual('always', tasks[name]['condition'], name)
            self.assertEqual('disable', tasks[name]['action'], name)
            self.assertTrue(tasks[name]['reason'], name)

        shortcuts = {row['name']: row for row in config['startupShortcuts']}
        self.assertEqual(set(EXPECTED_SHORTCUTS), set(shortcuts))
        self.assertTrue(all(row['action'] == 'quarantine' for row in shortcuts.values()))
        self.assertEqual(set(PROTECTED_SHORTCUTS), set(config['protectedStartupShortcuts']))
        self.assertFalse(set(PROTECTED_SHORTCUTS) & set(shortcuts))
        self.assertIn('Caddy', config['neverTouch'])
        self.assertIn('OpenAI Codex.lnk', config['neverTouch'])
        self.assertIn('StickyNotes.lnk', config['neverTouch'])

        services = {row['name']: row for row in config['canonicalServices']}
        self.assertEqual({'RAG-Backend-18180', 'Caddy-HTTPS-443'}, {name for name, row in services.items() if row.get('required')})
        self.assertEqual('http', services['RAG-Backend-18180']['kind'])
        self.assertEqual('http://127.0.0.1:18180/chat', services['RAG-Backend-18180']['url'])
        self.assertEqual('tcp', services['Caddy-HTTPS-443']['kind'])
        self.assertEqual(443, services['Caddy-HTTPS-443']['port'])
        self.assertFalse(services['Spring-Actuator-18181']['required'])
        self.assertTrue(config['healthPolicy']['applyRequiresAllRequiredHealthy'])
        self.assertEqual('report-only', config['healthPolicy']['rollbackHealthGate'])

    def test_script_static_safety_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for needle in ('[switch]$DryRun', '[switch]$Apply', '[switch]$Rollback'):
            self.assertIn(needle, text)
        self.assertIn('canonical-health-gate', text)
        self.assertIn('Export-ScheduledTask -TaskPath', text)
        self.assertIn('Disable-ScheduledTask -TaskPath', text)
        self.assertLess(
            text.index('$xml = Export-ScheduledTask'),
            text.index('Disable-ScheduledTask -TaskPath'),
            'task XML export must precede the first disable operation',
        )
        self.assertIn('Copy-FileVerified -Source $source -Destination $backupPath', text)
        self.assertLess(
            text.index('Copy-FileVerified -Source $source -Destination $backupPath'),
            text.index('Move-Item -LiteralPath $source -Destination $quarantinePath'),
            'shortcut backup copy and hash verification must precede quarantine move',
        )
        self.assertIn('config-protected-shortcut-in-cutover-list', text)
        self.assertIn('rollback-startup-folder-mismatch', text)
        self.assertIn('skipped-not-changed-by-apply', text)
        self.assertNotIn('Remove-Item -LiteralPath $source', text)
        self.assertNotIn('Unregister-ScheduledTask', text)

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
    def test_dry_run_plans_without_mutating_startup_or_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            startup = base / 'startup'
            startup.mkdir()
            target = startup / 'AWX ChatGPT OAuth keepalive.lnk'
            target.write_bytes(b'dry-run-shortcut')
            protected = startup / 'OpenAI Codex.lnk'
            protected.write_bytes(b'protected-codex')
            config_path = self.write_test_config(
                base,
                tasks=[{'name': 'DefinitelyMissing.PostBoot15', 'action': 'disable', 'condition': 'always', 'reason': 'missing task probe'}],
                shortcuts=[{'name': target.name, 'action': 'quarantine', 'reason': 'dry-run probe'}],
            )
            state = base / 'state'
            completed = self.run_cutover(['-DryRun', '-ConfigPath', config_path, '-StartupFolder', startup, '-StateRoot', state])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertFalse(payload['mutated'])
            self.assertEqual('missing', payload['tasks'][0]['plannedAction'])
            self.assertEqual('quarantine', payload['shortcuts'][0]['plannedAction'])
            self.assertTrue(target.exists(), 'dry-run must not move the target shortcut')
            self.assertTrue(protected.exists(), 'dry-run must not touch the protected shortcut')
            self.assertFalse(state.exists(), 'dry-run must not create state or backup directories')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_apply_quarantines_with_backup_and_rollback_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            startup = base / 'startup'
            startup.mkdir()
            payload_bytes = b'fake-lnk-payload-\x00\x01'
            target = startup / 'AWX-CodexSandboxDoctor.lnk'
            target.write_bytes(payload_bytes)
            protected = startup / 'StickyNotes.lnk'
            protected.write_bytes(b'protected-sticky-notes')
            config_path = self.write_test_config(
                base,
                shortcuts=[{'name': target.name, 'action': 'quarantine', 'reason': 'behavioral rollback probe'}],
            )
            state = base / 'state'
            args = ['-ConfigPath', config_path, '-StartupFolder', startup, '-StateRoot', state]

            applied = self.run_cutover(['-Apply'] + args)
            self.assertEqual(0, applied.returncode, applied.stderr + applied.stdout)
            apply_payload = self.output_json(applied)
            self.assertEqual('APPLY_OK', apply_payload['status'])
            self.assertEqual(1, apply_payload['shortcutCounts']['quarantined'])
            self.assertFalse(target.exists(), 'apply should move the duplicate shortcut out of Startup')
            self.assertEqual(b'protected-sticky-notes', protected.read_bytes(), 'protected shortcut bytes must remain intact')
            manifest_path = Path(apply_payload['manifestPath'])
            self.assertTrue(manifest_path.is_file())
            manifest = load_json(manifest_path)
            self.assertEqual('completed', manifest['status'])
            self.assertEqual('quarantined', manifest['shortcuts'][0]['action'])
            self.assertEqual(hashlib.sha256(payload_bytes).hexdigest().upper(), manifest['shortcuts'][0]['sha256'].upper())
            backup_path = Path(manifest['shortcuts'][0]['backupPath'])
            quarantine_path = Path(manifest['shortcuts'][0]['quarantinePath'])
            self.assertEqual(payload_bytes, backup_path.read_bytes(), 'pre-move backup must preserve exact bytes')
            self.assertEqual(payload_bytes, quarantine_path.read_bytes(), 'quarantine copy must preserve exact bytes')

            rolled_back = self.run_cutover(['-Rollback', '-ManifestPath', manifest_path] + args)
            self.assertEqual(0, rolled_back.returncode, rolled_back.stderr + rolled_back.stdout)
            rollback_payload = self.output_json(rolled_back)
            self.assertEqual('ROLLBACK_OK', rollback_payload['status'])
            self.assertEqual(payload_bytes, target.read_bytes(), 'rollback must restore the original shortcut bytes')
            self.assertFalse(quarantine_path.exists(), 'rollback should move the quarantined shortcut back')
            self.assertEqual(b'protected-sticky-notes', protected.read_bytes(), 'protected shortcut must remain untouched after rollback')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_apply_health_gate_blocks_before_backup_or_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            startup = base / 'startup'
            startup.mkdir()
            target = startup / 'mouse_nudge.lnk'
            target.write_bytes(b'health-gate-probe')
            config_path = self.write_test_config(
                base,
                services=[{
                    'name': 'closed-test-port',
                    'kind': 'tcp',
                    'host': '127.0.0.1',
                    'port': 9,
                    'timeoutSeconds': 1,
                    'required': True,
                }],
                shortcuts=[{'name': target.name, 'action': 'quarantine', 'reason': 'must not run when health gate fails'}],
            )
            state = base / 'state'
            completed = self.run_cutover(['-Apply', '-ConfigPath', config_path, '-StartupFolder', startup, '-StateRoot', state])
            self.assertNotEqual(0, completed.returncode, 'unhealthy required service must block apply')
            payload = self.output_json(completed)
            self.assertEqual('ERROR', payload['status'])
            self.assertIn('canonical-health-gate', payload['error'])
            self.assertTrue(target.exists(), 'health-gated apply must not move the shortcut')
            self.assertFalse(state.exists(), 'health gate must run before backup directory creation')


if __name__ == '__main__':
    unittest.main()
