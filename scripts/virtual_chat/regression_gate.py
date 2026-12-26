"""Golden baseline preservation and post-fix regression gate."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .quality_evaluator import EVALUATOR_SCHEMA
from .redaction import REPO_ROOT, atomic_write_json, redact_obj

DEFAULT_BASELINES_DIR = REPO_ROOT / "data" / "virtual-chat-baselines"


def _verified_turn_ids(row: dict[str, Any]) -> list[int] | None:
    evaluations = row.get("turnEvaluations") or []
    ids = [t.get("turn") for t in evaluations]
    if (
        ids
        and all(type(turn) is int and turn > 0 for turn in ids)
        and len(ids) == len(set(ids))
        and ids == row.get("expectedTurnIds")
        and all(t.get("status") == "PASS" for t in evaluations)
    ):
        return ids
    return None


def _failed_turns_before_provider_stop(row: dict[str, Any], expected_ids: list[int]) -> list[int]:
    failed = []
    for ev, expected_id in zip(row.get("turnEvaluations") or [], expected_ids):
        if ev.get("turn") != expected_id or ev.get("status") == "STOPPED_LIMIT":
            break
        if ev.get("status") == "FAIL":
            failed.append(expected_id)
    return failed


def save_baseline(
    eval_results: list[dict[str, Any]],
    *,
    baseline_name: str,
    git_head: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
) -> Path:
    """Persist verified PASS scenario baselines for future regression checks."""
    scenario_counts = Counter(row.get("scenarioId") for row in eval_results)
    passed = [
        row for row in eval_results
        if row.get("status") == "PASS" and row.get("schema") == EVALUATOR_SCHEMA
        and row.get("scenarioId") and scenario_counts[row["scenarioId"]] == 1 and _verified_turn_ids(row)
    ]
    if not passed:
        raise ValueError("verified_v2_pass_results_required")
    out = baselines_dir / f"{baseline_name}.json"
    doc = {
        "schema": "awx.virtual-chat-baseline.v2",
        "evaluatorSchema": EVALUATOR_SCHEMA,
        "baselineName": baseline_name,
        "gitHead": git_head,
        "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "passedScenarios": {
            row["scenarioId"]: {
                "personaId": row.get("personaId"),
                "turnCount": len(row.get("turnEvaluations") or []),
                "turnIds": row["expectedTurnIds"],
                "dimensions": {
                    str(t.get("turn")): t.get("dimensions")
                    for t in (row.get("turnEvaluations") or [])
                },
            }
            for row in passed
        },
    }
    atomic_write_json(out, redact_obj(doc))
    return out


def compare_against_baseline(
    candidate_results: list[dict[str, Any]],
    baseline_path: Path,
) -> dict[str, Any]:
    """Compare candidate evaluation outcomes against preserved PASS baselines."""
    baseline = json.loads(baseline_path.read_text(encoding="utf-8-sig"))
    expected = baseline.get("passedScenarios") or {}
    by_id = {r.get("scenarioId"): r for r in candidate_results if r.get("scenarioId")}
    counts = Counter(r.get("scenarioId") for r in candidate_results)

    regressions: list[dict[str, Any]] = []
    missing: list[str] = []
    preserved: list[str] = []
    unverified: list[str] = []
    provider_stopped: list[str] = []

    for sid, base_row in sorted(expected.items()):
        cand = by_id.get(sid)
        if counts[sid] > 1:
            regressions.append({"scenarioId": sid, "reason": "duplicate_candidate_scenario"})
            continue
        if cand is None or cand.get("status") == "NOT_RUN":
            missing.append(sid)
            continue
        comparable = baseline.get("evaluatorSchema") == EVALUATOR_SCHEMA and cand.get("schema") == EVALUATOR_SCHEMA
        if cand.get("status") == "STOPPED_LIMIT":
            unverified.append(sid)
            provider_stopped.append(sid)
            failed_turns = _failed_turns_before_provider_stop(cand, base_row.get("turnIds") or []) if comparable else []
            if failed_turns:
                regressions.append({
                    "scenarioId": sid,
                    "reason": "baseline_PASS_regressed_before_provider_stop",
                    "turnIds": failed_turns,
                })
            continue
        if cand.get("status") != "PASS":
            regressions.append({
                "scenarioId": sid,
                "reason": f"baseline_PASS_regressed_to_{cand.get('status')}",
                "bugsDetected": cand.get("bugsDetected") or [],
            })
            continue
        if not comparable:
            unverified.append(sid)
            continue

        candidate_ids = _verified_turn_ids(cand)
        if candidate_ids is None or candidate_ids != base_row.get("turnIds") or len(candidate_ids) != base_row.get("turnCount"):
            regressions.append({"scenarioId": sid, "reason": "turn_sequence_mismatch"})
            continue

        # Preserve every observed PASS dimension, including its presence.
        dim_regress = []
        base_dims = base_row.get("dimensions") or {}
        for t in cand.get("turnEvaluations") or []:
            tkey = str(t.get("turn"))
            for dname, bval in (base_dims.get(tkey) or {}).items():
                cval = (t.get("dimensions") or {}).get(dname)
                if bval == "PASS" and cval != "PASS":
                    dim_regress.append(f"T{tkey}.{dname}")
        if dim_regress:
            regressions.append({"scenarioId": sid, "reason": "dimension_regression", "dimensions": dim_regress})
        else:
            preserved.append(sid)

    if regressions:
        verdict = "REGRESSION_DETECTED"
    elif missing or unverified:
        verdict = "PARTIAL_UNVERIFIED"
    elif not expected:
        verdict = "NO_BASELINE_CASES"
    else:
        verdict = "REGRESSION_PASS"

    return {
        "schema": "awx.virtual-chat-regression.v2",
        "evaluatorSchema": EVALUATOR_SCHEMA,
        "baselineName": baseline.get("baselineName"),
        "verdict": verdict,
        "preservedCount": len(preserved),
        "regressionCount": len(regressions),
        "missingCount": len(missing),
        "unverifiedCount": len(unverified),
        "preserved": preserved,
        "regressions": regressions,
        "missing": missing,
        "unverified": unverified,
        "providerStopped": provider_stopped,
    }
