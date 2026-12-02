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
        expr = (f"(Get-DevReloadDecision -Root '{root}' "
                "-FirstPendingChangeUtc ([datetime]'2026-01-01T00:00:00Z') "
                "-LastEventUtc ([datetime]'2026-01-01T00:00:00Z') "
                "-NowUtc ([datetime]'2026-01-01T00:03:00Z')) | ConvertTo-Json -Compress")
        self.write_state('var/rag-launcher/manual-stop.json', {'active': True})
        self.assertEqual(self.run_ps(expr)['reason'], 'MANUAL_STOP_ACTIVE')
        self.write_state('var/rag-launcher/manual-stop.json', {'active': False})
        self.write_state('var/post-boot-restart-guard/state.json',
                         {'services': {'rag-backend-18180': {'status': 'HOLD_MANUAL_STOP'}}})
        result = self.run_ps(expr)
        self.assertEqual(result['reason'], 'MANUAL_STOP_ACTIVE')
        self.assertFalse(result['reloadAllowed'])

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
