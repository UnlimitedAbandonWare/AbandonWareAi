import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


PBR = load_module("env_auto_reactivation_e2e_post_boot_recover", SCRIPTS / "post_boot_recover.py")
HEALTH = load_module("env_auto_reactivation_e2e_post_boot_health", SCRIPTS / "post_boot_health.py")
ESE = load_module("env_auto_reactivation_e2e_env_session_ensure", SCRIPTS / "env_session_ensure.py")
PCR = load_module("env_auto_reactivation_e2e_checkpoint_resume", SCRIPTS / "post_boot_checkpoint_resume.py")


class FrozenClock:
    def __init__(self, start=None):
        self.now = start or datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = self.now + timedelta(seconds=float(seconds))


def completed(argv, code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr=stderr)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def make_fake_root(path, checkpoint_rows=None):
    root = Path(path)
    scripts = root / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SCRIPTS / "post_boot_restart_guard.py", scripts / "post_boot_restart_guard.py")
    (scripts / "desktop_vibe_recovery.py").write_text("# fixture launcher; never executed by tests\n", encoding="utf-8")
    (scripts / "chatgpt_oauth_keepalive.py").write_text("# fixture oauth launcher; never executed by tests\n", encoding="utf-8")
    (scripts / "check_and_autostart_services.ps1").write_text("# fixture sweep; never executed by tests\n", encoding="utf-8")
    if checkpoint_rows is not None:
        rows = repr(checkpoint_rows)
        (scripts / "post_boot_checkpoint_resume.py").write_text(
            "def collect_resumable_checkpoints(root):\n"
            "    return %s\n" % rows,
            encoding="utf-8",
        )
    return root


def recovery_spec(name, **kwargs):
    values = {
        "name": name,
        "stage": "services",
        "kind": "tcp",
        "recovery": "desktop-proxy",
        "ports": (),
        "critical": True,
    }
    values.update(kwargs)
    return PBR.ServiceSpec(**values)


def run_recovery(state_dir, root, specs, probe_hook, runner=None, clock=None, boot_id=1000,
                 watchdog=False, network=None):
    return PBR.run_recovery(
        state_dir=state_dir,
        root=root,
        boot_probe=lambda: boot_id,
        runner=runner or (lambda argv, timeout, cwd: completed(argv)),
        network_probe=lambda: network or {"status": "up", "reason": "fixture-network-up"},
        auth_probe=lambda: {"status": "healthy", "reason": "fixture-auth-healthy"},
        specs=specs,
        probe_hook=probe_hook,
        clock=clock,
        watchdog_tick=watchdog,
    )


def down_probe(item, _context):
    return {"status": "down", "detail": "fixture-down"}


def test_abnormal_process_crash_watchdog_recovery_recovers_and_writes_receipt(tmp_path):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("rag-backend-18180")
    healthy = {"value": False}
    calls = []

    def runner(argv, timeout, cwd):
        calls.append((list(argv), timeout, str(cwd)))
        healthy["value"] = True
        return completed(argv, 0, stdout="watchdog restart complete")

    def probe(item, _context):
        if healthy["value"]:
            return {"status": "healthy", "detail": "process-alive-after-watchdog-restart"}
        return {"status": "down", "detail": "abnormal-process-exit"}

    receipt = run_recovery(
        state, root, [service], probe, runner=runner, clock=FrozenClock(), boot_id=6101, watchdog=True,
    )

    row = receipt["services"]["rag-backend-18180"]
    assert row["status"] == "RECOVERED"
    assert row["action"] == "canonical-launcher"
    assert row["probeBefore"]["detail"] == "abnormal-process-exit"
    assert row["probeAfter"]["status"] == "healthy"
    assert receipt["watchdogTick"] is True
    assert receipt["dagOrder"] == list(PBR.DAG)
    assert len(calls) == 1
    assert receipt["retryPolicy"]["integration"] == "post_boot_restart_guard.py"

    written = json.loads((state / "latest.json").read_text(encoding="utf-8"))
    assert written["schemaVersion"] == PBR.SCHEMA
    assert written["services"]["rag-backend-18180"]["status"] == "RECOVERED"
    assert written["stages"][-1]["name"] == "resume"


