"""Offline unit tests for elastic post-window Devin policy in scripts/devin_free_model_policy.py."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from devin_free_model_policy import select_model_elastic  # noqa: E402

KST = timezone(timedelta(hours=9))


def test_post_dec9_elastic_keeps_devin_when_live_catalog_is_free():
    policy = {
        "maxUntilExclusive": "2026-12-09T17:00:00+09:00",
        "flashUntilExclusive": "2026-12-09T17:00:00+09:00",
        "maxModels": ["swe-2-1-max"],
        "flashModels": [],
        "fallbackModels": ["swe-2-max"],
        "paidFallback": False,
    }
    post = datetime(2026, 12, 10, 12, 0, tzinfo=KST)
    live_free = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Free"}]}]}
    res = select_model_elastic(policy, {"families": []}, post, live_catalog_fn=lambda: live_free)
    assert res["model"] == "swe-2-1-max"
    assert res["reason"] == "free_live_reverified_post_window"
    assert res["paidFallbackBlocked"] is True


def test_post_dec9_elastic_blocks_paid_and_unavailable_catalogs():
    policy = {
        "maxUntilExclusive": "2026-12-09T17:00:00+09:00",
        "flashUntilExclusive": "2026-12-09T17:00:00+09:00",
        "maxModels": ["swe-2-1-max"],
        "flashModels": [],
        "fallbackModels": ["swe-2-max"],
        "paidFallback": False,
    }
    post = datetime(2026, 12, 10, 12, 0, tzinfo=KST)
    live_paid = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Paid"}]}]}
    res_paid = select_model_elastic(policy, {"families": []}, post, live_catalog_fn=lambda: live_paid)
    assert res_paid["model"] is None
    assert res_paid["reason"] == "post_window_not_free"
    assert res_paid["paidFallbackBlocked"] is True

    res_err = select_model_elastic(policy, {"families": []}, post, live_catalog_fn=lambda: None)
    assert res_err["model"] is None
    assert res_err["reason"] == "post_window_probe_unavailable"
    assert res_err["paidFallbackBlocked"] is True
