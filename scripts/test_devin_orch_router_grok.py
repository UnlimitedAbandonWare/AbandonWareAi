"""Offline unit tests for Grok CLI integration in scripts/devin_orch_router.py."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_orch_router as router  # noqa: E402


def test_grok_tool_prior_and_pressure_routing():
    assert "grok-4.7" in router._TOOL_PRIORS
    cfg = {"junie_lite_enabled": False, "grok_subagent_enabled": True, "grok_subagent_allow_edit": True}
    res = router.recommend_provider_route(
        {"task_class": "bug_fix", "difficulty": "medium", "access": "edit"},
        roles_config=cfg,
        devin_state={"status": "saturated"},
        grok_state={"available": True, "healthy": True},
    )
    assert res["provider"] == "grok"
    assert res["model"] == "grok-4.7"
    assert res["grokEligible"] is True
    assert res["rollbackSafe"] is True


def test_grok_auth_failure_or_edit_disabled_does_not_route_to_grok():
    cfg = {"junie_lite_enabled": False, "grok_subagent_enabled": True, "grok_subagent_allow_edit": False}
    res_no_edit = router.recommend_provider_route(
        {"task_class": "bug_fix", "difficulty": "medium", "access": "edit"},
        roles_config=cfg,
        devin_state={"status": "saturated"},
        grok_state={"available": True, "healthy": True},
    )
    assert res_no_edit["provider"] == "devin" and res_no_edit["grokEligible"] is False

    cfg2 = {"junie_lite_enabled": False, "grok_subagent_enabled": True}
    res_auth = router.recommend_provider_route(
        {"task_class": "read_audit", "difficulty": "low", "access": "read-only"},
        roles_config=cfg2,
        devin_state={"status": "saturated"},
        grok_state={"available": True, "httpStatus": 401},
    )
    assert res_auth["provider"] == "devin" and res_auth["grokEligible"] is False
