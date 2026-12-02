import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_hermes_launch.ps1'
MANIFEST = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'hermes.json'
EXPECTED_ARGS = ['-m', 'hermes_cli.main', 'gateway', 'run']


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


def wait_pid_exit(pid, timeout=5.0):
    """Wait until pid exits and OS releases process/cwd handles."""
    if not pid:
        return True
    pid_int = int(pid)
    deadline = time.time() + float(timeout)
    if os.name == 'nt':
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x00100000, False, pid_int)
            if handle:
                try:
                    wait_ms = max(0, int(float(timeout) * 1000))
                    return kernel32.WaitForSingleObject(handle, wait_ms) == 0
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
    while time.time() < deadline:
        try:
            os.kill(pid_int, 0)
        except (OSError, ProcessLookupError, SystemError):
            return True
        time.sleep(0.05)
    return False


def terminate_pid(pid, timeout=5.0):
    if not pid:
        return
    try:
        os.kill(int(pid), signal.SIGTERM)
    except (OSError, ProcessLookupError, SystemError):
        return
    wait_pid_exit(pid, timeout=timeout)


class TestPostBoot06Hermes(unittest.TestCase):
    def run_launcher(self, args, env_extra=None):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        env = os.environ.copy()
        if env_extra:
            env.update(env_extra)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=str(ROOT), env=env)

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def write_fake_gateway_package(self, base):
        package_root = Path(base) / 'pydeps'
        package = package_root / 'hermes_cli'
        package.mkdir(parents=True)
        (package / '__init__.py').write_text('', encoding='utf-8')
        (package / 'main.py').write_text(textwrap.dedent('''
            import json
            import os
            import time

            home = os.environ.get('HERMES_HOME')
            if not home:
                raise SystemExit(2)
            os.makedirs(home, exist_ok=True)
            record = {
                'pid': os.getpid(),
                'kind': 'hermes-gateway',
                'argv': ['-m', 'hermes_cli.main', 'gateway', 'run'],
            }
            with open(os.path.join(home, 'gateway.pid'), 'w', encoding='utf-8') as handle:
                json.dump(record, handle)
            with open(os.path.join(home, 'instances.log'), 'a', encoding='utf-8') as handle:
                handle.write(str(os.getpid()) + '\\n')
            stop_file = os.path.join(home, 'stop')
            deadline = time.time() + 30.0
            try:
                while time.time() < deadline and not os.path.exists(stop_file):
                    time.sleep(0.1)
            finally:
                with open(os.path.join(home, 'exited'), 'w', encoding='utf-8') as handle:
                    handle.write(str(os.getpid()))
        '''), encoding='utf-8')
        return package_root

    def launcher_args(self, python_path, home, workdir, virtualenv):
        return [
            '-PythonwPath', python_path,
            '-HermesHome', home,
            '-WorkingDirectory', workdir,
            '-VirtualEnvPath', virtualenv,
        ]

    def test_manifest_describes_windowless_direct_launch_and_singleton_contract(self):
        config = load_json(MANIFEST)
        self.assertEqual('post-boot-startup-dropin/v1', config['schema'])
        self.assertEqual('2026-11-27', config['version'])
        self.assertEqual(1, len(config['services']))
        service = config['services'][0]
        self.assertEqual('hermes-gateway', service['id'])
        self.assertEqual('tier3_on_demand', service['tier'])
        self.assertEqual('bridges', service['phase'])
        self.assertTrue(service['enabled'])
        self.assertEqual([], service['dependsOn'])
        self.assertEqual([], service['ports'])
        self.assertEqual(2, service['retry']['maxAttempts'])
        self.assertEqual(5, service['retry']['initialDelaySeconds'])
        self.assertEqual(30, service['retry']['maxDelaySeconds'])
        self.assertEqual(2, service['retry']['backoffMultiplier'])
        self.assertFalse(service['retry']['jitter'])
        self.assertEqual(
            {'requiresNetwork': True, 'requiresAuth': False, 'windowless': True},
            service['conditions'],
        )
        self.assertEqual(
            [r'%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\pythonw.exe'] + EXPECTED_ARGS,
            service['command'],
        )
        self.assertEqual(r'%LOCALAPPDATA%\hermes\hermes-agent', service['workingDirectory'])
        self.assertEqual(r'%LOCALAPPDATA%\hermes', service['env']['HERMES_HOME'])
        self.assertEqual('utf-8', service['env']['PYTHONIOENCODING'])
        self.assertEqual('1', service['env']['HERMES_GATEWAY_DETACHED'])
        self.assertEqual(r'%LOCALAPPDATA%\hermes\hermes-agent\venv', service['env']['VIRTUAL_ENV'])

        launcher = service['launcher']
        self.assertEqual('windows-process', launcher['kind'])
        self.assertEqual('scripts/post_boot_hermes_launch.ps1', launcher['script'])
        self.assertEqual(r'%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\pythonw.exe', launcher['executable'])
        self.assertEqual(EXPECTED_ARGS, launcher['arguments'])
        self.assertEqual(service['workingDirectory'], launcher['workingDirectory'])
        self.assertEqual('hidden', launcher['windowStyle'])
        self.assertTrue(launcher['dryRunSupported'])
        self.assertEqual(service['env'], launcher['environment'])

        singleton = service['singleInstance']
        self.assertEqual(r'%LOCALAPPDATA%\hermes\gateway.pid', singleton['pidFile'])
        self.assertEqual('pid', singleton['pidFileJsonPidField'])
        self.assertEqual(['hermes_cli.main', 'gateway', 'run'], singleton['commandLineMustInclude'])
        self.assertTrue(singleton['reuseLiveMatchingPid'])
        self.assertTrue(singleton['neverKillOrModifyExistingProcess'])

        health = service['health']
        self.assertEqual('pidFileAndCommandLine', health['kind'])
        self.assertEqual(singleton['pidFile'], health['pidFile'])
        self.assertEqual(singleton['commandLineMustInclude'], health['commandLineMustInclude'])

        task = service['scheduledTask']
        self.assertEqual('Hermes_Gateway', task['name'])
        self.assertEqual(r'%LOCALAPPDATA%\hermes\gateway-service\Hermes_Gateway.cmd', task['replaceWrapper'])
        self.assertEqual(launcher['executable'], task['action']['execute'])
        self.assertEqual('-m hermes_cli.main gateway run', task['action']['arguments'])
        self.assertEqual(launcher['workingDirectory'], task['action']['workingDirectory'])
        self.assertEqual('IgnoreNew', task['multipleInstances'])
        self.assertTrue(task['hidden'])

    def test_manifest_dropin_loads_with_startup_manifest_loader(self):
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
            (dropin_dir / 'hermes.json').write_text(MANIFEST.read_text(encoding='utf-8'), encoding='utf-8')

            self.assertEqual([], module.validate_manifest(config_dir))
            loaded = module.load_manifest(config_dir)
            service = loaded.service_map['hermes-gateway']
            self.assertEqual('tier3_on_demand', service.tier)
            self.assertEqual('bridges', service.phase)
            self.assertTrue(service.conditions.windowless)
            self.assertTrue(service.conditions.requires_network)
            self.assertFalse(service.conditions.requires_auth)
            self.assertEqual(2, service.retry.max_attempts)
            self.assertEqual(('hermes-gateway',), loaded.execution_order)

    def test_script_static_windowless_singleton_and_environment_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('[switch]$DryRun', text)
        self.assertIn("$gatewayArguments = @('-m', 'hermes_cli.main', 'gateway', 'run')", text)
        self.assertIn('Get-CimInstance -ClassName Win32_Process', text)
        self.assertIn('Test-GatewayCommandLine', text)
        self.assertIn('-WindowStyle Hidden', text)
        self.assertIn('$env:HERMES_HOME = $HermesHome', text)
        self.assertIn("$env:PYTHONIOENCODING = 'utf-8'", text)
        self.assertIn("$env:HERMES_GATEWAY_DETACHED = '1'", text)
        self.assertIn('$env:VIRTUAL_ENV = $VirtualEnvPath', text)
        self.assertIn("pidFileState", text)
        self.assertIn("foreign-commandline", text)
        self.assertNotIn('Hermes_Gateway.cmd', text)
        self.assertNotIn('cmd.exe', text.lower())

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
    def test_dry_run_plans_direct_launch_without_spawning_or_writing_pid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'hermes-home'
            workdir = base / 'hermes-agent'
            virtualenv = base / 'venv'
            workdir.mkdir()
            args = ['-DryRun'] + self.launcher_args(sys.executable, home, workdir, virtualenv)
            completed = self.run_launcher(args)
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertEqual('launch', payload['action'])
            self.assertTrue(payload['dryRun'])
            self.assertTrue(payload['wouldLaunch'])
            self.assertFalse(payload['wouldReuse'])
            self.assertFalse(payload['mutated'])
            self.assertFalse(payload['spawned'])
            self.assertEqual(str(Path(sys.executable)), payload['executable'])
            self.assertEqual(EXPECTED_ARGS, payload['arguments'])
            self.assertEqual('-m hermes_cli.main gateway run', payload['argumentString'])
            self.assertEqual(str(home), payload['hermesHome'])
            self.assertEqual(str(home), payload['environment']['HERMES_HOME'])
            self.assertEqual('utf-8', payload['environment']['PYTHONIOENCODING'])
            self.assertEqual('1', payload['environment']['HERMES_GATEWAY_DETACHED'])
            self.assertEqual(str(virtualenv), payload['environment']['VIRTUAL_ENV'])
            self.assertEqual(str(home / 'gateway.pid'), payload['pidFile'])
            self.assertEqual('absent', payload['pidFileState'])
            self.assertFalse((home / 'gateway.pid').exists(), 'dry-run must not create or write gateway.pid')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_foreign_live_pid_in_pid_file_is_not_reused(self):
        probe = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'hermes-home'
                workdir = base / 'hermes-agent'
                virtualenv = base / 'venv'
                home.mkdir()
                workdir.mkdir()
                pid_record = {
                    'pid': probe.pid,
                    'kind': 'hermes-gateway',
                    'argv': EXPECTED_ARGS,
                }
                (home / 'gateway.pid').write_text(json.dumps(pid_record), encoding='utf-8')
                args = ['-DryRun'] + self.launcher_args(sys.executable, home, workdir, virtualenv)
                completed = self.run_launcher(args)
                self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
                payload = self.output_json(completed)
                self.assertEqual('foreign-commandline', payload['pidFileState'])
                self.assertEqual('launch', payload['action'])
                self.assertTrue(payload['wouldLaunch'])
                self.assertFalse(payload['wouldReuse'])
        finally:
            terminate_pid(probe.pid)
            try:
                probe.wait(timeout=5)
            except subprocess.TimeoutExpired:
                probe.kill()

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_live_matching_gateway_pid_is_reused_without_duplicate_spawn(self):
        gateway_pid = 0
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'hermes-home'
            workdir = base / 'hermes-agent'
            virtualenv = base / 'venv'
            home.mkdir()
            workdir.mkdir()
            package_root = self.write_fake_gateway_package(base)
            env_extra = {'PYTHONPATH': str(package_root)}
            args = self.launcher_args(sys.executable, home, workdir, virtualenv)
            try:
                first = self.run_launcher(args, env_extra=env_extra)
                self.assertEqual(0, first.returncode, first.stderr + first.stdout)
                first_payload = self.output_json(first)
                self.assertEqual('LAUNCHED', first_payload['status'])
                self.assertTrue(first_payload['spawned'])
                self.assertGreater(first_payload['pid'], 0)

                pid_path = home / 'gateway.pid'
                deadline = time.time() + 5.0
                while time.time() < deadline and not pid_path.exists():
                    time.sleep(0.1)
                self.assertTrue(pid_path.exists(), 'fake gateway did not write gateway.pid; first stdout=%r' % first.stdout)
                record = load_json(pid_path)
                gateway_pid = int(record['pid'])
                self.assertGreater(gateway_pid, 0)

                second = self.run_launcher(args, env_extra=env_extra)
                self.assertEqual(0, second.returncode, second.stderr + second.stdout)
                second_payload = self.output_json(second)
                self.assertEqual('REUSED', second_payload['status'])
                self.assertEqual('reuse-existing-gateway', second_payload['action'])
                self.assertEqual('live-gateway', second_payload['pidFileState'])
                self.assertEqual(gateway_pid, second_payload['pid'])
                self.assertTrue(second_payload['reused'])
                self.assertFalse(second_payload['spawned'])
                self.assertFalse(second_payload['mutated'])

                time.sleep(0.5)
                instances = (home / 'instances.log').read_text(encoding='utf-8').splitlines()
                self.assertEqual([str(gateway_pid)], instances)
            finally:
                if gateway_pid:
                    (home / 'stop').write_text('stop', encoding='utf-8')
                    deadline = time.time() + 3.0
                    while time.time() < deadline and not (home / 'exited').exists():
                        time.sleep(0.05)
                    if not (home / 'exited').exists():
                        terminate_pid(gateway_pid)
                        time.sleep(0.2)
                    wait_pid_exit(gateway_pid, timeout=5.0)


if __name__ == '__main__':
    unittest.main()
