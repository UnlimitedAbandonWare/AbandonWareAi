#!/usr/bin/env python3
"""Carbon-first Change Challenger engine (status, dynamic plan, 9-KPI quantify, CAS rollback).

Ports Codex's bounded startup cockpit, trace-reuse precheck, dynamic tier allocation,
and observed-only KPI evaluation into Antigravity Desktop without duplicating owners.
Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8 safe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCHEMA = "awx.agy-challenger-engine.v1"
COCKPIT_WIRE_CAP = 1320
COMPLEX_HINT_RE = re.compile(
    r"\b(?:architect(?:ure)?|multi[-_ ]?wave|campaign|orchestrat\w*|refactor|cross[-_ ]?module|challenger)\b|"
    r"아키텍처|멀티\s*웨이브|캠페인|오케스트레|성능\s*증폭|교차\s*검증",
    re.I,
)
CHANGE_KEY_MAP: dict[str, tuple[str, ...]] = {
    "C1": ("deployed_agy_websearch_hook",),
    "C2": ("agy_native_policy", "agy_fleet_hook"),
    "C3": ("central_exec_coordinator", "coord_state_json"),
    "C4": ("agy_fleet_mcp_core",),
    "C5": ("agy_desktop_session_patterns",),
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        return _sha256_bytes(path.read_bytes())
    except OSError:
        return None


def _read_json(path: Path) -> Any:
    """Read JSON from UTF-8, UTF-8-SIG, or UTF-16LE/BE BOM-encoded files without silent corruption."""
    try:
        if not path.is_file():
            return None
        raw = path.read_bytes()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
        return json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _latest_transcript(brain_dir: Path | None = None) -> Path | None:
    root = brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    if not root.is_dir():
        return None
    newest: tuple[int, Path] | None = None
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                logs_dir = Path(entry.path) / ".system_generated" / "logs"
                for fname in ("transcript.jsonl", "transcript_full.jsonl"):
                    cand = logs_dir / fname
                    try:
                        st = cand.lstat()
                    except OSError:
                        continue
                    if newest is None or st.st_mtime_ns > newest[0]:
                        newest = (st.st_mtime_ns, cand)
                    break
    except OSError:
        return None
    return newest[1] if newest else None


def _trace_index_count(root: Path) -> int:
    idx = root / "var" / "central-coord" / "verified_trace_index.jsonl"
    try:
        if not idx.is_file():
            return 0
        with idx.open("r", encoding="utf-8", errors="replace") as fh:
            return sum(1 for ln in fh if ln.strip())
    except OSError:
        return 0


def _coord_counts(root: Path) -> dict[str, Any]:
    try:
        import central_exec_coordinator as coord
        doc = coord.read_status(coord.Store(root / "var" / "central-coord"), read_only=True)
        return dict(doc.get("counts") or {})
    except Exception:
        return {}


def _eye_admission(root: Path) -> dict[str, Any]:
    try:
        from scripts.orch.eye import query_eye
        res = query_eye("admission", force_refresh=False, cap_bytes=1200, repo_root=root)
        adm = res.get("admission") if isinstance(res, dict) else None
        if not isinstance(adm, dict):
            return {}
        return {
            "mode": adm.get("mode"),
            "effectiveSlots": adm.get("effectiveSlots"),
            "providerCap": adm.get("providerCap"),
            "providerHeadroom": adm.get("providerHeadroom"),
        }
    except Exception:
        return {}


def _campaign_summary(root: Path, campaign_id: str) -> dict[str, Any] | None:
    cdir = root / "data" / "agent-handoff" / "agy-campaigns" / campaign_id
    doc = _read_json(cdir / "campaign.json")
    if not isinstance(doc, dict):
        return None
    return {
        "id": campaign_id,
        "status": doc.get("status"),
        "owner": doc.get("executionOwner"),
        "waves": len(doc.get("waves") or []),
    }


def _resolve_challenger_model_policy(
    root: Path,
    *,
    model: str | None = None,
    transcript_path: Path | None = None,
    explicit_policy: str | None = None,
) -> dict[str, Any]:
    import agy_native_policy as npol

    req = str(model or "").strip().lower()
    if req in ("neon", "gemini-4-neon"):
        return npol.resolve_model_execution_policy(selected_model=npol.NEON, repo_root=root, explicit_policy=explicit_policy)
    if req in ("carbon", "gemini-4-carbon"):
        return npol.resolve_model_execution_policy(selected_model=npol.CARBON, repo_root=root, explicit_policy=explicit_policy)
    if req in ("hydrogen", "gemini-4-hydrogen"):
        return npol.resolve_model_execution_policy(selected_model=npol.HYDROGEN, repo_root=root, explicit_policy=explicit_policy)

    t_path = transcript_path if transcript_path is not None else (_latest_transcript() if req == "auto" else None)
    sig: dict[str, Any] = {"selectedModel": None, "observedModel": None, "rawObservedModel": None}
    if t_path is not None:
        sig = npol.extract_transcript_model_signals(t_path)
        if sig.get("selectedModel") is None and sig.get("observedModel") is None:
            sib_full = t_path.parent / "transcript_full.jsonl"
            if sib_full != t_path and sib_full.is_file():
                sig = npol.extract_transcript_model_signals(sib_full)
    if req == "auto":
        return npol.resolve_model_execution_policy(
            selected_model=sig.get("selectedModel"),
            observed_model=sig.get("observedModel"),
            repo_root=root,
            explicit_policy=explicit_policy,
        )
    return npol.resolve_model_execution_policy(selected_model=npol.CARBON, repo_root=root)


def collect_status(
    root: Path = REPO_ROOT,
    *,
    campaign_id: str = "",
    transcript_path: Path | None = None,
    cap_bytes: int = COCKPIT_WIRE_CAP,
    explicit_policy: str | None = None,
) -> dict[str, Any]:
    """Build a bounded <1.32KB model-aware status packet for CLI or MCP cockpit."""
    t_path = transcript_path or _latest_transcript()
    model_sig: dict[str, Any] = {"selectedModel": None, "observedModel": None, "rawObservedModel": None}
    model_pol: dict[str, Any] = {}
    try:
        import agy_native_policy as npol
        if t_path is not None:
            model_sig = npol.extract_transcript_model_signals(t_path)
            if model_sig.get("selectedModel") is None and model_sig.get("observedModel") is None:
                sib_full = t_path.parent / "transcript_full.jsonl"
                if sib_full != t_path and sib_full.is_file():
                    model_sig = npol.extract_transcript_model_signals(sib_full)
        model_pol = npol.resolve_model_execution_policy(
            selected_model=model_sig.get("selectedModel"),
            observed_model=model_sig.get("observedModel"),
            repo_root=root,
            explicit_policy=explicit_policy,
        )
    except Exception:
        model_pol = {}
    packet: dict[str, Any] = {
        "ok": True,
        "schema": SCHEMA,
        "neonLead": model_pol.get("executionProfile") == "NEON_ACTIVE_DEV",
        "carbonLead": model_pol.get("executionProfile") == "CARBON_ACTIVE_DEV",
        "nativeModel": {
            "selected": model_sig.get("selectedModel"),
            "observed": model_sig.get("observedModel"),
            "raw": model_sig.get("rawObservedModel"),
        },
        "modelPolicy": {
            "profile": model_pol.get("executionProfile"),
            "activeModel": model_pol.get("activeModel"),
            "source": model_pol.get("policySource"),
            "directWorkAllowed": model_pol.get("directWorkAllowed"),
            "summaryOnly": model_pol.get("summaryOnlyContext"),
            "promptBudgetKB": int((model_pol.get("promptBudgetBytes") or 12288) // 1024),
        },
        "admission": _eye_admission(root),
        "coord": _coord_counts(root),
        "traceIndexEntries": _trace_index_count(root),
    }
    if campaign_id:
        camp = _campaign_summary(root, campaign_id)
        if camp is not None:
            packet["campaign"] = camp

    def _wire_len(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if _wire_len(packet) > cap_bytes and "campaign" in packet:
        packet.pop("campaign", None)
    if _wire_len(packet) > cap_bytes:
        packet["nativeModel"].pop("raw", None)
    if _wire_len(packet) > cap_bytes:
        packet.pop("admission", None)
    if _wire_len(packet) > cap_bytes:
        packet.pop("traceIndexEntries", None)
    return packet


def build_dynamic_plan(
    root: Path = REPO_ROOT,
    *,
    goal: str,
    files: list[str] | tuple[str, ...] = (),
    classroom: bool = False,
    model: str | None = None,
    transcript_path: Path | None = None,
    explicit_policy: str | None = None,
) -> dict[str, Any]:
    """Select optimal model-differentiated Carbon/Hydrogen/SOL/Devin allocation with trace-reuse lookup."""
    clean_files = [str(f).strip() for f in files if str(f).strip()]
    trace_hit: dict[str, Any] = {"classification": "UNCONFIRMED"}
    try:
        from scripts.orch.trace_reuse_index import lookup_reusable_trace
        trace_hit = lookup_reusable_trace(
            {"goal": goal, "acceptance": ["verified"], "allowed_paths": clean_files, "access": "read-only"},
            root,
        )
    except Exception:
        pass

    adm = _eye_admission(root)
    eff_slots = int(adm.get("effectiveSlots") or 6)
    complex_hit = bool(COMPLEX_HINT_RE.search(goal))
    pol = _resolve_challenger_model_policy(
        root, model=model, transcript_path=transcript_path, explicit_policy=explicit_policy,
    )
    exec_profile = pol.get("executionProfile")

    if exec_profile == "UNIDENTIFIED_EXPLICIT_REQUIRED":
        return {
            "ok": False,
            "schema": SCHEMA,
            "tier": "POLICY_SELECTION_REQUIRED",
            "executionProfile": exec_profile,
            "modelIdentified": False,
            "requiresExplicitConfig": True,
            "neverGuessed": True,
            "configPath": "configs/agy-model-policy.json",
            "error": "runtime_model_unidentified_explicit_policy_required",
        }
    if exec_profile == "NEON_EXCLUDED":
        return {
            "ok": False,
            "schema": SCHEMA,
            "tier": "NEON_EXCLUDED",
            "executionProfile": exec_profile,
            "modelIdentified": True,
            "neonExcluded": True,
            "error": "neon_model_policy_excluded",
        }

    if exec_profile == "HYDROGEN_ORCHESTRATOR":
        if trace_hit.get("classification") == "DIRECT_REUSE":
            tier = "H0_HYDROGEN_REUSE_ONLY"
            sol_slots, devin_slots, use_wf = 0, 0, False
        elif len(clean_files) <= 2 and not complex_hit:
            tier = "H1_HYDROGEN_DELEGATED_MICRO"
            sol_slots = 1 if len(clean_files) >= 2 else 0
            devin_slots = min(max(1, len(clean_files) or 1), max(1, eff_slots))
            use_wf = False
        elif len(clean_files) <= 6 and not complex_hit:
            tier = "H2_HYDROGEN_SOL_DESIGN_DEVIN_EXEC"
            sol_slots = 2
            devin_slots = min(10, max(3, eff_slots))
            use_wf = False
        else:
            tier = "H3_HYDROGEN_FULL_ORCHESTRATOR"
            sol_slots = 5
            devin_slots = min(20, max(6, eff_slots))
            use_wf = False

        out: dict[str, Any] = {
            "ok": True,
            "schema": SCHEMA,
            "tier": tier,
            "classroom": bool(classroom),
            "executionProfile": exec_profile,
            "activeModel": pol.get("activeModel"),
            "policySource": pol.get("policySource"),
            "carbonMode": "Hydrogen Master Orchestrator (Distributed Execution)",
            "allocation": {
                "sol62Slots": sol_slots,
                "sol62VerifierReserved": 1 if sol_slots >= 2 else 0,
                "devinMaxSlots": devin_slots,
                "effectiveHostSlots": eff_slots,
                "useBatchSlice": True,
                "useRunWorkflow": use_wf,
                "directWorkAllowed": False,
                "summaryOnlyContext": True,
                "promptBudgetBytes": 32 * 1024,
            },
            "recommendedTools": [
                "agy_turn_cockpit",
                "agy_fleet_validate",
                "agy_fleet_launch",
                "agy_fleet_sol_packet",
                "agy_batch_slice",
            ],
            "traceReuse": {
                "classification": trace_hit.get("classification"),
                "priorRunId": trace_hit.get("priorRunId"),
                "guards": [g.get("id") for g in (trace_hit.get("counterexampleGuards") or []) if isinstance(g, dict)],
            },
        }
        return out

    is_neon_prof = (exec_profile == "NEON_ACTIVE_DEV")
    tier_prefix = "NEON" if is_neon_prof else "CARBON"
    if trace_hit.get("classification") == "DIRECT_REUSE":
        tier = f"T1_{tier_prefix}_DIRECT"
        sol_slots, devin_slots, use_wf = 0, 0, False
    elif classroom and len(clean_files) <= 4 and not complex_hit:
        tier = f"T2_{tier_prefix}_NATIVE_WORKFLOW"
        sol_slots, devin_slots, use_wf = 0, 0, True
    elif len(clean_files) <= 2 and not complex_hit:
        tier = f"T1_{tier_prefix}_DIRECT"
        sol_slots, devin_slots, use_wf = 0, 0, False
    elif len(clean_files) <= 6 and not complex_hit:
        tier = "T3_HYBRID_SLIM"
        sol_slots, devin_slots, use_wf = 2, min(6, max(3, eff_slots)), True
    else:
        tier = "T4_CHALLENGER_CAMPAIGN"
        sol_slots, devin_slots, use_wf = 5, min(20, max(6, eff_slots)), True

    out = {
        "ok": True,
        "schema": SCHEMA,
        "tier": tier,
        "classroom": bool(classroom),
        "executionProfile": exec_profile or "CARBON_ACTIVE_DEV",
        "activeModel": pol.get("activeModel") or "gemini-4-carbon",
        "policySource": pol.get("policySource") or "default_carbon",
        "carbonMode": "Gemini 4 Neon" if is_neon_prof else "Gemini 4 Carbon (High)",
        "allocation": {
            "sol62Slots": sol_slots,
            "sol62VerifierReserved": 1 if sol_slots >= 2 else 0,
            "devinMaxSlots": devin_slots,
            "effectiveHostSlots": eff_slots,
            "useBatchSlice": True,
            "useRunWorkflow": use_wf,
            "directWorkAllowed": True,
            "summaryOnlyContext": False,
            "selfCompute": "active",
            "avoidRedundantCalls": True,
            "promptBudgetBytes": 128 * 1024,
        },
        "traceReuse": {
            "classification": trace_hit.get("classification"),
            "priorRunId": trace_hit.get("priorRunId"),
            "guards": [g.get("id") for g in (trace_hit.get("counterexampleGuards") or []) if isinstance(g, dict)],
        },
    }
    if use_wf:
        out["workflowHint"] = (
            "Use run_workflow with phase() + parallel(items, fn) for read-only multi-angle "
            "verification, then reconcile via agy_batch_slice(hashes=...)."
        )
    return out


def _kpi(
    kpi_id: str,
    name: str,
    *,
    status: str,
    before: Any = None,
    after: Any = None,
    delta: Any = None,
    unit: str = "",
    numerator: Any = None,
    denominator: Any = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "id": kpi_id,
        "name": name,
        "status": status,
        "before": before,
        "after": after,
        "delta": delta,
        "unit": unit,
        "numerator": numerator,
        "denominator": denominator,
        "note": note,
    }


def quantify_before_after(before_dir: Path, after_dir: Path, *, evidence_dir: Path | None = None) -> dict[str, Any]:
    """Compute the 9 Change Challenger KPIs strictly from observed artifacts (no fabrication)."""
    agy_b = _read_json(before_dir / "agy_patterns_before.json") or {}
    agy_a = _read_json(after_dir / "agy_patterns_after.json") or {}
    codex_b = _read_json(before_dir / "codex_efficiency_before.json") or {}
    coord_b = _read_json(before_dir / "coord_status_before.json") or {}
    coord_a = _read_json(after_dir / "coord_status_after.json") or {}
    hook_b = _read_json(before_dir / "hook_replay_before.json") or {}
    hook_a = _read_json(after_dir / "hook_replay_after.json") or {}
    ev = _read_json(evidence_dir / "runtime_metrics.json") if evidence_dir else None
    ev = ev if isinstance(ev, dict) else {}

    def _pos_int(val: Any) -> int | None:
        return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else None

    out_b = (agy_b.get("toolOutcomes") or {})
    out_a = (agy_a.get("toolOutcomes") or {})
    sr_b, sr_a = out_b.get("successRate"), out_a.get("successRate")
    dec_b, dec_a = _pos_int(out_b.get("decided")), _pos_int(out_a.get("decided"))
    sr_valid = (
        isinstance(sr_b, (int, float)) and not isinstance(sr_b, bool) and 0.0 <= float(sr_b) <= 1.0
        and isinstance(sr_a, (int, float)) and not isinstance(sr_a, bool) and 0.0 <= float(sr_a) <= 1.0
        and dec_b is not None and dec_a is not None
    )
    k1_status = "OBSERVED" if sr_valid else "NOT_OBSERVED"
    k1 = _kpi(
        "KPI-1", "Tool / Task Completion & Accuracy",
        status=k1_status, before=sr_b if sr_valid else None, after=sr_a if sr_valid else None,
        delta=round(float(sr_a) - float(sr_b), 4) if sr_valid else None,
        unit="ratio",
        numerator=out_a.get("succeeded") if sr_valid else None, denominator=dec_a if sr_valid else None,
        note=f"Paired AGY decided tool outcomes (before_decided={dec_b}, after_decided={dec_a}); campaign acceptance reported separately.",
    )

    tp_a = ev.get("verifiedUnitsPerHourAfter")
    tp_b = ev.get("verifiedUnitsPerHourBefore")
    k2 = _kpi(
        "KPI-2", "Verified Throughput per Hour",
        status="OBSERVED" if (tp_b is not None and tp_a is not None) else ("PARTIAL" if tp_a is not None else "NOT_OBSERVED"),
        before=tp_b, after=tp_a,
        delta=round(tp_a - tp_b, 4) if (tp_b is not None and tp_a is not None) else None,
        unit="units/hour",
        numerator=ev.get("verifiedUnitsAfter"), denominator=ev.get("wallHoursAfter"),
        note="Requires matched wall-hour cohort; missing baseline marked NOT_OBSERVED.",
    )

    mb_b = (agy_b.get("enduranceKpis") or {}).get("multiToolTurnShare")
    mb_a = (agy_a.get("enduranceKpis") or {}).get("multiToolTurnShare")
    wf_a = ev.get("runWorkflowParallelSpeedup")
    k3 = _kpi(
        "KPI-3", "Agent Parallel Efficiency",
        status="OBSERVED" if (mb_b is not None and mb_a is not None) else "NOT_OBSERVED",
        before=mb_b, after=mb_a,
        delta=round(mb_a - mb_b, 4) if (mb_b is not None and mb_a is not None) else None,
        unit="multi_tool_turn_share",
        note=f"run_workflow parallel speedup={wf_a}" if wf_a is not None else "Multi-tool turn batching share.",
    )

    inj_b = hook_b.get("deployedWebsearchInjectCountIn20Steps")
    inj_a = hook_a.get("deployedWebsearchInjectCountIn20Steps")
    k4 = _kpi(
        "KPI-4", "Search & Grounding Quality / Hook Precision",
        status="OBSERVED" if (inj_b is not None and inj_a is not None) else "NOT_OBSERVED",
        before=inj_b, after=inj_a,
        delta=(inj_a - inj_b) if (inj_b is not None and inj_a is not None) else None,
        unit="injects_per_20_steps",
        numerator=inj_a, denominator=20,
        note="20-step hook replay injection count (lower eliminates per-step reminder bloat while keeping 1st-step reminder).",
    )

    raw_rep_b = agy_b.get("repeated_identical_calls")
    raw_rep_a = agy_a.get("repeated_identical_calls")
    obs_calls_b = _pos_int(out_b.get("observed")) or dec_b
    obs_calls_a = _pos_int(out_a.get("observed")) or dec_a
    rep_valid = (
        isinstance(raw_rep_b, dict) and isinstance(raw_rep_a, dict)
        and obs_calls_b is not None and obs_calls_a is not None
    )
    rep_b = sum(v for v in raw_rep_b.values() if isinstance(v, int) and not isinstance(v, bool)) if rep_valid else None
    rep_a = sum(v for v in raw_rep_a.values() if isinstance(v, int) and not isinstance(v, bool)) if rep_valid else None
    k5 = _kpi(
        "KPI-5", "Retries / Rework / Duplicate Executions",
        status="OBSERVED" if rep_valid else "NOT_OBSERVED",
        before=rep_b, after=rep_a,
        delta=(rep_a - rep_b) if rep_valid else None,
        unit="identical_repeat_calls",
        numerator=rep_a if rep_valid else None,
        denominator=obs_calls_a if rep_valid else None,
        note=f"Codex 7d baseline repeatRuns={(codex_b.get('totals') or {}).get('repeatRuns')} kept separate; before_observed={obs_calls_b}.",
    )

    sys_b = (agy_b.get("enduranceKpis") or {}).get("systemMessageByteShare")
    sys_a = (agy_a.get("enduranceKpis") or {}).get("systemMessageByteShare")
    k6 = _kpi(
        "KPI-6", "Latency / Context Overhead & Wait",
        status="OBSERVED" if (sys_b is not None and sys_a is not None) else "NOT_OBSERVED",
        before=sys_b, after=sys_a,
        delta=round(sys_a - sys_b, 4) if (sys_b is not None and sys_a is not None) else None,
        unit="system_message_byte_share",
        note=f"runWorkflowElapsedSec={ev.get('runWorkflowElapsedSec')}" if ev.get("runWorkflowElapsedSec") is not None else "System-message byte overhead ratio.",
    )

    val_per_tok = ev.get("validOutputsPerObservedRun")
    k7 = _kpi(
        "KPI-7", "Valid Output per Observed Model Usage",
        status="PARTIAL" if val_per_tok is not None else "NOT_OBSERVED",
        before="NOT_OBSERVED", after=val_per_tok if val_per_tok is not None else "NOT_OBSERVED",
        unit="verified_outputs/observed_runs",
        note="Unobserved provider quota/billing is never estimated; only explicitly observed runs/tokens are reported.",
    )

    c_b = hook_b.get("carbonHijacked")
    c_a = hook_a.get("carbonHijacked")
    k8 = _kpi(
        "KPI-8", "Carbon-Centric Execution & Stability",
        status="OBSERVED" if (c_b is not None and c_a is not None) else "NOT_OBSERVED",
        before=c_b, after=c_a,
        delta=(int(bool(c_a)) - int(bool(c_b))) if (c_b is not None and c_a is not None) else None,
        unit="hijack_flag",
        note="Checks whether Carbon commander prompt avoids SUPPORT_MESSAGE/Hydrogen hijack.",
    )

    cl_b = (coord_b.get("counts") or {}).get("claims")
    cl_a = (coord_a.get("counts") or {}).get("claims")
    k9 = _kpi(
        "KPI-9", "Long-Run Tool & Coordinator Conflict Surface",
        status="OBSERVED" if (cl_b is not None and cl_a is not None) else "NOT_OBSERVED",
        before=cl_b, after=cl_a,
        delta=(cl_a - cl_b) if (cl_b is not None and cl_a is not None) else None,
        unit="active_coord_claims",
        note="Coordinator state claims count (stale zombie claims vs live claims).",
    )

    kpis = [k1, k2, k3, k4, k5, k6, k7, k8, k9]
    return {
        "ok": True,
        "schema": SCHEMA,
        "kpis": kpis,
        "observedCount": sum(1 for k in kpis if k["status"] == "OBSERVED"),
        "partialCount": sum(1 for k in kpis if k["status"] == "PARTIAL"),
        "notObservedCount": sum(1 for k in kpis if k["status"] == "NOT_OBSERVED"),
    }


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def cas_rollback(
    manifest_path: Path,
    *,
    postimages_path: Path | None = None,
    change_id: str = "",
    apply: bool = False,
) -> dict[str, Any]:
    """Selectively restore one change (C1..C5) or all changes with strict postimage CAS."""
    manifest = _read_json(manifest_path)
    if not isinstance(manifest, dict):
        return {"ok": False, "status": "error", "reason": "manifest_unreadable"}
    postimages = _read_json(postimages_path) if postimages_path else {}
    if not isinstance(postimages, dict):
        postimages = {}

    if change_id:
        cid = change_id.strip().upper()
        if cid not in CHANGE_KEY_MAP:
            return {"ok": False, "status": "error", "reason": f"unknown_change_id:{cid}"}
        keys = [k for k in CHANGE_KEY_MAP[cid] if k in manifest]
    else:
        keys = list(manifest.keys())

    actions: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for key in keys:
        entry = manifest.get(key)
        if not isinstance(entry, dict) or entry.get("missing"):
            continue
        target = Path(str(entry.get("path") or ""))
        backup = Path(str(entry.get("backup") or ""))
        expected_pre = str(entry.get("sha256") or "")
        if not backup.is_file():
            conflicts.append({"key": key, "reason": "backup_missing"})
            continue
        live_sha = _sha256_file(target)
        rec_post = postimages.get(key, {}).get("sha256") if isinstance(postimages.get(key), dict) else None
        if not rec_post:
            if live_sha != expected_pre:
                conflicts.append({"key": key, "reason": "missing_postimage_digest", "liveSha256": live_sha, "preimageSha256": expected_pre})
            else:
                conflicts.append({"key": key, "reason": "unmodified_no_postimage", "liveSha256": live_sha})
            continue
        if live_sha is not None and live_sha != rec_post and live_sha != expected_pre:
            conflicts.append({"key": key, "reason": "foreign_postimage_changed", "liveSha256": live_sha, "expectedPostSha256": rec_post})
            continue
        actions.append({"key": key, "target": str(target), "preimageSha256": expected_pre, "liveSha256": live_sha})

    if conflicts:
        return {"ok": False, "status": "conflict", "reason": conflicts[0]["reason"], "conflicts": conflicts, "actions": actions}

    if apply:
        for act in actions:
            key = act["key"]
            target_path = Path(act["target"])
            cur_sha = _sha256_file(target_path)
            if cur_sha != act["liveSha256"]:
                return {
                    "ok": False, "status": "conflict",
                    "reason": "concurrent_modification_during_rollback",
                    "key": key, "expectedSha256": act["liveSha256"], "liveSha256": cur_sha,
                }
            backup_bytes = Path(manifest[key]["backup"]).read_bytes()
            if _sha256_bytes(backup_bytes) != act["preimageSha256"]:
                return {"ok": False, "status": "error", "reason": f"backup_digest_mismatch:{key}"}
            _atomic_write_bytes(target_path, backup_bytes)
            act["restoredSha256"] = _sha256_file(target_path)
    return {"ok": True, "status": "restored" if apply else "dry_run", "changeId": change_id or "ALL", "actions": actions}


def compare_model_strategies(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Compare Carbon Active-Dev vs Hydrogen Master Orchestrator on 4 matched workloads (zero quota fabrication)."""
    workloads = [
        {"id": "W1_narrow_fix", "goal": "Fix localized guard in one script", "files": ["scripts/agy_native_policy.py"], "classroom": False},
        {"id": "W2_multi_file_feature", "goal": "Implement and test 4-file feature update", "files": ["a.py", "b.py", "c.py", "d.py"], "classroom": False},
        {"id": "W3_complex_arch_conflict", "goal": "Architecture analysis and conflict resolution across modules", "files": ["scripts/agy_fleet_hook.py", "scripts/agy_continuous_engine.py"], "classroom": False},
        {"id": "W4_full_campaign", "goal": "Multi-wave orchestration campaign across 10+ files", "files": [f"mod_{i}.py" for i in range(10)], "classroom": False},
    ]
    cases = []
    carbon_direct_count = 0
    hydrogen_direct_count = 0
    carbon_deleg_slots = 0
    hydrogen_deleg_slots = 0
    for w in workloads:
        c_plan = build_dynamic_plan(root, goal=w["goal"], files=w["files"], classroom=w["classroom"], model="carbon")
        h_plan = build_dynamic_plan(root, goal=w["goal"], files=w["files"], classroom=w["classroom"], model="hydrogen")
        if c_plan["allocation"]["directWorkAllowed"]:
            carbon_direct_count += 1
        if h_plan["allocation"]["directWorkAllowed"]:
            hydrogen_direct_count += 1
        carbon_deleg_slots += c_plan["allocation"]["sol62Slots"] + c_plan["allocation"]["devinMaxSlots"]
        hydrogen_deleg_slots += h_plan["allocation"]["sol62Slots"] + h_plan["allocation"]["devinMaxSlots"]
        cases.append({
            "id": w["id"],
            "fileCount": len(w["files"]),
            "carbon": {
                "tier": c_plan["tier"],
                "sol62Slots": c_plan["allocation"]["sol62Slots"],
                "devinMaxSlots": c_plan["allocation"]["devinMaxSlots"],
                "directWorkAllowed": c_plan["allocation"]["directWorkAllowed"],
                "summaryOnlyContext": c_plan["allocation"]["summaryOnlyContext"],
                "promptBudgetBytes": c_plan["allocation"]["promptBudgetBytes"],
            },
            "hydrogen": {
                "tier": h_plan["tier"],
                "sol62Slots": h_plan["allocation"]["sol62Slots"],
                "devinMaxSlots": h_plan["allocation"]["devinMaxSlots"],
                "directWorkAllowed": h_plan["allocation"]["directWorkAllowed"],
                "summaryOnlyContext": h_plan["allocation"]["summaryOnlyContext"],
                "promptBudgetBytes": h_plan["allocation"]["promptBudgetBytes"],
            },
        })
    return {
        "ok": True,
        "schema": SCHEMA,
        "comparisonKind": "matched_workload_allocation",
        "cases": cases,
        "summary": {
            "carbonDirectAllowedCases": carbon_direct_count,
            "hydrogenDirectAllowedCases": hydrogen_direct_count,
            "carbonTotalMaxDelegatedSlots": carbon_deleg_slots,
            "hydrogenTotalMaxDelegatedSlots": hydrogen_deleg_slots,
            "providerSubscriptionQuotaDeduction": "NOT_OBSERVED",
            "liveTwoArmUiComparison": "NOT_RUN_REQUIRES_OFFICIAL_UI_MODEL_SWITCH",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agy_challenger_engine.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status")
    p_st.add_argument("--campaign", default="")
    p_st.add_argument("--transcript", default="")
    p_st.add_argument("--cap-bytes", type=int, default=COCKPIT_WIRE_CAP)
    p_st.add_argument("--explicit-policy", default=None)

    p_pl = sub.add_parser("plan")
    p_pl.add_argument("--goal", required=True)
    p_pl.add_argument("--files", default="")
    p_pl.add_argument("--classroom", action="store_true")
    p_pl.add_argument("--model", default=None, choices=["auto", "neon", "gemini-4-neon", "carbon", "hydrogen"])

    p_cmp = sub.add_parser("compare-models")
    p_cmp.add_argument("--out", type=Path, default=None)

    p_q = sub.add_parser("quantify")
    p_q.add_argument("--before-dir", type=Path, required=True)
    p_q.add_argument("--after-dir", type=Path, required=True)
    p_q.add_argument("--evidence-dir", type=Path, default=None)
    p_q.add_argument("--out", type=Path, default=None)

    p_rb = sub.add_parser("rollback")
    p_rb.add_argument("--manifest", type=Path, required=True)
    p_rb.add_argument("--postimages", type=Path, default=None)
    p_rb.add_argument("--change-id", default="")
    mode = p_rb.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "status":
        res = collect_status(
            REPO_ROOT,
            campaign_id=args.campaign,
            transcript_path=Path(args.transcript) if args.transcript else None,
            cap_bytes=args.cap_bytes,
            explicit_policy=args.explicit_policy,
        )
    elif args.cmd == "plan":
        files = [x.strip() for x in args.files.split(",") if x.strip()]
        res = build_dynamic_plan(REPO_ROOT, goal=args.goal, files=files, classroom=args.classroom, model=args.model)
    elif args.cmd == "compare-models":
        res = compare_model_strategies(REPO_ROOT)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    elif args.cmd == "quantify":
        res = quantify_before_after(args.before_dir, args.after_dir, evidence_dir=args.evidence_dir)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        res = cas_rollback(
            args.manifest,
            postimages_path=args.postimages,
            change_id=args.change_id,
            apply=bool(args.apply),
        )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
