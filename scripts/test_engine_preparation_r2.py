import copy, io, json, sys, unittest
from unittest.mock import patch
import test_engine_preparation as baseline
from test_engine_preparation import NOW, fixture, route

class R2CheckFieldsTest(unittest.TestCase):
    setUp = baseline.PreparationTest.setUp
    run_item = baseline.PreparationTest.run_item

    def test_r2_each_mismatch_lists_only_its_field(self):
        alternatives = {"tool": "devin-dispatch", "provider": "SYNTHETIC_PROVIDER_LABEL",
                        "account": "d" * 64, "session": "e" * 64,
                        "generation": "f" * 64, "scopes": ["SYNTHETIC_SCOPE_LABEL"],
                        "model": "SYNTHETIC_MODEL_LABEL", "mode": "rag"}
        for field, value in alternatives.items():
            with self.subTest(field=field):
                item = copy.deepcopy(self.item)
                item["evidence"]["binding"][field] = value
                got = self.run_item(item)
                self.assertEqual(got["reason"], "binding_mismatch")
                self.assertEqual(got.get("checkFields"), (field,))
                self.assertEqual(got["nextAction"], "collect_current_metadata")
                self.assertEqual(got["state"], "UNKNOWN")
                self.assertFalse(got["executionAuthorized"])
                self.assertEqual(got["executionStatus"], "NOT_RUN")
                self.assertEqual(got["readinessScope"], "SUPPLIED_METADATA_ONLY")
                self.assertEqual(got["runtimeState"], "UNKNOWN")
                text = json.dumps(got)
                self.assertNotIn("SYNTHETIC_", text)
                for name in ("account", "session", "generation"):
                    self.assertNotIn(item["request"][name], text)
                    self.assertNotIn(item["evidence"]["binding"][name], text)

    def test_r2_multiple_mismatches_are_sorted_and_never_call_route(self):
        bound = self.item["evidence"]["binding"]
        bound.update(provider="SYNTHETIC_PROVIDER_LABEL", account="d" * 64,
                     scopes=["SYNTHETIC_SCOPE_LABEL"], model="SYNTHETIC_MODEL_LABEL", mode="focus")
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no process")):
            got = self.module.prepare_many([self.item], NOW,
                lambda _: self.fail("mismatch must not call selector"))["decisions"][0]
        self.assertEqual(got.get("checkFields"), ("account", "mode", "model", "provider", "scopes"))
        self.assertNotIn("SYNTHETIC_", json.dumps(got))

    def test_r2_normalized_scope_order_is_omitted_from_check_fields(self):
        self.item["request"]["scopes"] = ["profile", "resource.invoke"]
        self.item["evidence"]["binding"]["scopes"] = ["resource.invoke", "profile"]
        self.item["evidence"]["binding"]["model"] = "other-model"
        self.assertEqual(self.run_item().get("checkFields"), ("model",))

    def test_r2_no_diagnostic_for_ready_or_malformed_binding(self):
        self.assertNotIn("checkFields", self.run_item())
        self.item["evidence"]["binding"]["authorization"] = "SYNTHETIC_PRIVATE_MARKER"
        got = self.run_item()
        self.assertEqual(got["reason"], "proof_binding_invalid")
        self.assertNotIn("checkFields", got)
        self.assertNotIn("authorization", json.dumps(got))
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", json.dumps(got))

    def test_r2_cached_check_fields_cannot_be_changed_in_place(self):
        self.item["evidence"]["binding"]["mode"] = "rag"
        got = self.module.prepare_many([self.item, copy.deepcopy(self.item)], NOW, route)
        first, second = got["decisions"]
        self.assertEqual((got["evaluationCount"], got["reusedDecisions"]), (1, 1))
        self.assertEqual(first.get("checkFields"), ("mode",))
        with self.assertRaises(TypeError):
            first["checkFields"][0] = "provider"
        first["checkFields"] = ("provider",)
        self.assertEqual(second["checkFields"], ("mode",))

    def test_r2_cli_serializes_field_names_without_values(self):
        self.item["evidence"]["binding"]["provider"] = "SYNTHETIC_PROVIDER_LABEL"
        with patch.object(sys, "stdin", io.StringIO(json.dumps({"items": [self.item]}))), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out, \
             patch.object(sys, "stderr", new_callable=io.StringIO) as err, \
             patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no process")):
            exit_code = self.module.main(["--now", str(NOW)])
        self.assertEqual(exit_code, 3)
        self.assertEqual(json.loads(out.getvalue())["decisions"][0].get("checkFields"), ["provider"])
        self.assertNotIn("SYNTHETIC_PROVIDER_LABEL", out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")
