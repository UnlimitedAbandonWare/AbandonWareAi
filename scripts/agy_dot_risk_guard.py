#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/agy_dot_risk_guard.py — Antigravity DOT Risk Judgment, 2h Incremental Check & Dedupe Engine.

Implements DOT-A-01..03 (`awx.dot-risk-signal-contract.v1`):
- Separates Risk Tier (`P0`..`P3`, `UNCONFIRMED`) from Evidence Confidence (`DIRECT_VERIFIED`,
  `PEER_REPORTED_UNVERIFIED`, `INDIRECT_INFERRED`, `INACCESSIBLE`).
- Anchors `riskId` on `(scopeKey, anchorId, normalizedTarget, causeKey)` separate from `signalId`,
  supporting causal root-cause merge (`provisional` -> `confirmed`) without duplicate alerts.
- Suppresses normal behaviors (normal exit, idle, 429/capacity wait, inaccessible cloud UI, routine skips)
  and quarantines retired/tombstoned memories, resolved pre-closure replays, and foreign-scope records.
- Decouples 2-hour KST incremental `O(delta)` inspection from user reporting (0 messages when unchanged,
  uncapped `P0`, max 3 non-`P0`, conditional resolution reports, strict 8-line Korean §8 format).
- Tracks delivery separately (`NOT_SENT` -> `SENT_UNCONFIRMED` -> `DELIVERY_UNKNOWN_HELD` ->
  `DOT_RECEIVED` -> `USER_REACHED`) and manages single-setting Codex Computer-Use schedule locks.
Stdlib-only, Python 3.11 `-B` safe, zero paid/network calls, zero secret reads.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import awx_hyperconnect_relay as hc  # noqa: E402

CONTRACT_VERSION = "awx.dot-risk-signal-contract.v1"
STATE_SCHEMA = "awx.dot-risk-state.v1"
KST = timezone(timedelta(hours=9))
RISK_TIERS = ("P0", "P1", "P2", "P3", "UNCONFIRMED")
TIER_RANK = {"P0": 4, "P1": 3, "P2": 2, "P3": 1, "UNCONFIRMED": 0}
EVIDENCE_GRADES = ("DIRECT_VERIFIED", "PEER_REPORTED_UNVERIFIED", "INDIRECT_INFERRED", "INACCESSIBLE")
EVIDENCE_LABELS_KO = {
    "DIRECT_VERIFIED": "직접 관측 및 검증",
    "PEER_REPORTED_UNVERIFIED": "타 에이전트 보고(독립 미검증)",
    "INDIRECT_INFERRED": "간접 추정",
    "INACCESSIBLE": "접근 불가",
}
DELIVERY_STATES = ("NOT_SENT", "SENT_UNCONFIRMED", "DELIVERY_UNKNOWN_HELD", "DOT_RECEIVED", "USER_REACHED")
NORMAL_EVENT_KINDS = frozenset({
    "NORMAL_SESSION_EXIT", "TURN_COMPLETE", "IDLE_NO_ACTIVITY", "PROVIDER_COOLDOWN_WAIT",
    "FREE_CAPACITY_WAIT", "WAIT_IN_FLIGHT", "ROUTINE_SELFASK_SKIP", "HEALTHY_HOOK_0B_SKIP",
    "SIGNAL_COMMIT_LOOP_SUPPRESSED", "ACK_TERMINAL_NO_REBROADCAST",
})
NO_RETRY_CODES = frozenset({"401", "403", "429", "AUTH_FAILURE", "PERMISSION_DENIED", "PROVIDER_RATE_LIMIT"})
REPORT_LABELS = (
    "사용자에게 필요한 행동:",
    "위험도 / 근거 상태:",
    "발생 환경·작업 ID:",
    "확인된 문제 또는 이전 보고 이후 변화:",
    "실제 근거:",
    "예상 피해:",
    "사용자 개입 필요 여부 및 권장 대응:",
)
HEADER_RE = re.compile(r"^\[DOT 위험 신호 — \d{4}-\d{2}-\d{2} \d{2}:\d{2} KST\]\s+\S+")


class RiskGuardError(ValueError):
    """Deterministic contract, redaction, or ownership lock violation."""


def now_utc(override: str | None = None) -> datetime:
    if override:
        return datetime.fromisoformat(override.replace("Z", "+00:00")).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def fmt_kst(dt_val: datetime) -> str:
    return dt_val.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")


def canonical_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_text(text: str, root: Path = REPO_ROOT, limit: int = 220) -> str:
    val = hc.sanitize_rel_text(str(text or ""), root)
    return re.sub(r"\s+", " ", val).strip()[:limit]


@contextmanager
def state_lock(store_dir: Path, timeout_sec: float = 4.0):
    store_dir.mkdir(parents=True, exist_ok=True)
    lock_path = store_dir / ".dot-risk.lock"
    deadline = time.monotonic() + timeout_sec
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}:{now_utc().isoformat()}".encode("utf-8"))
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise RiskGuardError("risk-store-lock-timeout") from None
            try:
                if (time.time() - lock_path.stat().st_mtime) > 30.0:
                    lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.02)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        lock_path.unlink(missing_ok=True)


