#!/usr/bin/env python3
"""Unit & integration tests for scripts/orch/commander_state.py & shared_vision_commanders.py v2 protocol."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys
import threading

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
for path in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from scripts.orch import commander_state as cs  # noqa: E402
import shared_vision_commanders as svc  # noqa: E402


def test_sqlite_rollback_journal_mode_is_delete_and_extra(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    conn = cs.connect_protocol_db(store_dir)
    try:
        jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        sm = conn.execute("PRAGMA synchronous;").fetchone()[0]
        assert str(jm).lower() == "delete"
        assert int(sm) in (2, 3)  # EXTRA=3 (or FULL=2 depending on sqlite build)
    finally:
        conn.close()


def test_80_candidate_pool_decoupled_from_execution_cap_and_subagent_root_charge(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    slots = ("agy-01", "codex-01", "codex-02", "codex-03")
    # Fill 20 candidates per commander = 80 global candidates without exhausting live execution!
    for s_idx, slot in enumerate(slots):
        for i in range(20):
            tid = f"{slot}-t{i}"
            # Put every 10th task as a subagent under the first task of that slot -> charges SAME root commander!
            parent = f"{slot}-t0" if i == 19 else ""
            res = cs.emit_v2_signal(
                store_dir, kind="REQUEST", sender=slot if not parent else "subagent-worker",
                task_id=tid, parent_task_id=parent, goal=f"Work {tid}",
                provider={"requested": "devin", "selected": "devin"},
                model={"requested": "swe-2-1-max", "selected": "swe-2-1-max"},
                constraints={"allowModelSwitch": False, "allowedProviders": ["devin", "sol"]},
            )
            assert res["ok"] is True
            assert res["rootCommander"] == slot
        assert res["candidates"]["perRoot"][slot] == 20
        # 21st candidate on the same slot fails
        with pytest.raises(cs.ProtocolError, match="commander-candidate-limit-exceeded"):
            cs.emit_v2_signal(
                store_dir, kind="REQUEST", sender=slot, task_id=f"{slot}-overflow",
                goal="Overflow", provider={"requested": "devin"},
            )
    snap = cs.get_symmetric_protocol_status(store_dir)
    assert snap["candidates"]["totalOpen"] == 80
    assert snap["activeExecutions"] == 0

    # Execution cap=2 permits ONLY 2 active RESERVED/RUNNING runs at once despite 80 candidates queued!
    r1 = cs.emit_v2_signal(store_dir, kind="RESERVED", sender="agy-01", task_id="agy-01-t0", live_execution_cap=2)
    r2 = cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="codex-01-t0", live_execution_cap=2)
    assert r1["ok"] and r2["ok"]
    with pytest.raises(cs.ProtocolError, match="execution-headroom-exhausted"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-02", task_id="codex-02-t0", live_execution_cap=2)


def test_idempotency_dag_cycle_pinned_model_throttled_handoff_and_independent_verify(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    # 1. DAG cycle prevention
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-a", goal="A")
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-b", goal="B", deps=["t-a"])
    with pytest.raises(cs.ProtocolError, match="dependency-cycle-detected"):
        cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-a", deps=["t-b"])

    # 2. Idempotent replay vs payload mismatch
    r_first = cs.emit_v2_signal(
        store_dir, kind="RESERVED", sender="codex-01", task_id="t-a", idempotency_key="idem-a-1",
        provider={"requested": "devin", "selected": "devin"},
        model={"requested": "swe-2-1-max", "selected": "swe-2-1-max"},
        constraints={"allowModelSwitch": False, "allowedProviders": ["devin"]},
        live_execution_cap=5,
    )
    assert r_first["idempotentReplay"] is False
    r_replay = cs.emit_v2_signal(
        store_dir, kind="RESERVED", sender="codex-01", task_id="t-a", idempotency_key="idem-a-1",
        provider={"requested": "devin", "selected": "devin"},
        model={"requested": "swe-2-1-max", "selected": "swe-2-1-max"},
        constraints={"allowModelSwitch": False, "allowedProviders": ["devin"]},
        live_execution_cap=5,
    )
    assert r_replay["idempotentReplay"] is True and r_replay["seq"] == r_first["seq"]
    with pytest.raises(cs.ProtocolError, match="idempotency-payload-mismatch"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-a", idempotency_key="idem-a-1", reason="different")

    # 3. Pinned model/provider cannot silently substitute
    with pytest.raises(cs.ProtocolError, match="pinned-model-switch-forbidden"):
        cs.emit_v2_signal(
            store_dir, kind="RUNNING", sender="codex-01", task_id="t-a",
            model={"selected": "swe-2-flash-max"},
        )

    # 4. THROTTLED cooldown blocks premature retry on 429
    cs.emit_v2_signal(
        store_dir, kind="THROTTLED", sender="codex-01", task_id="t-a",
        rate_limit={"httpStatus": 429, "scope": "account", "retryAfterSec": 600},
        reason="rate_limited",
    )
    with pytest.raises(cs.ProtocolError, match="rate-limit-cooldown-active"):
        cs.emit_v2_signal(store_dir, kind="RUNNING", sender="codex-01", task_id="t-a")

    # 5. HANDOFF -> wrong target ACK fails -> matching ACK transfers ownership + epoch -> self-ACCEPTED fails -> independent VERIFIED -> ACCEPTED releases candidate!
    h = cs.emit_v2_signal(store_dir, kind="HANDOFF", sender="codex-01", target="agy-01", task_id="t-a", reason="rebalance")
    with pytest.raises(cs.ProtocolError, match="ack-target-mismatch"):
        cs.emit_v2_signal(store_dir, kind="ACK", sender="codex-02", target="codex-01", task_id="t-a", reply_to=h["signal"])
    ack = cs.emit_v2_signal(store_dir, kind="ACK", sender="agy-01", target="codex-01", task_id="t-a", reply_to=h["signal"])
    assert ack["owner"] == "agy-01" and ack["ownershipEpoch"] == 2
    assert ack["candidates"]["perRoot"]["agy-01"] == 1
    assert ack["candidates"]["perRoot"]["codex-01"] == 1  # t-b remains on codex-01, t-a moved to agy-01

    cs.emit_v2_signal(store_dir, kind="COMPLETED", sender="agy-01", task_id="t-a")
    with pytest.raises(cs.ProtocolError, match="independent-verification-required"):
        cs.emit_v2_signal(store_dir, kind="ACCEPTED", sender="agy-01", task_id="t-a")
    # Inline verification_evidence cannot bypass VERIFIED row, nor can owner self-verify!
    cs.emit_v2_signal(store_dir, kind="VERIFIED", sender="agy-01", task_id="t-a", verification_evidence={"exitCode": 0, "receipt": "self-r1"})
    with pytest.raises(cs.ProtocolError, match="verifier-must-be-independent"):
        cs.emit_v2_signal(store_dir, kind="ACCEPTED", sender="agy-01", task_id="t-a")

    cs.emit_v2_signal(store_dir, kind="VERIFIED", sender="sol", task_id="t-a", verification_evidence={"exitCode": 0, "receipt": "sol-r1"})
    acc = cs.emit_v2_signal(store_dir, kind="ACCEPTED", sender="agy-01", task_id="t-a")
    assert acc["candidates"]["perRoot"]["agy-01"] == 0

    # 6. Direct RUNNING skips REQUEST cannot bypass execution cap, nor can allowModelSwitch flip True
    with pytest.raises(cs.ProtocolError, match="execution-headroom-exhausted"):
        cs.emit_v2_signal(store_dir, kind="RUNNING", sender="codex-01", task_id="t-b", live_execution_cap=0)
    cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="codex-03", task_id="t-mono2",
        model={"requested": "swe-2-1-max"}, constraints={"allowModelSwitch": False},
    )
    with pytest.raises(cs.ProtocolError, match="pinned-model-switch-forbidden"):
        cs.emit_v2_signal(
            store_dir, kind="REQUEST", sender="codex-03", task_id="t-mono2",
            constraints={"allowModelSwitch": True},
        )
    # Valid reconciliation clears UNKNOWN cleanly with evidence; invalid cross-task ACK blocked
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-02", task_id="t-x1")
    hx = cs.emit_v2_signal(store_dir, kind="HANDOFF", sender="codex-02", target="agy-01", task_id="t-x1")
    with pytest.raises(cs.ProtocolError, match="ack-target-mismatch"):
        cs.emit_v2_signal(store_dir, kind="ACK", sender="agy-01", target="codex-02", task_id="t-mono2", reply_to=hx["signal"])


@pytest.mark.parametrize("kind", ("RESERVED", "RUNNING", "THROTTLED", "UNKNOWN",
                                  "COMPLETED", "FAILED", "CANCELLED"))
@pytest.mark.parametrize("field", ("nativeRunId", "nativeSessionId"))
def test_execution_identity_cannot_be_rebound(tmp_path: Path, kind: str, field: str) -> None:
    store = tmp_path / "commanders"
    task = {"store_dir": store, "sender": "codex-01", "task_id": "relay",
            "provider": {"requested": "sol", "selected": "sol"}}
    cs.emit_v2_signal(kind="RESERVED", **task)
    running = {
        "kind": "RUNNING", "idempotency_key": "first-observation",
        "binding": {"nativeRunId": "run-a", "nativeSessionId": "session-a"},
    }
    first = cs.emit_v2_signal(**task, **running)

    def snapshot():
        conn = cs.connect_protocol_db(store)
        try:
            return (
                tuple(conn.execute("SELECT * FROM execution_runs").fetchone()),
                conn.execute("SELECT value FROM meta WHERE key = 'revision'").fetchone()[0],
                conn.execute("SELECT count(*) FROM signals").fetchone()[0],
                conn.execute("SELECT count(*) FROM idempotency_receipts").fetchone()[0],
            )
        finally:
            conn.close()

    before = snapshot()
    with pytest.raises(cs.ProtocolError, match="execution-identity-conflict"):
        cs.emit_v2_signal(**task, kind=kind, idempotency_key="second-observation",
                          binding={field: "conflicting-id"})
    assert snapshot() == before

    cs.emit_v2_signal(**task, kind="COMPLETED", idempotency_key="complete-without-new-id")
    replay = cs.emit_v2_signal(**task, **running)
    assert replay["idempotentReplay"] and replay["seq"] == first["seq"]
    cs.emit_v2_signal(**task, kind="RESERVED", attempt=2,
                      binding={"nativeRunId": "run-b", "nativeSessionId": "session-b"})
    conn = cs.connect_protocol_db(store)
    try:
        rows = conn.execute(
            "SELECT state, native_run_id, native_session_id FROM execution_runs ORDER BY attempt"
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            ("COMPLETED", "run-a", "session-a"),
            ("RESERVED", "run-b", "session-b"),
        ]
    finally:
        conn.close()


def test_post_boot_unknown_fence_and_named_pipe_wakeup_with_cursor_recovery(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-boot", goal="Survive reboot")
    cs.emit_v2_signal(
        store_dir, kind="RESERVED", sender="codex-01", task_id="t-boot",
        binding={"bootId": "boot-old", "nativeRunId": "devin-run-123", "pid": 99999},
        live_execution_cap=4,
    )
    cs.emit_v2_signal(store_dir, kind="RUNNING", sender="codex-01", task_id="t-boot", binding={"bootId": "boot-old"})

    rec = cs.reconcile_boot_orphans(store_dir, "boot-new")
    assert len(rec["transitionedToUnknown"]) == 1
    # Subsequent RESERVED attempt must block because UNKNOWN attempt has not been reconciled!
    with pytest.raises(cs.ProtocolError, match="unknown-state-must-reconcile-first"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-boot", attempt=2, live_execution_cap=4)
    # Blind FAILED without reconciliation evidence must ALSO fail!
    with pytest.raises(cs.ProtocolError, match="unknown-reconciliation-evidence-required"):
        cs.emit_v2_signal(store_dir, kind="FAILED", sender="codex-01", task_id="t-boot", attempt=1, reason="blind_clear")

    # Non-blocking fail-soft when no pipe listener exists
    no_listener = cs.notify_slot_pipe(store_dir, "agy-01", revision=rec["revision"], seq=3)
    assert no_listener["sent"] is False

    # When Win32 Named Pipe listener IS active, hint arrives without dropping durable cursor catch-up
    if os.name == "nt":
        listener = cs.PipeWakeupListener(store_dir, "agy-01")
        received: list[dict] = []
        t = threading.Thread(target=lambda: received.append(listener.accept_one() or {}), daemon=True)
        t.start()
        try:
            sig = cs.emit_v2_signal(
                store_dir, kind="HANDOFF", sender="codex-01", target="agy-01",
                task_id="t-boot", reason="boot_recovery", notify_pipe=True,
            )
            t.join(timeout=2.0)
            assert sig["pipeWakeup"]["sent"] is True
            assert received and received[0]["seq"] == sig["seq"]
        finally:
            listener.close()


def test_revision_fenced_views_never_regress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    parent = tmp_path / "auto"
    views_dir = parent / "abandonware-agent-coordination"
    parent.mkdir(parents=True)
    monkeypatch.setattr(svc, "WINDOWS_VIEWS", views_dir)
    store_dir = tmp_path / "sv" / "commanders"
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="agy-01", task_id="t-view", goal="Render view")
    cs.emit_v2_signal(store_dir, kind="HEARTBEAT", sender="agy-01", task_id="t-view")
    proto = cs.get_symmetric_protocol_status(store_dir)
    dummy_view = {"revision": 10, "asOfUtc": proto["asOfUtc"], "sessions": {}, "tasks": {}, "signals": []}
    assert svc.publish_views(views_dir, dummy_view, proto_status=proto) == "published"
    assert "Total | 10 / 120" in (views_dir / "AGENT_COORDINATION.txt").read_text(encoding="utf-8")
    assert (views_dir / "ORCHESTRATION_OVERVIEW.md").is_file()
    # Older revision must NOT overwrite newer view
    assert svc.publish_views(views_dir, {"revision": 1, "asOfUtc": proto["asOfUtc"], "sessions": {}, "tasks": {}, "signals": []}) == "skipped-stale-revision"


def test_sol2_remediation_heartbeat_empty_verified_allowlist_and_cross_attempt_unknown(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    # 1. HEARTBEAT must NOT create an extra active execution run
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-hb1")
    cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-hb1", binding={"bootId": "boot-same"}, live_execution_cap=1)
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-02", task_id="t-hb2")
    cs.emit_v2_signal(store_dir, kind="HEARTBEAT", sender="codex-02", task_id="t-hb2")
    assert cs.get_symmetric_protocol_status(store_dir)["activeExecutions"] == 1
    # Follow-up RUNNING without bootId preserves RESERVED boot_id ('boot-same') cleanly -> zero false orphan on same boot
    cs.emit_v2_signal(store_dir, kind="RUNNING", sender="codex-01", task_id="t-hb1")
    same_boot_rec = cs.reconcile_boot_orphans(store_dir, "boot-same")
    assert same_boot_rec["transitionedToUnknown"] == []

    # 2. Empty VERIFIED cannot inherit owner's prior draft evidence
    cs.emit_v2_signal(store_dir, kind="COMPLETED", sender="codex-01", task_id="t-hb1", verification_evidence={"draft": "owner"})
    with pytest.raises(cs.ProtocolError, match="verification-evidence-required"):
        cs.emit_v2_signal(store_dir, kind="VERIFIED", sender="sol", task_id="t-hb1", verification_evidence={})

    # 3. Empty allowedProviders & omitted CLI --allow-model-switch never erase/break pinned constraints
    cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="agy-01", task_id="t-allow",
        provider={"requested": "devin"}, model={"requested": "swe-2-1-max"},
        constraints={"allowModelSwitch": False, "allowedProviders": ["devin", "sol"]},
    )
    cs.emit_v2_signal(
        store_dir, kind="HEARTBEAT", sender="agy-01", task_id="t-allow",
        constraints={"allowedProviders": []},
    )
    assert cs.get_symmetric_protocol_status(store_dir)["tasks"]["t-allow"]["constraints"]["allowedProviders"] == ["devin", "sol"]
    with pytest.raises(cs.ProtocolError, match="disallowed-provider-substitution"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="agy-01", task_id="t-allow", provider={"selected": "grok"}, live_execution_cap=5)

    # 4. Cross-attempt FAILED (attempt 2) cannot clear attempt 1 UNKNOWN without reconciliation evidence
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-u1")
    cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-u1", binding={"bootId": "boot-same"}, live_execution_cap=5)
    cs.emit_v2_signal(store_dir, kind="RUNNING", sender="codex-01", task_id="t-u1")
    boot_rec = cs.reconcile_boot_orphans(store_dir, "boot-next")
    assert any(item["taskId"] == "t-u1" for item in boot_rec["transitionedToUnknown"])
    with pytest.raises(cs.ProtocolError, match="unknown-reconciliation-evidence-required"):
        cs.emit_v2_signal(store_dir, kind="FAILED", sender="codex-01", task_id="t-u1", attempt=2, reason="skip_attempt_1")
    # With proper evidence, reconciling attempt 1 clears UNKNOWN so attempt 2 RESERVED is unblocked cleanly
    cs.emit_v2_signal(
        store_dir, kind="FAILED", sender="codex-01", task_id="t-u1", attempt=1,
        reason="remote_confirmed_failed", verification_evidence={"evidenceRef": "remote-rec-1"},
    )
    assert cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-u1", attempt=2, live_execution_cap=5)["ok"] is True


def test_six_commanders_ultra_28_non_double_count_and_taskkey_dedupe(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders_3x3"
    snap0 = cs.get_symmetric_protocol_status(store_dir)
    assert set(snap0["commanders"].keys()) == {"agy-01", "agy-02", "agy-03", "codex-01", "codex-02", "codex-03"}
    assert snap0["candidates"]["globalLimit"] == 120
    assert snap0["ultraPool"]["unitCap"] == 28
    assert snap0["ultraPool"]["doubleCountPrevented"] is True

    # Cross-commander taskKey deduplication blocks duplicate dispatch across agy-02 and codex-01
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="agy-02", task_id="agy-b-t1",
                      goal="Fix port guard", binding={"taskKey": "logical-port-guard-01"})
    with pytest.raises(cs.ProtocolError, match="duplicate-task-key:agy-02"):
        cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="codex-t1",
                          goal="Duplicate port guard", binding={"taskKey": "logical-port-guard-01"})

    # Parent + child subagent without separate parent native_run_id do NOT double-charge Ultra 28 pool
    cs.emit_v2_signal(store_dir, kind="RESERVED", sender="agy-02", task_id="agy-b-t1",
                      provider={"selected": "sol"}, live_execution_cap=10)
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="subagent-w", task_id="agy-b-child1",
                      parent_task_id="agy-b-t1", goal="Child check")
    cs.emit_v2_signal(store_dir, kind="RESERVED", sender="agy-02", task_id="agy-b-child1",
                      parent_task_id="agy-b-t1", provider={"selected": "sol"},
                      binding={"nativeRunId": "sol-run-01"}, live_execution_cap=10)
    snap1 = cs.get_symmetric_protocol_status(store_dir)
    assert snap1["ultraPool"]["activeSubagentExecutions"] == 1

