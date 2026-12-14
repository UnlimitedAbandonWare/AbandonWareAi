#!/usr/bin/env python3
"""Bidirectional Devin <-> SOL 6.2 continuity handoff ledger and restart reconciliation."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import fleet_exec_trace as trace_mod  # noqa: E402
from devin_free_model_policy import MANAGED_MODEL_FAMILIES, managed_model_id  # noqa: E402

HANDOFF_SCHEMA = "awx.orch.bidirectional-handoff.v1"
LEDGER_SCHEMA = "awx.orch.continuity-ledger.v1"
_ISOLATION_RE = re.compile(
    r"(?m)^Worktree isolation: worktreePath=\S+ canonicalRoot=\S+ writableRoot=\S+ canonicalWrites=rejected\s*$"
)
_BLOCKED_MODEL_RE = re.compile(r"(?:lightning|ultrafast|\bfast\b|--cloud|\bcloud\b|paid)", re.I)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _current_head(repo_root: Path) -> str:
    try:
        res = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--verify", "HEAD"],
            cwd=repo_root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", timeout=5, check=True,
        )
        head = res.stdout.strip()
        return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _scoped_hashes(paths: list[str], repo_root: Path) -> dict[str, str]:
    root = Path(repo_root).resolve()
    out: dict[str, str] = {}
    for rel in paths[:12]:
        try:
            cand = (root / rel).resolve()
            rel_parts = cand.relative_to(root).parts
            if any(p.lower() in {".git", ".secrets", ".aws", "auth.json"} or p.lower().startswith(".env") for p in rel_parts):
                continue
            if cand.is_file():
                with cand.open("rb") as fh:
                    out[str(rel)] = hashlib.file_digest(fh, "sha256").hexdigest()
        except (OSError, RuntimeError, ValueError):
            continue
    return out


def _strict_epoch_or_none(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        return None
    return val


def _packet_strict_epoch(pkt: Any) -> int | None:
    if not isinstance(pkt, dict):
        return None
    has_top = "instructionEpoch" in pkt and pkt.get("instructionEpoch") is not None
    ti = pkt.get("taskIdentity")
    if ti is not None and not isinstance(ti, dict):
        return None
    has_ti = isinstance(ti, dict) and "instructionEpoch" in ti and ti.get("instructionEpoch") is not None
    if not has_top and not has_ti:
        return 1
    if has_top and has_ti:
        p_top = _strict_epoch_or_none(pkt.get("instructionEpoch"))
        p_ti = _strict_epoch_or_none(ti.get("instructionEpoch"))
        return p_top if (p_top is not None and p_top == p_ti) else None
    raw_ep = pkt.get("instructionEpoch") if has_top else ti.get("instructionEpoch")
    return _strict_epoch_or_none(raw_ep)


def _task_identity_dict(pkt: Any) -> dict[str, Any]:
    ti = pkt.get("taskIdentity") if isinstance(pkt, dict) else None
    return ti if isinstance(ti, dict) else {}


def _packet_epoch_shape(pkt: dict[str, Any]) -> tuple[Any, ...]:
    has_top = "instructionEpoch" in pkt and pkt.get("instructionEpoch") is not None
    top_v = pkt.get("instructionEpoch") if has_top else None
    ti = _task_identity_dict(pkt)
    has_ti = "instructionEpoch" in ti and ti.get("instructionEpoch") is not None
    ti_v = ti.get("instructionEpoch") if has_ti else None
    return (has_top, type(top_v), top_v, has_ti, type(ti_v), ti_v)


def _coerce_epoch(val: Any, default: int = 1) -> int:
    parsed = _strict_epoch_or_none(val)
    return parsed if parsed is not None else default


def filter_remaining_acceptance(
    acceptance: list[str], completed_checks: list[Any] | None = None,
    *, base_commit: str = "", postimages: dict[str, str] | None = None,
    instruction_epoch: int | None = None,
) -> tuple[list[str], list[str]]:
    """Reuse only independently verified checks bound to the current source snapshot and strict int instructionEpoch."""
    if instruction_epoch is not None:
        req_ep = _strict_epoch_or_none(instruction_epoch)
        if req_ep is None:
            return [], [str(chk).strip() for chk in (acceptance or []) if str(chk).strip()]
    else:
        req_ep = None
    done_set: set[str] = set()
    for item in completed_checks or []:
        if not (
            isinstance(item, dict)
            and item.get("result") == "PASS"
            and item.get("check")
            and item.get("independentSession") is True
            and item.get("evidence")
            and base_commit
            and item.get("baseCommit") == base_commit
            and item.get("postimageSha256") == postimages
        ):
            continue
        if req_ep is not None:
            # Unversioned (`None`/omitted) defaults to epoch 1; any non-int (`"2"`, `True`, `0`, `-1`) is rejected
            if "instructionEpoch" not in item or item.get("instructionEpoch") is None:
                eff_item_ep = 1
            else:
                eff_item_ep = _strict_epoch_or_none(item.get("instructionEpoch"))
                if eff_item_ep is None:
                    continue
            if eff_item_ep != req_ep:
                continue
        done_set.add(str(item["check"]).strip())
    completed: list[str] = []
    remaining: list[str] = []
    for chk in acceptance or []:
        s = str(chk).strip()
        if not s:
            continue
        if s in done_set:
            completed.append(s)
        else:
            remaining.append(s)
    return completed, remaining


def _normalize_changed_files(packet: dict[str, Any] | None, postimages: dict[str, str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for cf in (packet or {}).get("changedFiles") or []:
        if isinstance(cf, dict) and cf.get("path"):
            p = str(cf["path"]).strip()
            sha = postimages.get(p) or str(cf.get("sha256") or "")
            out.append({"path": p, "sha256": sha})
            seen.add(p)
        elif isinstance(cf, str) and cf.strip():
            p = cf.strip()
            out.append({"path": p, "sha256": postimages.get(p) or ""})
            seen.add(p)
    for p, sha in postimages.items():
        if p not in seen:
            out.append({"path": p, "sha256": sha})
    return out[:12]


def _extract_completed_steps(worker_entry: dict[str, Any], packet: dict[str, Any] | None) -> list[str]:
    steps: list[str] = []
    for src in (worker_entry.get("completedSteps"), (packet or {}).get("completedSteps")):
        if isinstance(src, list):
            for s in src:
                t = str(s).strip()
                if t and t not in steps:
                    steps.append(t)
    summary = str((packet or {}).get("summary") or worker_entry.get("progressSummary") or "").strip()
    if summary and summary not in steps:
        steps.append(summary[:200])
    return steps[:8]


def _build_ownership_guard(
    direction: str, worker_entry: dict[str, Any], plan_worker: dict[str, Any],
    allowed: list[str], lease_released: bool, status: dict[str, Any],
) -> dict[str, Any]:
    claim = worker_entry.get("claim") if isinstance(worker_entry.get("claim"), dict) else {}
    prior_owner = str(worker_entry.get("executor") or ("sol-6.2" if direction == "sol62_to_devin" else "devin"))
    current_owner = "devin" if direction == "sol62_to_devin" else "sol-6.2"
    iso_m = _ISOLATION_RE.search(str(plan_worker.get("context") or worker_entry.get("context") or ""))
    observed_state = str(status.get("state") or "").upper()
    run_id = worker_entry.get("run_id") or status.get("run_id")
    terminal = observed_state in {"DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED", "EXITED_UNVERIFIED"}
    reconciled = not run_id or (terminal and status.get("run_id") == run_id and status.get("terminal") is True)
    return {
        "currentOwner": current_owner,
        "priorOwner": prior_owner,
        "claimId": claim.get("id") or "",
        "claimGen": claim.get("generation") if claim.get("generation") is not None else worker_entry.get("claimGen"),
        "leaseReleased": bool(lease_released or worker_entry.get("released")),
        "worktreePath": worker_entry.get("worktreePath") or (iso_m.group(0) if iso_m else ""),
        "conflictGuardPaths": list(allowed),
        "reconciledDelivery": reconciled and status.get("awaitingLatePublication") is not True,
    }


def _compress_handoff_context(
    direction: str, fleet_id: str, job_id: str, wid: str, old_run_id: str, goal: str,
    allowed: list[str], base_commit: str, postimages: dict[str, str], changed_files: list[dict[str, str]],
    failure_reason: str, failed_approaches: list[str], done_checks: list[str], remaining_checks: list[str],
    acceptance: list[str], eff_next: str, telemetry: dict[str, Any] | None, retry_len: int,
    instruction_epoch: int | None = None,
) -> tuple[str, str]:
    valid_ep = _strict_epoch_or_none(instruction_epoch)
    evidence = [f"file: {p} (sha256:{d[:12]})" for p, d in list(postimages.items())[:4]]
    if valid_ep is not None:
        evidence.insert(0, f"epoch={valid_ep}")
    if done_checks:
        evidence.insert(0, "done_checks=" + "|".join(done_checks[:3]))
    if telemetry and telemetry.get("recent_tools_tail"):
        evidence.append("last_tools=" + "|".join(telemetry["recent_tools_tail"][-3:]))
    compressed = reset_plan.build_compressed_context({
        "previousRunId": old_run_id or wid, "goal": goal, "baseCommit": base_commit,
        "target": allowed or [wid], "cause": failure_reason or direction, "evidence": evidence,
        "hashes": postimages, "verifiedArtifacts": changed_files, "failedApproaches": failed_approaches,
        "remaining": remaining_checks or acceptance[:3], "nextCheck": eff_next, "acceptance": acceptance[:6],
    }, limit=reset_plan.COMPRESSED_CONTEXT_LIMIT)
    seed_items: list[Any] = [direction, fleet_id, job_id, old_run_id, base_commit, sorted(postimages.items()), retry_len]
    if valid_ep is not None:
        seed_items.append(valid_ep)
    seed = json.dumps(seed_items, sort_keys=True)
    return "ho-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16], compressed


def build_handoff_packet(
    *, direction: str, fleet_id: str, job_id: str, worker_entry: dict[str, Any],
    status_row: dict[str, Any] | None = None, diagnosis: dict[str, Any] | None = None,
    plan_worker: dict[str, Any] | None = None, packet: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None, repo_root: Path = _REPO_ROOT,
    completed_checks: list[Any] | None = None, next_step: str = "", lease_released: bool = False,
    instruction_epoch: int | None = None,
) -> dict[str, Any]:
    """Build redacted bidirectional handoff packet covering all 7 continuity dimensions + instructionEpoch."""
    pw, s, diag = dict(plan_worker or {}), dict(status_row or {}), dict(diagnosis or {})
    wid = str(worker_entry.get("worker") or pw.get("worker") or job_id)
    old_run_id = str(s.get("run_id") or worker_entry.get("run_id") or "")
    allowed = list(pw.get("allowed_paths") or worker_entry.get("allowed_paths") or [])
    access = str(pw.get("access") or worker_entry.get("access") or ("edit" if allowed else "read-only"))
    acceptance = list(pw.get("acceptance") or worker_entry.get("acceptance") or ["Verify target behavior -> exit 0"])
    goal = str(pw.get("goal") or worker_entry.get("goal") or f"Complete remaining work for {wid}.")
    if instruction_epoch is not None:
        eff_epoch = _strict_epoch_or_none(instruction_epoch)
        epoch_invalid = eff_epoch is None
    elif worker_entry.get("instructionEpoch") is not None:
        eff_epoch = _strict_epoch_or_none(worker_entry.get("instructionEpoch"))
        epoch_invalid = eff_epoch is None
    elif pw.get("instructionEpoch") is not None:
        eff_epoch = _strict_epoch_or_none(pw.get("instructionEpoch"))
        epoch_invalid = eff_epoch is None
    else:
        eff_epoch = 1
        epoch_invalid = False
    base_commit, postimages = _current_head(repo_root), _scoped_hashes(allowed, repo_root)
    if epoch_invalid:
        done_checks, remaining_checks = [], [str(chk).strip() for chk in (acceptance or []) if str(chk).strip()]
    else:
        done_checks, remaining_checks = filter_remaining_acceptance(
            acceptance, completed_checks, base_commit=base_commit, postimages=postimages, instruction_epoch=eff_epoch,
        )
    preimages = dict(worker_entry.get("preimageSha256") or postimages)
    changed_files = _normalize_changed_files(packet, postimages)
    completed_steps = _extract_completed_steps(worker_entry, packet)
    failure_class = str(diag.get("failureClass") or worker_entry.get("failureClass") or "NONE")
    failure_reason = str(diag.get("reason") or s.get("reason") or worker_entry.get("blockerReason") or "")
    failed_approaches = reset_plan.collect_failed_approaches(s, packet or {}, diag, pw, worker_entry)
    retry_history = list(worker_entry.get("retryHistory") or [])
    if failure_reason and not any(isinstance(h, dict) and h.get("reason") == failure_reason for h in retry_history):
        retry_history.append({"class": failure_class, "reason": failure_reason[:120], "atUtc": _utc_now()})
    eff_next = next_step or (f"Run check: {remaining_checks[0]}" if remaining_checks else "Run final acceptance check")
    handoff_id, compressed = _compress_handoff_context(
        direction, fleet_id, job_id, wid, old_run_id, goal, allowed, base_commit, postimages,
        changed_files, failure_reason, failed_approaches, done_checks, remaining_checks, acceptance, eff_next,
        telemetry, len(retry_history), eff_epoch,
    )
    ownership = _build_ownership_guard(direction, worker_entry, pw, allowed, lease_released, s)
    valid_verif = (packet or {}).get("verification") or worker_entry.get("sol2Verification") or {"state": s.get("state") or worker_entry.get("state") or "UNKNOWN", "accepted": bool(s.get("accepted") or worker_entry.get("accepted"))}
    raw_doc = {
        "schema": HANDOFF_SCHEMA, "handoffId": handoff_id, "fleetId": fleet_id, "createdAtUtc": _utc_now(), "direction": direction,
        "instructionEpoch": 0 if epoch_invalid else (eff_epoch if eff_epoch is not None else 1),
        "taskIdentity": {"taskId": job_id, "worker": wid, "originalRunId": old_run_id, "direction": direction, "allowedPaths": allowed, "access": access, "priority": pw.get("priority", worker_entry.get("priority", 2)), "difficulty": pw.get("difficulty", worker_entry.get("difficulty", "medium")), "instructionEpoch": 0 if epoch_invalid else (eff_epoch if eff_epoch is not None else 1)},
        "progressState": {"goal": goal, "stage": worker_entry.get("stage") or "READY", "state": s.get("state") or worker_entry.get("state") or "READY", "progressSummary": completed_steps[0] if completed_steps else "", "completedSteps": completed_steps, "completedChecks": done_checks},
        "verifiedWork": {"changedFiles": changed_files, "baseCommit": base_commit, "preimageSha256": preimages, "postimageSha256": postimages, "validVerifications": valid_verif},
        "failureContext": {"failureClass": failure_class, "failureReason": failure_reason, "failedApproaches": failed_approaches, "retryHistory": retry_history[-10:]},
        "remainingPlan": {"remainingAcceptance": remaining_checks, "remainingWork": remaining_checks or [eff_next], "nextStep": eff_next},
        "ownershipGuard": ownership, "acceptanceContract": {"acceptance": acceptance, "requireIndependentVerify": True}, "compressedContext": compressed,
    }
    return trace_mod.redact_obj(raw_doc)


def build_sol62_to_devin_spec(
    handoff: dict[str, Any], *, target_model: str = "", repo_root: Path | None = None,
) -> dict[str, Any]:
    """Convert a SOL 6.2 -> Devin handoff packet into a lease-safe Devin continuation spec."""
    ti = handoff.get("taskIdentity") or {}
    ps = handoff.get("progressState") or {}
    vw = handoff.get("verifiedWork") or {}
    rp = handoff.get("remainingPlan") or {}
    og = handoff.get("ownershipGuard") or {}
    ac = handoff.get("acceptanceContract") or {}

    access = str(ti.get("access") or "read-only")
    allowed = list(ti.get("allowedPaths") or [])
    if access == "edit" and not og.get("leaseReleased"):
        raise ValueError("sol62_lease_not_released_before_devin_handoff")
    if og.get("reconciledDelivery") is not True:
        raise ValueError("sol62_delivery_unreconciled")
    if repo_root is not None and (not vw.get("baseCommit") or vw["baseCommit"] != _current_head(repo_root)
                                  or vw.get("postimageSha256") != _scoped_hashes(allowed, repo_root)):
        raise ValueError("handoff_source_snapshot_changed")

    model = str(target_model or managed_model_id()).strip()
    if _BLOCKED_MODEL_RE.search(model) or model not in MANAGED_MODEL_FAMILIES:
        model = managed_model_id()

    remaining = list(rp.get("remainingAcceptance") or [])
    if not remaining:
        full_acc = list(ac.get("acceptance") or [])
        remaining = full_acc[-1:] if full_acc else ["Verify target behavior -> exit 0"]

    wid = str(ti.get("worker") or ti.get("taskId") or "worker")
    hid = str(handoff.get("handoffId") or "ho-unknown")
    goal = f"[handoff={hid}; from=sol-6.2] {ps.get('goal') or wid}"[:650]
    ctx_payload = {
        "previousRunId": ti.get("originalRunId") or hid,
        "goal": ps.get("goal") or wid,
        "baseCommit": vw.get("baseCommit") or "",
        "target": allowed or [wid],
        "evidence": [
            *(f"completed={c}" for c in (ps.get("completedChecks") or [])[:3]),
            *(f"file: {p} (sha256:{str(d)[:12]})" for p, d in list((vw.get("postimageSha256") or {}).items())[:4]),
        ],
        "hashes": vw.get("postimageSha256") or {},
        "verifiedArtifacts": vw.get("changedFiles") or [],
        "failedApproaches": (handoff.get("failureContext") or {}).get("failedApproaches") or [],
        "remaining": remaining,
        "nextCheck": rp.get("nextStep") or "",
        "acceptance": remaining[:5],
    }
    iso_line = str(og.get("worktreePath") or "").strip()
    suffix = ("\n" + iso_line) if _ISOLATION_RE.match(iso_line) else ""
    ctx = reset_plan.build_compressed_context(ctx_payload, limit=reset_plan.COMPRESSED_CONTEXT_LIMIT - len(suffix)) + suffix
    return {
        "worker": wid, "title": f"{wid}-from-sol62"[:60], "goal": goal,
        "acceptance": remaining[:6], "allowed_paths": allowed, "access": access,
        "model": model, "priority": int(ti.get("priority") if ti.get("priority") is not None else 1),
        "difficulty": str(ti.get("difficulty") or "medium"), "handoffId": hid,
        "completedChecks": list(ps.get("completedChecks") or []), "context": ctx,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class ContinuityLedger:
    """Shared atomic handoff ledger & crash-recovery coordinator in store_dir."""

    def __init__(self, store_dir: Path | str) -> None:
        self.store_dir = Path(store_dir)
        self.ledger_path = self.store_dir / "continuity-handoffs.json"
        self._lock_store = coord.Store(self.store_dir / ".continuity-lock")

    def _load_unlocked(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.ledger_path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {"schema": LEDGER_SCHEMA, "handoffs": {}, "byJob": {}, "updatedAtUtc": _utc_now()}
        if (not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA
                or not isinstance(doc.get("handoffs"), dict) or not isinstance(doc.get("byJob"), dict)):
            raise ValueError("continuity-ledger-invalid")
        return doc

    def record_handoff(self, packet: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(packet, dict):
            raise ValueError("packet_dict_required")
        hid_raw = packet.get("handoffId")
        hid = hid_raw if isinstance(hid_raw, str) else str(hid_raw or "")
        if not hid:
            raise ValueError("handoffId_required")
        key = f"{packet.get('fleetId') or 'default'}:{_task_identity_dict(packet).get('taskId') or ''}"
        incoming_epoch = _packet_strict_epoch(packet)
        with self._lock_store.mutex():
            doc = self._load_unlocked()
            redacted = trace_mod.redact_obj(packet)
            redacted.pop("resumedBy", None)
            redacted.pop("registrationRef", None)
            if _packet_strict_epoch(redacted) != incoming_epoch:
                incoming_epoch = None
            existing_same_id = doc["handoffs"].get(hid)
            if isinstance(existing_same_id, dict):
                existing_epoch = _packet_strict_epoch(existing_same_id)
                existing_key = f"{existing_same_id.get('fleetId') or 'default'}:{_task_identity_dict(existing_same_id).get('taskId') or ''}"
                if (
                    incoming_epoch is None
                    or existing_epoch is None
                    or incoming_epoch != existing_epoch
                    or _packet_epoch_shape(existing_same_id) != _packet_epoch_shape(redacted)
                    or existing_key != key
                    or existing_same_id.get("verifiedWork") != redacted.get("verifiedWork")
                ):
                    raise ValueError(f"conflicting_handoff_id:{hid}")
                return packet
            if incoming_epoch is None:
                return packet
            cur_hid = doc["byJob"].get(key)
            cur_pkt = doc["handoffs"].get(cur_hid) if isinstance(cur_hid, str) and cur_hid else None
            cur_epoch = (_packet_strict_epoch(cur_pkt) or 0) if isinstance(cur_pkt, dict) else 0
            if (incoming_epoch > cur_epoch and isinstance(cur_pkt, dict)
                    and cur_pkt.get("registrationRef") is not None and cur_pkt.get("resumedBy") is None):
                raise ValueError("continuity-registration-unreconciled")
            if (incoming_epoch == cur_epoch and isinstance(cur_pkt, dict)
                    and (cur_pkt.get("registrationRef") is not None or cur_pkt.get("resumedBy") is not None)):
                raise ValueError("continuity-epoch-already-claimed")
            doc["handoffs"][hid] = redacted
            # Monotonic instructionEpoch fence: malformed (`None`) or older epochs never update `byJob` (even on empty ledger)
            if incoming_epoch >= cur_epoch:
                doc["byJob"][key] = hid
            doc["updatedAtUtc"] = _utc_now()
            _atomic_write_json(self.ledger_path, doc)
        return packet

    def get_latest(self, fleet_id: str, job_id: str, *, handoff_id: str | None = None) -> dict[str, Any] | None:
        key = f"{fleet_id or 'default'}:{job_id}"
        with self._lock_store.mutex():
            try:
                doc = self._load_unlocked()
            except (OSError, ValueError):
                return None
            hid = doc["byJob"].get(key)
            if not isinstance(hid, str) or not hid or (handoff_id is not None and handoff_id != hid):
                return None
            packet = doc["handoffs"].get(hid)
            if (
                isinstance(packet, dict)
                and _packet_strict_epoch(packet) is not None
                and packet.get("fleetId") == fleet_id
                and _task_identity_dict(packet).get("taskId") == job_id
            ):
                return packet
            return None

    @staticmethod
    def _current_packet(doc, handoff_id):
        packet = doc["handoffs"].get(handoff_id)
        if isinstance(packet, dict) and _packet_strict_epoch(packet) is not None:
            key = f"{packet.get('fleetId') or 'default'}:{_task_identity_dict(packet).get('taskId') or ''}"
            if doc["byJob"].get(key) == handoff_id:
                return packet
        return None

    def reserve_devin_registration(self, handoff_id: str, registration_ref: str) -> bool:
        """Fence concurrent callers before the provider sees a request."""
        if not re.fullmatch(r"[0-9a-f]{64}", registration_ref):
            return False
        with self._lock_store.mutex():
            try:
                doc = self._load_unlocked()
                packet = self._current_packet(doc, handoff_id)
                if packet is None or packet.get("resumedBy") is not None:
                    return False
                prior = packet.get("registrationRef")
                if prior is not None:
                    return prior == registration_ref
                packet["registrationRef"] = registration_ref
                doc["updatedAtUtc"] = _utc_now()
                _atomic_write_json(self.ledger_path, doc)
            except (OSError, ValueError):
                return False
            return True

    def mark_resumed(
        self, handoff_id: str, *, executor: str, run_id: str = "", resumed_at_utc: str = "",
        registration_ref: str | None = None,
    ) -> bool:
        with self._lock_store.mutex():
            try:
                doc = self._load_unlocked()
            except (OSError, ValueError):
                return False
            pkt = self._current_packet(doc, handoff_id)
            if pkt is None or not run_id or pkt.get("registrationRef") != registration_ref:
                return False
            prior = pkt.get("resumedBy")
            if prior is not None:
                return (isinstance(prior, dict) and prior.get("executor") == executor
                        and prior.get("runId") == run_id)
            pkt["resumedBy"] = {"executor": executor, "runId": run_id, "resumedAtUtc": resumed_at_utc or _utc_now()}
            doc["updatedAtUtc"] = _utc_now()
            try:
                _atomic_write_json(self.ledger_path, doc)
            except OSError:
                return False
            return True

    def reconcile_on_restart(
        self, manifest_doc: dict[str, Any], *, coord_store: coord.Store,
        pid_alive_fn: Callable[[Any], bool] | None = None,
    ) -> dict[str, Any]:
        """Preserve in-flight work and hold SOL jobs with unconfirmed delivery."""
        alive_fn = pid_alive_fn or (lambda pid: bool(pid) and coord.pid_state(pid)[0] == "alive")
        with coord_store.mutex():
            cdoc = coord_store.load()
            reaped = coord.reap_stale(cdoc)
            if reaped.get("claimsReaped") or reaped.get("portAuthReaped"):
                coord_store.save(cdoc)
        jobs = manifest_doc.get("jobs") if isinstance(manifest_doc.get("jobs"), dict) else {}
        summary = {"preservedCompleted": [], "preservedLiveSol": [], "recoveredInterruptedSol": [],
                   "unreconciledSol": [], "preservedInFlightDevin": [], "reapedClaims": reaped.get("claimsReaped", 0)}
        for jid, job in jobs.items():
            if not isinstance(job, dict):
                continue
            stg = str(job.get("stage") or "").upper()
            if stg in ("PASS", "SKIPPED"):
                summary["preservedCompleted"].append(jid)
                continue
            if job.get("executor") == "sol62_fallback" and stg in ("ACTIVE", "REVIEW", "SOL_DELIVERY_HOLD"):
                pid = job.get("solFallbackPid")
                if stg != "SOL_DELIVERY_HOLD" and (pid is None or alive_fn(pid)):
                    summary["preservedLiveSol"].append(jid)
                    continue
                job.update(stage="SOL_DELIVERY_HOLD", blockerReason="sol_delivery_unreconciled")
                summary["unreconciledSol"].append(jid)
            elif stg in ("ACTIVE", "SUBMITTING", "UNOBSERVED") and job.get("run_id"):
                summary["preservedInFlightDevin"].append(jid)
        return summary


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def isolate_polluted_attempt(
    *,
    task_id: str,
    attempt: int,
    prior_run_id: str,
    goal: str,
    acceptance_criteria: Sequence[str],
    deps: Sequence[str] = (),
    verified_files: Mapping[str, str] | None = None,
    open_issues: Sequence[str] = (),
    commander_slot: str = "",
    root_commander: str = "",
    base_commit: str = "",
    worktree_path: str = "",
    reconciled_reason: str = "context_pollution_isolated",
    raw_transcript: str = "",
    peer_claims: Sequence[str] = (),
) -> dict[str, Any]:
    """Sanitize a polluted or failed attempt for safe continuation.

    Preserves only verified task identity, acceptance contract, dependencies,
    open issues, worktree/base anchors, and confirmed file SHA-256 postimages while
    stripping raw transcripts and treating peer claims strictly as unverified notes.
    """
    del raw_transcript  # Deliberately dropped to block context pollution propagation.
    safe_files: dict[str, str] = {}
    for k, v in dict(verified_files or {}).items():
        path_clean = str(k).strip().replace("\\", "/")
        digest_clean = str(v).strip().lower()
        if not path_clean or not _SHA256_RE.fullmatch(digest_clean):
            raise ValueError(f"invalid_verified_file_sha256:{path_clean}")
        safe_files[path_clean] = digest_clean
    clean_acc = [
        trace_mod.redact_text(str(item).strip())[:240]
        for item in acceptance_criteria
        if str(item).strip()
    ]
    acc_blob = json.dumps(clean_acc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {
        "schema": "awx.continuity.isolated-packet.v1",
        "taskId": str(task_id),
        "attempt": max(1, int(attempt)),
        "priorRunId": str(prior_run_id),
        "commanderSlot": str(commander_slot),
        "rootCommander": str(root_commander or commander_slot),
        "goal": trace_mod.redact_text(str(goal or ""))[:240],
        "acceptanceCriteria": clean_acc,
        "acceptanceSha256": hashlib.sha256(acc_blob).hexdigest(),
        "deps": sorted({str(d).strip() for d in deps if str(d).strip()}),
        "worktreePath": str(worktree_path),
        "baseCommit": str(base_commit),
        "verifiedFiles": safe_files,
        "openIssues": [trace_mod.redact_text(str(x))[:180] for x in open_issues if str(x).strip()],
        "unverifiedPeerNotesCount": len(list(peer_claims or ())),
        "peerConclusionAdvisoryOnly": True,
        "transcriptStripped": True,
        "reconciledReason": str(reconciled_reason or "context_pollution_isolated"),
    }