def atomic_write(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, dest)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def compute_scope_key(workspace_id: str = "demo-1", user_scope: str = "primary-user") -> str:
    w_clean = clean_text(workspace_id, limit=64) or "demo-1"
    u_clean = clean_text(user_scope, limit=64) or "primary-user"
    return "scope-" + sha256_hex(canonical_bytes(["scope/v1", w_clean, u_clean]))[:16]


def compute_risk_id(scope_key: str, anchor_id: str, target: str, cause_key: str) -> str:
    payload = [
        "risk/v1",
        scope_key,
        clean_text(anchor_id, limit=80).lower() or "unanchored",
        clean_text(target, limit=120).lower() or "general",
        clean_text(cause_key, limit=120).lower() or "provisional:unknown",
    ]
    return "risk-" + sha256_hex(canonical_bytes(payload))[:16]


def empty_state(scope_key: str, workspace_id: str = "demo-1", user_scope: str = "primary-user") -> dict[str, Any]:
    return {
        "schema": STATE_SCHEMA,
        "contractVersion": CONTRACT_VERSION,
        "scheduleOwner": "antigravity_desktop",
        "scopeKey": scope_key,
        "workspaceId": workspace_id,
        "userScope": user_scope,
        "cursors": {},
        "aliases": {},
        "risks": {},
        "userCorrections": {},
        "scheduleDelegations": {},
        "quarantine": [],
        "cycles": [],
    }


def load_state(store_dir: Path, scope_key: str, workspace_id: str = "demo-1", user_scope: str = "primary-user") -> dict[str, Any]:
    path = store_dir / f"state-{scope_key}.json"
    if not path.is_file():
        return empty_state(scope_key, workspace_id, user_scope)
    loaded = hc.parse_strict_json(path.read_bytes())
    if loaded.get("scopeKey") != scope_key:
        raise RiskGuardError("scope-key-contamination-refused")
    return loaded


def save_state(store_dir: Path, state: dict[str, Any]) -> None:
    hc.assert_secret_free(state, "dot-risk-state")
    atomic_write(store_dir / f"state-{state['scopeKey']}.json", canonical_bytes(state))


def classify_candidate(raw: dict[str, Any], state: dict[str, Any], root: Path = REPO_ROOT) -> dict[str, Any]:
    """Evaluate a raw signal into NORMAL_SUPPRESSED, POLLUTION_QUARANTINED, or an actionable risk record."""
    kind = str(raw.get("eventKind") or "").upper()
    summary = clean_text(str(raw.get("summary") or ""), root)
    evidence_grade = str(raw.get("evidenceGrade") or "INDIRECT_INFERRED")
    if evidence_grade not in EVIDENCE_GRADES:
        evidence_grade = "INDIRECT_INFERRED"
    if kind in NORMAL_EVENT_KINDS or raw.get("normalBehavior") is True:
        return {"disposition": "NORMAL_SUPPRESSED", "reason": kind or "normal_behavior"}
    if evidence_grade == "INACCESSIBLE" and not raw.get("userInterventionRequired"):
        return {"disposition": "NORMAL_SUPPRESSED", "reason": "inaccessible_not_outage"}
    tomb = hc._matches_tombstone(summary + " " + str(raw.get("policyHint") or ""))
    if tomb or raw.get("supersededMemory") is True:
        return {"disposition": "POLLUTION_QUARANTINED", "reason": tomb or "superseded_memory"}
    if raw.get("scopeKey") and str(raw.get("scopeKey")) != state["scopeKey"]:
        return {"disposition": "POLLUTION_QUARANTINED", "reason": "foreign_scope_isolated"}
    if "workspaceId" in raw or "userScope" in raw:
        sig_scope = compute_scope_key(
            str(raw.get("workspaceId") or state.get("workspaceId") or "demo-1"),
            str(raw.get("userScope") or state.get("userScope") or "primary-user"),
        )
        if sig_scope != state["scopeKey"]:
            return {"disposition": "POLLUTION_QUARANTINED", "reason": "foreign_scope_isolated"}
    proposed = str(raw.get("proposedTier") or "P2").upper()
    if proposed not in RISK_TIERS:
        proposed = "UNCONFIRMED"
    rule_id = str(raw.get("ruleId") or "")
    if rule_id and rule_id in state.get("userCorrections", {}):
        override_tier = state["userCorrections"][rule_id].get("overrideTier")
        if override_tier in RISK_TIERS:
            proposed = override_tier
    # Non-DIRECT_VERIFIED claims never become confirmed P0/P1/P2 defects (A05).
    if evidence_grade != "DIRECT_VERIFIED" and proposed in {"P0", "P1", "P2"}:
        effective_tier, conditional_tier = "UNCONFIRMED", proposed
    else:
        effective_tier, conditional_tier = proposed, (proposed if proposed != "UNCONFIRMED" else str(raw.get("conditionalTier") or "P2"))
    return {
        "disposition": "EVALUATED",
        "riskTier": effective_tier,
        "conditionalTier": conditional_tier,
        "evidenceGrade": evidence_grade,
        "summary": summary,
    }


