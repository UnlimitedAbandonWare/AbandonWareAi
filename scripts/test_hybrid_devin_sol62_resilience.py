#!/usr/bin/env python3
"""End-to-end verification for hybrid Devin (10..20) + SOL 6.2 (2..5) resilience."""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sys
import threading
import time
from types import SimpleNamespace

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402
import devin_fleet_supervisor_helper as supervisor  # noqa: E402
import devin_orch_router as router  # noqa: E402
import sol62_fallback_executor as s62  # noqa: E402
from scripts.orch.dyn import continuity_handoff as ch  # noqa: E402
from scripts.orch.dyn import hybrid_router as hr  # noqa: E402
from scripts.orch.dyn import resilience_governor as gov  # noqa: E402


@pytest.fixture
def env(tmp_path: Path):
    store = tmp_path / "coord-store"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    for i in range(1, 8):
        (repo / "scripts" / f"m{i}.py").write_text(f"VAL = {i}\n", encoding="utf-8")
    return SimpleNamespace(tmp=tmp_path, store=store, repo=repo)


def _ok_sol_exec(label="fixed"):
    def _fn(prompt, **kw):
        return {
            "ok": True, "model": kw.get("model", "gpt-6.2-sol"), "effort": kw.get("effort", "high"),
            "sessionDir": f"s-exec-{label}", "threadId": f"t-exec-{label}",
            "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"completed cleanly","acceptance":[{"check":"verify -> exit 0","result":"PASS","evidence":"ok"}]}\n```',
        }
    return _fn


def _ok_sol_verify(label="ver", *, session_dir: str | None = None, thread_id: str | None = None):
    def _fn(prompt, **kw):
        m = re.search(r"## Acceptance Checks to Independently Verify\n(.*?)(?:\n\n|$)", str(prompt or ""), re.S)
        checks_raw = [ln[2:].strip() for ln in (m.group(1).splitlines() if m else []) if ln.startswith("- ")] or ["verify -> exit 0"]
        payload = {
            "verdict": "PASS",
            "summary": "verified",
            "evidence": ["ok:1"],
            "checks": [{"check": c, "result": "PASS", "evidence": "ok:1"} for c in checks_raw],
            "defects": [],
        }
        return {
            "ok": True, "model": kw.get("model", "gpt-6.2-sol"), "effort": kw.get("effort", "high"),
            "sessionDir": session_dir or f"s-ver-{label}", "threadId": thread_id or f"t-ver-{label}",
            "lastMessage": "SOL62_VERIFY_JSON\n```json\n" + json.dumps(payload) + "\n```",
        }
    return _fn


def _make_fleet(repo: Path, store: Path, status_rows=None, delegate_fn=None):
    class FakeFleet:
        MAX_WORKERS, DEFAULT_TTL_SEC, DEFAULT_STORE, REPO_ROOT = 20, 3600, store, repo
        offload = SimpleNamespace(DEVIN_SUB="fake")
        @staticmethod
        def validate_plan(specs, auto_route=True):
            return [{"index": i, "context": s.get("context", ""), **s, "priority": s.get("priority", 2), "difficulty": s.get("difficulty", "low"), "model": "swe-2-1-max"} for i, s in enumerate(specs)], [], []
        @staticmethod
        def run_devin_sub(argv, devin_sub=None, timeout=180):
            if argv[0] == "status":
                return {"ok": True, "runs": list(status_rows or [])}
            return {"ok": True, "results": []}
        @staticmethod
        def _claim_and_delegate(spec, args):
            return delegate_fn(spec, args) if delegate_fn else {"ok": True, "run_id": f"brief-{abs(hash(spec['worker'])) % (10**24):024d}", "state": "PENDING"}
    return FakeFleet


