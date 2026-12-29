#!/usr/bin/env python3
"""End-to-end tests for dynamic Devin (<=20) + SOL 6.2 (<=5) orchestration."""
from __future__ import annotations

import ast
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_orchestrate as orch  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402
import devin_orch_router as router  # noqa: E402
import sol62_fallback_executor as s62  # noqa: E402
from scripts.orch.contracts import TelemetryObservation  # noqa: E402
from scripts.orch.dyn import adaptive_allocator as alloc  # noqa: E402
from scripts.orch.dyn import bridges  # noqa: E402
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402


@pytest.fixture
def env(tmp_path: Path):
    store = tmp_path / "coord-store"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    target = repo / "scripts" / "target_mod.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    return SimpleNamespace(tmp=tmp_path, store=store, repo=repo, target_rel="scripts/target_mod.py")


# 1. Normal 20-Devin execution stays on Devin with 0 SOL fallback overhead
def test_normal_20_devin_routes_without_sol_burn():
    tasks = [
        {"worker": f"w{i:02d}", "title": f"Fix module {i}", "goal": f"Update scripts/m{i}.py cleanly",
         "access": "edit", "allowed_paths": [f"scripts/m{i}.py"], "acceptance": ["pytest -> exit 0"]}
        for i in range(1, 21)
    ]
    q = {"cap": 20, "pending": 5, "degraded": False}
    routed = [router.recommend_executor_role(t, q) for t in tasks]
    assert len(routed) == 20
    assert all(r["executor"] == "devin" and r["model"] == "swe-2-1-max" for r in routed)
    budget = alloc.compute_sol62_pool_budget([], devin_capacity={"effectiveModelCap": 20})
    assert budget["workerLimit"] == 0 and budget["availableWorkerSlots"] == 0


