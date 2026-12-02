import unittest
from datetime import datetime, timedelta, timezone

from rag_restart_policy import decide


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
