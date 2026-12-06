"""Generation-CAS contract tests for the central execution coordinator.

The protected coordinator is patched only after approval.  Set
COORD_MODULE_PATH to a patched temporary copy to run these as green contract
tests; without that override they are non-strict xfails against the protected
in-tree module and become XPASS once the proposal is applied.
"""
import importlib.util
import json
import os
import sys
from argparse import Namespace
from datetime import timedelta
from pathlib import Path

import pytest


def _load_coord():
    override = os.environ.get("COORD_MODULE_PATH")
    if override:
        path = Path(override).resolve()
        name = "central_exec_coordinator_generation_cas"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    import central_exec_coordinator as module
    return module


coord = _load_coord()

pytestmark = pytest.mark.xfail(
    os.environ.get("COORD_MODULE_PATH") is None,
    reason="generation CAS proposal is not applied to the protected in-tree module",
    strict=False,
)


@pytest.fixture(autouse=True)
def isolated_claim_inputs(monkeypatch):
    monkeypatch.setattr(coord, "_claim_preimages", lambda root, paths: {p: None for p in paths})
    monkeypatch.setattr(
        coord, "fleet_run_lookup",
        lambda *args, **kwargs: (lambda entry: None),
    )


def install_run_states(monkeypatch, states):
    monkeypatch.setattr(
        coord, "fleet_run_lookup",
        lambda *args, **kwargs: (
            lambda entry: states.get(entry.get("runId") or entry.get("run_id") or entry.get("worker"))
        ),
    )


def claim_args(worker, *, paths=None, pid=None, ttl_sec=300, run_id=None,
               task_id=None, claim_gen=None):
    return Namespace(
        worker=worker, path=list(paths or ["x/y.py"]), pid=pid,
        ttl_sec=ttl_sec, run_id=run_id, task_id=task_id,
        claim_gen=claim_gen, symbols=None, domains=None,
        base_commit=None, goal=None,
    )


def release_args(worker, **overrides):
    values = dict(worker=worker, path=None, pid=None, run_id=None,
                  task_id=None, claim_gen=None, claim_acquired_at=None)
    values.update(overrides)
    return Namespace(**values)


def enqueue_args(worker, **overrides):
    values = dict(worker=worker, path=["x/y.py"], note="", completed_edit=True,
                  claim_gen=None, claim_acquired_at=None, run_id=None,
                  task_id=None, expected_postimages="{}")
    values.update(overrides)
    return Namespace(**values)


def make_store(tmp_path):
    return coord.Store(tmp_path / "coord")


def test_reaped_preclaim_reacquires_monotonic_generation_and_stale_release_is_denied(tmp_path):
    store = make_store(tmp_path)
    first, first_code = coord.cmd_claim_edit(
        store, claim_args("w-cas", ttl_sec=0))
    assert first_code == 0
    assert first["claim"]["generation"] == 1

    second, second_code = coord.cmd_claim_edit(
        store, claim_args("w-cas", ttl_sec=300))
    assert second_code == 0
    assert second["claim"]["generation"] == 2

    stale, stale_code = coord.cmd_release_edit(
        store,
        release_args(
            "w-cas", claim_gen=1,
            claim_acquired_at=first["claim"]["acquiredAt"],
        ),
    )
    assert stale_code == 3
    assert stale["reason"] == "claim-generation-mismatch"
    state = store.load()
    assert len(state["claims"]) == 1
    assert state["claims"][0]["generation"] == 2
    assert state["claims"][0]["paths"] == ["x/y.py"]

    current, current_code = coord.cmd_release_edit(
        store, release_args("w-cas", claim_gen=2))
    assert current_code == 0
    assert current["released"] == ["x/y.py"]


def test_heartbeat_rebind_and_bind_cas_reject_stale_generation(tmp_path):
    store = make_store(tmp_path)
    first, code = coord.cmd_claim_edit(
        store, claim_args("w-heart", run_id="run-old"))
    assert code == 0
    acquired_at = first["claim"]["acquiredAt"]

    heartbeat, code = coord.cmd_claim_edit(
        store, claim_args("w-heart", run_id="run-old", claim_gen=1, ttl_sec=600))
    assert code == 0
    assert heartbeat["claim"]["generation"] == 1
    assert heartbeat["claim"]["acquiredAt"] == acquired_at

    rebind, code = coord.cmd_claim_edit(
        store, claim_args("w-heart", run_id="run-new", claim_gen=1))
    assert code == 0
    assert rebind["claim"]["generation"] == 2

    stale_heartbeat, stale_code = coord.cmd_claim_edit(
        store, claim_args("w-heart", run_id="run-old", claim_gen=1))
    assert stale_code == 3
    assert stale_heartbeat["reason"] == "claim-generation-mismatch"

    loose_release, loose_code = coord.cmd_release_edit(store, release_args("w-heart"))
    assert loose_code == 3
    assert loose_release["reason"] == "claim-generation-mismatch"

    stale_bind, bind_code = coord.cmd_enqueue_verify(
        store,
        enqueue_args(
            "w-heart", claim_gen=1, claim_acquired_at=acquired_at,
            run_id="run-old",
        ),
    )
    assert bind_code == 3
    assert stale_bind["reason"] == "claim-generation-mismatch"

    state = store.load()
    assert state["claims"][0]["generation"] == 2
    assert state["claims"][0]["runId"] == "run-new"
    assert state["verifyQueue"] == []

    current, current_code = coord.cmd_claim_edit(
        store, claim_args("w-heart", run_id="run-new", claim_gen=2, ttl_sec=600))
    assert current_code == 0
    assert current["claim"]["generation"] == 2


