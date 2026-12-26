"""Advance a pinned fleet plan using managed Devin status and result receipts."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import hashlib
from itertools import groupby
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import central_exec_coordinator as coord
import agy_campaign_command as campaign_command
from devin_orch_router import order_workers_for_launch, unregistered_acceptance
import fleet_context_policy as context_policy
import fleet_acceptance as coverage

try:
    from scripts.orch.dyn import resilience_governor as gov
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from orch.dyn import resilience_governor as gov

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "devin-fleet-progress/v1"
ACTIVE = {"PENDING", "DISPATCHING", "RUNNING"}
FINISHED = {"PASS", "FAIL", "SKIPPED"}
# Live devin_sub batch CLI accepts managed and direct-brief registration IDs.
RUN_ID = re.compile(r"(?:brief-[0-9a-f]{24}|\d{8}-\d{6}-[a-z0-9-]{1,32}-[0-9a-f]{6}(?:-[0-9a-f]{1,20})?)")
BOUNDARY = re.compile(
    r"\b(?:(?:HTTP(?: status(?: code)?)?|status(?: code)?)[\s:=]+|provider[_-]http[_-]|^auth_no_retry:\s*)(?P<http>401|403|429)\b"
    r"|\b(?P<auth>auth[_-](?:failed|limit|no[_-]retry))\b|\brate[_-](?:failed|limit(?:ed|_no_replay)?)\b", re.I,
)
COMPACTION_CONTEXT_LIMIT = 1200
REGISTRATION_CONTEXT_PREFIX = "Registration attempt "
ISOLATION_CONTEXT = re.compile(
    r"(?m)^Worktree isolation: worktreePath=(?P<worktree>.+?) canonicalRoot=(?P<canonical>.+?) "
    r"writableRoot=(?P<writable>.+?) canonicalWrites=rejected\s*$"
)
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

STEP_SEC = max(42, int(os.environ.get("DEVIN_FLEET_STEP_SEC", "180") or "180"))
CALL_SEC = 10
RECEIPT_LOOKUP_LIMIT = 2
RECEIPT_LOOKUP_VERSION = 2
REGISTRATION_REJECTIONS = {"campaign_registration_unavailable", "work_scope_unproven", "work_binding_conflict",
                           "campaign_ownership_conflict", "native_devin_registration_conflict",
                           "native_devin_ticker_revision_unconfirmed"}
NATIVE_REVIEW_WAIT_SEC = 300
NATIVE_REVIEW_ACTIVE_SEC = 3660


def boundary_reason(signal):
    match = BOUNDARY.search(signal)
    if not match:
        return None
    if match.group("http"):
        return "provider_http_" + match.group("http")
    return "auth_failed" if match.group("auth") else "rate_limited"


def provider_boundary(row):
    fields = gov.provider_fields(row)
    status = fields.get("httpStatus")
    if status in (401, 403, 429):
        return f"provider_http_{status}", fields
    signal = " ".join(str(row.get(k) or "") for k in ("reason", "verdict"))
    return boundary_reason(signal.strip()), fields


def record_provider_stop(state, job, row, reason, fields, worker, *, observe_only=False):
    diagnosis = gov.classify_failure({**row, **fields, "state": "FAILED", "verdict": reason})
    job.update(fields, failureClass=diagnosis["failureClass"])
    if row.get("reason"):
        job["reason"] = row["reason"]
    history = job.get("retryHistory") or []
    rid = job.get("run_id")
    if observe_only or any(
        isinstance(rec, dict) and rec.get("runId") == rid and rec.get("class") == diagnosis["failureClass"]
        for rec in history
    ):
        return
    breaker = gov.DevinCircuitBreaker(Path(state["store"]))
    breaker.record_failure(diagnosis, worker=worker)
    state["circuitBreaker"] = breaker.evaluate(live_capacity=state.get("devinRecoveryState"))
    job.setdefault("retryHistory", []).append({"class": diagnosis["failureClass"], "reason": reason, "runId": rid})


def provider_cooldown_active(state):
    breaker = gov.DevinCircuitBreaker(Path(state["store"]))
    if breaker.state_path.is_file():
        saved = breaker.load()
        if saved.get("authHold") or (
            saved.get("openReason") == "rate_limit" and float(saved.get("openUntilEpoch") or 0) > time.time()
        ):
            state["circuitBreaker"] = breaker.evaluate()
            return True
    # Native admission owns recovery probes and ramp for default advance.
    state.pop("circuitBreaker", None)
    return False


REGISTRATION_READER = """
import json
import os
import runpy
import sys

bridge = runpy.run_path(sys.argv[1])
ledger = None
hash_spec = bridge["spec_hash"]
runs_entries = None
recent_cache = None
found = {}
for name, spec in json.load(sys.stdin).items():
    paths, access = spec["allowed_paths"], spec["access"]
    identity = bridge["work_identity"](spec["goal"], paths, spec["acceptance"], access)
    hashes = {hash_spec(spec["goal"], paths, spec["acceptance"], access, model)
              for model in ("", *bridge["ALLOWED_MODELS"])}
    def _matches(record, rid):
        return bool(
            record and record.get("id") == rid and record.get("hash") in hashes
            and record.get("workIdentity") == identity and record.get("access") == access
            and sorted(record.get("allowedPaths") or []) == sorted(paths)
            and record.get("campaign") == spec.get("campaign")
            and (spec.get("requireNativeDevin") is not True or (
                record.get("requireNativeDevin") is True and not record.get("fallback")
                and (spec.get("model") not in bridge["ALLOWED_MODELS"]
                     or record.get("requestedModel") == spec["model"])))
            and record.get("workBinding") == spec["registrationBinding"] and not record.get("dryRun")
        )
    if spec.get("existing_run_id"):
        rid = spec["existing_run_id"]
        if _matches(bridge["load_rec"](rid), rid):
            found[name] = rid
        continue
    if ledger is None:
        ledger = bridge["ledger_get"]()
    ids = set()
    keys = {identity, *hashes}
    for rid in {ledger[key] for key in keys if ledger.get(key)}:
        record = bridge["load_rec"](rid)
        if _matches(record, rid):
            ids.add(rid)
    if not ids and isinstance(bridge.get("RUNS"), str) and os.path.isdir(bridge["RUNS"]):
        if runs_entries is None:
            runs_entries = os.listdir(bridge["RUNS"])
        suffixes = tuple("-" + h[:6] for h in hashes if isinstance(h, str) and len(h) >= 6)
        for rid in runs_entries:
            if suffixes and rid.endswith(suffixes):
                record = bridge["load_rec"](rid)
                if _matches(record, rid):
                    ids.add(rid)
    if not ids:
        if recent_cache is None:
            if callable(bridge.get("_recent_recs")):
                recent_cache = bridge["_recent_recs"](250) or []
            elif callable(bridge.get("all_recs")):
                recent_cache = bridge["all_recs"]() or []
            else:
                recent_cache = []
        for record in recent_cache:
            rid = record.get("id") if isinstance(record, dict) else None
            if isinstance(rid, str) and _matches(record, rid):
                ids.add(rid)
    if len(ids) == 1:
        found[name] = ids.pop()
print(json.dumps(found))
"""

NATIVE_REVIEW_READER = """
import hashlib
import json
import re
import runpy
import sys
from types import SimpleNamespace

bridge = SimpleNamespace(**runpy.run_path(sys.argv[1]))
rid, native_run_id = json.load(sys.stdin)
parent = bridge.load_rec(rid) or {}
result = {"sourceRunId": rid, "state": "NATIVE_WAIT"}
if bridge.cfg().get("managedProviderFallback") is not True:
    result["state"] = "NATIVE_DISABLED"
elif parent.get("id") == rid and parent.get("access") == "read-only":
    child_id = parent.get("terminalReviewId")
    if child_id is not None:
        result["state"] = "NATIVE_BINDING_HOLD"
        checkpoint = bridge.provider_fallback.terminal_checkpoint(bridge, parent)
        if (checkpoint and checkpoint[1].get("nativeRunId") == native_run_id
                and isinstance(child_id, str) and re.fullmatch(r"rl29-[0-9a-f]{32}", child_id)):
            _, packet, digest, _ = checkpoint
            generation = packet["generation"]
            expected = "rl29-" + hashlib.sha256(
                json.dumps([rid, generation, "terminal-review"]).encode("utf-8")
            ).hexdigest()[:32]
            child = bridge.load_rec(child_id) or {}
            campaign = parent.get("campaign")
            if (child_id == expected == child.get("id") and child.get("replaces") == rid
                    and child.get("purpose") == "terminal-review" and child.get("alternateOnly") is True
                    and child.get("campaign") == campaign
                    and child.get("access") == "read-only" and child.get("allowedPaths") == []
                    and child.get("parentGeneration") == generation and child.get("checkpointSha256") == digest):
                attempt = child.get("fallback") or {}
                provider = attempt.get("provider")
                result.update(reviewRunId=child_id, state="NATIVE_REVIEW_HOLD")
                allowed_providers = ("sol",) if campaign else ("sol", "grok")
                if provider in allowed_providers:
                    result["provider"] = provider
                if child.get("state") in ("PENDING", "DISPATCHING", "RUNNING"):
                    result["state"] = "NATIVE_ACTIVE"
                elif (provider in allowed_providers and child.get("state") == "NEEDS_CONFIRM"
                      and attempt.get("outcome") == "exited" and attempt.get("purpose") == "terminal-review"
                      and not attempt.get("summaryReason")):
                    _, receipt_path = bridge.provider_fallback.artifact_paths(bridge, child)
                    receipt = bridge.rjson(receipt_path) or {}
                    if campaign:
                        pause_count = sum(bridge.provider_fallback.confirmed_pause(row)
                                          for row in child.get("fallbackHistory") or [])
                        attempt_id = bridge.provider_fallback.review_attempt_id(
                            child_id, "terminal-review", provider, pause_count)
                    else:
                        attempt_id = hashlib.sha256(f"{child_id}:terminal-review:{provider}".encode()).hexdigest()[:24]
                    if (attempt.get("attempt") == receipt.get("attempt") == attempt_id
                            and (not campaign or (receipt.get("campaign") == campaign
                                                 and receipt.get("authMode") == "chatgpt"))
                            and receipt.get("provider") == provider and receipt.get("status") == "exited"
                            and type(receipt.get("exit")) is int and receipt["exit"] == attempt.get("exit") == 0
                            and type(receipt.get("nativeAttempts")) is int
                            and receipt["nativeAttempts"] == attempt.get("nativeAttempts") == 1
                            and receipt.get("http") is attempt.get("http") is None
                            and receipt.get("evidence") and receipt["evidence"] == attempt.get("receipt")):
                        result["state"] = "NATIVE_REVIEW_READY"
print(json.dumps(result))
"""


def is_progress_path(path):
    return str(path).lower().endswith(".fleet-progress.json")


def has_progress_tasks(plan):
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else plan
    if campaign_command.has_campaign_wave(plan) or (isinstance(plan, dict) and plan.get("workspaceRoot")):
        return True
    fields = {"after", "dependsOn", "depends_on", "on_failure", "on_finding", "existing_run_id", "executionContracts"}
    return any(isinstance(task, dict) and (fields.intersection(task) or task.get("requireNativeDevin") is True)
               for task in tasks)


def add_parser(subparsers):
    parser = subparsers.add_parser("advance", help="resume or advance a pinned fleet plan")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--slots", type=int)
    parser.add_argument("--admission-slots", type=int,
                        help="runtime cap for new admissions; the persisted --slots ceiling is unchanged")
    parser.add_argument("--store")
    parser.add_argument("--watch-sec", type=int, default=0)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--max-interval", type=int, default=120)
    parser.add_argument("--auto-finalize", action="store_true", help="run SOL/finalize automatically once terminal")
    parser.add_argument("--agy-intake", action="store_true", help="one Antigravity intake tick; Codex or AGY owns continuation")
    parser.add_argument("--execution-owner", choices=("codex", "agy"), help="explicit manifest execution owner")
    parser.add_argument("--handoff-only", action="store_true", help="bind the plan without running the intake tick")
    parser.add_argument("--take-handoff", action="store_true", help="run one local Codex supervisor for an already bound plan")
    parser.add_argument("--handoff-ref", help=argparse.SUPPRESS)
    parser.add_argument("--instruction-ref", help="bind context recovery to the manifest's sibling state.md")
    parser.add_argument("--sol-review", help="task whose accepted result receives two independent SOL reviews")
    parser.add_argument("--sol-on-rate-limit", action="store_true",
                        help="observe the native dispatcher's alternate review after a verified read-only rate-limit failure")
    parser.add_argument("--auto-sol-fallback", action="store_true",
                        help="automatically hand off failed/held Devin jobs to SOL 6.2 with independent SOL #2 verification")
    parser.add_argument("--max-sol-fallback", type=int, default=2,
                        help="maximum concurrent SOL 6.2 fallback workers (1..4, reserving SOL #2 verifier <= 5 total)")
    parser.add_argument("--dynamic-sol-pool", action="store_true",
                        help="dynamically size SOL 6.2 pool (1..4 workers + 1 verifier <= 5) by demand/RAM/CPU/recovery")
    parser.add_argument("--hybrid-resilience", action="store_true",
                        help="enable persistent Devin circuit breaker, bidirectional continuity ledger, and crash recovery")
    parser.add_argument("--enable-bundling", action="store_true",
                        help="bundle compatible small SOL 6.2 fallback tasks into consolidated sessions")
    parser.add_argument("--no-bundling", action="store_true",
                        help="disable SOL 6.2 fallback task bundling")


def recovery_binding(path, args, state, jobs, fleet):
    """A resumed watch uses the same checkpoint and honors pause/supersession."""
    from checkpoint_doctor import read_contract

    ref = args.instruction_ref or state.get("instructionRef")
    review = args.sol_review or state.get("solReviewTask")
    if not ref:
        if review:
            raise ValueError("sol-review-requires-continuity")
        return None
    if state.get("instructionRef", ref) != ref or state.get("solReviewTask", review) != review:
        raise ValueError("fleet-recovery-binding-changed")
    if review and review not in jobs:
        raise ValueError("sol-review-task-invalid")
    if not (path.parent / "state.md").is_file():
        # agy5: instruction_ref is a codex-autonomy continuity contract; say so instead of FileNotFoundError.
        raise ValueError("instruction-ref-requires-codex-autonomy-checkpoint")
    checkpoint = (path.parent / "state.md").resolve(strict=True)
    if (checkpoint.parent != path.parent or path.parent.parent !=
            (fleet.REPO_ROOT / "data/agent-handoff/codex-autonomy").resolve()):
        raise ValueError("fleet-recovery-checkpoint-outside-task")
    doc = read_contract(checkpoint)
    if doc["taskId"] != path.parent.name or doc["instructionRef"] != ref:
        raise ValueError("fleet-recovery-checkpoint-mismatch")
    state.update(instructionRef=ref, solReviewTask=review)
    return doc


def observe_native_review(state, job, row, reason, deadline, root, bridge):
    """Follow the installed dispatcher's exact child without competing for admission."""
    if (not state.get("solOnRateLimit") or not state.get("instructionRef") or job["access"] != "read-only"
            or row.get("terminal") is not True or row.get("accepted") is not False
            or reason not in {"provider_http_429", "rate_limited"}):
        return
    rid = job.get("run_id")
    if not isinstance(rid, str) or not RUN_ID.fullmatch(rid) or row.get("run_id") != rid:
        return
    if job.get("solFallback"):
        job["solFallback"]["state"] = "LEGACY_ROUTE_HOLD"
        return
    native_run_id = context_policy.terminal_record(row, root)
    if not native_run_id:
        return
    review = job.setdefault("nativeRateLimitReview", {
        "state": "NATIVE_WAIT", "sourceRunId": rid, "sourceDispatchRunId": native_run_id,
        "deadlineAt": time.time() + NATIVE_REVIEW_WAIT_SEC,
    })
    if review.get("sourceRunId") != rid or review.get("sourceDispatchRunId") != native_run_id:
        review["state"] = "NATIVE_BINDING_HOLD"
        return
    if review["state"] not in {"NATIVE_WAIT", "NATIVE_ACTIVE"}:
        return
    if review["state"] == "NATIVE_WAIT" and time.time() >= review["deadlineAt"]:
        review["state"] = "NATIVE_TIMEOUT_HOLD"
        return
    if time.monotonic() + CALL_SEC >= deadline:
        return
    observation = read_native_ledger(NATIVE_REVIEW_READER, [rid, native_run_id], bridge)
    if observation and observation.get("sourceRunId") == rid:
        previous = review.get("reviewRunId")
        if previous and observation.get("reviewRunId") != previous:
            review["state"] = "NATIVE_BINDING_HOLD"
        else:
            review.update(observation)
    if review["state"] == "NATIVE_ACTIVE":
        # The native alternate has a one-hour attempt budget. Start our observation
        # window once, on the first exact child, regardless of later restarts.
        active_deadline = review.setdefault("activeDeadlineAt", time.time() + NATIVE_REVIEW_ACTIVE_SEC)
        if time.time() >= active_deadline:
            review["state"] = "NATIVE_TIMEOUT_HOLD"


