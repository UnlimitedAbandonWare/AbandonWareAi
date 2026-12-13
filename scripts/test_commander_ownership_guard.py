"""Offline unit tests for scripts/commander_ownership_guard.py."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
import commander_ownership_guard as guard  # noqa: E402


def test_cross_commander_edit_overlap_and_duplicate_work_blocked(tmp_path):
    store_dir = tmp_path / "coord"
    r1 = guard.begin_commander_run(
        work_identity="wid-1", run_id="agy-1", commander="antigravity",
        provider="grok", access="edit", allowed_paths=["scripts/foo.py"], store_dir=store_dir,
    )
    assert r1["ok"] is True

    # Duplicate workIdentity from Codex blocked
    dup = guard.begin_commander_run(
        work_identity="wid-1", run_id="codex-1", commander="codex",
        provider="grok", access="edit", allowed_paths=["scripts/bar.py"], store_dir=store_dir,
    )
    assert dup["ok"] is False and dup["errorClass"] == ErrorClass.DUPLICATE_IN_FLIGHT.value

    # Different workIdentity but overlapping path from Codex blocked
    ov = guard.begin_commander_run(
        work_identity="wid-2", run_id="codex-2", commander="codex",
        provider="grok", access="edit", allowed_paths=["scripts/foo.py"], store_dir=store_dir,
    )
    assert ov["ok"] is False and ov["errorClass"] == ErrorClass.SCOPE_CONFLICT.value

    # Remote unknown stays blocking until reconciled — even if replaces_run_id is supplied!
    guard.finish_commander_run(run_id="agy-1", state="REMOTE_STATE_UNKNOWN", store_dir=store_dir)
    ov2 = guard.begin_commander_run(
        work_identity="wid-1", run_id="codex-3", commander="codex",
        provider="grok", access="edit", allowed_paths=["scripts/foo.py"],
        replaces_run_id="agy-1", store_dir=store_dir,
    )
    assert ov2["ok"] is False and ov2["reason"] == "replacement_requires_reconciled_predecessor"

    # After reconciliation to FAILED, replacement is permitted (with canonical slot names & RESERVED->RUNNING)
    guard.reconcile_commander_run(run_id="agy-1", confirmed_terminal_state="FAILED", store_dir=store_dir)
    ok_after = guard.begin_commander_run(
        work_identity="wid-1", run_id="codex-4", commander="codex-02",
        provider="grok", access="edit", allowed_paths=["scripts/foo.py"],
        replaces_run_id="agy-1", initial_state="RESERVED", store_dir=store_dir,
    )
    assert ok_after["ok"] is True and ok_after["state"] == "RESERVED"
    promoted = guard.mark_commander_run_running(run_id="codex-4", store_dir=store_dir)
    assert promoted["ok"] is True and promoted["state"] == "RUNNING"


def test_coordinator_claim_blocks_commander_run(tmp_path):
    store_dir = tmp_path / "coord"
    s = coord.Store(store_dir)
    with s.mutex():
        doc = s.load()
        doc["claims"].append({
            "id": "ce-ext", "worker": "ext", "paths": ["scripts/shared.py"],
            "generation": 1, "expiresAt": "2099-01-01T00:00:00+00:00",
        })
        s.save(doc)
    res = guard.begin_commander_run(
        work_identity="wid-ext", run_id="agy-ext", commander="antigravity",
        provider="grok", access="edit", allowed_paths=["scripts/shared.py"], store_dir=store_dir,
    )
    assert res["ok"] is False and res["reason"] == "coordinator_claim_overlap"


def test_corrupt_ledger_fails_closed(tmp_path):
    store_dir = tmp_path / "coord"
    store_dir.mkdir(parents=True)
    (store_dir / "commander-runs.json").write_text("{corrupt", encoding="utf-8")
    res = guard.begin_commander_run(
        work_identity="wid-corrupt", run_id="agy-corrupt", commander="antigravity",
        provider="grok", access="read-only", store_dir=store_dir,
    )
    assert res["ok"] is False and res["reason"] == "ledger_unreadable"
    fin = guard.finish_commander_run(run_id="agy-corrupt", state="FAILED", store_dir=store_dir)
    assert fin["ok"] is False and fin["reason"] == "ledger_unreadable"

    (store_dir / "commander-runs.json").write_text('{"runs":{"fixture":null}}', encoding="utf-8")
    bad_row = guard.begin_commander_run(
        work_identity="wid-badrow", run_id="agy-badrow", commander="antigravity",
        provider="grok", access="read-only", store_dir=store_dir,
    )
    assert bad_row["ok"] is False and bad_row["reason"] == "ledger_unreadable"