def test_antigravity_codex_session_start_hook_auto_reactivation_spawns_detached_watchdog_once(tmp_path, monkeypatch):
    root = tmp_path / "hook-root"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "post_boot_recover.py").write_text("# fixture recovery target\n", encoding="utf-8")
    tools = tmp_path / "tools"
    (tools / "live-state").mkdir(parents=True)
    (tools / "live-state" / "LIVE_STATE.md").write_text("fresh fixture\n", encoding="utf-8")
    devin_sub = tmp_path / "devin-sub"
    write_json(devin_sub / "tick-runtime.json", {"pid": os.getpid()})
    monkeypatch.setenv("AWX_TOOLS_ROOT", str(tools))
    monkeypatch.setenv("DEVIN_SUB_ROOT", str(devin_sub))

    fast_spec = SimpleNamespace(
        name="rag-backend-18180",
        kind="tcp",
        ports=(45901,),
        critical=True,
        stage="services",
        tier="tier1_critical",
    )
    monkeypatch.setattr(ESE, "_service_specs", lambda _root: (fast_spec,))

    def closed_socket(address, timeout=0):
        raise OSError("fixture-closed-port")

    monkeypatch.setattr(ESE.socket, "create_connection", closed_socket)
    popen_calls = []

    class FakeProcess:
        pid = 4321

    def fake_popen(argv, **kwargs):
        popen_calls.append((list(argv), dict(kwargs)))
        return FakeProcess()

    monkeypatch.setattr(ESE.subprocess, "Popen", fake_popen)
    result = ESE.ensure_environment(root=root, ensure=True, refresh_meta=True, timeout_sec=0.05)

    assert result["status"] == "RECOVERY_SPAWNED"
    assert result["downServices"] == ["rag-backend-18180"]
    assert result["recovery"]["spawned"] is True
    assert result["recovery"]["pid"] == 4321
    assert len(popen_calls) == 1
    argv, kwargs = popen_calls[0]
    assert argv[1:] == ["-B", "scripts/post_boot_recover.py", "--watchdog-tick"]
    assert kwargs["cwd"] == str(root.resolve())
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.DEVNULL
    assert kwargs["close_fds"] is True
    if os.name == "nt":
        flags = kwargs["creationflags"]
        assert flags & getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        assert flags & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        assert flags & getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    else:
        assert kwargs["start_new_session"] is True

    meta = json.loads((root / "var" / "post-boot-recovery" / "env-session-meta.json").read_text(encoding="utf-8"))
    assert meta["schema"] == ESE.SCHEMA
    assert meta["status"] == "RECOVERY_SPAWNED"
    assert meta["downServices"] == ["rag-backend-18180"]


class HealthProbeDouble:
    def __init__(self):
        self.http_calls = []

    def tcp_connect(self, host, port):
        return {"ok": True, "kind": None, "elapsedMs": 0.1}

    def http(self, url, timeout):
        self.http_calls.append(url)
        return {"status": 200, "elapsedMs": 1, "json": {}}

    def file_info(self, path):
        return {"path": str(path), "exists": False, "json": None, "error": None}


