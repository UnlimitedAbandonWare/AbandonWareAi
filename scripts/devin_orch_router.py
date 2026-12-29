#!/usr/bin/env python3
"""Task routing, priority ordering, reallocation, and compact SOL digest helpers.

Shared by `devin_offload_cli.py` and `devin_fleet_orchestrate.py` so both keep
small line/function budgets while adding priority routing over eligible models,
compressed SOL evidence packets, and safe
failure reallocation (never auto-retrying 401/403/429).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from agy_native_policy import native_model_excluded

try:
    from devin_free_model_policy import (MANAGED_MODEL_FAMILIES, managed_cached_free_models,
                                         managed_candidate_models, managed_model_id, select_model)
except ImportError:
    try:
        from scripts.devin_free_model_policy import (MANAGED_MODEL_FAMILIES, managed_cached_free_models,
                                                     managed_candidate_models, managed_model_id, select_model)
    except ImportError:
        MANAGED_MODEL_FAMILIES = {"swe-2-1-max": "swe-2-1"}
        managed_cached_free_models = None
        managed_candidate_models = None
        managed_model_id = None
        select_model = None

PRIMARY_MODEL = "swe-2-1-max"
VALID_MODELS = tuple(MANAGED_MODEL_FAMILIES)
FREE_POOL_MODELS = VALID_MODELS
BLOCKED_MODEL_RE = re.compile(r"(?:lightning|ultrafast|\bfast\b|--cloud|\bcloud\b|paid)", re.I)
PRIORITY_LABELS = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}
_PRI_WORDS = {"p0": 0, "critical": 0, "blocker": 0, "p1": 1, "high": 1,
              "p2": 2, "medium": 2, "normal": 2, "p3": 3, "low": 3}
_HEAVY_PATH_RE = re.compile(
    r"(?:\.java$|^main/java/|^pom\.xml$|^build\.gradle|devin_dispatch|"
    r"devin_sub|central_exec_coordinator|orchestrate)", re.I)
_DOC_CFG_RE = re.compile(r"(?:\.md$|\.txt$|\.ya?ml$|^docs/|^\.agents/)", re.I)

NON_RETRYABLE_STATUSES = frozenset({"auth_failed", "rate_limited", "401", "403", "429", "quota"})
UNAVAILABLE_STATUSES = frozenset({"unavailable", "not_configured", "disabled", "cooldown", "blocked"})
POSITIVE_BOOST_TRIAL_CAP = 10.0

# Baseline tool characteristics: (suitability, est_latency_ms, est_token_overhead, cost_tier, scope)
_TOOL_PRIORS: dict[str, tuple[int, int, int, str, str]] = {
    "openaiDeveloperDocs": (95, 650, 260, "free", "read-only"),
    "deepwiki": (90, 800, 320, "free", "read-only"),
    "exa_mcp": (88, 1000, 420, "free", "read-only"),
    "exa_api": (76, 1300, 450, "paid", "read-only"),
    "gemini_google_search": (78, 1200, 380, "free", "read-only"),
    "codex_safe_search": (94, 80, 120, "free", "read-only"),
    "codex_git_inspect": (90, 120, 140, "free", "read-only"),
    "rg": (86, 60, 90, "free", "read-only"),
    "playwright": (94, 2200, 350, "free", "read-only"),
    "antigravity_browser": (86, 4500, 700, "free", "read-only"),
    "computer_use": (62, 7000, 1400, "high", "read-only"),
    "python": (94, 90, 80, "free", "edit"),
    "node": (86, 140, 110, "free", "edit"),
    "powershell": (55, 360, 220, "free", "edit"),
    "gpt-6.2-sol": (98, 90000, 1800, "auth", "edit"),
    "swe-2-1-max": (96, 300000, 2200, "free", "edit"),
    "junie-lite": (82, 160000, 900, "free", "edit"),
    "grok-4.7": (86, 120000, 1100, "subscription", "edit"),
}

_CAPABILITY_FALLBACKS: dict[str, tuple[str, ...]] = {
    "search_docs": ("openaiDeveloperDocs", "deepwiki", "exa_mcp", "exa_api"),
    "search_web": ("exa_mcp", "exa_api", "gemini_google_search", "openaiDeveloperDocs"),
    "search_local": ("codex_safe_search", "codex_git_inspect", "rg", "python"),
    "browser_verify": ("playwright", "antigravity_browser", "computer_use"),
    "ui_inspect": ("antigravity_browser", "playwright", "computer_use"),
    "script_exec": ("python", "node", "powershell"),
    "architecture_judge": ("gpt-6.2-sol", PRIMARY_MODEL),
    "code_edit": (PRIMARY_MODEL, "grok-4.7"),
    "read_audit": (PRIMARY_MODEL, "grok-4.7", "gpt-6.2-sol"),
}


def _normalize_candidate(item: dict | str) -> dict:
    cid = item if isinstance(item, str) else str(item.get("id") or "")
    suitability, lat_ms, tok, cost_tier, default_scope = _TOOL_PRIORS.get(
        cid, (70, 1000, 300, "free", "read-only")
    )
    if isinstance(item, str):
        return {
            "id": cid,
            "transport": "static_fallback",
            "operations": [],
            "allowed_scope": default_scope,
            "configured": None,
            "probe_status": "not_probed",
            "observed_at": None,
            "expires_at": None,
            "reason_code": "registry_unavailable",
            "evidence_ref": None,
            "est_latency_ms": lat_ms,
            "est_token_overhead": tok,
            "cost_tier": cost_tier,
            "suitability": suitability,
        }
    out = dict(item)
    out.setdefault("id", cid)
    out.setdefault("transport", "unknown")
    out.setdefault("operations", [])
    out.setdefault("allowed_scope", default_scope)
    out.setdefault("configured", False)
    out.setdefault("probe_status", "not_probed")
    out.setdefault("observed_at", None)
    out.setdefault("expires_at", None)
    out.setdefault("reason_code", "")
    out.setdefault("evidence_ref", None)
    if out.get("est_latency_ms") is None:
        out["est_latency_ms"] = lat_ms
    if out.get("est_token_overhead") is None:
        out["est_token_overhead"] = tok
    out.setdefault("cost_tier", cost_tier)
    out.setdefault("suitability", suitability)
    return out


def _infer_capability(task: dict) -> str:
    if __package__:
        from .devin_plan_tools import CAPABILITIES
    else:
        from devin_plan_tools import CAPABILITIES

    explicit = str(task.get("capability") or "").strip()
    if explicit in CAPABILITIES:
        return explicit
    surface = str(task.get("surface") or "").strip().lower()
    text = str(task.get("goal") or "").lower()
    text = re.sub(r"(?<![\w.-])(?:https?://)?github\.com/[^\s]+", " github ", text)
    text = re.sub(r"""[\x60"“'][^\x60"”']*[\x60"”']|(?<!\S)[\w.-]+(?:[/\\][\w.-]*)+""", " ", text)
    text = re.sub(r"(?:\bbranch|브랜치|--ref|--branch)(?:\s+|\s*[:=]\s*)[a-z0-9_./-]+", " ", text)
    if surface in ("browser", "ui", "chat-ui") or re.search(
            r"\b(?:playwright|computer use|ui verify|screenshot|dom)\b|브라우저에서|browser로"
            r"|\b(?:in|open|using|with) (?:a |the )?browser\b|\bbrowser (?:verify|test|check)\b", text):
        return "browser_verify"
    if re.search(r"(?<![a-z0-9_-])github(?![a-z0-9_-])|깃허브|\bgh (?:pr|api|repo)\b", text):
        return "github"
    if re.search(r"report format|보고서\s*형식|--report\b", text):
        return "report_format"
    if re.search(r"(?:read|review|inspect).*report|보고서.*(?:읽|확인)", text):
        return "report_read"
    if re.search(r"(?:run[-_ ]?ids?|실행\s*id).*(?:status|result|결과|조회)", text):
        return "run_result"
    if re.search(r"\b(?:official docs?|openai docs?|deepwiki|api docs?)\b|공식 문서", text):
        return "search_docs"
    if re.search(r"\b(?:web search|search the web|exa)\b|웹서치|웹 검색", text):
        return "search_web"
    if re.search(r"\b(?:root cause|architect|cross-verify|adversarial|sol-2)\b|설계", text):
        return "architecture_judge"
    if re.search(r"\b(?:run|execute|invoke)\b.*\b(?:scripts?|benchmark|runner|powershell|python)\b"
                 r"|(?:스크립트|파이썬|벤치마크).*(?:실행|돌려)", text):
        return "script_exec"
    if str(task.get("access") or "").lower() == "edit":
        return "code_edit"
    return "read_audit"


def _load_registry_candidates(capability: str, scope: str | None = None, registry=None) -> tuple[list[dict], bool]:
    mod = registry
    if mod is None:
        try:
            import tool_capability_registry as mod  # type: ignore
        except ImportError:
            try:
                from scripts import tool_capability_registry as mod  # type: ignore
            except ImportError:
                mod = None
    if mod is not None:
        resolver = getattr(mod, "resolve", None) or (mod if callable(mod) else None)
        if callable(resolver):
            try:
                raw = resolver(capability, scope=scope)
                items = raw.get("candidates", []) if isinstance(raw, dict) else (raw or [])
                # An empty, scope-filtered result for a registered capability is authoritative.
                if items or any(capability == spec["id"] or capability in spec["capabilities"]
                                for spec in getattr(mod, "_SPECS", ())):
                    return ([_normalize_candidate(c) for c in items], True)
            except Exception:
                pass
    fallback_ids = _CAPABILITY_FALLBACKS.get(capability, _CAPABILITY_FALLBACKS["read_audit"])
    return ([_normalize_candidate(cid) for cid in fallback_ids], False)


def _float_or_zero(value) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _positive_history_entry(history: dict | None, cid: str) -> dict:
    if not isinstance(history, dict):
        return {}
    sources = []
    if isinstance(history.get("arms"), dict):
        sources.append(history["arms"])
    sources.append(history)
    for source in sources:
        for key in (cid, f"tool:{cid}", f"provider:{cid}", f"executor:{cid}"):
            row = source.get(key)
            if isinstance(row, dict):
                return row
    return {}


def _field(row: dict, *names: str, default=""):
    for name in names:
        if row.get(name) is not None:
            return row.get(name)
    return default


def _positive_entry_suppressed(row: dict) -> bool:
    state = str(row.get("state") or "").upper()
    outcome = str(row.get("outcome") or "").lower()
    status = str(_field(row, "acceptanceStatus", "acceptance_status")).upper()
    if state == "NEEDS_CONFIRM" or outcome in {"fail", "failed", "error", "timeout", "hold", "partial"}:
        return True
    if row.get("accepted") is False or _field(row, "verifierPassed", "verifier_passed") is False:
        return True
    if status and status != "PASS":
        return True
    verified = row.get("accepted") is True or _field(row, "verifierPassed", "verifier_passed") is True or status == "PASS"
    return bool(state == "DONE" and not verified)


def _browserish(value: str) -> bool:
    text = str(value or "").lower()
    return any(word in text for word in ("browser", "ui", "gui", "playwright", "screenshot", "dom"))


def _positive_context_matches(row: dict, task: dict | None) -> bool:
    if isinstance(row.get("context"), dict):
        flattened = dict(row["context"])
        flattened.update({key: value for key, value in row.items() if key != "context"})
        row = flattened
    task = task or {}
    capability = _infer_capability(task)
    task_access = str(task.get("access") or "read-only").lower()
    task_surface = str(_field(task, "surface", "uiSurface", default="") or "").lower()
    task_class = str(_field(task, "task_class", "taskClass", default="") or "").lower()
    failure = str(_field(task, "failureSignature", "failure_signature", "failureClass", default="") or "").lower()
    unknown = {"", "unknown", "none", "null", "all"}
    row_cap = str(row.get("capability") or "").lower()
    if row_cap and row_cap not in unknown and row_cap != capability:
        return False
    row_access = str(row.get("access") or "").lower()
    if row_access and row_access not in unknown and row_access != task_access:
        return False
    row_surface = str(_field(row, "surface", "verifier_surface", "verifierSurface", default="") or "").lower()
    if row_surface and row_surface not in unknown:
        if _browserish(row_surface):
            if not (_browserish(capability) or _browserish(task_surface)):
                return False
        elif not task_surface or row_surface != task_surface:
            return False
    row_class = str(_field(row, "task_class", "taskClass", default="") or "").lower()
    if row_class and row_class not in unknown and (not task_class or row_class != task_class):
        return False
    row_failure = str(_field(row, "failureSignature", "failure_signature", "failureClass", default="") or "").lower()
    if row_failure and row_failure not in unknown and (not failure or row_failure != failure):
        return False
    if row.get("browserVerified") is True or row.get("browser_verified") is True:
        return _browserish(capability) or _browserish(task_surface)
    if (row.get("lowRework") is True or row.get("low_rework") is True) and "edit" in row_access:
        return task_access == "edit"
    if row.get("rootCauseFixed") is True or row.get("root_cause_fixed") is True:
        if row_failure and failure:
            return row_failure == failure
        return bool(row_class and task_class and row_class == task_class)
    return True


def _positive_rows(entry: dict, task: dict | None) -> list[dict]:
    contexts = entry.get("contexts")
    rows = [r for r in contexts.values() if isinstance(r, dict)] if isinstance(contexts, dict) else [entry]
    return [row for row in rows if _positive_context_matches(row, task)]


def _positive_receipt_verified(receipt: dict) -> bool:
    if _positive_entry_suppressed(receipt):
        return False
    status = str(_field(receipt, "acceptanceStatus", "acceptance_status")).upper()
    return bool(receipt.get("accepted") is True and (status == "PASS" or _field(receipt, "verifierPassed", "verifier_passed") is True))


def _positive_adjustment(cid: str, task: dict | None, history: dict | None) -> dict:
    zero = {"positiveBoost": 0.0, "positiveBoostCap": POSITIVE_BOOST_TRIAL_CAP, "positiveEvidenceRefs": [], "positiveBoostSource": "none", "positiveContextCount": 0}
    entry = _positive_history_entry(history, cid)
    if not entry or _positive_entry_suppressed(entry):
        return zero
    rows = _positive_rows(entry, task)
    if not rows:
        return zero
    refs: list[str] = []
    for row in rows:
        for ref in (row.get("evidenceRefs") or row.get("evidence_refs") or []):
            if isinstance(ref, str) and ref and ref not in refs:
                refs.append(ref)
    aggregate_values = [_float_or_zero(_field(row, "positiveBoost", "positive_boost", default=0.0)) for row in rows]
    if any(value > 0 for value in aggregate_values):
        boost = sum(aggregate_values)
        source = "aggregate"
    else:
        receipts = entry.get("receipts") if isinstance(entry.get("receipts"), list) else []
        seen: set[tuple[str, str]] = set()
        wins = 0
        for receipt in receipts:
            if not isinstance(receipt, dict) or not _positive_receipt_verified(receipt) or not _positive_context_matches(receipt, task):
                continue
            key = (str(receipt.get("run_id") or receipt.get("runId") or ""), str(receipt.get("attempt_id") or receipt.get("attemptId") or ""))
            if key in seen:
                continue
            seen.add(key)
            wins += 1
        if wins:
            boost = 3.0 * wins
            source = "receipts"
        else:
            count = _float_or_zero(_field(entry, "firstPassVerifiedWins", "verifiedWins", default=0.0))
            boost = 3.0 * count if count > 0 else 0.0
            source = "verified-count" if count > 0 else "none"
    boost = min(POSITIVE_BOOST_TRIAL_CAP, max(0.0, boost))
    if boost <= 0.0:
        return zero
    return {"positiveBoost": round(boost, 2), "positiveBoostCap": POSITIVE_BOOST_TRIAL_CAP, "positiveEvidenceRefs": refs[:3], "positiveBoostSource": source, "positiveContextCount": len(rows)}


def score_candidate_tool(candidate: dict, task: dict | None = None, history: dict | None = None) -> tuple[float, bool, str]:
    """Return (score, eligible, skip_reason) using availability, suitability, latency, tokens, cost, and history."""
    cand = _normalize_candidate(candidate)
    status = str(cand.get("probe_status") or "not_probed").lower()
    cid = cand["id"]
    if status in NON_RETRYABLE_STATUSES:
        return (-1000.0, False, f"non_retryable_{status}")
    if (status in UNAVAILABLE_STATUSES or cand.get("configured") is False
            or cand.get("enabled") is False or cand.get("cooldown") is True):
        return (-500.0, False, f"tool_{status}")
    need_scope = str((task or {}).get("access") or "read-only").lower()
    allowed = cand.get("allowed_scope")
    from tool_capability_registry import _scope_allows
    if not _scope_allows(allowed, need_scope):
        return (-400.0, False, "scope_mismatch")

    score = float(cand.get("suitability") or 70)
    if status == "available":
        score += 40.0
    elif status == "not_probed":
        score -= 10.0
    score -= min(25.0, float(cand.get("est_latency_ms") or 0) / 1000.0 * 2.5)
    score -= min(20.0, float(cand.get("est_token_overhead") or 0) / 200.0)
    cost_tier = str(cand.get("cost_tier") or "free").lower()
    if cost_tier == "paid":
        score -= 10.0
    elif cost_tier == "high":
        score -= 15.0
    failures = int(((history or {}).get(cid) or {}).get("failures") or 0)
    score -= float(failures * 18)
    positive = _positive_adjustment(cid, task, history)
    score += float(positive["positiveBoost"])
    return (round(score, 2), True, "")


def assess_sol_escalation(task: dict, diff: str, queue_state: dict | None = None) -> dict:
    """Decide whether complex root-cause design or Devin queue saturation should escalate to Sol 6.2."""
    goal = str(task.get("goal") or "").lower()
    reasons: list[str] = []
    role = None
    if any(w in goal for w in ("adversarial", "cross-verify", "code review", "counter-example", "sol-2", "교차검증")):
        role = "sol-verifier"
        reasons.append("independent_cross_verification")
    elif diff == "high" and any(w in goal for w in ("architect", "root cause", "orchestrat", "coordinator", "설계", "원인")):
        role = "sol-architect"
        reasons.append("high_complexity_architecture")
    qs = queue_state or {}
    pending = int(qs.get("pending") or 0)
    max_conc = int(qs.get("maxConcurrent") or live_state_max_concurrency())
    if pending >= max(6, max_conc * 2) and parse_priority(task.get("priority"), 2) == 0:
        role = role or "sol-architect"
        reasons.append("devin_queue_saturated_p0")
    if int(task.get("repeatedFailures") or 0) >= 2:
        role = role or "sol-verifier"
        reasons.append("repeated_worker_failures")
    return {
        "escalate": bool(role),
        "model": "gpt-6.2-sol" if role else None,
        "provider": "openai" if role else None,
        "role": role,
        "reasons": reasons,
    }


def resolve_tool_route(task: dict, registry=None, health_snapshot: dict | None = None, history: dict | None = None) -> dict:
    """Select optimal primary tool, ordered fallbackChain, blockedCandidates, and Sol escalation."""
    cap = _infer_capability(task)
    scope = str(task.get("access") or "read-only")
    candidates, registry_backed = _load_registry_candidates(cap, scope=scope, registry=registry)
    usage = {}
    if history and "preparedUsage" in history:
        from tool_usage_history import usage_rank
        usage = history["preparedUsage"]
    elif history and ("toolUsage" in history or "toolEvents" in history):
        from tool_usage_history import usage_index, usage_rank
        usage = usage_index(history)
    eligible_rows: list[dict] = []
    blocked_rows: list[dict] = []
    for cand in candidates:
        score, eligible, reason = score_candidate_tool(cand, task=task, history=history)
        row = {
            "id": cand["id"],
            "probe_status": cand["probe_status"],
            "transport": cand["transport"],
            "cost_tier": cand["cost_tier"],
            "est_latency_ms": cand["est_latency_ms"],
            "est_token_overhead": cand["est_token_overhead"],
            "score": score,
        }
        positive = _positive_adjustment(cand["id"], task, history) if eligible else {"positiveBoost": 0.0, "positiveEvidenceRefs": [], "positiveBoostSource": "blocked", "positiveContextCount": 0}
        row["positiveBoost"] = positive["positiveBoost"]
        row["positiveBoostSource"] = positive.get("positiveBoostSource", "none")
        if positive.get("positiveEvidenceRefs"):
            row["positiveEvidenceRefs"] = positive["positiveEvidenceRefs"]
        if cand.get("provider"):
            row["provider"] = cand["provider"]
        if cand.get("model"):
            row["model"] = cand["model"]
        if eligible:
            if usage:
                row["_usageRank"] = usage_rank(usage, cand, cap, task)
            eligible_rows.append(row)
        else:
            row["skipReason"] = reason or cand.get("reason_code") or cand["probe_status"]
            blocked_rows.append(row)
    eligible_rows.sort(key=lambda r: (r["est_latency_ms"], r["id"]))
    if usage:
        eligible_rows.sort(key=lambda r: r.pop("_usageRank"), reverse=True)
    eligible_rows.sort(key=lambda r: -r["score"])
    primary = eligible_rows[0] if eligible_rows else None
    sol_esc = assess_sol_escalation(task, infer_difficulty(task), queue_state=health_snapshot)
    return {
        "capability": cap,
        "registryBacked": registry_backed,
        "primary": primary,
        "fallbackChain": eligible_rows[1:],
        "blockedCandidates": blocked_rows,
        "hold": primary is None,
        "holdReason": None if primary is not None else "no_eligible_tool",
        "solEscalation": sol_esc,
    }


def next_fallback_tool(
    route_plan: dict,
    failed_tool: str,
    failure_kind: str = "error",
    *,
    attempted_tools: set[str] | list[str] | tuple[str, ...] | None = None,
    blocked_providers: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict:
    """Automatically advance forward along the route chain without cycling, returning to stopped providers, or retrying 401/403/429."""
    kind = str(failure_kind or "error").lower()
    non_retryable = kind in NON_RETRYABLE_STATUSES or any(c in kind for c in ("401", "403", "429"))
    chain: list[dict] = []
    primary = route_plan.get("primary")
    if isinstance(primary, dict) and primary.get("id"):
        chain.append(primary)
    chain.extend(c for c in (route_plan.get("fallbackChain") or []) if isinstance(c, dict) and c.get("id"))

    attempted = {str(t) for t in (route_plan.get("_attemptedTools") or ()) if str(t)}
    attempted.update(str(t) for t in (attempted_tools or ()) if str(t))
    if failed_tool:
        attempted.add(str(failed_tool))

    stopped_provs = {str(p).lower() for p in (route_plan.get("_stoppedProviders") or ()) if str(p)}
    stopped_provs.update(str(p).lower() for p in (blocked_providers or ()) if str(p))
    for entry in [*chain, *(route_plan.get("blockedCandidates") or [])]:
        if not isinstance(entry, dict) or not entry.get("provider"):
            continue
        p_st = str(entry.get("probe_status") or entry.get("skipReason") or "").lower()
        if p_st in NON_RETRYABLE_STATUSES or any(c in p_st for c in ("401", "403", "429", "non_retryable")):
            stopped_provs.add(str(entry["provider"]).lower())

    failed_idx = -1
    failed_prov = None
    for idx, entry in enumerate(chain):
        if str(entry.get("id") or "") == str(failed_tool or ""):
            failed_idx = idx
            failed_prov = entry.get("provider")
            break
    if non_retryable and failed_prov:
        stopped_provs.add(str(failed_prov).lower())

    route_plan["_attemptedTools"] = sorted(attempted)
    if stopped_provs:
        route_plan["_stoppedProviders"] = sorted(stopped_provs)

    tail = chain[failed_idx + 1:] if failed_idx >= 0 else [
        c for c in (route_plan.get("fallbackChain") or []) if isinstance(c, dict)
    ]
    for cand in tail:
        cid = str(cand.get("id") or "")
        if not cid or cid in attempted:
            continue
        c_prov = str(cand.get("provider") or "").lower()
        if c_prov and c_prov in stopped_provs:
            continue
        return {"selected": cand, "retryAllowed": not non_retryable, "action": "SWITCH_TOOL"}
    sol = route_plan.get("solEscalation") or {}
    if not non_retryable and sol.get("escalate"):
        esc_model = str(sol.get("model") or "gpt-6.2-sol").strip() or "gpt-6.2-sol"
        inferred_sol_prov = "openai" if esc_model.lower().startswith("gpt-") else ""
        sol_prov = str(sol.get("provider") or inferred_sol_prov).lower()
        sol_stopped = bool(sol_prov and (sol_prov in stopped_provs or (sol_prov == "openai" and "chatgpt-oauth" in stopped_provs)))
        if esc_model not in attempted and not sol_stopped:
            route_plan["_attemptedTools"] = sorted(attempted | {esc_model})
            return {"selected": {"id": esc_model, "provider": sol_prov or "openai", "role": sol.get("role")}, "retryAllowed": False, "action": "ESCALATE_SOL"}
    return {"selected": None, "retryAllowed": False, "action": "HOLD_NO_RETRY" if non_retryable else "EXHAUSTED"}



def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def live_state_max_concurrency(default=20, live_state_json=None):
    """Read the live Devin admission cap; never revive the historical fixed 3."""
    candidates = []
    if live_state_json:
        candidates.append(Path(live_state_json))
    if os.environ.get("AWX_LIVE_STATE_JSON"):
        candidates.append(Path(os.environ["AWX_LIVE_STATE_JSON"]))
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    candidates.append(home / "grokbot-tools" / "live-state" / "LIVE_STATE.json")
    candidates.append(Path(__file__).resolve().parents[1] / "data" / "agent-handoff" / "LIVE_STATE.json")
    for path in candidates:
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            cfg = doc.get("devinConfig") if isinstance(doc, dict) else {}
            values = [_positive_int((cfg or {}).get("maxConcurrent")),
                      _positive_int((cfg or {}).get("hardCapAbsolute"))]
            values = [v for v in values if v]
            if values:
                return min(values)
        except (OSError, ValueError, TypeError):
            continue
    for md in (home / "grokbot-tools" / "live-state" / "LIVE_STATE.md",
               Path(__file__).resolve().parents[1] / "data" / "agent-handoff" / "LIVE_STATE.md"):
        try:
            text = md.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        m = re.search(r"(?im)^-\s*maxConcurrent\s*=\s*(\d+)\s*$", text)
        if m:
            return int(m.group(1))
    return int(default)


def model_policy_problem(model):
    """Hard-block lightning/cloud/paid or non-Free-pool Devin fallback models."""
    s = str(model or "").strip()
    if not s or s.lower() in ("auto", "default"):
        return ""
    if BLOCKED_MODEL_RE.search(s):
        return "paid_cloud_lightning_blocked"
    candidates = managed_candidate_models() if callable(managed_candidate_models) else (PRIMARY_MODEL,)
    if s not in FREE_POOL_MODELS or s not in candidates:
        return "outside_free_pool_blocked"
    return ""


def _boolish(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _nonnegative_int(value, default=0):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = int(default)
    return max(0, number)


def _aware_utc_now(value=None):
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _deadline_active(value, now=None):
    if value in (None, "") or isinstance(value, bool):
        return False
    moment = _aware_utc_now(now)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc) > moment
        except (OverflowError, OSError, ValueError):
            return False
    text = str(value).strip()
    if not text:
        return False
    try:
        due = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    if due.utcoffset() is None:
        return False
    return due.astimezone(timezone.utc) > moment


def managed_primary_model(primary=None):
    """Return the managed Free-pool primary, falling back to the SWE-2.1 promo constant."""
    candidate = str(primary or "").strip()
    if not candidate and callable(managed_model_id):
        try:
            candidate = str(managed_model_id() or "").strip()
        except Exception:
            candidate = ""
    if candidate in FREE_POOL_MODELS and not model_policy_problem(candidate):
        return candidate
    candidates = managed_candidate_models() if callable(managed_candidate_models) else (PRIMARY_MODEL,)
    if candidates:
        return candidates[0]
    return PRIMARY_MODEL


def resolve_managed_free_model(primary=None, free_policy=None, free_catalog=None, now=None):
    """Resolve the managed primary, then honor a supplied select_model policy snapshot when valid."""
    candidate = managed_primary_model(primary)
    if free_policy is None or free_catalog is None or not callable(select_model):
        return candidate
    try:
        moment = now if now is not None else datetime.now(timezone.utc)
        selection = select_model(free_policy, free_catalog, moment)
    except Exception:
        return candidate
    selected = str((selection or {}).get("model") or "").strip()
    if selected in FREE_POOL_MODELS and not model_policy_problem(selected):
        return selected
    return candidate


def _global_model_hold(queue_state, now=None):
    qs = dict(queue_state or {})
    if _boolish(qs.get("hardBlockedAllModels")):
        return "hard-blocked-all-models"
    for key in ("accountCooldownActive", "globalCooldownActive", "rateLimitCooldownActive"):
        if _boolish(qs.get(key)):
            return key
    moment = _aware_utc_now(now)
    for key in ("cooldownUntilUtc", "accountCooldownUntilUtc", "globalCooldownUntilUtc", "cooldownUntil"):
        if _deadline_active(qs.get(key), moment):
            return key
    account = qs.get("account")
    if isinstance(account, dict):
        if _boolish(account.get("active")) or _deadline_active(account.get("cooldownUntilUtc"), moment):
            return "account-cooldown-active"
    admission = qs.get("admission")
    nested_recovery = admission.get("recovery") if isinstance(admission, dict) else None
    for recovery in (qs.get("recovery"), nested_recovery):
        if not isinstance(recovery, dict):
            continue
        scope = recovery.get("probeScope") or recovery.get("scope")
        if scope != "model" and (_boolish(recovery.get("probePending")) or
                                 recovery.get("reason") in {"free_recovery_wait", "account_recovery_unconfirmed"}):
            return "account-recovery-hold"
    text = " ".join(str(qs.get(k) or "") for k in (
        "accountState", "accountAdmissionState", "admissionState", "state", "reason"))
    if re.search(r"free_recovery_wait|account_recovery_unconfirmed|account_state_unconfirmed", text, re.I):
        return "account-recovery-hold"
    if re.search(r"(?:account|global|ratelimit|rate_limit)_(?:cooldown|capacity)(?:_wait)?|hard_blocked_all", text, re.I):
        return "global-cooldown-hold"
    return ""


def _model_cooldown_hold(model, queue_state, now=None):
    qs = dict(queue_state or {})
    moment = _aware_utc_now(now)
    models = qs.get("models")
    entry = models.get(model) if isinstance(models, dict) else None
    if isinstance(entry, dict):
        if _boolish(entry.get("active")) or _deadline_active(entry.get("cooldownUntilUtc"), moment):
            return True
        if re.search(r"cooldown", str(entry.get("state") or ""), re.I):
            return True
    per_model = qs.get("modelCooldownUntilUtc") or qs.get("modelCooldowns")
    if isinstance(per_model, dict) and _deadline_active(per_model.get(model), moment):
        return True
    return False


def _default_free_model_cache():
    return (Path(os.environ.get("USERPROFILE", str(Path.home()))) /
            "grokbot-tools" / "devin-dispatch" / "free-model-cache.json")


def verified_free_models(primary=None, cache_path=None, verifier=None):
    """Project the managed model's Free evidence. The dispatcher owns launch admission."""
    primary = managed_primary_model(primary)
    candidates = managed_candidate_models() if callable(managed_candidate_models) else (PRIMARY_MODEL,)
    ordered = ([primary] if primary in candidates else []) + [m for m in candidates if m != primary]
    if verifier is not None:
        return [m for m in ordered if bool(verifier(m))]
    path = Path(cache_path or os.environ.get("AWX_FREE_MODEL_CACHE") or _default_free_model_cache())
    return managed_cached_free_models(ordered, path) if callable(managed_cached_free_models) else []


