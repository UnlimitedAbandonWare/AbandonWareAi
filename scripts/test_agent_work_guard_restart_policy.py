import tempfile
import unittest
from pathlib import Path

import agent_work_guard as guard


class RestartGuardTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_all_callers_share_policy_and_manual_stop_has_priority(self):
        for agent in ('codex', 'agy', 'devin', 'orchestrator'):
            with self.subTest(agent=agent):
                result = guard.restart_reflection_guard(
                    self.root, ['main/java/Feature.java'], agent=agent,
                    scanner_fn=lambda **_: {'manualStopActive': True, 'canRestartNow': True})
                self.assertFalse(result['policy']['autoRestartAllowed'])
                self.assertEqual(result['policy']['state'], 'MANUAL_STOP_ACTIVE')
                self.assertEqual(result['stage'], 'PENDING_SERVER_REFLECTION')

    def test_nonblocking_work_does_not_need_restart_or_scan(self):
        def unexpected(**_):
            self.fail('unrelated work invoked restart scanner')

        result = guard.restart_reflection_guard(
            self.root, ['docs/note.md', 'src/test/java/sample/FeatureTest.java'], scanner_fn=unexpected)
        self.assertFalse(result['reflectionRequired'])
        self.assertEqual(result['stage'], 'NO_RESTART_REQUIRED')

    def test_lifecycle_guard_identifies_bridge_actuation_but_not_dry_run_or_status(self):
        self.assertTrue(guard.port_guard_kind('python -B scripts/rag_bat_controller_bridge.py restart'))
        self.assertFalse(guard.port_guard_kind('python -B scripts/rag_bat_controller_bridge.py status'))
        self.assertFalse(guard.port_guard_kind('python -B scripts/rag_bat_controller_bridge.py restart --dry-run'))
