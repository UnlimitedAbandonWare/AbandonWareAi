import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import devin_fleet_orchestrate as fleet
import devin_fleet_progress as progress
import devin_fleet_supervisor_helper as supervisor
import sol62_fallback_executor as sol


def plan_task(name, **kwargs):
    return {"worker": name, "title": name, "goal": "Check the synthetic fixture.",
            "access": "read-only", "acceptance": ["fixture -> PASS"], **kwargs}


def test_finding_plan_uses_managed_validation_and_launch(tmp_path):
    plan = tmp_path / "finding.plan.json"
    manifest = tmp_path / "fleet.json"
    finding = plan_task("follower", on_finding={"from": "missing", "code": "proof-needed"})
    plan.write_text(json.dumps([plan_task("root"), finding]), encoding="utf-8")
    validate = fleet.build_parser().parse_args(["validate", "--plan", str(plan), "--auto-route"])
    code, result = fleet.cmd_validate(validate)
    assert code == 1
    assert result["issues"] == ["dependency-missing-or-cyclic"]

    finding["on_finding"]["from"] = "root"
    plan.write_text(json.dumps([plan_task("root"), finding]), encoding="utf-8")
    code, result = fleet.cmd_validate(validate)
    assert code == 0
    assert result["dependencies"] == {"root": {}, "follower": {"root": "PASS"}}
    launch = fleet.build_parser().parse_args(["launch", "--plan", str(plan), "--manifest", str(manifest)])
    with patch.object(fleet, "_claim_and_delegate") as delegate:
        assert fleet.cmd_launch(launch) == (1, {"ok": False, "reason": "use-advance-for-progress-plan"})
    delegate.assert_not_called()


def test_disjoint_paths_sharing_a_declared_contract_require_an_order(tmp_path):
    plan = tmp_path / "contract.plan.json"
    tasks = [plan_task("caller", access="edit", allowed_paths=["scripts/caller_fixture.py"],
                       executionContracts=["fixture-cli"]),
             plan_task("callee", access="edit", allowed_paths=["scripts/callee_fixture.py"],
                       executionContracts=["fixture-cli"]), plan_task("independent")]
    validate = fleet.build_parser().parse_args(["validate", "--plan", str(plan)])
    plan.write_text(json.dumps(tasks), encoding="utf-8")
    assert fleet.cmd_validate(validate)[1]["issues"] == ["execution-contract-requires-dependency"]
    tasks[0]["after"] = ["callee"]
    plan.write_text(json.dumps(tasks), encoding="utf-8")
    code, result = fleet.cmd_validate(validate)
    assert code == 0
    assert result["dependencies"] == {"caller": {"callee": "PASS"}, "callee": {}, "independent": {}}


def test_sol_cannot_admit_finding_without_accepted_parent_receipt(tmp_path):
    path = tmp_path / "fleet.fleet-progress.json"
    jobs = {"root": {"stage": "PASS", "run_id": "root-run", "resultSha256": "prior"},
            "follower": {"worker": "follower", "stage": "AWAITING_FINDING", "access": "read-only"}}
    state = {"store": str(tmp_path), "jobs": jobs, "solFallbackPolicy": {"enabled": True}}
    specs = [("follower", plan_task("follower", on_finding={"from": "root", "code": "proof-needed"}))]
    target = {"follower": {"root": "PASS"}}
    cap = {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}
    with patch.object(sol, "plan_sol62_fallback_schedule") as schedule:
        assert progress.apply_sol62_fallback_tick(path, state, jobs, specs, target, fleet, float("inf"), cap) is False
    schedule.assert_not_called()

    finding = specs[0][1]["on_finding"]
    jobs["follower"].update(stage="READY", activatedBy={"run_id": "root-run", "resultSha256": "prior",
                                                      "code": "proof-needed"})
    with patch.object(fleet, "run_devin_sub", return_value={"results": []}) as exact_receipt:
        progress.materialize_findings(jobs, specs, fleet)
    exact_receipt.assert_called_once()
    assert not progress.ready(jobs["follower"], target["follower"], jobs, finding=finding)
    assert jobs["follower"]["blockerReason"] == "finding-receipt-unconfirmed"