def _int_map(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        try:
            out[str(key)] = max(0, int(value))
        except (TypeError, ValueError):
            continue
    return out


def model_capacity_state(queue_state=None, primary=PRIMARY_MODEL):
    """Normalize modelCap/running/throttled hints from live admission evidence."""
    qs = dict(queue_state or {})
    if qs.get("useLiveDispatch") is True and "modelCaps" not in qs and "modelCap" not in qs:
        try:
            import devin_fleet_supervisor_helper as sup_helper
            cap_view = sup_helper.read_live_dispatcher_capacity(model=primary)
            qs["modelCaps"] = {primary: cap_view["effectiveModelCap"]}
            qs["admissionSource"] = cap_view["source"]
        except (ImportError, OSError, KeyError, TypeError, ValueError):
            pass
    caps_raw = next((qs[key] for key in ("modelCaps", "modelCap", "modelCapacity")
                     if qs.get(key) is not None), {})
    if isinstance(caps_raw, (int, float, str)) and not isinstance(caps_raw, bool):
        try:
            caps_raw = {primary: int(caps_raw)}
        except (TypeError, ValueError):
            caps_raw = {}
    caps = _int_map(caps_raw)
    running = _int_map(qs.get("modelRunning") or qs.get("runningByModel") or qs.get("running") or {})
    raw_throttled = (qs.get("throttledModels") if "throttledModels" in qs else qs.get("modelThrottled"))
    throttled = set()
    if raw_throttled is True:
        throttled.add(primary)
    elif isinstance(raw_throttled, str):
        throttled.add(raw_throttled)
    elif isinstance(raw_throttled, dict):
        throttled.update(str(k) for k, v in raw_throttled.items() if v)
    elif isinstance(raw_throttled, (list, tuple, set)):
        throttled.update(str(x) for x in raw_throttled)
    reasons = " ".join(str(qs.get(k) or "") for k in ("throttleReason", "admissionReason", "reason"))
    if re.search(r"model_(?:capacity|cooldown)_wait", reasons, re.I):
        throttled.add(primary)
    saturated = {m for m, cap in caps.items() if running.get(m, 0) >= cap}
    return {"caps": caps, "running": running, "throttled": throttled,
            "saturated": saturated, "primaryThrottled": primary in throttled or primary in saturated,
            "admissionSource": qs.get("admissionSource")}


def assign_free_pool_models(tasks, queue_state=None, primary=None, verifier=None, cache_path=None,
                            free_policy=None, free_catalog=None, now=None):
    """Round-robin auto/primary work across verified Free models without bypassing cooldown holds."""
    primary = resolve_managed_free_model(
        primary, free_policy=free_policy, free_catalog=free_catalog, now=now)
    qs = dict(queue_state or {})
    state = model_capacity_state(qs, primary=primary)
    verified = verified_free_models(primary, cache_path=cache_path, verifier=verifier)
    verified = [m for m in verified if not model_policy_problem(m)]
    global_hold = _global_model_hold(qs, now=now)
    local = {m: int(state["running"].get(m, 0)) for m in FREE_POOL_MODELS}
    out, assignments = [], {}
    task_list = list(tasks or [])
    for task in task_list:
        n = dict(task or {})
        cur = str(n.get("model") or primary).strip() or primary
        problem = model_policy_problem(cur)
        if problem:
            n["modelBlocked"] = problem
            out.append(n)
            continue
        worker_key = str(n.get("worker") or n.get("title") or len(out))
        chosen = cur if cur in verified and cur != primary else primary
        reason = "explicit-verified-model" if chosen != primary else "primary-unthrottled"
        if global_hold:
            reason = global_hold + "-primary-pending"
        elif chosen == primary and state["primaryThrottled"]:
            candidates = []
            for model in verified:
                if (model in state["throttled"] or model in state["saturated"]
                        or _model_cooldown_hold(model, qs, now=now)):
                    continue
                cap = state["caps"].get(model)
                free_slots = (len(task_list) + 1) if cap is None else cap - int(local.get(model, 0))
                if free_slots > 0:
                    candidates.append(model)
            if candidates:
                chosen = min(candidates, key=lambda m: (int(local.get(m, 0)), FREE_POOL_MODELS.index(m)))
                reason = "free-pool-load-balance"
                local[chosen] = int(local.get(chosen, 0)) + 1
            else:
                reason = "free-pool-exhausted-primary-pending"
        n["model"] = chosen
        n["modelRouteReason"] = reason
        assignments[worker_key] = chosen
        out.append(n)
    meta = {"schema": "awx.free-pool-assignment.v1", "primaryModel": primary,
            "primaryThrottled": bool(state["primaryThrottled"]),
            "verifiedFreeModels": verified, "assignments": assignments,
            "throttledModels": sorted(state["throttled"]),
            "globalModelHold": global_hold,
            "paidFallbackBlocked": True, "lightningCloudBlocked": True}
    return out, meta


def parse_queue_state(raw):
    """Parse a queue-state JSON object, JSON string, or JSON file path."""
    if isinstance(raw, dict):
        return dict(raw)
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        p = Path(text)
        if p.is_file():
            text = p.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        pass
    try:
        doc = json.loads(text)
    except ValueError:
        return {}
    return dict(doc) if isinstance(doc, dict) else {}


def _root_key(path):
    return os.path.normcase(os.path.abspath(str(path))).replace("\\", "/").rstrip("/")


def _within(path, root):
    p, r = _root_key(path), _root_key(root)
    return p == r or p.startswith(r + "/")


def attest_worktree_isolation(worktree_path=None, canonical_root=None, writable_root=None):
    """Attest isolated-worktree write boundaries and reject a canonical writable root."""
    here = Path(__file__).resolve().parents[1]
    wt = Path(worktree_path or os.environ.get("AWX_WORKTREE_PATH") or here).resolve()
    canon_default = r"C:\AbandonWare\demo-1\demo-1\src"
    canon = Path(canonical_root or os.environ.get("AWX_CANONICAL_ROOT") or canon_default).resolve()
    writable = Path(writable_root or os.environ.get("AWX_WRITABLE_ROOT") or wt).resolve()
    isolated = _root_key(wt) != _root_key(canon)
    in_wt = _within(writable, wt)
    canonical_overlap = _within(writable, canon)
    ok = (not isolated) or (in_wt and not canonical_overlap)
    reason = "" if ok else ("writable_root_outside_worktree" if not in_wt else "writable_root_canonical_overlap")
    material = "|".join([_root_key(wt), _root_key(canon), _root_key(writable), str(bool(isolated))])
    return {"schema": "awx.fleet-worktree-isolation.v1", "ok": ok, "reason": reason,
            "isolated": isolated, "worktreePath": str(wt), "canonicalRoot": str(canon),
            "writableRoot": str(writable), "writableWithinWorktree": in_wt,
            "canonicalWritesRejected": bool(ok and isolated),
            "attestationSha256": hashlib.sha256(material.encode("utf-8")).hexdigest()}


def _gongsa_worker_slug(worker_id):
    raw = str(worker_id or "worker").strip()
    digest = hashlib.sha256(raw.lower().encode("utf-8")).hexdigest()[:6]
    base = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")[:57].strip("-") or "worker"
    return f"{base}-{digest}"


def resolve_gongsa_worktree(worker_id, workspace_root=None, canonical_root=None):
    """Build per-worker D:\\auto\\공사\\worktrees isolation metadata without touching canonical files."""
    base = Path(workspace_root or r"D:\auto\공사\worktrees")
    safe_id = _gongsa_worker_slug(worker_id)
    wt = (base / f"devin-{safe_id}").resolve()
    canon = canonical_root or r"C:\AbandonWare\demo-1\demo-1\src"
    return attest_worktree_isolation(worktree_path=wt, canonical_root=canon, writable_root=wt)


def check_isolated_write(path, isolation):
    """Check one proposed write against attested worktree/canonical boundaries."""
    iso = isolation or {}
    writable = Path(iso.get("writableRoot") or ".")
    p = Path(path)
    if not p.is_absolute():
        p = writable / p
    resolved = p.resolve()
    wt = Path(iso.get("worktreePath") or writable)
    canon = Path(iso.get("canonicalRoot") or writable)
    if iso.get("isolated") and _within(resolved, canon) and not _within(resolved, wt):
        return {"ok": False, "reason": "canonical_write_rejected", "path": str(resolved)}
    if iso.get("isolated") and not _within(resolved, writable):
        return {"ok": False, "reason": "outside_writable_root", "path": str(resolved)}
    return {"ok": True, "reason": "", "path": str(resolved)}


def attach_isolation_context(task, isolation):
    """Carry compact isolation metadata through the existing delegate context channel."""
    if not isinstance(task, dict) or not (isolation or {}).get("isolated"):
        return task
    line = ("Worktree isolation: worktreePath=%s canonicalRoot=%s writableRoot=%s canonicalWrites=rejected" %
            (isolation.get("worktreePath"), isolation.get("canonicalRoot"), isolation.get("writableRoot")))
    line_bytes = line.encode("utf-8")
    if len(line_bytes) > 4096:
        return task
    context = str(task.get("context") or "")
    existing_lines = context.splitlines()
    has_exact = any(ln.strip() == line for ln in existing_lines)
    kept = [ln for ln in existing_lines if "Worktree isolation:" not in ln and "worktreePath=" not in ln]
    if has_exact and len(kept) == len(existing_lines) - 1 and len(context.encode("utf-8")) <= 4096:
        return task
    cleaned = "\n".join(kept).strip()
    if cleaned:
        budget = 4096 - len(line_bytes) - 1
        if len(cleaned.encode("utf-8")) > budget:
            cleaned = cleaned.encode("utf-8")[:max(0, budget)].decode("utf-8", errors="ignore").rstrip()
    merged = (cleaned + "\n" + line).strip() if cleaned else line
    out = dict(task)
    out["context"] = merged
    return out


def rolling_admission_plan(tasks, queue_state=None, max_starts=8, base_window_sec=24.0, now=0.0):
    """Compute a rolling admission wave plan through the existing dynamic pacing hazard model."""
    qs = dict(queue_state or {})
    cooldown_raw = qs["cooldown_hits_lookback"] if "cooldown_hits_lookback" in qs else qs.get("cooldownHits", 0)
    queue_raw = qs["queue_depth"] if "queue_depth" in qs else qs.get("queueDepth", 0)
    cooldown = _nonnegative_int(cooldown_raw)
    queue_depth = _nonnegative_int(queue_raw)
    try:
        from scripts.orch.contracts import TaskDescriptor
        from scripts.orch.dyn.pacing_hazard import compare_execution_modes
        descs = [TaskDescriptor.normalize(t if isinstance(t, dict) else {}, i) for i, t in enumerate(tasks or [])]
        pacing = compare_execution_modes(
            descs, free_ram_gb=float(qs.get("free_ram_gb") or qs.get("freeRamGB") or 16.0),
            queue_depth=queue_depth,
            cooldown_hits_lookback=cooldown,
            burst_rate_limit_prob=float(qs.get("burst_rate_limit_prob") or 0.20), use_monte_carlo=False)
    except (ImportError, TypeError, ValueError, KeyError):
        pacing = {"recommended_mode": "UNAVAILABLE", "recommended_batch_size": max_starts,
                  "recommended_stagger_sec": 0.0, "ram_slots": max_starts, "mode_scores": {}}
    ram_slots = _nonnegative_int(pacing.get("ram_slots") or max_starts, default=max_starts)
    hard_blocked = _boolish(qs.get("hardBlockedAllModels"))
    floor = 1 if hard_blocked else max(1, min(2, int(max_starts), ram_slots))
    capacity = 1 if hard_blocked else max(floor, min(int(max_starts), ram_slots))
    if cooldown:
        capacity = max(floor, min(capacity, int(pacing.get("recommended_batch_size") or capacity)))
        capacity = max(floor, capacity - min(max(0, capacity - floor), cooldown))
    if queue_depth >= max(20, int(max_starts)):
        capacity = max(floor, capacity - 1)
    window = max(float(base_window_sec), float(pacing.get("recommended_stagger_sec") or 0.0))
    if pacing.get("recommended_mode") == "SEQUENTIAL_CHAIN" and cooldown >= 3:
        capacity = max(floor if len(tasks or []) > 1 and not qs.get("explicitSequential") else 1, 1)
        window = max(window, float(base_window_sec) + 15.0 * cooldown)
    entries = []
    for i, task in enumerate(tasks or []):
        wave = i // capacity
        entries.append({"index": i, "worker": (task or {}).get("worker"), "wave": wave,
                        "startsAfterSec": round(wave * window, 3)})
    return {"schema": "awx.fleet-rolling-admission.v1", "maxStartsPerWindow": int(max_starts),
            "startsPerWindow": capacity, "windowSec": round(window, 3), "entries": entries,
            "pacingMode": pacing.get("recommended_mode"), "ramSlots": pacing.get("ram_slots"),
            "cooldownHits": cooldown, "queueDepth": queue_depth,
            "hardBlockedAllModels": hard_blocked, "pacing": pacing}


def _governor_mod():
    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    try:
        from scripts.orch.dyn import resilience_governor as gov
        return gov
    except ImportError:
        return None


def rolling_parallel_launch(norms, args, clock=None, sleep=None, primary_model=None):
    """Admission-paced parallel launches with failure-aware circuit-open short-circuiting."""
    import time as _time
    clock = clock or _time.monotonic
    sleep = sleep or _time.sleep
    primary_model = managed_primary_model(primary_model)
    state = parse_queue_state(getattr(args, "queue_state", None))
    gov = _governor_mod()
    pending, rows, next_start = list(norms), [], clock()
    consecutive_transient = 0
    while pending:
        plan = rolling_admission_plan(
            pending, state, max_starts=getattr(args, "rolling_max_starts", 8),
            base_window_sec=getattr(args, "rolling_window_sec", 24.0), now=clock())
        cap = max(1, int(plan["startsPerWindow"]))
        delay = next_start - clock()
        if delay > 0:
            sleep(delay)
        group, pending = pending[:cap], pending[cap:]
        group, _meta = assign_free_pool_models(
            group, state, primary=primary_model,
            cache_path=getattr(args, "free_model_cache", None))
        import devin_fleet_parallel_ext as pext
        submitted_at = clock()
        batch = pext.parallel_claim_and_delegate(group, args, cap=cap)
        observed_at = clock()
        trip_diag = None
        transient_diag = None
        for row, n in zip(batch, group):
            for key in ("model", "priority", "difficulty", "modelRouteReason"):
                if key in n:
                    row[key] = n[key]
            http_stop = str(row.get("httpStatus") or "").strip() in {"401", "403", "429"}
            if gov is not None and (http_stop or not row.get("delegated")):
                diag = gov.classify_failure(row)
                row["failureClass"] = diag["failureClass"]
                if diag.get("tripCircuit"):
                    trip_diag = diag
                elif diag.get("feedsCircuitWindow"):
                    transient_diag = diag
        rows.extend(batch)
        if trip_diag is not None:
            for rem in pending:
                rows.append({
                    "worker": rem.get("worker"), "index": rem.get("index"), "title": rem.get("title"),
                    "access": rem.get("access"), "allowed_paths": rem.get("allowed_paths"),
                    "delegated": False, "claimStatus": "skipped", "run_id": None,
                    "state": "DEFERRED_CIRCUIT_OPEN",
                    "reason": "circuit_open_sol62_fallback_eligible",
                    "failureClass": trip_diag["failureClass"],
                })
            break
        blocked = [str(n.get("model") or primary_model) for row, n in zip(batch, group)
                   if re.search(r"model_(?:capacity|cooldown)_wait", str(row.get("reason") or ""), re.I)]
        if blocked:
            throttled = set(state.get("throttledModels") or [])
            throttled.update(blocked)
            state["throttledModels"] = sorted(throttled)
            state["cooldownHits"] = int(state.get("cooldownHits") or 0) + len(blocked)
        elif int(state.get("cooldownHits") or 0) > 0:
            state["cooldownHits"] = max(0, int(state.get("cooldownHits") or 0) - 1)
            if state["cooldownHits"] == 0:
                state.pop("throttledModels", None)
        extra_wait = 0.0
        if transient_diag is not None and gov is not None:
            consecutive_transient += 1
            extra_wait = float(gov.compute_backoff_delay(transient_diag["failureClass"], consecutive_transient - 1).get("delaySec") or 0.0)
        else:
            consecutive_transient = 0
        # Anchor pacing to the actual batch and backoff to the observed response.
        next_start = max(submitted_at + float(plan["windowSec"]), observed_at + extra_wait)
    return rows


def parse_priority(raw, default=2):
    """Normalize integer 0..9 or P0..P3/label into 0..9."""
    if raw is None or raw == "":
        return int(default)
    if isinstance(raw, bool):
        return int(default)
    if isinstance(raw, int):
        return max(0, min(9, raw))
    s = str(raw).strip().lower()
    if s in _PRI_WORDS:
        return _PRI_WORDS[s]
    if s.isdigit():
        return max(0, min(9, int(s)))
    return int(default)


def infer_difficulty(task):
    """Classify task difficulty as low | medium | high from scope/access."""
    raw = str((task or {}).get("difficulty") or "").strip().lower()
    if raw in ("low", "medium", "high"):
        return raw
    access = str((task or {}).get("access") or "edit").lower()
    if access.startswith("read"):
        return "low"
    paths = list((task or {}).get("allowed_paths") or [])
    if len(paths) >= 2 or any(_HEAVY_PATH_RE.search(p) for p in paths):
        return "high"
    if paths and all(_DOC_CFG_RE.search(p) for p in paths):
        return "low"
    return "medium"


def recommend_model(task, difficulty=None, priority=None, balance_flash=True,
                    primary=None, verifier=None, free_policy=None, free_catalog=None, now=None):
    """Select the managed Free-policy model using the task's priority and scope."""
    managed = resolve_managed_free_model(
        primary, free_policy=free_policy, free_catalog=free_catalog, now=now)
    raw_model = str((task or {}).get("model") or "").strip()
    if raw_model in VALID_MODELS:
        if model_policy_problem(raw_model):
            return raw_model, "explicit-managed-model-held"
        if verifier is not None and raw_model != managed and not bool(verifier(raw_model)):
            return raw_model, "explicit-free-evidence-needed"
        return raw_model, "explicit"
    diff = difficulty or infer_difficulty(task)
    pri = parse_priority((task or {}).get("priority"), 2) if priority is None else priority
    access = str((task or {}).get("access") or "edit").lower()
    if access.startswith("read") or diff == "low":
        return managed, "managed-primary-readonly-or-low-difficulty"
    if pri == 0 or diff == "high":
        return managed, "managed-primary-p0-or-complex-edit"
    if balance_flash:
        return managed, "managed-primary-medium-single-edit"
    return managed, "managed-primary-medium-edit"


def route_task(task, balance_flash=True, registry=None, queue_state=None, history=None,
               primary=None, verifier=None, free_policy=None, free_catalog=None, now=None, *,
               include_tool_route=True):
    """Add priority, difficulty, model and optionally live tool candidates."""
    out = dict(task)
    pri = parse_priority(out.get("priority"), 1 if out.get("access") == "edit" else 2)
    diff = infer_difficulty(out)
    model, reason = recommend_model(
        out, diff, pri, balance_flash=balance_flash, primary=primary, verifier=verifier,
        free_policy=free_policy, free_catalog=free_catalog, now=now)
    out["priority"] = pri
    out["priorityLabel"] = PRIORITY_LABELS.get(pri, "P%d" % pri)
    out["difficulty"] = diff
    out["model"] = model
    out["routeReason"] = reason
    if reason == "explicit-managed-model-held":
        out["modelBlocked"] = model_policy_problem(model)
    if include_tool_route:
        out["toolRoute"] = resolve_tool_route(out, registry=registry, health_snapshot=queue_state, history=history)
    return out


_NO_RETRY_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])(?:401|403|429|usage[_ -]limit|stop[_ -]no[_ -]re(?:try|play)|"
    r"rate[_ -]?limit(?:ed)?)(?![a-z0-9])", re.I)
