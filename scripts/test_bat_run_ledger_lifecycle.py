import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LedgerLifecycleTest(unittest.TestCase):
    def append(self, *options, command='append'):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(__file__).with_name('bat_run_ledger.py')
            subprocess.run(
                [sys.executable, '-B', str(ledger), command, '--bat', 'bridge', *options],
                env=dict(os.environ, AWX_BATRUN_DIR=directory), check=True, capture_output=True,
                encoding='utf-8',
            )
            return json.loads(next(Path(directory).glob('*.jsonl')).read_text(encoding='utf-8'))

    def test_explicit_lifecycle_fields_preserve_false(self):
        row = self.append('--lifecycle-mode', 'restart', '--reason-code', 'ROLLED_BACK',
                          '--build-fingerprint', 'deadbeef', '--rollback-applied', 'true',
                          '--manual-stop-active', '0')
        self.assertEqual(row['schemaVersion'], 'awx.bat_run.v1')
        self.assertEqual((row['lifecycleMode'], row['reasonCode'], row['buildFingerprint']),
                         ('restart', 'ROLLED_BACK', 'deadbeef'))
        self.assertIs(row['rollbackApplied'], True)
        self.assertIs(row['manualStopActive'], False)

    def test_legacy_append_does_not_add_lifecycle_fields(self):
        row = self.append('--exit', '0')
        self.assertEqual(row['exit'], 0)
        self.assertTrue({'lifecycleMode', 'reasonCode', 'buildFingerprint',
                         'rollbackApplied', 'manualStopActive', 'callerMode', 'decisionState',
                         'reflectionStage', 'failureReason'}.isdisjoint(row))

    def test_boolean_flags_are_independent(self):
        row = self.append('--rollback-applied', 'False')
        self.assertIs(row['rollbackApplied'], False)
        self.assertNotIn('manualStopActive', row)

    def test_new_fields_are_persisted_with_the_existing_schema(self):
        row = self.append('--caller-mode', 'operator', '--decision-state', 'hold',
                          '--reflection-stage', 'verify', '--failure-reason', 'build unavailable',
                          '--exit', '2', '--reason-code', 'BUILD_FAILED')
        self.assertEqual(row['schemaVersion'], 'awx.bat_run.v1')
        self.assertEqual(
            [row[field] for field in ('callerMode', 'decisionState', 'reflectionStage',
                                     'failureReason', 'reasonCode', 'failureSignature')],
            ['operator', 'hold', 'verify', 'build unavailable', 'BUILD_FAILED', 'exit:2'],
        )

    def test_begin_hook_accepts_an_individual_lifecycle_field(self):
        row = self.append('--caller-mode', 'operator', command='begin-hook')
        self.assertEqual(row['phase'], 'begin')
        self.assertEqual(row['callerMode'], 'operator')
        self.assertTrue({'decisionState', 'reflectionStage', 'failureReason'}.isdisjoint(row))

    def test_legacy_signature_abbreviation_with_new_failure_reason(self):
        row = self.append('--failure', 'legacy-signature', '--failure-reason', 'build unavailable')
        self.assertEqual(row['failureSignature'], 'legacy-signature')
        self.assertEqual(row['failureReason'], 'build unavailable')

    def test_new_fields_redact_credentials_before_truncating(self):
        row = self.append(
            '--caller-mode', 'token=fixture-one',
            '--decision-state', 'password="fixture two"',
            '--reflection-stage', 'Bearer fixture-three',
            '--failure-reason', 'provider rejected request\nAuthorization: Bearer fixture-four\n'
            'Cookie: session=fixture-five; csrf=fixture-six\n'
            'authorization="fixture-seven\nfixture-eight"\n'
            + 'detail ' * 50,
        )
        self.assertEqual(row['callerMode'], 'token=[REDACTED]')
        self.assertEqual(row['decisionState'], 'password=[REDACTED]')
        self.assertEqual(row['reflectionStage'], 'Bearer [REDACTED]')
        self.assertTrue(row['failureReason'].startswith(
            'provider rejected request\nAuthorization: [REDACTED]\n'
            'Cookie: [REDACTED]\nauthorization=[REDACTED]\n'))
        self.assertEqual(len(row['failureReason']), 300)
        self.assertNotIn('fixture', json.dumps(row))


if __name__ == '__main__':
    unittest.main()
