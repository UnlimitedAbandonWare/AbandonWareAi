import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'start_awx_mcp_http.ps1'
CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'awx-mcp.json'


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


class TestPostBoot16McpHttp(unittest.TestCase):
    def run_script(self, args):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=str(ROOT))

    def output_json(self, completed):
        text = completed.stdout.strip()
        self.assertTrue(text.startswith('{'), 'expected JSON stdout; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(text)

    def test_dropin_classifies_awx_mcp_http_as_tier3_on_demand_loopback_8765(self):
        config = load_json(CONFIG)
        self.assertEqual('post-boot-startup-dropin/v1', config['schema'])
        self.assertEqual('2026-11-27', config['version'])
        self.assertEqual(1, len(config['services']))
        service = config['services'][0]
        self.assertEqual('awx-mcp-http', service['id'])
        self.assertEqual('tier3_on_demand', service['tier'])
        self.assertEqual('on-demand', service['startPolicy'])
        self.assertEqual('services', service['phase'])
        self.assertTrue(service['enabled'])
        self.assertEqual([], service['dependsOn'])
        self.assertEqual([8765], service['ports'])
        self.assertNotIn(80, service['ports'])
        self.assertEqual(
            {'requiresNetwork': False, 'requiresAuth': False, 'windowless': True},
            service['conditions'],
        )
        self.assertEqual(2, service['retry']['maxAttempts'])
        self.assertEqual(10, service['retry']['initialDelaySeconds'])
        self.assertEqual(60, service['retry']['maxDelaySeconds'])
        self.assertEqual(2, service['retry']['backoffMultiplier'])
        self.assertFalse(service['retry']['jitter'])

        command = service['command']
        self.assertIn('scripts/start_awx_mcp_http.ps1', command)
        self.assertIn('-Action', command)
        self.assertIn('Start', command)
        self.assertIn('-Port', command)
        self.assertIn('8765', command)
        self.assertIn('-Headless', command)
        self.assertNotIn('InstallStartup', command)
        self.assertNotIn('80', command)
        launcher = service['launcher']
        self.assertEqual('powershell-hidden', launcher['kind'])
        self.assertEqual('scripts/start_awx_mcp_http.ps1', launcher['script'])
        self.assertEqual(command[1:], launcher['arguments'])
        self.assertEqual('hidden', launcher['windowStyle'])

        health = service['health']
        self.assertEqual('tcp', health['kind'])
        self.assertEqual('127.0.0.1', health['host'])
        self.assertEqual(8765, health['port'])
        singleton = service['singleInstance']
        self.assertEqual(r'Local\AwxMcpHttp-Port8765', singleton['mutex'])
        self.assertTrue(singleton['neverKillOrModifyExistingProcess'])
        self.assertTrue(singleton['reuseListenerOnConfiguredPort'])
        self.assertTrue(any('Caddy owns ports 80 and 443' in row for row in service['safetyInvariants']))
        self.assertTrue(any('never kill' in row for row in service['safetyInvariants']))

    def test_dropin_loads_with_startup_manifest_loader(self):
        loader_path = ROOT / 'scripts' / 'startup_manifest.py'
        spec = importlib.util.spec_from_file_location('post_boot_startup_manifest_loader', loader_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / 'configs'
            dropin_dir = config_dir / 'startup.d'
            dropin_dir.mkdir(parents=True)
            master = {
                'schema': 'post-boot-startup-manifest/v1',
                'services': [],
            }
            (config_dir / 'startup.json').write_text(json.dumps(master), encoding='utf-8')
            (dropin_dir / 'awx-mcp.json').write_text(CONFIG.read_text(encoding='utf-8'), encoding='utf-8')

            self.assertEqual([], module.validate_manifest(config_dir))
            loaded = module.load_manifest(config_dir)
            service = loaded.service_map['awx-mcp-http']
            self.assertEqual('tier3_on_demand', service.tier)
            self.assertEqual('services', service.phase)
            self.assertTrue(service.active)
            self.assertEqual(1, len(service.ports))
            self.assertEqual(8765, service.ports[0].port)
            self.assertEqual(('awx-mcp-http',), loaded.execution_order)

    def test_script_static_configurable_port_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertRegex(text, r'\[ValidateRange\(1,\s*65535\)\]\s*\r?\n\s*\[int\]\$Port\s*=\s*8765')
        self.assertIn('Get-NetTCPConnection -LocalPort $Port -State Listen', text)
        self.assertIn("'Local\\AwxMcpHttp-Port{0}' -f $Port", text)
        self.assertIn('--port $Port', text)
        self.assertIn('-Port {3}', text)
        self.assertIn('port{0}_already_owned_no_process_started', text)
        self.assertIn('port{0}_or_launcher_already_owned', text)
        lowered = text.lower()
        self.assertNotIn('port80', lowered)
        self.assertNotIn('localport 80', lowered)
        self.assertNotIn('--port 80', lowered)
        self.assertNotIn('port80listeners', lowered)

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
    def test_status_defaults_to_8765_and_honors_configured_port_without_port80_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            default_run = self.run_script([
                '-Action', 'Status',
                '-StateDirectory', tmp,
                '-Python', sys.executable,
                '-Headless',
            ])
            self.assertEqual(0, default_run.returncode, default_run.stderr + default_run.stdout)
            default_payload = self.output_json(default_run)
            self.assertEqual(8765, default_payload['port'])
            self.assertIsInstance(default_payload['listenerCount'], int)
            self.assertFalse(default_payload['ownerKeyStored'])
            self.assertNotIn('port80Listeners', default_payload)

            custom_run = self.run_script([
                '-Action', 'Status',
                '-StateDirectory', tmp,
                '-Python', sys.executable,
                '-Port', '18765',
                '-Headless',
            ])
            self.assertEqual(0, custom_run.returncode, custom_run.stderr + custom_run.stdout)
            custom_payload = self.output_json(custom_run)
            self.assertEqual(18765, custom_payload['port'])
            self.assertIsInstance(custom_payload['listenerCount'], int)
            self.assertNotIn('port80Listeners', custom_payload)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_start_verifies_readiness_and_reuses_live_listener_on_ephemeral_port(self):
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]

        venv_py = Path(os.path.expanduser('~')) / 'AppData' / 'Local' / 'hermes' / 'hermes-agent' / 'venv' / 'Scripts' / 'python.exe'
        py_bin = str(venv_py if venv_py.is_file() else Path(sys.executable))

        with tempfile.TemporaryDirectory() as tmp:
            cred_file = Path(tmp) / 'owner-key.xml'
            mk_cred = (
                "$sec = ConvertTo-SecureString ('A' * 40) -AsPlainText -Force;"
                "$cred = New-Object System.Management.Automation.PSCredential('awx-owner', $sec);"
                f"$cred | Export-Clixml -LiteralPath '{ps_quote(cred_file)}' -Encoding UTF8"
            )
            setup = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', mk_cred],
                capture_output=True, text=True, timeout=15, cwd=str(ROOT),
            )
            self.assertEqual(0, setup.returncode, setup.stderr)

            env = dict(os.environ, AWX_SUPPRESS_UI_ALERTS='1')
            cmd = [
                'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                '-File', str(SCRIPT), '-Action', 'Start', '-StateDirectory', tmp,
                '-Python', py_bin, '-Port', str(port), '-Headless',
            ]
            started_pid = None
            launcher_pid = None
            try:
                first = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=str(ROOT), env=env)
                self.assertEqual(0, first.returncode, first.stderr + first.stdout)
                payload = self.output_json(first)
                self.assertEqual('started_verified', payload['status'])
                self.assertEqual(port, payload['port'])
                started_pid = int(payload['listenerPid'])
                launcher_pid = int(payload['launcherPid'])
                self.assertGreater(started_pid, 0)

                second = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=str(ROOT), env=env)
                self.assertEqual(0, second.returncode, second.stderr + second.stdout)
                self.assertIn(f'port{port}_already_owned_no_process_started', second.stdout)
            finally:
                for pid in {started_pid, launcher_pid}:
                    if pid and pid > 0:
                        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
