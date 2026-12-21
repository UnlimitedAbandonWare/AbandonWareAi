#!/usr/bin/env python3
"""Baseline failure analysis and 6-KPI quantifier for Devin -> SOL 6.2 fallback."""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
import hashlib
from itertools import combinations
import json
import math
import os
from pathlib import Path
import posixpath
import re
import statistics
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools"
DEFAULT_SUB_RUNS = TOOLS_ROOT / "devin-sub" / "runs"
DEFAULT_FLEET_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-fleet"
DEFAULT_TRACE_DIR = REPO_ROOT / "var" / "fleet-traces"
DEFAULT_CODEX_SESSIONS = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".codex" / "sessions"

KST = dt.timezone(dt.timedelta(hours=9))
_FAILURE_TOKEN_RE = re.compile(
    r"(rate[_-]?limit(?:ed|_no_replay)?|\b401\b|\b403\b|\b429\b|"
    r"DELIVERY_UNKNOWN|REGISTRATION_HOLD|STOP_NO_RETRY|EXITED_UNVERIFIED|"
    r"NEEDS_CONFIRM|free_recovery_wait|free_capacity_wait|fallback_exited|"
    r"work_scope_preimage_changed|sub_registration_owner_exited|live_stall)",
    re.I,
)


def parse_timestamp(value: Any) -> float | None:
    """Parse KST strings, ISO timestamps, or epoch seconds to UTC epoch."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if value > 1e8 and math.isfinite(value) else None
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith(" KST"):
        try:
            parsed = dt.datetime.strptime(raw[:-4].strip(), "%Y-%m-%d %H:%M:%S")
            return parsed.replace(tzinfo=KST).timestamp()
        except ValueError:
            return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * pct))))
    return round(ordered[idx], 3)


def _latency_summary(values: list[float]) -> dict[str, Any]:
    clean = [round(v, 3) for v in values if isinstance(v, (int, float)) and v >= 0]
    if not clean:
        return {"count": 0, "meanSec": None, "medianSec": None, "p95Sec": None}
    return {
        "count": len(clean),
        "meanSec": round(sum(clean) / len(clean), 3),
        "medianSec": round(statistics.median(clean), 3),
        "p95Sec": _percentile(clean, 0.95),
    }


def _exact_latency_summary(durations):
    return {**_latency_summary(list(durations.values())),
            "timingCohortSha256": hashlib.sha256("\n".join(sorted(durations)).encode()).hexdigest()
            if durations else None}


def _legacy_latency_summary(values, run_ids):
    summary = _latency_summary(values)
    cohort = None
    if run_ids and None not in run_ids and summary["count"] == len(run_ids) == len(set(run_ids)):
        cohort = hashlib.sha256(json.dumps(sorted(run_ids)).encode()).hexdigest()
    return {**summary, "timingCohortSha256": cohort}


def _rate(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 2)


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


_FAILED_VERDICTS = {"FAIL", "FAILED", "REJECTED", "BLOCK"}
_CONFLICTING_VERDICT = "conflict"


def _merge_verdict(first, second):
    """Keep explicit conflicts sticky across further or missing observations."""
    if first is None or first == second:
        return second
    return first if second is None else _CONFLICTING_VERDICT


def _verification_verdict(rec: dict[str, Any]):
    def review_verdict(review):
        if type(review) is bool:
            return review
        if isinstance(review, dict):
            verdict = str(review.get("verdict") or "").upper()
            if review.get("ok") is False or verdict in _FAILED_VERDICTS:
                return False
            if review.get("ok") is True and verdict == "PASS" and review.get("independentSession") is not False:
                return True
        return None

    accepted = None
    if str(rec.get("acceptanceStatus") or "").upper() in _FAILED_VERDICTS:
        accepted = False
    v2 = rec.get("sol2Verification")
    review = rec.get("independentVerification")
    verdict = review_verdict(review)
    if isinstance(v2, dict) and v2:
        sol_verdict = review_verdict(v2)
        # The SOL2 receipt owns a pass when present. An explicit review failure still applies.
        return _merge_verdict(accepted, _merge_verdict(
            sol_verdict, False if verdict is False else None,
        ))
    if review is not None:
        return _merge_verdict(accepted, verdict)
    for entry in rec.get("verifies") or []:
        if not isinstance(entry, dict) or entry.get("state") != "DONE":
            continue
        status = str(entry.get("acceptanceStatus") or "").upper()
        if status in _FAILED_VERDICTS:
            accepted = _merge_verdict(accepted, False)
        elif status == "PASS" and entry.get("accepted") is True:
            accepted = _merge_verdict(accepted, True)
    return accepted


def _merge_attempt(receipts, attempt_id, verdict):
    receipts[attempt_id] = _merge_verdict(receipts.get(attempt_id), verdict)


def _accepted_tasks(tasks, sol_attempts):
    accepted = 0
    for task_id, attempts in tasks.items():
        if not isinstance(attempts, dict):
            attempts = {task_id: attempts}
        accepted += any(
            outcome is True and sol_attempts.get(attempt_id, True) is True
            for attempt_id, outcome in attempts.items()
        )
    return accepted


def _execution_interval(record, row):
    if row.get("nativeStarted") is False and row.get("alternateStarted") is False:
        if row.get("terminal") is True or row.get("state") in ("PENDING", "DISPATCHING"):
            return ()
    binding = record.get("workBinding")
    if not isinstance(binding, dict) or not binding.get("contextSha256") or not binding.get("scopePreimages"):
        return None
    start = parse_timestamp(row.get("startedAt"))
    end = parse_timestamp(row.get("endedAt"))
    run = row.get("dispatchRunId")
    if row.get("nativeStarted") is not True or not isinstance(run, str) or not run or not start or not end or end <= start:
        return None
    digest = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    return (digest, run, start, end)


def _duplicate_executions(records, rows):
    """Count comparable logical tasks and those with distinct overlapping runs."""
    groups = {}
    for rid, rec in records.items():
        if rec.get("purpose") not in (None, "execute"):
            continue
        task = rec.get("workIdentity")
        key = ("work", task) if isinstance(task, str) and task else ("registration", rid)
        interval = _execution_interval(rec, rows.get(rid, {})) if key[0] == "work" else None
        groups.setdefault(key, []).append(interval)
    judgable = {}
    duplicates = 0
    for key, intervals in groups.items():
        observed = [interval for interval in intervals if interval]
        if not observed or None in intervals:
            continue
        judgable[key] = sorted({interval[0] for interval in observed})
        duplicates += any(
            first[0] == second[0] and first[1] != second[1]
            and max(first[2], second[2]) < min(first[3], second[3])
            for first, second in combinations(observed, 2)
        )
    cohort = [[*key, versions] for key, versions in sorted(judgable.items())]
    return {"duplicates": duplicates, "judgable": len(cohort), "missing": len(groups) - len(cohort),
            "cohortSha256": hashlib.sha256(json.dumps(cohort).encode()).hexdigest()}


def _registration_evidence(record, status):
    data = {**record, **{key: value for key, value in status.items() if value is not None}}
    fallback = data.get("fallback")
    alternate = bool(data.get("fallbackProvider") or (isinstance(fallback, dict) and fallback.get("provider")))
    alternate_observed = alternate or data.get("alternateStarted") is True
    alternate = (alternate_observed if alternate_observed or type(data.get("alternateStarted")) is bool
                 or "fallbackProvider" in status or "fallbackProvider" in record else None)
    state = data.get("state")
    state_observed = isinstance(state, str) and state not in ("", "UNKNOWN")
    returned = data.get("returned") if type(data.get("returned")) is bool else None
    started = data.get("nativeStarted") if type(data.get("nativeStarted")) is bool else None
    reviewed = bool(data.get("sol2Verification") or data.get("verifies")) or (
        data.get("independentVerification") is not None
    )
    verdict = _verification_verdict(data) if reviewed else None
    accepted = verdict is True if verdict is not None else None
    return {
        "started": started,
        "queued": state in ("PENDING", "DISPATCHING") if state_observed else None,
        "launchFailed": not alternate and state in ("FAILED", "BLOCKED")
        if started is False and state_observed else None,
        "returned": returned if not alternate else None,
        "independentlyAccepted": accepted if not alternate else None,
        "alternate": alternate,
        "alternateReturned": returned if alternate else None,
        "alternateAccepted": accepted if alternate else None,
    }


def _merge_registration_evidence(ledger, progress):
    """Join compatible observations, retaining unknown for contradictory flags."""
    if ledger.get("statusAmbiguous"):
        return _registration_evidence({}, {})
    merged = {}
    for field in ledger.keys() | progress.keys():
        first, second = ledger.get(field), progress.get(field)
        merged[field] = first if second is None else second if first in (None, second) else None
    alternate = merged["alternate"]
    conflicting_provider = alternate is None and all(row.get("alternate") is not None for row in (ledger, progress))
    if alternate is True or conflicting_provider:
        merged["returned"] = merged["independentlyAccepted"] = None
    if conflicting_provider:
        merged["alternateReturned"] = merged["alternateAccepted"] = None
    if merged["started"] is not False or alternate is True:
        merged["launchFailed"] = None
    for acceptance, delivery in (("independentlyAccepted", "returned"), ("alternateAccepted", "alternateReturned")):
        if merged[acceptance] is True and merged[delivery] is not True:
            merged[acceptance] = None
    return merged


def _exact_status_observations(records, rows):
    unique, ambiguous = {}, set()
    for row in rows or ():
        run_id = row.get("run_id") if isinstance(row, dict) else None
        if not isinstance(run_id, str) or run_id not in records:
            continue
        if run_id in unique or run_id in ambiguous:
            ambiguous.add(run_id)
            unique.pop(run_id, None)
        else:
            unique[run_id] = row
    return unique, ambiguous


def summarize_exact_status(records, rows, now):
    """One observation per registration. Unknown timing and outcomes stay uncovered."""
    unique, ambiguous = _exact_status_observations(records, rows)
    return _summarize_exact_observations(records, unique, ambiguous, now)


def _summarize_exact_observations(records, unique, ambiguous, now):
    by_id = {rid: row for rid, row in unique.items()
             if isinstance(row.get("state"), str) and row["state"] not in ("", "UNKNOWN")}
    lanes: dict[str, Counter] = {}
    difficulty: dict[str, Counter] = {}
    waits = {}
    accepted_ends = {}
    pending_ages = []
    hold_classes: Counter = Counter()
    from scripts.orch.dyn.resilience_governor import classify_failure

    for run_id, rec in records.items():
        row = by_id.get(run_id)
        if row is None:
            continue
        lane = row.get("fallbackProvider") or "devin"
        if lane not in ("devin", "sol", "junie", "grok", "mcp_cli"):
            lane = "other"
        level = rec.get("difficulty")
        if level not in {"low", "medium", "high"}:
            level = "unknown"
        counts = lanes.setdefault(lane, Counter())
        strata = difficulty.setdefault(f"{lane}/{level}", Counter())
        created = parse_timestamp(rec.get("createdAt"))
        started = parse_timestamp(row.get("startedAt"))
        ended = parse_timestamp(row.get("endedAt"))
        for bucket in (counts, strata):
            bucket["registered"] += 1
            for stage in ("started", "returned", "accepted"):
                bucket[stage] += row.get(stage) is True
        if row.get("started") is True and created and started and started >= created:
            waits[run_id] = started - created
        if row.get("accepted") is True and created and ended and ended >= created:
            accepted_ends[run_id] = ended - created
        if row.get("state") == "PENDING" and created and now >= created:
            pending_ages.append(now - created)
        if row.get("state") not in {"DONE", "RUNNING"}:
            kind = classify_failure(row)["failureClass"]
            if kind != "NONE":
                hold_classes[kind] += 1
    started = sum(bucket["started"] for bucket in lanes.values())
    returned = sum(bucket["returned"] for bucket in lanes.values())
    accepted = sum(bucket["accepted"] for bucket in lanes.values())
    native_start = {
        "reported": sum(type(row.get("nativeStarted")) is bool for row in by_id.values()),
        "confirmed": sum(row.get("nativeStarted") is True for row in by_id.values()),
    }
    return {
        "requested": len(records), "observed": len(by_id), "ambiguousRunIds": len(ambiguous),
        "cohortSha256": hashlib.sha256("\n".join(sorted(records)).encode()).hexdigest(),
        "nativeStartEvidence": native_start,
        "nativeStartPerRegistrationPct": (
            _rate(native_start["confirmed"], len(records)) if native_start["reported"] else None
        ),
        "returnedPerStartedPct": _rate(returned, started),
        "acceptedPerRegistrationPct": _rate(accepted, len(records)),
        "acceptedPerReturnedPct": _rate(accepted, returned),
        "returnedPerRegistrationPct": _rate(returned, len(records)) if by_id else None,
        "nativeStartUnobserved": len(records) - native_start["reported"],
        "duplicateExecutions": _duplicate_executions(records, by_id),
        "byProvider": lanes, "byProviderAndDifficulty": difficulty,
        "queueToStartSec": _exact_latency_summary(waits),
        "intakeToEndSecForAccepted": _exact_latency_summary(accepted_ends),
        "pendingAgeSec": _latency_summary(pending_ages), "holdClasses": hold_classes,
    }


def exact_status_reader(run_ids):
    """Use the installed queue's passive, exact-ID view on explicit request."""
    import subprocess

    bridge = TOOLS_ROOT / "devin-sub" / "devin_sub.py"
    rows = []
    for start in range(0, len(run_ids), 40):
        args = [arg for rid in run_ids[start:start + 40] for arg in ("--run-id", rid)]
        try:
            result = subprocess.run([sys.executable, "-B", str(bridge), "status", *args],
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=25)
            reply = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        rows.extend(reply.get("runs", []) if isinstance(reply, dict) else [])
    return rows


