#!/usr/bin/env python3
"""Unified Local Devin Session Hub: 5-step preflight, 9-state taxonomy, MCP search/events/insights.

Complements `devin_sub.py` and `devin_fleet_orchestrate.py` without adding a second queue:
  1. Canonical 9-state run lifecycle classification (distinguishing normal done, active, approval wait,
     paused/resumable, 401/403 auth, 429 quota/rate-limit, local wait expiry, transport error, task failure)
  2. 5-step pre-dispatch gate (in-flight dedupe -> resumable session -> SHA-256 trace reuse ->
     permissible vs forbidden conflict control -> residual delta packet)
  3. Local CLI parity for official Devin MCP (`session_search`, `session_events`) & Dec 2026 `Session Insights`
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from scripts.orch import trace_reuse_index as tri  # noqa: E402

HUB_SCHEMA = "awx.devin-session-hub.v1"
DEFAULT_SUB_ROOT = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-sub"
DEFAULT_DISPATCH_ROOT = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-dispatch"
_EXPORT_META_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_DISPATCH_STATE_CACHE: dict[str, tuple[int, dict[str, Any]]] = {}
_SECRET_PATH_RE = re.compile(
    r"(?:^|[/\\])(?:\.env[^/\\]*|\.secrets?|auth\.json|id_rsa|id_ed25519|.*\.(?:pem|key|pfx|p12|jks))(?:$|[/\\])",
    re.I,
)
_PROTECTED_AUTH_PROVIDER_RE = re.compile(
    r"(?:oauth|securityconfig|ownersession|apikey|credential|swe21_policy|langchainconfig)", re.I
)
_DESTRUCTIVE_GOAL_RE = re.compile(
    r"(?:\bdelete\s+(?:provider|auth|test)|disable\s+(?:oauth|auth|security|trace)|weaken\s+assert|@Disabled|@Ignore)",
    re.I,
)
_AUTH_4XX_RE = re.compile(
    r"(?<!\d)(?:401|403)(?!\d)|auth[_-]?(?:failed|denied|hold|no[_-]retry)|unauthorized|forbidden|"
    r"cloud_session_blocked|paid_ultrafast_blocked|permission[_-]?denied",
    re.I,
)
_QUOTA_429_RE = re.compile(
    r"(?<!\d)429(?!\d)|rate[_-]?limit|too many requests|account_cooldown|model_cooldown|"
    r"free_recovery_wait|free_capacity_wait|quota[_-]?exceeded|usage[_-]?limit",
    re.I,
)
_LOCAL_TIMEOUT_RE = re.compile(
    r"stale_pending_expired|local_wait_timeout|timeoutexpired|invoke_failed:timeout|bridge_timeout|deadline_exceeded",
    re.I,
)
_TRANSPORT_ERR_RE = re.compile(
    r"sub_registration_owner_exited|connection(?:reset|refused|aborted)|brokenpipe|eof|socket|network_error|transport",
    re.I,
)

NINE_STATE_LABELS: dict[str, str] = {
    "NORMAL_DONE": "정상 완료",
    "IN_PROGRESS": "실행 중",
    "AWAITING_APPROVAL_OR_INPUT": "사용자 입력 또는 승인 대기",
    "PAUSED_RESUMABLE": "일시 중단 및 재개 가능",
    "AUTH_PERMISSION_ERROR": "인증·권한 오류",
    "QUOTA_RATE_LIMITED": "사용량 또는 공급자 제한",
    "LOCAL_WAIT_EXPIRED": "로컬 대기 만료",
    "TRANSPORT_CONNECTION_ERROR": "전송 및 연결 오류",
    "TASK_EXECUTION_FAILED": "실제 작업 실패",
}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _norm_rel(path_str: str) -> str:
    s = str(path_str or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def _paths_overlap(a: str, b: str) -> bool:
    ca, cb = _norm_rel(a).lower().rstrip("/"), _norm_rel(b).lower().rstrip("/")
    return bool(ca and cb and (ca == cb or ca.startswith(cb + "/") or cb.startswith(ca + "/")))


def _goal_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9가-힣_.-]{3,}", str(text or "").lower()) if len(w) >= 3}


def _jaccard(a: set[str], b: set[str]) -> float:
    return (len(a & b) / len(a | b)) if (a and b) else 0.0


def _git_head_info(root: Path) -> tuple[str, str]:
    sha, branch = "UNCONFIRMED", "UNCONFIRMED"
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        p1 = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "HEAD"],
            cwd=str(root), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", timeout=5, creationflags=cflags,
        )
        if p1.returncode == 0 and p1.stdout.strip():
            sha = p1.stdout.strip()
        p2 = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(root), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", timeout=5, creationflags=cflags,
        )
        if p2.returncode == 0 and p2.stdout.strip():
            branch = p2.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return branch, sha


def _cached_dispatch_runs(dispatch_root: Path) -> dict[str, Any]:
    sf = dispatch_root / "state.json"
    if not sf.is_file():
        return {}
    try:
        mtime = sf.stat().st_mtime_ns
    except OSError:
        return {}
    key = str(sf)
    hit = _DISPATCH_STATE_CACHE.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    doc = _read_json(sf)
    runs = (doc.get("runs") or {}) if isinstance(doc, dict) else {}
    _DISPATCH_STATE_CACHE[key] = (mtime, runs if isinstance(runs, dict) else {})
    return _DISPATCH_STATE_CACHE[key][1]


_SESSION_ID_FAST_RE = re.compile(r'"session_id"\s*:\s*"([^"\r\n]{2,120})"|"sessionId"\s*:\s*"([^"\r\n]{2,120})"')


def extract_native_session_meta(
    rec: dict[str, Any], dispatch_root: Path = DEFAULT_DISPATCH_ROOT, *, deep_atif: bool = False,
) -> dict[str, Any]:
    """Resolve ATIF conversation.export sessionId, step/token metrics, and pollution indicators (mtime-cached)."""
    run_dir_raw = str(rec.get("runDir") or (rec.get("dispatchReceipt") or {}).get("runDir") or "").strip()
    run_dir = Path(run_dir_raw) if run_dir_raw else None
    if (run_dir is None or not run_dir.is_dir()) and isinstance(rec.get("dispatchReceipt"), dict):
        h = str(rec["dispatchReceipt"].get("hash") or "").strip()
        if h:
            ent = _cached_dispatch_runs(dispatch_root).get(h)
            if isinstance(ent, dict) and ent.get("runDir"):
                run_dir = Path(str(ent["runDir"]))
    out = {"nativeSessionId": "UNCONFIRMED", "steps": 0, "totalTokens": 0, "cacheHitPct": None, "hotLoop": False}
    exp_file = (run_dir / "conversation.export") if run_dir is not None else None
    if exp_file is None or not exp_file.is_file():
        return out
    try:
        st_info = exp_file.stat()
        sig = (st_info.st_mtime_ns, st_info.st_size, int(bool(deep_atif)))
    except OSError:
        return out
    ckey = f"{exp_file}:{int(bool(deep_atif))}"
    cached = _EXPORT_META_CACHE.get(ckey)
    if cached and cached[0] == sig:
        return dict(cached[1])
    if not deep_atif and st_info.st_size > 262_144:
        try:
            with exp_file.open("rb") as fh:
                head = fh.read(16_384).decode("utf-8", errors="replace")
            m = _SESSION_ID_FAST_RE.search(head)
            if m:
                out["nativeSessionId"] = (m.group(1) or m.group(2) or "").strip() or "UNCONFIRMED"
            out["totalTokens"] = int(st_info.st_size // 3)
        except OSError:
            pass
    else:
        exp = _read_json(exp_file)
        if isinstance(exp, dict):
            sid = exp.get("session_id") or exp.get("sessionId") or (exp.get("metadata") or {}).get("session_id")
            if isinstance(sid, str) and sid.strip():
                out["nativeSessionId"] = sid.strip()
            steps = exp.get("steps") if isinstance(exp.get("steps"), list) else (exp.get("messages") or [])
            if isinstance(steps, list):
                out["steps"] = len(steps)
            if not deep_atif:
                out["totalTokens"] = max(int(st_info.st_size // 3), out["steps"] * 12_000)
        if deep_atif:
            try:
                import devin_atif_telemetry as atif
                summary = atif.summarize_export(exp_file)
                if isinstance(summary, dict):
                    metrics = summary.get("metrics") or summary
                    out["totalTokens"] = int(metrics.get("prompt_tokens") or 0) + int(metrics.get("completion_tokens") or 0)
                    out["cacheHitPct"] = metrics.get("cache_hit_pct")
                    out["hotLoop"] = bool(summary.get("hot_loop") or summary.get("identical_error_loop"))
            except Exception:
                pass
    if len(_EXPORT_META_CACHE) > 512:
        _EXPORT_META_CACHE.clear()
    _EXPORT_META_CACHE[ckey] = (sig, dict(out))
    return out


def classify_run_state(
    rec: dict[str, Any],
    *,
    result_doc: dict[str, Any] | None = None,
    pending_approvals: int = 0,
    atif_hot_loop: bool = False,
) -> dict[str, Any]:
    """Classify a Devin run into the exact 9 operational states required by Section 4."""
    raw_state = str(rec.get("state") or "UNKNOWN").upper()
    verdict = str(rec.get("verdict") or "").upper()
    reason = f"{rec.get('reason') or ''} {rec.get('holdReason') or ''} {verdict}".strip()
    res_status = str((result_doc or {}).get("status") or "").upper()

    if pending_approvals > 0 or "TERMINAL_MENU" in reason or "APPROVAL_WAIT" in reason.upper():
        s9, retry, resume, act = "AWAITING_APPROVAL_OR_INPUT", False, True, "SURFACE_APPROVAL_OR_USE_ALLOWED_SCOPE"
    elif _AUTH_4XX_RE.search(reason):
        s9, retry, resume, act = "AUTH_PERMISSION_ERROR", False, False, "STOP_NO_RETRY_CHECK_ENTITLEMENT"
    elif _QUOTA_429_RE.search(reason) and raw_state in ("PENDING", "BLOCKED", "STOPPED", "NEEDS_CONFIRM", "FAILED"):
        s9, retry, resume, act = "QUOTA_RATE_LIMITED", False, True, "HOLD_UNTIL_COOLDOWN_RESET_ZERO_RETRY"
    elif _LOCAL_TIMEOUT_RE.search(reason):
        s9, retry, resume, act = "LOCAL_WAIT_EXPIRED", True, True, "RECONCILE_RECEIPT_BEFORE_CONTINUATION"
    elif raw_state == "DELIVERY_UNKNOWN" or _TRANSPORT_ERR_RE.search(reason):
        s9, retry, resume, act = "TRANSPORT_CONNECTION_ERROR", True, True, "RECONCILE_ORIGINAL_RUN_ID_FIRST"
    elif raw_state in ("PENDING", "DISPATCHING", "RUNNING", "QUEUED"):
        s9, retry, resume, act = "IN_PROGRESS", False, False, "WAIT_EXISTING_RUN_NO_DUPLICATE"
    elif raw_state == "DONE" and (res_status in ("DONE", "PASS", "") and verdict not in ("FAILED", "PARTIAL")):
        s9, retry, resume, act = "NORMAL_DONE", False, False, "VERIFY_ACCEPTANCE_AND_INTEGRATE"
    elif (
        raw_state in ("INTERRUPTED_REBOOT", "DEFERRED_PRE_REBOOT")
        or res_status == "PARTIAL"
        or verdict.startswith("TIMEOUT")
        or (raw_state == "NEEDS_CONFIRM" and not atif_hot_loop and res_status != "FAILED" and "fallback_exited" not in reason)
    ):
        s9, retry, resume, act = "PAUSED_RESUMABLE", True, not atif_hot_loop, "RESUME_OR_DELTA_CONTINUE_PRESERVING_STATE"
    else:
        s9, retry, resume, act = "TASK_EXECUTION_FAILED", True, False, "ISOLATE_CAUSE_OR_COMPACT_REPLACE"
    return {
        "state9": s9,
        "labelKo": NINE_STATE_LABELS[s9],
        "rawState": raw_state,
        "retryAllowed": retry,
        "preferResume": resume,
        "recommendedAction": act,
        "reason": reason[:180],
    }


def _iter_recent_sub_records(sub_root: Path, limit: int = 250) -> list[dict[str, Any]]:
    runs_dir = sub_root / "runs"
    if not runs_dir.is_dir():
        return []
    try:
        names = sorted((e.name for e in os.scandir(runs_dir) if e.is_dir()), reverse=True)
    except OSError:
        return []
    prioritised = [n for n in names if not n.startswith("brief-")][:limit]
    if len(prioritised) < limit:
        prioritised.extend([n for n in names if n.startswith("brief-")][: limit - len(prioritised)])
    out: list[dict[str, Any]] = []
    for name in prioritised:
        doc = _read_json(runs_dir / name / "sub-run.json")
        if isinstance(doc, dict) and doc.get("id"):
            out.append(doc)
    return out


def evaluate_conflict_policy(
    root: Path,
    allowed_paths: list[str],
    *,
    access: str = "read-only",
    goal: str = "",
    isolated_worktree: bool = False,
    active_claims: list[dict[str, Any]] | None = None,
    active_leases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Distinguish Section 6 FORBIDDEN_CONFLICT vs PERMISSIBLE_CONFLICT before dispatch or merge."""
    norm_paths = [_norm_rel(p) for p in allowed_paths if _norm_rel(p)]
    for p in norm_paths:
        if _SECRET_PATH_RE.search(p):
            return {"category": "FORBIDDEN_CONFLICT", "allowDispatch": False, "reason": f"secret_path_blocked:{p}"}
    if _DESTRUCTIVE_GOAL_RE.search(goal or ""):
        return {"category": "FORBIDDEN_CONFLICT", "allowDispatch": False, "reason": "destructive_auth_or_assert_weakening"}
    if access != "edit" or not norm_paths:
        return {"category": "NO_CONFLICT", "allowDispatch": True, "reason": "read_only_independent"}

    claims = active_claims
    if claims is None:
        try:
            import central_exec_coordinator as coord
            st = coord.read_status(coord.Store(root / "var" / "central-coord"), read_only=True)
            claims = st.get("claims") or []
        except Exception:
            claims = []
    leases = active_leases
    if leases is None:
        lease_dir = root / "var" / "source-edit-leases"
        leases = []
        if lease_dir.is_dir():
            for lf in lease_dir.glob("*.json"):
                ldoc = _read_json(lf)
                if isinstance(ldoc, dict) and ldoc.get("status") == "active":
                    leases.append(ldoc)

    overlaps: list[str] = []
    for cl in claims:
        for cp in cl.get("paths") or []:
            if any(_paths_overlap(p, cp) for p in norm_paths):
                overlaps.append(f"coord:{cl.get('worker')}:{cp}")
    for ls in leases:
        for lp in ls.get("paths") or ls.get("targetPaths") or []:
            if any(_paths_overlap(p, lp) for p in norm_paths):
                overlaps.append(f"lease:{ls.get('taskId') or ls.get('agent')}:{lp}")

    if overlaps and not isolated_worktree:
        return {
            "category": "FORBIDDEN_CONFLICT",
            "allowDispatch": False,
            "reason": "shared_tree_foreign_writer_overlap",
            "overlaps": overlaps[:6],
        }
    if overlaps and isolated_worktree:
        return {
            "category": "PERMISSIBLE_CONFLICT",
            "allowDispatch": True,
            "reason": "isolated_worktree_experiment_requires_gated_merge",
            "overlaps": overlaps[:6],
        }
    if any(_PROTECTED_AUTH_PROVIDER_RE.search(p) for p in norm_paths):
        return {
            "category": "GUARDED_SENSITIVE_SCOPE",
            "allowDispatch": True,
            "reason": "requires_sol5_independent_acceptance_and_preimage_cas",
        }
    return {"category": "NO_CONFLICT", "allowDispatch": True, "reason": "disjoint_edit_scope"}


