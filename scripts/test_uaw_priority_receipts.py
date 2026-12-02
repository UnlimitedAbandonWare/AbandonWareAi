"""Real child-process evidence for UAW completion; no providers or dispatch."""
import contextlib
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import devin_uaw_priority_harmony as priority
from scripts import run_verified_command as recorder


class RecordedImprovementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'source.py'
        self.source.write_text('value = 0\n', encoding='utf-8')
        # The same test runs before and after the source changes.
        child = '''import unittest
import io
import os
from pathlib import Path
from source import value
class Focused(unittest.TestCase):
    def test_value(self): self.assertEqual(value, int(os.getenv('UAW_FIXTURE_EXPECTED', '1')))
suite = unittest.defaultTestLoader.loadTestsFromTestCase(Focused)
if os.getenv('UAW_FIXTURE_ZERO_TESTS') == '1':
    suite = unittest.TestSuite()
r = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
bad = len(r.failures) + len(r.errors)
testcase = '<testcase name="value">%s</testcase>' % ('<failure/>' if bad else '') if r.testsRun else ''
Path('TEST-example.Suite.xml').write_text('<testsuite name="example.Suite" tests="%d" failures="%d">%s</testsuite>' % (r.testsRun, bad, testcase))
raise SystemExit(bool(bad))
'''
        (self.root / 'check.py').write_text(child, encoding='utf-8')
        self.command = [str(Path(sys.executable).resolve()), '-B', 'check.py']
        contract = {'schemaVersion': 'awx.request-contract.v1', 'taskId': 'fixture',
            'revision': 1, 'instructionRef': 'public-fixture', 'stages': [{'id': 'one',
            'sourceFiles': ['source.py'], 'testFiles': ['check.py'], 'successTests': [{
            'id': 'focused', 'commandId': 'focused', 'expectation': 'value equals one',
            'knowledgeRef': 'public-fixture', 'argvSha256': hashlib.sha256(
                json.dumps(self.command).encode()).hexdigest(), 'expectedSuites': ['example.Suite']}]}]}
        (self.root / 'contract.json').write_text(json.dumps(contract), encoding='utf-8')
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(priority, 'REPO_ROOT', self.root))
        # Contract policy is a separate seam; execution, XML and identity checks are real.
        self.stack.enter_context(patch.object(recorder, 'check_request_contract', return_value={
            'status': 'READY', 'stages': [{'id': 'one', 'status': 'READY'}], 'errors': []}))
        self.output = self.root / 'improvement'

    def run_phase(self, phase):
        return recorder.run(self.command, self.root, self.output / phase,
            suites=['example.Suite'], xml_dir=self.root, sources=['source.py', 'check.py'],
            contract='contract.json', stage='one', phase=phase, command_id='focused', timeout=10)

    def pair(self):
        self.assertEqual(self.run_phase('RED')['verificationPhaseOutcome'], 'RED')
        self.source.write_text('value = 1\n', encoding='utf-8')
        self.assertEqual(self.run_phase('GREEN')['verificationPhaseOutcome'], 'GREEN')

    def verify(self):
        return priority.verify_recorded_improvement(str(self.output))

    def test_verify_receipt_silent_failure(self):
        self.assertEqual(self.run_phase('RED')['verificationPhaseOutcome'], 'RED')
        with patch.dict(os.environ, {'UAW_FIXTURE_EXPECTED': '0'}):
            self.assertEqual(self.run_phase('GREEN')['verificationPhaseOutcome'], 'GREEN')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_verify_receipt_fake_pass(self):
        self.assertEqual(self.run_phase('RED')['verificationPhaseOutcome'], 'RED')
        self.source.write_text('value = 1\n', encoding='utf-8')
        with patch.dict(os.environ, {'UAW_FIXTURE_ZERO_TESTS': '1'}):
            green = self.run_phase('GREEN')
        self.assertEqual(green['totals']['tests'], 0)
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_verify_receipt_pass(self):
        self.pair()
        with patch.object(sys, 'argv', ['priority', '--verify', str(self.output), '--json']), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(priority.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue())['reason'], 'BOUND_RED_GREEN_VERIFIED')

    def test_missing_target_fails_closed_and_cli_nonzero(self):
        with patch.object(sys, 'argv', ['priority', '--verify', str(self.output), '--json']), \
                patch.object(priority, 'check_port', return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertNotEqual(priority.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue())['verdict'], 'FAIL')

    def test_real_red_green_pair_passes_without_port_probe(self):
        self.pair()
        with patch.object(priority, 'check_port', side_effect=AssertionError('unrelated port probe')):
            result = self.verify()
        self.assertEqual(result['verdict'], 'PASS', result)
        self.assertEqual(result['tests_run'], 1)
        self.assertEqual(result['changed_sources'], 1)

    def test_unbound_asserted_counters_cannot_pass(self):
        self.output.mkdir()
        (self.output / 'run.json').write_text(json.dumps({'tests_run': 99, 'diff_lines': 99}), encoding='utf-8')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_green_without_regression_proof_cannot_pass(self):
        self.source.write_text('value = 1\n', encoding='utf-8')
        self.run_phase('GREEN')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_current_source_drift_invalidates_pass(self):
        self.pair()
        self.source.write_text('value = 2\n', encoding='utf-8')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_test_drift_invalidates_pair(self):
        self.pair()
        with (self.root / 'check.py').open('a', encoding='utf-8') as stream:
            stream.write('# changed assertion surface\n')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_tampered_xml_invalidates_pass(self):
        self.pair()
        (self.output / 'GREEN' / 'TEST-example.Suite.xml').write_text('forged', encoding='utf-8')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_failed_green_cannot_pass(self):
        self.run_phase('RED')
        self.run_phase('GREEN')
        self.assertEqual(self.verify()['verdict'], 'FAIL')

    def test_outside_root_is_rejected_before_reading(self):
        self.assertEqual(priority.verify_recorded_improvement(str(self.root.parent))['verdict'], 'FAIL')

    def test_phase_record_must_be_canonical_before_validator_reads_it(self):
        self.output.mkdir()
        with patch.object(priority.evidence, 'validate_bound_receipt', return_value={
                'ok': False, 'diagnostics': ['fixture'], 'report': None}) as validate:
            self.assertEqual(self.verify()['verdict'], 'FAIL')
        validate.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows junction boundary')
    def test_nested_phase_junction_is_rejected_before_content_read(self):
        self.pair()
        target = self.root / 'relocated-green'
        link = self.output / 'GREEN'
        link.rename(target)
        self.assertTrue(link.is_relative_to(self.root) and target.is_relative_to(self.root))
        made = subprocess.run(['cmd.exe', '/c', 'mklink', '/J', str(link), str(target)],
            capture_output=True, text=True, encoding='utf-8', errors='replace')
        self.assertEqual(made.returncode, 0, 'could not construct the local junction fixture')
        try:
            with patch.object(priority.evidence, 'validate_bound_receipt') as validate:
                self.assertEqual(self.verify()['verdict'], 'FAIL')
            validate.assert_not_called()
        finally:
            link.rmdir()  # remove this fixture's junction, preserving its target


class NumericalPriorityTests(unittest.TestCase):
    def rank(self, penalties):
        return priority.compute_boltzmann_ranking([
            {'id': str(index), 'penalty': penalty} for index, penalty in enumerate(penalties)])

    def test_small_weights_do_not_reorder_tail_priorities(self):
        ranked = self.rank([10, -2, -1, 0])
        self.assertEqual([row['id'] for row in ranked], ['0', '3', '2', '1'])
        self.assertAlmostEqual(sum(row['weight'] for row in ranked), 1.0, places=12)

    def test_underflow_cannot_make_input_order_the_priority(self):
        ranked = self.rank([1e308, -1e308, 0])
        self.assertEqual([row['id'] for row in ranked], ['0', '2', '1'])
        self.assertTrue(all(math.isfinite(row['weight']) for row in ranked))

    def test_nonfinite_signals_are_rejected(self):
        for invalid in (math.nan, math.inf, -math.inf):
            with self.subTest(signal=repr(invalid)), self.assertRaises(ValueError):
                self.rank([invalid, 1.0])


if __name__ == '__main__':
    unittest.main()