def test_required_dependents_reopen_only_after_original_check_passes():
    first = {"stage": "FAIL", "repairs": ["repair"], "resultSha256": "first-attempt"}
    downstream = {"stage": "READY", "access": "read-only"}
    jobs = {"first": first, "downstream": downstream, "repair": {"stage": "PASS"},
            "independent": {"stage": "READY"}}
    assert progress.ready(jobs["independent"], {}, jobs)
    assert not progress.ready(downstream, {"first": "PASS"}, jobs)
    assert downstream["stage"] == "DEPENDENCY_HOLD"
    jobs["independent"]["stage"] = "PASS"
    assert not progress.ready_for_review(jobs)
    assert first["resultSha256"] == "first-attempt"
    first["stage"] = "PASS"
    assert progress.ready(downstream, {"first": "PASS"}, jobs)
    assert downstream["stage"] == "READY"
    first["stage"] = "SOL_DELIVERY_HOLD"
    assert not progress.ready(downstream, {"first": "PASS"}, jobs)
    assert downstream["stage"] == "DEPENDENCY_HOLD"


def test_sol_exception_is_a_delivery_hold_and_other_writers_stay_fenced(tmp_path):
    path = tmp_path / "fleet.fleet-progress.json"
    job = {"worker": "local", "stage": "READY", "access": "edit", "allowed_paths": ["fixture.py"]}
    jobs = {"local": job}
    state = {"store": str(tmp_path), "jobs": jobs, "solFallbackPolicy": {"enabled": True}}
    specs = [("local", plan_task("local", access="edit", allowed_paths=["fixture.py"]))]
    cap = {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}
    args = SimpleNamespace(_active_codex_fn=lambda: 0, _free_ram_fn=lambda: 24, _cpu_percent_fn=lambda: 1)
    with patch.object(sol, "run_sol62_fallback_job", side_effect=TimeoutError("fixture")) as launch:
        assert progress.apply_sol62_fallback_tick(path, state, jobs, specs, {}, fleet, float("inf"), cap, args=args)
        assert not progress.apply_sol62_fallback_tick(path, state, jobs, specs, {}, fleet, float("inf"), cap, args=args)
    launch.assert_called_once()
    assert job["stage"] == "SOL_DELIVERY_HOLD"
    assert job["state"] == "DELIVERY_UNKNOWN"
    assert job["released"] is False
    assert job["blockerReason"] == "sol_delivery_unreconciled:TimeoutError"
    assert job["failureClass"] == "LOCAL_WAIT_TIMEOUT"
    assert "resultSha256" not in job
    assert progress.running_scope_overlap({**job, "stage": "READY"}, jobs)


def test_checklist_mismatch_preserves_the_receipt_and_a_genuine_failure():
    status = {"returned": True, "state": "DONE", "accepted": False, "acceptanceStatus": "FAIL"}
    check = {"check": "fixture -> PASS", "result": "PASS", "evidence": "exit 0"}
    receipt = {"ok": True, "state": "DONE", "accepted": False, "acceptanceStatus": "FAIL",
               "result_json": {"status": "PASS", "acceptance": [check]}}
    expected = ["fixtur -> PASS"]
    assert progress.receipt_outcome(status, receipt, expected) is None
    assert progress.receipt_checklist_mismatch(receipt, expected)
    check.update(check=expected[0], result="FAIL", evidence="exit 1")
    assert progress.receipt_outcome(status, receipt, expected) == "FAIL"
    assert not progress.receipt_checklist_mismatch(receipt, expected)


