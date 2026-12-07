#!/usr/bin/env python3
"""Antigravity Desktop Long-Session Context Sentinel & Anti-Pollution Engine.

Provides repository-side context integrity, compaction recovery, subagent claim
quarantine, tombstone enforcement, and 25-agent delta-pulse gatekeeping for
2-3+ hour Antigravity Desktop campaigns:

  1. Anchor-Delta-Tombstone State & <=2,400B Card (`awx.agy-anchor-delta-card.v1`):
     - ImmutableAnchor: initial goal + CAS-fenced `instructionChain` (`epoch`,
       `directiveSha256`, `supersedes`, active `constraints`, `nonGoals`).
     - VerifiedStateLedger: ONLY artifacts/checks backed by live disk `sha256`
       AND independent verification receipts (`SHA256_VERIFIED` / `SOL5_ACCEPTED`).
       Any 1-byte disk change demotes the entry to `STALE_PASS`; missing files
       demote to `EVIDENCE_UNAVAILABLE`.
     - ClaimQuarantine: subordinate worker `DONE`/`PASS` claims lacking
       independent receipts or full postimage SHA-256 equality (`OBSERVED_RETURN`,
       `RECEIPT_MISSING`, `PARTIAL_HASH_MISMATCH`).
     - SupersededTombstones: invalidated hypotheses, closed HOLDs, overridden
       earlier user constraints, and canonical superseded demo-1 caps/rules.
  2. Native `CHECKPOINT` (`# Resuming from a compaction`) Incremental Detector:
     - Byte-cursor reader on `transcript.jsonl` consuming newline-complete records
       only; immune to `USER_INPUT` / tool-output spoofing (`source=="SYSTEM"`,
       `type=="CHECKPOINT"`, `status=="DONE"`).
     - Emits at most ONE `<=899B` UTF-8 PreInvocation re-anchor response per
       checkpoint event key across process restarts and concurrent hook calls.
  3. 25-Agent Fleet Delta-Cursor & Budget Gatekeeper:
     - Suppresses unchanged status polls (`0B` model injection), enforces
       `<=1,199B` per delta pulse and `<=24,000B/h` parent injection budget,
       and separates `OBSERVED_RETURN` vs `SHA256_VERIFIED` vs `SOL5_ACCEPTED`.
  4. Dynamic Command Intensity Advisor:
     - Selects `direct-local`, `codex-subdealer`, `slim-wave`, or
       `full-5sol-20devin` from scope breadth, runnable trace-deduped count,
       and prior wave accepted-work per injected KB.

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8/cp949 safe, zero network calls.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as coord  # noqa: E402

SENTINEL_STATE_SCHEMA = "awx.agy-context-sentinel.state.v1"
ANCHOR_CARD_SCHEMA = "awx.agy-anchor-delta-card.v1"
REANCHOR_HOOK_SCHEMA = "awx.agy-checkpoint-reanchor.v1"
FLEET_DELTA_SCHEMA = "awx.agy-fleet-delta-pulse.v1"

DEFAULT_SENTINEL_ROOT = REPO_ROOT / "var" / "agy-context-sentinel"
MAX_CARD_BYTES = 2400
MAX_REANCHOR_WIRE_BYTES = 899
MAX_DELTA_PULSE_BYTES = 1199
HOURLY_PULSE_BUDGET_BYTES = 24000
MIN_PULSE_INTERVAL_SEC = 60.0
MAX_INCREMENTAL_READ_BYTES = 2 * 1024 * 1024

BINDING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
NON_RETRY_OR_429_RE = re.compile(
    r"(?<!\d)(?:401|403|429)(?!\d)|provider_http_(?:401|403|429)",
    re.I,
)


def _utf8_tail(text: str, max_bytes: int) -> str:
    raw = str(text or "").encode("utf-8")
    if len(raw) <= max_bytes:
        return str(text or "")
    return raw[-max_bytes:].decode("utf-8", errors="ignore")


def _strict_positive_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise ValueError(f"invalid-{name}:{val!r}")
    return val
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
COMPACTION_HEADER = "# Resuming from a compaction"

SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\bsk-[A-Za-z0-9_-]{16,}|"
    r"\bAIza[0-9A-Za-z_-]{20,}|"
    r"\bgh[pousr]_[A-Za-z0-9]{16,}|"
    r"(?i:authorization\s*:\s*bearer\s+[A-Za-z0-9._~+/=-]{8,})|"
    r"(?i:(?:api[_-]?key|secret|password|token|bearer))\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{12,}"
)

FORBIDDEN_PARTS = frozenset({".git", ".secrets", ".aws", "auth.json", "credentials.json", "id_rsa", "id_ed25519"})

CANONICAL_TOMBSTONE_RULES: tuple[tuple[str, re.Pattern[str], bool], ...] = (
    (
        "rule:stale_devin_cap@superseded",
        re.compile(
            r"\b(?:devin\s*(?:cap|max)|ownMaxInFlight|standingTargetDevin)\s*[:=]\s*(?:1|3|5|6|10|12|15)\b",
            re.I,
        ),
        False,
    ),
    (
        "rule:retired_agy_auto_trigger_tick@superseded",
        re.compile(r"\bAgyAutoTriggerTick\b"),
        False,
    ),
    (
        "rule:blocked_paid_or_ultrafast@superseded",
        re.compile(r"\bswe-2-1-[a-z0-9-]*lightning\b|--cloud\b", re.I),
        False,
    ),
    (
        "rule:contradictory_codex_yield_under_agy_owner@superseded",
        re.compile(r"\byield\s+to\s+Codex\b|\bhandoff_only\s*=\s*true\b", re.I),
        True,  # active only when executionOwner == "agy"
    ),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact_secrets(text: Any) -> str:
    return SECRET_RE.sub("[REDACTED]", str(text or ""))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8", errors="replace"))


def _compact_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _wire_len(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _is_plain_regular_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink >= 1


def _safe_repo_file_sha256(repo_root: Path, rel_path: str) -> tuple[str, str | None]:
    """Return `(canonical_rel_path, sha256_or_None)` rejecting traversal, links, and secret paths."""
    norm = coord.canon(rel_path)
    parts = norm.split("/")
    if any(p in FORBIDDEN_PARTS or p.startswith(".env") for p in parts):
        raise ValueError(f"forbidden-target-path:{norm}")
    root_res = repo_root.resolve()
    cur = root_res
    for part in parts:
        # Preserve actual case on case-insensitive Windows FS if parent exists
        matched = cur / part
        if cur.is_dir():
            try:
                with os.scandir(cur) as entries:
                    for entry in entries:
                        if entry.name.lower() == part.lower():
                            matched = Path(entry.path)
                            break
            except OSError:
                pass
        cur = matched
        try:
            st = cur.lstat()
            if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
                raise ValueError(f"symlink-or-reparse-rejected:{norm}")
        except FileNotFoundError:
            pass
    resolved = cur.resolve()
    resolved.relative_to(root_res)
    if not _is_plain_regular_file(cur):
        return norm, None
    with cur.open("rb") as fh:
        return norm, hashlib.file_digest(fh, "sha256").hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> bytes:
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(path, encoded)
    return encoded


class SentinelStore:
    """OS-mutex-protected persistent Anchor-Delta-Tombstone store."""

    def __init__(self, binding_id: str, *, root_dir: Path = DEFAULT_SENTINEL_ROOT) -> None:
        bid = str(binding_id or "").strip()
        if not BINDING_ID_RE.fullmatch(bid):
            raise ValueError(f"invalid-binding-id:{bid}")
        self.binding_id = bid
        self.dir = Path(root_dir) / bid
        self.state_path = self.dir / "state.json"
        self.snapshots_dir = self.dir / "snapshots"
        self.lock_store = coord.Store(self.dir / ".lock")

    def exists(self) -> bool:
        return self.state_path.is_file()

    def load_unlocked(self) -> dict[str, Any]:
        if not self.state_path.is_file() or not _is_plain_regular_file(self.state_path):
            raise FileNotFoundError(f"sentinel-state-not-found:{self.binding_id}")
        doc = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        if not isinstance(doc, dict) or doc.get("schema") != SENTINEL_STATE_SCHEMA:
            raise ValueError("sentinel-schema-mismatch")
        return doc

    def save_unlocked(self, doc: dict[str, Any], *, write_snapshot: bool = True) -> tuple[dict[str, Any], str]:
        doc["stateRev"] = int(doc.get("stateRev") or 0) + 1
        doc["updatedAtUtc"] = utc_now_iso()
        snap_ref = f"snapshots/rev-{doc['stateRev']:04d}.json"
        doc_for_snap = {k: v for k, v in doc.items() if k != "lastSnapshot"}
        snap_bytes = (json.dumps(doc_for_snap, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        snap_sha = _sha256_bytes(snap_bytes)
        if write_snapshot:
            _atomic_write_bytes(self.dir / snap_ref, snap_bytes)
        doc["lastSnapshot"] = {"ref": snap_ref, "sha256": snap_sha}
        _atomic_write_json(self.state_path, doc)
        return doc, snap_sha


def scan_tombstone_violations(
    text: str,
    *,
    execution_owner: str = "agy",
    custom_tombstones: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Return deterministic tombstone keys triggered by `text`."""
    hits: list[str] = []
    raw = str(text or "")
    if not raw:
        return hits
    is_agy = str(execution_owner or "").strip().lower() == "agy"
    for key, rx, only_agy in CANONICAL_TOMBSTONE_RULES:
        if only_agy and not is_agy:
            continue
        if rx.search(raw):
            hits.append(key)
    for row in custom_tombstones or []:
        if not isinstance(row, dict):
            continue
        val = str(row.get("matchText") or "").strip()
        tkey = str(row.get("key") or "").strip()
        if val and len(val) >= 4 and tkey and val.lower() in raw.lower() and tkey not in hits:
            hits.append(tkey)
    return hits