class _BoundDeps(dict):
    """Dependency map carrying pinned campaign identity for non-mutating cross-wave resolution."""

    def __init__(
        self,
        mapping=(),
        *,
        campaign_state_path: str = "",
        campaign_id: str = "",
        wave_id: str = "",
        task_name: str = "",
        min_revision: int = 1,
        plan_sha256: str = "",
    ):
        super().__init__(mapping)
        self.campaign_state_path = campaign_state_path
        self.campaign_id = campaign_id
        self.wave_id = wave_id
        self.task_name = task_name
        self.min_revision = min_revision
        self.plan_sha256 = plan_sha256


def _campaign_task_satisfied(tid: str, tasks: dict) -> bool:
    t = tasks.get(tid)
    if not isinstance(t, dict):
        return False
    st = t.get("stage")
    if st != "SKIPPED" and unregistered_acceptance(t):
        return False
    if st in {"PASS", "SKIPPED", "RESOLVED_BY_CODEX_SUBDEALER"}:
        return True
    if st == "FAIL":
        return any(
            isinstance(rt, dict)
            and rt.get("stage") in {"PASS", "RESOLVED_BY_CODEX_SUBDEALER"}
            and not unregistered_acceptance(rt)
            and tid in (rt.get("on_failure") or [])
            for rt in tasks.values()
        )
    return False


def _load_campaign_tasks_for_deps(deps) -> dict:
    raw_path = str(getattr(deps, "campaign_state_path", "") or "").strip()
    expected_cid = str(getattr(deps, "campaign_id", "") or "").strip()
    expected_wid = str(getattr(deps, "wave_id", "") or "").strip()
    expected_task = str(getattr(deps, "task_name", "") or "").strip()
    expected_rev = int(getattr(deps, "min_revision", 1) or 1)
    expected_sha = str(getattr(deps, "plan_sha256", "") or "").strip()
    if not raw_path or not expected_cid or not expected_wid:
        return {}
    cand = Path(raw_path)
    import agy_continuous_engine as _ace
    allowed_roots = {
        Path(_ace.DEFAULT_CAMPAIGNS_ROOT).resolve(),
        (REPO_ROOT / "data" / "agent-handoff" / "agy-campaigns").resolve(),
    }
    if not cand.is_absolute():
        cand = (REPO_ROOT.resolve() / cand).resolve()
    else:
        cand = cand.resolve()
    if not any(cand.is_relative_to(r) for r in allowed_roots):
        return {}
    if cand.name != "campaign.json" or cand.parent.name != expected_cid or not cand.is_file():
        return {}
    try:
        doc = json.loads(cand.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict) or doc.get("schema") != "awx.agy-continuous-campaign.v1":
            return {}
        if doc.get("campaignId") != expected_cid or int(doc.get("directiveRevision") or 0) < expected_rev:
            return {}
        waves = doc.get("waves")
        if not isinstance(waves, list):
            return {}
        w_entry = next((w for w in waves if isinstance(w, dict) and w.get("waveId") == expected_wid), None)
        if not isinstance(w_entry, dict):
            return {}
        if expected_task and expected_task not in (w_entry.get("taskIds") or []):
            return {}
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha) or w_entry.get("planSha256") != expected_sha:
            return {}
        tasks = doc.get("tasks")
        return tasks if isinstance(tasks, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _resolve_dep_actual_stage(ref: str, deps, jobs: dict) -> str:
    if ref in jobs and not str(ref).startswith("crosswave:"):
        from devin_fleet_supervisor_helper import directly_accepted
        if jobs[ref].get("stage") == "PASS" and (
                not directly_accepted(jobs[ref]) or unregistered_acceptance(jobs[ref])):
            return "REVIEW"
        return str(jobs[ref].get("stage") or "DEPENDENCY_HOLD")
    if not str(ref).startswith("crosswave:"):
        return "DEPENDENCY_HOLD"
    parts = str(ref).split(":", 3)
    kind = parts[1] if len(parts) >= 3 else "after"
    target = parts[2] if len(parts) >= 3 else parts[1]
    if target in jobs and unregistered_acceptance(jobs[target]):
        return "DEPENDENCY_HOLD"
    camp_tasks = _load_campaign_tasks_for_deps(deps)

    if kind == "finding" and len(parts) == 4:
        req_code = parts[3]
        if target in jobs:
            j_parent = jobs[target]
            pst = str(j_parent.get("stage") or "")
            if pst in {"FAIL", "SKIPPED"}:
                return "SKIPPED"
            if pst != "PASS":
                return "DEPENDENCY_HOLD"
            if isinstance(j_parent.get("findingCodes"), list):
                return "PASS" if req_code in j_parent["findingCodes"] else "SKIPPED"
        c_parent = camp_tasks.get(target)
        if not isinstance(c_parent, dict):
            return "DEPENDENCY_HOLD"
        if c_parent.get("stage") == "SKIPPED":
            return "SKIPPED"
        if not _campaign_task_satisfied(target, camp_tasks):
            return "DEPENDENCY_HOLD"
        codes = list(c_parent.get("findingCodes") or [])
        for rt in camp_tasks.values():
            if isinstance(rt, dict) and target in (rt.get("on_failure") or []) and rt.get("stage") in {"PASS", "RESOLVED_BY_CODEX_SUBDEALER"}:
                if not unregistered_acceptance(rt):
                    codes.extend(rt.get("findingCodes") or [])
        return "PASS" if req_code in codes else "SKIPPED"

    c_target = camp_tasks.get(target)
    if not isinstance(c_target, dict):
        return "DEPENDENCY_HOLD"
    if kind == "fail":
        if _campaign_task_satisfied(target, camp_tasks):
            return "PASS"
        if c_target.get("stage") == "FAIL":
            return "FAIL"
        return "DEPENDENCY_HOLD"
    # kind == "after"
    if c_target.get("stage") == "SKIPPED":
        return "SKIPPED"
    if _campaign_task_satisfied(target, camp_tasks):
        return "PASS"
    return "DEPENDENCY_HOLD"


def load_plan(path, fleet, namespace, *, data=None):
    if data is None:
        data = path.read_bytes()
    doc = json.loads(data.decode("utf-8-sig"))
    sig = hashlib.sha256(data).hexdigest()
    return sig, *normalize_plan(doc, fleet, namespace, plan_sha256=sig)


def normalize_plan(doc, fleet, namespace, **validation_options):
    raw = doc.get("tasks") if isinstance(doc, dict) else doc
    if not isinstance(raw, list) or not 1 <= len(raw) <= fleet.MAX_WORKERS:
        raise ValueError("plan-missing-tasks")
    workspace_root = str(doc.get("workspaceRoot") or "").strip() if isinstance(doc, dict) else ""
    campaign_state_path = str(doc.get("campaignStatePath") or "").strip() if isinstance(doc, dict) else ""
    campaign_id = str(doc.get("campaignId") or "").strip() if isinstance(doc, dict) else ""
    wave_id = str(doc.get("waveId") or "").strip() if isinstance(doc, dict) else ""
    plan_sha256 = str(validation_options.pop("plan_sha256", "") or "").strip()
    min_rev = 1
    if isinstance(doc, dict):
        iref = str(doc.get("instructionRef") or "")
        m_rev = re.search(r":rev(\d+):", iref)
        if m_rev:
            min_rev = max(1, int(m_rev.group(1)))
    if workspace_root:
        ws_path = Path(workspace_root)
        if not ws_path.is_absolute() or ws_path.resolve().is_relative_to(fleet.REPO_ROOT.resolve()):
            raise ValueError("workspace-root-invalid")
    specs, dependencies, seeds, findings = [], {}, {}, {}
    seen_ci = set()
    seen_worktrees = set()
    raw_names = {t.get("worker") for t in raw if isinstance(t, dict) and isinstance(t.get("worker"), str)}
    for task in raw:
        name = task.get("worker") if isinstance(task, dict) else None
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name)
                or name in dependencies or name.casefold() in seen_ci):
            raise ValueError("worker-id-invalid-or-duplicate")
        seen_ci.add(name.casefold())
        import devin_fleet_supervisor_helper as sup_helper
        after = sup_helper.normalize_task_dependencies(task)
        repair = task.get("on_failure", [])
        cross_after = task.get("crossWaveAfter", [])
        cross_fail = task.get("crossWaveOnFailure", [])
        cross_unmet = task.get("crossWaveUnsatisfied", [])
        if (any(not isinstance(group, list) or any(not isinstance(ref, str) or not ref.strip() for ref in group)
                for group in (after, repair, cross_after, cross_fail, cross_unmet)) or set(after) & set(repair)):
            raise ValueError("dependency-invalid")
        if after and "after" not in task:
            task = {**task, "after": after}
        c_finding = task.get("campaignFindingGate")
        if c_finding is not None:
            if (not isinstance(c_finding, dict) or set(c_finding) != {"from", "code"}
                    or not all(isinstance(v, str) and v.strip() for v in c_finding.values())):
                raise ValueError("dependency-invalid")
        dep_map = (
            {ref: "PASS" for ref in after}
            | {ref: "FAIL" for ref in repair}
            | {f"crosswave:after:{ref.strip()}": "PASS" for ref in cross_after}
            | {f"crosswave:fail:{ref.strip()}": "FAIL" for ref in cross_fail}
        )
        if c_finding is not None:
            f_from, f_code = c_finding["from"].strip(), c_finding["code"].strip()
            if f_from in raw_names:
                dep_map[f_from] = "PASS"
            dep_map[f"crosswave:finding:{f_from}:{f_code}"] = "PASS"
        dependencies[name] = _BoundDeps(
            dep_map,
            campaign_state_path=campaign_state_path,
            campaign_id=campaign_id,
            wave_id=wave_id,
            task_name=name,
            min_revision=min_rev,
            plan_sha256=plan_sha256,
        )
        if "on_finding" in task:
            finding = task["on_finding"]
            if (task.get("access") != "read-only" or task.get("allowed_paths") or task.get("allow")
                    or not isinstance(finding, dict) or set(finding) != {"from", "code"}
                    or not all(isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", value)
                               for value in finding.values()) or finding["from"] in repair):
                raise ValueError("invalid-finding-followup-template")
            dependencies[name][finding["from"]] = "PASS"
            findings[name] = finding
        if "existing_run_id" in task:
            rid = task["existing_run_id"]
            campaign_seeded = bool(campaign_id and isinstance(rid, str) and RUN_ID.fullmatch(rid) and rid not in seeds.values())
            if not campaign_seeded and (task.get("access") != "read-only" or dependencies[name]
                    or not isinstance(rid, str) or not RUN_ID.fullmatch(rid) or rid in seeds.values()):
                raise ValueError("existing-read-only-run-invalid")
            seeds[name] = rid
        spec_row = {**task, "worker": f"{namespace}-{name}"}
        if workspace_root and str(task.get("access") or "edit").lower() != "read-only":
            import devin_orch_router as router
            iso = router.resolve_gongsa_worktree(spec_row["worker"], workspace_root=workspace_root, canonical_root=fleet.REPO_ROOT)
            if not iso.get("ok"):
                raise ValueError("workspace-isolation-invalid")
            spec_row = router.attach_isolation_context(spec_row, iso)
            att = isolated_worktree_attestation(spec_row)
            if not att or f"worktreePath={iso['worktreePath']} " not in att:
                raise ValueError("workspace-isolation-invalid")
            wt_key = _path_key(iso["worktreePath"])
            if wt_key in seen_worktrees:
                raise ValueError("workspace-isolation-collision")
            seen_worktrees.add(wt_key)
        specs.append(spec_row)
    ancestors = dependency_closure(dependencies)
    norms, issues, conflicts = fleet.validate_plan(specs, **{"auto_route": True, **validation_options})
    if issues:
        raise ValueError("fleet-plan-invalid")
    names = [task["worker"] for task in raw]
    validate_execution_contracts(raw, norms, ancestors)
    for norm in norms:
        index = norm["index"]
        if names[index] in seeds and norm.get("requireNativeDevin"):
            norm["existing_run_id"] = seeds[names[index]]
        if names[index] in findings:
            norm["on_finding"] = findings[names[index]]
        if raw[index].get("requireNativeDevin") is True:
            norm["requireNativeDevin"] = True
        for extra_k in ("routedDealer", "routeAction"):
            if raw[index].get(extra_k):
                norm[extra_k] = raw[index][extra_k]
    for conflict in conflicts:
        if len(conflict["indexes"]) != 2:
            raise ValueError("protected-edit-scope")
        first, second = (names[norms[i]["index"]] for i in conflict["indexes"])
        if first not in ancestors[second] and second not in ancestors[first]:
            raise ValueError("concurrent-edit-scope-overlap")
    ordered = order_workers_for_launch(norms)
    return [(names[n["index"]], n) for n in ordered], dependencies, seeds


def validate_execution_contracts(raw, norms, ancestors):
    groups = {}
    for spec in norms:
        task = raw[spec["index"]]
        tags = task.get("executionContracts", [])
        if not isinstance(tags, list) or any(not isinstance(tag, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", tag)
                                             for tag in tags):
            raise ValueError("execution-contract-id-invalid")
        name = task["worker"]
        for tag in set(tags):
            group = groups.setdefault(tag, [])
            writes = spec["access"] == "edit"
            if any((writes or other_writes) and other not in ancestors[name] and name not in ancestors[other]
                   for other, other_writes in group):
                raise ValueError("execution-contract-requires-dependency")
            group.append((name, writes))


def dependency_closure(dependencies):
    ancestors = {}

    def visit(name, visiting):
        if name not in dependencies or name in visiting:
            raise ValueError("dependency-missing-or-cyclic")
        if name not in ancestors:
            refs = {r for r in dependencies[name] if not str(r).startswith("crosswave:")}
            ancestors[name] = refs.union(*(visit(ref, visiting | {name}) for ref in refs))
        return ancestors[name]

    for name in dependencies:
        visit(name, set())
    return ancestors


def save(path, state):
    lock = nullcontext()
    if state.get("schema") == "grok-fleet-cadence/v1":
        from run_verified_command import record_lock

        # Serialize durable mode updates with the native worker's final launch.
        lock = record_lock(path)
    with lock:
        staged = path.with_name(path.name + ".tmp")
        with staged.open("w", encoding="utf-8") as stream:
            json.dump(state, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)


@contextmanager
def observed_lock(lock, timing, key):
    start = time.monotonic()
    with lock:
        timing[key] = round((time.monotonic() - start) * 1000, 3)
        yield


def timed_call(state, key, call, *args, **kwargs):
    start = time.monotonic()
    try:
        return call(*args, **kwargs)
    finally:
        timing = state.get("tickTimingMs")
        if timing is not None:
            timing[key] = round(timing.get(key, 0) + (time.monotonic() - start) * 1000, 3)


def exact_rows(rows, ids):
    valid, duplicates = {}, set()
    for row in rows or []:
        rid = row.get("run_id") if isinstance(row, dict) else None
        if not isinstance(rid, str) or rid not in ids:
            continue
        if rid in valid:
            duplicates.add(rid)
        valid[rid] = row
    return {rid: row for rid, row in valid.items() if rid not in duplicates}


def record_native_status(job, row):
    rid = job.get("run_id")
    if not isinstance(rid, str) or not rid or not isinstance(row, dict) or row.get("run_id") != rid:
        return
    prior = job.get("nativeDevin")
    if not isinstance(prior, dict) or prior.get("run_id") != rid:
        prior = {}
    snapshot = {"run_id": rid}
    for source in (prior, row):
        for key in ("nativeStarted", "alternateStarted", "returned", "accepted"):
            if type(source.get(key)) is bool:
                snapshot[key] = source[key]
        if source.get("acceptanceStatus") in ("PASS", "FAIL", "UNKNOWN", "UNVERIFIED"):
            snapshot["acceptanceStatus"] = source["acceptanceStatus"]
        status = source.get("state")
        if status in ("PENDING", "DISPATCHING", "RUNNING", "DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED",
                      "UNKNOWN", "INTERRUPTED_REBOOT", "DEFERRED_PRE_REBOOT", "DELIVERY_UNKNOWN"):
            snapshot["state"] = status
        if "fallbackProvider" in source and source["fallbackProvider"] in (None, "sol", "junie", "grok", "mcp_cli"):
            snapshot["fallbackProvider"] = source["fallbackProvider"]
    job["nativeDevin"] = snapshot


def run_id_args(ids):
    return [arg for rid in ids for arg in ("--run-id", rid)]


def lookup_registrations(specs, bridge):
    """Ask the existing local ledger for receipts, without a new registration."""
    return read_native_ledger(REGISTRATION_READER, specs, bridge)


def read_native_ledger(reader, payload, bridge):
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", reader, str(bridge)],
            input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=CALL_SEC,
        )
        found = json.loads(proc.stdout) if proc.returncode == 0 else None
        return found if isinstance(found, dict) else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def registration_binding(spec, root):
    paths = spec["allowed_paths"] if spec["access"] == "edit" else []
    preimages = {}
    for name in paths:
        path = root / name
        if path.resolve() != path or not path.is_relative_to(root) or path.is_dir():
            raise ValueError("work_scope_unproven")
        try:
            with path.open("rb") as stream:
                preimages[name.casefold()] = hashlib.file_digest(stream, "sha256").hexdigest()
        except FileNotFoundError:
            preimages[name.casefold()] = None
    from devin_plan_tools import handoff_context
    from devin_offload_cli import MAX_CONTEXT_BYTES
    context = handoff_context(spec, MAX_CONTEXT_BYTES)
    return {"contextSha256": hashlib.sha256(context.strip().encode()).hexdigest(),
            "scopePreimages": preimages}


