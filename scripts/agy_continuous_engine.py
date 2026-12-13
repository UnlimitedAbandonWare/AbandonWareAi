#!/usr/bin/env python3
"""Antigravity Continuous Multi-Wave Main Orchestrator Engine (`연타형 메인 엔진`).

Implements the 8-stage continuous attack loop under Antigravity's main command:
  ANALYZE_STATE -> DECOMPOSE_TASKS -> SOL_DEEP_ANALYSIS -> DEVIN_PARALLEL_EXEC
  -> INTEGRATE_PATCHES -> INDEPENDENT_VERIFY -> REMEDIATE_OR_CODEX_SUBDEALER -> ADVANCE_NEXT_WAVE

Core capabilities (stdlib-only, Python 3.11 `-B` safe, Windows UTF-8/cp949 safe):
  1. Dynamic priority recalculation (criticality, DAG unblock fan-out, verify feedback, live Codex deferral)
  2. Specialty & live capacity-aware routing (AGY Main + SOL 6.2 x5 + Devin <=20 Free + Codex Sub-Dealer)
  3. Dynamic worker slot rotation & appendable multi-wave expansion without breaking pinned wave planSha256
  4. Predecessor/successor DAG management (after, on_failure, on_finding, executionContracts, repair unblock)
  5. Source-hash-bound partial result preservation & verified check reuse
  6. Strict failure taxonomy (401/403 stop, 429 cooldown/live-PID hold/SOL escalate, local expiry, pollution)
  7. Wave-boundary <=1.6KB compaction card & 40-minute milestone context-drift falsification check
  8. Shared-mutex atomic per-patch preimage snapshot, apply-time postimage CAS, and foreign-safe rollback
  9. Cross-agent duplicate-edit prevention (agent_scope_lease + central_exec_coordinator + live Codex fence)
  10. Verification-driven automatic remediation / Codex Sub-Dealer escalation
  11. Live mid-campaign user directive ingestion without discarding completed waves
  12. Receipt-proven goal-satisfaction termination gate (requires verified work + bound SOL-5 receipt)
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as coord  # noqa: E402
import agy_campaign_command as campaign_command  # noqa: E402
from agy_native_policy import evaluate_native_policy, native_model_excluded  # noqa: E402
from devin_free_model_policy import MANAGED_MODEL_FAMILIES, managed_model_id  # noqa: E402

CAMPAIGN_SCHEMA = "awx.agy-continuous-campaign.v1"
WAVE_CARD_SCHEMA = "awx.agy-wave-compaction-card.v1"
SUBDEALER_BRIEF_SCHEMA = "awx.codex-subdealer-brief.v1"
PATCH_TX_SCHEMA = "awx.agy-patch-transaction.v1"

CAMPAIGN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
DEFAULT_CAMPAIGNS_ROOT = REPO_ROOT / "data" / "agent-handoff" / "agy-campaigns"
MAX_WIRE_BRIEF_BYTES = 1600
DRIFT_MILESTONE_SEC = 2400

# Digit-boundary safe regexes so underscore-joined canonical codes (`provider_http_401`, `provider_http_429`) match
NON_RETRYABLE_4XX_RE = re.compile(
    r"(?<!\d)(?:401|403)(?!\d)|provider_http_(?:401|403)|unauthorized|forbidden|"
    r"auth[_-]?(?:failed|no[_-]retry|hold|denied)|billing[_-]?(?:blocked|hold)|insufficient[_-]?quota",
    re.I,
)
RATE_LIMIT_429_RE = re.compile(
    r"(?<!\d)429(?!\d)|provider_http_429|too many requests|"
    r"rate[_-]?limit(?:ed|_no_replay)?|cooldown[_-]?wait|free_recovery_wait|account_cooldown",
    re.I,
)
LOCAL_EXPIRY_RE = re.compile(r"stale_pending_expired|local_wait_timeout|timeout_after_\d+s|timed?[ _-]?out", re.I)
POLLUTION_RE = re.compile(
    r"hot_loop|identical_error_loop|context_overflow|context_pollution|cache_collapse|prompt[._ ]too[._ ]long",
    re.I,
)
DELIVERY_HOLD_RE = re.compile(r"sol_delivery_unreconciled|delivery_unknown|native_start_unobserved", re.I)
BLOCKED_BILLING_RE = re.compile(r"lightning|ultrafast|--cloud|\bcloud\b|paid", re.I)
SECRET_GUARD_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9]{20,}|\bAIza[0-9A-Za-z_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{16,}",
)
FORBIDDEN_FILE_NAMES = frozenset({".git", ".secrets", "auth.json", "id_rsa", "id_ed25519"})

SOL_FIVE_ROLES: dict[str, dict[str, Any]] = {
    "sol-1": {"slot": 1, "role": "sol-architect", "focus": "main_orchestrator_architecture", "allowEdit": False},
    "sol-2": {"slot": 2, "role": "sol-architect", "focus": "agy_codex_work_pattern_analysis", "allowEdit": False},
    "sol-3": {"slot": 3, "role": "sol-architect", "focus": "execution_rotation_recovery_design", "allowEdit": False},
    "sol-4": {"slot": 4, "role": "sol-architect", "focus": "legacy_coupling_bottleneck_audit", "allowEdit": False},
    "sol-5": {"slot": 5, "role": "sol-verifier", "focus": "counterexample_and_final_acceptance", "allowEdit": False},
}

FINISHED_STAGES = frozenset({"PASS", "SKIPPED", "RESOLVED_BY_CODEX_SUBDEALER"})
VERIFIED_WORK_STAGES = frozenset({"PASS", "RESOLVED_BY_CODEX_SUBDEALER"})


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_epoch(iso_text: Any) -> float | None:
    raw = str(iso_text or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_json(obj: Any) -> str:
    return _sha256_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _is_link_or_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return bool(stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400))


def _validate_safe_repo_target(repo_root: Path, rel_path: str) -> tuple[str, Path]:
    """Canonicalize and verify rel_path is inside repo_root, non-secret, and free of symlink escapes."""
    norm = coord.canon(rel_path)
    parts = Path(norm).parts
    for part in parts:
        low = part.lower()
        if (
            low in FORBIDDEN_FILE_NAMES
            or low.startswith(".env")
            or low.startswith(".secret")
            or low.endswith((".pem", ".key", ".pfx", ".p12"))
        ):
            raise ValueError(f"forbidden-secret-or-protected-path:{norm}")
    root_resolved = repo_root.resolve()
    cur = root_resolved
    for part in parts:
        cur = cur / part
        if cur.exists() and _is_link_or_reparse(cur):
            raise ValueError(f"symlink-or-reparse-forbidden:{norm}")
    resolved = (root_resolved / norm).resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"path-escapes-repo-root:{norm}") from exc
    return norm, resolved


def current_head(repo_root: Path = REPO_ROOT) -> str:
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--verify", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        val = (proc.stdout or "").strip()
        return val if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", val) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def safe_file_sha256(repo_root: Path, rel_path: str) -> str | None:
    try:
        _, cand = _validate_safe_repo_target(repo_root, rel_path)
    except (coord.CoordError, ValueError):
        return None
    if not cand.is_file():
        return None
    try:
        with cand.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()
    except OSError:
        return None


def scoped_hashes(repo_root: Path, paths: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for p in paths:
        norm, _ = _validate_safe_repo_target(repo_root, p)
        out[norm] = safe_file_sha256(repo_root, norm)
    return out


def compute_intent_sha256(goal: str, acceptance: list[str], constraints: list[str] | None = None) -> str:
    return _sha256_json({
        "goal": str(goal or "").strip(),
        "acceptance": [str(x).strip() for x in (acceptance or []) if str(x).strip()],
        "constraints": [str(x).strip() for x in (constraints or []) if str(x).strip()],
    })


class CampaignStore:
    """Crash-safe persistent state store for an Antigravity Continuous Campaign."""

    def __init__(self, campaign_id: str, *, campaigns_root: Path = DEFAULT_CAMPAIGNS_ROOT) -> None:
        cid = str(campaign_id or "").strip()
        if not CAMPAIGN_ID_RE.fullmatch(cid):
            raise ValueError("invalid-campaign-id")
        root_resolved = Path(campaigns_root).resolve()
        cdir = (root_resolved / cid).resolve()
        try:
            cdir.relative_to(root_resolved)
        except ValueError as exc:
            raise ValueError("campaign-path-escapes-root") from exc
        self.campaign_id = cid
        self.campaigns_root = root_resolved
        self.dir = cdir
        self.state_path = self.dir / "campaign.json"
        self.lock_store = coord.Store(self.dir / ".lock")

    def exists(self) -> bool:
        return self.state_path.is_file()

    def load(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            raise FileNotFoundError(f"campaign_not_found:{self.campaign_id}")
        doc = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict) or doc.get("schema") != CAMPAIGN_SCHEMA:
            raise ValueError("campaign-schema-mismatch")
        return doc

    def save(self, doc: dict[str, Any]) -> dict[str, Any]:
        doc["updatedAtUtc"] = utc_now_iso()
        _atomic_write_json(self.state_path, doc)
        return doc


def init_campaign(
    store: CampaignStore,
    *,
    goal: str,
    acceptance: list[str],
    initial_tasks: list[dict[str, Any]] | None = None,
    constraints: list[str] | None = None,
    repo_root: Path = REPO_ROOT,
    selected_model: str | None = None,
    observed_model: str | None = None,
    usage_observation: dict[str, Any] | None = None,
    sol_campaign_override: bool = False,
) -> dict[str, Any]:
    now = utc_now_iso()
    head = current_head(repo_root)
    eff_constraints = list(constraints or [
        "no_git_commit_push_reset",
        "no_secret_reads",
        "swe_2_1_max_free_only_no_lightning_no_cloud_no_paid",
        "no_401_403_429_retry",
        "preserve_live_codex_sessions_and_18180",
    ])
    intent_hash = compute_intent_sha256(goal, acceptance, eff_constraints)
    doc: dict[str, Any] = {
        "schema": CAMPAIGN_SCHEMA,
        "campaignId": store.campaign_id,
        "executionOwner": "agy",
        "subDealer": "codex",
        "status": "ACTIVE",
        "cycleStage": "ANALYZE_STATE",
        "goal": goal.strip(),
        "acceptance": [str(a).strip() for a in acceptance if str(a).strip()],
        "constraints": eff_constraints,
        "intentSha256": intent_hash,
        "directiveRevision": 1,
        "directiveHistory": [{"revision": 1, "action": "INIT", "goal": goal.strip(), "atUtc": now}],
        "baseCommit": head,
        "startedAtUtc": now,
        "lastMilestoneAtUtc": now,
        "updatedAtUtc": now,
        "solRoles": {
            k: {
                **v,
                "status": "READY",
                "sessionDir": "",
                "threadId": "",
                "artifactPath": "",
                "artifactSha256": "",
                "intentSha256": "",
                "directiveRevision": 0,
                "baseCommit": "",
            }
            for k, v in SOL_FIVE_ROLES.items()
        },
        "waves": [],
        "tasks": {},
        "leaseInventoryComplete": True,
        "protectedCodexPaths": {},
        "absorbedCodexDeltas": [],
        "baselineHashes": {},
        "verifiedReceipts": {},
        "patchTransactions": {},
        "compactionCards": [],
        "nativePolicyContext": {
            "selectedModel": selected_model,
            "observedModel": observed_model,
            "usageObservation": usage_observation,
            "solCampaignOverride": bool(sol_campaign_override),
        },
    }
    with store.lock_store.mutex():
        if store.exists():
            raise ValueError("campaign-already-exists")
        store.save(doc)
    if initial_tasks:
        return append_followup_wave(
            store, "wave-1", initial_tasks, reason="initial_decomposition", repo_root=repo_root,
            selected_model=selected_model, observed_model=observed_model,
            usage_observation=usage_observation, sol_campaign_override=sol_campaign_override,
        )
    return doc


def _normalize_task_entry(raw: dict[str, Any], wave_id: str, repo_root: Path) -> dict[str, Any]:
    tid = str(raw.get("worker") or raw.get("id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", tid):
        raise ValueError(f"invalid-task-id:{tid}")
    access = str(raw.get("access") or ("edit" if raw.get("allowed_paths") else "read-only")).strip().lower()
    if access not in {"read-only", "edit"}:
        raise ValueError(f"invalid-access:{access}")
    paths = [_validate_safe_repo_target(repo_root, p)[0] for p in (raw.get("allowed_paths") or [])]
    if access == "read-only" and paths:
        raise ValueError(f"read-only-task-cannot-declare-edit-paths:{tid}")
    raw_val = raw.get("model")
    if raw_val is not None and not isinstance(raw_val, str):
        raise ValueError(f"invalid-model-type:{type(raw_val).__name__}")
    raw_model = str(raw_val or "").strip()
    if raw_model and native_model_excluded(raw_model, f"agy:{raw_model}"):
        raise ValueError(f"blocked-neon-model:{raw_model}")
    model = raw_model or managed_model_id()
    if BLOCKED_BILLING_RE.search(model):
        raise ValueError(f"blocked-paid-or-ultrafast-model:{model}")
    # Keep gpt-6.2-sol as default; allow explicit gpt-6.1-sol per 2026-12-07 user directive without silent substitution.
    if model not in MANAGED_MODEL_FAMILIES and model not in {"gpt-6.2-sol", "gpt-6.1-sol", "agy-native", "codex-subdealer", "auto"}:
        raise ValueError(f"unsupported-explicit-model:{model}")
    raw_dealer = str(raw.get("dealer") or "").strip()
    if raw_dealer and native_model_excluded(raw_dealer, f"agy:{raw_dealer}"):
        raise ValueError(f"blocked-neon-dealer:{raw_dealer}")
    after = [str(x).strip() for x in (raw.get("after") or raw.get("dependsOn") or []) if str(x).strip()]
    on_failure = [str(x).strip() for x in (raw.get("on_failure") or []) if str(x).strip()]
    finding = raw.get("on_finding")
    if finding is not None:
        if not isinstance(finding, dict) or not str(finding.get("from") or "").strip() or not str(finding.get("code") or "").strip():
            raise ValueError(f"invalid-on-finding:{tid}")
        finding = {"from": str(finding["from"]).strip(), "code": str(finding["code"]).strip()}
    contracts = [str(x).strip() for x in (raw.get("executionContracts") or []) if str(x).strip()]
    acc = [str(x).strip() for x in (raw.get("acceptance") or []) if str(x).strip()]
    if not acc:
        raise ValueError(f"task-missing-acceptance:{tid}")
    trace_hint = None
    if access == "read-only":
        try:
            from scripts.orch import trace_reuse_index as _tri
            hint = _tri.lookup_reusable_trace({
                "goal": str(raw.get("goal") or "").strip(),
                "context": str(raw.get("context") or "").strip(),
                "acceptance": acc,
                "allowed_paths": paths,
                "access": access,
            }, repo_root=repo_root)
            if isinstance(hint, dict) and hint.get("classification") not in (None, "UNCONFIRMED"):
                trace_hint = {k: hint.get(k) for k in ("classification", "reason", "runId", "priorRunId") if hint.get(k) is not None}
        except Exception:
            trace_hint = None
    entry = {
        "id": tid,
        "worker": tid,
        "waveId": wave_id,
        "title": str(raw.get("title") or tid)[:120],
        "goal": str(raw.get("goal") or "").strip(),
        "context": str(raw.get("context") or "").strip(),
        "access": access,
        "allowed_paths": paths,
        "feature": str(raw.get("feature") or "").strip(),
        "basePriority": max(0, min(9, int(raw.get("priority") if raw.get("priority") is not None else 2))),
        "dynamicScore": 0.0,
        "difficulty": str(raw.get("difficulty") or ("high" if len(paths) >= 2 else "medium")).strip().lower(),
        "after": after,
        "on_failure": on_failure,
        "on_finding": finding,
        "executionContracts": contracts,
        "acceptance": acc,
        "completedChecks": [],
        "remainingAcceptance": list(acc),
        "stage": "READY",
        "assignedDealer": str(raw.get("dealer") or "").strip() or "auto",
        "explicitModel": bool(raw_model),
        "model": model,
        "run_id": raw.get("existing_run_id"),
        "repeatedFailures": 0,
        "retryHistory": [],
        "preimageSha256": scoped_hashes(repo_root, paths) if paths else {},
        "postimageSha256": {},
        "createdAtUtc": utc_now_iso(),
    }
    if trace_hint is not None:
        entry["traceReuseHint"] = trace_hint
    return entry


def _dependency_parents(task: dict[str, Any]) -> list[str]:
    parents = list(task.get("after") or []) + list(task.get("on_failure") or [])
    finding = task.get("on_finding")
    if isinstance(finding, dict) and finding.get("from"):
        parents.append(str(finding["from"]))
    return parents


def _is_effectively_satisfied(tid: str, tasks: dict[str, dict[str, Any]]) -> bool:
    """True when task finished directly OR failed and has an accepted on_failure repair."""
    target = tasks.get(tid)
    if not isinstance(target, dict):
        return False
    if target.get("stage") in FINISHED_STAGES:
        return True
    if target.get("stage") == "FAIL":
        return any(
            rt.get("stage") in VERIFIED_WORK_STAGES
            for rt in tasks.values()
            if tid in (rt.get("on_failure") or [])
        )
    return False


def _downstream_fanout(tasks: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Validate full dependency graph (`after`, `on_failure`, `on_finding`) is cycle-free and compute fan-out."""
    children: dict[str, set[str]] = {k: set() for k in tasks}
    for tid, t in tasks.items():
        for parent in _dependency_parents(t):
            if parent not in tasks:
                raise ValueError(f"unknown-dependency:{tid}->{parent}")
            if parent == tid:
                raise ValueError(f"cyclic-dependency:{tid}->{tid}")
            children[parent].add(tid)
    memo: dict[str, set[str]] = {}

    def reach(node: str, visiting: set[str]) -> set[str]:
        if node in memo:
            return memo[node]
        acc: set[str] = set()
        for ch in children.get(node, set()):
            if ch in visiting:
                raise ValueError(f"cyclic-dependency:{node}->{ch}")
            acc.add(ch)
            acc |= reach(ch, visiting | {ch})
        memo[node] = acc
        return acc

    return {k: len(reach(k, {k})) for k in tasks}