def sanitize_against_tombstones(
    text: str,
    *,
    execution_owner: str = "agy",
    custom_tombstones: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str]]:
    """Strip lines carrying superseded/contradictory tombstoned claims and return `(cleaned, hits)`."""
    clean_lines: list[str] = []
    all_hits: list[str] = []
    for line in redact_secrets(text).splitlines():
        line_hits = scan_tombstone_violations(line, execution_owner=execution_owner, custom_tombstones=custom_tombstones)
        if line_hits:
            for h in line_hits:
                if h not in all_hits:
                    all_hits.append(h)
            continue
        clean_lines.append(line)
    return "\n".join(clean_lines).strip(), all_hits


def init_sentinel(
    store: SentinelStore,
    *,
    campaign_id: str,
    goal: str,
    constraints: list[str] | None = None,
    non_goals: list[str] | None = None,
    execution_owner: str = "agy",
    next_check_id: str = "",
) -> dict[str, Any]:
    clean_goal = redact_secrets(goal).strip()
    if not clean_goal:
        raise ValueError("goal-required")
    owner = str(execution_owner or "agy").strip().lower()
    if owner not in {"agy", "codex"}:
        raise ValueError(f"invalid-execution-owner:{owner}")
    eff_constraints = [redact_secrets(c).strip() for c in (constraints or []) if str(c).strip()]
    eff_non_goals = [redact_secrets(n).strip() for n in (non_goals or []) if str(n).strip()]
    now = utc_now_iso()
    dir_sha = _sha256_text(clean_goal)
    doc: dict[str, Any] = {
        "schema": SENTINEL_STATE_SCHEMA,
        "campaignId": str(campaign_id or store.binding_id).strip()[:80],
        "bindingId": store.binding_id,
        "executionOwner": owner,
        "stateRev": 0,
        "instructionEpoch": 1,
        "checkpointEpoch": 0,
        "createdAtUtc": now,
        "updatedAtUtc": now,
        "lastMilestoneAtUtc": now,
        "immutableAnchor": {
            "initialGoal": clean_goal[:400],
            "activeGoal": clean_goal[:400],
            "instructionChain": [
                {
                    "epoch": 1,
                    "directiveSha256": dir_sha,
                    "supersedes": None,
                    "summary": clean_goal[:240],
                    "constraints": eff_constraints,
                    "nonGoals": eff_non_goals,
                    "atUtc": now,
                }
            ],
        },
        "verifiedStateLedger": [],
        "claimQuarantine": [],
        "supersededTombstones": [],
        "nextCheckId": redact_secrets(next_check_id).strip()[:120],
        "transcriptCursors": {},
        "emittedCheckpointKeys": [],
        "pulseGate": {
            "seq": 0,
            "lastDigest": "",
            "lastEmittedEpochSec": 0.0,
            "hourWindowStartSec": 0.0,
            "hourBytesUsed": 0,
            "suppressedPolls": 0,
            "deliveredPulses": 0,
        },
    }
    with store.lock_store.mutex():
        saved, _ = store.save_unlocked(doc)
        return saved