def _progress_args(plan: Path, manifest: Path, **kw):
    base = dict(
        plan=str(plan), manifest=str(manifest), slots=None, admission_slots=None, store=None,
        watch_sec=0, interval=60, max_interval=120, auto_finalize=False, agy_intake=False,
        handoff_only=False, take_handoff=False, handoff_ref=None, instruction_ref=None,
        sol_review=None, sol_on_rate_limit=False, auto_sol_fallback=True, max_sol_fallback=4,
        dynamic_sol_pool=True, hybrid_resilience=True, enable_bundling=True, no_bundling=False,
        _free_ram_fn=lambda: 24.0, _active_codex_fn=lambda: 0, _cpu_percent_fn=lambda: 25.0,
        _host_resources_fn=lambda: {"cpuPercent": 25.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_01_normal_devin_parallel_20_and_hybrid_profile(env):
    cb = gov.DevinCircuitBreaker(env.store)
    cb_eval = cb.evaluate(live_capacity={"effectiveModelCap": 20}, host_resources={"cpuPercent": 20.0, "freeRamGB": 80.0})
    tasks = [{"worker": f"w{i:02d}", "title": f"Edit m{i}", "goal": f"Update scripts/m{i}.py", "access": "edit", "allowed_paths": [f"scripts/m{i}.py"], "acceptance": ["pytest -> exit 0"]} for i in range(1, 21)]
    pool = hr.compute_hybrid_pool_plan(devin_circuit=cb_eval, live_capacity={"effectiveModelCap": 20}, host_resources={"cpuPercent": 20.0, "freeRamGB": 80.0}, ready_tasks=tasks, fallback_candidates=[])
    assert pool["mode"] == "HYBRID_NORMAL"
    assert pool["devinTargetBand"] == [10, 20] and pool["solTargetBand"] == [2, 5]
    assert pool["devinAdmitSlots"] == 20 and pool["solWorkerLimit"] == 0
    routes = [router.recommend_hybrid_route(t, pool_plan=pool, devin_circuit=cb_eval) for t in tasks]
    assert all(r["executor"] == "devin" and len(r["factors"]) == 8 for r in routes)


@pytest.mark.parametrize("default_cap", [0, 12])
def test_progress_probes_selected_model_and_skips_blocked_ready_work(env, monkeypatch, default_cap):
    plan = env.tmp / "model.plan.json"
    manifest = env.tmp / "model.fleet-progress.json"
    tasks = [{"worker": name, "goal": "Run the scoped offline regression checks", "access": "read-only",
              "allowed_paths": [], "acceptance": ["offline checks pass"]}
             for name in ("held", "eligible")]
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    delegated = []
    fleet = _make_fleet(env.repo, env.store, delegate_fn=lambda spec, _: delegated.append(spec["model"]) or
                        {"ok": True, "run_id": "brief-111111111111111111111111", "state": "PENDING"})
    validate = fleet.validate_plan

    def plan_models(specs, auto_route=True):
        norms, issues, conflicts = validate(specs, auto_route=auto_route)
        norms[0]["modelBlocked"] = "outside_free_pool_blocked"
        norms[1]["model"] = "swe-2-max"
        return norms, issues, conflicts

    observed = []

    def capacity(*, model=None):
        observed.append(model)
        if model == "swe-2-max":
            return {"effectiveModelCap": 12, "reason": "canonical_ramp"}
        return {"effectiveModelCap": default_cap, "reason": "configured_primary"}

    monkeypatch.setattr(fleet, "validate_plan", plan_models)
    monkeypatch.setattr(supervisor, "read_live_dispatcher_capacity", capacity)
    state = progress.tick(manifest, _progress_args(plan, manifest, auto_sol_fallback=False), fleet)
    assert observed == ["swe-2-max"]
    assert delegated == ["swe-2-max"]
    assert state["jobs"]["held"]["stage"] == "READY"
    assert state["jobs"]["held"]["blockerReason"] == "outside_free_pool_blocked"
    assert state["jobs"]["eligible"]["stage"] == "ACTIVE"


@pytest.mark.parametrize(("receipt", "expected_class"), [
    ({"reason": "auth_no_retry: 429", "retryAfterSec": 45}, "RATE_LIMIT"),
    ({"reason": "auth_no_retry: 401"}, "AUTH_ERROR"),
    ({"reason": "auth_no_retry: 403"}, "AUTH_ERROR"),
    ({"httpStatus": 429, "reason": "auth_no_retry", "retryAfterSec": 45}, "RATE_LIMIT"),
    ({"httpStatus": 403, "reason": "rate_limited"}, "AUTH_ERROR"),
])
def test_bridge_stop_status_identifies_failure_without_retry(receipt, expected_class):
    diag = gov.classify_failure({"state": "FAILED", **receipt})

    assert diag["failureClass"] == expected_class
    assert diag["retryDevin"] is False
    assert diag["retryAfterSec"] == (45 if expected_class == "RATE_LIMIT" else None)


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("receipt", [
    {"httpStatus": 429, "retryAfterSec": 45},
    {"statusCode": "429", "headers": {"Retry-After": "45"}},
    {"dispatchReceipt": {"http_status": 429, "retryAfter": "45"}},
])
def test_registration_429_before_callback(monkeypatch, parallel, receipt):
    import devin_fleet_orchestrate as fleet
    import devin_fleet_parallel_ext as ext
    task = dict(worker="w", index=0, title="one", goal="offline only", access="read-only",
                acceptance=["unit check"], allowed_paths=[], context="")
    result = dict(ok=False, subRunId="registered", state="BLOCKED", reason="auth_no_retry", **receipt)
    monkeypatch.setattr(fleet, "run_devin_sub", lambda *a, **k: result)
    callbacks = []
    args = SimpleNamespace(dry_run=False, force=False, devin_sub=None,
                           on_legacy_registration=lambda row: callbacks.append(row.copy()))
    row = ext.parallel_claim_and_delegate([task], args)[0] if parallel else fleet._claim_and_delegate(task, args)
    assert callbacks == [row] and row["run_id"] == "registered"
    assert callbacks[0]["httpStatus"] == 429 and row["retryAfterSec"] == 45
    assert row["reason"] == "auth_no_retry" and gov.classify_failure(row)["failureClass"] == "RATE_LIMIT"
    assert not ({"headers", "dispatchReceipt"} & row.keys())


@pytest.mark.parametrize("count", [1, 5, 10, 20])
def test_offline_registrations_including_two_windows(monkeypatch, count):
    from concurrent.futures import ThreadPoolExecutor
    import devin_fleet_orchestrate as fleet
    import devin_fleet_parallel_ext as ext
    ids, callbacks = [], []
    windows = 2 if count == 20 else 1
    start = threading.Barrier(windows, timeout=10)

    def submit(argv, *args, **kwargs):
        worker = argv[argv.index("--title") + 1]
        if worker in ("w0", "w10"):
            start.wait()
        ids.append(worker)
        return dict(ok=True, run_id=worker, state="RUNNING" if worker == "w0" else "PENDING")

    monkeypatch.setattr(fleet, "run_devin_sub", submit)
    tasks = [dict(worker=f"w{i}", index=i, title=f"w{i}", goal="offline", access="read-only",
                  acceptance=["check"], allowed_paths=[], context="") for i in range(count)]
    with ThreadPoolExecutor(max_workers=windows) as pool:
        groups = list(pool.map(lambda g: ext.parallel_delegate(g, on_registration=callbacks.append),
                               [tasks[k:k + 10] for k in range(0, count, 10)]))
    assert [row["run_id"] for group in groups for row in group] == [t["worker"] for t in tasks]
    assert len(ids) == len(set(ids)) == len(callbacks) == count
    assert groups[0][0]["state"] == "RUNNING"


def test_provider_deadlines_and_resource_holds(env):
    now = 1700000000
    receipt = {"httpStatus": 429, "state": "DELIVERY_UNKNOWN", "reason": "auth_no_retry",
               "headers": {"retry-after": "Tue, 14 Nov 2023 22:14:05 GMT"}}
    diag = gov.classify_failure(receipt, now_epoch=now)
    assert diag["failureClass"] == "RATE_LIMIT" and diag["retryAfterSec"] == 45
    assert gov.classify_failure({"httpStatus": 429})["retryAfterSec"] is None
    cb = gov.DevinCircuitBreaker(env.store)
    both = dict(receipt, cooldownUntilUtc="2023-11-14T22:16:20Z")
    cap = {"cooldownUntilUtc": both["cooldownUntilUtc"]}
    assert gov.classify_failure(receipt, devin_capacity=cap, now_epoch=now)["retryAfterSec"] == 180
    cb.record_failure(gov.classify_failure(both, now_epoch=now), now_epoch=now)
    cb.record_failure(diag, now_epoch=now + 1)
    assert gov.DevinCircuitBreaker(env.store).load(now_epoch=now + 46)["openUntilEpoch"] >= now + 180
    for code in (401, 403):
        auth = gov.classify_failure(dict(receipt, httpStatus=code))
        assert auth["failureClass"] == "AUTH_ERROR"
        cb.record_failure(auth, now_epoch=now + 50)
        assert cb.record_failure(diag, now_epoch=now + 51)["authHold"]
    for why in ("lowmem", "cpu_wait", "cap", "free_capacity_wait", "delivery_unknown"):
        cap = dict(effectiveModelCap=0, reason=why)
        assert gov.classify_failure({"state": "PENDING", "reason": why}, devin_capacity=cap)["failureClass"] != "RATE_LIMIT"


def test_rate_floor_survives_transient_failures_and_restarts(env):
    cb = gov.DevinCircuitBreaker(env.store, failure_threshold=2)
    now = 1700000000
    signal = gov.classify_failure({"httpStatus": 429, "retryAfterSec": 172800}, now_epoch=now)
    cb.record_failure(signal, now_epoch=now)
    for second in (1, 2):
        cb.record_failure(gov.classify_failure({"reason": "read_timeout"}), now_epoch=now + second)
    saved = cb.load(now_epoch=now + 3)
    assert saved["openReason"] == "rate_limit" and saved["openUntilEpoch"] >= now + 172800
    assert cb.evaluate(now_epoch=now + 90000)["admitCap"] == 0


@pytest.mark.parametrize("code", [401, 403, 429])
def test_installed_bound_terminal_signal(tmp_path, code):
    import datetime
    import devin_offload_cli as offload
    path = Path(offload.DEVIN_SUB)
    if not path.is_file():
        pytest.skip("installed Windows bridge unavailable")
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names = {"_provider_fields", "_bound_provider_stop", "_parse_utc_ts", "bound_process_exit"}
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    events = {}
    ns = dict(os=os, re=re, datetime=datetime, rjson=lambda path, *a: events.get(Path(path).name))
    exec(compile(tree, str(path), "exec"), ns)
    exit_doc = dict(confirmed=True, scope="launched_process", pid=123)
    events["runner-summary.json"] = dict(runId="native", launchedPid=123, processExit=exit_doc)
    events["run.json"] = dict(runId="native", pid=123, endedAt="now", scope="devin-dispatch",
                              processExit=exit_doc, launchObservation=dict(confirmed=True, state="started"))
    stop = dict(generation="gen", runId="native", releaseRunLock=True, processExitConfirmed=True,
                providerFailure="rate_limit" if code == 429 else "auth", httpStatus=code,
                resetUntilUtc="2026-12-25T00:00:45Z")
    events["dispatch-stop.json"] = stop
    rec = dict(id="registered", state="NEEDS_CONFIRM", runDir=str(tmp_path), dispatchReceipt={"generation": "gen"})
    fields = ns["_provider_fields"](rec)
    assert fields == {"httpStatus": code, "resetUntilUtc": stop["resetUntilUtc"]}
    stop.pop("httpStatus")
    assert ns["_provider_fields"](rec) == {"resetUntilUtc": stop["resetUntilUtc"]}
    stop["httpStatus"] = code
    stop["generation"] = "foreign"
    assert not ns["_provider_fields"](rec)
    stop.update(generation="gen", runId="foreign")
    assert not ns["_provider_fields"](rec)


def test_installed_bridge_no_replay_or_header_leak():
    import devin_offload_cli as offload
    path = Path(offload.DEVIN_SUB)
    if not path.is_file():
        pytest.skip("installed Windows bridge unavailable")
    # Exercise only definitions against synthetic receipts. No ticker or CLI.
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    names = {"start_devin", "brief_receipt", "_provider_fields", "_bound_provider_stop"}
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = dict(re=re, cfg=lambda: {}, DEVIN_DISPATCH="fixture", fence_rate_limit_replay=lambda rec: False,
              _resolve_requested_model=lambda *a, **k: ("fixture", None), last_json=json.loads,
              run_ps1=lambda argv: json.dumps(reply), rec_path=lambda rid: rid, log=lambda *a: None,
              FREE_ADMISSION_WAIT={"cap"}, _parse_utc_ts=lambda _: None, time=time)
    exec(compile(tree, str(path), "exec"), ns)
    for code in (429, 401, 403):
        reply = dict(ok=False, httpStatus=code, reason="cap", headers={"Retry-After": "45", "other": "discard"})
        rec = ns["start_devin"](dict(id="rid", brief="fixture"))
        view = ns["brief_receipt"](rec)
        assert view["state"] == "BLOCKED" and view["httpStatus"] == code and view["reason"] == "cap"
        assert view["retryAfter"] == "45" and "headers" not in view
    for why in ("cap", "cpu_wait", "lowmem"):
        assert "httpStatus" not in ns["_provider_fields"]({"reason": why})


def test_02_partial_rate_limit_retry_after_jitter_and_live_preservation(env):
    diag = gov.classify_failure({"state": "FAILED", "httpStatus": 429, "reason": "Retry-After: 45"})
    assert diag["failureClass"] == "RATE_LIMIT" and diag["retryDevin"] is False and diag["tripCircuit"] is True
    assert diag["retryAfterSec"] == 45.0
    bo = gov.compute_backoff_delay("RATE_LIMIT", retry_after_sec=diag["retryAfterSec"], rng=random.Random(7))
    assert bo["retryAllowed"] is False and bo["cooldownWaitSec"] >= 45.0 and bo["jitterSec"] > 0.0

    # Live running Devin session stays undisturbed while rate-limited job triggers SOL 6.2
    elig_live = s62.classify_fallback_eligibility({"worker": "w-live", "stage": "ACTIVE", "started": True}, {"state": "RUNNING", "started": True}, {"pidAlive": True}, {"effectiveModelCap": 4})
    assert elig_live["decision"] == "AMBIGUOUS_HOLD" and elig_live["eligible"] is False
    elig_429 = s62.classify_fallback_eligibility({"worker": "w-429", "stage": "ACCESS_HOLD", "blockerReason": "rate_limited"}, {"state": "FAILED", "httpStatus": 429, "reason": "Retry-After: 45"}, {}, {"effectiveModelCap": 4})
    assert elig_429["decision"] == "EXECUTE_SOL62_FALLBACK" and elig_429["detailedFailureClass"] == "RATE_LIMIT"


@pytest.mark.parametrize("report_members", [True, False])
def test_03_total_devin_outage_and_auth_hold_sol62_takeover(env, report_members):
    plan = env.tmp / "outage.plan.json"
    manifest = env.tmp / "outage.fleet-progress.json"
    tasks = [{"worker": f"t{i}", "goal": f"Update scripts/m{i}.py cleanly", "access": "edit", "allowed_paths": [f"scripts/m{i}.py"], "acceptance": [f"check {i} -> exit 0"], "priority": 2} for i in range(1, 7)]
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")

    cb = gov.DevinCircuitBreaker(env.store)
    cb.record_failure(gov.classify_failure({"state": "FAILED", "httpStatus": 401, "reason": "unauthorized"}), worker="t1")
    devin_delegates, sol_exec_calls, sol_ver_calls = [], [], []

    def bundle_exec(prompt, **kw):
        sol_exec_calls.append(prompt)
        members = {}
        if report_members:
            for worker, check in re.findall(r"- Job `([^`]+)`[^\n]*\n  Checks: ([^\n]+)", prompt):
                members[worker] = {"status": "DONE", "acceptance": [
                    {"check": check, "result": "PASS", "evidence": "fixture result"},
                ]}
        return {
            "ok": True, "model": "gpt-6.2-sol", "effort": kw.get("effort", "medium"),
            "sessionDir": f"s-b-{len(sol_exec_calls)}", "threadId": f"t-b-{len(sol_exec_calls)}",
            "lastMessage": "SOL62_BUNDLE_RESULT_JSON\n```json\n"
                           + json.dumps({"status": "DONE", "summary": "bundled", "members": members}) + "\n```",
        }

    fleet = _make_fleet(env.repo, env.store, delegate_fn=lambda s, a: devin_delegates.append(s) or {"ok": False})
    args = _progress_args(plan, manifest, _devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "auth_hold"}, _sol_exec_fn=bundle_exec, _sol_verify_fn=lambda p, **kw: sol_ver_calls.append(p) or _ok_sol_verify(len(sol_ver_calls))(p, **kw))
    st = progress.tick(manifest, args, fleet)
    assert devin_delegates == []
    assert len(sol_exec_calls) == 2  # 6 small tasks bundled into 2 SOL 6.2 sessions (max 3/bundle)!
    assert len(sol_ver_calls) == (2 if report_members else 0)
    assert all(j["stage"] == ("PASS" if report_members else "FAIL")
               and j["executor"] == "sol62_fallback" for j in st["jobs"].values())


def test_bundle_waiting_for_sol_slot_keeps_members_ready(env, monkeypatch):
    plan = env.tmp / "saturated.plan.json"
    manifest = env.tmp / "saturated.fleet-progress.json"
    tasks = [{"worker": f"t{i}", "goal": f"Update scripts/m{i}.py cleanly",
              "access": "edit", "allowed_paths": [f"scripts/m{i}.py"],
              "acceptance": [f"check {i} -> exit 0"], "priority": 2} for i in (1, 2)]
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    monkeypatch.setattr(s62, "_try_acquire_sol_pool_slot", lambda *args, **kwargs: False)
    def unexpected_execution(*args, **kwargs):
        pytest.fail("no SOL execution without a reserved slot")

    fleet = _make_fleet(env.repo, env.store)
    args = _progress_args(plan, manifest, _sol_exec_fn=unexpected_execution,
                          _devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "account_cooldown_wait"})
    progress.tick(manifest, args, fleet)
    jobs = json.loads(manifest.read_text(encoding="utf-8"))["jobs"]
    assert all(job["stage"] == "READY" and job.get("executor") is None and job.get("solFallbackPid") is None
               and job.get("blockerReason") == "sol62_pool_cap_reached" for job in jobs.values())