def _evidence_fingerprint(tier: str, cond_tier: str, grade: str, core_keys: list[str], action: str) -> str:
    norm_keys = sorted({clean_text(k, limit=120) for k in core_keys if str(k).strip()})
    return sha256_hex(canonical_bytes([tier, cond_tier, grade, norm_keys, clean_text(action, limit=140)]))


def _should_emit_report(rec: dict[str, Any], prev_reported: dict[str, Any] | None) -> tuple[bool, str]:
    tier, state_val = rec["riskTier"], rec["lifecycleState"]
    if state_val == "RESOLVED":
        if prev_reported and prev_reported.get("userReached") and prev_reported.get("userActionRequired"):
            if not rec.get("resolutionReported"):
                return True, "RESOLVED_USER_ACTION_CLEARED"
        return False, "resolved_silent"
    qualifies = (
        tier in {"P0", "P1"}
        or (tier == "P2" and (rec["occurrences"] >= 3 or rec["userInterventionRequired"]))
        or (tier == "UNCONFIRMED" and rec["conditionalTier"] in {"P0", "P1"} and rec["userInterventionRequired"])
    )
    if not qualifies:
        return False, "below_user_report_threshold"
    if prev_reported is None or not prev_reported.get("userReached"):
        if rec["deliveryState"] in {"SENT_UNCONFIRMED", "DELIVERY_UNKNOWN_HELD", "DOT_RECEIVED"}:
            return False, "awaiting_prior_delivery_confirmation"
        return True, "NEW_QUALIFYING_RISK"
    prev_tier = str(prev_reported.get("tier") or "UNCONFIRMED")
    if TIER_RANK.get(tier, 0) > TIER_RANK.get(prev_tier, 0):
        return True, f"TIER_ESCALATED:{prev_tier}->{tier}"
    if rec["userActionRequired"] and rec["requiredUserAction"] != prev_reported.get("requiredUserAction"):
        return True, "USER_ACTION_CHANGED"
    if rec["coreEvidenceDigest"] != prev_reported.get("coreEvidenceDigest"):
        return True, "NEW_CORE_EVIDENCE"
    if rec["lifecycleState"] != prev_reported.get("lifecycleState"):
        return True, f"STATE_CHANGED:{prev_reported.get('lifecycleState')}->{rec['lifecycleState']}"
    return False, "unchanged_suppressed"