def ingest_directive_epoch(
    store: SentinelStore,
    *,
    directive_text: str,
    expected_instruction_epoch: int,
    new_goal: str | None = None,
    add_constraints: list[str] | None = None,
    remove_constraints: list[str] | None = None,
    add_non_goals: list[str] | None = None,
    close_holds: list[str] | None = None,
    invalidate_hypotheses: list[str] | None = None,
    invalidate_task_ids: list[str] | None = None,
    next_check_id: str | None = None,
) -> dict[str, Any]:
    """Atomically advance `instructionEpoch` via CAS, recording superseded tombstones and quarantining invalidated tasks."""
    exp_ep = _strict_positive_int(expected_instruction_epoch, "expected_instruction_epoch")
    clean_dir = redact_secrets(directive_text).strip()
    if not clean_dir:
        raise ValueError("directive-text-required")
    dir_sha = _sha256_text(clean_dir)

    with store.lock_store.mutex():
        doc = store.load_unlocked()
        cur_epoch = int(doc.get("instructionEpoch") or 1)
        chain = doc["immutableAnchor"]["instructionChain"]
        # Idempotent duplicate check on latest directive SHA-256
        if chain and chain[-1].get("directiveSha256") == dir_sha and exp_ep in (cur_epoch, cur_epoch - 1):
            return {"ok": True, "deduped": True, "instructionEpoch": cur_epoch, "stateRev": doc["stateRev"]}
        if exp_ep != cur_epoch:
            raise ValueError(f"instruction-epoch-cas-mismatch:expected={exp_ep},actual={cur_epoch}")

        new_epoch = cur_epoch + 1
        prev_row = chain[-1]
        active_constraints = list(prev_row.get("constraints") or [])
        active_non_goals = list(prev_row.get("nonGoals") or [])
        tombstones: list[dict[str, Any]] = list(doc.get("supersededTombstones") or [])

        for rem in remove_constraints or []:
            rem_s = redact_secrets(rem).strip()
            if not rem_s:
                continue
            active_constraints = [c for c in active_constraints if c != rem_s]
            tombstones.append({
                "key": f"constraint:{rem_s[:48]}@{cur_epoch}",
                "kind": "constraint",
                "matchText": rem_s[:80],
                "byEpoch": new_epoch,
                "causeRef": f"directive:{new_epoch}",
            })

        for add_c in add_constraints or []:
            c_s = redact_secrets(add_c).strip()
            if c_s and c_s not in active_constraints:
                active_constraints.append(c_s)

        for add_ng in add_non_goals or []:
            ng_s = redact_secrets(add_ng).strip()
            if ng_s and ng_s not in active_non_goals:
                active_non_goals.append(ng_s)

        for hold_id in close_holds or []:
            h_s = redact_secrets(hold_id).strip()
            if h_s:
                tombstones.append({
                    "key": f"hold:{h_s[:48]}@{cur_epoch}",
                    "kind": "closed_hold",
                    "matchText": h_s[:80],
                    "byEpoch": new_epoch,
                    "causeRef": f"directive:{new_epoch}",
                })

        for hyp in invalidate_hypotheses or []:
            hyp_s = redact_secrets(hyp).strip()
            if hyp_s:
                tombstones.append({
                    "key": f"hypothesis:{hyp_s[:48]}@{cur_epoch}",
                    "kind": "invalidated_hypothesis",
                    "matchText": hyp_s[:80],
                    "byEpoch": new_epoch,
                    "causeRef": f"directive:{new_epoch}",
                })

        if new_goal and redact_secrets(new_goal).strip():
            old_goal = doc["immutableAnchor"].get("activeGoal") or doc["immutableAnchor"]["initialGoal"]
            ng_clean = redact_secrets(new_goal).strip()[:400]
            if ng_clean != old_goal:
                tombstones.append({
                    "key": f"goal:superseded@{cur_epoch}",
                    "kind": "goal_override",
                    "matchText": old_goal[:80],
                    "byEpoch": new_epoch,
                    "causeRef": f"directive:{new_epoch}",
                })
                doc["immutableAnchor"]["activeGoal"] = ng_clean

        inv_tasks = {str(t).strip() for t in (invalidate_task_ids or []) if str(t).strip()}
        if inv_tasks:
            kept_verified: list[dict[str, Any]] = []
            quarantine = list(doc.get("claimQuarantine") or [])
            for item in doc.get("verifiedStateLedger") or []:
                if item.get("taskId") in inv_tasks:
                    quarantine.append({
                        "id": f"q-sup-{item.get('taskId')}-e{new_epoch}",
                        "epoch": item.get("epoch", cur_epoch),
                        "taskId": item.get("taskId"),
                        "runId": item.get("runId", ""),
                        "claim": "SUPERSEDED_BY_DIRECTIVE",
                        "reason": f"SUPERSEDED_AT_EPOCH_{new_epoch}",
                    })
                    tombstones.append({
                        "key": f"task:{item.get('taskId')}@{item.get('epoch', cur_epoch)}",
                        "kind": "superseded_task",
                        "matchText": "",
                        "byEpoch": new_epoch,
                        "causeRef": f"directive:{new_epoch}",
                    })
                else:
                    kept_verified.append(item)
            doc["verifiedStateLedger"] = kept_verified
            doc["claimQuarantine"] = quarantine

        now = utc_now_iso()
        chain.append({
            "epoch": new_epoch,
            "directiveSha256": dir_sha,
            "supersedes": cur_epoch,
            "summary": clean_dir[:240],
            "constraints": active_constraints,
            "nonGoals": active_non_goals,
            "atUtc": now,
        })
        doc["instructionEpoch"] = new_epoch
        doc["supersededTombstones"] = tombstones
        doc["lastMilestoneAtUtc"] = now
        if next_check_id is not None:
            doc["nextCheckId"] = redact_secrets(next_check_id).strip()[:120]
        saved, _ = store.save_unlocked(doc)
        return {"ok": True, "deduped": False, "instructionEpoch": new_epoch, "stateRev": saved["stateRev"]}


