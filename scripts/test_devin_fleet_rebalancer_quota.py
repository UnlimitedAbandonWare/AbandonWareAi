import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

import devin_fleet_rebalancer as reb


@pytest.fixture
def scratch():
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory)


def test_replacement_context_carries_head_hashes_and_failed_hypotheses():
    source = "scripts/devin_fleet_rebalancer.py"
    base = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD"], cwd=reb.ROOT, text=True,
    ).strip()
    digest = hashlib.sha256((reb.ROOT / source).read_bytes()).hexdigest()
    patch_digest = "b" * 64
    spec = reb.build_replacement_spec(
        {"worker": "fix", "run_id": "old", "allowed_paths": [source],
         "failedHypotheses": ["Cache was stale"]},
        {"failedApproaches": ["Rerun the same command"]},
        {"reason": "Wrong assumption", "signals": ["identical_error_loop_3"]},
        packet={"changedFiles": [{"path": "fix.patch", "sha256": patch_digest}]},
        plan_worker={"nextCheck": "Run focused tests", "acceptance": ["Verify leases"]},
    )
    context = spec["context"]
    assert len(context) <= 1200
    assert context.count("replaces=old") == 1
    assert f"baseCommit={base}" in context
    assert f"{source} sha256={digest}" in context
    assert f"fix.patch sha256={patch_digest}" in context
    assert "DO-NOT-REPEAT:" in context and "Cache was stale" in context
    assert "Rerun the same command" in context
    assert "ACCEPTANCE:" not in context
    assert context.split("REMAINING:\n")[-1].splitlines() == [
        "- Verify leases", "- nextCheck=Run focused tests",
    ]
    assert spec["acceptance"] == spec["fullAcceptance"] == ["Verify leases", "Run focused tests"]
    assert spec["nextCheck"] == "Run focused tests"


def test_native_pass_does_not_close_an_unregistered_next_check(scratch):
    import devin_fleet_legacy_finalize as legacy
    import devin_fleet_orchestrate as fleet
    import devin_fleet_parallel_ext as parallel
    import devin_fleet_progress as progress

    direct = [f"Check {i}" for i in range(8)]
    full = direct + ["Verify final rendering"]
    worker = {"worker": "check", "run_id": "old", "access": "read-only"}
    spec = reb.build_replacement_spec(worker, {}, {}, plan_worker={
        "acceptance": direct, "nextCheck": full[-1],
    })
    assert spec["acceptance"] == direct and spec["omittedAcceptance"] == full[8:]
    assert reb._materialize_overflow_ref(spec, scratch)
    assert json.loads(Path(spec["fullAcceptanceRef"]).read_text("utf-8"))["fullAcceptance"] == full
    reb._apply_respawn_to_worker(worker, spec, {"run_id": "new", "state": "PENDING"}, None, "hot_loop")
    row = dict(run_id="new", state="DONE", terminal=True, returned=True, accepted=True, acceptanceStatus="PASS")
    receipt = dict(row, ok=True, result_json={"status": "DONE", "acceptance": [
        dict(check=c, result="PASS", evidence="fixture") for c in direct
    ]})
    assert progress.receipt_outcome(row, receipt, direct) == "PASS"
    assert progress.receipt_outcome(row, receipt, full) is None
    health = reb.evaluate_worker_health(worker, row, receipt_row=receipt)
    assert health["action"] == "RECONCILE_CONFLICT"
    assert not health["readyToRespawn"] and not health["retrySafe"]
    doc, by_id = {"workers": [worker]}, {"new": row}
    assert fleet._status_rows(doc, by_id)[0]["accepted"] is False
    assert parallel.status_delta([worker], by_id)["counts"]["accepted"] == 0
    rollup = parallel.evidence_rollup([worker], collect={"runs": [row], "allAccepted": True})
    assert not rollup["allAccepted"] and not rollup["workers"][0]["accepted"]
    assert reb.router.recommend_reallocation(doc, by_id)["actionCounts"] == {"RECONCILE_CONFLICT": 1}
    digest = reb.router.build_fleet_digest(doc, by_id=by_id)
    assert sum(group["accepted"] for group in digest["byModel"].values()) == 0
    edit = dict(worker, access="edit", accepted=True, allowed_paths=["main/java/Example.java"])
    assert not parallel.publish_runtime_completion_detail(edit, None, None)["ok"]
    assert legacy.release_terminal_workers({"workers": [edit]}, by_id, True, None, fleet) == ([], ["check"])
    legacy.release_terminal_workers(doc, by_id, True, None, fleet)
    assert worker["accepted"] is False and worker["acceptanceStatus"] != "PASS"
    assert worker["fullAcceptance"] == full and row["accepted"] is True
    assert reb.evaluate_worker_health(worker, dict(row, httpStatus=429))["action"] == "STOP_NO_RETRY"

    checks = receipt["result_json"]["acceptance"]
    for result in ("FAIL", "NOT_RUN", "PASS"):
        checks[8:] = [dict(check=full[-1], result=result, evidence="fixture")]
        assert (progress.receipt_outcome(row, receipt, full) == "PASS") == (result == "PASS")
    complete = {"worker": "check", "run_id": "new", "acceptance": direct, "fullAcceptance": direct}
    assert reb.evaluate_worker_health(complete, row)["action"] == "KEEP_ACCEPTED"