def analyze_sub_runs(sub_runs_dir: Path = DEFAULT_SUB_RUNS, limit: int = 300, status_reader=None,
                     run_ids=()) -> dict[str, Any]:
    """Summarize recent devin-sub runs, failure causes, and fallback outcomes."""
    if not sub_runs_dir.is_dir():
        return {"total": 0, "states": {}, "failureCauses": {}, "records": []}
    if run_ids:
        files = [sub_runs_dir / rid / "sub-run.json" for rid in dict.fromkeys(run_ids)]
    else:
        files = sorted(sub_runs_dir.glob("*/sub-run.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not run_ids and limit > 0:
        files = files[:limit]
    states: Counter[str] = Counter()
    causes: Counter[str] = Counter()
    failure_classes: Counter[str] = Counter()
    fb_providers: Counter[str] = Counter()
    try:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from scripts.orch.dyn import resilience_governor as _gov
    except ImportError:
        _gov = None
    accepted = 0
    sol_accepted = set()
    native_launched = 0
    native_failed = 0
    native_pre_start_failed = 0
    native_post_start_failed = 0
    failover_latencies: list[float] = []
    completion_durations: list[float] = []
    failover_run_ids = []
    completion_run_ids = []
    rework_count = 0
    exact_records = dict.fromkeys(run_ids, {})
    registration = {}
    sol_receipts = {}

    for sf in files:
        rec = _load_json(sf)
        if not rec or rec.get("dryRun"):
            continue
        if rec.get("id") == sf.parent.name and rec.get("purpose") in (None, "execute"):
            exact_records[rec["id"]] = rec
            registration[rec["id"]] = _registration_evidence(rec, {})
        st = str(rec.get("state") or "UNKNOWN").upper()
        reason = str(rec.get("reason") or "")
        states[st] += 1
        is_accepted = st == "DONE" and rec.get("accepted") is True and rec.get("acceptanceStatus") == "PASS"
        if st not in ("DONE", "RUNNING") and reason:
            causes[f"{st}:{reason}"] += 1
        elif st in ("FAILED", "BLOCKED", "DELIVERY_UNKNOWN", "EXITED_UNVERIFIED"):
            causes[f"{st}:unspecified"] += 1
        if _gov is not None and st not in ("DONE", "RUNNING"):
            fc = _gov.classify_failure(rec).get("failureClass") or "NONE"
            if fc != "NONE":
                failure_classes[fc] += 1

        fb = rec.get("fallback") if isinstance(rec.get("fallback"), dict) else None
        timing_id = f"ledger:{sf.parent.name}" if rec.get("id") == sf.parent.name else None
        created_ts = parse_timestamp(rec.get("createdAt"))
        started_ts = parse_timestamp(rec.get("startedAt"))
        ended_ts = parse_timestamp(rec.get("endedAt"))
        if started_ts and ended_ts and ended_ts >= started_ts:
            completion_durations.append(ended_ts - started_ts)
            completion_run_ids.append(timing_id)

        if fb:
            prov = str(fb.get("provider") or "unknown")
            fb_providers[prov] += 1
            claimed_ts = parse_timestamp(fb.get("claimedAt"))
            if created_ts and claimed_ts and claimed_ts >= created_ts:
                failover_latencies.append(claimed_ts - created_ts)
                failover_run_ids.append(timing_id)
            if prov == "sol":
                attempt_id = rec.get("id") or f"ledger:{sf.parent.name}"
                _merge_attempt(sol_receipts, attempt_id, _verification_verdict(rec))
                if is_accepted:
                    sol_accepted.add(attempt_id)
        else:
            native_start = rec.get("nativeStarted")
            # Old ledger rows only recorded a start timestamp. A PID or run directory
            # may belong to the wrapper, and explicit evidence takes precedence.
            if native_start is True or (type(native_start) is not bool and started_ts is not None):
                native_launched += 1
                if st in ("FAILED", "BLOCKED", "EXITED_UNVERIFIED") or reason == "rate_limit_no_replay":
                    native_failed += 1
                    native_post_start_failed += 1
            elif st not in ("PENDING", "DISPATCHING", "QUEUED") and (
                st in ("BLOCKED", "DELIVERY_UNKNOWN", "FAILED") or reason in (
                    "free_recovery_wait", "free_capacity_wait", "account_cooldown_wait",
                    "model_cooldown_wait", "sub_registration_owner_exited", "native_dedupe_unconfirmed",
                )
            ):
                native_failed += 1
                if native_start is False and st != "DELIVERY_UNKNOWN":
                    native_pre_start_failed += 1

        if is_accepted and (not fb or prov != "sol"):
            accepted += 1
        if rec.get("replaces") or rec.get("fallbackHistory"):
            rework_count += 1

    accepted += sum(sol_receipts[rid] not in (False, _CONFLICTING_VERDICT) for rid in sol_accepted)
    total = sum(states.values())
    native_den = native_launched + native_failed - native_post_start_failed
    exact = None
    if status_reader:
        status_rows = status_reader(list(exact_records))
        unique, ambiguous = _exact_status_observations(exact_records, status_rows)
        exact = _summarize_exact_observations(
            exact_records, unique, ambiguous, dt.datetime.now(dt.timezone.utc).timestamp(),
        )
        for rid, rec in exact_records.items():
            if rid in ambiguous:
                registration[rid] = {"statusAmbiguous": True}
                continue
            row = unique.get(rid, {})
            registration[rid] = _registration_evidence(rec, row if row.get("state") != "UNKNOWN" else {})
    return {
        "total": total,
        "states": dict(states),
        "accepted": accepted,
        "failureCauses": dict(causes.most_common(25)),
        "failureClassBreakdown": dict(failure_classes.most_common(12)),
        "fallbackProviders": dict(fb_providers),
        "nativeLaunched": native_launched,
        "nativeFailedOrBlocked": native_failed,
        "nativePreStartFailedOrBlocked": native_pre_start_failed,
        "nativePostStartFailed": native_post_start_failed,
        "nativeDenominator": native_den,
        "solAttempts": len(sol_receipts),
        "solVerifiedPass": sum(value is True for value in sol_receipts.values()),
        "solAttemptEvidence": sol_receipts,
        "registrationEvidence": registration,
        "duplicateExecutions": _duplicate_executions(exact_records, exact_records),
        "reworkCount": rework_count,
        **({"exactStatus": exact} if exact is not None else {}),
        "failoverLatenciesSec": failover_latencies,
        "completionDurationsSec": completion_durations,
        "failoverLatencyRunIds": failover_run_ids,
        "completionDurationRunIds": completion_run_ids,
    }


def analyze_fleet_manifests(fleet_dir: Path = DEFAULT_FLEET_DIR, limit: int = 25) -> dict[str, Any]:
    """Summarize .fleet-progress.json and legacy manifest states and SOL fallback runs."""
    if not fleet_dir.is_dir():
        return {"manifests": 0, "jobs": 0, "stages": {}, "blockers": {}}
    files = sorted(fleet_dir.glob("*.fleet-progress.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if limit > 0:
        files = files[:limit]

    stages: Counter[str] = Counter()
    blockers: Counter[str] = Counter()
    total_jobs = 0
    duplicate_risk = 0
    affected_jobs = set()
    eligible_edits = set()
    registration = {}
    sol_receipts = {}
    final_jobs = {}
    rework = 0
    recovered_holds = 0
    failover_latencies: list[float] = []
    completion_durations: list[float] = []
    failover_run_ids = []
    completion_run_ids = []

    for mf in files:
        doc = _load_json(mf)
        if not doc:
            continue
        jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
        seen_paths: dict[str, set[str]] = {}
        for jname, job in jobs.items():
            if not isinstance(job, dict):
                continue
            total_jobs += 1
            stg = str(job.get("stage") or "UNKNOWN").upper()
            stages[stg] += 1
            rid = job.get("run_id")
            prior = job.get("priorAttempt")
            original_id = prior.get("run_id") if isinstance(prior, dict) else None
            job_key = original_id or rid or f"manifest:{mf.name}:{jname}"
            if isinstance(original_id, str) and original_id:
                registration.setdefault(original_id, _registration_evidence({}, {}))
            if isinstance(rid, str) and rid:
                native = job.get("nativeDevin")
                if not isinstance(native, dict) or native.get("run_id") != rid:
                    native = {}
                registration.setdefault(rid, _registration_evidence({}, native))
            br = str(job.get("blockerReason") or job.get("reason") or "")
            if br:
                if stg == "PASS":
                    recovered_holds += 1
                else:
                    blockers[f"{stg}:{br[:60]}"] += 1
            is_sol = job.get("executor") == "sol62_fallback" or isinstance(job.get("solFallback"), dict)
            attempt_id = rid or job_key
            stage_verdict = {"PASS": True, "FAIL": False}.get(stg)
            _merge_attempt(final_jobs.setdefault(job_key, {}), attempt_id, stage_verdict)
            if job.get("priorAttempt") or job.get("replacementHistory") or int(job.get("replaceCount") or 0) > 0:
                rework += 1
            if is_sol:
                verdict = _verification_verdict(job)
                if stg != "PASS" and verdict is True:
                    verdict = None
                _merge_attempt(sol_receipts, attempt_id, _merge_verdict(
                    verdict, False if stage_verdict is False else None,
                ))
                sf = job.get("solFallback") if isinstance(job.get("solFallback"), dict) else {}
                timing_id = f"fleet:{rid}" if isinstance(rid, str) and rid else None
                lat = sf.get("failoverLatencySec")
                if isinstance(lat, (int, float)) and lat >= 0:
                    failover_latencies.append(float(lat))
                    failover_run_ids.append(timing_id)
                dur = sf.get("totalDurationSec") or sf.get("durationSec")
                if isinstance(dur, (int, float)) and dur >= 0:
                    completion_durations.append(float(dur))
                    completion_run_ids.append(timing_id)
            if job.get("access") == "edit" and stg in ("ACTIVE", "SUBMITTING", "UNOBSERVED"):
                paths = job.get("allowed_paths")
                if isinstance(paths, list):
                    for path in paths:
                        if not isinstance(path, str) or not path.strip():
                            continue
                        key = posixpath.normpath(path.strip().replace("\\", "/")).casefold()
                        if key != ".":
                            seen_paths.setdefault(key, set()).add(job_key)
                            eligible_edits.add(job_key)
        for owners in seen_paths.values():
            if len(owners) > 1:
                duplicate_risk += len(owners) - 1
                affected_jobs.update(owners)

    return {
        "manifests": len(files),
        "jobs": total_jobs,
        "stages": dict(stages),
        "blockers": dict(blockers.most_common(20)),
        "accepted": _accepted_tasks(final_jobs, sol_receipts),
        "solAttempts": len(sol_receipts),
        "solVerifiedPass": sum(value is True for value in sol_receipts.values()),
        "solAttemptEvidence": sol_receipts,
        "registrationEvidence": registration,
        "finalTaskEvidence": final_jobs,
        "duplicateRiskCount": duplicate_risk,
        "pathOverlapAffectedJobs": len(affected_jobs),
        "pathOverlapEligibleJobs": len(eligible_edits),
        "reworkCount": rework,
        "recoveredHoldCount": recovered_holds,
        "failoverLatenciesSec": failover_latencies,
        "completionDurationsSec": completion_durations,
        "failoverLatencyRunIds": failover_run_ids,
        "completionDurationRunIds": completion_run_ids,
    }


def analyze_codex_sessions(sessions_dir: Path = DEFAULT_CODEX_SESSIONS, limit: int = 30) -> dict[str, Any]:
    """Scan recent Codex Desktop session JSONLs for redacted failure token counts."""
    if not sessions_dir.is_dir():
        return {"scannedSessions": 0, "devinSessions": 0, "tokenCounts": {}}
    files = sorted(sessions_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if limit > 0:
        files = files[:limit]
    counts: Counter[str] = Counter()
    coordination: Counter[str] = Counter()
    devin_sessions = 0
    opened = cut = 0
    for sf in files:
        try:
            with sf.open("rb") as stream:
                start = max(0, stream.seek(0, os.SEEK_END) - 1048576)
                stream.seek(start)
                if start:
                    stream.readline(1048576)
                    cut += 1
                raw = stream.read(1048576)
        except OSError:
            continue
        opened += 1
        text = raw.decode("utf-8", errors="replace")
        for line in text.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            payload = event.get("payload") if isinstance(event, dict) else None
            if not isinstance(payload, dict):
                continue
            name = str(payload.get("name") or "").rsplit("__", 1)[-1]
            if event.get("type") == "compacted":
                coordination["compactions"] += 1
            elif payload.get("type") == "function_call":
                if name in {"devin_sub_status", "agy_fleet_pulse"}:
                    coordination["directQueueObservations"] += 1
                elif name in {"devin_sub_wait", "devin_sub_wait_batch", "wait", "wait_agent", "sleep"}:
                    coordination["directWaitCalls"] += 1
        if "devin" not in text.lower():
            continue
        devin_sessions += 1
        for m in _FAILURE_TOKEN_RE.finditer(text):
            counts[m.group(1).lower()] += 1
    return {
        "scannedSessions": len(files),
        "openedSessions": opened, "tailCutSessions": cut, "maxBytesPerFile": 1048576,
        "devinSessions": devin_sessions,
        "tokenCounts": dict(counts.most_common(20)),
        "coordination": dict(coordination),
    }


def analyze_traces(trace_dir: Path = DEFAULT_TRACE_DIR, limit: int = 25) -> dict[str, Any]:
    """Summarize var/fleet-traces/*/trace.json outcomes and durations."""
    if not trace_dir.is_dir():
        return {"traceFiles": 0, "records": 0, "outcomes": {}, "roles": {}}
    files = sorted(trace_dir.glob("*/trace.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if limit > 0:
        files = files[:limit]
    outcomes: Counter[str] = Counter()
    roles: Counter[str] = Counter()
    durations: list[float] = []
    for tf in files:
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
            if not isinstance(rec, dict):
                continue
            outcomes[str(rec.get("outcome") or "unknown")] += 1
            roles[str(rec.get("role") or "unknown")] += 1
            dms = rec.get("duration_ms")
            if isinstance(dms, (int, float)) and dms > 0:
                durations.append(float(dms) / 1000.0)
    return {
        "traceFiles": len(files),
        "records": sum(outcomes.values()),
        "outcomes": dict(outcomes),
        "roles": dict(roles),
        "durationSec": _latency_summary(durations),
    }


def _registration_kpis(registration):
    registered = len(registration)
    started = sum(row["started"] is True for row in registration.values())
    queued = sum(row["queued"] is True for row in registration.values())
    failed = sum(row["launchFailed"] is True for row in registration.values())
    start_observed = sum(row["started"] is not None for row in registration.values())
    returned = sum(row["returned"] is True for row in registration.values())
    return_observed = sum(row["returned"] is not None for row in registration.values())
    accepted = sum(row["independentlyAccepted"] is True for row in registration.values())
    acceptance_observed = sum(row["independentlyAccepted"] is not None for row in registration.values())
    return {
        "devinLaunchSuccessRatePct": _rate(started, registered) if start_observed else None,
        "devinLaunchFailureRatePct": _rate(failed, registered) if start_observed else None,
        "devinReplyPerRegistrationPct": _rate(returned, registered) if return_observed else None,
        "devinAcceptancePerRegistrationPct": _rate(accepted, registered) if acceptance_observed else None,
        "devinAcceptancePerReplyPct": _rate(accepted, returned) if acceptance_observed else None,
        "devinRegistrationCounts": {
            "registered": registered, "queued": queued, "started": started,
            "startUnobserved": registered - start_observed, "returned": returned,
            "returnUnobserved": registered - return_observed, "independentlyAccepted": accepted,
            "acceptanceUnobserved": registered - acceptance_observed,
            "cohortSha256": hashlib.sha256("\n".join(sorted(registration)).encode()).hexdigest(),
        },
        "alternateDeliveryCounts": {
            "registered": sum(row["alternate"] is True for row in registration.values()),
            "returned": sum(row["alternateReturned"] is True for row in registration.values()),
            "independentlyAccepted": sum(row["alternateAccepted"] is True for row in registration.values()),
        },
    }


def _sol_attempt_counts(sub_summary, fleet_summary):
    attempts = {}
    counts = Counter()
    for summary in (sub_summary, fleet_summary):
        receipts = summary.get("solAttemptEvidence")
        if receipts is None:
            counts["attempts"] += int(summary.get("solAttempts") or 0)
            counts["verifiedPass"] += int(summary.get("solVerifiedPass") or 0)
        else:
            for key, verdict in receipts.items():
                _merge_attempt(attempts, key, verdict)
    counts["attempts"] += len(attempts)
    counts["verifiedPass"] += sum(value is True for value in attempts.values())
    return dict(counts), attempts


def _execution_kpis(sub_summary, fleet_summary):
    exact = sub_summary.get("exactStatus") or {}
    compared = exact.get("duplicateExecutions") or sub_summary.get("duplicateExecutions") or {
        "duplicates": 0, "judgable": 0, "missing": 0,
    }
    progress_only = set(fleet_summary.get("registrationEvidence", {})) - set(sub_summary.get("registrationEvidence", {}))
    counts = {**compared, "missing": compared["missing"] + len(progress_only)}
    affected = fleet_summary.get("pathOverlapAffectedJobs", 0)
    eligible = fleet_summary.get("pathOverlapEligibleJobs", 0)
    return {
        "duplicateExecCounts": counts,
        "duplicateExecRatePct": _rate(counts["duplicates"], counts["judgable"]),
        "pathOverlapCounts": {"affected": affected, "eligible": eligible},
        "pathOverlapImpactRatePct": _rate(affected, eligible),
    }


def compute_kpis(
    sub_summary: dict[str, Any],
    fleet_summary: dict[str, Any],
    trace_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute the 6 canonical KPIs from sub-run and fleet-progress summaries."""
    ledger = sub_summary.get("registrationEvidence", {})
    progress = fleet_summary.get("registrationEvidence", {})
    registration = {rid: _merge_registration_evidence(ledger.get(rid, {}), progress.get(rid, {}))
                    for rid in ledger.keys() | progress.keys()}
    total_sub = int(sub_summary.get("total") or 0)
    done_sub = int((sub_summary.get("states") or {}).get("DONE") or 0)

    sol_counts, sol_attempts = _sol_attempt_counts(sub_summary, fleet_summary)
    for rid, verdict in sol_attempts.items():
        if rid in registration and verdict in (False, _CONFLICTING_VERDICT):
            registration[rid]["alternateAccepted"] = False if verdict is False else None

    fleet_jobs = int(fleet_summary.get("jobs") or 0)
    total_jobs = fleet_jobs or total_sub
    acceptance_source = fleet_summary if fleet_jobs else sub_summary
    accepted_jobs = int(acceptance_source.get("accepted") or 0)
    if final_jobs := fleet_summary.get("finalTaskEvidence"):
        remaining = {rid: row for rid, row in registration.items()
                     if rid not in progress}
        total_jobs = len(final_jobs) + len(remaining)
        accepted_jobs = _accepted_tasks(final_jobs, sol_attempts) + sum(
            (row["independentlyAccepted"] is True or row["alternateAccepted"] is True)
            and sol_attempts.get(rid) not in (False, _CONFLICTING_VERDICT)
            for rid, row in remaining.items()
        )
    sub_rework = int(sub_summary.get("reworkCount") or 0)
    fleet_rework = int(fleet_summary.get("reworkCount") or 0)
    sub_rework_pct = _rate(sub_rework, total_sub)
    manifest_rework_pct = _rate(fleet_rework, fleet_jobs)
    combined_rework_den = total_sub + fleet_jobs
    primary_rework_pct = _rate(sub_rework + fleet_rework, combined_rework_den)

    failover = fleet_summary if fleet_summary.get("failoverLatenciesSec") else sub_summary
    completions = list(fleet_summary.get("completionDurationsSec") or []) + list(sub_summary.get("completionDurationsSec") or [])
    completion_ids = list(fleet_summary.get("completionDurationRunIds") or []) + list(sub_summary.get("completionDurationRunIds") or [])

    return {
        **_registration_kpis(registration),
        "devinRunCompletionRatePct": _rate(done_sub, total_sub),
        "sol62FallbackSuccessRatePct": _rate(sol_counts["verifiedPass"], sol_counts["attempts"]),
        "sol62FallbackCounts": sol_counts,
        "failoverLatencySec": _legacy_latency_summary(
            failover.get("failoverLatenciesSec") or [], failover.get("failoverLatencyRunIds") or [],
        ),
        "totalCompletionSec": _legacy_latency_summary(completions, completion_ids),
        **_execution_kpis(sub_summary, fleet_summary),
        "reworkRatePct": primary_rework_pct,
        "subRunReworkRatePct": sub_rework_pct,
        "manifestReworkRatePct": manifest_rework_pct,
        "finalAcceptanceRatePct": _rate(accepted_jobs, total_jobs),
        "acceptanceCounts": {"accepted": accepted_jobs, "total": total_jobs},
        "traceSummary": trace_summary or {},
    }


def build_report(
    *,
    sub_runs_dir: Path = DEFAULT_SUB_RUNS,
    fleet_dir: Path = DEFAULT_FLEET_DIR,
    trace_dir: Path = DEFAULT_TRACE_DIR,
    sessions_dir: Path = DEFAULT_CODEX_SESSIONS,
    sub_limit: int = 300,
    fleet_limit: int = 25,
    session_limit: int = 30,
    status_reader=None,
    run_ids=(),
) -> dict[str, Any]:
    """Collect full baseline or post-improvement snapshot across all data sources."""
    sub = analyze_sub_runs(sub_runs_dir, limit=sub_limit, status_reader=status_reader, run_ids=run_ids)
    fleet = analyze_fleet_manifests(fleet_dir, limit=fleet_limit)
    traces = analyze_traces(trace_dir, limit=fleet_limit)
    codex_sess = analyze_codex_sessions(sessions_dir, limit=session_limit)
    kpis = compute_kpis(sub, fleet, traces)
    detail_keys = {"failoverLatenciesSec", "completionDurationsSec",
                   "failoverLatencyRunIds", "completionDurationRunIds",
                   "solAttemptEvidence", "registrationEvidence", "finalTaskEvidence"}
    return {
        "schema": "awx.fleet-fallback-metrics.v1",
        "generatedAtUtc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kpis": kpis,
        "subRuns": {k: v for k, v in sub.items() if k not in detail_keys},
        "fleetManifests": {k: v for k, v in fleet.items() if k not in detail_keys},
        "codexSessions": codex_sess,
    }


def compare_metrics(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare legacy KPIs and exact observations when both reports have them."""
    bk = before.get("kpis") or before
    ak = after.get("kpis") or after

    def delta(key: str) -> dict[str, Any]:
        bv, av = bk.get(key), ak.get(key)
        diff = round(av - bv, 2) if isinstance(bv, (int, float)) and isinstance(av, (int, float)) else None
        return {"before": bv, "after": av, "delta": diff}

    def lat_delta(key: str, field: str = "medianSec") -> dict[str, Any]:
        prior, current = bk.get(key) or {}, ak.get(key) or {}
        bv, av = prior.get(field), current.get(field)
        cohort = prior.get("timingCohortSha256")
        # Older aggregate-only callers provided no timing identities.
        legacy_aggregates = all("timingCohortSha256" not in data for data in (prior, current))
        same_cohort = bool(cohort and cohort == current.get("timingCohortSha256"))
        diff = None
        if ((legacy_aggregates or same_cohort)
                and isinstance(bv, (int, float)) and isinstance(av, (int, float))):
            diff = round(av - bv, 3)
        return {"before": bv, "after": av, "delta": diff}

    dup = delta("duplicateExecRatePct")
    prior_execution = bk.get("duplicateExecCounts") or {}
    next_execution = ak.get("duplicateExecCounts") or {}
    if (not prior_execution.get("cohortSha256")
        or prior_execution.get("cohortSha256") != next_execution.get("cohortSha256")):
        dup["delta"] = None
    for label, counts in (("before", prior_execution), ("after", next_execution)):
        if not counts:
            dup[label] = None
    prior_registration = bk.get("devinRegistrationCounts") or {}
    next_registration = ak.get("devinRegistrationCounts") or {}

    def registration_delta(key, coverage):
        values = delta(key)
        if (not prior_registration.get("cohortSha256")
            or prior_registration.get("cohortSha256") != next_registration.get("cohortSha256")
            or prior_registration.get(coverage) != 0 or next_registration.get(coverage) != 0):
            values["delta"] = None
        return values

    comparison = {
        "schema": "awx.fleet-fallback-comparison.v1",
        "generatedAtUtc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kpis": {
            "devinLaunchSuccessRatePct": registration_delta("devinLaunchSuccessRatePct", "startUnobserved"),
            "devinLaunchFailureRatePct": registration_delta("devinLaunchFailureRatePct", "startUnobserved"),
            "devinReplyPerRegistrationPct": registration_delta("devinReplyPerRegistrationPct", "returnUnobserved"),
            "devinAcceptancePerRegistrationPct": registration_delta("devinAcceptancePerRegistrationPct", "acceptanceUnobserved"),
            "sol62FallbackSuccessRatePct": delta("sol62FallbackSuccessRatePct"),
            "failoverLatencyMedianSec": lat_delta("failoverLatencySec", "medianSec"),
            "totalCompletionMedianSec": lat_delta("totalCompletionSec", "medianSec"),
            "duplicateExecRatePct": dup,
            "reworkRatePct": delta("reworkRatePct"),
            "finalAcceptanceRatePct": delta("finalAcceptanceRatePct"),
        },
        "before": bk,
        "after": ak,
    }
    prior_exact = (before.get("subRuns") or {}).get("exactStatus")
    next_exact = (after.get("subRuns") or {}).get("exactStatus")
    if prior_exact and next_exact:
        same_cohort = prior_exact["cohortSha256"] == next_exact["cohortSha256"]
        full_coverage = all(row["requested"] > 0 and row["observed"] == row["requested"]
                            for row in (prior_exact, next_exact))

        def exact_delta(prior, current):
            change = None
            if same_cohort and full_coverage and prior is not None and current is not None:
                change = round(current - prior, 3)
            return {"before": prior, "after": current, "delta": change}

        def latency_delta(key):
            prior, current = prior_exact[key], next_exact[key]
            cohort = prior.get("timingCohortSha256")
            comparable = bool(cohort and cohort == current.get("timingCohortSha256"))
            row = exact_delta(prior.get("medianSec"), current.get("medianSec"))
            if not comparable:
                row["delta"] = None
            return {**row, "sameTimingCohort": comparable,
                    "beforeCount": prior.get("count"), "afterCount": current.get("count")}

        rates = {key: exact_delta(prior_exact.get(key), next_exact.get(key))
                 for key in ("nativeStartPerRegistrationPct", "returnedPerStartedPct",
                             "acceptedPerRegistrationPct", "acceptedPerReturnedPct")}
        if any((row.get("nativeStartEvidence") or {}).get("reported") != row["requested"]
               for row in (prior_exact, next_exact)):
            rates["nativeStartPerRegistrationPct"]["delta"] = None
        comparison["exactStatus"] = {
            "sameRegistrationCohort": same_cohort,
            "beforeCoverage": {key: prior_exact[key] for key in ("requested", "observed", "cohortSha256")},
            "afterCoverage": {key: next_exact[key] for key in ("requested", "observed", "cohortSha256")},
            "ratesPct": rates,
            "stageCounts": {stage: exact_delta(*[
                sum(lane.get(stage, 0) for lane in row["byProvider"].values()) for row in (prior_exact, next_exact)
            ]) for stage in ("started", "returned", "accepted")},
            "latencyMedianSec": {key: latency_delta(key)
                                 for key in ("queueToStartSec", "intakeToEndSecForAccepted")},
        }
    return comparison


NATIVE_MODES = ("standalone", "orchestrator", "managed-cli")
NATIVE_EFFORTS = ("low", "medium", "high", "extra", "ultra", "max")
NATIVE_EFFORT_FIELDS = (("effort", "observedEffort"), ("executorEffort", "observedExecutorEffort"))
NATIVE_MEASURES = ("elapsedSec", "queueSec", "terminalSuccessPct", "interferenceCount",
                   "delegations", "avoidableDelegations", "reworkCount", "retryCount",
                   "penaltyDelaySec", "chargeMicros", "acceptedPerUsd", "acceptedPerWorkHour")


def _native_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _native_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}", value) is not None


def _native_observation(row, arm):
    if row.get("status") not in ("ACCEPTED", "FAILED", "RETURNED"):
        return False, False
    attested = (_native_hash(row.get("receiptSha256")) and _native_hash(row.get("basisSha256"))
                and row.get("observedModel") == arm["model"] and row.get("observedMode") == arm["mode"]
                and row.get("observedExecutor") == arm.get("executor")
                and all(row.get(observed) == arm[expected] for expected, observed in NATIVE_EFFORT_FIELDS
                        if arm.get(expected) is not None))
    accepted = (attested and row["status"] == "ACCEPTED" and _native_hash(row.get("acceptanceSha256"))
                and _native_id(row.get("workerId")) and _native_id(row.get("verifierId"))
                and row["workerId"] != row["verifierId"])
    return attested, accepted


def _native_values(row, accepted):
    metrics = row.get("metrics", {})
    if not isinstance(metrics, dict):
        raise ValueError("invalid-native-metrics")
    values = {}
    observed = (*NATIVE_MEASURES[:2], *NATIVE_MEASURES[3:10], "terminalAttempts", "terminalPassed")
    for key in observed:
        value = metrics.get(key)
        if value is None:
            continue
        if type(value) not in (float, int) or not 0 <= value <= 10**15 or not math.isfinite(value):
            raise ValueError("invalid-native-measure")
        if not key.endswith("Sec") and type(value) is not int:
            raise ValueError("invalid-native-count")
        values[key] = value
    attempts, passed = values.get("terminalAttempts"), values.get("terminalPassed")
    if attempts is not None and passed is not None:
        if passed > attempts:
            raise ValueError("invalid-native-terminal-counts")
        values["terminalSuccessPct"] = _rate(passed, attempts)
    if not _native_hash(row.get("chargeSha256")) or row.get("chargeCurrency") != "USD":
        values.pop("chargeMicros", None)
    if values.get("chargeMicros", 0) > 0:
        values["acceptedPerUsd"] = int(accepted) * 10**6 / values["chargeMicros"]
    # Native timers can support nanoseconds. Smaller values do not support a rate.
    if values.get("elapsedSec", 0) >= 1e-9:
        values["acceptedPerWorkHour"] = int(accepted) * 3600 / values["elapsedSec"]
    return values


def _native_arm_differences(packet):
    left, right = packet["baseline"], packet["candidate"]
    return {key for key in ("model", "mode", "executor", "effort", "executorEffort")
            if left.get(key) != right.get(key)}


def _native_cases(packet):
    arms = ("baseline", "candidate")
    if not isinstance(packet, dict) or packet.get("evidenceKind") not in ("synthetic", "native-receipts"):
        raise ValueError("invalid-native-evidence-kind")
    for name in arms:
        arm = packet.get(name)
        if not isinstance(arm, dict) or not _native_id(arm.get("model")) or arm.get("mode") not in NATIVE_MODES:
            raise ValueError("invalid-native-arm")
        if (arm["mode"] == "orchestrator" and not _native_id(arm.get("executor"))) or (
                arm["mode"] != "orchestrator" and arm.get("executor") is not None):
            raise ValueError("invalid-native-executor")
        if any(arm.get(key) is not None and arm[key] not in NATIVE_EFFORTS for key, _ in NATIVE_EFFORT_FIELDS):
            raise ValueError("invalid-native-effort")
        if arm["mode"] != "orchestrator" and arm.get("executorEffort") is not None:
            raise ValueError("invalid-native-executor-effort")
    kind = packet.get("comparisonKind")
    differences = _native_arm_differences(packet)
    if kind not in ("model", "system", "effort") or (kind == "model" and differences - {"model"}):
        raise ValueError("native-model-comparison-requires-same-mode")
    if kind == "effort" and (differences != {"effort"} or any(
            packet[name].get("effort") is None or (packet[name]["mode"] == "orchestrator"
                                                  and packet[name].get("executorEffort") is None)
            for name in arms)):
        raise ValueError("native-effort-comparison-requires-fixed-pairing")
    if not differences:
        raise ValueError("native-arms-must-differ")
    cases = packet.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 250:
        raise ValueError("invalid-native-cohort")
    case_ids, run_ids = set(), set()
    seen_receipts = {key: set() for key in ("receiptSha256", "acceptanceSha256")}
    for case in cases:
        if not isinstance(case, dict) or not _native_id(case.get("id")) or case["id"] in case_ids:
            raise ValueError("invalid-or-duplicate-native-case")
        case_ids.add(case["id"])
        for name in arms:
            row = case.get(name)
            if not isinstance(row, dict) or row.get("status") not in ("NOT_RUN", "ACCEPTED", "FAILED", "RETURNED"):
                raise ValueError("invalid-native-case-arm")
            if row["status"] != "NOT_RUN":
                if not _native_id(row.get("runId")) or row["runId"] in run_ids:
                    raise ValueError("invalid-or-duplicate-native-run")
                run_ids.add(row["runId"])
                for key, seen in seen_receipts.items():
                    fingerprint = row.get(key)
                    if _native_hash(fingerprint):
                        if fingerprint in seen and packet["evidenceKind"] == "native-receipts":
                            raise ValueError("duplicate-native-receipt")
                        seen.add(fingerprint)
    return cases


def compare_native(packet: dict[str, Any]) -> dict[str, Any]:
    """Compare declared, sanitized receipts within a common frozen workload basis."""
    cases = _native_cases(packet)
    names = ("baseline", "candidate")
    counts = {name: {"assigned": len(cases), "attested": 0, "accepted": 0, "notRun": 0} for name in names}
    deltas = {key: [] for key in (*NATIVE_MEASURES, "acceptancePct")}
    matched = 0
    for case in cases:
        rows = [case[name] for name in names]
        flags = [_native_observation(row, packet[name]) for name, row in zip(names, rows)]
        measured = [_native_values(row, accepted) if attested else {}
                    for row, (attested, accepted) in zip(rows, flags)]
        for name, row, (attested, accepted) in zip(names, rows, flags):
            counts[name]["notRun"] += row["status"] == "NOT_RUN"
            counts[name]["attested"] += attested
            counts[name]["accepted"] += accepted
        if (not all(attested and (row["status"] != "ACCEPTED" or accepted)
                    for row, (attested, accepted) in zip(rows, flags))
                or rows[0]["basisSha256"] != rows[1]["basisSha256"]):
            continue
        matched += 1
        before, after = measured
        deltas["acceptancePct"].append(100 * (int(flags[1][1]) - int(flags[0][1])))
        for key in NATIVE_MEASURES:
            if before.get(key) is not None and after.get(key) is not None:
                deltas[key].append(after[key] - before[key])
    return {"evidenceKind": packet["evidenceKind"], "comparisonKind": packet["comparisonKind"],
            "receiptVerification": "caller-supplied-artifacts",
            "matchedCases": matched, **{
                name: {"model": packet[name]["model"], "mode": packet[name]["mode"],
                       "executor": packet[name].get("executor"),
                       **{key: packet[name][key] for key, _ in NATIVE_EFFORT_FIELDS if packet[name].get(key) is not None},
                       "counts": counts[name],
                       "acceptedPerAssignmentPct": _rate(counts[name]["accepted"], len(cases))} for name in names},
            "paired": {key: {"pairs": len(values), "medianDelta": statistics.median(values) if values else None}
                       for key, values in deltas.items()}}


def _format_pct(value):
    return "unobserved" if value is None else f"{value}%"


def _execution_metric_rows(kpis, fleet):
    duplication = kpis.get("duplicateExecCounts")
    overlap = kpis.get("pathOverlapCounts") or {}
    registration = kpis.get("devinRegistrationCounts") or {}
    execution_rate = _format_pct(kpis.get("duplicateExecRatePct") if duplication else None)
    duplication = duplication or {}
    return [
        f"| Devin Native Start Rate | `{_format_pct(kpis.get('devinLaunchSuccessRatePct') if registration else None)}` | started={registration.get('started', 0)} / registered={registration.get('registered', 0)}, unobserved={registration.get('startUnobserved', 0)} |",
        f"| Devin Reply / Independent Acceptance per Registration | `{_format_pct(kpis.get('devinReplyPerRegistrationPct'))}` / `{_format_pct(kpis.get('devinAcceptancePerRegistrationPct'))}` | returned={registration.get('returned', 0)}, unobserved={registration.get('returnUnobserved', 0)}, accepted={registration.get('independentlyAccepted', 0)} |",
        f"| Editing Path Overlap Impact | `{_format_pct(kpis.get('pathOverlapImpactRatePct'))}` | affected={overlap.get('affected', 0)} / eligible={overlap.get('eligible', 0)}, additional path occupancies={fleet.get('duplicateRiskCount', 0)} |",
        f"| Duplicate Execution Rate | `{execution_rate}` | duplicates={duplication.get('duplicates', 0)} / judgable={duplication.get('judgable', 0)}, missing={duplication.get('missing', 0)} |",
    ]


def render_baseline_md(report: dict[str, Any]) -> str:
    k = report["kpis"]
    sub = report["subRuns"]
    states = sub.get("states") or {}
    fl = report["fleetManifests"]
    cs = report["codexSessions"]
    lines = [
        "# Devin -> SOL 6.2 Fallback Baseline Analysis",
        f"- Generated: `{report['generatedAtUtc']}`",
        "",
        "## 6 Core KPIs (Baseline)",
        "| Metric | Value | Detail |",
        "|---|---:|---|",
        *_execution_metric_rows(k, fl),
        f"| SOL 6.2 Fallback Success Rate | `{_format_pct(k.get('sol62FallbackSuccessRatePct'))}` | verifiedPass={k['sol62FallbackCounts']['verifiedPass']} / attempts={k['sol62FallbackCounts']['attempts']} |",
        f"| Failover Latency (median / p95) | `{k['failoverLatencySec']['medianSec']}s` / `{k['failoverLatencySec']['p95Sec']}s` | n={k['failoverLatencySec']['count']} |",
        f"| Total Completion Time (median / p95) | `{k['totalCompletionSec']['medianSec']}s` / `{k['totalCompletionSec']['p95Sec']}s` | n={k['totalCompletionSec']['count']} |",
        f"| Rework Rate | `{_format_pct(k.get('reworkRatePct'))}` | rework={sub.get('reworkCount', 0) + fl.get('reworkCount', 0)} (sub={_format_pct(k.get('subRunReworkRatePct'))}, manifest={_format_pct(k.get('manifestReworkRatePct'))}) |",
        f"| Final Acceptance Rate | `{_format_pct(k.get('finalAcceptanceRatePct'))}` | accepted={k['acceptanceCounts']['accepted']} / {k['acceptanceCounts']['total']} |",
        "",
        "## Failure Breakdown (devin-sub)",
        f"- Registrations={sub.get('total', 0)}, pending={states.get('PENDING', 0)}, "
        f"blocked={states.get('BLOCKED', 0)}, failed={states.get('FAILED', 0)}",
        f"- Legacy native attempt denominator={sub.get('nativeDenominator', 0)}, "
        f"pre-start failures or blocks={sub.get('nativePreStartFailedOrBlocked', 0)}, "
        f"post-start failures={sub.get('nativePostStartFailed', 0)}",
    ]
    for cause, cnt in list((sub.get("failureCauses") or {}).items())[:15]:
        lines.append(f"- `{cause}`: {cnt}")
    if sub.get("failureClassBreakdown"):
        lines.append("")
        lines.append("## 8-Class Failure Taxonomy")
        for fc, cnt in list((sub.get("failureClassBreakdown") or {}).items()):
            lines.append(f"- `{fc}`: {cnt}")
    lines.append("")
    lines.append(f"## Codex Desktop Sessions (scanned={cs.get('scannedSessions')}, devin={cs.get('devinSessions')})")
    for tok, cnt in list((cs.get("tokenCounts") or {}).items())[:12]:
        lines.append(f"- `{tok}`: {cnt}")
    return "\n".join(lines) + "\n"


def render_comparison_md(comp: dict[str, Any]) -> str:
    lines = [
        "# Devin -> SOL 6.2 Fallback Before/After Comparison",
        f"- Generated: `{comp['generatedAtUtc']}`",
        "",
        "| KPI | Before | After | Delta |",
        "|---|---:|---:|---:|",
    ]
    for name, row in comp["kpis"].items():
        lines.append(f"| `{name}` | `{row['before']}` | `{row['after']}` | `{row['delta']}` |")
    if exact := comp.get("exactStatus"):
        lines.extend(("", "## Exact registration observations", "",
                      f"- Same registration cohort: `{exact['sameRegistrationCohort']}`",
                      "- Deltas require full coverage on both sides.", "",
                      "| Observation | Before | After | Delta |", "|---|---:|---:|---:|"))
        for group in ("stageCounts", "ratesPct", "latencyMedianSec"):
            for name, row in exact[group].items():
                lines.append(f"| `{name}` | `{row['before']}` | `{row['after']}` | `{row['delta']}` |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Devin -> SOL 6.2 fallback failure analyzer and KPI tool")
    subp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("baseline", "evaluate"):
        p = subp.add_parser(name)
        p.add_argument("--sub-runs-dir", default=str(DEFAULT_SUB_RUNS))
        p.add_argument("--fleet-dir", default=str(DEFAULT_FLEET_DIR))
        p.add_argument("--trace-dir", default=str(DEFAULT_TRACE_DIR))
        p.add_argument("--sessions-dir", default=str(DEFAULT_CODEX_SESSIONS))
        p.add_argument("--sub-limit", type=int, default=300)
        p.add_argument("--fleet-limit", type=int, default=25)
        p.add_argument("--exact-status", action="store_true", help="Join the live queue's passive exact-ID evidence")
        p.add_argument("--run-id", action="append", default=[], help="Pin a registration cohort for exact-status reporting")
        p.add_argument("--out-dir")
    c = subp.add_parser("compare")
    c.add_argument("--before", required=True)
    c.add_argument("--after", required=True)
    c.add_argument("--out-dir")
    native = subp.add_parser("compare-native", help="compare matched native model or system receipts")
    native.add_argument("--input", required=True, help="sanitized paired receipt JSON")
    args = ap.parse_args(argv)

    if args.cmd == "compare-native":
        try:
            from codex_batch_exec import is_secret_path

            path = Path(args.input).resolve(strict=True)
            if path.suffix.lower() != ".json" or is_secret_path(args.input) or is_secret_path(str(path)):
                raise ValueError("invalid-native-input-path")
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("native-input-too-large")
            report = compare_native(_load_json(path))
        except OSError:
            ap.error("native-input-unreadable")
        except ValueError as error:
            ap.error(str(error))
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
        return 0

    if args.cmd in ("baseline", "evaluate"):
        if args.exact_status and Path(args.sub_runs_dir).resolve() != DEFAULT_SUB_RUNS.resolve():
            ap.error("--exact-status requires the installed queue's own run directory")
        if args.run_id and (not args.exact_status or
                            any(not re.fullmatch(r"[a-z0-9-]{1,95}", rid) for rid in args.run_id)):
            ap.error("--run-id requires --exact-status and safe registration IDs")
        rep = build_report(
            sub_runs_dir=Path(args.sub_runs_dir),
            fleet_dir=Path(args.fleet_dir),
            trace_dir=Path(args.trace_dir),
            sessions_dir=Path(args.sessions_dir),
            sub_limit=args.sub_limit,
            fleet_limit=args.fleet_limit,
            status_reader=exact_status_reader if args.exact_status else None,
            run_ids=args.run_id,
        )
        if args.out_dir:
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = "baseline-analysis" if args.cmd == "baseline" else "evaluated-metrics"
            (out_dir / f"{stem}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (out_dir / f"{stem}.md").write_text(render_baseline_md(rep), encoding="utf-8")
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    before = _load_json(Path(args.before)) or {}
    after = _load_json(Path(args.after)) or {}
    comp = compare_metrics(before, after)
    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "metrics-comparison.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out_dir / "FINAL_VERIFICATION_REPORT.md").write_text(render_comparison_md(comp), encoding="utf-8")
    print(json.dumps(comp, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
