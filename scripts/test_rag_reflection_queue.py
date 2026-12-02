import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .rag_reflection_queue import ReflectionQueue
else:
    from rag_reflection_queue import ReflectionQueue


class ReflectionQueueTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queue = ReflectionQueue(self.root)
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def at(self, seconds):
        return self.now + timedelta(seconds=seconds)

    def test_agents_coalesce_and_busy_stream_opens_at_90_seconds(self):
        queue = ReflectionQueue(self.root, max_delay_sec=120)
        first = queue.enqueue(['main/java/A.java'], 'one', 'edit', now=self.now)
        for sec in range(10, 90, 10):
            batch = queue.enqueue(['main/java/B.java'], 'two', 'edit', now=self.at(sec))
        self.assertEqual(batch['batchId'], first['batchId'])
        self.assertEqual(batch['firstEnqueuedAtUtc'], first['firstEnqueuedAtUtc'])
        self.assertEqual(batch['contributingAgents'], ['one', 'two'])
        self.assertEqual(batch['coalescedPaths'], ['main/java/A.java', 'main/java/B.java'])
        self.assertEqual(batch['eventCount'], 9)
        self.assertFalse(queue.check_window(batch, now=self.at(89))['windowReady'])
        self.assertIsNone(queue.mark_in_progress(batch['batchId'], self.at(89), enforce_window=True))
        self.assertEqual(queue.check_window(batch, now=self.at(90))['reason'],
                         'MAX_COALESCE_DELAY_REACHED')
        self.assertEqual(queue.mark_in_progress(batch['batchId'], self.at(90), enforce_window=True)
                         ['status'], 'IN_PROGRESS')

    def test_blocked_clock_survives_more_edits_and_escalates_at_deadline(self):
        batch = self.queue.enqueue(['main/java/A.java'], 'one', 'edit', now=self.now)
        batch_id = batch['batchId']
        first = self.queue.mark_blocked(batch_id, 'TRANSIENT_CONFLICT', ['busy'], now=self.now)
        self.queue.enqueue(['main/java/B.java'], 'two', 'edit', now=self.at(899))
        blocked = self.queue.mark_blocked(batch_id, 'TRANSIENT_CONFLICT', ['port'], now=self.at(900))
        self.assertEqual(blocked['firstBlockedAtUtc'], first['firstBlockedAtUtc'])
        self.assertEqual(blocked['attemptCount'], 2)
        self.assertEqual(blocked['status'], 'REJUDGMENT_REQUIRED')
        self.assertEqual(blocked['escalationCode'], 'ORCHESTRATOR_REJUDGMENT_REQUIRED')
        self.assertEqual(blocked['blockerReasons'], ['port'])

    def test_retry_attempt_limit_persists_and_preserves_orchestrator_status(self):
        batch = self.queue.enqueue(['A'], 'one', 'edit', now=self.now)
        batch_id = batch['batchId']
        for attempt in range(1, 12):
            blocked = self.queue.mark_blocked(batch_id, 'TRANSIENT_CONFLICT', ['busy'], self.at(attempt))
            self.assertEqual(blocked['status'], 'BLOCKED')
            self.assertEqual(blocked['attemptCount'], attempt)
        blocked = self.queue.mark_blocked(batch_id, 'TRANSIENT_CONFLICT', ['busy'], self.at(12))
        self.assertEqual(blocked['status'], 'REJUDGMENT_REQUIRED')
        self.assertEqual(blocked['attemptCount'], 12)
        self.assertIsNone(self.queue.mark_in_progress(batch_id, self.at(13)))
        self.assertIsNone(self.queue.mark_blocked(batch_id, 'TRANSIENT_CONFLICT', ['busy'], self.at(13)))
        reopened = ReflectionQueue(self.root)
        data = json.loads(reopened.path.read_text(encoding='utf-8'))
        self.assertEqual(data['queue'], [])
        self.assertEqual(data['batches'][0]['status'], 'REJUDGMENT_REQUIRED')
        self.assertEqual(reopened.peek()['status'], 'ORCHESTRATOR_REJUDGMENT_REQUIRED')
        data['batches'][0]['status'] = 'ORCHESTRATOR_REJUDGMENT_REQUIRED'
        reopened.path.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(reopened.status()['batches'][0]['status'], 'REJUDGMENT_REQUIRED')

    def test_in_progress_is_exclusive_and_new_edits_get_a_waiting_batch(self):
        first = self.queue.enqueue(['A'], 'one', 'edit', now=self.now)
        self.assertTrue(self.queue.mark_in_progress(first['batchId'], now=self.at(15)))
        self.assertIsNone(self.queue.mark_in_progress(first['batchId'], now=self.at(15)))
        second = self.queue.enqueue(['B'], 'two', 'edit', now=self.at(16))
        self.assertNotEqual(first['batchId'], second['batchId'])
        self.assertIsNone(self.queue.mark_in_progress(second['batchId'], now=self.at(31)))
        self.queue.mark_completed(first['batchId'], now=self.at(32))
        self.assertEqual(self.queue.peek()['coalescedPaths'], ['B'])
        self.assertTrue(self.queue.mark_in_progress(second['batchId'], now=self.at(32)))

    def test_concurrent_writers_keep_every_event_and_bom_is_readable(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda i: ReflectionQueue(self.root).enqueue(
                [str(i)], str(i), 'edit', now=self.now), range(18)))
        self.assertEqual(self.queue.peek()['eventCount'], 18)
        self.assertEqual(len(self.queue.peek()['coalescedPaths']), 18)
        path = self.root / 'var/rag-launcher/reflection-queue.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps(data), encoding='utf-8-sig')
        self.assertEqual(self.queue.status()['schemaVersion'], 'awx.rag_reflection_queue.v1')

    def test_concurrent_duplicate_paths_and_fingerprint_do_not_extend_debounce(self):
        first = self.queue.enqueue(['A', 'B'], 'one', 'edit', fingerprint='source-v1', now=self.now)
        with ThreadPoolExecutor(max_workers=6) as pool:
            duplicates = list(pool.map(lambda i: ReflectionQueue(self.root).enqueue(
                ['B', 'A', 'A'], str(i), 'edit', fingerprint='source-v1', now=self.at(14)), range(18)))
        self.assertEqual({batch['batchId'] for batch in duplicates}, {first['batchId']})
        (batch,) = self.queue.status()['batches']
        self.assertEqual(batch['coalescedPaths'], ['A', 'B'])
        self.assertCountEqual(batch['contributingAgents'], ['one', *map(str, range(18))])
        self.assertEqual(batch['eventCount'], 1)
        self.assertEqual(batch['lastEnqueuedAtUtc'], first['lastEnqueuedAtUtc'])
        self.assertEqual(self.queue.check_window(batch, self.at(15))['reason'], 'DEBOUNCE_ELAPSED')

    def test_in_progress_deduplication_keeps_new_paths_and_new_versions(self):
        first = self.queue.enqueue(['A'], 'one', 'edit', fingerprint='source-v1', now=self.now)
        self.queue.mark_in_progress(first['batchId'], self.at(15))
        duplicate = self.queue.enqueue(['A'], 'two', 'edit', fingerprint='source-v1', now=self.at(16))
        self.assertEqual(duplicate['batchId'], first['batchId'])
        self.assertEqual(len(self.queue.status()['batches']), 1)
        successor = self.queue.enqueue(['A', 'B'], 'two', 'edit', fingerprint='source-v1', now=self.at(17))
        self.assertEqual(successor['coalescedPaths'], ['B'])
        updated = self.queue.enqueue(['A'], 'three', 'edit', fingerprint='source-v2', now=self.at(18))
        self.assertEqual(updated['batchId'], successor['batchId'])
        self.assertEqual(updated['coalescedPaths'], ['B', 'A'])
        self.assertEqual(updated['eventCount'], 2)