_VERIFICATION_ROLE_RE = re.compile(r"\b(?:verify|verifier|verification|acceptance)\b", re.I)
_AUDIT_RE = re.compile(r"\b(?:audit|auditor|review|reviewer)\b", re.I)
_CROSS_SCRIPT_RE = re.compile(r"\bcross[-_ ]script\b", re.I)
_CHAT_PACKAGE_PATH_RE = re.compile(r"^main/java/(?:[^/]+/)*chat(?:/|$)")


def _touches_protected_anchor(paths) -> bool:
    # Use the same anchors and overlap rules as the offload planner.
    try:
        from devin_offload_cli import _protected_hit
    except ImportError:
        from scripts.devin_offload_cli import _protected_hit

    for path in paths:
        normalized = "/".join(part for part in str(path).strip().lower().replace("\\", "/").split("/")
                              if part and part != ".")
        if normalized and (_protected_hit(normalized) or _CHAT_PACKAGE_PATH_RE.search(normalized)):
            return True
    return False


def recommend_executor_role(task: dict, queue_state: dict | None = None, *, strategy: dict | None = None, include_effort: bool = False) -> dict:
    """Recommend an executor from task scope, learned strategy, and queue/failure signals."""
    queue = queue_state or {}
    paths = task.get("allowed_paths") or []
    role = str(task.get("role") or "").replace("_", "-")
    description = f"{task.get('title') or ''} {task.get('goal') or ''}"
    independent = str(task.get("access") or "").strip().lower() == "read-only" and (
        _VERIFICATION_ROLE_RE.search(role)
        or re.search(r"\bindependent[-_ ](?:verification|verifier|review|acceptance)\b", description, re.I)
    )
    verification = independent or _VERIFICATION_ROLE_RE.search(role) or _AUDIT_RE.search(role)
    if str(task.get("access") or "").strip().lower() == "read-only":
        verification = verification or _VERIFICATION_ROLE_RE.search(description) or _AUDIT_RE.search(description)

    failure_signals = (str(task.get(key) or "").strip().lower() for key in (
        "httpStatus", "http_status", "status", "state", "reason", "reasonCode", "verdict", "action",
        "failure", "failureKind", "failure_kind", "error",
    ))
    no_retry = any(signal in NON_RETRYABLE_STATUSES or _NO_RETRY_SIGNAL_RE.search(signal)
                   for signal in failure_signals)
    cap = _nonnegative_int(queue.get("cap"), default=2)
    pending = _nonnegative_int(queue.get("pending"))
    learned_sol = False
    if no_retry:
        reason = "provider_no_retry"
    elif _touches_protected_anchor(paths):
        reason = "protected_anchor"
    elif _boolish(task.get("crossScriptIntegration")) or _CROSS_SCRIPT_RE.search(description):
        reason = "cross_script_integration"
    elif independent:
        reason = "independent_verification"
    elif _boolish(queue.get("degraded")) or cap <= 1 or pending >= 40:
        reason = "devin_queue_degraded_or_saturated"
    else:
        reason = "scoped_devin_work"
        strat_doc = strategy
        if strat_doc is None and _boolish(queue.get("useLearnedStrategy")):
            try:
                from scripts.orch.dyn import adaptive_allocator as _alloc
                strat_doc = _alloc.load_allocation_strategy()
            except Exception:
                strat_doc = None
        if isinstance(strat_doc, dict) and strat_doc.get("taskClasses"):
            try:
                from scripts.orch.contracts import TaskDescriptor as _TD
                desc = _TD.normalize(task)
                tc_row = (strat_doc.get("taskClasses") or {}).get(desc.task_class) or {}
                if tc_row.get("recommendedPrimary") == "sol-6.2" and (desc.difficulty == "high" or desc.repeated_failures >= 1):
                    reason = "learned_capability_advantage"
                    learned_sol = True
            except Exception:
                pass

    use_devin = (reason == "scoped_devin_work") and not learned_sol
    max_files = 3
    assigned_role = "devin-worker" if use_devin else ("sol-verifier" if verification else "sol-architect")
    out = {
        "executor": "devin" if use_devin else "sol-6.2",
        "role": assigned_role,
        "model": PRIMARY_MODEL if use_devin else "gpt-6.2-sol",
        "reason": reason,
        "splitRecommended": use_devin and len(paths) > max_files,
        "maxFilesPerWorker": max_files,
        "retryAllowed": not no_retry,
    }
    if include_effort:
        sol_effort = "max"
        if not use_devin:
            try:
                from scripts.orch.dyn import adaptive_allocator as _alloc
                sol_effort = _alloc.select_sol62_reasoning_effort(
                    task,
                    role=assigned_role,
                    repeated_failures=_nonnegative_int(task.get("repeatedFailures")),
                    downstream_unblock=_nonnegative_int(task.get("downstreamUnblockCount")),
                    strategy=strategy,
                )["effort"]
            except Exception:
                sol_effort = "high" if verification else "medium"
        out["reasoningEffort"] = "max" if use_devin else sol_effort
    return out