def build_continuation_packet(
    root: Path,
    old_rec: dict[str, Any],
    *,
    native_meta: dict[str, Any] | None = None,
    remaining_checks: list[str] | None = None,
) -> dict[str, Any]:
    """Build a <1200-char delta continuation / resume spec preserving completed work & file SHA-256s."""
    rid = str(old_rec.get("id") or "")
    meta = native_meta or extract_native_session_meta(old_rec)
    out_rel = str(old_rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}")
    res_doc = _read_json(root / out_rel / "result.json") or {}
    done_checks = [
        str(row.get("check"))
        for row in (res_doc.get("acceptance") or [])
        if isinstance(row, dict) and str(row.get("result") or "").upper() == "PASS" and row.get("check")
    ]
    orig_checks = [str(c) for c in (old_rec.get("acceptance") or []) if str(c).strip()]
    rem = remaining_checks if remaining_checks is not None else [c for c in orig_checks if c not in done_checks]
    if not rem:
        rem = orig_checks or ["Verify remaining acceptance against current source SHA-256"]
    hashes: dict[str, str] = {}
    for rel in (old_rec.get("allowedPaths") or [])[:6]:
        fp = root / _norm_rel(rel)
        if fp.is_file():
            hashes[_norm_rel(rel)] = hashlib.sha256(fp.read_bytes()).hexdigest()[:16]
    prefer_native = bool(meta.get("nativeSessionId") != "UNCONFIRMED" and not meta.get("hotLoop"))
    ctx = (
        f"replaces={rid} nativeSession={meta.get('nativeSessionId')} "
        f"priorOut={out_rel} passed={len(done_checks)}/{len(orig_checks)} "
        f"fileSha16={json.dumps(hashes, ensure_ascii=False)} "
        f"REMAINING_ONLY: {'; '.join(rem)[:650]}"
    )[:1180]
    return {
        "replacesRunId": rid,
        "nativeSessionId": meta.get("nativeSessionId", "UNCONFIRMED"),
        "continuationMode": "NATIVE_SESSION_RESUME_ELIGIBLE" if prefer_native else "COMPACT_FRESH_CONTINUATION",
        "passedChecksPreserved": done_checks,
        "remainingAcceptance": rem,
        "currentFileSha16": hashes,
        "compactContext": ctx,
        "compactChars": len(ctx),
    }


