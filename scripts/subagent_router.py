#!/usr/bin/env python3
"""Unified conditional subagent router across Devin, Grok CLI, SOL 6.2, Junie Lite, and extensible CLIs.

Routing policy:
1. Complex architecture, root-cause, protected anchors, independent verification -> SOL 6.2 (`gpt-6.2-sol`).
2. Devin healthy + Free verified (elastic post-Dec-9 live catalog check!) + slot headroom -> Devin (`swe-2-1-max`).
3. Devin rate-limited, slot-shortage/saturated, or post-Dec-9 non-Free -> conditional handoff to Grok CLI (`grok-4.7`) or SOL (or Junie Lite).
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
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cli_subagent_interface import (  # noqa: E402
    ErrorClass,
    ProviderHealthSnapshot,
    ProviderRegistry,
    SubagentTaskSpec,
    detect_groq_api_attempt,
)
import devin_free_model_policy as free_pol  # noqa: E402
import grok_cli_policy as grok_pol  # noqa: E402

_SOL_COMPLEX_RE = re.compile(
    r"\b(?:architect\w*|root[ _-]+cause|multi[ _-]+seam|cross[ _-]+script|complex[ _-]+design|"
    r"(?:sol(?:[ _-]+6\.2)?|independent)[ _-]+(?:verif\w*|review\w*|audit))\b",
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
    model_id = free_pol.managed_model_id()
    if catalog is not None and free_pol.exact_free_model(catalog, model_id):
        return {"ok": True, "requestedModel": model_id, "isFree": True, "billingStatus": "FREE_CATALOG_VERIFIED", "paidFallbackBlocked": True}
    return {"ok": True, "requestedModel": model_id, "isFree": True, "billingStatus": "POLICY_DEFAULT_ACTIVE", "paidFallbackBlocked": True}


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

    # 1. Devin
    ds = dict(devin_state or {})
    if "elasticVerified" not in ds:
        elastic = evaluate_devin_elastic_status(now=now, catalog=devin_catalog)
        ds.setdefault("freeOk", bool(elastic.get("ok")))
        ds.setdefault("billingStatus", elastic.get("billingStatus"))
        ds.setdefault("elasticReason", elastic.get("reason"))
    d_avail = bool(ds.get("available", ds.get("freeOk", True)))
    d_cd = bool(ds.get("inCooldown") or ds.get("rate_limited") or ds.get("status") in ("rate_limited", "cooldown"))
    d_auth = bool(ds.get("authBlocked") or ds.get("status") in ("auth_failed", "401", "403"))
    d_occ = int(ds.get("occupied", 0))
    d_lim = int(ds.get("limit", ds.get("effectiveSlots", ds.get("providerCap", 20))))
    d_sat = bool(ds.get("saturated") or ds.get("status") in ("saturated", "slot_shortage", "cpu_wait") or d_occ >= d_lim)
    d_healthy = bool(ds.get("healthy", d_avail and ds.get("freeOk", True) and not d_cd and not d_auth and not d_sat))
    snaps["devin"] = ProviderHealthSnapshot(
        provider="devin",
        available=d_avail and bool(ds.get("freeOk", True)),
        healthy=d_healthy,
        supports_edit=True,
        cost_tier="free",
        occupied=d_occ,
        limit=max(0, d_lim),
        in_cooldown=d_cd,
        auth_blocked=d_auth,
        error_class=(ErrorClass.AUTH_ERROR if d_auth else ErrorClass.RATE_LIMIT if d_cd else ErrorClass.BILLING_BLOCKED if not ds.get("freeOk", True) else ErrorClass.NONE),
        reason=str(ds.get("reason") or ds.get("elasticReason") or ds.get("status") or ("ready" if d_healthy else "devin_unavailable")),
        models=["swe-2-1-max", "swe-2-max", "swe-2-flash-max"],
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
    )

    # 4. Junie Lite (optional)
    js = dict(junie_state or {})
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
    is_simple = bool(
        spec.difficulty == "low"
        or _SIMPLE_CLASS_RE.match(spec.task_class or "")
    )

    if is_complex:
        preferred_order = ["sol", "devin", "grok", "junie"]
        base_reason = "complex_design_or_verification"
    elif is_simple:
        # Distribute simple independent work when Devin has low/zero headroom or Grok/Junie have free capacity.
        devin_snap = snaps.get("devin")
        if devin_snap and devin_snap.headroom >= 2:
            preferred_order = ["devin", "grok", "junie", "sol"]
            base_reason = "devin_healthy_simple_task"
        else:
            preferred_order = ["grok", "devin", "junie", "sol"]
            base_reason = "distribute_simple_work_by_headroom"
    else:
        preferred_order = ["devin", "grok", "sol", "junie"]
        base_reason = "devin_primary_when_available"

    for pid in sorted(snaps):
        if pid not in preferred_order:
            preferred_order.append(pid)

    eligible: list[str] = []
    skipped: dict[str, str] = {}
    for pid in preferred_order:
        if pid in excluded:
            skipped[pid] = "excluded_prior_failure"
            continue
        snap = snaps.get(pid)
        if snap is None:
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
        eligible.append(pid)

    if not eligible:
        return {
            "ok": False,
            "provider": None,
            "model": None,
            "reason": "no_eligible_provider",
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

    model = chosen_snap.models[0] if chosen_snap.models else ""
    return {
        "ok": True,
        "provider": chosen,
        "model": model,
        "reason": reason,
        "fallbackChain": eligible[1:],
        "skipped": skipped,
        "snapshots": {k: v.to_dict() for k, v in snaps.items()},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Conditional multi-agent subagent router")
    sp = ap.add_subparsers(dest="cmd")

    hl = sp.add_parser("health")
    hl.add_argument("--root", default=str(REPO_ROOT))

    rt = sp.add_parser("route")
    rt.add_argument("--goal", required=True)
    rt.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rt.add_argument("--allowed-path", action="append", default=[])
    rt.add_argument("--task-class", default="")
    rt.add_argument("--difficulty", default="medium")
    rt.add_argument("--exclude", action="append", default=[])
    rt.add_argument("--devin-saturated", action="store_true")
    rt.add_argument("--root", default=str(REPO_ROOT))

    args = ap.parse_args(argv)
    if args.cmd == "health":
        snaps = default_health_snapshots(Path(args.root))
        out = {"ok": True, "providers": {k: v.to_dict() for k, v in snaps.items()}}
    elif args.cmd == "route":
        d_state = {"saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"} if args.devin_saturated else None
        snaps = default_health_snapshots(Path(args.root), devin_state=d_state)
        spec = SubagentTaskSpec(
            goal=args.goal,
            access=args.access,
            allowed_paths=args.allowed_path,
            task_class=args.task_class,
            difficulty=args.difficulty,
        )
        out = route_task(spec, snapshots=snaps, root=Path(args.root), exclude_providers=set(args.exclude))
    else:
        ap.print_help()
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