_JUNIE_TASK_SCOPE = ("simple_edit", "unit_test", "bug_fix", "ui_tweak", "read_audit", "bounded_refactor")
_DEVIN_PRESSURE = frozenset({"promo_expired", "rate_limited", "saturated", "unavailable"})
_JUNIE_HEALTH_BLOCKS = frozenset({
    "auth_required", "headless_free_auth_unsupported", "access_denied", "forbidden",
    "capacity_exhausted", "capacity_blocked", "blocked", "unhealthy", "error",
    "execution_failed", "timeout",
}) | NON_RETRYABLE_STATUSES | UNAVAILABLE_STATUSES
_SOL_PROVIDER_TASK_RE = re.compile(
    r"\b(?:architect\w*|complex|root[ _-]+cause|multi[ _-]+seam|cross[ _-]+script|"
    r"(?:sol(?:[ _-]+6\.2)?|independent)[ _-]+(?:verif\w*|review\w*))\b",
    re.I,
)


def _routing_signals(state: dict) -> set[str]:
    return {
        str(state[key]).strip().lower().replace("-", "_").replace(" ", "_")
        for key in ("status", "state", "outcome", "reason", "reasonCode", "httpStatus", "http_status", "statusCode")
        if key in state
    }


def recommend_provider_route(
    task: dict,
    *,
    roles_config: dict | None = None,
    devin_state: dict | None = None,
    junie_state: dict | None = None,
    grok_state: dict | None = None,
) -> dict:
    """Recommend a provider from supplied config and health evidence without dispatching."""
    config = roles_config or {}
    devin = devin_state or {}
    junie = junie_state or {}
    grok = grok_state or {}
    task_class = str(task.get("task_class") or task.get("taskClass") or "").strip().lower()
    description = " ".join(str(task.get(key) or "") for key in ("role", "title", "goal"))
    task_label = f"{task_class} {description}".replace("_", " ")
    result = {
        "provider": "devin", "model": PRIMARY_MODEL, "reason": "managed_devin_default",
        "junieEligible": False, "grokEligible": False, "rollbackSafe": True,
    }
    if (
        _SOL_PROVIDER_TASK_RE.search(task_label)
        or _boolish(task.get("crossScriptIntegration"))
        or _touches_protected_anchor(task.get("allowed_paths") or [])
    ):
        return {**result, "provider": "sol", "model": "gpt-6.2-sol", "reason": "sol_task_fit"}

    def _grok_fallback_candidate() -> dict | None:
        if config.get("grok_subagent_enabled") is not True or not grok:
            return None
        g_signals = _routing_signals(grok)
        g_avail = grok.get("available", bool(g_signals & {"available", "healthy", "ok"}))
        g_blocked = (
            bool(g_signals & _JUNIE_HEALTH_BLOCKS)
            or any(_NO_RETRY_SIGNAL_RE.search(s) for s in g_signals)
            or any(_boolish(grok.get(k)) for k in _JUNIE_HEALTH_BLOCKS)
            or _boolish(grok.get("authBlocked"))
            or _boolish(grok.get("inCooldown"))
        )
        if g_avail is not True or grok.get("healthy", True) is not True or g_blocked or grok.get("ok") is False:
            return None
        need_edit = str(task.get("access") or "read-only").strip().lower() == "edit"
        if need_edit and config.get("grok_subagent_allow_edit", True) is not True:
            return None
        devin_pressured = (
            devin.get("available") is False
            or bool(_routing_signals(devin) & (_DEVIN_PRESSURE | {"429"}))
            or any(_boolish(devin.get(k)) for k in _DEVIN_PRESSURE)
        )
        if devin_pressured and config.get("grok_subagent_fallback_on_devin_pressure", True) is True:
            g_model = str(config.get("grok_subagent_default_model") or "grok-4.7")
            if "groq" in g_model.lower():
                return None
            return {**result, "provider": "grok", "model": g_model, "reason": "grok_devin_pressure", "grokEligible": True}
        return None

    if config.get("junie_lite_enabled") is not True:
        grok_cand = _grok_fallback_candidate()
        if grok_cand is not None:
            return grok_cand
        return {**result, "reason": "junie_disabled"}

    signals = _routing_signals(junie)
    available = junie.get("available", bool(signals & {"available", "healthy", "ok"}))
    blocked = (
        bool(signals & _JUNIE_HEALTH_BLOCKS)
        or any(_NO_RETRY_SIGNAL_RE.search(signal) for signal in signals)
        or any(_boolish(junie.get(key)) for key in _JUNIE_HEALTH_BLOCKS)
    )
    if (
        available is not True or junie.get("healthy", True) is not True or blocked
        or junie.get("ok") is False or _boolish(junie.get("billingRisk"))
    ):
        grok_cand = _grok_fallback_candidate()
        if grok_cand is not None:
            return grok_cand
        return {**result, "reason": "junie_unavailable"}

    scope = config.get("junie_lite_scope", _JUNIE_TASK_SCOPE)
    difficulty = infer_difficulty(task)
    junie_difficulty_ok = difficulty in {"low", "medium"}
    task_fit = (
        isinstance(scope, (list, tuple))
        and task_class in scope
        and junie_difficulty_ok
    )
    devin_pressure = (
        junie_difficulty_ok
        and config.get("junie_lite_fallback_on_devin_pressure", True) is True
        and (
            devin.get("available") is False
            or bool(_routing_signals(devin) & (_DEVIN_PRESSURE | {"429"}))
            or any(_boolish(devin.get(key)) for key in _DEVIN_PRESSURE)
        )
    )
    if task_fit or devin_pressure:
        reason = "junie_task_fit" if task_fit else "devin_pressure"
        return {**result, "provider": "junie-lite", "model": "junie-lite", "reason": reason, "junieEligible": True}
    grok_cand = _grok_fallback_candidate()
    if grok_cand is not None:
        return grok_cand
    return result


