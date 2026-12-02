"""Focused orchestration contracts; fixtures never restart a real server."""
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class OrchContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def module(self, name):
        try:
            return importlib.import_module('scripts.orch.' + name)
        except ModuleNotFoundError:
            self.fail('Missing orchestration entry point: ' + name)

    def write(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(value), encoding='utf-8')
        return p

    def test_plan_windows_case_prefix_and_shortest_first(self):
        p = self.module('plan')
        result = p.build_plan([
            {'id': 'long', 'paths': ['scripts\\orch\\*.py'], 'minutes': 40},
            {'id': 'short', 'paths': ['SCRIPTS/orch/queue.py'], 'minutes': 5},
            {'id': 'free', 'paths': ['scripts/envboot'], 'minutes': 10}], [])
        self.assertEqual([c['sessions'] for c in result['conflicts']], [['long', 'short']])
        self.assertEqual(result['order'], ['short', 'free', 'long'])
        self.assertEqual(result['conflicts'][0]['first'], 'short')

    def test_plan_extracts_only_allow_section(self):
        p = self.module('plan')
        text = '## 수정 허용\n- `scripts\\orch\\` · `configs\\orch.yaml`\n## 변경 금지\n- `main/java`\n'
        self.assertEqual(p.allowed_paths(text), ['scripts/orch', 'configs/orch.yaml'])

    def test_plan_rejects_unidentified_scope(self):
        with self.assertRaises(ValueError):
            self.module('plan').build_plan([{'id': 'x', 'paths': []}], [])

    def test_queue_dependency_lease_and_completion(self):
        q = self.module('queue')
        self.write('data/agent-queue/legacy.md', 'preserve')
        q.add(self.root, 'a', 'team', ['scripts/a.py'], [])
        q.add(self.root, 'b', 'team', ['scripts/b.py'], ['a'])
        self.assertIsNone(q.select(q.tickets(self.root), 'team', ['scripts/a.py']))
        self.assertEqual(q.select(q.tickets(self.root), 'team', [])['id'], 'a')
        q.done(self.root, 'a', 'team')
        self.assertEqual(q.select(q.tickets(self.root), 'team', [])['id'], 'b')
        self.assertTrue((self.root / 'data/agent-queue/legacy.md').exists())

    def test_queue_wrong_owner_and_unknown_dependency(self):
        q = self.module('queue')
        with self.assertRaises(ValueError):
            q.add(self.root, 'a', 'team', ['scripts/a.py'], ['absent'])
        q.add(self.root, 'a', 'team', ['scripts/a.py'], [])
        with self.assertRaises(ValueError):
            q.done(self.root, 'a', 'other')

    def test_queue_path_escape(self):
        q = self.module('queue')
        for target in ('../other', '/outside', '.secrets/key', 'C:\\outside'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                q.add(self.root, 'a', 'team', [target], [])

    def test_restart_absent_activity_fails_closed(self):
        r = self.module('restart_window')
        self.assertIn('activity-evidence-needed', r.evaluate(self.root, 10000, 1)['reasons'])

    def activity(self, now=10000):
        return self.write('data/agent-queue/orch-activity.json',
                          {'schemaVersion': 'awx.orch.activity.v1', 'observedAt': now,
                           'last': dict.fromkeys(('source', 'compile', 'test', 'human'), now - 1000),
                           'busy': [], 'observer': 'test-fixture'})

    def test_restart_requires_all_idle_signals_and_pending_request(self):
        r = self.module('restart_window')
        self.activity()
        self.assertTrue(r.evaluate(self.root, 10000, 1)['allowed'])
        self.assertFalse(r.evaluate(self.root, 10000, 0)['allowed'])
        data = json.loads(self.activity().read_text())
        data['last']['human'] = 9900
        self.write('data/agent-queue/orch-activity.json', data)
        self.assertIn('idle-window', r.evaluate(self.root, 10000, 1)['reasons'])

    def test_restart_any_live_test_marker_blocks_even_expired(self):
        r = self.module('restart_window')
        self.activity()
        self.write('var/live-test/active.json', {'untilKst': '2000-01-01'})
        self.assertIn('live-test-marker-present', r.evaluate(self.root, 10000, 1)['reasons'])

    def test_restart_busy_or_stale_observation_blocks(self):
        r = self.module('restart_window')
        data = json.loads(self.activity().read_text())
        data['busy'] = ['compile']
        self.write('data/agent-queue/orch-activity.json', data)
        self.assertIn('activity-busy', r.evaluate(self.root, 10000, 1)['reasons'])
        data['busy'] = []; data['observedAt'] = 9000
        self.write('data/agent-queue/orch-activity.json', data)
        self.assertIn('activity-observation-stale', r.evaluate(self.root, 10000, 1)['reasons'])

    def test_restart_classifies_focus_shadow_without_pass(self):
        r = self.module('restart_window')
        report = r.classify_ready(1, {'verdict': 'FOCUS_MODEL_BLOCKED',
                                   'focus': {'verdicts': ['DEFAULT_SHADOWED_BY_PROFILE']}})
        self.assertEqual(report['reason'], 'focus-profile-shadow')
        self.assertEqual(report['status'], 'WARN')
        self.assertNotEqual(r.classify_ready(1, {'verdict': 'READY'})['status'], 'PASS')

    def test_restart_canonical_live_runner_blocks(self):
        r = self.module('restart_window')
        self.activity()
        import os
        from datetime import datetime, timezone
        self.write('data/agent-handoff/coop-verify/state.json',
                   {'writers': {}, 'runners': {'live': {'pid': os.getpid(), 'manual': True,
                    'heartbeatAtUtc': datetime.now(timezone.utc).isoformat()}}})
        self.assertIn('verification-active', r.evaluate(self.root, 10000, 1)['reasons'])

    def test_plan_real_brief_ellipsis_does_not_become_filename(self):
        p = self.module('plan')
        self.assertEqual(p.allowed_paths('수정 허용: scripts\\orch\\... · configs\\orch.yaml.\n'),
                         ['scripts/orch', 'configs/orch.yaml'])

    def test_plan_does_not_reopen_allowance_on_work_step_reference(self):
        p = self.module('plan')
        text = '- 수정 허용: scripts/orch\n- 변경 금지: main/java\nW2. 수정 허용 목록을 읽고 docs/wiki를 조회\n'
        self.assertEqual(p.allowed_paths(text), ['scripts/orch'])

    def test_plan_filename_glob_overlap(self):
        p = self.module('plan')
        self.assertTrue(p.intersects('scripts/git_*.py', 'scripts/git_ship_easy.py'))
        self.assertFalse(p.intersects('scripts/git_*.py', 'scripts/envboot/doctor.py'))

    def test_restart_consumes_one_batch_and_does_not_retry_warning(self):
        r = self.module('restart_window')
        self.activity(now=__import__('time').time())
        r.request(self.root, 'a'); r.request(self.root, 'b')
        from types import SimpleNamespace
        boot = SimpleNamespace(returncode=0)
        probe = SimpleNamespace(returncode=1, stdout='{"verdict":"FOCUS_MODEL_BLOCKED",'
                '"focus":{"verdicts":["DEFAULT_SHADOWED_BY_PROFILE"]}}\nNOVA_READY=FOCUS_MODEL_BLOCKED\n')
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.status = 200
        with patch.object(r.subprocess, 'run', side_effect=[boot, probe]) as calls, \
                patch.object(r.urllib.request, 'urlopen', return_value=response):
            result = r.run(self.root)
            self.assertEqual(result['status'], 'WARN')
            self.assertEqual(result['restartCount'], 1)
            self.assertEqual(calls.call_count, 2)
            self.assertFalse(r.run(self.root)['allowed'])
            self.assertEqual(calls.call_count, 2)
        self.assertEqual([row['state'] for row in r.requests(self.root)['requests']], ['WARNING', 'WARNING'])

    def test_restart_launch_failure_is_durable(self):
        r = self.module('restart_window'); self.activity(now=__import__('time').time())
        r.request(self.root, 'a')
        from types import SimpleNamespace
        with patch.object(r.subprocess, 'run', return_value=SimpleNamespace(returncode=1)) as calls:
            self.assertEqual(r.run(self.root)['status'], 'FAIL')
            self.assertFalse(r.run(self.root)['allowed'])
            self.assertEqual(calls.call_count, 1)
        self.assertEqual(r.requests(self.root)['requests'][0]['state'], 'FAILED')

    def test_restart_verification_lock_blocks(self):
        r = self.module('restart_window'); self.activity()
        self.write('data/agent-handoff/coop-verify/.verify.lock', {'pid': 1})
        self.assertIn('verification-lock-present', r.evaluate(self.root, 10000, 1)['reasons'])

    def test_push_board_help_and_real_orch_adapter(self):
        path = Path('C:/Users/nninn/grokbot-tools/codex-push/push_board.py')
        if not path.exists():
            self.skipTest('External board not installed on this host')
        p = subprocess.run([sys.executable, '-B', str(path), '--help'], capture_output=True,
                           text=True, encoding='utf-8')
        self.assertEqual(p.returncode, 0)
        self.assertIn('Orchestration', p.stdout)
        p = subprocess.run([sys.executable, '-B', str(path), '--json'], cwd=ROOT,
                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['orch']['status'], 'PASS')

    def test_know_uses_verified_time_and_hash_not_mtime(self):
        k = self.module('know')
        import hashlib
        src = self.root / 'scripts/a.py'; src.parent.mkdir(); src.write_text('x=1\n')
        sha = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
        for name, date, value in [('old', '2026-10-10T00:00:00+00:00', sha),
                                  ('new', '2026-10-11T00:00:00+00:00', sha),
                                  ('stale', '2026-10-12T00:00:00+00:00', '0'*12)]:
            p = self.root / ('docs/wiki/' + name + '.md'); p.parent.mkdir(exist_ok=True, parents=True)
            meta = {'verified_at': date, 'sources': [{'path': 'scripts/a.py', 'sha12': value}]}
            p.write_text('---\n' + json.dumps(meta) + '\n---\n# queue\n', encoding='utf-8')
        rows = k.lookup(self.root, 'queue')
        self.assertEqual(rows[0]['path'], 'docs/wiki/new.md')
        self.assertFalse(next(row for row in rows if 'stale.md' in row['path'])['current'])

    def test_every_entrypoint_help(self):
        for name in ('plan', 'queue', 'restart_window', 'know', 'board', 'measure'):
            with self.subTest(name=name):
                p = subprocess.run([sys.executable, '-B', str(ROOT/'scripts/orch'/f'{name}.py'), '--help'],
                                   capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(p.returncode, 0, p.stderr)

    def test_measure_distinguishes_registration_wait_and_unknown_elapsed(self):
        m = self.module('measure')
        import hashlib
        stamp = '2026-10-11T01:00:00+00:00'
        self.write('data/agent-handoff/codex-autonomy/task/journal.json',
                   {'taskId': 'task', 'startedAtUtc': stamp, 'events': [],
                    'plannedScope': ['docs/wiki/queue.md']})
        p = self.root / '__patch_drop__/source-edit-events/day.jsonl'
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({'atUtc': stamp, 'event': 'conflict',
                     'targetPaths': ['scripts/a.py'], 'waitMs': 125,
                     'taskIdHash': hashlib.sha256(b'task').hexdigest()})+'\n', encoding='utf-8')
        self.write('var/lease-wait/task/pending.json',
                   {'recordedAtUtc': stamp, 'task': 'task', 'waitState': 'WAIT'})
        with patch('lease_conflict_autoflow.scan_report',
                   return_value={'counts': {}, 'sessionStatusObserved': True}):
            result = m.measure(self.root, '2026-10-11')
        self.assertEqual(result['sessions'][0]['waitSeconds'], 0.125)
        self.assertEqual(result['sessions'][0]['timingEvidence'], 'conflict-registration-waitMs-only')
        self.assertIsNone(result['pendingWaits'][0]['elapsedSeconds'])
        self.assertEqual(result['rawSessionLogsRead'], 0)

    def test_existing_grace_fixture_after_long_suite(self):
        from scripts import test_lease_conflict_autoflow as cases
        from datetime import datetime, timedelta, timezone
        case = cases.LeaseConflictAutoflowTests('test_reclaim_within_grace_holds')
        with patch.object(cases, 'NOW', datetime.now(timezone.utc) - timedelta(minutes=5)):
            result = unittest.TestResult()
            case.run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(result.failures, [], 'Old module clock must not expire a fresh grace fixture')
        self.assertEqual(result.errors, [])


if __name__ == '__main__':
    unittest.main()
