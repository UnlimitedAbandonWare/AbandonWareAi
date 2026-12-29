import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
CENTRAL_SOURCE = ROOT / 'scripts' / 'central_exec_coordinator.py'
DISPATCH_SOURCE = Path(r'C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1')
NOW = datetime(2026, 11, 27, 11, 0, tzinfo=timezone.utc)
BOOT = datetime(2026, 11, 27, 9, 30, 30, tzinfo=timezone.utc)


def load_module_from_path(module_name, path):
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def extract_powershell_function(text, name):
    start = text.index('function ' + name)
    brace = text.index('{', start)
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise AssertionError('unterminated PowerShell function ' + name)


def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def as_rows(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


class TestCentralCoordinatorBootReap(unittest.TestCase):
    def setUp(self):
        self.mod = load_module_from_path('central_exec_coordinator_live_test', CENTRAL_SOURCE)
        self.assertTrue(callable(getattr(self.mod, 'windows_last_boot_time', None)))
        self.assertTrue(callable(getattr(self.mod, '_owner_live', None)))

    def entry(self, worker, acquired, pid=None, pid_start=None, expires=None):
        return {
            'worker': worker,
            'pid': pid,
            'pidStart': pid_start,
            'hostHash': self.mod.machine_host_hash(),
            'acquiredAt': acquired.isoformat(),
            'expiresAt': (expires or (NOW + timedelta(hours=2))).isoformat(),
        }

    def test_pid_without_local_host_proof_is_not_reaped_or_probed(self):
        for host in (None, 'other-machine'):
            with self.subTest(host=host):
                claim = self.entry('unverified', BOOT - timedelta(minutes=10), pid=101, pid_start=555)
                claim['hostHash'] = host
                doc = {'claims': [claim], 'portAuth': None}
                with mock.patch.object(self.mod, 'windows_last_boot_time', return_value=BOOT), \
                        mock.patch.object(self.mod, 'pid_state') as probe:
                    self.assertEqual(0, self.mod.reap_stale(doc, NOW)['claimsReaped'])
                    probe.assert_not_called()
                    self.assertEqual([claim], doc['claims'])

    def test_reap_stale_reaps_preboot_null_dead_and_reused_but_keeps_postboot_entries(self):
        preboot = BOOT - timedelta(minutes=10)
        postboot = BOOT + timedelta(minutes=10)
        claims = [
            self.entry('preboot-null', preboot),
            self.entry('preboot-dead', preboot, pid=101, pid_start=555),
            self.entry('preboot-reused', preboot, pid=102, pid_start=555),
            self.entry('postboot-null', postboot),
            self.entry('postboot-live', postboot, pid=103, pid_start=555),
        ]

        def fake_pid_state(pid):
            return {
                101: ('exited', None),
                102: ('alive', 999),
                103: ('alive', 555),
            }[int(pid)]

        doc = {'claims': claims, 'portAuth': None}
        with mock.patch.object(self.mod, 'windows_last_boot_time', lambda now=None: BOOT), \
                mock.patch.object(self.mod, 'pid_state', side_effect=fake_pid_state):
            result = self.mod.reap_stale(doc, NOW)

        self.assertEqual(3, result['claimsReaped'])
        self.assertEqual(['postboot-null', 'postboot-live'], [c['worker'] for c in doc['claims']])
        self.assertFalse(result['portAuthReaped'])

    def test_reap_stale_applies_the_same_boot_boundary_to_port_auth(self):
        preboot_auth = self.entry('preboot-auth', BOOT - timedelta(minutes=10))
        postboot_auth = self.entry('postboot-auth', BOOT + timedelta(minutes=10))
        with mock.patch.object(self.mod, 'windows_last_boot_time', lambda now=None: BOOT):
            pre_doc = {'claims': [], 'portAuth': preboot_auth}
            pre_result = self.mod.reap_stale(pre_doc, NOW)
            post_doc = {'claims': [], 'portAuth': postboot_auth}
            post_result = self.mod.reap_stale(post_doc, NOW)

        self.assertTrue(pre_result['portAuthReaped'])
        self.assertIsNone(pre_doc['portAuth'])
        self.assertFalse(post_result['portAuthReaped'])
        self.assertIs(post_doc['portAuth'], postboot_auth)

    def test_real_windows_boot_probe_is_available_and_not_in_the_future(self):
        if os.name != 'nt':
            self.skipTest('Windows-only boot probe')
        now = datetime.now(timezone.utc)
        boot = self.mod.windows_last_boot_time(now)
        self.assertIsNotNone(boot)
        self.assertIsNotNone(boot.tzinfo)
        self.assertLessEqual(boot, now)


@unittest.skipUnless(os.name == 'nt', 'PowerShell lock-prune harness requires Windows')
class TestDispatchBootAwareLockPrune(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = DISPATCH_SOURCE.read_text(encoding='utf-8-sig')
        self.assertIn('function Get-DispatchLastBootTime', self.source)
        self.assertIn('proven_dead_preboot_no_owner', self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def build_harness(self):
        base = Path(self.tmp.name)
        functions = '\n\n'.join([
            extract_powershell_function(self.source, 'Get-DispatchLastBootTime'),
            extract_powershell_function(self.source, 'Get-DispatchLockPruneClass'),
            extract_powershell_function(self.source, 'Invoke-StaleDispatchLockPrune'),
        ])
        lock_dir = base / 'locks'
        runs_dir = base / 'runs'
        runs_dir.mkdir()
        harness = base / 'harness.ps1'
        script = """
$ErrorActionPreference = 'Stop'
$LockDir = {lock_dir}
$RunsDir = {runs_dir}
$script:DispatchBootChecked = $false
$script:DispatchBootAt = $null
$script:GlobalLockHandle = [pscustomobject]@{{owner='postboot18-test'}}
function Get-RlSetting([string]$k, $def) {{ return $def }}

{functions}

New-Item -ItemType Directory -Force -Path $LockDir | Out-Null
$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
$specs = @(
  @{{name='preboot-null.json'; startedAt=$boot.AddMinutes(-10).ToString('o'); hash=('a' * 64); pid=$null; contract='run_verified_command.v2'; gen=[guid]::NewGuid().ToString()}},
  @{{name='postboot-null.json'; startedAt=$boot.AddMinutes(1).ToString('o'); hash=('b' * 64); pid=$null; contract='run_verified_command.v2'; gen=[guid]::NewGuid().ToString()}},
  @{{name='preboot-pid.json'; startedAt=$boot.AddMinutes(-10).ToString('o'); hash=('c' * 64); pid=99999999; contract='run_verified_command.v2'; gen=[guid]::NewGuid().ToString()}},
  @{{name='preboot-legacy-contract.json'; startedAt=$boot.AddMinutes(-10).ToString('o'); hash=('d' * 64); pid=$null; contract='run_verified_command.v1'; gen=[guid]::NewGuid().ToString()}}
)
foreach ($spec in $specs) {{
  $runDir = Join-Path $RunsDir ([IO.Path]::GetFileNameWithoutExtension($spec['name']))
  $obj = [pscustomobject]@{{
    hash=$spec['hash']
    runDir=$runDir
    startedAt=$spec['startedAt']
    pid=$spec['pid']
    launchedPid=$null
    expectedLaunchedPid=$null
    expectedRecorderPid=$null
    runTimeoutSeconds=864000
    receiptContract=$spec['contract']
    files=@('scripts/example.py')
    generation=$spec['gen']
  }}
  $obj | ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $LockDir ($spec['name'])) -Encoding UTF8
}}
$locks = @(Get-ChildItem -LiteralPath $LockDir -Filter '*.json' -File)
$result = Invoke-StaleDispatchLockPrune $locks $null
$out = [ordered]@{{
  pruned=@($result.pruned | ForEach-Object {{ [pscustomobject]@{{file=$_.file;cls=$_.cls}} }})
  kept=@($result.kept | ForEach-Object {{ [pscustomobject]@{{file=$_.file;cls=$_.cls}} }})
  preLockExists=(Test-Path -LiteralPath (Join-Path $LockDir 'preboot-null.json'))
  postLockExists=(Test-Path -LiteralPath (Join-Path $LockDir 'postboot-null.json'))
  pidLockExists=(Test-Path -LiteralPath (Join-Path $LockDir 'preboot-pid.json'))
  legacyLockExists=(Test-Path -LiteralPath (Join-Path $LockDir 'preboot-legacy-contract.json'))
  archiveMatches=@(Get-ChildItem -LiteralPath $LockDir -Recurse -Filter 'preboot-null.json' -File -ErrorAction SilentlyContinue | ForEach-Object {{ $_.FullName }})
}}
$out | ConvertTo-Json -Compress -Depth 6
""".format(lock_dir=ps_quote(lock_dir), runs_dir=ps_quote(runs_dir), functions=functions)
        with open(harness, 'w', encoding='utf-8', newline='\r\n') as handle:
            handle.write(script)
        return harness, lock_dir

    def test_invoke_stale_dispatch_lock_prune_immediately_prunes_only_compliant_preboot_pid_null_lock(self):
        harness, _lock_dir = self.build_harness()
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(harness)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(0, completed.returncode, completed.stdout + '\n' + completed.stderr)
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        self.assertTrue(lines, 'PowerShell harness emitted no JSON payload')
        payload = json.loads(lines[-1])
        pruned = as_rows(payload.get('pruned'))
        kept = as_rows(payload.get('kept'))
        pruned_by_file = {row['file']: row['cls'] for row in pruned}
        kept_by_file = {row['file']: row['cls'] for row in kept}

        self.assertEqual('proven_dead_preboot_no_owner', pruned_by_file.get('preboot-null.json'))
        self.assertEqual('unknown', kept_by_file.get('postboot-null.json'))
        self.assertEqual('unknown', kept_by_file.get('preboot-pid.json'))
        self.assertEqual('unknown', kept_by_file.get('preboot-legacy-contract.json'))
        self.assertFalse(payload['preLockExists'])
        self.assertTrue(payload['postLockExists'])
        self.assertTrue(payload['pidLockExists'])
        self.assertTrue(payload['legacyLockExists'])
        self.assertEqual(1, len(as_rows(payload.get('archiveMatches'))))


if __name__ == '__main__':
    unittest.main()