def recommend_hybrid_route(task: dict, *, pool_plan: dict, devin_circuit: dict, active_claims: list[dict] | None = None, dependencies: dict | None = None, job_state: dict | None = None, strategy: dict | None = None) -> dict:
    """Delegate 8-factor dynamic routing to scripts.orch.dyn.hybrid_router."""
    from scripts.orch.dyn import hybrid_router
    return hybrid_router.evaluate_hybrid_route(
        task, pool_plan=pool_plan, devin_circuit=devin_circuit,
        active_claims=active_claims, dependencies=dependencies,
        job_state=job_state, strategy=strategy,
    )


_FLEET_TERMINAL_STATES = frozenset({
    "DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED", "CANCELLED", "SKIPPED",
})


def summarize_fleet_accounting(jobs) -> dict[str, int]:
    """Count lifecycle evidence from a sequence or mapping of managed job rows."""
    counts = dict(registered=0, started=0, running=0, terminal=0, accepted=0)
    rows = jobs.values() if isinstance(jobs, dict) else (jobs or ())
    for job in rows:
        state = str(job.get("state") or "").strip().upper()
        if state in ("UNKNOWN", "NOT_FOUND") or not (job.get("run_id") or job.get("registered") is True):
            continue
        counts["registered"] += 1
        if state in ("PENDING", "QUEUED"):
            continue

        running = state == "RUNNING"
        terminal = job.get("terminal") is True or state in _FLEET_TERMINAL_STATES
        acceptance = str(job.get("acceptanceStatus") or "").strip().upper()
        counts["started"] += running or job.get("started") is True or bool(job.get("startedAt"))
        counts["running"] += running
        counts["terminal"] += terminal
        counts["accepted"] += terminal and job.get("accepted") is True and acceptance in ("", "PASS")
    return counts


