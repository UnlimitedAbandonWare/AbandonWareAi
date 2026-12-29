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
MANIFEST = ROOT / 'configs' / 'post-boot.d' / 'hermes.json'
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
        except OSError:
            return False
        # On Windows os.kill(pid, 0) can deliver CTRL_C_EVENT.
        return kernel32.GetLastError() == 87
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
        return subprocess.run(cmd, capture_output=True, text=True, timeout=40, cwd=str(ROOT), env=env,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def write_fake_gateway_package(self, base):
        # A venv with Hermes installed must never be able to service a fixture
        # import, even if the launcher returns while the child is still starting.
        package_root = Path(base) / 'pydeps'
        check = subprocess.run(
            [sys._base_executable, '-I', '-B', '-c',
             "import importlib.util; assert importlib.util.find_spec('hermes_cli') is None"],
            cwd=base, capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(0, check.returncode, 'fixture needs a base interpreter without Hermes')
        package = package_root / 'hermes_cli'
        package.mkdir(parents=True)
        (package / '__init__.py').write_text('', encoding='utf-8')
        (package / 'main.py').write_text(textwrap.dedent('''
            import json
            import msvcrt
            import os
            import ctypes
            import time

            home = os.environ.get('HERMES_HOME')
            if not home:
                raise SystemExit(2)
            os.makedirs(home, exist_ok=True)
            if ctypes.windll.kernel32.GetConsoleWindow():
                raise SystemExit(23)
            with open(os.path.join(home, 'starts.log'), 'a', encoding='utf-8') as handle:
                handle.write(str(os.getpid()) + '\\n')
            print("gateway-start", flush=True)
            if os.environ.get('FAKE_EXIT'):
                raise SystemExit(17)
            time.sleep(float(os.environ.get('FAKE_DELAY', '0')))
            record = {
                'pid': os.getpid(),
                'kind': 'hermes-gateway',
                'argv': ['-m', 'hermes_cli.main', 'gateway', 'run'],
            }
            lock = open(os.path.join(home, 'gateway.lock'), 'w+', encoding='utf-8')
            json.dump(record, lock)
            lock.flush()
            lock.seek(1024 * 1024)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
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
        self.assertEqual('powershell.exe', task['action']['execute'])
        self.assertEqual('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass '
                         '-File "%PROJECT_ROOT%\\scripts\\post_boot_hermes_launch.ps1" -Headless',
                         task['action']['arguments'])
        self.assertEqual('%PROJECT_ROOT%', task['action']['workingDirectory'])
        self.assertEqual('AWX-HermesEnsure', task['logonOwner'])
        self.assertFalse(task['logonTriggerEnabled'])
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
        self.assertIn('-WindowStyle Hidden', load_json(MANIFEST)['services'][0]['scheduledTask']['action']['arguments'])
        self.assertIn('subprocess.CREATE_NO_WINDOW', text)
        self.assertIn('close_fds=True', text)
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
    def test_delayed_pid_concurrent_launch_and_wrong_home(self):
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home, workdir = base / 'home', base / 'work'
            home.mkdir()
            workdir.mkdir()
            env = {'PYTHONPATH': str(self.write_fake_gateway_package(base)), 'FAKE_DELAY': '3',
                   'PYTHONNOUSERSITE': '1'}
            args = self.launcher_args(sys._base_executable, home, workdir, base / 'venv')
            try:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    runs = list(pool.map(lambda _: self.run_launcher(args, env), range(3)))
                results = [self.output_json(run) for run in runs]
                self.assertEqual([0]*3, [run.returncode for run in runs])
                self.assertEqual(['LAUNCHED', 'REUSED', 'REUSED'], sorted(r['status'] for r in results))
                owner = load_json(home / 'gateway.pid')['pid']
                self.assertEqual({owner}, {r['pid'] for r in results})
                self.assertEqual([str(owner)], (home / 'starts.log').read_text().splitlines())
                other = base / 'other'
                other.mkdir()
                (other / 'gateway.pid').write_bytes((home / 'gateway.pid').read_bytes())
                same_dir = self.launcher_args(sys._base_executable, other, workdir, base / 'venv')
                for copied_lock in (False, True):
                    if copied_lock:
                        (other / 'gateway.lock').write_bytes((home / 'gateway.lock').read_bytes())
                    status = self.output_json(self.run_launcher(['-DryRun'] + same_dir, env))
                    self.assertEqual('hold-unverified-pid', status['action'])
                    self.assertFalse(status['wouldLaunch'] or status['wouldReuse'])
                elsewhere = self.launcher_args(sys._base_executable, other, base, base / 'venv')
                wrong = self.output_json(self.run_launcher(['-DryRun'] + elsewhere, env))
                self.assertFalse(wrong['wouldReuse'])
                self.assertFalse(wrong['wouldLaunch'])
                (home / 'gateway_state.json').write_text(json.dumps(
                    {'pid': owner, 'gateway_state': 'starting'}))
                reused = self.output_json(self.run_launcher(args, env))
                self.assertEqual('starting', reused['gatewayState'])
                self.assertFalse(reused['spawned'])
            finally:
                (home / 'stop').touch()
                if (home / 'starts.log').exists():
                    for pid in (home / 'starts.log').read_text().splitlines():
                        wait_pid_exit(int(pid))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_running_legacy_task_blocks_before_process_or_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / 'hermes'
            command = (
                f"$env:LOCALAPPDATA='{ps_quote(root)}';"
                "function Get-ScheduledTask { [pscustomobject]@{ TaskName='Hermes_Gateway';"
                "State='Running';Actions=[pscustomobject]@{Execute="
                "'%s'}} };" % ps_quote(home / 'gateway-service' / 'Hermes_Gateway.cmd')
            )
            command += (f"& '{ps_quote(SCRIPT)}' -DryRun -HermesHome '{ps_quote(home)}' "
                        f"-PythonwPath '{ps_quote(sys._base_executable)}' -WorkingDirectory '{ps_quote(root)}'")
            run = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                                  'Bypass', '-Command', command], timeout=20, capture_output=True,
                                 text=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(0, run.returncode, run.stderr)
            result = self.output_json(run)
            self.assertEqual('legacy-task-in-flight', result['pidFileDetail'])
            self.assertFalse(result['wouldLaunch'] or result['wouldReuse'])
            self.assertFalse(home.exists())

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_uv_windowless_child_with_pid_gap_and_wrapper_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home, work, venv = base / 'home', base / 'work', base / 'venv'
            work.mkdir()
            site = venv / 'Lib' / 'site-packages'
            site.parent.mkdir(parents=True)
            self.write_fake_gateway_package(base).rename(site)
            runtime = Path(sys._base_executable).parent
            (venv / 'pyvenv.cfg').write_text(f'home = {runtime}\nuv = test\n', encoding='utf-8')
            args = self.launcher_args(venv / 'Scripts' / 'pythonw.exe', home, work, venv)
            env = {'PYTHONNOUSERSITE': '1', 'PYTHONPATH': '', 'FAKE_EXIT': ''}
            try:
                result = self.output_json(self.run_launcher(args, env))
                self.assertEqual('LAUNCHED', result['status'])
                self.assertEqual(runtime / 'pythonw.exe', Path(result['executable']))
                self.assertEqual(result['launchPid'], result['pid'])
                (home / 'gateway.pid').unlink()
                pending = self.output_json(self.run_launcher(['-DryRun'] + args, env))
                self.assertEqual('hold-unverified-pid', pending['action'])
                self.assertFalse(pending['wouldLaunch'])
                self.assertEqual([str(result['pid'])], (home / 'starts.log').read_text().splitlines())
            finally:
                if home.exists():
                    (home / 'stop').touch()
                if (home / 'starts.log').exists():
                    for pid in (home / 'starts.log').read_text().splitlines():
                        wait_pid_exit(int(pid))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_early_exit_reported_and_stale_pid_recovered(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            (home / 'gateway.pid').write_text('2147483646')
            env = {'PYTHONPATH': str(self.write_fake_gateway_package(base)), 'FAKE_EXIT': '1',
                   'PYTHONNOUSERSITE': '1'}
            args = self.launcher_args(sys._base_executable, home, base, base / 'venv')
            run = self.run_launcher(args, env)
            self.assertNotEqual(0, run.returncode)
            result = self.output_json(run)
            self.assertEqual('not-running', result['pidFileState'])
            self.assertEqual('ERROR', result['status'])
            self.assertEqual(17, result['exitCode'])
            self.assertTrue(result['spawned'])
            self.assertEqual(1, len((home / 'starts.log').read_text().splitlines()))
            self.assertIn('gateway-start', Path(result['stdoutLog']).read_text())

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
            env_extra = {'PYTHONPATH': str(package_root), 'PYTHONNOUSERSITE': '1'}
            args = self.launcher_args(sys._base_executable, home, workdir, virtualenv)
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