def record_subagent_outcome(
    store: SentinelStore,
    *,
    task_id: str,
    run_id: str,
    claimed_status: str,
    summary: str = "",
    postimages: dict[str, str] | None = None,
    independent_receipt: dict[str, Any] | None = None,
    worker_epoch: int | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Evaluate a worker return through the 3-tier evidence gate (`OBSERVED_RETURN` / `SHA256_VERIFIED` / `SOL5_ACCEPTED`)."""
    tid = str(task_id or "").strip()
    rid = str(run_id or "").strip()
    if not tid or not rid:
        raise ValueError("task_id_and_run_id_required")

    with store.lock_store.mutex():
        doc = store.load_unlocked()
        cur_epoch = int(doc.get("instructionEpoch") or 1)
        eff_epoch = _strict_positive_int(worker_epoch, "worker_epoch") if worker_epoch is not None else cur_epoch
        owner = str(doc.get("executionOwner") or "agy")
        tombstones = doc.get("supersededTombstones") or []

        clean_summary, tomb_hits = sanitize_against_tombstones(
            summary, execution_owner=owner, custom_tombstones=tombstones,
        )

        # Reject/quarantine late arrivals from a superseded task or future/invalid epoch
        superseded_task_keys = {
            t["key"].split("@", 1)[0]
            for t in tombstones
            if isinstance(t, dict) and str(t.get("kind")) == "superseded_task"
        }
        if eff_epoch < cur_epoch and (f"task:{tid}" in superseded_task_keys or tomb_hits):
            q_entry = {
                "id": f"q-{tid}-{rid[:12]}",
                "epoch": eff_epoch,
                "taskId": tid,
                "runId": rid,
                "claim": str(claimed_status or "DONE")[:32],
                "tier": "QUARANTINED",
                "reason": "STALE_EPOCH_OR_TOMBSTONE_CONFLICT",
                "tombstoneHits": tomb_hits,
            }
            doc["claimQuarantine"] = [x for x in doc["claimQuarantine"] if x.get("id") != q_entry["id"]] + [q_entry]
            saved, _ = store.save_unlocked(doc)
            return {"accepted": False, "tier": "QUARANTINED", "reason": q_entry["reason"], "stateRev": saved["stateRev"]}

        # Validate ALL postimages against live disk SHA-256 (never partial `any()`)
        declared_map = dict(postimages or {})
        verified_postimages: dict[str, str] = {}
        hash_failure_reason = ""
        if not declared_map:
            hash_failure_reason = "POSTIMAGES_EMPTY"
        else:
            for raw_p, expected_sha in declared_map.items():
                exp = str(expected_sha or "").strip().lower()
                if not SHA256_HEX_RE.fullmatch(exp):
                    hash_failure_reason = f"INVALID_DECLARED_SHA256:{raw_p}"
                    break
                try:
                    norm_p, live_sha = _safe_repo_file_sha256(repo_root, raw_p)
                except (coord.CoordError, ValueError) as exc:
                    hash_failure_reason = f"UNSAFE_PATH:{exc}"
                    break
                if live_sha is None:
                    hash_failure_reason = f"FILE_MISSING:{norm_p}"
                    break
                if live_sha != exp:
                    hash_failure_reason = f"HASH_MISMATCH:{norm_p}"
                    break
                verified_postimages[norm_p] = live_sha

        # Validate independent verification receipt (`verifier != tid/rid`)
        receipt_ok = False
        tier = "OBSERVED_RETURN"
        receipt_ref = None
        if isinstance(independent_receipt, dict):
            verifier = str(independent_receipt.get("verifier") or "").strip()
            verdict = str(independent_receipt.get("verdict") or "").strip().upper()
            r_id = str(independent_receipt.get("receiptId") or independent_receipt.get("threadId") or "").strip()
            if verifier and verifier not in {tid, rid, "self", "worker"} and verdict == "PASS" and r_id:
                receipt_ok = True
                receipt_ref = f"{verifier}:{r_id[:36]}"
                tier = "SOL5_ACCEPTED" if verifier.lower() in {"sol-5", "sol5", "sol-05"} else "SHA256_VERIFIED"

        if str(claimed_status or "").upper() not in {"DONE", "PASS", "VERIFIED", "COMPLETED"}:
            reason = f"NON_PASS_STATUS:{claimed_status}"
            receipt_ok = False
        elif hash_failure_reason:
            reason = hash_failure_reason
            receipt_ok = False
        elif not receipt_ok:
            reason = "RECEIPT_MISSING_OR_SELF_VERIFIED"
        else:
            reason = "OK"

        if not receipt_ok:
            q_entry = {
                "id": f"q-{tid}-{rid[:12]}",
                "epoch": eff_epoch,
                "taskId": tid,
                "runId": rid,
                "claim": str(claimed_status or "UNKNOWN")[:32],
                "tier": "OBSERVED_RETURN",
                "reason": reason[:80],
                "tombstoneHits": tomb_hits,
            }
            doc["claimQuarantine"] = [x for x in doc["claimQuarantine"] if x.get("id") != q_entry["id"]] + [q_entry]
            saved, _ = store.save_unlocked(doc)
            return {"accepted": False, "tier": "OBSERVED_RETURN", "reason": reason, "stateRev": saved["stateRev"]}

        # Promote to VerifiedStateLedger and remove any prior quarantine for this task
        v_entry = {
            "id": f"v-{tid}",
            "epoch": cur_epoch,
            "taskId": tid,
            "runId": rid,
            "tier": tier,
            "fact": clean_summary[:140] or f"{tid}:verified",
            "postimages": verified_postimages,
            "receiptRef": receipt_ref,
        }
        doc["verifiedStateLedger"] = [x for x in doc["verifiedStateLedger"] if x.get("taskId") != tid] + [v_entry]
        doc["claimQuarantine"] = [x for x in doc["claimQuarantine"] if x.get("taskId") != tid]
        doc["lastMilestoneAtUtc"] = utc_now_iso()
        saved, _ = store.save_unlocked(doc)
        return {"accepted": True, "tier": tier, "receiptRef": receipt_ref, "stateRev": saved["stateRev"]}


def reconcile_live_state(store: SentinelStore, *, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Demote any `verifiedStateLedger` entry to `STALE_PASS` or `EVIDENCE_UNAVAILABLE` if live bytes drifted."""
    with store.lock_store.mutex():
        doc = store.load_unlocked()
        kept: list[dict[str, Any]] = []
        demoted: list[dict[str, Any]] = []
        quarantine = list(doc.get("claimQuarantine") or [])

        for entry in doc.get("verifiedStateLedger") or []:
            p_map = entry.get("postimages") if isinstance(entry.get("postimages"), dict) else {}
            status_code = "OK"
            drifted_path = ""
            if not p_map:
                status_code = "EVIDENCE_UNAVAILABLE"
            else:
                for rel_p, rec_sha in p_map.items():
                    try:
                        _, live_sha = _safe_repo_file_sha256(repo_root, rel_p)
                    except Exception:
                        status_code = "EVIDENCE_UNAVAILABLE"
                        drifted_path = rel_p
                        break
                    if live_sha is None:
                        status_code = "EVIDENCE_UNAVAILABLE"
                        drifted_path = rel_p
                        break
                    if live_sha != rec_sha:
                        status_code = "STALE_PASS"
                        drifted_path = rel_p
                        break
            if status_code == "OK":
                kept.append(entry)
            else:
                dem_row = {
                    "id": f"q-demoted-{entry.get('taskId')}",
                    "epoch": entry.get("epoch", doc.get("instructionEpoch", 1)),
                    "taskId": entry.get("taskId"),
                    "runId": entry.get("runId", ""),
                    "claim": status_code,
                    "tier": status_code,
                    "reason": f"{status_code}:{drifted_path}"[:80],
                }
                quarantine = [q for q in quarantine if q.get("id") != dem_row["id"]] + [dem_row]
                demoted.append(dem_row)

        if demoted:
            doc["verifiedStateLedger"] = kept
            doc["claimQuarantine"] = quarantine
            saved, _ = store.save_unlocked(doc)
            rev = saved["stateRev"]
        else:
            rev = doc["stateRev"]
        return {
            "ok": True,
            "stateRev": rev,
            "verifiedCount": len(kept),
            "demotedCount": len(demoted),
            "demoted": demoted,
        }


def build_anchor_delta_card(
    store: SentinelStore,
    *,
    max_bytes: int = MAX_CARD_BYTES,
    reconcile: bool = True,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Project current state into a strictly `<= max_bytes` (default 2,400B) UTF-8 Anchor-Delta-Tombstone card."""
    cap = max(512, min(MAX_CARD_BYTES, int(max_bytes)))
    if reconcile:
        reconcile_live_state(store, repo_root=repo_root)
    with store.lock_store.mutex():
        doc = store.load_unlocked()
        snap = doc.get("lastSnapshot") or {"ref": "", "sha256": ""}
        anchor = doc["immutableAnchor"]
        full_chain = list(anchor.get("instructionChain") or [])
        # Older epochs establish provenance. Only the latest epoch supplies active instructions.
        chain_proj = [
            {
                "epoch": row["epoch"],
                "directiveSha256": row["directiveSha256"],
                "supersedes": row.get("supersedes"),
            }
            for row in full_chain
        ]
        if chain_proj:
            latest = full_chain[-1]
            chain_proj[-1].update(
                summary=latest.get("summary", ""),
                constraints=list(latest.get("constraints") or [])[-6:],
                nonGoals=list(latest.get("nonGoals") or [])[-4:],
            )
        verified_proj = [
            {
                "id": v["id"],
                "epoch": v["epoch"],
                "taskId": v["taskId"],
                "runId": v["runId"],
                "tier": v.get("tier", "SHA256_VERIFIED"),
                "postimages": v["postimages"],
                "receiptRef": v.get("receiptRef"),
            }
            for v in (doc.get("verifiedStateLedger") or [])
        ]
        claims_proj = [
            {
                "id": q["id"],
                "epoch": q.get("epoch", 1),
                "taskId": q.get("taskId"),
                "runId": q.get("runId", ""),
                "claim": q.get("claim"),
                "reason": q.get("reason"),
            }
            for q in (doc.get("claimQuarantine") or [])
        ]
        tombs_proj = [
            {
                "key": t["key"],
                "kind": t["kind"],
                "byEpoch": t["byEpoch"],
                "causeRef": t["causeRef"],
            }
            for t in (doc.get("supersededTombstones") or [])
        ]
        card: dict[str, Any] = {
            "v": 1,
            "schema": ANCHOR_CARD_SCHEMA,
            "campaign": doc["campaignId"],
            "binding": doc["bindingId"],
            "executionOwner": doc.get("executionOwner", "agy"),
            "stateRev": doc["stateRev"],
            "instructionEpoch": doc["instructionEpoch"],
            "checkpointEpoch": doc.get("checkpointEpoch", 0),
            "snapshot": {"ref": snap.get("ref", ""), "sha256": snap.get("sha256", "")},
            "immutableAnchor": {
                "goal": anchor.get("activeGoal") or anchor.get("initialGoal", ""),
                "initialGoal": anchor.get("initialGoal", ""),
                "instructionChain": chain_proj,
            },
            "verifiedStateLedger": verified_proj,
            "claimQuarantine": claims_proj,
            "supersededTombstones": tombs_proj,
            "omitted": {"instructions": 0, "verified": 0, "claims": 0, "tombstones": 0},
            "nextCheckId": doc.get("nextCheckId", ""),
        }

        # Deterministic compaction loop preserving initial + latest instruction epoch & snapshot pointer
        while len(_compact_json_bytes(card)) > cap:
            ic = card["immutableAnchor"]["instructionChain"]
            if len(ic) > 2:
                # Drop oldest middle instruction row (preserve index 0 = initial, index -1 = latest)
                ic.pop(1)
                card["omitted"]["instructions"] += 1
            elif len(card["claimQuarantine"]) > 2:
                card["claimQuarantine"].pop(0)
                card["omitted"]["claims"] += 1
            elif len(card["supersededTombstones"]) > 3:
                card["supersededTombstones"].pop(0)
                card["omitted"]["tombstones"] += 1
            elif len(card["verifiedStateLedger"]) > 2:
                card["verifiedStateLedger"].pop(0)
                card["omitted"]["verified"] += 1
            elif card["claimQuarantine"]:
                card["claimQuarantine"].pop(0)
                card["omitted"]["claims"] += 1
            elif card["supersededTombstones"]:
                card["supersededTombstones"].pop(0)
                card["omitted"]["tombstones"] += 1
            elif card["verifiedStateLedger"]:
                card["verifiedStateLedger"].pop(0)
                card["omitted"]["verified"] += 1
            elif len(ic) > 1:
                ic.pop(0)
                card["omitted"]["instructions"] += 1
            elif len(card["immutableAnchor"]["goal"]) > 80:
                card["immutableAnchor"]["goal"] = card["immutableAnchor"]["goal"][:77] + "..."
                card["immutableAnchor"]["initialGoal"] = card["immutableAnchor"]["initialGoal"][:77] + "..."
            else:
                # Reference-only fallback card (`SOL-01` & `SOL-05` R1 fix): guaranteed <=cap (even at 512B with 80-char Korean names)
                latest_sha = ic[-1]["directiveSha256"] if ic else ""
                goal_raw = anchor.get("activeGoal") or anchor.get("initialGoal", "")
                c_name = doc["campaignId"]
                b_name = doc["bindingId"]
                card = {
                    "v": 1,
                    "schema": ANCHOR_CARD_SCHEMA,
                    "referenceOnly": True,
                    "campaign": c_name[:24],
                    "binding": b_name[:32],
                    "executionOwner": doc.get("executionOwner", "agy"),
                    "stateRev": doc["stateRev"],
                    "instructionEpoch": doc["instructionEpoch"],
                    "checkpointEpoch": doc.get("checkpointEpoch", 0),
                    "snapshot": {"ref": snap.get("ref", ""), "sha256": snap.get("sha256", "")},
                    "nextCheckId": doc.get("nextCheckId", ""),
                    "immutableAnchor": {
                        "goal": goal_raw[:16],
                        "instructionChain": [{"epoch": doc["instructionEpoch"], "directiveSha256": latest_sha}],
                    },
                }
                while len(_compact_json_bytes(card)) > cap:
                    if card["immutableAnchor"].get("goal"):
                        g = card["immutableAnchor"]["goal"]
                        card["immutableAnchor"]["goal"] = g[:-4] if len(g) > 4 else ""
                    elif "goal" in card["immutableAnchor"]:
                        card["immutableAnchor"].pop("goal", None)
                    elif card.get("nextCheckId") and len(card["nextCheckId"].encode("utf-8")) > 32:
                        # An incomplete identifier cannot be run. Load the full check from the bound snapshot.
                        card.pop("nextCheckId")
                    elif len(card["campaign"]) > 8:
                        card["campaign"] = card["campaign"][:-4]
                    elif len(card["binding"]) > 8:
                        card["binding"] = card["binding"][:-8]
                    elif "nextCheckId" in card:
                        card.pop("nextCheckId")
                    else:
                        break
                break

        wire = _compact_json_bytes(card)
        if len(wire) > cap:
            raise ValueError(f"anchor-card-exceeds-cap:{len(wire)}>{cap}")
        return json.loads(wire.decode("utf-8"))


def detect_and_emit_checkpoint_reanchor(
    store: SentinelStore,
    *,
    conversation_id: str,
    transcript_path: Path,
    repo_root: Path = REPO_ROOT,
    max_wire_bytes: int = MAX_REANCHOR_WIRE_BYTES,
) -> dict[str, Any]:
    """Incrementally scan `transcript.jsonl` for completed `SYSTEM` `CHECKPOINT` records and emit `<=899B` re-anchor once."""
    conv = str(conversation_id or "").strip().lower()
    if not conv or not _is_plain_regular_file(transcript_path):
        return {"triggered": False, "reason": "transcript_unavailable", "hookResponse": {}}

    reconcile_info = reconcile_live_state(store, repo_root=repo_root)

    with store.lock_store.mutex():
        doc = store.load_unlocked()
        cursors = doc.setdefault("transcriptCursors", {})
        emitted = list(doc.get("emittedCheckpointKeys") or [])
        emitted_set = set(emitted)

        try:
            file_size = transcript_path.stat().st_size
        except OSError:
            return {"triggered": False, "reason": "stat_error", "hookResponse": {}}

        prev_offset = int(cursors.get(conv) or 0)
        if prev_offset < 0 or prev_offset > file_size:
            prev_offset = 0
        if file_size - prev_offset > MAX_INCREMENTAL_READ_BYTES:
            prev_offset = max(0, file_size - MAX_INCREMENTAL_READ_BYTES)

        try:
            with transcript_path.open("rb") as fh:
                if prev_offset > 0:
                    # Ensure alignment on newline if jumping due to MAX_INCREMENTAL_READ_BYTES
                    fh.seek(prev_offset)
                chunk = fh.read(MAX_INCREMENTAL_READ_BYTES + 1)
        except OSError:
            return {"triggered": False, "reason": "read_error", "hookResponse": {}}

        # Consume ONLY complete newline-terminated lines so half-written records wait for next invocation
        last_nl = chunk.rfind(b"\n")
        if last_nl < 0:
            return {"triggered": False, "reason": "no_complete_newline_record", "hookResponse": {}}

        complete_bytes = chunk[: last_nl + 1]
        new_cursor = prev_offset + len(complete_bytes)

        newest_ckpt_key: str | None = None
        for raw_line in complete_bytes.splitlines():
            if b"CHECKPOINT" not in raw_line:
                continue
            try:
                rec = json.loads(raw_line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            # Strict host-origin verification: blocks USER_INPUT / tool-output spoofing
            if (
                rec.get("type") != "CHECKPOINT"
                or rec.get("source") != "SYSTEM"
                or rec.get("status") != "DONE"
            ):
                continue
            content = str(rec.get("content") or "")
            if not content.lstrip().startswith(COMPACTION_HEADER):
                continue
            created_at = str(rec.get("created_at") or rec.get("createdAt") or "")
            c_hash = _sha256_text(content)
            ev_key = _sha256_text(f"{conv}\x00{created_at}\x00{c_hash}")
            if ev_key not in emitted_set:
                newest_ckpt_key = ev_key

        cursors[conv] = new_cursor
        if newest_ckpt_key is None:
            # Persist advanced cursor quietly without bumping snapshot archive unnecessarily
            _atomic_write_json(store.state_path, doc)
            return {"triggered": False, "reason": "no_unseen_checkpoint", "hookResponse": {}}

        # New native compaction detected! Reserve emission atomically before returning.
        doc["checkpointEpoch"] = int(doc.get("checkpointEpoch") or 0) + 1
        emitted.append(newest_ckpt_key)
        doc["emittedCheckpointKeys"] = emitted[-64:]
        saved, snap_sha = store.save_unlocked(doc, write_snapshot=True)

        anchor = saved["immutableAnchor"]
        latest_inst = (anchor.get("instructionChain") or [{}])[-1]
        active_goal = str(anchor.get("activeGoal") or anchor.get("initialGoal") or "")[:140]
        v_cnt = len(saved.get("verifiedStateLedger") or [])
        q_cnt = len(saved.get("claimQuarantine") or [])
        t_cnt = len(saved.get("supersededTombstones") or [])
        dem_cnt = int(reconcile_info.get("demotedCount") or 0)
        snap_ref = saved["lastSnapshot"]["ref"]

        msg = (
            f"[AGY-REANCHOR ckpt={saved['checkpointEpoch']} rev={saved['stateRev']} "
            f"instEpoch={saved['instructionEpoch']} owner={saved.get('executionOwner','agy')}] "
            f"goal=\"{active_goal}\" | verified={v_cnt} quarantined={q_cnt} staleDemoted={dem_cnt} tombstones={t_cnt} | "
            f"snap={snap_ref}({snap_sha[:12]}) | Latest epoch={saved['instructionEpoch']} supersedes prior requests; "
            f"query agy_turn_cockpit(focus='continuity:{saved['bindingId']}') before re-reading history."
        )
        hook_resp = {"injectSteps": [{"ephemeralMessage": msg}]}
        while len(json.dumps(hook_resp, ensure_ascii=False).encode("utf-8")) > int(max_wire_bytes):
            if len(active_goal) > 36:
                active_goal = active_goal[:-20].rstrip() + "..."
                msg = (
                    f"[AGY-REANCHOR ckpt={saved['checkpointEpoch']} rev={saved['stateRev']} "
                    f"instEpoch={saved['instructionEpoch']} owner={saved.get('executionOwner','agy')}] "
                    f"goal=\"{active_goal}\" | verified={v_cnt} quarantined={q_cnt} tomb={t_cnt} | "
                    f"snap={snap_sha[:12]} | Call agy_turn_cockpit(focus='continuity:{saved['bindingId']}')."
                )
                hook_resp = {"injectSteps": [{"ephemeralMessage": msg}]}
            else:
                msg = (
                    f"[AGY-REANCHOR ckpt={saved['checkpointEpoch']} rev={saved['stateRev']} "
                    f"epoch={saved['instructionEpoch']}] snap={snap_sha[:12]} "
                    f"continuity:{saved['bindingId']}"
                )
                hook_resp = {"injectSteps": [{"ephemeralMessage": msg}]}
                break

        wire_bytes = len(json.dumps(hook_resp, ensure_ascii=False).encode("utf-8"))
        if wire_bytes > int(max_wire_bytes):
            return {"triggered": False, "reason": "wire_budget_exceeded", "hookResponse": {}}
        return {
            "triggered": True,
            "checkpointEpoch": saved["checkpointEpoch"],
            "instructionEpoch": saved["instructionEpoch"],
            "stateRev": saved["stateRev"],
            "eventKey": newest_ckpt_key,
            "wireBytes": wire_bytes,
            "hookResponse": hook_resp,
        }


def gatekeep_fleet_pulse(
    store: SentinelStore,
    *,
    manifest_path: str,
    jobs_map: dict[str, Any],
    supervisor_running: bool = True,
    now_epoch: float | None = None,
    max_bytes: int = MAX_DELTA_PULSE_BYTES,
) -> dict[str, Any]:
    """Convert raw 20-worker fleet state into a delta-only, rate-bounded `<=1,199B` pulse (`0B` when unchanged)."""
    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    cap = max(400, min(MAX_DELTA_PULSE_BYTES, int(max_bytes)))

    compact_jobs: dict[str, tuple[str, str, bool, str, bool, str]] = {}
    urgent = False
    observed_return = 0
    sha_verified = 0
    sol5_accepted = 0
    blocked_4xx = 0
    unrepaired = 0

    for jid in sorted(jobs_map):
        row = jobs_map[jid] if isinstance(jobs_map[jid], dict) else {}
        stage = str(row.get("stage") or "UNKNOWN").upper()
        state = str(row.get("state") or "").upper()
        accepted = bool(row.get("accepted"))
        verified_by = str(row.get("verifiedBy") or "").strip().lower()[:24]
        # Concatenate ALL untruncated reason/error/status fields so 401/403/429 past char 64 or in `reason` alongside `blockerReason` is NEVER missed
        reason_parts = [
            str(row.get(k) or "").strip()
            for k in ("blockerReason", "reason", "error", "statusCode", "httpStatus")
            if row.get(k) is not None and not isinstance(row.get(k), bool) and str(row.get(k) or "").strip()
        ]
        full_reason = " | ".join(reason_parts)
        has_4xx = bool(NON_RETRY_OR_429_RE.search(full_reason))
        reason_sig = _sha256_text(full_reason)[:12] if full_reason else ""
        compact_jobs[jid] = (stage, state, accepted, verified_by, has_4xx, reason_sig)
        if state in {"DONE", "RETURNED"} and not accepted and stage not in {"PASS"}:
            observed_return += 1
        if stage == "PASS" or accepted:
            if verified_by in {"sol-5", "sol5", "sol-05"}:
                sol5_accepted += 1
            else:
                sha_verified += 1
        if stage in {"FAIL", "BLOCKED", "ACCESS_HOLD"} or state in {"FAILED", "BLOCKED"}:
            unrepaired += 1
            urgent = True
        if has_4xx:
            blocked_4xx += 1
            urgent = True

    digest = _sha256_bytes(_compact_json_bytes({"sup": supervisor_running, "jobs": compact_jobs}))

    with store.lock_store.mutex():
        doc = store.load_unlocked()
        pg = doc.setdefault("pulseGate", {
            "seq": 0, "lastDigest": "", "lastEmittedEpochSec": 0.0,
            "hourWindowStartSec": now_ts, "hourBytesUsed": 0,
            "suppressedPolls": 0, "deliveredPulses": 0, "jobStages": {},
        })
        if now_ts - float(pg.get("hourWindowStartSec") or 0.0) >= 3600.0:
            pg["hourWindowStartSec"] = now_ts
            pg["hourBytesUsed"] = 0

        if digest == pg.get("lastDigest"):
            pg["suppressedPolls"] = int(pg.get("suppressedPolls") or 0) + 1
            _atomic_write_json(store.state_path, doc)
            return {
                "deliverToModel": False,
                "reason": "unchanged_suppressed",
                "seq": pg.get("seq", 0),
                "wireBytes": 0,
                "suppressedPolls": pg["suppressedPolls"],
            }

        since_last = now_ts - float(pg.get("lastEmittedEpochSec") or 0.0)
        if not urgent and pg.get("lastEmittedEpochSec", 0.0) > 0 and since_last < MIN_PULSE_INTERVAL_SEC:
            pg["suppressedPolls"] = int(pg.get("suppressedPolls") or 0) + 1
            _atomic_write_json(store.state_path, doc)
            return {
                "deliverToModel": False,
                "reason": "min_interval_throttled",
                "seq": pg.get("seq", 0),
                "wireBytes": 0,
                "retryAfterSec": round(MIN_PULSE_INTERVAL_SEC - since_last, 1),
            }

        prev_stages: dict[str, list[Any]] = pg.get("jobStages") if isinstance(pg.get("jobStages"), dict) else {}
        transitions: list[dict[str, Any]] = []
        for jid, cur_tuple in compact_jobs.items():
            prev_t = tuple(prev_stages.get(jid) or ())
            if prev_t != cur_tuple:
                tags = []
                if cur_tuple[3]:
                    tags.append(cur_tuple[3])
                if cur_tuple[4]:
                    tags.append("4xx")
                elif cur_tuple[5]:
                    tags.append(f"r:{cur_tuple[5][:6]}")
                to_label = f"{cur_tuple[0]}:{cur_tuple[1]}" + (f"({','.join(tags)})" if tags else "")
                transitions.append({
                    "id": _utf8_tail(jid, 36),
                    "from": prev_t[0] if prev_t else "NEW",
                    "to": to_label,
                })

        next_seq = int(pg.get("seq") or 0) + 1
        packet: dict[str, Any] = {
            "schema": FLEET_DELTA_SCHEMA,
            "manifest": _utf8_tail(str(manifest_path), 48),
            "instructionEpoch": doc["instructionEpoch"],
            "nextSeq": next_seq,
            "supervisorRunning": supervisor_running,
            "evidenceTiers": {
                "observedReturnUnverified": observed_return,
                "sha256Verified": sha_verified,
                "sol5Accepted": sol5_accepted,
            },
            "unrepairedFailures": unrepaired,
            "blocked4xx": blocked_4xx,
            "transitions": transitions,
            "hasMore": False,
        }
        while len(_compact_json_bytes(packet)) > cap and packet["transitions"]:
            packet["transitions"].pop()
            packet["hasMore"] = True
        while len(_compact_json_bytes(packet)) > cap:
            if packet.get("manifest"):
                m_cur = str(packet["manifest"])
                packet["manifest"] = _utf8_tail(m_cur, max(0, len(m_cur.encode("utf-8")) // 2 - 4))
                if len(packet["manifest"].encode("utf-8")) <= 4:
                    packet["manifest"] = ""
            else:
                break

        wire = _compact_json_bytes(packet)
        if len(wire) > cap:
            raise ValueError(f"delta-pulse-exceeds-cap:{len(wire)}>{cap}")
        wlen = len(wire)
        if int(pg.get("hourBytesUsed") or 0) + wlen > HOURLY_PULSE_BUDGET_BYTES and not urgent:
            pg["suppressedPolls"] = int(pg.get("suppressedPolls") or 0) + 1
            _atomic_write_json(store.state_path, doc)
            return {
                "deliverToModel": False,
                "reason": "hourly_parent_budget_reached",
                "seq": pg.get("seq", 0),
                "wireBytes": 0,
                "hourBytesUsed": pg["hourBytesUsed"],
            }

        pg["seq"] = next_seq
        pg["lastDigest"] = digest
        pg["lastEmittedEpochSec"] = now_ts
        pg["hourBytesUsed"] = int(pg.get("hourBytesUsed") or 0) + wlen
        pg["deliveredPulses"] = int(pg.get("deliveredPulses") or 0) + 1
        pg["jobStages"] = {k: list(v) for k, v in compact_jobs.items()}
        _atomic_write_json(store.state_path, doc)
        return {
            "deliverToModel": True,
            "seq": next_seq,
            "wireBytes": wlen,
            "packet": json.loads(wire.decode("utf-8")),
        }


def recommend_command_intensity(
    *,
    file_count: int,
    domain_count: int,
    runnable_after_reuse: int,
    needs_independent_review: bool = False,
    provider_headroom: int = 8,
    prev_slim_eff: float | None = None,
    prev_full_eff: float | None = None,
) -> dict[str, Any]:
    """Select optimal orchestration intensity maximizing accepted quality per parent context byte (`SOL-03`)."""
    fc = max(0, int(file_count))
    dc = max(1, int(domain_count))
    runnable = max(0, int(runnable_after_reuse))
    headroom = max(0, int(provider_headroom))

    if fc <= 2 and runnable <= 1:
        if needs_independent_review:
            return {
                "mode": "codex-subdealer",
                "solCount": 0,
                "devinCount": 0,
                "wireCapBytes": 1599,
                "reason": "localized_scope_surgical_subdealer",
            }
        return {
            "mode": "direct-local",
            "solCount": 0,
            "devinCount": 0,
            "wireCapBytes": 0,
            "reason": "narrow_scope_zero_fanout_overhead",
        }

    # Efficiency downshift guard: if prior full wave yielded fewer accepted checks/KB than slim wave, stay slim
    efficiency_downshift = (
        prev_slim_eff is not None
        and prev_full_eff is not None
        and prev_full_eff < prev_slim_eff
    )

    if dc >= 3 and runnable >= 7 and headroom >= 4 and not efficiency_downshift:
        return {
            "mode": "full-5sol-20devin",
            "solCount": 5,
            "devinCount": min(20, runnable),
            "wireCapBytes": MAX_DELTA_PULSE_BYTES,
            "reason": "multi_domain_high_parallelism_admitted",
        }

    return {
        "mode": "slim-wave",
        "solCount": 2,
        "devinCount": max(1, min(6, runnable if runnable > 0 else fc)),
        "wireCapBytes": MAX_DELTA_PULSE_BYTES,
        "reason": "efficiency_downshift_to_slim" if efficiency_downshift else "bounded_multi_file_slim_wave",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Antigravity Long-Session Context Sentinel CLI")
    ap.add_argument("--root", type=Path, default=DEFAULT_SENTINEL_ROOT)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init")
    p_init.add_argument("--binding", required=True)
    p_init.add_argument("--campaign", default="")
    p_init.add_argument("--goal", required=True)
    p_init.add_argument("--owner", default="agy", choices=("agy", "codex"))
    p_init.add_argument("--constraint", action="append", default=[])
    p_init.add_argument("--non-goal", action="append", default=[])
    p_init.add_argument("--next-check", default="")

    p_dir = sub.add_parser("ingest-directive")
    p_dir.add_argument("--binding", required=True)
    p_dir.add_argument("--expected-epoch", type=int, required=True)
    p_dir.add_argument("--text", required=True)
    p_dir.add_argument("--new-goal", default=None)
    p_dir.add_argument("--add-constraint", action="append", default=[])
    p_dir.add_argument("--remove-constraint", action="append", default=[])

    p_card = sub.add_parser("card")
    p_card.add_argument("--binding", required=True)
    p_card.add_argument("--max-bytes", type=int, default=MAX_CARD_BYTES)

    p_rec = sub.add_parser("reconcile")
    p_rec.add_argument("--binding", required=True)

    p_ckpt = sub.add_parser("check-transcript")
    p_ckpt.add_argument("--binding", required=True)
    p_ckpt.add_argument("--conversation-id", required=True)
    p_ckpt.add_argument("--transcript", type=Path, required=True)

    args = ap.parse_args(argv)
    store = SentinelStore(args.binding, root_dir=args.root)
    if args.cmd == "init":
        out = init_sentinel(
            store,
            campaign_id=args.campaign or args.binding,
            goal=args.goal,
            constraints=args.constraint,
            non_goals=args.non_goal,
            execution_owner=args.owner,
            next_check_id=args.next_check,
        )
    elif args.cmd == "ingest-directive":
        out = ingest_directive_epoch(
            store,
            directive_text=args.text,
            expected_instruction_epoch=args.expected_epoch,
            new_goal=args.new_goal,
            add_constraints=args.add_constraint,
            remove_constraints=args.remove_constraint,
        )
    elif args.cmd == "card":
        out = build_anchor_delta_card(store, max_bytes=args.max_bytes, repo_root=args.repo_root)
    elif args.cmd == "reconcile":
        out = reconcile_live_state(store, repo_root=args.repo_root)
    elif args.cmd == "check-transcript":
        out = detect_and_emit_checkpoint_reanchor(
            store,
            conversation_id=args.conversation_id,
            transcript_path=args.transcript,
            repo_root=args.repo_root,
        )
    else:
        return 2
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
