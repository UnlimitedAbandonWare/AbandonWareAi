import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from rag_restart_policy import decide

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
AGENT_ENV = (
    'DEVIN', 'AGENT_SESSION', 'AWX_AGENT_WORKER', 'CI', 'CONTINUOUS_INTEGRATION',
    'CODEX', 'CODEX_SESSION', 'CODEX_THREAD_ID', 'ANTIGRAVITY', 'AGY_SESSION',
    'NONINTERACTIVE', 'AWX_RAG_NO_PAUSE', 'AWX_HEADLESS', 'AWX_NONINTERACTIVE',
)


def copy_launcher_scripts(base):
    scripts = base / 'scripts'
    scripts.mkdir(parents=True)
    for name in ('start_rag_stack.ps1', 'chat_ui_vibe_lifecycle.ps1'):
        shutil.copy2(ROOT / 'scripts' / name, scripts / name)
    return scripts


def run_powershell_file(path, *args, timeout=30):
    env = os.environ.copy()
    for key in AGENT_ENV:
        env.pop(key, None)
    command = [str(POWERSHELL), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(path)]
    command.extend(str(arg) for arg in args)
    return subprocess.run(command, capture_output=True, env=env, timeout=timeout)


def ps_function_text(source, name):
    marker = 'function ' + name + ' {'
    start = source.index(marker)
    following = source.find('\nfunction ', start + len(marker))
    return source[start:following if following >= 0 else len(source)]


