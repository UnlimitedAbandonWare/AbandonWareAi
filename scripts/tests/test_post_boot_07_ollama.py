import copy
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_ollama_wrapper.ps1'
AUTOSTART_SWEEP = ROOT / 'scripts' / 'check_and_autostart_services.ps1'
CONFIG = ROOT / 'configs' / 'post-boot.d' / 'ollama.json'
PYTHON_PROCESS_EXE = getattr(sys, '_base_executable', sys.executable)


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(value):
    return str(value).replace("'", "''")


def unused_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return int(probe.getsockname()[1])


class TestPostBoot07Ollama(unittest.TestCase):
    def run_wrapper(self, args, timeout=60):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, encoding='utf-8', errors='replace', timeout=timeout, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def write_fake_server(self, directory):
        script = Path(directory) / 'fake_ollama_server.py'
        script.write_text(
            """import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[1])
mode = sys.argv[2] if len(sys.argv) > 2 else 'ready'

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/api/tags' and mode == 'ready':
            body = json.dumps({'models': []}).encode('utf-8')
            self.send_response(200)
        else:
            body = b'{}'
            self.send_response(503)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass

server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
server.serve_forever()
""",
            encoding='utf-8',
        )
        return script

    def write_fake_target(self, directory, server_script, mode='ready'):
        target = Path(directory) / 'fake_unified_endpoints.ps1'
        count_path = Path(directory) / 'target-invocations.txt'
        content = """param(
    [int[]]$Ports = @()
)
$ErrorActionPreference = 'Stop'
$countPath = '{count}'
$count = 0
if (Test-Path -LiteralPath $countPath -PathType Leaf) {{
    $count = [int][IO.File]::ReadAllText($countPath).Trim()
}}
$count += 1
[IO.File]::WriteAllText($countPath, [string]$count)
foreach ($port in $Ports) {{
    $existing = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    if ($existing.Count -gt 0) {{ continue }}
    $arguments = '-B "{{0}}" {{1}} {mode} serve' -f '{server}', $port
    $process = Start-Process -FilePath '{python}' -ArgumentList $arguments -WindowStyle Hidden -PassThru
    $pidPath = Join-Path '{directory}' ('server-' + $port + '.pid')
    [IO.File]::WriteAllText($pidPath, [string]$process.Id)
    $deadline = (Get-Date).AddSeconds(5)
    do {{
        Start-Sleep -Milliseconds 100
        $listener = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    }} while ($listener.Count -eq 0 -and (Get-Date) -lt $deadline)
    if ($listener.Count -eq 0) {{ exit 42 }}
}}
exit 0
""".format(
            count=ps_quote(count_path),
            server=ps_quote(server_script),
            python=ps_quote(PYTHON_PROCESS_EXE),
            directory=ps_quote(directory),
            mode=mode,
        )
        target.write_text(content, encoding='utf-8')
        return target, count_path

    def write_test_config(self, directory, port, target):
        config = copy.deepcopy(load_json(CONFIG))
        endpoint = copy.deepcopy(config['endpoints'][0])
        endpoint['port'] = port
        endpoint['name'] = 'test-ollama-%s' % port
        endpoint['health']['url'] = 'http://127.0.0.1:%s/api/tags' % port
        config['ports'] = [port]
        config['selection'] = {
            'defaultPorts': [port],
            'criticalPorts': [port],
            'onDemandPorts': [],
        }
        config['endpoints'] = [endpoint]
        config['target']['script'] = str(target)
        config['target']['ollamaExecutable'] = PYTHON_PROCESS_EXE
        config['target']['workingDirectory'] = str(directory)
        config['launcher']['lock'] = str(Path(directory) / 'var' / 'ollama-test.lock')
        config['launcher']['timeoutSeconds'] = 30
        config['readiness']['timeoutSeconds'] = 8
        config['readiness']['pollIntervalMilliseconds'] = 100
        path = Path(directory) / 'ollama-test-config.json'
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(config, handle, indent=2)
        return path, Path(directory) / 'var' / 'ollama-test.lock'

    def read_pid_file(self, directory, port):
        path = Path(directory) / ('server-%s.pid' % port)
        if not path.is_file():
            return 0
        text = path.read_text(encoding='utf-8').strip()
        return int(text) if text.isdigit() else 0

    def stop_process(self, pid):
        if not pid:
            return
        subprocess.run(
            [
                'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                'if (Get-Process -Id {0} -ErrorAction SilentlyContinue) {{ Stop-Process -Id {0} -Force }}'.format(int(pid)),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(ROOT),
        )

    def process_exists(self, pid):
        completed = subprocess.run(
            [
                'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                'if (Get-Process -Id {0} -ErrorAction SilentlyContinue) {{ exit 0 }} else {{ exit 1 }}'.format(int(pid)),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(ROOT),
        )
        return completed.returncode == 0

    def test_config_unified_descriptor_contract(self):
        raw = CONFIG.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), 'ollama.json must be UTF-8 without BOM')
        config = json.loads(raw.decode('utf-8'))
        self.assertEqual('post-boot-startup-dropin/v1', config['schema'])
        self.assertEqual('ollama-unified-endpoints', config['name'])
        self.assertTrue(config['enabled'])
        self.assertEqual('services', config['phase'])
        self.assertTrue(config['windowless'])
        self.assertFalse(config['requiresNetwork'])
        self.assertFalse(config['requiresAuth'])
        self.assertTrue(config['singleInstance'])
        self.assertEqual([11435, 11434, 11438], config['ports'])
        self.assertEqual([11435], config['selection']['defaultPorts'])
        self.assertEqual([11435], config['selection']['criticalPorts'])
        self.assertEqual([11434, 11438], config['selection']['onDemandPorts'])

        endpoints = {row['port']: row for row in config['endpoints']}
        self.assertEqual({11435, 11434, 11438}, set(endpoints))
        self.assertEqual('tier1_critical', endpoints[11435]['tier'])
        self.assertEqual('embedding-fast', endpoints[11435]['role'])
        self.assertEqual('RTX 3060', endpoints[11435]['gpu'])
        self.assertEqual('attach-if-alive-else-start', endpoints[11435]['startPolicy'])
        self.assertTrue(endpoints[11435]['required'])
        self.assertEqual('tier3_on_demand', endpoints[11434]['tier'])
        self.assertEqual('tier3_on_demand', endpoints[11438]['tier'])
        self.assertEqual('on-demand', endpoints[11434]['startPolicy'])
        self.assertEqual('on-demand', endpoints[11438]['startPolicy'])
        self.assertFalse(endpoints[11434]['required'])
        self.assertFalse(endpoints[11438]['required'])
        for port, row in endpoints.items():
            self.assertEqual('http://127.0.0.1:%s/api/tags' % port, row['health']['url'])
            self.assertEqual(200, row['health']['expectedStatus'])

        launcher = config['launcher']
        self.assertEqual('powershell-hidden', launcher['kind'])
        self.assertEqual('scripts/post_boot_ollama_wrapper.ps1', launcher['script'])
        self.assertIn('-WindowStyle', launcher['arguments'])
        self.assertIn('Hidden', launcher['arguments'])
        self.assertIn('-Port', launcher['arguments'])
        self.assertIn('11435', launcher['arguments'])
        self.assertNotIn('cmd.exe', json.dumps(launcher).lower())
        self.assertNotIn('.bat', json.dumps(launcher).lower())

        target = config['target']
        self.assertEqual('C:/Users/nninn/AppData/Local/Ollama/Start-OllamaUnifiedEndpoints.ps1', target['script'])
        self.assertEqual('E:/Ollama/program/ollama.exe', target['ollamaExecutable'])
        self.assertEqual('powershell.exe', target['executable'])
        self.assertNotIn('cmd.exe', json.dumps(target).lower())
        self.assertNotIn('start-ollama11435.bat', json.dumps(target).lower())

        readiness = config['readiness']
        self.assertEqual('/api/tags', readiness['path'])
        self.assertEqual(200, readiness['expectedStatus'])
        self.assertTrue(readiness['requireSingleLoopbackListener'])
        self.assertTrue(readiness['requireExpectedProcessOwner'])
        self.assertTrue(readiness['reuseExistingProcessOwner'])
        self.assertTrue(readiness['neverKillOrModifyExistingProcess'])

        replaced = {row['name']: row for row in config['replaces']}
        self.assertIn('TwinOllama-11435-3060', replaced)
        self.assertEqual('Start-Ollama11435.bat', replaced['TwinOllama-11435-3060']['legacyLaunch'])
        self.assertEqual('disable-after-cutover', replaced['TwinOllama-11435-3060']['action'])
        self.assertTrue(any('never kill' in row for row in config['safetyInvariants']))

    def test_autostart_sweep_section3_uses_tier1_wrapper_not_tier3(self):
        text = AUTOSTART_SWEEP.read_text(encoding='utf-8-sig')
        ready = text[text.index('function Test-OllamaReady {'):text.index('function Read-PythonStatus')]
        section = text[text.index('function Invoke-OllamaCheck {'):text.index('function Get-RuleBreakerHealth {')]
        self.assertIn('Get-NetTCPConnection -State Listen -LocalPort 11435', ready)
        self.assertIn('http://127.0.0.1:11435/api/tags', ready)
        self.assertIn('Test-OllamaReady', section)
        self.assertIn('Test-OllamaRecoveryActive', section)
        self.assertIn('Start-Detached $shell', section)
        section = ready + section
        self.assertIn('Ollama-Embed-11435', section)
        self.assertIn('post_boot_ollama_wrapper.ps1', section)
        self.assertIn("'-Run','-Port','11435'", section)
        self.assertIn('DRYRUN_WOULD_START', section)
        self.assertNotIn('11434', section)
        self.assertNotIn('Ollama-LLM-11434', section)
        self.assertNotIn('ollama app.exe', section.lower())
        self.assertNotIn("@('serve')", section)
        self.assertNotIn('Stop-Process', section)

    def test_wrapper_static_hidden_owner_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        lowered = text.lower()
        for needle in (
            'Get-NetTCPConnection',
            'Win32_Process',
            'Invoke-WebRequest',
            '/api/tags',
            'READY_REUSED',
            'READY_STARTED',
            'OWNER_HOLD',
            'Test-SameProcessOwner',
            'CreateNoWindow = $true',
            'UseShellExecute = $false',
            'RedirectStandardOutput = $true',
            'RedirectStandardError = $true',
            '[System.IO.FileShare]::None',
        ):
            self.assertIn(needle, text)
        self.assertNotIn('cmd.exe', lowered)
        self.assertNotIn('start-ollama11435.bat', lowered)
        self.assertNotIn('stop-process', lowered)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_powershell_parser_accepts_wrapper(self):
        escaped = ps_quote(SCRIPT)
        command = (
            '$tokens=$null;$errors=$null;'
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped}',[ref]$tokens,[ref]$errors);"
            'if($errors.Count -gt 0){$errors | ForEach-Object { Write-Error ($_.Message) }; exit 1};'
            "Write-Output 'PARSE_OK'"
        )
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command],
            capture_output=True, encoding='utf-8', errors='replace', timeout=30, cwd=str(ROOT),
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn('PARSE_OK', completed.stdout)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_dry_run_plans_hidden_unified_invocation_without_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = unused_port()
            server = self.write_fake_server(base)
            target, count_path = self.write_fake_target(base, server)
            config_path, lock_path = self.write_test_config(base, port, target)
            completed = self.run_wrapper([
                '-DryRun', '-ConfigPath', config_path,
                '-Port', port,
                '-LockPath', lock_path,
            ])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertTrue(payload['windowless'])
            self.assertTrue(payload['targetScriptPresent'])
            self.assertTrue(payload['expectedExecutablePresent'])
            self.assertEqual([port], payload['selectedPorts'])
            self.assertTrue(payload['wouldInvokeTarget'])
            self.assertEqual([port], payload['wouldLaunchPorts'])
            self.assertFalse(payload['targetInvoked'])
            self.assertFalse(payload['mutated'])
            self.assertFalse(count_path.exists(), 'dry-run must not invoke the unified target')
            self.assertFalse(lock_path.exists(), 'dry-run must not create the wrapper lock')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_start_then_rerun_verifies_http_200_and_reuses_same_process_owner(self):
        pid = 0
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = unused_port()
            server = self.write_fake_server(base)
            target, count_path = self.write_fake_target(base, server)
            config_path, lock_path = self.write_test_config(base, port, target)
            args = [
                '-Run', '-ConfigPath', config_path,
                '-Port', port,
                '-LockPath', lock_path,
                '-TargetTimeoutSeconds', 30,
            ]
            try:
                first = self.run_wrapper(args)
                self.assertEqual(0, first.returncode, first.stderr + first.stdout)
                first_payload = self.output_json(first)
                self.assertEqual('READY_STARTED', first_payload['status'])
                self.assertTrue(first_payload['targetInvoked'])
                self.assertEqual(0, first_payload['target']['exitCode'])
                self.assertEqual(1, first_payload['startedCount'])
                self.assertEqual(0, first_payload['reusedCount'])
                self.assertTrue(first_payload['mutated'])
                endpoint = first_payload['endpoints'][0]
                pid = int(endpoint['ownerAfter']['pid'])
                self.assertEqual('started', endpoint['action'])
                self.assertEqual('absent', endpoint['ownerBefore']['state'])
                self.assertEqual('valid', endpoint['ownerAfter']['state'])
                self.assertEqual(200, endpoint['httpAfter']['statusCode'])
                self.assertTrue(endpoint['httpAfter']['modelsPropertyPresent'])
                self.assertTrue(endpoint['processOwnerVerified'])
                self.assertGreater(pid, 0)
                self.assertEqual(pid, self.read_pid_file(base, port))
                self.assertEqual('1', count_path.read_text(encoding='utf-8').strip())

                second = self.run_wrapper(args)
                self.assertEqual(0, second.returncode, second.stderr + second.stdout)
                second_payload = self.output_json(second)
                self.assertEqual('READY_REUSED', second_payload['status'])
                self.assertFalse(second_payload['targetInvoked'])
                self.assertEqual(1, second_payload['reusedCount'])
                self.assertEqual(0, second_payload['startedCount'])
                self.assertFalse(second_payload['mutated'])
                reused = second_payload['endpoints'][0]
                self.assertEqual('reused', reused['action'])
                self.assertTrue(reused['ownerReused'])
                self.assertEqual(pid, int(reused['ownerBefore']['pid']))
                self.assertEqual(pid, int(reused['ownerAfter']['pid']))
                self.assertEqual(200, reused['httpBefore']['statusCode'])
                self.assertEqual(200, reused['httpAfter']['statusCode'])
                self.assertEqual('1', count_path.read_text(encoding='utf-8').strip(), 'healthy reuse must not invoke the target again')
            finally:
                self.stop_process(pid)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_foreign_listener_owner_holds_without_invoking_target_or_killing_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = unused_port()
            server = self.write_fake_server(base)
            target, count_path = self.write_fake_target(base, server)
            config_path, lock_path = self.write_test_config(base, port, target)
            ready = base / 'foreign-listener-ready.txt'
            command = (
                "$listener=[System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse('127.0.0.1'),%d);" % port +
                "$listener.Start();[System.IO.File]::WriteAllText('%s','ready');" % ps_quote(ready) +
                'while($true){Start-Sleep -Milliseconds 500}'
            )
            foreign = subprocess.Popen(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(ROOT),
            )
            try:
                for _ in range(50):
                    if ready.exists() or foreign.poll() is not None:
                        break
                    time.sleep(0.1)
                self.assertTrue(ready.exists(), 'foreign test listener did not start')
                completed = self.run_wrapper([
                    '-Run', '-ConfigPath', config_path,
                    '-Port', port,
                    '-LockPath', lock_path,
                ])
                self.assertEqual(2, completed.returncode, completed.stderr + completed.stdout)
                payload = self.output_json(completed)
                self.assertEqual('OWNER_HOLD', payload['status'])
                self.assertFalse(payload['targetInvoked'])
                self.assertFalse(payload['mutated'])
                endpoint = payload['endpoints'][0]
                self.assertEqual('foreign-executable', endpoint['ownerBefore']['state'])
                self.assertEqual(foreign.pid, int(endpoint['ownerBefore']['pid']))
                self.assertFalse(count_path.exists(), 'foreign-owner hold must not invoke the unified target')
                self.assertIsNone(foreign.poll(), 'wrapper must not kill the foreign listener')
            finally:
                if foreign.poll() is None:
                    foreign.kill()
                foreign.wait(timeout=10)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_unready_valid_owner_is_not_killed_or_replaced(self):
        pid = 0
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = unused_port()
            server = self.write_fake_server(base)
            target, _count_path = self.write_fake_target(base, server, mode='notready')
            config_path, lock_path = self.write_test_config(base, port, target)
            start_fake = subprocess.run(
                [
                    'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                    '-File', str(target), '-Ports', str(port),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                cwd=str(ROOT),
            )
            self.assertEqual(0, start_fake.returncode, start_fake.stderr + start_fake.stdout)
            pid = self.read_pid_file(base, port)
            self.assertGreater(pid, 0)
            try:
                completed = self.run_wrapper([
                    '-Run', '-ConfigPath', config_path,
                    '-Port', port,
                    '-LockPath', lock_path,
                    '-ReadyTimeoutSeconds', 1,
                    '-TargetTimeoutSeconds', 30,
                ])
                self.assertEqual(1, completed.returncode, completed.stderr + completed.stdout)
                payload = self.output_json(completed)
                self.assertEqual('NOT_READY', payload['status'])
                self.assertTrue(payload['targetInvoked'])
                endpoint = payload['endpoints'][0]
                self.assertEqual('valid', endpoint['ownerBefore']['state'])
                self.assertEqual(pid, int(endpoint['ownerBefore']['pid']))
                self.assertEqual('valid', endpoint['ownerAfter']['state'])
                self.assertEqual(pid, int(endpoint['ownerAfter']['pid']))
                self.assertEqual('not-ready', endpoint['action'])
                self.assertNotEqual(200, endpoint['httpAfter']['statusCode'])
                self.assertTrue(self.process_exists(pid), 'wrapper must leave the unready valid owner process untouched')
            finally:
                self.stop_process(pid)


if __name__ == '__main__':
    unittest.main()
