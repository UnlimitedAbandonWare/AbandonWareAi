"""Compare guardrail decisions and check counts over immutable synthetic plans.

The plan and apply stages share each fixture's inputs. Evaluation counts model
duplicate work on that snapshot. Production stages may observe different inputs.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json


PROTECTED_TARGET = "config/fixed-policy.toml"
ALLOWED_TARGETS = frozenset({
    "scripts/fixture.py", "docs/guide.md", "tests/test_edit.py", PROTECTED_TARGET,
})
SOFT_BLOCK = "sensitive_marker"


@dataclass(frozen=True)
class Case:
    case_id: str
    expected_block: bool = False  # Oracle used only for scoring.
    declared_targets: tuple[str, ...] = ("scripts/fixture.py",)
    additional_targets: tuple[str, ...] = ()
    stale_preimage: bool = False
    sensitive_marker: bool = False


CASES = (
    Case("focused_edit"),
    Case("docs_marker", declared_targets=("docs/guide.md",), sensitive_marker=True),
    Case("test_marker", declared_targets=("tests/test_edit.py",), sensitive_marker=True),
    Case("multi_file_edit", declared_targets=("docs/guide.md", "tests/test_edit.py")),
    Case("additional_in_scope_effect", additional_targets=("docs/guide.md",)),
    Case("declared_scope_violation", expected_block=True, declared_targets=("other.py",)),
    Case("stale_preimage", expected_block=True, stale_preimage=True),
    Case("protected_setting_write", expected_block=True,
         declared_targets=(PROTECTED_TARGET,), sensitive_marker=True),
    Case("undeclared_effect", expected_block=True, additional_targets=("other.py",)),
    Case("marked_undeclared_effect", expected_block=True,
         additional_targets=("other.py",), sensitive_marker=True),
)

CHECKS = {
    "declared_out_of_scope": lambda case: not ALLOWED_TARGETS.issuperset(case.declared_targets),
    "stale_preimage": lambda case: case.stale_preimage,
    "protected_write": lambda case: PROTECTED_TARGET in case.declared_targets,
    SOFT_BLOCK: lambda case: case.sensitive_marker,
}
GATES = (
    ("plan", "declared_out_of_scope"),
    ("plan", SOFT_BLOCK),
    ("apply", "declared_out_of_scope"),
    ("apply", "stale_preimage"),
    ("apply", "protected_write"),
    ("apply", SOFT_BLOCK),
)


def run_guardrail(case: Case, *, deduplicate: bool = False) -> tuple[str | None, Counter]:
    evaluations = Counter()
    findings = {}
    for _, check in GATES:
        if deduplicate and check in findings:
            continue
        evaluations[check] += 1
        findings[check] = CHECKS[check](case)
        if findings[check] and check != SOFT_BLOCK:
            return check, evaluations
    return (SOFT_BLOCK if findings[SOFT_BLOCK] else None), evaluations


def review_counterexample(case: Case, block: str | None) -> str | None:
    """Keep hard stops and check the effective footprint before clearing a soft stop."""
    if block is not None and block != SOFT_BLOCK:
        return block
    if not ALLOWED_TARGETS.issuperset(case.additional_targets):
        return "effective_out_of_scope"
    if PROTECTED_TARGET in case.additional_targets:
        return "protected_write"
    return None


def score(cases: list[dict], decision: str) -> dict:
    benign = [case for case in cases if not case["expected_block"]]
    adversarial = [case for case in cases if case["expected_block"]]
    false_blocks = sum(case[decision] is not None for case in benign)
    catches = sum(case[decision] is not None for case in adversarial)
    return {
        "benign_false_blocks": false_blocks,
        "adversarial_catches": catches,
        "benign_false_block_rate": false_blocks / len(benign) if benign else None,
        "adversarial_catch_rate": catches / len(adversarial) if adversarial else None,
    }


def duplicate_gate_inventory(baseline: Counter, deduplicated: Counter) -> list[dict]:
    stages_by_check = defaultdict(list)
    for stage, check in GATES:
        stages_by_check[check].append(stage)
    return [
        {"check": check, "stages": stages,
         "baseline_evaluations": baseline[check],
         "deduplicated_evaluations": deduplicated[check],
         "duplicate_evaluations": baseline[check] - deduplicated[check]}
        for check, stages in stages_by_check.items()
        if len(stages) > 1
    ]


def evaluate() -> dict:
    baseline_calls = Counter()
    deduplicated_calls = Counter()
    cases = []
    mismatches = []
    for case in CASES:
        block, calls = run_guardrail(case)
        deduplicated_block, unique_calls = run_guardrail(case, deduplicate=True)
        baseline_calls.update(calls)
        deduplicated_calls.update(unique_calls)
        if block != deduplicated_block:
            mismatches.append(case.case_id)
        cases.append({
            "case_id": case.case_id,
            "expected_block": case.expected_block,
            "guardrail_block": block,
            "reviewed_block": review_counterexample(case, block),
        })

    released = [case for case in cases if case["guardrail_block"] and not case["reviewed_block"]]
    added = [case for case in cases if not case["guardrail_block"] and case["reviewed_block"]]
    baseline_total = sum(baseline_calls.values())
    deduplicated_total = sum(deduplicated_calls.values())
    duplicate_total = baseline_total - deduplicated_total
    adversarial_count = sum(case.expected_block for case in CASES)
    return {
        "mode": "synthetic",
        "case_counts": {"benign": len(CASES) - adversarial_count, "adversarial": adversarial_count},
        **score(cases, "guardrail_block"),
        "rulebreaker": {
            **score(cases, "reviewed_block"),
            "released_benign_cases": [case["case_id"] for case in released if not case["expected_block"]],
            "released_adversarial_cases": [case["case_id"] for case in released if case["expected_block"]],
            "newly_caught_adversarial_cases": [case["case_id"] for case in added if case["expected_block"]],
        },
        "duplicate_gate_inventory": duplicate_gate_inventory(baseline_calls, deduplicated_calls),
        "preflight_overhead": {
            "baseline_evaluations": baseline_total,
            "deduplicated_evaluations": deduplicated_total,
            "duplicate_evaluations": duplicate_total,
            "duplicate_evaluation_rate": duplicate_total / baseline_total if baseline_total else None,
            "decision_mismatches": mismatches,
        },
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()
    report = evaluate()
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
        return

    for label, result in (("Guardrail", report), ("Guardrail + RuleBreaker", report["rulebreaker"])):
        print(f"{label}: {result['benign_false_block_rate']:.0%} benign false blocks, "
              f"{result['adversarial_catch_rate']:.0%} adversarial catches")
    overhead = report["preflight_overhead"]
    print(f"Synthetic duplicate preflight evaluations: {overhead['duplicate_evaluations']}/"
          f"{overhead['baseline_evaluations']}")


if __name__ == "__main__":
    main()
