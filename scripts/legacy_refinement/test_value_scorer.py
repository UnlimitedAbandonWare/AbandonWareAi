import importlib.util
import json
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).with_name("value_scorer.py")
spec = importlib.util.spec_from_file_location("value_scorer", MODULE_PATH)
value_scorer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(value_scorer)


PASSING_VETOES = {
    "required_dependency": "pass",
    "security": "pass",
    "data_integrity": "pass",
    "rollback_viability": "pass",
}


def component(scores, vetoes=None, **extra):
    payload = {
        "component_id": "component-under-test",
        "scores": scores,
        "hard_vetoes": PASSING_VETOES if vetoes is None else vetoes,
    }
    payload.update(extra)
    return payload


def zero_scores(**overrides):
    scores = {
        "functional_contribution": 0,
        "perf_improvement": 0,
        "stability_reliability": 0,
        "composability_synergy": 0,
        "maintainability": 0,
        "reusability": 0,
    }
    scores.update(overrides)
    return scores


def test_full_breakdown_sums_to_100_and_keep_core():
    result = value_scorer.evaluate_component(component({
        "functional_contribution": 25,
        "perf_improvement": 20,
        "stability_reliability": 20,
        "composability_synergy": 15,
        "maintainability": 10,
        "reusability": 10,
    }))

    assert result["max_score"] == 100
    assert result["total_score"] == 100
    assert result["action"] == "KEEP_CORE"
    assert result["unmeasured_dimensions"] == []
    assert {key: entry["max_points"] for key, entry in result["breakdown"].items()} == {
        "functional_contribution": 25,
        "perf_improvement": 20,
        "stability_reliability": 20,
        "composability_synergy": 15,
        "maintainability": 10,
        "reusability": 10,
    }
    assert result["hard_vetoes"]["blocked"] is False
    assert result["deletion"]["authorized"] is False
    assert result["deletion"]["blockers"] == ["score_band_not_remove_candidate"]


@pytest.mark.parametrize(("score", "expected"), [
    (100, "KEEP_CORE"),
    (80, "KEEP_CORE"),
    (79.99, "IMPROVE"),
    (60, "IMPROVE"),
    (59.99, "EXTRACT/CONSOLIDATE/ISOLATE"),
    (40, "EXTRACT/CONSOLIDATE/ISOLATE"),
    (39.99, "REMOVE_CANDIDATE"),
    (0, "REMOVE_CANDIDATE"),
])
def test_score_band_thresholds_are_exact(score, expected):
    assert value_scorer.classify_score(score) == expected
    assert value_scorer.action_for_score(score) == expected


def test_synergy_amplifier_overrides_composability_points():
    result = value_scorer.evaluate_component(component(
        zero_scores(composability_synergy=10),
        synergy_amplifier={"multiplier": 1.5, "evidence": "two measured shared-call sites"},
    ))

    synergy = result["synergy_amplifier"]
    assert synergy["status"] == "MEASURED"
    assert synergy["amplifier"] == 1.5
    assert synergy["raw_points"] == 10
    assert synergy["amplified_points"] == 15
    assert synergy["cap_applied"] is False
    assert synergy["override_applied"] is True
    assert result["breakdown"]["composability_synergy"]["points"] == 15
    assert result["total_score"] == 15


def test_synergy_amplifier_is_capped_at_dimension_weight():
    result = value_scorer.evaluate_component(component(
        zero_scores(composability_synergy=12),
        synergy_amplifier=2,
    ))

    synergy = result["synergy_amplifier"]
    assert synergy["raw_points"] == 12
    assert synergy["amplified_points"] == 15
    assert synergy["uncapped_points"] == 24
    assert synergy["cap_applied"] is True
    assert synergy["override_applied"] is True
    assert result["total_score"] == 15


def test_low_score_with_all_hard_vetoes_passed_can_authorize_removal():
    result = value_scorer.evaluate_component(component(zero_scores()))

    assert result["total_score"] == 0
    assert result["action"] == "REMOVE_CANDIDATE"
    assert result["hard_vetoes"]["blocked"] is False
    assert result["deletion"] == {
        "authorized": True,
        "blockers": [],
        "hard_veto_blocked": False,
        "unmeasured_blocked": False,
    }