def order_workers_for_launch(norms):
    """Sort workers by priority, then by their original plan order."""
    return sorted(
        list(norms),
        key=lambda n: (
            parse_priority(n.get("priority"), 2),
            int(n.get("index", 0)),
        ),
    )


def has_observed_status(row):
    return isinstance(row, dict) and str(row.get("state") or "").upper() not in (
        "", "UNKNOWN", "NOT_FOUND",
    )


def unregistered_acceptance(worker, spec=None):
    """A native receipt covers only registered checks, even after restart."""
    from fleet_acceptance import missing
    return missing(worker, spec)


def classify_failure_action(worker, status_row=None):
    """Classify fallback using the managed queue observation for admitted work."""
    observed = status_row if isinstance(status_row, dict) else {}
    run_id = worker.get("run_id") or observed.get("run_id")
    wid = worker.get("worker") or worker.get("title") or ""
    if run_id and not has_observed_status(observed):
        return {"worker": wid, "action": "HOLD_STATUS_UNOBSERVED", "retrySafe": False,
                "target": "devin_sub_status", "reason": "managed_status_missing"}
    s = observed if run_id else {**worker, **observed}
    state = str(s.get("state") or "").upper()
    accepted = bool(s.get("accepted"))
    acc_status = str(s.get("acceptanceStatus") or "").upper()
    reason = str(s.get("reason") or "")
    verdict = str(s.get("verdict") or "").upper()
    pid = s.get("pid")
    run_dir = str(s.get("devin_run_dir") or s.get("runDir") or "")
    incomplete = state == "DONE" and accepted and unregistered_acceptance(worker)
    if state == "DONE" and accepted and not incomplete:
        return {"worker": wid, "action": "KEEP_ACCEPTED", "retrySafe": False,
                "target": "none", "reason": "verified_done"}
    in_flight = state in ("PENDING", "QUEUED", "RUNNING", "DISPATCHING")
    http_parts = [f"HTTP {s[k]}" for k in ("httpStatus", "statusCode", "http_status") if s.get(k) not in (None, "")]
    no_retry_text = " ".join(x for x in (reason, verdict, state, *http_parts) if x)
    is_no_retry = verdict == "RATE_LIMITED" or bool(re.search(
        r"rate_limit_no_replay|(?<!\d)(?:401|403|429)(?!\d)|ratelimit|rate_limit", no_retry_text, re.I
    ))
    if is_no_retry:
        return {"worker": wid, "action": "HOLD_RATELIMIT_NEEDS_CONFIRM", "retrySafe": False,
                "target": "codex-sol-or-user-confirm", "reason": reason or verdict}
    if incomplete:
        return {"worker": wid, "action": "RECONCILE_CONFLICT", "retrySafe": False,
                "target": "review", "reason": "unregistered_acceptance"}
    if run_id and in_flight:
        if re.search(r"hot_loop_detected|live_stall|context_pollution|identical_error_loop", reason, re.I):
            return {"worker": wid, "action": "COMPACT_AND_RESPAWN", "retrySafe": False,
                    "target": "devin_fleet_rebalancer", "preserveRunId": True,
                    "compactLimit": 1200, "reason": reason}
        return {"worker": wid, "action": "WAIT_IN_FLIGHT", "retrySafe": False,
                "target": "devin_sub_wait_batch", "reason": reason or state}
    if not run_id and not s.get("started") and not pid and not run_dir and re.search(
        r"model_cooldown_wait|free_capacity_wait|free_recovery_wait", reason, re.I
    ):
        return {"worker": wid, "action": "WAIT_IN_FLIGHT", "retrySafe": False,
                "target": "devin_sub_wait_batch", "reason": reason}
    if re.search(r"claim_conflict|lease|scope", reason, re.I):
        return {"worker": wid, "action": "RECLAIM_STALE_LEASE_OR_RESCOPE",
                "retrySafe": not run_id, "target": "agent_scope_lease_reclaim", "reason": reason}
    if in_flight:
        if re.search(r"hot_loop_detected|live_stall|context_pollution|identical_error_loop", reason, re.I):
            return {"worker": wid, "action": "COMPACT_AND_RESPAWN", "retrySafe": False,
                    "target": "devin_fleet_rebalancer", "preserveRunId": bool(run_id),
                    "compactLimit": 1200, "reason": reason}
        return {"worker": wid, "action": "WAIT_IN_FLIGHT", "retrySafe": False,
                "target": "devin_sub_wait_batch", "reason": state}
    if re.search(r"cpu_wait|ram_wait|disk_io_wait|admission_deferred|free_pacing_wait", reason, re.I) and not started_error(s):
        return {"worker": wid, "action": "WAIT_IN_FLIGHT", "retrySafe": False,
                "target": "devin_sub_wait_batch", "reason": reason}
    if re.search(r"context_overflow|context_pollution|hot_loop_detected|live_stall|identical_error_loop|exited_unverified", reason, re.I):
        return {"worker": wid, "action": "COMPACT_AND_RESPAWN", "retrySafe": False,
                "target": "devin_fleet_rebalancer", "preserveRunId": bool(run_id),
                "compactLimit": 1200, "reason": reason}
    if state == "NEEDS_CONFIRM" and acc_status not in ("FAIL", "ERROR"):
        return {"worker": wid, "action": "VERIFY_UNCONFIRMED_DONE", "retrySafe": False,
                "target": "devin_sub_verify_batch",
                "reason": reason or verdict or "needs_confirm"}
    return {"worker": wid, "action": "ESCALATE_SOL_OR_SPLIT", "retrySafe": False,
            "target": "gpt-6.2-sol", "reason": reason or state or "unaccepted"}


