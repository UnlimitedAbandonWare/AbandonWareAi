from pathlib import Path
import unittest

import dot_tool_pick as picker


class RoutingTest(unittest.TestCase):
    def test_autocommit_routes_to_verified_dry_run(self):
        repo = Path(__file__).resolve().parents[1]
        for ask in ("conditional auto-commit", "AWX-DailyGitAutoCommit status", "git_auto_commit_orchestrator"):
            with self.subTest(ask=ask):
                result = picker.pick(repo, ask)
                self.assertEqual(result["intent"], "conditional-auto-commit")
                self.assertEqual(result["skill"]["name"], "demo1-conditional-auto-commit")
                self.assertIn("--dry-run", result["primaryCommand"])
                self.assertTrue(result["verifiedExisting"])
        self.assertEqual(picker.pick(repo, "git commit")['intent'], "conditional-commit")


if __name__ == "__main__":
    unittest.main()
