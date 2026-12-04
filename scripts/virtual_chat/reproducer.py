"""Reproduces a captured failed virtual-chat scenario or handoff under identical conditions."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from .persona_engine import load_scenarios
from .quality_evaluator import evaluate_scenario_bundle
from .redaction import atomic_write_json, redact_obj


def load_bundle_or_handoff(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve scenario definition and original execution settings from a bundle or handoff JSON."""
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    scenarios, _ = load_scenarios()
    by_id = {s["id"]: s for s in scenarios}

    if doc.get("schema") == "awx.codex-defect-handoff.v1":
        sid = (doc.get("virtualPersona") or {}).get("scenarioId")
        target = (doc.get("environment") or {}).get("targetUrl")
        model = (doc.get("modelTelemetry") or {}).get("requestedModel")
        orig_bugs = doc.get("bugIds") or []
    else:
        sid = doc.get("scenarioId")
        target = doc.get("targetUrl")
        model = doc.get("selectedModel")
        orig_bugs = doc.get("bugsDetected") or []

    if sid not in by_id:
        raise ValueError(f"unknown_scenario_in_bundle:{sid}")
    return by_id[sid], {
        "scenarioId": sid,
        "originalTargetUrl": target,
        "requestedModel": model,
        "originalBugs": orig_bugs,
    }


def reproduce_from_file(
    bundle_path: Path,
    execute_fn: Callable[[dict[str, Any], str | None], dict[str, Any]],
    *,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Re-execute the exact scenario and compare reproduced bugs against the original failure."""
    scenario, meta = load_bundle_or_handoff(bundle_path)
    replay_bundle = execute_fn(scenario, meta.get("requestedModel"))
    eval_res = evaluate_scenario_bundle(replay_bundle, scenario)
    repro_bugs = eval_res.get("bugsDetected") or []
    orig_bugs = meta.get("originalBugs") or []

    if eval_res["status"] == "STOPPED_LIMIT":
        verdict = "BLOCKED_LIMIT"
    elif eval_res["status"] == "PASS":
        verdict = "FIXED"
    elif orig_bugs and any(b in repro_bugs for b in orig_bugs):
        verdict = "REPRODUCED"
    elif eval_res["status"] in {"FAIL", "ERROR"}:
        verdict = "FAILED_DIFFERENT_SYMPTOM"
    else:
        verdict = "INCONCLUSIVE"

    report = {
        "schema": "awx.virtual-chat-repro.v1",
        "scenarioId": scenario["id"],
        "sourceArtifact": str(bundle_path),
        "verdict": verdict,
        "originalBugs": orig_bugs,
        "reproducedBugs": repro_bugs,
        "evaluation": eval_res,
    }
    if out_path is not None:
        atomic_write_json(out_path, redact_obj(report))
    return report