# 2. Silent computing/queue wait vs fault + live Devin preservation during cooldown
def test_silent_no_output_distinction_and_live_devin_preservation(env):
    computing = alloc.classify_devin_worker_state(
        {"worker": "w-run", "access": "edit"},
        status_row={"state": "RUNNING", "started": True},
        telemetry={"total_steps": 0, "export_present": False, "idle_seconds": 120.0},
        devin_capacity={"effectiveModelCap": 10}, pid_alive=True,
    )
    assert computing["category"] == "NORMAL_COMPUTING" and computing["action"] == "WAIT_IN_FLIGHT"

    queued = alloc.classify_devin_worker_state(
        {"worker": "w-q"}, status_row={"state": "PENDING", "holdSeconds": 30.0},
        devin_capacity={"effectiveModelCap": 4},
    )
    assert queued["category"] == "NORMAL_QUEUE_WAIT" and queued["action"] == "WAIT_IN_FLIGHT"

    dead = alloc.classify_devin_worker_state(
        {"worker": "w-dead", "replaceCount": 1},
        status_row={"state": "RUNNING", "started": True, "reason": "exited_unverified"},
        telemetry={"idle_seconds": 400.0}, devin_capacity={"effectiveModelCap": 4}, pid_alive=False,
    )
    assert dead["category"] == "EXECUTION_FAULT" and dead["action"] == "FALLBACK_SOL62"

    # Running Devin worker must NOT be duplicated when Devin account cap drops to 0
    elig_live = s62.classify_fallback_eligibility(
        {"worker": "w-live", "stage": "ACTIVE", "started": True},
        status_row={"state": "RUNNING", "started": True},
        health={"pidAlive": True}, devin_capacity={"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
    )
    assert elig_live["eligible"] is False and elig_live["decision"] == "AMBIGUOUS_HOLD"


# 3. Rate-limit policy (no Devin retry) + dynamic SOL reroute + recovery deferral
def test_rate_limit_no_retry_reroutes_to_sol62_and_defers_leaf(env):
    from datetime import datetime, timedelta, timezone
    soon_utc = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
    cap = {"effectiveModelCap": 0, "reason": "account_cooldown_wait", "admission": {"dueUtc": soon_utc}}
    cands = [
        {"jobId": "p0-root", "worker": "p0-root", "priority": 0, "failureClass": "PROVIDER_LIMIT_OR_COOLDOWN", "downstreamUnblockCount": 2},
        {"jobId": "p3-leaf", "worker": "p3-leaf", "priority": 3, "failureClass": "PROVIDER_LIMIT_OR_COOLDOWN", "downstreamUnblockCount": 0},
    ]
    sched = s62.plan_sol62_fallback_schedule(
        cands, jobs={}, max_sol_fallback=4, reserve_verifier_slots=1,
        active_codex_fn=lambda: 0, free_ram_fn=lambda: 24.0, dynamic_pool=True, devin_capacity=cap,
    )
    assert [c["jobId"] for c in sched["admitted"]] == ["p0-root"]
    assert [d["jobId"] for d in sched["deferred"]] == ["p3-leaf"]
    assert sched["deferred"][0]["waitReason"] == "defer_for_imminent_devin_recovery"
    rec = router.recommend_executor_role({"worker": "w", "httpStatus": 429, "access": "edit", "allowed_paths": ["scripts/a.py"]})
    assert rec["executor"] == "sol-6.2" and rec["retryAllowed"] is False


@pytest.mark.parametrize("provider_reason", [None, "account_cooldown_wait"])
def test_foreign_campaign_conflict_holds_sol_fallback_without_local_run_id(provider_reason):
    capacity = {"reason": provider_reason, "effectiveModelCap": 0} if provider_reason else {}
    job = {"stage": "REGISTRATION_HOLD", "blockerReason": "campaign_ownership_conflict"}
    result = s62.classify_fallback_eligibility(job, devin_capacity=capacity)
    assert result["eligible"] is False
    assert result["reason"] == "campaign_ownership_conflict"

    released = dict(job, blockerReason="sub_registration_owner_exited")
    assert s62.classify_fallback_eligibility(released, devin_capacity=capacity)["eligible"] is True


@pytest.mark.parametrize(("observed", "eligible"), [
    ({"state": "PENDING", "terminal": False, "holdSeconds": 900}, False),
    ({"state": "UNKNOWN"}, False),
    ({"state": "DELIVERY_UNKNOWN", "terminal": True}, False),
    ({"state": "FAILED", "terminal": True, "awaitingLatePublication": True}, False),
    ({"state": "DONE", "terminal": True, "returned": True, "accepted": False}, False),
    ({"state": "FAILED", "terminal": True, "run_id": "different"}, False),
    ({"state": "BLOCKED", "terminal": True, "reason": "stale_pending_expired"}, True),
    ({"state": "FAILED", "terminal": True, "httpStatus": 429}, True),
])
def test_registered_devin_requires_exact_terminal_observation(observed, eligible):
    job = {"run_id": "original", "worker": "critical", "stage": "ACCESS_HOLD"}
    status = {"run_id": "original", **observed}
    cap = {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}
    assert s62.classify_fallback_eligibility(job, status, {}, cap)["eligible"] is eligible


def test_native_acceptance_keeps_devin_and_other_ready_work_can_use_sol():
    cap = {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}
    native = {"worker": "native", "stage": "READY", "requireNativeDevin": True}
    independent = {"worker": "independent", "stage": "READY"}
    assert not s62.classify_fallback_eligibility(native, {}, {}, cap)["eligible"]
    assert s62.classify_fallback_eligibility(independent, {}, {}, cap)["eligible"]


# 4. Context pollution -> fresh Devin respawn first; second fail -> SOL 6.2 + patch/lease continuity
def test_pollution_compacts_to_devin_first_then_escalates_sol62(env):
    manifest, run_dir = env.tmp / "manifest.json", env.tmp / "dd-run"
    (run_dir / "runner-output").mkdir(parents=True, exist_ok=True)
    (run_dir / "meta.json").write_text(json.dumps({"runDir": str(run_dir)}), encoding="utf-8")
    (run_dir / "runner-output" / "run.json").write_text(json.dumps({
        "scope": "devin-dispatch", "cwd": str(env.repo), "runId": "dd-1", "status": "failed",
        "pid": 4321, "ownerRun": {"runId": "dd-1", "tool": "run_verified_command"},
        "processExit": {"pid": 4321, "confirmed": True, "scope": "launched_process"},
    }), encoding="utf-8")
    (run_dir / "conversation.export").write_text(json.dumps({
        "session_id": "s1", "agent": {"model_name": "swe-2-1-max"},
        "steps": [{"source": "tool", "tool_calls": [{"function_name": "read_file", "arguments": {"path": "x"}}]} for _ in range(96)],
        "final_metrics": {"total_prompt_tokens": 2600000, "total_cached_tokens": 100000},
    }), encoding="utf-8")
    rid, store = "20261201-010101-poll-abcdef", coord.Store(env.store)
    prior, rc = coord.cmd_claim_edit(store, SimpleNamespace(worker="w-poll", path=[env.target_rel], pid=None, ttl_sec=600, run_id=rid))
    assert rc == 0
    manifest.write_text(json.dumps({
        "fleetId": "test-poll", "store": str(env.store),
        "workers": [{"worker": "w-poll", "run_id": rid, "access": "edit", "allowed_paths": [env.target_rel],
                     "claim": prior["claim"], "replaceCount": 0}],
    }), encoding="utf-8")
    delegated = []
    cap_fn = lambda: {"effectiveModelCap": 10, "reason": "configured_ceiling"}
    res1 = reb.rebalance_fleet(
        manifest, apply=True, sol_fallback=True, max_sol_fallback=4, repo_root=env.repo,
        batch_status_fn=lambda ids: {"ok": True, "results": [{"run_id": rid, "state": "FAILED", "accepted": False, "started": True, "terminal": True, "reason": "context_pollution", "devin_run_dir": str(run_dir), "dispatchRunId": "dd-1"}]},
        delegate_fn=lambda *a, **kw: delegated.append(kw) or {"ok": True, "run_id": "20261201-020202-fresh-123456", "state": "PENDING"},
        pid_alive_fn=lambda _: False, devin_capacity_fn=cap_fn,
    )
    assert len(res1["respawns"]) == 1 and res1["respawns"][0]["ok"] is True
    assert delegated and delegated[0]["model"] == "swe-2-1-max" and res1["solFallbacks"] == []
    new_rid, efforts_seen = json.loads(manifest.read_text(encoding="utf-8"))["workers"][0]["run_id"], []
    fake_exec = lambda p, **kw: efforts_seen.append(("exec", kw["model"], kw["effort"])) or {
        "ok": True, "model": kw["model"], "effort": kw["effort"], "sessionDir": "s-w", "threadId": "t-w",
        "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"fixed","acceptance":[{"check":"verify changed targets -> exit 0","result":"PASS","evidence":"ok"}]}\n```'}
    fake_verify = lambda p, **kw: efforts_seen.append(("verify", kw["model"], kw["effort"])) or {
        "ok": True, "model": kw["model"], "effort": kw["effort"], "sessionDir": "s-v", "threadId": "t-v",
        "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"verified","evidence":["target_mod.py:1"],"checks":[{"check":"verify changed targets -> exit 0","result":"PASS","evidence":"ok"}],"defects":[]}\n```'}
    res2 = reb.rebalance_fleet(
        manifest, apply=True, sol_fallback=True, max_sol_fallback=4, repo_root=env.repo,
        batch_status_fn=lambda ids: {"ok": True, "results": [{"run_id": new_rid, "state": "FAILED", "accepted": False, "terminal": True, "reason": "exited_unverified"}]},
        pid_alive_fn=lambda _: False, sol_exec_fn=fake_exec, sol_verify_fn=fake_verify, devin_capacity_fn=cap_fn,
    )
    assert len(res2["solFallbacks"]) == 1 and res2["solFallbacks"][0]["accepted"] is True
    assert all(m == "gpt-6.2-sol" for _, m, _ in efforts_seen)
    with store.mutex():
        assert store.load()["claims"] == []


# 5. SOL 6.2 dynamic reasoning effort & dynamic <=5 pool sizing
def test_sol62_dynamic_effort_and_pool_budget(tmp_path: Path):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "models_cache.json").write_text(json.dumps({
        "models": [{"slug": "gpt-6.2-sol", "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]}]
    }), encoding="utf-8")

    low_r = alloc.select_sol62_reasoning_effort({"access": "edit", "allowed_paths": ["docs/guide.md"], "goal": "Fix typo"}, codex_home=codex_home)
    med_r = alloc.select_sol62_reasoning_effort({"access": "edit", "allowed_paths": ["scripts/foo.py"], "goal": "Fix bug"}, codex_home=codex_home)
    high_r = alloc.select_sol62_reasoning_effort({"access": "edit", "allowed_paths": ["scripts/a.py", "scripts/b.py"], "goal": "Fix multi-file"}, codex_home=codex_home)
    xhigh_r = alloc.select_sol62_reasoning_effort({"access": "edit", "allowed_paths": ["scripts/devin_orch_router.py"], "goal": "Architecture refactor", "difficulty": "high"}, codex_home=codex_home)
    ultra_v = alloc.select_sol62_reasoning_effort({"access": "edit", "priority": 0, "allowed_paths": ["main/java/A.java"]}, role="sol-verifier", codex_home=codex_home)
    clamped = alloc.select_sol62_reasoning_effort({"access": "edit", "priority": 3, "allowed_paths": ["scripts/devin_orch_router.py"], "goal": "Architecture", "difficulty": "high", "repeatedFailures": 2}, cpu_percent=95.0, codex_home=codex_home)
    assert all(r["model"] == "gpt-6.2-sol" for r in (low_r, med_r, high_r, xhigh_r, ultra_v, clamped))
    assert (low_r["effort"], med_r["effort"], high_r["effort"], xhigh_r["effort"], ultra_v["effort"]) == ("low", "medium", "high", "high", "high")
    assert clamped["resourceClamped"] is False and clamped["effort"] == "ultra"
    for role in ("sol-architect", "sol-verifier"):
        def effort(difficulty="medium", failures=0):
            return alloc.select_sol62_reasoning_effort(
                {"access": "read-only", "difficulty": difficulty}, role=role,
                repeated_failures=failures, codex_home=codex_home,
            )["effort"]

        assert [effort("low"), effort(), effort("high"), effort("high", 2)] == ["low", "medium", "high", "ultra"]
        assert effort("medium", 2) == "high"

    # Pool sizer never exceeds 5 total (<=4 workers + >=1 verifier) and scales cleanly
    b_healthy = alloc.compute_sol62_pool_budget([{"priority": 1}], devin_capacity={"effectiveModelCap": 15}, free_ram_gb=24.0, cpu_percent=40.0)
    b_zero_4crit = alloc.compute_sol62_pool_budget([{"priority": 0}] * 5, devin_capacity={"effectiveModelCap": 0}, free_ram_gb=28.0, cpu_percent=50.0)
    b_cpu_hot = alloc.compute_sol62_pool_budget([{"priority": 0}] * 5, devin_capacity={"effectiveModelCap": 0}, free_ram_gb=28.0, cpu_percent=95.0)
    assert b_healthy["workerLimit"] == 1
    assert b_zero_4crit["workerLimit"] == 4 and b_zero_4crit["reservedVerifierSlots"] == 1
    assert b_zero_4crit["workerLimit"] + b_zero_4crit["reservedVerifierSlots"] <= 5
    assert b_cpu_hot["workerLimit"] == 1


# 6. Devin recovery reallocates READY queue back to Devin without disrupting active SOL 6.2
def test_effort_learning_requires_observed_sol_and_independent_acceptance(tmp_path):
    trace_dir = tmp_path / "fleet"
    trace_dir.mkdir()
    candidate = {
        "run_id": "attempt-one", "attempt_id": 1, "role": "sol-architect", "task_class": "python_script_edit",
        "requested_model": "gpt-6.2-sol", "actual_model": "gpt-6.2-sol",
        "reasoning_effort": "low", "observed_reasoning_effort": "low",
        "accepted": True, "duration_ms": 80, "outcome": "pass",
    }
    records = [candidate, candidate, {**candidate, "run_id": "wrong-model", "actual_model": "gpt-6-astra"},
               {**candidate, "run_id": "launch-config-only", "observed_reasoning_effort": None},
               {**candidate, "run_id": "no-acceptance", "accepted": None},
               {**candidate, "run_id": "reworked", "accepted": False}]
    (trace_dir / "trace.json").write_text("\n".join(map(json.dumps, records)), encoding="utf-8")

    stats = alloc._collect_effort_policies(tmp_path)["sol-architect:python_script_edit"]["low"]
    assert (stats["obs"], stats["acceptRate"], stats["reworkRate"]) == (2, 0.5, 0.5)
    legacy = {"effortPolicies": {"sol-architect": {"low": {
        "obs": 5, "acceptRate": 1.0, "reworkRate": 0.0,
    }}}}
    selection = alloc.select_sol62_reasoning_effort({"access": "edit"}, strategy=legacy)
    assert selection["requestedEffort"] == "medium"


def test_devin_recovery_rebalances_ready_tasks_cleanly(env):
    plan = env.tmp / "p.plan.json"
    manifest = env.tmp / "p.fleet-progress.json"
    plan.write_text(json.dumps({"tasks": [
        {"worker": "t-high", "goal": "Complex java fix", "access": "edit", "allowed_paths": ["main/java/A.java", "main/java/B.java"], "acceptance": ["ok"], "priority": 1},
        {"worker": "t-low", "goal": "Simple doc fix", "access": "edit", "allowed_paths": ["docs/a.md"], "acceptance": ["ok"], "priority": 1},
        {"worker": "t-sol", "goal": "Active sol job", "access": "read-only", "allowed_paths": [], "acceptance": ["ok"]},
    ]}), encoding="utf-8")
    ns = "fc-" + hashlib.sha256(os.path.normcase(str(manifest.resolve())).encode()).hexdigest()[:16]
    manifest.write_text(json.dumps({
        "schema": progress.SCHEMA, "planSha256": hashlib.sha256(plan.read_bytes()).hexdigest(),
        "slots": 5, "store": str(env.store), "solFallbackPolicy": {"enabled": True, "maxConcurrent": 4, "reserveVerifierSlots": 1, "dynamicPool": True},
        "jobs": {
            "t-high": {"worker": f"{ns}-t-high", "access": "edit", "allowed_paths": ["main/java/A.java", "main/java/B.java"], "stage": "READY", "run_id": None, "started": False, "released": False},
            "t-low": {"worker": f"{ns}-t-low", "access": "edit", "allowed_paths": ["docs/a.md"], "stage": "READY", "run_id": None, "started": False, "released": False},
            "t-sol": {"worker": f"{ns}-t-sol", "access": "read-only", "allowed_paths": [], "stage": "ACTIVE", "executor": "sol62_fallback", "run_id": None, "started": True, "released": False},
        },
    }), encoding="utf-8")
    submitted = []

    class FakeFleet:
        MAX_WORKERS, DEFAULT_TTL_SEC, DEFAULT_STORE, REPO_ROOT = 20, 3600, env.store, env.repo
        offload = SimpleNamespace(DEVIN_SUB="fake")
        @staticmethod
        def validate_plan(specs, auto_route=True):
            return [{"index": i, "context": "", **s, "priority": 1, "difficulty": "low" if "docs/" in str(s.get("allowed_paths")) else "high", "model": "swe-2-1-max"} for i, s in enumerate(specs)], [], []
        @staticmethod
        def run_devin_sub(argv, devin_sub=None, timeout=180):
            return {"ok": True, "runs": [], "results": []}
        @staticmethod
        def _claim_and_delegate(spec, args):
            submitted.append(spec["worker"])
            return {"ok": True, "run_id": f"brief-{len(submitted):024d}", "state": "PENDING"}

    args = SimpleNamespace(
        plan=str(plan), manifest=str(manifest), slots=None, admission_slots=1, store=None,
        watch_sec=0, interval=60, max_interval=120, auto_finalize=False, agy_intake=False,
        handoff_only=False, take_handoff=False, handoff_ref=None, instruction_ref=None,
        sol_review=None, sol_on_rate_limit=False, auto_sol_fallback=True, max_sol_fallback=4, dynamic_sol_pool=True,
        _devin_capacity_fn=lambda: {"effectiveModelCap": 8, "reason": "canonical_ramp"},
        _host_resources_fn=lambda: {"cpuPercent": 20.0, "freeRamGB": 24.0},
    )
    st = progress.tick(manifest, args, FakeFleet)
    assert st["jobs"]["t-sol"]["stage"] == "ACTIVE" and st["jobs"]["t-sol"]["executor"] == "sol62_fallback"
    assert submitted == [f"{ns}-t-low"]  # Lower-difficulty READY task admitted to recovered Devin first!


# 7. Multi-cycle empirical capability learning -> strategy persistence -> improved Cycle 2 routing
def test_multi_cycle_strategy_learning_and_placeholder_filtering(env):
    store_path = env.repo / "data" / "agent-handoff" / "orch-dynamic" / "capability_store.json"
    store = CapabilityStore(store_path=store_path)
    for i in range(5):
        store.record_outcome(TelemetryObservation(
            source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
            task_class="orch_core_edit", access="edit", n_allowed_paths=3, state="FAILED",
            accepted=False, exec_sec=720.0, total_tokens=1_800_000, observed_at_utc=f"2026-12-01T0{i}:00:00+00:00",
        ), save=False)
        store.record_outcome(TelemetryObservation(
            source_kind="codex_sol_fallback", agent_id="codex:gpt-6.2-sol", model="gpt-6.2-sol",
            task_class="orch_core_edit", access="edit", n_allowed_paths=3, state="DONE",
            accepted=True, exec_sec=140.0, total_tokens=300_000, verifier_passed=True, observed_at_utc=f"2026-12-01T0{i}:10:00+00:00",
        ), save=False)
    store.record_outcome(TelemetryObservation(
        source_kind="devin_sub", agent_id="devin:model_placeholder_m528", model="model_placeholder_m528",
        task_class="all", access="read-only", state="DONE", accepted=True, observed_at_utc="2026-12-01T05:00:00+00:00",
    ), save=True)
    profs = bridges._load_profiles_map(store_path, "swe-2-1-max")
    assert "devin:model_placeholder_m528" not in profs

    strat = alloc.refresh_allocation_strategy(store, repo_root=env.repo)
    assert strat["taskClasses"]["orch_core_edit"]["recommendedPrimary"] == "sol-6.2"
    loaded = alloc.load_allocation_strategy(env.repo)
    assert loaded["schema"] == alloc.STRATEGY_SCHEMA

    rec = router.recommend_executor_role(
        {"worker": "w-orch", "title": "Tune pipeline", "goal": "Tune orch step", "access": "edit",
         "difficulty": "high", "allowed_paths": ["scripts/x.py"]},
        queue_state={"cap": 10, "pending": 0}, strategy=loaded,
    )
    assert rec["executor"] == "sol-6.2" and rec["reason"] == "learned_capability_advantage"


# 8. Regression coverage for structured 429 hold, SOL 429 no-retry, queued wait protection, and cross-fleet pool cap
def test_sol62_audit_hardening_guards(env):
    # Queued PENDING worker with free_capacity_wait must NOT trigger premature SOL dispatch
    q_elig = s62.classify_fallback_eligibility(
        {"worker": "w-q", "run_id": "20261201-010101-q-abcdef", "stage": "ACTIVE"},
        {"run_id": "20261201-010101-q-abcdef", "state": "PENDING", "reason": "free_capacity_wait", "holdSeconds": 30},
        {"action": "WAIT_IN_FLIGHT"}, {"effectiveModelCap": 20},
    )
    assert q_elig["eligible"] is False and q_elig["decision"] == "AMBIGUOUS_HOLD"

    # SOL fallback returning HTTP 429 must STOP_NO_RETRY on subsequent tick
    sol_429 = s62.classify_fallback_eligibility(
        {"worker": "w-s", "executor": "sol62_fallback", "stage": "FAIL", "state": "FAILED", "reason": "HTTP 429"},
        {"state": "FAILED", "reason": "HTTP 429"}, {}, {"effectiveModelCap": 0},
    )
    assert sol_429["eligible"] is False and sol_429["decision"] == "STOP_NO_RETRY"

    # Cross-fleet SOL active pool ledger enforces <=5 total even on a second fleet with empty jobs={}
    pool_file = env.tmp / "sol62-active-pool.json"
    for i in range(4):
        s62._update_sol_pool_slot(pool_file, f"fleet-a:w{i}:1", active=True)
    sched = s62.plan_sol62_fallback_schedule(
        [{"jobId": "j1", "worker": "w1", "priority": 0}], jobs={},
        max_sol_fallback=4, dynamic_pool=True, free_ram_fn=lambda: 32.0,
        active_codex_fn=lambda: 0, sol_pool_path=pool_file,
    )
    assert sched["admitted"] == [] and sched["capacity"]["inFlightSolFallback"] == 4

    # Structured httpStatus=429 paired with context_overflow in collect() moves to ACCESS_HOLD (no Devin retry)
    rid = "20261201-030303-ovf-abcdef"
    job = {"worker": "w-ovf", "run_id": rid, "stage": "ACTIVE", "started": True, "access": "read-only", "allowed_paths": []}
    spec = {"worker": "w-ovf", "access": "read-only", "allowed_paths": [], "acceptance": ["ok"]}
    fleet = SimpleNamespace(offload=SimpleNamespace(DEVIN_SUB="fake"), REPO_ROOT=env.repo,
                            run_devin_sub=lambda *a, **kw: {"runs": [{"run_id": rid, "state": "FAILED", "started": True, "terminal": True, "returned": True, "reason": "context_overflow", "httpStatus": 429}], "results": []})
    st_fake = {"store": str(env.store), "contextCatalog": {"models": []}, "solReview": None}
    progress.collect(env.tmp / "m.fleet-progress.json", {"w-ovf": job}, {"w-ovf": spec}, fleet, st_fake, float("inf"), None)
    assert job["stage"] == "ACCESS_HOLD" and job["blockerReason"] == "provider_http_429"


# 9. Regression: stale Devin status_row cannot mask SOL HTTP 429 & atomic mutex blocks 5th concurrent SOL worker
def test_cross_fleet_atomic_sol_cap_and_no_mask_429(env):
    manifest = env.tmp / "rebal-sol429.json"
    rid = "20261201-040404-covf-abcdef"
    manifest.write_text(json.dumps({"fleetId": "f-429", "store": str(env.store), "workers": [{"worker": "w1", "run_id": rid, "access": "read-only"}]}), encoding="utf-8")
    stale_row = {"run_id": rid, "state": "FAILED", "accepted": False, "started": True, "terminal": True, "reason": "context_overflow"}
    sol_calls = []

    def fail_sol_429(*a, **kw):
        sol_calls.append("called")
        return {"ok": False, "accepted": False, "stage": "FAIL", "state": "FAILED", "reason": "HTTP 429", "workerResult": {"model": "gpt-6.2-sol", "effort": "high"}}

    r1 = reb.rebalance_fleet(manifest, apply=True, sol_fallback=True, max_sol_fallback=4, repo_root=env.repo,
                             batch_status_fn=lambda ids: {"ok": True, "results": [stale_row]}, pid_alive_fn=lambda _: False,
                             sol_exec_fn=fail_sol_429, devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "rate_limited"})
    assert len(sol_calls) == 1 and r1["solFallbacks"][0]["reason"] == "HTTP 429"
    r2 = reb.rebalance_fleet(manifest, apply=True, sol_fallback=True, max_sol_fallback=4, repo_root=env.repo,
                             batch_status_fn=lambda ids: {"ok": True, "results": [stale_row]}, pid_alive_fn=lambda _: False,
                             sol_exec_fn=fail_sol_429, devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "rate_limited"})
    assert len(sol_calls) == 1 and r2["solFallbacks"] == [] and r2["actionCounts"].get("STOP_NO_RETRY") == 1
    r2_nosol = reb.rebalance_fleet(manifest, apply=True, sol_fallback=False, repo_root=env.repo,
                                   batch_status_fn=lambda ids: {"ok": True, "results": [stale_row]}, pid_alive_fn=lambda _: False,
                                   delegate_fn=lambda *a, **kw: pytest.fail("Devin respawn must not run after SOL 429"))
    assert r2_nosol["actionCounts"].get("STOP_NO_RETRY") == 1 and r2_nosol["respawns"] == []

    # Real multi-thread Windows file-mutex proof: 5 concurrent jobs -> max 4 workers, 5th deferred, peak concurrent verifiers == 1
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    pool_file = env.store / "sol62-active-pool.json"
    mu, active_v, peak_v, barrier = threading.Lock(), [0], [0], threading.Barrier(4, timeout=5)

    def mt_exec(*a, **kw):
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return {"ok": True, "model": "gpt-6.2-sol", "effort": "high", "sessionDir": "s-w", "threadId": "t-w",
                "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"ok","acceptance":[{"check":"ok","result":"PASS","evidence":"ok"}]}\n```'}

    def mt_verify(*a, **kw):
        with mu:
            active_v[0] += 1
            peak_v[0] = max(peak_v[0], active_v[0])
        time.sleep(0.05)
        with mu:
            active_v[0] -= 1
        return {"ok": True, "model": "gpt-6.2-sol", "effort": "high", "sessionDir": "s-v", "threadId": "t-v",
                "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"ok","evidence":["ok"],"checks":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"ok"}],"defects":[]}\n```'}

    with ThreadPoolExecutor(max_workers=5) as ex:
        res_list = list(ex.map(lambda i: s62.run_sol62_fallback_job(
            {"worker": f"w-{i}", "access": "read-only"}, {}, {"reason": "rate_limited"}, fleet_id=f"fl-{i}",
            store_dir=env.store, repo_root=env.repo, exec_fn=mt_exec, verify_fn=mt_verify,
            pid_alive_fn=lambda _: False, max_sol_workers=4, sol_pool_path=pool_file,
        ), range(5)))
    assert sum(1 for r in res_list if r.get("accepted") is True) == 4
    assert sum(1 for r in res_list if r.get("reason") == "sol62_pool_cap_reached") == 1
    assert peak_v[0] == 1


# 10. Additive verified-win pattern reuse: dedupe, decay, and strict admission
def test_pattern_reuse_verified_wins_dedupe_decay_and_additive_strategy(tmp_path):
    now = datetime.now(timezone.utc)
    traces = tmp_path / "fleet-traces"
    run_dir = traces / "run-a"
    run_dir.mkdir(parents=True)

    def receipt(run_id, attempt, days, **overrides):
        row = {
            "run_id": run_id, "attempt_id": attempt, "outcome": "ok", "accepted": True,
            "acceptanceStatus": "PASS", "verifierPassed": True, "selected_tools": ["playwright"],
            "task_class": "analysis_readonly", "capability": "browser_verify", "access": "read-only",
            "surface": "browser", "verifier_surface": "browser", "browserVerified": True,
            "evidence_ref": "artifact/r1/result.json:1",
            "observedAtUtc": (now - timedelta(days=days)).isoformat(),
        }
        row.update(overrides)
        return row

    recent = receipt("r1", 1, 7)
    rows = [
        recent, dict(recent), receipt("r2", 1, 28),
        receipt("r3", 1, 2, state="NEEDS_CONFIRM"),
        receipt("r4", 1, 2, state="DONE", accepted=None, acceptanceStatus=None, verifierPassed=None),
        receipt("r5", 1, 0, accepted=None, acceptanceStatus=None, verifierPassed=None, role="sol-verifier"),
    ]
    (run_dir / "trace.json").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    reuse = alloc._collect_pattern_reuse(traces, now=now)
    assert reuse["schema"] == alloc.PATTERN_REUSE_SCHEMA
    assert reuse["receiptsRead"] == 6
    assert reuse["duplicateReceiptsSkipped"] == 1
    assert reuse["unverifiedReceiptsSkipped"] == 2
    assert reuse["verifiedReceipts"] == 3
    arm = reuse["arms"]["tool:playwright"]
    assert arm["verifiedWins"] == 3
    assert arm["effectiveWins"] == pytest.approx((0.5 ** 0.5) + (0.5 ** 2.0) + 1.0, rel=1e-3)
    assert 0.0 < arm["positiveBoost"] <= 18.0
    assert arm["evidenceRefs"] == ["artifact/r1/result.json:1"]
    assert len(arm["contexts"]) == 1

    store = CapabilityStore(store_path=tmp_path / "capability_store.json")
    strategy = alloc.derive_allocation_strategy(store, traces_dir=traces)
    assert strategy["schema"] == alloc.STRATEGY_SCHEMA
    assert "taskClasses" in strategy and "effortPolicies" in strategy
    assert strategy["patternReuse"]["arms"]["tool:playwright"]["verifiedWins"] == 3


def test_file_and_function_budgets():
    for rel in ("scripts/orch/dyn/adaptive_allocator.py", "scripts/test_dynamic_devin20_sol5_orchestration.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert len(src.splitlines()) <= 500, rel
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.end_lineno - node.lineno <= 60, f"{rel}:{node.name}"
