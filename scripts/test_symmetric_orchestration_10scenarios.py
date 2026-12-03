#!/usr/bin/env python3
"""Comprehensive 10-scenario acceptance suite for Codex-Antigravity symmetric orchestration (Sec 11)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
TOOLS_DEVIN_SUB = Path(r"C:\Users\nninn\grokbot-tools\devin-sub")
DISPATCH_PS1 = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1")

for p in (str(REPO_ROOT), str(SCRIPTS_DIR), str(TOOLS_DEVIN_SUB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_subagent_bridge as agy_bridge  # noqa: E402
import codex_grok_subagent as codex_bridge  # noqa: E402
import commander_ownership_guard as guard  # noqa: E402
import demo1_vibe_skill_router as skill_router  # noqa: E402
from scripts.orch import commander_state as cs  # noqa: E402
from scripts.orch.dyn import continuity_handoff as ch  # noqa: E402
from scripts.orch.eye import snapshot_bus as eye_bus  # noqa: E402
import subagent_router as router  # noqa: E402
import devin_sub  # noqa: E402


def _isolated_devin_sub(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    base = tmp_path / "devin_sub_home"
    runs = base / "runs"
    base.mkdir(parents=True)
    runs.mkdir(parents=True)
    monkeypatch.setattr(devin_sub, "HERE", str(base))
    monkeypatch.setattr(devin_sub, "RUNS", str(runs))
    monkeypatch.setattr(devin_sub, "LEDGER_F", str(base / "ledger.json"))
    monkeypatch.setattr(devin_sub, "LOG_F", str(base / "devin_sub.log"))
    monkeypatch.setattr(devin_sub, "cfg", lambda: {"model": "swe-2-1-max", "dispatchCap": 20})
    monkeypatch.setattr(devin_sub, "ensure_ticker", lambda: 0)
    return base


def test_scenario_01_80_candidate_pool_vs_execution_cap_and_nested_subagent_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store_dir = tmp_path / "commanders"
    for slot in ("agy-01", "codex-01", "codex-02", "codex-03"):
        for idx in range(20):
            res = cs.emit_v2_signal(
                store_dir,
                kind="REQUEST",
                sender=slot if idx < 18 else "subagent-nested",
                task_id=f"{slot}-task-{idx}",
                parent_task_id="" if idx < 18 else f"{slot}-task-0",
                goal=f"Candidate task {idx} for {slot}",
                provider={"requested": "devin", "selected": "devin"},
                model={"requested": "swe-2-1-max", "selected": "swe-2-1-max"},
                constraints={"allowModelSwitch": False, "allowedProviders": ["devin"]},
            )
            assert res["rootCommander"] == slot
    snap = cs.get_symmetric_protocol_status(store_dir)
    assert snap["candidates"]["totalOpen"] == 80
    assert snap["activeExecutions"] == 0

    # Strict live cap=3 allows ONLY 3 executions out of 80 queued candidates
    for winner in ("agy-01-task-0", "codex-01-task-0", "codex-02-task-0"):
        owner = winner.rsplit("-task-", 1)[0]
        assert cs.emit_v2_signal(store_dir, kind="RESERVED", sender=owner, task_id=winner, live_execution_cap=3)["ok"] is True
    with pytest.raises(cs.ProtocolError, match="execution-headroom-exhausted"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-03", task_id="codex-03-task-0", live_execution_cap=3)

    # devin_sub nested fence: default depth>=1 blocked, opt-in bounded charge obeys same root 20-cap
    _isolated_devin_sub(monkeypatch, tmp_path)
    monkeypatch.setenv("DEVIN_SUB_DEPTH", "1")
    blocked = devin_sub.delegate(
        goal="Blocked recursive child task without commander budget opt-in",
        acceptance=["python -B -V exits 0"],
        access="read-only",
        dry_run=True,
    )
    assert blocked["ok"] is False and "recursion_guard" in blocked["reason"]

    allowed_child = devin_sub.delegate(
        goal="Allowed bounded nested child charging codex-01 root candidate pool cleanly",
        acceptance=["python -B -V exits 0"],
        access="read-only",
        commander_slot="codex-01",
        parent_task_id="root-task-1",
        allow_nested_budget=True,
        idempotency_key="nested-idem-1",
    )
    assert allowed_child["ok"] is True
    # Nested child cannot switch root commander by passing a different commander_slot!
    mismatch_parent = devin_sub.delegate(
        goal="Nested child trying to bill agy-01 instead of parent codex-01 slot",
        acceptance=["python -B -V exits 0"],
        access="read-only",
        commander_slot="agy-01",
        parent_task_id=allowed_child["run_id"],
        allow_nested_budget=True,
    )
    assert mismatch_parent["ok"] is False and mismatch_parent["reason"] == "parent_commander_mismatch"


def test_scenario_02_idempotency_across_protocol_and_devin_sub_and_dispatch_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store_dir = tmp_path / "commanders"
    first = cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="codex-01", task_id="t-idem",
        idempotency_key="global-key-1", goal="Idempotent work",
    )
    replay = cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="codex-01", task_id="t-idem",
        idempotency_key="global-key-1", goal="Idempotent work",
    )
    assert replay["idempotentReplay"] is True and replay["seq"] == first["seq"]
    with pytest.raises(cs.ProtocolError, match="idempotency-payload-mismatch"):
        cs.emit_v2_signal(
            store_dir, kind="REQUEST", sender="codex-01", task_id="t-idem",
            idempotency_key="global-key-1", goal="Different work",
        )

    _isolated_devin_sub(monkeypatch, tmp_path)
    monkeypatch.delenv("DEVIN_SUB_DEPTH", raising=False)
    d1 = devin_sub.delegate(
        goal="Check idempotency key preservation in devin_sub ledger",
        acceptance=["pytest passes"],
        access="read-only",
        commander_slot="agy-01",
        idempotency_key="sub-key-42",
    )
    d2 = devin_sub.delegate(
        goal="Check idempotency key preservation in devin_sub ledger",
        acceptance=["pytest passes"],
        access="read-only",
        commander_slot="agy-01",
        idempotency_key="sub-key-42",
    )
    assert d1["ok"] and d2["ok"] and d2.get("deduped") is True and d2["run_id"] == d1["run_id"]
    mismatch = devin_sub.delegate(
        goal="Different goal colliding on identical idempotency key",
        acceptance=["pytest passes"],
        access="read-only",
        commander_slot="agy-01",
        idempotency_key="sub-key-42",
    )
    assert mismatch["ok"] is False and mismatch["reason"] == "idempotency_payload_mismatch"

    # Verify devin_dispatch.ps1 PowerShell AST parses cleanly with new parameters
    if os.name == "nt":
        proc = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{DISPATCH_PS1}',[ref]$null,[ref]$e); if($e.Count -gt 0){{exit 1}}; 'AST_OK'",
            ],
            capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert "AST_OK" in proc.stdout


def test_scenario_03_rate_limit_no_retry_pinned_model_preserved_and_safe_alternate_routing(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="codex-01", task_id="t-pin", goal="Pinned model task",
        provider={"requested": "devin", "selected": "devin"},
        model={"requested": "swe-2-1-max", "selected": "swe-2-1-max"},
        constraints={"allowModelSwitch": False, "allowedProviders": ["devin", "sol"]},
    )
    cs.emit_v2_signal(
        store_dir, kind="THROTTLED", sender="codex-01", task_id="t-pin",
        rate_limit={"httpStatus": 429, "scope": "account", "retryAfterSec": 300},
    )
    with pytest.raises(cs.ProtocolError, match="rate-limit-cooldown-active"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="codex-01", task_id="t-pin", live_execution_cap=5)
    with pytest.raises(cs.ProtocolError, match="pinned-model-switch-forbidden"):
        cs.emit_v2_signal(
            store_dir, kind="REQUEST", sender="codex-01", task_id="t-pin",
            model={"selected": "swe-2-flash-max"},
        )

    # subagent_router honors cooldown & pinned model without inventing headroom or retrying 429
    snaps = router.default_health_snapshots(
        REPO_ROOT,
        grok_state={"available": True, "healthy": True, "limit": 2, "occupied": 0},
        devin_state={"available": True, "healthy": False, "inCooldown": True, "httpStatus": 429, "limit": 0, "occupied": 0},
        sol_state={"available": True, "healthy": True, "limit": 4, "occupied": 0},
        junie_state={"available": True, "healthy": True, "allowEdit": False, "limit": 3, "occupied": 0},
    )
    assert snaps["devin"].headroom == 0 and snaps["devin"].in_cooldown is True
    # Pinned to devin ONLY with allow_model_switch=False -> refuses substitution
    pinned_spec = router.SubagentTaskSpec(
        goal="Pinned check cleanly",
        access="read-only",
        model="swe-2-1-max",
        allow_model_switch=False,
        allowed_providers=("devin",),
    )
    pinned_res = router.route_task(pinned_spec, snapshots=snaps, root=REPO_ROOT)
    assert pinned_res["ok"] is False

    # Safe alternate routing when Devin is throttled and complex/orchestration routes to SOL 6.2
    alt_spec = router.SubagentTaskSpec(
        goal="Complex architecture review during devin cooldown",
        access="read-only",
        difficulty="high",
        allowed_providers=("devin", "sol", "grok"),
    )
    alt_res = router.route_task(alt_spec, snapshots=snaps, root=REPO_ROOT)
    assert alt_res["ok"] is True and alt_res["provider"] == "sol"


def test_scenario_04_symmetric_11_fields_eye_budget_and_skill_router(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    cs.emit_v2_signal(
        store_dir, kind="REQUEST", sender="agy-01", task_id="t-sym", goal="Symmetric visibility check",
        session_id="sess-agy-1", subagent_ids=["sol-arch-1"], paths=["scripts/subagent_router.py"],
        deps=[], provider={"requested": "sol"}, model={"requested": "gpt-6.2-sol"},
        open_issues=["open-check-1"],
    )
    proto = cs.get_symmetric_protocol_status(store_dir)
    task = proto["tasks"]["t-sym"]
    for req_key in ("goal", "taskId", "sessionId", "subagentIds", "paths", "ownershipEpoch",
                    "dependsOn", "blocks", "model", "provider", "constraints", "rateLimit",
                    "verification", "openIssues", "updatedAtUtc", "peerConclusionAdvisoryOnly"):
        assert req_key in task

    agy_stat = agy_bridge.agy_status(REPO_ROOT)
    cdx_stat = codex_bridge.codex_status(REPO_ROOT)
    for prov_name in ("grok", "devin", "sol", "junie", "rule_breaker", "antigravity_cli"):
        assert agy_stat[prov_name]["reason"] == cdx_stat[prov_name]["reason"]
        assert agy_stat[prov_name]["headroom"] == cdx_stat[prov_name]["headroom"]

    eye_summary = eye_bus.query_eye(repo_root=REPO_ROOT, view="summary", cap_bytes=1360)
    assert len(json.dumps(eye_summary, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 1360
    assert eye_summary["ok"] is True and "admission" in eye_summary and "solModelCatalog" in eye_summary

    idx = skill_router.load_index(REPO_ROOT, skill_router.DEFAULT_INDEX)
    r1 = skill_router.resolve(idx, "대칭형 멀티에이전트 시야 공유", root=REPO_ROOT)
    assert r1["primary"] == "demo1-shared-vision-orchestrator"
    assert r1["optional"] == "demo1-symmetric-vision"
    r2 = skill_router.resolve(idx, "triad", root=REPO_ROOT)
    assert r2.get("status") != "error" and r2["primary"] is not None


def test_scenario_05_06_07_handoff_boot_and_timeout_unknown(tmp_path: Path) -> None:
    store_dir = tmp_path / "commanders"
    cs.emit_v2_signal(store_dir, kind="REQUEST", sender="codex-01", task_id="t-flow", goal="Handoff & recovery")
    h = cs.emit_v2_signal(store_dir, kind="HANDOFF", sender="codex-01", target="agy-01", task_id="t-flow")

    # Scenario 5: wrong-target / missing ACK cannot transfer ownership
    with pytest.raises(cs.ProtocolError, match="ack-target-mismatch"):
        cs.emit_v2_signal(store_dir, kind="ACK", sender="codex-02", target="codex-01", task_id="t-flow", reply_to=h["signal"])
    assert cs.get_symmetric_protocol_status(store_dir)["tasks"]["t-flow"]["owner"] == "codex-01"

    # Valid ACK transfers ownership + epoch; self-ACCEPT rejected until independent VERIFIED
    ack = cs.emit_v2_signal(store_dir, kind="ACK", sender="agy-01", target="codex-01", task_id="t-flow", reply_to=h["signal"])
    assert ack["owner"] == "agy-01" and ack["ownershipEpoch"] == 2

    # Scenario 6 & 7: RESERVED/RUNNING on old boot + timeout -> UNKNOWN blocks duplicate launch
    cs.emit_v2_signal(
        store_dir, kind="RESERVED", sender="agy-01", task_id="t-flow",
        binding={"bootId": "old-boot-001", "nativeRunId": "devin-xyz", "pid": 424242},
        live_execution_cap=4,
    )
    cs.emit_v2_signal(store_dir, kind="RUNNING", sender="agy-01", task_id="t-flow", binding={"bootId": "old-boot-001"})
    rec = cs.reconcile_boot_orphans(store_dir, "new-boot-002")
    assert len(rec["transitionedToUnknown"]) == 1
    with pytest.raises(cs.ProtocolError, match="unknown-state-must-reconcile-first"):
        cs.emit_v2_signal(store_dir, kind="RESERVED", sender="agy-01", task_id="t-flow", attempt=2, live_execution_cap=4)

    # Named pipe catch-up (Scenario 7 live on Windows + cursor replay)
    if os.name == "nt":
        listener = cs.PipeWakeupListener(store_dir, "codex-02")
        seen = []
        th = threading.Thread(target=lambda: seen.append(listener.accept_one() or {}), daemon=True)
        th.start()
        try:
            res = cs.emit_v2_signal(store_dir, kind="HANDOFF", sender="agy-01", target="codex-02", task_id="t-flow", notify_pipe=True)
            th.join(timeout=2.0)
            assert res["pipeWakeup"]["sent"] is True and seen[0]["revision"] == res["revision"]
        finally:
            listener.close()
    caught_up = cs.get_symmetric_protocol_status(store_dir, since_seq=0)
    assert len(caught_up["signals"]) >= 5


def test_scenario_08_overlap_lock_and_scenario_09_anti_pollution(tmp_path: Path) -> None:
    # Scenario 8: case-insensitive / cross-commander overlap lock
    coord_dir = tmp_path / "coord"
    r1 = guard.begin_commander_run(
        work_identity="wid-ov-1", run_id="agy-ov-1", commander="agy-01",
        provider="grok", access="edit", allowed_paths=["Scripts/Subagent_Router.py"],
        initial_state="RESERVED", store_dir=coord_dir,
    )
    assert r1["ok"] is True
    r2 = guard.begin_commander_run(
        work_identity="wid-ov-2", run_id="codex-ov-1", commander="codex-01",
        provider="grok", access="edit", allowed_paths=["scripts/subagent_router.py"],
        store_dir=coord_dir,
    )
    assert r2["ok"] is False and r2["reason"] == "commander_edit_overlap"

    # Scenario 9: context pollution stripping & independent verification gate
    isolated = ch.isolate_polluted_attempt(
        task_id="t-polluted",
        attempt=2,
        prior_run_id="run-bad-1",
        goal="Repair router cleanly",
        acceptance_criteria=["pytest passes", "exit 0"],
        deps=["t-pre-1"],
        verified_files={"scripts/subagent_router.py": "a" * 64},
        open_issues=["remaining-check-2"],
        commander_slot="codex-02",
        root_commander="codex-01",
        base_commit="deadbeef",
        worktree_path=r"D:\auto\공사\worktrees\codex-sol",
        raw_transcript="POISONED_TRANSCRIPT_DO_NOT_PROPAGATE",
        peer_claims=["Unverified peer says already green"],
    )
    serialized = json.dumps(isolated)
    assert "POISONED_TRANSCRIPT_DO_NOT_PROPAGATE" not in serialized
    assert "Unverified peer says already green" not in serialized
    assert isolated["taskId"] == "t-polluted"
    assert isolated["transcriptStripped"] is True
    assert isolated["peerConclusionAdvisoryOnly"] is True
    assert isolated["verifiedFiles"] == {"scripts/subagent_router.py": "a" * 64}
    assert isolated["acceptanceCriteria"] == ["pytest passes", "exit 0"]
    with pytest.raises(ValueError, match="invalid_verified_file_sha256"):
        ch.isolate_polluted_attempt(
            task_id="t-badhash", attempt=1, prior_run_id="r1", goal="Reject fake hash",
            acceptance_criteria=["ok"], verified_files={"scripts/foo.py": "not-a-sha256"},
        )


def test_scenario_10_alternate_cli_boundaries_and_antigravity_manual_gate() -> None:
    snaps = router.default_health_snapshots(
        REPO_ROOT,
        grok_state={"available": True, "healthy": True, "limit": 2, "occupied": 0},
        devin_state={"available": True, "healthy": False, "inCooldown": True, "limit": 0, "occupied": 0},
        sol_state={"available": True, "healthy": True, "limit": 4, "occupied": 0},
        junie_state={"available": True, "healthy": True, "allowEdit": False, "limit": 3, "occupied": 0},
    )
    assert snaps["antigravity_cli"].manual_only is True and snaps["antigravity_cli"].available is False
    assert snaps["rule_breaker"].supports_edit is False
    # Edit request refuses read-only rule_breaker & junie & manual antigravity_cli, selecting sol
    spec = router.SubagentTaskSpec(
        goal="Implement edit cleanly across allowed edit providers",
        access="edit",
        allowed_providers=("junie", "rule_breaker", "antigravity_cli", "sol"),
    )
    out = router.route_task(spec, snapshots=snaps, root=REPO_ROOT)
    assert out["ok"] is True and out["provider"] == "sol"
    assert "antigravity_cli" not in [out["provider"], *out["fallbackChain"]]
    assert out["skipped"].get("junie") == "read_only_only"
    assert out["skipped"].get("rule_breaker") == "read_only_only"