@pytest.mark.parametrize("delivery", ["finished", "unreadable", "timeout", "verifier_timeout", "verifier_busy"])
def test_same_plan_runs_independent_read_only_sol_checks_together(env, delivery):
    plan = env.tmp / "parallel.plan.json"
    manifest = env.tmp / "parallel.fleet-progress.json"
    tasks = [{"worker": worker, "goal": f"Check {worker}", "access": "read-only", "allowed_paths": [],
              "acceptance": ["verify -> exit 0"], "priority": 0} for worker in ("first", "second", "dependent", "repair")]
    tasks[2]["after"] = ["first"]
    tasks[3]["on_failure"] = ["first"]
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    barrier = threading.Barrier(2, timeout=2)
    entered = []

    def worker(prompt, **kw):
        worker_line = prompt.splitlines()[0]
        entered.append(worker_line)
        barrier.wait()
        if worker_line.endswith("-first"):
            if delivery == "unreadable":
                raise RuntimeError("delivery unresolved")
            if delivery == "timeout":
                return {"ok": False, "timedOut": True, "reason": "timeout_after_180s", "threadId": "old-thread"}
        return _ok_sol_exec(worker_line)(prompt, **kw)

    def verify(prompt, **kw):
        if prompt.splitlines()[0].endswith("-first"):
            if delivery == "verifier_timeout":
                return {"ok": False, "timedOut": True, "reason": "timeout_after_180s"}
            if delivery == "verifier_busy":
                return {"ok": False, "reason": "sol_verifier_slot_busy"}
        return _ok_sol_verify()(prompt, **kw)

    args = _progress_args(plan, manifest, enable_bundling=False, no_bundling=True,
                          _devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
                          _sol_exec_fn=worker, _sol_verify_fn=verify)
    state = progress.tick(manifest, args, _make_fleet(env.repo, env.store))
    assert len(entered) == 2
    assert {name: job["stage"] for name, job in state["jobs"].items()} == {
        "first": "PASS" if delivery == "finished" else "SOL_DELIVERY_HOLD", "second": "PASS",
        "dependent": "READY", "repair": "READY",
    }
    if delivery != "finished":
        after = progress.tick(manifest, args, _make_fleet(env.repo, env.store))
        assert after["jobs"]["first"]["stage"] == "SOL_DELIVERY_HOLD"
        assert after["jobs"]["second"]["stage"] == "PASS"
        assert after["jobs"]["repair"]["stage"] == "READY"
        assert len(entered) == 2


