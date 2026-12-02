"""RAG lifecycle integration using real transactions and simulated OS boundaries."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import agent_work_guard as guard
import central_exec_coordinator as coord
import deploy_stage_report as deploy
import rag_bat_controller_bridge as bridge
import rag_reflect_orchestrator as orchestrator
import rag_reflection_verifier as verifier
import rag_restart_policy as policy
import rag_stale_lock_reclaimer as reclaimer
import task_completion_gate as completion
from rag_reflection_queue import ReflectionQueue
from rag_restart_scanner import scan_restartability

REPO = Path(__file__).resolve().parent.parent
SOURCE = 'main/java/Feature.java'
VERIFIED = verifier.SERVICE_REFLECTION_VERIFIED
GATE_PENDING = verifier.PENDING_SERVER_REFLECTION


def stamp():
    return datetime.now(timezone.utc).isoformat()


class IsolatedRuntime:
    """Process and build doubles passed to the real bridge transaction."""

    def __init__(self):
        self.old = bridge.Build(hashlib.sha256(b'old').hexdigest(), 'old-release')
        self.new = bridge.Build(hashlib.sha256(b'new').hexdigest(), 'new-release')
        self.current_build = self.old
        self.incumbent = {'pid': 51001, 'releaseId': self.old.release_id, 'startedAt': stamp()}
        self.actions = []
        self.fail_candidate = False
        self.before_start = lambda: None
        self.next_pid = 51002

    def current(self):
        return self.incumbent

    def build(self, release_id=None):
        return {None: self.new, self.new.release_id: self.new, self.old.release_id: self.old}[release_id]

    def signal(self, record, *, force):
        self.actions.append(('stop', record['pid'], force))
        self.incumbent = None

    def wait_exit(self, record, seconds):
        return self.incumbent is None

    def wait_ports(self, seconds):
        return self.incumbent is None

    def start(self, build):
        self.before_start()
        self.actions.append(('start', build.release_id))
        self.current_build = build
        self.incumbent = {'pid': self.next_pid, 'releaseId': build.release_id, 'startedAt': stamp()}
        self.next_pid += 1
        return self.incumbent

    def ready(self, record):
        return not self.fail_candidate or record['releaseId'] != self.new.release_id

    def commit(self, record, build):
        self.actions.append(('commit', build.release_id))

    def identity(self, target):
        if not self.incumbent:
            return {}
        return {**self.incumbent, 'pidAlive': True, 'httpStatus': 200,
                'artifactHash': self.current_build.fingerprint}


class RagOrchestrationScenarios(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='awx-rag-scenarios-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = IsolatedRuntime()
        self.queue = ReflectionQueue(self.root)
        self.store = coord.Store(self.root / 'var/central-coord')
        self.last_proof = None
        self.build_count = 0
        self.probe_passes = True
        self.write(SOURCE, 'feature edited')
        bridge.remember_build(bridge.last_good_path(self.root, 'main'), self.runtime.old)

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding='utf-8')
        return file

    def coord_command(self, *arguments):
        args = coord.build_parser().parse_args([*arguments, '--store', str(self.store.dir)])
        with patch.object(coord, 'SCRIPT_DIR', self.root / 'scripts'):
            result, status = args.func(self.store, args)
        self.assertEqual(status, 0, result)
        return result

    def scan(self, changed_paths=()):
        return scan_restartability(
            repo_root=self.root, changed_paths=changed_paths,
            probes={'build': lambda *_: [], 'process': lambda *_: {},
                    'port': lambda *_: {'portBound': False}, 'http': lambda *_: None,
                    'pid_alive': lambda pid: pid == os.getpid(), 'in_flight': lambda *_: 0,
                    'free_ram': lambda: 999999999})

    def run_bridge(self, action='restart', caller='orchestrator', audit=None, **_):
        request = bridge.parse_args([action, '--repo-root', str(self.root), '--state-root', str(self.root),
                                     '--caller', caller])
        return bridge.execute(request, runtime=self.runtime, guard_sync=lambda *_: None, audit=audit)

    def build(self):
        self.build_count += 1
        return {'ok': True, 'fingerprint': self.runtime.new.fingerprint}

    def verify(self, **context):
        self.last_proof = verifier.verify_reflection(
            state_root=self.root, changed_paths=context['changed_paths'], build=context['build'],
            expected_fingerprint=context['expected_fingerprint'], runtime=context['runtime'],
            reflection_mode=context['reflection_mode'], identity_fn=self.runtime.identity,
            probe_fn=lambda _: self.probe_passes)
        return self.last_proof

    def run_flow(self, paths=(), **overrides):
        options = dict(state_root=self.root, debounce_sec=0, scanner_fn=self.scan, build_fn=self.build,
                       bridge_fn=self.run_bridge, verify_fn=self.verify)
        return orchestrator.orchestrate_reflection(paths, **(options | overrides))

    def test_01_auto_reflect_immediately_after_source_edit(self):
        native = verifier.verify_service_reflection

        def emulate_host(**context):
            return native(**(context | {'identity_fn': self.runtime.identity, 'probe_fn': lambda _: True}))

        with patch.object(verifier, 'verify_service_reflection', side_effect=emulate_host) as observe:
            result = self.run_flow([SOURCE], verify_fn=None)
        observe.assert_called_once()
        self.assertEqual(observe.call_args.kwargs['expected_artifact_hash'], self.runtime.new.fingerprint)
        self.assertEqual(result['stage'], VERIFIED, result)
        self.assertEqual(self.queue.status()['batches'][0]['status'], 'COMPLETED')
        self.assertEqual(self.build_count, 1)
        self.assertEqual([x[0] for x in self.runtime.actions], ['stop', 'start', 'commit'])

    def test_02_concurrent_multi_agent_edits_coalesced(self):
        other = 'main/resources/feature.yml'
        self.write(other, 'feature: true')
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(self.run_flow, [path], agent_id=actor, debounce_sec=120)
                       for path, actor in ((SOURCE, 'codex'), (other, 'devin'))]
            self.assertTrue(all(future.result()['stage'] == GATE_PENDING for future in pending))
        (batch,) = self.queue.status()['batches']
        self.assertCountEqual(batch['contributingAgents'], ['codex', 'devin'])
        self.assertCountEqual(batch['coalescedPaths'], [SOURCE, other])
        self.assertEqual(self.run_flow()['stage'], VERIFIED)
        self.assertEqual(self.build_count, 1)

    def test_03_auto_resume_reflection_after_blocking_agent_finishes(self):
        claimed = self.coord_command('claim-edit', '--worker', 'related', '--path', SOURCE)
        result = self.run_flow([SOURCE])
        self.assertEqual(result['policyState'], 'RELATED_WORK_IN_PROGRESS', result)
        self.assertEqual(self.runtime.actions, [])
        self.coord_command('release', '--id', claimed['claim']['id'])
        resumed = self.run_flow()
        self.assertEqual(resumed['batchId'], result['batchId'])
        self.assertEqual(resumed['stage'], VERIFIED, resumed)

    def test_04_normal_restart_while_unrelated_work_active(self):
        self.coord_command('claim-edit', '--worker', 'documentation', '--path', 'docs/note.md')
        scan = self.scan([SOURCE, 'docs/note.md'])
        self.assertTrue(scan['canRestartNow'], scan['blockingReasons'])
        self.assertEqual(scan['otherAgents']['nonBlockingAgents'][0]['worker'], 'documentation')
        self.assertTrue(policy.decide(scan)['autoRestartAllowed'])
        verdict = guard.restart_reflection_guard(self.root, [SOURCE, 'docs/note.md'], scanner_fn=self.scan)
        self.assertEqual(verdict['ignoredPaths'], ['docs/note.md'])
        self.assertEqual(self.run_flow([SOURCE])['stage'], VERIFIED)

    def test_05_deduplicate_concurrent_restart_requests(self):
        entered, proceed = threading.Event(), threading.Event()

        def delay():
            entered.set()
            if not proceed.wait(5):
                raise RuntimeError('restart-fixture-timeout')

        self.runtime.before_start = delay
        with ThreadPoolExecutor(max_workers=1) as pool:
            original = pool.submit(self.run_bridge)
            try:
                self.assertTrue(entered.wait(5))
                duplicate = self.run_bridge()
                self.assertEqual(duplicate['decision'], 'RESTART_IN_PROGRESS', duplicate)
            finally:
                proceed.set()
            self.assertEqual(original.result(timeout=5)['decision'], 'STARTED')
        self.assertEqual(sum(action[0] == 'start' for action in self.runtime.actions), 1)

    def test_06_reclaim_crashed_session_stale_locks_and_hold_ambiguous(self):
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        claims = [{'id': f'ce-{name}', 'worker': name, 'paths': [SOURCE], 'pid': pid,
                   'pidStart': 110, 'hostHash': coord.machine_host_hash(),
                   'acquiredAt': past, 'expiresAt': past}
                  for name, pid in (('dead', 50211), ('ambiguous', 50212))]
        state = self.write('var/central-coord/state.json', json.dumps({
            'schemaVersion': coord.SCHEMA, 'claims': claims, 'verifyQueue': [], 'portAuth': None}))
        before = state.read_bytes()
        with patch.object(coord, 'pid_state', side_effect=lambda pid: (
                ('exited', None) if pid == 50211 else ('unknown', None))):
            options = dict(devin_roots=[], probe=lambda _: {'state': 'unknown'},
                           boot_time=time.time(), listeners=lambda _: [])
            preview = reclaimer.reclaim_all(self.root, **options)
            self.assertEqual(state.read_bytes(), before)
            inspected = {row.get('id'): row for row in preview['entries'] if row['layer'] == 'central'}
            self.assertTrue(inspected['ce-dead']['reclaimable'])
            self.assertFalse(inspected['ce-ambiguous']['reclaimable'])
            reclaimer.reclaim_all(self.root, apply=True, **options)
        self.assertEqual([row['id'] for row in json.loads(state.read_bytes())['claims']], ['ce-ambiguous'])
        result = self.run_flow([SOURCE], scanner_fn=lambda changed_paths: scan_restartability(
            repo_root=self.root, changed_paths=changed_paths, skip_http=True,
            probes={'build': lambda *_: [], 'pid_alive': lambda _: None, 'free_ram': lambda: 1}))
        self.assertEqual(result['stage'], GATE_PENDING, result)
        self.assertEqual(self.runtime.actions, [])

    def test_07_preserve_healthy_running_server_on_build_failure(self):
        incumbent = self.runtime.current().copy()
        failed = self.run_flow([SOURCE], build_fn=lambda: {'ok': False, 'reason': 'synthetic-test-failed'})
        self.assertEqual(failed['policyState'], 'BUILD_FAILED')
        self.assertTrue(failed['serverKeptRunning'])
        self.assertEqual(self.runtime.current(), incumbent)
        self.assertEqual(self.runtime.actions, [])

    def test_08_rollback_to_verified_good_build_on_start_failure(self):
        self.runtime.fail_candidate = True
        result = self.run_flow([SOURCE])
        self.assertEqual(result['stage'], 'START_FAILED_ROLLBACK', result)
        self.assertTrue(result['rollbackApplied'])
        self.assertEqual(self.runtime.current()['releaseId'], self.runtime.old.release_id)
        last_good = bridge.read_json(bridge.last_good_path(self.root, 'main'))
        self.assertEqual(last_good['buildFingerprint'], self.runtime.old.fingerprint)
        self.assertIsNone(self.last_proof)

    def test_09_user_direct_bat_manual_stop_and_start_flow(self):
        directory = self.root / 'bat-ledger'

        def audit(row):
            subprocess.run([sys.executable, '-B', str(REPO / 'scripts/bat_run_ledger.py'), 'append',
                            '--bat', 'rag_bat_controller_bridge.py', '--phase', row['phase'],
                            '--runkey', row['runId'], '--lifecycle-mode', row['command'],
                            '--reason-code', row['decision'], '--manual-stop-active',
                            str(int(row['manualStopActive']))], cwd=self.root, check=True,
                           env=dict(os.environ, AWX_BATRUN_DIR=str(directory)), capture_output=True, timeout=10)

        stopped = self.run_bridge('stop', caller='user', audit=audit)
        self.assertEqual(stopped['decision'], 'STOPPED', stopped)
        self.assertTrue(stopped['manualStopActive'])
        started = self.run_bridge('start', caller='user', audit=audit)
        self.assertEqual(started['decision'], 'STARTED', started)
        self.assertFalse(started['manualStopActive'])
        rows = [json.loads(line) for path in directory.glob('*.jsonl')
                for line in path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(row['lifecycleMode'], row['manualStopActive'])
                          for row in rows if row['phase'] == 'end'], [('stop', True), ('start', False)])

        if os.name == 'nt':
            launch = self.root / 'ForceRestart-RAG.bat'
            shutil.copyfile(REPO / launch.name, launch)
            dry = subprocess.run(['cmd.exe', '/d', '/c', launch.name, '--no-pause'], cwd=self.root,
                                 env=dict(os.environ, AWX_FORCE_RESTART_DRY='1', AWX_RAG_NO_PAUSE='1'),
                                 check=True, capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=15)
            self.assertIn('[DRY]', dry.stdout)
            self.assertIn('stop_rag_stack.ps1', dry.stdout)
            self.assertIn('start_rag_stack.ps1', dry.stdout)
        self.assertFalse((self.root / 'run/g2-runtime/main.json').exists())

    def test_10_prevent_unintended_auto_start_after_manual_stop(self):
        self.assertEqual(self.run_bridge('stop', caller='user')['decision'], 'STOPPED')
        self.assertEqual(self.run_bridge()['decision'], 'MANUAL_STOP_ACTIVE')
        result = self.run_flow([SOURCE])
        self.assertEqual(result['policyState'], 'MANUAL_STOP_ACTIVE')
        self.assertEqual(self.build_count, 0)
        self.assertIsNone(self.runtime.current())
        self.assertEqual([step[0] for step in self.runtime.actions], ['stop'])

    def test_11_verify_modified_feature_reflection_and_local_public_split(self):
        self.probe_passes = False
        unverified = self.run_flow([SOURCE])
        self.assertEqual(unverified['stage'], 'SERVER_RESTARTED', unverified)
        self.assertEqual(self.last_proof['reason'], verifier.WEAK_EVIDENCE)
        self.assertEqual(deploy.compute_stage({'path': SOURCE, 'exists': True,
                                              'reflectionEvidence': self.last_proof})[0], 'SERVER_RESTARTED')
        self.probe_passes = True
        self.assertEqual(self.run_flow()['stage'], VERIFIED)
        self.assertEqual(self.build_count, 1)
        self.assertEqual(sum(step[0] == 'start' for step in self.runtime.actions), 1)
        receipt = verifier.verify_service_reflection(
            repo_root=self.root, changed_paths=[SOURCE], expected_artifact_hash=self.runtime.new.fingerprint,
            identity_fn=self.runtime.identity, probe_url='http://127.0.0.1:18180/targeted-feature',
            expected_json_field='editedFeature=true', probe_fn=lambda url: (
                {'httpStatus': 200, 'body': '{"editedFeature":true}'} if url.endswith('/targeted-feature')
                else {'httpStatus': 200, 'body': '<html>proxy</html>'}))
        path = self.write('reflection.json', json.dumps(receipt))
        doc = {'deliverables': [{'source': str(path), 'sha256': verifier.file_digest(path),
                                 'deliveries': [{'required': True, 'status': 'VERIFIED'}]}]}
        self.assertEqual(completion.check_server_reflection(self.root, doc, [SOURCE], 'main'), (VERIFIED, None))
        self.assertTrue(receipt['localReflection']['featureProbePassed'])
        self.assertEqual(receipt['publicReflection']['httpStatus'], 200)
        self.assertFalse(receipt['publicReflection']['verifiedSeparately'])