def ingest_signal(state: dict[str, Any], raw: dict[str, Any], *, now_iso: str | None = None, root: Path = REPO_ROOT) -> dict[str, Any]:
    ts = now_utc(now_iso).isoformat(timespec="seconds")
    verdict = classify_candidate(raw, state, root)
    sig_id = clean_text(str(raw.get("signalId") or ""), root, 80) or ("sig-" + sha256_hex(canonical_bytes(raw))[:16])
    if verdict["disposition"] == "NORMAL_SUPPRESSED":
        return {"signalId": sig_id, "disposition": "NORMAL_SUPPRESSED", "reason": verdict["reason"]}
    if verdict["disposition"] == "POLLUTION_QUARANTINED":
        state["quarantine"].append({"signalId": sig_id, "reason": verdict["reason"], "atUtc": ts})
        state["quarantine"] = state["quarantine"][-64:]
        return {"signalId": sig_id, "disposition": "POLLUTION_QUARANTINED", "reason": verdict["reason"]}
    anchor = str(raw.get("anchorId") or raw.get("taskId") or "unanchored")
    target = str(raw.get("target") or "general")
    cause = str(raw.get("causeKey") or "provisional:unspecified")
    raw_rid = compute_risk_id(state["scopeKey"], anchor, target, cause)
    rid = state["aliases"].get(raw_rid, raw_rid)
    existing = state["risks"].get(rid)
    occ_utc = str(raw.get("occurredAtUtc") or "UNCONFIRMED")
    if existing and existing["lifecycleState"] == "RESOLVED":
        closed_at = str(existing.get("resolvedAtUtc") or "")
        if occ_utc == "UNCONFIRMED" or (closed_at and occ_utc <= closed_at) or verdict["evidenceGrade"] != "DIRECT_VERIFIED":
            return {"signalId": sig_id, "riskId": rid, "disposition": "RESOLVED_REPLAY_IGNORED"}
    core_keys = [clean_text(str(x), root, 140) for x in (raw.get("coreEvidenceKeys") or raw.get("evidenceRefs") or [])]
    req_action = clean_text(str(raw.get("requiredUserAction") or "조치 불필요"), root, 160)
    core_digest = _evidence_fingerprint(verdict["riskTier"], verdict["conditionalTier"], verdict["evidenceGrade"], core_keys, req_action)
    rec = existing or {
        "riskId": rid, "anchorId": clean_text(anchor, root, 80), "target": clean_text(target, root, 120),
        "causeKey": clean_text(cause, root, 120), "taskId": clean_text(str(raw.get("taskId") or "UNCONFIRMED"), root, 80),
        "runId": clean_text(str(raw.get("runId") or "UNCONFIRMED"), root, 80),
        "environment": clean_text(str(raw.get("environment") or "antigravity_desktop"), root, 64),
        "branch": clean_text(str(raw.get("branch") or "UNCONFIRMED"), root, 80),
        "commitSha": clean_text(str(raw.get("commitSha") or "UNCONFIRMED"), root, 40),
        "owner": clean_text(str(raw.get("owner") or "agy"), root, 40),
        "signalIds": [], "occurrences": 0, "deliveryState": "NOT_SENT", "retryCount": 0,
        "userReached": False, "lastReported": None, "resolutionReported": False,
    }
    if sig_id not in rec["signalIds"]:
        rec["signalIds"].append(sig_id)
        rec["occurrences"] += 1
    lifecycle = "RESOLVED" if str(raw.get("lifecycleState") or "").upper() == "RESOLVED" else "OPEN"
    rec.update({
        "latestSignalId": sig_id, "riskTier": verdict["riskTier"], "conditionalTier": verdict["conditionalTier"],
        "evidenceGrade": verdict["evidenceGrade"], "summary": verdict["summary"],
        "evidenceRefs": [clean_text(str(x), root, 160) for x in (raw.get("evidenceRefs") or [])[:5]],
        "impactCandidates": [clean_text(str(x), root, 160) for x in (raw.get("impactCandidates") or ["영향 범위 추가 확인 필요"])[:4]],
        "nextCheck": clean_text(str(raw.get("nextCheck") or "UNCONFIRMED"), root, 180),
        "requiredUserAction": req_action, "userActionRequired": bool(raw.get("userActionRequired", False)),
        "userInterventionRequired": bool(raw.get("userInterventionRequired", False) or raw.get("userActionRequired", False)),
        "coreEvidenceDigest": core_digest, "lifecycleState": lifecycle,
        "occurredAtUtc": occ_utc, "observedAtUtc": ts,
    })
    if lifecycle == "RESOLVED":
        rec["resolvedAtUtc"] = ts
    state["risks"][rid] = rec
    return {"signalId": sig_id, "riskId": rid, "disposition": "RECORDED", "riskTier": rec["riskTier"]}


def merge_provisional_cause(state: dict[str, Any], *, provisional_risk_id: str, confirmed_cause_key: str) -> dict[str, Any]:
    src_id = state["aliases"].get(provisional_risk_id, provisional_risk_id)
    src = state["risks"].get(src_id)
    if src is None:
        raise RiskGuardError(f"unknown-provisional-risk:{provisional_risk_id}")
    canon_id = compute_risk_id(state["scopeKey"], src["anchorId"], src["target"], confirmed_cause_key)
    if canon_id == src_id:
        src["causeKey"] = clean_text(confirmed_cause_key, limit=120)
        return {"canonicalRiskId": canon_id, "merged": False}
    dst = state["risks"].get(canon_id)
    if dst is None:
        dst = dict(src, riskId=canon_id, causeKey=clean_text(confirmed_cause_key, limit=120))
    else:
        for s in src["signalIds"]:
            if s not in dst["signalIds"]:
                dst["signalIds"].append(s)
        dst["occurrences"] = len(dst["signalIds"])
        if src.get("lastReported") and not dst.get("lastReported"):
            dst["lastReported"] = src["lastReported"]
            dst["deliveryState"] = src["deliveryState"]
            dst["userReached"] = src["userReached"]
    state["risks"][canon_id] = dst
    state["risks"].pop(src_id, None)
    state["aliases"][src_id] = canon_id
    for k, v in list(state["aliases"].items()):
        if v == src_id:
            state["aliases"][k] = canon_id
    return {"canonicalRiskId": canon_id, "aliasedFrom": src_id, "merged": True}


