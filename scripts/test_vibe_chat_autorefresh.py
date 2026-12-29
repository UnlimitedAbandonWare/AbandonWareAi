import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import vibe_chat_autorefresh as auto


class CompletionLookupTest(unittest.TestCase):
    def test_malformed_worker_does_not_block_independent_codex_completion(self):
        name = 'main/resources/static/js/chat.js'
        at = datetime.now(timezone.utc)
        def codex(image):
            return {'codexRuntime': {'threadHash': 'a' * 64, 'images': {name: image}}, 'atUtc': at.isoformat()}
        now = at.timestamp()
        for task, paths in [('b' * 64, 1), (['bad'], [name]), ('b' * 64, [None])]:
            malformed = {'taskIdHash': task, 'targetPaths': paths, 'atUtc': at.isoformat()}
            pairs = [(malformed, malformed), (codex('before'), codex('current'))]
            with self.subTest(paths=paths), TemporaryDirectory() as tmp, \
                 patch.object(auto, 'released_leases', return_value=iter(pairs)), \
                 patch.object(auto, 'completed_turns', return_value={'a' * 64: [(now - 1, now + 1)]}):
                result = auto.verified_source_changes(Path(tmp), {name, 'other'}, {name: 'current'}, now - 5, now + 5)
                self.assertEqual(result, {name})

    def test_one_release_scan_and_no_session_read_for_unmatched_images(self):
        name = 'main/resources/static/js/chat.js'
        moment = datetime.now(timezone.utc)
        now = moment.timestamp()
        def record(image):
            return {'codexRuntime': {'threadHash': 'a' * 64, 'images': {name: image}},
                    'atUtc': moment.isoformat()}
        stale = [(record('before'), record('stale')), (record('current'), record('current'))]
        with TemporaryDirectory() as temp, patch.object(auto, 'released_leases', return_value=iter(stale)) as scan, \
             patch.object(auto, 'completed_turns', return_value={}) as turns, \
             patch.object(auto, 'read_source_ready', return_value={}) as ready:
            result = auto.verified_source_changes(Path(temp), {name}, {name: 'current'}, now - 5, now + 5)
            self.assertEqual(result, set())
            scan.assert_called_once()
            turns.assert_not_called()
            ready.assert_not_called()


