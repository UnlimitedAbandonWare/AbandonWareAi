"""Run-wide safety invariants using the real scenario loop, with no network."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import virtual_chat_cli as cli


class RunBudgetTest(unittest.TestCase):
    def run_cases(self, status=200):
        scenarios, _ = cli.load_scenarios()
        calls = []

        def capture(base, session, message, model):
            calls.append(message)
            return {"httpStatus": status, "answerText": "", "completed": False}

        with tempfile.TemporaryDirectory(dir=cli.REPO_ROOT / "var") as root, \
                patch.object(cli, "_sync_api_turn", side_effect=capture):
            for scenario in scenarios[:2]:
                cli.execute_scenario(scenario, {}, base_url="http://127.0.0.1:19111",
                                     run_id="budget", run_dir=Path(root), driver_mode="sync",
                                     allow_public=True, explicit_model=cli.MOCK_MODEL)
        self.assertTrue(all(x.startswith("[virtual-chat-test] ") for x in calls))
        return len(calls)

    def test_three_total_including_second_scenario(self):
        self.assertEqual(3, self.run_cases())

    def test_http_error_preserves_provider_stop(self):
        from urllib.error import HTTPError
        for code in (401, 403, 429):
            failure = HTTPError("http://127.0.0.1", code, "stop", {}, None)
            with self.subTest(code=code), patch.object(cli.urllib.request, "urlopen", side_effect=failure) as call:
                turn = cli._sync_api_turn("http://127.0.0.1", None, "fixture", cli.MOCK_MODEL)
                self.assertEqual(code, turn["httpStatus"])
                self.assertFalse(turn["completed"])
                call.assert_called_once()

    def test_stop_applies_across_scenarios(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                self.assertEqual(1, self.run_cases(code))


if __name__ == "__main__":
    unittest.main()
