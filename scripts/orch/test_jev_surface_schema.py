#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/jev_surface_schema.py."""
from __future__ import annotations

import copy
from decimal import Decimal
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import jev_payload_guard  # noqa: E402
from scripts.orch import jev_surface_schema as surface  # noqa: E402
from scripts.orch.contracts import (  # noqa: E402
    JEV_MODEL_ID,
    JEV_QUESTION_IDS,
    JevQuestionSpec,
    validate_jev_request_wire,
)


def _distribution(spec: JevQuestionSpec, top: str) -> dict[str, float]:
    keys = list(spec.criteria)
    if len(keys) == 1:
        return {top: 1.0}
    others = [key for key in keys if key != top]
    values = {key: 0.3 / len(others) for key in others}
    values[top] = 0.7
    return values


def _answer(spec: JevQuestionSpec, top: str | None = None) -> dict[str, object]:
    choice = top or next(iter(spec.criteria))
    probs = _distribution(spec, choice)
    return {
        "type": "choice",
        "choice": choice,
        "probability": probs[choice],
        "probabilities": probs,
    }


def _response_payload(specs: list[JevQuestionSpec]) -> dict[str, object]:
    return {
        "model": JEV_MODEL_ID,
        "answers": {spec.question_id: _answer(spec) for spec in specs},
        "usage": {"inputTokens": 120, "outputTokens": 34, "totalTokens": 154},
        "providerMetadata": {"gateway": {"cost": "0.0000245"}},
    }


def _has_zdr_key(node) -> bool:
    if isinstance(node, dict):
        for key, value in node.items():
            low = str(key).lower()
            if "zdr" in low or "zerodata" in low or "zero_data" in low or "zero-data" in low:
                return True
            if _has_zdr_key(value):
                return True
    if isinstance(node, list):
        return any(_has_zdr_key(item) for item in node)
    return False


