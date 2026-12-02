import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

if __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import rag_reflection_verifier as verifier


class ReflectionVerifierTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = 'main/java/Feature.java'
        path = self.root / self.source
        path.parent.mkdir(parents=True)
        content = b'edited feature'
        path.write_bytes(content)
        self.build_images = {self.source: hashlib.sha256(content).hexdigest()}
        self.receipt = self.root / 'var/rag-launcher/last-good-build.json'
        self.receipt.parent.mkdir(parents=True)
        self.write_build_receipt(buildId='new-build', sourcePostimages=self.build_images)
        self.local = 'http://127.0.0.1:18180'
        self.live = {'pid': 50321, 'pidAlive': True, 'httpStatus': 200,
                     'buildId': 'new-build', 'startedAt': '2090-01-01T00:00:00Z'}

    def verify(self, **overrides):
        args = dict(repo_root=self.root, changed_paths=[self.source], expected_build_id='new-build',
                    identity_fn=lambda target: self.live, probe_url=self.local + '/feature',
                    probe_fn=lambda url: {'httpStatus': 200, 'body': '{"feature":{"enabled":true}}'},
                    expected_json_field='feature.enabled=true', skip_public=True)
        return verifier.verify_service_reflection(**(args | overrides))

    def write_build_receipt(self, **fields):
        self.receipt.write_text(json.dumps(fields), encoding='utf-8')

    def test_pid_or_200_cannot_complete_and_uses_restart_evidence(self):
        report = self.verify(expected_build_id='other', expected_json_field=None)
        self.assertFalse(report['verified'])
        self.assertEqual(report['stage'], 'SERVER_RESTARTED')
        self.assertEqual(report['reason'], 'PID_OR_HTTP200_ONLY_INSUFFICIENT')
        self.live['startedAt'] = '2000-01-01T00:00:00Z'
        report = self.verify(expected_build_id='other')
        self.assertEqual(report['stage'], 'PENDING_SERVER_REFLECTION')

    def test_fingerprint_and_typed_feature_are_required(self):
        report = self.verify()
        self.assertTrue(report['verified'])
        self.assertEqual(report['schemaVersion'], 'awx.rag_reflection_verify.v1')
        self.assertEqual(report['stage'], 'SERVICE_REFLECTION_VERIFIED')
        self.assertTrue(report['localReflection']['fingerprintMatched'])
        self.assertTrue(report['localReflection']['featureProbePassed'])
        self.assertFalse(self.verify(expected_json_field='feature.enabled=1')['verified'])
        self.assertFalse(self.verify(expected_json_field='feature.missing')['verified'])
        self.assertFalse(self.verify(expected_json_field=None, expected_substring='missing')['verified'])

    def test_running_build_id_mismatch_blocks_a_passing_feature(self):
        self.live['buildId'] = 'old-build'
        report = self.verify()
        self.assertTrue(report['featureProbePassed'])
        self.assertFalse(report['fingerprintMatched'])
        self.assertFalse(report['verified'])
        self.assertEqual(report['stage'], 'SERVER_RESTARTED')

    def test_even_a_successful_probe_needs_an_expected_build(self):
        self.receipt.unlink()
        report = self.verify(expected_build_id=None)
        self.assertTrue(report['featureProbePassed'])
        self.assertFalse(report['fingerprintMatched'])
        self.assertFalse(report['verified'])

    def test_last_good_receipt_must_cover_the_current_source_postimage(self):
        self.write_build_receipt(buildId='new-build')
        self.assertFalse(self.verify(expected_build_id=None)['fingerprintMatched'])
        self.write_build_receipt(buildId='new-build', sourcePostimages=self.build_images)
        self.assertTrue(self.verify(expected_build_id=None)['verified'])

    def test_source_edited_after_build_cannot_verify_even_with_explicit_build_id(self):
        (self.root / self.source).write_bytes(b'edit after the build')
        for build_id in ('new-build', None):
            with self.subTest(explicit=build_id is not None):
                report = self.verify(expected_build_id=build_id)
                self.assertTrue(report['featureProbePassed'])
                self.assertFalse(report['verified'])
                self.assertNotEqual(report['stage'], 'SERVICE_REFLECTION_VERIFIED')
                self.assertEqual(report['reason'], 'SOURCE_POSTIMAGE_CHANGED')

    def test_source_postimages_from_a_different_build_do_not_count(self):
        self.write_build_receipt(buildId='different-build', sourcePostimages=self.build_images)
        report = self.verify()
        self.assertTrue(report['fingerprintMatched'])
        self.assertTrue(report['featureProbePassed'])
        self.assertFalse(report['verified'])

    def test_matching_ids_and_feature_need_build_bound_source_evidence(self):
        self.receipt.unlink()
        report = self.verify()
        self.assertTrue(report['fingerprintMatched'])
        self.assertTrue(report['featureProbePassed'])
        self.assertFalse(report['verified'])
        self.assertEqual(report['reason'], 'SOURCE_BUILD_EVIDENCE_UNAVAILABLE')

    def test_explicit_build_receipt_accepts_cycle_source_fingerprints(self):
        from chat_patch_verify_cycle import source_fingerprints

        source, packaged = source_fingerprints(self.root)
        receipt = self.root / 'build.json'
        receipt.write_text(json.dumps({'buildId': 'cycle-label', 'sha256': 'a' * 64,
                                      'sourceSha256': source, 'packagedDigestsSha256': packaged}), encoding='utf-8')
        self.live['artifactHash'] = 'a' * 64
        report = self.verify(expected_build_id=None, expected_artifact_hash='a' * 64, build_receipt=receipt)
        self.assertTrue(report['verified'])

    def test_public_reachability_is_measured_independently(self):
        report = self.verify(skip_public=False)
        self.assertTrue(report['verified'])
        self.assertEqual(report['publicReflection']['httpStatus'], 200)
        self.assertFalse(report['publicReflection']['verifiedSeparately'])
        self.assertFalse(self.verify()['publicReflection']['checked'])

    def test_public_response_can_prove_its_own_build_and_feature(self):
        self.live['buildId'] = 'old-build'

        def probe(url):
            return {'httpStatus': 200, 'body': {
                'awx': {'buildId': 'new-build'}, 'feature': {'enabled': url == verifier.PUBLIC_URL},
            }}

        report = self.verify(skip_public=False, probe_fn=probe)
        self.assertFalse(report['verified'])
        self.assertFalse(report['localReflection']['featureProbePassed'])
        self.assertTrue(report['publicReflection']['verifiedSeparately'])

    def test_stale_source_invalidates_public_reflection_even_when_response_matches(self):
        (self.root / self.source).write_bytes(b'edit after the build')
        report = self.verify(skip_public=False, probe_fn=lambda url: {'httpStatus': 200, 'body': {
            'awx': {'buildId': 'new-build'}, 'feature': {'enabled': True},
        }})
        self.assertTrue(report['publicReflection']['reachable'])
        self.assertFalse(report['publicReflection']['verifiedSeparately'])

    def test_cross_origin_feature_cannot_verify_local(self):
        calls = []
        report = self.verify(probe_url='https://example.invalid/feature',
                             probe_fn=lambda url: calls.append(url))
        self.assertFalse(report['verified'])
        self.assertEqual(calls, [])

    def test_runtime_identity_change_during_feature_probe_invalidates_result(self):
        def changed(url):
            self.live['pid'] += 1
            return {'httpStatus': 200, 'body': '{"feature":{"enabled":true}}'}

        report = self.verify(probe_fn=changed)
        self.assertFalse(report['verified'])
        self.assertFalse(report['fingerprintMatched'])

    def test_orchestrator_alias_uses_expected_artifact_and_returns_flat_proof(self):
        from chat_patch_verify_cycle import source_fingerprints

        self.live['artifactHash'] = 'a' * 64
        build = {'sha256': 'a' * 64, 'sourceFingerprints': list(source_fingerprints(self.root))}

        def verify_build():
            return verifier.verify_reflection(
                state_root=self.root, changed_paths=[self.source], expected_fingerprint='a' * 64,
                build=build, identity_fn=lambda target: self.live, probe_fn=lambda url: True)

        report = verify_build()
        self.assertTrue(report['verified'])
        self.assertTrue(report['fingerprintMatched'])
        self.assertTrue(report['featureProbePassed'])
        (self.root / self.source).write_bytes(b'edit after orchestrator build')
        self.assertFalse(verify_build()['verified'])

    def test_source_edit_during_probe_invalidates_evidence(self):
        def changed(url):
            (self.root / self.source).write_text('another edit', encoding='utf-8')
            return {'httpStatus': 200, 'body': '{"feature":{"enabled":true}}'}

        report = self.verify(probe_fn=changed)
        self.assertFalse(report['verified'])
        self.assertEqual(report['reason'], 'SOURCE_POSTIMAGE_CHANGED')