def evaluate_dag_readiness(doc: dict[str, Any]) -> dict[str, str]:
    """Update DAG stages (READY / DEPENDENCY_HOLD / SKIPPED) across all campaign tasks."""
    tasks = doc.get("tasks") or {}
    _downstream_fanout(tasks)
    protected = doc.get("protectedCodexPaths") or {}
    transitions: dict[str, str] = {}

    for tid, task in tasks.items():
        if task["stage"] in FINISHED_STAGES or task["stage"] in {"ACTIVE", "VERIFYING", "ACCESS_HOLD", "FAIL"}:
            continue
        after = task.get("after") or []
        on_fail = task.get("on_failure") or []
        finding = task.get("on_finding")

        if on_fail:
            if all(_is_effectively_satisfied(r, tasks) for r in on_fail):
                task["stage"] = "SKIPPED"
                transitions[tid] = "SKIPPED"
                continue
            if not any(tasks.get(r, {}).get("stage") == "FAIL" for r in on_fail):
                task["stage"] = "DEPENDENCY_HOLD"
                transitions[tid] = "DEPENDENCY_HOLD"
                continue

        failed_unrepaired_after = [
            r for r in after
            if tasks.get(r, {}).get("stage") == "FAIL" and not _is_effectively_satisfied(r, tasks)
        ]
        unmet_after = [r for r in after if not _is_effectively_satisfied(r, tasks)]
        if failed_unrepaired_after:
            task["stage"] = "DEPENDENCY_HOLD"
            task["blockerReason"] = f"upstream_failed:{','.join(failed_unrepaired_after)}"
            transitions[tid] = "DEPENDENCY_HOLD"
            continue
        if unmet_after:
            task["stage"] = "DEPENDENCY_HOLD"
            task["blockerReason"] = f"waiting_on:{','.join(unmet_after)}"
            transitions[tid] = "DEPENDENCY_HOLD"
            continue

        if isinstance(finding, dict) and finding.get("from") and finding.get("code"):
            parent_id = finding["from"]
            parent = tasks.get(parent_id, {})
            if not _is_effectively_satisfied(parent_id, tasks):
                task["stage"] = "DEPENDENCY_HOLD"
                transitions[tid] = "DEPENDENCY_HOLD"
                continue
            codes = list(parent.get("findingCodes") or [])
            for rt in tasks.values():
                if parent_id in (rt.get("on_failure") or []) and rt.get("stage") in VERIFIED_WORK_STAGES:
                    codes.extend(rt.get("findingCodes") or [])
            if finding["code"] not in codes:
                task["stage"] = "SKIPPED"
                transitions[tid] = "SKIPPED"
                continue

        # Hold ALL edit tasks when lease inventory was incomplete / timed out
        if task["access"] == "edit" and doc.get("leaseInventoryComplete") is False:
            task["stage"] = "DEFERRED_INCOMPLETE_LEASE_INVENTORY"
            task["blockerReason"] = "lease_inventory_incomplete"
            transitions[tid] = "DEFERRED_INCOMPLETE_LEASE_INVENTORY"
            continue

        # Check live Codex / foreign lease fence
        if task["access"] == "edit" and any(
            coord.overlap(p, cp) for p in task["allowed_paths"] for cp in protected
        ):
            task["stage"] = "DEFERRED_LIVE_CODEX"
            task["blockerReason"] = "protected_live_codex_session"
            transitions[tid] = "DEFERRED_LIVE_CODEX"
            continue

        # Check concurrent active writer overlap inside campaign
        active_writers = [
            other for oid, other in tasks.items()
            if oid != tid and other.get("access") == "edit" and other.get("stage") in {"ACTIVE", "VERIFYING"}
        ]
        if task["access"] == "edit" and any(
            coord.overlap(p, op)
            for p in task["allowed_paths"]
            for other in active_writers
            for op in (other.get("allowed_paths") or [])
        ):
            task["stage"] = "CLAIM_WAIT"
            task["blockerReason"] = "concurrent_wave_writer_overlap"
            transitions[tid] = "CLAIM_WAIT"
            continue

        task.pop("blockerReason", None)
        task["stage"] = "READY"
        transitions[tid] = "READY"
    return transitions


def reprioritize_tasks(doc: dict[str, Any], *, now_epoch: float | None = None) -> list[dict[str, Any]]:
    """Dynamically score and rank READY tasks by criticality, unblock fan-out, repair urgency, and age."""
    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    evaluate_dag_readiness(doc)
    tasks = doc.get("tasks") or {}
    fanout = _downstream_fanout(tasks)
    ready_rows: list[dict[str, Any]] = []

    for tid, task in tasks.items():
        unblock = fanout.get(tid, 0)
        task["downstreamUnblockCount"] = unblock
        if task["stage"] != "READY":
            continue
        created_ts = _parse_epoch(task.get("createdAtUtc")) or now_ts
        age_min = max(0.0, (now_ts - created_ts) / 60.0)
        is_repair = bool(task.get("on_failure")) or task.get("isVerificationRepair") is True
        score = (
            (9 - int(task.get("basePriority", 2))) * 100.0
            + unblock * 25.0
            + (75.0 if is_repair else 0.0)
            + min(45.0, age_min * 0.5)
        )
        task["dynamicScore"] = round(score, 2)
        ready_rows.append(task)

    ready_rows.sort(key=lambda r: (-r["dynamicScore"], r["basePriority"], r["id"]))
    return ready_rows


def _fence_non_runnable_task_stage(task: dict[str, Any], campaign_doc: dict[str, Any] | None) -> dict[str, str] | None:
    handoff = (campaign_doc or {}).get("commandHandoff") or {}
    if handoff.get("status") == "AWAITING_ACK":
        return {"dealer": "hold", "action": "HOLD_HANDOFF_AWAITING_ACK", "reason": "campaign_handoff_awaiting_ack_freeze"}
    stage = str(task.get("stage") or "READY").upper()
    if stage in FINISHED_STAGES:
        owner = str(task.get("resolvedBy") or task.get("assignedDealer") or "terminal")
        return {"dealer": owner, "action": "KEEP_TERMINAL", "reason": f"task_already_terminal_{stage.lower()}"}
    if stage in {"ACTIVE", "VERIFYING"} or bool(task.get("run_id")):
        raw_owner = str(task.get("assignedDealer") or "").strip()
        owner = raw_owner if raw_owner and raw_owner != "auto" else "devin"
        return {"dealer": owner, "action": "KEEP_IN_FLIGHT", "reason": f"preserve_existing_owner_{stage.lower()}"}
    if stage == "DEPENDENCY_HOLD":
        return {"dealer": "defer", "action": "DEFER_DEPENDENCIES", "reason": str(task.get("blockerReason") or "awaiting_predecessor_dag")}
    if stage in {"DEFERRED_LIVE_CODEX", "CLAIM_WAIT", "DEFERRED_INCOMPLETE_LEASE_INVENTORY"}:
        return {"dealer": "defer", "action": "DEFER_CONFLICT_OR_LEASE", "reason": str(task.get("blockerReason") or stage.lower())}
    if stage == "ACCESS_HOLD":
        return {"dealer": "hold", "action": "RECONCILE_OR_NO_RETRY_HOLD", "reason": str(task.get("blockerReason") or "access_hold_no_blind_retry")}
    return None