def test_active_run_evidence_blocks_rebind_instead_of_creating_older_writer(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    first, code = coord.cmd_claim_edit(
        store, claim_args("w-live", run_id="run-old"))
    assert code == 0
    install_run_states(monkeypatch, {"run-old": "RUNNING", "w-live": "RUNNING"})

    conflict, conflict_code = coord.cmd_claim_edit(
        store, claim_args("w-live", run_id="run-new", claim_gen=1))
    assert conflict_code == 7
    assert conflict["reason"] == "run-id-active-conflict"
    state = store.load()
    assert state["claims"][0]["generation"] == 1
    assert state["claims"][0]["runId"] == first["claim"]["runId"]


def test_resolve_verify_rejects_completion_ticket_from_stale_generation(tmp_path):
    store = make_store(tmp_path)
    first, code = coord.cmd_claim_edit(
        store, claim_args("w-resolve", run_id="run-old"))
    assert code == 0
    acquired_at = first["claim"]["acquiredAt"]
    stale_ticket = {
        "id": "vq-stale-generation", "worker": "w-resolve", "state": "pending",
        "paths": ["x/y.py"],
        "completion": {
            "claimGeneration": 1, "claimAcquiredAt": acquired_at,
            "runId": "run-old", "taskId": None,
        },
    }
    with store.mutex():
        doc = store.load()
        doc["verifyQueue"].append(stale_ticket)
        store.save(doc)

    rebind, code = coord.cmd_claim_edit(
        store, claim_args("w-resolve", run_id="run-new", claim_gen=1))
    assert code == 0
    assert rebind["claim"]["generation"] == 2

    args = Namespace(role="coordinator", worker=None, ticket=["vq-stale-generation"],
                     verdict="verified", cycle_id="")
    resolved, resolve_code = coord.cmd_resolve_verify(store, args)
    assert resolve_code == 3
    assert resolved["reason"] == "claim-generation-mismatch"
    assert store.load()["verifyQueue"][0]["state"] == "pending"

    current_ticket = dict(stale_ticket, id="vq-current-generation")
    current_ticket["completion"] = dict(
        stale_ticket["completion"], claimGeneration=2, runId="run-new",
        claimAcquiredAt=rebind["claim"]["acquiredAt"])
    with store.mutex():
        doc = store.load()
        doc["verifyQueue"].append(current_ticket)
        store.save(doc)
    args.ticket = ["vq-current-generation"]
    current, current_code = coord.cmd_resolve_verify(store, args)
    assert current_code == 0
    assert current["resolvedCount"] == 1


def test_active_pid_null_preclaim_survives_ttl_and_foreign_overlap_is_denied(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    first, code = coord.cmd_claim_edit(
        store, claim_args("w-old", ttl_sec=0))
    assert code == 0
    install_run_states(monkeypatch, {"w-old": "RUNNING"})

    foreign, foreign_code = coord.cmd_claim_edit(
        store, claim_args("w-new", ttl_sec=300))
    assert foreign_code == 7
    assert foreign["reason"] == "source-target-overlap"
    claims = store.load()["claims"]
    assert [claim["worker"] for claim in claims] == ["w-old"]
    assert claims[0]["generation"] == first["claim"]["generation"]


def test_local_wait_expiry_is_distinct_from_terminal_worker_evidence(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    store.dir.mkdir(parents=True)
    now = coord.utc_now()
    expired = (now - timedelta(seconds=1)).isoformat()

    def entry(worker, run_id=None):
        return {
            "id": f"ce-{worker}", "worker": worker, "pid": None,
            "runId": run_id, "paths": [f"x/{worker}.py"],
            "acquiredAt": (now - timedelta(seconds=10)).isoformat(),
            "expiresAt": expired,
        }

    states = {"run-terminal": "DONE", "run-active": "RUNNING"}
    install_run_states(monkeypatch, states)
    doc = {
        "schemaVersion": coord.SCHEMA,
        "claims": [
            entry("w-wait"),
            entry("w-terminal", "run-terminal"),
            entry("w-active", "run-active"),
        ],
        "verifyQueue": [], "portAuth": None,
    }
    store.state_path.write_text(json.dumps(doc), encoding="utf-8")

    report = coord.inspect_and_reap_stale(store, now=now)
    reaped = {row["worker"]: row for row in report["reaped"]}
    live = {row["worker"]: row for row in report["live"]}
    assert reaped["w-wait"]["reason"] == "ttl_expired"
    assert reaped["w-wait"]["expiryClass"] == "local-wait-expiry"
    assert reaped["w-wait"]["terminationEvidence"] == "none"
    assert reaped["w-terminal"]["reason"] == "terminal_run"
    assert reaped["w-terminal"]["expiryClass"] == "worker-termination"
    assert reaped["w-terminal"]["terminationEvidence"] == "terminal-run-receipt"
    assert live["w-active"]["reason"] == "active_run"


def test_preboot_pid_null_remote_preclaim_is_not_death_evidence():
    now = coord.utc_now()
    entry = {
        "worker": "w-remote", "pid": None,
        "acquiredAt": (now - timedelta(hours=1)).isoformat(),
        "expiresAt": (now + timedelta(seconds=300)).isoformat(),
    }
    assert coord._owner_live(entry, now, now) is True
