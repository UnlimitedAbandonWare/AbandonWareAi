import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_oauth_keepalive.ps1'
CONFIG = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_configs' / 'startup.d' / 'oauth.json'

EXPECTED_REPLACED = {
    'AWX_ChatGPT_OAuth_Keepalive',
    'awx-oauth-refresh-aef5b5fde3',
    'AWX ChatGPT OAuth keepalive.lnk',
}


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def ps_quote(path):
    return str(path).replace("'", "''")


class TestPostBoot08OAuth(unittest.TestCase):
    def run_launcher(self, args):
        cmd = [
            'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', str(SCRIPT),
        ] + [str(arg) for arg in args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=str(ROOT))

    def output_json(self, completed):
        lines = [line for line in completed.stdout.splitlines() if line.strip().startswith('{')]
        self.assertTrue(lines, 'expected one JSON output line; stdout=%r stderr=%r' % (completed.stdout, completed.stderr))
        return json.loads(lines[-1])

    def write_test_config(self, directory, probe_type='fixedAvailable', wait_seconds=0):
        config = load_json(CONFIG)
        config['networkGate']['probeType'] = probe_type
        config['networkGate']['waitSeconds'] = wait_seconds
        config['networkGate']['pollIntervalSeconds'] = 1
        path = Path(directory) / 'oauth-test-config.json'
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(config, handle, indent=2)
        return path

    def write_fake_keepalive(self, directory, receipt, write_receipt=True, exit_code=0,
                             status='healthy', reason='none', alert='silent'):
        script = Path(directory) / 'fake_keepalive.py'
        receipt_literal = json.dumps(str(receipt))
        if write_receipt:
            body = """import json
from pathlib import Path
path = Path(%s)
path.parent.mkdir(parents=True, exist_ok=True)
state = {
    'schemaVersion': 'awx.chatgpt-oauth-keepalive.v1',
    'status': %s,
    'reason': %s,
    'alert': %s,
    'refreshSuppressed': False,
    'alertedCategories': [],
    'atUtc': '2026-11-27T11:00:00+00:00',
}
path.write_text(json.dumps(state, sort_keys=True) + '\\n', encoding='utf-8')
print(json.dumps({'status': 'fake-ok'}))
raise SystemExit(%d)
""" % (receipt_literal, json.dumps(status), json.dumps(reason), json.dumps(alert), exit_code)
        else:
            body = "print('no receipt written')\nraise SystemExit(%d)\n" % exit_code
        script.write_text(body, encoding='utf-8')
        return script

    def test_config_consolidates_legacy_runners_with_windowless_network_auth_contract(self):
        config = load_json(CONFIG)
        self.assertEqual('post-boot-startup-dropin/v1', config['schema'])
        self.assertEqual('chatgpt-oauth-keepalive', config['name'])
        self.assertTrue(config['enabled'])
        self.assertEqual('tier1_critical', config['tier'])
        self.assertEqual('network_auth', config['phase'])
        self.assertTrue(config['windowless'])
        self.assertTrue(config['requiresNetwork'])
        self.assertTrue(config['requiresAuth'])
        self.assertTrue(config['singleInstance'])
        self.assertEqual(['network'], config['dependencies'])
        self.assertEqual([], config['ports'])

        launcher = config['launcher']
        self.assertEqual('powershell-hidden', launcher['kind'])
        self.assertEqual('scripts/post_boot_oauth_keepalive.ps1', launcher['script'])
        self.assertIn('-WindowStyle', launcher['arguments'])
        self.assertIn('Hidden', launcher['arguments'])
        self.assertIn('-Run', launcher['arguments'])
        self.assertEqual('var/post-boot-oauth-keepalive.launcher.lock', launcher['lock'])
        self.assertNotIn('cmd.exe', json.dumps(launcher).lower())
        self.assertGreaterEqual(launcher['timeoutSeconds'], 30)
        self.assertLessEqual(launcher['timeoutSeconds'], 600)

        target = config['target']
        self.assertEqual('pythonw.exe', target['executable'])
        self.assertEqual('scripts/chatgpt_oauth_keepalive.py', target['script'])
        self.assertEqual(['-B', 'scripts/chatgpt_oauth_keepalive.py', '--run'], target['arguments'])
        self.assertEqual('var/chatgpt-oauth-keepalive.json', target['receipt'])
        self.assertNotIn('cmd.exe', json.dumps(target).lower())

        network = config['networkGate']
        self.assertTrue(network['enabled'])
        self.assertEqual('interface', network['probeType'])
        self.assertGreaterEqual(network['waitSeconds'], 0)
        self.assertLessEqual(network['waitSeconds'], 300)
        self.assertGreaterEqual(network['pollIntervalSeconds'], 1)
        self.assertLessEqual(network['pollIntervalSeconds'], 30)

        auth = config['auth']
        self.assertEqual('chatgpt-oauth-dpapi', auth['type'])
        self.assertTrue(auth['preserveExistingCredentials'])
        self.assertFalse(auth['readSecretFiles'])
        self.assertIn('.secrets/chatgpt_oauth_credentials.json', auth['neverRead'])
        self.assertIn('auth.json', auth['neverRead'])

        retry = config['retry']
        self.assertEqual(1, retry['maxAttempts'])
        self.assertEqual(0, retry['backoffSeconds'])
        self.assertFalse(retry['restartOnFailure'])

        replaced = {row['name']: row for row in config['replaces']}
        self.assertEqual(EXPECTED_REPLACED, set(replaced))
        self.assertEqual(2147946720, replaced['AWX_ChatGPT_OAuth_Keepalive']['observedLastResult'])
        self.assertEqual('oauth_keepalive.cmd', replaced['AWX_ChatGPT_OAuth_Keepalive']['legacyLaunch'])
        self.assertEqual(1, replaced['AWX ChatGPT OAuth keepalive.lnk']['legacyWindowStyle'])
        self.assertTrue(all(row['action'].endswith('after-cutover') for row in replaced.values()))

    def test_script_static_hidden_process_and_secret_boundary_contract(self):
        text = SCRIPT.read_text(encoding='utf-8')
        lowered = text.lower()
        self.assertIn('CreateNoWindow = $true', text)
        self.assertIn('UseShellExecute = $false', text)
        self.assertIn('RedirectStandardOutput = $true', text)
        self.assertIn('RedirectStandardError = $true', text)
        self.assertIn('GetIsNetworkAvailable', text)
        self.assertIn("'--run'", text)
        self.assertIn('[System.IO.FileShare]::None', text)
        self.assertIn('receipt-not-updated', text)
        self.assertIn('NETWORK_GATE_HOLD', text)
        self.assertIn('ALREADY_RUNNING', text)
        self.assertNotIn('.secrets/chatgpt_oauth_credentials.json', lowered)
        self.assertNotIn('.secrets/auth.json', lowered)
        self.assertNotIn('cmd.exe', lowered)
        self.assertNotIn('oauth_keepalive.cmd', lowered)
        self.assertNotIn('start-process', lowered)
        self.assertNotIn('winstyle=1', lowered)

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
    def test_dry_run_plans_hidden_launch_without_mutating_receipt_or_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            completed = self.run_launcher([
                '-DryRun', '-ConfigPath', config_path,
                '-ReceiptPath', receipt,
                '-LockPath', lock,
            ])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('DRY_RUN', payload['status'])
            self.assertTrue(payload['windowless'])
            self.assertTrue(payload['wouldLaunch'])
            self.assertEqual('fixedAvailable', payload['network']['probeType'])
            self.assertTrue(payload['network']['available'])
            self.assertFalse(payload['mutated'])
            self.assertFalse(receipt.exists(), 'dry-run must not create the redacted receipt')
            self.assertFalse(lock.exists(), 'dry-run must not create the launcher lock')
            self.assertFalse((base / 'var').exists(), 'dry-run must not create state directories')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_run_invokes_python_keepalive_and_accepts_redacted_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            fake = self.write_fake_keepalive(base, receipt)
            completed = self.run_launcher([
                '-Run', '-ConfigPath', config_path,
                '-PythonwPath', sys.executable,
                '-KeepaliveScript', fake,
                '-ReceiptPath', receipt,
                '-LockPath', lock,
                '-TimeoutSeconds', 20,
            ])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('RUN_COMPLETED', payload['status'])
            self.assertTrue(payload['launched'])
            self.assertTrue(payload['windowless'])
            self.assertEqual(0, payload['childExitCode'])
            self.assertEqual('healthy', payload['receipt']['status'])
            self.assertEqual('none', payload['receipt']['reason'])
            self.assertEqual('silent', payload['receipt']['alert'])
            self.assertGreater(payload['stdoutLength'], 0)
            self.assertTrue(receipt.is_file(), 'child keepalive must write the redacted receipt')
            receipt_doc = load_json(receipt)
            self.assertEqual('awx.chatgpt-oauth-keepalive.v1', receipt_doc['schemaVersion'])
            self.assertEqual('healthy', receipt_doc['status'])
            self.assertNotIn('token', json.dumps(receipt_doc).lower())
            self.assertNotIn('secret', json.dumps(receipt_doc).lower())

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_network_unavailable_gate_skips_launch_and_receipt_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base, probe_type='fixedUnavailable', wait_seconds=0)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            fake = self.write_fake_keepalive(base, receipt)
            completed = self.run_launcher([
                '-Run', '-ConfigPath', config_path,
                '-PythonwPath', sys.executable,
                '-KeepaliveScript', fake,
                '-ReceiptPath', receipt,
                '-LockPath', lock,
                '-TimeoutSeconds', 20,
            ])
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('NETWORK_GATE_HOLD', payload['status'])
            self.assertFalse(payload['launched'])
            self.assertFalse(payload['network']['available'])
            self.assertEqual('fixed-unavailable', payload['network']['reason'])
            self.assertEqual(1, payload['network']['attempts'])
            self.assertFalse(payload['mutated'])
            self.assertFalse(receipt.exists(), 'network hold must not run the child or write a receipt')
            self.assertFalse(lock.exists(), 'network hold happens before launcher lock creation')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_nonhealthy_child_exit_code_propagates_after_valid_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            fake = self.write_fake_keepalive(
                base, receipt, exit_code=1,
                status='transient', reason='unknown', alert='suppressed',
            )
            completed = self.run_launcher([
                '-Run', '-ConfigPath', config_path,
                '-PythonwPath', sys.executable,
                '-KeepaliveScript', fake,
                '-ReceiptPath', receipt,
                '-LockPath', lock,
                '-TimeoutSeconds', 20,
            ])
            self.assertEqual(1, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('RUN_COMPLETED', payload['status'])
            self.assertEqual(1, payload['childExitCode'])
            self.assertEqual('transient', payload['receipt']['status'])
            self.assertEqual('unknown', payload['receipt']['reason'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_existing_launcher_lock_returns_already_running_without_duplicate_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            lock.parent.mkdir(parents=True, exist_ok=True)
            fake = self.write_fake_keepalive(base, receipt)
            ready = base / 'lock-holder-ready.txt'
            command = (
                "$fs=[System.IO.FileStream]::new('%s'," % ps_quote(lock) +
                "[System.IO.FileMode]::OpenOrCreate,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None);"
                "[System.IO.File]::WriteAllText('%s','ready');" % ps_quote(ready) +
                "Start-Sleep -Seconds 20;"
                "$fs.Dispose()"
            )
            holder = subprocess.Popen([
                'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                '-Command', command,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
            try:
                for _ in range(50):
                    if ready.exists() or holder.poll() is not None:
                        break
                    time.sleep(0.1)
                self.assertTrue(ready.exists(), 'lock holder did not acquire the test lock')
                completed = self.run_launcher([
                    '-Run', '-ConfigPath', config_path,
                    '-PythonwPath', sys.executable,
                    '-KeepaliveScript', fake,
                    '-ReceiptPath', receipt,
                    '-LockPath', lock,
                    '-TimeoutSeconds', 20,
                ])
                self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
                payload = self.output_json(completed)
                self.assertEqual('ALREADY_RUNNING', payload['status'])
                self.assertFalse(payload['launched'])
                self.assertFalse(payload['mutated'])
                self.assertFalse(receipt.exists(), 'lock collision must not launch a duplicate child')
            finally:
                if holder.poll() is None:
                    holder.kill()
                holder.wait(timeout=10)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_successful_child_without_fresh_receipt_is_a_launcher_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = self.write_test_config(base)
            receipt = base / 'var' / 'chatgpt-oauth-keepalive.json'
            lock = base / 'var' / 'post-boot-oauth-keepalive.launcher.lock'
            fake = self.write_fake_keepalive(base, receipt, write_receipt=False)
            completed = self.run_launcher([
                '-Run', '-ConfigPath', config_path,
                '-PythonwPath', sys.executable,
                '-KeepaliveScript', fake,
                '-ReceiptPath', receipt,
                '-LockPath', lock,
                '-TimeoutSeconds', 20,
            ])
            self.assertEqual(1, completed.returncode, completed.stderr + completed.stdout)
            payload = self.output_json(completed)
            self.assertEqual('ERROR', payload['status'])
            self.assertIn('receipt-not-updated', payload['error'])
            self.assertFalse(receipt.exists())


if __name__ == '__main__':
    unittest.main()
