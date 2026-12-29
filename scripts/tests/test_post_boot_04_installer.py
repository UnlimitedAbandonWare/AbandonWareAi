import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'configs' / 'startup.json'
SCRIPT = ROOT / 'scripts' / 'install_post_boot_task.ps1'
SCRIPTS = ROOT / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import startup_manifest

TIER_ORDER = ['tier1_critical', 'tier2_high', 'tier3_on_demand', 'tier4_on_task', 'excluded']
CANONICAL_PHASES = ['boot_id', 'env', 'network_auth', 'locks_ports', 'services', 'bridges', 'health', 'resume']
REQUIRED_SERVICES = {
    'spring-main': ('tier1_critical', {18180, 18181, 18182}),
    'caddy-gateway': ('tier1_critical', {80, 443}),
    'ollama-embed-11435': ('tier1_critical', {11435}),
    'oauth-keepalive': ('tier1_critical', set()),
    'spring-dev': ('tier2_high', {18190, 18191, 18192}),
    'grok-bot': ('tier2_high', set()),
    'codex-desktop': ('tier2_high', set()),
    'devin': ('tier2_high', set()),
    'grok-telegram-bridge': ('tier2_high', set()),
    'devin-dispatch-watch': ('tier2_high', set()),
    'devin-sub-tick': ('tier2_high', set()),
    'hermes-gateway': ('tier3_on_demand', set()),
    'openclaw-gateway': ('tier3_on_demand', {18789, 18791}),
    'memhub': ('tier3_on_demand', {18790}),
    'rationale-hub': ('tier3_on_demand', {18310}),
    'ollama-main-11434': ('tier3_on_demand', {11434}),
    'ollama-gpu-11438': ('tier3_on_demand', {11438}),
    'awx-mcp-http': ('tier3_on_demand', {8765}),
    'uaw-autolearn': ('tier4_on_task', set()),
    'exa-mcp': ('tier4_on_task', set()),
    'playwright': ('tier4_on_task', set()),
    'memhub-waverunner': ('tier4_on_task', set()),
    'hashverify': ('tier4_on_task', set()),
    'sandboxdoctor': ('tier4_on_task', set()),
    'mouse-nudge': ('tier4_on_task', set()),
    'doc-refresh': ('tier4_on_task', set()),
}
EXCLUDED_SERVICES = {
    'excluded-duplicate-startup-links',
    'excluded-legacy-cmd-wrappers',
    'excluded-triadautoresume',
    'excluded-awx-rag-limited',
    'excluded-agyautotriggertick',
    'excluded-aidealwatcher-tlsgateway',
}
DUPLICATE_SHORTCUTS = {
    'AWX ChatGPT OAuth keepalive.lnk',
    'AWX-CodexSandboxDoctor.lnk',
    'GrokTelegramBridge.lnk',
    'mouse_nudge.lnk',
    'OpenClaw Gateway.lnk',
    'AWX MCP HTTP.lnk',
}


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


def pythonw_path():
    found = shutil.which('pythonw')
    if found:
        return found
    sibling = Path(sys.executable).with_name('pythonw.exe')
    if sibling.is_file():
        return str(sibling)
    return None


