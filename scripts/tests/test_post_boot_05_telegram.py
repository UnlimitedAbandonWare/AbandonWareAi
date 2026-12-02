import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
W05 = ROOT / 'data' / 'agent-handoff' / 'post-boot-20261127' / 'staged_patches' / 'w05'
BRIDGE = W05 / 'Bridge-Recovery.ps1'
INVOKE = W05 / 'Invoke-GrokTelegramRecovery.ps1'
PATCH = W05 / 'patch.diff'


def ps_quote(value):
    return str(value).replace("'", "''")


def run_powershell(command, timeout=30):
    return subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(ROOT),
    )


def write_json(path, payload):
    with open(path, 'w', encoding='utf-8', newline='') as handle:
        json.dump(payload, handle, separators=(',', ':'))


class TestPostBoot05Telegram(unittest.TestCase):
    def assert_ps_ok(self, command, timeout=30):
        completed = run_powershell(command, timeout=timeout)
        self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
        return completed

    def test_staged_powershell_files_parse(self):
        files = ','.join("'{}'".format(ps_quote(path)) for path in (BRIDGE, INVOKE))
        command = (
            '$count=0;'
            f'foreach($file in @({files})){{'
            '$tokens=$null;$errors=$null;'
            '[void][System.Management.Automation.Language.Parser]::ParseFile($file,[ref]$tokens,[ref]$errors);'
            'if($errors){$errors | ForEach-Object { Write-Error ($_.Message) };$count += $errors.Count}'
            '};'
            'if($count -gt 0){exit 1};'
            "Write-Output 'PARSE_OK'"
        )
        completed = self.assert_ps_ok(command)
        self.assertIn('PARSE_OK', completed.stdout)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_pre_boot_legacy_backoff_is_reset_on_first_postboot_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            write_json(run_dir / 'recovery-state.json', {
                'consecutiveAttempts': 4,
                'attemptsUtc': [
                    '2026-11-27T17:42:00.0000000Z',
                    '2026-11-27T17:50:00.0000000Z',
                    '2026-11-27T17:54:00.0000000Z',
                ],
                'nextAttemptUtc': '2026-11-27T18:18:00.0000000Z',
            })
            command = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$boot=[DateTime]::Parse(\'2026-11-27T18:00:00Z\').ToUniversalTime();'
                '$now=[DateTime]::Parse(\'2026-11-27T18:05:00Z\').ToUniversalTime();'
                '$result = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $now -BootTimeUtc $boot;'
                'if($null -eq $result){Write-Output \'ALLOWED\'}else{Write-Output (\'BLOCKED:\' + $result)}'
            )
            completed = self.assert_ps_ok(command)
            self.assertIn('ALLOWED', completed.stdout)
            self.assertNotIn('BLOCKED:', completed.stdout)

            state = json.loads((run_dir / 'recovery-state.json').read_text(encoding='utf-8'))
            self.assertEqual(1, state['consecutiveAttempts'])
            self.assertEqual(1, len(state['attemptsUtc']))
            self.assertTrue(state['attemptsUtc'][0].startswith('2026-11-27T18:05:00'), state['attemptsUtc'])
            self.assertEqual('2026-11-27T18:00:00.0000000Z', state['bootStartUtc'])
            self.assertTrue(state['nextAttemptUtc'].startswith('2026-11-27T18:10:00'), state['nextAttemptUtc'])
            recovery_log = (run_dir / 'recovery.log').read_text(encoding='utf-8')
            self.assertIn('prior_boot_backoff_reset', recovery_log)

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_marked_prior_boot_state_resets_on_new_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            write_json(run_dir / 'recovery-state.json', {
                'consecutiveAttempts': 3,
                'attemptsUtc': ['2026-11-27T17:54:00.0000000Z'],
                'nextAttemptUtc': '2026-11-27T18:18:00.0000000Z',
                'bootStartUtc': '2026-11-26T09:30:00.0000000Z',
            })
            command = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$boot=[DateTime]::Parse(\'2026-11-27T18:00:00Z\').ToUniversalTime();'
                '$now=[DateTime]::Parse(\'2026-11-27T18:05:00Z\').ToUniversalTime();'
                '$result = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $now -BootTimeUtc $boot;'
                'if($null -eq $result){Write-Output \'ALLOWED\'}else{Write-Output (\'BLOCKED:\' + $result)}'
            )
            completed = self.assert_ps_ok(command)
            self.assertIn('ALLOWED', completed.stdout)
            state = json.loads((run_dir / 'recovery-state.json').read_text(encoding='utf-8'))
            self.assertEqual(1, state['consecutiveAttempts'])
            self.assertEqual('2026-11-27T18:00:00.0000000Z', state['bootStartUtc'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_same_boot_legacy_state_without_marker_keeps_backoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            write_json(run_dir / 'recovery-state.json', {
                'consecutiveAttempts': 2,
                'attemptsUtc': ['2026-11-27T18:01:00.0000000Z'],
                'nextAttemptUtc': '2026-11-27T18:11:00.0000000Z',
            })
            command = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$boot=[DateTime]::Parse(\'2026-11-27T18:00:00Z\').ToUniversalTime();'
                '$now=[DateTime]::Parse(\'2026-11-27T18:05:00Z\').ToUniversalTime();'
                '$result = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $now -BootTimeUtc $boot;'
                'if($null -eq $result){Write-Output \'ALLOWED\'}else{Write-Output (\'BLOCKED:\' + $result)}'
            )
            completed = self.assert_ps_ok(command)
            self.assertIn('BLOCKED:backoff', completed.stdout)
            state = json.loads((run_dir / 'recovery-state.json').read_text(encoding='utf-8'))
            self.assertEqual(2, state['consecutiveAttempts'])
            self.assertNotIn('bootStartUtc', state)
            log_path = run_dir / 'recovery.log'
            if log_path.exists():
                self.assertNotIn('prior_boot_backoff_reset', log_path.read_text(encoding='utf-8'))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_same_boot_backoff_and_hourly_budget_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            command = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$boot=[DateTime]::Parse(\'2026-11-27T18:00:00Z\').ToUniversalTime();'
                '$base=[DateTime]::Parse(\'2026-11-27T18:01:00Z\').ToUniversalTime();'
                '$r1 = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $base -BootTimeUtc $boot;'
                '$r2 = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $base.AddMinutes(1) -BootTimeUtc $boot;'
                '$r3 = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $base.AddMinutes(5) -BootTimeUtc $boot;'
                '$r4 = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $base.AddMinutes(15) -BootTimeUtc $boot;'
                '$r5 = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $base.AddMinutes(35) -BootTimeUtc $boot;'
                '$results=@('
                '$(if($null -eq $r1){\'allowed\'}else{$r1}),'
                '$(if($null -eq $r2){\'allowed\'}else{$r2}),'
                '$(if($null -eq $r3){\'allowed\'}else{$r3}),'
                '$(if($null -eq $r4){\'allowed\'}else{$r4}),'
                '$(if($null -eq $r5){\'allowed\'}else{$r5})'
                ');'
                'Write-Output ($results -join \',\')'
            )
            completed = self.assert_ps_ok(command)
            self.assertIn('allowed,backoff,allowed,allowed,rate_limited', completed.stdout)

            state = json.loads((run_dir / 'recovery-state.json').read_text(encoding='utf-8'))
            self.assertEqual(3, state['consecutiveAttempts'])
            self.assertEqual(3, len(state['attemptsUtc']))
            self.assertEqual('2026-11-27T18:00:00.0000000Z', state['bootStartUtc'])
            log_path = run_dir / 'recovery.log'
            if log_path.exists():
                self.assertNotIn('prior_boot_backoff_reset', log_path.read_text(encoding='utf-8'))

            jitter_cmd = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$now=[DateTime]::Parse(\'2026-11-27T18:36:00Z\').ToUniversalTime();'
                '$bootJitter=[DateTime]::Parse(\'2026-11-27T18:00:02.1230000Z\').ToUniversalTime();'
                '$r = Reserve-BridgeRecoveryAttempt -RunDir $dir -Now $now -BootTimeUtc $bootJitter;'
                'Write-Output (ConvertTo-Json $r -Compress)'
            )
            jitter_done = self.assert_ps_ok(jitter_cmd)
            self.assertIn('rate_limited', jitter_done.stdout)
            if log_path.exists():
                self.assertNotIn('prior_boot_backoff_reset', log_path.read_text(encoding='utf-8'))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell behavioral tests require Windows')
    def test_fatal_holds_survive_across_boot_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            write_json(run_dir / 'recovery-state.json', {
                'consecutiveAttempts': 2,
                'attemptsUtc': ['2026-11-27T17:50:00.0000000Z'],
                'nextAttemptUtc': '2026-11-27T18:20:00.0000000Z',
            })
            command = (
                '$ErrorActionPreference="Stop";'
                f'. \'{ps_quote(BRIDGE)}\';'
                f'$dir=\'{ps_quote(run_dir)}\';'
                '$now=[DateTime]::Parse(\'2026-11-27T18:05:00Z\').ToUniversalTime();'
                '$reasons=@(\'http_401\',\'http_403\',\'http_429\',\'poll_conflict\');'
                'foreach($reason in $reasons){'
                '@{reason=$reason;kind=\'fatal\';pid=$null;nonce=$null;utc=\'2026-11-27T17:55:00.0000000Z\'} | '
                'ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $dir \'bridge-hold.json\') -Encoding UTF8;'
                '$decision = Get-BridgeHoldDecision -RunDir $dir -Now $now;'
                'if($decision.action -ne \'fatal\' -or $decision.reason -ne $reason){exit 11};'
                '$block = Get-BridgeRecoveryBlock -RunDir $dir -Now $now;'
                'if($block -ne \'hold\'){exit 12};'
                'if($reason -ne \'poll_conflict\'){Remove-Item -LiteralPath (Join-Path $dir \'bridge-hold.json\') -Force}'
                '};'
                'Write-Output \'FATAL_HOLDS_OK\''
            )
            completed = self.assert_ps_ok(command)
            self.assertIn('FATAL_HOLDS_OK', completed.stdout)
            final_hold = json.loads((run_dir / 'bridge-hold.json').read_text(encoding='utf-8-sig'))
            self.assertEqual('poll_conflict', final_hold['reason'])
            self.assertEqual('fatal', final_hold['kind'])

    def test_invoke_dropin_preserves_exclusive_lock_contract(self):
        text = INVOKE.read_text(encoding='utf-8')
        self.assertIn('bridge-start.lock', text)
        self.assertIn('[IO.FileShare]::None', text)
        self.assertIn('$lock.Dispose()', text)
        self.assertLess(
            text.index('bridge-start.lock'),
            text.index('Get-BridgeRecoveryBlock -RunDir $runDir'),
            'the recovery inspection must remain inside the pre-existing exclusive lock',
        )
        bridge = BRIDGE.read_text(encoding='utf-8')
        reserve_start = bridge.index('function Reserve-BridgeRecoveryAttempt')
        reserve_end = bridge.index('function Clear-BridgeRecoveryState')
        reserve = bridge[reserve_start:reserve_end]
        self.assertNotIn('[IO.File]::Open', reserve)
        self.assertIn('BootTimeUtc', reserve)

    def test_patch_diff_records_boot_aware_staging(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertIn('Bridge-Recovery.ps1', text)
        self.assertIn('Get-BridgeRecoveryBootTimeUtc', text)
        self.assertIn('bootStartUtc', text)
        self.assertIn('prior_boot_backoff_reset', text)


if __name__ == '__main__':
    unittest.main()