class AutoRefreshTest(unittest.TestCase):
    SOURCE = 'main/resources/static/js/chat.js'
    THREAD = 'a' * 64

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.state = self.root / 'state.json'
        self.source = self.root / self.SOURCE
        self.source.parent.mkdir(parents=True)
        self.source.write_text('before', encoding='utf-8')
        self.epoch = int(time.time()) - 100
        auto.initialize(self.root, self.state, 'main', self.epoch)
        self.before = auto.refresh.read(self.state)['baseline'][self.SOURCE]
        self.jar = self.root / 'verified.jar'
        with ZipFile(self.jar, 'w') as archive:
            archive.writestr('BOOT-INF/classes/static/js/chat.js', 'verified')
        self.verified = self.root / 'verified.json'
        auto.refresh.save(self.verified, {'jar': str(self.jar)})
        self.writer = self.enterContext(patch.object(auto, 'lease_blocks', return_value=False))
        self.turns = self.enterContext(patch.object(auto, 'completed_turns', return_value={}))
        # Worker fixtures must exercise the real single-pass lease reader.
        self.leases = self.enterContext(patch.object(auto, 'lease_images', wraps=auto.lease_images))
        self.build = self.enterContext(patch.object(auto, 'deploy', side_effect=self.fake_build))

    def fake_build(self, root, target, signature, tickets, attempt_id=None):
        return {'verdict': 'PASS', 'target': target, 'build': {'tests': 190},
                'rollout': {'pid': 123}, 'browser': {'verdict': 'PASS'}}

    def change(self, content='after'):
        self.source.write_text(content, encoding='utf-8')
        os.utime(self.source, (self.epoch + 15, self.epoch + 15))

    def completion(self):
        self.turns.return_value = {self.THREAD: [(self.epoch + 10, self.epoch + 20)]}
        after = auto.digests(auto.source_snapshot(self.root)).get(self.SOURCE)
        self.leases.return_value = [(self.THREAD, self.epoch + 12, self.epoch + 18,
                                    {self.SOURCE: self.before}, {self.SOURCE: after})]

    def tick(self):
        return auto.tick(self.root, self.state, now=self.epoch + 50)

    def test_matching_lease_is_rechecked_after_idle_tick_including_deletion(self):
        self.source.unlink()
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.turns.assert_not_called()
        self.completion()
        self.assertEqual(self.tick()['status'], 'PASS')
        self.turns.assert_called_once()
        self.build.assert_called_once()

    def test_first_install_and_read_only_turn_never_build(self):
        self.completion()
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.build.assert_not_called()

    def test_completed_source_edit_automatically_builds_main_once(self):
        self.change()
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.completion()
        self.assertEqual(self.tick()['status'], 'PASS')
        self.assertEqual(self.build.call_args.args[1], 'main')
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.build.assert_called_once()

    def test_blocked_port_resumes_the_same_source_once_it_is_free(self):
        self.change()
        self.completion()
        self.build.side_effect = (
            {'verdict': 'FAIL', 'classification': 'foreign-pid'},
            self.fake_build(self.root, 'main', '', []),
        )
        self.assertEqual(self.tick()['reason'], 'foreign-pid')
        with patch.object(auto, 'main_port_available', side_effect=(False, True)):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_RUNTIME_OWNER')
            self.assertEqual(self.tick()['status'], 'PASS')
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.assertEqual(self.build.call_count, 2)

    def test_verified_coordinator_cycle_synchronizes_baseline_without_rebuild(self):
        self.change()
        current = auto.digests(auto.source_snapshot(self.root))
        sig = auto.hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()
        rec_dir = self.root / 'var/chat-vibe-refresh/cycles/cycle-coord-1'
        rec_dir.mkdir(parents=True)
        jar_sha = 'a' * 64
        release = 'boot-' + jar_sha[:20]
        running = {'main': {'release': release, 'alive': True, 'ready': True, 'pid': 42}}
        auto.refresh.save(self.root / 'run/g2-runtime/current.json',
                          {'id': release, 'pid': 42, 'release': release})
        auto.refresh.save(rec_dir / 'receipt.json', {
            'verdict': 'PASS', 'mode': 'full', 'target': 'main',
            'cycleId': 'cycle-coord-1',
            'build': {'packagedDigestsSha256': sig, 'sha256': jar_sha},
            'browser': {'verdict': 'PASS', 'buildId': 'fixture-build', 'jarSha256': jar_sha},
            'rollout': {'pid': 42},
        })
        with patch.object(auto, 'runtime_status', return_value=running):
            res = self.tick()
        self.assertEqual(res['status'], 'SYNCHRONIZED_FROM_CYCLE')
        self.assertEqual(res['cycleId'], 'cycle-coord-1')
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.build.assert_not_called()

    def test_scoped_receipt_does_not_adopt_unreleased_java(self):
        self.change()
        java = self.root / 'main/java/Pending.java'
        java.parent.mkdir(parents=True)
        java.write_text('class Pending {}', encoding='utf-8')
        current = auto.digests(auto.source_snapshot(self.root))
        signature = auto.snapshot_digest(current)
        sha = 'b' * 64
        release = 'boot-' + sha[:20]
        auto.refresh.save(self.root / 'run/g2-runtime/current.json', {'release': release, 'pid': 42})
        running = {'main': {'release': release, 'alive': True, 'ready': True, 'pid': 42}}
        with patch.object(auto, 'runtime_status', return_value=running):
            for key in ('scopedChatJs', 'classOverlay'):
                with self.subTest(key=key):
                    build = {'sha256': sha, 'packagedDigestsSha256': signature, key: {'pin': 'partial'}}
                    self.assertFalse(auto.verified_attempt_release(
                        self.root, 'main', {'snapshot': current, 'sourceSha256': signature}, build,
                        {'verdict': 'PASS', 'jarSha256': sha}, {'pid': 42}))

    def test_historical_dev_cycle_cannot_adopt_snapshot_after_runtime_rollback(self):
        if self.state.exists():
            self.state.unlink()
        auto.initialize(self.root, self.state, 'dev', self.epoch)
        self.change()
        current = auto.digests(auto.source_snapshot(self.root))
        sha = 'a' * 64
        before_release = 'boot-' + 'b' * 20
        auto.refresh.save(self.root / 'run/g2-runtime/dev.json', {'release': before_release})
        auto.refresh.save(self.root / 'var/chat-vibe-refresh/cycles/old/receipt.json', {
            'verdict': 'PASS', 'mode': 'full', 'target': 'dev', 'cycleId': 'old',
            'build': {'packagedDigestsSha256': auto.snapshot_digest(current), 'sha256': sha},
            'browser': {'verdict': 'PASS'}, 'rollout': {'pid': 42},
        })
        rolling_back = {'dev': {'release': before_release, 'alive': True, 'ready': True, 'pid': 43}}
        with patch.object(auto, 'runtime_status', return_value=rolling_back):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_other_thread_completion_cannot_publish_canceled_edit(self):
        self.change()
        self.completion()
        self.turns.return_value = {'b' * 64: self.turns.return_value[self.THREAD]}
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_read_only_completion_cannot_publish_unleased_edit(self):
        self.change()
        self.completion()
        self.leases.return_value = []
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_wake_waits_for_exact_turn_and_requires_a_changed_source_lease(self):
        session = '11111111-2222-3333-4444-555555555555'
        turn = '11111111-2222-3333-4444-666666666666'
        other = '11111111-2222-3333-4444-777777777777'
        sessions = self.root / 'sessions'
        directory = sessions / '2026/11/25'
        directory.mkdir(parents=True)
        rollout = directory / f'rollout-fixture-{session}.jsonl'
        start, end = self.epoch + 10, self.epoch + 20

        def events(turn_id, terminal):
            meta = {'turn_id': turn_id, 'root_turn_id': turn_id}
            rows = [TurnEvidenceTest.event('task_started', meta, start),
                    {'type': 'turn_context', 'payload': {**meta, 'cwd': str(self.root)}}]
            if terminal:
                rows.append(TurnEvidenceTest.event(terminal, meta, end))
            return ''.join(json.dumps(row) + '\n' for row in rows)

        def append_completion(_):
            schedule.assert_not_called()
            rollout.write_text(events(other, 'task_complete') + events(turn, 'task_complete'), encoding='utf-8')

        rollout.write_text(events(other, 'task_complete') + events(turn, 'turn_aborted'), encoding='utf-8')
        with patch.object(auto, 'SESSIONS', sessions), patch.object(auto.subprocess, 'run') as schedule:
            self.assertEqual(auto.wake_after_turn(self.root, self.state, session, turn, 0)['status'],
                             'TURN_NOT_COMPLETED')
            schedule.assert_not_called()
            rollout.write_text(events(turn, 'task_complete'), encoding='utf-8')
            self.assertEqual(auto.wake_after_turn(self.root, self.state, session, turn, 0)['status'],
                             'NO_QUALIFYING_EDIT')
            schedule.assert_not_called()
            rollout.write_text(events(other, 'task_complete') + events(turn, None), encoding='utf-8')
            self.leases.return_value = [(auto.hashlib.sha256(session.encode()).hexdigest(), start + 1, end - 1,
                                        {self.SOURCE: self.before}, {self.SOURCE: 'after'})]
            schedule.return_value.returncode = 0
            with patch.object(auto.time, 'sleep', side_effect=append_completion):
                self.assertEqual(auto.wake_after_turn(self.root, self.state, session, turn, 1)['status'],
                                 'SCHEDULED')
            schedule.assert_called_once()
            self.assertEqual(schedule.call_args.args[0][-2:], ['/TN', r'\AWX-Chat-Source-Refresh'])
            self.build.assert_not_called()

    def test_live_bytes_must_match_released_postimage(self):
        self.change()
        self.completion()
        self.change('surprise')
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_rejected_archive_keeps_previous_baseline(self):
        self.change()
        self.completion()
        self.build.side_effect = None
        self.build.return_value = {'verdict': 'FAIL', 'classification': 'protected-archive-entry-present'}
        result = self.tick()
        self.assertEqual((result['status'], result['reason']), ('FAIL', 'protected-archive-entry-present'))
        self.assertEqual(auto.refresh.read(self.state)['baseline'][self.SOURCE], self.before)

    def test_source_deletion_is_detected(self):
        self.source.unlink()
        os.utime(self.source.parent, (self.epoch + 15, self.epoch + 15))
        self.completion()
        self.assertEqual(self.tick()['status'], 'PASS')
        self.build.assert_called_once()

    def test_active_writer_defers_build(self):
        self.change()
        self.completion()
        self.writer.return_value = True
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_SOURCE_LEASE')
        self.build.assert_not_called()

    def test_waiting_tick_records_redacted_blocker_summary(self):
        self.change()
        self.completion()
        summary = {'overlappingLeases': 1,
                   'overlappingTargetClasses': {'applicationSource': 1},
                   'counts': {'dead': 0, 'unknown': 1, 'liveHeartbeat': 0}}

        def blocked(*args, **kwargs):
            if kwargs.get('summary') is not None:
                kwargs['summary'].update(dict(summary))
            return True

        self.writer.side_effect = blocked
        result = auto.recorded_tick(self.root, self.state, now=self.epoch + 50)
        self.assertEqual(result['status'], 'WAITING_FOR_SOURCE_LEASE')
        self.assertEqual(result['blockerSummary'], summary)
        recorded = auto.refresh.read(self.root / 'last-tick.json')
        self.assertEqual(recorded['blockerSummary'], summary)
        self.assertNotIn('targetPaths', json.dumps(recorded['blockerSummary']))

    def test_manual_stop_defers_main_build_until_user_starts(self):
        self.change()
        self.completion()
        marker = self.root / 'var/rag-launcher/manual-stop.json'
        auto.refresh.save(marker, {'active': True})
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_MANUAL_START')
        self.build.assert_not_called()
        auto.refresh.save(marker, {'active': False})
        self.assertEqual(self.tick()['status'], 'PASS')
        self.build.assert_called_once()

    def test_new_edit_during_build_stops_before_runtime(self):
        self.change()
        self.completion()

        def build(*args):
            self.change('during build')
            return {'verdict': 'FAIL', 'classification': 'source-changed-during-build'}

        self.build.side_effect = build
        self.assertEqual(self.tick()['status'], 'DEPLOYMENT_DEFERRED')

    def test_failed_snapshot_is_attempted_once(self):
        self.change()
        self.completion()
        self.build.side_effect = None
        self.build.return_value = {'verdict': 'FAIL', 'classification': 'build-failed'}
        self.assertEqual(self.tick()['status'], 'FAIL')
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.build.assert_called_once()

    def test_interruption_waits_for_runtime_then_retries_once(self):
        self.change()
        self.completion()
        self.build.side_effect = [KeyboardInterrupt, KeyboardInterrupt]
        with patch.object(auto, 'main_port_available', side_effect=[False, True, True]):
            with self.assertRaises(KeyboardInterrupt):
                self.tick()
            before = auto.refresh.read(self.state)['pendingAttempt']['id']
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
            self.assertEqual(self.build.call_count, 1)
            with self.assertRaises(KeyboardInterrupt):
                self.tick()
            self.assertEqual(self.tick()['status'], 'INTERRUPTED_SNAPSHOT_RETRY_EXHAUSTED')
        after = auto.refresh.read(self.state)['pendingAttempt']['id']
        self.assertNotEqual(before, after)
        self.assertEqual(self.build.call_count, 2)

    def test_interrupted_worker_consumes_matching_terminal_failure_without_replay(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        auto.refresh.save(path, {'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'],
                                 'target': 'main', 'mode': 'full', 'verdict': 'FAIL',
                                 'expectedPackagedSha': pending['sourceSha256'],
                                 'classification': 'build-failed'})
        self.assertEqual(self.tick()['reason'], 'build-failed')
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.build.assert_called_once()

    def test_interrupted_receipt_preserves_embedded_credential_or_rate_failure(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        auto.refresh.save(path, {'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'],
                                 'target': 'main', 'mode': 'full', 'verdict': 'FAIL',
                                 'expectedPackagedSha': pending['sourceSha256'],
                                 'classification': 'cycle-interrupted',
                                 'steps': [
                                     {'name': 'health', 'status': 'FAIL',
                                      'reason': 'access-boundary', 'evidence': 'http-429'},
                                     {'name': 'cycle', 'status': 'FAIL', 'reason': 'cycle-interrupted'},
                                 ]})
        with patch.object(auto, 'main_port_available', return_value=True):
            result = self.tick()
        self.assertEqual((result['status'], result['reason']), ('FAIL', 'access-boundary'))
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.build.assert_called_once()

    def test_interrupted_partial_receipt_is_terminal_and_never_replays(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        auto.refresh.save(path, {'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'],
                                 'target': 'main', 'mode': 'full', 'verdict': 'PARTIAL',
                                 'expectedPackagedSha': pending['sourceSha256'],
                                 'classification': 'script-missing', 'steps': []})
        with patch.object(auto, 'main_port_available', return_value=True):
            result = self.tick()
        self.assertEqual((result['status'], result['reason']), ('FAIL', 'script-missing'))
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.build.assert_called_once()

    def test_interrupted_attempt_replays_once_and_success_commits_exact_snapshot(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        first = auto.refresh.read(self.state)['pendingAttempt']['id']
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        with patch.object(auto, 'main_port_available', return_value=True):
            self.assertEqual(self.tick()['status'], 'PASS')
        replay = self.build.call_args.args[4]
        self.assertNotEqual(replay, first)
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(auto.refresh.read(self.state)['baseline'][self.SOURCE],
                         auto.digests(auto.source_snapshot(self.root))[self.SOURCE])
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.assertEqual(self.build.call_count, 2)

    def test_recovered_pass_requires_central_authority_and_exact_public_selection(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        jar_sha = 'd' * 64
        release = 'boot-' + jar_sha[:20]
        receipt = {'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'],
                   'target': 'main', 'mode': 'full', 'verdict': 'PASS',
                   'expectedPackagedSha': pending['sourceSha256'], 'receiptPath': str(path),
                   'steps': [{'name': step, 'status': 'PASS'}
                             for step in ('build', 'rollout', 'health', 'browser')],
                   'build': {'packagedDigestsSha256': pending['sourceSha256'], 'sha256': jar_sha},
                   'browser': {'verdict': 'PASS', 'jarSha256': jar_sha, 'buildId': 'fixture-build'},
                   'rollout': {'pid': 42}}
        auto.refresh.save(path, receipt)
        auto.refresh.save(self.root / 'run/g2-runtime/current.json',
                          {'release': str(self.root / release), 'id': release, 'pid': 42})
        status = {'main': {'alive': True, 'ready': True, 'release': release}}
        with patch.object(auto, 'runtime_status', return_value=status):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
            receipt['authority'] = {'worker': pending['id'], 'held': True, 'released': True}
            receipt['expectedPackagedSha'] = '0' * 64
            auto.refresh.save(path, receipt)
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
            receipt['expectedPackagedSha'] = pending['sourceSha256']
            auto.refresh.save(path, receipt)
            auto.refresh.save(self.root / 'run/g2-runtime/current.json',
                              {'release': str(self.root / release), 'id': release, 'pid': 99})
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
            auto.refresh.save(self.root / 'run/g2-runtime/current.json',
                              {'release': str(self.root / release), 'id': release, 'pid': 42})
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
        self.assertEqual(auto.refresh.read(self.state)['baseline'], pending['snapshot'])
        self.build.assert_called_once()

    def test_authoritative_pass_recovers_the_same_archive_after_jvm_restart(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        jar_sha = 'd' * 64
        release = 'boot-' + jar_sha[:20]
        started = '2026-11-29T00:00:00+00:00'
        browser = {'verdict': 'PASS', 'jarSha256': jar_sha, 'buildId': 'restored-build'}
        auto.refresh.save(path, {
            'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'], 'target': 'main',
            'mode': 'full', 'expectedPackagedSha': pending['sourceSha256'], 'receiptPath': str(path),
            'verdict': 'PASS', 'authority': {'worker': pending['id'], 'held': True, 'released': True},
            'steps': [{'name': step, 'status': 'PASS'} for step in ('build', 'rollout', 'health', 'browser')],
            'build': {'packagedDigestsSha256': pending['sourceSha256'], 'sha256': jar_sha, 'startedAt': started},
            'browser': browser, 'rollout': {'pid': 42},
        })
        runtime = self.root / 'run/g2-runtime'
        auto.refresh.save(runtime / 'current.json', {
            'release': str(runtime / release), 'id': release, 'pid': 99, 'vibeBuildStartedAt': started,
            'promotionProof': {'browserVerify': browser},
        })
        status = {'main': {'alive': True, 'ready': True, 'release': release, 'pid': 99}}
        proof = {'release': release, 'pid': 99, 'jarSha256': jar_sha, 'buildId': browser['buildId']}
        with patch.object(auto, 'runtime_status', return_value=status), \
             patch.object(auto.cycle, 'run_proc', side_effect=[
                 {'exit': 0, 'stdout': json.dumps({**proof, 'jarSha256': '0' * 64})},
                 {'exit': 0, 'stdout': json.dumps(proof)},
             ]) as run:
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.args[0][-1], 'attest-main')
        self.assertEqual(auto.refresh.read(self.state)['baseline'], pending['snapshot'])
        self.build.assert_called_once()

    def test_new_writer_after_interrupt_blocks_replay_before_central_call(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        self.writer.return_value = True
        with patch.object(auto, 'main_port_available', return_value=True):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_SOURCE_LEASE')
        self.build.assert_called_once()

    def test_new_completed_edit_is_retained_while_old_attempt_is_reconciled(self):
        self.assert_edit_retained_during_recovery(self.source.with_name('newer.js'), 'new edit')

    def test_new_version_of_same_file_survives_old_attempt_reconciliation(self):
        self.assert_edit_retained_during_recovery(self.source, 'new edit')

    def test_verified_revert_survives_old_attempt_reconciliation(self):
        self.assert_edit_retained_during_recovery(self.source, 'before')

    def assert_edit_retained_during_recovery(self, source, content):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        source.write_text(content, encoding='utf-8')
        newer = source.relative_to(self.root).as_posix()
        with patch.object(auto, 'verified_source_changes', return_value={newer}), \
             patch.object(auto, 'interrupted_attempt', return_value=('WAITING_FOR_CYCLE_RECOVERY', None)):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CYCLE_RECOVERY')
        with patch.object(auto, 'interrupted_attempt', return_value=(None, {'verdict': 'PASS'})):
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
        self.assertIn(newer, auto.refresh.read(self.state)['completedImages'])
        self.leases.return_value = []
        self.turns.return_value = {}
        self.build.side_effect = self.fake_build
        self.assertEqual(auto.tick(self.root, self.state, self.epoch + 4 * 24 * 3600)['status'], 'PASS')
        self.assertEqual(self.build.call_count, 2)

    def test_missing_completion_after_interrupt_blocks_replay_before_central_call(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        state = auto.refresh.read(self.state)
        state['completedImages'] = {}
        auto.refresh.save(self.state, state)
        self.turns.return_value = {}
        self.leases.return_value = []
        with patch.object(auto, 'main_port_available', return_value=True):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_called_once()

    def test_port_authority_after_interrupt_blocks_replay_before_central_call(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        control = {'verifyQueue': [], 'counts': {'verifyPending': 0},
                   'claims': [], 'portAuth': {'worker': 'another-cycle'}}
        with patch.object(auto, 'main_port_available', return_value=True), \
             patch.object(auto.coordinator, 'read_status', return_value=control):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_PORT_AUTHORITY')
        self.build.assert_called_once()

    def test_access_boundary_after_interrupt_blocks_replay_before_central_call(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        self.build.return_value = self.fake_build(self.root, 'main', '', [])
        boundary = self.root / 'run/g2-runtime/access-boundary.json'
        boundary.parent.mkdir(parents=True, exist_ok=True)
        boundary.write_text('{}', encoding='utf-8')
        with patch.object(auto, 'main_port_available', return_value=True):
            self.assertEqual(self.tick()['status'], 'ACCESS_BOUNDARY')
        self.build.assert_called_once()

    def test_runtime_lock_admission_is_retried_once(self):
        self.change()
        self.completion()
        self.build.side_effect = None
        self.build.return_value = {'verdict': 'FAIL', 'classification': 'operation-busy'}
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_RUNTIME_LOCK')
        with patch.object(auto, 'runtime_status', side_effect=[None, None, {}]):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_RUNTIME_LOCK')
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_RUNTIME_LOCK')
            self.build.assert_called_once()
            self.assertEqual(self.tick()['status'], 'FAIL')
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.assertEqual(self.build.call_count, 2)

    def test_committed_snapshot_is_reconciled_before_checking_reverted_source(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        pending = auto.refresh.read(self.state)['pendingAttempt']
        path = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'receipt.json'
        jar_sha = 'b' * 64
        release = 'boot-' + jar_sha[:20]
        auto.refresh.save(path, {'schema': auto.cycle.SCHEMA, 'cycleId': pending['id'],
                                  'target': 'main', 'mode': 'full', 'verdict': 'PASS',
                                  'expectedPackagedSha': pending['sourceSha256'], 'receiptPath': str(path),
                                  'authority': {'worker': pending['id'], 'held': True, 'released': True},
                                  'steps': [{'name': step, 'status': 'PASS'}
                                            for step in ('build', 'rollout', 'health', 'browser')],
                                  'build': {'packagedDigestsSha256': pending['sourceSha256'], 'sha256': jar_sha},
                                  'browser': {'verdict': 'PASS', 'jarSha256': jar_sha,
                                              'buildId': 'fixture-build'},
                                  'rollout': {'pid': 42}})
        auto.refresh.save(self.root / 'run/g2-runtime/current.json',
                          {'release': str(self.root / release), 'id': release, 'pid': 42})
        self.change('before')
        with patch.object(auto, 'runtime_status', return_value={'main': {
                'alive': True, 'ready': True, 'release': release}}):
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
        self.assertEqual(auto.refresh.read(self.state)['baseline'], pending['snapshot'])
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_called_once()

    def test_dev_interruption_uses_runtime_lock_independently_of_main_ports(self):
        pending = {'id': 'refresh-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'release': None}
        with patch.object(auto, 'runtime_status', return_value={}), \
                patch.object(auto, 'main_port_available', return_value=False) as main_port:
            self.assertEqual(auto.interrupted_attempt(self.root, 'dev', pending), (None, None))
        main_port.assert_not_called()

    def test_late_main_commit_is_recovered_without_redeploying(self):
        self.change()
        self.completion()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        pending = auto.refresh.read(self.state)['pendingAttempt']
        jar_sha = 'c' * 64
        release = 'boot-' + jar_sha[:20]
        started = '2026-11-27T00:00:00+00:00'
        build = self.root / 'var/chat-vibe-refresh/cycles' / pending['id'] / 'build.json'
        auto.refresh.save(build, {'packagedDigestsSha256': pending['sourceSha256'], 'sha256': jar_sha, 'startedAt': started})
        runtime = self.root / 'run/g2-runtime'
        auto.refresh.save(runtime / 'current.json', {'release': str(runtime / release), 'id': release,
                                                    'pid': 42, 'vibeBuildStartedAt': started,
                                                    'promotionProof': {'artifactMatch': 'same-jar', 'browserVerify': {
                                                        'verdict': 'PASS', 'jarSha256': jar_sha}}})
        auto.refresh.save(runtime / 'last-result.json', {'status': 'PASS', 'action': 'ensure'})
        with patch.object(auto, 'runtime_status', return_value={'main': {
                'alive': True, 'ready': True, 'release': release}}):
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_RUNTIME_COMMIT')
        self.assertEqual(self.tick()['status'], 'NO_CHANGE')
        self.build.assert_called_once()

    def test_reinitialization_preserves_pending_changes_and_target(self):
        self.change()
        auto.initialize(self.root, self.state, 'main', self.epoch + 20)
        with self.assertRaisesRegex(RuntimeError, 'auto-refresh-target-already-selected'):
            auto.initialize(self.root, self.state, 'dev', self.epoch + 20)
        self.completion()
        self.assertEqual(self.tick()['status'], 'PASS')

    def test_scheduled_pythonw_skips_tty_but_keeps_redirected_output(self):
        for terminal in (True, False):
            stdout = io.StringIO()
            stdout.isatty = lambda: terminal
            with patch.object(auto, 'STATE', self.state), patch.object(auto.refresh, 'ROOT', self.root), \
                 patch.object(sys, 'argv', ['vibe_chat_autorefresh.py', 'tick']), \
                 patch.object(sys, 'executable', 'pythonw.exe'), contextlib.redirect_stdout(stdout):
                self.assertEqual(auto.main(), 1)
            if terminal:
                self.assertEqual(stdout.getvalue(), '')
            else:
                self.assertEqual(json.loads(stdout.getvalue())['status'], 'DEV_BASELINE_UNAVAILABLE')

    def test_scheduled_tick_refuses_main_only_baseline(self):
        stdout = io.StringIO()
        with patch.object(auto, 'STATE', self.state), \
             patch.object(auto.refresh, 'ROOT', self.root), \
             patch.object(sys, 'argv', ['vibe_chat_autorefresh.py', 'tick']), \
             contextlib.redirect_stdout(stdout):
            self.assertEqual(auto.main(), 1)
        result = json.loads(stdout.getvalue())
        self.assertEqual((result['status'], result['target']), ('DEV_BASELINE_UNAVAILABLE', 'dev'))
        self.assertFalse(self.state.with_name('last-tick.json').exists())
        self.assertFalse(self.state.with_name('last-tick-dev.json').exists())
        self.build.assert_not_called()

    def test_scheduled_tick_uses_only_dev_when_both_baselines_exist(self):
        dev_state = auto.dev_state_path(self.state)
        auto.initialize(self.root, dev_state, 'dev', self.epoch)
        result = auto.scheduled_dev_tick(self.root, self.state, self.epoch)
        self.assertEqual((result['status'], result['target']), ('NO_CHANGE', 'dev'))
        self.assertTrue(self.state.with_name('last-tick-dev.json').is_file())
        self.assertFalse(self.state.with_name('last-tick.json').exists())
        self.build.assert_not_called()

    def test_initialize_dev_action_preserves_main_baseline_and_is_idempotent(self):
        dev_state = auto.dev_state_path(self.state)
        main_before = self.state.read_bytes()

        def run_initializer():
            stdout = io.StringIO()
            with patch.object(auto, 'STATE', self.state), \
                 patch.object(auto.refresh, 'ROOT', self.root), \
                 patch.object(sys, 'argv', ['vibe_chat_autorefresh.py', 'initialize-dev']), \
                 contextlib.redirect_stdout(stdout):
                self.assertEqual(auto.main(), 0)
            return json.loads(stdout.getvalue())

        result = run_initializer()
        self.assertEqual((result['status'], result['target']), ('INITIALIZED', 'dev'))
        self.assertEqual(self.state.read_bytes(), main_before)
        self.assertEqual(auto.refresh.read(dev_state)['baseline'][self.SOURCE], self.before)
        self.change()
        result = run_initializer()
        self.assertEqual((result['status'], result['target']), ('ALREADY_INITIALIZED', 'dev'))
        self.assertEqual(auto.refresh.read(dev_state)['baseline'][self.SOURCE], self.before)
        self.assertEqual(self.state.read_bytes(), main_before)

    def test_initialize_dev_action_reuses_legacy_primary_dev_baseline(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / self.SOURCE
            source.parent.mkdir(parents=True)
            source.write_text('legacy dev baseline', encoding='utf-8')
            state = root / 'state.json'
            auto.initialize(root, state, 'dev', self.epoch)
            stdout = io.StringIO()
            with patch.object(auto, 'STATE', state), \
                 patch.object(auto.refresh, 'ROOT', root), \
                 patch.object(sys, 'argv', ['vibe_chat_autorefresh.py', 'initialize-dev']), \
                 contextlib.redirect_stdout(stdout):
                self.assertEqual(auto.main(), 0)
            result = json.loads(stdout.getvalue())
            self.assertEqual((result['status'], result['target']), ('ALREADY_INITIALIZED', 'dev'))
            self.assertFalse(auto.dev_state_path(state).exists())

    def test_blocked_main_does_not_suppress_independent_dev_refresh_or_steal_tickets(self):
        dev_state = auto.dev_state_path(self.state)
        auto.initialize(self.root, dev_state, 'dev', self.epoch)
        self.change()
        self.completion()
        current_hash = auto.cycle.sha256_file(self.source)
        ticket = {'id': 'main-verify', 'state': 'pending', 'paths': [self.SOURCE],
                  'postimages': {self.SOURCE: current_hash},
                  'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                 'runId': 'fixture-run', 'taskId': None}}
        control = {'verifyQueue': [ticket], 'counts': {'verifyPending': 1},
                   'claims': [], 'portAuth': None}
        evidence_covered, evidence_tickets = auto.target_ticket_coverage(
            'dev', [ticket], {self.SOURCE}, auto.digests(auto.source_snapshot(self.root)), False)
        self.assertEqual(evidence_covered, {self.SOURCE})
        self.assertEqual(evidence_tickets, [])

        def build(root, target, signature, tickets, attempt_id):
            if target == 'main':
                return {'verdict': 'FAIL', 'classification': 'graceful-shutdown-unavailable'}
            return {'verdict': 'PASS', 'target': target, 'build': {'tests': 190},
                    'rollout': {'pid': 456}, 'browser': {'verdict': 'PASS'}}

        self.build.side_effect = build
        with patch.object(auto.coordinator, 'read_status', return_value=control):
            first = auto.tick_entrypoint(self.root, self.state, now=self.epoch + 50)
            second = auto.tick_entrypoint(self.root, self.state, now=self.epoch + 60)

        self.assertEqual([row['target'] for row in first], ['main', 'dev'])
        self.assertEqual((first[0]['status'], first[0]['reason']),
                         ('FAIL', 'graceful-shutdown-unavailable'))
        self.assertEqual(first[1]['status'], 'PASS')
        combined = auto.combined_tick_result(first)
        self.assertEqual(combined['status'], 'MULTI_TARGET')
        self.assertEqual(combined['results'][0]['reason'], 'graceful-shutdown-unavailable')
        self.assertEqual(self.build.call_count, 2)
        main_call, dev_call = self.build.call_args_list
        self.assertEqual(main_call.args[1], 'main')
        self.assertEqual(main_call.args[3], ['main-verify'])
        self.assertEqual(dev_call.args[1], 'dev')
        self.assertEqual(dev_call.args[3], [])
        self.assertEqual(ticket['state'], 'pending')
        self.assertEqual(second[0]['status'], 'FAILED_SNAPSHOT')
        self.assertEqual(second[1]['status'], 'NO_CHANGE')
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(auto.refresh.read(self.state)['baseline'][self.SOURCE], self.before)
        self.assertEqual(auto.refresh.read(dev_state)['baseline'][self.SOURCE], current_hash)
        self.assertEqual(auto.refresh.read(self.state.with_name('last-completed.json'))['target'], 'main')
        self.assertEqual(auto.refresh.read(dev_state.with_name('last-completed-dev.json'))['target'], 'dev')

    def devin_lease(self, start, end, release=True, codex=False):
        events = self.root / '__patch_drop__/source-edit-events'
        events.mkdir(parents=True)
        stamp = lambda instant: datetime.fromtimestamp(instant, timezone.utc).isoformat()
        rows = [{'event': 'acquire', 'leaseId': 'd1' * 16, 'atUtc': stamp(start),
                 'targetPaths': [self.SOURCE]}]
        if release:
            rows.append({'event': 'release', 'leaseId': 'd1' * 16, 'atUtc': stamp(end),
                         'targetPaths': [self.SOURCE]})
        if codex:
            rows[0]['codexRuntime'] = rows[-1]['codexRuntime'] = {'threadHash': 't', 'images': {}}
        (events / ('d1' * 16 + '.jsonl')).write_text(
            ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def devin_receipts(self, start, end, files=None, done=True):
        stamp = lambda instant: datetime.fromtimestamp(instant, timezone.utc).isoformat()
        registry = self.root / 'tools/devin-sub/runs/run-1/sub-run.json'
        registry.parent.mkdir(parents=True, exist_ok=True)
        auto.refresh.save(registry, {'state': 'DONE' if done else 'RUNNING',
                                     'startedAt': stamp(start), 'endedAt': stamp(end)})
        result = self.root / 'data/agent-handoff/devin-sub/run-1/result.json'
        result.parent.mkdir(parents=True, exist_ok=True)
        auto.refresh.save(result, {'status': 'DONE' if done else 'PARTIAL',
                                   'changedFiles': files or [self.SOURCE]})
        self.enterContext(patch.object(auto, 'DEVIN_TOOLS', self.root / 'tools'))

    def devin_dispatch(self, start, end, files=None):
        stamp = lambda instant: datetime.fromtimestamp(instant, timezone.utc).isoformat()
        verdict = self.root / 'tools/devin-dispatch/runs/d-run/verdict.txt'
        verdict.parent.mkdir(parents=True, exist_ok=True)
        verdict.write_text('DONE task', encoding='utf-8')
        os.utime(verdict, (end, end))
        auto.refresh.save(verdict.parent / 'meta.json',
                          {'startedAt': stamp(start), 'admission': {'files': files or [self.SOURCE]}})
        self.enterContext(patch.object(auto, 'DEVIN_TOOLS', self.root / 'tools'))

    def test_devin_sub_receipt_without_exact_lease_and_bytes_is_ineligible(self):
        self.change()
        self.devin_lease(self.epoch + 10, self.epoch + 20)
        self.devin_receipts(self.epoch + 5, self.epoch + 30)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_dispatch_verdict_without_exact_lease_and_bytes_is_ineligible(self):
        self.change()
        self.devin_lease(self.epoch + 10, self.epoch + 20)
        self.devin_dispatch(self.epoch + 5, self.epoch + 30)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_open_receipt_and_unreleased_lease_stay_uncovered(self):
        self.change()
        self.devin_lease(self.epoch + 10, self.epoch + 20)
        self.devin_receipts(self.epoch + 5, self.epoch + 30, done=False)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        events = self.root / '__patch_drop__/source-edit-events/d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1.jsonl'
        events.write_text(events.read_text(encoding='utf-8').splitlines()[0] + '\n', encoding='utf-8')
        self.devin_receipts(self.epoch + 5, self.epoch + 30)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_devin_span_needs_run_window_and_scope(self):
        self.change()
        self.devin_lease(self.epoch + 10, self.epoch + 20)
        self.devin_receipts(self.epoch + 21, self.epoch + 30)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.devin_receipts(self.epoch + 5, self.epoch + 30, files=['scripts/other.py'])
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_codex_marked_lease_never_binds_devin_receipt(self):
        self.change()
        self.devin_lease(self.epoch + 10, self.epoch + 20, codex=True)
        self.devin_receipts(self.epoch + 5, self.epoch + 30)
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
        self.build.assert_not_called()

    def test_browser_verify_hook_gates_and_persists(self):
        self.change()
        self.completion()
        result = auto.tick(self.root, self.state, now=self.epoch + 50, browser_verify_flag=True)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['browserVerify']['verdict'], 'PASS')
        self.assertTrue(auto.refresh.read(self.state)['browserVerify'])
        self.change('second')
        self.completion()
        self.build.side_effect = None
        self.build.return_value = {'verdict': 'FAIL', 'classification': 'rollout-failed'}
        result = self.tick()
        self.assertEqual(result['status'], 'FAIL')
        self.assertNotEqual(auto.refresh.read(self.state)['baseline'][self.SOURCE],
                            auto.digests(auto.source_snapshot(self.root))[self.SOURCE])

    def test_two_sessions_hold_then_completed_ticket_deploys_once(self):
        self.change()
        source = self.root / 'main/java/App.java'
        source.parent.mkdir(parents=True)
        source.write_text('class App {}', encoding='utf-8')
        key = 'main/java/app.java'
        ticket = {'id': 'frontend-backend', 'state': 'pending', 'paths': [key, self.SOURCE],
                  'postimages': {key: auto.cycle.sha256_file(source),
                                 self.SOURCE: auto.cycle.sha256_file(self.source)},
                  'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                 'runId': 'fixture-run', 'taskId': None}}
        control = {'verifyQueue': [ticket], 'counts': {'verifyPending': 1},
                   'claims': [{'worker': 'second'}], 'portAuth': None}
        with patch.object(auto.coordinator, 'read_status', return_value=control):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_SOURCE_LEASE')
            self.build.assert_not_called()
            control['claims'] = []
            self.assertEqual(self.tick()['status'], 'PASS')
            self.assertEqual(self.build.call_args.args[3], ['frontend-backend'])
            control['verifyQueue'] = []
            control['counts']['verifyPending'] = 0
            self.assertEqual(self.tick()['status'], 'NO_CHANGE')
            self.build.assert_called_once()

    def test_unbound_ticket_and_tools_only_cannot_deploy(self):
        (self.root / 'tool.py').write_text('fixture', encoding='utf-8')
        control = {'verifyQueue': [{'id': 'unbound', 'state': 'pending'}],
                   'counts': {'verifyPending': 1}}
        with patch.object(auto.coordinator, 'read_status', return_value=control):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_TICKET_COMPLETION_EVIDENCE')
        self.build.assert_not_called()

    def test_antigravity_journal_requires_verified_closure_and_live_postimage(self):
        import work_journal
        self.change()
        task = 'agy-fixture-00000000'
        task_hash = auto.hashlib.sha256(task.encode()).hexdigest()
        path = self.root / 'data/agent-handoff/codex-autonomy' / task / 'journal.json'
        instant = datetime.fromtimestamp(self.epoch + 25, timezone.utc).isoformat()
        doc = {'agent': 'agy', 'status': 'closed', 'result': 'partial', 'endedAtUtc': instant}
        auto.refresh.save(path, doc)
        acquire = {'taskIdHash': task_hash, 'atUtc': instant}
        release = {'taskIdHash': task_hash, 'atUtc': instant, 'targetPaths': [self.SOURCE]}
        file = {'path': self.SOURCE, 'verificationStatus': 'PASS', 'postimageRecorded': True,
                'startTimeRecorded': True, 'recordedAtUtc': instant,
                'preimageSha256': self.before, 'postimageSha256': auto.cycle.sha256_file(self.source)}
        evidence = {'sourceCloseEvidence': {'status': 'PASS', 'files': [file]}}
        with patch.object(auto, 'released_leases', return_value=[(acquire, release)]), \
             patch.object(work_journal, 'handoff', return_value=evidence):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            doc['result'] = 'verified'
            auto.refresh.save(path, doc)
            self.change('different from verified postimage')
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            self.change()
            file['recordedAtUtc'] = datetime.fromtimestamp(self.epoch + 26, timezone.utc).isoformat()
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            file['recordedAtUtc'] = instant
            self.assertEqual(self.tick()['status'], 'PASS')
        self.build.assert_called_once()

    def test_accepted_devin_requires_its_own_closed_journal_and_current_bytes(self):
        import work_journal
        self.change()
        task = 'devin-fixture-00000000'
        task_hash = auto.hashlib.sha256(task.encode()).hexdigest()
        journal = self.root / 'data/agent-handoff/codex-autonomy' / task / 'journal.json'
        def stamp(seconds):
            return datetime.fromtimestamp(self.epoch + seconds, timezone.utc).isoformat()
        auto.refresh.save(journal, {'agent': 'devin', 'status': 'closed', 'result': 'verified',
                                    'endedAtUtc': stamp(28)})
        tools = self.root / 'tools'
        registry = tools / 'devin-sub' / 'runs' / task / 'sub-run.json'
        run = {'id': 'another-run', 'access': 'edit', 'state': 'DONE', 'accepted': True,
               'acceptanceStatus': 'PASS', 'startedAt': stamp(5), 'endedAt': stamp(30),
               'allowedPaths': [self.SOURCE]}
        acquire = {'taskIdHash': task_hash, 'atUtc': stamp(10)}
        release = {'taskIdHash': task_hash, 'atUtc': stamp(25), 'targetPaths': [self.SOURCE]}
        file = {'path': self.SOURCE, 'verificationStatus': 'PASS', 'postimageRecorded': True,
                'startTimeRecorded': True, 'recordedAtUtc': stamp(20),
                'preimageSha256': self.before, 'postimageSha256': auto.cycle.sha256_file(self.source)}
        evidence = {'sourceCloseEvidence': {'status': 'PASS', 'files': [file]}}
        with patch.object(auto, 'released_leases', return_value=[(acquire, release)]), \
             patch.object(auto, 'DEVIN_TOOLS', tools), \
             patch.object(work_journal, 'handoff', return_value=evidence):
            auto.refresh.save(registry, run)
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            auto.refresh.save(registry, {**run, 'id': task, 'allowedPaths': ['scripts/other.py']})
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            auto.refresh.save(registry, {**run, 'id': task})
            self.change('different from accepted bytes')
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_CODEX_COMPLETION')
            self.change()
            self.assertEqual(self.tick()['status'], 'PASS')
        self.build.assert_called_once()

    def test_unbound_ticket_is_not_consumed_with_completed_edit(self):
        self.change()
        self.completion()
        ticket = {'id': 'advisory', 'state': 'pending', 'paths': [self.SOURCE]}
        control = {'verifyQueue': [ticket], 'counts': {'verifyPending': 1},
                   'claims': [], 'portAuth': None}
        with patch.object(auto.coordinator, 'read_status', return_value=control):
            self.assertEqual(self.tick()['status'], 'PASS')
        self.assertEqual(self.build.call_args.args[3], [])

    def test_completed_bytes_survive_restart_and_expired_log_window(self):
        other = self.source.with_name('other.js')
        other.write_text('unverified', encoding='utf-8')
        self.change()
        self.completion()
        result = self.tick()
        self.assertEqual((result['status'], result['pendingFiles']), ('WAITING_FOR_CODEX_COMPLETION', 1))
        self.assertIn(self.SOURCE, auto.refresh.read(self.state)['completedImages'])
        self.leases.return_value = []
        self.turns.return_value = {}
        future = self.epoch + 4 * 24 * 3600
        self.assertEqual(auto.tick(self.root, self.state, now=future)['pendingFiles'], 1)
        self.change('new unverified replacement')
        self.assertEqual(auto.tick(self.root, self.state, now=future)['pendingFiles'], 2)
        self.assertEqual(auto.refresh.read(self.state)['completedImages'], {})
        self.build.assert_not_called()

    def test_failed_pin_does_not_starve_verified_edits_after_restart(self):
        self.change()
        self.completion()
        pin = {'phase': 'failed', 'task': 'old-pin', 'sha256': 'a' * 64,
               'reason': 'audited-candidate-evidence-invalid'}
        state = auto.refresh.read(self.state)
        auto.refresh.save(self.state, {**state, 'pinnedRelease': pin})

        self.writer.return_value = True
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_SOURCE_LEASE')
        self.assertIn(self.SOURCE, auto.refresh.read(self.state)['completedImages'])
        self.build.assert_not_called()

        self.writer.return_value = False
        self.turns.return_value = {}
        self.leases.return_value = []
        future = self.epoch + 4 * 24 * 3600
        self.assertEqual(auto.tick(self.root, self.state, future)['status'], 'PASS')
        self.assertEqual(auto.tick(self.root, self.state, future + 60)['status'], 'NO_CHANGE')
        self.assertEqual(auto.refresh.read(self.state)['pinnedRelease'], pin)
        self.build.assert_called_once()

    def test_waiting_pin_retains_ordinary_completion_without_deploying_it(self):
        self.change()
        self.completion()
        pin = {'phase': 'queued', 'task': 'pinned', 'sha256': 'a' * 64,
               'notBeforeEpoch': self.epoch + 1000}
        state = auto.refresh.read(self.state)
        auto.refresh.save(self.state, {**state, 'pinnedRelease': pin})
        self.assertEqual(self.tick()['status'], 'PINNED_NOT_BEFORE')
        state = auto.refresh.read(self.state)
        self.assertIn(self.SOURCE, state['completedImages'])
        self.build.assert_not_called()

        state['pinnedRelease'].update(phase='failed', reason='audited-candidate-evidence-invalid')
        auto.refresh.save(self.state, state)
        self.leases.return_value = []
        self.turns.return_value = {}
        self.assertEqual(auto.tick(self.root, self.state, self.epoch + 4 * 24 * 3600)['status'], 'PASS')
        self.build.assert_called_once()


    def selective_fixture(self):
        paths = ['main/resources/static/css/chat-alpha.css', 'main/resources/static/css/chat-beta.css']
        state = auto.refresh.read(self.state)
        for name in paths:
            source = self.root / name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('.old {}', encoding='utf-8')
        state['baseline'] = auto.digests(auto.source_snapshot(self.root))
        for name in paths:
            (self.root / name).write_text('.new {}', encoding='utf-8')
        current = auto.digests(auto.source_snapshot(self.root))
        state['completedImages'] = {name: [state['baseline'][name], current[name]] for name in paths}
        auto.refresh.save(self.state, state)
        self.change('unrelated unverified JavaScript')
        self.build.side_effect = None
        self.build.return_value = {'verdict': 'PASS', 'receiptPath': 'exact-receipt'}
        self.enterContext(patch('chat_static_release.incumbent', return_value=('c' * 64, self.jar)))
        return paths, current

    def test_only_exact_completed_css_ticket_survives_unfinished_engine(self):
        paths, current = self.selective_fixture()
        with ZipFile(self.jar, 'a') as archive:
            archive.writestr('BOOT-INF/classes/static/css/chat-alpha.css', b'.serving {}')
        state = auto.refresh.read(self.state)
        state['completedImages'] = {}
        auto.refresh.save(self.state, state)
        one = {'id': 'style', 'state': 'pending', 'postimages': {paths[0]: current[paths[0]]},
               'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                              'runId': 'fixture-run', 'taskId': None}}
        pair = {**one, 'id': 'joint', 'postimages': {name: current[name] for name in paths}}
        control = {'claims': [{'paths': ['main/java/Engine.java']}], 'portAuth': None,
                   'verifyQueue': [pair], 'counts': {'verifyPending': 1}}
        with patch.object(auto.coordinator, 'read_status', return_value=control):
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_SOURCE_LEASE')
            self.build.assert_not_called()
            control['verifyQueue'].append(one)
            self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.args[3], ['style'])
        self.assertEqual(self.build.call_args.kwargs['static_overlay']['path'], paths[0])
        self.assertEqual(self.build.call_args.kwargs['static_overlay']['before'], auto.static.sha(b'.serving {}'))

    def test_sole_style_prefers_scoped_cycle_and_never_falls_through_after_failure(self):
        paths, _ = self.selective_fixture()
        self.change('before')
        (self.root / paths[1]).write_bytes(b'.old {}')
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.kwargs['static_overlay']['path'], paths[0])
        failure = {'verdict': 'FAIL', 'classification': 'candidate-failed'}
        with patch.object(auto, 'interrupted_attempt', return_value=(None, failure)):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_FAIL')
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.build.assert_called_once()

    def paired_fixture(self):
        paths, _ = self.selective_fixture()
        style, other = paths
        intro = auto.static.INTRO
        html = self.root / intro
        html.parent.mkdir(parents=True)
        before = b'<details class="rag-intro__details"><summary>Old</summary></details>'
        after = before.replace(b'Old', b'New')
        html.write_bytes(after)
        with ZipFile(self.jar, 'a') as archive:
            entry = 'BOOT-INF/classes/' + style.removeprefix('main/resources/')
            archive.writestr(entry, b'.old {}')
            archive.writestr(auto.static.TEMPLATE, before)
        state = auto.refresh.read(self.state)
        state['baseline'][intro] = auto.static.sha(before)
        (self.root / other).write_bytes(b'.old {}')
        self.change('before')
        current = auto.digests(auto.source_snapshot(self.root))
        images = {name: current[name] for name in (style, intro)}
        state['completedImages'] = {name: [state['baseline'][name], sha] for name, sha in images.items()}
        auto.refresh.save(self.state, state)
        ticket = {'id': 'paired-design', 'state': 'pending', 'paths': sorted(images), 'postimages': images,
                  'completion': {'claimGeneration': 1, 'claimAcquiredAt': '2026-12-02T12:00:00+00:00',
                                 'runId': 'fixture-run', 'taskId': None}}
        control = {'claims': [], 'portAuth': None, 'verifyQueue': [ticket], 'counts': {'verifyPending': 1}}
        self.enterContext(patch.object(auto.coordinator, 'read_status', return_value=control))
        return style, html, ticket, control

    def test_exact_paired_ticket_selects_and_fences_both_paths(self):
        style, html, ticket, _ = self.paired_fixture()
        self.change('unrelated unverified JavaScript')
        images = ticket['postimages']
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        pending = auto.refresh.read(self.state)['pendingAttempt']
        self.assertEqual(pending['snapshot'], images)
        self.assertEqual(pending['sourceSha256'], auto.snapshot_digest(images))
        self.assertEqual(self.build.call_args.args[3], [ticket['id']])
        self.assertEqual(auto.static.postimages(self.build.call_args.kwargs['static_overlay']), images)
        self.assertEqual(self.writer.call_args.args[1], set(images))

        newer = b'newer verified walkthrough'
        html.write_bytes(newer)
        self.leases.return_value = [(self.THREAD, self.epoch + 12, self.epoch + 18,
                                    {auto.static.INTRO: images[auto.static.INTRO]},
                                    {auto.static.INTRO: auto.static.sha(newer)})]
        self.turns.return_value = {self.THREAD: [(self.epoch + 10, self.epoch + 20)]}
        with patch.object(auto, 'interrupted_attempt', return_value=(None, {'verdict': 'PASS'})):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_PASS')
        saved = auto.refresh.read(self.state)
        self.assertEqual({name: saved['baseline'][name] for name in images}, images)
        self.assertEqual(saved['completedImages'][auto.static.INTRO],
                         [images[auto.static.INTRO], auto.static.sha(newer)])
        self.assertNotIn(style, saved['completedImages'])
        self.assertEqual(saved['baseline'][self.SOURCE], self.before)

    def test_stale_paired_ticket_cannot_use_split_journal_evidence(self):
        style, _, ticket, _ = self.paired_fixture()
        style_sha = ticket['postimages'][style]
        for broken in ({style: style_sha, auto.static.INTRO: 'b' * 64}, {style: style_sha}):
            with self.subTest(paths=sorted(broken)):
                ticket['postimages'] = broken
                self.assertEqual(self.tick()['status'], 'WAITING_FOR_DESIGN_EVIDENCE')
        self.build.assert_not_called()

    def test_stale_pair_cannot_release_its_current_css_via_overlapping_solo_ticket(self):
        style, _, ticket, control = self.paired_fixture()
        ticket['postimages'] = {**ticket['postimages'], auto.static.INTRO: 'b' * 64}
        control['verifyQueue'].append({**ticket, 'id': 'solo-overlap', 'paths': [style],
                                       'postimages': {style: ticket['postimages'][style]}})
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_DESIGN_EVIDENCE')
        self.build.assert_not_called()

    def test_overlapping_scoped_ticket_ids_do_not_fall_through(self):
        style, _, ticket, control = self.paired_fixture()
        control['verifyQueue'].append({**ticket, 'id': 'solo-overlap', 'paths': [style],
                                       'postimages': {style: ticket['postimages'][style]}})
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_DESIGN_EVIDENCE')
        self.build.assert_not_called()

    def test_paired_crash_retries_same_ticket_once_and_holds_failed_snapshot(self):
        _, _, ticket, control = self.paired_fixture()
        self.build.side_effect = RuntimeError('fixture worker interrupted')
        with self.assertRaisesRegex(RuntimeError, 'fixture worker interrupted'):
            self.tick()
        initial = auto.refresh.read(self.state)['pendingAttempt']
        self.build.side_effect = None
        with patch.object(auto, 'main_port_available', return_value=True):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
            retry = auto.refresh.read(self.state)['pendingAttempt']
            self.assertNotEqual(initial['id'], retry['id'])
            self.assertEqual(initial['snapshot'], retry['snapshot'])
            self.assertEqual(self.build.call_args.args[3], [ticket['id']])
            self.assertEqual(self.tick()['status'], 'SELECTIVE_FAIL')
        self.assertEqual(self.tick()['status'], 'FAILED_SNAPSHOT')
        self.assertEqual(self.build.call_count, 2)
        control['verifyQueue'].clear()
        self.assertEqual(self.tick()['status'], 'WAITING_FOR_DESIGN_EVIDENCE')
        self.assertEqual(self.build.call_count, 2)

    def test_paired_crash_cannot_replay_using_successor_ticket_id(self):
        _, _, ticket, _ = self.paired_fixture()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        ticket['id'] = 'successor'
        with patch.object(auto, 'interrupted_attempt', return_value=(None, None)):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_DEFERRED')
        self.build.assert_called_once()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.args[3], ['successor'])

    def test_recovered_paired_commit_holds_only_the_exact_unresolved_ticket(self):
        style, html, ticket, control = self.paired_fixture()
        self.build.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.build.side_effect = None
        pending = auto.refresh.read(self.state)['pendingAttempt']
        proof_path = self.root / 'var/chat-browser-verify/pair.json'
        images = ticket['postimages']
        auto.refresh.save(proof_path, {'verdict': 'PASS', 'heartbeat': {'match': True},
            'dom': {'introSha256': images[auto.static.INTRO]}, 'freshness': {'probed': [
                {'path': '/css/' + Path(style).name, 'httpStatus': 200, 'result': 'FRESH',
                 'sha256': images[style], 'expected': images[style]}]}})
        jar_sha, build_id, started = 'd' * 64, 'paired-build', '2026-11-27T00:00:00+00:00'
        browser = {'verdict': 'PASS', 'jarSha256': jar_sha, 'buildId': build_id, 'report': str(proof_path)}
        cycle_dir = self.root / 'var/chat-vibe-refresh/cycles' / pending['id']
        auto.refresh.save(cycle_dir / 'build.json', {'packagedDigestsSha256': pending['sourceSha256'],
            'sha256': jar_sha, 'startedAt': started, 'buildId': build_id, 'staticOverlay': pending['staticOverlay']})
        runtime = self.root / 'run/g2-runtime'
        release = 'boot-' + jar_sha[:20]
        auto.refresh.save(runtime / 'current.json', {'release': str(runtime / release), 'id': release,
            'vibeBuildStartedAt': started, 'promotionProof': {'browserVerify': browser}})
        with patch.object(auto, 'runtime_status', return_value={'main': {
                'alive': True, 'ready': True, 'release': release}}):
            recovered = self.tick()
            self.assertEqual(recovered['status'], 'SELECTIVE_PASS')
            self.assertTrue(recovered['recoveredRuntimeCommit'])
            self.assertEqual(self.tick()['status'], 'WAITING_FOR_STATIC_TICKET_RESOLUTION')
        self.build.assert_called_once()
        self.assertEqual(ticket['state'], 'pending')

        generic = {**ticket, 'id': 'generic', 'paths': [self.SOURCE], 'postimages': {self.SOURCE: self.before}}
        control['verifyQueue'].append(generic)
        control['counts']['verifyPending'] = 2
        self.assertEqual(self.tick()['status'], 'PASS')
        self.assertEqual(self.build.call_args.args[3], ['generic'])
        generic['state'] = 'verified'

        (self.root / style).write_bytes(b'.successor {}')
        html.write_bytes(html.read_bytes().replace(b'New', b'Successor'))
        successor = {**ticket, 'id': 'fresh-pair', 'postimages': {
            style: auto.static.digest(self.root / style), auto.static.INTRO: auto.static.digest(html)}}
        control['verifyQueue'].append(successor)
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.args[3], ['fresh-pair'])

    def test_raced_ticket_does_not_poison_successive_completed_pair(self):
        _, html, ticket, control = self.paired_fixture()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        failure = {'verdict': 'FAIL', 'classification': 'design-ticket-changed'}
        with patch.object(auto, 'interrupted_attempt', return_value=(None, failure)):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_DEFERRED')
        html.write_bytes(html.read_bytes().replace(b'New', b'Successor'))
        successor = {**ticket, 'id': 'new-design', 'postimages': {
            **ticket['postimages'], auto.static.INTRO: auto.static.digest(html)}}
        control['verifyQueue'].append(successor)
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.args[3], [successor['id']])
        pending = auto.refresh.read(self.state)['pendingAttempt']
        self.assertEqual(pending['snapshot'], successor['postimages'])

    def test_external_static_pass_advances_entire_proven_pair_and_preserves_drift(self):
        paths, current = self.selective_fixture()
        saved = auto.refresh.read(self.state)
        style = paths[0]
        intro = 'main/resources/templates/chat-ui.html'
        html = self.root/intro
        html.parent.mkdir(parents=True, exist_ok=True)
        html.write_bytes(b'template')
        images = {style: current[style], intro: auto.static.digest(html)}
        intent = dict(path=style, before=saved['baseline'][style], after=current[style],
                      baseJarSha256='c'*64, introSha256=images[intro])
        receipt = self.root/'var/chat-vibe-refresh/cycles/design/receipt.json'
        auto.refresh.save(receipt, {'verdict': 'PASS', 'mode': 'full', 'target': 'main',
            'schema': auto.cycle.SCHEMA, 'cycleId': 'design', 'staticOverlay': intent,
            'build': {'packagedDigestsSha256': auto.snapshot_digest(images), 'staticOverlay': intent}})
        with patch.object(auto, 'verified_attempt', return_value=True) as check:
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
            self.assertEqual(check.call_args.args[2]['snapshot'], images)
        self.build.assert_not_called()
        latest = auto.refresh.read(self.state)
        for name, sha in images.items():
            self.assertEqual(latest['baseline'][name], sha)
        self.assertEqual(latest['baseline'][paths[1]], saved['baseline'][paths[1]])
        self.assertEqual(latest['baseline'][self.SOURCE], self.before)

        # A second edit arrived between production commit and the worker's first observation.
        auto.refresh.save(self.state, saved)
        html.write_bytes(b'newer-unreleased-template')
        with patch.object(auto, 'verified_attempt', return_value=True):
            self.assertEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')
            latest = auto.refresh.read(self.state)
            self.assertEqual(latest['baseline'][style], current[style])
            self.assertEqual(latest['baseline'].get(intro), images[intro])
            self.assertNotEqual(latest['baseline'][intro], auto.static.digest(html))
            self.assertNotEqual(self.tick()['status'], 'SYNCHRONIZED_FROM_CYCLE')

    def test_expired_lease_does_not_poison_a_verified_snapshot(self):
        paths, _ = self.selective_fixture()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        intent = auto.refresh.read(self.state)['pendingAttempt']['staticOverlay']
        failure = {'verdict': 'FAIL', 'classification': 'expired-source-lease'}
        with patch.object(auto, 'interrupted_attempt', return_value=(None, failure)):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_DEFERRED')
        state = auto.refresh.read(self.state)
        state['staticFailures'] = {paths[0]: {'intent': intent, 'reason': 'expired-source-lease'}}
        auto.refresh.save(self.state, state)
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.kwargs['static_overlay'], intent)

    def test_selective_promotion_adopts_only_the_verified_path_after_worker_restart(self):
        paths, current = self.selective_fixture()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        pending = auto.refresh.read(self.state)['pendingAttempt']
        self.assertEqual(pending['snapshot'], {paths[0]: current[paths[0]]})
        self.assertEqual(self.build.call_args.kwargs['static_overlay'], pending['staticOverlay'])
        with patch.object(auto, 'interrupted_attempt', return_value=(None, {'verdict': 'PASS'})):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_PASS')
        saved = auto.refresh.read(self.state)
        self.assertEqual(saved['baseline'][paths[0]], current[paths[0]])
        self.assertNotEqual(saved['baseline'][paths[1]], current[paths[1]])
        self.assertIn(paths[1], saved['completedImages'])
        self.assertEqual(saved['baseline'][self.SOURCE], self.before)

    def test_failed_selective_intent_does_not_starve_next_verified_path(self):
        paths, _ = self.selective_fixture()
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        fail = {'verdict': 'FAIL', 'classification': 'static-overlay-incumbent-member-mismatch'}
        with patch.object(auto, 'interrupted_attempt', return_value=(None, fail)):
            self.assertEqual(self.tick()['status'], 'SELECTIVE_FAIL')
        self.assertEqual(self.tick()['status'], 'SELECTIVE_CYCLE_FINISHED')
        self.assertEqual(self.build.call_args.kwargs['static_overlay']['path'], paths[1])


class PinnedReleaseTest(unittest.TestCase):
    LEASE = 'a' * 32
    JAR = 'b' * 64
    INCUMBENT = 'c' * 64
    MANIFEST = 'd' * 64

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.root / 'state.json'
        auto.refresh.save(self.state, {'target': 'main', 'pendingAttempt': None})
        self.pin = auto.queue_audited(
            self.state, 'fixture-candidate', self.JAR, self.MANIFEST, self.INCUMBENT,
            '2026-11-29T17:54:00+09:00', 'chatgpt-oauth:gpt-6.2-sol', [self.LEASE])
        self.ready = self.pin['notBeforeEpoch']
        self.preflight = self.enterContext(patch.object(auto, 'pinned_preflight', return_value=None))
        self.reclaim = auto.reclaim_for_rollout
        self.recover = self.enterContext(patch.object(auto, 'reclaim_for_rollout', return_value=[]))
        self.run = self.enterContext(patch.object(auto.cycle, 'run_cycle'))

    def test_gate_preserves_candidate_until_clock_and_known_leases_are_clear(self):
        self.assertEqual(auto.tick(self.root, self.state, self.ready - 1)['status'], 'PINNED_NOT_BEFORE')
        self.recover.assert_not_called()
        self.recover.return_value = [self.LEASE]
        self.assertEqual(auto.tick(self.root, self.state, self.ready)['status'], 'PINNED_WAITING_FOR_LEASES')
        self.run.assert_not_called()

    def test_interruption_waits_for_exact_result_and_never_replays(self):
        self.run.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            auto.tick(self.root, self.state, self.ready)
        cfg = self.run.call_args.args[0]
        self.assertEqual(cfg['expected_jar_sha256'], self.JAR)
        self.assertEqual(cfg['expected_incumbent_sha256'], self.INCUMBENT)
        self.assertEqual(cfg['expected_manifest_sha256'], self.MANIFEST)
        self.assertEqual(auto.tick(self.root, self.state, self.ready + 60)['status'], 'PINNED_WAITING_FOR_RECEIPT')
        self.run.assert_called_once()

    def test_retry_only_conclusively_pre_rollout_contention(self):
        def contention(cfg):
            auto.refresh.save(cfg['cycle_dir'] / 'receipt.json', {
                'schema': auto.cycle.SCHEMA, 'cycleId': cfg['cycle_id'], 'target': 'main', 'verdict': 'FAIL',
                'classification': 'active-writer',
                'steps': [{'name': 'writer-check', 'status': 'FAIL', 'reason': 'active-writer'}]})
        self.run.side_effect = contention
        response = auto.tick(self.root, self.state, self.ready)
        self.assertEqual(response['status'], 'PINNED_WAITING_FOR_LEASES')
        self.assertEqual(auto.refresh.read(self.state)['pinnedRelease']['phase'], 'queued')

    def test_manual_stop_during_pinned_cycle_keeps_intent_queued(self):
        def held(cfg):
            auto.refresh.save(self.root / 'var/rag-launcher/manual-stop.json', {'active': True})
            auto.refresh.save(cfg['cycle_dir'] / 'receipt.json', {
                'schema': auto.cycle.SCHEMA, 'cycleId': cfg['cycle_id'], 'target': 'main', 'verdict': 'FAIL',
                'classification': 'manual-stop-active', 'rollout': None,
                'steps': [{'name': 'rollout', 'status': 'FAIL', 'reason': 'manual-stop-active'}]})
        self.run.side_effect = held
        self.assertEqual(auto.tick(self.root, self.state, self.ready)['status'], 'WAITING_FOR_MANUAL_START')
        self.assertEqual(auto.refresh.read(self.state)['pinnedRelease']['phase'], 'queued')
        self.assertEqual(auto.tick(self.root, self.state, self.ready + 60)['status'], 'WAITING_FOR_MANUAL_START')
        self.run.assert_called_once()

    def test_bad_preflight_never_reclaims_or_deploys(self):
        self.preflight.return_value = 'unexpected-incumbent-archive'
        self.assertEqual(auto.tick(self.root, self.state, self.ready)['status'], 'PINNED_FAILED')
        self.recover.assert_not_called()
        self.run.assert_not_called()

    def test_pinned_ticket_requires_exact_resolution_receipt(self):
        def committed(cfg):
            self.assertEqual(cfg['tickets'], ['selected'])
            self.assertEqual(cfg['expected_manifest_sha256'], self.MANIFEST)
            auto.refresh.save(cfg['cycle_dir'] / 'receipt.json', {
                'schema': auto.cycle.SCHEMA, 'cycleId': cfg['cycle_id'], 'target': 'main', 'verdict': 'PASS',
                'browser': {'verdict': 'PASS', 'jarSha256': self.JAR, 'buildId': 'pinned-build'},
                'build': {'sha256': self.JAR, 'buildId': 'pinned-build', 'handoff': 'fixture-candidate'},
                'verifyQueueResolved': {'verdict': 'verified', 'resolvedIds': [resolved]},
                'rollout': {'release': 'boot-' + self.JAR[:20], 'artifactMatch': 'same-jar'}})
        self.run.side_effect = committed
        for resolved, expected in [('other', 'PINNED_FAILED'), ('selected', 'PINNED_PROMOTED')]:
            auto.disarm_audited(self.state, 'fixture-candidate')
            args = (self.state, 'fixture-candidate', self.JAR, self.MANIFEST, self.INCUMBENT,
                    '2026-11-29T17:54:00+09:00', 'chatgpt-oauth:gpt-6.2-sol', [self.LEASE])
            with self.assertRaises(ValueError):
                auto.queue_audited(*args, ticket='../invalid')
            auto.queue_audited(*args, ticket='selected')
            self.assertEqual(auto.tick(self.root, self.state, self.ready)['status'], expected)

    def test_exact_rollout_starts_browser_on_next_tick_only_once(self):
        def committed(cfg):
            auto.refresh.save(cfg['cycle_dir'] / 'receipt.json', {
                'schema': auto.cycle.SCHEMA, 'cycleId': cfg['cycle_id'], 'target': 'main', 'verdict': 'PASS',
                'browser': {'verdict': 'PASS', 'jarSha256': self.JAR, 'buildId': 'pinned-build'},
                'build': {'sha256': self.JAR, 'buildId': 'pinned-build', 'handoff': 'fixture-candidate'},
                'rollout': {'release': 'boot-' + self.JAR[:20], 'artifactMatch': 'same-jar'}})
        self.run.side_effect = committed
        self.assertEqual(auto.tick(self.root, self.state, self.ready)['status'], 'PINNED_PROMOTED')
        with patch.object(auto, 'pinned_regression', side_effect=KeyboardInterrupt) as browser:
            with self.assertRaises(KeyboardInterrupt):
                auto.tick(self.root, self.state, self.ready + 60)
            self.assertEqual(auto.tick(self.root, self.state, self.ready + 120)['status'],
                             'PINNED_WAITING_FOR_BROWSER_RECEIPT')
            browser.assert_called_once()
        self.run.assert_called_once()

    def test_exact_reclaim_excludes_off_list_even_when_stale(self):
        first = {'leaseId': self.LEASE, 'ownerState': 'unknown'}
        second = {'leaseId': 'd' * 32, 'ownerState': 'dead'}
        report = {'sessionStatusObserved': True, 'overlappingLeases': [first, second]}
        with patch.object(auto.lease_flow, 'scan_report', return_value=report), \
             patch.object(auto.lease_flow, 'reclaim_leases', return_value=([first], [])) as native:
            self.assertEqual(self.reclaim(self.root, [self.LEASE]), [])
            self.assertEqual(native.call_args.args[-1], [first])


class TurnEvidenceTest(unittest.TestCase):
    def test_dev_waits_for_complete_line_and_isolates_decoder_exhaustion(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            log = root / 'fixture.jsonl'
            turn = '00000001-1111-1111-1111-111111111111'
            meta = {'turn_id': turn, 'root_turn_id': turn}
            start = json.dumps(self.event('task_started', meta, 100))
            context = json.dumps({'type': 'turn_context', 'payload': {**meta, 'cwd': str(root)}})
            end = json.dumps(self.event('task_complete', meta, 120))
            malformed = '[' * 1500 + '"turn_context"' + ']' * 1500
            prefix = start + '\n' + context + '\n' + ' ' * 600 + '\n'
            with patch.object(auto, 'TAIL_BYTES', len(end) + 16):
                for bad in ('', malformed + '\n'):
                    with self.subTest(malformed=bool(bad)):
                        log.write_bytes((bad + prefix + end).encode())
                        self.assertEqual(auto.turns_in_file(log, root, 90, recover_start=True), [])
                        with log.open('ab') as stream:
                            stream.write(b'\n')
                        self.assertEqual(auto.turns_in_file(log, root, 90, recover_start=True), [(100, 120)])
                with patch.object(auto, 'MAX_TURN_LINE_BYTES', 512):
                    self.assertEqual(auto.turns_in_file(log, root, 90, recover_start=True), [])

    def test_dev_recovers_only_recent_root_completions_across_tail(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / 'sessions/2026/12/12'
            folder.mkdir(parents=True)
            thread = '11111111-2222-3333-4444-555555555555'
            owner = auto.hashlib.sha256(thread.encode()).hexdigest()
            log = folder / f'rollout-fixture-{thread}.jsonl'
            now = int(time.time())
            names = {i: f'main/java/C{i}.java' for i in range(9)}
            turns = [f'{i:08d}-1111-1111-1111-111111111111' for i in names]

            def row(i, kind, at=0):
                meta = {'turn_id': turns[i], 'root_turn_id': turns[0] if i == 4 else turns[i]}
                event = self.event(kind, meta, now + at)
                if kind == 'turn_context':
                    event = {'type': kind, 'payload': {**meta, 'cwd': str(root / 'other' if i == 3 else root)}}
                return json.dumps(event) + '\n'

            prefix = ''.join(row(i, 'task_started', -120 + 10 * i) + row(i, 'turn_context') for i in names)
            prefix += row(1, 'turn_aborted', -104) + row(5, 'task_complete', -64)
            # The tail begins inside the last context. Two valid turns share one scan.
            tail = row(2, 'turn_aborted', -95) + ''.join(
                row(i, 'task_complete', -113 + 10 * i) for i in (0, 1, 2, 3, 4, 7, 8))
            log.write_bytes((prefix + tail + row(6, 'task_complete', -53)[:-20]).encode())
            length = log.stat().st_size - len(prefix.encode()) + 16
            current = {name: 'new' for name in names.values()}
            # Disjoint time intervals bind each released lease to one root turn.
            spans = [(owner, now - 118 + 10 * i, now - 116 + 10 * i,
                      {name.lower(): 'old'}, {name.lower(): 'stale' if i == 7 else 'new'})
                     for i, name in names.items()]
            with patch.object(auto, 'SESSIONS', root / 'sessions'), patch.object(auto, 'TAIL_BYTES', length), \
                 patch.object(auto, 'lease_images', return_value=spans):
                def check(target, cutoff=now - 150):
                    return auto.verified_source_changes(root, set(current), current, cutoff, now, target)
                with patch.object(auto, 'turn_lines', wraps=auto.turn_lines) as scan:
                    self.assertEqual(check('dev'), {names[0], names[8]})
                    self.assertEqual(scan.call_count, 2)
                self.assertEqual(check('main'), set())
                self.assertEqual(check('dev', now - 3), set())
                self.assertEqual(auto.turns_in_file(log, root, now - 150, exact_turn=turns[0]), [])
                with patch.object(auto, 'TURN_LOOKBACK_BYTES', length + 20):
                    self.assertEqual(check('dev'), set())
                log.write_bytes((prefix + row(0, 'turn_aborted', -114) + tail).encode())
                self.assertEqual(check('dev'), {names[8]})

    def test_lease_blocker_summary_counts_overlap_classes_without_owner_or_path_leak(self):
        future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        rows = [
            {'status': 'active', 'ownerState': 'unknown', 'ownerProcessId': 0,
             'heartbeatState': 'valid', 'expiresAtUtc': future,
             'targetPaths': ['main/java/com/example/FactVerifierService.java'], 'leaseId': 'live-heartbeat'},
            {'status': 'active', 'ownerState': 'unknown', 'ownerProcessId': 0,
             'heartbeatState': 'absent', 'targetPaths': ['src/test/java/FooTest.java'],
             'leaseId': 'active-unknown'},
            {'status': 'active', 'ownerState': 'alive', 'ownerProcessId': 123,
             'heartbeatState': 'absent', 'targetPaths': ['main/resources/static/css/chat-main.css'],
             'leaseId': 'live-owner'},
            {'status': 'expired', 'ownerState': 'dead', 'ownerProcessId': 0,
             'heartbeatState': 'absent', 'targetPaths': ['build.gradle.kts'], 'leaseId': 'dead-id'},
        ]
        summary = {}
        with patch.object(auto, 'source_lease_status', return_value=rows), \
             patch.object(auto, 'reclaim_for_rollout') as run:
            self.assertTrue(auto.lease_blocks(Path.cwd(), set(), recover=True, summary=summary))
        run.assert_called_once_with(Path.cwd(), ['dead-id'], require_dead=True)
        self.assertEqual(summary['overlappingLeases'], 4)
        self.assertEqual(summary['overlappingTargetClasses'],
                         {'applicationSource': 2, 'buildInput': 1, 'testSource': 1})
        self.assertEqual(summary['counts'], {'dead': 1, 'unknown': 2, 'liveHeartbeat': 1})
        encoded = json.dumps(summary)
        for sensitive in ('FactVerifierService', 'FooTest', 'chat-main.css', 'live-heartbeat', 'dead-id'):
            self.assertNotIn(sensitive, encoded)

    def test_automatic_recovery_offers_only_proven_old_unbound_expiry_to_native_registry(self):
        old = datetime.fromtimestamp(time.time() - auto.lease_flow.DEFAULT_STALE_GRACE_SECONDS - 120,
                                     timezone.utc).isoformat()
        lease = {'status': 'expired', 'ownerState': 'unknown', 'ownerProcessId': 0,
                 'targetPaths': ['main/java'], 'leaseId': 'old-unbound', 'expiresAtUtc': old}
        active = {**lease, 'status': 'active', 'leaseId': 'active-session'}
        with patch.object(auto, 'source_lease_status', side_effect=[[lease, active], [active]]), \
             patch.object(auto, 'reclaim_for_rollout') as run:
            self.assertTrue(auto.lease_blocks(Path.cwd(), set(), recover=True))
            run.assert_called_once_with(Path.cwd(), ['old-unbound'])

    def test_recovery_rechecks_native_status_and_preserves_live_or_unknown_writer(self):
        expired = {'status': 'expired', 'ownerState': 'dead', 'targetPaths': ['main/java'], 'leaseId': 'dead-id'}
        live = {'status': 'expired', 'ownerState': 'alive', 'targetPaths': ['main/java']}
        unknown = {'status': 'corrupt', 'ownerState': 'unknown', 'targetPaths': []}
        docs = {'status': 'active', 'ownerState': 'alive', 'targetPaths': ['docs/guide.md']}
        lease_blocks = auto.lease_blocks
        with patch.object(auto, 'source_lease_status', side_effect=[[expired, docs], [docs]]), \
             patch.object(auto, 'reclaim_for_rollout') as run:
            self.assertFalse(lease_blocks(Path.cwd(), set(), recover=True))
            run.assert_called_once_with(Path.cwd(), ['dead-id'], require_dead=True)
        with patch.object(auto, 'source_lease_status', return_value=[live, unknown, docs]), \
             patch.object(auto, 'reclaim_for_rollout') as run:
            self.assertTrue(lease_blocks(Path.cwd(), set(), recover=True))
            run.assert_not_called()

    @staticmethod
    def event(kind, meta, epoch):
        return {'type': 'event_msg', 'timestamp': datetime.fromtimestamp(epoch, timezone.utc).isoformat(),
                'payload': {**meta, 'type': kind}}

    def test_receipt_timestamp_variants_parse(self):
        expected = datetime(2026, 11, 25, 18, 0, 0, tzinfo=timezone(timedelta(hours=9))).timestamp()
        self.assertEqual(auto.epoch('2026-11-25 18:00:00 KST'), expected)
        self.assertIsNone(auto.epoch(''))
        self.assertIsNone(auto.epoch(None))

    def test_ancestor_lease_can_own_packaged_inputs(self):
        self.assertTrue(auto.packaged_path('main'))
        self.assertTrue(auto.packaged_path('gradle'))
        self.assertFalse(auto.packaged_path('src/test'))

    def test_only_exact_root_completed_turn_is_accepted(self):
        root = Path.cwd().resolve()
        with TemporaryDirectory() as temp:
            epoch = int(time.time())
            session_file = Path(temp) / 'rollout-test.jsonl'
            rows = []
            for index, (cwd, status, child) in enumerate((
                (root, 'task_complete', False),
                (root, 'turn_aborted', False),
                (root / 'other', 'task_complete', False),
                (root, 'task_complete', True),
            )):
                turn = f'{index + 1:08d}-1111-1111-1111-111111111111'
                meta = {'turn_id': turn, 'root_turn_id': 'unrelated' if child else turn}
                rows.append(self.event('task_started', meta, epoch - 20 + index))
                rows.append({'type': 'turn_context', 'payload': {**meta, 'cwd': str(cwd)}})
                rows.append(self.event(status, meta, epoch - 10 + index))
            session_file.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
            self.assertEqual(auto.turns_in_file(session_file, root, epoch - 40), [(epoch - 20, epoch - 10)])

    def test_powershell_lease_receipt_binds_exact_session_and_source_bytes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            patchdrop = root / '__patch_drop__'
            source = root / AutoRefreshTest.SOURCE
            source.parent.mkdir(parents=True)
            source.write_text('old', encoding='utf-8')
            state = root / 'state.json'
            start = int(time.time()) - 3
            auto.initialize(root, state, 'dev', start)
            script = root / 'fixture.ps1'
            script.write_text(
                "param($Contract, $PatchDrop, $Target)\n"
                "$ErrorActionPreference='Stop'\n"
                ". $Contract\n"
                "$lease=[pscustomobject]@{leaseId='0123456789abcdef0123456789abcdef';ownerId='fixture'}\n"
                "Write-AwxLeaseEvent -PatchDropDir $PatchDrop -Event acquire -Lease $lease -TargetPaths @($Target)\n"
                "[IO.File]::WriteAllText((Join-Path (Split-Path -Parent $PatchDrop) $Target), 'new')\n"
                "Write-AwxLeaseEvent -PatchDropDir $PatchDrop -Event release -Lease $lease -TargetPaths @($Target)\n",
                encoding='utf-8',
            )
            thread = '11111111-2222-3333-4444-555555555555'
            turn = '11111111-2222-3333-4444-666666666666'
            contract = auto.refresh.ROOT / '__patch_drop__/source_edit_lease_contract.ps1'
            subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script),
                            str(contract), str(patchdrop), AutoRefreshTest.SOURCE],
                           env={**os.environ, 'CODEX_THREAD_ID': thread}, capture_output=True, check=True)
            end = time.time()
            current = auto.digests(auto.source_snapshot(root))
            targets = {AutoRefreshTest.SOURCE}
            date_dir = root / 'sessions' / '2024/01/02'
            date_dir.mkdir(parents=True)
            logfile = date_dir / ('rollout-fixture-' + thread + '.jsonl')
            meta = {'turn_id': turn, 'root_turn_id': turn}
            rows = [
                self.event('task_started', meta, start),
                {'type': 'turn_context', 'payload': {**meta, 'cwd': str(root)}},
                self.event('task_complete', meta, end),
            ]
            logfile.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
            with patch.object(auto, 'SESSIONS', root / 'sessions'):
                self.assertTrue(auto.completed_changes(root, targets, current, start, end + 1))
                source.write_text('foreign edit', encoding='utf-8')
                changed = auto.digests(auto.source_snapshot(root))
                self.assertFalse(auto.completed_changes(root, targets, changed, start, end + 1))
                lease_path = next((patchdrop / 'source-edit-events').glob('*.jsonl'))
                lease_rows = [json.loads(row) for row in lease_path.read_text(encoding='utf-8').splitlines()]
                lease_rows[-1]['reason'] = 'abort'
                lease_path.write_text(''.join(json.dumps(row) + '\n' for row in lease_rows), encoding='utf-8')
                self.assertFalse(auto.completed_changes(root, targets, current, start, end + 1))


if __name__ == '__main__':
    unittest.main()
