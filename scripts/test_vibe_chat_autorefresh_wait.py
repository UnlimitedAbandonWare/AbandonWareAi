"""Unit tests for refresh wait and interrupted-receipt decisions.

Pure-function tests only: nothing here installs or starts a scheduled task,
runs a refresh, or touches a live service port.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import vibe_chat_autorefresh as auto


class TaskWaitReasonTest(unittest.TestCase):
    SHA_A = 'a' * 64
    SHA_B = 'b' * 64

    def test_absent_completion_signal_is_scheduled_task_pending(self):
        self.assertEqual(auto.task_wait_reason({}), 'SCHEDULED_TASK_PENDING')
        self.assertEqual(auto.task_wait_reason(
            {'completedAt': None}), 'SCHEDULED_TASK_PENDING')
        self.assertEqual(auto.task_wait_reason(
            {'publicSha256': self.SHA_A, 'candidateSha256': self.SHA_A}),
            'SCHEDULED_TASK_PENDING')

    def test_observed_equal_shas_are_public_match(self):
        state = {'completedAt': 1764028800, 'publicSha256': self.SHA_A,
                 'candidateSha256': self.SHA_A}
        self.assertEqual(auto.task_wait_reason(state), 'PUBLIC_MATCH')

    def test_sha_comparison_normalizes_case_and_whitespace(self):
        state = {'completedAt': 1764028800,
                 'publicSha256': '  ' + self.SHA_A.upper() + ' ',
                 'candidateSha256': self.SHA_A}
        self.assertEqual(auto.task_wait_reason(state), 'PUBLIC_MATCH')

    def test_observed_different_shas_are_public_behind(self):
        state = {'completedAt': 1764028800, 'publicSha256': self.SHA_A,
                 'candidateSha256': self.SHA_B}
        self.assertEqual(auto.task_wait_reason(state), 'PUBLIC_BEHIND')

    def test_missing_public_sha_after_completion_is_public_behind(self):
        state = {'completedAt': 1764028800, 'publicSha256': None,
                 'candidateSha256': self.SHA_A}
        self.assertEqual(auto.task_wait_reason(state), 'PUBLIC_BEHIND')


class InterruptedReceiptTest(unittest.TestCase):
    def test_damaged_receipt_recovers_only_matching_healthy_runtime_commit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            attempt_id = 'refresh-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
            snapshot = {'main/java/App.java': 'a' * 64}
            source_sha = auto.snapshot_digest(snapshot)
            pending = {'id': attempt_id, 'sourceSha256': source_sha, 'snapshot': snapshot}
            attempt = root / 'var/chat-vibe-refresh/cycles' / attempt_id
            jar_sha = 'b' * 64
            release = 'boot-' + jar_sha[:20]
            started = '2026-11-27T00:00:00+00:00'
            auto.cycle.save_json(attempt / 'build.json', {
                'packagedDigestsSha256': source_sha, 'sha256': jar_sha, 'startedAt': started})
            auto.cycle.save_json(root / 'run/g2-runtime/current.json', {
                'release': str(root / release), 'id': release, 'vibeBuildStartedAt': started,
                'promotionProof': {'artifactMatch': 'same-jar',
                                   'browserVerify': {'verdict': 'PASS', 'jarSha256': jar_sha}}})
            status = {'main': {'alive': True, 'ready': True, 'release': release}}
            receipt = attempt / 'receipt.json'
            with patch.object(auto, 'runtime_status', return_value=status), \
                    patch.object(auto, 'main_port_available') as port:
                for damaged in (b'\x00' * 20, b'{"incomplete":', b'[]'):
                    with self.subTest(damaged=damaged):
                        receipt.write_bytes(damaged)
                        self.assertEqual(auto.interrupted_attempt(root, 'main', pending),
                                         (None, {'verdict': 'PASS', 'recoveredRuntimeCommit': True}))
                        self.assertEqual(receipt.read_bytes(), damaged)
                auto.cycle.save_json(receipt, {'schema': auto.cycle.SCHEMA,
                                             'cycleId': 'different-attempt', 'verdict': 'PASS'})
                self.assertEqual(auto.interrupted_attempt(root, 'main', pending),
                                 ('WAITING_FOR_CYCLE_RECOVERY', None))
                receipt.write_bytes(b'\x00' * 20)
                status['main']['ready'] = False
                self.assertEqual(auto.interrupted_attempt(root, 'main', pending),
                                 ('WAITING_FOR_CYCLE_RECOVERY', None))
                port.assert_not_called()


if __name__ == '__main__':
    unittest.main()
