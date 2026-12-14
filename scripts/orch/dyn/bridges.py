#!/usr/bin/env python3
"""Pure integration bridges connecting dynamic JEV party math to existing orchestrators.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, ZDR-omitted, 3-Zone safe.
Preserves managed model policy (`swe-2-1-max`), 401/403/429 no-retry,
DELIVERY_UNKNOWN -> RECONCILE_DELIVERY, unconfirmed DONE -> VERIFY_UNCONFIRMED_DONE,
and legacy 3-line subagent inject block compatibility.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.agy_native_policy import native_model_excluded  # noqa: E402
from scripts.devin_free_model_policy import managed_model_id  # noqa: E402
from scripts.orch.contracts import (  # noqa: E402
    AgentCapabilityProfile,
    SCHEMA_VERSION,
    TaskDescriptor,
    TelemetryObservation,
    infer_task_class,
)
from scripts.orch.dyn import adaptive_allocator  # noqa: E402
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.pacing_hazard import compare_execution_modes, evaluate_swap_hazard  # noqa: E402
from scripts.orch.dyn.party_loadout import compose_party, select_loadout  # noqa: E402
from scripts.orch.dyn.telemetry import (  # noqa: E402
    _classify_censor,
    _dur_sec,
    _normalize_model,
    _redact_str,
    _ts_iso,
)
from scripts.selfimprove.prescribe import FORBIDDEN_TARGET_PREFIXES  # noqa: E402

_PROTECTED_REBALANCE_ACTIONS = frozenset({
    "STOP_NO_RETRY",
    "RECONCILE_DELIVERY",
    "VERIFY_UNCONFIRMED_DONE",
    "RECONCILE_CONFLICT",
    "HOLD_STATUS_UNOBSERVED",
    "HOLD_RATELIMIT_NEEDS_CONFIRM",
    "KEEP_ACCEPTED",
})

_TRIAGE_MODELS = ("gemini-4-hydrogen-low", "gemini-4-hydrogen-medium")
_ARCHITECT_MODEL = "gpt-6.2-sol"
_JUDGE_MODEL = "gpt-6-sol"
_ROLE_CATALOG_MAX_AGE = timedelta(minutes=30)
_ROLE_CATALOG_MAX_CHARS = 16_384


def _current_role_models(path: Path) -> tuple[str, set[str]]:
    try:
        with path.open(encoding="utf-8-sig") as stream:
            raw = stream.read(_ROLE_CATALOG_MAX_CHARS + 1)
        if len(raw) > _ROLE_CATALOG_MAX_CHARS:
            return "invalid", set()
        catalog = json.loads(raw)
        observed = datetime.fromisoformat(catalog["observedAt"])
        models = catalog["models"]
        if not isinstance(models, list) or not all(isinstance(model, str) for model in models):
            return "invalid", set()
        age = datetime.now(timezone.utc) - observed
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return "invalid", set()
    if not timedelta(0) <= age <= _ROLE_CATALOG_MAX_AGE:
        return "stale", set()
    return "current", set(models)


def _role_routes(tasks: list[dict[str, Any]], catalog_path: Path) -> dict[str, Any]:
    catalog_status, raw_available = _current_role_models(catalog_path)
    available = {m for m in raw_available if not native_model_excluded(m, f"agy:{m}")}
    rows = []
    for index, raw in enumerate(tasks):
        task = TaskDescriptor.normalize(raw, index)
        managed = raw.get("model") or managed_model_id()
        if managed in ("auto", "default") or native_model_excluded(str(managed), f"agy:{managed}"):
            managed = managed_model_id()
        triage = next((model for model in _TRIAGE_MODELS if model in available), managed)
        needs_architect = task.difficulty == "high" or task.repeated_failures > 0
        needs_judge = task.access == "edit" or task.priority == 0
        steps = []
        if needs_architect:
            steps.append({"role": "architecture", "model": _ARCHITECT_MODEL if _ARCHITECT_MODEL in available else None})
        if task.access == "edit":
            steps.append({"role": "implementation", "model": managed})
        elif not needs_architect:
            steps.append({"role": "triage", "model": triage})
        if needs_judge:
            steps.append({"role": "judge", "model": _JUDGE_MODEL if _JUDGE_MODEL in available else None})
        rows.append({"worker": raw.get("worker") or task.worker, "steps": steps})
    return {"mode": "recommendation", "catalogStatus": catalog_status, "tasks": rows}


def _sha16(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _default_profiles(primary_model: str) -> dict[str, AgentCapabilityProfile]:
    if not primary_model or native_model_excluded(str(primary_model), f"agy:{primary_model}"):
        primary_model = managed_model_id()
    return {
        f"devin:{primary_model}": AgentCapabilityProfile(
            agent_id=f"devin:{primary_model}", agent_family="devin", model=primary_model,
            role_archetype="burst", alpha=3.0, beta=1.0, cooldown_alpha=4.0, cooldown_beta=1.0,
            dur_p50_sec=420.0, dur_p90_sec=900.0, tokens_mean=1_100_000.0, effective_n=2.0,
            stats={"attack": 75.0, "burst": 76.0, "defense": 68.0, "synergy": 65.0, "support": 55.0},
        ),
        "codex:gpt-6.2-sol": AgentCapabilityProfile(
            agent_id="codex:gpt-6.2-sol", agent_family="codex", model="gpt-6.2-sol",
            role_archetype="judge", alpha=4.0, beta=1.0, cooldown_alpha=5.0, cooldown_beta=1.0,
            dur_p50_sec=360.0, dur_p90_sec=750.0, tokens_mean=850_000.0, effective_n=3.0,
            stats={"attack": 86.0, "burst": 82.0, "defense": 88.0, "synergy": 72.0, "support": 65.0},
        ),
        "agy:gemini-4-carbon-high": AgentCapabilityProfile(
            agent_id="agy:gemini-4-carbon-high", agent_family="agy", model="gemini-4-carbon-high",
            role_archetype="commander", alpha=4.5, beta=1.0, cooldown_alpha=5.5, cooldown_beta=1.0,
            dur_p50_sec=180.0, dur_p90_sec=360.0, tokens_mean=260_000.0, effective_n=3.0,
            stats={"attack": 84.0, "support": 82.0, "attack_speed": 72.0, "synergy": 88.0, "defense": 85.0},
        ),
        "agy:gemini-4-hydrogen-xhigh": AgentCapabilityProfile(
            agent_id="agy:gemini-4-hydrogen-xhigh", agent_family="agy", model="gemini-4-hydrogen-xhigh",
            role_archetype="support", alpha=4.0, beta=1.0, cooldown_alpha=6.0, cooldown_beta=1.0,
            dur_p50_sec=110.0, dur_p90_sec=220.0, tokens_mean=180_000.0, effective_n=3.0,
            stats={"attack": 48.0, "support": 84.0, "attack_speed": 82.0, "synergy": 74.0, "defense": 62.0},
        ),
    }


def _load_profiles_map(store_path: Path | None, primary_model: str) -> dict[str, AgentCapabilityProfile]:
    profs = _default_profiles(primary_model)
    if store_path is not None and Path(store_path).is_file():
        store = CapabilityStore(store_path=Path(store_path))
        for profile in store.all_profiles():
            if (profile.task_class == "all"
                    and not adaptive_allocator.is_placeholder_model(profile.model)
                    and not native_model_excluded(
                        profile.agent_id, profile.model, f"agy:{profile.model}", f"{profile.agent_family}:{profile.model}"
                    )):
                profs[profile.agent_id] = profile
    return profs


def _jev_probs_for_task(
    client: Any,
    desc: TaskDescriptor,
    profs: dict[str, AgentCapabilityProfile],
) -> dict[str, float]:
    if client is None or getattr(client, "mode", "off") == "off":
        return {}
    from scripts.orch.dyn.jev_wire import default_orchestration_questions
    state = {
        "task_class": desc.task_class,
        "access": desc.access,
        "priority": desc.priority,
        "n_allowed_paths": len(desc.allowed_paths),
        "depends_on_count": len(desc.depends_on),
        "repeated_failures": desc.repeated_failures,
        "posterior_accept_mean": 0.72,
        "cooldown_survival": 0.85,
    }
    res = client.evaluate(state, default_orchestration_questions(include_swap=False))
    tsl = res.get("task_success_likelihood")
    if tsl is None or tsl.verdict != "ok":
        return {}
    cp = tsl.calibrated_probs or tsl.probabilities
    p_hi = max(0.05, min(0.95, 0.88 * float(cp.get("HIGH", 0.33)) + 0.55 * float(cp.get("MEDIUM", 0.34)) + 0.18 * float(cp.get("LOW", 0.33))))
    return {aid: p_hi for aid in profs}


def _compose_one_task(
    raw_t: Any,
    desc: TaskDescriptor,
    primary_model: str,
    profs: dict[str, AgentCapabilityProfile],
    qs: dict[str, Any],
    client: Any,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    raw_model = str((raw_t or {}).get("model") or "").strip() if isinstance(raw_t, dict) else ""
    preserved_model = primary_model if raw_model in ("", "auto", "default") else raw_model
    jprobs = _jev_probs_for_task(client, desc, profs)
    party = compose_party(desc, profs, queue_state=qs, jev_probs=jprobs)
    burst = next((s for s in party.stages if s.stage == "burst_attack"), party.stages[0] if party.stages else None)
    lo_dict = burst.loadout.to_dict() if burst else select_loadout(desc, "devin", "burst_attack").to_dict()
    rank_row = {
        "worker": desc.worker,
        "title": desc.title,
        "task_class": desc.task_class,
        "priority": desc.priority,
        "difficulty": desc.difficulty,
        "decision_mode": party.decision_mode,
        "total_ev": party.total_ev,
        "party_synergy_lift": party.party_synergy_lift,
        "preserved_model": preserved_model,
        "loadout_id": lo_dict.get("loadout_id"),
        "skill_count": len(lo_dict.get("skills") or ()),
    }
    return party.to_dict(), lo_dict, rank_row


def enhance_fleet_validation(
    tasks: list[dict[str, Any]],
    *,
    store_path: Path | None = None,
    jev_mode: str = "off",
    queue_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Enrich fleet validation with party plans, pacing, loadouts, and EV rankings without mutating model policy."""
    qs = dict(queue_state or {})
    primary_model = managed_model_id()
    default_store = ROOT / "data" / "agent-handoff" / "orch-dynamic" / "capability_store.json"
    eff_store = Path(store_path) if store_path is not None else (default_store if default_store.is_file() else None)
    profs = _load_profiles_map(eff_store, primary_model)
    descs = [TaskDescriptor.normalize(t if isinstance(t, dict) else {}, i) for i, t in enumerate(tasks)]
    pacing = compare_execution_modes(
        descs,
        free_ram_gb=float(qs.get("free_ram_gb") or 16.0),
        queue_depth=int(qs.get("queue_depth") or 0),
        cooldown_hits_lookback=int(qs.get("cooldown_hits_lookback") or 0),
        burst_rate_limit_prob=float(qs.get("burst_rate_limit_prob") or 0.20),
        use_monte_carlo=False,
    )
    endpoint = str(qs["mock_url"]) if jev_mode == "loopback" and qs.get("mock_url") else None
    mock_srv = None
    if jev_mode == "loopback" and not endpoint:
        from scripts.orch.dyn.jev_mock import JevOrchMockServer
        mock_srv = JevOrchMockServer()
        endpoint = mock_srv.url
    try:
        if jev_mode == "off":
            client = None
        else:
            from scripts.orch.dyn.jev_wire import JevOrchClient
            client = JevOrchClient(mode=jev_mode, endpoint=endpoint)
        party_plans, loadouts, rankings = [], {}, []
        for raw_t, desc in zip(tasks, descs):
            p_dict, lo_dict, rank_row = _compose_one_task(raw_t, desc, primary_model, profs, qs, client)
            party_plans.append(p_dict)
            loadouts[desc.worker] = lo_dict
            rankings.append(rank_row)
    finally:
        if mock_srv is not None:
            mock_srv.stop()
    rankings.sort(key=lambda r: (-float(r["total_ev"]), int(r["priority"]), str(r["worker"])))
    out = {
        "schema_version": SCHEMA_VERSION,
        "jev_mode": jev_mode,
        "capability_store_loaded": eff_store is not None and eff_store.is_file(),
        "execution_pacing": pacing,
        "recommended_mode": pacing["recommended_mode"],
        "recommended_batch_size": pacing["recommended_batch_size"],
        "recommended_stagger_sec": pacing["recommended_stagger_sec"],
        "party_plans": party_plans,
        "loadouts": loadouts,
        "ev_rankings": rankings,
        "model_policy_preserved": primary_model,
    }
    if mock_srv is not None:
        out["jev_mock_calls"] = len(mock_srv.records)
    return out


