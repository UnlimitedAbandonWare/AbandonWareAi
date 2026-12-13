#!/usr/bin/env python3
"""Dual-commander (Antigravity vs Codex) ownership, duplicate-run fence, and edit-collision guard.

Coordinates over central_exec_coordinator.py Store mutex + commander-runs.json so neither
Antigravity nor Codex can launch duplicate work or conflicting edits on overlapping files.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as coord  # noqa: E402
from cli_subagent_interface import ErrorClass, TERMINAL_RUN_STATES  # noqa: E402

DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
ACTIVE_OR_UNKNOWN_STATES = frozenset({"RESERVED", "PENDING", "DISPATCHING", "RUNNING", "DELIVERY_UNKNOWN", "REMOTE_STATE_UNKNOWN"})
ALLOWED_COMMANDERS = frozenset(
    {"antigravity", "codex", "sol"}
    | {f"agy-{i:02d}" for i in range(1, 13)}
    | {f"codex-{i:02d}" for i in range(1, 13)}
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _runs_file(store_dir: Path) -> Path:
    return Path(store_dir) / "commander-runs.json"


def _load_runs_checked(store_dir: Path) -> tuple[dict[str, Any] | None, str]:
    fp = _runs_file(store_dir)
    if not fp.is_file():
        return {"schemaVersion": "awx.commander-runs.v1", "runs": {}}, ""
    try:
        doc = json.loads(fp.read_text(encoding="utf-8-sig"))
        if (
            isinstance(doc, dict)
            and isinstance(doc.get("runs"), dict)
            and all(isinstance(k, str) and isinstance(v, dict) for k, v in doc["runs"].items())
        ):
            return doc, ""
    except (OSError, ValueError):
        pass
    return None, "ledger_unreadable"


def _load_runs(store_dir: Path) -> dict[str, Any]:
    doc, _err = _load_runs_checked(store_dir)
    return doc if doc is not None else {"schemaVersion": "awx.commander-runs.v1", "runs": {}}


def _save_runs(store_dir: Path, doc: dict[str, Any]) -> None:
    fp = _runs_file(store_dir)
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_name(fp.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, fp)


def _norm_paths(paths: list[str] | None) -> list[str]:
    return sorted({coord.canon(p) for p in (paths or []) if str(p).strip()})


def begin_commander_run(
    *,
    work_identity: str,
    run_id: str,
    commander: str,
    provider: str,
    access: str = "read-only",
    allowed_paths: list[str] | None = None,
    replaces_run_id: str = "",
    initial_state: str = "RUNNING",
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Atomically check active coordinator claims and commander-run ledger before launching."""
    cmdr = str(commander or "").strip().lower()
    if cmdr not in ALLOWED_COMMANDERS:
        return {"ok": False, "errorClass": ErrorClass.SCOPE_CONFLICT.value, "reason": f"invalid_commander:{commander}"}
    init_state = str(initial_state or "RUNNING").strip().upper()
    if init_state not in ("RESERVED", "PENDING", "RUNNING"):
        init_state = "RUNNING"
    norm_paths = _norm_paths(allowed_paths) if access == "edit" else []
    store = coord.Store(store_dir)

    with store.mutex():
        coord_doc = store.load()
        changed = coord.reap_stale(coord_doc)
        if changed.get("claimsReaped") or changed.get("portAuthReaped"):
            store.save(coord_doc)
        ledger, load_err = _load_runs_checked(store_dir)
        if ledger is None:
            return {"ok": False, "errorClass": ErrorClass.SCOPE_CONFLICT.value, "reason": load_err}
        runs = ledger["runs"]

        # 1. Block duplicate workIdentity if any active/unconfirmed run exists (even with replaces_run_id).
        for existing_id, row in runs.items():
            if row.get("workIdentity") != work_identity:
                continue
            state = str(row.get("state") or "").upper()
            if state in ACTIVE_OR_UNKNOWN_STATES:
                why = "replacement_requires_reconciled_predecessor" if existing_id == replaces_run_id else "duplicate_or_unconfirmed_run_exists"
                return {
                    "ok": False,
                    "errorClass": ErrorClass.DUPLICATE_IN_FLIGHT.value,
                    "reason": why,
                    "blockingRunId": existing_id,
                    "blockingCommander": row.get("commander"),
                    "blockingState": state,
                }

        # 2. Block overlapping edit paths against live coordinator claims or active edit runs.
        if access == "edit" and norm_paths:
            for claim in coord_doc.get("claims") or []:
                c_paths = claim.get("paths") or []
                for p in norm_paths:
                    if any(coord.overlap(p, cp) for cp in c_paths):
                        return {
                            "ok": False,
                            "errorClass": ErrorClass.SCOPE_CONFLICT.value,
                            "reason": "coordinator_claim_overlap",
                            "blockingWorker": claim.get("worker"),
                            "blockingClaimId": claim.get("id"),
                            "path": p,
                        }
            for existing_id, row in runs.items():
                if str(row.get("state") or "").upper() not in ACTIVE_OR_UNKNOWN_STATES:
                    continue
                if row.get("access") != "edit":
                    continue
                for p in norm_paths:
                    if any(coord.overlap(p, ep) for ep in (row.get("allowedPaths") or [])):
                        return {
                            "ok": False,
                            "errorClass": ErrorClass.SCOPE_CONFLICT.value,
                            "reason": "commander_edit_overlap",
                            "blockingRunId": existing_id,
                            "blockingCommander": row.get("commander"),
                            "path": p,
                        }

        runs[run_id] = {
            "runId": run_id,
            "workIdentity": work_identity,
            "commander": cmdr,
            "provider": provider,
            "access": access,
            "allowedPaths": norm_paths,
            "state": init_state,
            "replacesRunId": replaces_run_id,
            "pid": os.getpid(),
            "startedAtUtc": _utc_now(),
            "endedAtUtc": "",
        }
        _save_runs(store_dir, ledger)
    return {"ok": True, "runId": run_id, "commander": cmdr, "state": init_state, "allowedPaths": norm_paths}