def route_agent_specialty(
    task: dict[str, Any],
    *,
    devin_effective_slots: int = 5,
    free_policy_ok: bool = True,
    fixed_core_paths: set[str] | None = None,
    native_policy: dict[str, Any] | None = None,
    campaign_doc: dict[str, Any] | None = None,
    sol_available_slots: int = 1,
) -> dict[str, str]:
    """Select optimal dealer across all 7 dynamic factors while enforcing stage, handoff, quota, and Neon fences."""
    fenced = _fence_non_runnable_task_stage(task, campaign_doc)
    if fenced is not None:
        return fenced
    cur_owner = str((campaign_doc or {}).get("executionOwner") or "agy")
    if cur_owner not in ("agy", "codex"):
        cur_owner = "agy"
    pol = native_policy or evaluate_native_policy(current_commander=cur_owner)
    codex_lead = pol.get("recommendedCommander") == "codex"
    hydrogen_mode = pol.get("operatingProfile") == "HYDROGEN_SUBDEALER"
    agy_allowed = (not codex_lead) or (hydrogen_mode and bool(pol.get("hydrogenAllowed")))

    paths = task.get("allowed_paths") or []
    rep_fail = int(task.get("repeatedFailures") or 0)
    diff = str(task.get("difficulty") or "").strip().lower()
    critical = int(task.get("basePriority", 2)) == 0 or int(task.get("downstreamUnblockCount") or 0) >= 2
    explicit = str(task.get("assignedDealer") or "auto").strip().lower()
    neon_overridden = False
    if explicit and native_model_excluded(explicit, f"agy:{explicit}"):
        explicit = "auto"
        neon_overridden = True
    if explicit not in {"", "auto"}:
        if explicit == "devin" and (not free_policy_ok or devin_effective_slots <= 0):
            fb = "sol-3" if (critical and sol_available_slots > 0) else ("codex" if (codex_lead or not agy_allowed) else "agy")
            return {"dealer": fb, "action": "DISPATCH", "reason": f"explicit_devin_overridden_admission_closed_{fb}"}
        if explicit == "agy" and not agy_allowed:
            return {"dealer": "codex", "action": "DISPATCH", "reason": "agy_paused_shared_gemini_exhausted_or_unavailable"}
        if explicit == "agy" and hydrogen_mode and (len(paths) > 2 or diff == "high" or rep_fail > 0):
            fb = "devin" if (free_policy_ok and devin_effective_slots > 0) else ("sol-3" if sol_available_slots > 0 else "codex")
            return {"dealer": fb, "action": "DISPATCH", "reason": f"hydrogen_soft_budget_offload_{fb}"}
        return {"dealer": explicit, "action": "DISPATCH", "reason": "explicit_assignment"}

    goal_lower = f"{task.get('title', '')} {task.get('goal', '')}".lower()
    fcore = {coord.canon(p) for p in (fixed_core_paths or set())}
    prefix = "neon_excluded_" if neon_overridden else ""
    if "counterexample" in goal_lower or "final_acceptance" in goal_lower or task.get("independentAcceptance") is True:
        return {"dealer": "sol-5", "action": "DISPATCH", "reason": prefix + "independent_counterexample_and_acceptance"}
    if rep_fail >= 2 and 1 <= len(paths) <= 3:
        return {"dealer": "codex", "action": "DISPATCH", "reason": prefix + "localized_repeated_failure_codex_subdealer"}
    if any(p in fcore for p in paths):
        if codex_lead:
            return {"dealer": "codex", "action": "DISPATCH", "reason": prefix + "fixed_core_codex_commander_integration"}
        return {"dealer": "agy", "action": "DISPATCH", "reason": prefix + "fixed_core_main_orchestrator_integration"}
    if task.get("access") == "read-only" and any(k in goal_lower for k in ("architecture", "아키텍처", "병목", "반례")):
        return {"dealer": "sol-1", "action": "DISPATCH", "reason": prefix + "deep_architecture_sol62"}
    if free_policy_ok and devin_effective_slots > 0:
        return {"dealer": "devin", "action": "DISPATCH", "reason": prefix + "parallel_disjoint_swe21_free_slice"}
    if critical or (codex_lead and sol_available_slots > 0 and (len(paths) > 2 or diff == "high" or rep_fail > 0)):
        return {"dealer": "sol-3", "action": "DISPATCH", "reason": prefix + "devin_saturated_critical_sol62_takeover"}
    if hydrogen_mode and agy_allowed and len(paths) <= 2 and rep_fail == 0:
        return {"dealer": "agy", "action": "DISPATCH", "reason": prefix + "hydrogen_selective_bounded_subdealer"}
    if codex_lead or not agy_allowed:
        return {"dealer": "codex", "action": "DISPATCH", "reason": prefix + "codex_commander_direct_execution"}
    return {"dealer": "agy", "action": "DISPATCH", "reason": prefix + "main_orchestrator_direct_execution"}


def evaluate_dynamic_orchestration_policy(
    doc: dict[str, Any],
    *,
    usage_observation: dict[str, Any] | None = None,
    selected_model: str | None = None,
    observed_model: str | None = None,
    safe_boundary: bool = False,
    devin_effective_slots: int = 20,
    free_policy_ok: bool = True,
    sol_campaign_override: bool = False,
    fixed_core_paths: set[str] | None = None,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Connect all 7 orchestration factors to compute active role policy, SOL/Devin budget, and task routing."""
    cur_owner = str(doc.get("executionOwner") or "agy")
    has_open_patch = any(row.get("status") == "OPEN" for row in (doc.get("patchTransactions") or {}).values())
    policy = evaluate_native_policy(
        usage_observation,
        current_commander=cur_owner if cur_owner in ("agy", "codex") else "agy",
        safe_boundary=bool(safe_boundary and not has_open_patch),
        selected_model=selected_model,
        observed_model=observed_model,
    )
    sol_total = 5 if sol_campaign_override else 2
    sol_workers = max(1, sol_total - 1)
    ready_ranked = reprioritize_tasks(doc, now_epoch=now_epoch)
    decisions: dict[str, dict[str, str]] = {}
    for tid, task in (doc.get("tasks") or {}).items():
        decisions[tid] = route_agent_specialty(
            task,
            devin_effective_slots=max(0, min(20, int(devin_effective_slots))),
            free_policy_ok=free_policy_ok,
            fixed_core_paths=fixed_core_paths,
            native_policy=policy,
            campaign_doc=doc,
            sol_available_slots=sol_workers,
        )
    handoff_status = campaign_command.command_status(doc)
    return {
        "campaignId": doc.get("campaignId"),
        "executionOwner": cur_owner,
        "recommendedCommander": policy["recommendedCommander"],
        "handoffNeeded": cur_owner != policy["recommendedCommander"] and handoff_status is None,
        "commandHandoff": handoff_status,
        "nativePolicy": policy,
        "resourceBudget": {
            "sol62Total": sol_total,
            "sol62Workers": sol_workers,
            "sol62ReservedVerifier": 1,
            "devinEffectiveSlots": max(0, min(20, int(devin_effective_slots))),
            "agySoftBudgetRatio": policy["agySoftBudgetRatio"],
        },
        "readyQueueOrder": [r["id"] for r in ready_ranked],
        "taskDecisions": decisions,
    }


def _build_wave_plan_task(n: dict[str, Any], wave_ids: set[str], all_tasks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    in_wave_after = [dep for dep in n["after"] if dep in wave_ids]
    cross_wave_after = [dep for dep in n["after"] if dep not in wave_ids]
    in_wave_fail = [dep for dep in n["on_failure"] if dep in wave_ids]
    cross_wave_fail = [dep for dep in n["on_failure"] if dep not in wave_ids]
    cross_unmet: list[str] = [dep for dep in cross_wave_after if not _is_effectively_satisfied(dep, all_tasks)]
    for dep in cross_wave_fail:
        if all_tasks.get(dep, {}).get("stage") != "FAIL" and dep not in cross_unmet:
            cross_unmet.append(dep)
    finding = n.get("on_finding")
    emit_raw_finding = False
    if isinstance(finding, dict) and finding.get("from") and finding.get("code"):
        f_from = str(finding["from"])
        f_code = str(finding["code"])
        if (
            f_from in wave_ids
            and n["access"] == "read-only"
            and not n["allowed_paths"]
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", f_from)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", f_code)
        ):
            emit_raw_finding = True
        elif f_from not in wave_ids:
            parent_codes = list(all_tasks.get(f_from, {}).get("findingCodes") or [])
            if not _is_effectively_satisfied(f_from, all_tasks) or f_code not in parent_codes:
                if f_from not in cross_unmet:
                    cross_unmet.append(f_from)
    row: dict[str, Any] = {
        "worker": n["worker"],
        "priority": n["basePriority"],
        "access": n["access"],
        "allowed_paths": n["allowed_paths"],
        "after": in_wave_after,
        "goal": n["goal"],
        "context": n["context"] or "COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용",
        "acceptance": n["acceptance"],
        "model": n["model"],
    }
    if n.get("run_id"):
        row["existing_run_id"] = str(n["run_id"])
    if cross_wave_after:
        row["crossWaveAfter"] = cross_wave_after
    if cross_unmet:
        row["crossWaveUnsatisfied"] = cross_unmet
    if in_wave_fail:
        row["on_failure"] = in_wave_fail
    if cross_wave_fail:
        row["crossWaveOnFailure"] = cross_wave_fail
    if finding:
        if emit_raw_finding:
            row["on_finding"] = dict(finding)
        else:
            row["campaignFindingGate"] = dict(finding)
    if n.get("executionContracts"):
        row["executionContracts"] = list(n["executionContracts"])
    if n.get("routedDealer"):
        row["routedDealer"] = n["routedDealer"]
        row["routeAction"] = n.get("routeAction", "DISPATCH")
        row["routeReason"] = n.get("routeReason", "")
    return row


def append_followup_wave(
    store: CampaignStore,
    wave_id: str,
    new_tasks: list[dict[str, Any]],
    *,
    reason: str = "continuous_followup",
    commander: str = "agy",
    repo_root: Path = REPO_ROOT,
    selected_model: str | None = None,
    observed_model: str | None = None,
    usage_observation: dict[str, Any] | None = None,
    devin_effective_slots: int = 20,
    free_policy_ok: bool = True,
    sol_campaign_override: bool | None = None,
) -> dict[str, Any]:
    """Append a new wave of tasks without mutating prior wave manifests or breaking pinned planSha256."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", str(wave_id or "")):
        raise ValueError("invalid-wave-id")
    if not new_tasks or len(new_tasks) > 20:
        raise ValueError("wave-task-count-out-of-range")

    with store.lock_store.mutex():
        doc = store.load()
        if blocked := campaign_command.campaign_submission_block(doc, commander):
            raise ValueError(blocked)
        if any(w.get("waveId") == wave_id for w in doc["waves"]):
            raise ValueError(f"duplicate-wave-id:{wave_id}")
        existing_tasks = doc["tasks"]
        normalized: list[dict[str, Any]] = []
        seen_new: set[str] = set()
        for raw in new_tasks:
            norm = _normalize_task_entry(raw, wave_id, repo_root)
            if norm["id"] in existing_tasks or norm["id"] in seen_new:
                raise ValueError(f"duplicate-task-id-across-waves:{norm['id']}")
            seen_new.add(norm["id"])
            normalized.append(norm)

        # Validate complete dependency graph & intra-wave concurrent edit disjointness
        candidate_map = {**existing_tasks, **{n["id"]: n for n in normalized}}
        _downstream_fanout(candidate_map)
        wave_editors = [n for n in normalized if n["access"] == "edit"]
        for i, a in enumerate(wave_editors):
            for b in wave_editors[i + 1:]:
                ordered = (
                    a["id"] in (b.get("after") or [])
                    or b["id"] in (a.get("after") or [])
                    or a["id"] in (b.get("on_failure") or [])
                    or b["id"] in (a.get("on_failure") or [])
                )
                if not ordered and any(coord.overlap(pa, pb) for pa in a["allowed_paths"] for pb in b["allowed_paths"]):
                    raise ValueError(f"concurrent-wave-edit-overlap:{a['id']}:{b['id']}")

        for n in normalized:
            existing_tasks[n["id"]] = n
            for p, h in (n.get("preimageSha256") or {}).items():
                doc["baselineHashes"].setdefault(p, h)

        reprioritize_tasks(doc)
        ctx = dict(doc.get("nativePolicyContext") or {})
        if selected_model is not None:
            ctx["selectedModel"] = selected_model
        if observed_model is not None:
            ctx["observedModel"] = observed_model
        if usage_observation is not None:
            ctx["usageObservation"] = usage_observation
        if sol_campaign_override is not None:
            ctx["solCampaignOverride"] = bool(sol_campaign_override)
        doc["nativePolicyContext"] = ctx
        dyn_pol = evaluate_dynamic_orchestration_policy(
            doc,
            usage_observation=ctx.get("usageObservation"),
            selected_model=ctx.get("selectedModel"),
            observed_model=ctx.get("observedModel"),
            devin_effective_slots=devin_effective_slots,
            free_policy_ok=free_policy_ok,
            sol_campaign_override=bool(ctx.get("solCampaignOverride")),
        )
        for n in normalized:
            dec = dyn_pol["taskDecisions"].get(n["id"]) or {}
            n["routedDealer"] = dec.get("dealer") or n["assignedDealer"]
            n["routeAction"] = dec.get("action") or "DISPATCH"
            n["routeReason"] = dec.get("reason") or ""
            if not n.get("explicitModel"):
                r_dealer = str(n["routedDealer"] or "").lower()
                if r_dealer.startswith("sol-"):
                    n["model"] = "gpt-6.2-sol"
                elif r_dealer == "codex":
                    n["model"] = "codex-subdealer"
                elif r_dealer == "agy":
                    n["model"] = "agy-native"
        doc["lastPolicySnapshot"] = {
            "operatingProfile": dyn_pol["nativePolicy"]["operatingProfile"],
            "recommendedCommander": dyn_pol["recommendedCommander"],
            "resourceBudget": dyn_pol["resourceBudget"],
        }
        wave_ids = {x["id"] for x in normalized}
        seeds = {
            dep: {"stage": existing_tasks[dep]["stage"]}
            for n in normalized
            for dep in _dependency_parents(n)
            if dep not in wave_ids and dep in existing_tasks and _is_effectively_satisfied(dep, existing_tasks)
        }
        wave_plan: dict[str, Any] = {
            "schema": "devin-fleet-plan/v1",
            "fleetId": f"{store.campaign_id}-{wave_id}",
            "campaignId": doc["campaignId"],
            "waveId": wave_id,
            "instructionRef": f"{doc['campaignId']}:rev{doc['directiveRevision']}:{wave_id}",
            "campaignStatePath": str(
                store.state_path.relative_to(repo_root).as_posix()
                if store.state_path.is_relative_to(repo_root)
                else store.state_path
            ),
            "policySummary": doc["lastPolicySnapshot"],
            "seeds": seeds,
            "eligibleNow": [n["id"] for n in normalized if existing_tasks[n["id"]]["stage"] == "READY"],
            "tasks": [_build_wave_plan_task(n, wave_ids, existing_tasks) for n in normalized],
        }
        wave_plan_path = store.dir / "waves" / f"{wave_id}.plan.json"
        _atomic_write_json(wave_plan_path, wave_plan)
        plan_sha = _sha256_bytes(wave_plan_path.read_bytes())
        doc["waves"].append({
            "waveId": wave_id,
            "reason": reason,
            "planPath": str(wave_plan_path.relative_to(repo_root).as_posix()
                            if wave_plan_path.is_relative_to(repo_root) else wave_plan_path),
            "planSha256": plan_sha,
            "taskIds": [n["id"] for n in normalized],
            "commandManaged": True,
            "createdAtUtc": utc_now_iso(),
        })
        return store.save(doc)