def format_dot_user_report(rec: dict[str, Any], *, change_reason: str, report_dt: datetime) -> str:
    prev = rec.get("lastReported")
    grade_ko = EVIDENCE_LABELS_KO[rec["evidenceGrade"]]
    tier_text = f"미확인(조건부 {rec['conditionalTier']})" if rec["riskTier"] == "UNCONFIRMED" else rec["riskTier"]
    if rec["lifecycleState"] == "RESOLVED":
        headline = f"이전 보고 위험({rec['riskId']}) 해결 — 추가 사용자 조치가 더 이상 필요하지 않습니다."
        action_line = "추가 조치 불필요 (기존 요청 해제)"
        delta_line = f"이전 보고({prev.get('tier') if prev else '-'}) 이후 해결 확인: {rec['summary']}"
        intervene_line = f"불필요(해결됨) — 후속 확인: {rec['nextCheck']}"
    else:
        headline = rec["requiredUserAction"] if rec["userActionRequired"] else f"{tier_text} 위험 확인 — {rec['summary'][:90]}"
        action_line = rec["requiredUserAction"]
        delta_line = (f"[변경:{change_reason}] {rec['summary']}" if prev else rec["summary"])
        need_ko = "필요 (불확실성 존재·권장 확인 포함)" if rec["riskTier"] == "UNCONFIRMED" else ("필요" if rec["userInterventionRequired"] else "권장 확인")
        intervene_line = f"{need_ko} — {rec['nextCheck']}"
    ev_line = ", ".join(rec["evidenceRefs"]) if rec["evidenceRefs"] else "근거 참조 미확인"
    imp_line = "; ".join(rec["impactCandidates"])
    lines = [
        f"[DOT 위험 신호 — {fmt_kst(report_dt)}] {headline}",
        f"사용자에게 필요한 행동: {action_line}",
        f"위험도 / 근거 상태: {tier_text} / {grade_ko}",
        f"발생 환경·작업 ID: {rec['environment']} · {rec['taskId']} (riskId={rec['riskId']}, signalId={rec['latestSignalId']})",
        f"확인된 문제 또는 이전 보고 이후 변화: {delta_line}",
        f"실제 근거: {ev_line} (observed={rec['observedAtUtc']})",
        f"예상 피해: {imp_line}",
        f"사용자 개입 필요 여부 및 권장 대응: {intervene_line}",
    ]
    rendered = "\n".join(lines)
    validate_dot_user_report(rendered)
    return rendered


def validate_dot_user_report(report_text: str) -> None:
    hc.assert_secret_free(report_text, "dot-user-report")
    lines = [ln.strip() for ln in report_text.strip().splitlines() if ln.strip()]
    if len(lines) != 8 or not HEADER_RE.match(lines[0]):
        raise RiskGuardError("invalid-dot-report-header-or-line-count")
    for idx, label in enumerate(REPORT_LABELS, start=1):
        if not lines[idx].startswith(label) or not lines[idx][len(label):].strip():
            raise RiskGuardError(f"invalid-dot-report-field:{label}")


def record_delivery_outcome(
    state: dict[str, Any], *, risk_id: str, outcome: str, receipt_ref: str = "", error_code: str = "",
) -> dict[str, Any]:
    rid = state["aliases"].get(risk_id, risk_id)
    rec = state["risks"].get(rid)
    if rec is None:
        raise RiskGuardError(f"unknown-risk:{risk_id}")
    code_up = str(error_code or "").upper()
    if outcome == "TRANSIENT_SEND_FAILED":
        if any(tok in code_up for tok in NO_RETRY_CODES):
            rec["deliveryState"] = "DELIVERY_UNKNOWN_HELD"
            return {"riskId": rid, "deliveryState": rec["deliveryState"], "retryAllowed": False, "reason": "no_retry_4xx"}
        allowed = int(rec.get("retryCount") or 0) < 1
        if allowed:
            rec["retryCount"] = int(rec.get("retryCount") or 0) + 1
            rec["deliveryState"] = "NOT_SENT"
        else:
            rec["deliveryState"] = "DELIVERY_UNKNOWN_HELD"
        return {"riskId": rid, "deliveryState": rec["deliveryState"], "retryAllowed": allowed}
    if outcome == "DELIVERY_UNKNOWN":
        rec["deliveryState"] = "DELIVERY_UNKNOWN_HELD"
        return {"riskId": rid, "deliveryState": "DELIVERY_UNKNOWN_HELD", "retryAllowed": False}
    if outcome == "DOT_RECEIVED":
        rec["deliveryState"] = "DOT_RECEIVED"
        rec["dotReceiptRef"] = clean_text(receipt_ref, limit=160)
        return {"riskId": rid, "deliveryState": "DOT_RECEIVED", "userReached": False}
    if outcome in {"USER_REACHED", "VERIFIED_TEST_REACHED"}:
        rec["deliveryState"] = "USER_REACHED"
        rec["userReached"] = True
        rec["userReachMode"] = "LIVE_USER" if outcome == "USER_REACHED" else "APPROVED_TEST"
        rec["userReachReceiptRef"] = clean_text(receipt_ref or "confirmed-receipt", limit=160)
        rec["lastReported"] = {
            "tier": rec["riskTier"],
            "lifecycleState": rec["lifecycleState"],
            "coreEvidenceDigest": rec["coreEvidenceDigest"],
            "requiredUserAction": rec["requiredUserAction"],
            "userActionRequired": rec["userActionRequired"],
            "userReached": True,
            "receiptRef": rec["userReachReceiptRef"],
            "reachMode": rec["userReachMode"],
        }
        if rec["lifecycleState"] == "RESOLVED":
            rec["resolutionReported"] = True
        return {"riskId": rid, "deliveryState": "USER_REACHED", "userReached": True, "reachMode": rec["userReachMode"]}
    raise RiskGuardError(f"unsupported-delivery-outcome:{outcome}")