def mark_commander_run_running(
    *,
    run_id: str,
    reason: str = "provider_launched",
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Promote a RESERVED commander run to RUNNING once native spawn begins."""
    return finish_commander_run(run_id=run_id, state="RUNNING", reason=reason, store_dir=store_dir)


def finish_commander_run(
    *,
    run_id: str,
    state: str,
    reason: str = "",
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Update run state cleanly after provider exit (or mark REMOTE_STATE_UNKNOWN if unconfirmed)."""
    norm_state = str(state or "FAILED").upper()
    store = coord.Store(store_dir)
    with store.mutex():
        ledger, load_err = _load_runs_checked(store_dir)
        if ledger is None:
            return {"ok": False, "reason": load_err}
        row = ledger["runs"].get(run_id)
        if not isinstance(row, dict):
            return {"ok": False, "reason": "run_id_not_found"}
        row["state"] = norm_state
        row["reason"] = reason
        if norm_state in TERMINAL_RUN_STATES or norm_state == "DONE":
            row["endedAtUtc"] = _utc_now()
        _save_runs(store_dir, ledger)
    return {"ok": True, "runId": run_id, "state": norm_state}


def reconcile_commander_run(
    *,
    run_id: str,
    confirmed_terminal_state: str,
    reason: str = "reconciled",
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Resolve REMOTE_STATE_UNKNOWN once remote/native termination is confirmed."""
    state = str(confirmed_terminal_state or "").upper()
    if state not in TERMINAL_RUN_STATES:
        return {"ok": False, "reason": f"invalid_terminal_state:{state}"}
    return finish_commander_run(run_id=run_id, state=state, reason=reason, store_dir=store_dir)


def list_commander_runs(*, store_dir: Path = DEFAULT_STORE, active_only: bool = False) -> list[dict[str, Any]]:
    store = coord.Store(store_dir)
    with store.mutex():
        runs = list(_load_runs(store_dir).get("runs", {}).values())
    if active_only:
        return [r for r in runs if str(r.get("state") or "").upper() in ACTIVE_OR_UNKNOWN_STATES]
    return runs
