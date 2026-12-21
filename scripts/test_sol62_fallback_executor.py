#!/usr/bin/env python3
"""Comprehensive tests for Devin -> SOL 6.2 automatic fallback, verification, recovery, and KPIs."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
TOOLS_SUB = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-sub"
for p in (str(SCRIPT_DIR), str(TOOLS_SUB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_orchestrate as orch  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402
import fleet_fallback_metrics as metrics  # noqa: E402
import provider_fallback as pf  # noqa: E402
import sol62_fallback_executor as s62  # noqa: E402


# Deterministic fixture for exercising provider-token redaction.
_SYNTHETIC_PROVIDER_TOKEN = "".join(("sk-", "secret", "1234567890", "abcd"))


def test_missing_effort_selector_uses_high_without_overriding_explicit_tier(monkeypatch):
    monkeypatch.setattr(s62, "_dyn_alloc", None)
    for role in ("sol-architect", "sol-verifier"):
        assert s62._resolve_fallback_effort({}, role=role) == ("high", "selector_unavailable")
        assert s62._resolve_fallback_effort({}, role=role, effort="auto") == ("high", "selector_unavailable")
        assert s62._resolve_fallback_effort({}, role=role, effort="ultra") == ("ultra", "explicit")


@pytest.fixture
def tmp_env(tmp_path: Path):
    store = tmp_path / "coord-store"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    target_file = repo / "scripts" / "sample_target.py"
    target_file.write_text("VALUE = 1\n", encoding="utf-8")
    return SimpleNamespace(tmp=tmp_path, store=store, repo=repo, target_rel="scripts/sample_target.py")


# 1. Classification tests
@pytest.mark.parametrize(
    ("job", "status", "health", "cap", "expected_decision", "expected_eligible"),
    [
        ({"stage": "ACCESS_HOLD", "blockerReason": "rate_limited"}, {"state": "FAILED", "reason": "http_429"}, {"action": "STOP_NO_RETRY"}, {"effectiveModelCap": 0}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "ACTIVE"}, {"state": "FAILED", "httpStatus": 401}, {"action": "STOP_NO_RETRY"}, {"effectiveModelCap": 5}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "ACTIVE"}, {"state": "FAILED", "reason": "403 forbidden"}, {"action": "STOP_NO_RETRY"}, {"effectiveModelCap": 5}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "REGISTRATION_HOLD", "blockerReason": "sub_registration_owner_exited"}, {}, {}, {"effectiveModelCap": 5}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "NO_RESULT"}, {"state": "EXITED_UNVERIFIED", "reason": "hot_loop_detected"}, {"action": "ESCALATE_SOL"}, {"effectiveModelCap": 5}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "ACTIVE"}, {"state": "NEEDS_CONFIRM", "reason": "fallback_exited", "fallback": {"provider": "sol", "exit": 0}}, {}, {"effectiveModelCap": 0}, "VERIFY_ONLY_SOL2", True),
        ({"stage": "ACTIVE", "run_id": "r-ambig"}, {"state": "DELIVERY_UNKNOWN"}, {}, {"effectiveModelCap": 0}, "AMBIGUOUS_HOLD", False),
        ({"stage": "ACTIVE", "executor": "sol62_fallback"}, {}, {}, {"effectiveModelCap": 10}, "KEEP_SOL62_IN_FLIGHT", False),
        ({"stage": "READY"}, {}, {}, {"effectiveModelCap": 10}, "ROUTE_TO_DEVIN", False),
        ({"stage": "READY"}, {}, {}, {"effectiveModelCap": 0, "reason": "account_cooldown_wait"}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "REVIEW"}, {"state": "NEEDS_CONFIRM", "returned": True, "accepted": False, "reason": "fallback_exited", "fallbackProvider": "junie"}, {}, {"effectiveModelCap": 0}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "ACCESS_HOLD", "blockerReason": "rate_limited"}, {"state": "NEEDS_CONFIRM", "returned": True, "accepted": False, "nativeStarted": False, "reason": "rate_limit_no_replay"}, {}, {"effectiveModelCap": 0}, "EXECUTE_SOL62_FALLBACK", True),
        ({"stage": "REVIEW"}, {"state": "DONE", "returned": True, "accepted": False, "nativeStarted": True}, {}, {"effectiveModelCap": 0}, "AMBIGUOUS_HOLD", False),
    ],
)
def test_classify_fallback_eligibility_matrix(job, status, health, cap, expected_decision, expected_eligible):
    res = s62.classify_fallback_eligibility(job, status, health, cap)
    assert res["decision"] == expected_decision
    assert res["eligible"] is expected_eligible
    assert res["retryDevin"] is False or expected_decision == "ROUTE_TO_DEVIN"


@pytest.mark.parametrize("cap", [None, {}, {"effectiveModelCap": False},
    {"effectiveModelCap": 0, "stateUnconfirmed": True},
    {"effectiveModelCap": 0, "reason": "state_unconfirmed"},
])
def test_unknown_capacity_cannot_start_fallback(cap):
    result = s62.classify_fallback_eligibility({"stage": "READY"}, devin_capacity=cap)
    assert (result["decision"], result["eligible"], result["retryDevin"]) == ("AMBIGUOUS_HOLD", False, False)


@pytest.mark.parametrize("cap", [0, 3, 10, 20])
def test_confirmed_capacity_and_fair_share_recovery(cap):
    job = {"stage": "READY", "blockerReason": "fair_share_wait"}
    snapshot = {"effectiveModelCap": cap, "stateUnconfirmed": False}
    waiting = s62.classify_fallback_eligibility(job, devin_capacity=snapshot, native_admission_hold="fair_share_wait")
    assert (waiting["eligible"], waiting["retryDevin"], waiting["reason"]) == (False, False, "fair_share_wait")
    recovered = s62.classify_fallback_eligibility(job, devin_capacity=snapshot)
    assert recovered["decision"] == ("ROUTE_TO_DEVIN" if cap else "EXECUTE_SOL62_FALLBACK")


def test_terminal_but_unbound_devin_result_cannot_start_fallback():
    job = {"stage": "ACTIVE", "run_id": "r-parent", "bindHold": True}
    status = {"run_id": "r-parent", "state": "FAILED", "terminal": True, "httpStatus": 429}
    result = s62.classify_fallback_eligibility(job, status, devin_capacity={"effectiveModelCap": 0})
    assert (result["decision"], result["eligible"]) == ("AMBIGUOUS_HOLD", False)


@pytest.mark.parametrize(("review_state", "bound_run", "eligible"), [
    ("NATIVE_ACTIVE", "r-parent", False),
    ("NATIVE_REVIEW_READY", "r-parent", False),
    ("NATIVE_TIMEOUT_HOLD", "r-parent", False),
    ("NATIVE_DISABLED", "r-parent", True),
    ("NATIVE_ACTIVE", "r-old", True),
])
def test_direct_sol_respects_bound_native_review(review_state, bound_run, eligible):
    job = {"run_id": "r-parent", "stage": "NO_RESULT",
           "nativeRateLimitReview": {"state": review_state, "sourceRunId": bound_run}}
    status = {"run_id": "r-parent", "state": "FAILED", "terminal": True,
              "httpStatus": 429, "reason": "rate_limit_no_replay"}
    result = s62.classify_fallback_eligibility(job, status, {}, {"effectiveModelCap": 0})
    assert result["eligible"] is eligible
    if not eligible:
        assert result["reason"] == "reconcile_native_review_before_fallback"


@pytest.mark.parametrize(("tag", "result"), [
    ("SOL62_RESULT_JSON", {"status": "DONE", "acceptance": [{"result": "PASS"}]}),
    ("SOL62_VERIFY_JSON", {"verdict": "PASS", "evidence": ["checkpoint validation -> exit 0"]}),
])
def test_native_fence_language_identifies_the_result(tag, result):
    message = f"```{tag}\n{json.dumps(result)}\n```\n```json\n{{\"unrelated\": true}}\n```"
    assert s62._extract_tagged_json(message, tag) == result


def test_invalid_tagged_verdict_cannot_use_an_unrelated_json_block():
    message = '```SOL62_VERIFY_JSON\ninvalid JSON\n```\n```json\n{"verdict":"PASS"}\n```'
    assert s62._extract_tagged_json(message, "SOL62_VERIFY_JSON") is None


# 2. Compressed handoff packet & secret redaction tests
def test_handoff_packet_contains_all_6_fields_and_redacts_secrets(tmp_env):
    worker = {
        "worker": "w-auth",
        "run_id": "20261201-010101-test-abcdef",
        "access": "edit",
        "allowed_paths": [tmp_env.target_rel],
        "failedHypotheses": [f"Tried {_SYNTHETIC_PROVIDER_TOKEN} token"],
    }
    status = {"state": "FAILED", "reason": "http_429", "accepted": False, "acceptanceStatus": "FAIL"}
    health = {"reason": "rate_limit_no_replay", "failureClass": "PROVIDER_LIMIT_OR_COOLDOWN", "signals": ["no_retry_401_403_429_or_limit"]}
    pkt_in = {
        "changedFiles": [{"path": tmp_env.target_rel, "sha256": "a" * 64}],
        "verification": {"state": "FAILED", "accepted": False},
    }
    plan_w = {
        "worker": "w-auth",
        "goal": "Fix sample target cleanly",
        "access": "edit",
        "allowed_paths": [tmp_env.target_rel],
        "acceptance": ["Check VALUE == 2"],
    }
    handoff = s62.build_sol62_handoff_packet(worker, status, health, plan_worker=plan_w, packet=pkt_in, repo_root=tmp_env.repo)
    assert handoff["originalRunId"] == "20261201-010101-test-abcdef"
    assert handoff["goal"] == "Fix sample target cleanly"
    assert handoff["changedFiles"][0]["path"] == tmp_env.target_rel
    assert handoff["allowedPaths"] == [tmp_env.target_rel]
    assert tmp_env.target_rel in handoff["preimageSha256"]
    assert handoff["failureReason"] == "rate_limit_no_replay"
    assert handoff["priorVerification"]["state"] == "FAILED"
    assert handoff["remainingAcceptance"] == ["Check VALUE == 2"]
    assert len(handoff["compressedContext"]) <= 1200
    serialized = json.dumps(handoff)
    assert _SYNTHETIC_PROVIDER_TOKEN not in serialized
    assert "[REDACTED]" in serialized


def test_sol_handoff_preserves_a_masked_literal_in_both_prompts(tmp_env):
    check = "Verify the result is 'password=[REDACTED] ERR_01'"
    task = {"worker": "w-exact", "goal": "Validate the exact redaction output",
            "access": "read-only", "acceptance": [check]}
    handoff = s62.build_sol62_handoff_packet(task, plan_worker=task, repo_root=tmp_env.repo)
    assert handoff["acceptance"] == handoff["remainingAcceptance"] == [check]
    assert "[REDACTED]]" not in json.dumps(handoff)
    assert check in s62._build_worker_prompt(handoff)
    assert check in s62._build_verifier_prompt(handoff, {}, {})


def test_verifier_prompt_embeds_bounded_redacted_worker_findings_excerpt(tmp_env):
    secret = _SYNTHETIC_PROVIDER_TOKEN
    findings = (
        "## Findings\n"
        "- verified scripts/sample_target.py:1 on live files\n"
        f"- diagnostic token {secret}\n"
        + ("extra detail line\n" * 400)
        + 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"claimed"}\n```'
    )
    handoff = {
        "worker": "w-findings",
        "allowedPaths": [tmp_env.target_rel],
        "baseCommit": "",
        "acceptance": ["Verify target behavior -> exit 0"],
    }
    prompt = s62._build_verifier_prompt(
        handoff,
        {"sessionDir": "restricted-session-dir", "lastMessage": findings},
        {"status": "DONE", "summary": "claimed"},
    )
    assert "## Worker Findings Excerpt" in prompt
    assert "verified scripts/sample_target.py:1 on live files" in prompt
    assert secret not in prompt
    assert "[REDACTED]" in prompt
    assert "worker claims are not evidence" in prompt.lower()
    assert "Inspect the LIVE workspace files" in prompt
    excerpt = s62._worker_findings_excerpt({"lastMessage": findings})
    assert len(excerpt) <= s62._WORKER_FINDINGS_EXCERPT_LIMIT


def test_verifier_prompt_redacts_session_dir_and_absolute_os_paths(tmp_env):
    win_sd = r"C:\Users\alice\repo\data\agent-handoff\agy-codex\20261204-run1"
    win_path = r"C:\Users\alice\secret\notes.txt:12"
    posix_path = "/Users/alice/workspace/scripts/leak.py:8"
    findings = (
        "## Findings\n"
        "- verified scripts/sample_target.py:1 cleanly\n"
        f"- checked {win_path} and {posix_path} plus /tmp and https://developers.openai.com/plugins/build/plugins\n"
        f"- diagnostic token {_SYNTHETIC_PROVIDER_TOKEN}\n"
    )
    handoff = {
        "worker": "w-paths",
        "allowedPaths": [tmp_env.target_rel],
        "baseCommit": "",
        "acceptance": ["Verify scripts/sample_target.py -> exit 0"],
    }
    secret = "sk-" + "secret1234567890abcd"
    for sd in (win_sd, "/tmp/sol62-worker-session", secret):
        prompt = s62._build_verifier_prompt(
            handoff,
            {"sessionDir": sd, "lastMessage": findings},
            {"status": "DONE", "summary": f"saw {win_path}", "evidence": [posix_path, "scripts/sample_target.py:1"]},
        )
        assert sd not in prompt
        assert win_path not in prompt
        assert posix_path not in prompt
        assert "/tmp" not in prompt
        assert secret not in prompt
        assert "[REDACTED]" in prompt
        assert "[REDACTED_PATH]" in prompt
        assert "scripts/sample_target.py:1" in prompt
        assert "https://developers.openai.com/plugins/build/plugins" in prompt


# 3. Duplicate execution & lease collision prevention
def test_run_sol62_fallback_prevents_alive_pid_and_overlap_and_releases_lease(tmp_env):
    worker = {
        "worker": "w-edit",
        "run_id": "20261201-020202-edit-123456",
        "access": "edit",
        "allowed_paths": [tmp_env.target_rel],
    }
    # Alive PID must be refused
    alive_res = s62.run_sol62_fallback_job(
        worker, {"pid": 9999}, {"reason": "stalled"},
        store_dir=tmp_env.store, repo_root=tmp_env.repo,
        pid_alive_fn=lambda _: True,
    )
    assert alive_res["ok"] is False
    assert alive_res["reason"] == "old_pid_still_alive"

    # Overlapping active job must be refused
    overlap_res = s62.run_sol62_fallback_job(
        worker, {}, {"reason": "rate_limited"},
        active_jobs={"other-job": {"worker": "other-job", "access": "edit", "stage": "ACTIVE", "allowed_paths": [tmp_env.target_rel]}},
        store_dir=tmp_env.store, repo_root=tmp_env.repo,
        pid_alive_fn=lambda _: False,
    )
    assert overlap_res["ok"] is False
    assert "scope_overlap_with:other-job" in overlap_res["reason"]

    # Hold a prior Devin claim on the file; run_sol62_fallback_job must release it, claim sol62-fb-*, then release in finally
    store = coord.Store(tmp_env.store)
    claim, rc = coord.cmd_claim_edit(store, SimpleNamespace(worker="w-edit", path=[tmp_env.target_rel], pid=None, ttl_sec=600, run_id=worker["run_id"]))
    assert rc == 0
    claims_seen_during_exec = []

    def fake_exec(prompt, **kwargs):
        with store.mutex():
            claims_seen_during_exec.extend(store.load().get("claims") or [])
        return {
            "ok": True,
            "model": "gpt-6.2-sol",
            "effort": "ultra",
            "sessionDir": str(tmp_env.tmp / "s-worker"),
            "threadId": "thr-worker",
            "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"Updated","acceptance":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"ok"}]}\n```',
        }

    def fake_verify(prompt, **kwargs):
        assert kwargs["role"] == "sol-verifier"
        assert kwargs["sandbox"] == "read-only"
        return {
            "ok": True,
            "model": "gpt-6.2-sol",
            "effort": "ultra",
            "sessionDir": str(tmp_env.tmp / "s-verifier"),
            "threadId": "thr-verifier",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"Verified","evidence":["sample_target.py:1"],"checks":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"ok"}],"defects":[]}\n```',
        }

    res = s62.run_sol62_fallback_job(
        {**worker, "claim": claim["claim"]},
        {"run_id": worker["run_id"], "state": "FAILED", "terminal": True},
        {"reason": "http_429"},
        fleet_id="test-lease-fleet",
        store_dir=tmp_env.store,
        repo_root=tmp_env.repo,
        exec_fn=fake_exec,
        verify_fn=fake_verify,
        pid_alive_fn=lambda _: False,
    )
    assert res["ok"] is True
    assert res["accepted"] is True
    assert any(c["worker"] == "sol62-fb-w-edit" for c in claims_seen_during_exec)
    with store.mutex():
        assert store.load()["claims"] == []


@pytest.mark.parametrize("mismatch", ["generation", "acquisition", "run", "scope", "receipt", "owner"])
def test_fallback_refuses_unproven_prior_release(tmp_env, mismatch):
    store = coord.Store(tmp_env.store)
    paths = [tmp_env.target_rel, "scripts/second.py"] if mismatch == "scope" else [tmp_env.target_rel]
    run_id = "deployed-prior"
    prior, rc = coord.cmd_claim_edit(store, SimpleNamespace(worker="w-edit", path=paths,
        pid=os.getpid() if mismatch == "owner" else None, ttl_sec=600, run_id=run_id))
    assert rc == 0
    claim = dict(prior["claim"])
    job = {"worker": "w-edit", "run_id": run_id if mismatch != "run" else "different-run", "claim": claim}
    if mismatch == "generation":
        claim.pop("generation")
    if mismatch == "acquisition":
        claim["acquiredAt"] = "1970-01-01T00:00:00+00:00"
    if mismatch == "scope":
        claim["paths"] = [tmp_env.target_rel]
    if mismatch == "receipt":
        released, rc = coord.cmd_release_edit(store, SimpleNamespace(worker="w-edit", path=paths, pid=None,
            run_id=run_id, claim_gen=claim["generation"], claim_acquired_at=claim["acquiredAt"]))
        assert (rc, released["released"]) == (0, paths)
    assert s62._release_prior_claim(job, store, [tmp_env.target_rel]) is False
    assert store.load()["claims"] == ([] if mismatch == "receipt" else [prior["claim"]])
    if mismatch == "receipt":
        job.update(released=True, releaseReceipt=s62._claim_receipt(claim, run_id))
        assert s62._release_prior_claim(job, store, paths) is True


# 4. Capacity reservation + priority/DAG serialization + independent SOL #2 enforcement
@pytest.mark.parametrize("bundle", [False, True])
@pytest.mark.parametrize(("transition", "reason"), [
    ("register", "fallback_candidate_changed"),
    ("recover", "devin_capacity_healthy"),
    ("unconfirmed", "state_unconfirmed"),
    ("fair_share_wait", "fair_share_wait"),
])
def test_takeover_rechecks_candidate_after_acquiring_sol_slot(tmp_env, bundle, transition, reason):
    job = {"worker": "w-race", "stage": "READY", "access": "read-only"}
    refreshes = []

    def refresh():
        refreshes.append(transition)
        if transition == "register":
            return {**job, "run_id": "r-late"}, {"run_id": "r-late", "state": "PENDING"}, {"effectiveModelCap": 0}, None
        if transition == "recover":
            return job, {}, {"effectiveModelCap": 3}, None
        if transition == "unconfirmed":
            return job, {}, {"effectiveModelCap": 0, "stateUnconfirmed": True}, None
        return job, {}, {"effectiveModelCap": 0}, "fair_share_wait"

    options = {"store_dir": tmp_env.store, "repo_root": tmp_env.repo,
               "exec_fn": lambda *a, **k: pytest.fail("stale candidate launched"),
               "verify_fn": lambda *a, **k: pytest.fail("stale candidate reached acceptance")}
    if bundle:
        result = s62.run_sol62_bundled_fallback({"members": [{"jobId": "race", "job": job,
                                                            "item": {"reason": "account_cooldown_wait"}}]},
                                               refresh_member=lambda member: refresh() if member == "race" else None,
                                               **options)
    else:
        result = s62.run_sol62_fallback_job(job, health={"reason": "account_cooldown_wait"},
                                          refresh_candidate=refresh, **options)
    assert refreshes == [transition]
    assert (result["stage"], result["accepted"], result["reason"]) == ("CLAIM_WAIT", False, reason)
    assert s62._read_sol_pool_count(tmp_env.store / "sol62-active-pool.json") == 0


def test_scheduler_reserves_verifier_and_enforces_independent_sol2(tmp_env):
    deps = {"j-low": {}, "j-root": {}, "j-child": {"j-root": "PASS"}, "j-leaf": {"j-child": "PASS"}}
    candidates = [
        {"jobId": "j-low", "worker": "w-low", "priority": 2},
        {"jobId": "j-root", "worker": "w-root", "priority": 1},
        {"jobId": "j-p0", "worker": "w-p0", "priority": 0},
    ]
    sched = s62.plan_sol62_fallback_schedule(
        candidates,
        jobs={},
        dependencies=deps,
        max_sol_fallback=2,
        reserve_verifier_slots=1,
        active_codex_fn=lambda: 17,
        free_ram_fn=lambda: 24.0,
        global_codex_cap=20,
    )
    # 20 - 17 - 1(reserved verifier) = 2 admitted
    assert [c["jobId"] for c in sched["admitted"]] == ["j-p0", "j-root"]
    assert [d["jobId"] for d in sched["deferred"]] == ["j-low"]
    assert sched["deferred"][0]["waitReason"] == "sol62_capacity_serialized"

    # Reusing worker session/threadId for SOL #2 verification MUST fail independence!
    same_session_res = s62.run_sol62_fallback_job(
        {"worker": "w-ind", "access": "read-only"},
        {},
        {"reason": "rate_limited"},
        fleet_id="test-ind-fleet",
        store_dir=tmp_env.store,
        repo_root=tmp_env.repo,
        exec_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "same-dir", "threadId": "same-thr",
            "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"ok","acceptance":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"ok"}]}\n```',
        },
        verify_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "same-dir", "threadId": "same-thr",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"self","evidence":["x"],"checks":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"ok"}],"defects":[]}\n```',
        },
        pid_alive_fn=lambda _: False,
    )
    assert same_session_res["ok"] is False
    assert same_session_res["accepted"] is False
    assert same_session_res["stage"] == "FAIL"
    assert same_session_res["verification"]["independentSession"] is False


# 5. Rebalancer integration + Progress DAG + Devin Recovery Auto-Rebalance
def test_rebalancer_shares_apply_lock_and_leaves_unrelated_manifest_free(tmp_env):
    held = tmp_env.tmp / "held.fleet-progress.json"
    other = tmp_env.tmp / "other.fleet-progress.json"
    for manifest in (held, other):
        manifest.write_text(json.dumps({"fleetId": manifest.stem, "workers": []}), encoding="utf-8")
    before = held.read_bytes()
    with coord.Store(held.with_name(held.name + ".lock")).mutex():
        result = reb.rebalance_fleet(held, apply=True, repo_root=tmp_env.repo)
        assert result["reason"] == "manifest-apply-busy"
        assert result["ok"] is False
        assert reb.rebalance_fleet(held, apply=False, repo_root=tmp_env.repo)["ok"] is True
        assert reb.rebalance_fleet(other, apply=True, repo_root=tmp_env.repo)["ok"] is True
    assert held.read_bytes() == before


@pytest.mark.parametrize(("worker_thread", "evidence", "expected"), [
    ("", ["check: exit 0"], False),
    ("worker-thread", [], False),
    ("worker-thread", ["check: exit 0"], True),
])
def test_independent_verification_requires_identity_and_evidence(tmp_env, worker_thread, evidence, expected):
    receipt = {"verdict": "PASS", "evidence": evidence, "checks": [{"check": "check", "result": "PASS", "evidence": "ok"}]}
    result = s62.verify_sol62_fallback_independently(
        {"worker": "evidence-worker", "access": "read-only", "acceptance": ["check"],
         "allowedPaths": [], "baseCommit": ""},
        {"threadId": worker_thread}, {"acceptance": [{"check": "check", "result": "NOT_RUN"}]},
        repo_root=tmp_env.repo,
        verify_fn=lambda *args, **kwargs: {
            "ok": True, "threadId": "other-thread",
            "lastMessage": "SOL62_VERIFY_JSON\n```json\n" + json.dumps(receipt) + "\n```",
        },
    )
    assert result["ok"] is expected


def test_rebalancer_persists_unknown_sol_delivery_without_replay(tmp_env):
    manifest = tmp_env.tmp / "manifest.json"
    run_id = "20261201-010101-test-111111"
    manifest.write_text(json.dumps({
        "fleetId": "unknown-delivery", "store": str(tmp_env.store),
        "workers": [{"worker": "w-429", "run_id": run_id, "access": "read-only"}],
    }), encoding="utf-8")
    status = {"run_id": run_id, "state": "FAILED", "terminal": True,
              "httpStatus": 429, "reason": "rate_limit_no_replay"}
    executions = []

    def time_out(*args, **kwargs):
        executions.append(kwargs["action"])
        return {"ok": False, "timedOut": True, "reason": "sol_delivery_unreconciled",
                "sessionDir": "session-under-reconciliation", "threadId": "original-sol-thread"}

    def rebalance():
        return reb.rebalance_fleet(
            manifest, apply=True, sol_fallback=True, max_sol_fallback=2, repo_root=tmp_env.repo,
            batch_status_fn=lambda ids: {"ok": True, "results": [status]},
            pid_alive_fn=lambda _: False, sol_exec_fn=time_out,
            sol_verify_fn=lambda *args, **kwargs: pytest.fail("unconfirmed worker cannot be verified"),
            devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
        )

    assert rebalance()["solFallbacks"][0]["stage"] == "SOL_DELIVERY_HOLD"
    assert rebalance()["solFallbacks"] == []
    assert len(executions) == 1
    disk = json.loads(manifest.read_text(encoding="utf-8"))["workers"][0]
    assert disk["run_id"] == run_id
    assert (disk["stage"], disk["state"]) == ("SOL_DELIVERY_HOLD", "DELIVERY_UNKNOWN")
    assert not disk["terminal"] and not disk["released"] and not disk["accepted"]
    assert disk["acceptanceStatus"] == "UNKNOWN"
    assert disk["solFallback"]["threadId"] == "original-sol-thread"


def test_rebalancer_rechecks_late_native_delivery(tmp_env):
    manifest = tmp_env.tmp / "manifest.json"
    run_id = "20261201-010101-test-111111"
    job = {"worker": "w-429", "run_id": run_id, "access": "read-only"}
    manifest.write_text(json.dumps({"store": str(tmp_env.store), "workers": [job]}), encoding="utf-8")
    looked_up = []
    initial = {"run_id": run_id, "state": "FAILED", "terminal": True, "httpStatus": 429}
    late = {**initial, "state": "DONE", "returned": True, "accepted": True, "httpStatus": None}

    def status(ids):
        assert ids == [run_id]
        looked_up.append(run_id)
        return {"ok": True, "results": [initial if len(looked_up) == 1 else late]}

    result = reb.rebalance_fleet(
        manifest, apply=True, sol_fallback=True, repo_root=tmp_env.repo, batch_status_fn=status,
        pid_alive_fn=lambda _: False, devin_capacity_fn=lambda: {"effectiveModelCap": 0},
        sol_exec_fn=lambda *a, **k: pytest.fail("late native delivery was overwritten"),
        sol_verify_fn=lambda *a, **k: pytest.fail("late native delivery was overwritten"),
    )
    assert looked_up == [run_id, run_id]
    assert result["solFallbacks"][0]["reason"] == "already_accepted"
    assert json.loads(manifest.read_text(encoding="utf-8"))["workers"] == [job]


def test_rebalancer_sol_fallback_executes_and_persists(tmp_env):
    manifest = tmp_env.tmp / "manifest.json"
    existing_sol = tmp_env.repo / "var" / "grokbot-codex-runs" / "existing-native-sol"
    existing_sol.mkdir(parents=True)
    manifest.write_text(
        json.dumps({
            "fleetId": "test-reb-fb",
            "store": str(tmp_env.store),
            "workers": [
                {"worker": "w-429", "run_id": "20261201-010101-test-111111", "access": "read-only"},
                {"worker": "w-sol-prev", "run_id": "20261201-010101-test-222222", "access": "read-only"},
            ],
        }),
        encoding="utf-8",
    )
    statuses = [
        {"run_id": "20261201-010101-test-111111", "state": "FAILED", "terminal": True, "httpStatus": 429, "reason": "rate_limit_no_replay"},
        {"run_id": "20261201-010101-test-222222", "state": "NEEDS_CONFIRM", "terminal": True,
         "returned": True, "reason": "fallback_exited", "fallbackProvider": "sol", "fallbackEvidence": str(existing_sol)},
    ]
    calls = {"exec": 0, "verify": 0}

    def exec_fn(*a, **kw):
        calls["exec"] += 1
        return {
            "ok": True, "sessionDir": f"s-exec-{calls['exec']}", "threadId": f"t-exec-{calls['exec']}",
            "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"done","acceptance":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"e"}]}\n```',
        }

    def verify_fn(*a, **kw):
        calls["verify"] += 1
        return {
            "ok": True, "sessionDir": f"s-ver-{calls['verify']}", "threadId": f"t-ver-{calls['verify']}",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"pass","evidence":["e"],"checks":[{"check":"Verify target behavior -> exit 0","result":"PASS","evidence":"e"}],"defects":[]}\n```',
        }

    res = reb.rebalance_fleet(
        manifest, apply=True, sol_fallback=True, max_sol_fallback=2,
        repo_root=tmp_env.repo,
        batch_status_fn=lambda ids: {"ok": True, "results": statuses},
        batch_verify_fn=lambda ids: pytest.fail(f"managed SOL results already have a verifier: {ids}"),
        pid_alive_fn=lambda _: False,
        sol_exec_fn=exec_fn,
        sol_verify_fn=verify_fn,
        devin_capacity_fn=lambda: {"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
    )
    assert calls["exec"] == 1  # w-sol-prev skipped re-execution (VERIFY_ONLY_SOL2)
    assert calls["verify"] == 2
    assert len(res["solFallbacks"]) == 2
    disk = json.loads(manifest.read_text(encoding="utf-8"))
    for w in disk["workers"]:
        assert w["executor"] == "sol62_fallback"
        assert w["accepted"] is True
        assert w["sol2Verification"]["verdict"] == "PASS"


def test_progress_tick_fallback_and_devin_recovery_rebalance(tmp_env):
    plan = tmp_env.tmp / "fleet.plan.json"
    manifest = tmp_env.tmp / "fleet.fleet-progress.json"
    plan.write_text(
        json.dumps({
            "tasks": [
                {"worker": "t1", "goal": "Task 1", "access": "read-only", "allowed_paths": [], "acceptance": ["Check 1"]},
                {"worker": "t2", "goal": "Task 2", "access": "read-only", "allowed_paths": [], "acceptance": ["Check 2"], "after": ["t1"]},
                {"worker": "t3", "goal": "Task 3", "access": "read-only", "allowed_paths": [], "acceptance": ["Check 3"]},
            ]
        }),
        encoding="utf-8",
    )
    # Seed progress manifest: t1 ACCESS_HOLD (rate_limited), t2 READY (after t1), t3 ACTIVE via sol62_fallback
    ns = "fc-" + __import__("hashlib").sha256(os.path.normcase(str(manifest.resolve())).encode()).hexdigest()[:16]
    manifest.write_text(
        json.dumps({
            "schema": progress.SCHEMA,
            "planSha256": __import__("hashlib").sha256(plan.read_bytes()).hexdigest(),
            "slots": 5,
            "store": str(tmp_env.store),
            "solFallbackPolicy": {"enabled": True, "maxConcurrent": 2, "reserveVerifierSlots": 1},
            "jobs": {
                "t1": {"worker": f"{ns}-t1", "access": "read-only", "allowed_paths": [], "stage": "ACCESS_HOLD", "blockerReason": "rate_limited", "run_id": "brief-111111111111111111111111", "started": False, "released": False},
                "t2": {"worker": f"{ns}-t2", "access": "read-only", "allowed_paths": [], "stage": "READY", "run_id": None, "started": False, "released": False},
                "t3": {"worker": f"{ns}-t3", "access": "read-only", "allowed_paths": [], "stage": "ACTIVE", "executor": "sol62_fallback", "run_id": None, "started": True, "released": False},
            },
        }),
        encoding="utf-8",
    )

    submitted_to_devin = []

    class FakeFleet:
        MAX_WORKERS = 20
        DEFAULT_TTL_SEC = 3600
        DEFAULT_STORE = tmp_env.store
        REPO_ROOT = tmp_env.repo
        offload = SimpleNamespace(DEVIN_SUB="fake")

        @staticmethod
        def validate_plan(specs, auto_route=True):
            norms = [{"index": i, "context": s.get("context", ""), **s, "priority": 1, "difficulty": "low", "model": "swe-2-1-max"} for i, s in enumerate(specs)]
            return norms, [], []

        @staticmethod
        def run_devin_sub(argv, devin_sub=None, timeout=180):
            if argv[0] == "status":
                return {"ok": True, "runs": [{"run_id": "brief-111111111111111111111111", "state": "FAILED", "reason": "rate_limit_no_replay", "terminal": True, "returned": False, "started": False}]}
            return {"ok": True, "results": []}

        @staticmethod
        def _claim_and_delegate(spec, args):
            submitted_to_devin.append(spec["worker"])
            return {"ok": True, "run_id": "brief-222222222222222222222222", "state": "PENDING"}

    # Phase A: Devin recovered (cap=5) -> t1 (failed) executes SOL 6.2 fallback -> PASS,
    # t3 (already running sol62_fallback) stays untouched (ACTIVE),
    # and newly unblocked t2 routes to Devin!
    args = SimpleNamespace(
        plan=str(plan), manifest=str(manifest), slots=None, admission_slots=None, store=None,
        watch_sec=0, interval=60, max_interval=120, auto_finalize=False, agy_intake=False,
        handoff_only=False, take_handoff=False, handoff_ref=None, instruction_ref=None,
        sol_review=None, sol_on_rate_limit=False, auto_sol_fallback=True, max_sol_fallback=2,
        _devin_capacity_fn=lambda: {"effectiveModelCap": 5, "reason": "configured_ceiling"},
        _host_resources_fn=lambda: {"cpuPercent": 20.0, "freeRamGB": 24.0},
        _active_codex_fn=lambda: 0,
        _free_ram_fn=lambda: 24.0,
        _sol_exec_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "w-dir-1", "threadId": "w-thr-1",
            "lastMessage": 'SOL62_RESULT_JSON\n```json\n{"status":"DONE","summary":"t1 done","acceptance":[{"check":"Check 1","result":"PASS","evidence":"ok"}]}\n```',
        },
        _sol_verify_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "v-dir-1", "threadId": "v-thr-1",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"t1 verified","evidence":["ok"],"checks":[{"check":"Check 1","result":"PASS","evidence":"ok"}],"defects":[]}\n```',
        },
    )
    args.agy_intake = True
    intake = progress.tick(manifest, args, FakeFleet)
    assert intake["jobs"]["t1"]["stage"] == "ACCESS_HOLD"
    assert intake["jobs"]["t1"]["run_id"] == "brief-111111111111111111111111"
    assert not submitted_to_devin
    args.agy_intake = False
    state = progress.tick(manifest, args, FakeFleet)
    assert state["devinRecoveryState"]["recovered"] is True
    assert state["jobs"]["t1"]["stage"] == "PASS"
    assert state["jobs"]["t1"]["executor"] == "sol62_fallback"
    assert state["jobs"]["t3"]["stage"] == "ACTIVE"
    assert state["jobs"]["t3"]["executor"] == "sol62_fallback"  # Never interrupted!
    assert state["jobs"]["t2"]["stage"] == "ACTIVE"
    assert state["jobs"]["t2"]["run_id"] == "brief-222222222222222222222222"
    assert submitted_to_devin == [f"{ns}-t2"]


# 6. provider_fallback double-counting fix + MCP wrapper + metrics comparison
def test_provider_fallback_no_double_counting_and_verifier_reserve(tmp_path):
    bridge = SimpleNamespace(
        REPO=str(tmp_path),
        HERE=str(tmp_path),
        free_ram_gb=lambda: 16.0,
        rjson=lambda *a, **kw: {},
        ps_count=lambda exe, pat, strict=True: 1,  # 1 live codex.exe exec (same as 1 owned)
    )
    cfg = {"fallbackSolLimit": 2, "reserveSolVerifierSlots": 1, "codexExecGlobalMax": 20, "fallbackGrokLimit": 0, "fallbackMcpCliLimit": 0}
    peers = [{"state": "RUNNING", "fallback": {"provider": "sol"}}]
    cands = [{"access": "edit", "goal": "g", "acceptance": ["a"], "allowedPaths": ["x.py"]}]
    # Monkeypatch available() to avoid running codex.exe in unit test
    orig_avail = pf.available
    pf.available = lambda *a, **kw: True
    try:
        lanes = pf.probe_lanes(bridge, cfg, cands, peers, 1000.0)
    finally:
        pf.available = orig_avail
    assert "sol" in lanes
    assert lanes["sol"]["occupied"] == 1  # max(owned=1, live=1), NOT 2!


def test_metrics_compare_calculates_deltas():
    before = {
        "kpis": {
            "devinLaunchSuccessRatePct": 67.0,
            "devinLaunchFailureRatePct": 33.0,
            "sol62FallbackSuccessRatePct": 4.35,
            "failoverLatencySec": {"medianSec": 271.7},
            "totalCompletionSec": {"medianSec": 1089.0},
            "duplicateExecRatePct": 0.0,
            "reworkRatePct": 24.7,
            "finalAcceptanceRatePct": 19.2,
        }
    }
    after = {
        "kpis": {
            "devinLaunchSuccessRatePct": 67.0,
            "devinLaunchFailureRatePct": 33.0,
            "sol62FallbackSuccessRatePct": 100.0,
            "failoverLatencySec": {"medianSec": 1.2},
            "totalCompletionSec": {"medianSec": 140.0},
            "duplicateExecRatePct": 0.0,
            "reworkRatePct": 5.0,
            "finalAcceptanceRatePct": 95.0,
        }
    }
    comp = metrics.compare_metrics(before, after)
    assert comp["kpis"]["sol62FallbackSuccessRatePct"]["delta"] == 95.65
    assert comp["kpis"]["failoverLatencyMedianSec"]["delta"] == -270.5
    assert comp["kpis"]["finalAcceptanceRatePct"]["delta"] == 75.8


def test_unstructured_worker_and_mismatched_checks_do_not_auto_pass(tmp_env):
    unstructured = s62.run_sol62_fallback_job(
        {"worker": "w-unstruct", "access": "read-only"},
        {},
        {"reason": "rate_limited"},
        fleet_id="test-checks-fleet",
        store_dir=tmp_env.store,
        repo_root=tmp_env.repo,
        exec_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "s1", "threadId": "t1",
            "lastMessage": "plain text without json",
        },
        verify_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "s2", "threadId": "t2",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"mismatch","evidence":["ok"],"checks":[{"check":"wrong-check","result":"PASS","evidence":"ok"}],"defects":[]}\n```',
        },
        pid_alive_fn=lambda _: False,
    )
    assert unstructured["workerResult"]["status"] == "NEEDS_CONFIRM"
    assert unstructured["ok"] is False
    assert unstructured["verification"]["verdict"] == "UNCONFIRMED"
    assert unstructured["verification"]["holdReason"] == "sol_verifier_evidence_unconfirmed"

    omitted = s62.verify_sol62_fallback_independently(
        {"worker": "w-omitted", "access": "read-only", "acceptance": ["Check 1"],
         "allowedPaths": [], "baseCommit": ""},
        {"threadId": "worker-thr"},
        {"acceptance": [{"check": "Check 1", "result": "PASS"}]},
        repo_root=tmp_env.repo,
        verify_fn=lambda *a, **kw: {
            "ok": True, "sessionDir": "s3", "threadId": "verifier-thr",
            "lastMessage": 'SOL62_VERIFY_JSON\n```json\n{"verdict":"PASS","summary":"omitted checks","evidence":["ok"],"defects":[]}\n```',
        },
    )
    assert omitted["ok"] is False
    assert omitted["verdict"] == "UNCONFIRMED"
    assert omitted["holdReason"] == "sol_verifier_evidence_unconfirmed"
