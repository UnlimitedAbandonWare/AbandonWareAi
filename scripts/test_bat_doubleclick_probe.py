"""BAT probe outcome contract. Native BAT execution is the only mocked boundary."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('bat_diag', Path(__file__).with_name('bat_doubleclick_probe.py'))
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)


class BatProbeOutcomeTest(unittest.TestCase):
    def run_probe(self, names, outcomes, existing=('Fixture.bat',)):
        # Real BATs start/stop servers: replace only subprocess.run, keeping main,
        # parsing, per-BAT record construction and JSON/transcript writes real.
        with tempfile.TemporaryDirectory(prefix='bat-diag-outcome-') as directory:
            root = Path(directory)
            for name in existing:
                (root / name).write_text('@exit /b 0\n')
            report = root / 'report.json'
            transcript = root / 'transcript.txt'
            stream = io.StringIO()
            replies = iter(outcomes)

            def native_boundary(command, **kwargs):
                reply = next(replies)  # an unexpected retry is a test error
                if isinstance(reply, BaseException):
                    raise reply
                code, output = reply
                return subprocess.CompletedProcess(command, code, stdout=output, stderr=None)

            argv = ['bat_doubleclick_probe.py', '--bats', names, '--out', str(report),
                    '--transcript', str(transcript)]
            with patch.object(diag, 'ROOT', root), patch.object(sys, 'argv', argv), \
                    patch.object(diag.subprocess, 'run', side_effect=native_boundary), redirect_stdout(stream):
                code = diag.main()
            return code, json.loads(report.read_text()), stream.getvalue(), transcript.read_text()

    def test_nonzero_bat_exit_is_failure_even_when_report_was_written(self):
        code, report, output, transcript = self.run_probe('Fixture.bat', [(17, '[FAILED] BUILD FAILED\n')])
        self.assertEqual(code, 1)
        self.assertEqual(report.get('status'), 'FAIL')
        self.assertEqual(report['results'][0]['exit'], 17)
        self.assertIn('BUILD FAILED', report['results'][0]['first_error_line'])
        self.assertIn('status=FAIL', output)
        self.assertIn('exit=17', transcript)

    def test_timeout_is_unknown_and_does_not_claim_not_started(self):
        code, report, output, _ = self.run_probe('Fixture.bat', [subprocess.TimeoutExpired('fixture', 90, output='partial\n')])
        self.assertEqual(code, 2)
        self.assertEqual(report.get('status'), 'UNKNOWN')
        self.assertIsNone(report['results'][0]['exit'])
        self.assertTrue(report['results'][0]['timed_out'])
        self.assertIn('status=UNKNOWN', output)

    def test_missing_target_is_not_run(self):
        code, report, output, _ = self.run_probe('Missing.bat', [])
        self.assertEqual(code, 3)
        self.assertEqual(report.get('status'), 'NOT_RUN')
        self.assertEqual(report['results'][0]['skipped'], 'missing')
        self.assertIn('status=NOT_RUN', output)

    def test_empty_selection_is_not_success(self):
        code, report, _, _ = self.run_probe(', ,', [])
        self.assertEqual(code, 3)
        self.assertEqual(report.get('status'), 'NOT_RUN')
        self.assertEqual(report['results'], [])

    def test_zero_exit_means_only_bat_command_completion(self):
        code, report, output, _ = self.run_probe('Fixture.bat', [(0, 'BUILD SUCCESSFUL\n')])
        self.assertEqual(code, 0)
        self.assertEqual(report.get('status'), 'COMPLETED')
        self.assertEqual(report.get('proofScope'), 'bat_exit_only')
        self.assertEqual(report['results'][0]['exit'], 0)
        self.assertIn('not independently verified', output)

    def test_one_success_cannot_hide_another_bat_failure(self):
        code, report, _, _ = self.run_probe('First.bat,Second.bat', [(0, 'ok\n'), (6, '[FAILED] stale build\n')], ('First.bat', 'Second.bat'))
        self.assertEqual(code, 1)
        self.assertEqual(report.get('status'), 'FAIL')
        self.assertEqual([r['exit'] for r in report['results']], [0, 6])

    def test_unknown_or_missing_case_cannot_be_hidden_by_success(self):
        cases = [([(0, 'ok\n'), subprocess.TimeoutExpired('fixture', 90)], 'First.bat,Second.bat', ('First.bat', 'Second.bat'), 2, 'UNKNOWN'),
                 ([(0, 'ok\n')], 'First.bat,Missing.bat', ('First.bat',), 3, 'NOT_RUN')]
        for replies, names, existing, want_code, want_status in cases:
            with self.subTest(status=want_status):
                code, report, _, _ = self.run_probe(names, replies, existing)
                self.assertEqual(code, want_code)
                self.assertEqual(report.get('status'), want_status)


if __name__ == '__main__':
    unittest.main(verbosity=2)
