#!/usr/bin/env python3
"""Dynamic Devin (<=20) + SOL 6.2 (<=5) allocator, effort selector, and learner.
Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe. Reads only non-secret model
catalog (`~/.codex/models_cache.json`), CapabilityStore, and redacted traces.
"""
from __future__ import annotations
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.orch.contracts import AgentCapabilityProfile, TaskDescriptor, clamp, now_utc_iso  # noqa: E402
from scripts.orch.dyn.calib_bandit import (  # noqa: E402
    compute_expected_utility,
    estimate_success_probability,
    estimate_time_and_cost,
)
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
SOL62_MODEL = "gpt-6.2-sol"
MAX_DEVIN_WORKERS = 20
MAX_SOL62_TOTAL = 5
CAMPAIGN_MAX_SOL62_TOTAL = 20
FALLBACK_EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max", "ultra")
WORKER_EFFORTS = ("low", "medium", "high", "ultra")
STRATEGY_SCHEMA = "awx.orch.allocation-strategy.v1"
EFFORT_EVIDENCE = "native-effort-and-independent-acceptance-v1"
STRATEGY_REL_PATH = Path("data/agent-handoff/orch-dynamic/allocation_strategy.json")
PATTERN_REUSE_SCHEMA = "awx.orch.pattern-reuse.v1"
PATTERN_REUSE_HALFLIFE_DAYS = 14.0
_PLACEHOLDER_RE = re.compile(r"^(?:|unknown|model_placeholder_[a-z0-9_]+)$", re.I)
_LIMIT_RE = re.compile(
    r"(?:\b(?:401|403|429)\b|rate[_-]?limit(?:ed|_no_replay)?|usage[_-]?limit|"
    r"auth[_-]?(?:failed|no[_-]retry|hold)|account_cooldown_wait|model_cooldown_wait|"
    r"free_recovery_wait|provider_http_(?:401|403|429)|stop_no_retry)",
    re.I,
)
_POLLUTION_RE = re.compile( r"(?:hot_loop_detected|identical_error_loop|tool_repeat_streak|scope_drift|" r"unread_token_burn|context_pollution|context_overflow|context.length.exceeded|" r"context.window.exceeded|prompt.too.long)", re.I, )
_ARCH_HINT_RE = re.compile(
    r"\b(?:architect(?:ure)?|root\s*cause|cross[-_ ](?:script|service|module))\b|아키텍처|복합 원인",
    re.I,
)
_TASK_CLASSES: tuple[str, ...] = ( "research_web", "analysis_readonly", "doc_config_edit", "python_script_edit", "general_edit", "multi_file_edit", "orch_core_edit", "java_core_edit", )
def is_placeholder_model(name: Any) -> bool:
    """Return True when a model label is empty, unknown, or a synthetic placeholder."""
    text = str(name or "").strip()
    return bool(_PLACEHOLDER_RE.fullmatch(text))
