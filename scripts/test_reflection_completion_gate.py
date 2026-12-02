import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import checkpoint_doctor as doctor
import deploy_stage_report as deploy
import rag_reflection_verifier as verifier
import task_completion_gate as gate


class ReflectionCompletionTest(unittest.TestCase):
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
            probe_fn=lambda url: feature, skip_public=True)

    def assert_task(self, proof, expected, *, changed_after_proof=False, inline_only=False):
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
            'goal': 'Reflect Java edit', 'nonGoals': [], 'taskStatus': 'completed', 'supersedes': None,
            'nextAction': 'Check reflection', 'accessFailures': [], 'preferenceEvents': [],
            'blockers': [], 'remaining': [],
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