def test_04_abrupt_devin_session_interruption_recovery(env, monkeypatch):
    target_rel = "scripts/m1.py"
    (env.repo / target_rel).write_text("VAL = 999  # partial Devin edit\n", encoding="utf-8")
    rid = "20261202-010101-dead-abcdef"
    store = coord.Store(env.store)
    probe_pid = coord.pid_state
    monkeypatch.setattr(coord, "pid_state", lambda pid: ("exited", None) if pid == 999999 else probe_pid(pid))
    prior, rc = coord.cmd_claim_edit(store, SimpleNamespace(worker="w-int", path=[target_rel], pid=999999, ttl_sec=600, run_id=rid))
    assert rc == 0
    manifest = env.tmp / "int.fleet-progress.json"
    plan = env.tmp / "int.plan.json"
    plan.write_text(json.dumps({"tasks": [{"worker": "w-int", "goal": "Finish scripts/m1.py", "access": "edit", "allowed_paths": [target_rel], "acceptance": ["pytest -> exit 0"]}]}), encoding="utf-8")
    ns = "fc-" + hashlib.sha256(os.path.normcase(str(manifest.resolve())).encode()).hexdigest()[:16]
    manifest.write_text(json.dumps({
        "schema": progress.SCHEMA, "planSha256": hashlib.sha256(plan.read_bytes()).hexdigest(), "slots": 5, "store": str(env.store),
        "workers": [{"worker": "w-int", "run_id": rid, "access": "edit", "allowed_paths": [target_rel], "claim": prior["claim"], "replaceCount": 1}],
    }), encoding="utf-8")
    diag = gov.classify_failure({"state": "RUNNING", "started": True, "reason": "exited_unverified"}, pid_alive=False)
    assert diag["failureClass"] == "SESSION_INTERRUPTED" and diag["requireDeadPidAndLeaseRelease"] is True
    res = reb.rebalance_fleet(
        manifest, apply=True, sol_fallback=True, max_sol_fallback=2, repo_root=env.repo,
        batch_status_fn=lambda ids: {"ok": True, "results": [{"run_id": rid, "state": "FAILED", "accepted": False, "started": True, "terminal": True, "reason": "exited_unverified"}]},
        pid_alive_fn=lambda _: False, sol_exec_fn=_ok_sol_exec("int"), sol_verify_fn=_ok_sol_verify("int"),
        devin_capacity_fn=lambda: {"effectiveModelCap": 5, "reason": "configured_ceiling"},
    )
    assert res["solFallbacks"][0]["accepted"] is True
    assert "partial Devin edit" in (env.repo / target_rel).read_text(encoding="utf-8")
    with store.mutex():
        assert store.load()["claims"] == []