def _unaccepted_runs(ids, sub_root, recent):
    """Standalone prerequisites are exact run IDs. Rolling edges use task names."""
    if not ids:
        return []
    from scripts.devin_offload_cli import RUN_ID_RE
    from scripts.devin_runner import read_sub_results

    unique = list(dict.fromkeys(ids))
    if sub_root == DEFAULT_SUB_ROOT:
        rows = read_sub_results(unique, timeout=15)
    else:
        # Offline archives carry the terminal observation in the record itself.
        rows = [dict(row, run_id=row["id"]) for row in recent if row.get("id") in unique]
    unmet = []
    for rid in unique:
        found = [row for row in rows if row.get("run_id") == rid]
        if not RUN_ID_RE.fullmatch(rid) or len(found) != 1:
            unmet.append(rid)
            continue
        row = found[0]
        if (row.get("state") != "DONE" or row.get("accepted") is not True
                or row.get("acceptanceStatus") != "PASS" or row.get("returned") is not True
                or row.get("terminal") is not True):
            unmet.append(rid)
    return unmet


def preflight_dispatch(
    root: Path,
    spec: dict[str, Any],
    *,
    sub_root: Path = DEFAULT_SUB_ROOT,
    dispatch_root: Path = DEFAULT_DISPATCH_ROOT,
    active_claims: list[dict[str, Any]] | None = None,
    active_leases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute Section 4's 5-step pre-dispatch judgment in strict order before creating a Devin session."""
    goal = str(spec.get("goal") or "").strip()
    access = "edit" if str(spec.get("access") or "").lower() == "edit" else "read-only"
    allowed = [_norm_rel(p) for p in (spec.get("allowed_paths") or spec.get("allowedPaths") or []) if _norm_rel(p)]
    acceptance = [str(c).strip() for c in (spec.get("acceptance") or []) if str(c).strip()]
    depends_on = [str(d).strip() for d in (spec.get("depends_on") or []) if str(d).strip()]
    isolated = bool(spec.get("isolated_worktree") or spec.get("worktreePath"))
    gtoks = _goal_tokens(goal)
    recent = _iter_recent_sub_records(sub_root, limit=200)

    # Step 1: Active duplicate check
    for rec in recent:
        c9 = classify_run_state(rec)
        if c9["state9"] != "IN_PROGRESS":
            continue
        same_access = str(rec.get("access") or "read-only") == access
        rec_paths = [_norm_rel(p) for p in (rec.get("allowedPaths") or [])]
        path_match = (not allowed and not rec_paths) or any(_paths_overlap(a, b) for a in allowed for b in rec_paths)
        sim = _jaccard(gtoks, _goal_tokens(str(rec.get("goal") or "")))
        if same_access and path_match and sim >= 0.72:
            return {
                "ok": True, "schema": HUB_SCHEMA, "decision": "REUSE_IN_FLIGHT", "stepTriggered": 1,
                "spawnNewSession": False, "existingRunId": rec.get("id"), "similarity": round(sim, 3), "state": c9,
            }

    # Step 2: Interrupted / resumable session check (filter goal/path first, then deep-check candidate)
    for rec in recent:
        rec_paths = [_norm_rel(p) for p in (rec.get("allowedPaths") or [])]
        path_match = (not allowed and not rec_paths) or sorted(allowed) == sorted(rec_paths)
        if not path_match or _jaccard(gtoks, _goal_tokens(str(rec.get("goal") or ""))) < 0.68:
            continue
        out_rel = str(rec.get("outRel") or f"data/agent-handoff/devin-sub/{rec.get('id')}")
        res_doc = _read_json(root / out_rel / "result.json")
        meta = extract_native_session_meta(rec, dispatch_root, deep_atif=True)
        c9 = classify_run_state(rec, result_doc=res_doc, atif_hot_loop=bool(meta.get("hotLoop")))
        if c9["state9"] in ("PAUSED_RESUMABLE", "LOCAL_WAIT_EXPIRED", "TRANSPORT_CONNECTION_ERROR"):
            pkt = build_continuation_packet(root, rec, native_meta=meta)
            return {
                "ok": True, "schema": HUB_SCHEMA, "decision": "RESUME_OR_CONTINUATION", "stepTriggered": 2,
                "spawnNewSession": not c9["preferResume"], "existingRunId": rec.get("id"),
                "state": c9, "continuation": pkt,
            }

    # Step 3: Verified prior artifact reuse (SHA-256 fenced)
    trace_hit = tri.lookup_reusable_trace(
        {"goal": goal, "context": spec.get("context") or "", "acceptance": acceptance, "allowed_paths": allowed, "access": access},
        repo_root=root,
    )
    if trace_hit.get("classification") == "DIRECT_REUSE":
        return {
            "ok": True, "schema": HUB_SCHEMA, "decision": "REUSE_VERIFIED_ARTIFACT", "stepTriggered": 3,
            "spawnNewSession": False, "existingRunId": trace_hit.get("runId"), "traceReuse": trace_hit,
        }

    # Step 4: Predecessor independence & conflict policy
    unmet = _unaccepted_runs(depends_on, sub_root, recent)
    if unmet:
        return {
            "ok": True, "schema": HUB_SCHEMA, "decision": "HOLD_DEPENDENCY", "stepTriggered": 4,
            "spawnNewSession": False, "unmetDependencies": unmet,
        }
    conflict = evaluate_conflict_policy(
        root, allowed, access=access, goal=goal, isolated_worktree=isolated,
        active_claims=active_claims, active_leases=active_leases,
    )
    if not conflict["allowDispatch"]:
        return {
            "ok": True, "schema": HUB_SCHEMA, "decision": "BLOCK_FORBIDDEN_CONFLICT", "stepTriggered": 4,
            "spawnNewSession": False, "conflict": conflict,
        }

    # Step 5: Residual delta dispatch packet
    branch, head_sha = _git_head_info(root)
    preimages = {
        p: hashlib.sha256((root / p).read_bytes()).hexdigest()
        for p in allowed if (root / p).is_file()
    }
    return {
        "ok": True,
        "schema": HUB_SCHEMA,
        "decision": "DISPATCH_RESIDUAL",
        "stepTriggered": 5,
        "spawnNewSession": True,
        "conflict": conflict,
        "traceAdvisory": {
            "classification": trace_hit.get("classification"),
            "matchedRunId": trace_hit.get("runId"),
            "counterexampleGuards": [g.get("id") for g in (trace_hit.get("counterexampleGuards") or [])],
        },
        "dispatchPacket": {
            "baseBranch": branch,
            "baseCommitSha": head_sha,
            "access": access,
            "allowedPaths": allowed,
            "forbiddenScope": [".env*", ".secrets/**", "auth.json", "unowned-shared-files"],
            "preimageSha256": preimages,
            "parentTaskId": str(spec.get("parentTaskId") or ""),
            "expectedArtifacts": ["result.md", "result.json"],
            "conflictStopRule": "STOP_AND_REPORT_PARTIAL_ON_PREIMAGE_DRIFT_OR_FOREIGN_LEASE",
        },
    }


def session_search(
    root: Path,
    *,
    query: str = "",
    path_filter: str = "",
    state9_filter: str = "",
    campaign: str = "",
    limit: int = 12,
    sub_root: Path = DEFAULT_SUB_ROOT,
    dispatch_root: Path = DEFAULT_DISPATCH_ROOT,
) -> dict[str, Any]:
    """Local parity for official `devin_session_search` across devin-sub & ATIF native session metadata."""
    q_low = str(query or "").strip().lower()
    p_low = _norm_rel(path_filter).lower()
    s_up = str(state9_filter or "").strip().upper()
    c_low = str(campaign or "").strip().lower()
    matches: list[dict[str, Any]] = []
    for rec in _iter_recent_sub_records(sub_root, limit=300):
        rid = str(rec.get("id") or "")
        out_rel = str(rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}")
        res_doc = _read_json(root / out_rel / "result.json")
        c9 = classify_run_state(rec, result_doc=res_doc)
        if s_up and c9["state9"] != s_up:
            continue
        if c_low and c_low not in str(rec.get("campaign") or "").lower():
            continue
        paths = [_norm_rel(p) for p in (rec.get("allowedPaths") or [])]
        if p_low and not any(p_low in p.lower() for p in paths) and p_low not in str(rec.get("goal") or "").lower():
            continue
        hay = f"{rid} {rec.get('title') or ''} {rec.get('goal') or ''} {rec.get('reason') or ''}".lower()
        if q_low and not all(tok in hay for tok in q_low.split()[:4]):
            continue
        meta = extract_native_session_meta(rec, dispatch_root)
        matches.append({
            "runId": rid,
            "nativeSessionId": meta["nativeSessionId"],
            "title": str(rec.get("title") or "")[:72],
            "state9": c9["state9"],
            "rawState": c9["rawState"],
            "access": rec.get("access"),
            "allowedPaths": paths[:4],
            "model": rec.get("modelArg") or rec.get("requestedModel") or "swe-2-1-max",
            "createdAt": rec.get("createdAt"),
        })
        if len(matches) >= max(1, min(30, int(limit))):
            break
    return {"ok": True, "schema": HUB_SCHEMA, "action": "session_search", "count": len(matches), "sessions": matches}


def session_events(
    root: Path,
    run_id: str,
    *,
    query: str = "",
    sub_root: Path = DEFAULT_SUB_ROOT,
    dispatch_root: Path = DEFAULT_DISPATCH_ROOT,
) -> dict[str, Any]:
    """Local parity for official `devin_session_events`: bounded ATIF + result + approval event inspection."""
    rid = str(run_id or "").strip()
    rec = _read_json(sub_root / "runs" / rid / "sub-run.json")
    if not isinstance(rec, dict):
        return {"ok": False, "error": f"run_not_found:{rid}"}
    out_rel = str(rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}")
    res_doc = _read_json(root / out_rel / "result.json")
    meta = extract_native_session_meta(rec, dispatch_root, deep_atif=True)
    c9 = classify_run_state(rec, result_doc=res_doc, atif_hot_loop=bool(meta.get("hotLoop")))
    events: list[dict[str, Any]] = []
    if rec.get("createdAt"):
        events.append({"kind": "registered", "at": rec.get("createdAt"), "model": rec.get("requestedModel")})
    if rec.get("startedAt"):
        events.append({"kind": "started", "at": rec.get("startedAt"), "pid": rec.get("pid")})
    if isinstance(res_doc, dict):
        events.append({
            "kind": "result_artifact",
            "status": res_doc.get("status"),
            "summary": str(res_doc.get("summary") or "")[:180],
            "changedFilesCount": len(res_doc.get("changedFiles") or []),
        })
    if rec.get("verifies"):
        events.append({"kind": "verifiers", "count": len(rec["verifies"]), "states": [v.get("state") for v in rec["verifies"]]})
    if rec.get("endedAt") or rec.get("verdict"):
        events.append({"kind": "terminal", "at": rec.get("endedAt"), "verdict": rec.get("verdict"), "reason": rec.get("reason")})
    if query:
        q = query.lower()
        events = [e for e in events if q in json.dumps(e, ensure_ascii=False).lower()]
    return {
        "ok": True, "schema": HUB_SCHEMA, "action": "session_events", "runId": rid,
        "nativeSessionId": meta["nativeSessionId"], "state": c9, "atif": meta, "events": events[:12],
    }


def _infer_insights_category(goal: str, access: str) -> str:
    g = goal.lower()
    if any(k in g for k in ("test", "junit", "pytest", "regression")):
        return "Test Generation"
    if any(k in g for k in ("doc", "readme", "map.md", "handoff", "문서")):
        return "Documentation & Content"
    if any(k in g for k in ("security", "secret", "oauth", "auth")):
        return "Security"
    if access == "read-only":
        return "Code Review" if any(k in g for k in ("audit", "verify", "inspect", "review")) else "Research & Exploration"
    if any(k in g for k in ("fix", "bug", "error", "defect")):
        return "Bug Fixing"
    return "Refactoring & Optimization" if "refactor" in g else "Feature Development"


def _size_bucket(tokens: int, steps: int, path_count: int) -> str:
    if tokens > 1_800_000 or steps > 65 or path_count > 6:
        return "XL"
    if tokens > 900_000 or steps > 40 or path_count > 3:
        return "L"
    if tokens > 350_000 or steps > 18 or path_count >= 2:
        return "M"
    return "S" if (tokens > 80_000 or steps > 6) else "XS"


def session_insights(
    root: Path,
    *,
    sample_limit: int = 120,
    sub_root: Path = DEFAULT_SUB_ROOT,
    dispatch_root: Path = DEFAULT_DISPATCH_ROOT,
) -> dict[str, Any]:
    """Local parity for Dec 2026 Devin Session Insights (size XS..XL, categories, issue clusters, knowledge drift)."""
    recs = _iter_recent_sub_records(sub_root, limit=max(10, min(400, int(sample_limit))))
    state_counts: Counter[str] = Counter()
    cat_counts: Counter[str] = Counter()
    size_counts: Counter[str] = Counter()
    issue_clusters: Counter[str] = Counter()
    spec_counts: Counter[str] = Counter()
    goals_by_prefix: dict[str, set[str]] = {}
    fallback_outcomes: dict[str, dict[str, int]] = {}
    verified_runs = 0
    for rec in recs:
        rid = str(rec.get("id") or "")
        out_rel = str(rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}")
        res_doc = _read_json(root / out_rel / "result.json")
        meta = extract_native_session_meta(rec, dispatch_root)
        c9 = classify_run_state(rec, result_doc=res_doc, atif_hot_loop=bool(meta.get("hotLoop")))
        state_counts[c9["state9"]] += 1
        cat_counts[_infer_insights_category(str(rec.get("goal") or ""), str(rec.get("access") or "read-only"))] += 1
        sz = _size_bucket(int(meta["totalTokens"]), int(meta["steps"]), len(rec.get("allowedPaths") or []))
        size_counts[sz] += 1
        if sz in ("L", "XL"):
            issue_clusters["unhealthy_large_scope_L_XL"] += 1
        rsn = str(rec.get("reason") or "").strip()
        if rsn:
            issue_clusters[rsn.split()[0][:48]] += 1
        _record_fallback_outcome(rec, rsn, fallback_outcomes)
        if rec.get("state") == "NEEDS_CONFIRM" and not rsn:
            issue_clusters["unverified_needs_confirm"] += 1
        if rec.get("verifies"):
            verified_runs += 1
        if rec.get("access") == "original-brief":
            # The import path stores a file digest and a placeholder goal.
            continue
        goal = " ".join(str(rec.get("goal") or "").split())
        if goal:
            goals_by_prefix.setdefault(goal[:100].lower(), set()).add(goal)
        digest = rec.get("hash")
        # The registry hashes the full goal, allowed paths, acceptance, access and requested model.
        if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
            spec_counts[digest] += 1

    dup_extra = sum(count - 1 for count in spec_counts.values())
    prefix_overlap = sum(len(goals) - 1 for goals in goals_by_prefix.values())
    recommendations: list[str] = []
    if "mcp_cli" in fallback_outcomes:
        recommendations.append("Review mcp_cli fallback receipts for repo-inspection tasks.")
    if dup_extra > 0:
        recommendations.append("Run devin:preflight (5-step gate + trace_reuse_index) before delegate to skip duplicate specs.")
    if size_counts["L"] + size_counts["XL"] > 0:
        recommendations.append("Split edit specs to <=3 allowed_paths per worker to eliminate L/XL unhealthy sessions.")
    if state_counts["NORMAL_DONE"] > verified_runs:
        recommendations.append("Batch-collect completed runs via agy_fleet_sol_packet + SOL-5 independent acceptance.")

    return {
        "ok": True,
        "schema": HUB_SCHEMA,
        "action": "session_insights",
        "sampledSessions": len(recs),
        "state9Counts": dict(state_counts),
        "sizeDistribution": dict(size_counts),
        "unhealthyLargeCount": size_counts["L"] + size_counts["XL"],
        "categories": dict(cat_counts.most_common(6)),
        "duplicateExtraRuns": dup_extra,
        "exactSpecDuplicates": dup_extra,
        "goalPrefixOverlap": prefix_overlap,
        "fallbackOutcomesByProvider": fallback_outcomes,
        "codexVerifiedCount": verified_runs,
        "topDetectedIssues": [{"issue": k, "count": v} for k, v in issue_clusters.most_common(6)],
        "actionableRecommendations": recommendations[:4],
    }


def _record_fallback_outcome(
    rec: dict[str, Any], reason: str, outcomes: dict[str, dict[str, int]],
) -> None:
    fallback = rec.get("fallback")
    if not isinstance(fallback, dict):
        fallback = {}
    if fallback.get("outcome") != "exited" and reason.split(maxsplit=1)[:1] != ["fallback_exited"]:
        return
    provider = str(fallback.get("provider") or rec.get("fallbackProvider") or "").strip().lower()
    if provider not in ("junie", "sol", "grok", "mcp_cli"):
        provider = "unknown"
    bucket = outcomes.setdefault(provider, {"exited": 0, "awaitingVerification": 0})
    bucket["exited"] += 1
    exit_code = fallback.get("exit")
    if rec.get("state") == "NEEDS_CONFIRM" and type(exit_code) is int and exit_code == 0:
        bucket["awaitingVerification"] += 1


def dispatch_mcp_selector(raw: str, root: Path, *, target_paths: str = "") -> dict[str, Any]:
    """Entrypoint for `agy_turn_cockpit(focus='devin:<action>[:<arg>]')`."""
    rest = raw.split(":", 1)[1].strip() if ":" in raw else "insights"
    action, _, arg = rest.partition(":")
    act = (action or "insights").strip().lower()
    arg = arg.strip()
    targets = [t.strip() for t in str(target_paths or "").split(",") if t.strip()]
    if act in ("", "insights", "health"):
        return session_insights(root, sample_limit=int(arg) if arg.isdigit() else 120)
    if act == "search":
        return session_search(root, query=arg, path_filter=targets[0] if targets else "", limit=8)
    if act == "events":
        return {"ok": False, "error": "devin_events_run_id_required"} if not arg else session_events(root, arg)
    if act == "preflight":
        if not arg and not targets:
            return {"ok": False, "error": "devin_preflight_goal_or_target_required"}
        acc = "edit" if targets else "read-only"
        return preflight_dispatch(root, {"goal": arg or f"Update {targets}", "access": acc, "allowed_paths": targets})
    return {"ok": False, "error": f"unknown_devin_action:{act[:40]}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Local Devin Session Hub (5-step preflight, 9-state, search, insights)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_ins = sub.add_parser("insights")
    p_ins.add_argument("--limit", type=int, default=120)
    p_srch = sub.add_parser("search")
    p_srch.add_argument("--query", default="")
    p_srch.add_argument("--path", default="")
    p_srch.add_argument("--state9", default="")
    p_srch.add_argument("--limit", type=int, default=12)
    p_ev = sub.add_parser("events")
    p_ev.add_argument("run_id")
    p_ev.add_argument("--query", default="")
    p_pre = sub.add_parser("preflight")
    p_pre.add_argument("--goal", required=True)
    p_pre.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    p_pre.add_argument("--allow", action="append", default=[])
    p_pre.add_argument("--accept", action="append", default=[])
    p_pre.add_argument("--depends-on", action="append", default=[])
    p_pre.add_argument("--isolated-worktree", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "insights":
        res = session_insights(REPO_ROOT, sample_limit=args.limit)
    elif args.cmd == "search":
        res = session_search(REPO_ROOT, query=args.query, path_filter=args.path, state9_filter=args.state9, limit=args.limit)
    elif args.cmd == "events":
        res = session_events(REPO_ROOT, args.run_id, query=args.query)
    else:
        res = preflight_dispatch(REPO_ROOT, {
            "goal": args.goal, "access": args.access, "allowed_paths": args.allow,
            "acceptance": args.accept, "depends_on": args.depends_on, "isolated_worktree": args.isolated_worktree,
        })
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
