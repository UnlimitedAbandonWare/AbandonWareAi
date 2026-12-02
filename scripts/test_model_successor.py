"""Synthetic catalog and execution receipts never leave their temporary workspace."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import model_successor as policy
from agy_codex_sol import build_codex_argv
from check_codex_credit_models import probe_one


class ModelSuccessorTest(unittest.TestCase):
    candidate = "openai-role-fixture"
    binding = "a" * 12
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)

    def setUp(self):
        clean_env = patch.dict(policy.os.environ, {}, clear=True)
        clean_env.start()
        self.addCleanup(clean_env.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "codex"
        self.home.mkdir()
        (self.home / "auth.json").touch()  # Empty fixture only. The selector inspects metadata.
        for name in ("scripts/model_successor.py", "scripts/agy_codex_sol.py",
                     "main/java/com/example/lms/llm/ChatGptOAuthRegistration.java",
                     "main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java",
                     "main/java/com/example/lms/llm/OpenAiEndpointCompatibility.java"):
            self.write(name, {"fixture": True})
        for name in policy.OAUTH_CLASSES:
            self.write(f"build/classes/java/main/{name}", {"fixture": "runtime"})
        self.catalog = {"fetched_at": self.now.isoformat(), "models": [
            {"slug": "gpt-99.99-sol", "visibility": "list", "priority": 0},
            {"slug": policy.BASELINE, "visibility": "list", "upgrade": {"model": self.candidate}},
            {"slug": self.candidate, "visibility": "list", "priority": 9},
        ]}
        self.write("codex/models_cache.json", self.catalog)
        self.oauth_catalog = {"schemaVersion": "awx.chatgpt-oauth-models.v1", "status": "synced",
                              "catalog_fetched_at": self.now.isoformat(),
                              "catalog_account_fingerprint": self.binding,
                              "models": [policy.BASELINE, self.candidate]}
        self.write("data/agent-handoff/chatgpt-oauth/models.json", self.oauth_catalog)

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def evidence(self, role):
        binding, _ = policy.account_context(self.root, self.home, role, self.now)
        rows = []
        for index in range(3):
            for arm in ("before", "after"):
                rows.append({"caseId": str(index), "arm": arm, "completed": True, "compatibility": "pass",
                             "observedModel": policy.BASELINE if arm == "before" else self.candidate,
                             "conditionsSha256": "2" * 64, "inputSha256": ("%064x" % index),
                             "httpStatus": 200, "elapsedMs": 100 if arm == "before" else 91,
                             "inputTokens": 15, "outputTokens": 8, "toolCalls": 2, "toolSuccesses": 2,
                             "calls": 1, "credits": 0, "errors": 0, **{key: 100 for key in policy.CHECKS}})
        return {"schemaVersion": policy.SCHEMA, "sourceKind": "live", "role": role,
                "baseline": policy.BASELINE, "candidate": self.candidate, "accountBinding": binding,
                "contractSha256": policy.contract_hash(self.root, role), "billingSource": policy.ROLES[role],
                "paidCalls": 0, "observedAtUtc": self.now.isoformat(), "suiteSha256": "1" * 64, "rows": rows,
                "runtimeSha256": policy.oauth_runtime_hash(self.root) if role == "oauth" else None}

    def put_evidence(self, role, evidence=None):
        self.write(f"var/model-successor-{role}-evidence.json", evidence or self.evidence(role))

    def cycle(self):
        return policy.cycle(self.root, self.home, self.now)

    def state(self):
        return policy.read_object(policy.state_file(self.root))

    def test_no_numeric_sort_and_no_catalog_only_promotion(self):
        self.assertEqual(self.candidate, policy.discover(self.catalog, policy.BASELINE, self.now))
        self.assertEqual("evidence_unbound", self.cycle()["codex"])
        self.assertFalse(self.state())
        self.catalog["models"][1]["upgrade"] = None
        self.assertIsNone(policy.discover(self.catalog, policy.BASELINE, self.now))

    def test_same_conditions_exact_model_and_stability_are_required(self):
        for field, bad, expected in (
            ("observedModel", policy.BASELINE, "execution_unverified"),
            ("compatibility", "fail", "compatibility_failed"),
            ("httpStatus", 401, "provider_stop"),
            ("httpStatus", 403, "provider_stop"),
            ("httpStatus", 429, "provider_stop"),
            ("conditionsSha256", "3" * 64, "conditions_mismatch"),
            ("regression", 99, "quality_regression"),
            ("collaboration", 85, "quality_regression"),
            ("errors", 1, "stability_regression"),
            ("toolSuccesses", 0, "stability_regression"),
            ("credits", 1, "usage_regression"),
            ("elapsedMs", 150, "latency_regression"),
        ):
            with self.subTest(field=field, bad=bad):
                evidence = self.evidence("codex")
                evidence["rows"][1][field] = bad
                self.put_evidence("codex", evidence)
                self.assertEqual(expected, self.cycle()["codex"])
                self.assertFalse(self.state())

    def test_account_missing_candidate_and_replay_fixture_are_rejected(self):
        self.oauth_catalog["models"].remove(self.candidate)
        self.write("data/agent-handoff/chatgpt-oauth/models.json", self.oauth_catalog)
        self.put_evidence("oauth")
        self.assertEqual("account_model_unavailable", self.cycle()["oauth"])
        self.put_evidence("codex", {**self.evidence("codex"), "sourceKind": "fixture"})
        self.assertEqual("evidence_unbound", self.cycle()["codex"])

    def test_promotion_is_single_writer_and_resume_does_not_inject_a_model(self):
        self.put_evidence("codex")
        self.put_evidence("oauth")
        with ThreadPoolExecutor(max_workers=6) as executor:
            outcomes = list(executor.map(lambda _: self.cycle(), range(6)))
        for role in policy.ROLES:
            self.assertEqual(1, sum(row[role] == "promoted" for row in outcomes))
            self.assertEqual(self.candidate, self.state()[role]["active"])
        self.assertEqual(self.candidate, policy.selected_codex(self.root, self.home, self.now))
        self.assertNotIn("-m", build_codex_argv(Path("codex.exe"), model=None, session_id="thread-fixture"))
        self.assertIn("exact-fixture", build_codex_argv(Path("codex.exe"), model="exact-fixture"))
        self.write("codex/config.toml", {})  # Invalid TOML fails soft while the state remains unchanged.
        self.assertEqual(policy.BASELINE, policy.selected_codex(self.root, self.home, self.now))

    def test_rollback_is_scoped_to_exact_generation_and_not_replayed(self):
        self.put_evidence("codex")
        self.put_evidence("oauth")
        self.cycle()
        entry = self.state()["codex"]
        health = {"schemaVersion": policy.SCHEMA, "role": "codex", "requestedModel": self.candidate,
                  "generation": "c" * 64, "accountBinding": entry["accountBinding"],
                  "contractSha256": entry["contractSha256"], "observedAtUtc": self.now.isoformat(),
                  "failure": "model_mismatch"}
        self.write("var/model-successor-codex-health.json", health)
        self.assertEqual("no_declared_successor", self.cycle()["codex"])
        health["generation"] = entry["generation"]
        self.write("var/model-successor-codex-health.json", health)
        self.assertEqual("rolled_back", self.cycle()["codex"])
        self.assertEqual("successor_quarantined", self.cycle()["codex"])
        self.assertEqual(policy.BASELINE, policy.selected_codex(self.root, self.home, self.now))
        self.assertEqual(self.candidate, self.state()["oauth"]["active"])

    def test_binding_and_evidence_freshness_invalidate_selection(self):
        self.put_evidence("codex")
        self.assertEqual("promoted", self.cycle()["codex"])
        self.assertEqual(policy.BASELINE, policy.selected_codex(self.root, self.home, self.now + timedelta(days=8)))
        # Change the fixture's file identity without reading credential contents.
        (self.home / "auth.json").write_text("fixture replacement", encoding="utf-8")
        self.assertEqual(policy.BASELINE, policy.selected_codex(self.root, self.home, self.now))

    def test_two_rollbacks_keep_verified_history(self):
        models = [policy.BASELINE, "fixture-b", "fixture-c", "fixture-d"]
        self.catalog["models"] = [
            {"slug": model, "visibility": "list", "upgrade": {"model": models[i + 1]}}
            if i < len(models) - 1 else {"slug": model, "visibility": "list"}
            for i, model in enumerate(models)
        ]
        self.write("codex/models_cache.json", self.catalog)
        generations = {}
        for previous, candidate in zip(models, models[1:]):
            evidence = self.evidence("codex")
            evidence.update(baseline=previous, candidate=candidate)
            for row in evidence["rows"]:
                row["observedModel"] = previous if row["arm"] == "before" else candidate
            self.put_evidence("codex", evidence)
            self.assertEqual("promoted", self.cycle()["codex"])
            generations[candidate] = self.state()["codex"]["generation"]
        for active, target in (("fixture-d", "fixture-c"), ("fixture-c", "fixture-b")):
            entry = self.state()["codex"]
            self.write("var/model-successor-codex-health.json",
                       {"schemaVersion": policy.SCHEMA, "role": "codex", "requestedModel": active,
                        "generation": generations[active], "accountBinding": entry["accountBinding"],
                        "contractSha256": entry["contractSha256"], "observedAtUtc": self.now.isoformat(),
                        "failure": "model_not_found"})
            self.assertEqual("rolled_back", self.cycle()["codex"])
            self.assertEqual(target, policy.selected_codex(self.root, self.home, self.now))
            self.assertEqual(generations[target], self.state()["codex"]["generation"])

    def test_oauth_probe_extracts_provider_identity_and_rejects_unverified_completion(self):
        def event(model, status):
            response = {"type": "response.completed", "response": {"model": model, "status": status}}
            return f"event: response.completed\ndata: {json.dumps(response)}\n\n".encode()

        for model, status, verified, classification in (
            (self.candidate, "completed", True, "OK"),
            (policy.BASELINE, "completed", False, "MODEL_MISMATCH"),
            (self.candidate, "incomplete", False, "MODEL_UNOBSERVED"),
            (None, "completed", False, "MODEL_UNOBSERVED"),
        ):
            with self.subTest(classification=classification):
                with patch("check_codex_credit_models.flow.post_stream", return_value=(200, {}, [event(model, status)])):
                    result = probe_one(self.candidate, "fixture-access", "fixture prompt", 1)
                self.assertEqual(verified, result["exactModelVerified"])
                self.assertEqual(classification, result["classification"])


if __name__ == "__main__":
    unittest.main()