def preserve_and_reuse_partial(
    task: dict[str, Any],
    *,
    observed_checks: list[dict[str, Any]],
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Preserve verified sub-checks bound to current HEAD + postimage SHA-256 and compute remaining checks."""
    head = current_head(repo_root)
    live_hashes = scoped_hashes(repo_root, task.get("allowed_paths") or [])
    existing_valid: dict[str, dict[str, Any]] = {}

    for prev in task.get("completedChecks") or []:
        if (isinstance(prev, dict) and prev.get("result") == "PASS"
                and prev.get("baseCommit") == head and prev.get("postimageSha256") == live_hashes):
            existing_valid[str(prev["check"]).strip()] = prev

    for row in observed_checks or []:
        chk = str(row.get("check") or "").strip()
        if chk and row.get("result") == "PASS" and str(row.get("evidence") or "").strip():
            existing_valid[chk] = {
                "check": chk,
                "result": "PASS",
                "evidence": str(row["evidence"]).strip()[:400],
                "independentSession": bool(row.get("independentSession", False)),
                "baseCommit": head,
                "postimageSha256": live_hashes,
                "verifiedAtUtc": utc_now_iso(),
            }

    task["completedChecks"] = list(existing_valid.values())
    task["remainingAcceptance"] = [a for a in task.get("acceptance") or [] if a not in existing_valid]
    task["postimageSha256"] = live_hashes
    return {
        "reusedCount": len(task["completedChecks"]),
        "remainingCount": len(task["remainingAcceptance"]),
        "remainingAcceptance": list(task["remainingAcceptance"]),
    }


def _extract_numeric_http_code(observation: dict[str, Any]) -> int | None:
    for key in ("httpStatus", "statusCode", "status_code", "code"):
        val = observation.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
        if isinstance(val, str) and val.strip().isdigit():
            return int(val.strip())
    return None


def classify_and_recover_failure(
    task: dict[str, Any],
    observation: dict[str, Any],
    *,
    pid_alive_fn: Any = None,
) -> dict[str, Any]:
    """Distinguish 401/403, 429 (including canonical `provider_http_*` & live PID hold), expiry, delivery hold, pollution, and code failure."""
    fields = (
        "reason", "reasonCode", "verdict", "error", "httpStatus",
        "statusCode", "status_code", "code", "state", "failureClass", "blockerReason",
    )
    reason = " ".join(str(observation.get(k) or "") for k in fields).strip()
    num_code = _extract_numeric_http_code(observation)
    pid = observation.get("pid") if observation.get("pid") is not None else task.get("pid")
    if pid_alive_fn is not None and pid:
        alive = bool(pid_alive_fn(pid))
    elif pid:
        st, _ = coord.pid_state(pid)
        alive = st == "alive"
    else:
        alive = False

    if num_code in (401, 403) or NON_RETRYABLE_4XX_RE.search(reason):
        task["stage"] = "ACCESS_HOLD"
        task["blockerReason"] = "auth_or_entitlement_stop_no_retry"
        return {
            "failureClass": "AUTH_ENTITLEMENT_STOP",
            "retryAllowed": False,
            "fallbackRoute": "HOLD_REPORT_USER_OR_CODEX",
            "leaseDisposition": "RELEASE_IF_EXITED" if not alive else "KEEP_LIVE",
        }
    if num_code == 429 or RATE_LIMIT_429_RE.search(reason):
        if alive:
            task["stage"] = "ACCESS_HOLD"
            task["blockerReason"] = "provider_rate_limit_live_owner_hold"
            return {
                "failureClass": "PROVIDER_RATE_LIMIT",
                "retryAllowed": False,
                "fallbackRoute": "WAIT_LIVE_OWNER_RECONCILE",
                "leaseDisposition": "PRESERVE_OWNER",
            }
        critical = int(task.get("basePriority", 2)) == 0 or int(task.get("downstreamUnblockCount") or 0) >= 2
        route = "ESCALATE_SOL62" if critical else "WAIT_DISPATCHER_COOLDOWN"
        task["stage"] = "READY" if critical else "ACCESS_HOLD"
        if critical:
            if task.get("run_id"):
                task["priorRunId"] = task["run_id"]
                task["run_id"] = None
            task["assignedDealer"] = "sol-3"
        task["blockerReason"] = "provider_rate_limit_429_no_blind_retry"
        return {
            "failureClass": "PROVIDER_RATE_LIMIT",
            "retryAllowed": False,
            "fallbackRoute": route,
            "leaseDisposition": "TRANSFER_AFTER_TERMINAL" if critical else "HOLD",
        }
    if DELIVERY_HOLD_RE.search(reason):
        if alive:
            task["stage"] = "ACCESS_HOLD"
            task["blockerReason"] = "ambiguous_in_flight_delivery_hold"
            return {
                "failureClass": "AMBIGUOUS_IN_FLIGHT",
                "retryAllowed": False,
                "fallbackRoute": "WAIT_LIVE_OWNER_RECONCILE",
                "leaseDisposition": "PRESERVE_OWNER",
            }
        if task.get("run_id"):
            task["priorRunId"] = task["run_id"]
            task["run_id"] = None
        task["stage"] = "READY"
        task["blockerReason"] = "reconciled_dead_delivery_hold"
        return {
            "failureClass": "DEAD_PID_DELIVERY_HOLD",
            "retryAllowed": True,
            "fallbackRoute": "REASSIGN_WITH_POSTIMAGE_CHECK",
            "leaseDisposition": "RELEASE_DEAD_OWNER",
        }
    if LOCAL_EXPIRY_RE.search(reason):
        if alive:
            task["stage"] = "ACCESS_HOLD"
        return {
            "failureClass": "LOCAL_WAIT_EXPIRY",
            "retryAllowed": not alive,
            "fallbackRoute": "POLL_EXACT_RUN_ID_IF_RUNNING_ELSE_REQUEUE" if alive else "REQUEUE_CLEAN",
            "leaseDisposition": "PRESERVE_OWNER" if alive else "RELEASE_DEAD_OWNER",
        }
    if POLLUTION_RE.search(reason):
        task["repeatedFailures"] = int(task.get("repeatedFailures") or 0) + 1
        old_id = task.get("run_id") or task["id"]
        if not alive:
            task["priorRunId"] = old_id
            task["run_id"] = None
            task["stage"] = "READY"
        else:
            task["stage"] = "ACCESS_HOLD"
        return {
            "failureClass": "CONTEXT_POLLUTION",
            "retryAllowed": not alive,
            "fallbackRoute": f"COMPACT_FRESH_DEVIN:replaces={old_id}" if not alive else "WAIT_LIVE_EXIT",
            "leaseDisposition": "RELEASE_AND_RESPAWN" if not alive else "PRESERVE_OWNER",
        }

    # Genuine task / test verification failure
    task["repeatedFailures"] = int(task.get("repeatedFailures") or 0) + 1
    task["stage"] = "FAIL"
    task["blockerReason"] = (reason or "verification_failed")[:160]
    route = "CODEX_SUBDEALER_SURGICAL_PATCH" if task["repeatedFailures"] >= 2 else "SPAWN_REMEDIATION_WAVE"
    return {
        "failureClass": "GENUINE_TASK_FAILURE",
        "retryAllowed": True,
        "fallbackRoute": route,
        "leaseDisposition": "ROLLBACK_OR_REPAIR",
    }


def _extract_target_path(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("path") or "")
    return str(item or "")


def _collect_foreign_coord_claims(coord_status: dict[str, Any] | None, own_campaign_id: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    if not isinstance(coord_status, dict):
        return out
    own_prefix = f"agy-{own_campaign_id}".lower()
    rows = list(coord_status.get("activeClaims") or []) + list(coord_status.get("claims") or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        worker = str(row.get("worker") or "").strip()
        wlow = worker.lower()
        if not worker or wlow == own_prefix or wlow.startswith(own_prefix + "-"):
            continue
        paths = list(row.get("paths") or [])
        if row.get("path"):
            paths.append(row["path"])
        for raw_p in paths:
            try:
                out[coord.canon(str(raw_p))] = {"taskId": str(row.get("taskId") or worker), "agent": worker}
            except coord.CoordError:
                continue
    return out


def _is_lease_inventory_complete(parsed: Any) -> bool:
    if not isinstance(parsed, dict) or not isinstance(parsed.get("claims"), list):
        return False
    if bool(parsed.get("truncated") or parsed.get("omittedCount")):
        return False
    claims_omitted = int(parsed.get("claimsOmitted") or 0)
    if claims_omitted <= 0:
        return True
    claim_counts = parsed.get("claimCounts")
    if not isinstance(claim_counts, dict) or "open" not in claim_counts:
        return False
    open_expected = int(claim_counts.get("open") or 0)
    open_present = sum(1 for c in parsed["claims"] if isinstance(c, dict) and c.get("released") is not True)
    return open_present >= open_expected


def absorb_codex_deltas(
    store: CampaignStore,
    *,
    repo_root: Path = REPO_ROOT,
    lease_inventory: dict[str, Any] | None = None,
    coord_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Detect concurrent Codex/foreign live leases (fail-closed on incomplete inventory) and absorb verified Codex patches."""
    lease_complete = False
    if lease_inventory is None:
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPT_DIR / "agent_scope_lease.py"), "who", "--no-cache"],
                cwd=str(repo_root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, dict) and isinstance(parsed.get("claims"), list):
                    lease_inventory = parsed
                    lease_complete = _is_lease_inventory_complete(parsed)
                else:
                    lease_inventory = {}
            else:
                lease_inventory = {}
        except Exception:
            lease_inventory = {}
    else:
        lease_complete = _is_lease_inventory_complete(lease_inventory)

    coord_complete = False
    if coord_status is None:
        try:
            cstore = coord.Store(repo_root / "var" / "central-coord")
            coord_status = coord.read_status(cstore, read_only=True)
            coord_complete = isinstance(coord_status, dict)
        except Exception:
            coord_status = {}
    else:
        coord_complete = isinstance(coord_status, dict)

    with store.lock_store.mutex():
        doc = store.load()
        prev_protected = dict(doc.get("protectedCodexPaths") or {})
        # Preserve explicit user pause fences and any prior fences if inventory was incomplete/timed out
        live_codex: dict[str, dict[str, str]] = {
            p: meta for p, meta in prev_protected.items()
            if (not lease_complete or not coord_complete) or (isinstance(meta, dict) and meta.get("agent") == "user")
        }

        for cl in (lease_inventory.get("claims") or []):
            if not isinstance(cl, dict) or cl.get("released") is True:
                continue
            raw_claim = cl.get("claim") if isinstance(cl.get("claim"), dict) else cl
            if raw_claim.get("released") is True:
                continue
            agent = str(raw_claim.get("agent") or cl.get("agent") or "").lower()
            task_id = str(raw_claim.get("taskId") or cl.get("taskId") or "")
            if task_id == store.campaign_id:
                continue
            lifecycle = str(cl.get("leaseLifecycle") or cl.get("leaseStatus") or "live").lower()
            if lifecycle in {"live", "active"} and ("codex" in agent or agent != "agy-commander"):
                all_targets = list(raw_claim.get("targets") or []) + list(raw_claim.get("reservePaths") or [])
                for item in all_targets:
                    raw_p = _extract_target_path(item)
                    if not raw_p:
                        continue
                    try:
                        live_codex[coord.canon(raw_p)] = {"taskId": task_id, "agent": agent or "foreign"}
                    except coord.CoordError:
                        continue

        live_codex.update(_collect_foreign_coord_claims(coord_status, store.campaign_id))
        doc["protectedCodexPaths"] = live_codex
        doc["leaseInventoryComplete"] = bool(lease_complete and coord_complete)

        absorbed_now: list[dict[str, Any]] = []
        known_absorptions = {(row["path"], row["newSha256"]) for row in (doc.get("absorbedCodexDeltas") or [])}

        # Distinguish VERIFIED Codex tickets (bound to exact postimages) from unverified/pending hints
        codex_verified_postimages: dict[str, dict[str, str]] = {}
        codex_hint_sources: dict[str, str] = {}
        for vq in (coord_status.get("verifyQueue") or []):
            if not isinstance(vq, dict):
                continue
            worker = str(vq.get("worker") or "")
            if "codex" not in worker.lower():
                continue
            vq_state = str(vq.get("state") or "").lower()
            post_map = vq.get("postimages") if isinstance(vq.get("postimages"), dict) else {}
            for p in (vq.get("paths") or []):
                raw_p = str(p).split("=", 1)[0]
                try:
                    norm_p = coord.canon(raw_p)
                except coord.CoordError:
                    continue
                codex_hint_sources.setdefault(norm_p, worker)
                if vq_state == "verified" and isinstance(post_map.get(norm_p), str):
                    codex_verified_postimages[norm_p] = {
                        "worker": worker,
                        "ticketId": str(vq.get("id") or "verified-ticket"),
                        "sha256": post_map[norm_p],
                    }

        for jr in (lease_inventory.get("activeJournals") or []):
            if isinstance(jr, dict) and "codex" in str(jr.get("agent") or "").lower():
                for p in (jr.get("plannedScope") or []):
                    try:
                        codex_hint_sources.setdefault(coord.canon(str(p)), str(jr.get("taskId") or "codex"))
                    except coord.CoordError:
                        continue

        baseline = doc.setdefault("baselineHashes", {})
        for path_norm in set(baseline) | set(codex_hint_sources) | set(codex_verified_postimages):
            if path_norm in live_codex:
                continue
            live_sha = safe_file_sha256(repo_root, path_norm)
            old_sha = baseline.get(path_norm)
            if live_sha and old_sha and live_sha != old_sha and (path_norm, live_sha) not in known_absorptions:
                own_postimages = {
                    tx_post
                    for tx in (doc.get("patchTransactions") or {}).values()
                    for tx_path, tx_post in (tx.get("postimages") or {}).items()
                    if tx_path == path_norm
                }
                if live_sha in own_postimages:
                    continue
                vmeta = codex_verified_postimages.get(path_norm)
                verified_match = bool(vmeta and vmeta.get("sha256") == live_sha)
                delta = {
                    "path": path_norm,
                    "oldSha256": old_sha,
                    "newSha256": live_sha,
                    "source": (vmeta["worker"] if verified_match and vmeta else codex_hint_sources.get(path_norm, "external_codex_worktree")),
                    "verifiedTicketId": vmeta["ticketId"] if verified_match and vmeta else None,
                    "verified": verified_match,
                    "instructionEpoch": int(doc.get("directiveRevision") or 1),
                    "absorbedAtUtc": utc_now_iso(),
                }
                doc["absorbedCodexDeltas"].append(delta)
                absorbed_now.append(delta)
                # Only promote baselineHashes and task preimageSha256 when backed by a verified Codex receipt
                if verified_match:
                    baseline[path_norm] = live_sha
                    for task in (doc.get("tasks") or {}).values():
                        t_paths = task.get("allowed_paths") or []
                        if path_norm in t_paths:
                            task.setdefault("preimageSha256", {})[path_norm] = live_sha

        # Reconcile verified Codex tickets independently of hash-change detection (handles pending -> verified without re-edit)
        for p_ver, vmeta in codex_verified_postimages.items():
            if p_ver in live_codex:
                continue
            cur_sha = safe_file_sha256(repo_root, p_ver)
            if cur_sha and cur_sha == vmeta.get("sha256"):
                baseline[p_ver] = cur_sha
                for task in (doc.get("tasks") or {}).values():
                    if p_ver in (task.get("allowed_paths") or []):
                        task.setdefault("preimageSha256", {})[p_ver] = cur_sha
                for row in (doc.get("absorbedCodexDeltas") or []):
                    if row.get("path") == p_ver and row.get("newSha256") == cur_sha and not row.get("verified"):
                        row["verified"] = True
                        row["verifiedTicketId"] = vmeta["ticketId"]
                        row["source"] = vmeta["worker"]

        for task in (doc.get("tasks") or {}).values():
            t_paths = task.get("allowed_paths") or []
            if task.get("stage") == "FAIL" and t_paths and all(
                p not in live_codex
                and p in codex_verified_postimages
                and codex_verified_postimages[p]["sha256"] == safe_file_sha256(repo_root, p)
                for p in t_paths
            ):
                tickets = sorted({codex_verified_postimages[p]["ticketId"] for p in t_paths})
                workers = sorted({codex_verified_postimages[p]["worker"] for p in t_paths})
                task["stage"] = "RESOLVED_BY_CODEX_SUBDEALER"
                task["resolvedBy"] = ",".join(workers)
                task["verifiedEvidence"] = f"codex_verified_tickets:{','.join(tickets)}"
                task["postimageSha256"] = scoped_hashes(repo_root, t_paths)
                task["remainingAcceptance"] = []
                doc["lastMilestoneAtUtc"] = utc_now_iso()

        reprioritize_tasks(doc)
        store.save(doc)
        return {
            "ok": True,
            "inventoryComplete": bool(lease_complete and coord_complete),
            "protectedLiveCodexPaths": sorted(live_codex),
            "absorbedCount": len(absorbed_now),
            "absorbedDeltas": absorbed_now,
        }