def original_claim_matches(job, claim):
    if not isinstance(claim, dict):
        return False
    binding = job.get("registrationBinding") or {}
    paths = sorted({coord.canon(path) for path in job["allowed_paths"]})
    return (
        bool(job.get("registrationAttemptId") and job.get("registrationTaskId"))
        and claim.get("worker") == job["worker"]
        and claim.get("taskId") == job["registrationTaskId"]
        and claim.get("registrationAttemptId") == job["registrationAttemptId"]
        and bool(claim.get("id"))
        and type(claim.get("generation")) is int and claim["generation"] > 0
        and bool(claim.get("acquiredAt"))
        and sorted(claim.get("paths") or []) == paths
        and isinstance(claim.get("preimages"), dict)
        and sorted(claim["preimages"]) == paths
        and len({path.casefold() for path in paths}) == len(paths)
        and {path.casefold(): sha for path, sha in claim["preimages"].items()} == binding.get("scopePreimages")
    )


def record_edit_claim(path, state, job, claim):
    job.update(claim=claim, claimStatus="claimed")
    if isinstance(claim, dict):
        job["claimGen"] = claim.get("generation")
    save(path, state)
    return original_claim_matches(job, claim) and not claim.get("runId")


def needs_edit_binding(job):
    return (job["access"] == "edit" and job.get("executor") != "sol62_fallback"
            and job.get("run_id")
            and (job.get("bindHold") or job.get("boundRunId") != job["run_id"]))


def record_bound_run(job, claim, reason=None):
    original = job.get("claim")
    if (not reason and original_claim_matches(job, original) and original_claim_matches(job, claim)
            and claim.get("runId") == job["run_id"]
            and all(claim[key] == original[key] for key in ("id", "generation", "acquiredAt"))):
        job.update(bindHold=False, boundRunId=job["run_id"])
        job.pop("blockerReason", None)
        return True
    job.update(bindHold=True, blockerReason=reason or "claim_run_bind_failed:original-claim-unconfirmed")
    return False


def reconcile_edit_binding(job, state):
    original = job.get("claim")
    if not original_claim_matches(job, original):
        return record_bound_run(job, None)
    outcome = timed_call(state, "centralBindingRoundTrip", coord.bind_delegated_edit_run_outcome,
        state["store"], job["worker"], job["allowed_paths"], original, job["run_id"],
        registration_attempt_id=job["registrationAttemptId"],
    )
    if outcome.get("ok") is True and outcome.get("status") == "bound":
        return record_bound_run(job, outcome.get("claim"))
    return record_bound_run(job, None, f"claim_run_bind_failed:{outcome.get('reason') or 'unconfirmed'}")


def confirm_edit_binding(job, state):
    store = coord.Store(state["store"])
    try:
        with store.mutex():
            matches = [claim for claim in store.load()["claims"] if claim.get("worker") == job["worker"]]
    except (OSError, ValueError, coord.CoordError):
        return record_bound_run(job, None, "claim_run_bind_failed:state-unconfirmed")
    return record_bound_run(job, matches[0] if len(matches) == 1 else None)


def recover_registrations(jobs, specs, fleet):
    uncertain, changed = {}, False
    for name, spec in specs:
        job = jobs[name]
        passive_hold_recovery = (job["stage"] == "REGISTRATION_HOLD"
                                 and job.get("blockerReason") in {"registration_id_unconfirmed",
                                                                  "registration_lookup_unavailable"}
                                 and job.get("receiptLookups", 0) < RECEIPT_LOOKUP_LIMIT + 4)
        if job["stage"] != "SUBMITTING" and not passive_hold_recovery:
            continue
        if job.get("receiptLookupVersion") != RECEIPT_LOOKUP_VERSION:
            job.update(receiptLookupVersion=RECEIPT_LOOKUP_VERSION, receiptLookups=0)
        try:
            binding = job.get("registrationBinding") or registration_binding(spec, fleet.REPO_ROOT)
        except (OSError, ValueError):
            job.update(stage="REGISTRATION_HOLD", blockerReason="work_scope_unproven")
            changed = True
            continue
        uncertain[name] = {**{key: spec[key] for key in ("goal", "acceptance", "access", "allowed_paths")},
                           "registrationBinding": binding}
        if job.get("registrationGoal"):
            uncertain[name]["goal"] = job["registrationGoal"]
        if spec.get("campaign"):
            uncertain[name]["campaign"] = spec["campaign"]
        if spec.get("requireNativeDevin") is True:
            uncertain[name]["requireNativeDevin"] = True
            uncertain[name]["model"] = spec.get("model")
    if not uncertain:
        return changed
    found = lookup_registrations(uncertain, fleet.offload.DEVIN_SUB)
    used = used_run_ids(jobs)
    for name in uncertain:
        job, rid = jobs[name], (found or {}).get(name)
        job["receiptLookups"] = job.get("receiptLookups", 0) + 1
        if isinstance(rid, str) and RUN_ID.fullmatch(rid) and rid not in used:
            job.update(run_id=rid, stage="ACTIVE", registrationReceiptRecovered=True)
            job.pop("blockerReason", None)
            for observed in job.get("retryHistory") or []:
                if isinstance(observed, dict) and observed.get("runId") is None:
                    observed["runId"] = rid
            if job.get("access") == "edit":
                job.update(released=False, bindHold=True, blockerReason="claim_run_bind_pending")
            used.add(rid)
        elif job["receiptLookups"] >= RECEIPT_LOOKUP_LIMIT:
            job.update(stage="REGISTRATION_HOLD", blockerReason=(
                "registration_lookup_unavailable" if found is None else "registration_id_unconfirmed"))
    return True


def used_run_ids(jobs):
    return {rid for job in jobs.values() for rid in
            (job.get("run_id"), (job.get("priorAttempt") or {}).get("run_id")) if rid}


def retry_unavailable_review(path, state, fleet, review, pair, expected_sha):
    failed = [row for row in pair.values() if row.get("state") == "FAILED"
              and row.get("retryablePreflight") is True]
    passed = [row for row in pair.values() if row.get("state") == "DONE"
              and row.get("accepted") is True and row.get("acceptanceStatus") == "PASS"]
    if "preflightRetrySlot" in review or len(failed) != 1 or len(passed) != 1:
        return
    review.update(stage="SUBMITTING", preflightRetrySlot=failed[0]["k"])
    save(path, state)
    launch_sol_verifiers(fleet, review, 1, ["--retry-slot", str(failed[0]["k"]),
                                          "--result-sha256", expected_sha])


