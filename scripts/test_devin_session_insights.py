import json
from pathlib import Path
import tempfile
import unittest

from scripts.orch.devin_session_hub import session_insights


class DevinSessionInsightsTest(unittest.TestCase):
    def insights(self, *records):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for number, record in enumerate(records):
                run_id = f"run-{number:02d}"
                run_dir = root / "sub" / "runs" / run_id
                run_dir.mkdir(parents=True)
                (run_dir / "sub-run.json").write_text(
                    json.dumps({"id": run_id, "state": "DONE", **record}), encoding="utf-8"
                )
            return session_insights(root, sub_root=root / "sub", dispatch_root=root / "dispatch")

    def test_exact_registry_hash_and_full_goals_are_counted_independently(self):
        common = "Inspect the existing adapter contract and verify change isolation in the development checkout. "
        goal = common + "Confirm export integration for alpha."
        result = self.insights(
            {"goal": goal, "hash": "a" * 64},
            {"goal": goal, "hash": "a" * 64},
            {"goal": goal, "hash": "b" * 64},
            {"goal": common + "Confirm export integration for beta.", "hash": "c" * 64},
            {"goal": goal, "hash": "brief-import"},
            {"goal": goal, "hash": "brief-import"},
            {"goal": goal},
        )
        self.assertEqual(result["duplicateExtraRuns"], 1)
        self.assertEqual(result["exactSpecDuplicates"], 1)
        self.assertEqual(result["goalPrefixOverlap"], 1)

    def test_goal_prefix_overlap_alone_does_not_trigger_duplicate_advice(self):
        common = "Inspect the existing adapter contract and verify change isolation in the development checkout. "
        result = self.insights(*({"goal": common + f"Confirm integration for {i}."} for i in range(3)))
        self.assertFalse(any("skip duplicate" in r for r in result["actionableRecommendations"]))
        self.assertEqual(result["goalPrefixOverlap"], 2)
        self.assertEqual(result["exactSpecDuplicates"], 0)

    def test_original_brief_file_hash_is_not_a_registered_spec_hash(self):
        original_brief = {"access": "original-brief", "hash": "f" * 64,
                          "goal": "Execute the original validated brief."}
        result = self.insights(original_brief, original_brief)
        self.assertEqual(result["exactSpecDuplicates"], 0)

    def test_fallback_insights_distinguish_closed_exit_and_verification_pending_by_provider(self):
        junie = {"state": "NEEDS_CONFIRM", "reason": "fallback_exited",
                 "fallback": {"provider": "junie", "outcome": "exited", "exit": 0}}
        sol = {"state": "NEEDS_CONFIRM", "reason": "fallback_exited", "fallbackProvider": "sol",
               "fallback": {"outcome": "exited", "exit": 1}}
        unrelated = {"state": "NEEDS_CONFIRM", "reason": "fallback_exited",
                     "fallback": {"provider": "unclassified-provider", "exit": 0}}
        verified_sol = {"state": "DONE", "reason": "verified",
                        "fallback": {"provider": "sol", "outcome": "exited", "exit": 0}}
        result = self.insights(junie, sol, unrelated, verified_sol)
        self.assertFalse(any("mcp_cli" in r for r in result["actionableRecommendations"]))
        self.assertEqual(result["fallbackOutcomesByProvider"], {
            "junie": {"exited": 1, "awaitingVerification": 1},
            "sol": {"exited": 2, "awaitingVerification": 0},
            "unknown": {"exited": 1, "awaitingVerification": 1},
        })
        mcp = {"state": "NEEDS_CONFIRM", "reason": "fallback_exited",
               "fallback": {"provider": "mcp_cli", "outcome": "exited", "exit": 1}}
        result_with_mcp = self.insights(junie, mcp)
        self.assertEqual(result_with_mcp["fallbackOutcomesByProvider"]["mcp_cli"],
                         {"exited": 1, "awaitingVerification": 0})
        self.assertTrue(any("mcp_cli" in r for r in result_with_mcp["actionableRecommendations"]))