def _clip_head_tail(text: str, limit: int) -> str:
    s = str(text or "")
    if len(s) <= limit:
        return s
    tail_len = max(12, (limit - 3) * 2 // 5)
    head_len = max(1, limit - 3 - tail_len)
    return s[:head_len].rstrip() + "..." + s[-tail_len:].lstrip()


def build_codex_subdealer_brief(
    doc: dict[str, Any],
    task_id: str,
    *,
    parent_signal_id: str = "",
    max_bytes: int = MAX_WIRE_BRIEF_BYTES,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Construct a redacted <=1,600 UTF-8 byte surgical handoff packet for Codex Desktop Sub-Dealer."""
    task = (doc.get("tasks") or {}).get(task_id)
    if not isinstance(task, dict):
        raise KeyError(f"unknown-task:{task_id}")
    cap = max(512, min(MAX_WIRE_BRIEF_BYTES, int(max_bytes)))
    files = list(task.get("allowed_paths") or [])[:6]
    hashes = {p: safe_file_sha256(repo_root, p) for p in files}
    rem = list(task.get("remainingAcceptance") or task.get("acceptance") or [])
    packet: dict[str, Any] = {
        "schema": SUBDEALER_BRIEF_SCHEMA,
        "from": "agy",
        "to": "codex",
        "role": "sub-dealer-surgical-patch",
        "campaignId": doc["campaignId"],
        "instructionEpoch": int(doc.get("directiveRevision") or 1),
        "fromTask": task_id,
        "parentSignalId": parent_signal_id or None,
        "baseCommit": doc.get("baseCommit") or current_head(repo_root),
        "headCommit": current_head(repo_root) or doc.get("baseCommit", ""),
        "files": files,
        "preimageSha256": dict(task.get("preimageSha256") or hashes),
        "fileSha256": hashes,
        "goal": str(task.get("goal") or "")[:360],
        "observedBlocker": _clip_head_tail(str(task.get("blockerReason") or "focused_surgical_refinement"), 220),
        "completedChecks": [c.get("check") for c in (task.get("completedChecks") or [])[:3] if isinstance(c, dict)],
        "nextAcceptance": [str(a)[:180] for a in rem[:3]],
        "falsifyingCheck": str(rem[0] if rem else task["acceptance"][0])[:180],
    }
    raw_text = json.dumps(packet, ensure_ascii=False)
    if SECRET_GUARD_RE.search(raw_text):
        raise ValueError("secret-like-content-in-subdealer-brief")
    while len(json.dumps(packet, ensure_ascii=False).encode("utf-8")) > cap:
        if len(packet["goal"]) > 80:
            packet["goal"] = packet["goal"][:-40].rstrip() + "..."
        elif len(packet["observedBlocker"]) > 65:
            packet["observedBlocker"] = _clip_head_tail(
                packet["observedBlocker"], max(64, len(packet["observedBlocker"]) - 35)
            )
        elif len(packet["nextAcceptance"]) > 1:
            packet["nextAcceptance"] = packet["nextAcceptance"][:-1]
        elif packet.get("completedChecks"):
            packet.pop("completedChecks", None)
        elif len(packet["falsifyingCheck"]) > 60:
            packet["falsifyingCheck"] = packet["falsifyingCheck"][:57] + "..."
            packet["nextAcceptance"] = [packet["falsifyingCheck"]]
        else:
            break
    try:
        try:
            from orch.know import match_rationale
        except ImportError:
            from scripts.orch.know import match_rationale
        rat = match_rationale(repo_root, topic=str(task.get("feature") or ""), paths=files)
    except Exception:
        rat = None
    if rat is not None:
        cand = dict(packet)
        cand["decisionRationale"] = {"id": rat["id"], "summary": rat["summary"]}
        cand_raw = json.dumps(cand, ensure_ascii=False)
        if not SECRET_GUARD_RE.search(cand_raw) and len(cand_raw.encode("utf-8")) <= cap:
            packet = cand
    wire_bytes = len(json.dumps(packet, ensure_ascii=False).encode("utf-8"))
    if wire_bytes > cap:
        raise ValueError("subdealer-brief-exceeds-wire-cap")
    return {"ok": True, "wireBytes": wire_bytes, "packet": packet}


def _shared_patch_locks(store: CampaignStore, repo_root: Path, coord_store_dir: Path | None) -> ExitStack:
    stack = ExitStack()
    stack.enter_context(store.lock_store.mutex())
    cdir = Path(coord_store_dir) if coord_store_dir is not None else (repo_root / "var" / "central-coord")
    stack.enter_context(coord.Store(cdir).mutex())
    return stack


def _has_foreign_coord_overlap(repo_root: Path, norm_paths: list[str], own_campaign_id: str, coord_store_dir: Path | None) -> str | None:
    """Caller MUST already hold `_shared_patch_locks` (`coord.Store(cdir).mutex()`)."""
    cdir = Path(coord_store_dir) if coord_store_dir is not None else (repo_root / "var" / "central-coord")
    if not (cdir / "state.json").is_file():
        return None
    try:
        raw_doc = coord.Store(cdir).load()
        now = coord.utc_now()
        live_claims = [c for c in (raw_doc.get("claims") or []) if isinstance(c, dict) and coord._owner_live(c, now)]
        status = {"claims": live_claims}
    except Exception:
        return "coord_status_unreadable"
    foreign = _collect_foreign_coord_claims(status, own_campaign_id)
    for p in norm_paths:
        for fp, meta in foreign.items():
            if coord.overlap(p, fp):
                return f"{fp}:{meta.get('agent', 'foreign')}"
    return None


def begin_patch_unit(
    store: CampaignStore,
    unit_id: str,
    paths: list[str],
    *,
    repo_root: Path = REPO_ROOT,
    coord_store_dir: Path | None = None,
    commander: str = "agy",
) -> dict[str, Any]:
    """Validate safe/unprotected targets under shared writer mutex BEFORE snapshotting preimage bytes."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", str(unit_id or "")):
        raise ValueError("invalid-patch-unit-id")
    validated = [_validate_safe_repo_target(repo_root, p) for p in paths]
    if not validated:
        raise ValueError("patch-unit-requires-paths")
    norm_paths = [n for n, _ in validated]

    with _shared_patch_locks(store, repo_root, coord_store_dir):
        doc = store.load()
        if blocked := campaign_command.campaign_submission_block(doc, commander):
            raise RuntimeError(blocked)
        if doc.get("leaseInventoryComplete") is False:
            raise RuntimeError("patch-unit-blocked-incomplete-lease-inventory")
        protected = doc.get("protectedCodexPaths") or {}
        if any(coord.overlap(p, cp) for p in norm_paths for cp in protected):
            raise RuntimeError("patch-unit-blocked-by-live-codex-session")
        foreign_hit = _has_foreign_coord_overlap(repo_root, norm_paths, store.campaign_id, coord_store_dir)
        if foreign_hit:
            raise RuntimeError(f"patch-unit-blocked-by-foreign-claim:{foreign_hit}")

        existing_tx = (doc.get("patchTransactions") or {}).get(unit_id)
        if isinstance(existing_tx, dict) and existing_tx.get("status") == "OPEN":
            same_paths = existing_tx.get("paths") == norm_paths and not existing_tx.get("appliedRecorded")
            existing_pre = existing_tx.get("preimages") or {}
            if same_paths and all(
                isinstance(existing_pre.get(p), dict) and safe_file_sha256(repo_root, p) == existing_pre[p].get("sha256")
                for p in norm_paths
            ):
                return existing_tx
            raise RuntimeError(f"patch-unit-already-open:{unit_id}")
        for other_id, other_tx in (doc.get("patchTransactions") or {}).items():
            if other_id == unit_id or not isinstance(other_tx, dict) or other_tx.get("status") != "OPEN":
                continue
            if any(coord.overlap(p, op) for p in norm_paths for op in (other_tx.get("paths") or [])):
                raise RuntimeError(f"patch-unit-path-overlap:{other_id}")

        tx_dir = store.dir / "patch-units" / unit_id
        tx_dir.mkdir(parents=True, exist_ok=True)
        preimages: dict[str, dict[str, Any]] = {}
        for p, target in validated:
            if target.exists():
                if not target.is_file() or _is_link_or_reparse(target):
                    raise ValueError(f"non-regular-patch-target:{p}")
                sha = safe_file_sha256(repo_root, p)
                if not sha:
                    raise ValueError(f"unreadable-patch-target:{p}")
                backup_file = tx_dir / (p.replace("/", "__") + ".pre")
                shutil.copy2(target, backup_file)
                preimages[p] = {"existed": True, "sha256": sha, "backup": str(backup_file)}
            else:
                preimages[p] = {"existed": False, "sha256": None, "backup": None}

        tx = {
            "schema": PATCH_TX_SCHEMA,
            "unitId": unit_id,
            "status": "OPEN",
            "paths": norm_paths,
            "preimages": preimages,
            "appliedRecorded": False,
            "appliedPostimages": {},
            "postimages": {},
            "openedAtUtc": utc_now_iso(),
        }
        doc.setdefault("patchTransactions", {})[unit_id] = tx
        store.save(doc)
        return tx


def _normalize_explicit_postimage_map(
    repo_root: Path,
    tx_paths: list[str],
    raw_map: dict[str, str | None],
) -> dict[str, str | None] | None:
    if not isinstance(raw_map, dict):
        return None
    out: dict[str, str | None] = {}
    for k, v in raw_map.items():
        try:
            nk, _ = _validate_safe_repo_target(repo_root, k)
        except (coord.CoordError, ValueError):
            return None
        if v is not None and (not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)):
            return None
        out[nk] = v
    if set(out.keys()) != set(tx_paths):
        return None
    return out