def _codex_home_dir(codex_home: Path | None = None) -> Path:
    if codex_home is not None: return Path(codex_home)
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
def read_supported_efforts( model: str = SOL62_MODEL, codex_home: Path | None = None, *, fallback: tuple[str, ...] = FALLBACK_EFFORTS, ) -> tuple[str, ...]:
    """Read supported reasoning effort tiers from ~/.codex/models_cache.json (read-only)."""
    cache_path = _codex_home_dir(codex_home) / "models_cache.json"
    try:
        if cache_path.is_symlink() or not cache_path.is_file() or cache_path.stat().st_size > 8 * 1024 * 1024: return fallback
        doc = json.loads(cache_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return fallback
    rows = doc.get("models") if isinstance(doc, dict) else None
    if not isinstance(rows, list): return fallback
    for row in rows:
        if not isinstance(row, dict) or row.get("slug") != model: continue
        levels = row.get("supported_reasoning_levels")
        if not isinstance(levels, list): continue
        parsed: list[str] = []
        for item in levels:
            eff = str(item.get("effort") if isinstance(item, dict) else item or "").strip().lower()
            if eff and eff not in parsed:
                parsed.append(eff)
        if parsed: return tuple(parsed)
    return fallback
def _clamp_effort(desired: str, supported: tuple[str, ...]) -> str:
    if desired in supported: return desired
    order = ("low", "medium", "high", "xhigh", "max", "ultra")
    idx = order.index(desired) if desired in order else 2
    for delta in range(len(order)):
        for sign in (-1, 1):
            pos = idx + sign * delta
            if 0 <= pos < len(order) and order[pos] in supported: return order[pos]
    return supported[0] if supported else "high"
def _base_effort_and_reason( desc: TaskDescriptor, *, repeated_failures: int, downstream_unblock: int, ) -> tuple[str, str]:
    tclass = desc.task_class
    complex_scope = (desc.difficulty == "high" or tclass in ("java_core_edit", "orch_core_edit") or len(desc.allowed_paths) >= 2 or bool(_ARCH_HINT_RE.search(f"{desc.title} {desc.goal}")))
    if repeated_failures >= 2 and (complex_scope or desc.priority == 0): return "ultra", "repeated_failure_on_complex_or_critical_work"
    if complex_scope or desc.priority == 0 or downstream_unblock >= 2: return "high", "complex_critical_or_high_unblock"
    if repeated_failures >= 2: return "high", "repeated_failure_escalation"
    if desc.difficulty == "low" and repeated_failures == 0 and downstream_unblock == 0: return "low", "narrow_low_difficulty"
    return "medium", "standard_analysis_or_verification"
def _apply_strategy_effort_bias( effort: str, reason: str, tclass: str, *, role: str, repeated_failures: int, strategy: dict[str, Any] | None, ) -> tuple[str, str]:
    if (not isinstance(strategy, dict) or strategy.get("effortEvidence") != EFFORT_EVIDENCE or role == "sol-verifier" or repeated_failures > 0 or effort not in ("low", "medium")): return effort, reason
    policies = strategy.get("effortPolicies") if isinstance(strategy.get("effortPolicies"), dict) else {}
    eff_map = policies.get(f"{role}:{tclass}", {})
    cur = eff_map.get(effort) if isinstance(eff_map, dict) else None
    if isinstance(cur, dict) and float(cur.get("obs") or 0) >= 3 and float(cur.get("reworkRate") or 0.0) >= 0.35: return WORKER_EFFORTS[WORKER_EFFORTS.index(effort) + 1], f"{reason}+learned_step_up"
    if effort == "medium":
        low_stat = eff_map.get("low") if isinstance(eff_map, dict) else None
        if isinstance(low_stat, dict) and float(low_stat.get("obs") or 0) >= 3:
            rework = low_stat.get("reworkRate")
            if float(low_stat.get("acceptRate") or 0.0) >= 0.90 and rework is not None and float(rework) <= 0.10: return "low", f"{reason}+learned_step_down"
    return effort, reason
def select_sol62_reasoning_effort( task: dict[str, Any] | TaskDescriptor, *, role: str = "sol-architect", repeated_failures: int = 0, downstream_unblock: int = 0, active_codex: int = 0, cpu_percent: float = 0.0, strategy: dict[str, Any] | None = None, codex_home: Path | None = None, ) -> dict[str, Any]:
    """Select dynamic SOL 6.2 reasoning effort while keeping model fixed at gpt-6.2-sol."""
    raw = dict(task or {}) if not isinstance(task, TaskDescriptor) else None
    desc = task if raw is None else TaskDescriptor.normalize(raw)
    if raw is not None and not raw.get("difficulty") and desc.task_class == "analysis_readonly":
        desc.difficulty = "medium"
    rep = max(int(repeated_failures or 0), int(desc.repeated_failures or 0))
    supported = read_supported_efforts(SOL62_MODEL, codex_home=codex_home, fallback=())
    effort, reason = _base_effort_and_reason( desc, repeated_failures=rep, downstream_unblock=int(downstream_unblock or 0), )
    effort, reason = _apply_strategy_effort_bias( effort, reason, desc.task_class, role=role, repeated_failures=rep, strategy=strategy, )
    # Pool admission handles host pressure. Preserve the selected quality floor and never
    # select Ultra merely because another tier is missing from the catalog.
    compatible = tuple(level for level in WORKER_EFFORTS if level in supported and WORKER_EFFORTS.index(level) >= WORKER_EFFORTS.index(effort) and (level != "ultra" or effort == "ultra"))
    final_effort = compatible[0] if compatible else effort
    if final_effort != effort:
        reason += "+catalog_adjustment"
    return {"model": SOL62_MODEL, "effort": final_effort, "requestedEffort": effort, "supportedEfforts": list(supported), "catalogVerified": final_effort in supported, "reason": reason, "resourceClamped": False}
def _parse_utc(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text: return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
def should_defer_for_devin_recovery( candidate: dict[str, Any], devin_capacity: dict[str, Any] | None, now_epoch: float | None = None, ) -> bool:
    """Defer low-priority cooldown leaf tasks when Devin recovery is <=120s away."""
    cap = devin_capacity if isinstance(devin_capacity, dict) else {}
    if int(cap.get("effectiveModelCap") or 0) > 0: return False
    elig = candidate.get("eligibility") if isinstance(candidate.get("eligibility"), dict) else {}
    fclass = str(candidate.get("failureClass") or elig.get("failureClass") or "")
    if fclass != "PROVIDER_LIMIT_OR_COOLDOWN": return False
    pri = int(candidate.get("priority") if candidate.get("priority") is not None else 2)
    unblock = int(candidate.get("downstreamUnblockCount") or 0)
    if pri < 2 or unblock > 0: return False
    adm = cap.get("admission") if isinstance(cap.get("admission"), dict) else {}
    due = _parse_utc(adm.get("dueUtc") or cap.get("cooldownUntilUtc"))
    if due is None: return False
    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    rem = due.timestamp() - now_ts
    return 0.0 < rem <= 120.0
def compute_sol62_pool_budget( candidates: list[dict[str, Any]], *, in_flight_sol_workers: int = 0, devin_capacity: dict[str, Any] | None = None, free_ram_gb: float = 16.0, cpu_percent: float = 0.0, disk_busy_percent: float = 0.0, active_codex: int = 0, max_sol_total: int = MAX_SOL62_TOTAL, reserve_verifier_slots: int = 1, global_codex_cap: int = 20, ) -> dict[str, Any]:
    """Size SOL 6.2 workers dynamically within <=5 default or <=20 when explicitly expanded."""
    req_total = int(max_sol_total or MAX_SOL62_TOTAL)
    ceiling = CAMPAIGN_MAX_SOL62_TOTAL if req_total > MAX_SOL62_TOTAL else MAX_SOL62_TOTAL
    total_cap = max(1, min(ceiling, req_total))
    reserve = min(total_cap - 1, max(1, int(reserve_verifier_slots or 1))) if total_cap >= 2 else 0
    max_worker_ceiling = max(0, total_cap - reserve)
    n_elig = len(candidates)
    n_critical = sum(1 for c in candidates if int(c.get("priority") if c.get("priority") is not None else 2) == 0 or int(c.get("downstreamUnblockCount") or 0) >= 2 or int(c.get("repeatedFailures") or 0) >= 2)
    devin_eff = int((devin_capacity or {}).get("effectiveModelCap") or 0)
    if n_elig == 0:
        demand_target = 0
    elif total_cap > MAX_SOL62_TOTAL:
        demand_target = min(max_worker_ceiling, max(1, n_elig))
    elif devin_eff >= 5:
        demand_target = 1 if n_critical <= 1 else min(2, n_critical)
    elif devin_eff >= 1:
        demand_target = 3 if n_critical >= 3 else min(2, max(1, n_critical or 1))
    else:
        demand_target = 1 if n_elig == 1 else (2 if n_elig <= 3 and n_critical <= 1 else ( 4 if n_elig >= 4 and n_critical >= 2 and float(free_ram_gb) >= 20.0 and float(cpu_percent) < 85.0 else 3))
    ram_slots = max(0, int(float(free_ram_gb) // 4.0))
    cpu_cap = 1 if float(cpu_percent) >= 92.0 else (2 if float(cpu_percent) >= 87.0 else max_worker_ceiling)
    disk_cap = 1 if float(disk_busy_percent or 0.0) >= 92.0 else (2 if float(disk_busy_percent or 0.0) >= 85.0 else max_worker_ceiling)
    eff_global_cap = max(int(global_codex_cap), total_cap) if total_cap > MAX_SOL62_TOTAL else int(global_codex_cap)
    gate_headroom = max(0, eff_global_cap - int(active_codex) - reserve)
    worker_limit = max(0, min(max_worker_ceiling, demand_target, ram_slots, cpu_cap, disk_cap, gate_headroom))
    available = max(0, worker_limit - int(in_flight_sol_workers or 0))
    return { "maxSolTotal": total_cap, "reservedVerifierSlots": reserve, "maxWorkerCeiling": max_worker_ceiling, "demandTargetWorkers": demand_target, "workerLimit": worker_limit, "inFlightSolWorkers": int(in_flight_sol_workers or 0), "availableWorkerSlots": available, "devinEffectiveCap": devin_eff, "nEligible": n_elig, "nCritical": n_critical, }
def classify_devin_worker_state( worker: dict[str, Any], status_row: dict[str, Any] | None = None, telemetry: dict[str, Any] | None = None, devin_capacity: dict[str, Any] | None = None, *, pid_alive: bool | None = None, stall_sec: float = 300.0, startup_grace_sec: float = 420.0, sustain_sec: float = 120.0, max_replacements: int = 1, ) -> dict[str, Any]:
    """Distinguish normal silent computation/queue wait from pollution, limits, and faults."""
    s = status_row if isinstance(status_row, dict) else {}
    t = telemetry if isinstance(telemetry, dict) else {}
    state = str(s.get("state") or worker.get("state") or "UNKNOWN").upper()
    reason = str(s.get("reason") or worker.get("blockerReason") or worker.get("reason") or "").strip()
    verdict = str(s.get("verdict") or worker.get("verdict") or "").upper()
    combined = f"{reason} {verdict}"
    cap_val = int((devin_capacity or {}).get("effectiveModelCap") or 0)
    started = bool(s.get("started") if "started" in s else worker.get("started"))
    alive = pid_alive if pid_alive is not None else t.get("process_alive")
    idle = float(t.get("idle_seconds") or s.get("idleSeconds") or 0.0)
    steps = int(t.get("total_steps") or 0)
    export_present = bool(t.get("export_present"))
    hold_sec = float(s.get("holdSeconds") or worker.get("holdSeconds") or 0.0)
    rep_cnt = int(worker.get("replaceCount") or 0)
    signals = [str(x) for x in (t.get("signals") or [])]
    if t.get("hot_loop_detected"):
        signals.append("hot_loop_detected")
    if state == "DONE" and (s.get("accepted") is True or worker.get("accepted") is True):
        return {"category": "TERMINAL_DONE", "action": "KEEP_ACCEPTED", "reason": "verified_done", "retryDevin": False, "signals": []}
    if state in ("UNKNOWN", "DELIVERY_UNKNOWN") or any(k in combined.lower() for k in ("delivery_unknown", "native_start_unobserved", "awaiting_late_publication", "registration_id_unconfirmed")):
        return {"category": "AMBIGUOUS_DELIVERY", "action": "RECONCILE_DELIVERY_UNKNOWN", "reason": reason or "delivery_unknown", "retryDevin": False, "signals": signals}
    if _LIMIT_RE.search(combined) or (cap_val == 0 and not started and alive is not True and state in ("READY", "PENDING", "FAILED", "BLOCKED")):
        return {"category": "PROVIDER_RATE_LIMIT_OR_AUTH", "action": "FALLBACK_SOL62", "reason": reason or "provider_limit", "retryDevin": False, "signals": signals}
    if _POLLUTION_RE.search(combined) or t.get("hot_loop_detected") or (steps >= 95 and (t.get("normalized_cache_pct") or 100.0) < 45.0):
        if alive is True:
            return {"category": "CONTEXT_POLLUTION", "action": "WAIT_LIVE_EXIT", "reason": "polluted_pid_alive", "retryDevin": False, "signals": signals}
        if cap_val > 0 and rep_cnt < max(1, int(max_replacements)):
            return {"category": "CONTEXT_POLLUTION", "action": "COMPACT_FRESH_DEVIN", "reason": "compact_and_respawn", "retryDevin": True, "signals": signals}
        return {"category": "CONTEXT_POLLUTION", "action": "FALLBACK_SOL62", "reason": "pollution_escalate_sol", "retryDevin": False, "signals": signals}
    if state == "RUNNING" and (alive is True or (alive is None and started and "exited" not in reason.lower())):
        if idle <= stall_sec or (not export_present and steps == 0 and idle <= startup_grace_sec):
            return {"category": "NORMAL_COMPUTING", "action": "WAIT_IN_FLIGHT", "reason": "silent_healthy_computing", "retryDevin": False, "signals": signals}
        if alive is None and "exited" not in reason.lower():
            return {"category": "AMBIGUOUS_DELIVERY", "action": "RECONCILE_DELIVERY_UNKNOWN", "reason": f"pid_unconfirmed_stall_{int(idle)}s", "retryDevin": False, "signals": [*signals, f"live_stall_{int(idle)}s"]}
        return {"category": "EXECUTION_FAULT", "action": "WAIT_LIVE_EXIT" if alive is True else "FALLBACK_SOL62", "reason": f"live_stall_{int(idle)}s", "retryDevin": False, "signals": [*signals, f"live_stall_{int(idle)}s"]}
    if state in ("PENDING", "QUEUED", "DISPATCHING") and hold_sec < sustain_sec and cap_val > 0:
        return {"category": "NORMAL_QUEUE_WAIT", "action": "WAIT_IN_FLIGHT", "reason": "queued_admission_wait", "retryDevin": False, "signals": signals}
    if state == "FAILED" and rep_cnt == 0 and cap_val > 0 and "registration" not in reason.lower() and "exited_unverified" not in reason.lower():
        return {"category": "EXECUTION_FAULT", "action": "COMPACT_FRESH_DEVIN", "reason": reason or state, "retryDevin": True, "signals": signals}
    return {"category": "EXECUTION_FAULT", "action": "FALLBACK_SOL62", "reason": reason or state or "execution_fault", "retryDevin": False, "signals": signals}
def _rec_get(rec: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in rec and rec.get(name) is not None:
            return rec.get(name)
    return default
def _reuse_attempt_id(value: Any) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None
def _reuse_verified(rec: dict[str, Any]) -> bool:
    state = str(rec.get("state") or "").upper()
    outcome = str(rec.get("outcome") or "").lower()
    status = str(_rec_get(rec, "acceptanceStatus", "acceptance_status", default="")).upper()
    accepted = rec.get("accepted")
    verifier = _rec_get(rec, "verifierPassed", "verifier_passed")
    if state == "NEEDS_CONFIRM" or (outcome and outcome != "ok") or verifier is False or accepted is False:
        return False
    if status and status != "PASS":
        return False
    independent_verifier = "verifier" in str(rec.get("role") or "").lower() or rec.get("independentVerification") is True
    return bool(verifier is True or (accepted is True and status == "PASS") or (outcome == "ok" and independent_verifier))
def _reuse_context(rec: dict[str, Any]) -> dict[str, str]:
    paths = _rec_get(rec, "allowed_paths", "allowedPaths", default=[]) or []
    if not isinstance(paths, (list, tuple)):
        paths = []
    def canon(*names: str) -> str:
        val = str(_rec_get(rec, *names, default="unknown") or "unknown").strip().lower()
        return val or "unknown"
    bucket = str(_rec_get(rec, "path_bucket", "pathBucket", default="") or "").strip().lower()
    if not bucket:
        bucket = "none" if not paths else ("single" if len(paths) == 1 else "multi")
    context = { "task_class": canon("task_class", "taskClass"), "capability": canon("capability"), "access": canon("access"), "surface": canon("surface"), "path_bucket": bucket, "verifier_surface": canon("verifier_surface", "verifierSurface"), }
    context["patternKey"] = "|".join(context[k] for k in ("task_class", "capability", "access", "surface", "path_bucket", "verifier_surface"))
    return context
def _reuse_flags(rec: dict[str, Any]) -> tuple[float, dict[str, bool]]:
    def boolean(*names: str) -> bool | None:
        val = _rec_get(rec, *names)
        return val if type(val) is bool else None
    explicit_low = boolean("lowRework", "low_rework")
    zero_counts = not any(int(_rec_get(rec, k, default=0) or 0) for k in ("replaceCount", "replace_count", "fallbackCount", "fallback_count", "repeatedFailures", "repeated_failures", "scope_drift_count"))
    clean = not any(bool(rec.get(k)) for k in ("hot_loop", "hot_loop_detected", "error_loop", "identical_error_loop"))
    low = explicit_low if explicit_low is not None else bool(zero_counts and clean)
    explicit_browser = boolean("browserVerified", "browser_verified")
    surfaces = " ".join(str(_rec_get(rec, k, default="") or "").lower() for k in ("surface", "verifier_surface", "verifierSurface", "capability"))
    evidence = bool(rec.get("evidence_ref") or rec.get("evidenceRefs") or rec.get("evidence_refs"))
    browser = explicit_browser if explicit_browser is not None else bool(evidence and any(x in surfaces for x in ("browser", "ui", "gui")))
    root = bool(_rec_get(rec, "rootCauseFixed", "root_cause_fixed", "regressionPassed", default=False))
    full_root = bool(_rec_get(rec, "rootCauseIndependentVerified", "independentVerifierPassed", "noRecurrence", default=False))
    quality = 1.0 + (0.8 if low else 0.0) + (1.2 if browser else 0.0) + ((1.5 if full_root else 0.75) if root else 0.0)
    return quality, {"lowRework": low, "browserVerified": browser, "rootCauseFixed": root}
def _reuse_arm_ids(rec: dict[str, Any]) -> list[str]:
    arms: list[str] = []
    def add(kind: str, value: Any) -> None:
        text = str(value or "").strip()
        if not text:
            return
        arm = text if re.match(r"^(?:tool|provider|executor|skill):", text) else f"{kind}:{text}"
        if arm not in arms:
            arms.append(arm)
    tools = rec.get("selected_tools") if isinstance(rec.get("selected_tools"), list) else []
    for item in tools:
        add("tool", item)
    for key in ("tool", "tool_id", "toolId"):
        add("tool", rec.get(key))
    for key in ("provider", "provider_id", "providerId"):
        add("provider", rec.get(key))
    for key in ("skill", "skill_id", "skillId"):
        add("skill", rec.get(key))
    for key in ("executor", "actual_model", "requested_model"):
        add("executor", rec.get(key))
    return arms
def _finish_reuse_bucket(bucket: dict[str, Any]) -> None:
    n_eff = float(bucket.get("effectiveWins") or 0.0)
    quality = float(bucket.get("quality") or 0.0)
    confidence = n_eff / (n_eff + 3.0) if n_eff > 0 else 0.0
    bucket["confidence"] = round(confidence, 4)
    bucket["positiveBoost"] = round(min(18.0, 8.0 * math.log1p(quality) * confidence), 4)
    bucket["effectiveWins"] = round(n_eff, 4)
    bucket["quality"] = round(quality, 4)
def _empty_pattern_reuse() -> dict[str, Any]:
    return {"schema": PATTERN_REUSE_SCHEMA, "halfLifeDays": PATTERN_REUSE_HALFLIFE_DAYS, "updatedAtUtc": now_utc_iso(), "receiptsRead": 0, "verifiedReceipts": 0, "duplicateReceiptsSkipped": 0, "unverifiedReceiptsSkipped": 0, "arms": {}, "patterns": {}}
def _collect_pattern_reuse(traces_dir: Path | None, now: datetime | None = None) -> dict[str, Any]:
    now_dt = now or datetime.now(timezone.utc)
    out = _empty_pattern_reuse()
    if traces_dir is None or not Path(traces_dir).is_dir(): return out
    counted: set[tuple[str, int]] = set()
    verified_receipts = 0
    arms: dict[str, Any] = {}
    for tf in sorted(Path(traces_dir).glob("*/trace.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]:
        try:
            lines = tf.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                rec = json.loads(line) if line.strip() else None
            except ValueError:
                continue
            if not isinstance(rec, dict): continue
            run_id, attempt = rec.get("run_id"), _reuse_attempt_id(rec.get("attempt_id"))
            if not isinstance(run_id, str) or not run_id or attempt is None: continue
            out["receiptsRead"] += 1
            key = (run_id, attempt)
            if key in counted:
                out["duplicateReceiptsSkipped"] += 1
                continue
            counted.add(key)
            if not _reuse_verified(rec): out["unverifiedReceiptsSkipped"] += 1; continue
            verified_receipts += 1
            quality, flags = _reuse_flags(rec)
            ts = _parse_utc(str(_rec_get(rec, "observedAtUtc", "observed_at_utc", "ts", default="") or ""))
            age_days = max(0.0, (now_dt - ts).total_seconds() / 86400.0) if ts else 0.0
            weight = 0.5 ** (age_days / PATTERN_REUSE_HALFLIFE_DAYS)
            context = _reuse_context(rec)
            refs = rec.get("evidenceRefs") or rec.get("evidence_refs") or ([rec.get("evidence_ref")] if rec.get("evidence_ref") else [])
            refs = [str(x) for x in refs if str(x or "").strip()][:5]
            for arm_id in _reuse_arm_ids(rec):
                arm = arms.setdefault(arm_id, {"armId": arm_id, "verifiedWins": 0, "effectiveWins": 0.0, "quality": 0.0, "evidenceRefs": [], "contexts": {}})
                ctx = arm["contexts"].setdefault(context["patternKey"], {"patternKey": context["patternKey"], "context": {k: v for k, v in context.items() if k != "patternKey"}, "verifiedWins": 0, "effectiveWins": 0.0, "quality": 0.0, "evidenceRefs": [], **flags})
                for bucket in (arm, ctx):
                    bucket["verifiedWins"] += 1
                    bucket["effectiveWins"] += weight
                    bucket["quality"] += quality * weight
                    for ref in refs:
                        if ref not in bucket["evidenceRefs"] and len(bucket["evidenceRefs"]) < 5:
                            bucket["evidenceRefs"].append(ref)
    out["verifiedReceipts"] = verified_receipts
    patterns: dict[str, Any] = {}
    for arm_id, arm in arms.items():
        contexts = list(arm["contexts"].values())
        for ctx in contexts:
            _finish_reuse_bucket(ctx)
        _finish_reuse_bucket(arm)
        arm["contexts"] = {c["patternKey"]: c for c in sorted(contexts, key=lambda c: (c["positiveBoost"], c["quality"]), reverse=True)[:10]}
        for key, ctx in arm["contexts"].items():
            pat = patterns.setdefault(key, {"patternKey": key, "context": ctx["context"], "arms": {}})
            pat["arms"][arm_id] = {k: ctx[k] for k in ("positiveBoost", "quality", "effectiveWins", "verifiedWins", "evidenceRefs")}
    out["arms"] = dict(sorted(arms.items(), key=lambda kv: kv[1]["positiveBoost"], reverse=True)[:50])
    out["patterns"] = patterns
    return out
def _collect_effort_policies(traces_dir: Path | None) -> dict[str, dict[str, dict[str, Any]]]:
    if traces_dir is None or not Path(traces_dir).is_dir():
        return {}
    buckets: dict[tuple[str, str], list[tuple[bool, float]]] = {}
    counted: set[tuple[str, int]] = set()
    for tf in sorted(Path(traces_dir).glob("*/trace.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]:
        try:
            lines = tf.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if (not isinstance(rec, dict) or rec.get("actual_model") != SOL62_MODEL or rec.get("requested_model") != SOL62_MODEL or type(rec.get("accepted")) is not bool):
                continue
            eff = rec.get("observed_reasoning_effort")
            task_class = rec.get("task_class")
            run_id, attempt_id = rec.get("run_id"), rec.get("attempt_id")
            if (eff not in WORKER_EFFORTS or task_class not in _TASK_CLASSES or not isinstance(run_id, str) or not run_id or type(attempt_id) is not int):
                continue
            key = run_id, attempt_id
            if key in counted:
                continue
            counted.add(key)
            role = str(rec.get("role") or "general")
            dur = float(rec.get("duration_ms") or 0) / 1000.0
            buckets.setdefault((f"{role}:{task_class}", eff), []).append((rec["accepted"], dur))
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for (role, eff), rows in buckets.items():
        n = len(rows)
        succ = sum(1 for ok, _ in rows if ok)
        durs = sorted(d for _, d in rows if d > 0)
        out.setdefault(role, {})[eff] = { "obs": n, "acceptRate": round(succ / n, 4), "reworkRate": round((n - succ) / n, 4), "durP50Sec": round(durs[len(durs) // 2], 2) if durs else None, }
    return out
def _eval_agent_for_class( prof: AgentCapabilityProfile, tclass: str, ) -> dict[str, Any]:
    access = "read-only" if tclass in ("research_web", "analysis_readonly") else "edit"
    diff = "low" if tclass in ("doc_config_edit", "research_web", "analysis_readonly") else ( "high" if tclass in ("java_core_edit", "orch_core_edit", "multi_file_edit") else "medium" )
    n_paths = 4 if tclass == "multi_file_edit" else (0 if access == "read-only" else 1)
    desc = TaskDescriptor( worker="strat-eval", title=tclass, goal=f"Evaluate {tclass}", access=access, priority=1 if access == "edit" else 2, difficulty=diff, task_class=tclass, allowed_paths=tuple(f"p{i}.py" for i in range(n_paths)), )
    prob = estimate_success_probability(prof, desc, prior_support_used=(access == "edit"))
    tc = estimate_time_and_cost(prof, desc)
    ev = compute_expected_utility(desc, prob["p_effective"], tc["est_total_sec"], tc["est_tokens"], prof.rework_rate, 0.0)
    return { "agentId": prof.agent_id, "effectiveN": round(prof.effective_n, 2), "acceptRate": round(prof.posterior_accept_mean(), 4), "availability": round(prof.cooldown_survival_mean(), 4), "durP50Sec": round(tc["est_exec_p50_sec"], 2), "reworkRate": round(prof.rework_rate, 4), "expectedUtility": round(ev, 4), }
def derive_allocation_strategy( store: CapabilityStore, traces_dir: Path | None = None, ) -> dict[str, Any]:
    """Build reusable Devin vs SOL 6.2 routing strategy from empirical CapabilityStore & traces."""
    devin_id, sol_id = "devin:swe-2-1-max", f"codex:{SOL62_MODEL}"
    task_classes: dict[str, Any] = {}
    for tc in _TASK_CLASSES:
        d_prof = store.get_profile(devin_id, tc)
        s_prof = store.get_profile(sol_id, tc)
        if is_placeholder_model(d_prof.model) or is_placeholder_model(s_prof.model):
            continue
        d_eval = _eval_agent_for_class(d_prof, tc)
        s_eval = _eval_agent_for_class(s_prof, tc)
        sol_wins = ( s_eval["effectiveN"] >= 3.0 and ( (s_eval["expectedUtility"] - d_eval["expectedUtility"] >= 8.0 and d_eval["reworkRate"] >= 0.35) or (tc == "orch_core_edit" and s_eval["acceptRate"] - d_eval["acceptRate"] >= 0.15) ) )
        rec_exec = "sol-6.2" if sol_wins else "devin"
        reason = "empirical_sol62_advantage" if sol_wins else "devin_primary_cost_and_throughput"
        eff = select_sol62_reasoning_effort({"task_class": tc, "access": "read-only" if tc in ("research_web", "analysis_readonly") else "edit"})["effort"]
        task_classes[tc] = { "recommendedPrimary": rec_exec, "reason": reason, "defaultSolEffort": eff, "devin": d_eval, "sol62": s_eval, }
    return { "schema": STRATEGY_SCHEMA, "updatedAtUtc": now_utc_iso(), "models": {"devinPrimary": "swe-2-1-max", "sol62": SOL62_MODEL}, "taskClasses": task_classes, "effortEvidence": EFFORT_EVIDENCE, "effortPolicies": _collect_effort_policies(traces_dir), "patternReuse": _collect_pattern_reuse(traces_dir), }
def save_allocation_strategy(strategy: dict[str, Any], out_path: Path) -> Path:
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(strategy, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, p)
    finally:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
    return p
def load_allocation_strategy(repo_root: Path = ROOT, strategy_path: Path | None = None) -> dict[str, Any]:
    path = Path(strategy_path) if strategy_path else (Path(repo_root) / STRATEGY_REL_PATH)
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        return doc if isinstance(doc, dict) and doc.get("schema") == STRATEGY_SCHEMA else {}
    except (OSError, ValueError, TypeError):
        return {}
def refresh_allocation_strategy(store: CapabilityStore, *, repo_root: Path = ROOT, out_path: Path | None = None) -> dict[str, Any]:
    strategy = derive_allocation_strategy(store, traces_dir=Path(repo_root) / "var" / "fleet-traces")
    save_allocation_strategy(strategy, Path(out_path) if out_path else (Path(repo_root) / STRATEGY_REL_PATH))
    return strategy
def plan_devin_recovery_reallocation(ready_tasks: list[dict[str, Any]], devin_capacity: dict[str, Any] | None, *, strategy: dict[str, Any] | None = None, in_flight_sol: int = 0) -> dict[str, Any]:
    """Re-balance READY tasks between recovered Devin slots and specialist SOL 6.2."""
    eff_cap = max(0, min(MAX_DEVIN_WORKERS, int((devin_capacity or {}).get("effectiveModelCap") or 0)))
    tc_map = (strategy or {}).get("taskClasses") if isinstance(strategy, dict) else {}
    devin_candidates: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    sol_candidates: list[dict[str, Any]] = []
    for raw in ready_tasks:
        desc = TaskDescriptor.normalize(raw)
        rec = ((tc_map or {}).get(desc.task_class) or {}).get("recommendedPrimary")
        needs_sol = int(desc.repeated_failures) >= 2 or (rec == "sol-6.2" and desc.difficulty == "high" and desc.priority == 0)
        if eff_cap == 0 or (needs_sol and int(in_flight_sol) < 3):
            sol_candidates.append(raw)
        else:
            diff_rank = {"low": 0, "medium": 1, "high": 2}.get(desc.difficulty, 1)
            progress_rank = 0 if (raw.get("priorAttempt") or raw.get("contextCheckpoint")) else 1
            devin_candidates.append(((desc.priority, diff_rank, progress_rank, desc.worker), raw))
    devin_candidates.sort(key=lambda pair: pair[0])
    ordered_devin = [pair[1] for pair in devin_candidates]
    return {"devinEffectiveCap": eff_cap, "routeToDevin": ordered_devin[:eff_cap], "waitQueue": ordered_devin[eff_cap:], "routeToSol62": sol_candidates}
def order_specs_for_devin_recovery(specs: list[tuple[str, dict[str, Any]]], jobs: dict[str, Any], dependencies: dict[str, dict[str, str]], devin_recovery_state: dict[str, Any] | None, strategy: dict[str, Any] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Order READY specs so recovered Devin picks optimal tasks while keeping active SOL undisturbed."""
    if not (devin_recovery_state or {}).get("recovered"):
        return specs
    tc_map = (strategy or {}).get("taskClasses") if isinstance(strategy, dict) else {}
    def _key(pair: tuple[str, dict[str, Any]]) -> tuple[int, int, int, int, int]:
        name, spec = pair
        job = jobs.get(name) or {}
        if job.get("stage") != "READY":
            return (9, 9, 9, 9, int(spec.get("index") or 0))
        desc = TaskDescriptor.normalize(spec)
        rec = ((tc_map or {}).get(desc.task_class) or {}).get("recommendedPrimary")
        sol_pref = 1 if (rec == "sol-6.2" and desc.difficulty == "high") else 0
        diff_rank = {"low": 0, "medium": 1, "high": 2}.get(desc.difficulty, 1)
        has_ckpt = 0 if (job.get("priorAttempt") or job.get("contextCheckpoint")) else 1
        return (int(desc.priority), sol_pref, has_ckpt, diff_rank, int(spec.get("index") or 0))
    return sorted(specs, key=_key)
