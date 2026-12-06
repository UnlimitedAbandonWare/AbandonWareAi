"""Golden baseline preservation and post-fix regression gate."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .redaction import REPO_ROOT, atomic_write_json, redact_obj

DEFAULT_BASELINES_DIR = REPO_ROOT / "data" / "virtual-chat-baselines"


def save_baseline(
    eval_results: list[dict[str, Any]],
    *,
    baseline_name: str,
    git_head: str,
    baselines_dir: Path = DEFAULT_BASELINES_DIR,
) -> Path:
    """Persist verified PASS scenario baselines for future regression checks."""
    passed = [r for r in eval_results if r.get("status") == "PASS"]
    out = baselines_dir / f"{baseline_name}.json"
    doc = {
        "schema": "awx.virtual-chat-baseline.v1",
        "baselineName": baseline_name,
        "gitHead": git_head,
        "createdAtUtc": datetime.now(timezone.utc).isoformat(),
        "passedScenarios": {
            row["scenarioId"]: {
                "personaId": row.get("personaId"),
                "turnCount": len(row.get("turnEvaluations") or []),
                "dimensions": {
                    str(t.get("turn")): t.get("dimensions")
                    for t in (row.get("turnEvaluations") or [])
                },
            }
            for row in passed if row.get("scenarioId")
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

    regressions: list[dict[str, Any]] = []
    missing: list[str] = []
    preserved: list[str] = []

    for sid, base_row in sorted(expected.items()):
        cand = by_id.get(sid)
        if cand is None or cand.get("status") == "NOT_RUN":
            missing.append(sid)
            continue
        if cand.get("status") != "PASS":
            regressions.append({
                "scenarioId": sid,
                "reason": f"baseline_PASS_regressed_to_{cand.get('status')}",
                "bugsDetected": cand.get("bugsDetected") or [],
            })
            continue
        # Ensure individual PASS dimensions did not regress to FAIL
        dim_regress = []
        base_dims = base_row.get("dimensions") or {}
        for t in cand.get("turnEvaluations") or []:
            tkey = str(t.get("turn"))
            for dname, bval in (base_dims.get(tkey) or {}).items():
                cval = (t.get("dimensions") or {}).get(dname)
                if bval == "PASS" and cval == "FAIL":
                    dim_regress.append(f"T{tkey}.{dname}")
        if dim_regress:
            regressions.append({"scenarioId": sid, "reason": "dimension_regression", "dimensions": dim_regress})
        else:
            preserved.append(sid)

    if regressions:
        verdict = "REGRESSION_DETECTED"
    elif missing:
        verdict = "PARTIAL_UNVERIFIED"
    elif not expected:
        verdict = "NO_BASELINE_CASES"
    else:
        verdict = "REGRESSION_PASS"

    return {
        "schema": "awx.virtual-chat-regression.v1",
        "baselineName": baseline.get("baselineName"),
        "verdict": verdict,
        "preservedCount": len(preserved),
        "regressionCount": len(regressions),
        "missingCount": len(missing),
        "preserved": preserved,
        "regressions": regressions,
        "missing": missing,
    }
