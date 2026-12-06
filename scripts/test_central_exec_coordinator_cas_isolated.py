from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.central_exec_coordinator as coord


def _args(**overrides):
    base = {
        "worker": "worker-a",
        "pid": os.getpid(),
        "run_id": None,
        "task_id": "task-cas-01",
        "path": ["main/java/com/example/DemoCasTarget.java"],
        "ttl_sec": 300,
        "base_commit": "10c49d72fd2f97d4b49db69bac68a1a276ace27d",
        "symbols": None,
        "domains": None,
        "goal": "isolated cas test",
        "claim_gen": None,
        "claim_acquired_at": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_cas_generation_increments_and_fences_stale_bind_and_release(tmp_path: Path):
    store = coord.Store(tmp_path / "coord-store")

    # 1. Initial claim -> generation == 1
    body1, code1 = coord.cmd_claim_edit(store, _args())
    assert code1 == 0
    assert body1["status"] == "claimed"
    claim1 = body1["claim"]
    assert claim1["generation"] == 1
    acq1 = claim1["acquiredAt"]

    # 2. Overlapping claim from foreign worker -> conflict (exit 7)
    conflict_body, conflict_code = coord.cmd_claim_edit(
        store, _args(worker="worker-b", task_id="task-cas-02")
    )
    assert conflict_code == 7
    assert conflict_body["reason"] == "source-target-overlap"

    # 3. Same worker re-claims / extends scope -> generation increments to 2
    body2, code2 = coord.cmd_claim_edit(
        store,
        _args(path=["main/java/com/example/DemoCasTarget.java", "main/java/com/example/SecondTarget.java"]),
    )
    assert code2 == 0
    claim2 = body2["claim"]
    assert claim2["generation"] == 2

    # 4. Stale generation=1 bind-edit-run MUST be rejected via CAS (exit 3)
    stale_bind, stale_bind_code = coord.cmd_bind_edit_run(
        store,
        _args(
            run_id="run-20261205-stale",
            claim_gen=1,
            claim_acquired_at=acq1,
            path=["main/java/com/example/DemoCasTarget.java", "main/java/com/example/SecondTarget.java"],
        ),
    )
    assert stale_bind_code == 3
    assert stale_bind["reason"] == "claim-generation-mismatch"

    # 5. Current generation=2 bind-edit-run succeeds without bumping generation
    ok_bind, ok_bind_code = coord.cmd_bind_edit_run(
        store,
        _args(
            run_id="run-20261205-valid",
            claim_gen=2,
            claim_acquired_at=claim2["acquiredAt"],
            path=["main/java/com/example/DemoCasTarget.java", "main/java/com/example/SecondTarget.java"],
        ),
    )
    assert ok_bind_code == 0
    assert ok_bind["status"] == "bound"
    assert ok_bind["claim"]["runId"] == "run-20261205-valid"
    assert ok_bind["claim"]["generation"] == 2

    # 6. Conflicting second runId bind on same claim -> conflict (exit 7)
    dup_bind, dup_bind_code = coord.cmd_bind_edit_run(
        store,
        _args(
            run_id="run-20261205-other",
            claim_gen=2,
            claim_acquired_at=claim2["acquiredAt"],
            path=["main/java/com/example/DemoCasTarget.java", "main/java/com/example/SecondTarget.java"],
        ),
    )
    assert dup_bind_code == 7
    assert dup_bind["reason"] == "claim-run-id-already-bound"

    # 7. Stale generation=1 release MUST be denied so late writers never strip live claims
    stale_rel, stale_rel_code = coord.cmd_release_edit(
        store, _args(claim_gen=1, path=None)
    )
    assert stale_rel_code == 3
    assert stale_rel["reason"] == "claim-generation-mismatch"

    # 8. Valid generation=2 + matching run_id release succeeds cleanly
    ok_rel, ok_rel_code = coord.cmd_release_edit(
        store,
        _args(claim_gen=2, run_id="run-20261205-valid", path=None),
    )
    assert ok_rel_code == 0
    assert ok_rel["status"] == "released"
    assert store.load()["claims"] == []


def test_reap_stale_preserves_live_pid_past_ttl_and_reaps_unbound_expired(tmp_path: Path):
    store = coord.Store(tmp_path / "coord-store-ttl")
    now = coord.utc_now()

    # Claim 1: bound to current live PID, artificially expired TTL -> MUST stay fenced (not reaped!)
    body_live, code_live = coord.cmd_claim_edit(
        store, _args(worker="worker-live", ttl_sec=10, path=["main/java/com/example/LiveOwned.java"])
    )
    assert code_live == 0

    # Claim 2: unbound (pid=None), expired TTL -> MUST be reaped on future timestamp
    body_unbound, code_unbound = coord.cmd_claim_edit(
        store, _args(worker="worker-unbound", pid=None, ttl_sec=10, path=["main/java/com/example/UnboundExpired.java"])
    )
    assert code_unbound == 0

    doc = store.load()
    reaped = coord.reap_stale(doc, now + timedelta(seconds=60))
    assert reaped["claimsReaped"] == 1
    remaining_workers = [c["worker"] for c in doc["claims"]]
    assert remaining_workers == ["worker-live"]