def advance_sol_review(path, state, fleet, receipts):
    """Use the managed bridge's independent verification on a pinned result."""
    name = state.get("solReviewTask")
    if not name or state.get("reviewReceiptGaps") or not ready_for_review(state["jobs"]):
        return
    anchor = state["jobs"][name]
    if anchor["stage"] != "PASS":
        state["solReview"] = {"stage": "HOLD_ANCHOR_UNACCEPTED"}
        return
    rid = anchor["run_id"]
    review = state.setdefault("solReview", {"run_id": rid, "stage": "READY"})
    if review.get("run_id") != rid or review["stage"] == "STOP_NO_REPLAY":
        return
    if anchor.get("executor") == "sol62_fallback":
        # Fallback anchors are excluded from the native batch.
        reply = fleet.run_devin_sub(["result", "--max-chars", "0", *run_id_args([rid])],
                                    fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
        receipt = exact_rows(reply.get("results"), {rid}).get(rid, {})
    else:
        receipt = receipts.get(rid, {})
    if receipt.get("state") != "DONE" or result_digest(receipt.get("result_json")) != anchor.get("resultSha256"):
        return
    reviews = [row for row in receipt.get("verifies", []) if isinstance(row, dict)]
    slots = 1 if state.get("campaign") else 2
    expected = set(range(1, slots + 1))
    if reviews:
        pair = {row.get("k"): row for row in reviews if row.get("k") in expected}
        if receipt.get("accepted") is True and len(reviews) == slots and pair.keys() == expected and all(
                row.get("accepted") is True and row.get("state") == "DONE"
                and row.get("acceptanceStatus") == "PASS" for row in pair.values()):
            review["stage"] = ("PASS" if verify_sol_models(fleet, rid, anchor["resultSha256"], slots)
                               else "HOLD_REVIEW_MODEL_EVIDENCE")
        elif any(row.get("state") == "RUNNING" for row in reviews):
            review["stage"] = "ACTIVE"
        else:
            review["stage"] = "HOLD_REVIEW_EVIDENCE"
            if slots == 2 and len(reviews) == 2 and len(pair) == 2:
                retry_unavailable_review(path, state, fleet, review, pair, anchor["resultSha256"])
        return
    if review["stage"] != "READY" or receipt.get("accepted") is not True:
        review["receiptLookups"] = review.get("receiptLookups", 0) + 1
        if review["receiptLookups"] >= RECEIPT_LOOKUP_LIMIT:
            review["stage"] = "HOLD_REVIEW_DELIVERY_UNKNOWN"
        return
    # An uncertain launch can already exist. Reconcile its receipt on the next tick.
    review["stage"] = "SUBMITTING"
    save(path, state)
    launch_sol_verifiers(fleet, review, slots)


def launch_sol_verifiers(fleet, review, slots, binding=()):
    launch = fleet.run_devin_sub(["verify", review["run_id"], "-n", str(slots), *binding],
                                fleet.offload.DEVIN_SUB, timeout=20)
    failures = [launch.get("reason")] + [row.get("reason") for row in launch.get("verifies", [])
                                         if isinstance(row, dict)]
    if any(BOUNDARY.search(str(reason or "")) for reason in failures):
        review["stage"] = "STOP_NO_REPLAY"
    elif any(row.get("state") == "RUNNING" for row in launch.get("verifies", [])):
        review["stage"] = "ACTIVE"


def verify_sol_models(fleet, rid, expected_sha, slots=2):
    """The single exact result includes actual verifier models omitted by batch results."""
    receipt = fleet.run_devin_sub(["result", rid, "--max-chars", "0"],
                                  fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
    if (receipt.get("run_id") != rid or receipt.get("accepted") is not True
            or result_digest(receipt.get("result_json")) != expected_sha):
        return False
    rows = receipt.get("verifies", [])
    return len(rows) == slots and {row.get("k") for row in rows} == set(range(1, slots + 1)) and all(
        row.get("requestedModel") == row.get("modelSeen") == "gpt-6.2-sol"
        and row.get("modelCheckState") == "OK" for row in rows)


def fleet_status(worker, native):
    """Keep the exact native receipt intact and report only fleet-level acceptance."""
    if native.get("accepted") is True and unregistered_acceptance(worker):
        return dict(native, accepted=False, acceptanceStatus="UNVERIFIED",
                    reason="unregistered_acceptance")
    return native


def receipt_outcome(status, receipt, expected):
    if not isinstance(status, dict) or not isinstance(receipt, dict) or not expected:
        return None
    result = receipt.get("result_json")
    if (status.get("returned") is not True or receipt.get("ok") is not True
            or receipt.get("returned", True) is not True or status.get("terminal", True) is not True
            or receipt.get("terminal", True) is not True
            or receipt.get("run_id", status.get("run_id")) != status.get("run_id")
            or receipt.get("state") != status.get("state") or not isinstance(result, dict)):
        return None
    checks = result.get("acceptance")
    if not isinstance(checks, list) or not checks or not all(isinstance(row, dict) for row in checks):
        return None
    labels = [str(row.get("check") or "").strip() for row in checks]
    if len(set(labels)) != len(labels) or sorted(labels) != sorted(expected):
        return None
    if any(row.get("result") not in ("PASS", "FAIL") or not isinstance(row.get("evidence"), str)
           or not row["evidence"].strip() for row in checks):
        return None
    if (status.get("state") == "DONE" and result.get("status") in ("DONE", "PASS")
            and all(r.get("accepted") is True and r.get("acceptanceStatus", "PASS") == "PASS"
                    and r.get("verdict") in (None, "", "DONE", "PASS") for r in (status, receipt))
            and all(row["result"] == "PASS" for row in checks)):
        return "PASS"
    if (all(r.get("accepted") is False and r.get("acceptanceStatus") == "FAIL"
            for r in (status, receipt)) and status.get("state") in ("DONE", "FAILED")
            and any(row["result"] == "FAIL" and not BOUNDARY.search(row["evidence"]) for row in checks)):
        return "FAIL"
    return None


def receipt_checklist_mismatch(receipt, expected):
    result = receipt.get("result_json")
    checks = result.get("acceptance") if isinstance(result, dict) else None
    return (receipt.get("ok") is True and isinstance(checks, list) and bool(checks)
            and all(isinstance(row, dict) and row.get("result") == "PASS"
                    and isinstance(row.get("evidence"), str) and row["evidence"].strip() for row in checks)
            and sorted(str(row.get("check") or "").strip() for row in checks) != sorted(expected))


def _path_key(path):
    return os.path.normcase(os.path.normpath(str(path))).replace("\\", "/").rstrip("/")


def _within(path, root):
    child, parent = _path_key(path), _path_key(root)
    return child == parent or child.startswith(parent + "/")


def isolated_worktree_attestation(spec):
    """Return the exact valid isolation line carried by an edit spec, if any."""
    context = str((spec or {}).get("context") or "")
    match = ISOLATION_CONTEXT.search(context)
    if not match:
        return None
    worktree = match.group("worktree").strip()
    canonical = match.group("canonical").strip()
    writable = match.group("writable").strip()
    if any(not Path(value).is_absolute() for value in (worktree, canonical, writable)):
        return None
    if (_path_key(worktree) == _path_key(canonical) or not _within(writable, worktree)
            or _within(writable, canonical)):
        return None
    return match.group(0).strip()


def isolation_line_from_attestation(isolation):
    """Render the orchestrator's manifest attestation as the compact context line."""
    iso = isolation or {}
    if not isinstance(iso, dict) or not (iso.get("ok") and iso.get("isolated") and iso.get("canonicalWritesRejected")):
        return None
    line = ("Worktree isolation: worktreePath=%s canonicalRoot=%s writableRoot=%s canonicalWrites=rejected"
            % (iso.get("worktreePath"), iso.get("canonicalRoot"), iso.get("writableRoot")))
    return line if isolated_worktree_attestation({"context": line}) else None


def bounded_replacement_context(spec, attempt, path, plan, *, prefix_length=0):
    """Build the compact recovery brief while preserving isolation attestation."""
    max_len = COMPACTION_CONTEXT_LIMIT - 1 - prefix_length
    context = (f"Read {attempt['checkpoint']} and job {attempt.get('worker', 'unknown')} in {path}. "
               f"Recover the original task constraints from {plan}. "
               "Reconcile prior result and trace using the recorded paths and digest. "
               "Reuse verified evidence, check source hashes, and complete the pending checks only. "
               f"Prior finding: {attempt['reason']}.")
    attestation = isolated_worktree_attestation(spec)
    if attestation:
        suffix = "\n" + attestation
        if len(suffix) > max_len:
            raise ValueError("isolation-attestation-exceeds-compaction-limit")
        room = max_len - len(suffix)
        if len(context) > room:
            context = context[:max(0, room)].rstrip()
        context += suffix
    return context[:max_len]


def overlapping_active_writer(job, jobs):
    """Use the launch overlap rule before a replacement can become a writer."""
    if not isinstance(jobs, dict):
        return True
    return any(other is not job and other.get("access") == "edit" and other.get("stage") not in FINISHED | {"READY"}
               and any(coord.overlap(str(a).lower(), str(b).lower())
                       for a in job.get("allowed_paths") or [] for b in other.get("allowed_paths") or [])
               for other in jobs.values() if isinstance(other, dict))


def release_extra_args(worker):
    claim = worker.get("claim") if isinstance(worker.get("claim"), dict) else {}
    run_id = worker.get("run_id")
    extra = ["--run-id", str(run_id)] if run_id else []
    gen = claim.get("generation") if claim.get("generation") is not None else worker.get("claimGen")
    if gen is not None:
        extra += ["--claim-gen", str(gen)]
    if claim.get("acquiredAt"):
        extra += ["--claim-acquired-at", claim["acquiredAt"]]
    if claim.get("taskId"):
        extra += ["--task-id", claim["taskId"]]
    return extra


def prior_release_confirmed(job, store_path, receipt):
    if job.get("releaseReceipt") != receipt:
        return False
    store = coord.Store(store_path)
    try:
        with store.mutex():
            if not store.state_path.is_file():
                return False
            claims = store.load()["claims"]
    except (OSError, ValueError, coord.CoordError):
        return False
    return not any(current.get("worker") == job["worker"] for current in claims)


def refresh_atomic_release_receipt(job, store, ticket_id=None):
    """Read an exact durable enqueue-and-release receipt after terminal verification."""
    claim, rid, attempt = job.get("claim"), job.get("run_id"), job.get("registrationAttemptId")
    worker = job.get("worker")
    if (not attempt or not isinstance(claim, dict) or not isinstance(rid, str) or not RUN_ID.fullmatch(rid)
            or claim.get("worker") != worker or claim.get("runId") not in (None, rid)
            or job.get("boundRunId", claim.get("runId")) != rid
            or job.get("claimGen", claim.get("generation")) != claim.get("generation")):
        return None
    owner = SimpleNamespace(worker=worker, claim_gen=claim.get("generation"), claim_acquired_at=claim.get("acquiredAt"),
                            task_id=job.get("registrationTaskId", claim.get("taskId")),
                            registration_attempt_id=attempt, claim_preimages=claim.get("preimages"))
    central = coord.Store(store)
    try:
        paths = sorted({coord.canon(path) for path in job["allowed_paths"]})
        if not owner.task_id or coord._bind_denial(claim, owner, paths) or not central.lock_path.is_file():
            return None
        completion = {"claimGeneration": owner.claim_gen, "claimAcquiredAt": owner.claim_acquired_at,
                      "taskId": owner.task_id, "registrationAttemptId": attempt, "runId": rid, "claimPaths": paths}
        expected = {"worker": worker, "run_id": rid, "claimGen": owner.claim_gen, "acquiredAt": owner.claim_acquired_at,
                    "taskId": owner.task_id, "registrationAttemptId": attempt, "paths": paths}
        with central.mutex(read_only=True):
            doc = central.load()
            if any(c.get("worker") == worker for c in doc["claims"]):
                return None
            queue = doc["verifyQueue"]
            matches = [t for t in queue if t.get("worker") == worker and t.get("completion") == completion
                       and t.get("state") in ("pending", "verified")]
            if len(matches) != 1:
                return None
            ticket = matches[0]
            found, receipt = ticket.get("id"), ticket.get("releaseReceipt")
            if (not isinstance(found, str) or not coord.ID_RE.fullmatch(found)
                    or (ticket_id is not None and found != ticket_id)
                    or sum(t.get("id") == found for t in queue) != 1
                    or type(ticket["completion"].get("claimGeneration")) is not int
                    or receipt != expected or type(receipt.get("claimGen")) is not int):
                return None
    except (AttributeError, KeyError, OSError, TypeError, ValueError, coord.CoordError):
        return None
    return {"verifyTicketId": found, "verifyEnqueueStatus": "enqueued", "released": True, "releaseReceipt": expected}


def release_terminal_write_lease(job, state, fleet):
    """Release only the terminal writer's fenced lease; never enqueue runtime proof here."""
    claim = job.get("claim")
    if (job.get("bindHold") or job.get("boundRunId") != job.get("run_id")
            or not original_claim_matches(job, claim)):
        return False
    paths = sorted(claim["paths"])
    attempt = job["registrationAttemptId"]
    receipt = {"worker": job["worker"], "run_id": job.get("run_id"), "claimGen": claim["generation"],
               "acquiredAt": claim["acquiredAt"], "taskId": claim["taskId"],
               "registrationAttemptId": attempt, "paths": paths}
    if job.get("released") is True:
        return prior_release_confirmed(job, state["store"], receipt)
    extra = [*fleet._release_extra_args(job), "--registration-attempt-id", attempt]
    args = fleet.coord_argv("release-edit", state["store"], job["worker"], paths, extra)
    reply = timed_call(state, "centralReleaseRoundTrip", fleet.run_process, args, timeout=CALL_SEC)
    released = reply.get("released")
    exact_scope = isinstance(released, list) and all(isinstance(p, str) for p in released) and sorted(released) == paths
    if (reply.get("status") == "released" and reply.get("worker") == job["worker"]
            and reply.get("remaining") == [] and exact_scope):
        job.update(released=True, releaseReceipt=receipt)
    elif released == [] or reply.get("reason") == "claim-not-found-or-expired":
        job["released"] = prior_release_confirmed(job, state["store"], receipt)
    return job.get("released") is True


def clean_rejected_registration(job, state, fleet):
    reason = job["registrationRejection"]
    job.update(stage="REGISTRATION_HOLD", blockerReason=reason)
    if job.get("claim") and not release_terminal_write_lease(job, state, fleet):
        return
    job.pop("registrationRejection", None)
    if reason == "campaign_registration_unavailable":
        job["stage"] = "READY"


def _governor_and_ledger(state):
    store = state.get("store")
    if not store:
        return None, None
    try:
        from scripts.orch.dyn import continuity_handoff as ch
        return gov.DevinCircuitBreaker(Path(store)), ch.ContinuityLedger(Path(store))
    except Exception:
        return None, None


def _resilience_active(state):
    return bool(state.get("hybridResilience") or (state.get("solFallbackPolicy") or {}).get("enabled"))


def _circuit_active(state):
    return bool(state.get("hybridResilience"))


def _unconfirmed_native_seeds(jobs, specs, fleet):
    """Match a pinned prior registration locally without discovering any other run."""
    pending, held = {}, set()
    for name, spec in specs.items():
        rid = spec.get("existing_run_id")
        if not rid or not spec.get("requireNativeDevin"):
            continue
        job = jobs[name]
        held.add(name)
        if job.get("run_id") != rid:
            continue
        try:
            binding = job.get("registrationBinding") or registration_binding(spec, fleet.REPO_ROOT)
        except (OSError, ValueError):
            continue
        pending[name] = dict(spec, registrationBinding=binding)
    if pending:
        found = lookup_registrations(pending, fleet.offload.DEVIN_SUB) or {}
        for name, spec in pending.items():
            if found.get(name) == spec["existing_run_id"]:
                held.remove(name)
    for name in held:
        jobs[name].update(stage="REVIEW", accepted=False, acceptanceStatus="UNVERIFIED",
                          blockerReason="existing-registration-unconfirmed")
    return held


def collect(path, jobs, specs, fleet, state, deadline, recovery=None, *, observe_only=False):
    from vibe_chat_autorefresh import packaged_path, scoped_postimages

    # A saved native PASS must not unblock dependants before final receipt review.
    bound_now = set()
    for name, job in jobs.items():
        if job["stage"] not in FINISHED and needs_edit_binding(job):
            job.update(stage="ACTIVE", bindHold=True, accepted=False)
            if not observe_only and time.monotonic() + CALL_SEC < deadline:
                if reconcile_edit_binding(job, state):
                    bound_now.add(name)
                    save(path, state)
            if job["bindHold"]:
                continue
        spec = specs.get(name, {})
        if coverage.expanded(spec) and not coverage.expanded(job):
            for field in ("acceptance", "fullAcceptance", "full_acceptance", "omittedAcceptance",
                          "omitted_acceptance", "nextCheck", "next_check", "fullAcceptanceRef", "full_acceptance_ref"):
                if field in spec:
                    job.setdefault(field, spec[field])
        if coverage.expanded(job) or coverage.expanded(spec):
            try:
                # Legacy references authenticate the original inline list. Keep current review additions separate.
                required = coverage.required(job, spec)
                if required != coverage.required(job):
                    job.update(reviewRunId=job.get("run_id"), reviewAcceptance=required)
            except (OSError, RuntimeError, TypeError, ValueError):
                job.update(stage="REVIEW", accepted=False, acceptanceStatus="UNVERIFIED",
                           blockerReason="unconfirmed_acceptance_scope")
        if job["stage"] == "PASS" and unregistered_acceptance(job, spec):
            job.update(stage="REVIEW", accepted=False, acceptanceStatus="UNVERIFIED",
                       blockerReason="unregistered_acceptance")
    unconfirmed = _unconfirmed_native_seeds(jobs, specs, fleet)
    active = {j["run_id"]: name for name, j in jobs.items()
              if name not in unconfirmed and j.get("run_id") and (j["stage"] not in FINISHED or (j["stage"] == "PASS" and j.get("acceptanceCoverage")))
              and j.get("executor") != "sol62_fallback"}
    if not active:
        return {}
    status_reply = timed_call(state, "nativeStatusCall", fleet.run_devin_sub,
                              ["status", *run_id_args(active)], fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
    rows = exact_rows(status_reply.get("runs"), active)
    atomic_candidates = {}
    for rid, row in rows.items():
        name = active[rid]
        job = jobs[name]
        record_native_status(job, row)
        if (row.get("terminal") is not True or job["access"] != "edit" or job.get("released") or name in bound_now):
            continue
        if not job.get("bindHold") and timed_call(state, "centralBindingRead", confirm_edit_binding, job, state):
            continue
        job.update(stage="ACTIVE", accepted=False)
        if (job.get("registrationAttemptId") and row.get("accepted") is True and row.get("returned") is True
                and any(packaged_path(p) for p in job["allowed_paths"])):
            detail = timed_call(state, "centralReleaseRead", refresh_atomic_release_receipt, job, state["store"],
                                job.get("verifyTicketId"))
            if detail:
                atomic_candidates[rid] = detail["verifyTicketId"]
    terminal_ids = [rid for rid, row in rows.items() if row.get("terminal") is True and row.get("returned") is True
                    and (rid in atomic_candidates or not jobs[active[rid]].get("bindHold")) and (
                        observe_only or jobs[active[rid]]["access"] != "edit" or jobs[active[rid]].get("released")
                        or time.monotonic() + CALL_SEC < deadline)]
    receipts = {}
    if terminal_ids:
        argv = ["result", "--max-chars", "0", *run_id_args(terminal_ids)]
        reply = timed_call(state, "nativeResultCall", fleet.run_devin_sub, argv, fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
        receipts = exact_rows(reply.get("results"), terminal_ids)
    cb, _ = _governor_and_ledger(state) if _circuit_active(state) else (None, None)
    classify_on = _resilience_active(state)
    for rid, name in active.items():
        job = jobs[name]
        row = rows.get(rid, {})
        reason, fields = provider_boundary(row)
        if reason:
            record_provider_stop(state, job, row, reason, fields, name, observe_only=observe_only)
        recovered_ticket = atomic_candidates.get(rid)
        if recovered_ticket:
            job = deepcopy(job)
        elif job.get("bindHold"):
            job.update(state=row.get("state") or "UNKNOWN", started=job["started"] or row.get("started") is True)
            continue
        if coverage.expanded(job) or job.get("acceptanceCoverage"):
            job["accepted"] = False
            job.pop("pendingAcceptanceReview", None)
        if not row and job["stage"] == "ACCESS_HOLD":
            continue
        job["state"] = row.get("state") or "UNKNOWN"
        job["started"] |= row.get("started") is True
        if row:
            job["pid"] = row.get("pid") if not row.get("terminal") else None
            if row.get("terminal") and row.get("modelSeen"):
                job["modelSeen"] = row["modelSeen"]
            for fld in ("devin_run_dir", "reason", "startedAt", "verdict", "fallback",
                        "fallbackProvider", "holdSeconds", "retryAfter", "acceptanceStatus"):
                if fld in row and row.get(fld) is not None:
                    job[fld] = row[fld]
            job.update(fields)
        job.pop("blockerReason", None)
        if job.get("failureClass") == "ACCEPTANCE_CHECKLIST_MISMATCH":
            job.pop("failureClass")
        if classify_on and row and not reason:
            diag = gov.classify_failure({**job, **row})
            job["failureClass"] = diag["failureClass"]
            if row.get("terminal") is True and diag["failureClass"] not in ("NONE", "AMBIGUOUS_DELIVERY"):
                already_logged = any(isinstance(r, dict) and r.get("runId") == rid for r in (job.get("retryHistory") or []))
                if not already_logged:
                    job.setdefault("retryHistory", []).append({"class": diag["failureClass"], "reason": diag["reason"][:120], "runId": rid})
                    if cb is not None:
                        cb.record_failure(diag, worker=name)
        if row.get("awaitingLatePublication") is True:
            job["stage"] = "UNOBSERVED"
            continue
        if reason:
            job.update(stage="ACCESS_HOLD", blockerReason=reason)
            observe_native_review(state, job, row, reason, deadline, fleet.REPO_ROOT, fleet.offload.DEVIN_SUB)
            continue
        if specs[name].get("requireNativeDevin") is True and (
                row.get("fallbackProvider") or row.get("alternateStarted") is True or
                (row.get("terminal") is True and (row.get("nativeStarted") is not True
                 or row.get("requireNativeDevin") is not True
                 or row.get("requestedModel") != specs[name].get("model")))):
            job.update(stage="ACCESS_HOLD", blockerReason="native_devin_acceptance_required")
            continue
        if recovery is not None and row.get("started") is True:
            sample = context_policy.devin_sample(row, state["contextCatalog"]["models"], time.time(), job.get("context"))
            job["contextStatus"] = "observed" if sample else "unobserved"
            if context_policy.observe(job, sample) and job["context"]["checkpointNeeded"]:
                job["contextCheckpoint"] = {"taskId": recovery["taskId"], "revision": recovery["revision"],
                    "run_id": rid, "resultDir": row.get("result_dir"), "traceDir": row.get("devin_run_dir"),
                    "signals": job["context"]["signals"], "inputTokens": job["context"]["inputTokens"],
                    "sourcePostimages": scoped_postimages(fleet.REPO_ROOT, job["allowed_paths"])}
        if row.get("terminal") is not True:
            job["stage"] = "ACTIVE" if job["state"] in ACTIVE else "UNOBSERVED"
            continue
        job["stage"] = "REVIEW" if row.get("returned") is True else "NO_RESULT"
        receipt = receipts.get(rid, {})
        expected = specs[name]["acceptance"]
        if coverage.expanded(job) or coverage.expanded(specs[name]) or job.get("acceptanceCoverage"):
            registered = job.get("acceptance") or expected
            if row.get("accepted") is True and receipt_outcome(row, receipt, registered) == "PASS":
                job["resultSha256"] = result_digest(receipt["result_json"])
                if unregistered_acceptance(job, specs[name]):
                    job.update(accepted=False, acceptanceStatus="UNVERIFIED", blockerReason="unregistered_acceptance")
                    if row.get("sessionId") and not row.get("fallbackProvider"):
                        try:
                            job["pendingAcceptanceReview"] = coverage.digest(coverage.binding(job, specs[name]))
                            job["nativeReviewSession"] = row["sessionId"]
                        except (OSError, RuntimeError, TypeError, ValueError):
                            job["blockerReason"] = "unconfirmed_acceptance_scope"
                    continue
                expected = registered
                job.update(accepted=True, acceptanceStatus="PASS")
            elif row.get("accepted") is True or job.get("acceptanceCoverage"):
                job.update(accepted=False, acceptanceStatus="UNVERIFIED", blockerReason="unregistered_acceptance")
                continue
        outcome = receipt_outcome(row, receipt, expected)
        if recovered_ticket and outcome != "PASS":
            continue
        if outcome is None and receipt_checklist_mismatch(receipt, specs[name]["acceptance"]):
            job.update(blockerReason="acceptance-checklist-mismatch", failureClass="ACCEPTANCE_CHECKLIST_MISMATCH")
            continue
        if outcome is None and (row.get("accepted") is True or receipt.get("accepted") is True
                                or specs[name].get("requireNativeDevin")):
            job.update(accepted=False, acceptanceStatus="UNVERIFIED", blockerReason="receipt-unconfirmed")
            continue
        if not observe_only and recovery is not None and outcome != "PASS":
            if prepare_replacement(path, job, row, receipt, recovery, fleet.REPO_ROOT,
                                   spec=specs[name], jobs=jobs, state=state, fleet=fleet):
                continue
        if outcome is None:
            continue
        receipt_fields = {
            "resultSha256": result_digest(receipt["result_json"]),
            "resultDir": row.get("result_dir"),
            "modelSeen": row.get("modelSeen"),
        }
        if observe_only:
            job.update(receipt_fields)
            if recovery is not None and outcome != "PASS":
                # Keep this run eligible for context recovery if the campaign resumes.
                continue
        if job["access"] == "edit":
            if outcome != "PASS":
                job.update(stage=outcome, accepted=False, **receipt_fields)
                continue
            runtime = any(packaged_path(p) for p in job["allowed_paths"])
            if runtime and (outcome != "PASS" or not any(
                    isinstance(v, dict) and v.get("state") == "DONE" and v.get("accepted") is True
                    for v in receipt.get("verifies") or [])):
                job["stage"] = "RUNTIME_REVIEW"
                continue
            needs_runtime_ticket = runtime and "verifyEnqueueStatus" not in job
            if recovered_ticket:
                detail = timed_call(state, "centralReleaseRead", refresh_atomic_release_receipt,
                                    job, state["store"], recovered_ticket)
                if not detail:
                    continue
                job.update(detail, bindHold=False)
                jobs[name] = job
            elif job.get("released") is True and not release_terminal_write_lease(job, state, fleet):
                job.update(stage="RELEASE_PENDING", blockerReason="claim_release_receipt_unconfirmed")
                continue
            if not (observe_only and needs_runtime_ticket) and time.monotonic() + 2 * CALL_SEC <= deadline:
                release_edit(path, job, receipt, state, fleet, runtime)
            if job.get("released") is not True:
                job["stage"] = "RELEASE_PENDING"
                continue
        job.update(stage=outcome, accepted=outcome == "PASS", **receipt_fields)
        if outcome == "PASS":
            # A late, proven receipt supersedes the prior observation for this same ID.
            if job.get("verdict") and not row.get("verdict"):
                job["previousVerdict"] = job.pop("verdict")
            if cb is not None:
                cb.record_success(worker=name)
            repo_root = getattr(fleet, "REPO_ROOT", None)
            if isinstance(repo_root, (str, Path)):
                try:
                    from scripts.orch import trace_reuse_index as _tri
                    _tri.record_verified_pass(
                        spec=specs[name], job=job, repo_root=Path(repo_root), manifest_path=path,
                    )
                except Exception:
                    pass
    return rows


def prepare_replacement(path, job, row, receipt, recovery, root, *, spec=None, jobs=None, state=None, fleet=None):
    """Replace a terminal unaccepted run once; edits need isolation and lease release."""
    reason = str(row.get("reason") or "") + " " + str(row.get("verdict") or "")
    context = job.get("context") or {}
    result = receipt.get("result_json")
    checks = result.get("acceptance") if isinstance(result, dict) else None
    boundary_check = isinstance(checks, list) and any(
        isinstance(check, dict) and check.get("result") == "FAIL"
        and BOUNDARY.search(str(check.get("evidence") or "")) for check in checks)
    failure = bool(context_policy.CONTEXT_FAILURE.search(reason))
    degraded = job.get("contextStatus") == "observed" and context.get("persistentQuality") is True
    attestation = isolated_worktree_attestation(spec or {})
    access_ok = job["access"] == "read-only" or (job["access"] == "edit" and attestation)
    if (not (failure or degraded) or not access_ok or job.get("seeded")
            or row.get("verdict") == "PID_GONE_NO_VERDICT"
            or job.get("priorAttempt") or row.get("state") not in {"DONE", "FAILED", "NEEDS_CONFIRM"}
            or row.get("accepted") is not False or receipt.get("accepted") is True
            or boundary_check or BOUNDARY.search(reason)):
        return False
    recorder = (
        context_policy.terminal_record(row, root, allowed_roots=(state["workspaceRoot"],))
        if isinstance(state, dict) and state.get("workspaceRoot")
        else context_policy.terminal_record(row, root)
    )
    if recorder is None:
        return False
    if job["access"] == "edit":
        if state is None or fleet is None or overlapping_active_writer(job, jobs):
            return False
        if not release_terminal_write_lease(job, state, fleet):
            return False
        save(path, state)
    # Store the prior receipt before submitting its replacement. After a crash the
    # existing registration reader resolves the replacement spec's stable hash.
    prior = {"run_id": job["run_id"], "stage": job["stage"],
        "recorder": recorder, "reason": "context-overflow" if failure else "persistent-quality",
        "resultDir": row.get("result_dir"), "traceDir": row.get("devin_run_dir"),
        "resultSha256": result_digest(receipt.get("result_json")) if receipt.get("result_json") else None,
        "checkpoint": str(path.parent / "state.md"), "revision": recovery["revision"],
        "context": job.pop("context", None)}
    if job["access"] == "edit":
        prior.update(writeLeaseReleased=True, isolatedWorktree=attestation)
    job["priorAttempt"] = prior
    job.update(stage="READY", state="REPLACING_CONTEXT", run_id=None, started=False)
    return True


def effective_specs(specs, jobs, path, plan):
    result = []
    for name, spec in specs:
        origin = jobs[name].get("activatedBy")
        if origin:
            spec = {**spec, "goal": f"[follow-up {origin['code']} {origin['run_id']} {origin['resultSha256']}] {spec['goal']}"}
        attempt = jobs[name].get("priorAttempt")
        if attempt:
            goal = f"[replaces={attempt['run_id']}; checkpoint revision={attempt['revision']}] {spec['goal']}"
            prefix_length = len(REGISTRATION_CONTEXT_PREFIX) + 33 if spec["access"] == "edit" else 0
            context = bounded_replacement_context(spec, {**attempt, "worker": name}, path, plan,
                                                  prefix_length=prefix_length)
            spec = {**spec, "goal": goal, "context": context}
        result.append((name, spec))
    return result


def result_digest(result):
    raw = json.dumps(result, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def finding_allows(job, finding, jobs):
    if finding is None:
        return True
    parent = jobs[finding["from"]]
    rid, digest = parent.get("run_id"), parent.get("resultSha256")
    return bool(parent["stage"] == "PASS" and rid and digest and job.get("activatedBy") == {
        "run_id": rid, "resultSha256": digest, "code": finding["code"],
    })


def materialize_findings(jobs, specs, fleet):
    waiting = []
    for name, spec in specs:
        finding, job = spec.get("on_finding"), jobs[name]
        if (not finding or job.get("run_id")
                or job["stage"] not in {"READY", "AWAITING_FINDING", "DEPENDENCY_HOLD"}):
            continue
        parent = jobs[finding["from"]]
        parent_stage = parent["stage"]
        job.pop("activatedBy", None)
        if parent_stage in {"FAIL", "SKIPPED"}:
            job["stage"] = "SKIPPED"
            continue
        if job["stage"] != "DEPENDENCY_HOLD":
            job["stage"] = "AWAITING_FINDING"
        if parent_stage == "PASS":
            job["blockerReason"] = "finding-receipt-unconfirmed"
            if parent.get("run_id") and parent.get("resultSha256"):
                waiting.append((name, finding))
    if not waiting:
        return
    ids = {jobs[finding["from"]]["run_id"] for _, finding in waiting}
    reply = fleet.run_devin_sub(["result", "--max-chars", "0", *run_id_args(sorted(ids))],
                               fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
    rows = exact_rows(reply.get("results"), ids)
    for name, finding in waiting:
        parent = jobs[finding["from"]]
        rid, digest = parent["run_id"], parent["resultSha256"]
        receipt = rows.get(rid, {})
        result = receipt.get("result_json")
        if (receipt.get("ok") is not True or receipt.get("accepted") is not True
                or receipt.get("state") != "DONE" or not isinstance(result, dict) or result_digest(result) != digest):
            continue
        codes = result.get("finding_codes", [])
        if not isinstance(codes, list):
            continue
        jobs[name].pop("blockerReason", None)
        if finding["code"] in codes:
            jobs[name].update(stage="READY", activatedBy={"run_id": rid, "resultSha256": digest,
                                                         "code": finding["code"]})
        else:
            jobs[name]["stage"] = "SKIPPED"


def ready_for_review(jobs):
    from devin_fleet_supervisor_helper import directly_accepted
    if any(j["stage"] == "PASS" and (not directly_accepted(j) or unregistered_acceptance(j))
           for j in jobs.values()):
        return False
    stages = {job["stage"] for job in jobs.values()}
    return bool(stages <= FINISHED and "PASS" in stages and all(
        job["stage"] != "FAIL" or any(jobs[repair]["stage"] == "PASS" for repair in job["repairs"])
        for job in jobs.values()
    ))


def recheck_review_receipts(jobs, fleet, pending_review=None):
    passed = {job["run_id"]: name for name, job in jobs.items()
              if job["stage"] == "PASS" and job.get("executor") != "sol62_fallback" and job.get("run_id")}
    gaps = [k for k, j in jobs.items() if j["stage"] == "PASS" and j.get("executor") == "sol62_fallback"
            and unregistered_acceptance(j)]
    if not passed:
        return gaps, {}
    argv = ["result", "--max-chars", "0", *run_id_args(passed)]
    reply = fleet.run_devin_sub(argv, fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
    receipts = exact_rows(reply.get("results"), passed)
    absent = gaps
    for rid, name in passed.items():
        receipt = receipts.get(rid, {})
        if (unregistered_acceptance(jobs[name]) or receipt.get("ok") is not True
                or (receipt.get("accepted") is not True and rid != pending_review)
                or receipt.get("state") != "DONE" or receipt.get("returned", True) is not True
                or (rid != pending_review and receipt.get("acceptanceStatus", "PASS") != "PASS")
                or result_digest(receipt.get("result_json")) != jobs[name].get("resultSha256")):
            absent.append(name)
    return absent, receipts


def release_edit(path, job, receipt, state, fleet, runtime):
    if job["released"] or needs_edit_binding(job):
        return
    store = state["store"]
    status = job.get("verifyEnqueueStatus")
    if runtime and (status is None or (status == "enqueued" and job.get("registrationAttemptId"))):
        detail = timed_call(state, "verifyEnqueueRoundTrip", enqueue_runtime, job, receipt["result_json"], store, fleet)
        if detail is None:
            return
        job.update(detail)
        save(path, state)
        if job.get("released") is True:
            return
    if release_terminal_write_lease(job, state, fleet):
        save(path, state)


def enqueue_runtime(job, result, store, fleet):
    from devin_fleet_parallel_ext import runtime_completion_request

    request = runtime_completion_request(job, result, fleet)
    if request is None:
        return None
    runtime, extra = request
    if not runtime:
        return {"verifyEnqueueStatus": "no_runtime_changes"}
    atomic = bool(job.get("registrationAttemptId"))
    args = fleet.coord_argv("enqueue-verify", store, job["worker"], runtime, extra)
    reply = fleet.run_process(args, timeout=CALL_SEC)
    if reply.get("status") == "ignored":
        return {"verifyEnqueueStatus": "ignored"}
    ticket = reply.get("ticket")
    if atomic:
        ticket_id = ticket.get("id") if isinstance(ticket, dict) else None
        if reply.get("status") == "enqueued" and not ticket_id:
            return None
        return refresh_atomic_release_receipt(job, store, ticket_id)
    if reply.get("status") == "enqueued" and isinstance(ticket, dict) and ticket.get("id"):
        return {"verifyEnqueueStatus": "enqueued", "verifyTicketId": ticket["id"]}
    return None


def _deps_satisfied(job, deps, jobs, *, finding=None):
    mismatches = {}
    for ref, expected in deps.items():
        actual = _resolve_dep_actual_stage(ref, deps, jobs)
        if actual != expected:
            mismatches[ref] = (expected, actual)
    if job.get("run_id") or job["stage"] not in {"READY", "AWAITING_FINDING", "DEPENDENCY_HOLD"}:
        return not mismatches
    if any(actual in FINISHED and (ref == (finding or {}).get("from") or expected == "FAIL" or actual == "SKIPPED")
           for ref, (expected, actual) in mismatches.items()):
        job.update(stage="SKIPPED")
        job.pop("dependencyHolds", None)
    elif required := sorted(
        ref for ref, (expected, actual) in mismatches.items()
        if (expected == "PASS" and actual in {"FAIL", "DEPENDENCY_HOLD", "SOL_DELIVERY_HOLD"})
        or (str(ref).startswith("crosswave:fail:") and actual == "DEPENDENCY_HOLD")
    ):
        job.update(stage="DEPENDENCY_HOLD", dependencyHolds=required)
    elif job["stage"] == "DEPENDENCY_HOLD":
        job.update(stage="READY")
        job.pop("dependencyHolds", None)
    return not mismatches


def ready(job, dependencies, jobs, *, finding=None):
    if job.get("run_id") or job.get("bindHold") or job["stage"] not in {"READY", "AWAITING_FINDING", "DEPENDENCY_HOLD"}:
        return False
    return (_deps_satisfied(job, dependencies, jobs, finding=finding)
            and job["stage"] == "READY" and finding_allows(job, finding, jobs))


def runtime_admission_limit(args, max_slots):
    limit = getattr(args, "admission_slots", None)
    if limit is not None and (type(limit) is not int or not 1 <= limit <= max_slots):
        raise ValueError("admission-slot-count-out-of-range")
    return limit


def _ensure_gongsa_runtime_dirs(state, spec, job, fleet):
    """Ensure isolated D:\\auto\\공사 worktree and lane directories exist before edit dispatch."""
    ws_root = str(state.get("workspaceRoot") or "").strip()
    if not ws_root or not _within(ws_root, r"D:\auto\공사") or not Path(ws_root).is_dir() or job.get("access") != "edit":
        return
    try:
        import agent_worktree
        import devin_orch_router as router
    except ImportError:
        from scripts import agent_worktree  # type: ignore
        from scripts import devin_orch_router as router  # type: ignore
    safe_id = router._gongsa_worker_slug(spec["worker"])
    wt_root = Path(ws_root).resolve()
    mgr = agent_worktree.Worktrees(fleet.REPO_ROOT, root=wt_root)
    wt_info = mgr.new("devin", safe_id)
    lanes_base = wt_root.parent / "lanes" if wt_root.name.lower() == "worktrees" else None
    lane_info = agent_worktree.lane_init("devin", safe_id, lanes_root=lanes_base)
    job["worktreePath"] = str(wt_info.get("path") or (wt_root / f"devin-{safe_id}"))
    job["laneDir"] = str(lane_info.get("laneDir") or "")


def submit(path, state, jobs, specs, dependencies, fleet, deadline, handoff_ref=None, admission_limit=None,
           *, fair_share_gate=None):
    import devin_fleet_supervisor_helper as sup_helper

    occupied = sum(
        job["stage"] in {"ACTIVE", "UNOBSERVED", "SUBMITTING"} and job.get("executor") != "sol62_fallback"
        for job in jobs.values()
    )
    ceiling = state["slots"] if admission_limit is None else min(state["slots"], admission_limit)
    eff_cap = int((state.get("devinRecoveryState") or {}).get("effectiveModelCap") or 0)
    if state.get("devinRecoveryState", {}).get("recovered") and eff_cap > 0:
        ceiling = min(ceiling, eff_cap)
    eff_fs_gate = None
    if fair_share_gate is not False and sup_helper.fair_share_enabled() and sup_helper.fair_share_mode() == "C":
        if isinstance(fair_share_gate, dict):
            eff_fs_gate = fair_share_gate
        else:
            fs_prev = state.get("fairShare") if isinstance(state.get("fairShare"), dict) else {}
            gate_cap = eff_cap or int(fs_prev.get("capacity") or 0) or (
                admission_limit if admission_limit is not None else state["slots"]
            )
            eff_fs_gate = {
                "capacity": int(gate_cap),
                "peers_fn": None,
                "headless_fn": (
                    sup_helper.read_observed_headless
                    if sup_helper._canonical_handoff_root(Path(path).resolve()) else (lambda: None)
                ),
                "group": state.get("orchestrationSession") or state.get("campaignId"),
                "lease_store": state.get("store"),
                "specs_by_name": dict(specs),
                "now_fn": None,
            }
    needs_ledger = _resilience_active(state) or any(job.get("continuityHandoffId") for job in jobs.values())
    _cb_obj, ledger = _governor_and_ledger(state) if needs_ledger else (None, None)
    cb = _cb_obj if _circuit_active(state) else None
    cb_eval = state.get("circuitBreaker") or {}
    if cb is not None:
        cb_eval = cb.evaluate(live_capacity=state.get("devinRecoveryState"))
        state["circuitBreaker"] = cb_eval
        if cb_eval.get("circuitState") == "OPEN" or int(cb_eval.get("admitCap") or 0) <= 0:
            return any(ready(jobs[n], dependencies[n], jobs, finding=spec.get("on_finding"))
                       for n, spec in specs)
        ceiling = min(ceiling, int(cb_eval["admitCap"]))
    elif provider_cooldown_active(state):
        return any(ready(jobs[n], dependencies[n], jobs, finding=spec.get("on_finding"))
                   for n, spec in specs)
    slots = ceiling - occupied
    half_open = cb is not None and cb_eval.get("circuitState") == "HALF_OPEN"
    known_ids = used_run_ids(jobs)
    args = SimpleNamespace(dry_run=False, force=False, store=state["store"],
                           ttl_sec=fleet.DEFAULT_TTL_SEC, devin_sub=fleet.offload.DEVIN_SUB,
                           operation_timeout=CALL_SEC,
                           observe_call=lambda key, call, *a, **kw: timed_call(state, key, call, *a, **kw))
    yielded = False
    ordered_specs = specs
    if state.get("devinRecoveryState", {}).get("recovered"):
        try:
            from scripts.orch.dyn import adaptive_allocator as _alloc
            ordered_specs = _alloc.order_specs_for_devin_recovery(
                specs, jobs, dependencies, state.get("devinRecoveryState"),
                strategy=_alloc.load_allocation_strategy(fleet.REPO_ROOT),
            )
        except Exception:
            ordered_specs = specs
    for name, spec in ordered_specs:
        job = jobs[name]
        if job["stage"] == "READY" and spec.get("modelBlocked"):
            job["blockerReason"] = spec["modelBlocked"]
            continue
        ext_dealer = str(spec.get("routedDealer") or "").strip().lower()
        if job["stage"] == "READY" and ext_dealer and ext_dealer not in {"auto", "devin", "in-flight"}:
            job["blockerReason"] = f"external_dealer:{ext_dealer}"
            continue
        if not ready(job, dependencies[name], jobs, finding=spec.get("on_finding")):
            continue
        if running_scope_overlap(job, jobs) or slots <= 0:
            job["blockerReason"] = "admission-slots-full" if slots <= 0 else "active-scope-overlap"
            continue
        job.pop("blockerReason", None)
        if time.monotonic() + 2 * CALL_SEC > deadline:
            yielded = True
            continue
        if handoff_ref is not None and not handoff_is_active(fleet.REPO_ROOT, path, handoff_ref):
            state["recoveryStatus"] = "handoff-checkpoint-inactive"
            return yielded
        handoff_id = job.get("continuityHandoffId")
        if handoff_id:
            ho_doc = (ledger.get_latest(path.stem.replace(".fleet-progress", ""), name, handoff_id=handoff_id)
                      if ledger is not None else None)
            if not isinstance(ho_doc, dict):
                job.update(stage="REGISTRATION_HOLD", blockerReason="continuity_handoff_unavailable")
                save(path, state)
                continue
            if isinstance(ho_doc, dict) and ho_doc.get("direction") == "sol62_to_devin":
                try:
                    from scripts.orch.dyn import continuity_handoff as ch
                    cont_spec = ch.build_sol62_to_devin_spec(ho_doc, repo_root=fleet.REPO_ROOT)
                    spec = {**spec, "goal": cont_spec["goal"], "context": cont_spec["context"]}
                    job["registrationGoal"] = spec["goal"]
                except ValueError as exc:
                    job.update(stage="REGISTRATION_HOLD", blockerReason=str(exc))
                    save(path, state)
                    continue
        attempt_id = uuid4().hex if job["access"] == "edit" else None
        if attempt_id:
            # Make a late ledger lookup unique to this registration, including after a crash.
            spec = {**spec, "context": f"{REGISTRATION_CONTEXT_PREFIX}{attempt_id}\n{spec['context']}"}
        try:
            binding = registration_binding(spec, fleet.REPO_ROOT)
        except (OSError, ValueError):
            job.update(stage="REGISTRATION_HOLD", blockerReason="work_scope_unproven")
            save(path, state)
            continue
        if eff_fs_gate is not None:
            now_fn = eff_fs_gate.get("now_fn")
            peers_fn = eff_fs_gate.get("peers_fn")
            headless_fn = eff_fs_gate.get("headless_fn")
            seat_doc = sup_helper.fleet_fair_share(
                path,
                jobs,
                int(eff_fs_gate["capacity"]),
                slots=state["slots"],
                peers=peers_fn() if callable(peers_fn) else None,
                group=eff_fs_gate.get("group"),
                observed_headless=headless_fn() if callable(headless_fn) else None,
                own_running=sup_helper.supervisor_running(path),
                dependencies=dependencies,
                specs_by_name=eff_fs_gate.get("specs_by_name"),
                lease_store=eff_fs_gate.get("lease_store"),
                now_epoch=now_fn() if callable(now_fn) else None,
                claim_seat=True,
            )
            state["fairShare"] = seat_doc
            if not seat_doc.get("seatClaimed"):
                yielded = True
                break
        if half_open and not cb.mark_probe_dispatched(name):
            yielded = True
            continue
        if handoff_id:
            identity = [os.path.normcase(str(path.resolve())), name, binding]
            ref = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            if not ledger.reserve_devin_registration(handoff_id, ref):
                if half_open:
                    cb.release_unstarted_probe(name)
                job.update(stage="REGISTRATION_HOLD", blockerReason="continuity_registration_held")
                save(path, state)
                continue
            job["continuityRegistrationRef"] = ref
        if "toolRoute" in spec:
            job["toolRoute"] = spec["toolRoute"]
        job.update(stage="SUBMITTING", registrationBinding=binding, receiptLookups=0,
                   receiptLookupVersion=RECEIPT_LOOKUP_VERSION, registrationStartedAt=coord.utc_now().isoformat())
        call_args = args
        if attempt_id:
            for field in ("claim", "claimGen", "boundRunId", "releaseReceipt", "registrationReceiptRecovered"):
                job.pop(field, None)
            job.update(registrationAttemptId=attempt_id, registrationTaskId=job["worker"],
                       bindHold=False, released=False)
            call_args = SimpleNamespace(**vars(args), registration_attempt_id=attempt_id,
                                        registration_task_id=job["registrationTaskId"],
                                        on_edit_claim=lambda claim: record_edit_claim(path, state, job, claim))
        _ensure_gongsa_runtime_dirs(state, spec, job, fleet)
        save(path, state)
        result = timed_call(state, "claimAndDelegateRoundTrip", fleet._claim_and_delegate, spec, call_args)
        rid = result.get("run_id")
        outcome = str(result.get("reason") or "")
        if outcome == "devin_sub_invoke_failed:TimeoutExpired":
            job["registrationAttempt"] = "invoke_timeout"
        elif outcome == "devin_sub_no_json":
            job["registrationAttempt"] = "receipt_unreadable"
        job.update({key: result[key] for key in ("claimStatus", "state") if key in result})
        stop_reason, provider = provider_boundary(result)
        registered = result.get("delegated") is not False or result.get("bindHold") is True or bool(stop_reason)
        if registered and isinstance(rid, str) and RUN_ID.fullmatch(rid) and rid not in known_ids:
            known_ids.add(rid)
            job.update(run_id=rid, stage="ACTIVE")
            if job["access"] == "edit":
                record_bound_run(job, result.get("claim"), outcome if result.get("bindHold") else None)
            if handoff_id and not job.get("bindHold"):
                recorded = ledger.mark_resumed(handoff_id, executor="devin", run_id=rid,
                                               registration_ref=job["continuityRegistrationRef"])
                job["continuityReceipt"] = "RECORDED" if recorded else "RECONCILE_REQUIRED"
            slots -= 1
        elif result.get("claimStatus") == "conflict" and not stop_reason:
            job["stage"] = "CLAIM_WAIT"
            if half_open and result.get("delegated") is False:
                cb.release_unstarted_probe(name)
        elif outcome in REGISTRATION_REJECTIONS and not stop_reason:
            job.update(stage="REGISTRATION_HOLD", registrationRejection=outcome)
            save(path, state)
            clean_rejected_registration(job, state, fleet)
        else:
            # A registration without a usable receipt may already exist.
            job["stage"] = "SUBMITTING"
            slots -= 1
        if stop_reason:
            job.setdefault("blockerReason", stop_reason)
            record_provider_stop(state, job, result, stop_reason, provider, name)
            save(path, state)
            yielded = True
            break
        save(path, state)
    if eff_fs_gate is not None:
        now_fn = eff_fs_gate.get("now_fn")
        try:
            sup_helper.sync_fair_share_inflight(
                path,
                jobs,
                slots=state["slots"],
                dependencies=dependencies,
                specs_by_name=eff_fs_gate.get("specs_by_name"),
                lease_store=eff_fs_gate.get("lease_store"),
                group=eff_fs_gate.get("group"),
                now_epoch=now_fn() if callable(now_fn) else None,
            )
        except Exception:
            pass
    return yielded


def running_scope_overlap(job, jobs):
    if job["stage"] != "READY" or job["access"] != "edit":
        return False
    # A terminal edit with missing evidence still owns its paths.
    return any(other["access"] == "edit" and (
                   other["stage"] not in FINISHED | {"READY", "DEPENDENCY_HOLD"}
                   or other["stage"] == "FAIL" and not other.get("released") and other.get("run_id"))
               and any(coord.overlap(a.lower(), b.lower())
                       for a in job["allowed_paths"] for b in other["allowed_paths"])
               for other in jobs.values())


def load_state(path, signature, specs, seeds, args, fleet):
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or state.get("schema") != SCHEMA:
            raise ValueError("manifest-schema-mismatch")
        if (state.get("planSha256") != signature
                or set(state.get("jobs", {})) != {name for name, _ in specs}
                or (args.slots is not None and args.slots != state.get("slots"))
                or (args.store and str(Path(args.store).resolve()) != state.get("store"))):
            raise ValueError("manifest-plan-or-settings-changed")
        check_bound_jobs(state, specs, seeds, fleet.MAX_WORKERS)
        return state
    slots = fleet.MAX_WORKERS if args.slots is None else args.slots
    if not 1 <= slots <= fleet.MAX_WORKERS:
        raise ValueError("slot-count-out-of-range")
    if len(seeds) > slots:
        raise ValueError("seeded-runs-exceed-slot-count")
    return {"schema": SCHEMA, "planSha256": signature, "slots": slots,
            "store": str(Path(args.store or fleet.DEFAULT_STORE).resolve()),
            "jobs": {name: {**{k: spec[k] for k in ("worker", "access", "allowed_paths")},
                             "stage": "ACTIVE" if name in seeds else "READY",
                             "run_id": seeds.get(name), "started": False, "released": False}
                     for name, spec in specs}}


def check_bound_jobs(state, specs, seeds, max_slots):
    used = set()
    slots = state.get("slots")
    if type(slots) is not int or not 1 <= slots <= max_slots:
        raise ValueError("manifest-slot-count-invalid")
    for name, spec in specs:
        job = state["jobs"][name]
        if not isinstance(job, dict) or any(job.get(k) != spec[k] for k in ("worker", "access", "allowed_paths")):
            raise ValueError("manifest-job-scope-mismatch")
        rid = job.get("run_id")
        if name in seeds and rid != seeds[name]:
            raise ValueError("manifest-seeded-run-mismatch")
        if rid is not None:
            if not isinstance(rid, str) or not RUN_ID.fullmatch(rid) or rid in used:
                raise ValueError("manifest-run-id-invalid-or-duplicate")
            used.add(rid)


def bind_campaign(path, plan, signature, fleet, persisted):
    from run_verified_command import campaign_state_path

    if not persisted and (path.name != "fleet.fleet-progress.json" or plan != path.parent / "fleet.plan.json"):
        return None
    candidate = path.parent / "cadence/state.json"
    if not persisted and not candidate.exists():
        return None
    binding = f"{path.parent.name}:{signature}"
    if (persisted is not None and persisted != binding) or candidate != campaign_state_path(fleet.REPO_ROOT, binding):
        raise ValueError("campaign-manifest-root-mismatch")
    return binding


def _record_sol_fallback_outcome(job, elig, fb_res, s62, native_row):
    ver = fb_res.get("verification") or {}
    w_res = fb_res.get("workerResult") or {}
    if job.get("pendingAcceptanceReview") and elig.get("decision", "VERIFY_ONLY_SOL2") == "VERIFY_ONLY_SOL2":
        # Verification must not replace the original executor or release its edit claim.
        current = coverage.native_review(job, native_row)
        if fb_res.get("reason") != "sol_verifier_slot_busy":
            job["attemptedAcceptanceReview"] = job["pendingAcceptanceReview"]
        if fb_res.get("nativeReview") and current and coverage.record(job, fb_res):
            job["blockerReason"] = "recheck_native_receipt"
        else:
            job["blockerReason"] = fb_res.get("reason") or "unregistered_acceptance"
        job.update(stage="REVIEW", accepted=False, acceptanceStatus="UNVERIFIED")
        return
    delivery_hold = fb_res["stage"] == "SOL_DELIVERY_HOLD"
    job["executor"] = "sol62_fallback"
    job["stage"] = fb_res["stage"]
    job["state"] = fb_res.get("state") or ("DONE" if fb_res["stage"] == "PASS" else "FAILED")
    job["verdict"] = None if delivery_hold else ("PASS" if fb_res["stage"] == "PASS" else "FAIL")
    job["released"] = not delivery_hold
    job["blockerReason"] = None if fb_res["stage"] == "PASS" else fb_res.get("reason")
    if delivery_hold and re.fullmatch(r"timeout_after_[0-9]+s|sol_delivery_unreconciled:Timeout(?:Error|Expired)",
                                      str(fb_res.get("reason") or "")):
        job["failureClass"] = "LOCAL_WAIT_TIMEOUT"
    if (w_res or ver) and not (fb_res.get("verifyOnly") and job.get("resultSha256")):
        job["resultSha256"] = result_digest(w_res or ver)
    job.pop("solFallbackPid", None)
    if job["stage"] == "PASS" and coverage.expanded(job):
        if not coverage.record(job, fb_res):
            job.update(stage="REVIEW", state="REVIEW_UNCONFIRMED", verdict=None, accepted=False,
                       acceptanceStatus="UNVERIFIED", released=False, blockerReason="unregistered_acceptance")
    job["solFallback"] = {
        "failureClass": elig["failureClass"], "model": w_res.get("model") or s62.SOL62_MODEL,
        "observedModel": w_res.get("observedModel") or "",
        "effort": w_res.get("effort") or "", "sessionDir": w_res.get("sessionDir") or "",
        "failoverLatencySec": fb_res.get("failoverLatencySec"),
        "totalDurationSec": fb_res.get("totalDurationSec"),
        "artifactDir": fb_res.get("artifactDir"), "verifyOnly": bool(fb_res.get("verifyOnly")),
        "bundleId": fb_res.get("bundleId"),
    }
    record_native_status(job, native_row)
    if ver:
        job["sol2Verification"] = {
            "ok": bool(ver.get("ok")), "verdict": ver.get("verdict"), "effort": ver.get("effort") or "",
            "independentSession": bool(ver.get("independentSession")),
            "sessionDir": ver.get("sessionDir") or "", "threadId": ver.get("threadId") or "",
        }


def _invoke_sol_unit(invoke, unit, active_jobs):
    try:
        return invoke(unit, active_jobs)
    except Exception as exc:
        # The provider or its child may already have started. Keep ownership until reconciled.
        return {"stage": "SOL_DELIVERY_HOLD", "state": "DELIVERY_UNKNOWN",
                "reason": f"sol_delivery_unreconciled:{type(exc).__name__}"}


def _sol_execution_waves(units):
    def parallel_read(unit):
        return (unit["kind"] == "single" and unit["spec"]["access"] == "read-only"
                and unit["eligibility"]["decision"] != "VERIFY_ONLY_SOL2")

    for can_parallel, group in groupby(units, key=parallel_read):
        if can_parallel:
            yield list(group)
        else:
            for unit in group:
                yield [unit]


def apply_sol62_fallback_tick(path, state, jobs, specs, dependencies, fleet, deadline, devin_cap, *,
                              args=None, native_rows=None, native_admission_hold=None, refresh_dispatcher=None):
    """Run priority+DAG-ordered SOL 6.2 fallback for held/failed jobs (or READY jobs when Devin cap==0)."""
    policy = state.get("solFallbackPolicy") or {}
    if not policy.get("enabled") or native_admission_hold == "fair_share_wait":
        return False
    import sol62_fallback_executor as s62

    exec_fn = getattr(args, "_sol_exec_fn", None) or getattr(fleet, "sol_exec_fn", None)
    verify_fn = getattr(args, "_sol_verify_fn", None) or getattr(fleet, "sol_verify_fn", None)
    active_codex_fn = getattr(args, "_active_codex_fn", None)
    free_ram_fn = getattr(args, "_free_ram_fn", None)
    candidates = []
    for name, spec in specs:
        job = jobs[name]
        deps = dependencies.get(name) or {}
        if job["stage"] in FINISHED or job.get("bindHold"):
            continue
        finding = spec.get("on_finding")
        if (not _deps_satisfied(job, deps, jobs, finding=finding)
                or not finding_allows(job, finding, jobs) or running_scope_overlap(job, jobs)):
            continue
        native_row = (native_rows or {}).get(job.get("run_id"), {})
        elig = s62.classify_fallback_eligibility(
            {**job, "requireNativeDevin": spec.get("requireNativeDevin") or job.get("requireNativeDevin")},
            native_row, job, devin_cap, native_admission_hold=native_admission_hold,
        )
        if not elig["eligible"]:
            continue
        candidates.append({
            "jobId": name, "worker": job["worker"],
            "priority": int(spec.get("priority") if spec.get("priority") is not None else 2),
            "eligibility": elig, "job": job, "spec": spec, "status_row": native_row,
        })
    if not candidates:
        return False
    import devin_fleet_supervisor_helper as sup_helper
    cpu_percent_fn = getattr(args, "_cpu_percent_fn", None) or (
        lambda: float(v) if (v := sup_helper.sample_host_resources().get("cpuPercent")) is not None else 0.0
    )
    sched_inputs = candidates
    if policy.get("enableBundling") and len(candidates) >= 2:
        from scripts.orch.dyn import hybrid_router as hr
        sched_inputs = hr.consolidate_sol62_tasks(candidates, dependencies=dependencies)
    sched = s62.plan_sol62_fallback_schedule(
        sched_inputs, jobs=jobs, dependencies=dependencies,
        max_sol_fallback=min(4, max(1, int(policy.get("maxConcurrent") or 2))),
        reserve_verifier_slots=int(policy.get("reserveVerifierSlots") or 1),
        active_codex_fn=active_codex_fn, free_ram_fn=free_ram_fn, cpu_percent_fn=cpu_percent_fn,
        dynamic_pool=bool(policy.get("dynamicPool", False)), devin_capacity=devin_cap,
        sol_pool_path=Path(state["store"]) / "sol62-active-pool.json",
    )
    for row in sched["deferred"]:
        for m in (row.get("members") or [row]):
            if isinstance(m.get("job"), dict) and m["job"].get("stage") == "READY":
                m["job"]["blockerReason"] = row["waitReason"]
    fleet_id = path.stem.replace(".fleet-progress", "")
    changed = bool(sched["deferred"])
    _, ledger = _governor_and_ledger(state)
    exec_units = [{"kind": r.get("kind") or "single", **r} for r in sched["admitted"]]
    pool_cap = max(1, min(4, s62.MAX_SOL62_TOTAL - int(policy.get("reserveVerifierSlots") or 1)))
    sol_pool = Path(state["store"]) / "sol62-active-pool.json"

    def current_intent(name):
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
            live_job = current["jobs"][name]
            if any(current.get(key) != state.get(key)
                   for key in ("planSha256", "executionOwner", "campaignCommand")):
                return None
            if args is not None and getattr(args, "plan", None):
                if hashlib.sha256(Path(args.plan).read_bytes()).hexdigest() != state.get("planSha256"):
                    return None
            return live_job if isinstance(live_job, dict) else None
        except (KeyError, OSError, TypeError, ValueError):
            return None

    def refresh_member(name):
        if current_intent(name) != intended_jobs[name]:
            return None
        previous = previous_jobs[name]
        row = {}
        if rid := previous.get("run_id"):
            reply = fleet.run_devin_sub(["status", *run_id_args([rid])], fleet.offload.DEVIN_SUB, timeout=CALL_SEC)
            row = exact_rows(reply.get("runs"), {rid}).get(rid)
            if row is None:
                return None
        return previous, row, refresh_dispatcher(model_by_job.get(name)), native_admission_hold

    def invoke(unit, active_jobs):
        if unit["kind"] == "bundle":
            return s62.run_sol62_bundled_fallback(
                unit, active_jobs=active_jobs, fleet_id=fleet_id, store_dir=Path(state["store"]),
                repo_root=fleet.REPO_ROOT, exec_fn=exec_fn, verify_fn=verify_fn,
                max_sol_workers=pool_cap, sol_pool_path=sol_pool,
                **({"refresh_member": refresh_member} if refresh_dispatcher is not None else {}),
            )
        job, spec, elig, row = (unit[key] for key in ("job", "spec", "eligibility", "status_row"))
        if elig["decision"] == "VERIFY_ONLY_SOL2":
            return s62.verify_existing_sol_fallback(
                job, row, plan_worker=spec, fleet_id=fleet_id, repo_root=fleet.REPO_ROOT, verify_fn=verify_fn,
                sol_pool_path=sol_pool,
            )
        return s62.run_sol62_fallback_job(
            job, row, {"reason": elig["reason"], "failureClass": elig["failureClass"]},
            plan_worker=spec, active_jobs=active_jobs, fleet_id=fleet_id,
            store_dir=Path(state["store"]), repo_root=fleet.REPO_ROOT, exec_fn=exec_fn,
            verify_fn=verify_fn, downstream_unblock=int(unit.get("downstreamUnblockCount") or 0),
            max_sol_workers=pool_cap, sol_pool_path=sol_pool,
            **({"refresh_candidate": lambda: refresh_member(unit["jobId"])} if refresh_dispatcher is not None else {}),
        )

    def record_result(unit, result, previous):
        members = unit.get("members") or [unit]
        member_results = result.get("memberResults") or {}
        for member in members:
            name, job = member["jobId"], member["job"]
            outcome = member_results.get(name) or result
            if refresh_dispatcher is not None:
                live_job = current_intent(name)
                if live_job is None:
                    raise ValueError("manifest-plan-or-owner-changed-during-fallback")
                if live_job != intended_jobs[name]:
                    job.clear()
                    job.update(live_job)
                    continue
            if outcome.get("stage") in {"PASS", "FAIL", "SOL_DELIVERY_HOLD"}:
                _record_sol_fallback_outcome(job, member["eligibility"], outcome, s62, member["status_row"])
            else:
                job.clear()
                job.update(previous[name], blockerReason=outcome.get("reason"))

    model_by_job = {name: spec.get("model") for name, spec in specs}
    for wave in _sol_execution_waves(exec_units):
        if time.monotonic() + CALL_SEC >= deadline:
            break
        previous_jobs = {}
        for unit in wave:
            for member in unit.get("members") or [unit]:
                name, job = member["jobId"], member["job"]
                if ledger is not None:
                    from scripts.orch.dyn import continuity_handoff as ch
                    ho = ch.build_handoff_packet(
                        direction="devin_to_sol62", fleet_id=fleet_id, job_id=name, worker_entry=job,
                        status_row=member["status_row"], diagnosis=member["eligibility"],
                        plan_worker=member["spec"], repo_root=fleet.REPO_ROOT,
                    )
                    ledger.record_handoff(ho)
                    job["continuityHandoffId"] = ho["handoffId"]
                previous_jobs[name] = dict(job)
                if member["eligibility"]["decision"] != "VERIFY_ONLY_SOL2":
                    job.update(stage="ACTIVE", executor="sol62_fallback", solFallbackPid=os.getpid())
        intended_jobs = {name: deepcopy(jobs[name]) for name in previous_jobs}
        save(path, state)
        if len(wave) == 1:
            unit = wave[0]
            record_result(unit, _invoke_sol_unit(invoke, unit, jobs), previous_jobs)
        else:
            started = time.monotonic()
            active_snapshot = deepcopy(jobs)
            with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                futures = {pool.submit(_invoke_sol_unit, invoke, deepcopy(unit), active_snapshot): unit for unit in wave}
                for future in as_completed(futures):
                    record_result(futures[future], future.result(), previous_jobs)
                    save(path, state)
            state["lastSolWave"] = {"admitted": len(wave), "elapsedSec": round(time.monotonic() - started, 3)}
        changed = True
    if changed:
        save(path, state)
    return changed


def dispatcher_capacity(specs, jobs, args, fleet, helper, *, model=None):
    cap_fn = getattr(args, "_devin_capacity_fn", None) or getattr(fleet, "devin_capacity_fn", None)
    ready_models = {spec["model"] for name, spec in specs
                    if jobs[name]["stage"] == "READY" and spec.get("model") and not spec.get("modelBlocked")}
    try:
        if cap_fn:
            raw = cap_fn()
        elif model:
            raw = helper.read_live_dispatcher_capacity(model=model)
        elif len(ready_models) == 1:
            raw = helper.read_live_dispatcher_capacity(model=ready_models.pop())
        else:
            raw = helper.read_live_dispatcher_capacity()
    except (OSError, ValueError):
        raw = None
    capacity = dict(raw) if isinstance(raw, dict) else {}
    cap = capacity.get("effectiveModelCap")
    if type(cap) is not int or cap < 0:
        capacity.update(effectiveModelCap=0, stateUnconfirmed=True)
    if capacity.get("reason") == "state_unconfirmed" or capacity.get("stateUnconfirmed"):
        capacity.update(stateUnconfirmed=True, reason=capacity.get("reason") or "state_unconfirmed")
    return capacity


def tick(path, args, fleet):
    namespace = "fc-" + hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()[:16]
    plan = Path(args.plan).resolve()
    plan_bytes = plan.read_bytes()
    plan_doc = json.loads(plan_bytes.decode("utf-8-sig"))
    signature = hashlib.sha256(plan_bytes).hexdigest()
    repo_root = getattr(fleet, "REPO_ROOT", REPO_ROOT)
    campaign_store = campaign_command.campaign_store_for_wave(plan_doc, plan, repo_root)
    campaign_lock = campaign_store.lock_store.mutex() if campaign_store else nullcontext()
    timing = {}
    progress_lock = coord.Store(path.with_name(path.name + ".lock")).mutex()
    with observed_lock(progress_lock, timing, "progressLockWait"), observed_lock(campaign_lock, timing, "campaignLockWait"):
        if plan.read_bytes() != plan_bytes:
            raise ValueError("manifest-plan-changed-while-waiting-for-lock")
        deadline = time.monotonic() + STEP_SEC
        signature, specs, dependencies, seeds = load_plan(plan, fleet, namespace, data=plan_bytes)
        admission_limit = runtime_admission_limit(args, fleet.MAX_WORKERS)
        state = load_state(path, signature, specs, seeds, args, fleet)
        state["tickTimingMs"] = timing
        agy_intake = getattr(args, "agy_intake", False)
        command_actor = "agy" if agy_intake else "codex"
        if campaign_store and getattr(args, "execution_owner", None) not in (None, command_actor):
            raise ValueError("campaign-command-actor-mismatch")
        campaign_doc = (
            campaign_command.bound_wave_state(campaign_store, plan_doc, signature, path, repo_root,
                                              commander=command_actor) if campaign_store else None
        )
        campaign = bind_campaign(path, plan, signature, fleet, state.get("campaign"))
        if campaign:
            state["campaign"] = campaign
            specs = [(name, {**spec, "campaign": campaign}) for name, spec in specs]
        handoff_only = getattr(args, "handoff_only", False)
        command_block = ""
        if campaign_doc:
            command_block = campaign_command.campaign_submission_block(campaign_doc, command_actor, root=repo_root)
            if handoff_only:
                raise ValueError("continuous-campaign-requires-command-ack")
            state["campaignId"] = campaign_doc["campaignId"]
            state["campaignCommand"] = command_block or "active"
        if not campaign_doc and agy_intake and state.get("executionOwner") == "codex":
            return state
        jobs = state["jobs"]
        handoff_ref = getattr(args, "handoff_ref", None)
        if handoff_ref is not None and not handoff_is_active(fleet.REPO_ROOT, path, handoff_ref):
            state["recoveryStatus"] = "handoff-checkpoint-inactive"
            save(path, state)
            return state
        if state.get("recoveryStatus") == "handoff-checkpoint-inactive":
            state["recoveryStatus"] = "active"
        recovery = recovery_binding(path, args, state, jobs, fleet)
        if getattr(args, "sol_on_rate_limit", False):
            if recovery is None:
                raise ValueError("sol-rate-limit-fallback-requires-continuity")
            state["solOnRateLimit"] = True
        if getattr(args, "hybrid_resilience", False):
            state["hybridResilience"] = True
        explicit_sol = getattr(args, "auto_sol_fallback", False)
        root = getattr(fleet, "REPO_ROOT", None)
        managed_handoff = (root is not None and (handoff_only or getattr(args, "take_handoff", False))
                           and handoff_path(root, path))
        bind_sol_policy = explicit_sol or (managed_handoff and "solFallbackPolicy" not in state)
        if bind_sol_policy and not command_block:
            bundling = (not getattr(args, "no_bundling", False)) and bool(
                getattr(args, "enable_bundling", False) or (state.get("solFallbackPolicy") or {}).get("enableBundling")
            )
            workers = int(getattr(args, "max_sol_fallback", 1) or 1) if explicit_sol else 1
            state["solFallbackPolicy"] = {
                "enabled": True,
                "maxConcurrent": min(4, max(1, workers)),
                "reserveVerifierSlots": 1,
                "dynamicPool": bool(getattr(args, "dynamic_sol_pool", False)),
                "enableBundling": bundling,
            }
        explicit_owner = getattr(args, "execution_owner", None)
        if handoff_only:
            desired_owner = "codex"
        elif explicit_owner in ("codex", "agy"):
            desired_owner = explicit_owner
        elif agy_intake:
            desired_owner = "agy"
        elif state.get("executionOwner") == "agy":
            desired_owner = "agy"
        else:
            desired_owner = "codex"
        if campaign_doc:
            desired_owner = campaign_doc["executionOwner"]
        if handoff_only:
            if state.get("executionOwner") != "codex" or not state.get("awaitingFirstTick") or bind_sol_policy:
                state.update(executionOwner="codex", awaitingFirstTick=True, plan=str(Path(args.plan).resolve()))
                save(path, state)
            return state
        if state.get("executionOwner") != desired_owner:
            state.update(executionOwner=desired_owner, plan=str(Path(args.plan).resolve()))
            save(path, state)
        state.pop("awaitingFirstTick", None)
        if recovery is not None and recovery["taskStatus"] != "active":
            state["recoveryStatus"] = recovery["taskStatus"]
            save(path, state)
            return state
        if recovery is not None:
            state["recoveryStatus"] = "active"
            context_policy.refresh_limits(state, time.time())
        for name, job in jobs.items():
            if recovery is not None and name in seeds:
                job["seeded"] = True
            job["repairs"] = [repair for repair, refs in dependencies.items() if refs.get(name) == "FAIL"]
            if job["stage"] == "CLAIM_WAIT":
                job["stage"] = "READY"
            if (not command_block and job.get("registrationRejection") in REGISTRATION_REJECTIONS
                    and time.monotonic() + CALL_SEC < deadline):
                clean_rejected_registration(job, state, fleet)
        _ledger = None
        if _resilience_active(state) or (Path(state["store"]) / "continuity-handoffs.json").is_file():
            _, _ledger = _governor_and_ledger(state)
            if _ledger is not None:
                state["lastRestartReconcile"] = _ledger.reconcile_on_restart(
                    state, coord_store=coord.Store(state["store"]),
                    pid_alive_fn=getattr(args, "_pid_alive_fn", None),
                )
        if recover_registrations(jobs, effective_specs(specs, jobs, path, plan), fleet):
            save(path, state)
        native_rows = collect(path, jobs, dict(specs), fleet, state, deadline, recovery,
                              observe_only=bool(command_block))
        if not command_block:
            if _ledger is not None:
                for job in jobs.values():
                    if (job.get("registrationReceiptRecovered") and job.get("continuityRegistrationRef")
                            and job.get("run_id") and not job.get("bindHold")
                            and job.get("continuityReceipt") != "RECORDED"):
                        recorded = _ledger.mark_resumed(
                            job["continuityHandoffId"], executor="devin", run_id=job["run_id"],
                            registration_ref=job["continuityRegistrationRef"])
                        job["continuityReceipt"] = "RECORDED" if recorded else "RECONCILE_REQUIRED"
        if command_block:
            save(path, state)
            return state
        materialize_findings(jobs, specs, fleet)
        for name, spec in specs:
            ready(jobs[name], dependencies[name], jobs, finding=spec.get("on_finding"))
            if jobs[name]["stage"] == "READY" and spec.get("modelBlocked"):
                jobs[name]["blockerReason"] = spec["modelBlocked"]
        if handoff_ref is not None and not handoff_is_active(fleet.REPO_ROOT, path, handoff_ref):
            state["recoveryStatus"] = "handoff-checkpoint-inactive"
            save(path, state)
            return state
        if recovery is not None:
            save(path, state)
            if recovery_binding(path, args, state, jobs, fleet)["taskStatus"] != "active":
                state["recoveryStatus"] = "paused-or-completed"
                return state
        devin_cap = None
        if _resilience_active(state):
            import devin_fleet_supervisor_helper as sup_helper
            devin_cap = dispatcher_capacity(specs, jobs, args, fleet, sup_helper)
            cap_val = devin_cap["effectiveModelCap"]
            state_unconfirmed = devin_cap.get("stateUnconfirmed") is True
            state["devinRecoveryState"] = {
                "effectiveModelCap": cap_val,
                "reason": devin_cap.get("reason"),
                "stateUnconfirmed": state_unconfirmed,
                "recovered": cap_val > 0 and not state_unconfirmed,
                "checkedAtUtc": sup_helper.utc_now_iso(),
            }
            if _circuit_active(state):
                _cb, _ = _governor_and_ledger(state)
                if _cb is not None:
                    host_fn = getattr(args, "_host_resources_fn", None) or sup_helper.sample_host_resources
                    state["circuitBreaker"] = _cb.evaluate(live_capacity=devin_cap, host_resources=host_fn())
        eff_limit = None
        native_admission_hold = None
        if devin_cap is not None and (devin_cap["effectiveModelCap"] == 0 or devin_cap.get("stateUnconfirmed")):
            state["budgetYielded"] = False
        else:
            ws_root = str(plan_doc.get("workspaceRoot") or "").strip() if isinstance(plan_doc, dict) else ""
            if ws_root or _resilience_active(state):
                if ws_root:
                    state["workspaceRoot"] = ws_root
                import devin_fleet_supervisor_helper as sup_helper
                pending_ready = sum(1 for j in jobs.values() if j.get("stage") == "READY")
                prev_eff = (state.get("hostBudget") or {}).get("effectiveSlots") if isinstance(state.get("hostBudget"), dict) else None
                peer_occupied = 0
                if ws_root and _within(ws_root, r"D:\auto\공사") and not getattr(args, "_skip_peer_occupancy", False):
                    peer_fn = getattr(args, "_peer_occupancy_fn", None) or sup_helper.read_auto_reinforce_occupancy
                    peer_doc = peer_fn() or {}
                    peer_occupied = int(peer_doc.get("devinOccupied") or 0)
                cap_payload = {**devin_cap, "globalScope": True} if devin_cap else {"effectiveModelCap": state["slots"], "globalScope": False}
                # agy5 B1: the dispatcher cap is global, so bound this fleet by its cross-session fair share.
                fair_ceiling = None
                fair_share_gate = False
                if devin_cap and not getattr(args, "_skip_fair_share", False) and sup_helper.fair_share_enabled():
                    try:
                        peer_fleets_fn = getattr(args, "_peer_fleets_fn", None)
                        if isinstance(plan_doc, dict) and plan_doc.get("campaignId") and not state.get("campaignId"):
                            state["campaignId"] = str(plan_doc["campaignId"])  # lets peers group this session's waves
                        in_canonical_root = bool(sup_helper._canonical_handoff_root(Path(path).resolve()))
                        headless_fn = getattr(args, "_observed_headless_fn", None) or (
                            sup_helper.read_observed_headless if in_canonical_root else (lambda: None))
                        fs_lease_store = getattr(args, "_fair_share_lease_store", None) or state.get("store")
                        now_fn = getattr(args, "_now_epoch_fn", None)
                        fair_doc = sup_helper.fleet_fair_share(
                            path, jobs, int(devin_cap.get("effectiveModelCap") or 0), slots=state["slots"],
                            peers=peer_fleets_fn() if peer_fleets_fn else None,
                            group=state.get("orchestrationSession") or state.get("campaignId"),
                            observed_headless=headless_fn(),
                            own_running=sup_helper.supervisor_running(path),
                            dependencies=dependencies,
                            specs_by_name=dict(specs),
                            lease_store=fs_lease_store,
                            now_epoch=now_fn() if callable(now_fn) else None)
                        fair_ceiling = fair_doc["ceiling"]
                        if sup_helper.fair_share_mode() == "C":
                            fair_share_gate = {
                                "capacity": int(devin_cap.get("effectiveModelCap") or 0),
                                "peers_fn": peer_fleets_fn,
                                "headless_fn": headless_fn,
                                "group": state.get("orchestrationSession") or state.get("campaignId"),
                                "lease_store": fs_lease_store,
                                "specs_by_name": dict(specs),
                                "now_fn": now_fn,
                            }
                        if (state.get("hostBudget") or {}).get("fairShareBinding"):
                            prev_eff = None  # only a fairness-bound (healthy-host) tick is exempt from the ramp
                    except Exception as exc:  # fail open to the previous single-fleet behaviour
                        fair_doc = {"schema": "awx.fleet-fair-share.v1", "enabled": False,
                                    "error": type(exc).__name__}
                    state["fairShare"] = fair_doc
                host_fn = getattr(args, "_host_resources_fn", None) or sup_helper.sample_host_resources
                host_budget = sup_helper.compute_dynamic_devin_budget(
                    admission_limit or state["slots"],
                    cap_payload,
                    host_fn(),
                    pending_ready,
                    prev_effective_slots=prev_eff,
                    peer_occupied=peer_occupied,
                    fair_share_ceiling=fair_ceiling,
                )
                state["hostBudget"] = host_budget
                eff_slots = int(host_budget.get("effectiveSlots") or 0)
                if eff_slots <= 0:
                    state["budgetYielded"] = pending_ready > 0
                    native_admission_hold = host_budget["reason"]
                else:
                    eff_limit = eff_slots if admission_limit is None else min(admission_limit, eff_slots)
                    state["budgetYielded"] = submit(path, state, jobs, effective_specs(specs, jobs, path, plan),
                                                    dependencies, fleet, deadline, handoff_ref,
                                                    admission_limit=eff_limit, fair_share_gate=fair_share_gate)
                    fair_state = state.get("fairShare") or {}
                    if (fair_share_gate and state["budgetYielded"] and fair_state.get("seatClaimed") is False):
                        native_admission_hold = "fair_share_wait"
            else:
                fair_share_gate = None
                state["budgetYielded"] = submit(path, state, jobs, effective_specs(specs, jobs, path, plan),
                                                dependencies, fleet, deadline, handoff_ref,
                                                admission_limit=admission_limit, fair_share_gate=fair_share_gate)
        state["nativeAdmissionHold"] = native_admission_hold
        if devin_cap is not None and (not agy_intake or campaign_doc is not None):
            advanced = apply_sol62_fallback_tick(path, state, jobs, effective_specs(specs, jobs, path, plan),
                                                dependencies, fleet, deadline, devin_cap, args=args,
                                                native_rows=native_rows, native_admission_hold=native_admission_hold,
                                                refresh_dispatcher=lambda model: dispatcher_capacity(
                                                    specs, jobs, args, fleet, sup_helper, model=model))
            if advanced and eff_limit is not None and time.monotonic() + 2 * CALL_SEC <= deadline:
                state["budgetYielded"] = submit(path, state, jobs, effective_specs(specs, jobs, path, plan),
                                                dependencies, fleet, deadline, handoff_ref, admission_limit=eff_limit,
                                                fair_share_gate=fair_share_gate)
        review = state.get("solReview") or {}
        pending_review = review.get("run_id") if review.get("stage") in {
            "SUBMITTING", "ACTIVE", "HOLD_REVIEW_EVIDENCE"} else None
        gaps, review_receipts = (timed_call(state, "reviewReceiptCalls", recheck_review_receipts, jobs, fleet, pending_review)
                                 if ready_for_review(jobs) else ([], {}))
        state["reviewReceiptGaps"] = gaps
        if recovery is not None and time.monotonic() + CALL_SEC < deadline:
            advance_sol_review(path, state, fleet, review_receipts)
        save(path, state)
    return state


def report(path, state):
    import devin_fleet_supervisor_helper as sup_helper

    jobs = state["jobs"]
    stages = {job["stage"] for job in jobs.values()}
    status = sup_helper.resolve_progress_status(state, ready_for_review(jobs), stages)
    detailed = sup_helper.summarize_progress_jobs(jobs)
    sup_file = path.with_name(path.name + ".supervisor") / "state.json"
    sup_state = sup_helper.read_supervisor_state(sup_file) if sup_file.exists() else sup_helper.read_supervisor_state(sup_helper.find_supervisor_state_file(path))
    return {"ok": True, "status": status, "manifest": str(path), "slots": state["slots"],
            "executionOwner": state.get("executionOwner"),
            **({"campaignCommand": state["campaignCommand"]} if state.get("campaignCommand") else {}),
            "plan": state.get("plan"),
            "workspaceRoot": state.get("workspaceRoot"),
            "hostBudget": state.get("hostBudget"),
            "reviewReceiptGaps": state.get("reviewReceiptGaps", []),
            "solReview": state.get("solReview"),
            "devinRecoveryState": state.get("devinRecoveryState"),
            "nativeAdmissionHold": state.get("nativeAdmissionHold"),
            "tickTimingMs": state.get("tickTimingMs"),
            "solFallbackPolicy": state.get("solFallbackPolicy"),
            "circuitBreaker": state.get("circuitBreaker"),
            "lastRestartReconcile": state.get("lastRestartReconcile"),
            "detailedCounts": detailed,
            "supervisor": sup_state,
            "jobs": {name: {key: job[key] for key in
                      ("stage", "run_id", "state", "started", "modelSeen", "verifyTicketId", "resultSha256",
                       "context", "contextStatus", "verdict", "released", "blockerReason", "dependencyHolds", "failureClass",
                       "httpStatus", "retryAfterSec", "cooldownUntilUtc", "nativeRateLimitReview", "nativeDevin",
                       "executor", "solFallback", "sol2Verification", "bindHold")
                      if key in job} for name, job in jobs.items()}}


def handoff_path(root, path):
    base = root / "data/agent-handoff"
    campaign_root = base / "agy-campaigns"
    campaign_wave = (path.is_relative_to(campaign_root) and len(path.relative_to(campaign_root).parts) == 3
                     and path.parent.name == "waves")
    return (is_progress_path(path) and path == path.resolve()
            and (campaign_wave or any(path.is_relative_to(base / folder)
                                      for folder in ("devin-fleet", "codex-autonomy"))))


def handoff_checkpoint(root, path):
    tasks = root / "data/agent-handoff/codex-autonomy"
    if not path.is_relative_to(tasks):
        return None
    from checkpoint_doctor import read_contract
    checkpoint = path.parent / "state.md"
    if path.parent.parent != tasks or checkpoint != checkpoint.resolve():
        raise ValueError("codex-handoff-checkpoint-scope")
    doc = read_contract(checkpoint)
    if doc["taskId"] != path.parent.name:
        raise ValueError("codex-handoff-checkpoint-task-mismatch")
    return doc


def handoff_is_active(root, path, ref):
    if ref is None:
        return True
    doc = handoff_checkpoint(root, path)
    return doc is not None and doc["instructionRef"] == ref and doc["taskStatus"] == "active"


def handoff_plan(root, path, *, allowed_owners=("codex",)):
    if not handoff_path(root, path) or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("codex-handoff-manifest-scope")
    state = json.loads(path.read_bytes())
    if not isinstance(state, dict):
        raise ValueError("codex-handoff-manifest-invalid")
    plan = Path(state.get("plan") or "")
    if (state.get("schema") != SCHEMA or state.get("executionOwner") not in allowed_owners
            or not plan.is_absolute() or plan != plan.resolve() or plan.parent != path.parent
            or not plan.name.endswith(".plan.json") or not plan.is_file()):
        raise ValueError("codex-handoff-plan-unbound")
    doc = handoff_checkpoint(root, path)
    if doc is not None and state.get("instructionRef") not in (None, doc["instructionRef"]):
        raise ValueError("codex-handoff-checkpoint-instruction-mismatch")
    return plan


def start_handoff(root, path):
    """Start the existing fleet command outside the Antigravity model turn."""
    plan = handoff_plan(root, path, allowed_owners=("codex", "agy"))
    campaign_command.check_supervisor_owner(root, plan, path)
    supervisor = coord.Store(path.with_name(path.name + ".supervisor"))
    if supervisor.dir != supervisor.dir.resolve():
        raise ValueError("codex-handoff-supervisor-scope")
    try:
        with supervisor.mutex(blocking=False):
            pass
    except coord.CoordError as exc:
        if str(exc) == "state-lock-busy":
            return "supervisor-active"
        raise
    argv = [sys.executable, "-B", str(root / "scripts/devin_fleet_orchestrate.py"), "advance",
            "--take-handoff", "--plan", str(plan), "--manifest", str(path),
            "--watch-sec", "28800", "--interval", "60", "--max-interval", "120", "--auto-finalize"]
    doc = handoff_checkpoint(root, path)
    if doc is not None:
        if doc["taskStatus"] != "active":
            raise ValueError("codex-handoff-checkpoint-inactive")
        argv += ["--handoff-ref", doc["instructionRef"]]
    if os.name == "nt":
        # Use the same Windows launcher as the existing Antigravity fleet path.
        from agy_fanout import spawn_outside_job
        background = Path(sys.executable).with_name("pythonw.exe")
        if background.is_file():
            argv[0] = str(background)
        pid, _ = spawn_outside_job(subprocess.list2cmdline(argv), root)
        if not pid:
            raise OSError("codex-handoff-process-unavailable")
    else:
        subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    return "supervisor-requested"


def take_handoff(path, args, fleet):
    if (args.agy_intake or args.handoff_only or args.store or args.slots is not None
            or args.instruction_ref or args.sol_review
            or handoff_plan(fleet.REPO_ROOT, path, allowed_owners=("codex", "agy")) != Path(args.plan).resolve()):
        raise ValueError("codex-handoff-settings-mismatch")
    campaign_command.check_supervisor_owner(fleet.REPO_ROOT, Path(args.plan).resolve(), path)
    doc = handoff_checkpoint(fleet.REPO_ROOT, path)
    if (args.handoff_ref != (doc["instructionRef"] if doc else None)
            or not handoff_is_active(fleet.REPO_ROOT, path, args.handoff_ref)):
        raise ValueError("codex-handoff-checkpoint-inactive")
    supervisor = coord.Store(path.with_name(path.name + ".supervisor"))
    if supervisor.dir != supervisor.dir.resolve():
        raise ValueError("codex-handoff-supervisor-scope")
    with supervisor.mutex(blocking=False):
        import devin_fleet_supervisor_helper as sup_helper
        observed = coord.utc_now().isoformat()
        save(supervisor.state_path, {"status": "RUNNING", "manifest": str(path), "pid": os.getpid(),
                                     "observedAt": observed, "lastHeartbeatUtc": observed})
        args.take_handoff = False
        total_watch = max(0, int(args.watch_sec or 0))
        overall_deadline = time.monotonic() + total_watch
        args.watch_sec = 0
        max_cycles = 240 if total_watch else 1
        max_iv = max(int(getattr(args, "interval", 60) or 60), int(getattr(args, "max_interval", 120) or 120))
        prev_sig, idle_streak, last_prog = None, 0, sup_helper.utc_now_iso()
        code, result = 0, {"status": "HOLD"}
        for cycle in range(1, max_cycles + 1):
            try:
                code, result = advance(args, fleet)
                jobs = result.get("jobs") or {}
                detailed = result.get("detailedCounts") or sup_helper.summarize_progress_jobs(jobs)
                fs_wait = bool(
                    sup_helper.fair_share_enabled()
                    and sup_helper.fair_share_mode() == "C"
                    and int(((result.get("devinRecoveryState") or {}).get("effectiveModelCap")) or 0) > 0
                )
                iv, prev_sig, idle_streak, reason = sup_helper.compute_dynamic_interval(
                    detailed, jobs, str(result.get("status") or ""), prev_sig, idle_streak,
                    min_sec=max(2, int(args.interval or 60)), max_sec=max(int(args.interval or 60), max_iv),
                    fair_share_waiting=fs_wait, jitter_key=path.name,
                )
                if idle_streak == 0:
                    last_prog = sup_helper.utc_now_iso()
                if not code and result.get("status") == "READY_FOR_REVIEW" and getattr(args, "auto_finalize", False):
                    fin_code, fin_out = sup_helper.finalize_progress_manifest(
                        path, rollup=bool(getattr(args, "rollup", False)), repo_root=fleet.REPO_ROOT, orch_mod=fleet,
                    )
                    result["finalization"] = fin_out
                    if fin_code:
                        code = fin_code
            except Exception as exc:
                err_text = f"{type(exc).__name__}:{str(exc)[:160]}"
                try:
                    sup_helper.write_supervisor_heartbeat(
                        supervisor.state_path, manifest_path=str(path), status="ERROR",
                        cycle=cycle, interval_sec=max(2, int(args.interval or 60)), counts={},
                        idle_streak=idle_streak, wait_reason="supervisor_exception",
                        next_action="reconcile_supervisor", state_hash=prev_sig or "error",
                        last_progress_utc=last_prog, extra={"lastErrorReason": err_text},
                    )
                except OSError:
                    pass
                raise
            hb_status = "RUNNING" if (not code and result.get("status") == "CONTINUE") else str(result.get("status", "ERROR"))
            hb_extra = None
            if code or hb_status == "ERROR":
                hb_extra = {"lastErrorReason": str(result.get("reason") or f"exit_{code}")[:160]}
            sup_helper.write_supervisor_heartbeat(
                supervisor.state_path, manifest_path=str(path),
                status=hb_status,
                cycle=cycle, interval_sec=iv, counts=detailed, idle_streak=idle_streak,
                wait_reason=reason, next_action="advance_or_verify", state_hash=prev_sig,
                last_progress_utc=last_prog, extra=hb_extra,
            )
            remaining = overall_deadline - time.monotonic()
            if code or result.get("status") != "CONTINUE" or not total_watch or remaining <= 0 or cycle >= max_cycles:
                break
            time.sleep(min(iv, remaining))
        return code, result


def advance(args, fleet):
    path = Path(args.manifest).resolve()
    if not is_progress_path(path) or path == Path(args.plan).resolve():
        return 2, {"ok": False, "reason": "manifest-path-invalid"}
    if not 0 <= args.watch_sec <= 28800 or not 2 <= args.interval <= 120:
        return 2, {"ok": False, "reason": "watch-budget-invalid"}
    agy_intake = getattr(args, "agy_intake", False)
    if (agy_intake and args.watch_sec) or (getattr(args, "handoff_only", False) and not agy_intake):
        return 2, {"ok": False, "reason": "handoff-arguments-invalid"}
    deadline = time.monotonic() + args.watch_sec
    try:
        if getattr(args, "take_handoff", False):
            return take_handoff(path, args, fleet)
        import devin_fleet_supervisor_helper as sup_helper
        prev_sig, idle_streak = None, 0
        min_iv = max(2, int(args.interval or 60))
        max_iv = max(min_iv, min(120, int(getattr(args, "max_interval", None) or (120 if min_iv >= 60 else min_iv * 2))))
        while True:
            current = report(path, tick(path, args, fleet))
            remaining = deadline - time.monotonic()
            if current["status"] != "CONTINUE" or remaining <= 0:
                return 0, current
            jobs = current.get("jobs") or {}
            counts = current.get("detailedCounts") or sup_helper.summarize_progress_jobs(jobs)
            fs_wait = bool(
                sup_helper.fair_share_enabled()
                and sup_helper.fair_share_mode() == "C"
                and int(((current.get("devinRecoveryState") or {}).get("effectiveModelCap")) or 0) > 0
            )
            iv, prev_sig, idle_streak, _ = sup_helper.compute_dynamic_interval(
                counts, jobs, str(current.get("status") or ""), prev_sig, idle_streak,
                min_sec=min_iv, max_sec=max_iv,
                fair_share_waiting=fs_wait, jitter_key=path.name,
            )
            time.sleep(min(iv, remaining))
            if time.monotonic() >= deadline:
                return 0, current
    except (ValueError, OSError, coord.CoordError) as exc:
        reason = exc.args[0] if type(exc) is ValueError else type(exc).__name__
        return 2, {"ok": False, "reason": reason}