class JevSurfaceSchemaTests(unittest.TestCase):
    def test_builders_are_typed_canonical_and_independent(self) -> None:
        explicit = [
            surface.build_route_strategy_question(),
            surface.build_task_success_likelihood_question(),
            surface.build_parallel_vs_sequential_question(),
            surface.build_swap_or_keep_question(),
            surface.build_loadout_selection_question(),
            surface.build_priority_recalibration_question(),
        ]
        self.assertEqual([spec.question_id for spec in explicit], list(JEV_QUESTION_IDS))
        for spec in explicit:
            self.assertIsInstance(spec, JevQuestionSpec)
            self.assertEqual(spec.q_type, "choice")
            self.assertEqual(surface.validate_question_spec(spec), (True, "ok"))
            wire = spec.to_wire()
            self.assertEqual(wire["type"], "choice")
            self.assertEqual(set(wire["criteria"]), set(spec.criteria))

        specs = surface.build_orchestration_questions()
        self.assertEqual([spec.question_id for spec in specs], list(JEV_QUESTION_IDS))
        without_swap = surface.build_orchestration_questions(include_swap=False)
        self.assertNotIn("swap_or_keep", [spec.question_id for spec in without_swap])
        self.assertEqual(len(without_swap), 5)

        specs[0].criteria["MUTATED"] = "local only"
        rebuilt = surface.build_route_strategy_question()
        self.assertNotIn("MUTATED", rebuilt.criteria)

    def test_question_spec_and_wire_drift_are_rejected(self) -> None:
        canonical = surface.build_route_strategy_question()
        wrong_type = JevQuestionSpec(
            canonical.question_id,
            "boolean",
            canonical.instructions,
            dict(canonical.criteria),
        )
        self.assertEqual(surface.validate_question_spec(wrong_type), (False, "question_type_mismatch"))

        wrong_instructions = JevQuestionSpec(
            canonical.question_id,
            canonical.q_type,
            "Choose differently.",
            dict(canonical.criteria),
        )
        self.assertEqual(surface.validate_question_spec(wrong_instructions), (False, "instructions_mismatch"))

        wrong_criteria = JevQuestionSpec(
            canonical.question_id,
            canonical.q_type,
            canonical.instructions,
            {"DEVIN_WORKER": "only one"},
        )
        self.assertEqual(surface.validate_question_spec(wrong_criteria), (False, "criteria_mismatch"))
        with self.assertRaises(ValueError):
            surface.build_question("not_a_question")

        payload = surface.build_evaluate_request({"task_class": "python_script_edit"}, [canonical])
        payload["questions"]["route_strategy"]["instructions"] = "Choose differently."
        self.assertEqual(surface.validate_surface_request(payload), (False, "question_wire_mismatch"))

    def test_request_builder_enforces_wire_contract_and_omits_zdr(self) -> None:
        specs = surface.build_orchestration_questions()
        payload = surface.build_evaluate_request(
            {"task_class": "python_script_edit", "access": "edit", "priority": 1},
            specs,
        )
        self.assertEqual(validate_jev_request_wire(payload), (True, "ok"))
        self.assertEqual(surface.validate_surface_request(payload), (True, "ok"))
        self.assertEqual(payload["providerOptions"]["gateway"], {"only": ["typesafe-ai"]})
        self.assertFalse(_has_zdr_key(payload))
        raw_size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        violations = [
            item for item in jev_payload_guard.inspect(payload, raw_size)
            if item.get("kind") != "synthetic-marker"
        ]
        self.assertEqual(violations, [])

    def test_surface_request_rejects_bad_gateway_and_any_zdr_key(self) -> None:
        payload = surface.build_evaluate_request({"task_class": "python_script_edit"})

        wrong_only = copy.deepcopy(payload)
        wrong_only["providerOptions"]["gateway"]["only"] = ["other-provider"]
        self.assertEqual(surface.validate_surface_request(wrong_only), (False, "gateway_only_mismatch"))

        missing_options = copy.deepcopy(payload)
        del missing_options["providerOptions"]
        self.assertEqual(surface.validate_surface_request(missing_options), (False, "provider_options_missing"))

        zdr_key = "zero" + "DataRetention"
        gateway_zdr = copy.deepcopy(payload)
        gateway_zdr["providerOptions"]["gateway"][zdr_key] = bool(1)
        ok, reason = surface.validate_surface_request(gateway_zdr)
        self.assertFalse(ok)
        self.assertIn("zdr", reason)

        state_zdr = copy.deepcopy(payload)
        state_zdr["state"][zdr_key] = bool(0)
        self.assertEqual(surface.validate_surface_request(state_zdr), (False, "zdr_not_omitted"))
        with self.assertRaises(ValueError):
            surface.build_evaluate_request({"task_class": "python_script_edit", zdr_key: bool(0)})

    def test_payload_guard_rejects_forbidden_state_fields(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            surface.build_evaluate_request({"transcript": "must never be sent"})
        self.assertIn("payload_guard:forbidden-field", str(ctx.exception))

    def test_probability_distribution_and_answer_strictness(self) -> None:
        spec = surface.build_task_success_likelihood_question()
        good = _answer(spec, "HIGH")
        self.assertEqual(surface.validate_choice_answer(spec, good), (True, "ok"))

        within_eps = copy.deepcopy(good)
        within_eps["probability"] = float(good["probability"]) + (surface.EPSILON / 2.0)
        self.assertEqual(surface.validate_choice_answer(spec, within_eps), (True, "ok"))

        cases: list[tuple[str, dict[str, object], str]] = []
        scalar_bad = copy.deepcopy(good)
        scalar_bad["probability"] = float(good["probability"]) + (surface.EPSILON * 2.0)
        cases.append(("scalar_mismatch", scalar_bad, "probability_choice_mismatch"))

        sum_bad = copy.deepcopy(good)
        sum_bad["probabilities"] = {"HIGH": 0.8, "MEDIUM": 0.2, "LOW": 0.2}
        sum_bad["probability"] = 0.8
        cases.append(("sum_mismatch", sum_bad, "probability_sum_mismatch"))

        missing_key = copy.deepcopy(good)
        missing_key["probabilities"] = {"HIGH": 0.8, "MEDIUM": 0.2}
        missing_key["probability"] = 0.8
        cases.append(("missing_key", missing_key, "probabilities_key_mismatch"))

        extra_key = copy.deepcopy(good)
        extra_key["probabilities"] = dict(good["probabilities"])
        extra_key["probabilities"]["OUT_OF_CRITERIA"] = 0.0
        cases.append(("extra_key", extra_key, "probabilities_key_mismatch"))

        range_bad = copy.deepcopy(good)
        range_bad["probabilities"] = {"HIGH": 1.1, "MEDIUM": -0.05, "LOW": -0.05}
        range_bad["probability"] = 1.1
        cases.append(("range_bad", range_bad, "invalid_probability"))

        not_max = copy.deepcopy(good)
        not_max["choice"] = "MEDIUM"
        not_max["probability"] = good["probabilities"]["MEDIUM"]
        cases.append(("not_max", not_max, "choice_not_distribution_max"))

        type_bad = copy.deepcopy(good)
        type_bad["type"] = "score"
        cases.append(("type_bad", type_bad, "answer_type_mismatch"))

        for name, answer, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(surface.validate_choice_answer(spec, answer), (False, expected))

    def test_response_envelope_exact_keys_and_typed_parse(self) -> None:
        specs = surface.build_orchestration_questions()
        payload = _response_payload(specs)
        self.assertEqual(surface.validate_evaluate_response(payload, specs), (True, "ok"))
        parsed = surface.parse_evaluate_response(payload, specs)
        self.assertEqual(parsed.model, JEV_MODEL_ID)
        self.assertEqual(set(parsed.answers), set(JEV_QUESTION_IDS))
        self.assertEqual(parsed.cost_usd, Decimal("0.0000245"))
        self.assertEqual(parsed.usage["inputTokens"], 120)
        self.assertEqual(parsed.usage["outputTokens"], 34)
        for spec in specs:
            observation = parsed.answers[spec.question_id]
            self.assertIn(observation.choice, spec.criteria)
            self.assertAlmostEqual(math.fsum(observation.probabilities.values()), 1.0, delta=surface.EPSILON)
            self.assertAlmostEqual(
                observation.probability,
                observation.probabilities[observation.choice],
                delta=surface.EPSILON,
            )

        alias_payload = copy.deepcopy(payload)
        alias_payload["model"] = JEV_MODEL_ID.rsplit("/", 1)[-1]
        self.assertEqual(surface.validate_evaluate_response(alias_payload, specs), (True, "ok"))

        wrong_model = copy.deepcopy(payload)
        wrong_model["model"] = "other/model"
        self.assertEqual(surface.validate_evaluate_response(wrong_model, specs), (False, "wrong_model"))

        missing_model = copy.deepcopy(payload)
        del missing_model["model"]
        self.assertEqual(surface.validate_evaluate_response(missing_model, specs), (False, "model_unverified"))

        missing_answer = copy.deepcopy(payload)
        del missing_answer["answers"]["route_strategy"]
        self.assertEqual(surface.validate_evaluate_response(missing_answer, specs), (False, "answers_key_mismatch"))

        extra_answer = copy.deepcopy(payload)
        extra_answer["answers"]["unexpected"] = copy.deepcopy(extra_answer["answers"]["route_strategy"])
        self.assertEqual(surface.validate_evaluate_response(extra_answer, specs), (False, "answers_key_mismatch"))

        invalid_answer = copy.deepcopy(payload)
        invalid_answer["answers"]["task_success_likelihood"]["probabilities"] = {"HIGH": 0.9, "MEDIUM": 0.2, "LOW": 0.2}
        self.assertEqual(
            surface.validate_evaluate_response(invalid_answer, specs),
            (False, "probability_sum_mismatch"),
        )

    def test_gateway_cost_parsing_primary_fallback_and_invalid_values(self) -> None:
        primary = {"providerMetadata": {"gateway": {"cost": "0.0000197"}}}
        self.assertEqual(surface.parse_gateway_cost(primary), Decimal("0.0000197"))
        self.assertEqual(surface.gateway_cost_status(primary), (Decimal("0.0000197"), "ok"))

        fallback = {"gateway": {"cost": "0.5"}}
        self.assertEqual(surface.parse_gateway_cost(fallback), Decimal("0.5"))

        precedence = {
            "providerMetadata": {"gateway": {"cost": "not-a-number"}},
            "gateway": {"cost": "0.5"},
        }
        self.assertIsNone(surface.parse_gateway_cost(precedence))
        self.assertEqual(surface.gateway_cost_status(precedence), (None, "cost_invalid"))

        for raw in ("-0.1", "not-a-number", True, None, float("nan"), 0.5):
            with self.subTest(raw=raw):
                self.assertIsNone(surface.parse_gateway_cost({"providerMetadata": {"gateway": {"cost": raw}}}))
        self.assertEqual(surface.gateway_cost_status({}), (None, "cost_missing"))

        bad_cost_response = _response_payload(surface.build_orchestration_questions())
        bad_cost_response["providerMetadata"]["gateway"]["cost"] = "not-a-number"
        self.assertEqual(
            surface.validate_evaluate_response(bad_cost_response, surface.build_orchestration_questions()),
            (True, "ok"),
        )
        parsed_bad_cost = surface.parse_evaluate_response(
            bad_cost_response,
            surface.build_orchestration_questions(),
        )
        self.assertIsNone(parsed_bad_cost.cost_usd)

    def test_transport_classification_plan_gate_rate_limit_and_taxonomy(self) -> None:
        plan_body = json.dumps({
            "error": {
                "message": "Zero Data Retention is only available for Pro and Enterprise plans.",
                "code": "plan_gate",
                "type": "plan_gate",
            }
        })
        plan = surface.classify_transport_failure(403, plan_body)
        self.assertEqual(plan.verdict, "blocked")
        self.assertEqual(plan.reason, "plan_gate")

        denied = surface.classify_transport_failure(403, {"error": {"message": "region denied"}})
        self.assertEqual(denied.reason, "permission_denied")

        limited = surface.classify_transport_failure(429, b"{}", {"Retry-After": "2"})
        self.assertEqual(limited.verdict, "error")
        self.assertEqual(limited.reason, "rate_limited")
        self.assertEqual(limited.retry_after_ms, 2000)
        self.assertEqual(surface.classify_transport_failure(429, b"{}", {}).retry_after_ms, 30000)

        self.assertEqual(surface.classify_transport_failure(401).reason, "auth_invalid")
        self.assertEqual(surface.classify_transport_failure(402).reason, "billing-blocked")
        self.assertEqual(surface.classify_transport_failure(503).reason, "upstream_error")
        self.assertEqual(surface.classify_transport_failure(302).reason, "redirect")
        self.assertEqual(surface.classify_transport_failure(418).reason, "http_418")


if __name__ == "__main__":
    unittest.main()