def test_manual_resume_rejects_superseded_signal_and_keeps_historical_render(tmp_path):
    scripts = Path(__file__).resolve().parent
    store, out = tmp_path / "signals", tmp_path / "out"

    def run(script, *args):
        return subprocess.run([sys.executable, "-B", str(scripts / script), "--store", str(store), *args],
                              capture_output=True, text=True, encoding="utf-8", check=False)

    def signal(sender, receiver, notes, parent=None):
        args = ["new", "--from", sender, "--to", receiver, "--kind", "codex-brief",
                "--summary", "fixture", "--notes", notes, "--from-task", "fleet-fixture", "--continuation"]
        result = run("orchestra_signal.py", *args, *(["--parent", parent] if parent else []))
        assert result.returncode == 0, result.stdout
        return json.loads(result.stdout)["id"]

    old_id = signal("agy", "codex", "Initial fixture scope")
    old_args = ["--id", old_id, "--agent", "codex", "--continuation", "--outdir", str(out)]
    assert run("orchestra_paste.py", *old_args, "--check-current").returncode == 0
    new_id = signal("codex", "agy", "Revised fixture scope", parent=old_id)
    old = run("orchestra_paste.py", *old_args, "--check-current")
    assert old.returncode == 1
    assert json.loads(old.stdout)["successorIds"] == [new_id]
    assert not out.exists()
    assert run("orchestra_paste.py", "--id", new_id, "--agent", "agy", "--continuation",
               "--check-current").returncode == 0
    sibling = signal("codex", "agy", "Another revision of the fixture", parent=old_id)
    ambiguous = run("orchestra_paste.py", "--id", new_id, "--agent", "agy", "--continuation", "--check-current")
    assert ambiguous.returncode == 1
    assert json.loads(ambiguous.stdout)["siblingIds"] == [sibling]
    assert run("orchestra_paste.py", *old_args).returncode == 0


def test_decision_cursor_ignores_heartbeat_age_but_tracks_unobserved_delivery(tmp_path):
    manifest = tmp_path / "fixture.fleet-progress.json"
    document = {"schema": progress.SCHEMA, "executionOwner": "codex", "planSha256": "fixture",
                "jobs": {"job": {"stage": "ACTIVE", "state": "PENDING", "run_id": "fixture"}}}
    manifest.write_text(json.dumps(document), encoding="utf-8")
    state = {"manifest": str(manifest), "status": "RUNNING", "pidAlive": True, "stale": False, "ageSec": 5}
    with patch.object(supervisor, "read_supervisor_state", return_value=state):
        via_cli = fleet.build_parser().parse_args(["status", "--manifest", str(manifest), "--decision"])
        code, first = fleet.cmd_status(via_cli)
        assert code == 0 and first["counts"]["pending"] == 1 and first["counts"]["running"] == 0
        state["ageSec"] = 72
        unchanged = supervisor.project_progress_manifest_digest(manifest, decision_since=first["cursor"])
        assert unchanged == {"ok": True, "cursor": first["cursor"], "changed": False}
        document["jobs"]["job"].update(stage="SOL_DELIVERY_HOLD", state="DELIVERY_UNKNOWN",
                                       blockerReason="timeout_after_600s")
        document["jobs"]["independent"] = {"stage": "ACTIVE", "state": "PENDING"}
        manifest.write_text(json.dumps(document), encoding="utf-8")
        changed = supervisor.project_progress_manifest_digest(manifest, decision_since=first["cursor"])
        assert changed["changed"] and changed["attention"] == {"job": "SOL_DELIVERY_HOLD"}
        assert (changed["status"], changed["nextAction"]) == ("CONTINUE", "RECONCILE_DELIVERY")
        state["stale"] = True
        stale = supervisor.project_progress_manifest_digest(manifest, decision_since=changed["cursor"])
        assert stale["changed"] and not stale["supervisorRunning"]


def test_sol_verifier_transport_failure_is_held_but_observed_independent_failure_is_terminal(tmp_path):
    handoff = {"worker": "fixture", "allowedPaths": [], "access": "read-only", "acceptance": ["check"],
               "baseCommit": ""}
    worker = {"threadId": "worker-thread"}
    checks = {"acceptance": [{"check": "check", "result": "PASS"}]}
    payload = json.dumps({"verdict": "FAIL", "evidence": ["fixture check returned exit 1"]})
    failed = {"ok": True, "threadId": "verifier-thread", "lastMessage": f"SOL62_VERIFY_JSON\n```json\n{payload}\n```"}
    unavailable = {"ok": False, "reason": "provider unavailable"}
    with patch.object(sol, "_record_trace"):
        for output, expected in ((unavailable, ("SOL_DELIVERY_HOLD", "REVIEW_UNCONFIRMED")),
                                 (failed, ("FAIL", "FAILED"))):
            result = sol.verify_sol62_fallback_independently(
                handoff, worker, checks, repo_root=tmp_path, verify_fn=lambda *a, **kw: output,
            )
            assert not result["ok"]
            assert sol._verified_stage(result) == expected