def record_patch_applied(
    store: CampaignStore,
    unit_id: str,
    *,
    repo_root: Path = REPO_ROOT,
    coord_store_dir: Path | None = None,
) -> dict[str, str | None]:
    """Capture immutable apply-time postimage hashes (write-once; including None for expected file absence)."""
    with _shared_patch_locks(store, repo_root, coord_store_dir):
        doc = store.load()
        tx = (doc.get("patchTransactions") or {}).get(unit_id)
        if not isinstance(tx, dict):
            raise KeyError(f"unknown-patch-unit:{unit_id}")
        if tx.get("appliedRecorded") is True:
            raise RuntimeError(f"apply-postimages-already-recorded:{unit_id}")
        applied = scoped_hashes(repo_root, tx["paths"])
        tx["appliedPostimages"] = applied
        tx["appliedRecorded"] = True
        store.save(doc)
        return applied


def rollback_patch_unit(
    store: CampaignStore,
    unit_id: str,
    *,
    expected_postimages: dict[str, str | None] | None = None,
    repo_root: Path = REPO_ROOT,
    coord_store_dir: Path | None = None,
) -> dict[str, Any]:
    """Atomically restore preimage bytes under shared mutex after verifying leases, apply-time postimages, and all backups."""
    with _shared_patch_locks(store, repo_root, coord_store_dir):
        doc = store.load()
        tx = (doc.get("patchTransactions") or {}).get(unit_id)
        if not isinstance(tx, dict):
            raise KeyError(f"unknown-patch-unit:{unit_id}")
        tx_paths: list[str] = list(tx["paths"])

        # 1. Re-check shared foreign / live Codex fences before touching disk
        protected = doc.get("protectedCodexPaths") or {}
        if any(coord.overlap(p, cp) for p in tx_paths for cp in protected):
            tx["status"] = "ROLLBACK_ABORTED_FOREIGN_LEASE"
            store.save(doc)
            return {"ok": False, "status": tx["status"], "reason": "protected_live_codex_path", "unitId": unit_id}
        foreign_hit = _has_foreign_coord_overlap(repo_root, tx_paths, store.campaign_id, coord_store_dir)
        if foreign_hit:
            tx["status"] = "ROLLBACK_ABORTED_FOREIGN_LEASE"
            store.save(doc)
            return {"ok": False, "status": tx["status"], "reason": f"foreign_coord_claim:{foreign_hit}", "unitId": unit_id}

        # 2. Require a previously saved apply-time postimage map (`record_patch_applied`); caller map can only assert equality
        has_saved = tx.get("appliedRecorded") is True and isinstance(tx.get("appliedPostimages"), dict)
        if not has_saved:
            tx["status"] = "ROLLBACK_ABORTED_MISSING_POSTIMAGE"
            store.save(doc)
            return {"ok": False, "status": tx["status"], "reason": "apply_time_postimages_not_recorded", "unitId": unit_id}
        saved_applied = dict(tx["appliedPostimages"])
        if set(saved_applied.keys()) != set(tx_paths):
            tx["status"] = "ROLLBACK_ABORTED_MISSING_POSTIMAGE"
            store.save(doc)
            return {"ok": False, "status": tx["status"], "reason": "saved_postimages_incomplete", "unitId": unit_id}
        if expected_postimages is not None:
            norm_exp = _normalize_explicit_postimage_map(repo_root, tx_paths, expected_postimages)
            if norm_exp is None or norm_exp != saved_applied:
                tx["status"] = "ROLLBACK_ABORTED_POSTIMAGE_MISMATCH"
                store.save(doc)
                return {"ok": False, "status": tx["status"], "reason": "explicit_postimages_conflict_with_saved", "unitId": unit_id}
        applied: dict[str, str | None] = saved_applied

        # 3. Validate safe targets, CAS postimages (including expected None vs foreign-created file!), and ALL backups first
        targets_by_path: dict[str, Path] = {}
        for p in tx_paths:
            _, target = _validate_safe_repo_target(repo_root, p)
            targets_by_path[p] = target
            current_sha = safe_file_sha256(repo_root, p)
            if current_sha != applied[p]:
                tx["status"] = "ROLLBACK_ABORTED_FOREIGN_EDIT"
                store.save(doc)
                return {
                    "ok": False,
                    "status": tx["status"],
                    "reason": f"foreign_edit_detected_since_apply:{p}",
                    "unitId": unit_id,
                }
            meta = (tx.get("preimages") or {}).get(p)
            if not isinstance(meta, dict):
                tx["status"] = "ROLLBACK_ABORTED_CORRUPT_BACKUP"
                store.save(doc)
                return {"ok": False, "status": tx["status"], "reason": f"missing_preimage_meta:{p}", "unitId": unit_id}
            if meta.get("existed"):
                bpath = Path(str(meta.get("backup") or ""))
                if not bpath.is_file() or _sha256_bytes(bpath.read_bytes()) != meta.get("sha256"):
                    tx["status"] = "ROLLBACK_ABORTED_CORRUPT_BACKUP"
                    store.save(doc)
                    return {"ok": False, "status": tx["status"], "reason": f"backup_integrity_failed:{p}", "unitId": unit_id}

        # 4. Execute atomic restoration / unlink now that all validations succeeded
        for p in tx_paths:
            meta = tx["preimages"][p]
            target = targets_by_path[p]
            if meta["existed"]:
                backup = Path(meta["backup"])
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".rbk", dir=str(target.parent))
                os.close(fd)
                try:
                    shutil.copy2(backup, tmp_name)
                    os.replace(tmp_name, target)
                finally:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
            elif target.is_file():
                target.unlink()

        tx["status"] = "ROLLED_BACK"
        tx["rolledBackAtUtc"] = utc_now_iso()
        store.save(doc)
        return {"ok": True, "status": "ROLLED_BACK", "unitId": unit_id, "restoredPaths": list(tx_paths)}


