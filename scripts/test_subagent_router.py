"""Offline unit tests for scripts/subagent_router.py."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import (  # noqa: E402
    ErrorClass,
    GenericCliSubagentAdapter,
    ProviderHealthSnapshot,
    ProviderRegistry,
    SubagentRunReceipt,
    SubagentTaskSpec,
)
import subagent_router as sr  # noqa: E402


def _snaps(*, devin_ok=True, devin_free=True, grok_ok=True, sol_ok=True, junie_ok=False):
    return {
        "devin": ProviderHealthSnapshot(
            provider="devin", available=devin_free, healthy=devin_ok and devin_free,
            supports_edit=True, cost_tier="free", occupied=0 if devin_ok else 20, limit=20,
            reason="ready" if devin_ok else "saturated", models=["swe-2-1-max"],
        ),
        "grok": ProviderHealthSnapshot(
            provider="grok", available=grok_ok, healthy=grok_ok,
            supports_edit=True, cost_tier="subscription", occupied=0, limit=2,
            auth_blocked=not grok_ok, reason="ready" if grok_ok else "auth_error", models=["grok-4.7"],
        ),
        "sol": ProviderHealthSnapshot(
            provider="sol", available=sol_ok, healthy=sol_ok,
            supports_edit=True, cost_tier="auth", occupied=0, limit=4,
            reason="ready", models=["gpt-6.2-sol"],
        ),
        "junie": ProviderHealthSnapshot(
            provider="junie", available=junie_ok, healthy=junie_ok,
            supports_edit=False, cost_tier="free", occupied=0, limit=3,
            reason="ready" if junie_ok else "disabled", models=["junie-lite"],
        ),
    }


def test_devin_healthy_routes_to_devin():
    spec = SubagentTaskSpec(goal="Implement feature in scripts/foo.py", access="edit", allowed_paths=["scripts/foo.py"])
    res = sr.route_task(spec, snapshots=_snaps(devin_ok=True, grok_ok=True, sol_ok=True))
    assert res["ok"] is True
    assert res["provider"] == "devin"
    assert res["model"] == "swe-2-1-max"


def test_devin_slot_shortage_falls_back_to_grok_then_sol():
    spec = SubagentTaskSpec(goal="Implement feature in scripts/foo.py", access="edit", allowed_paths=["scripts/foo.py"])
    res = sr.route_task(spec, snapshots=_snaps(devin_ok=False, grok_ok=True, sol_ok=True))
    assert res["ok"] is True
    assert res["provider"] == "grok"
    assert "conditional_fallback_from_devin" in res["reason"]
    assert "sol" in res["fallbackChain"]

    res_grok_down = sr.route_task(spec, snapshots=_snaps(devin_ok=False, grok_ok=False, sol_ok=True))
    assert res_grok_down["ok"] is True
    assert res_grok_down["provider"] == "sol"


def test_complex_architecture_routes_to_sol():
    spec = SubagentTaskSpec(goal="Root cause architecture review", task_class="architecture", difficulty="high")
    res = sr.route_task(spec, snapshots=_snaps(devin_ok=True, grok_ok=True, sol_ok=True))
    assert res["ok"] is True
    assert res["provider"] == "sol"
    assert res["model"] == "gpt-6.2-sol"


def test_post_dec9_elastic_check_keeps_devin_if_live_free():
    post = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    free_cat = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Free"}]}]}
    paid_cat = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Paid"}]}]}
    assert sr.evaluate_devin_elastic_status(now=post, catalog=free_cat)["ok"] is True
    res_paid = sr.evaluate_devin_elastic_status(now=post, catalog=paid_cat)
    assert res_paid["ok"] is False and res_paid["paidFallbackBlocked"] is True


def test_extensible_registry_provider_works_without_router_changes():
    reg = ProviderRegistry()
    reg.register(GenericCliSubagentAdapter(
        "future-cli",
        supports_edit=True,
        health_fn=lambda r: ProviderHealthSnapshot(provider="future-cli", available=True, healthy=True, supports_edit=True, models=["future-1"]),
        run_fn=lambda s, r: SubagentRunReceipt(ok=True, provider="future-cli", run_id="f1", state="DONE", exit_code=0, exit_confirmed=True),
    ))
    snaps = _snaps(devin_ok=False, grok_ok=False, sol_ok=False, junie_ok=False)
    spec = SubagentTaskSpec(goal="Run future-cli test", access="read-only")
    res = sr.route_task(spec, snapshots=snaps, registry=reg)
    assert res["ok"] is True and res["provider"] == "future-cli"


def test_groq_api_rejected_by_router():
    spec = SubagentTaskSpec(goal="Use api.groq.com endpoint", access="read-only")
    res = sr.route_task(spec, snapshots=_snaps())
    assert res["ok"] is False
    assert res["errorClass"] == ErrorClass.GROQ_API_FORBIDDEN.value


def test_korean_complex_and_protected_chat_routes_to_sol():
    spec = SubagentTaskSpec(
        goal="웹 에이전트 아키텍처 설계 및 ChatWorkflow 교차 검증",
        access="edit",
        allowed_paths=["main/java/com/example/lms/service/ChatWorkflow.java"],
        difficulty="high",
    )
    res = sr.route_task(spec, snapshots=_snaps(devin_ok=True, grok_ok=True, sol_ok=True))
    assert res["ok"] is True
    assert res["provider"] == "sol"
    assert res["effort"] == "high"
    assert res["cooldownNonRetryable"] == [401, 403, 429]
    assert res["skipped"].get("devin") == "protected_edit_scope_sol_only"
    assert res["skipped"].get("grok") == "protected_edit_scope_sol_only"
    assert res["fallbackChain"] == []

    blocked = sr.route_task(spec, snapshots=_snaps(devin_ok=True, grok_ok=True, sol_ok=False))
    assert blocked["ok"] is False
    assert blocked["provider"] is None
    assert blocked["fallbackChain"] == []