def started_error(row):
    return str(row.get("state") or "").upper() in ("FAILED", "BLOCKED", "EXITED_UNVERIFIED")


def recommend_reallocation(manifest_doc, by_id=None):
    """Produce actionable fallback summary for every worker in a fleet manifest."""
    by_id = by_id or {}
    actions = [classify_failure_action(w, by_id.get(w.get("run_id")))
               for w in (manifest_doc.get("workers") or [])]
    counts = {}
    for row in actions:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
    return {"schema": "awx.devin-reallocation.v1",
            "fleetId": manifest_doc.get("fleetId", ""),
            "actionCounts": counts, "actions": actions}


_SOURCE_REF = re.compile(r"\b[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}\.(?:java|js|cjs|py|css|html):[1-9]\d{0,6}\b")


def read_only_reference(receipt, result):
    """Return a navigation hint only. Keep prose and full receipts out of the digest."""
    from devin_fleet_progress import result_digest

    checks = result.get("acceptance")
    if (receipt.get("ok") is not True or result.get("changedFiles") or result.get("status") not in ("DONE", "PASS")
            or not isinstance(checks, list) or not checks or not all(
                isinstance(c, dict) and c.get("result") == "PASS" and isinstance(c.get("evidence"), str)
                and c["evidence"].strip() for c in checks)):
        return None
    ref = next((m.group() for c in checks if (m := _SOURCE_REF.search(c["evidence"]))), "result.json")
    return {"sha256": result_digest(result), "ref": ref}