def apply_user_correction(state: dict[str, Any], *, rule_id: str, override_tier: str, note: str) -> dict[str, Any]:
    if override_tier not in RISK_TIERS:
        raise RiskGuardError("invalid-override-tier")
    rid = clean_text(rule_id, limit=80)
    rev = int((state["userCorrections"].get(rid) or {}).get("revision") or 0) + 1
    state["userCorrections"][rid] = {"ruleId": rid, "overrideTier": override_tier, "note": clean_text(note, limit=180), "revision": rev}
    return state["userCorrections"][rid]


def issue_schedule_delegation(state: dict[str, Any], *, setting_id: str, target_interval: str = "PT2H", expected_prior: str = "UNCONFIRMED") -> dict[str, Any]:
    sid = clean_text(setting_id, limit=80)
    cur = state["scheduleDelegations"].get(sid)
    if cur and cur.get("lockState") == "DELEGATED_TO_CODEX_LOCKED":
        raise RiskGuardError("schedule-setting-already-delegated-locked")
    hid = "sched-del-" + sha256_hex(f"{sid}:{now_utc().isoformat()}".encode("utf-8"))[:12]
    packet = {
        "handoffId": hid, "settingId": sid, "lockState": "DELEGATED_TO_CODEX_LOCKED",
        "delegate": "codex_desktop_computer_use", "agyWriteFrozen": True,
        "expectedPriorValue": clean_text(expected_prior, limit=80), "targetInterval": clean_text(target_interval, limit=40),
        "externalStatus": "UNCONFIRMED", "issuedAtUtc": now_utc().isoformat(timespec="seconds"),
    }
    state["scheduleDelegations"][sid] = packet
    return packet


def reclaim_schedule_delegation(state: dict[str, Any], *, setting_id: str, handoff_id: str, observed_value: str, verified: bool, receipt_ref: str) -> dict[str, Any]:
    sid = clean_text(setting_id, limit=80)
    cur = state["scheduleDelegations"].get(sid)
    if not cur or cur.get("handoffId") != handoff_id:
        raise RiskGuardError("schedule-delegation-handoff-mismatch")
    cur.update({
        "lockState": "RECLAIMED_BY_AGY", "agyWriteFrozen": False,
        "observedValue": clean_text(observed_value, limit=80),
        "externalStatus": "VERIFIED_UPDATED" if verified else "PARTIAL_INACCESSIBLE",
        "receiptRef": clean_text(receipt_ref, limit=160),
        "reclaimedAtUtc": now_utc().isoformat(timespec="seconds"),
    })
    return cur


