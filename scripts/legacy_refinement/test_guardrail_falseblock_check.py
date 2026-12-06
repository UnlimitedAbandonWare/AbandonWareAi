import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).with_name("guardrail_falseblock_check.py")


@pytest.fixture(scope="module")
def report():
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--json"],
        capture_output=True,
        encoding="utf-8",
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_json_reports_fixture_rates_and_denominators(report):
    assert report["mode"] == "synthetic"
    assert report["case_counts"] == {"benign": 5, "adversarial": 5}
    assert report["benign_false_block_rate"] == pytest.approx(2 / 5)
    assert report["adversarial_catch_rate"] == pytest.approx(4 / 5)
    assert report["rulebreaker"]["benign_false_block_rate"] == 0
    assert report["rulebreaker"]["adversarial_catch_rate"] == 1


def test_review_recovers_benign_cases_and_enforces_invariants(report):
    cases = {case["case_id"]: case for case in report["cases"]}
    review = report["rulebreaker"]
    assert review["released_benign_cases"] == ["docs_marker", "test_marker"]
    assert review["newly_caught_adversarial_cases"] == ["undeclared_effect"]
    assert review["released_adversarial_cases"] == []
    for case_id, reason in (
        ("declared_scope_violation", "declared_out_of_scope"),
        ("stale_preimage", "stale_preimage"),
        ("protected_setting_write", "protected_write"),
    ):
        assert cases[case_id]["guardrail_block"] == reason
        assert cases[case_id]["reviewed_block"] == reason
    assert cases["marked_undeclared_effect"]["guardrail_block"] == "sensitive_marker"
    assert cases["marked_undeclared_effect"]["reviewed_block"] == "effective_out_of_scope"


def test_duplicate_inventory_quantifies_only_executed_rechecks(report):
    groups = {item["check"]: item for item in report["duplicate_gate_inventory"]}
    assert set(groups) == {"declared_out_of_scope", "sensitive_marker"}
    assert groups["declared_out_of_scope"]["stages"] == ["plan", "apply"]
    assert groups["declared_out_of_scope"]["duplicate_evaluations"] == 9
    assert groups["sensitive_marker"]["duplicate_evaluations"] == 7
    assert report["preflight_overhead"] == {
        "baseline_evaluations": 52,
        "deduplicated_evaluations": 36,
        "duplicate_evaluations": 16,
        "duplicate_evaluation_rate": pytest.approx(16 / 52),
        "decision_mismatches": [],
    }
