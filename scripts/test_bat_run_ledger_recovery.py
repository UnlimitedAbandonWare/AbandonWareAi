"""Recovery boundaries through the real CLI, with a private ledger and root."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

SOURCE = Path(os.environ.get('BAT_LEDGER_SOURCE', Path(__file__).with_name('bat_run_ledger.py')))


class BatLedgerRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='awx-bat-recovery-cli-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.script = self.root/'scripts/bat_run_ledger.py'
        self.script.parent.mkdir()
        shutil.copy2(SOURCE, self.script)
        self.ledger = self.root/'ledger'
        self.env = dict(os.environ, AWX_BATRUN_DIR=str(self.ledger), PYTHONIOENCODING='utf-8')

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, '-B', str(self.script), *args],
                                cwd=self.root, env=self.env, capture_output=True,
                                text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout+result.stderr)
        return result.stdout

    def append(self, phase, bat='Fixture.bat', key='shared-key', exit_code=None):
        args = ['append', '--phase', phase, '--bat', bat, '--runkey', key]
        if exit_code is not None:
            args += ['--exit', str(exit_code)]
        self.cli(*args)

    def test_standalone_end_without_exit_requires_recovery(self):
        self.append('end')
        self.assertIn('FIX_FIRST', self.cli('should-run', 'Fixture.bat', expected=4))

    def test_standalone_unknown_exit_requires_recovery(self):
        self.append('end', exit_code='UNKNOWN')
        self.assertIn('FIX_FIRST', self.cli('should-run', 'Fixture.bat', expected=4))

    def test_backfill_missing_result_requires_recovery(self):
        stamp = datetime.now(timezone(timedelta(hours=9))).strftime('%Y%m%d-%H%M%S')
        folder = self.root/'rag-launcher'/stamp
        folder.mkdir(parents=True)
        self.cli('backfill', '--from', str(folder.parent))
        self.assertIn('FIX_FIRST', self.cli('should-run', 'start_rag_stack.ps1', expected=4))

    def test_foreign_bat_end_cannot_close_same_key(self):
        self.append('begin')
        self.append('end', bat='OtherFixture.bat', exit_code=0)
        self.assertIn('FIX_FIRST', self.cli('should-run', 'Fixture.bat', expected=4))
        records = [json.loads(line) for line in self.cli('tail', '--bat', 'Fixture.bat').splitlines()]
        self.assertEqual(records[0]['state'], 'RUNNING/ORPHAN')

    def test_same_bat_case_insensitive_end_closes_key(self):
        self.append('begin')
        self.append('end', bat='FIXTURE.BAT', exit_code=0)
        self.assertIn('RUN:', self.cli('should-run', 'Fixture.bat'))
        records = [json.loads(line) for line in self.cli('tail', '--bat', 'Fixture.bat').splitlines()]
        self.assertNotIn('state', records[0])

    def test_confirmed_failure_allows_a_recovery_attempt(self):
        self.append('begin')
        self.append('end', exit_code=7)
        self.assertIn('RUN:', self.cli('should-run', 'Fixture.bat'))

    def test_repeated_confirmed_failure_keeps_fix_first(self):
        self.append('end', key='first', exit_code=7)
        self.append('end', key='second', exit_code=7)
        self.assertIn('FIX_FIRST', self.cli('should-run', 'Fixture.bat', expected=4))

    def test_other_bat_unknown_does_not_block_target(self):
        self.append('end', bat='OtherFixture.bat', exit_code='UNKNOWN')
        self.assertIn('RUN:', self.cli('should-run', 'Fixture.bat'))

    def test_legacy_completed_status_remains_confirmed(self):
        self.ledger.mkdir()
        now = datetime.now(timezone(timedelta(hours=9)))
        record = dict(phase='end',bat='Fixture.bat',status='ready',exit=None,ts_kst=now.isoformat())
        (self.ledger/(now.strftime('%Y%m%d')+'.jsonl')).write_text(json.dumps(record)+'\n',encoding='utf-8')
        self.assertIn('RUN:', self.cli('should-run', 'Fixture.bat'))

    def test_begin_hook_cli_then_hook_end_closes_run(self):
        """One-spawn begin-hook mints key/t0; hook end closes the run cleanly."""
        out = self.cli('begin-hook', '--bat', 'Fixture.bat')
        key, t0 = out.split()
        self.assertRegex(key, r'^[a-f0-9]{12}$')
        self.cli('append', '--phase', 'end', '--hook', '--bat', 'Fixture.bat',
                 '--runkey', key, '--exit', '0', '--t0', t0)
        self.assertIn('RUN:', self.cli('should-run', 'Fixture.bat'))
        records = [json.loads(line)
                   for line in self.cli('tail', '--bat', 'Fixture.bat').splitlines()]
        self.assertEqual(len(records), 2)
        self.assertNotIn('state', records[0])

    def test_begin_hook_failed_end_still_requires_recovery(self):
        out = self.cli('begin-hook', '--bat', 'Fixture2.bat')
        key, t0 = out.split()
        self.cli('append', '--phase', 'end', '--hook', '--bat', 'Fixture2.bat',
                 '--runkey', key, '--exit', '9', '--t0', t0)
        self.assertIn('RUN:', self.cli('should-run', 'Fixture2.bat'))

    def test_begin_hook_blank_bat_is_not_run(self):
        result = subprocess.run([sys.executable, '-B', str(self.script),
                                 'begin-hook', '--bat', '   '],
                                cwd=self.root, env=self.env, capture_output=True,
                                text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn('invalid_hook_arguments', result.stderr)

    def test_begin_hook_optional_fields_written(self):
        self.cli('begin-hook', '--bat', 'Fixture3.bat', '--trace-id', 'tr-1',
                 '--execution-mode', 'reused', '--worker-reused', '1',
                 '--stderr-path', 'err.log')
        records = [json.loads(line)
                   for line in self.cli('tail', '--bat', 'Fixture3.bat').splitlines()]
        r = records[0]
        self.assertEqual(r['traceId'], 'tr-1')
        self.assertEqual(r['executionMode'], 'reused')
        self.assertIs(r['workerReused'], True)
        self.assertEqual(r['stderrPath'], 'err.log')
        self.assertEqual(r['state'], 'RUNNING/ORPHAN')

    def test_end_error_fields_and_signature_written(self):
        out = self.cli('begin-hook', '--bat', 'Fixture4.bat')
        key, t0 = out.split()
        self.cli('append', '--phase', 'end', '--hook', '--bat', 'Fixture4.bat',
                 '--runkey', key, '--exit', '3', '--t0', t0,
                 '--error-summary', 'boom ' + 'key' + '=' + 'sekrit',
                 '--failure-signature', 'stage:deploy')
        records = [json.loads(line)
                   for line in self.cli('tail', '--bat', 'Fixture4.bat').splitlines()]
        end = [r for r in records if r['phase'] == 'end'][0]
        self.assertNotIn('sekrit', end['errorSummary'])
        self.assertEqual(end['failureSignature'], 'stage:deploy')

    def test_cli_redacts_comma_semicolon_secret_fields_end_to_end(self):
        secret_args = ('password=pwA,comma42;semiB '
                       'token=tokC,comma99;semiD ERR_01')
        out = self.cli('begin-hook', '--bat', 'Fixture5.bat', '--args', secret_args)
        key, t0 = out.split()
        self.cli('append', '--phase', 'end', '--hook', '--bat', 'Fixture5.bat',
                 '--runkey', key, '--exit', '3', '--t0', t0,
                 '--error-summary', 'password=pwA,comma42;semiB ERR_02',
                 '--failure-reason', 'token=tokC,comma99;semiD ERR_03')
        records = [json.loads(line)
                   for line in self.cli('tail', '--bat', 'Fixture5.bat').splitlines()]
        begin = [r for r in records if r['phase'] == 'begin'][0]
        end = [r for r in records if r['phase'] == 'end'][0]
        self.assertEqual(begin['args'],
                         'password=[REDACTED] token=[REDACTED] ERR_01')
        self.assertEqual(end['errorSummary'], 'password=[REDACTED] ERR_02')
        self.assertEqual(end['failureReason'], 'token=[REDACTED] ERR_03')
        combined = '\n'.join([begin['args'], end['errorSummary'], end['failureReason']])
        for fragment in ('pwA', 'comma42', 'semiB', 'tokC', 'comma99', 'semiD'):
            self.assertNotIn(fragment, combined)


if __name__ == '__main__':
    unittest.main()