def test_05_sol62_fallback_and_independent_sol2_verification_plus_non_sol_fallback_exited(env):
    elig_mcp = s62.classify_fallback_eligibility(
        {"worker": "w-mcp", "stage": "NO_RESULT"},
        {"state": "NEEDS_CONFIRM", "reason": "fallback_exited", "fallback": {"provider": "mcp_cli", "exit": 1}},
        {"pidAlive": False}, {"effectiveModelCap": 4},
    )
    assert elig_mcp["eligible"] is True and elig_mcp["decision"] == "EXECUTE_SOL62_FALLBACK"
    assert elig_mcp["detailedFailureClass"] == "DISPATCH_FAILURE"

    same = s62.run_sol62_fallback_job(
        {"worker": "w-same", "access": "read-only"}, {}, {"reason": "non_sol_fallback_exited:mcp_cli"},
        fleet_id="f5", store_dir=env.store, repo_root=env.repo,
        exec_fn=_ok_sol_exec("same"),
        verify_fn=_ok_sol_verify("same", session_dir="s-exec-same", thread_id="t-exec-same"),
        pid_alive_fn=lambda _: False,
    )
    assert same["accepted"] is False and same["verification"]["independentSession"] is False

    ind = s62.run_sol62_fallback_job(
        {"worker": "w-ind", "access": "read-only"}, {}, {"reason": "non_sol_fallback_exited:mcp_cli"},
        fleet_id="f5", store_dir=env.store, repo_root=env.repo,
        exec_fn=_ok_sol_exec("w"), verify_fn=_ok_sol_verify("v"), pid_alive_fn=lambda _: False,
    )
    assert ind["accepted"] is True and ind["verification"]["independentSession"] is True


def test_06_sol62_capacity_scarcity_priority_and_dag_reordering(env):
    deps = {"p3_leaf": {}, "p1_root": {}, "p1_child": {"p1_root": "PASS"}, "p0_crit": {}}
    cands = [
        {"jobId": "p3_leaf", "worker": "p3_leaf", "priority": 3, "downstreamUnblockCount": 0},
        {"jobId": "p1_root", "worker": "p1_root", "priority": 1, "downstreamUnblockCount": 1},
        {"jobId": "p0_crit", "worker": "p0_crit", "priority": 0, "downstreamUnblockCount": 0},
    ]
    sched = s62.plan_sol62_fallback_schedule(
        cands, jobs={}, dependencies=deps, max_sol_fallback=2, reserve_verifier_slots=1,
        active_codex_fn=lambda: 0, free_ram_fn=lambda: 24.0, sol_pool_path=env.store / "sol62-active-pool.json",
    )
    assert [a["jobId"] for a in sched["admitted"]] == ["p0_crit", "p1_root"]
    assert [d["jobId"] for d in sched["deferred"]] == ["p3_leaf"]
    assert sched["deferred"][0]["waitReason"] == "sol62_capacity_serialized"


def test_07_gradual_devin_recovery_reallocation_without_disrupting_active_sol(env):
    cb = gov.DevinCircuitBreaker(env.store, stage_dwell_sec=0.0, min_clean_per_stage=2)
    t0 = 1_700_000_000.0
    cb.record_failure(gov.classify_failure({"state": "FAILED", "httpStatus": 429, "reason": "Retry-After: 30"}, now_epoch=t0), now_epoch=t0, rng=random.Random(1))
    assert cb.evaluate(now_epoch=t0 + 5.0, live_capacity={"effectiveModelCap": 0})["admitCap"] == 0
    half = cb.evaluate(now_epoch=t0 + 60.0, live_capacity={"effectiveModelCap": 20})
    assert half["circuitState"] == "HALF_OPEN" and half["admitCap"] == 1
    assert cb.mark_probe_dispatched("probe-w1", now_epoch=t0 + 60.0) is True
    assert cb.mark_probe_dispatched("probe-w2", now_epoch=t0 + 60.0) is False  # Single-probe fence!
    cb.record_success(worker="probe-w1", now_epoch=t0 + 70.0)
    ev1 = cb.evaluate(now_epoch=t0 + 71.0, live_capacity={"effectiveModelCap": 20})
    assert ev1["circuitState"] == "CLOSED" and ev1["rampStage"] == 2
    cb.record_success(worker="w2", now_epoch=t0 + 72.0)
    ev2 = cb.evaluate(now_epoch=t0 + 73.0, live_capacity={"effectiveModelCap": 20})
    assert ev2["rampStage"] == 4

    pool = hr.compute_hybrid_pool_plan(devin_circuit=ev2, live_capacity={"effectiveModelCap": 20}, ready_tasks=[{"worker": "r1"}], fallback_candidates=[])
    keep = router.recommend_hybrid_route({"worker": "t-sol", "access": "read-only"}, pool_plan=pool, devin_circuit=ev2, job_state={"executor": "sol62_fallback", "stage": "ACTIVE"})
    assert keep["executor"] == "keep_sol62"