def test_progress_rechecks_overflow_even_after_a_saved_native_pass(scratch):
    from types import SimpleNamespace
    import devin_fleet_progress as progress

    row = dict(run_id="current", state="DONE", accepted=True, terminal=True, returned=True,
               acceptanceStatus="PASS", started=True)
    result = dict(status="DONE", acceptance=[dict(check="A", result="PASS", evidence="fixture")])
    receipt = dict(row, ok=True, result_json=result)
    fleet = SimpleNamespace(offload=SimpleNamespace(DEVIN_SUB=None),
                            run_devin_sub=lambda *a, **kw: dict(runs=[row], results=[receipt]))
    job = dict(run_id="current", access="read-only", stage="ACTIVE", started=True,
               fullAcceptance=["A", "B"], acceptance=["A"], resultSha256=progress.result_digest(result))
    jobs = {"w": job}
    progress.collect(scratch / "jobs.json", jobs, {"w": {"acceptance": ["A"]}}, fleet, {}, 0)
    assert job["stage"] == "REVIEW" and job["blockerReason"] == "unregistered_acceptance"
    job["stage"] = "PASS"
    assert progress.recheck_review_receipts(jobs, fleet)[0] == ["w"]
    progress.collect(scratch / "jobs.json", jobs, {"w": {"acceptance": ["A"]}}, fleet, {}, 0)
    assert not progress.ready({"stage": "READY"}, {"w": "PASS"}, jobs)
    job["stage"] = "PASS"
    job["fullAcceptance"] = ["A"]
    assert progress.recheck_review_receipts(jobs, fleet)[0] == []


def test_edit_delegate_holds_missing_claim_or_store(monkeypatch):
    import devin_fleet_parallel_ext as parallel
    import devin_fleet_orchestrate as fleet

    monkeypatch.setattr(fleet, "run_devin_sub", lambda *a, **kw: dict(ok=True, run_id="fixture"))
    monkeypatch.setattr(parallel.offload, "_delegate_argv", lambda *a, **kw: [])
    task = dict(worker="fixture", access="edit", allowed_paths=["scripts/fixture.py"])
    for claim in (None, {"paths": task["allowed_paths"]}):
        item = dict(claimStatus="claimed", claim=claim, reason=None)
        row = parallel.parallel_delegate([task], [item])[0]
        assert row["delegated"] is False and row["state"] == "RECONCILE_HOLD"


def test_quota_plan_routes_every_blocked_item_even_with_no_respawn_budget(monkeypatch):
    workers = [
        {"worker": "polluted", "run_id": "r0", "access": "read-only"},
        {"worker": "research", "run_id": "r1"},
        {"worker": "implementation", "run_id": "r2", "allowed_paths": ["scripts/example.py"]},
        {"worker": "verification", "run_id": "r3", "access": "read-only", "role": "sol-verifier"},
    ]
    statuses = [
        {"run_id": "r0", "state": "EXITED_UNVERIFIED", "reason": "context overflow"},
        {"run_id": "r1", "state": "FAILED", "httpStatus": 401},
        {"run_id": "r2", "state": "FAILED", "error": {"code": 403}},
        {"run_id": "r3", "state": "FAILED", "reason": "usage_limit"},
    ]

    def unexpected_dispatch(*args, **kwargs):
        raise AssertionError("A stopped Devin run was dispatched")

    monkeypatch.setattr(reb, "_read_archived_receipt", lambda *a, **kw: {})
    monkeypatch.setattr(reb, "read_atif_telemetry", lambda *a, **kw: None)
    with tempfile.TemporaryDirectory() as directory:
        manifest = Path(directory) / "manifest.json"
        plan_path = Path(directory) / "plan.json"
        plan_path.write_text(json.dumps({"tasks": [
            {"worker": "research", "access": "read-only", "goal": "Review source",
             "acceptance": ["Give source evidence"]},
        ]}), encoding="utf-8")
        before = json.dumps({"workers": workers, "plan": str(plan_path)})
        manifest.write_text(before, encoding="utf-8")
        report = reb.rebalance_fleet(
            manifest, apply=True, max_respawn=0,
            batch_status_fn=lambda ids: {"ok": True, "results": statuses},
            delegate_fn=unexpected_dispatch, batch_verify_fn=unexpected_dispatch,
            handoff_claim_fn=unexpected_dispatch, pid_alive_fn=lambda _: False,
        )
        assert manifest.read_text(encoding="utf-8") == before

    assert report["respawns"] == []
    assert len(report["skippedBlocked"]) == 3
    by_worker = {row["worker"]: row for row in report["reallocationPlan"]}
    assert set(by_worker) == {"research", "implementation", "verification"}
    assert by_worker["research"]["target"] == "ANTIGRAVITY_READONLY"
    assert by_worker["research"]["handoff"]["goal"] == "Review source"
    for worker in ("implementation", "verification"):
        assert by_worker[worker]["target"] == "SOL62_FALLBACK"
        assert by_worker[worker]["entrypoint"] == "scripts/agy_codex_sol.py"
    assert by_worker["implementation"]["sandbox"] == "workspace-write"
    assert by_worker["verification"]["sandbox"] == "read-only"
    assert all(item["retryAllowed"] is False for item in by_worker.values())


