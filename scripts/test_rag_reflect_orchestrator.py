import unittest
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from rag_reflect_orchestrator import ROOT, _bridge, _reclaim, orchestrate_reflection


class ReflectOrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.build = Mock(return_value={'ok': True, 'fingerprint': 'build-a'})
        self.scan = Mock(return_value={'state': 'RESTART_READY'})
        self.bridge = Mock(return_value={'started': True, 'ready': True, 'pid': 42})
        self.verify = Mock(return_value={'fingerprintMatch': True, 'featureProbePassed': True})

    def run_reflection(self, paths=('main/java/A.java',), **kwargs):
        options = dict(state_root=self.temp.name, debounce_sec=0, clock_fn=lambda: self.now,
                       scanner_fn=self.scan, build_fn=self.build, bridge_fn=self.bridge,
                       verify_fn=self.verify)
        options.update(kwargs)
        return orchestrate_reflection(paths, **options)

    def test_docs_and_dry_run_are_side_effect_free(self):
        result = self.run_reflection(('docs/README.md',))
        self.assertEqual(result['stage'], 'NO_RESTART_REQUIRED')
        self.assertFalse(result['reflectionRequired'])
        result = self.run_reflection(dry_run=True)
        self.assertTrue(result['reflectionRequired'])
        self.build.assert_not_called()
        self.bridge.assert_not_called()
        self.assertEqual(self.run_reflection(())['stage'], 'NO_RESTART_REQUIRED')

    def test_build_failure_keeps_server_and_never_stops_it(self):
        self.build.return_value = {'ok': False, 'blockerReasons': ['test-failed']}
        result = self.run_reflection()
        self.assertEqual(result['stage'], 'BUILD_FAILED')
        self.assertEqual(result['policyState'], 'BUILD_FAILED')
        self.assertTrue(result['serverKeptRunning'])
        self.assertIn('test-failed', result['blockerReasons'])
        self.bridge.assert_not_called()

    def test_manual_stop_and_active_restart_do_not_start_server(self):
        for state in ('MANUAL_STOP_ACTIVE', 'RESTART_IN_PROGRESS'):
            self.scan.return_value = {'state': state}
            with self.subTest(state=state):
                result = self.run_reflection()
                self.assertEqual(result['stage'], 'PENDING_SERVER_REFLECTION')
                self.assertEqual(result['policyState'], state)
        self.bridge.assert_not_called()

    def test_stale_lock_is_reclaimed_then_rescanned_then_deferred_work_resumes(self):
        self.scan.side_effect = [{'state': 'EXPIRED_LOCK_RECLAIMABLE'},
                                 {'state': 'RELATED_WORK_IN_PROGRESS'},
                                 {'state': 'RESTART_READY'}]
        reclaim = Mock(return_value={'reclaimed': True})
        first = self.run_reflection(reclaim_fn=reclaim)
        self.assertEqual(first['policyState'], 'RELATED_WORK_IN_PROGRESS')
        reclaim.assert_called_once()
        self.bridge.assert_not_called()
        self.now += timedelta(seconds=20)
        result = self.run_reflection((), reclaim_fn=reclaim)
        self.assertEqual(result['stage'], 'SERVICE_REFLECTION_VERIFIED')
        self.assertEqual(self.scan.call_count, 3)
        self.bridge.assert_called_once()

    def test_hot_reload_false_positive_falls_back_to_bat_and_reverifies(self):
        hot = Mock(return_value={'ok': True, 'pid': 41})
        self.verify.side_effect = [{'fingerprintMatch': True, 'featureProbePassed': False},
                                   {'fingerprintMatch': True, 'featureProbePassed': True}]
        result = self.run_reflection(hot_reload_fn=hot)
        self.assertEqual(result['stage'], 'SERVICE_REFLECTION_VERIFIED')
        self.assertEqual(result['reflectionMode'], 'BAT_RESTART')
        hot.assert_called_once()
        self.bridge.assert_called_once()
        self.assertEqual(self.verify.call_count, 2)

    def test_hot_reload_verified_only_after_build_and_scan(self):
        order = Mock()
        order.attach_mock(self.build, 'build')
        order.attach_mock(self.scan, 'scan')
        order.attach_mock(self.verify, 'verify')
        hot = Mock(return_value={'ok': True})
        order.attach_mock(hot, 'hot')
        result = self.run_reflection(hot_reload_fn=hot)
        self.assertEqual(result['reflectionMode'], 'HOT_RELOAD_VERIFIED')
        self.assertEqual([c[0] for c in order.mock_calls], ['build', 'scan', 'hot', 'verify'])
        self.bridge.assert_not_called()

    def test_start_failure_reports_only_observed_rollback_and_disables_retry(self):
        self.bridge.return_value = {'startFailed': True, 'rollbackApplied': True}
        result = self.run_reflection()
        self.assertEqual(result['policyState'], 'START_FAILED_ROLLBACK')
        self.assertTrue(result['rollbackApplied'])
        self.assertFalse(result['retryable'])
        self.run_reflection(())
        self.bridge.assert_called_once()
        self.verify.assert_not_called()

    def test_pid_and_http_200_are_insufficient_then_resume_verification_only(self):
        self.verify.return_value = {'pid': 42, 'httpStatus': 200, 'verified': True}
        self.assertEqual(self.run_reflection()['stage'], 'SERVER_RESTARTED')
        self.verify.return_value = {'fingerprintMatch': True, 'featureProbePassed': True}
        self.assertEqual(self.run_reflection(())['stage'], 'SERVICE_REFLECTION_VERIFIED')
        self.bridge.assert_called_once()
        self.build.assert_called_once()

    def test_blocker_escalation_does_not_get_bypassed_by_another_edit(self):
        self.scan.return_value = {'state': 'TRANSIENT_CONFLICT', 'blockerReasons': ['port-wait']}
        first = self.run_reflection(max_attempts=2)
        self.assertEqual(first['attemptCount'], 1)
        second = self.run_reflection((), max_attempts=2)
        self.assertEqual(second['stage'], 'ORCHESTRATOR_REJUDGMENT_REQUIRED')
        self.assertEqual(second['blockerReasons'], ['port-wait'])
        self.scan.return_value = {'state': 'RESTART_READY'}
        third = self.run_reflection(('main/java/B.java',), max_attempts=2)
        self.assertEqual(third['stage'], 'ORCHESTRATOR_REJUDGMENT_REQUIRED')
        self.bridge.assert_not_called()

    def test_bridge_passes_incumbent_to_previous_build(self):
        captured = {}

        class FakeManager:
            def stage_boot_jar(self, jar, fingerprint):
                from pathlib import Path
                return Path('staged-release-1')

        def fake_previous_build(runtime, path, incumbent):
            captured['incumbent'] = incumbent
            captured['path'] = path
            return None

        def fake_execute(request, runtime=None):
            runtime.manager = FakeManager()
            runtime.current = lambda owners=None: {'pid': 99999, 'ready': True, 'release': 'r-prev'}
            try:
                runtime.build()
            except Exception as exc:
                captured['exc'] = str(exc)
            return {'stopAttempted': False, 'decision': 'STALE_BUILD'}

        build = {'jar': 'build/libs/app.jar', 'sourceFingerprints': ['fp1']}
        with patch('chat_patch_verify_cycle.source_fingerprints', return_value=['fp1']), \
             patch('rag_bat_controller_bridge.previous_build', side_effect=fake_previous_build), \
             patch('rag_bat_controller_bridge.execute', side_effect=fake_execute):
            result = _bridge(ROOT, 'main', build, 'fp1')
        self.assertEqual(captured['incumbent'], {'pid': 99999, 'ready': True, 'release': 'r-prev'})
        self.assertEqual(result['decision'], 'LAST_GOOD_BUILD_UNAVAILABLE')

    def test_resumed_verification_preserves_feature_probe(self):
        probe_spec = {'url': 'http://127.0.0.1:18180/chat', 'expectedSubstring': 'ok-v2'}
        self.build.return_value = {'ok': True, 'fingerprint': 'build-a', 'featureProbe': probe_spec}
        captured = []

        def verify_cb(**kwargs):
            captured.append(kwargs.get('build'))
            if len(captured) == 1:
                return {'fingerprintMatch': True, 'featureProbePassed': False}
            return {'fingerprintMatch': True, 'featureProbePassed': True}

        first = self.run_reflection(verify_fn=verify_cb)
        self.assertEqual(first['stage'], 'SERVER_RESTARTED')
        second = self.run_reflection((), verify_fn=verify_cb)
        self.assertEqual(second['stage'], 'SERVICE_REFLECTION_VERIFIED')
        self.assertEqual(captured[1].get('featureProbe'), probe_spec)

    def test_reclaim_syncs_ttl_expired_claim_and_preserves_ambiguous(self):
        import json
        from pathlib import Path
        root = Path(self.temp.name)
        coord_dir = root / 'var/central-coord'
        coord_dir.mkdir(parents=True)
        real_now = datetime.now(timezone.utc)
        expired_iso = (real_now - timedelta(minutes=5)).isoformat()
        future_iso = (real_now + timedelta(minutes=20)).isoformat()
        (coord_dir / 'state.json').write_text(json.dumps({'claims': [
            {'id': 'ce-expired', 'worker': 'dead-worker', 'pid': None, 'paths': ['scripts/x.py'], 'expiresAt': expired_iso},
            {'id': 'ce-ambig', 'worker': 'live-or-unknown', 'pid': None, 'paths': ['scripts/y.py'], 'expiresAt': future_iso},
        ]}), encoding='utf-8')
        res = _reclaim(root)
        self.assertTrue(res['reclaimed'])
        remaining = json.loads((coord_dir / 'state.json').read_text(encoding='utf-8'))['claims']
        self.assertEqual([c['id'] for c in remaining], ['ce-ambig'])
