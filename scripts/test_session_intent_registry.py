"""Behavioral regression checks for cooperative session intent coordination."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))

MODULE = Path(os.environ.get('INTENT_MODULE', Path(__file__).parent / 'orch/intent/intent.py'))


class IntentRegistryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        spec = importlib.util.spec_from_file_location('intent_registry_test_target', MODULE)
        self.intent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.intent)

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, '-B', str(MODULE), '--root', str(self.root), *args], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout.splitlines()[0])

    def declare(self, session, *args):
        return self.cli('declare', '--agent', 'codex', '--session-id', session, '--goal', '운영 도구 확인', *args)['intent']

    def test_declare_persists_utf8_and_board(self):
        row = self.declare('first', '--write', 'scripts/example.py')
        path = self.root / 'data/agent-intents/codex-first.json'
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['goal'], '운영 도구 확인')
        self.assertIn('first', (path.parent / 'BOARD.md').read_text(encoding='utf-8'))
        self.assertEqual(row['files_write'], ['scripts/example.py'])

    def test_board_keeps_closed_history_without_scoring_it_as_a_peer(self):
        owner = self.declare('owner', '--write', 'scripts/real.py')
        archived = [dict(owner, session_id=f'closed-{index:02d}', status='DONE')
                    for index in range(25)]
        stale = dict(owner, session_id='stale', stale=True)
        with patch.object(self.intent, 'findings_for', wraps=self.intent.findings_for) as findings:
            self.intent.board(self.root, [owner, stale, *archived])
        self.assertTrue(findings.call_args_list)
        self.assertTrue(all(call.args[1] == [owner] for call in findings.call_args_list))
        board = (self.root / 'BOARD.md').read_text(encoding='utf-8')
        archive = (self.root / 'BOARD_ARCHIVE.md').read_text(encoding='utf-8')
        self.assertIn('owner', board)
        self.assertIn('closed-24', board)
        self.assertIn('closed-00', archive)

    def test_brief_execution_goal_replaces_intake_label_and_keeps_barrier_strict(self):
        brief = self.root / 'brief.txt'
        brief.write_text('# Read the goal\n## 0. 한 줄 목표\nRepair dispatch contention with regression tests.\n', encoding='utf-8')
        result = self.cli('declare', '--session-id', 'execution', '--brief', str(brief), '--goal', 'read the goal')
        self.assertEqual(result['intent']['goal'], 'Repair dispatch contention with regression tests.')
        barrier = MODULE.parents[2] / 'demo1_goal_switch_barrier.py'
        for text, code in [('read the goal', 5), (result['intent']['goal'], 0)]:
            run = subprocess.run([sys.executable, '-B', str(barrier), 'reject-complete', '--text', text], capture_output=True)
            self.assertEqual(run.returncode, code)

    def test_heading_fallback_does_not_promote_true_intake_only(self):
        brief = self.root / 'brief.txt'
        brief.write_text('# Read the goal\n', encoding='utf-8')
        result = self.cli('declare', '--session-id', 'intake', '--brief', str(brief))
        self.assertEqual(result['intent']['goal'], 'Read the goal')

    def test_launch_gate_serializes_hot_file_and_queues_later_intent(self):
        brief = self.root / 'brief.txt'
        brief.write_text('# Repair workflow\n- 수정 허용: ChatWorkflow.java\n', encoding='utf-8')
        first = self.cli('declare', '--session-id', 'first', '--brief', str(brief), '--launch-gate')
        second = self.cli('declare', '--session-id', 'second', '--brief', str(brief), '--launch-gate', expected=3)
        self.assertEqual(first['verdict'], 'GO')
        self.assertEqual(second['verdict'], 'QUEUED_BEHIND first')
        self.assertEqual(second['intent']['status'], 'WAITING')
        self.assertEqual(second['intent']['files_write'], ['main/java/com/example/lms/service/ChatWorkflow.java'])
        self.assertEqual(second['actions'][0]['status'], 'QUEUED')

    def test_launch_gate_uses_native_lease_task_even_without_expiry(self):
        lease = self.root / '__patch_drop__/source-edit-locks/owner.lock/lease.json'
        lease.parent.mkdir(parents=True)
        lease.write_text(json.dumps({'taskId':'lease-owner','targetPaths':['scripts/shared.py']}), encoding='utf-8')
        result = self.cli('declare', '--session-id', 'later', '--goal', 'Repair shared script', '--write', 'scripts/shared.py', '--launch-gate', expected=3)
        self.assertEqual(result['verdict'], 'QUEUED_BEHIND lease-owner')

    def test_launch_gate_refuses_unreadable_lease_inventory(self):
        lease = self.root / '__patch_drop__/source-edit-locks/corrupt.lock/lease.json'
        lease.parent.mkdir(parents=True)
        lease.write_text('{', encoding='utf-8')
        self.cli('declare', '--session-id', 'later', '--goal', 'Repair script', '--write', 'scripts/shared.py', '--launch-gate', expected=1)

    def test_queued_launch_resumes_only_after_owner_done_and_active_cannot_repeat(self):
        self.cli('declare','--session-id','owner','--goal','Repair','--write','scripts/shared.py','--launch-gate')
        self.cli('declare','--session-id','queued','--goal','Repair','--write','scripts/shared.py','--launch-gate',expected=3)
        self.cli('done','--session-id','owner')
        result = self.cli('declare','--session-id','queued','--goal','Repair','--write','scripts/shared.py','--launch-gate','--resume')
        self.assertEqual(result['verdict'],'GO')
        self.cli('declare','--session-id','queued','--goal','Repair','--write','scripts/shared.py','--launch-gate','--resume',expected=1)

    def test_stale_dispatch_reservation_is_not_assumed_dead(self):
        self.cli('declare','--session-id','owner','--goal','Repair','--write','scripts/shared.py','--launch-gate')
        path = self.root / 'data/agent-intents/codex-owner.json'
        row = json.loads(path.read_text(encoding='utf-8')); row['heartbeat_at']='2000-01-01T00:00:00+00:00'
        path.write_text(json.dumps(row),encoding='utf-8')
        self.cli('declare','--session-id','next','--goal','Repair','--write','scripts/shared.py','--launch-gate',expected=3)

    def test_concurrent_hot_launches_admit_exactly_one_owner_per_file(self):
        for name in self.intent.HOT_PATHS.values():
            commands = [[sys.executable,'-B',str(MODULE),'--root',str(self.root),'declare','--session-id',f'launch-{i}-{Path(name).stem}','--goal','Repair hot owner','--write',name,'--launch-gate'] for i in range(3)]
            jobs = [subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for cmd in commands]
            codes = []
            for job in jobs:
                job.communicate(timeout=15); codes.append(job.returncode)
            self.assertEqual(sorted(codes),[0,3,3],name)

    def test_concurrent_declarations_preserve_both_files_and_board(self):
        commands = [[sys.executable, '-B', str(MODULE), '--root', str(self.root), 'declare', '--agent', 'codex', '--session-id', name, '--goal', name, '--write', 'scripts/shared.py'] for name in ('alpha', 'beta')]
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for command in commands]
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, (stdout, stderr))
        board = (self.root / 'data/agent-intents/BOARD.md').read_text(encoding='utf-8')
        for name in ('alpha', 'beta'):
            self.assertIn(name, board)
            json.loads((self.root / f'data/agent-intents/codex-{name}.json').read_text(encoding='utf-8'))

    def test_three_overlap_types_and_later_writer_only_queues_overlap(self):
        self.declare('early', '--write', 'scripts/tools/**', '--topic', 'wiki', '--needs-restart')
        self.declare('late', '--write', 'scripts/tools/worker.py', '--write', 'scripts/free.py', '--topic', 'wiki', '--needs-restart')
        result = self.cli('check', '--agent', 'codex', '--session-id', 'late', expected=2)
        self.assertEqual({item['kind'] for item in result['findings']}, {'CONFLICT', 'DUPLICATE', 'BATCH'})
        self.assertEqual(result['deferred_files'], ['scripts/tools/worker.py'])
        self.assertEqual(result['proceed_files'], ['scripts/free.py'])
        self.assertTrue(result['actions'])
        self.assertEqual(self.cli('check', '--agent', 'codex', '--session-id', 'early', expected=2)['deferred_files'], [])

    def test_prefix_case_and_glob_overlap_without_unrelated_siblings(self):
        overlap = self.intent.overlaps
        self.assertTrue(overlap('Scripts/Tools', 'scripts/tools/new.py'))
        self.assertTrue(overlap('scripts/tools/*.py', 'scripts/tools/new.py'))
        self.assertTrue(overlap('scripts/**/test_*.py', 'scripts/test_new.py'))
        self.assertTrue(overlap('scripts/test_*.py', 'scripts/*.py'))
        self.assertFalse(overlap('scripts/tools', 'scripts/toolset/new.py'))
        self.assertFalse(overlap('scripts/a/*.py', 'scripts/b/*.py'))

    def test_done_heartbeat_and_gc_never_delete_declarations(self):
        self.declare('active')
        path = self.root / 'data/agent-intents/codex-active.json'
        row = json.loads(path.read_text(encoding='utf-8'))
        row['heartbeat_at'] = '2000-01-01T00:00:00+00:00'
        path.write_text(json.dumps(row), encoding='utf-8')
        self.cli('gc', expected=2)
        self.assertTrue(json.loads(path.read_text(encoding='utf-8'))['stale'])
        self.assertTrue(path.exists())
        self.cli('heartbeat', '--agent', 'codex', '--session-id', 'active')
        self.assertFalse(json.loads(path.read_text(encoding='utf-8'))['stale'])
        self.cli('done', '--agent', 'codex', '--session-id', 'active', '--output', 'docs/map.md')
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['outputs'], ['docs/map.md'])

    def test_brief_only_parses_allowed_paths_and_dry_run_writes_nothing(self):
        brief = self.root / 'brief.txt'
        brief.write_text('참고: `main/java/DoNotInfer.java`\n- 수정 허용(예산): `scripts/tools/`, configs/orch.yaml\n- 변경 금지: scripts/protected.py\n', encoding='utf-8')
        result = self.cli('declare', '--agent', 'codex', '--session-id', 'brief', '--brief', str(brief), '--dry-run')
        self.assertEqual(result['intent']['files_write'], ['scripts/tools', 'configs/orch.yaml'])
        self.assertFalse((self.root / 'data').exists())

    def test_external_absolute_allowlist_paths_are_not_reinterpreted_as_local(self):
        text = '- 수정 허용: C:\\Users\\someone\\tools\\run.py, GraphRAG/KG/Neo4j, `scripts/local.py`'
        self.assertEqual(self.intent.brief_paths(text), ['scripts/local.py'])

    def test_from_report_and_scope_expansion_preserve_existing_paths(self):
        report = self.root / 'report.txt'
        report.write_text('보고서\n```json\n' + json.dumps({'agent': 'devin', 'session_id': 'cloud', 'goal': 'map', 'files_write': ['scripts/planned.py']}) + '\n```\n', encoding='utf-8')
        self.cli('declare', '--from-report', str(report))
        manifest = self.root / 'targets.json'
        manifest.write_text(json.dumps({'targets': [{'path': 'scripts/extra.py', 'sha256': None}]}), encoding='utf-8')
        result = self.cli('lease-sync', '--session-id', 'cloud', '--manifest', str(manifest), expected=2)
        self.assertEqual(result['added'], ['scripts/extra.py'])
        row = json.loads((self.root / 'data/agent-intents/devin-cloud.json').read_text(encoding='utf-8'))
        self.assertEqual(row['files_write'], ['scripts/planned.py', 'scripts/extra.py'])
        self.assertEqual(row['events'][-1]['kind'], 'SCOPE_EXPAND')

    def test_paths_cannot_escape_root_or_include_secrets(self):
        for value in ('../outside.py', 'C:/private/file.py', '.secrets/providers.json', 'scripts/.env', 'scripts/../outside.py'):
            with self.subTest(value=value):
                self.cli('declare', '--agent', 'codex', '--session-id', 'unsafe', '--goal', 'invalid', '--write', value, expected=1)
        self.assertFalse((self.root / 'data').exists())

    def test_redeclare_refuses_to_replace_existing_session(self):
        self.declare('same', '--write', 'scripts/first.py')
        self.cli('declare', '--agent', 'codex', '--session-id', 'same', '--goal', 'overwrite', expected=1)
        self.assertEqual(json.loads((self.root / 'data/agent-intents/codex-same.json').read_text(encoding='utf-8'))['files_write'], ['scripts/first.py'])

    def test_seven_subcommands_help_exit_zero(self):
        for command in ('declare', 'check', 'heartbeat', 'done', 'board', 'gc', 'lease-sync'):
            result = subprocess.run([sys.executable, '-B', str(MODULE), command, '--help'], capture_output=True)
            self.assertEqual(result.returncode, 0, command)

    def test_lease_scope_broadening_is_not_mistaken_for_coverage(self):
        self.declare('narrow', '--write', 'scripts/tools/first.py')
        manifest = self.root / 'targets.json'
        manifest.write_text(json.dumps({'targets': [{'path': 'scripts/tools', 'sha256': None}]}), encoding='utf-8')
        result = self.cli('lease-sync', '--session-id', 'narrow', '--manifest', str(manifest), expected=2)
        self.assertEqual(result['added'], ['scripts/tools'])

    def test_recursive_glob_covers_zero_directory_segments_in_lease_sync(self):
        self.declare('recursive', '--write', 'scripts/**/test_*.py')
        manifest = self.root / 'targets.json'
        manifest.write_text(json.dumps({'targets': [{'path': 'scripts/test_module.py', 'sha256': None}]}), encoding='utf-8')
        self.assertEqual(self.cli('lease-sync', '--session-id', 'recursive', '--manifest', str(manifest))['added'], [])

    def test_existing_orch_interfaces_are_called_and_queue_is_idempotent(self):
        self.declare('early', '--write', 'scripts/tools', '--topic', 'wiki', '--needs-restart')
        self.declare('late', '--write', 'scripts/tools/new.py', '--topic', 'wiki', '--needs-restart')
        result = self.cli('check', '--session-id', 'late', expected=2)
        actions = {a['action']: a for a in result['actions']}
        self.assertEqual(actions['queue']['status'], 'QUEUED')
        self.assertEqual(actions['restart_window']['status'], 'REQUESTED')
        self.assertEqual(actions['know']['status'], 'EVIDENCE_NEEDED')
        repeated = self.cli('check', '--session-id', 'late', expected=2)
        self.assertEqual(actions['queue']['queue_id'], repeated['actions'][0]['queue_id'])
        self.assertEqual(len(list((self.root / 'data/agent-queue').glob('orch-ticket-intent-*.json'))), 1)
        self.assertEqual(len(json.loads((self.root / 'data/agent-queue/orch-restarts.json').read_text(encoding='utf-8'))['requests']), 1)

    def test_stale_or_done_plans_do_not_defer_live_work(self):
        self.declare('old', '--write', 'scripts/shared.py')
        path = self.root / 'data/agent-intents/codex-old.json'
        row = json.loads(path.read_text(encoding='utf-8'))
        row['heartbeat_at'] = '2000-01-01T00:00:00+00:00'
        path.write_text(json.dumps(row), encoding='utf-8')
        self.declare('new', '--write', 'scripts/shared.py')
        self.assertEqual(self.cli('check', '--session-id', 'new')['deferred_files'], [])

    def test_closed_plan_cannot_be_reopened_by_lease_sync(self):
        self.declare('closed')
        self.cli('done', '--session-id', 'closed')
        path = self.root / 'data/agent-intents/codex-closed.json'
        before = path.read_bytes()
        manifest = self.root / 'targets.json'
        manifest.write_text(json.dumps({'targets': [{'path': 'scripts/new.py', 'sha256': None}]}), encoding='utf-8')
        self.cli('lease-sync', '--session-id', 'closed', '--manifest', str(manifest), expected=1)
        self.assertEqual(path.read_bytes(), before)

    def test_native_lease_begin_expands_plan_after_acquisition_and_preserves_json_receipt(self):
        import test_scoped_blocker_recovery as scoped
        fixture = scoped.ScopedBlockerTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module = fixture.root / 'scripts/orch/intent/intent.py'
        module.parent.mkdir(parents=True)
        module.write_bytes(MODULE.read_bytes())
        declared = subprocess.run([sys.executable, '-B', str(module), '--root', str(fixture.root), 'declare', '--session-id', 'native', '--goal', 'native integration'], capture_output=True)
        self.assertEqual(declared.returncode, 0, declared.stderr)
        result = fixture.session(extra=f'-TargetManifest {scoped.ps_quote(fixture.manifest)} -TaskId native -Json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['acquired'])
        self.assertEqual(receipt['intent']['exitCode'], 2)
        self.assertEqual(receipt['intent']['addedCount'], 1)
        row_path = fixture.root / 'data/agent-intents/codex-native.json'
        before = row_path.read_bytes()
        conflict = fixture.session(topic='peer', extra=f'-TargetManifest {scoped.ps_quote(fixture.manifest)} -TaskId native -Json')
        self.assertEqual(conflict.returncode, 7)
        self.assertEqual(row_path.read_bytes(), before)

    def test_native_missing_declaration_never_changes_lease_authority(self):
        import test_scoped_blocker_recovery as scoped
        fixture = scoped.ScopedBlockerTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module = fixture.root / 'scripts/orch/intent/intent.py'
        module.parent.mkdir(parents=True)
        module.write_bytes(MODULE.read_bytes())
        result = fixture.session(extra=f'-TargetManifest {scoped.ps_quote(fixture.manifest)} -TaskId absent -Json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['acquired'])
        self.assertEqual(receipt['intent']['exitCode'], 1)
        self.assertEqual(receipt['intent']['reason'], 'session-not-found-or-ambiguous')

    def test_native_advisory_runs_without_promotion_lock(self):
        import test_scoped_blocker_recovery as scoped
        fixture = scoped.ScopedBlockerTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module = fixture.root / 'scripts/orch/intent/intent.py'
        module.parent.mkdir(parents=True)
        module.write_text("import json,sys,pathlib\nroot=pathlib.Path(sys.argv[sys.argv.index('--root')+1])\ntry:\n with (root/'__patch_drop__/.promotion.lock').open('rb'):\n  pass\n print(json.dumps({'status':'PASS','reason':'coordination-lock-free'}))\nexcept PermissionError:\n print(json.dumps({'status':'WARN','reason':'coordination-lock-held'}))\n", encoding='utf-8')
        result = fixture.session(extra=f'-TargetManifest {scoped.ps_quote(fixture.manifest)} -TaskId probe -Json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['intent']['reason'], 'coordination-lock-free')

    def test_native_stalled_advisory_has_deadline_and_preserves_acquired_lease(self):
        import time
        import test_scoped_blocker_recovery as scoped
        fixture = scoped.ScopedBlockerTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        module = fixture.root / 'scripts/orch/intent/intent.py'
        module.parent.mkdir(parents=True)
        module.write_text("import time,json\ntime.sleep(12)\nprint(json.dumps({'status':'PASS'}))\n", encoding='utf-8')
        started = time.monotonic()
        result = fixture.session(extra=f'-TargetManifest {scoped.ps_quote(fixture.manifest)} -TaskId stalled -Json')
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['acquired'])
        self.assertLess(elapsed, 10)
        self.assertEqual(receipt['intent']['reason'], 'intent-sync-timeout')
        self.assertTrue((fixture.root / '__patch_drop__/source-edit-locks/fixture.lock/lease.json').is_file())

    def test_brief_paths_ignores_inline_cli_invocation_commands(self):
        extracted = self.intent.brief_paths(
            '- 수정 허용: scripts/foo.py (기록: python -B "scripts/orch/intent/intent.py" declare)'
        )
        self.assertEqual(extracted, ['scripts/foo.py'])
        self.assertNotIn('scripts/orch/intent/intent.py', extracted)
        explicit = self.intent.brief_paths('- 수정 허용: scripts/work_journal.py')
        self.assertIn('scripts/work_journal.py', explicit)


if __name__ == '__main__':
    unittest.main()