@pytest.mark.parametrize("claim_conflict", [True, False])
def test_half_open_probe_releases_only_after_confirmed_pre_dispatch_conflict(env, claim_conflict):
    cb = gov.DevinCircuitBreaker(env.store)
    cb.record_failure({"failureClass": "RATE_LIMIT", "retryAfterSec": 10}, now_epoch=time.time() - 60)
    attempts = []

    def delegate(spec, args):
        attempts.append(spec["worker"])
        if spec["worker"] == "w-first":
            if claim_conflict:
                return {"claimStatus": "conflict", "reason": "claim_conflict:overlap", "delegated": False}
            return {"claimStatus": "claimed", "reason": "devin_sub_no_json", "delegated": False}
        return {"state": "PENDING", "run_id": "brief-222222222222222222222222"}

    specs = [(worker, {"worker": worker, "access": "edit", "context": "", "allowed_paths": [f"scripts/m{i}.py"]})
             for i, worker in enumerate(("w-first", "w-next"), start=1)]
    jobs = {name: {**spec, "stage": "READY"} for name, spec in specs}
    state = {"hybridResilience": True, "store": str(env.store), "slots": 2}
    fleet = _make_fleet(env.repo, env.store, delegate_fn=delegate)
    progress.submit(env.tmp / "probe.json", state, jobs, specs, {name: {} for name in jobs}, fleet, time.monotonic() + 120)

    if claim_conflict:
        assert attempts == ["w-first", "w-next"]
        assert jobs["w-first"]["stage"] == "CLAIM_WAIT"
        assert jobs["w-next"]["stage"] == "ACTIVE"
        assert cb.load()["halfOpenProbeWorker"] == "w-next"
    else:
        assert attempts == ["w-first"]
        assert jobs["w-first"]["stage"] == "SUBMITTING"
        assert jobs["w-next"]["stage"] == "READY"
        assert cb.load()["halfOpenProbeWorker"] == "w-first"


def test_08_bidirectional_context_and_source_preservation(env):
    target_rel = "scripts/m2.py"
    ho_in = s62.build_sol62_handoff_packet(
        {"worker": "w-bi", "run_id": "20261202-020202-bi-123456", "access": "edit", "allowed_paths": [target_rel], "completedChecks": ["check-1 -> exit 0"], "retryHistory": [{"class": "RATE_LIMIT", "reason": "429"}]},
        {"state": "FAILED", "httpStatus": 429}, {"failureClass": "RATE_LIMIT", "reason": "http_429"},
        plan_worker={"worker": "w-bi", "goal": "Fix m2 cleanly", "access": "edit", "allowed_paths": [target_rel], "acceptance": ["check-1 -> exit 0", "check-2 -> exit 0"]},
        repo_root=env.repo,
    )
    assert ho_in["direction"] == "devin_to_sol62"
    assert ho_in["completedChecks"] == []
    assert ho_in["remainingAcceptance"] == ["check-1 -> exit 0", "check-2 -> exit 0"]
    assert ho_in["retryHistory"] and ho_in["nextStep"] and ho_in["ownership"]["conflictGuardPaths"] == [target_rel]

    # SOL 6.2 -> Devin refuses edit handoff if leaseReleased=False, succeeds once released
    with pytest.raises(ValueError, match="sol62_lease_not_released"):
        s62.handoff_sol62_to_devin({"worker": "w-bi", "access": "edit", "allowed_paths": [target_rel]}, fleet_id="f8", store_dir=env.store, repo_root=env.repo, lease_released=False)
    (env.repo / target_rel).write_text("VAL = 200\n", encoding="utf-8")
    rev = s62.handoff_sol62_to_devin(
        {"worker": "w-bi", "run_id": "20261202-020202-bi-123456", "access": "edit",
         "allowed_paths": [target_rel], "executor": "sol62_fallback"},
        fleet_id="f8", job_id="w-bi",
        status_row={"run_id": "20261202-020202-bi-123456", "state": "FAILED", "terminal": True},
        plan_worker={"worker": "w-bi", "goal": "Finish m2", "access": "edit", "allowed_paths": [target_rel], "acceptance": ["check-1 -> exit 0", "check-2 -> exit 0"]},
        completed_checks=["check-1 -> exit 0"], next_step="Run check-2 -> exit 0",
        store_dir=env.store, repo_root=env.repo, lease_released=True,
    )
    spec = rev["devinSpec"]
    assert spec["model"] == "swe-2-1-max" and spec["acceptance"] == ["check-1 -> exit 0", "check-2 -> exit 0"]
    assert "replaces=20261202-020202-bi-123456" in spec["context"]
    assert len(spec["context"]) <= 1200 and hashlib.sha256((env.repo / target_rel).read_bytes()).hexdigest()[:12] in spec["context"]


@pytest.mark.parametrize("observed", [{}, {"run_id": "20261202-020202-bi-123456", "state": "DELIVERY_UNKNOWN"}])
def test_reverse_handoff_requires_current_delivery_resolution(env, observed):
    rid = "20261202-020202-bi-123456"
    packet = ch.build_handoff_packet(
        direction="sol62_to_devin", fleet_id="proof", job_id="w", repo_root=env.repo,
        worker_entry={"worker": "w", "run_id": rid, "state": "DONE"},
        status_row=observed,
        lease_released=True,
    )
    with pytest.raises(ValueError, match="delivery_unreconciled"):
        ch.build_sol62_to_devin_spec(packet)


def test_handoff_reuses_only_independent_current_checks(env, monkeypatch):
    target = "scripts/m2.py"
    commit = "a" * 40
    monkeypatch.setattr(ch, "_current_head", lambda _: commit)
    check = {"check": "c1", "result": "PASS", "independentSession": True, "evidence": "local check",
             "baseCommit": commit, "postimageSha256": {target: hashlib.sha256((env.repo / target).read_bytes()).hexdigest()}}
    packet = ch.build_handoff_packet(
        direction="sol62_to_devin", fleet_id="proof", job_id="ready", repo_root=env.repo,
        worker_entry={"worker": "ready", "allowed_paths": [target], "access": "edit", "state": "DONE"},
        plan_worker={"acceptance": ["c1", "c2"]}, completed_checks=[check], lease_released=True,
    )
    assert ch.build_sol62_to_devin_spec(packet, repo_root=env.repo)["acceptance"] == ["c2"]
    (env.repo / target).write_text("VAL = 200\n", encoding="utf-8")
    with pytest.raises(ValueError, match="source_snapshot_changed"):
        ch.build_sol62_to_devin_spec(packet, repo_root=env.repo)


