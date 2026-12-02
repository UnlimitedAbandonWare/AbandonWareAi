import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / 'scripts' / 'post_boot_restart_guard.py'


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_restart_guard_candidate', MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard_mod = load_module()


class TestPostBoot12RestartGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state_path = self.base / 'state' / 'restart-guard.json'

    def tearDown(self):
        self.tmp.cleanup()

    def make_guard(self, **kwargs):
        options = {
            'state_path': str(self.state_path),
            'boot_id': 'boot-1',
            'max_retries': 3,
            'window_seconds': 1800,
            'healthy_reset_seconds': 900,
        }
        options.update(kwargs)
        return guard_mod.RestartGuard(**options)

    def test_bounded_budget_allows_three_retries_then_latches_unrecoverable(self):
        guard = self.make_guard()
        start = 1_700_000_000.0

        decisions = []
        for index in range(3):
            decisions.append(guard.handle_failure(
                'rag-backend', exit_code=1, stderr='java crashed', now=start + index, boot_id='boot-1'))

        for index, decision in enumerate(decisions, 1):
            self.assertTrue(decision['restart']['allowed'], decision)
            self.assertEqual('ALLOW_RESTART', decision['restart']['status'])
            self.assertEqual(index, decision['restart']['retry']['used'])
            self.assertEqual(3 - index, decision['restart']['retry']['remaining'])
            self.assertTrue(decision['restart']['restartRecorded'])

        final = guard.handle_failure(
            'rag-backend', exit_code=1, stderr='java crashed again', now=start + 4, boot_id='boot-1')
        self.assertFalse(final['restart']['allowed'])
        self.assertEqual('HOLD_UNRECOVERABLE', final['restart']['status'])
        self.assertEqual('restart_budget_exhausted', final['restart']['reason'])
        self.assertEqual(3, final['restart']['retry']['used'])
        self.assertEqual(0, final['restart']['retry']['remaining'])

        status = guard.status('rag-backend', now=start + 5, boot_id='boot-1')
        self.assertEqual('HOLD_UNRECOVERABLE', status['status'])
        self.assertEqual('restart_budget_exhausted', status['hold']['reason'])
        self.assertFalse(status['hold']['fatal'])
        self.assertEqual(4, status['budget']['failureCount'])
        self.assertEqual(3, status['budget']['restartCount'])

    def test_window_expiry_frees_retry_budget_without_waiting_for_reboot(self):
        guard = self.make_guard()
        start = 1_700_000_000.0
        first = guard.authorize_restart('worker', now=start, boot_id='boot-1')
        second = guard.authorize_restart('worker', now=start + 1, boot_id='boot-1')
        self.assertTrue(first['allowed'])
        self.assertTrue(second['allowed'])
        self.assertEqual(2, second['retry']['used'])

        later = guard.authorize_restart('worker', now=start + 1801, boot_id='boot-1')
        self.assertTrue(later['allowed'])
        self.assertEqual(1, later['retry']['usedBefore'])
        self.assertEqual(2, later['retry']['used'])
        self.assertEqual(1, later['retry']['remaining'])

    def test_out_of_order_clock_events_still_count_toward_budget(self):
        guard = self.make_guard()
        start = 1_700_000_000.0
        for offset in (10, 9, 8):
            decision = guard.authorize_restart('clock-skewed', now=start + offset, boot_id='boot-1')
            self.assertTrue(decision['allowed'], decision)

        denied = guard.authorize_restart('clock-skewed', now=start + 7, boot_id='boot-1')
        self.assertFalse(denied['allowed'])
        self.assertEqual('HOLD_UNRECOVERABLE', denied['status'])
        self.assertEqual(3, denied['retry']['usedBefore'])

    def test_new_boot_clears_nonfatal_counters_and_unrecoverable_hold(self):
        guard = self.make_guard()
        start = 1_700_000_000.0
        for index in range(4):
            result = guard.handle_failure(
                'memhub', exit_code=1, stderr='crash loop', now=start + index, boot_id='boot-1')
        self.assertEqual('HOLD_UNRECOVERABLE', result['restart']['status'])

        rebooted = guard.authorize_restart('memhub', now=start + 20, boot_id='boot-2')
        self.assertTrue(rebooted['allowed'])
        self.assertEqual('ALLOW_RESTART', rebooted['status'])
        self.assertEqual(0, rebooted['retry']['usedBefore'])
        self.assertEqual(1, rebooted['retry']['used'])

        status = guard.status('memhub', now=start + 21, boot_id='boot-2')
        self.assertNotEqual('HOLD_UNRECOVERABLE', status['status'])
        self.assertEqual('boot-2', status['bootId'])
        self.assertEqual('new_os_boot', status['lastCounterReset']['reason'])
        self.assertEqual(1, status['budget']['restartCount'])
        self.assertGreaterEqual(len(status['failureEvents']), 4, 'audit history is preserved even when counters reset')

    def test_fatal_401_403_429_holds_do_not_consume_budget_and_survive_reboot(self):
        for http_status, cause in ((401, 'auth_401'), (403, 'forbidden_403'), (429, 'rate_limit_429')):
            with self.subTest(http_status=http_status):
                guard = self.make_guard()
                now = 1_700_000_000.0 + http_status
                result = guard.handle_failure(
                    'oauth-keepalive', http_status=http_status,
                    stderr='provider returned HTTP %s' % http_status,
                    now=now, boot_id='boot-1')
                self.assertEqual(cause, result['failure']['cause'])
                self.assertTrue(result['failure']['fatal'])
                self.assertFalse(result['restart']['allowed'])
                self.assertEqual('HOLD_FATAL', result['restart']['status'])
                self.assertEqual(0, result['restart']['retry']['used'])
                self.assertFalse(result['restart']['restartRecorded'])

                rebooted = guard.authorize_restart('oauth-keepalive', now=now + 3600, boot_id='boot-2')
                self.assertFalse(rebooted['allowed'])
                self.assertEqual('HOLD_FATAL', rebooted['status'])
                self.assertEqual(0, rebooted['retry']['used'])

                reloaded = self.make_guard()
                persisted = reloaded.authorize_restart('oauth-keepalive', now=now + 3601, boot_id='boot-2')
                self.assertFalse(persisted['allowed'])
                self.assertEqual('HOLD_FATAL', persisted['status'])

    def test_fatal_hold_survives_healthy_evidence_until_manual_clear(self):
        guard = self.make_guard(healthy_reset_seconds=10)
        now = 1_700_000_000.0
        fatal = guard.handle_failure(
            'oauth-keepalive', http_status=401, stderr='HTTP 401 unauthorized',
            now=now, boot_id='boot-1')
        self.assertEqual('HOLD_FATAL', fatal['restart']['status'])

        healthy = guard.record_healthy('oauth-keepalive', uptime_seconds=60, now=now + 60, boot_id='boot-1')
        self.assertFalse(healthy['cleared'])
        self.assertEqual('HOLD_FATAL', healthy['status'])
        self.assertEqual('fatal_hold_preserved', healthy['reason'])

        cleared = guard.clear('oauth-keepalive', reason='operator repaired oauth', now=now + 61, boot_id='boot-1')
        self.assertTrue(cleared['cleared'])
        allowed = guard.authorize_restart('oauth-keepalive', now=now + 62, boot_id='boot-1')
        self.assertTrue(allowed['allowed'])
        self.assertEqual(1, allowed['retry']['used'])

    def test_sustained_healthy_window_clears_nonfatal_counters_and_hold(self):
        guard = self.make_guard(healthy_reset_seconds=10)
        start = 1_700_000_000.0
        for index in range(4):
            result = guard.handle_failure(
                'bridge', exit_code=2, stderr='transient crash', now=start + index, boot_id='boot-1')
        self.assertEqual('HOLD_UNRECOVERABLE', result['restart']['status'])

        first = guard.record_healthy('bridge', uptime_seconds=0, now=start + 20, boot_id='boot-1')
        self.assertFalse(first['cleared'])
        self.assertEqual('HOLD_UNRECOVERABLE', first['status'])

        sustained = guard.record_healthy('bridge', uptime_seconds=0, now=start + 31, boot_id='boot-1')
        self.assertTrue(sustained['cleared'])
        self.assertEqual('HEALTHY', sustained['status'])
        self.assertEqual('sustained_healthy_window', sustained['resetReason'])

        after = guard.authorize_restart('bridge', now=start + 32, boot_id='boot-1')
        self.assertTrue(after['allowed'])
        self.assertEqual(0, after['retry']['usedBefore'])
        self.assertEqual(1, after['retry']['used'])

    def test_process_uptime_can_prove_sustained_health_on_first_probe(self):
        guard = self.make_guard(healthy_reset_seconds=10)
        now = 1_700_000_000.0
        guard.record_failure('worker', exit_code=1, stderr='boom', now=now, boot_id='boot-1')
        probe = guard.record_healthy('worker', uptime_seconds=11, now=now + 1, boot_id='boot-1')
        self.assertTrue(probe['cleared'])
        self.assertEqual('HEALTHY', probe['status'])

    def test_failure_cause_recorder_diagnoses_unlaunchable_tool(self):
        guard = self.make_guard()
        now = 1_700_000_000.0
        event = guard.record_failure(
            'hermes', exit_code=127,
            stderr='pythonw.exe is not recognized as an internal or external command',
            now=now, boot_id='boot-1')
        self.assertEqual('missing_executable', event['cause'])
        self.assertFalse(event['fatal'])
        self.assertIn('launcher', event['remediation'])
        self.assertIn('executable', event['summary'])

        diagnosis = guard.diagnose('hermes', now=now + 1, boot_id='boot-1')
        self.assertEqual('missing_executable', diagnosis['cause'])
        self.assertEqual(event['fingerprint'], diagnosis['fingerprint'])
        self.assertIn('pythonw.exe', diagnosis['evidence'])
        self.assertIn('do not restart', diagnosis['remediation'].lower())

    def test_fatal_statuses_are_classified_from_common_error_text(self):
        cases = (
            ('Error 429: too many requests', 'rate_limit_429'),
            ('{"httpStatus": 403, "error": "provider forbidden"}', 'forbidden_403'),
            ('401 Unauthorized', 'auth_401'),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                classified = guard_mod.classify_failure(exit_code=1, stderr=text)
                self.assertEqual(expected, classified['cause'])
                self.assertTrue(classified['fatal'])

    def test_failure_evidence_is_redacted_before_persistence(self):
        guard = self.make_guard()
        secret_text = 'Authorization: Bearer abcdef123456 api_key=sk-test123456789 password=hunter2'
        event = guard.record_failure(
            'provider', exit_code=1, stderr=secret_text, now=1_700_000_000.0, boot_id='boot-1')
        self.assertNotIn('abcdef123456', event['evidence'])
        self.assertNotIn('sk-test123456789', event['evidence'])
        self.assertNotIn('hunter2', event['evidence'])
        self.assertIn('<redacted>', event['evidence'])

        raw = self.state_path.read_text(encoding='utf-8')
        self.assertNotIn('abcdef123456', raw)
        self.assertNotIn('sk-test123456789', raw)
        self.assertNotIn('hunter2', raw)

    def test_state_persists_as_valid_json_and_reloads_in_new_instance(self):
        guard = self.make_guard()
        now = 1_700_000_000.0
        guard.record_failure('svc', exit_code=1, stderr='boom', now=now, boot_id='boot-1')
        guard.authorize_restart('svc', now=now + 1, boot_id='boot-1')

        with open(self.state_path, encoding='utf-8') as handle:
            persisted = json.load(handle)
        self.assertEqual('post-boot-restart-guard/v1', persisted['schema'])
        self.assertIn('svc', persisted['services'])

        reloaded = self.make_guard()
        status = reloaded.status('svc', now=now + 2, boot_id='boot-1')
        self.assertEqual(1, status['budget']['failureCount'])
        self.assertEqual(1, status['budget']['restartCount'])
        leftovers = [path.name for path in self.state_path.parent.iterdir() if '.tmp-' in path.name]
        self.assertEqual([], leftovers)

    def test_corrupt_state_is_quarantined_and_rebuilt_without_losing_evidence(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_bytes(b'{not-json\x00')
        guard = self.make_guard()
        guard.record_failure('svc', exit_code=1, stderr='boom', now=1_700_000_000.0, boot_id='boot-1')

        quarantined = list(self.state_path.parent.glob('restart-guard.json.corrupt-*'))
        self.assertEqual(1, len(quarantined))
        self.assertEqual(b'{not-json\x00', quarantined[0].read_bytes())
        with open(self.state_path, encoding='utf-8') as handle:
            rebuilt = json.load(handle)
        self.assertIn('svc', rebuilt['services'])

    def test_cli_authorize_and_status_emit_structured_json(self):
        cmd = [
            sys.executable, '-B', str(MODULE_PATH),
            '--state', str(self.state_path), '--boot-id', 'boot-cli',
            'authorize', '--service', 'cli-service', '--json',
        ]
        authorized = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertEqual(0, authorized.returncode, authorized.stderr + authorized.stdout)
        payload = json.loads(authorized.stdout)
        self.assertTrue(payload['allowed'])
        self.assertEqual('ALLOW_RESTART', payload['status'])

        status_cmd = [
            sys.executable, '-B', str(MODULE_PATH),
            '--state', str(self.state_path), '--boot-id', 'boot-cli',
            'status', '--service', 'cli-service', '--json',
        ]
        status = subprocess.run(status_cmd, capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertEqual(0, status.returncode, status.stderr + status.stdout)
        status_payload = json.loads(status.stdout)
        self.assertEqual('cli-service', status_payload['service'])
        self.assertEqual(1, status_payload['budget']['restartCount'])

    def test_unknown_boot_id_does_not_reset_exhausted_budget_or_holds(self):
        guard = self.make_guard(max_retries=1, boot_id=None)
        now = 1_700_000_000.0
        first = guard.authorize_restart('svc', now=now, boot_id='boot-known-1')
        self.assertTrue(first['allowed'])

        # Depleted budget (1/1 used) must NOT reopen if boot probe returns unknown.
        with mock.patch.object(guard_mod, 'detect_boot_id', return_value='unknown'):
            exhausted = guard.authorize_restart('svc', now=now + 1)
            self.assertFalse(exhausted['allowed'])
            self.assertEqual(guard_mod.HOLD_UNRECOVERABLE, exhausted['status'])

        for bad_boot in ('unknown', 'Unknown', 'Boot-Unknown', 'unavailable'):
            with self.subTest(boot_id=bad_boot):
                decision = guard.authorize_restart('svc', now=now + 2, boot_id=bad_boot)
                self.assertFalse(decision['allowed'])
                self.assertEqual(guard_mod.HOLD_UNRECOVERABLE, decision['status'])
        diag = guard.status('svc', now=now + 3, boot_id='boot-known-1')
        self.assertEqual(guard_mod.HOLD_UNRECOVERABLE, diag['status'])
        self.assertEqual(0, diag['bootResetCount'])


    def test_exponential_backoff_waits_without_consuming_budget_or_latching_hold(self):
        guard = self.make_guard(
            max_retries=2, backoff_base_seconds=10,
            backoff_multiplier=3, backoff_max_seconds=300)
        start = 1_700_000_000.0

        first = guard.handle_failure(
            'backoff-service', exit_code=1, stderr='boom', now=start, boot_id='boot-1')
        restart = first['restart']
        self.assertFalse(restart['allowed'])
        self.assertEqual('BACKOFF_WAIT', restart['status'])
        self.assertEqual(10, restart['retryAfterSeconds'])
        self.assertEqual(0, restart['retry']['used'])
        self.assertFalse(restart['restartRecorded'])
        self.assertIsNone(restart['hold'])

        early = guard.authorize_restart('backoff-service', now=start + 4, boot_id='boot-1')
        self.assertFalse(early['allowed'])
        self.assertEqual('BACKOFF_WAIT', early['status'])
        self.assertEqual(6, early['retryAfterSeconds'])
        self.assertEqual(0, early['retry']['used'])
        self.assertFalse(early['restartRecorded'])

        timely = guard.authorize_restart('backoff-service', now=start + 10, boot_id='boot-1')
        self.assertTrue(timely['allowed'])
        self.assertEqual('ALLOW_RESTART', timely['status'])
        self.assertEqual(1, timely['retry']['used'])

        second_failure = guard.handle_failure(
            'backoff-service', exit_code=1, stderr='boom again', now=start + 11, boot_id='boot-1')
        second_restart = second_failure['restart']
        self.assertFalse(second_restart['allowed'])
        self.assertEqual('BACKOFF_WAIT', second_restart['status'])
        self.assertEqual(30, second_restart['retryAfterSeconds'])
        self.assertEqual(1, second_restart['retry']['used'])
        self.assertIsNone(second_restart['hold'])

        second_allowed = guard.authorize_restart('backoff-service', now=start + 41, boot_id='boot-1')
        self.assertTrue(second_allowed['allowed'])
        self.assertEqual(2, second_allowed['retry']['used'])

        exhausted_but_backoff = guard.authorize_restart('backoff-service', now=start + 42, boot_id='boot-1')
        self.assertFalse(exhausted_but_backoff['allowed'])
        self.assertEqual('BACKOFF_WAIT', exhausted_but_backoff['status'])
        self.assertEqual(29, exhausted_but_backoff['retryAfterSeconds'])
        self.assertEqual(2, exhausted_but_backoff['retry']['used'])
        self.assertIsNone(exhausted_but_backoff['hold'])
        self.assertNotEqual('HOLD_UNRECOVERABLE', guard.status('backoff-service', now=start + 42, boot_id='boot-1')['status'])

        exhausted_after_wait = guard.authorize_restart('backoff-service', now=start + 71, boot_id='boot-1')
        self.assertFalse(exhausted_after_wait['allowed'])
        self.assertEqual('HOLD_UNRECOVERABLE', exhausted_after_wait['status'])
        self.assertEqual(2, exhausted_after_wait['retry']['used'])

    def test_exponential_backoff_max_seconds_caps_required_wait(self):
        guard = self.make_guard(
            max_retries=3, backoff_base_seconds=10,
            backoff_multiplier=3, backoff_max_seconds=25)
        start = 1_700_000_000.0

        first = guard.handle_failure(
            'capped-backoff', exit_code=1, stderr='boom', now=start, boot_id='boot-1')
        self.assertEqual(10, first['restart']['retryAfterSeconds'])

        allowed = guard.authorize_restart('capped-backoff', now=start + 10, boot_id='boot-1')
        self.assertTrue(allowed['allowed'])

        second = guard.handle_failure(
            'capped-backoff', exit_code=1, stderr='boom again', now=start + 11, boot_id='boot-1')
        self.assertFalse(second['restart']['allowed'])
        self.assertEqual('BACKOFF_WAIT', second['restart']['status'])
        self.assertEqual(25, second['restart']['retryAfterSeconds'])
        self.assertEqual(25, second['restart']['backoff']['requiredSeconds'])

    def test_manual_stop_survives_reboots_and_ticks_until_explicitly_cleared(self):
        guard = self.make_guard()
        start = 1_700_000_000.0

        marked = guard.mark_manual_stop(
            'manual-service', reason='operator maintenance', now=start, boot_id='boot-1')
        self.assertEqual('HOLD_MANUAL_STOP', marked['status'])
        self.assertTrue(marked['manualStop'])

        denied = guard.authorize_restart('manual-service', now=start + 1, boot_id='boot-1')
        self.assertFalse(denied['allowed'])
        self.assertEqual('HOLD_MANUAL_STOP', denied['status'])
        self.assertEqual('HOLD_MANUAL_STOP', denied['hold']['state'])
        self.assertEqual(0, denied['retry']['used'])
        self.assertFalse(denied['restartRecorded'])

        healthy = guard.record_healthy(
            'manual-service', uptime_seconds=999, now=start + 2, boot_id='boot-1')
        self.assertFalse(healthy['cleared'])
        self.assertEqual('HOLD_MANUAL_STOP', healthy['status'])

        rebooted = guard.authorize_restart('manual-service', now=start + 20, boot_id='boot-2')
        self.assertFalse(rebooted['allowed'])
        self.assertEqual('HOLD_MANUAL_STOP', rebooted['status'])
        self.assertEqual(0, rebooted['retry']['used'])

        reloaded = self.make_guard()
        persisted = reloaded.authorize_restart('manual-service', now=start + 30, boot_id='boot-3')
        self.assertFalse(persisted['allowed'])
        self.assertEqual('HOLD_MANUAL_STOP', persisted['status'])
        persisted_status = reloaded.status('manual-service', now=start + 30, boot_id='boot-3')
        self.assertEqual('HOLD_MANUAL_STOP', persisted_status['hold']['state'])

        failed_while_stopped = reloaded.handle_failure(
            'manual-service', exit_code=1, stderr='stopped process probe', now=start + 31, boot_id='boot-3')
        self.assertFalse(failed_while_stopped['restart']['allowed'])
        self.assertEqual('HOLD_MANUAL_STOP', failed_while_stopped['restart']['status'])
        self.assertEqual(0, failed_while_stopped['restart']['retry']['used'])

        with open(self.state_path, encoding='utf-8') as handle:
            persisted_state = json.load(handle)
        self.assertIn('manualStop', persisted_state['services']['manual-service'])
        self.assertEqual('operator maintenance', persisted_state['services']['manual-service']['manualStop']['reason'])

        cleared = reloaded.clear_manual_stop(
            'manual-service', reason='maintenance complete', now=start + 40, boot_id='boot-3')
        self.assertTrue(cleared['cleared'])
        allowed = reloaded.authorize_restart('manual-service', now=start + 41, boot_id='boot-3')
        self.assertTrue(allowed['allowed'])
        self.assertEqual('ALLOW_RESTART', allowed['status'])
        self.assertEqual(1, allowed['retry']['used'])

    def test_cli_manual_stop_commands_and_backoff_base_argument(self):
        common = [
            sys.executable, '-B', str(MODULE_PATH),
            '--state', str(self.state_path), '--boot-id', 'boot-cli', '--backoff-base', '5',
        ]
        manual = subprocess.run(
            common + ['manual-stop', '--service', 'cli-manual', '--reason', 'maintenance', '--json'],
            capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertEqual(0, manual.returncode, manual.stderr + manual.stdout)
        manual_payload = json.loads(manual.stdout)
        self.assertEqual('HOLD_MANUAL_STOP', manual_payload['status'])

        denied = subprocess.run(
            common + ['authorize', '--service', 'cli-manual', '--json'],
            capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertNotEqual(0, denied.returncode, denied.stderr + denied.stdout)
        denied_payload = json.loads(denied.stdout)
        self.assertEqual('HOLD_MANUAL_STOP', denied_payload['status'])
        self.assertEqual(0, denied_payload['retry']['used'])

        cleared = subprocess.run(
            common + ['clear-manual-stop', '--service', 'cli-manual', '--reason', 'done', '--json'],
            capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertEqual(0, cleared.returncode, cleared.stderr + cleared.stdout)
        cleared_payload = json.loads(cleared.stdout)
        self.assertTrue(cleared_payload['cleared'])

        crashed = subprocess.run(
            common + ['handle-failure', '--service', 'cli-manual', '--exit-code', '1', '--stderr', 'boom', '--json'],
            capture_output=True, text=True, timeout=20, cwd=str(ROOT))
        self.assertNotEqual(0, crashed.returncode, crashed.stderr + crashed.stdout)
        crashed_payload = json.loads(crashed.stdout)
        self.assertEqual('BACKOFF_WAIT', crashed_payload['restart']['status'])
        self.assertGreater(crashed_payload['restart']['retryAfterSeconds'], 0)
        self.assertEqual(0, crashed_payload['restart']['retry']['used'])


if __name__ == '__main__':
    unittest.main()