class RestartPolicyTest(unittest.TestCase):
    def test_all_states_in_priority_order(self):
        cases = [
            ('manualStopActive', 'MANUAL_STOP_ACTIVE', 'HOLD_MANUAL_STOP', False),
            ('startFailed', 'START_FAILED_ROLLBACK', 'ROLLBACK_TO_LAST_GOOD_BUILD', False),
            ('buildFailed', 'BUILD_FAILED', 'KEEP_RUNNING_SERVER_AND_ANALYZE_BUILD', True),
            ('restartInProgress', 'RESTART_IN_PROGRESS', 'COALESCE_PENDING_EDITS', True),
            ('expiredLockReclaimable', 'EXPIRED_LOCK_RECLAIMABLE', 'RECLAIM_LOCK_AND_RESCAN', True),
            ('relatedWorkInProgress', 'RELATED_WORK_IN_PROGRESS', 'DEFER_AND_WATCH_FOR_SAFE_WINDOW', True),
            ('transientConflict', 'TRANSIENT_CONFLICT', 'ENQUEUE_REFLECTION_AND_RECHECK', True),
        ]
        scan = {key: True for key, *_ in cases}
        for key, state, action, retryable in cases:
            with self.subTest(state=state):
                result = decide(scan)
                self.assertEqual(result['schemaVersion'], 'awx.rag_restart_policy.v1')
                self.assertEqual((result['state'], result['action'], result['retryable']),
                                 (state, action, retryable))
                self.assertFalse(result['autoRestartAllowed'])
                self.assertTrue(result['blockerReasons'])
                if state in ('MANUAL_STOP_ACTIVE', 'BUILD_FAILED'):
                    self.assertTrue(result['preserveRunningServer'])
            del scan[key]
        result = decide(scan)
        self.assertEqual(result['state'], 'RESTART_READY')
        self.assertEqual(result['action'], 'BUILD_VERIFY_AND_RESTART_NOW')
        self.assertTrue(result['autoRestartAllowed'])

    def test_time_and_attempt_caps_preserve_blockers(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for state in ('BUILD_FAILED', 'EXPIRED_LOCK_RECLAIMABLE',
                      'RELATED_WORK_IN_PROGRESS', 'TRANSIENT_CONFLICT'):
            scan = {'state': state, 'blockerReasons': ['fixture-blocker']}
            with self.subTest(state=state):
                self.assertTrue(decide(scan, attempt_count=11)['retryable'])
                for kwargs in ({'attempt_count': 12},
                               {'first_blocked_at': now - timedelta(seconds=900), 'now_utc': now}):
                    result = decide(scan, **kwargs)
                    self.assertFalse(result['retryable'])
                    self.assertTrue(result['escalated'])
                    self.assertEqual(result['blockerReasons'], ['fixture-blocker'])
                    self.assertEqual(result['escalationCode'], 'ORCHESTRATOR_REJUDGMENT_REQUIRED')


@unittest.skipUnless(os.name == 'nt', 'Windows PowerShell 5.1 regression fixture requires Windows')
class StartRagPowerShellRegressionTest(unittest.TestCase):
    def launcher_fixture(self):
        temp = tempfile.TemporaryDirectory(prefix='awx-rag-ps-regression-')
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        copy_launcher_scripts(base)
        return base

    def read_json_result(self, path):
        return json.loads(path.read_text(encoding='utf-8-sig'))

    def test_headless_launch_awx_headless_zero_and_false_are_false_one_is_true(self):
        base = self.launcher_fixture()
        result_path = base / 'headless-result.json'
        harness = base / 'headless-harness.ps1'
        harness.write_text(r'''
param([string]$FixtureRoot,[string]$ResultOut)
$ErrorActionPreference = 'Stop'
. (Join-Path $FixtureRoot 'scripts\start_rag_stack.ps1')
foreach ($name in @('AWX_RAG_NO_PAUSE','AWX_NONINTERACTIVE','AWX_HEADLESS','CODEX_THREAD_ID','DEVIN','ANTIGRAVITY')) {
    Remove-Item -Path ('Env:\' + $name) -ErrorAction SilentlyContinue
}
$rows = @()
foreach ($value in @('0','false','1')) {
    [Environment]::SetEnvironmentVariable('AWX_HEADLESS',$value,'Process')
    $rows += [pscustomobject]@{value=$value;result=(Test-RagHeadlessLaunch)}
}
Remove-Item -Path Env:\AWX_HEADLESS -ErrorAction SilentlyContinue
$rows | ConvertTo-Json -Compress | Set-Content -LiteralPath $ResultOut -Encoding UTF8
'''.lstrip(), encoding='utf-8')
        completed = run_powershell_file(harness, base, result_path)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        rows = self.read_json_result(result_path)
        self.assertEqual({row['value']: row['result'] for row in rows}, {'0': False, 'false': False, '1': True})

    def test_managed_main_stop_main_fence_and_force_restart_forwarding(self):
        base = self.launcher_fixture()
        args_path = base / 'managed-args.jsonl'
        result_path = base / 'managed-result.json'
        (base / 'scripts' / 'rag_main_lifecycle.py').write_text('''import json, os, sys
out = os.environ.get("AWX_MANAGED_ARGS_OUT")
if out:
    with open(out, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(sys.argv[1:]) + "\\n")
print(json.dumps({"ok": True, "status": "ready", "decision": "fixture-ready", "exitCode": 0, "readiness": {"ready": True}}))
''', encoding='utf-8')
        harness = base / 'managed-harness.ps1'
        harness.write_text(r'''
param([string]$FixtureRoot,[string]$PythonExe,[string]$ArgsOut,[string]$ResultOut)
$ErrorActionPreference = 'Stop'
. (Join-Path $FixtureRoot 'scripts\start_rag_stack.ps1')
function Get-Command {
    [CmdletBinding()]
    param([Parameter(Position=0)][string]$Name)
    if ($Name -like 'python*') { return [pscustomobject]@{Source=$PythonExe} }
    return $null
}
$env:AWX_MANAGED_ARGS_OUT = $ArgsOut
$code1 = Invoke-RagManagedMain -ForceRestart:$false -Caller 'desktop-user'
$code2 = Invoke-RagManagedMain -ForceRestart:$true -Caller 'desktop-user'
[pscustomobject]@{code1=$code1;code2=$code2} | ConvertTo-Json -Compress | Set-Content -LiteralPath $ResultOut -Encoding UTF8
'''.lstrip(), encoding='utf-8')
        completed = run_powershell_file(harness, base, sys.executable, args_path, result_path, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = self.read_json_result(result_path)
        self.assertEqual((result['code1'], result['code2']), (0, 0))
        calls = [json.loads(line) for line in args_path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(calls), 2, calls)
        for call in calls:
            self.assertEqual(call[0], 'start')
            self.assertIn('--root', call)
            self.assertIn('--json', call)
            self.assertNotIn('stop-main', call)
        self.assertNotIn('--force-restart', calls[0])
        self.assertIn('--force-restart', calls[1])
        source = (ROOT / 'scripts' / 'start_rag_stack.ps1').read_text(encoding='utf-8-sig')
        managed = ps_function_text(source, 'Invoke-RagManagedMain')
        self.assertNotIn('stop-main', managed)
        self.assertIn('if (-not $CheckOnly -and $effectiveForceRestart)', managed)
        self.assertIn("$lifecycleArgs += '--force-restart'", managed)

    def test_wear_role_and_foreign_ports_stay_strictly_fenced(self):
        base = self.launcher_fixture()
        result_path = base / 'wear-result.json'
        harness = base / 'wear-harness.ps1'
        harness.write_text(r'''
param([string]$FixtureRoot,[string]$ResultOut)
$ErrorActionPreference = 'Stop'
. (Join-Path $FixtureRoot 'scripts\start_rag_stack.ps1')
function Write-RagStage { param([string]$Stage,[string]$Status,[string]$Message) }
function Test-RagWeb { param([int]$Port,[switch]$MetaDisplay) return $true }
function Wait-AwxPortsReleased { param($Ports,$TimeoutSeconds) return $false }
function cmd.exe { if (($args -join ' ') -match 'taskkill') { $script:taskkillCalls++ } }
$script:taskkillCalls = 0
$script:mode = 'wear'
function Get-RagSpringCandidates {
    if ($script:mode -eq 'wear') { return @([pscustomobject]@{processId=43210;port=18180;metaDisplay=$true;role='wear'}) }
    return @()
}
function Get-RagPortOwner {
    param([int]$Port)
    if ($Port -ne 18180) { return $null }
    if ($script:mode -eq 'wear') { return [pscustomobject]@{processId=43210;processName='java.exe'} }
    if ($script:mode -eq 'foreign') { return [pscustomobject]@{processId=998877;processName='notepad.exe'} }
    return $null
}
$rows = @()
$message = ''
try { $null = Resolve-RagSpring -RequestedPort 18180 -MetaDisplay } catch { $message = $_.Exception.Message }
$rows += [pscustomobject]@{case='dev-protects-wear';message=$message}
$message = ''
$decision = $null
try { $decision = Resolve-RagSpring -RequestedPort 18180 -MetaDisplay -Wear } catch { $message = $_.Exception.Message }
$rows += [pscustomobject]@{case='wear-reuses-own';message=$message;reuse=$(if($decision){[bool]$decision.reuse}else{$false});port=$(if($decision){[int]$decision.port}else{0})}
$script:mode = 'foreign'
$message = ''
try { $null = Resolve-RagSpring -RequestedPort 18180 -MetaDisplay -Wear } catch { $message = $_.Exception.Message }
$rows += [pscustomobject]@{case='wear-foreign-port';message=$message}
[pscustomobject]@{rows=$rows;taskkillCalls=$script:taskkillCalls} | ConvertTo-Json -Compress -Depth 4 | Set-Content -LiteralPath $ResultOut -Encoding UTF8
'''.lstrip(), encoding='utf-8')
        completed = run_powershell_file(harness, base, result_path)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = self.read_json_result(result_path)
        rows = {row['case']: row for row in result['rows']}
        self.assertEqual(rows['dev-protects-wear']['message'], 'meta-display-wear-runtime-protected')
        self.assertEqual(rows['wear-reuses-own']['message'], '')
        self.assertTrue(rows['wear-reuses-own']['reuse'])
        self.assertEqual(rows['wear-reuses-own']['port'], 18180)
        self.assertEqual(rows['wear-foreign-port']['message'], 'meta-display-port-conflict')
        self.assertEqual(result['taskkillCalls'], 0)
        source = (ROOT / 'scripts' / 'start_rag_stack.ps1').read_text(encoding='utf-8-sig')
        clear = ps_function_text(source, 'Clear-RagPortConflict')
        self.assertIn("@('java.exe', 'java', 'javaw.exe', 'javaw', 'powershell.exe', 'pwsh.exe')", clear)
        self.assertLess(clear.index("@('java.exe'"), clear.index('taskkill'))
        self.assertIn("($ownerRole -eq 'wear') -ne [bool]$Wear", clear)
        self.assertLess(clear.index("($ownerRole -eq 'wear') -ne [bool]$Wear"), clear.index('taskkill'))
        launcher = ps_function_text(source, 'Invoke-RagLauncher')
        self.assertIn('$ManagedMain -and -not $Wear', launcher)