def test_single_instance_lock_and_foreign_port_conflict_prevent_duplicate_activation(tmp_path):
    state = tmp_path / "state"
    with PBR.single_instance_lock(state):
        code = (
            "import sys;"
            "sys.path.insert(0, %r);"
            "import post_boot_recover as m;"
            "raise SystemExit(m.main(['--state-dir', %r, '--dry-run', '--compact']))"
        ) % (str(SCRIPTS), str(state))
        child = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(tmp_path),
        )
    assert child.returncode == 3, child.stdout + child.stderr
    payload = json.loads(child.stdout.strip())
    assert payload["status"] == "ALREADY_RUNNING"
    assert payload["reason"] == "single-instance-lock-held"

    probe = HealthProbeDouble()
    now = time.time()
    spec = HEALTH.ServiceSpec(
        key="fixture-main",
        label="fixture main service",
        tier=1,
        required=True,
        ports=(45991,),
        exe_names=("java.exe",),
        command_any=("fixture-main",),
        http=(HEALTH.HttpProbeSpec("fixture-health", "http://127.0.0.1:45991/health"),),
        tcp_connect=False,
    )
    foreign = {
        "pid": 4321,
        "create_time": now - 30,
        "exe": "C:/tools/java.exe",
        "name": "java.exe",
        "cmdline": "java -jar unrelated-service.jar",
        "cwd": "C:/unrelated",
    }
    result = HEALTH.evaluate_service(spec, probe, {
        "now": now,
        "bootTimeEpoch": now - 3600,
        "listenersByPort": {45991: [{"pid": 4321}]},
        "processesByPid": {4321: foreign},
        "allProcesses": [foreign],
    })

    assert result["status"] == HEALTH.STATUS_FOREIGN
    assert result["ports"][0]["problem"] == "owner-executable-or-command-mismatch"
    assert result["http"][0]["status"] == "not_run"
    assert result["http"][0]["reason"] == "foreign-port-conflict"
    assert probe.http_calls == []


def test_exponential_backoff_between_watchdog_retries_prevents_retry_burn(tmp_path):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("backoff-service")
    clock = FrozenClock()
    calls = []

    def runner(argv, timeout, cwd):
        calls.append(list(argv))
        return completed(argv, 2, stderr="ordinary transient crash")

    first = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=6501, watchdog=True)
    assert first["services"]["backoff-service"]["status"] == "FAILED"
    assert len(calls) == 1

    second = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=6501, watchdog=True)
    second_row = second["services"]["backoff-service"]
    assert second_row["status"] == "BACKOFF_WAIT"
    assert second_row["action"] == "backoff-wait"
    assert second_row["retryDecision"]["restartRecorded"] is False
    assert len(calls) == 1
    first_required = float(second_row["backoff"]["requiredSeconds"])
    assert first_required == pytest.approx(15.0)

    clock.advance(first_required + 0.1)
    third = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=6501, watchdog=True)
    assert third["services"]["backoff-service"]["status"] == "FAILED"
    assert len(calls) == 2

    fourth = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=6501, watchdog=True)
    fourth_row = fourth["services"]["backoff-service"]
    assert fourth_row["status"] == "BACKOFF_WAIT"
    assert len(calls) == 2
    second_required = float(fourth_row["backoff"]["requiredSeconds"])
    assert second_required > first_required
    assert second_required == pytest.approx(45.0)



def test_manual_stop_exclusion_survives_ticks_and_reboots_until_explicit_clear(tmp_path):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("manual-service")
    calls = []

    initial_store = PBR.RecoveryStore(state, 7101)
    initial_retry = PBR.create_retry_controller(root, state, 7101, initial_store)
    initial_retry.mark_manual_stop("manual-service", reason="operator maintenance")
    initial_retry.save()

    def forbidden_runner(argv, timeout, cwd):
        calls.append(list(argv))
        return completed(argv, 0)

    for boot_id in (7101, 7101, 7102):
        receipt = run_recovery(
            state, root, [service], down_probe, runner=forbidden_runner,
            clock=FrozenClock(), boot_id=boot_id, watchdog=True,
        )
        row = receipt["services"]["manual-service"]
        assert row["status"] == "MANUAL_STOPPED"
        assert row["action"] == "manual-stop"
    assert calls == []

    migrated_store = PBR.RecoveryStore(state, 7102)
    migrated_retry = PBR.create_retry_controller(root, state, 7102, migrated_store)
    manual = migrated_retry.manual_stop_info("manual-service")
    assert manual is not None
    assert manual.get("state") == "HOLD_MANUAL_STOP"
    assert migrated_retry.clear_manual_stop("manual-service") is True
    migrated_retry.save()

    healthy = {"value": False}

    def runner(argv, timeout, cwd):
        calls.append(list(argv))
        healthy["value"] = True
        return completed(argv, 0)

    def probe(item, _context):
        return {"status": "healthy" if healthy["value"] else "down", "detail": "fixture"}

    receipt = run_recovery(
        state, root, [service], probe, runner=runner,
        clock=FrozenClock(), boot_id=7102, watchdog=True,
    )
    assert receipt["services"]["manual-service"]["status"] == "RECOVERED"
    assert len(calls) == 1


