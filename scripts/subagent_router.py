#!/usr/bin/env python3
"""Unified conditional subagent router across Devin, Grok CLI, SOL 6.2, Junie Lite, and extensible CLIs.

Routing policy:
1. Complex architecture, root-cause, protected anchors, independent verification -> SOL 6.2 (`gpt-6.2-sol`).
2. Devin healthy + current account and exact Free model verified + slot headroom -> Devin (`swe-2-1-max`).
3. If Devin lacks eligible capacity, new unpinned work can route to Grok CLI (`grok-4.7`), SOL, or Junie Lite.
4. Grok auth/usage/error -> conditional handoff to next healthy available provider (SOL / Devin / Junie Lite), never retrying 401/403/429.
5. Simple/repetitive independent tasks -> balanced by availability, headroom, cost tier, and suitability.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cli_subagent_interface import (  # noqa: E402
    ErrorClass,
    ProviderHealthSnapshot,
    ProviderRegistry,
    SubagentTaskSpec,
    detect_groq_api_attempt,
)
import grok_cli_policy as grok_pol  # noqa: E402

_SOL_COMPLEX_RE = re.compile(
    r"(?:\b(?:architect\w*|root[ _-]+cause|multi[ _-]+seam|cross[ _-]+script|complex[ _-]+design|"
    r"(?:sol(?:[ _-]+6\.2)?|independent)[ _-]+(?:verif\w*|review\w*|audit))\b|"
    r"아키텍처|근본\s*원인|교차\s*검증|독립\s*검증|전면\s*통합|구조\s*설계)",
    re.I,
)
_PROTECTED_EDIT_RE = re.compile(
    r"(?:^|/)(?:ChatWorkflow\.java|ChatStreamSignalBuilder\.java|ChatApiController\.java|main/resources/static/.*)$",
    re.I,
)
_SIMPLE_CLASS_RE = re.compile(
    r"^(?:simple_edit|unit_test|bug_fix|ui_tweak|read_audit|bounded_refactor|doc_update|lint)$",
    re.I,
)


def evaluate_devin_elastic_status(
    *,
    now: datetime | None = None,
    catalog: dict[str, Any] | None = None,
    swe21_check_fn=None,
) -> dict[str, Any]:
    """Evaluate Devin swe-2-1-max Free eligibility without disabling solely by calendar date."""
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if swe21_check_fn is not None:
        return swe21_check_fn(now=now_dt, catalog=catalog)
    tools_dir = Path.home() / "grokbot-tools" / "devin-dispatch"
    if (tools_dir / "swe21_policy.py").is_file():
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import swe21_policy  # type: ignore
        return swe21_policy.check_model_admission("swe-2-1-max", now=now_dt, catalog=catalog, write_alert=False)
    return {"ok": False, "requestedModel": "swe-2-1-max", "isFree": False,
            "billingStatus": "ACCOUNT_FREE_EVIDENCE_REQUIRED", "paidFallbackBlocked": True,
            "reason": "managed_free_policy_unavailable", "requiresPolicyRecheck": True}


def default_health_snapshots(
    root: Path = REPO_ROOT,
    *,
    devin_state: dict[str, Any] | None = None,
    grok_state: dict[str, Any] | None = None,
    sol_state: dict[str, Any] | None = None,
    junie_state: dict[str, Any] | None = None,
    extra_snapshots: dict[str, ProviderHealthSnapshot] | None = None,
    now: datetime | None = None,
    devin_catalog: dict[str, Any] | None = None,
) -> dict[str, ProviderHealthSnapshot]:
    """Assemble current provider health snapshots from live probes or supplied overrides."""
    snaps: dict[str, ProviderHealthSnapshot] = {}

    # 1. Devin (unified passive observation when no test override supplied)
    ds = dict(devin_state or {})
    if not ds:
        try:
            from scripts.orch.passive_capacity import read_unified_devin_capacity  # type: ignore
            uni = read_unified_devin_capacity(root, count_os_processes=False)
            ds = {
                "available": True,
                "occupied": int(uni.get("occupied") or 0),
                "limit": int(uni.get("effectiveCap") or 0),
                "inCooldown": bool(uni.get("inCooldown")),
                "cooldownUntilUtc": str(uni.get("cooldownUntilUtc") or ""),
                "cooldownScope": str(uni.get("cooldownScope") or "none"),
                "probePending": bool(uni.get("probePending")),
                "authBlocked": bool(uni.get("authBlocked")),
                "saturated": int(uni.get("actionableHeadroom") or 0) <= 0,
                "reason": str(uni.get("blockerReason") or "ready"),
                "readinessCheckedAtUtc": str(uni.get("observedAtUtc") or ""),
                "metadata": {"circuitBreakerState": uni.get("circuitBreakerState"), "configuredCeiling": uni.get("configuredCeiling")},
            }
        except Exception:
            pass
    d_avail = bool(ds.get("available", True))
    d_cd = bool(ds.get("inCooldown") or ds.get("rate_limited") or ds.get("status") in ("rate_limited", "cooldown"))
    d_auth = bool(ds.get("authBlocked") or ds.get("status") in ("auth_failed", "401", "403"))
    d_occ = int(ds.get("occupied", 0))
    d_lim = int(ds.get("limit", ds.get("effectiveSlots", ds.get("providerCap", 20))))
    d_sat = bool(ds.get("saturated") or ds.get("status") in ("saturated", "slot_shortage", "cpu_wait") or d_occ >= d_lim)
    probe_needed = d_avail and not (d_cd or d_auth or d_sat)
    eligibility = evaluate_devin_elastic_status(now=now, catalog=devin_catalog) if probe_needed else {}
    d_free = eligibility.get("ok") is True and ds.get("freeOk") is not False
    eligibility_reason = eligibility.get("reason") if not d_free else None
    d_auth = d_auth or eligibility_reason in ("provider_http_401", "provider_http_403")
    d_cd = d_cd or eligibility_reason == "provider_http_429"
    d_healthy = d_free and bool(ds.get("healthy", True))
    snaps["devin"] = ProviderHealthSnapshot(
        provider="devin",
        available=d_avail and (d_free or not probe_needed),
        healthy=d_healthy,
        supports_edit=True,
        cost_tier="free" if d_free else "unknown",
        occupied=d_occ,
        limit=max(0, d_lim),
        in_cooldown=d_cd,
        cooldown_until_utc=str(ds.get("cooldownUntilUtc") or ""),
        cooldown_scope=str(ds.get("cooldownScope") or ("account" if d_cd else "none")),
        probe_pending=bool(ds.get("probePending")),
        auth_blocked=d_auth,
        error_class=(ErrorClass.AUTH_ERROR if d_auth else ErrorClass.RATE_LIMIT if d_cd else ErrorClass.BILLING_BLOCKED if probe_needed and not d_free else ErrorClass.NONE),
        reason=str(eligibility_reason or ds.get("reason") or ds.get("status") or ("ready" if d_healthy else "devin_unavailable")),
        models=["swe-2-1-max", "swe-2-max", "swe-2-flash-max"],
        readiness_checked_at_utc=str(ds.get("readinessCheckedAtUtc") or ""),
        metadata=dict(ds.get("metadata") or {}),
    )

    # 2. Grok CLI
    gs = dict(grok_state or {})
    if not gs:
        probe = grok_pol.probe_grok_cli(root)
        gs = {
            "available": bool(probe.get("installed")) and bool(probe.get("enabled")),
            "healthy": bool(probe.get("ok")),
            "supports_edit": bool(probe.get("allowEdit", True)),
            "limit": int(probe.get("maxConcurrent") or 2),
            "occupied": 0,
            "reason": str(probe.get("reason") or "ready"),
        }
    g_cd = bool(gs.get("inCooldown") or gs.get("httpStatus") == 429 or gs.get("reason") == "rate_limited")
    g_auth = bool(gs.get("authBlocked") or gs.get("httpStatus") in (401, 403) or str(gs.get("reason") or "").startswith("auth"))
    g_avail = bool(gs.get("available", False))
    g_healthy = bool(gs.get("healthy", g_avail and not g_cd and not g_auth))
    snaps["grok"] = ProviderHealthSnapshot(
        provider="grok",
        available=g_avail,
        healthy=g_healthy,
        supports_edit=bool(gs.get("supports_edit", gs.get("allowEdit", True))),
        cost_tier="subscription",
        occupied=int(gs.get("occupied", 0)),
        limit=max(1, int(gs.get("limit", 2))),
        in_cooldown=g_cd,
        auth_blocked=g_auth,
        error_class=(ErrorClass.AUTH_ERROR if g_auth else ErrorClass.RATE_LIMIT if g_cd else ErrorClass.NONE),
        reason=str(gs.get("reason") or ("ready" if g_healthy else "grok_unavailable")),
        models=list(grok_pol.ALLOWED_GROK_MODELS),
    )

    # 3. SOL 6.2
    ss = dict(sol_state or {})
    if not ss:
        try:
            from scripts.orch.eye.hysteresis_governor import inspect_registered_sol_models  # type: ignore
            cat = inspect_registered_sol_models()
            sol62_ok = bool(cat.get("sol62Available"))
        except Exception:
            sol62_ok = True
        ss = {"available": sol62_ok, "healthy": sol62_ok, "reason": "ready" if sol62_ok else "sol_model_unregistered"}
    s_avail = bool(ss.get("available", True))
    s_cd = bool(ss.get("inCooldown") or ss.get("httpStatus") == 429)
    s_auth = bool(ss.get("authBlocked") or ss.get("httpStatus") in (401, 403))
    s_healthy = bool(ss.get("healthy", s_avail and not s_cd and not s_auth))
    snaps["sol"] = ProviderHealthSnapshot(
        provider="sol",
        available=s_avail,
        healthy=s_healthy,
        supports_edit=True,
        cost_tier="auth",
        occupied=int(ss.get("occupied", 0)),
        limit=max(1, int(ss.get("limit", 4))),
        in_cooldown=s_cd,
        auth_blocked=s_auth,
        error_class=(ErrorClass.AUTH_ERROR if s_auth else ErrorClass.RATE_LIMIT if s_cd else ErrorClass.NONE),
        reason=str(ss.get("reason") or ("ready" if s_healthy else "sol_unavailable")),
        models=["gpt-6.2-sol"],
        metadata={"maxPool": 5, "workerSlots": 4, "reservedVerifierSlots": 1},
    )

    # 4. Junie Lite (passive policy & binary check)
    js = dict(junie_state or {})
    if not js and junie_state is None:
        try:
            import os
            import junie_provider_adapter as jpa  # type: ignore
            roles_j = jpa.read_roles_config(root)
            sanitized_env = jpa.policy.sanitized_junie_env(os.environ)
            pol_j = jpa.policy.check_free_tier_policy(
                requested_tier=jpa.policy.JUNIE_FREE_TIER,
                model_arg=jpa.policy.JUNIE_FREE_TIER,
                env=sanitized_env,
                policy_recheck_kst=str(roles_j.get("policyRecheckKst") or jpa.policy.DEFAULT_POLICY_RECHECK_KST),
            )
            exe_j = jpa.resolve_junie_exe()
            j_en = bool(roles_j.get("enabled") and pol_j.get("ok") and exe_j)
            js = {
                "available": j_en,
                "healthy": j_en,
                "allowEdit": bool(roles_j.get("allowEdit", False)),
                "limit": int(roles_j.get("maxConcurrent") or 3),
                "occupied": int(jpa.count_active_junie_processes() if hasattr(jpa, "count_active_junie_processes") else 0),
                "reason": str(pol_j.get("reason") or ("ready" if j_en else "junie_unavailable")),
            }
        except Exception:
            js = {}
    if js:
        j_avail = bool(js.get("available", False))
        j_healthy = bool(js.get("healthy", j_avail and not js.get("billingRisk")))
        snaps["junie"] = ProviderHealthSnapshot(
            provider="junie",
            available=j_avail,
            healthy=j_healthy,
            supports_edit=bool(js.get("allowEdit", False)),
            cost_tier="free",
            occupied=int(js.get("occupied", 0)),
            limit=max(1, int(js.get("limit", 3))),
            reason=str(js.get("reason") or ("ready" if j_healthy else "junie_unavailable")),
            models=["junie-lite"],
        )

    # 5. Antigravity CLI (operator-owned manual handoff lane; automated child launch forbidden)
    snaps["antigravity_cli"] = ProviderHealthSnapshot(
        provider="antigravity_cli",
        available=False,
        healthy=False,
        supports_edit=False,
        supports_read_only=True,
        cost_tier="auth",
        limit=1,
        manual_only=True,
        reason="manual_handoff_only_account_protected",
        models=[],
        metadata={"handoffTool": "scripts/orchestra_paste.py --continuation"},
    )

    # 6. Rule Breaker & Local Ollama read-only analyzer
    rb_pkg = root / "rule-breaker" / "package.json"
    snaps["rule_breaker"] = ProviderHealthSnapshot(
        provider="rule_breaker",
        available=rb_pkg.is_file(),
        healthy=rb_pkg.is_file(),
        supports_edit=False,
        supports_read_only=True,
        cost_tier="local",
        limit=1,
        reason="ready_local_readonly" if rb_pkg.is_file() else "rule_breaker_unavailable",
        models=["rulecheck", "qwen3.6-27b-coding:q4_k_m", "qwen3.8-27b-coding:ud-q4_k_m"],
    )

    if extra_snapshots:
        for pid, snap in extra_snapshots.items():
            if "groq" not in pid.lower():
                snaps[pid] = snap
    return snaps


def route_task(
    spec: SubagentTaskSpec,
    *,
    snapshots: dict[str, ProviderHealthSnapshot] | None = None,
    registry: ProviderRegistry | None = None,
    root: Path = REPO_ROOT,
    exclude_providers: set[str] | None = None,
) -> dict[str, Any]:
    """Select primary provider and ordered fallbackChain according to task fit and live health."""
    groq_err = detect_groq_api_attempt(f"{spec.goal}\n{spec.context}", model=spec.model)
    if groq_err:
        return {
            "ok": False,
            "provider": None,
            "model": None,
            "reason": groq_err,
            "errorClass": ErrorClass.GROQ_API_FORBIDDEN.value,
            "fallbackChain": [],
        }

    snaps = dict(snapshots if snapshots is not None else default_health_snapshots(root))
    if registry is not None:
        for pid in registry.list_providers():
            if pid not in snaps:
                snaps[pid] = registry.get(pid).probe_health(root)  # type: ignore[union-attr]

    excluded = {p.lower() for p in (exclude_providers or set())}
    is_complex = bool(
        _SOL_COMPLEX_RE.search(f"{spec.task_class} {spec.title} {spec.goal}")
        or spec.difficulty == "high" and any(w in spec.goal.lower() for w in ("architect", "root cause", "orchestr", "verify"))
    )
    is_protected_edit = spec.access == "edit" and any(
        _PROTECTED_EDIT_RE.search(str(p).replace("\\", "/")) for p in (spec.allowed_paths or [])
    )
    if is_protected_edit:
        is_complex = True
    is_simple = bool(
        not is_complex
        and (spec.difficulty == "low" or _SIMPLE_CLASS_RE.match(spec.task_class or ""))
    )

    is_wide_edit = spec.access == "edit" and len(spec.allowed_paths or []) >= 4
    if is_protected_edit:
        preferred_order = ["sol", "grok", "junie", "devin"]
        base_reason = "protected_edit_scope_sol_only"
    elif is_complex or is_wide_edit:
        preferred_order = ["sol", "devin", "grok", "junie"]
        base_reason = "wide_multi_file_scope_sol_lead" if (is_wide_edit and not is_complex) else "complex_design_or_verification"
    elif is_simple:
        # Distribute simple independent work when Devin has low/zero headroom and Grok is actually healthy.
        devin_snap = snaps.get("devin")
        grok_snap = snaps.get("grok")
        grok_ready = bool(grok_snap and grok_snap.healthy and not grok_snap.in_cooldown and not grok_snap.auth_blocked and grok_snap.headroom > 0)
        if devin_snap and (devin_snap.headroom >= 2 or (devin_snap.headroom >= 1 and not grok_ready)):
            preferred_order = ["devin", "grok", "sol", "junie"] if spec.access == "edit" else ["devin", "grok", "junie", "sol"]
            base_reason = "devin_healthy_simple_task"
        elif grok_ready:
            preferred_order = ["grok", "devin", "junie", "sol"]
            base_reason = "distribute_simple_work_by_headroom"
        else:
            preferred_order = ["devin", "sol", "junie", "grok"] if spec.access == "edit" else ["devin", "junie", "sol", "grok"]
            base_reason = "sol_or_junie_when_devin_and_grok_unavailable"
    else:
        preferred_order = ["devin", "grok", "sol", "junie"]
        base_reason = "devin_primary_when_available"

    for pid in sorted(snaps):
        if pid not in preferred_order:
            preferred_order.append(pid)

    eligible: list[str] = []
    skipped: dict[str, str] = {}
    allowed_set = set(spec.allowed_providers) if spec.allowed_providers else None
    pinned_model = str(spec.model or "").strip()
    allow_switch = bool(spec.allow_model_switch)
    if pinned_model and re.search(r"(?i)lightning|ultrafast|\bcloud\b|paid", pinned_model):
        return {
            "ok": False,
            "provider": None,
            "model": None,
            "reason": "pinned_paid_or_ultrafast_blocked",
            "errorClass": ErrorClass.BILLING_BLOCKED.value,
            "fallbackChain": [],
        }

    # Keep local analyzer last unless explicitly requested via allowed_providers
    ordered = [p for p in preferred_order if p not in ("antigravity_cli", "rule_breaker")]
    if allowed_set and "rule_breaker" in allowed_set:
        ordered.append("rule_breaker")
    elif "rule_breaker" in snaps and "rule_breaker" not in ordered:
        ordered.append("rule_breaker")

    for pid in ordered:
        if pid in excluded:
            skipped[pid] = "excluded_prior_failure"
            continue
        if is_protected_edit and pid != "sol":
            skipped[pid] = "protected_edit_scope_sol_only"
            continue
        if allowed_set is not None and pid not in allowed_set:
            skipped[pid] = "provider_not_allowed"
            continue
        snap = snaps.get(pid)
        if snap is None:
            continue
        if snap.manual_only:
            skipped[pid] = "manual_handoff_only"
            continue
        if snap.cost_tier == "paid":
            skipped[pid] = "paid_fallback_blocked"
            continue
        if snap.auth_blocked:
            skipped[pid] = "auth_blocked_no_retry"
            continue
        if snap.in_cooldown:
            skipped[pid] = "rate_limit_cooldown"
            continue
        if snap.headroom <= 0:
            skipped[pid] = f"unavailable_or_saturated:{snap.reason}"
            continue
        if spec.access == "edit" and not snap.supports_edit:
            skipped[pid] = "read_only_only"
            continue
        if pinned_model and not allow_switch and pinned_model not in (snap.models or []):
            skipped[pid] = f"pinned_model_unsupported:{pinned_model}"
            continue
        eligible.append(pid)

    if not eligible:
        return {
            "ok": False,
            "provider": None,
            "model": None,
            "reason": "pinned_model_unavailable" if (pinned_model and not allow_switch) else "no_eligible_provider",
            "errorClass": ErrorClass.RATE_LIMIT.value,
            "fallbackChain": [],
            "skipped": skipped,
        }

    chosen = eligible[0]
    chosen_snap = snaps[chosen]
    reason = base_reason
    if chosen != "devin" and not is_complex and "devin" in skipped:
        reason = f"conditional_fallback_from_devin:{skipped['devin']}"
    elif chosen != "grok" and "grok" in skipped:
        reason = f"conditional_fallback_from_grok:{skipped['grok']}"

    model = pinned_model if (pinned_model and not allow_switch) else (chosen_snap.models[0] if chosen_snap.models else "")
    effort = "high" if is_complex else ("low" if is_simple else "medium")
    return {
        "ok": True,
        "provider": chosen,
        "model": model,
        "effort": effort,
        "cooldownNonRetryable": [401, 403, 429],
        "cooldownSwitch": chosen != preferred_order[0],
        "reason": reason,
        "fallbackChain": eligible[1:],
        "skipped": skipped,
        "snapshots": {k: v.to_dict() for k, v in snaps.items()},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Conditional multi-agent subagent router")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument(
        "--status",
        action="store_true",
        help="Emit provider readiness snapshot (backward-compatible alias for 'health')",
    )
    sp = ap.add_subparsers(dest="cmd")

    hl = sp.add_parser("health")
    hl.add_argument("--root", dest="sub_root", default=None)

    st = sp.add_parser("status")
    st.add_argument("--root", dest="sub_root", default=None)

    rt = sp.add_parser("route")
    rt.add_argument("--goal", required=True)
    rt.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rt.add_argument("--allowed-path", action="append", default=[])
    rt.add_argument("--task-class", default="")
    rt.add_argument("--difficulty", default="medium")
    rt.add_argument("--exclude", action="append", default=[])
    rt.add_argument("--devin-saturated", action="store_true")
    rt.add_argument("--root", dest="sub_root", default=None)

    args = ap.parse_args(argv)
    eff_root = Path(getattr(args, "sub_root", None) or args.root)
    if args.status or args.cmd in ("health", "status"):
        snaps = default_health_snapshots(eff_root)
        out = {"ok": True, "providers": {k: v.to_dict() for k, v in snaps.items()}}
    elif args.cmd == "route":
        d_state = {"saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"} if args.devin_saturated else None
        snaps = default_health_snapshots(eff_root, devin_state=d_state)
        spec = SubagentTaskSpec(
            goal=args.goal,
            access=args.access,
            allowed_paths=args.allowed_path,
            task_class=args.task_class,
            difficulty=args.difficulty,
        )
        out = route_task(spec, snapshots=snaps, root=eff_root, exclude_providers=set(args.exclude))
    else:
        ap.print_help()
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