@pytest.mark.parametrize(("receipt", "reason"), [
    ({"httpStatus": 401}, "http_401"),
    ({"error": {"code": 403}}, "http_403"),
    ({"result": {"reason": "HTTP 429"}}, "http_429"),
    ({"reason": "usage_limit"}, "usage_limit"),
])
@pytest.mark.parametrize("status_observed", [True, False])
def test_archived_no_retry_receipt_blocks_respawn(scratch, receipt, reason, status_observed):
    manifest = scratch / "manifest.json"
    manifest.write_text(json.dumps({"workers": [{"worker": "research", "run_id": "old"}]}), encoding="utf-8")
    run_dir = scratch / "old"
    run_dir.mkdir()
    (run_dir / "result.json").write_text(json.dumps({"state": "FAILED", **receipt}), encoding="utf-8")
    statuses = [{"run_id": "old", "state": "EXITED_UNVERIFIED", "reason": "generic_exit"}]

    def unexpected_dispatch(*args, **kwargs):
        pytest.fail("An archived no-retry receipt allowed another dispatch")

    report = reb.rebalance_fleet(
        manifest, apply=True, runs_dir=scratch,
        batch_status_fn=lambda ids: {"ok": True, "results": statuses if status_observed else []},
        delegate_fn=unexpected_dispatch, handoff_claim_fn=lambda *a, **kw: None,
        pid_alive_fn=lambda _: False,
    )
    assert report["actionCounts"] == {"STOP_NO_RETRY": 1}
    assert report["respawns"] == []
    assert [row["worker"] for row in report["skippedBlocked"]] == ["research"]
    assert [row["reason"] for row in report["reallocationPlan"]] == [reason]


@pytest.mark.parametrize(("failure", "reason"), [
    ({"statusCode": 401}, "http_401"),
    ({"error": {"httpStatus": 403}}, "http_403"),
    ({"reason": "HTTP 429 limit"}, "http_429"),
    ({"reason": "usage_limit"}, "usage_limit"),
    ({"reason": "blocked"}, "blocked"),
    ({"state": "BLOCKED"}, "blocked"),
])
def test_blocked_replacement_without_run_id_is_persisted_and_never_replayed(scratch, failure, reason):
    manifest = scratch / "manifest.json"
    worker = {"worker": "research", "run_id": "old", "state": "FAILED"}
    manifest.write_text(json.dumps({"workers": [worker]}), encoding="utf-8")
    calls = []

    def delegate(*args, **kwargs):
        calls.append(1)
        return {"ok": False, **failure}

    def tick(statuses):
        return reb.rebalance_fleet(
            manifest, apply=True, runs_dir=scratch,
            batch_status_fn=lambda ids: {"ok": True, "results": statuses},
            delegate_fn=delegate, handoff_claim_fn=lambda *a, **kw: None,
            pid_alive_fn=lambda _: False,
        )

    first = tick([worker])
    second = tick([worker])
    third = tick([])
    assert len(calls) == 1
    saved, = json.loads(manifest.read_text(encoding="utf-8"))["workers"]
    assert saved["run_id"] == "old"
    assert (saved["state"], saved["terminal"], saved["reason"]) == ("BLOCKED", True, reason)
    assert first["respawns"][0]["ok"] is False
    assert second["respawns"] == third["respawns"] == []
    for report in (first, second, third):
        assert [row["worker"] for row in report["skippedBlocked"]] == ["research"]
        assert [(row["reason"], row["retryAllowed"]) for row in report["reallocationPlan"]] == [(reason, False)]
