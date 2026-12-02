"""Offline unit tests for scripts/subagent_fallback_state.py."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass, SubagentRunReceipt, SubagentTaskSpec  # noqa: E402
import subagent_fallback_state as fs  # noqa: E402


def test_prior_run_safety_blocks_active_and_unconfirmed():
    assert fs.classify_prior_run_safety(None)["safeToDispatch"] is True
    assert fs.classify_prior_run_safety({"state": "RUNNING"})["safeToDispatch"] is False
    unk = fs.classify_prior_run_safety({"state": "REMOTE_STATE_UNKNOWN", "exitConfirmed": False})
    assert unk["safeToDispatch"] is False
    assert unk["action"] == "RECONCILE_FIRST"
    assert fs.classify_prior_run_safety({"state": "FAILED", "exitConfirmed": True})["safeToDispatch"] is True


def test_error_class_transitions_distinguish_auth_rate_timeout_unknown():
    auth_t = fs.decide_recovery_transition(SubagentRunReceipt(
        ok=False, provider="grok", run_id="r1", error_class=ErrorClass.AUTH_ERROR, http_status=401, exit_confirmed=True
    ))
    assert auth_t["retrySameProvider"] is False and auth_t["markAuthBlocked"] is True and auth_t["fallbackEligible"] is True

    rate_t = fs.decide_recovery_transition(SubagentRunReceipt(
        ok=False, provider="devin", run_id="r2", error_class=ErrorClass.RATE_LIMIT, http_status=429, exit_confirmed=True
    ))
    assert rate_t["retrySameProvider"] is False and rate_t["cooldownUntilUtc"] and rate_t["fallbackEligible"] is True

    to_ok = fs.decide_recovery_transition(SubagentRunReceipt(
        ok=False, provider="grok", run_id="r3", error_class=ErrorClass.LOCAL_WAIT_TIMEOUT, exit_confirmed=True
    ))
    assert to_ok["fallbackEligible"] is True and to_ok["reconcileFirst"] is False

    rem_unk = fs.decide_recovery_transition(SubagentRunReceipt(
        ok=False, provider="devin", run_id="r4", error_class=ErrorClass.REMOTE_STATE_UNKNOWN, exit_confirmed=False
    ))
    assert rem_unk["fallbackEligible"] is False and rem_unk["reconcileFirst"] is True


def test_compacted_replacement_spec_preserves_replaces_and_blocks_unconfirmed():
    spec = SubagentTaskSpec(goal="Fix scripts/a.py", access="edit", allowed_paths=["scripts/a.py"], acceptance=["pytest"])
    unconfirmed = SubagentRunReceipt(
        ok=False, provider="devin", run_id="devin-9", error_class=ErrorClass.REMOTE_STATE_UNKNOWN, exit_confirmed=False
    )
    ok, repl, reason = fs.build_compacted_replacement_spec(spec, unconfirmed)
    assert ok is False and repl is None and "reconcile" in reason

    confirmed_429 = SubagentRunReceipt(
        ok=False, provider="devin", run_id="devin-9", error_class=ErrorClass.RATE_LIMIT, http_status=429,
        exit_confirmed=True, summary="Found root cause in line 10", preimages={"scripts/a.py": "a" * 64}
    )
    ok2, repl2, _ = fs.build_compacted_replacement_spec(spec, confirmed_429, verified_facts=["line 10 checked"])
    assert ok2 is True and repl2 is not None
    assert repl2.replaces_run_id == "devin-9"
    assert len(repl2.context) <= 1200
    assert "replaces=devin-9" in repl2.context
