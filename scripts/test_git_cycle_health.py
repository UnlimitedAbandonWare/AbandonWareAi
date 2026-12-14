import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import git_cycle_health as health
from test_git_auto_commit_orchestrator import make_repo, write


class HealthTest(unittest.TestCase):
    def test_legacy_snapshot_warning(self):
        result = health.health(health.gate.CANONICAL.resolve().parent / "main")
        self.assertEqual(result["outcome"], "legacy-snapshot")
        self.assertIn("2025-08-28", result["warning"])

    def test_health_has_read_only_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write(repo, ".git/index.lock", "fixture lock")
            write(repo, "var/git-autocommit/daily/2026-12-01.json", json.dumps({
                "outcome": "deferred", "dryRun": False,
                "units": [{"deferred": "index-lock"}, {"outcome": "committed"}, {"deferred": "secret-scan-blocked"}]
            }))
            write(repo, "var/git-autocommit/daily/2026-11-30.json", json.dumps({"outcome": "noop"}))
            with (patch.object(health, "scheduled_state", return_value="Ready"),
                  patch.object(health, "ownership", return_value=(set(), {"active": 2}, 1))):
                result = health.health(repo)
            self.assertTrue(result["indexLocked"])
            self.assertEqual(result["branch"], "codex/test-cycle")
            self.assertEqual(result["leaseCounts"], {"active": 2})
            self.assertEqual(result["scheduledTask"], {"name": "AWX-DailyGitAutoCommit", "state": "Ready"})
            self.assertFalse(result["publish"]["ready"])
            self.assertEqual(result["latestDaily"]["outcome"], "deferred")
            self.assertEqual(result["latestDaily"]["unitDeferredReasons"], ["index-lock", "secret-scan-blocked"])
            self.assertEqual((repo / ".git/index.lock").read_text(encoding="utf-8"), "fixture lock")

    def test_scheduled_state_distinguishes_missing_from_access_denied(self):
        class FakeCompleted:
            def __init__(self, out):
                self.returncode = 0
                self.stdout = out

        with patch.object(health, "run", return_value=FakeCompleted(b"Unknown\r\n")):
            self.assertEqual(health.scheduled_state(Path(".")), "Unknown")
        with patch.object(health, "run", return_value=FakeCompleted(b"Missing\r\n")):
            self.assertEqual(health.scheduled_state(Path(".")), "Missing")


if __name__ == "__main__":
    unittest.main()
