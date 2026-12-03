import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import checkpoint_doctor as doctor
import deploy_stage_report as deploy
import rag_reflection_verifier as verifier
import task_completion_gate as gate
import vibe_chat_autorefresh as auto


class ReflectionCompletionTest(unittest.TestCase):
    SESSION = '11111111-2222-3333-4444-555555555555'
    TURN = '11111111-2222-3333-4444-666666666666'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.relative = 'main/java/Feature.java'
        self.source = self.root / self.relative
        self.source.parent.mkdir(parents=True)
        self.source.write_text('new feature', encoding='utf-8')

    def proof(self, feature=True):
        return verifier.verify_service_reflection(
            repo_root=self.root, changed_paths=[self.relative], expected_build_id='new-build',
            identity_fn=lambda target: {'pid': 61121, 'pidAlive': True, 'httpStatus': 200,
                                        'buildId': 'new-build', 'startedAt': '2090-01-01T00:00:00Z'},
            probe_fn=lambda url: feature, skip_public=True,
            build_receipt={'buildId': 'new-build',
                           'sourcePostimages': {self.relative: verifier.file_digest(self.source)}})

    def assert_task(self, proof, expected, *, changed_after_proof=False, inline_only=False,
                    live_build='new-build', live_pid=61121, task_status='completed', remaining=None):
        artifact = self.root / 'reflection.json'
        artifact.write_text(json.dumps({} if inline_only else proof), encoding='utf-8')
        digest = doctor.file_digest(artifact)
        state = gate.task_path(self.root, 'example')
        stamp = datetime.now(timezone.utc).isoformat()
        if changed_after_proof:
            self.source.write_text('later edit', encoding='utf-8')
        doc = {
            'schemaVersion': doctor.CONTINUITY_SCHEMA, 'taskId': 'example',
            'instructionRef': 'user:reflection', 'revision': 1, 'observedAt': stamp,
            'goal': 'Reflect Java edit', 'nonGoals': [], 'taskStatus': task_status, 'supersedes': None,
            'nextAction': 'Check reflection', 'accessFailures': [], 'preferenceEvents': [],
            'blockers': [], 'remaining': remaining or [],
            'deliverables': [{'id': 'reflection', 'version': 'v1', 'source': str(artifact), 'sha256': digest,
                              'deliveries': [{'method': 'file', 'environment': 'desktop', 'required': True,
                                              'destination': str(artifact), 'status': 'VERIFIED', 'evidence': {
                                                  'sha256': digest, 'version': 'v1', 'taskRevision': 1,
                                                  'environment': 'desktop', 'observedAt': stamp,
                                                  'sourcePostimages': {self.relative: doctor.file_digest(self.source)},
                                                  **({'ragReflection': proof} if inline_only else {}),
                                              }}]}],
        }
        doctor.write_contract(state, doc, expected_revision=0)
        with patch.object(verifier, 'observed_runtime', return_value={
            'pid': live_pid, 'pidAlive': True, 'httpStatus': 200, 'buildId': live_build,
        }):
            result = gate.assess(self.root, {'task': 'example', 'instruction': 'user:reflection',
                                            'environment': 'desktop', 'sources': [self.relative]})
        self.assertEqual(result['status'], expected)
        return result

    def test_completion_requires_both_checks(self):
        result = self.assert_task(self.proof(feature=False), 'VERIFYING')
        self.assertIn('PID_OR_HTTP200_ONLY_INSUFFICIENT', result['errors'])
        self.assertEqual(result['reflectionStage'], 'SERVER_RESTARTED')

    def test_verified_current_source_can_complete(self):
        result = self.assert_task(self.proof(), 'COMPLETED')
        self.assertEqual(result['reflectionStage'], 'SERVICE_REFLECTION_VERIFIED')

    def test_valid_receipt_for_prior_source_cannot_complete_new_edit(self):
        result = self.assert_task(self.proof(), 'VERIFYING', changed_after_proof=True)
        self.assertIn('REFLECTION_NOT_VERIFIED', result['errors'])

    def test_verified_receipt_cannot_complete_after_runtime_rolls_back(self):
        result = self.assert_task(self.proof(), 'VERIFYING', live_build='prior-build')
        self.assertIn('RUNNING_BUILD_NO_LONGER_MATCHES', result['errors'])

    def test_same_artifact_after_restart_requires_fresh_feature_evidence(self):
        result = self.assert_task(self.proof(), 'VERIFYING', live_pid=61122)
        self.assertIn('RUNNING_BUILD_NO_LONGER_MATCHES', result['errors'])

    def test_stop_unblocks_scheduler_before_turn_completion_only_for_owned_postimage(self):
        self.assert_task(self.proof(feature=False), 'CONTINUE', task_status='active',
                         remaining=[{'id': 'browser-verification', 'status': 'PENDING'}])
        gate.arm(self.root, 'codex', self.SESSION, self.TURN, 'example', 'user:reflection',
                 'desktop', sources=[self.relative], reflection_target='dev')
        event = {'hook_event_name': 'Stop', 'cwd': str(self.root), 'session_id': self.SESSION,
                 'turn_id': self.TURN, 'stop_hook_active': False}
        now = datetime.now(timezone.utc).timestamp()
        thread = auto.hashlib.sha256(self.SESSION.encode()).hexdigest()
        after = verifier.file_digest(self.source)
        lease = (thread, now - 3, now - 1, {self.relative.lower(): 'prior'},
                 {self.relative.lower(): after})
        with patch.object(auto, 'completed_turns', return_value={}), \
             patch.object(auto, 'lease_images', return_value=[lease]) as leases:
            self.assertEqual(gate.hook(self.root, 'codex', event)['decision'], 'block')
            def coverage(target, postimage=after):
                state = {'target': target, 'baseline': {}}
                return auto.cached_source_completion(
                    self.root, state, self.root / 'refresh.json', {self.relative},
                    {self.relative: postimage}, now - 10, now + 10)
            self.assertEqual(coverage('dev'), {self.relative})
            self.assertEqual(coverage('main'), set())
            self.assertEqual(coverage('dev', 'different'), set())
            leases.return_value = []
            self.assertEqual(coverage('dev'), set())

    def test_inline_assertions_without_a_delivered_receipt_do_not_complete(self):
        result = self.assert_task(self.proof(), 'VERIFYING', inline_only=True)
        self.assertIn('REFLECTION_NOT_VERIFIED', result['errors'])

    def test_build_and_restart_are_reported_separately(self):
        row = {'path': self.relative, 'exists': True, 'jvmStartMs': 100, 'mtimeMs': 1,
               'serverAffecting': True}
        self.assertEqual(deploy.compute_stage(row)[0], 'SOURCE_EDITED')
        self.assertEqual(deploy.compute_stage({**row, 'buildAndTestPassed': True})[0],
                         'BUILD_AND_TEST_PASSED')
        self.assertEqual(deploy.compute_stage({**row, 'reflectionPending': True})[0],
                         'PENDING_SERVER_REFLECTION')
        self.assertEqual(deploy.compute_stage({**row, 'reflectionEvidence': self.proof(False)})[0],
                         'SERVER_RESTARTED')
        self.assertEqual(deploy.compute_stage({**row, 'reflectionEvidence': self.proof()})[0],
                         'SERVICE_REFLECTION_VERIFIED')
        self.assertEqual(deploy.compute_stage({**row, 'serverAffecting': False})[0], 'SERVED')
