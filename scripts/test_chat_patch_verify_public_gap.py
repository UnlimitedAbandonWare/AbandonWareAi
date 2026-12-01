#!/usr/bin/env python3
"""Unit tests for chat_patch_verify_cycle.public_release_gap and the
receipt's publicReleaseGap field.

All subprocess and HTTP surfaces are faked; nothing here touches a live
service port (18180/18181/18182/18190/18191/18192/19950), a real Gradle
build, or the network. Temporary roots stand in for the repo.
"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

try:
    from test_chat_patch_verify_cycle import (
        FakeRunner, base_handler, cycle, http_up, make_cfg, ok, result,
        write_jar)
except ModuleNotFoundError:
    from pathlib import Path as _Path
    import sys as _sys
    _scripts_dir = str(_Path(__file__).resolve().parent)
    if _scripts_dir not in _sys.path:
        _sys.path.insert(0, _scripts_dir)
    from test_chat_patch_verify_cycle import (
        FakeRunner, base_handler, cycle, http_up, make_cfg, ok, result,
        write_jar)


JAR_SHA = hashlib.sha256(b'fake-boot-jar-bytes').hexdigest()


class PublicReleaseGapFunctionTest(unittest.TestCase):
    def test_missing_either_side_is_not_observed(self):
        self.assertEqual(cycle.public_release_gap(None, 'a' * 20),
                         'NOT_OBSERVED')
        self.assertEqual(cycle.public_release_gap('a' * 64, None),
                         'NOT_OBSERVED')
        self.assertEqual(cycle.public_release_gap('', ''), 'NOT_OBSERVED')

    def test_identical_hashes_match(self):
        sha = 'f' * 64
        self.assertEqual(cycle.public_release_gap(sha, sha), 'MATCH')

    def test_boot_release_name_prefix_matches_candidate(self):
        sha = '0123456789abcdef' * 4
        self.assertEqual(cycle.public_release_gap(sha, 'boot-' + sha[:20]),
                         'MATCH')

    def test_different_hashes_are_public_stale(self):
        self.assertEqual(cycle.public_release_gap('a' * 64, 'b' * 64),
                         'PUBLIC_STALE')
        self.assertEqual(cycle.public_release_gap('a' * 64,
                                                  'boot-' + 'b' * 20),
                         'PUBLIC_STALE')

    def test_non_hash_served_identity_is_not_observed(self):
        self.assertEqual(cycle.public_release_gap('a' * 64, 'mutable-dev'),
                         'NOT_OBSERVED')
        self.assertEqual(cycle.public_release_gap('a' * 64, 'boot-'),
                         'NOT_OBSERVED')
        self.assertEqual(cycle.public_release_gap('a' * 64, 'zzz-not-hex'),
                         'NOT_OBSERVED')


class ReceiptPublicGapTest(unittest.TestCase):
    def run_cycle(self, tmp, target='main', verify_only=False,
                  status_release=None):
        cfg = make_cfg(tmp, target=target, verify_only=verify_only)
        base = base_handler(tmp)

        def handler(argv):
            if 'check-role' in argv:
                return ok({'status': 'ok', 'allowed': True})
            if 'manage.py' in ' '.join(argv) and 'status' in argv:
                doc = {'main': {'pid': 333, 'alive': True, 'ready': True},
                       'dev': {'pid': 333, 'alive': True, 'ready': True}}
                if status_release:
                    doc[target]['release'] = status_release
                return ok(doc)
            if 'promote' in argv and target == 'main':
                outcome = base(argv)
                if status_release == 'stale-public':
                    proof = json.loads(outcome['stdout'])
                    proof['browserVerify']['jarSha256'] = '0' * 64
                    return ok(proof)
                return outcome
            return base(argv)

        runner = FakeRunner(handler)
        return cycle.run_cycle(cfg, runner=runner, http=http_up,
                               env={'AWX_EXEC_ROLE': 'coordinator'})

    def test_receipt_marks_match_from_transaction_public_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = self.run_cycle(tmp,
                                     status_release='boot-' + JAR_SHA[:20])
            self.assertEqual(receipt['verdict'], 'PASS', receipt['steps'])
            self.assertEqual(receipt['publicReleaseGap'], 'MATCH')

    def test_receipt_rejects_transaction_proof_for_other_jar(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = self.run_cycle(tmp,
                                     status_release='stale-public')
            self.assertEqual(receipt['verdict'], 'FAIL')
            self.assertEqual(receipt['publicReleaseGap'], 'PUBLIC_STALE')

    def test_verify_only_receipt_omits_gap_without_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = self.run_cycle(tmp, verify_only=True,
                                     status_release='boot-' + 'a' * 20)
            self.assertEqual(receipt['verdict'], 'PASS', receipt['steps'])
            self.assertNotIn('publicReleaseGap', receipt)

    def test_receipt_dev_omits_gap_without_deployment_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = self.run_cycle(tmp, target='dev', status_release='mutable-dev')
            self.assertEqual(receipt['verdict'], 'PASS', receipt['steps'])
            self.assertNotIn('publicReleaseGap', receipt)


class AuditedCandidatePublicProofTest(unittest.TestCase):
    """Regression: the audited pinned main candidate must reject a public
    browser proof whose jarSha256 matches the pinned jar but whose buildId
    belongs to a different release."""

    def test_same_sha_wrong_build_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = 'audited-public-gap'
            source = root / 'main/resources/trace.js'
            source.parent.mkdir(parents=True)
            source.write_text('fixed trace', encoding='utf-8')
            jar = root / 'fixture.jar'
            sha = write_jar(jar)
            release = root / 'run/g2-runtime/releases' / ('boot-' + sha[:20])
            release.mkdir(parents=True)
            jar.replace(release / 'app.jar')
            cycle.save_json(release / 'manifest.json',
                            {'kind': 'verified-boot-jar', 'jarSha256': sha})
            browser = 'var/chat-browser-verify/candidate-proof.json'
            cycle.save_json(root / browser,
                            {'verdict': 'PASS',
                             'url': 'http://127.0.0.1:19950/chat',
                             'heartbeat': {'match': True,
                                           'runtimeRelease': {'buildId': 'fixture'}},
                             'freshness': {'fresh': True}})
            handoff = root / 'data/agent-handoff/codex-autonomy' / task
            start = '2026-11-26T00:00:00+00:00'
            cycle.save_json(handoff / 'journal.json',
                            {'taskId': task, 'status': 'closed',
                             'startedAtUtc': start, 'endedAtUtc': start})
            cycle.save_json(handoff / 'source-hashes.json',
                            [{'path': 'main/resources/trace.js',
                              'postSha256': cycle.sha256_file(source)}])
            cycle.save_json(handoff / 'verification.json',
                            {'task': task,
                             'sourceHashList': 'source-hashes.json',
                             'release': {'jarSha256': sha,
                                         'buildId': 'fixture',
                                         'candidateReceipt': browser},
                             'checks': {'java': {'total': 3, 'passed': 3},
                                        'candidateBrowser': 'PASS'}})
            cfg = make_cfg(tmp, target='main',
                           extra=('--audited-candidate', task,
                                  '--expected-jar-sha256', sha))
            base = base_handler(tmp)

            def handler(argv):
                if 'promote' in argv:
                    outcome = base(argv)
                    proof = json.loads(outcome['stdout'])
                    proof['browserVerify']['jarSha256'] = sha
                    proof['browserVerify']['buildId'] = 'foreign-release-build'
                    return ok(proof)
                return base(argv)

            runner = FakeRunner(handler)
            receipt = cycle.run_cycle(
                cfg, runner=runner, http=http_up,
                env={'AWX_EXEC_ROLE': 'coordinator'})
            self.assertEqual(receipt['verdict'], 'FAIL', receipt['steps'])
            self.assertEqual(receipt['classification'],
                             'transaction-public-build-id-mismatch')
            self.assertEqual(receipt['publicReleaseGap'], 'MATCH')
            browser_step = next(s for s in receipt['steps']
                                if s['name'] == 'browser')
            self.assertEqual(browser_step['status'], 'FAIL')
            self.assertEqual(browser_step['reason'],
                             'transaction-public-build-id-mismatch')
            self.assertFalse(runner.find('gradlew.bat'))


if __name__ == '__main__':
    unittest.main()