@pytest.mark.parametrize("http_status", (401, 403, 429))
def test_http_auth_quota_fatal_hold_is_never_retried_across_ticks_or_reboots(tmp_path, http_status):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("fatal-%s" % http_status)
    calls = []

    def runner(argv, timeout, cwd):
        calls.append(list(argv))
        return completed(argv, 2, stderr="provider returned HTTP %s" % http_status)

    first = run_recovery(state, root, [service], down_probe, runner=runner, clock=FrozenClock(), boot_id=8101, watchdog=True)
    row = first["services"][service.name]
    assert row["status"] == "HELD"
    assert row["action"] == "fatal-hold"
    assert row["reason"] == str(http_status)
    assert len(calls) == 1

    for boot_id in (8101, 8102):
        again = run_recovery(state, root, [service], down_probe, runner=runner, clock=FrozenClock(), boot_id=boot_id, watchdog=True)
        assert again["services"][service.name]["status"] == "HELD"
    assert len(calls) == 1

    guard_state = json.loads((state / "restart-guard-state.json").read_text(encoding="utf-8"))
    service_state = guard_state["services"][service.name]
    assert service_state["hold"]["fatal"] is True
    assert service_state["status"] == "HOLD_FATAL"
    assert len(service_state["restartEvents"]) == 1
    assert len(service_state["failureEvents"]) == 1


def test_transient_crash_is_distinct_from_fatal_and_can_retry_after_backoff(tmp_path):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("transient-service")
    clock = FrozenClock()
    calls = []

    def runner(argv, timeout, cwd):
        calls.append(list(argv))
        return completed(argv, 2, stderr="ordinary process crash without auth or quota signal")

    first = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=8201, watchdog=True)
    row = first["services"]["transient-service"]
    assert row["status"] == "FAILED"
    assert row["action"] == "canonical-launcher"
    assert len(calls) == 1

    guard_state = json.loads((state / "restart-guard-state.json").read_text(encoding="utf-8"))
    service_state = guard_state["services"]["transient-service"]
    assert service_state.get("hold") in (None, {})
    assert len(service_state["failureEvents"]) == 1

    clock.advance(15.1)
    second = run_recovery(state, root, [service], down_probe, runner=runner, clock=clock, boot_id=8201, watchdog=True)
    assert second["services"]["transient-service"]["status"] == "FAILED"
    assert len(calls) == 2
    guard_state = json.loads((state / "restart-guard-state.json").read_text(encoding="utf-8"))
    assert guard_state["services"]["transient-service"].get("hold") in (None, {})


def test_network_down_to_up_reconnect_recovers_once_then_attaches_without_duplicate(tmp_path):
    root = make_fake_root(tmp_path / "root")
    state = tmp_path / "state"
    service = recovery_spec("network-service", requires_network=True)
    network = {"status": "down", "reason": "fixture-network-down"}
    healthy = {"value": False}
    calls = []

    def runner(argv, timeout, cwd):
        calls.append(list(argv))
        healthy["value"] = True
        return completed(argv, 0)

    def probe(item, _context):
        return {"status": "healthy" if healthy["value"] else "down", "detail": "fixture"}

    first = run_recovery(
        state, root, [service], probe, runner=runner, clock=FrozenClock(), boot_id=8301,
        watchdog=True, network=network,
    )
    assert first["services"]["network-service"]["status"] == "GATED_NETWORK"
    assert first["services"]["network-service"]["reason"] == "network-down"
    assert calls == []
    stored = json.loads((state / "boot-state.json").read_text(encoding="utf-8"))
    assert stored["lastNetworkStatus"] == "down"

    network["status"] = "up"
    network["reason"] = "fixture-network-up"
    second = run_recovery(
        state, root, [service], probe, runner=runner, clock=FrozenClock(), boot_id=8301,
        watchdog=True, network=network,
    )
    network_stage = next(row for row in second["stages"] if row["name"] == "network_auth")
    resume_stage = next(row for row in second["stages"] if row["name"] == "resume")
    assert network_stage["detail"]["previousNetworkStatus"] == "down"
    assert network_stage["detail"]["networkReconnected"] is True
    assert resume_stage["detail"]["networkReconnected"] is True
    assert second["services"]["network-service"]["status"] == "RECOVERED"
    assert len(calls) == 1

    third = run_recovery(
        state, root, [service], probe, runner=runner, clock=FrozenClock(), boot_id=8301,
        watchdog=True, network=network,
    )
    assert third["services"]["network-service"]["status"] == "ATTACHED"
    assert len(calls) == 1