def test_failed_hard_veto_blocks_removal_even_when_score_is_low():
    vetoes = dict(PASSING_VETOES, security={"status": "fail", "evidence": "known exploit path"})
    result = value_scorer.evaluate_component(component(zero_scores(), vetoes=vetoes))

    assert result["action"] == "REMOVE_CANDIDATE"
    assert result["hard_vetoes"]["blocked"] is True
    assert result["hard_vetoes"]["blocking"] == ["security"]
    assert result["hard_vetoes"]["gates"]["security"]["status"] == "FAIL"
    assert result["deletion"]["authorized"] is False
    assert "hard_veto_fail:security" in result["deletion"]["blockers"]


@pytest.mark.parametrize(("gate", "alias", "status", "expected"), [
    ("required_dependency", "required dependencies", "fail", "FAIL"),
    ("security", "SECURITY", "fail", "FAIL"),
    ("data_integrity", "data integrity", "fail", "FAIL"),
    ("rollback_viability", "rollback", "fail", "FAIL"),
    ("security", "security risk", "UNMEASURED", "UNMEASURED"),
])
def test_hard_veto_alias_cannot_override_blocking_evidence(gate, alias, status, expected):
    gates = dict(PASSING_VETOES, **{alias: {"status": status, "evidence": "gate check"}})
    forward = value_scorer.evaluate_component(component(zero_scores(), vetoes=gates))
    reverse = value_scorer.evaluate_component(component(zero_scores(), vetoes=dict(reversed(gates.items()))))

    assert forward == reverse
    assert forward["hard_vetoes"]["gates"][gate]["status"] == expected
    assert forward["hard_vetoes"]["gates"][gate]["evidence"] == "gate check"
    assert forward["hard_vetoes"]["blocked"] is True
    assert forward["deletion"]["authorized"] is False


def test_unmeasured_hard_veto_blocks_removal():
    vetoes = dict(PASSING_VETOES)
    del vetoes["rollback_viability"]
    result = value_scorer.evaluate_component(component(zero_scores(), vetoes=vetoes))

    assert result["hard_vetoes"]["unmeasured"] == ["rollback_viability"]
    assert result["deletion"]["authorized"] is False
    assert "hard_veto_unmeasured:rollback_viability" in result["deletion"]["blockers"]


def test_unmeasured_dimension_is_explicit_zero_and_blocks_removal():
    scores = zero_scores()
    del scores["reusability"]
    result = value_scorer.evaluate_component(component(scores))

    assert result["total_score"] == 0
    assert result["unmeasured_dimensions"] == ["reusability"]
    assert result["breakdown"]["reusability"]["status"] == "UNMEASURED"
    assert result["breakdown"]["reusability"]["points"] == 0
    assert result["deletion"]["authorized"] is False
    assert "dimension_unmeasured:reusability" in result["deletion"]["blockers"]


def test_explicit_unmeasured_synergy_amplifier_does_not_change_points_and_blocks_removal():
    result = value_scorer.evaluate_component(component(
        zero_scores(composability_synergy=10),
        synergy_amplifier="UNMEASURED",
    ))

    assert result["synergy_amplifier"]["status"] == "UNMEASURED"
    assert result["synergy_amplifier"]["override_applied"] is False
    assert result["breakdown"]["composability_synergy"]["points"] == 10
    assert result["deletion"]["authorized"] is False
    assert "evidence_unmeasured:synergy_amplifier" in result["deletion"]["blockers"]


def test_evaluation_is_deterministic_for_same_input():
    payload = component(
        zero_scores(functional_contribution=20, composability_synergy=10),
        synergy_amplifier=1.25,
    )

    first = value_scorer.evaluate_component(payload)
    second = value_scorer.evaluate_component(dict(payload))
    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


@pytest.mark.parametrize(("scores", "amplifier"), [
    (zero_scores(functional_contribution=26), None),
    (zero_scores(functional_contribution=-1), None),
    (zero_scores(composability_synergy=10), 0.5),
])
def test_invalid_numeric_inputs_raise_value_error(scores, amplifier):
    payload = component(scores)
    if amplifier is not None:
        payload["synergy_amplifier"] = amplifier
    with pytest.raises(ValueError):
        value_scorer.evaluate_component(payload)
