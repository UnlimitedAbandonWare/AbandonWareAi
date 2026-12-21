"""Pure normalization, verification and ownership rules for continuity packets."""
from __future__ import annotations

import re
from typing import Any

_ISOLATION_RE = re.compile(
    r"(?m)^Worktree isolation: worktreePath=\S+ canonicalRoot=\S+ writableRoot=\S+ canonicalWrites=rejected\s*$"
)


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


def _resolve_instruction_epoch(
    explicit: int | None, worker_entry: dict[str, Any], plan_worker: dict[str, Any],
) -> int | None:
    """Use the first specified epoch, including invalid values that prohibit reuse."""
    if explicit is not None:
        return _strict_epoch_or_none(explicit)
    for source in (worker_entry, plan_worker):
        epoch = source.get("instructionEpoch")
        if epoch is not None:
            return _strict_epoch_or_none(epoch)
    return 1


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