def test_checkpoint_based_resume_manifest_is_read_only_and_feeds_recovery_resume(tmp_path, monkeypatch):
    checkpoint_root = tmp_path / "checkpoint-root"
    central_path = checkpoint_root / "var" / "central-coord" / "state.json"
    tick_path = tmp_path / "tick-runtime.json"
    fleet_path = checkpoint_root / "data" / "agent-handoff" / "devin-fleet" / "fleet-e2e.fleet-progress.json"
    write_json(central_path, {
        "schemaVersion": "awx.central-exec-coordinator.v1",
        "claims": [],
        "verifyQueue": [],
        "portAuth": None,
    })
    write_json(tick_path, {"pid": 9999, "startedAt": "2026-12-02T00:00:00+00:00", "indexVersion": 1})
    write_json(fleet_path, {
        "schema": "devin-fleet-progress/v1",
        "planSha256": "a" * 64,
        "jobs": {
            "alpha": {
                "worker": "worker-alpha",
                "access": "edit",
                "allowed_paths": ["scripts/alpha.py"],
                "stage": "READY",
                "run_id": None,
                "started": False,
                "released": False,
                "pid": None,
            },
        },
        "executionOwner": "codex",
        "finalization": {"status": "INCOMPLETE", "ok": False},
    })
    monkeypatch.setenv(PCR.TICK_RUNTIME_ENV, str(tick_path))
    monkeypatch.setattr(PCR.central_coord, "pid_state", lambda pid: ("exited", None))
    watched = [central_path, tick_path, fleet_path]
    before = {path: path.read_bytes() for path in watched}

    report = PCR.collect_resumable_checkpoints(checkpoint_root)

    assert {path: path.read_bytes() for path in watched} == before
    assert report["schema"] == "awx.post-boot-checkpoint-resume/v1"
    assert report["safety"]["readOnly"] is True
    assert report["safety"]["mutatedForeignClaims"] is False
    assert report["summary"]["resumableFleets"] == 1
    fleet = report["fleets"][0]
    assert fleet["id"] == "fleet-e2e"
    assert fleet["state"] == "RESUMABLE"
    assert fleet["resumable"] is True
    assert fleet["counts"]["resumableJobs"] == 1
    assert "fleet-e2e" in {row["id"] for row in report["checkpoints"]}

    checkpoint_row = {
        "type": "fleet",
        "id": "fleet-e2e",
        "state": "RESUMABLE",
        "resumable": True,
    }
    recovery_root = make_fake_root(tmp_path / "recovery-root", checkpoint_rows=[checkpoint_row])
    service = recovery_spec("checkpoint-healthy-service")
    receipt = run_recovery(
        tmp_path / "recovery-state",
        recovery_root,
        [service],
        lambda item, _context: {"status": "healthy", "detail": "already-active"},
        runner=lambda argv, timeout, cwd: completed(argv),
        clock=FrozenClock(),
        boot_id=8401,
        watchdog=True,
    )
    resume_stage = next(row for row in receipt["stages"] if row["name"] == "resume")
    assert checkpoint_row in resume_stage["detail"]["resumableCheckpoints"]
    assert receipt["services"]["checkpoint-healthy-service"]["status"] == "ATTACHED"