class TestPostBoot04Installer(unittest.TestCase):
    def run_installer(self, args):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def test_manifest_complete_classification_and_integrity(self):
        raw = CONFIG.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), 'startup.json must be UTF-8 without BOM')
        config = json.loads(raw.decode('utf-8'))
        self.assertEqual(startup_manifest.MANIFEST_SCHEMA, config['schema'])
        self.assertEqual('2026-11-27', config['version'])
        self.assertEqual(CANONICAL_PHASES, config['phases'])
        self.assertEqual(list(TIER_ORDER), sorted(config['tiers'], key=lambda tier: config['tiers'][tier]['rank']))

        entries = {row['id']: row for row in config['services']}
        self.assertEqual(len(entries), len(config['services']), 'service ids must be unique')
        for service_id, (tier, ports) in REQUIRED_SERVICES.items():
            self.assertIn(service_id, entries)
            self.assertEqual(tier, entries[service_id]['tier'], service_id)
            self.assertEqual(ports, set(entries[service_id].get('ports', [])), service_id)
            self.assertTrue(entries[service_id]['enabled'], service_id)
            self.assertIn(entries[service_id]['phase'], CANONICAL_PHASES, service_id)
        for service_id in EXCLUDED_SERVICES:
            self.assertIn(service_id, entries)
            self.assertEqual('excluded', entries[service_id]['tier'], service_id)
            self.assertFalse(entries[service_id]['enabled'], service_id)
            self.assertEqual('never', entries[service_id]['startPolicy'], service_id)
            self.assertNotIn('phase', entries[service_id], service_id)

        for service_id, row in entries.items():
            self.assertIn(row['tier'], TIER_ORDER, service_id)
            conditions = row['conditions']
            self.assertEqual({'requiresNetwork', 'requiresAuth', 'windowless'}, set(conditions), service_id)
            for flag in ('requiresNetwork', 'requiresAuth', 'windowless'):
                self.assertIsInstance(conditions[flag], bool, '%s.conditions.%s' % (service_id, flag))
            retry = row['retry']
            self.assertEqual({'maxAttempts', 'initialDelaySeconds', 'maxDelaySeconds', 'backoffMultiplier', 'jitter'}, set(retry), service_id)
            self.assertGreaterEqual(retry['maxAttempts'], 1, service_id)
            self.assertLessEqual(retry['maxAttempts'], 10, service_id)
            self.assertGreaterEqual(retry['initialDelaySeconds'], 0, service_id)
            self.assertLessEqual(retry['initialDelaySeconds'], 60, service_id)
            self.assertGreaterEqual(retry['maxDelaySeconds'], retry['initialDelaySeconds'], service_id)
            self.assertLessEqual(retry['maxDelaySeconds'], 300, service_id)
            self.assertGreaterEqual(retry['backoffMultiplier'], 1, service_id)
            self.assertLessEqual(retry['backoffMultiplier'], 5, service_id)
            self.assertIsInstance(retry['jitter'], bool, service_id)

        owned_ports = {}
        for service_id, row in entries.items():
            if not row['enabled'] or row['tier'] == 'excluded':
                continue
            for port in row.get('ports', []):
                port_number = port['port'] if isinstance(port, dict) else port
                self.assertNotIn(port_number, owned_ports, 'port %s owned by both %s and %s' % (port_number, owned_ports.get(port_number), service_id))
                owned_ports[port_number] = service_id

        visiting = set()
        visited = set()

        def visit(service_id):
            if service_id in visited:
                return
            if service_id in visiting:
                self.fail('dependency cycle at %s' % service_id)
            visiting.add(service_id)
            for dep in entries[service_id].get('dependsOn', []):
                self.assertIn(dep, entries, '%s depends on unknown %s' % (service_id, dep))
                visit(dep)
            visiting.remove(service_id)
            visited.add(service_id)

        for service_id in entries:
            visit(service_id)
        self.assertEqual(['memhub'], entries['memhub-waverunner']['dependsOn'])

        excluded_links = entries['excluded-duplicate-startup-links']
        self.assertEqual(DUPLICATE_SHORTCUTS, set(excluded_links['names']))
        self.assertEqual({'OpenAI Codex.lnk', 'StickyNotes.lnk'}, set(config['protectedStartupShortcuts']))
        self.assertIn('awx-rag-limited-*', entries['excluded-awx-rag-limited']['matchingPattern'])
        self.assertIn('TwinOllama-11435-3060', entries['excluded-legacy-cmd-wrappers']['names'])

        for row in entries.values():
            if row['enabled']:
                self.assertTrue(row['conditions']['windowless'], '%s must not create a visible console window' % row['id'])

    def test_startup_manifest_loader_accepts_real_config(self):
        errors = startup_manifest.validate_manifest(ROOT / 'configs')
        self.assertEqual([], errors)
        manifest = startup_manifest.load_manifest(ROOT / 'configs')
        service_map = manifest.service_map
        for service_id in REQUIRED_SERVICES:
            self.assertIn(service_id, service_map)
            self.assertTrue(service_map[service_id].active, service_id)
        self.assertIn('memhub-waverunner', manifest.execution_order)
        self.assertLess(manifest.execution_order.index('memhub'), manifest.execution_order.index('memhub-waverunner'))
        for service_id in EXCLUDED_SERVICES:
            self.assertFalse(service_map[service_id].active, service_id)
            self.assertNotIn(service_id, manifest.execution_order)

    def test_manifest_recovery_task_matches_installer_contract(self):
        config = load_json(CONFIG)
        task = config['recoveryTask']
        self.assertEqual('AWX-PostBootRecovery', task['taskName'])
        self.assertEqual('scripts/install_post_boot_task.ps1', task['installer'])
        self.assertEqual('pythonw.exe', task['action']['executable'])
        self.assertEqual(['-B', 'scripts/post_boot_recover.py'], task['action']['arguments'])
        settings = task['settings']
        self.assertEqual('IgnoreNew', settings['multipleInstances'])
        self.assertTrue(settings['hidden'])
        self.assertTrue(settings['allowStartIfOnBatteries'])
        self.assertTrue(settings['dontStopIfGoingOnBatteries'])
        self.assertEqual(0, settings['visibleConsoleWindows'])

    def test_installer_static_safety_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        for needle in ('[switch]$DryRun', '[switch]$Apply'):
            self.assertIn(needle, text)
        self.assertIn('pythonw.exe -B scripts/post_boot_recover.py', text)
        self.assertIn('New-ScheduledTaskAction -Execute $plan.action.execute -Argument ([string]$plan.action.arguments)', text)
        self.assertIn('$Pythonw = $gui.execute; $actionArguments = $gui.arguments', text)
        self.assertIn('New-ScheduledTaskTrigger -AtLogOn', text)
        self.assertIn('MultipleInstances IgnoreNew', text)
        self.assertIn('New-ScheduledTaskSettingsSet -Hidden', text)
        self.assertIn('AllowStartIfOnBatteries', text)
        self.assertIn('DontStopIfGoingOnBatteries', text)
        self.assertIn('Register-ScheduledTask -TaskName', text)
        self.assertIn('Export-ScheduledTask -TaskPath', text)
        self.assertIn('register-readback-failed', text)
        self.assertIn('recover-script-missing', text)
        self.assertNotIn('Unregister-ScheduledTask', text)
        self.assertNotIn('cmd.exe /c', text)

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
    def test_canonical_watchdog_validates_gui_and_exact_child_plan(self):
        child = Path(os.environ['LOCALAPPDATA']) / 'hermes/hermes-agent/venv/Scripts/pythonw.exe'
        if not child.is_file():
            self.skipTest('Hermes venv unavailable on this host')
        import windowless_task
        gui, verified_child = windowless_task.interpreters()
        self.assertEqual(child, verified_child)
        completed = self.run_installer(['-DryRun', '-IncludeWatchdog', '-TaskName', 'AWX-PostBootRecovery',
                                        '-PythonwPath', str(child)])
        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = self.output_json(completed)
        self.assertFalse(payload['mutated'])
        self.assertEqual(gui, Path(payload['action']['execute']))
        self.assertEqual(2, windowless_task.subsystem(gui))
        self.assertEqual(3, windowless_task.subsystem(child))
        self.assertTrue(payload['action']['usesPythonwNoConsole'])
        expected = f'-I -S -B "{SCRIPTS / "windowless_task.py"}" "{child}" -B "{SCRIPTS / "post_boot_recover.py"}" --watchdog-tick'
        self.assertEqual(expected, payload['action']['arguments'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_dry_run_outputs_hidden_ignorenew_plan_without_task_mutation(self):
        pythonw = pythonw_path()
        if not pythonw:
            self.skipTest('pythonw.exe unavailable on this host')
        task_name = 'PostBoot04-DryRunProbe-%s' % os.getpid()
        completed = self.run_installer(['-DryRun', '-TaskName', task_name, '-PythonwPath', pythonw])
        self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
        payload = self.output_json(completed)
        self.assertEqual('DRY_RUN', payload['status'])
        self.assertFalse(payload['mutated'])
        self.assertFalse(payload['existingTaskPresent'])
        self.assertTrue(payload['recoverScriptPresent'], 'post_boot_recover.py is present in the integrated tree')
        self.assertTrue(payload['action']['execute'].lower().endswith('pythonw.exe'))
        self.assertEqual('-B "scripts/post_boot_recover.py"', payload['action']['arguments'])
        # A custom task passes the requested binary through without a validated GUI wrapper.
        self.assertEqual(Path(pythonw), Path(payload['action']['execute']))
        self.assertFalse(payload['action']['usesPythonwNoConsole'])
        self.assertEqual('AtLogOn', payload['trigger']['type'])
        settings = payload['settings']
        self.assertEqual('IgnoreNew', settings['multipleInstances'])
        self.assertTrue(settings['hidden'])
        self.assertTrue(settings['allowStartIfOnBatteries'])
        self.assertTrue(settings['dontStopIfGoingOnBatteries'])
        self.assertTrue(settings['startWhenAvailable'])
        self.assertEqual('Limited', settings['runLevel'])

        probe = subprocess.run(
            [
                'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }" % task_name,
            ],
            capture_output=True, text=True, timeout=15, cwd=str(ROOT),
        )
        self.assertEqual(0, probe.returncode, 'dry-run must not register the task; stdout=%r stderr=%r' % (probe.stdout, probe.stderr))

    def test_installer_optional_watchdog_and_devin_sub_static_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('[switch]$IncludeWatchdog', text)
        self.assertIn('[switch]$EnsureDevinSubLogon', text)
        self.assertIn('--watchdog-tick', text)
        self.assertIn('DevinSubTick', text)
        self.assertIn('-RepetitionInterval (New-TimeSpan -Minutes 5)', text)
        self.assertIn('$triggerList = @($task.Triggers)', text)
        self.assertLess(text.index("Save-ExistingTaskBackup -Name 'DevinSubTick'"), text.index('Set-ScheduledTask -TaskPath'))
        self.assertNotIn('Unregister-ScheduledTask', text)
        self.assertNotIn('cmd.exe /c', text)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_include_watchdog_dry_run_outputs_pt5m_time_trigger_without_task_mutation(self):
        pythonw = pythonw_path()
        if not pythonw:
            self.skipTest('pythonw.exe unavailable on this host')
        task_name = 'PostBoot04-WatchdogDryRunProbe-%s' % os.getpid()
        completed = self.run_installer(['-DryRun', '-IncludeWatchdog', '-TaskName', task_name, '-PythonwPath', pythonw])
        self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
        payload = self.output_json(completed)
        self.assertEqual('DRY_RUN', payload['status'])
        self.assertFalse(payload['mutated'])
        self.assertEqual('-B "scripts/post_boot_recover.py" --watchdog-tick', payload['action']['arguments'])
        self.assertEqual('AtLogOn', payload['trigger']['type'])
        triggers = payload.get('triggers')
        self.assertIsInstance(triggers, list, 'watchdog dry-run must expose the complete trigger plan')
        self.assertEqual(['AtLogOn', 'Time'], [row['type'] for row in triggers])
        self.assertEqual('PT5M', triggers[1]['repetition']['interval'])
        self.assertEqual('IgnoreNew', payload['settings']['multipleInstances'])
        self.assertTrue(payload['settings']['hidden'])
        self.assertEqual('Limited', payload['settings']['runLevel'])

        probe = subprocess.run(
            [
                'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }" % task_name,
            ],
            capture_output=True, text=True, timeout=15, cwd=str(ROOT),
        )
        self.assertEqual(0, probe.returncode, 'watchdog dry-run must not register the task; stdout=%r stderr=%r' % (probe.stdout, probe.stderr))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_ensure_devin_sub_logon_dry_run_is_non_mutating(self):
        pythonw = pythonw_path()
        if not pythonw:
            self.skipTest('pythonw.exe unavailable on this host')
        task_name = 'PostBoot04-DevinSubDryRunProbe-%s' % os.getpid()
        completed = self.run_installer(['-DryRun', '-EnsureDevinSubLogon', '-TaskName', task_name, '-PythonwPath', pythonw])
        self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
        payload = self.output_json(completed)
        self.assertEqual('DRY_RUN', payload['status'])
        self.assertFalse(payload['mutated'])
        self.assertEqual('-B "scripts/post_boot_recover.py"', payload['action']['arguments'])
        plan = payload.get('devinSubLogon')
        self.assertIsInstance(plan, dict, 'EnsureDevinSubLogon dry-run must expose a DevinSubTick plan')
        self.assertEqual('DevinSubTick', plan['taskName'])
        self.assertIn('present', plan)
        self.assertIn('hasLogonTrigger', plan)
        self.assertIn('hasFiveMinuteRepetition', plan)
        self.assertTrue(plan['preserveExistingRepetition'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_mode_conflict_is_rejected(self):
        completed = self.run_installer(['-DryRun', '-Apply', '-TaskName', 'PostBoot04-ConflictProbe'])
        self.assertNotEqual(0, completed.returncode)
        payload = self.output_json(completed)
        self.assertEqual('ERROR', payload['status'])
        self.assertIn('mode-conflict', payload['error'])
        self.assertFalse(payload['mutated'])


if __name__ == '__main__':
    unittest.main()
