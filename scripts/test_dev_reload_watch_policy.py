import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPT = Path(__file__).with_name('dev_reload_watch.ps1')


class DevReloadWatchPolicyTest(unittest.TestCase):
    def setUp(self):
        self.powershell = shutil.which('powershell.exe') or shutil.which('pwsh')
        self.assertIsNotNone(self.powershell, 'a PowerShell executable is required')
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_ps(self, expression):
        cmd = f"Set-StrictMode -Version Latest; . '{SCRIPT.as_posix()}' -CheckOnly; {expression}"
        result = subprocess.run(
            [self.powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
             '-Command', cmd], capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=25, check=True,
        )
        return json.loads(result.stdout)

    def write_state(self, relative, obj):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj), encoding='utf-8-sig')

    def test_either_manual_stop_marker_blocks_reload(self):
        root = self.root.as_posix()
        main_expr = (f"(Get-DevReloadDecision -Root '{root}' -Target 'main' "
                     "-FirstPendingChangeUtc ([datetime]'2026-01-01T00:00:00Z') "
                     "-LastEventUtc ([datetime]'2026-01-01T00:00:00Z') "
                     "-NowUtc ([datetime]'2026-01-01T00:03:00Z')) | ConvertTo-Json -Compress")
        dev_expr = (f"(Get-DevReloadDecision -Root '{root}' "
                    "-FirstPendingChangeUtc ([datetime]'2026-01-01T00:00:00Z') "
                    "-LastEventUtc ([datetime]'2026-01-01T00:00:00Z') "
                    "-NowUtc ([datetime]'2026-01-01T00:03:00Z')) | ConvertTo-Json -Compress")
        self.write_state('var/rag-launcher/manual-stop.json', {'active': True})
        self.assertEqual(self.run_ps(main_expr)['reason'], 'MANUAL_STOP_ACTIVE')
        self.assertTrue(self.run_ps(dev_expr)['reloadAllowed'], 'main manual-stop.json must not suppress dev 18190 watcher')
        self.write_state('var/rag-launcher/manual-stop.json', {'active': False})
        self.write_state('var/post-boot-restart-guard/state.json',
                         {'services': {'rag-backend-18180': {'status': 'HOLD_MANUAL_STOP'}}})
        result = self.run_ps(main_expr)
        self.assertEqual(result['reason'], 'MANUAL_STOP_ACTIVE')
        self.assertFalse(result['reloadAllowed'])
        self.assertTrue(self.run_ps(dev_expr)['reloadAllowed'], 'rag-backend-18180 HOLD_MANUAL_STOP must not suppress dev 18190 watcher')
        self.write_state('var/post-boot-restart-guard/state.json',
                         {'services': {'rag-backend-18190': {'status': 'HOLD_MANUAL_STOP'}}})
        self.assertEqual(self.run_ps(dev_expr)['reason'], 'MANUAL_STOP_ACTIVE')

    def test_max_coalesce_delay_overrides_continuous_events_at_exact_boundary(self):
        root = self.root.as_posix()
        self.write_state('var/rag-launcher/manual-stop.json', {})
        self.write_state('var/post-boot-restart-guard/state.json', {'services': {}})
        expr = (
            "$first = [datetime]'2026-01-01T00:00:00Z'; "
            f"@(119,120) | ForEach-Object {{ Get-DevReloadDecision -Root '{root}' "
            "-FirstPendingChangeUtc $first -LastEventUtc $first.AddSeconds($_) "
            "-NowUtc $first.AddSeconds($_) -DebounceMs 2500 -MaxCoalesceDelaySec 120 "
            "} | ConvertTo-Json -Compress"
        )
        before, at = self.run_ps(expr)
        self.assertFalse(before['reloadAllowed'])
        self.assertTrue(at['reloadAllowed'])
        self.assertEqual(at['reason'], 'MAX_COALESCE_DELAY_REACHED')

    def test_default_target_is_dev_18190_and_uses_dev_bridge_when_managed_runtime_present(self):
        root = self.root.as_posix()
        (self.root / 'run' / 'g2-runtime').mkdir(parents=True, exist_ok=True)
        (self.root / 'run' / 'g2-runtime' / 'manage.py').write_text('# stub\n', encoding='utf-8')
        (self.root / 'var' / 'dev-reload').mkdir(parents=True, exist_ok=True)
        expr = (
            f"$script:RagRoot = '{root}'; "
            "$script:LogDir = Join-Path $script:RagRoot 'var\\dev-reload'; "
            "$script:LogFile = Join-Path $script:LogDir 'dev-reload.log'; "
            "$script:capturedFile = ''; $script:capturedArgs = @(); "
            "function Write-DevReload([string]$Message) { }; "
            "function Start-Process { param($FilePath, $ArgumentList, $WorkingDirectory, [switch]$PassThru, [switch]$NoNewWindow, $RedirectStandardOutput, $RedirectStandardError) "
            "$script:capturedFile = [string]$FilePath; $script:capturedArgs = @($ArgumentList); "
            "return [pscustomobject]@{ ExitCode = 0; HasExited = $true } }; "
            "Invoke-DevSpringRestart; "
            "@{ target = $script:WatchTarget; port = $script:WatchPort; file = $script:capturedFile; args = $script:capturedArgs } | ConvertTo-Json -Compress"
        )
        out = self.run_ps(expr)
        self.assertEqual(out['target'], 'dev')
        self.assertEqual(out['port'], 18190)
        joined_args = ' '.join(out['args'])
        self.assertIn('rag_bat_controller_bridge.py', joined_args)
        self.assertIn('restart --target dev --caller orchestrator --reason dev-reload-watch:', joined_args)
        self.assertNotIn('start_rag_stack.ps1', joined_args)
        import rag_bat_controller_bridge as bridge
        parsed = bridge.parse_args(out['args'][2:])
        self.assertEqual(parsed.target, 'dev')
        self.assertEqual(parsed.caller, 'orchestrator')

    def test_default_dev_target_without_manage_py_never_falls_back_to_main_launcher(self):
        root = self.root.as_posix()
        (self.root / 'run' / 'g2-runtime').mkdir(parents=True, exist_ok=True)
        (self.root / 'run' / 'g2-runtime' / 'current.json').write_text('{"id":"boot-test"}\n', encoding='utf-8')
        (self.root / 'var' / 'dev-reload').mkdir(parents=True, exist_ok=True)
        expr = (
            f"$script:RagRoot = '{root}'; "
            "$script:LogDir = Join-Path $script:RagRoot 'var\\dev-reload'; "
            "$script:LogFile = Join-Path $script:LogDir 'dev-reload.log'; "
            "$script:spawned = 0; "
            "function Write-DevReload([string]$Message) { }; "
            "function Start-Process { $script:spawned++; return [pscustomobject]@{ ExitCode = 0; HasExited = $true } }; "
            "$err = ''; try { Invoke-DevSpringRestart } catch { $err = $_.Exception.Message }; "
            "@{ target = $script:WatchTarget; port = $script:WatchPort; spawned = $script:spawned; error = $err } | ConvertTo-Json -Compress"
        )
        out = self.run_ps(expr)
        self.assertEqual(out['target'], 'dev')
        self.assertEqual(out['port'], 18190)
        self.assertEqual(out['spawned'], 0)
        self.assertIn('dev-runtime-manager-unavailable', out['error'])
