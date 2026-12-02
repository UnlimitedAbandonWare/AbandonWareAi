"""R4 scoped recheck advice; synthetic metadata only, no engine actions."""
import copy
import json
import unittest
from unittest.mock import patch

import engine_preparation as engine
from test_engine_preparation import NOW, fixture, route


class SourceRecheckAdviceTest(unittest.TestCase):
    def test_changed_generation_names_only_selected_route_and_bound_proof(self):
        for tool in ("oauth-check", "db-check", "lease-scope", "coop-verify"):
            with self.subTest(tool=tool):
                item = fixture()
                item["request"]["tool"] = tool
                item["evidence"]["binding"]["tool"] = tool
                selected = {**route(), "intent": tool, "generation": "e" * 64}
                got = engine.prepare_many([item], NOW, lambda _: selected)["decisions"][0]
                self.assertEqual((got["state"], got["reason"]),
                                 ("UNKNOWN", "route_generation_mismatch"))
                self.assertEqual(got["nextAction"], "recheck_selected_route_metadata")
                self.assertEqual(got.get("recheckScope"), "selected_route_sources_and_bound_proof")
                self.assertEqual(got.get("recheckTool"), tool)
                self.assertEqual(got.get("changedSource"), "UNDETERMINED")
                self.assertFalse(got["executionAuthorized"])
                self.assertEqual(got["executionStatus"], "NOT_RUN")

    def test_other_states_keep_their_own_next_action_without_source_advice(self):
        valid = fixture()
        denied = copy.deepcopy(valid)
        denied["evidence"]["httpStatus"] = 403
        missing = copy.deepcopy(valid)
        missing["evidence"] = None
        got = engine.prepare_many([valid, denied, missing], NOW, route)["decisions"]
        self.assertEqual([x["nextAction"] for x in got],
                         ["reuse_existing_session", "stop_no_retry", "collect_current_metadata"])
        for decision in got:
            self.assertNotIn("recheckScope", decision)
            self.assertNotIn("recheckTool", decision)

    def test_changed_generation_advice_does_not_execute_or_echo_route_metadata(self):
        selected = {**route(), "generation": "e" * 64,
                    "primaryCommand": "SYNTHETIC_PRIVATE_COMMAND"}
        with patch("subprocess.run", side_effect=AssertionError("no child")), \
             patch("socket.socket", side_effect=AssertionError("no network")):
            got = engine.prepare_many([fixture()], NOW, lambda _: selected)
        decision = got["decisions"][0]
        self.assertEqual(decision["nextAction"], "recheck_selected_route_metadata")
        self.assertFalse(decision["executionAuthorized"])
        self.assertEqual(decision["runtimeState"], "UNKNOWN")
        self.assertNotIn("SYNTHETIC_PRIVATE_COMMAND", json.dumps(got))
        self.assertNotIn("e" * 64, json.dumps(got))


if __name__ == "__main__":
    unittest.main()