def reuse_bound_result_dirs(rows, workers, repo_root):
    """Skip the path lookup only when the manifest, passive receipt and local file agree."""
    from devin_fleet_progress import RUN_ID, exact_rows
    from devin_fleet_supervisor_helper import _bound_results_current

    jobs = exact_rows(workers, {row["run_id"] for row in rows})
    base = Path(repo_root).resolve() / "data/agent-handoff/devin-sub"
    for row in rows:
        rid = row["run_id"]
        job = jobs.get(rid, {})
        if (row["result_dir"] or not row["accepted"] or not row["reference"]
                or job.get("access") != "read-only" or not RUN_ID.fullmatch(rid)
                or job.get("resultSha256") != row["reference"]["sha256"]
                or not isinstance(job.get("resultDir"), str) or Path(job["resultDir"]) != base / rid):
            continue
        if _bound_results_current({rid: job}, repo_root):
            row["result_dir"] = job["resultDir"]
        else:
            row["reference"] = None


def _read_only_evidence(workers, rows, by_id):
    from collections import Counter
    from devin_fleet_progress import RUN_ID, exact_rows

    counts = Counter(w.get("run_id") for w in workers)
    indexed = exact_rows(rows, set(counts))
    evidence = []
    for worker in workers:
        rid = worker.get("run_id")
        row = indexed.get(rid, {})
        ref = row.get("reference")
        if (worker.get("access") != "read-only" or not isinstance(ref, dict) or not RUN_ID.fullmatch(rid)
                or worker.get("worker") != row.get("worker") or counts[rid] != 1 or unregistered_acceptance(worker)
                or not re.fullmatch("[0-9a-f]{64}", str(ref.get("sha256")))
                or ref["sha256"] != worker.get("resultSha256")
                or (ref.get("ref") != "result.json" and not _SOURCE_REF.fullmatch(str(ref.get("ref"))))
                or not all(s.get("state") == "DONE" and s.get("accepted") is True
                           and s.get("acceptanceStatus") == "PASS" for s in (row, by_id.get(rid, {})))):
            continue
        evidence.append({"worker": row["worker"], "run_id": rid, "ref": ref["ref"], "sha12": ref["sha256"][:12]})
    return evidence


def build_fleet_digest(manifest_doc, rollup=None, by_id=None):
    """Build a compact (<3 KB typical) SOL coordinator packet from fleet rollup."""
    workers = manifest_doc.get("workers") or []
    by_id = by_id or {}
    by_model, states = {}, {}
    for w in workers:
        s = by_id.get(w.get("run_id"), {})
        model = str(s.get("modelArg") or w.get("model") or "default")
        st = str(s.get("state") or w.get("state") or "UNKNOWN")
        states[st] = states.get(st, 0) + 1
        bucket = by_model.setdefault(model, {"total": 0, "done": 0, "accepted": 0})
        bucket["total"] += 1
        if st == "DONE":
            bucket["done"] += 1
        if (s.get("accepted") or w.get("accepted")) and not unregistered_acceptance(w):
            bucket["accepted"] += 1
    changed = []
    for row in (rollup or {}).get("workers") or []:
        pkt = row.get("packet") or {}
        for cf in pkt.get("changedFiles") or []:
            if isinstance(cf, dict) and cf.get("path"):
                changed.append({"worker": row.get("worker"), "path": cf["path"],
                                "sha256": str(cf.get("sha256") or "")[:12]})
    realloc = recommend_reallocation(manifest_doc, by_id)
    return {
        "schema": "awx.sol-fleet-digest.v1",
        "fleetId": manifest_doc.get("fleetId", ""),
        "workerCount": len(workers),
        "states": states,
        "byModel": by_model,
        "packetBytes": (rollup or {}).get("packetBytes", 0),
        "changedFiles": changed[:40],
        "readOnlyEvidence": _read_only_evidence(workers, (rollup or {}).get("workers") or [], by_id),
        "reallocation": realloc["actionCounts"],
        "nonDoneActions": [a for a in realloc["actions"]
                           if a["action"] != "KEEP_ACCEPTED"],
    }


def render_sol_digest_md(digest):
    """Render concise markdown digest for SOL coordinator consumption."""
    lines = [
        "# SOL Fleet Digest: %s (%d workers)" % (
            digest.get("fleetId") or "-", digest.get("workerCount", 0)),
        "- States: `%s`" % json.dumps(digest.get("states") or {}, ensure_ascii=False),
        "- Models: `%s`" % json.dumps(digest.get("byModel") or {}, ensure_ascii=False),
        "- Packet Bytes: `%s` | Reallocation: `%s`" % (
            digest.get("packetBytes", 0),
            json.dumps(digest.get("reallocation") or {}, ensure_ascii=False)),
    ]
    if digest.get("changedFiles"):
        lines.append("\n## Changed Files")
        for cf in digest["changedFiles"][:25]:
            lines.append("- `%s` (`%s`, %s)" % (cf["path"], cf["sha256"], cf["worker"]))
    if digest.get("readOnlyEvidence"):
        lines.append("\n## Read-only receipt references")
        for row in digest["readOnlyEvidence"]:
            lines.append("- %(worker)s %(run_id)s %(ref)s (%(sha12)s)" % row)
    if digest.get("nonDoneActions"):
        lines.append("\n## Fallback / Escalation Actions")
        for a in digest["nonDoneActions"][:25]:
            lines.append("- `%s` -> **%s** (`%s`, `%s`)" % (
                a["worker"], a["action"], a["target"], a["reason"][:60]))
    return "\n".join(lines) + "\n"


def write_sol_digest(md_path, manifest_doc, rollup=None, by_id=None):
    """Write paired markdown and JSON digest; return summary metadata."""
    digest = build_fleet_digest(manifest_doc, rollup=rollup, by_id=by_id)
    p = Path(md_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    md = render_sol_digest_md(digest)
    p.write_text(md, encoding="utf-8")
    jp = p.with_suffix(".json")
    jp.write_text(json.dumps(digest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"md": str(p), "json": str(jp), "mdBytes": len(md.encode("utf-8")),
            "states": digest["states"], "reallocation": digest["reallocation"]}