def test_09_duplicate_launch_and_source_conflict_prevention(env):
    cb_eval = {"circuitState": "CLOSED", "admitCap": 10}
    pool = hr.compute_hybrid_pool_plan(devin_circuit=cb_eval, live_capacity={"effectiveModelCap": 10}, ready_tasks=[], fallback_candidates=[])
    amb = router.recommend_hybrid_route({"worker": "w-amb", "access": "edit", "allowed_paths": ["scripts/m3.py"]}, pool_plan=pool, devin_circuit=cb_eval, job_state={"stage": "SUBMITTING", "state": "DELIVERY_UNKNOWN", "run_id": "r-amb"})
    assert amb["executor"] == "reconcile"

    # Overlapping claim blocks both Devin and SOL 6.2 routing + central_exec_coordinator blocks concurrent edit
    active_claims = [{"worker": "other-writer", "paths": ["scripts/m3.py"]}]
    conf = router.recommend_hybrid_route({"worker": "w-new", "access": "edit", "allowed_paths": ["scripts/m3.py"]}, pool_plan=pool, devin_circuit=cb_eval, active_claims=active_claims)
    assert conf["executor"] == "defer" and conf["conflictBlocked"] is True

    store = coord.Store(env.store)
    from concurrent.futures import ThreadPoolExecutor
    def try_claim(idx):
        try:
            payload, rc = coord.cmd_claim_edit(store, SimpleNamespace(worker=f"w-race-{idx}", path=["scripts/m3.py"], pid=None, ttl_sec=600, run_id=f"r-{idx}"))
            return rc == 0 and payload.get("status") == "claimed"
        except coord.CoordError:
            return False
    with ThreadPoolExecutor(max_workers=4) as ex:
        wins = list(ex.map(try_claim, range(4)))
    assert sum(wins) == 1


def _seed_restart_case(env, monkeypatch, rid4):
    plan = env.tmp / "restart.plan.json"
    manifest = env.tmp / "restart.fleet-progress.json"
    tasks = [
        {"worker": "t1", "goal": "Done task", "access": "read-only", "allowed_paths": [], "acceptance": ["c1"]},
        {"worker": "t2", "goal": "Edit m4 cleanly", "access": "edit", "allowed_paths": ["scripts/m4.py"], "acceptance": ["c2"]},
        {"worker": "t3", "goal": "Live sol task", "access": "read-only", "allowed_paths": [], "acceptance": ["c3"]},
        {"worker": "t4", "goal": "Live devin task", "access": "read-only", "allowed_paths": [], "acceptance": ["c4"]},
        {"worker": "t5", "goal": "After t2 task", "access": "read-only", "allowed_paths": [], "acceptance": ["c5"], "after": ["t2"]},
    ]
    plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
    ns = "fc-" + hashlib.sha256(os.path.normcase(str(manifest.resolve())).encode()).hexdigest()[:16]
    store = coord.Store(env.store)
    sol_owner = f"sol62-fb-{ns}-t2"
    monkeypatch.setattr(coord, "fleet_run_lookup", lambda: lambda claim: None)
    monkeypatch.setattr(coord, "pid_state", lambda pid: ("exited", None) if pid == 999998 else ("unknown", None))
    reserved, rc = coord.cmd_claim_edit(store, SimpleNamespace(
        worker=sol_owner, path=["scripts/m4.py"], pid=999998, ttl_sec=600, run_id="sol62-t2"))
    assert rc == 0 and reserved["status"] == "claimed"
    (env.repo / "scripts" / "m4.py").write_text("VAL = 444  # crash mid-edit\n", encoding="utf-8")
    manifest.write_text(json.dumps({
        "schema": progress.SCHEMA, "planSha256": hashlib.sha256(plan.read_bytes()).hexdigest(), "slots": 5, "store": str(env.store), "hybridResilience": True,
        "solFallbackPolicy": {"enabled": True, "maxConcurrent": 3, "reserveVerifierSlots": 1, "dynamicPool": True, "enableBundling": False},
        "jobs": {
            "t1": {"worker": f"{ns}-t1", "access": "read-only", "allowed_paths": [], "stage": "PASS", "run_id": "brief-111111111111111111111111", "started": True, "released": True},
            "t2": {"worker": f"{ns}-t2", "access": "edit", "allowed_paths": ["scripts/m4.py"], "stage": "ACTIVE", "executor": "sol62_fallback", "solFallbackPid": 999998, "run_id": None, "started": True, "released": False},
            "t3": {"worker": f"{ns}-t3", "access": "read-only", "allowed_paths": [], "stage": "ACTIVE", "executor": "sol62_fallback", "solFallbackPid": os.getpid(), "run_id": None, "started": True, "released": False},
                "t4": {"worker": f"{ns}-t4", "access": "read-only", "allowed_paths": [], "stage": "ACTIVE", "run_id": rid4, "started": True, "released": False},
            "t5": {"worker": f"{ns}-t5", "access": "read-only", "allowed_paths": [], "stage": "READY", "run_id": None, "started": False, "released": False},
        },
    }), encoding="utf-8")
    return plan, manifest, ns, reserved["claim"]


def _record_delayed_sol_acceptance(env, monkeypatch, manifest, restored, claim):
    release, rc = coord.cmd_release_edit(coord.Store(env.store), SimpleNamespace(
        worker=claim["worker"], path=claim["paths"], run_id=claim["runId"], claim_gen=claim["generation"],
        claim_acquired_at=claim["acquiredAt"], require_owner_stopped=True,
    ))
    assert rc == 0 and release["released"] == claim["paths"] and release["remaining"] == []
    base = "a" * 40
    monkeypatch.setattr(s62, "REPO_ROOT", env.repo)
    monkeypatch.setattr(s62, "_current_head", lambda _: base)
    job = restored["jobs"]["t2"]
    checks = [{"check": "c2", "result": "PASS", "evidence": "fixture postimage independently checked"}]
    verification = {"ok": True, "verdict": "PASS", "independentSession": True, "threadId": "fixture-verifier-t2",
                    "checks": checks, "livePostimages": s62._scoped_hashes(job["allowed_paths"], env.repo)}
    job.update(acceptance=["c2"], resultSha256=progress.result_digest({"status": "DONE", "acceptance": checks}))
    assert progress.coverage.record(job, {
        "stage": "PASS", "accepted": True, "verification": verification,
        "handoff": {"originalRunId": "", "worker": job["worker"], "baseCommit": base, "acceptance": ["c2"]},
    })
    job.update(stage="PASS", state="DONE", accepted=True, acceptanceStatus="PASS", released=True,
               sol2Verification=verification)
    job.pop("solFallbackPid")
    job.pop("blockerReason")
    progress.save(manifest, restored)
    return verification


def _assert_restart_preserved(jobs, rid4):
    assert (jobs["t1"]["stage"], jobs["t1"]["run_id"], jobs["t1"]["released"]) == (
        "PASS", "brief-111111111111111111111111", True)
    assert (jobs["t3"]["stage"], jobs["t3"]["executor"], jobs["t3"]["solFallbackPid"], jobs["t3"]["run_id"]) == (
        "ACTIVE", "sol62_fallback", os.getpid(), None)
    assert (jobs["t4"]["stage"], jobs["t4"]["run_id"], jobs["t4"]["started"]) == ("ACTIVE", rid4, True)