def verify_or_rollback_patch_unit(
    store: CampaignStore,
    unit_id: str,
    verify_commands: list[list[str]],
    *,
    expected_postimages: dict[str, str | None] | None = None,
    repo_root: Path = REPO_ROOT,
    coord_store_dir: Path | None = None,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Verify against immutable saved apply-time postimages; hold before mutation on pre-verify drift or missing map."""
    if not verify_commands or any(not isinstance(cmd, list) or not cmd for cmd in verify_commands):
        raise ValueError("nonempty-verify-commands-required")

    with _shared_patch_locks(store, repo_root, coord_store_dir):
        doc = store.load()
        tx = (doc.get("patchTransactions") or {}).get(unit_id)
        if not isinstance(tx, dict):
            raise KeyError(f"unknown-patch-unit:{unit_id}")
        tx_paths = list(tx["paths"])
        has_saved = tx.get("appliedRecorded") is True and isinstance(tx.get("appliedPostimages"), dict)
        if not has_saved:
            tx["status"] = "VERIFY_HOLD_MISSING_APPLIED_POSTIMAGE"
            store.save(doc)
            return {"ok": False, "verdict": tx["status"], "checks": []}
        saved_applied = dict(tx["appliedPostimages"])
        if set(saved_applied.keys()) != set(tx_paths):
            tx["status"] = "VERIFY_HOLD_MISSING_APPLIED_POSTIMAGE"
            store.save(doc)
            return {"ok": False, "verdict": tx["status"], "checks": []}
        if expected_postimages is not None:
            norm_exp = _normalize_explicit_postimage_map(repo_root, tx_paths, expected_postimages)
            if norm_exp is None or saved_applied != norm_exp:
                tx["status"] = "VERIFY_HOLD_POSTIMAGE_MISMATCH"
                store.save(doc)
                return {"ok": False, "verdict": tx["status"], "checks": []}
        applied: dict[str, str | None] = saved_applied

        live_before_verify = scoped_hashes(repo_root, tx_paths)
        if live_before_verify != applied:
            tx["status"] = "VERIFY_HOLD_PREVERIFY_FOREIGN_EDIT"
            store.save(doc)
            return {"ok": False, "verdict": tx["status"], "checks": []}

    checks: list[dict[str, Any]] = []
    all_ok = True
    for argv in verify_commands:
        try:
            proc = subprocess.run(
                argv, cwd=str(repo_root), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout_sec,
            )
            ok = proc.returncode == 0
            checks.append({
                "argv": argv,
                "exitCode": proc.returncode,
                "ok": ok,
                "excerpt": ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-300:],
            })
        except (OSError, subprocess.SubprocessError) as exc:
            ok = False
            checks.append({"argv": argv, "exitCode": -1, "ok": False, "excerpt": type(exc).__name__})
        if not ok:
            all_ok = False
            break

    if not all_ok:
        rb = rollback_patch_unit(store, unit_id, repo_root=repo_root, coord_store_dir=coord_store_dir)
        verdict = "ROLLED_BACK_ON_VERIFY_FAIL" if rb.get("ok") else str(rb.get("status") or "ROLLBACK_ABORTED")
        return {"ok": False, "verdict": verdict, "checks": checks, "rollback": rb}

    with _shared_patch_locks(store, repo_root, coord_store_dir):
        doc = store.load()
        tx = doc["patchTransactions"][unit_id]
        applied = tx.get("appliedPostimages") or {}
        post = scoped_hashes(repo_root, tx["paths"])
        if post != applied:
            tx["status"] = "VERIFY_INVALIDATED_CONCURRENT_EDIT"
            store.save(doc)
            return {"ok": False, "verdict": tx["status"], "checks": checks}
        tx["postimages"] = post
        tx["checks"] = checks
        tx["status"] = "VERIFIED"
        tx["verifiedAtUtc"] = utc_now_iso()
        for p, sha in post.items():
            if sha:
                doc["baselineHashes"][p] = sha
        doc["verifiedReceipts"][unit_id] = {
            "unitId": unit_id,
            "postimages": post,
            "checkCount": len(checks),
            "verifiedAtUtc": tx["verifiedAtUtc"],
        }
        doc["lastMilestoneAtUtc"] = tx["verifiedAtUtc"]
        store.save(doc)
    return {"ok": True, "verdict": "VERIFIED", "unitId": unit_id, "postimages": post, "checks": checks}


def _strip_outer_md_wrappers(raw: str) -> str:
    val = raw.strip()
    changed = True
    while changed and val:
        changed = False
        for left, right in (("**", "**"), ("__", "__"), ("`", "`"), ("[", "]"), ("*", "*"), ("_", "_")):
            if len(val) >= len(left) + len(right) and val.startswith(left) and val.endswith(right):
                val = val[len(left):-len(right)].strip()
                changed = True
    return val


def validate_sol5_verdict_bytes(raw_bytes: bytes, expected_thread_id: str) -> tuple[bool, str, str]:
    """Single canonical validator deriving SHA-256, exact unmutated reviewer thread ID, and unambiguous PASS."""
    if not raw_bytes or len(raw_bytes) > 262144:
        return False, "", "artifact-empty-or-oversized"
    digest = _sha256_bytes(raw_bytes)
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return False, digest, "artifact-invalid-utf8"
    tid = str(expected_thread_id or "").strip()
    if not tid or any(ch.isspace() for ch in tid):
        return False, digest, "artifact-missing-reviewer-thread"
    thread_decl_re = re.compile(
        r"(?im)(?:^\s*(?:[-+*]|\d+[.)])?\s*(?:#+\s*)?|(?<=[\s(\[]))"
        r"(?:[*_`]+)?(?:reviewer\s+thread(?:\s+id)?|thread(?:\s+id)?|threadid)(?:[*_`]+)?\s*"
        r"(?:—|--|–|:|=|\s+-(?:[ \t]+|(?=[)\r\n]|$)))"
        r"[ \t]*([^\s)\r\n]*)",
    )
    matches = list(thread_decl_re.finditer(text))
    if not matches:
        return False, digest, "reviewer-thread-field-missing"
    for m in matches:
        cleaned = _strip_outer_md_wrappers(m.group(1))
        if not cleaned or any(ch.isspace() for ch in cleaned) or cleaned != tid:
            return False, digest, "reviewer-thread-field-missing-or-mismatched"
        line_end = text.find("\n", m.end())
        rest = text[m.end(): line_end if line_end != -1 else len(text)].rstrip("\r")
        rest = rest[1:].strip() if rest.startswith(")") else rest.strip()
        if rest:
            if not re.fullmatch(r"Session:\s+\S+", rest) or thread_decl_re.search(" " + rest):
                return False, digest, "reviewer-thread-suffix-invalid"
    plain = re.sub(r"[*_`~\[\]]+", "", text)
    overall_hits = re.findall(
        r"(?im)^\s*(?:[-+]|\d+[.)])?\s*(?:#+\s*)?(?:\d+\.\s*)?overall\s+verdict\s*(?:—|--|–|:|-|=)\s*([^\r\n]+?)\s*$",
        plain,
    )
    if len(overall_hits) != 1:
        return False, digest, "missing-or-duplicate-overall-verdict"
    overall_token = overall_hits[0].strip().split()[0].rstrip(".,;:!)").upper() if overall_hits[0].strip() else ""
    if overall_token != "PASS":
        return False, digest, f"overall-verdict-not-pass:{overall_token}"
    other_verdicts = re.findall(
        r"(?im)^\s*(?:[-+]|\d+[.)])?\s*(?:#+\s*)?(?:\d+\.\s*)?(?:final\s+verdict|acceptance\s+verdict|review\s+verdict|verdict)\s*(?:—|--|–|:|-|=)\s*([^\r\n]+?)\s*$",
        plain,
    )
    for ov in other_verdicts:
        tok = ov.strip().split()[0].rstrip(".,;:!)").upper() if ov.strip() else ""
        if tok != "PASS":
            return False, digest, f"conflicting-verdict-field:{tok}"
    if re.search(r"(?im)\|\s*(?:FAIL|HOLD|DEFECT)\b", plain):
        return False, digest, "conflicting-table-fail-or-hold-cell"
    return True, digest, "ok"


def record_sol_role_receipt(
    store: CampaignStore,
    role_key: str,
    *,
    status: str,
    thread_id: str,
    artifact_path: str,
    session_dir: str = "",
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Bind a verified SOL 6.2 role outcome to exact threadId, artifact SHA-256, intentSha256, and directiveRevision."""
    if role_key not in SOL_FIVE_ROLES:
        raise ValueError(f"unknown-sol-role:{role_key}")
    norm_status = str(status or "").strip().upper()
    if norm_status not in {"READY", "ACTIVE", "PASS", "HOLD", "FAIL"}:
        raise ValueError(f"invalid-sol-status:{status}")
    tid = str(thread_id or "").strip()
    if norm_status == "PASS" and not tid:
        raise ValueError("sol-pass-requires-thread-id")
    norm_art, art_file = _validate_safe_repo_target(repo_root, artifact_path)
    if norm_status == "PASS":
        if not art_file.is_file() or _is_link_or_reparse(art_file):
            raise ValueError(f"sol-pass-requires-existing-artifact:{norm_art}")
        raw_bytes = art_file.read_bytes()
        if role_key == "sol-5":
            valid, art_sha, vreason = validate_sol5_verdict_bytes(raw_bytes, tid)
            if not valid:
                raise ValueError(f"sol5-artifact-invalid:{vreason}:{norm_art}")
        else:
            art_sha = _sha256_bytes(raw_bytes)
    else:
        art_sha = safe_file_sha256(repo_root, norm_art) or ""

    with store.lock_store.mutex():
        doc = store.load()
        entry = doc["solRoles"][role_key]
        entry.update({
            "status": norm_status,
            "threadId": tid,
            "sessionDir": str(session_dir or "").strip(),
            "artifactPath": norm_art,
            "artifactSha256": art_sha or "",
            "intentSha256": doc.get("intentSha256", ""),
            "directiveRevision": int(doc.get("directiveRevision") or 1),
            "baseCommit": current_head(repo_root) or doc.get("baseCommit", ""),
            "verifiedAtUtc": utc_now_iso(),
        })
        store.save(doc)
        return dict(entry)


def ingest_user_directive(
    store: CampaignStore,
    directive_text: str,
    *,
    action: str = "ADD_SCOPE",
    new_tasks: list[dict[str, Any]] | None = None,
    commander: str = "agy",
    priority_overrides: dict[str, int] | None = None,
    pause_paths: list[str] | None = None,
    extra_acceptance: list[str] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Merge a live user instruction mid-campaign while preserving completed waves and active work."""
    clean_text = str(directive_text or "").strip()
    if not clean_text or SECRET_GUARD_RE.search(clean_text):
        raise ValueError("invalid-or-secret-directive")

    with store.lock_store.mutex():
        doc = store.load()
        if new_tasks and (blocked := campaign_command.campaign_submission_block(doc, commander)):
            raise ValueError(blocked)
        doc["directiveRevision"] = int(doc.get("directiveRevision") or 1) + 1
        if extra_acceptance:
            for item in extra_acceptance:
                s = str(item).strip()
                if s and s not in doc["acceptance"]:
                    doc["acceptance"].append(s)
        doc["intentSha256"] = compute_intent_sha256(doc["goal"], doc["acceptance"], doc.get("constraints"))
        doc["directiveHistory"].append({
            "revision": doc["directiveRevision"],
            "action": action,
            "summary": clean_text[:240],
            "atUtc": utc_now_iso(),
        })
        for tid, new_pri in (priority_overrides or {}).items():
            if tid in doc["tasks"]:
                doc["tasks"][tid]["basePriority"] = max(0, min(9, int(new_pri)))
        for raw_p in (pause_paths or []):
            norm_p, _ = _validate_safe_repo_target(repo_root, raw_p)
            doc["protectedCodexPaths"][norm_p] = {"taskId": f"user-directive-rev{doc['directiveRevision']}", "agent": "user"}
        reprioritize_tasks(doc)
        store.save(doc)

    if new_tasks:
        wave_id = f"wave-u{doc['directiveRevision']}"
        doc = append_followup_wave(store, wave_id, new_tasks, reason=f"user_directive_rev_{doc['directiveRevision']}",
                                   commander=commander, repo_root=repo_root)
    return {"ok": True, "directiveRevision": doc["directiveRevision"], "intentSha256": doc["intentSha256"]}


def build_wave_compaction_card(
    doc: dict[str, Any],
    *,
    now_epoch: float | None = None,
    drift_threshold_sec: int = DRIFT_MILESTONE_SEC,
) -> dict[str, Any]:
    """Emit a strictly <=1,600-byte UTF-8 wave compaction card with 40-minute milestone drift detection."""
    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    last_ms = _parse_epoch(doc.get("lastMilestoneAtUtc")) or _parse_epoch(doc.get("startedAtUtc")) or now_ts
    since_milestone_sec = max(0, int(now_ts - last_ms))
    expected_intent = compute_intent_sha256(doc.get("goal", ""), doc.get("acceptance", []), doc.get("constraints"))
    intent_match = doc.get("intentSha256") == expected_intent

    tasks = doc.get("tasks") or {}
    stage_counts: dict[str, int] = {}
    for t in tasks.values():
        st = str(t.get("stage") or "UNKNOWN")
        stage_counts[st] = stage_counts.get(st, 0) + 1

    unfinished = [t["id"] for t in tasks.values() if not _is_effectively_satisfied(t["id"], tasks)]
    drift_detected = (not intent_match) or (bool(unfinished) and since_milestone_sec >= int(drift_threshold_sec))
    card: dict[str, Any] = {
        "schema": WAVE_CARD_SCHEMA,
        "campaignId": str(doc["campaignId"])[:80],
        "directiveRevision": doc.get("directiveRevision", 1),
        "intentSha256": doc.get("intentSha256"),
        "intentVerified": intent_match,
        "driftDetected": drift_detected,
        "secondsSinceLastMilestone": since_milestone_sec,
        "recommendedAction": (
            "RESTATE_GOAL_OR_DELEGATE_SLICE_TO_CODEX" if drift_detected else "CONTINUE_NEXT_WAVE"
        ),
        "waveCount": len(doc.get("waves") or []),
        "stageCounts": stage_counts,
        "verifiedPatchUnits": len(doc.get("verifiedReceipts") or {}),
        "absorbedCodexDeltas": len(doc.get("absorbedCodexDeltas") or []),
        "protectedCodexPaths": [str(p)[:120] for p in sorted(doc.get("protectedCodexPaths") or [])[:6]],
        "remainingTasks": unfinished[:8],
        "remainingAcceptance": [str(a)[:160] for a in (doc.get("acceptance") or [])[:5]],
    }
    while len(json.dumps(card, ensure_ascii=False).encode("utf-8")) > MAX_WIRE_BRIEF_BYTES:
        if card["remainingTasks"]:
            card["remainingTasks"] = card["remainingTasks"][:-1]
        elif card["protectedCodexPaths"]:
            card["protectedCodexPaths"] = card["protectedCodexPaths"][:-1]
        elif any(len(a) > 64 for a in card["remainingAcceptance"]):
            card["remainingAcceptance"] = [a[:61] + "..." if len(a) > 64 else a for a in card["remainingAcceptance"]]
        elif len(card["remainingAcceptance"]) > 1:
            card["remainingAcceptance"] = card["remainingAcceptance"][:-1]
        elif card["remainingAcceptance"]:
            card["remainingAcceptance"] = []
        else:
            break
    return card


def _sol5_receipt_valid_for_current_intent(doc: dict[str, Any], repo_root: Path = REPO_ROOT) -> bool:
    sol5 = (doc.get("solRoles") or {}).get("sol-5")
    if not isinstance(sol5, dict) or str(sol5.get("status") or "").upper() != "PASS":
        return False
    tid = str(sol5.get("threadId") or "").strip()
    rec_sha = str(sol5.get("artifactSha256") or "")
    art_rel = str(sol5.get("artifactPath") or "").strip()
    if not (
        tid
        and art_rel
        and re.fullmatch(r"[0-9a-f]{64}", rec_sha)
        and sol5.get("intentSha256") == doc.get("intentSha256")
        and int(sol5.get("directiveRevision") or 0) == int(doc.get("directiveRevision") or 1)
    ):
        return False
    try:
        _, art_file = _validate_safe_repo_target(repo_root, art_rel)
    except (coord.CoordError, ValueError):
        return False
    if not art_file.is_file() or _is_link_or_reparse(art_file):
        return False
    try:
        raw_bytes = art_file.read_bytes()
    except OSError:
        return False
    valid, live_sha, _ = validate_sol5_verdict_bytes(raw_bytes, tid)
    return bool(valid and live_sha == rec_sha)


def evaluate_termination_gate(doc: dict[str, Any], *, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Stop cleanly ONLY when verified work exists and SOL-5 artifact on disk matches digest, threadId, & current revision."""
    tasks = doc.get("tasks") or {}
    if not tasks:
        return {"terminate": False, "status": "EMPTY_CAMPAIGN", "reason": "no_tasks_registered"}

    effective_unfinished = [t for tid, t in tasks.items() if not _is_effectively_satisfied(tid, tasks)]

    if not effective_unfinished:
        has_verified_work = (
            any(t.get("stage") in VERIFIED_WORK_STAGES for t in tasks.values())
            or bool(doc.get("verifiedReceipts"))
        )
        if not has_verified_work:
            return {
                "terminate": False,
                "status": "NO_VERIFIED_WORK",
                "reason": "all_tasks_skipped_zero_verified_work",
            }
        sol5_status = str(((doc.get("solRoles") or {}).get("sol-5") or {}).get("status") or "READY").upper()
        if sol5_status == "PASS":
            if _sol5_receipt_valid_for_current_intent(doc, repo_root=repo_root):
                return {
                    "terminate": True,
                    "status": "COMPLETED_VERIFIED",
                    "reason": "all_waves_and_sol5_receipt_verified",
                }
            return {
                "terminate": False,
                "status": "AWAITING_SOL5_RECEIPT_PROVENANCE",
                "reason": "sol5_pass_missing_or_stale_receipt",
            }
        return {"terminate": False, "status": "AWAITING_SOL5_FINAL_ACCEPTANCE", "reason": "run_sol5_independent_verifier"}

    if all(t.get("stage") == "ACCESS_HOLD" and "no_retry" in str(t.get("blockerReason") or "") for t in effective_unfinished):
        return {"terminate": True, "status": "BLOCKED_EXTERNAL_4XX", "reason": "all_remaining_tasks_hit_non_retryable_provider_stop"}

    return {
        "terminate": False,
        "status": "CONTINUE",
        "remainingCount": len(effective_unfinished),
        "nextReadyIds": [t["id"] for t in effective_unfinished if t.get("stage") == "READY"][:6],
    }


def record_verification_outcome(
    store: CampaignStore,
    task_id: str,
    *,
    passed: bool,
    evidence: str,
    finding_codes: list[str] | None = None,
    observation: dict[str, Any] | None = None,
    spawn_repair_on_fail: bool = True,
    commander: str = "agy",
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Apply verification result to a task and automatically adjust downstream waves or spawn remediation."""
    repair_spec: dict[str, Any] | None = None
    with store.lock_store.mutex():
        doc = store.load()
        task = (doc.get("tasks") or {}).get(task_id)
        if not isinstance(task, dict):
            raise KeyError(f"unknown-task:{task_id}")
        if finding_codes is not None:
            task["findingCodes"] = [str(c).strip() for c in finding_codes if str(c).strip()]
        if passed:
            task["stage"] = "PASS"
            task["verifiedEvidence"] = str(evidence or "").strip()[:400]
            task["postimageSha256"] = scoped_hashes(repo_root, task.get("allowed_paths") or [])
            doc["lastMilestoneAtUtc"] = utc_now_iso()
            reprioritize_tasks(doc)
            gate = evaluate_termination_gate(doc, repo_root=repo_root)
            store.save(doc)
            if task.get("run_id"):
                try:
                    from scripts.orch import trace_reuse_index as _tri
                    _tri.record_verified_pass(
                        repo_root=repo_root,
                        spec={
                            "worker": task.get("worker"),
                            "goal": task.get("goal"),
                            "context": task.get("context"),
                            "acceptance": task.get("acceptance"),
                            "allowed_paths": task.get("allowed_paths"),
                            "access": task.get("access"),
                        },
                        job={"stage": "PASS", "run_id": task.get("run_id"), "worker": task.get("worker")},
                        fleet_id=doc.get("campaignId", ""),
                    )
                except Exception:
                    pass
            return {"ok": True, "stage": "PASS", "termination": gate}

        obs_payload = dict(observation or {})
        obs_payload.setdefault("reason", evidence)
        obs_payload.setdefault("state", "FAILED")
        diag = classify_and_recover_failure(task, obs_payload)
        reprioritize_tasks(doc)
        store.save(doc)
        if (spawn_repair_on_fail and diag["failureClass"] == "GENUINE_TASK_FAILURE"
                and not campaign_command.campaign_submission_block(doc, commander)):
            rep_id = f"fix-{task_id}"[:40]
            if rep_id not in doc["tasks"]:
                dealer = "codex" if task.get("repeatedFailures", 0) >= 2 else "auto"
                repair_spec = {
                    "worker": rep_id,
                    "priority": 0,
                    "access": task["access"],
                    "allowed_paths": task["allowed_paths"],
                    "on_failure": [task_id],
                    "dealer": dealer,
                    "goal": f"Remediate failed verification on {task_id}: {str(evidence)[:180]}",
                    "acceptance": task["remainingAcceptance"] or task["acceptance"],
                }

    if repair_spec is not None:
        wave_id = f"wave-fix-{len(doc['waves']) + 1}"
        append_followup_wave(store, wave_id, [repair_spec], reason=f"auto_remediate_{task_id}",
                             commander=commander, repo_root=repo_root)
        return {"ok": True, "stage": "FAIL", "remediationSpawned": repair_spec["worker"], "diagnosis": diag}
    return {"ok": True, "stage": task["stage"], "diagnosis": diag}


def summarize_fleet_accounting(
    manifest_path: Path,
    *,
    repo_root: Path = REPO_ROOT,
    standing_cap: int = 20,
) -> dict[str, Any]:
    """Strictly separate available, in-flight, deliverable-complete, and verified worker counts + failure taxonomy (§16)."""
    raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    jobs = raw.get("jobs") if isinstance(raw, dict) else {}
    if not isinstance(jobs, dict):
        jobs = {}
    cap = max(1, int(raw.get("slots") or standing_cap))

    buckets: dict[str, list[str]] = {
        "VERIFIED_COMPLETED": [],
        "COMPLETED_UNVERIFIED_DELIVERABLE": [],
        "IN_FLIGHT_EXECUTING": [],
        "READY_QUEUED": [],
        "PROVIDER_RATE_LIMITED_429": [],
        "AUTH_ENTITLEMENT_STOP_401_403": [],
        "LOCAL_WAIT_DEADLINE_EXPIRED": [],
        "TERMINATED_NO_DELIVERABLE": [],
    }

    for jid, row in jobs.items():
        if not isinstance(row, dict):
            continue
        stage = str(row.get("stage") or "").upper()
        verdict = str(row.get("verdict") or "").upper()
        reason_blob = " ".join(
            str(row.get(k) or "") for k in ("reason", "blockerReason", "failureClass", "verdict", "state")
        )
        allowed = row.get("allowed_paths") or []
        has_deliverable = False
        for rel in allowed:
            try:
                _, full = _validate_safe_repo_target(repo_root, str(rel))
                if full.is_file() and full.stat().st_size > 64:
                    has_deliverable = True
                    break
            except Exception:
                continue

        sol2_ok = isinstance(row.get("sol2Verification"), dict) and bool(row["sol2Verification"].get("ok"))
        if stage in VERIFIED_WORK_STAGES or (stage == "PASS" and (verdict == "PASS" or sol2_ok)):
            buckets["VERIFIED_COMPLETED"].append(jid)
        elif stage == "ACTIVE":
            buckets["IN_FLIGHT_EXECUTING"].append(jid)
        elif stage in ("READY", "DEPENDENCY_HOLD"):
            buckets["READY_QUEUED"].append(jid)
        elif has_deliverable:
            buckets["COMPLETED_UNVERIFIED_DELIVERABLE"].append(jid)
        elif NON_RETRYABLE_4XX_RE.search(reason_blob):
            buckets["AUTH_ENTITLEMENT_STOP_401_403"].append(jid)
        elif RATE_LIMIT_429_RE.search(reason_blob):
            buckets["PROVIDER_RATE_LIMITED_429"].append(jid)
        elif LOCAL_EXPIRY_RE.search(reason_blob) or DELIVERY_HOLD_RE.search(reason_blob):
            buckets["LOCAL_WAIT_DEADLINE_EXPIRED"].append(jid)
        else:
            buckets["TERMINATED_NO_DELIVERABLE"].append(jid)

    in_flight = len(buckets["IN_FLIGHT_EXECUTING"])
    verified = len(buckets["VERIFIED_COMPLETED"])
    completed_deliverable = verified + len(buckets["COMPLETED_UNVERIFIED_DELIVERABLE"])
    available_slots = max(0, cap - in_flight)
    return {
        "ok": True,
        "standingSlotCap": cap,
        "availableSlotCapacity": available_slots,
        "inFlightExecutingCount": in_flight,
        "completedDeliverableCount": completed_deliverable,
        "verifiedAcceptedCount": verified,
        "unverifiedHarvestableWorkers": buckets["COMPLETED_UNVERIFIED_DELIVERABLE"],
        "stateBreakdown": {k: len(v) for k, v in buckets.items()},
        "workersByState": buckets,
    }


def campaign_pulse_digest(
    campaign_id: str,
    *,
    campaigns_root: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Bounded <=1.8KB digest strictly confined to validated campaign IDs under campaigns_root."""
    eff_root = campaigns_root if campaigns_root is not None else DEFAULT_CAMPAIGNS_ROOT
    store = CampaignStore(str(campaign_id or "").strip(), campaigns_root=eff_root)
    doc = store.load()
    card = build_wave_compaction_card(doc)
    gate = evaluate_termination_gate(doc, repo_root=repo_root)
    sol_summary = {k: v.get("status") for k, v in (doc.get("solRoles") or {}).items()}
    return {
        "ok": True,
        "schema": CAMPAIGN_SCHEMA,
        "campaignId": doc["campaignId"],
        "executionOwner": doc.get("executionOwner", "agy"),
        "subDealer": doc.get("subDealer", "codex"),
        "commandHandoff": campaign_command.command_status(doc),
        "cycleStage": doc.get("cycleStage"),
        "termination": gate,
        "solRoles": sol_summary,
        "compactionCard": card,
    }


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Antigravity Continuous Multi-Wave Main Orchestrator Engine")
    parser.add_argument("--campaigns-root", type=Path, default=DEFAULT_CAMPAIGNS_ROOT)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a continuous multi-wave campaign")
    p_init.add_argument("--campaign", required=True)
    p_init.add_argument("--goal", required=True)
    p_init.add_argument("--acceptance", action="append", required=True)
    p_init.add_argument("--plan", type=Path, help="Optional initial wave plan JSON")

    p_stat = sub.add_parser("status", help="Emit bounded campaign pulse & wave compaction card")
    p_stat.add_argument("--campaign", required=True)

    p_abs = sub.add_parser("absorb-codex", help="Scan and absorb live Codex Sub-Dealer leases and verified deltas")
    p_abs.add_argument("--campaign", required=True)

    p_brief = sub.add_parser("subdealer-brief", help="Emit <1.6KB surgical brief for Codex Desktop Sub-Dealer")
    p_brief.add_argument("--campaign", required=True)
    p_brief.add_argument("--task", required=True)

    p_dir = sub.add_parser("ingest-directive", help="Inject mid-campaign user instruction without losing state")
    p_dir.add_argument("--campaign", required=True)
    p_dir.add_argument("--text", required=True)
    p_dir.add_argument("--action", default="ADD_SCOPE")

    p_req = sub.add_parser("request-command-handoff", help="Freeze new campaign submissions and emit a manual handoff")
    p_req.add_argument("--campaign", required=True)
    p_req.add_argument("--usage-receipt", type=Path, required=True)
    p_req.add_argument("--remote-commit", required=True)
    p_req.add_argument("--safe-boundary", action="store_true")
    p_req.add_argument("--observed-now", action="store_true", help="Use a usage receipt being observed in this invocation")

    p_ack = sub.add_parser(
        "ack-command-handoff", help="Record a local acknowledgement of the exact command handoff")
    p_ack.add_argument("--campaign", required=True)
    p_ack.add_argument("--handoff-id", required=True)
    p_ack.add_argument("--receiver", required=True, choices=("agy", "codex"))
    p_ack.add_argument(
        "--receiver-ref", required=True,
        help="Caller-supplied receiving session or turn reference. This command does not verify a native receipt.")
    p_ack.add_argument("--usage-receipt", type=Path, help="Fresh receiving observation for return to Antigravity")
    p_ack.add_argument("--observed-now", action="store_true")

    p_cancel = sub.add_parser("cancel-command-handoff", help="Cancel an unaccepted handoff by its exact ID")
    p_cancel.add_argument("--campaign", required=True)
    p_cancel.add_argument("--handoff-id", required=True)
    p_cancel.add_argument("--commander", required=True, choices=("agy", "codex"))

    p_wave = sub.add_parser("append-wave", help="Register the next wave under the current command owner")
    p_wave.add_argument("--campaign", required=True)
    p_wave.add_argument("--wave", required=True)
    p_wave.add_argument("--plan", type=Path, required=True)
    p_wave.add_argument("--commander", required=True, choices=("agy", "codex"))

    p_acc = sub.add_parser("fleet-accounting", help="Emit disaggregated 4-axis worker capacity & failure taxonomy")
    p_acc.add_argument("--manifest", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.cmd == "fleet-accounting":
        print(json.dumps(summarize_fleet_accounting(args.manifest), ensure_ascii=False))
        return 0
    store = CampaignStore(args.campaign, campaigns_root=args.campaigns_root)
    if args.cmd == "init":
        tasks = None
        if args.plan and args.plan.is_file():
            raw = json.loads(args.plan.read_text(encoding="utf-8-sig"))
            tasks = raw.get("tasks") if isinstance(raw, dict) else raw
        out = init_campaign(store, goal=args.goal, acceptance=args.acceptance, initial_tasks=tasks)
        print(json.dumps(campaign_pulse_digest(args.campaign, campaigns_root=args.campaigns_root), ensure_ascii=False))
        return 0 if out else 1
    if args.cmd in {"request-command-handoff", "ack-command-handoff", "cancel-command-handoff", "append-wave"}:
        try:
            if args.cmd in {"request-command-handoff", "ack-command-handoff"}:
                from agy_native_policy import capture_current_observation

                now = datetime.now(timezone.utc)
                obs = campaign_command.load_usage_receipt(args.usage_receipt) if args.usage_receipt else None
                if args.observed_now:
                    obs = capture_current_observation(obs, now=now)
                    if obs is None:
                        raise ValueError("current-usage-receipt-required")
            if args.cmd == "request-command-handoff":
                result = campaign_command.request_handoff(
                    store, obs, repo_root=REPO_ROOT, remote_commit=args.remote_commit,
                    safe_boundary=args.safe_boundary, now=now, observed_now=args.observed_now,
                )
            elif args.cmd == "ack-command-handoff":
                result = campaign_command.acknowledge_handoff(
                    store, args.handoff_id, receiver=args.receiver, receiver_ref=args.receiver_ref,
                    repo_root=REPO_ROOT, now=now, observation=obs, observed_now=args.observed_now,
                )
            elif args.cmd == "cancel-command-handoff":
                result = campaign_command.cancel_handoff(store, args.handoff_id, commander=args.commander)
            else:
                plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
                tasks = plan.get("tasks") if isinstance(plan, dict) else plan
                doc = append_followup_wave(store, args.wave, tasks, commander=args.commander)
                result = {"ok": True, "campaignId": doc["campaignId"], "wave": doc["waves"][-1]}
        except (OSError, ValueError, coord.CoordError) as exc:
            print(json.dumps({"ok": False, "status": "HOLD", "reason": str(exc)}))
            return 2
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.cmd == "status":
        print(json.dumps(campaign_pulse_digest(args.campaign, campaigns_root=args.campaigns_root), ensure_ascii=False))
        return 0
    if args.cmd == "absorb-codex":
        print(json.dumps(absorb_codex_deltas(store), ensure_ascii=False))
        return 0
    if args.cmd == "subdealer-brief":
        doc = store.load()
        print(json.dumps(build_codex_subdealer_brief(doc, args.task), ensure_ascii=False))
        return 0
    if args.cmd == "ingest-directive":
        print(json.dumps(ingest_user_directive(store, args.text, action=args.action), ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
