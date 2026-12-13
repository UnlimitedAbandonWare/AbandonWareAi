#!/usr/bin/env python3
"""Unified verification harness for Grok CLI subagent & next-gen multi-agent orchestration.

Runs offline regression suites plus optional --live verification checks (Antigravity->Grok,
Codex->Grok, bounded edit with coordinator claim, conditional Devin slot-shortage fallback,
standard Free routing after the trial cutoff, error recovery, and cross-commander conflict prevention),
persisting a redacted receipt to data/agent-handoff/grok-subagent-orch/verification-receipt.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_subagent_bridge as agy_bridge  # noqa: E402
from cli_subagent_interface import ErrorClass, SubagentRunReceipt, SubagentTaskSpec  # noqa: E402
import commander_ownership_guard as guard  # noqa: E402
from devin_free_model_policy import exact_free_model  # noqa: E402
import grok_provider_adapter as gpa  # noqa: E402
import subagent_fallback_state as fb_state  # noqa: E402
import subagent_router as router  # noqa: E402

RECEIPT_PATH = REPO_ROOT / "data" / "agent-handoff" / "grok-subagent-orch" / "verification-receipt.json"
SMOKE_TARGET = "data/agent-handoff/grok-subagent-orch/smoke_edit_target.md"

PYTEST_SUITES = [
    "scripts/test_cli_subagent_interface.py",
    "scripts/test_grok_cli_policy.py",
    "scripts/test_grok_subagent_receipt.py",
    "scripts/test_grok_provider_adapter.py",
    "scripts/test_subagent_router.py",
    "scripts/test_subagent_fallback_state.py",
    "scripts/test_commander_ownership_guard.py",
    "scripts/test_agy_subagent_bridge.py",
    "scripts/test_codex_grok_subagent.py",
    "scripts/test_devin_orch_router_grok.py",
    "scripts/test_devin_orch_router_junie.py",
    "scripts/test_devin_free_model_policy.py",
    "scripts/test_devin_free_model_policy_elastic.py",
    "scripts/test_grok_concurrency_and_conflicts.py",
    "scripts/test_subagent_handoff_resilience.py",
    "scripts/test_agy_fleet_mcp.py",
    "scripts/test_devin_fleet_orchestrate.py",
    "scripts/test_junie_provider_adapter.py",
    "scripts/test_grok_scoped_exec.py",
]


def run_offline_checks(root: Path = REPO_ROOT) -> dict[str, Any]:
    existing = [s for s in PYTEST_SUITES if (root / s).is_file()]
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", *existing, "-q"],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    doc_proc = subprocess.run(
        [sys.executable, "-B", "scripts/doc_tier_check.py"],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    post = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    free_cat = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Free"}]}]}
    paid_cat = {"families": [{"family_uid": "swe-2-1", "variants": [{"model_uid": "swe-2-1-max", "cost_tier": "Paid"}]}]}
    def check_fixture(*, now, catalog):
        assert now == post
        return {"ok": exact_free_model(catalog, "swe-2-1-max"), "paidFallbackBlocked": True}

    el_free = router.evaluate_devin_elastic_status(now=post, catalog=free_cat, swe21_check_fn=check_fixture)
    el_paid = router.evaluate_devin_elastic_status(now=post, catalog=paid_cat, swe21_check_fn=check_fixture)

    # Error recovery state machine check
    rec_401 = fb_state.decide_recovery_transition(SubagentRunReceipt(ok=False, provider="grok", run_id="e1", error_class=ErrorClass.AUTH_ERROR, http_status=401, exit_confirmed=True))
    rec_429 = fb_state.decide_recovery_transition(SubagentRunReceipt(ok=False, provider="devin", run_id="e2", error_class=ErrorClass.RATE_LIMIT, http_status=429, exit_confirmed=True))
    rec_to = fb_state.decide_recovery_transition(SubagentRunReceipt(ok=False, provider="grok", run_id="e3", error_class=ErrorClass.LOCAL_WAIT_TIMEOUT, exit_confirmed=True))
    rec_unk = fb_state.decide_recovery_transition(SubagentRunReceipt(ok=False, provider="devin", run_id="e4", error_class=ErrorClass.REMOTE_STATE_UNKNOWN, exit_confirmed=False))

    return {
        "ok": proc.returncode == 0 and doc_proc.returncode == 0 and el_free["ok"] is True and el_paid["ok"] is False,
        "pytestExit": proc.returncode,
        "pytestSuites": len(existing),
        "pytestSummary": (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else "",
        "docTierExit": doc_proc.returncode,
        "elasticPostDec9FreeOk": el_free["ok"],
        "elasticPostDec9PaidBlocked": (not el_paid["ok"]) and el_paid.get("paidFallbackBlocked") is True,
        "errorTaxonomy": {
            "auth401Retry": rec_401["retrySameProvider"],
            "rate429Cooldown": bool(rec_429["cooldownUntilUtc"]),
            "localTimeoutHandoff": rec_to["fallbackEligible"],
            "remoteUnknownReconcileFirst": rec_unk["reconcileFirst"],
        },
    }


def run_live_checks(root: Path = REPO_ROOT) -> dict[str, Any]:
    results: dict[str, Any] = {}

    # 1. Antigravity -> Grok CLI read-only
    agy_ro = agy_bridge.agy_run_subagent(
        goal="Read configs/agent-roles.yaml and state the boolean values of grok_takeover and grok_subagent_enabled in one line.",
        provider="grok",
        access="read-only",
        max_turns=6,
        timeout_sec=120,
        root=root,
    )
    results["antigravityToGrokReadOnly"] = {
        "ok": bool(agy_ro.get("ok")) and bool(agy_ro.get("readOnlyVerified")),
        "runId": agy_ro.get("runId"),
        "sessionId": agy_ro.get("sessionId"),
        "exit": agy_ro.get("exit"),
        "readOnlyVerified": agy_ro.get("readOnlyVerified"),
        "summary": (agy_ro.get("summary") or "")[:240],
    }

    # 2. Bounded edit via Grok CLI + preimage/postimage + coordinator release
    smoke_file = root / SMOKE_TARGET
    smoke_file.parent.mkdir(parents=True, exist_ok=True)
    smoke_file.write_text("# Grok Subagent Edit Smoke Target\n", encoding="utf-8")
    edit_res = gpa.run_task(
        task=f"Append exactly one line 'GROK_SUBAGENT_EDIT_VERIFIED' to {SMOKE_TARGET} and make no other changes.",
        project=root,
        access="edit",
        allowed_paths=[SMOKE_TARGET],
        commander="antigravity",
        max_turns=8,
        timeout=120,
    )
    results["grokBoundedEdit"] = {
        "ok": bool(edit_res.get("ok")) and len(edit_res.get("changedFiles") or []) == 1,
        "runId": edit_res.get("runId"),
        "sessionId": edit_res.get("sessionId"),
        "changedFiles": edit_res.get("changedFiles"),
        "exit": edit_res.get("exit"),
    }

    # 3. Live session persistence (--session-id -> --resume)
    sid = str(agy_ro.get("sessionId") or "")
    resume_res = None
    if sid:
        resume_res = gpa.run_task(
            task="Reply with ONLY the word RESUMED_OK and make no tool calls.",
            project=root,
            access="read-only",
            commander="antigravity",
            session_id=sid,
            resume=True,
            max_turns=4,
            timeout=90,
        )
    results["grokSessionResume"] = {
        "ok": bool(resume_res and resume_res.get("ok")),
        "sourceSessionId": sid,
        "resumedSessionId": (resume_res or {}).get("sessionId"),
        "exit": (resume_res or {}).get("exit"),
    }

    # 4. Devin slot-shortage conditional fallback -> real Grok CLI execution
    fb_ro = agy_bridge.agy_run_subagent(
        goal="Inspect scripts/cli_subagent_interface.py and return only the ErrorClass enum name for 429 rate limits.",
        provider="auto",
        access="read-only",
        max_turns=6,
        timeout_sec=120,
        devin_state={"elasticVerified": True, "freeOk": True, "saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"},
        root=root,
    )
    results["devinShortageFallbackToGrok"] = {
        "ok": bool(fb_ro.get("ok")) and fb_ro.get("provider") == "grok",
        "provider": fb_ro.get("provider"),
        "routeReason": fb_ro.get("routeReason"),
        "runId": fb_ro.get("runId"),
        "sessionId": fb_ro.get("sessionId"),
    }

    # 5. Live cross-commander conflict prevention (antigravity holds claim -> codex edit refused)
    spec = SubagentTaskSpec(goal="Conflict test", access="edit", allowed_paths=[SMOKE_TARGET], commander="antigravity")
    g_hold = guard.begin_commander_run(
        work_identity=spec.work_identity(),
        run_id="verify-hold-agy",
        commander="antigravity",
        provider="grok",
        access="edit",
        allowed_paths=[SMOKE_TARGET],
    )
    import codex_grok_subagent as cg  # noqa: E402
    codex_blocked = cg.codex_run_grok(
        goal="Attempt overlapping edit",
        access="edit",
        allowed_paths=[SMOKE_TARGET],
        root=root,
    )
    guard.finish_commander_run(run_id="verify-hold-agy", state="DONE", reason="conflict_test_released")
    results["crossCommanderConflictPrevention"] = {
        "ok": bool(g_hold.get("ok")) and (not codex_blocked.get("ok")) and codex_blocked.get("errorClass") == ErrorClass.SCOPE_CONFLICT.value,
        "codexBlockedReason": codex_blocked.get("reason"),
        "codexErrorClass": codex_blocked.get("errorClass"),
        "providerAttempts": codex_blocked.get("providerAttempts"),
    }

    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify Grok CLI subagent orchestration")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--out", default=str(RECEIPT_PATH))
    args = ap.parse_args(argv)
    if not args.offline and not args.live:
        args.offline = True

    doc: dict[str, Any] = {
        "schema": "awx.grok-subagent-verification.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "offline": run_offline_checks(REPO_ROOT),
    }
    if args.live:
        doc["live"] = run_live_checks(REPO_ROOT)
    doc["ok"] = bool(doc["offline"].get("ok")) and (
        True if not args.live else all(v.get("ok") for v in (doc.get("live") or {}).values())
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
