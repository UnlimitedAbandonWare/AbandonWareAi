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


if __name__ == '__main__':
    unittest.main()