def enrich_rebalance_health(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None,
    legacy_health: dict[str, Any],
    telemetry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach swapHazard judgment while strictly keeping STOP_NO_RETRY/RECONCILE_DELIVERY/VERIFY_UNCONFIRMED_DONE overrides."""
    out = dict(legacy_health or {})
    legacy_action = str(out.get("action") or "")
    hazard = evaluate_swap_hazard(worker, status_row, telemetry).to_dict()
    hazard["invariantOverride"] = False
    if legacy_action in _PROTECTED_REBALANCE_ACTIONS:
        hazard["action"] = legacy_action
        hazard["compressed_context_hint"] = ""
        hazard["invariantOverride"] = True
        out["action"] = legacy_action
    elif hazard.get("action") in ("STOP_NO_RETRY", "RECONCILE_DELIVERY"):
        out["action"] = str(hazard["action"])
        out["readyToRespawn"] = False
        out["retrySafe"] = False
        hazard["invariantOverride"] = True
    elif hazard.get("action") == "VERIFY_FIRST":
        out["action"] = "VERIFY_UNCONFIRMED_DONE"
        out["readyToRespawn"] = False
        hazard["action"] = "VERIFY_UNCONFIRMED_DONE"
        hazard["invariantOverride"] = True
    out["swapHazard"] = hazard
    return out


def recommend_subagent_loadout(
    base_dispatch: dict[str, Any],
    task_goal: str = "",
    access: str = "read-only",
) -> dict[str, Any]:
    """Attach minimal <=3-skill loadout recommendation without altering legacy 3-line block."""
    out = dict(base_dispatch or {})
    targets = [str(p) for p in (out.get("targets") or []) if str(p).strip()]
    acc = "read-only" if str(access or "read-only").strip().lower().startswith("read") else "edit"
    desc = TaskDescriptor.normalize({
        "title": "subagent-dispatch",
        "goal": task_goal or str(out.get("matchedRule") or "inspect target"),
        "access": acc,
        "allowed_paths": targets,
    })
    stage = "pre_support" if acc == "read-only" else "burst_attack"
    loadout = select_loadout(desc, "subagent", stage)
    lo_dict = loadout.to_dict()
    raw_skills = list(dict.fromkeys(str(s).strip() for s in (lo_dict.get("skills") or ()) if str(s).strip()))
    dropped = raw_skills[3:]
    lo_dict["skills"] = raw_skills[:3]
    out["loadout"] = lo_dict
    out["loadoutSummary"] = {
        "loadout_id": loadout.loadout_id,
        "skills": list(lo_dict["skills"]),
        "skill_count": len(lo_dict["skills"]),
        "droppedSkills": dropped,
        "verify_cmd": loadout.verify_cmd,
        "roi_score": loadout.roi_score,
    }
    return out


def _extract_tokens_and_dur(w: dict[str, Any], s: dict[str, Any]) -> tuple[int | None, float | None, str, str]:
    usage = s.get("usage") if isinstance(s.get("usage"), dict) else {}
    tok_tot = usage.get("total_tokens", usage.get("totalTokens"))
    if tok_tot is None and (usage.get("input_tokens") is not None or usage.get("output_tokens") is not None):
        tok_tot = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
    start_raw = str(s.get("startedAt") or w.get("startedAt") or "")
    end_raw = str(s.get("endedAt") or w.get("endedAt") or "")
    exec_sec = _dur_sec(start_raw or None, end_raw or None)
    if exec_sec is None and isinstance(s.get("elapsedMs"), (int, float)) and s["elapsedMs"] >= 0:
        exec_sec = round(float(s["elapsedMs"]) / 1000.0, 3)
    return (int(tok_tot) if isinstance(tok_tot, (int, float)) else None), exec_sec, start_raw, end_raw


def _entry_to_observation(w: dict[str, Any], s: dict[str, Any]) -> TelemetryObservation | None:
    state_raw = str(s.get("state") or w.get("state") or "").upper()
    accepted_raw = s.get("accepted") if "accepted" in s else w.get("accepted")
    acc_st = str(s.get("acceptanceStatus") or w.get("acceptanceStatus") or "").upper()
    terminal = bool(s.get("terminal") or w.get("terminal"))
    is_term = state_raw in ("DONE", "FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED", "NEEDS_CONFIRM", "CANCELLED", "RATE_LIMITED", "DELIVERY_UNKNOWN")
    if not terminal and not is_term:
        return None
    reason, verdict = str(s.get("reason") or w.get("reason") or ""), str(s.get("verdict") or w.get("verdict") or "")
    censor, accepted, state = _classify_censor(state_raw, reason, verdict, acc_st, accepted_raw)
    if state_raw == "DONE" and accepted_raw is None and acc_st in ("", "UNKNOWN", "UNVERIFIED", "NONE"):
        censor, accepted, state = "dedupe_unknown", None, "DONE_UNCONFIRMED"
    model = _normalize_model(s.get("modelSeen") or s.get("modelArg") or s.get("requestedModel") or w.get("model") or managed_model_id())
    access = str(w.get("access") or "read-only").strip().lower()
    paths = [str(p) for p in (w.get("allowed_paths") or w.get("allowedPaths") or []) if isinstance(p, str)]
    tok_tot, exec_sec, start_raw, end_raw = _extract_tokens_and_dur(w, s)
    is_sol_fb = w.get("executor") == "sol62_fallback" or isinstance(w.get("solFallback"), dict) or model == adaptive_allocator.SOL62_MODEL
    if is_sol_fb:
        model = _normalize_model((w.get("solFallback") or {}).get("model") or adaptive_allocator.SOL62_MODEL)
        source_kind = "codex_sol_fallback"
        agent_id = _redact_str(f"codex:{model}")
        if exec_sec is None and isinstance((w.get("solFallback") or {}).get("totalDurationSec"), (int, float)):
            exec_sec = round(float(w["solFallback"]["totalDurationSec"]), 3)
    else:
        source_kind = "devin_sub"
        agent_id = _redact_str(f"devin:{model}")
    usage = s.get("usage") if isinstance(s.get("usage"), dict) else {}
    steps = s.get("steps", usage.get("steps"))
    v2 = w.get("sol2Verification") if isinstance(w.get("sol2Verification"), dict) else {}
    ver_pass = True if (acc_st == "PASS" or v2.get("ok") is True) else (False if acc_st == "FAIL" else None)
    return TelemetryObservation(
        source_kind=source_kind,
        agent_id=agent_id,
        model=_redact_str(model),
        task_class=infer_task_class(access, paths, str(w.get("title") or "")),
        access=access,
        n_allowed_paths=len(paths),
        state=_redact_str(state, "UNKNOWN"),
        accepted=accepted,
        censor_kind=censor,
        exec_sec=exec_sec,
        queue_wait_sec=_dur_sec(s.get("createdAt") or w.get("createdAt"), start_raw or None),
        steps=steps if isinstance(steps, int) else None,
        total_tokens=tok_tot,
        verifier_passed=ver_pass,
        loadout_id=_redact_str(w.get("loadoutId") or w.get("loadout_id"), "") or None,
        observed_at_utc=_ts_iso(end_raw or start_raw or s.get("updatedAt") or w.get("updatedAt")),
    )


def record_fleet_outcomes_to_store(
    manifest: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
    *,
    store_path: Path | None = None,
    repo_root: Path | None = None,
    refresh_strategy: bool = True,
) -> dict[str, Any]:
    """Convert terminal/accepted fleet receipts into TelemetryObservations and update CapabilityStore."""
    entries = manifest.get("workers") if isinstance(manifest.get("workers"), list) else (manifest.get("runs") if isinstance(manifest.get("runs"), list) else [])
    store = CapabilityStore(store_path=Path(store_path) if store_path is not None else None)
    observations: list[TelemetryObservation] = []
    skipped = 0
    for w in entries:
        if not isinstance(w, dict) or w.get("capabilityRecorded") is True:
            skipped += 1
            continue
        rid = w.get("run_id")
        s = by_id.get(rid, {}) if rid and isinstance(by_id, dict) else {}
        obs = _entry_to_observation(w, s if isinstance(s, dict) else {})
        if obs is None:
            skipped += 1
            continue
        rkey = f"{rid or w.get('worker')}:{obs.state}:{obs.accepted}:{obs.exec_sec}:{obs.total_tokens}"
        if store.has_recorded_receipt(rkey):
            w["capabilityRecorded"] = True
            skipped += 1
            continue
        store.record_outcome(obs, save=False)
        store.mark_recorded_receipt(rkey)
        w["capabilityRecorded"] = True
        observations.append(obs)
    strategy_path = None
    if store_path is not None and observations:
        store.save()
        if repo_root is not None and refresh_strategy:
            adaptive_allocator.refresh_allocation_strategy(store, repo_root=Path(repo_root))
            strategy_path = str(Path(repo_root) / adaptive_allocator.STRATEGY_REL_PATH)
    return {
        "schema_version": SCHEMA_VERSION,
        "recorded": len(observations),
        "skipped": skipped,
        "profiles_count": len(store.all_profiles()),
        "observations": [o.to_dict() for o in observations],
        "store_path": str(store_path) if store_path is not None else None,
        "strategy_path": strategy_path,
        "strategy_refreshed": bool(strategy_path is not None),
    }


def record_progress_outcomes_to_store(
    progress_doc: dict[str, Any],
    *,
    store_path: Path | None = None,
    repo_root: Path = ROOT,
    refresh_strategy: bool = True,
) -> dict[str, Any]:
    """Ingest terminal devin-fleet-progress/v1 jobs (Devin & SOL 6.2) into CapabilityStore."""
    jobs = progress_doc.get("jobs") if isinstance(progress_doc.get("jobs"), dict) else {}
    workers: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    synthetic_skipped = 0
    for jid, jrow in jobs.items():
        if not isinstance(jrow, dict):
            continue
        stage = str(jrow.get("stage") or "").upper()
        if stage not in ("PASS", "FAIL"):
            continue
        raw_rid = str(jrow.get("run_id") or "").strip()
        if not raw_rid or raw_rid.startswith("progress-"):
            synthetic_skipped += 1
            continue
        w_entry = {**jrow, "worker": jrow.get("worker") or jid, "run_id": raw_rid, "terminal": True,
                   "accepted": (stage == "PASS"), "acceptanceStatus": "PASS" if stage == "PASS" else "FAIL"}
        workers.append(w_entry)
        by_id[raw_rid] = {"run_id": raw_rid, "state": "DONE" if stage == "PASS" else "FAILED", "terminal": True,
                          "accepted": (stage == "PASS"), "acceptanceStatus": "PASS" if stage == "PASS" else "FAIL",
                          "modelSeen": jrow.get("modelSeen"), "reason": jrow.get("blockerReason") or ""}
    eff_store = Path(store_path) if store_path is not None else (Path(repo_root) / "data" / "agent-handoff" / "orch-dynamic" / "capability_store.json")
    res = record_fleet_outcomes_to_store(
        {"workers": workers},
        by_id,
        store_path=eff_store,
        repo_root=repo_root,
        refresh_strategy=refresh_strategy,
    )
    res["syntheticSkipped"] = synthetic_skipped
    return res


def _safe_target(target_id: str) -> str:
    clean = str(target_id or "").strip()
    if not clean or any(clean.startswith(p) for p in FORBIDDEN_TARGET_PREFIXES):
        return f"advisory.{clean}"
    return clean


def _evidence_and_sessions(obs: list[TelemetryObservation]) -> tuple[list[str], list[str], bool]:
    ev_ids = [f"obs-{i}-{_sha16(o.to_dict())[:8]}" for i, o in enumerate(obs[-12:])]
    sess = sorted({f"{o.source_kind}:{o.agent_id}:{str(o.observed_at_utc)[:16]}" for o in obs})
    return ev_ids, sess[:8], not (len(ev_ids) >= 3 and len(sess) >= 2)


def _top_agent_note(obs: list[TelemetryObservation]) -> str:
    by_agent: dict[str, list[float]] = {}
    for o in obs:
        if o.censor_kind == "none" and o.accepted is not None:
            by_agent.setdefault(o.agent_id, []).append(1.0 if o.accepted else 0.0)
    return max(by_agent, key=lambda a: (sum(by_agent[a]) / len(by_agent[a]), len(by_agent[a]))) if by_agent else obs[0].agent_id


def _capability_memory_note(obs: list[TelemetryObservation]) -> dict[str, Any]:
    count = len(obs)
    top = _top_agent_note(obs)
    rate = sum(o.censor_kind == "rate_limit" for o in obs) / count
    evidence, sessions, explicit = _evidence_and_sessions(obs)
    middle = count // 2
    return {
        "targetId": _safe_target("note.capability_telemetry_digest"), "kind": "shared_memory_note", "beforeRevision": 1,
        "proposal": {
            "note": f"Observed {count} runs; top_agent={top}; rl_rate={rate:.2f}.",
            "topAgent": top, "observationCount": count,
        },
        "evidenceIds": evidence, "sessionIds": sessions,
        "controlHash": _sha16([o.to_dict() for o in obs[:middle]]),
        "canaryHash": _sha16([o.to_dict() for o in obs[middle:]]),
        "primaryMetric": "completion_rate", "explicitCorrection": explicit, "score": 1.4,
    }


def emit_capability_prescriptions(obs: list[TelemetryObservation]) -> list[dict[str, Any]]:
    """Emit 3-zone-safe fluid_parameter/skill_health_advisory/shared_memory_note proposals."""
    if not obs:
        return []
    n = len(obs)
    ev_ids, sess_ids, explicit = _evidence_and_sessions(obs)
    rl_rate = sum(1 for o in obs if o.censor_kind == "rate_limit") / n
    loop_rate = sum(1 for o in obs if o.hot_loop or o.error_loop or o.duplicate_reads >= 5) / n
    wide_fail = sum(1 for o in obs if o.n_allowed_paths >= 4 and o.accepted is False)
    ctrl_h, can_h = _sha16([o.to_dict() for o in obs[: max(1, n // 2)]]), _sha16([o.to_dict() for o in obs[max(1, n // 2) :]])
    proposals: list[dict[str, Any]] = []
    if rl_rate >= 0.15 or wide_fail >= 1 or n >= 3:
        rec_batch = max(2, min(20, int(round(12 * (1.0 - 0.6 * min(1.0, rl_rate))))))
        proposals.append({
            "targetId": _safe_target("fluid.dyn_pacing_and_brief"), "kind": "fluid_parameter", "beforeRevision": 1,
            "proposal": {"readyBatchLimit": rec_batch, "briefProfile": "compact", "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}},
            "evidenceIds": ev_ids, "sessionIds": sess_ids, "controlHash": ctrl_h, "canaryHash": can_h,
            "primaryMetric": "completion_rate", "explicitCorrection": explicit, "score": round(2.0 + rl_rate, 3),
        })
    if loop_rate > 0.0 or any((o.cache_hit_pct is not None and o.cache_hit_pct < 35.0) for o in obs):
        proposals.append({
            "targetId": _safe_target("advisory.skill_health_loadout"), "kind": "skill_health_advisory", "beforeRevision": 1,
            "proposal": {"advisory": "enforce_le_3_skills_and_early_atif_swap", "hotLoopRate": round(loop_rate, 4), "wideFailures": wide_fail},
            "evidenceIds": ev_ids, "sessionIds": sess_ids, "controlHash": ctrl_h, "canaryHash": can_h,
            "primaryMetric": "token_efficiency", "explicitCorrection": explicit, "score": round(1.8 + loop_rate, 3),
        })
    eligible = [
        o for o in obs
        if not native_model_excluded(o.agent_id, o.model, f"agy:{o.model}", f"{o.source_kind}:{o.model}")
    ]
    if len(eligible) >= 3:
        proposals.append(_capability_memory_note(eligible))
    return proposals


def add_dyn_cli_args(parser: Any) -> None:
    """Register opt-in dynamic orchestration CLI flags cleanly onto an argparse parser."""
    parser.add_argument("--party-optimize", action="store_true")
    parser.add_argument("--preflight-reuse", action="store_true", help="Check reuse on validation and gate new submissions on launch")
    parser.add_argument("--jev-mode", choices=("off", "local_calibrated", "loopback"), default="off")
    parser.add_argument("--jev-endpoint", default=None)
    parser.add_argument("--capability-store", default=None)
    parser.add_argument("--role-catalog", help="Local JSON with observedAt and available models for role recommendations")


def attach_fleet_party_opt(out: dict[str, Any], tasks: list[dict[str, Any]], args: Any) -> None:
    """Attach the requested role, preflight-reuse, and party recommendations without changing dispatch."""
    catalog = getattr(args, "role_catalog", None)
    if catalog and out.get("ok", True):
        out["roleRouting"] = _role_routes(tasks, Path(catalog))
    if getattr(args, "preflight_reuse", False):
        from scripts.orch import devin_session_hub as dhub
        rows = [dhub.preflight_dispatch(ROOT, t if isinstance(t, dict) else {}) for t in tasks]
        # A continuation needs its bound packet, never the original launch plan.
        eligible = [r.get("decision") == "DISPATCH_RESIDUAL" and r.get("spawnNewSession") is True
                    for r in rows]
        out["preflightReuse"] = {
            "total": len(rows),
            "reusableOrInFlight": eligible.count(False),
            "decisions": [
                {"worker": (tasks[i] or {}).get("worker", f"w{i}"), "decision": r.get("decision"),
                 "existingRunId": r.get("existingRunId"), "spawnNewSession": eligible[i]}
                for i, r in enumerate(rows)
            ],
        }
    jev_mode = getattr(args, "jev_mode", "off")
    if not (getattr(args, "party_optimize", False) or jev_mode != "off"):
        return
    qs = {"mock_url": args.jev_endpoint} if getattr(args, "jev_endpoint", None) else None
    sp = Path(args.capability_store) if getattr(args, "capability_store", None) else None
    out["partyOptimization"] = enhance_fleet_validation(tasks, store_path=sp, jev_mode=jev_mode, queue_state=qs)


def partition_preflight(tasks, options, args):
    """Bind decisions to this plan before any edit claim, preserving deferred evidence."""
    attach_fleet_party_opt(options, tasks, args)
    if not getattr(args, "preflight_reuse", False):
        return tasks, []
    decisions = options.get("preflightReuse", {}).get("decisions", [])
    if [d.get("worker") for d in decisions] != [t["worker"] for t in tasks]:
        raise ValueError("preflight_decisions_unbound")
    ready, deferred = [], []
    for task, decision in zip(tasks, decisions):
        if decision.get("spawnNewSession") is True and decision.get("decision") == "DISPATCH_RESIDUAL":
            ready.append(task)
            continue
        # A prior ID is evidence for reconciliation, never a new delegation or acceptance.
        row = {k: task[k] for k in ("worker", "index", "title", "access", "allowed_paths")}
        deferred.append(dict(row, delegated=False, claimStatus="n/a", run_id=None,
                             state="HOLD", reason=decision.get("decision") or "preflight_unknown",
                             existingRunId=decision.get("existingRunId")))
    return ready, deferred


def record_fleet_cap(doc: dict[str, Any], by_id: dict[str, Any], args: Any, repo_root: Path) -> dict[str, Any] | None:
    """Persist terminal fleet outcomes when opt-in dynamic orchestration flags are supplied."""
    if not (getattr(args, "party_optimize", False) or getattr(args, "capability_store", None)):
        return None
    sp = None if getattr(args, "dry_run", False) else (
        Path(args.capability_store)
        if getattr(args, "capability_store", None)
        else (Path(repo_root) / "data" / "agent-handoff" / "orch-dynamic" / "capability_store.json")
    )
    return record_fleet_outcomes_to_store(doc, by_id, store_path=sp, repo_root=repo_root)
