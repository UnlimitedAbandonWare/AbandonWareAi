import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_checkpoint_resume.py'
FUTURE = '2999-01-01T00:00:00+00:00'
NOW = '2026-12-02T00:00:00+00:00'


def load_module():
    spec = importlib.util.spec_from_file_location('post_boot_checkpoint_resume_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPostBootCheckpointResume(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.mod = load_module()
        self.tick_path = self.base / 'tick-runtime.json'
        self.env_patcher = mock.patch.dict(os.environ, {self.mod.TICK_RUNTIME_ENV: str(self.tick_path)})
        self.env_patcher.start()
        self.pid_states = {}

        def fake_pid_state(pid):
            return self.pid_states.get(int(pid), ('exited', None))

        self.pid_patcher = mock.patch.object(self.mod.central_coord, 'pid_state', side_effect=fake_pid_state)
        self.pid_patcher.start()
        self.write_json(self.central_path(), {'schemaVersion': 'awx.central-exec-coordinator.v1', 'claims': [], 'verifyQueue': [], 'portAuth': None})
        self.write_json(self.tick_path, {'pid': 9999, 'startedAt': NOW, 'indexVersion': 1})

    def tearDown(self):
        self.pid_patcher.stop()
        self.env_patcher.stop()
        self.tmp.cleanup()

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
        return path

    def central_path(self):
        return self.base / 'var' / 'central-coord' / 'state.json'

    def fleet_dir(self):
        return self.base / 'data' / 'agent-handoff' / 'devin-fleet'

    def write_central(self, claims=None, verify_queue=None, port_auth=None):
        return self.write_json(self.central_path(), {
            'schemaVersion': 'awx.central-exec-coordinator.v1',
            'claims': claims or [],
            'verifyQueue': verify_queue or [],
            'portAuth': port_auth,
        })

    def write_fleet(self, name, jobs, finalization=None):
        if finalization is None:
            finalization = {'status': 'INCOMPLETE', 'ok': False}
        return self.write_json(self.fleet_dir() / (name + '.fleet-progress.json'), {
            'schema': 'devin-fleet-progress/v1',
            'planSha256': 'a' * 64,
            'jobs': jobs,
            'executionOwner': 'codex',
            'finalization': finalization,
        })

    def job(self, name, stage='READY', **extra):
        row = {
            'worker': 'worker-' + name,
            'access': 'edit',
            'allowed_paths': ['scripts/%s.py' % name],
            'stage': stage,
            'run_id': None,
            'started': False,
            'released': False,
            'pid': None,
        }
        row.update(extra)
        return row

    def claim(self, worker, paths, pid=None, pid_start=None, expires=FUTURE, task_id=None, run_id=None):
        row = {
            'id': 'ce-' + worker,
            'worker': worker,
            'paths': paths,
            'generation': 1,
            'preimages': {},
            'pid': pid,
            'pidStart': pid_start,
            'acquiredAt': NOW,
            'expiresAt': expires,
        }
        if task_id:
            row['taskId'] = task_id
        if run_id:
            row['runId'] = run_id
        return row

    def write_journal(self, task_id, status='in_progress', purpose='resume checkpoint', scope=None, events=None):
        journal = {
            'schemaVersion': 'awx.work_journal.v1',
            'taskId': task_id,
            'agent': 'codex',
            'purpose': purpose,
            'plannedScope': scope or [],
            'status': status,
            'result': None if status == 'in_progress' else 'verified',
            'startedAtUtc': NOW,
            'updatedAtUtc': NOW,
            'endedAtUtc': None if status == 'in_progress' else NOW,
            'events': events or [],
        }
        return self.write_json(self.base / 'data' / 'agent-handoff' / 'codex-autonomy' / task_id / 'journal.json', journal)

    def collect(self):
        return self.mod.collect_resumable_checkpoints(self.base)

    def fleet_by_id(self, report, fleet_id):
        return {row['id']: row for row in report['fleets']}[fleet_id]

    def test_missing_inputs_are_reported_without_crashing(self):
        self.central_path().unlink()
        self.tick_path.unlink()
        report = self.collect()
        self.assertEqual('awx.post-boot-checkpoint-resume/v1', report['schema'])
        self.assertFalse(report['inputs']['centralState']['exists'])
        self.assertFalse(report['inputs']['devinSubTickRuntime']['exists'])
        self.assertEqual(0, report['summary']['fleetsScanned'])
        self.assertEqual(0, report['summary']['verifyPending'])
        self.assertTrue(report['safety']['readOnly'])
        self.assertFalse(report['safety']['mutatedForeignClaims'])

    def test_unfinished_ready_fleet_is_resumable_when_no_pid_or_claim_blocks_it(self):
        self.write_fleet('fleet-a', {'alpha': self.job('alpha', 'READY')})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-a')
        self.assertEqual('RESUMABLE', fleet['state'])
        self.assertTrue(fleet['resumable'])
        self.assertEqual(1, fleet['counts']['unfinishedJobs'])
        self.assertEqual(1, fleet['counts']['resumableJobs'])
        self.assertIn(fleet['id'], {row['id'] for row in report['checkpoints']})
        self.assertEqual(1, report['summary']['resumableFleets'])

    def test_terminal_finalized_fleet_is_not_a_resume_checkpoint(self):
        self.write_fleet(
            'fleet-done',
            {'alpha': self.job('alpha', 'PASS', started=True, released=True)},
            finalization={'status': 'FINALIZED', 'ok': True},
        )
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-done')
        self.assertEqual('COMPLETE', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertNotIn(fleet['id'], {row['id'] for row in report['checkpoints'] if row['type'] == 'fleet'})

    def test_all_terminal_pass_with_incomplete_finalization_is_resumable_for_finalize(self):
        self.write_fleet(
            'fleet-finalize',
            {'alpha': self.job('alpha', 'PASS', started=True, released=True)},
            finalization={'status': 'INCOMPLETE', 'ok': False},
        )
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-finalize')
        self.assertEqual('FINALIZATION_INCOMPLETE', fleet['state'])
        self.assertTrue(fleet['resumable'])
        self.assertIn('finalization-incomplete', fleet['reasons'])

    def test_live_matching_job_pid_blocks_duplicate_resume(self):
        self.pid_states[4242] = ('alive', 1000)
        self.write_fleet('fleet-live', {'alpha': self.job('alpha', 'ACTIVE', pid=4242, pidStart=1000, started=True)})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-live')
        self.assertEqual('ACTIVE_DUPLICATE_GUARD', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertEqual('active-pid-live', fleet['jobs'][0]['pid']['blockingReason'])
        self.assertIn(4242, [row['pid'] for row in report['activePids']])

    def test_unverified_pid_is_never_treated_as_dead_or_safe_to_duplicate(self):
        self.pid_states[4243] = ('alive', 1000)
        self.write_fleet('fleet-unknown', {'alpha': self.job('alpha', 'ACTIVE', pid=4243, started=True)})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-unknown')
        self.assertEqual('ACTIVE_DUPLICATE_GUARD', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertEqual('unknown', fleet['jobs'][0]['pid']['state'])
        self.assertEqual('active-pid-unverified', fleet['jobs'][0]['pid']['blockingReason'])

    def test_dead_pid_does_not_block_checkpoint_resume(self):
        self.pid_states[4244] = ('exited', None)
        self.write_fleet('fleet-dead', {'alpha': self.job('alpha', 'ACTIVE', pid=4244, pidStart=1000, started=True)})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-dead')
        self.assertEqual('RESUMABLE', fleet['state'])
        self.assertTrue(fleet['resumable'])
        self.assertEqual('dead', fleet['jobs'][0]['pid']['state'])

    def test_auth_quota_boundary_is_no_retry_hold_even_when_pid_is_dead(self):
        self.write_fleet('fleet-auth', {'alpha': self.job('alpha', 'ACTIVE', reason='provider_http_429 rate limited')})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-auth')
        self.assertEqual('HOLD_NO_RETRY', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertIn('no-retry-boundary:provider_http_429', fleet['jobs'][0]['reasons'])

    def test_manual_blocked_state_is_not_auto_resumable(self):
        self.write_fleet('fleet-manual', {'alpha': self.job('alpha', 'NO_RESULT', state='BLOCKED', reason='work_scope_preimage_changed')})
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-manual')
        self.assertEqual('HOLD_MANUAL_REVIEW', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertIn('manual-checkpoint-state', fleet['jobs'][0]['reasons'])

    def test_live_foreign_claim_overlap_blocks_edit_resume_but_same_worker_claim_does_not(self):
        foreign = self.claim('foreign-worker', ['scripts/alpha.py'], pid=None)
        same = self.claim('worker-beta', ['scripts/beta.py'], pid=None)
        self.write_central(claims=[foreign, same])
        self.write_fleet('fleet-claims', {
            'alpha': self.job('alpha', 'READY'),
            'beta': self.job('beta', 'READY'),
        })
        report = self.collect()
        fleet = self.fleet_by_id(report, 'fleet-claims')
        jobs = {row['name']: row for row in fleet['jobs']}
        self.assertEqual('BLOCKED_FOREIGN_CLAIM', jobs['alpha']['checkpointState'])
        self.assertFalse(jobs['alpha']['resumable'])
        self.assertEqual('RESUMABLE', jobs['beta']['checkpointState'])
        self.assertTrue(jobs['beta']['resumable'])
        self.assertEqual('BLOCKED_FOREIGN_CLAIM', fleet['state'])
        self.assertFalse(fleet['resumable'])

    def test_pending_verify_queue_is_collected_and_resolved_tickets_are_ignored(self):
        tickets = [
            {'id': 'vq-pending', 'worker': 'worker-a', 'pid': 5500, 'state': 'pending', 'note': 'verify me', 'paths': ['scripts/a.py'], 'enqueuedAt': NOW},
            {'id': 'vq-old', 'worker': 'worker-b', 'pid': 5501, 'state': 'verified', 'note': 'done', 'paths': [], 'enqueuedAt': NOW},
        ]
        self.write_central(verify_queue=tickets)
        report = self.collect()
        self.assertEqual(1, report['summary']['verifyPending'])
        self.assertEqual('vq-pending', report['verifyQueue'][0]['id'])
        self.assertEqual('RESUMABLE', report['verifyQueue'][0]['state'])
        self.assertTrue(report['verifyQueue'][0]['resumable'])

    def test_verify_queue_unverified_live_pid_and_foreign_claim_block_resume(self):
        self.pid_states[5502] = ('alive', 1000)
        tickets = [
            {'id': 'vq-active', 'worker': 'worker-a', 'pid': 5502, 'state': 'pending', 'note': '', 'paths': [], 'enqueuedAt': NOW},
            {'id': 'vq-foreign', 'worker': 'worker-b', 'pid': 5503, 'state': 'pending', 'note': '', 'paths': ['scripts/a.py'], 'enqueuedAt': NOW},
        ]
        self.write_central(claims=[self.claim('foreign-worker', ['scripts/a.py'])], verify_queue=tickets)
        report = self.collect()
        rows = {row['id']: row for row in report['verifyQueue']}
        self.assertEqual('ACTIVE_DUPLICATE_GUARD', rows['vq-active']['state'])
        self.assertFalse(rows['vq-active']['resumable'])
        self.assertEqual('BLOCKED_FOREIGN_CLAIM', rows['vq-foreign']['state'])
        self.assertFalse(rows['vq-foreign']['resumable'])

    def test_active_journals_are_collected_closed_journals_ignored_and_secret_text_redacted(self):
        secret = 'token=SECRET_TOPEN_VALUE'
        signed = 'https://example.invalid/x?sig=SIGSECRET123'
        github = 'ghp_SECRETGITHUB123'
        self.write_journal('task-open-abc123', purpose='resume with ' + secret + ' ' + signed + ' ' + github, scope=['scripts/a.py'], events=[{'kind': 'plan', 'text': 'hidden'}])
        self.write_journal('task-closed-abc123', status='closed', purpose='closed ' + secret)
        report = self.collect()
        self.assertEqual(1, report['summary']['activeJournals'])
        row = report['workJournals'][0]
        self.assertEqual('task-open-abc123', row['id'])
        self.assertEqual('RESUMABLE', row['state'])
        self.assertTrue(row['resumable'])
        encoded = json.dumps(report, ensure_ascii=False)
        self.assertNotIn('SECRET_TOPEN_VALUE', encoded)
        self.assertNotIn('SIGSECRET123', encoded)
        self.assertNotIn('ghp_SECRETGITHUB123', encoded)
        self.assertIn('<redacted>', row['purpose'])
        self.assertNotIn('hidden', encoded)

    def test_journal_foreign_claim_overlap_blocks_resume_even_without_journal_pid(self):
        self.write_central(claims=[self.claim('foreign-worker', ['scripts/a.py'])])
        self.write_journal('task-open-abc123', scope=['scripts/a.py'])
        report = self.collect()
        row = report['workJournals'][0]
        self.assertEqual('BLOCKED_FOREIGN_CLAIM', row['state'])
        self.assertFalse(row['resumable'])
        self.assertEqual('foreign-worker', row['foreignClaimConflicts'][0]['worker'])

    def test_journal_claim_with_same_task_id_is_not_treated_as_foreign(self):
        self.write_central(claims=[self.claim('central-worker', ['scripts/a.py'], task_id='task-open-abc123')])
        self.write_journal('task-open-abc123', scope=['scripts/a.py'])
        report = self.collect()
        row = report['workJournals'][0]
        self.assertEqual('RESUMABLE', row['state'])
        self.assertTrue(row['resumable'])

    def test_malformed_fleet_and_central_json_are_isolated_errors(self):
        fleet_path = self.fleet_dir() / 'broken.fleet-progress.json'
        fleet_path.parent.mkdir(parents=True, exist_ok=True)
        fleet_path.write_bytes(b'{not-json')
        self.central_path().write_bytes(b'\x00\x00not-json')
        report = self.collect()
        fleet = self.fleet_by_id(report, 'broken')
        self.assertEqual('INVALID', fleet['state'])
        self.assertFalse(fleet['resumable'])
        self.assertEqual(1, report['summary']['invalidFleets'])
        self.assertIsNotNone(report['inputs']['centralState']['error'])

    def test_collection_is_read_only_for_all_input_files(self):
        self.write_fleet('fleet-readonly', {'alpha': self.job('alpha', 'READY')})
        self.write_journal('task-open-abc123', scope=['scripts/a.py'])
        watched = []
        for base in (self.fleet_dir(), self.base / 'var' / 'central-coord', self.base / 'data' / 'agent-handoff' / 'codex-autonomy'):
            if base.exists():
                watched.extend(path for path in base.rglob('*') if path.is_file())
        watched.append(self.tick_path)
        before = {path: path.read_bytes() for path in watched}
        report = self.collect()
        after = {path: path.read_bytes() for path in watched}
        self.assertEqual(before, after)
        self.assertEqual('fleet-readonly', report['fleets'][0]['id'])

    def test_tick_runtime_live_unverified_pid_is_exposed_in_duplicate_guard(self):
        self.pid_states[7777] = ('alive', 1000)
        self.write_json(self.tick_path, {'pid': 7777, 'startedAt': NOW, 'indexVersion': 4})
        report = self.collect()
        tick = report['inputs']['devinSubTickRuntime']
        self.assertTrue(tick['duplicateGuard'])
        self.assertEqual('unknown', tick['pidObservation']['state'])
        self.assertIn(7777, [row['pid'] for row in report['activePids']])

    def test_compact_lines_are_bounded_and_include_checkpoint_state(self):
        self.write_fleet('fleet-compact', {'alpha': self.job('alpha', 'READY')})
        report = self.collect()
        lines = self.mod.compact_lines(report, max_rows=1)
        self.assertTrue(lines[0].startswith('POST_BOOT_CHECKPOINT_RESUME '))
        self.assertIn('FLEET fleet-compact state=RESUMABLE resumable=true', lines[1])
        self.assertTrue(any(line.startswith('MORE_CHECKPOINTS=') for line in lines) or len(report['checkpoints']) <= 1)

    def test_main_json_cli_prints_parseable_report_and_exits_zero(self):
        self.write_fleet('fleet-cli', {'alpha': self.job('alpha', 'READY')})
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = self.mod.main(['--root', str(self.base), '--json'])
        self.assertEqual(0, code)
        report = json.loads(stream.getvalue())
        self.assertEqual('awx.post-boot-checkpoint-resume/v1', report['schema'])
        self.assertEqual('fleet-cli', report['fleets'][0]['id'])


if __name__ == '__main__':
    unittest.main()