def _assert_restart_dependency_hold(state, rid4):
    jobs = state["jobs"]
    _assert_restart_preserved(jobs, rid4)
    assert jobs["t2"]["stage"] == "SOL_DELIVERY_HOLD"
    assert jobs["t2"]["blockerReason"] == "sol_delivery_unreconciled" and jobs["t2"]["run_id"] is None
    assert jobs["t2"].get("accepted") is not True
    assert jobs["t5"]["stage"] == "DEPENDENCY_HOLD" and jobs["t5"]["dependencyHolds"] == ["t2"]
    assert jobs["t5"]["run_id"] is None and jobs["t5"]["started"] is False


def _observe_restart_registration(tick, rows, rid5):
    observation = {"run_id": rid5, "state": "PENDING", "started": False, "nativeStarted": False, "terminal": False}
    rows.append(observation)
    queued = tick()["jobs"]["t5"]
    assert (queued["stage"], queued["state"], queued["run_id"], queued["started"]) == ("ACTIVE", "PENDING", rid5, False)
    assert queued["nativeDevin"]["run_id"] == rid5 and queued["nativeDevin"]["nativeStarted"] is False
    observation.update(state="RUNNING", started=True, nativeStarted=True)


def test_10_orchestrator_restart_recovery_mid_fleet(env, monkeypatch):
    rid4, rid5 = "brief-444444444444444444444444", "brief-555555555555555555555555"
    plan, manifest, ns, claim = _seed_restart_case(env, monkeypatch, rid4)
    rows = [{"run_id": rid4, "state": "RUNNING", "started": True, "terminal": False}]
    delegated, sol_executed, sol_verified = [], [], []
    capacity = {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}
    breaker_clock = 1_000.0
    monkeypatch.setattr(gov, "time", SimpleNamespace(time=lambda: breaker_clock))

    def delegate(spec, _args):
        delegated.append(spec["worker"])
        on_disk = json.loads(manifest.read_text(encoding="utf-8"))["jobs"]
        assert on_disk["t2"]["stage"] == "PASS" and on_disk["t2"]["accepted"] is True
        assert on_disk["t5"]["stage"] == "SUBMITTING" and on_disk["t5"]["run_id"] is None
        return {"ok": True, "delegated": True, "run_id": rid5, "state": "PENDING"}

    fleet = _make_fleet(env.repo, env.store, status_rows=rows, delegate_fn=delegate)
    args = _progress_args(
        plan, manifest, enable_bundling=False, no_bundling=True, _skip_fair_share=True,
        _pid_alive_fn=lambda p: p == os.getpid(), _devin_capacity_fn=lambda: dict(capacity),
        _sol_exec_fn=lambda prompt, **kw: sol_executed.append(prompt) or _ok_sol_exec("rst")(prompt, **kw),
        _sol_verify_fn=lambda prompt, **kw: sol_verified.append(prompt) or _ok_sol_verify("rst")(prompt, **kw),
    )
    def tick():
        return progress.tick(manifest, args, fleet)

    st = tick()
    rec = st["lastRestartReconcile"]
    assert rec["preservedCompleted"] == ["t1"] and rec["preservedLiveSol"] == ["t3"] and rec["preservedInFlightDevin"] == ["t4"]
    assert rec["unreconciledSol"] == ["t2"]
    assert st["devinRecoveryState"]["effectiveModelCap"] == 0
    _assert_restart_dependency_hold(st, rid4)
    _assert_restart_dependency_hold(tick(), rid4)
    breaker = gov.DevinCircuitBreaker(env.store)
    breaker_clock = breaker.load()["openUntilEpoch"] + 1
    capacity.update(effectiveModelCap=5, reason="fixture_recovered")
    # A peer's successful probe supplies the shared breaker recovery receipt.
    assert breaker.mark_probe_dispatched("fixture-peer")
    assert breaker.record_success(worker="fixture-peer")["state"] == "CLOSED"
    restored = tick()
    assert restored["devinRecoveryState"]["recovered"] is True and restored["circuitBreaker"]["admitCap"] > 1
    _assert_restart_dependency_hold(restored, rid4)
    assert delegated == sol_executed == sol_verified == []

    # A delayed, independently verified receipt for the original SOL attempt arrives in the fixture.
    verification = _record_delayed_sol_acceptance(env, monkeypatch, manifest, restored, claim)
    submitted = tick()["jobs"]
    _assert_restart_preserved(submitted, rid4)
    t5 = submitted["t5"]
    assert submitted["t2"]["stage"] == "PASS" and submitted["t2"]["sol2Verification"] == verification
    assert (t5["stage"], t5["state"], t5["run_id"], t5["started"]) == ("ACTIVE", "PENDING", rid5, False)
    assert "dependencyHolds" not in t5 and delegated == [f"{ns}-t5"]
    _observe_restart_registration(tick, rows, rid5)
    for _ in range(2):
        jobs = tick()["jobs"]
        _assert_restart_preserved(jobs, rid4)
        t5 = jobs["t5"]
        assert (t5["stage"], t5["state"], t5["run_id"], t5["started"]) == ("ACTIVE", "RUNNING", rid5, True)
        assert t5["nativeDevin"]["run_id"] == rid5 and t5["nativeDevin"]["nativeStarted"] is True
        assert delegated == [f"{ns}-t5"] and sol_executed == sol_verified == []


def test_11_network_and_local_timeout_backoff_jitter_and_budget_limits(env):
    net = gov.classify_failure({"state": "FAILED", "reason": "HTTP 503 Service Unavailable"})
    tmo = gov.classify_failure({"state": "FAILED", "reason": "devin_sub_invoke_failed:TimeoutExpired"})
    assert net["failureClass"] == "NETWORK_ERROR" and net["feedsCircuitWindow"] is True
    assert tmo["failureClass"] == "LOCAL_TIMEOUT" and tmo["reconcileFirst"] is True

    delays = [gov.compute_backoff_delay("NETWORK_ERROR", attempt=2, base_sec=5.0, max_sec=60.0, rng=random.Random(i))["delaySec"] for i in range(10)]
    assert len(set(delays)) > 1 and all(1.0 <= d <= 20.0 for d in delays)

    cb = gov.DevinCircuitBreaker(env.store, failure_threshold=3)
    for i in range(3):
        st = cb.record_failure(net, worker=f"w{i}", now_epoch=1000.0 + i, rng=random.Random(i))
    assert st["state"] == "OPEN"

    for rel in ("scripts/orch/dyn/resilience_governor.py", "scripts/orch/dyn/continuity_handoff.py",
                "scripts/orch/dyn/hybrid_router.py", "scripts/orch/dyn/continuity_packet.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert len(src.splitlines()) <= 500, rel
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.end_lineno - node.lineno <= 60, f"{rel}:{node.name}"
