#!/usr/bin/env python3
"""Comprehensive 12-scenario acceptance reproduction & empirical benchmark suite for Agent Eye."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_coord_watch as watch_mod  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_supervisor_helper as sup_helper  # noqa: E402
import env_session_ensure as env_ensure  # noqa: E402
from scripts.orch.dyn import adaptive_allocator as alloc  # noqa: E402
from scripts.orch.dyn import resilience_governor as res_gov  # noqa: E402
from scripts.orch.eye import snapshot_bus  # noqa: E402
from scripts.orch.eye import state_classifier  # noqa: E402
from scripts.orch.eye.schema import redact_argv, redact_sol_process_argv, redact_sol_process_output  # noqa: E402
from scripts.orch.eye import (  # noqa: E402
    SNAPSHOT_SCHEMA,
    build_logical_trees,
    check_parent_child_edge,
    classify_canonical_state,
    compute_delta,
    evaluate_hysteresis_admission,
    get_shared_snapshot,
    link_and_classify_workspace,
    make_instance_uid,
    precheck_server_restart,
    probe_win32_pid,
    query_eye,
     redact_argv,
    resolve_model_without_mutation,
    verify_post_restart,
    verify_process_identity,
)


# Scenario 1: Concurrent multi-agent execution & singleflight lock deduplication
def test_scenario_01_concurrent_multi_agent_singleflight(tmp_path: Path):
    store = tmp_path / "eye-store"
    collect_calls = []

    def fake_collector(prev_seq: int):
        collect_calls.append(prev_seq)
        time.sleep(0.06)
        return {
            "ok": True,
            "schema": SNAPSHOT_SCHEMA,
            "snapshotSeq": prev_seq + 1,
            "hostHash": "host-1",
            "collectedAtUtc": datetime.now(timezone.utc).isoformat(),
            "collectedEpochMs": int(time.time() * 1000),
            "ttlMs": 5000,
            "entities": [
                {"rootPid": 100, "rootUid": "100:10", "category": "agent_runtime", "kind": "antigravity-ide", "memberCount": 5, "canonicalState": "RUNNING", "treeRssMb": 450.0},
                {"rootPid": 200, "rootUid": "200:20", "category": "agent_worker", "kind": "codex-exec-worker", "memberCount": 2, "canonicalState": "RUNNING", "treeRssMb": 220.0},
                {"rootPid": 300, "rootUid": "300:30", "category": "agent_worker", "kind": "devin-cli-wrapper", "memberCount": 3, "canonicalState": "RUNNING", "treeRssMb": 180.0},
            ],
            "tasks": [],
            "ports": [],
            "canonicalStateCounts": {"RUNNING": 3},
            "conflicts": [],
            "directives": [],
            "stateHash": "hash-s1",
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = [pool.submit(get_shared_snapshot, tmp_path, store_dir=store, ttl_ms=5000, collector_fn=fake_collector) for _ in range(10)]
        results = [f.result() for f in futs]

    assert len(collect_calls) == 1, f"Expected singleflight 1 collection, got {len(collect_calls)}"
    assert sum(1 for r in results if not r["cacheHit"]) == 1
    assert sum(1 for r in results if r["cacheHit"]) == 9


# Scenario 2: Multiple processes with identical executable names collapsed accurately
def test_scenario_02_duplicate_exe_names_tree_collapsing():
    raw = {
        # 1 Antigravity root + 3 helper processes -> must collapse into 1 antigravity-ide
        1000: {"pid": 1000, "ppid": 4, "name": "Antigravity.exe", "cmdline": "Antigravity.exe", "createTimeSec": 100.0, "startTicks": 1000_000_000, "uid": "1000:1000", "rssMb": 200.0, "cpuPct": 5.0, "ioBytes": 0},
        1001: {"pid": 1001, "ppid": 1000, "name": "Antigravity.exe", "cmdline": "Antigravity.exe --type=renderer", "createTimeSec": 101.0, "startTicks": 1010_000_000, "uid": "1001:1010", "rssMb": 300.0, "cpuPct": 8.0, "ioBytes": 0},
        1002: {"pid": 1002, "ppid": 1000, "name": "Antigravity.exe", "cmdline": "Antigravity.exe --type=gpu-process", "createTimeSec": 101.2, "startTicks": 1012_000_000, "uid": "1002:1012", "rssMb": 150.0, "cpuPct": 2.0, "ioBytes": 0},
        1003: {"pid": 1003, "ppid": 1000, "name": "language_server.exe", "cmdline": "language_server.exe", "createTimeSec": 102.0, "startTicks": 1020_000_000, "uid": "1003:1020", "rssMb": 400.0, "cpuPct": 3.0, "ioBytes": 0},
        # 1 Antigravity-spawned independent codex exec worker + its child pwsh -> must stay separate from Antigravity root, with pwsh collapsed into codex-exec-worker!
        2000: {"pid": 2000, "ppid": 1000, "name": "codex.exe", "cmdline": "codex.exe exec -m gpt-6.2-sol -", "createTimeSec": 110.0, "startTicks": 1100_000_000, "uid": "2000:1100", "rssMb": 180.0, "cpuPct": 12.0, "ioBytes": 0},
        2001: {"pid": 2001, "ppid": 2000, "name": "pwsh.exe", "cmdline": "pwsh.exe -Command pytest", "createTimeSec": 112.0, "startTicks": 1120_000_000, "uid": "2001:1120", "rssMb": 60.0, "cpuPct": 4.0, "ioBytes": 0},
        # 2 distinct Spring Java services on 18180 and 18190 -> must remain 2 distinct demo1-spring-rag instances
        3000: {"pid": 3000, "ppid": 4, "name": "java.exe", "cmdline": "java -jar app.jar --server.port=18180 LmsApplication", "createTimeSec": 90.0, "startTicks": 900_000_000, "uid": "3000:900", "rssMb": 900.0, "cpuPct": 1.0, "ioBytes": 0},
        3001: {"pid": 3001, "ppid": 4, "name": "java.exe", "cmdline": "java -jar app.jar --server.port=18190 LmsApplication", "createTimeSec": 95.0, "startTicks": 950_000_000, "uid": "3001:950", "rssMb": 850.0, "cpuPct": 1.0, "ioBytes": 0},
    }
    res = build_logical_trees(raw)
    by_kind: dict[str, list[dict]] = {}
    for e in res["logicalEntities"]:
        by_kind.setdefault(e["kind"], []).append(e)

    assert len(by_kind["antigravity-ide"]) == 1
    assert by_kind["antigravity-ide"][0]["memberCount"] == 4
    assert by_kind["antigravity-ide"][0]["treeRssMb"] == 1050.0
    assert len(by_kind["codex-exec-worker"]) == 1
    assert by_kind["codex-exec-worker"][0]["memberCount"] == 2
    assert len(by_kind["demo1-spring-rag"]) == 2


# Scenario 3: Live OS exited process, zombie open handle, PID reuse, & recycled PPID
def test_scenario_03_pid_reuse_zombie_handle_and_recycled_ppid():
    proc = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(30)"])
    pid = proc.pid
    try:
        live_probe = probe_win32_pid(pid)
        assert live_probe["alive"] is True and live_probe["status"] == "alive"
        orig_ticks = live_probe["startTicks"]
        assert orig_ticks is not None

        # Hold a raw Win32 handle open across process termination to create a signaled zombie kernel object
        h_zombie = None
        if os.name == "nt":
            import ctypes
            h_zombie = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        try:
            proc.terminate()
            proc.wait(timeout=5)
            dead_probe = probe_win32_pid(pid)
            assert dead_probe["alive"] is False and dead_probe["status"] == "exited"
            assert env_ensure._pid_alive_fast(pid) is False
            assert watch_mod.pid_alive(pid) is False
            assert sup_helper.pid_alive(pid) is False
        finally:
            if h_zombie:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(h_zombie)

        # Simulate PID reuse (same PID, newer startTicks)
        reused = verify_process_identity(
            pid,
            expected_start_ticks=orig_ticks,
            probe_fn=lambda _p: {"pid": pid, "status": "alive", "alive": True, "startTicks": orig_ticks + 50_000_000, "accessDenied": False},
        )
        assert reused["status"] == "pid_reused" and reused["reused"] is True and reused["alive"] is False

        # Simulate recycled PPID (parent created AFTER child)
        assert check_parent_child_edge(200.0, 150.0) == "recycled_ppid"
        trees = build_logical_trees({
            500: {"pid": 500, "ppid": 4, "name": "python.exe", "cmdline": "new_unrelated.py", "createTimeSec": 200.0, "startTicks": 2000_000_000, "uid": "500:2000", "rssMb": 20.0, "cpuPct": 0.0, "ioBytes": 0},
            501: {"pid": 501, "ppid": 500, "name": "python.exe", "cmdline": "demo-1 orphan_worker.py", "createTimeSec": 150.0, "startTicks": 1500_000_000, "uid": "501:1500", "rssMb": 30.0, "cpuPct": 0.0, "ioBytes": 0},
        })
        assert len(trees["recycledPpids"]) == 1
        assert trees["recycledPpids"][0]["childPid"] == 501
    finally:
        if proc.poll() is None:
            proc.kill()


# Scenario 4: Distinguish IDLE runtime vs WAITING vs QUEUED vs silent-compute RUNNING
def test_scenario_04_idle_vs_waiting_vs_queued_vs_silent_running():
    idle = classify_canonical_state({"kind": "ollama-runtime"}, is_runtime_only=True, active_task_count=0)
    waiting = classify_canonical_state({"stage": "READY", "waitingOnDeps": True})
    queued = classify_canonical_state({"stage": "ACTIVE", "state": "PENDING", "started": False, "reason": "free_pacing_wait"})
    silent_run = classify_canonical_state({"stage": "ACTIVE", "state": "RUNNING", "started": True, "cpuPct": 0.0, "idleSeconds": 180.0})

    assert idle["canonicalState"] == "IDLE"
    assert waiting["canonicalState"] == "WAITING"
    assert queued["canonicalState"] == "QUEUED"
    assert silent_run["canonicalState"] == "RUNNING" and silent_run["silentComputeProtected"] is True


def test_snapshot_accounts_for_observed_native_devin_occupancy(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(snapshot_bus, "read_coordinator_readonly", lambda _root: {})
    monkeypatch.setattr(snapshot_bus, "collect_port_table", lambda *args, **kwargs: {"ports": []})
    monkeypatch.setattr(snapshot_bus, "link_and_classify_workspace", lambda **kwargs: {
        "entities": [], "tasks": [], "solSessions": [], "devinSub": {}, "coordinator": {},
        "canonicalStateCounts": {}, "conflicts": [], "directives": [],
    })
    monkeypatch.setattr(snapshot_bus, "inspect_registered_sol_models", lambda: {
        "sol62Available": True, "sol61Available": True, "fetchedAt": "",
    })
    monkeypatch.setattr(sup_helper, "read_live_dispatcher_capacity", lambda: {
        "effectiveModelCap": 1, "reason": "canonical_ramp",
    })
    processes = {
        101: {"uid": "101:1", "name": "Devin.EXE", "cmdline": "devin.exe --prompt-file=fixture.txt"},
        102: {"uid": "102:1", "name": "devin.exe", "cmdline": "devin.exe"},
        103: {"uid": "103:1", "name": "unrelated.exe", "cmdline": "unrelated.exe --print"},
        104: {"uid": "104:1", "name": "devin.exe", "cmdline": "", "accessDenied": True},
    }
    snap = snapshot_bus.build_live_snapshot(tmp_path, raw_collector_fn=lambda: {
        "processes": processes,
        "hostMetrics": {"cpuPercent": 23.0, "freeRamGB": 32.0, "diskBusyPercent": 10.0},
    })
    admission = snap["admission"]
    assert admission["providerHeadroom"] == 0
    assert admission["recommendedAction"] == "QUEUE_WAIT_REMOTE_SLOT"
    assert admission["providerObservedHeadless"] == 1
    assert admission["providerHeadroomIsUpperBound"] is True


# Scenario 5: Provider rate limit vs local host resource pressure + HALF_OPEN overload guard
def test_scenario_05_rate_limit_vs_local_resource_pressure(tmp_path: Path):
    rl_state = classify_canonical_state({"state": "FAILED", "httpStatus": 429, "reason": "rate_limited"})
    assert rl_state["canonicalState"] == "RATE_LIMITED"

    adm_rl = evaluate_hysteresis_admission(
        {"cpuPercent": 35.0, "freeRamGB": 28.0, "diskBusyPercent": 5.0},
        {"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
        persist=False,
    )
    assert adm_rl["constraintSource"] == "REMOTE_PROVIDER_RATE_LIMIT"
    assert adm_rl["recommendedAction"] == "REROUTE_ALTERNATE_SOL_NO_RETRY"

    win_file = tmp_path / "hyst_local.json"
    for _ in range(3):
        adm_loc = evaluate_hysteresis_admission(
            {"cpuPercent": 92.0, "freeRamGB": 12.0, "diskBusyPercent": 10.0},
            {"effectiveModelCap": 10, "reason": "configured_ceiling"},
            state_path=win_file,
            pending_p0_or_verifying=1,
        )
    assert adm_loc["constraintSource"] == "LOCAL_HOST_PRESSURE"
    assert adm_loc["mode"] == "PAUSED_LOCAL"
    assert adm_loc["effectiveSlots"] == 1  # Reserved slot for P0/VERIFYING!
    assert adm_loc["priorityReservedSlots"] == 1 and adm_loc["generalWorkerSlots"] == 0

    # HALF_OPEN circuit breaker must NOT admit probe when host CPU=99%, RAM=1GB
    cb = res_gov.DevinCircuitBreaker(tmp_path / "cb_state.json")
    cb.record_failure(res_gov.classify_failure({"state": "FAILED", "httpStatus": 429, "retryAfterSec": 1}), now_epoch=1000.0)
    ev_overloaded = cb.evaluate(now_epoch=1200.0, live_capacity={"effectiveModelCap": 4}, host_resources={"cpuPercent": 99.0, "freeRamGB": 1.0})
    assert ev_overloaded["circuitState"] == "HALF_OPEN"
    assert ev_overloaded["admitCap"] == 0


# Scenario 6: Unknown remote execution state & local Devin wrapper exit while remote run active
def test_scenario_06_unknown_remote_state_and_wrapper_exit_claim_protection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = coord.Store(tmp_path / "coord")
    fleet_dir = tmp_path / "fleets"
    fleet_dir.mkdir(parents=True)
    rid = "20261202-160000-remote-active-123456"
    (fleet_dir / "active.fleet-progress.json").write_text(json.dumps({
        "schema": "devin-fleet-progress/v1",
        "jobs": {"w1": {"worker": "w1", "run_id": rid, "state": "RUNNING", "released": False}},
    }), encoding="utf-8")

    # Dead PID (e.g. wrapper exited) + expired TTL, but remote runId is RUNNING!
    now = coord.utc_now()
    with store.mutex():
        store.save({
            "claims": [{
                "id": "ce-w1",
                "worker": "w1",
                "runId": rid,
                "paths": ["scripts/target_a.py"],
                "generation": 1,
                "pid": 999999,  # non-existent exited PID
                "pidStart": 134000000000000000,
                "hostHash": coord.machine_host_hash(),
                "acquiredAt": (now - timedelta(hours=2)).isoformat(),
                "expiresAt": (now - timedelta(hours=1)).isoformat(),
            }],
            "verifyQueue": [],
            "portAuth": None,
        })

    res = coord.inspect_and_reap_stale(store, verify_runs=True, fleet_dir=fleet_dir, now=now)
    assert res["reapedCount"] == 0 and res["liveCount"] == 1
    assert res["live"][0]["reason"] == "active_run"

    # Unconfirmed remote runId with dead local PID must HOLD_AMBIGUOUS rather than blind reap
    disp, reason = coord.inspect_claim_liveness(
        {"worker": "w-unconf", "runId": "20261202-missing", "pid": 999999, "hostHash": coord.machine_host_hash()},
        now=now, pid_alive_fn=lambda _p: False, run_lookup=lambda _e: None,
    )
    assert (disp, reason) == ("HOLD_AMBIGUOUS", "remote_run_unconfirmed")

    # env_session_ensure._check_devin_sub_receipt rejects PID reuse when create_epoch > startedAt
    sub_dir = tmp_path / "devin-sub"
    sub_dir.mkdir()
    (sub_dir / "tick-runtime.json").write_text(json.dumps({"pid": os.getpid(), "startedAt": "2026-12-02 10:00:00 KST"}), encoding="utf-8")
    monkeypatch.setenv("DEVIN_SUB_ROOT", str(sub_dir))
    monkeypatch.setattr(env_ensure, "_pid_alive_fast", lambda _p: True)
    monkeypatch.setattr(env_ensure, "_pid_create_epoch_fast", lambda _p: env_ensure._parse_receipt_epoch("2026-12-02 11:00:00 KST"))
    rec_reused = env_ensure._check_devin_sub_receipt()
    assert rec_reused["status"] == "down" and "pidReused=true" in rec_reused["detail"]

    # DELIVERY_UNKNOWN must reconcile, NOT blind fallback
    du_cls = alloc.classify_devin_worker_state({"worker": "w-du"}, status_row={"state": "DELIVERY_UNKNOWN", "reason": "native_start_unobserved"})
    assert du_cls["action"] == "RECONCILE_DELIVERY_UNKNOWN"


# Scenario 7: Cross-session server restart contention, protected processes, & post-restart verification
def test_scenario_07_server_restart_contention_and_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from scripts.orch.eye import port_server_guard as psg
    ports = [
        {"port": 443, "listening": True, "ownerPid": 16604, "ownerUid": "16604:1", "ownerName": "caddy.exe", "repoOwned": True, "protectedNeverRestart": True, "establishedCount": 2},
        {"port": 18180, "listening": True, "ownerPid": 5352, "ownerUid": "5352:100", "ownerStartTicks": 100, "ownerName": "java.exe", "repoOwned": True, "protectedNeverRestart": False, "establishedCount": 1},
        {"port": 18190, "listening": True, "ownerPid": 5353, "ownerUid": "5353:101", "ownerStartTicks": 101, "ownerName": "java.exe", "repoOwned": True, "protectedNeverRestart": False, "establishedCount": 0},
        {"port": 8080, "listening": True, "ownerPid": 7777, "ownerUid": "7777:200", "ownerName": "java.exe", "repoOwned": False, "protectedNeverRestart": False, "establishedCount": 0},
    ]
    assert precheck_server_restart(18180, requester="w1", role="worker", repo_root=tmp_path, port_table=ports)["decision"] == "REFUSE_ROLE_UNAUTHORIZED"
    assert precheck_server_restart(443, requester="coord-1", role="coordinator", repo_root=tmp_path, port_table=ports)["decision"] == "REFUSE_PROTECTED_PROCESS"
    assert precheck_server_restart(8080, requester="coord-1", role="coordinator", repo_root=tmp_path, port_table=ports)["decision"] == "REFUSE_FOREIGN_OR_UNPROVEN_OWNER"
    assert precheck_server_restart(18190, requester="coord-1", role="coordinator", repo_root=tmp_path, port_table=ports, coord_status={"claims": [{"worker": "peer-devin"}]})["decision"] == "DEFER_ACTIVE_PEER_WORKLOAD"
    r_ok = precheck_server_restart(18180, requester="coord-1", role="coordinator", repo_root=tmp_path, port_table=[{**ports[1], "establishedCount": 0}], coord_status={"claims": []})
    assert r_ok["ok"] is True and r_ok["decision"] == "ALLOW_RESTART"

    # Stale manifest on port 18180 (pid=4321) MUST NOT mark foreign java.exe (pid=7777) as repoOwned
    rag_dir = tmp_path / "var" / "rag-launcher"
    rag_dir.mkdir(parents=True)
    (rag_dir / "main-18180.json").write_text(json.dumps({"port": 18180, "pid": 4321, "jarSha256": "deadbeef"}), encoding="utf-8")
    monkeypatch.setattr(psg, "psutil", None)
    import scripts.orch.eye.win32_native_collect as wnc
    monkeypatch.setattr(wnc, "list_win32_tcp_connections", lambda: [{"port": 18180, "pid": 7777, "status": "LISTEN"}])
    foreign_raw = {7777: {"pid": 7777, "name": "java.exe", "cmdline": "java -jar C:/foreign/other.jar", "startTicks": 999, "uid": "7777:999"}}
    assert precheck_server_restart(18180, requester="coord-1", role="coordinator", repo_root=tmp_path, raw_processes=foreign_raw)["decision"] == "REFUSE_FOREIGN_OR_UNPROVEN_OWNER"

    # Post-restart verification checks old PID exit, new repoOwned PID bind, HTTP 200 health, and jar SHA-256 freshness
    (rag_dir / "main-18180.json").write_text(json.dumps({"port": 18180, "pid": 8888, "jarSha256": "sha256-fresh-jar"}), encoding="utf-8")
    monkeypatch.setattr(wnc, "list_win32_tcp_connections", lambda: [{"port": 18180, "pid": 8888, "status": "LISTEN"}])
    new_raw = {8888: {"pid": 8888, "name": "java.exe", "cmdline": f"java -jar {tmp_path}/app.jar LmsApplication", "startTicks": 555, "uid": "8888:555"}}
    post_ok = verify_post_restart(
        18180, prior_pid=5352, prior_start_ticks=100, repo_root=tmp_path, expected_jar_sha256="sha256-fresh-jar",
        raw_processes=new_raw, probe_fn=lambda _p: {"pid": 5352, "status": "exited", "alive": False},
        http_probe_fn=lambda _u: {"ok": True, "httpStatus": 200, "excerpt": "UP"},
    )
    assert post_ok["ok"] is True and post_ok["decision"] == "POST_RESTART_VERIFIED" and post_ok["buildFreshnessVerified"] is True

    # G2 runtime role manifest joins with release manifest.json using ISO 100ns FILETIME matching
    rel_dir = tmp_path / "run" / "g2-runtime" / "releases" / "boot-aabbcc"
    rel_dir.mkdir(parents=True)
    (rel_dir / "manifest.json").write_text(json.dumps({"kind": "verified-boot-jar", "jarSha256": "b" * 64, "buildId": "bid-g2"}), encoding="utf-8")
    (tmp_path / "run" / "g2-runtime" / "dev.json").write_text(json.dumps({
        "role": "dev", "port": 18190, "pid": 5353, "created": "2026-12-04T14:36:11.3297210Z",
        "release": str(rel_dir), "ready": True,
    }), encoding="utf-8")
    from scripts.orch.eye.port_server_guard import _iso_to_filetime_ticks
    ticks_dev = _iso_to_filetime_ticks("2026-12-04T14:36:11.3297210Z")
    monkeypatch.setattr(wnc, "list_win32_tcp_connections", lambda: [
        {"port": 18190, "pid": 5353, "status": "LISTEN"},
        {"port": 18191, "pid": 5353, "status": "LISTEN"},
        {"port": 18192, "pid": 5353, "status": "LISTEN"},
    ])
    dev_raw = {5353: {"pid": 5353, "name": "java.exe", "cmdline": f"java -jar {rel_dir}/app.jar", "startTicks": ticks_dev + 10, "uid": f"5353:{ticks_dev + 10}"}}
    dev_table = psg.collect_port_table(dev_raw, tmp_path)["ports"]
    dev_row = next(r for r in dev_table if r["port"] == 18190)
    assert dev_row["runtimeManifest"] is not None
    assert dev_row["runtimeManifest"]["jarSha256"] == "b" * 64
    assert dev_row["runtimeManifest"]["buildId"] == "bid-g2"
    for sib_port in (18191, 18192):
        sib_row = next(r for r in dev_table if r["port"] == sib_port)
        assert sib_row["runtimeManifest"] is not None
        assert sib_row["runtimeManifest"]["jarSha256"] == "b" * 64
        assert sib_row["runtimeManifest"]["buildId"] == "bid-g2"
        assert sib_row["repoOwned"] is True

    # Foreign PID listening on sibling 18191 must never inherit dev manifest
    monkeypatch.setattr(wnc, "list_win32_tcp_connections", lambda: [
        {"port": 18190, "pid": 5353, "status": "LISTEN"},
        {"port": 18191, "pid": 8888, "status": "LISTEN"},
    ])
    sib_foreign_raw = {
        **dev_raw,
        8888: {"pid": 8888, "name": "java.exe", "cmdline": "java -jar C:/foreign/other.jar", "startTicks": 777, "uid": "8888:777"},
    }
    sib_foreign_table = psg.collect_port_table(sib_foreign_raw, tmp_path)["ports"]
    assert next(r for r in sib_foreign_table if r["port"] == 18191)["runtimeManifest"] is None
    # Mixed listeners on same port must mark mixedOwners and withhold repoOwned
    monkeypatch.setattr(wnc, "list_win32_tcp_connections", lambda: [
        {"port": 18190, "pid": 5353, "status": "LISTEN"},
        {"port": 18190, "pid": 9999, "status": "LISTEN"},
    ])
    mixed_table = psg.collect_port_table(dev_raw, tmp_path)["ports"]
    mixed_row = next(r for r in mixed_table if r["port"] == 18190)
    assert mixed_row["mixedOwners"] is True and mixed_row["repoOwned"] is False and mixed_row["runtimeManifest"] is None


# Scenario 8: Multiple sessions requesting overlapping file/workspace scopes & duplicate run conflicts
def test_scenario_08_overlapping_workspace_claims_and_duplicate_runs(tmp_path: Path):
    store = coord.Store(tmp_path / "coord")
    c1, rc1 = coord.cmd_claim_edit(store, SimpleNamespace(worker="session-a", path=["scripts/shared_mod.py"], pid=os.getpid(), ttl_sec=600, run_id="run-a", task_id="task-a"))
    assert rc1 == 0 and c1["status"] == "claimed"
    c2, rc2 = coord.cmd_claim_edit(store, SimpleNamespace(worker="session-b", path=["scripts/shared_mod.py"], pid=os.getpid(), ttl_sec=600, run_id="run-b", task_id="task-b"))
    assert rc2 == 7 and c2["status"] == "conflict" and c2["reason"] == "source-target-overlap"

    # Workspace linker detects duplicate active runId and PID-reused claim owners
    f_dir = tmp_path / "data" / "agent-handoff" / "devin-fleet"
    f_dir.mkdir(parents=True)
    (f_dir / "dup.fleet-progress.json").write_text(json.dumps({
        "jobs": {
            "t1": {"worker": "w1", "stage": "ACTIVE", "state": "RUNNING", "started": True, "run_id": "dup-run-1"},
            "t2": {"worker": "w2", "stage": "ACTIVE", "state": "RUNNING", "started": True, "run_id": "dup-run-1"},
        }
    }), encoding="utf-8")
    c_dir = tmp_path / "var" / "central-coord"
    c_dir.mkdir(parents=True)
    (c_dir / "state.json").write_text(json.dumps({
        "claims": [{"worker": "reused-w", "pid": os.getpid(), "pidStart": 12345, "hostHash": coord.machine_host_hash(), "paths": ["scripts/a.py"]}],
    }), encoding="utf-8")
    linked = link_and_classify_workspace(repo_root=tmp_path, logical_entities=[], raw_processes={}, port_rows=[])
    kinds = {c["kind"] for c in linked["conflicts"]}
    assert "duplicate_run_execution" in kinds and "claim_owner_pid_reused" in kinds


# Scenario 9: Collector failure fail-soft, stale TTL guard, malformed JSON fields, & unobserved non-deletion delta
def test_scenario_09_collector_fail_soft_stale_ttl_and_unobserved_delta(tmp_path: Path):
    from scripts.orch.eye.snapshot_bus import _read_snapshot_file
    bad_snap = tmp_path / "corrupt.json"
    bad_snap.write_text(json.dumps({"schema": SNAPSHOT_SCHEMA, "collectedEpochMs": "not-an-int", "ttlMs": "bad"}), encoding="utf-8")
    assert _read_snapshot_file(bad_snap, 1000, 5000) is None
    store = tmp_path / "eye"
    s1 = get_shared_snapshot(
        tmp_path, store_dir=store, ttl_ms=50,
        collector_fn=lambda seq: {
            "ok": True, "schema": SNAPSHOT_SCHEMA, "snapshotSeq": seq + 1, "hostHash": "h1",
            "collectedAtUtc": "2026-12-02T07:00:00+00:00", "collectedEpochMs": int(time.time() * 1000) - 500,
            "ttlMs": 50, "entities": [{"rootPid": 42, "rootUid": "42:1", "kind": "codex-exec-worker"}],
            "tasks": [], "ports": [], "unobserved": [], "stateHash": "h-base",
        },
    )
    def broken_collector(_seq: int):
        raise RuntimeError("simulated_wmi_timeout")

    s_fail = get_shared_snapshot(tmp_path, store_dir=store, ttl_ms=50, force_refresh=True, collector_fn=broken_collector)
    assert s_fail["stale"] is True and s_fail["degraded"] is True
    assert "simulated_wmi_timeout" in s_fail["collectorError"]
    assert s_fail["entities"][0]["rootPid"] == 42

    # Stale observation must classify as UNKNOWN rather than live RUNNING
    stale_cls = classify_canonical_state({"state": "RUNNING", "started": True}, stale_observation=True)
    assert stale_cls["canonicalState"] == "UNKNOWN"

    # Unobserved PID must NOT be marked exited in delta
    s2 = {
        **s1, "snapshotSeq": 2, "degraded": False, "entities": [],
        "unobserved": [{"pid": 42, "reason": "access_denied_protected"}], "stateHash": "h-next",
    }
    delta = compute_delta(s1, s2)
    assert delta["exitedEntities"] == []


@pytest.mark.parametrize("failure", ["refresh", "processes", "ports"])
def test_server_guard_defers_on_incomplete_observation(tmp_path, monkeypatch, failure):
    failed = False

    def collect_processes():
        if failed and failure == "refresh":
            raise OSError("synthetic collector failure")
        return {"ok": not (failed and failure == "processes"), "processes": {}}

    def collect_ports(*args, **kwargs):
        return {"ports": [], "errors": ["synthetic port failure"] if failed and failure == "ports" else []}

    monkeypatch.setattr(snapshot_bus, "collect_raw_process_table", collect_processes)
    monkeypatch.setattr(snapshot_bus, "collect_port_table", collect_ports)
    monkeypatch.setattr(snapshot_bus, "read_coordinator_readonly", lambda root: {})
    monkeypatch.setattr(snapshot_bus, "inspect_registered_sol_models", lambda: {
        "sol62Available": False, "sol61Available": False, "fetchedAt": None,
    })
    monkeypatch.setattr(sup_helper, "read_live_dispatcher_capacity", lambda: {})
    args = {"port": 18180, "repo_root": tmp_path, "force_refresh": True}

    healthy = query_eye("server-guard", **args)
    assert healthy["serverGuard"]["decision"] == "ALLOW_RESTART"

    failed = True
    result = query_eye("server-guard", **args)
    assert result["stale"] is (failure == "refresh")
    assert result["ok"] is False
    guard = result["serverGuard"]
    assert guard["ok"] is False
    assert guard["decision"] == "DEFER_OBSERVATION_UNAVAILABLE"
    assert "priorIdentity" not in guard
    assert query_eye("server-guard", cap_bytes=256, **args)["ok"] is False


# Scenario 10: Supervisor restart recovery preserves existing run IDs and claims + MCP stdio eye wire budget
def test_scenario_10_supervisor_restart_preserves_inflight_runs(tmp_path: Path):
    from scripts.orch.dyn.continuity_handoff import ContinuityLedger
    import agy_fleet_mcp
    c_store = coord.Store(tmp_path / "coord")
    ledger = ContinuityLedger(tmp_path / "coord" / "continuity-handoffs.json")
    rid = "20261202-162026-audit-codex-session-polling-and-69e91b"
    state = {
        "schema": "devin-fleet-progress/v1",
        "jobs": {
            "d01": {"worker": "fc-d01", "stage": "ACTIVE", "state": "PENDING", "run_id": rid, "access": "read-only"},
            "d00": {"worker": "fc-d00", "stage": "PASS", "state": "DONE", "run_id": "20261202-160000-done-abcdef", "accepted": True},
        },
    }
    rec = ledger.reconcile_on_restart(state, coord_store=c_store, pid_alive_fn=lambda _p: False)
    assert "d01" in rec["preservedInFlightDevin"]
    assert "d00" in rec["preservedCompleted"]
    assert state["jobs"]["d01"]["run_id"] == rid

    # Verify MCP in-process + live stdio_client selector wire budget & 10-tool invariant
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def _probe_stdio():
        params = StdioServerParameters(command=sys.executable, args=["-B", str(SCRIPTS_DIR / "agy_fleet_mcp.py")], cwd=str(REPO_ROOT))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                r_sum = await session.call_tool("agy_turn_cockpit", {"focus": "eye:summary"})
                r_adm = await session.call_tool("agy_fleet_pulse", {"manifest_path": "eye:admission", "compact": True})
                return [t.name for t in tools.tools], r_sum.content[0].text, r_adm.content[0].text

    tool_names, sum_txt, adm_txt = asyncio.run(_probe_stdio())
    assert len(tool_names) == 10
    assert len(sum_txt.encode("utf-8")) <= agy_fleet_mcp.COCKPIT_MAX_BYTES
    assert json.loads(sum_txt)["schema"] == SNAPSHOT_SCHEMA
    assert "admission" in json.loads(adm_txt)


# Scenario 11: Hysteresis prevents boundary chatter and sequentially resumes on resource recovery
def test_scenario_11_hysteresis_anti_oscillation_and_recovery_ramp(tmp_path: Path):
    win_path = tmp_path / "hyst.json"
    cap = {"effectiveModelCap": 12, "reason": "configured_ceiling"}
    modes = [evaluate_hysteresis_admission({"cpuPercent": c, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)["mode"] for c in (77.8, 78.2, 77.7, 78.3, 77.6, 78.1)]
    assert all(m == "NORMAL" for m in modes), f"Chatter detected: {modes}"

    for cpu in (91.0, 92.0, 93.0):
        r = evaluate_hysteresis_admission({"cpuPercent": cpu, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)
    assert r["mode"] == "PAUSED_LOCAL" and r["effectiveSlots"] == 0

    evaluate_hysteresis_admission({"cpuPercent": 55.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)
    r2 = evaluate_hysteresis_admission({"cpuPercent": 54.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)
    assert r2["mode"] == "THROTTLED_LOCAL" and r2["effectiveSlots"] > 0
    evaluate_hysteresis_admission({"cpuPercent": 52.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)
    r4 = evaluate_hysteresis_admission({"cpuPercent": 50.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0}, cap, state_path=win_path)
    assert r4["mode"] == "NORMAL" and 2 <= r4["effectiveSlots"] <= 12


# Scenario 12: RETURNED -> VERIFYING -> COMPLETED/FAILED chain + SOL 6.2/6.1 model preservation & redaction
def test_sol_prepared_session_requires_matching_live_process(tmp_path: Path):
    session = tmp_path / "data" / "agent-handoff" / "agy-codex" / "test sol session"
    session.mkdir(parents=True)
    last_message = session / "last_message.md"
    collect = state_classifier._collect_recent_sol_sessions

    assert collect(tmp_path, {})[0]["canonicalState"] == "DELIVERY_UNKNOWN"
    argv = ["codex.exe", "exec", "-c", "x=" + "x" * 250, "-o", str(last_message), "-"]
    raw_command = subprocess.list2cmdline(argv)
    unrelated_output = session.parent / f"{session.name}-other" / last_message.name
    unrelated_key, _ = redact_sol_process_output(subprocess.list2cmdline(["codex.exe", "exec", "-o", str(unrelated_output)]))
    assert unrelated_key
    live = {"solOutputKey": unrelated_key, "cmdline": raw_command[:240]}
    assert collect(tmp_path, {1: live})[0]["canonicalState"] == "DELIVERY_UNKNOWN"
    live["solOutputKey"], scrubbed = redact_sol_process_output(raw_command)
    assert live["solOutputKey"] and live["solOutputKey"] != unrelated_key
    assert str(last_message) not in scrubbed
    assert scrubbed.endswith('-o "<managed-result>" -')
    short_argv = ["codex.exe", "exec", "--access-token", "sensitive-fixture", "-o", str(last_message), "-"]
    argv_key, scrubbed_argv = redact_sol_process_argv(short_argv)
    expected_snippet = redact_argv(short_argv[:5] + ["<managed-result>", "-"], max_len=160)
    assert argv_key == live["solOutputKey"]
    assert redact_argv(scrubbed_argv, max_len=160) == expected_snippet
    assert str(last_message) not in expected_snippet
    assert "sensitive-fixture" not in expected_snippet
    assert collect(tmp_path, {1: live})[0]["canonicalState"] == "RUNNING"
    last_message.touch()
    assert collect(tmp_path, {})[0]["canonicalState"] == "DELIVERY_UNKNOWN"
    last_message.write_text("completed", encoding="utf-8")
    assert collect(tmp_path, {})[0]["canonicalState"] == "RETURNED"


def test_scenario_12_returned_verifying_completed_and_model_preservation():
    st_ret = classify_canonical_state({"state": "DONE", "returned": True, "accepted": False})
    st_ver = classify_canonical_state({"stage": "REVIEW", "state": "DONE", "returned": True, "accepted": False})
    st_cmp = classify_canonical_state({"stage": "PASS", "state": "DONE", "returned": True, "accepted": True, "verdict": "PASS"})
    st_fail = classify_canonical_state({"state": "DONE", "returned": True, "accepted": False, "verdict": "FAIL"})
    st_unacc = classify_canonical_state({"stage": "PASS", "state": "DONE", "returned": True, "accepted": False})
    assert (st_ret["canonicalState"], st_ver["canonicalState"], st_cmp["canonicalState"]) == ("RETURNED", "VERIFYING", "COMPLETED")
    assert st_fail["canonicalState"] == "FAILED"
    assert st_unacc["canonicalState"] == "RETURNED"

    # Manifest with REVIEW job must report CONTINUE, never false HOLD
    status = sup_helper.resolve_progress_status({"recoveryStatus": "active", "jobs": {"j1": {"stage": "REVIEW"}}}, False, {"REVIEW"})
    assert status == "CONTINUE"

    # Explicit SOL 6.2 and SOL 6.1 must both be preserved verbatim
    cat = {"models": {"gpt-6.2-sol": {"registered": True}, "gpt-6.1-sol": {"registered": True}}}
    m62 = resolve_model_without_mutation("gpt-6.2-sol", executor="sol", sol_catalog=cat)
    m61 = resolve_model_without_mutation("gpt-6.1-sol", executor="sol", sol_catalog=cat)
    m_bad = resolve_model_without_mutation("swe-2-1-max-lightning", executor="devin")
    assert m62["selectedModel"] == "gpt-6.2-sol" and m62["modelPreserved"] is True
    assert m61["selectedModel"] == "gpt-6.1-sol" and m61["modelPreserved"] is True
    assert m_bad["available"] is False

    # Secret redaction guard
    synth_key = "sk-" + "DummyFixtureRedactionCheck123456"
    red = redact_argv(["python", "app.py", f"--api-key={synth_key}", "Authorization: Bearer tok_abcdef123456"])
    assert synth_key not in red and "tok_abcdef123456" not in red


def test_scenario_07_restart_scanner_ignores_exited_verify_queue_and_expired_leases(tmp_path: Path):
    import rag_restart_scanner
    var_dir = tmp_path / "var"
    coord_dir = var_dir / "central-coord"
    coord_dir.mkdir(parents=True)
    (coord_dir / "state.json").write_text(json.dumps({
        "verifyQueue": [{"taskId": "vq-dead", "pid": 999991, "state": "pending"}],
        "claims": [],
    }), encoding="utf-8")
    probes = {
        "process": lambda pid: None,
        "pid_alive": lambda pid: False,
        "port": lambda _port: {"portBound": False, "pid": None, "listenerPids": []},
        "http": lambda _port: None,
        "in_flight": lambda _port: 0,
        "git": lambda _repo: [],
        "build": lambda _repo, _rt: [],
    }
    report = rag_restart_scanner.scan_restartability(
        repo_root=tmp_path, state_root=var_dir, target="main", skip_http=True, probes=probes
    )
    assert report["schema"] == "awx.rag_restart_scan.v1"
    assert report["canRestartNow"] is True
    assert report["inFlightRequests"]["verifyPending"] == 0
    assert report["inFlightRequests"]["verifyPendingIgnoredDeadPid"] == 1
    assert report["recommendedState"] == "RESTART_READY"

    (coord_dir / "state.json").write_text(json.dumps({
        "verifyQueue": [{"taskId": "vq-dead", "pid": 999991, "state": "pending"}],
        "claims": [{
            "id": "claim-expired",
            "agent": "codex",
            "paths": ["main/java/com/example/lms/api/ChatApiController.java"],
            "expiresAt": "2020-01-01T00:00:00+00:00",
        }],
    }), encoding="utf-8")
    expired_report = rag_restart_scanner.scan_restartability(
        repo_root=tmp_path, state_root=var_dir, target="main", skip_http=True, probes=probes
    )
    assert expired_report["otherAgents"]["blockingAgents"] == []
    assert len(expired_report["reclaimableLocks"]) == 1
    assert expired_report["recommendedState"] == "EXPIRED_LOCK_RECLAIMABLE"