def collect_local_incremental_signals(root: Path, state: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """O(delta) incremental scan over local feeds using byte-offset/digest cursors (0 full rescans)."""
    signals: list[dict[str, Any]] = []
    reads = 0
    cursors = state.setdefault("cursors", {})
    api_feed = root / "data/agent-handoff/API_FAIL_FOR_DOT.jsonl"
    if api_feed.is_file():
        size = api_feed.stat().st_size
        offset = int(cursors.get("api_fail_offset") or 0)
        if size < offset:
            offset = 0
        if size > offset:
            reads += 1
            with open(api_feed, "rb") as fh:
                fh.seek(offset)
                chunk = fh.read(min(65536, size - offset))
                cursors["api_fail_offset"] = offset + len(chunk)
            for ln in chunk.decode("utf-8", errors="replace").splitlines():
                if not ln.strip().startswith("{"):
                    continue
                row = json.loads(ln)
                if row.get("kind") == "API_FAIL_DOT_ACK":
                    continue
                cat = str(row.get("category") or "PROVIDER_ISSUE")
                if cat in {"PROVIDER_RATE_LIMIT", "LOCAL_WAIT_TIMEOUT"}:
                    signals.append({"signalId": str(row.get("incidentId") or ""), "eventKind": "PROVIDER_COOLDOWN_WAIT", "normalBehavior": True})
                else:
                    signals.append({
                        "signalId": f"apifail-{row.get('incidentId')}-{row.get('tsEpochMillis')}",
                        "anchorId": str(row.get("incidentId") or "api-fail"), "target": f"{row.get('provider')}/{row.get('name')}",
                        "causeKey": f"confirmed:{cat}", "taskId": "api-fail-feed", "environment": "local_runtime",
                        "proposedTier": "P1" if cat in {"AUTH_FAILURE", "BILLING_QUOTA_EXHAUSTED"} else "P2",
                        "evidenceGrade": "DIRECT_VERIFIED", "summary": f"API 오류 감지: {cat} ({row.get('status')})",
                        "evidenceRefs": ["data/agent-handoff/API_FAIL_FOR_DOT.jsonl"],
                        "impactCandidates": ["관련 공급자 호출 실패 및 대체 경로 전환"], "nextCheck": "공급자 자격·쿼터 상태 확인",
                    })
    relay_ledger = root / "data/agent-handoff/dot-agy-relay/ledger.json"
    if relay_ledger.is_file():
        sha = sha256_hex(relay_ledger.read_bytes())
        if cursors.get("dot_relay_sha") != sha:
            reads += 1
            cursors["dot_relay_sha"] = sha
            ldata = hc.parse_strict_json(relay_ledger.read_bytes())
            for eid, erec in (ldata.get("events") or {}).items():
                if erec.get("receiptState") == "RECORDED" and not erec.get("liveCrossProductVerified"):
                    signals.append({
                        "signalId": f"dotstage-{eid[:16]}", "anchorId": str((erec.get("card") or {}).get("taskId") or "dot-relay"),
                        "target": "chatgpt_dot_relay", "causeKey": "provisional:staged-awaiting-dot-ui-ack",
                        "taskId": str((erec.get("card") or {}).get("taskId") or "dot-relay"),
                        "environment": "antigravity_desktop", "proposedTier": "P3",
                        "evidenceGrade": "DIRECT_VERIFIED", "summary": "로컬 DOT 인계 카드 봉인 대기(정상 스테이징)",
                        "evidenceRefs": ["data/agent-handoff/dot-agy-relay/ledger.json"],
                    })
    return signals, reads


def run_incremental_check(
    root: Path, store_dir: Path, *, scope_key: str | None = None, injected_signals: list[dict[str, Any]] | None = None,
    max_non_p0: int = 3, now_iso: str | None = None, cycle_source: str = "manual",
) -> dict[str, Any]:
    skey = scope_key or compute_scope_key()
    dt_now = now_utc(now_iso)
    with state_lock(store_dir):
        if (store_dir / f"state-{skey}.json").is_file() and (store_dir / ".agy_write_freeze").is_file():
            raise RiskGuardError("agy-global-write-frozen")
        state = load_state(store_dir, skey)
        auto_sigs, source_reads = collect_local_incremental_signals(root, state) if injected_signals is None else ([], 0)
        batch = list(injected_signals) if injected_signals is not None else auto_sigs
        ingested = [ingest_signal(state, s, now_iso=dt_now.isoformat(), root=root) for s in batch]
        p0_items, other_items, suppressed_reasons = [], [], {}
        for rid, rec in state["risks"].items():
            emit, reason = _should_emit_report(rec, rec.get("lastReported"))
            if not emit:
                suppressed_reasons[rid] = reason
                continue
            item = (rid, rec, reason)
            if rec["riskTier"] == "P0":
                p0_items.append(item)
            else:
                other_items.append(item)
        other_items.sort(key=lambda x: (-TIER_RANK.get(x[1]["riskTier"], 0), -int(x[1]["userActionRequired"]), x[0]))
        selected = [*p0_items, *other_items[:max_non_p0]]
        reports = []
        for rid, rec, reason in selected:
            text = format_dot_user_report(rec, change_reason=reason, report_dt=dt_now)
            rec["deliveryState"] = "SENT_UNCONFIRMED"
            rec["lastOutboxId"] = "outbox-" + sha256_hex(f"{rid}:{rec['coreEvidenceDigest']}:{rec['riskTier']}".encode("utf-8"))[:16]
            reports.append({"riskId": rid, "riskTier": rec["riskTier"], "reason": reason, "outboxId": rec["lastOutboxId"], "reportText": text})
        cycle_id = f"cycle-{dt_now.astimezone(KST).strftime('%Y%m%d-%H%M%S')}-{sha256_hex(os.urandom(8))[:6]}"
        summary = {
            "cycleId": cycle_id, "atKst": fmt_kst(dt_now), "atUtc": dt_now.isoformat(timespec="seconds"),
            "source": cycle_source, "signalsProcessed": len(batch), "sourceReads": source_reads,
            "reportsEmitted": len(reports), "p0Emitted": len(p0_items), "deferredNonP0": max(0, len(other_items) - max_non_p0),
            "normalSuppressed": sum(1 for x in ingested if x["disposition"] == "NORMAL_SUPPRESSED"),
            "pollutionQuarantined": sum(1 for x in ingested if x["disposition"] == "POLLUTION_QUARANTINED"),
            "unchangedSuppressed": len(suppressed_reasons),
        }
        state["cycles"] = [*state.get("cycles", []), summary][-48:]
        save_state(store_dir, state)
        if reports:
            outbox_file = store_dir / "outbox" / f"{cycle_id}.md"
            atomic_write(outbox_file, ("\n\n---\n\n".join(r["reportText"] for r in reports) + "\n").encode("utf-8"))
            summary["outboxPath"] = outbox_file.as_posix()
    return {"summary": summary, "reports": reports, "ingested": ingested}


def evaluate_paired_efficiency(sample_events: list[dict[str, Any]], *, hours: int = 6) -> dict[str, Any]:
    """Compare legacy 30m naive full-poll reporting vs 2h incremental O(delta) deduped reporting on identical inputs."""
    legacy_ticks = hours * 2  # 30-min intervals
    new_ticks = max(1, hours // 2)  # 2-hour intervals
    legacy_reports = legacy_ticks * len(sample_events)
    legacy_fp = legacy_ticks * sum(1 for e in sample_events if e.get("normalBehavior") or str(e.get("eventKind") or "").upper() in NORMAL_EVENT_KINDS or e.get("evidenceGrade") == "INACCESSIBLE")
    with tempfile.TemporaryDirectory() as td:
        store = Path(td) / "paired"
        skey = compute_scope_key("paired-bench", "bench-user")
        emitted_total, fp_total, p0p1_seen = 0, 0, set()
        expected_critical = {str(e.get("anchorId")) for e in sample_events if e.get("evidenceGrade") == "DIRECT_VERIFIED" and e.get("proposedTier") in {"P0", "P1"} and not e.get("normalBehavior")}
        for tick_idx in range(new_ticks):
            batch = sample_events if tick_idx == 0 else [dict(e, signalId=f"{e.get('signalId','s')}-t{tick_idx}") for e in sample_events]
            res = run_incremental_check(REPO_ROOT, store, scope_key=skey, injected_signals=batch, cycle_source="paired-bench")
            st = load_state(store, skey)
            for rep in res["reports"]:
                emitted_total += 1
                r_obj = st["risks"][rep["riskId"]]
                if r_obj["riskTier"] in {"P0", "P1"}:
                    p0p1_seen.add(r_obj["anchorId"])
                if r_obj["anchorId"].startswith("normal-"):
                    fp_total += 1
                record_delivery_outcome(st, risk_id=rep["riskId"], outcome="VERIFIED_TEST_REACHED", receipt_ref=f"bench-{tick_idx}")
            save_state(store, st)
    return {
        "windowHours": hours,
        "baseline30mNaive": {"scheduledRuns": legacy_ticks, "reportsSent": legacy_reports, "falsePositives": legacy_fp, "missedCriticalCount": 0},
        "candidate2hIncremental": {"scheduledRuns": new_ticks, "reportsSent": emitted_total, "falsePositives": fp_total, "missedCriticalCount": len(expected_critical - p0p1_seen)},
        "reductionRatio": {"runsSavedPct": round((1 - new_ticks / max(1, legacy_ticks)) * 100, 1), "reportsSavedPct": round((1 - emitted_total / max(1, legacy_reports)) * 100, 1)},
    }


def _build_cli() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=REPO_ROOT)
    p.add_argument("--store-dir", type=Path, default=None)
    p.add_argument("--workspace-id", default="demo-1")
    p.add_argument("--user-scope", default="primary-user")
    sub = p.add_subparsers(dest="cmd", required=True)
    s_tk = sub.add_parser("tick")
    s_tk.add_argument("--signals-file", type=Path, default=None)
    s_tk.add_argument("--scheduled", action="store_true")
    sub.add_parser("status")
    s_dl = sub.add_parser("delegate-schedule")
    s_dl.add_argument("--setting-id", required=True)
    s_dl.add_argument("--target-interval", default="PT2H")
    s_dl.add_argument("--expected-prior", default="UNCONFIRMED")
    s_rc = sub.add_parser("reclaim-schedule")
    for fl in ("--setting-id", "--handoff-id", "--observed-value", "--receipt-ref"):
        s_rc.add_argument(fl, required=True)
    s_rc.add_argument("--verified", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_cli().parse_args(argv)
    root = args.root.resolve()
    store = (args.store_dir or (root / "data/agent-handoff/dot-risk-2h")).resolve()
    skey = compute_scope_key(args.workspace_id, args.user_scope)
    if args.cmd == "tick":
        inj = json.loads(args.signals_file.read_text(encoding="utf-8")) if args.signals_file else None
        out = run_incremental_check(root, store, scope_key=skey, injected_signals=inj, cycle_source="scheduled-2h" if args.scheduled else "cli-tick")
    elif args.cmd == "status":
        out = load_state(store, skey)
    elif args.cmd == "delegate-schedule":
        with state_lock(store):
            st = load_state(store, skey)
            out = issue_schedule_delegation(st, setting_id=args.setting_id, target_interval=args.target_interval, expected_prior=args.expected_prior)
            save_state(store, st)
    else:
        with state_lock(store):
            st = load_state(store, skey)
            out = reclaim_schedule_delegation(st, setting_id=args.setting_id, handoff_id=args.handoff_id, observed_value=args.observed_value, verified=args.verified, receipt_ref=args.receipt_ref)
            save_state(store, st)
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
