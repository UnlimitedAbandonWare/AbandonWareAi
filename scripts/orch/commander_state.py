#!/usr/bin/env python3
"""SQLite rollback-journal 13-signal protocol, 80-candidate pool, and Win32 Named Pipe wake-up.

Uses SQLite rollback journal (`journal_mode=DELETE`, `synchronous=EXTRA`, `BEGIN IMMEDIATE`)
rather than WAL on Windows Python 3.11.15 / SQLite 3.50.4 (prior to the SQLite 3.51.3 / 3.50.7
concurrent multi-connection WAL-reset fix).
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any

PROTOCOL_SCHEMA = "awx.shared-vision.commander-signal.v2"
PIPE_SCHEMA = "awx.pipe-wakeup.v1"

COMMANDER_SLOTS: dict[str, tuple[str, int, int]] = {
    "agy-01": ("Antigravity A — Infra & Env Stabilization", 2, 20),
    "agy-02": ("Antigravity B — Source Dev & Agent Command", 2, 20),
    "agy-03": ("Antigravity C — Unified Verification & Harmony", 1, 20),
    "codex-01": ("Codex Desktop 01 — Architecture & Integration", 2, 20),
    "codex-02": ("Codex Desktop 02 — Core Source & Harness", 2, 20),
    "codex-03": ("Codex Desktop 03 — Verification & Regression", 1, 20),
}
COMMANDER_ROLE_PROFILES: dict[str, dict[str, Any]] = {
    "agy-01": {"role": "infra-env", "focus": ["server-port-process", "mcp-powershell-bat-python", "post-boot-recovery", "build-refresh-guard"]},
    "agy-02": {"role": "source-command", "focus": ["source-analysis-edit", "devin-sol-dispatch", "codex-scope-sync", "shared-tools-skills"]},
    "agy-03": {"role": "verify-harmony", "focus": ["fleet-observation", "interference-audit", "independent-verify", "main-reflection-kpi"]},
    "codex-01": {"role": "arch-integrate", "focus": ["architecture", "queue-ownership", "patch-integration"]},
    "codex-02": {"role": "core-harness", "focus": ["application-source", "focused-harness", "worktree-lanes"]},
    "codex-03": {"role": "verify-regress", "focus": ["regression-suites", "browser-verify", "evidence-reconcile"]},
}
COMMANDER_CANDIDATE_CAP = 20
GLOBAL_CANDIDATE_CAP = 120
GLOBAL_DEVIN_EXECUTION_CAP = 20
GLOBAL_SOL62_SESSION_TARGET = 5
ANTIGRAVITY_ULTRA_UNIT_CAP = 28
DYNAMIC_SLOT_RE = re.compile(r"^(?:agy|codex)-(?:0[1-9]|1[0-2])$")
TOPOLOGY_SCHEMA = "awx.commander-topology.v1"


def is_valid_commander_slot(slot: str) -> bool:
    """Return True for valid baseline or adaptive desktop commander slots (agy-01..12, codex-01..12)."""
    return bool(DYNAMIC_SLOT_RE.fullmatch(str(slot or "").strip()))


def default_slot_spec(slot: str) -> tuple[str, int, int]:
    """Return (label, default_sol62_hint, candidate_limit) for any valid commander slot."""
    if slot in COMMANDER_SLOTS:
        return COMMANDER_SLOTS[slot]
    family, idx = slot.split("-", 1)
    if family == "agy":
        return (f"Antigravity Adaptive Slot {idx} — Fluid Role", 1, COMMANDER_CANDIDATE_CAP)
    return (f"Codex Desktop Adaptive Slot {idx} — Fluid Role", 1, COMMANDER_CANDIDATE_CAP)


def default_role_profile(slot: str) -> dict[str, Any]:
    """Return non-locked role profile metadata for a commander slot."""
    if slot in COMMANDER_ROLE_PROFILES:
        return {**COMMANDER_ROLE_PROFILES[slot], "fixed": False}
    return {
        "role": "adaptive-fluid",
        "fixed": False,
        "focus": ["analysis", "design", "implement", "verify", "optimize"],
    }

CANONICAL_13_SIGNALS: tuple[str, ...] = (
    "REQUEST",
    "RESERVED",
    "ACK",
    "RUNNING",
    "HEARTBEAT",
    "THROTTLED",
    "UNKNOWN",
    "HANDOFF",
    "COMPLETED",
    "VERIFIED",
    "ACCEPTED",
    "FAILED",
    "CANCELLED",
)

LEGACY_TO_V2_KIND: dict[str, str] = {
    "READY": "HEARTBEAT",
    "CLAIMED": "REQUEST",
    "WORKING": "RUNNING",
    "WAITING": "HEARTBEAT",
    "REVIEW_REQUEST": "HANDOFF",
    "HANDOFF": "HANDOFF",
    "ACK": "ACK",
    "CONFLICT": "FAILED",
    "RATE_LIMIT": "THROTTLED",
    "BLOCKED": "THROTTLED",
    "STALE": "UNKNOWN",
    "COMPLETED": "COMPLETED",
    "RELEASED": "CANCELLED",
}

TERMINAL_CANDIDATE_STATES = frozenset({"ACCEPTED", "FAILED", "CANCELLED", "RELEASED"})
ACTIVE_EXECUTION_STATES = frozenset({"RESERVED", "RUNNING", "HEARTBEAT", "UNKNOWN"})
PIPE_MAX_BYTES = 1024


class ProtocolError(Exception):
    """Domain error mapped cleanly onto Shared Vision exit codes."""

    def __init__(self, reason: str, code: int = 3) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


def _utc_now(now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return _utc_now(dt).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _sha256_json(obj: Any) -> str:
    encoded = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_local_db_path(db_path: Path) -> Path:
    resolved = db_path.resolve()
    raw = str(resolved)
    if raw.startswith("\\\\") and not raw.startswith("\\\\?\\"):
        raise ProtocolError("sqlite-network-path-forbidden", 6)
    return resolved


def db_path_for(store_dir: Path) -> Path:
    return Path(store_dir) / "protocol.sqlite3"


def connect_protocol_db(store_dir: Path) -> sqlite3.Connection:
    Path(store_dir).mkdir(parents=True, exist_ok=True)
    db_file = _validate_local_db_path(db_path_for(store_dir))
    conn = sqlite3.connect(str(db_file), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = DELETE;")
    conn.execute("PRAGMA synchronous = EXTRA;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    _ensure_schema(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS commanders (
            slot TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            default_sol62 INTEGER NOT NULL,
            candidate_limit INTEGER NOT NULL,
            instance TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL DEFAULT '',
            generation INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'UNREGISTERED',
            can_handoff INTEGER NOT NULL DEFAULT 0,
            cwd TEXT NOT NULL DEFAULT '',
            worktree TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            head TEXT NOT NULL DEFAULT '',
            counts_json TEXT NOT NULL DEFAULT '{}',
            incident_json TEXT NOT NULL DEFAULT '{}',
            reconciled TEXT NOT NULL DEFAULT '',
            updated_at_utc TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            root_commander TEXT NOT NULL,
            owner_slot TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'read',
            paths_json TEXT NOT NULL DEFAULT '[]',
            state TEXT NOT NULL,
            state_version INTEGER NOT NULL DEFAULT 1,
            ownership_epoch INTEGER NOT NULL DEFAULT 1,
            attempt INTEGER NOT NULL DEFAULT 1,
            parent_task_id TEXT NOT NULL DEFAULT '',
            goal TEXT NOT NULL DEFAULT '',
            feature TEXT NOT NULL DEFAULT '',
            deps_json TEXT NOT NULL DEFAULT '[]',
            scope_sha256 TEXT NOT NULL DEFAULT '',
            acceptance_sha256 TEXT NOT NULL DEFAULT '',
            base_commit TEXT NOT NULL DEFAULT '',
            worktree_id TEXT NOT NULL DEFAULT '',
            lease_ref TEXT NOT NULL DEFAULT '',
            deadline_utc TEXT NOT NULL DEFAULT '',
            provider_json TEXT NOT NULL DEFAULT '{}',
            model_json TEXT NOT NULL DEFAULT '{}',
            constraints_json TEXT NOT NULL DEFAULT '{}',
            rate_limit_json TEXT NOT NULL DEFAULT '{}',
            binding_json TEXT NOT NULL DEFAULT '{}',
            session_id TEXT NOT NULL DEFAULT '',
            subagent_ids_json TEXT NOT NULL DEFAULT '[]',
            waiting_for TEXT NOT NULL DEFAULT '',
            open_issues_json TEXT NOT NULL DEFAULT '[]',
            verification_json TEXT NOT NULL DEFAULT '{}',
            handoff_json TEXT NOT NULL DEFAULT '{}',
            claimed_at_utc TEXT NOT NULL DEFAULT '',
            updated_at_utc TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS candidate_reservations (
            candidate_id TEXT PRIMARY KEY,
            root_commander TEXT NOT NULL,
            owner_slot TEXT NOT NULL,
            task_id TEXT NOT NULL UNIQUE,
            provider TEXT NOT NULL DEFAULT 'devin',
            state TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS execution_runs (
            exec_key TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            provider TEXT NOT NULL,
            root_commander TEXT NOT NULL,
            owner_slot TEXT NOT NULL,
            state TEXT NOT NULL,
            reservation_id TEXT NOT NULL DEFAULT '',
            native_run_id TEXT NOT NULL DEFAULT '',
            native_session_id TEXT NOT NULL DEFAULT '',
            boot_id TEXT NOT NULL DEFAULT '',
            pid INTEGER NOT NULL DEFAULT 0,
            started_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS idempotency_receipts (
            idempotency_key TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            payload_sha256 TEXT NOT NULL,
            signal_id TEXT NOT NULL,
            signal_kind TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS signals (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            v2_kind TEXT NOT NULL,
            sender TEXT NOT NULL,
            target TEXT NOT NULL DEFAULT '',
            task_id TEXT NOT NULL DEFAULT '',
            session_id TEXT NOT NULL DEFAULT '',
            sender_generation INTEGER NOT NULL DEFAULT 0,
            attempt INTEGER NOT NULL DEFAULT 1,
            state_version INTEGER NOT NULL DEFAULT 1,
            ownership_epoch INTEGER NOT NULL DEFAULT 1,
            idempotency_key TEXT NOT NULL DEFAULT '',
            reply_to TEXT NOT NULL DEFAULT '',
            parent_task_id TEXT NOT NULL DEFAULT '',
            subagent_ids_json TEXT NOT NULL DEFAULT '[]',
            at_utc TEXT NOT NULL,
            envelope_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cand_active_root ON candidate_reservations(active, root_commander);
        CREATE INDEX IF NOT EXISTS idx_exec_state_prov ON execution_runs(state, provider);
        CREATE INDEX IF NOT EXISTS idx_signals_task ON signals(task_id, seq);
        """
    )


@contextmanager
def begin_immediate(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except sqlite3.Error:
            pass
        raise


def _bump_revision(conn: sqlite3.Connection, now_iso: str) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'revision'").fetchone()
    rev = int(row["value"]) if row else 0
    rev += 1
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('revision', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(rev),),
    )
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('updated_at_utc', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (now_iso,),
    )
    return rev


def _read_revision(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'revision'").fetchone()
    return int(row["value"]) if row else 0


def _read_topology_conn(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT value FROM meta WHERE key = 'topology_json'").fetchone()
    if not row:
        return None
    try:
        doc = json.loads(str(row["value"]))
        return doc if isinstance(doc, dict) else None
    except ValueError:
        return None


def _effective_commander_slots(conn: sqlite3.Connection) -> dict[str, tuple[str, int, int]]:
    """Build ordered active commander slots (baseline 3x3 + configured topology + active DB slots)."""
    slots = dict(COMMANDER_SLOTS)
    topo = _read_topology_conn(conn)
    if topo:
        agy_n = max(1, min(12, int(topo.get("agyTargetSessions") or 6)))
        codex_n = max(1, min(12, int(topo.get("codexTargetSessions") or 3)))
        for i in range(1, agy_n + 1):
            s = f"agy-{i:02d}"
            slots.setdefault(s, default_slot_spec(s))
        for i in range(1, codex_n + 1):
            s = f"codex-{i:02d}"
            slots.setdefault(s, default_slot_spec(s))
    for query in (
        "SELECT slot AS s FROM commanders",
        "SELECT DISTINCT root_commander AS s FROM candidate_reservations WHERE active = 1",
        "SELECT DISTINCT owner_slot AS s FROM tasks",
    ):
        for r in conn.execute(query):
            cand = str(r["s"] or "").strip()
            if is_valid_commander_slot(cand):
                slots.setdefault(cand, default_slot_spec(cand))
    ordered = sorted(slots, key=lambda k: (0 if k.startswith("agy-") else 1, int(k.split("-", 1)[1])))
    return {k: slots[k] for k in ordered}


def configure_commander_topology(
    store_dir: Path,
    *,
    agy_sessions: int = 6,
    codex_sessions: int = 3,
    sol62_pool: int = 5,
    devin_pool: int = 20,
    center_of_gravity: str = "agy-focused",
    role_hints: dict[str, str] | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Persist adaptive desktop session targets & shared pool settings without dropping active slots."""
    agy_n = max(1, min(12, int(agy_sessions)))
    codex_n = max(1, min(12, int(codex_sessions)))
    sol_n = max(1, min(GLOBAL_SOL62_SESSION_TARGET, int(sol62_pool)))
    devin_n = max(1, min(GLOBAL_DEVIN_EXECUTION_CAP, int(devin_pool)))
    center = str(center_of_gravity or "agy-focused").strip().lower()
    if center not in {"agy-focused", "balanced", "codex-focused", "demand-scaled"}:
        center = "agy-focused"
    now_iso = _iso()
    clean_hints = {
        k: str(v)[:120]
        for k, v in (role_hints or {}).items()
        if is_valid_commander_slot(k) and str(v or "").strip()
    }
    topo = {
        "schema": TOPOLOGY_SCHEMA,
        "configured": True,
        "agyTargetSessions": agy_n,
        "codexTargetSessions": codex_n,
        "sol62Pool": sol_n,
        "devinPool": devin_n,
        "centerOfGravity": center,
        "desktopBoundAgents": False,
        "roleLock": False,
        "mutablePerWave": True,
        "roleHints": clean_hints,
        "reason": str(reason or "")[:240],
        "updatedAtUtc": now_iso,
    }
    conn = connect_protocol_db(store_dir)
    try:
        with begin_immediate(conn):
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('topology_json', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(topo, ensure_ascii=False),),
            )
            for slot_list in ([f"agy-{i:02d}" for i in range(1, agy_n + 1)], [f"codex-{i:02d}" for i in range(1, codex_n + 1)]):
                for s in slot_list:
                    label, sol, cap = default_slot_spec(s)
                    conn.execute(
                        "INSERT OR IGNORE INTO commanders(slot, label, default_sol62, candidate_limit, status) "
                        "VALUES(?,?,?,?,'UNREGISTERED')",
                        (s, label, sol, cap),
                    )
            rev = _bump_revision(conn, now_iso)
    finally:
        conn.close()
    return {"ok": True, "revision": rev, "topology": topo}


def get_commander_topology(store_dir: Path) -> dict[str, Any]:
    """Read configured topology or return the unconfigured baseline descriptor."""
    conn = connect_protocol_db(store_dir)
    try:
        topo = _read_topology_conn(conn)
        if topo is not None:
            return topo
    finally:
        conn.close()
    return {
        "schema": TOPOLOGY_SCHEMA,
        "configured": False,
        "agyTargetSessions": 3,
        "codexTargetSessions": 3,
        "sol62Pool": GLOBAL_SOL62_SESSION_TARGET,
        "devinPool": GLOBAL_DEVIN_EXECUTION_CAP,
        "centerOfGravity": "balanced",
        "desktopBoundAgents": False,
        "roleLock": False,
        "mutablePerWave": True,
        "roleHints": {},
    }


def _ensure_root_commander(conn: sqlite3.Connection, slot: str, parent_task_id: str) -> str:
    if parent_task_id:
        prow = conn.execute("SELECT root_commander FROM tasks WHERE task_id = ?", (parent_task_id,)).fetchone()
        if prow and is_valid_commander_slot(str(prow["root_commander"])):
            return str(prow["root_commander"])
    if is_valid_commander_slot(slot):
        return slot
    return "codex-01" if str(slot).startswith("codex") else "agy-01"


def _has_dependency_cycle(conn: sqlite3.Connection, task_id: str, deps: list[str]) -> bool:
    if not deps:
        return False
    if task_id in deps:
        return True
    rows = {r["task_id"]: json.loads(r["deps_json"] or "[]") for r in conn.execute("SELECT task_id, deps_json FROM tasks")}
    rows[task_id] = list(deps)
    visited: set[str] = set()
    stack = list(deps)
    while stack:
        cur = stack.pop()
        if cur == task_id:
            return True
        if cur in visited:
            continue
        visited.add(cur)
        for nxt in rows.get(cur, ()):
            if nxt == task_id:
                return True
            if nxt not in visited:
                stack.append(nxt)
    return False


def _candidate_usage(conn: sqlite3.Connection) -> dict[str, Any]:
    eff_slots = _effective_commander_slots(conn)
    per_root = {slot: 0 for slot in eff_slots}
    for row in conn.execute(
        "SELECT root_commander, COUNT(*) AS cnt FROM candidate_reservations WHERE active = 1 GROUP BY root_commander"
    ):
        root = str(row["root_commander"])
        per_root[root] = int(row["cnt"])
    total = sum(per_root.values())
    global_limit = len(eff_slots) * COMMANDER_CANDIDATE_CAP
    return {
        "perRoot": per_root,
        "commanderLimit": COMMANDER_CANDIDATE_CAP,
        "totalOpen": total,
        "globalLimit": global_limit,
        "remainingGlobal": max(0, global_limit - total),
    }


def _active_execution_count(conn: sqlite3.Connection, provider: str | None = None) -> int:
    placeholders = ",".join("?" for _ in ACTIVE_EXECUTION_STATES)
    if provider:
        row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM execution_runs WHERE state IN ({placeholders}) AND provider = ?",
            (*ACTIVE_EXECUTION_STATES, provider),
        ).fetchone()
    else:
        row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM execution_runs WHERE state IN ({placeholders})",
            tuple(ACTIVE_EXECUTION_STATES),
        ).fetchone()
    return int(row["cnt"]) if row else 0


def _ultra_unit_usage(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compute non-double-counted Antigravity Ultra pool usage (28 on 3x3 baseline, dynamic when AGY > 3)."""
    eff_slots = _effective_commander_slots(conn)
    agy_slot_ceiling = sum(1 for s in eff_slots if s.startswith("agy-"))
    is_expanded = agy_slot_ceiling > 3
    unit_cap = (
        agy_slot_ceiling + GLOBAL_SOL62_SESSION_TARGET + GLOBAL_DEVIN_EXECUTION_CAP
        if is_expanded
        else ANTIGRAVITY_ULTRA_UNIT_CAP
    )
    active_agy_slots: set[str] = set()
    for crow in conn.execute("SELECT slot, status, instance FROM commanders WHERE slot LIKE 'agy-%'"):
        st = str(crow["status"] or "").upper()
        if crow["instance"] and st in {"READY", "CLAIMED", "WORKING", "WAITING", "RUNNING", "HEARTBEAT"}:
            active_agy_slots.add(str(crow["slot"]))
    placeholders = ",".join("?" for _ in ACTIVE_EXECUTION_STATES)
    exec_rows = conn.execute(
        f"SELECT task_id, root_commander, native_run_id, exec_key FROM execution_runs WHERE state IN ({placeholders})",
        tuple(ACTIVE_EXECUTION_STATES),
    ).fetchall()
    parent_map = {
        str(r["task_id"]): str(r["parent_task_id"] or "")
        for r in conn.execute("SELECT task_id, parent_task_id FROM tasks")
    }
    exec_task_ids = {str(r["task_id"]) for r in exec_rows}
    parents_with_active_children = {
        parent_map[tid] for tid in exec_task_ids if parent_map.get(tid) in exec_task_ids
    }
    unique_exec_units: set[str] = set()
    for r in exec_rows:
        if is_expanded and str(r["root_commander"] or "").startswith("codex-"):
            continue
        tid = str(r["task_id"])
        native_id = str(r["native_run_id"] or "").strip()
        # If a parent placeholder and its child both appear without distinct native run IDs, charge only the leaf execution.
        if tid in parents_with_active_children and not native_id:
            continue
        unit_key = f"native:{native_id}" if native_id else f"task:{tid}"
        unique_exec_units.add(unit_key)
    used = len(active_agy_slots) + len(unique_exec_units)
    return {
        "unitCap": unit_cap,
        "usedUnits": used,
        "remainingUnits": max(0, unit_cap - used),
        "activeAgyCommanders": len(active_agy_slots),
        "activeSubagentExecutions": len(unique_exec_units),
        "sol62Target": GLOBAL_SOL62_SESSION_TARGET,
        "devinExecutionCap": GLOBAL_DEVIN_EXECUTION_CAP,
        "doubleCountPrevented": True,
    }


def _next_signal_id(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS mx FROM signals").fetchone()
    nxt = (int(row["mx"]) if row else 0) + 1
    return f"s{nxt:08}"


def sync_v1_doc(store_dir: Path, doc: dict[str, Any]) -> None:
    """Import/mirror v1 Shared Vision commander state into SQLite inside one IMMEDIATE transaction."""
    conn = connect_protocol_db(store_dir)
    try:
        with begin_immediate(conn):
            now_iso = _iso()
            v1_rev = int(doc.get("revision") or 0)
            cur_rev = _read_revision(conn)
            target_rev = max(cur_rev, v1_rev)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('revision', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(target_rev),),
            )
            for slot, row in (doc.get("sessions") or {}).items():
                label, sol, devin = default_slot_spec(slot)
                conn.execute(
                    """
                    INSERT INTO commanders(slot, label, default_sol62, candidate_limit, instance, origin,
                        generation, status, can_handoff, cwd, worktree, branch, head, counts_json,
                        incident_json, reconciled, updated_at_utc)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(slot) DO UPDATE SET
                        label=excluded.label, default_sol62=excluded.default_sol62, candidate_limit=excluded.candidate_limit,
                        instance=excluded.instance, origin=excluded.origin, generation=excluded.generation,
                        status=excluded.status, can_handoff=excluded.can_handoff, cwd=excluded.cwd,
                        worktree=excluded.worktree, branch=excluded.branch, head=excluded.head,
                        counts_json=excluded.counts_json, incident_json=excluded.incident_json,
                        reconciled=excluded.reconciled, updated_at_utc=excluded.updated_at_utc
                    """,
                    (
                        slot, label, sol, devin,
                        str(row.get("instance") or ""), str(row.get("origin") or ""),
                        int(row.get("generation") or 0), str(row.get("status") or "UNREGISTERED"),
                        1 if row.get("canHandoff") else 0,
                        str(row.get("cwd") or ""), str(row.get("worktree") or ""),
                        str(row.get("branch") or ""), str(row.get("head") or ""),
                        json.dumps(row.get("counts") or {}, ensure_ascii=False),
                        json.dumps(row.get("incident") or {}, ensure_ascii=False),
                        str(row.get("reconciled") or ""),
                        str(row.get("updatedAtUtc") or now_iso),
                    ),
                )
            for task_id, t in (doc.get("tasks") or {}).items():
                existing = conn.execute("SELECT task_id, state_version FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
                if existing and int(existing["state_version"] or 1) > 1:
                    continue
                owner = str(t.get("owner") or "")
                state = str(t.get("state") or "CLAIMED")
                paths = list(t.get("paths") or [])
                deps = list(t.get("prerequisites") or [])
                src = dict(t.get("source") or {})
                verif = dict(t.get("verification") or {})
                if not existing:
                    conn.execute(
                        """
                        INSERT INTO tasks(task_id, root_commander, owner_slot, mode, paths_json, state,
                            state_version, ownership_epoch, attempt, goal, feature, deps_json, scope_sha256,
                            acceptance_sha256, base_commit, worktree_id, waiting_for, verification_json,
                            claimed_at_utc, updated_at_utc)
                        VALUES(?,?,?,?,?,?,1,?,1,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            task_id, owner, owner, str(t.get("mode") or "read"),
                            json.dumps(paths, ensure_ascii=False), state,
                            int(t.get("ownershipRevision") or 1), str(t.get("goal") or ""),
                            str(t.get("feature") or ""), json.dumps(deps, ensure_ascii=False),
                            _sha256_json(paths), str(t.get("acceptanceCommandSha256") or ""),
                            str(src.get("head") or ""), str(src.get("worktree") or ""),
                            str(t.get("waitingFor") or ""), json.dumps(verif, ensure_ascii=False),
                            str(t.get("claimedAtUtc") or now_iso), str(t.get("claimedAtUtc") or now_iso),
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE tasks SET owner_slot=?, state=?, ownership_epoch=?, paths_json=?,
                            deps_json=?, acceptance_sha256=?, waiting_for=?, verification_json=?, updated_at_utc=?
                        WHERE task_id=?
                        """,
                        (
                            owner, state, int(t.get("ownershipRevision") or 1),
                            json.dumps(paths, ensure_ascii=False), json.dumps(deps, ensure_ascii=False),
                            str(t.get("acceptanceCommandSha256") or ""), str(t.get("waitingFor") or ""),
                            json.dumps(verif, ensure_ascii=False), now_iso, task_id,
                        ),
                    )
                is_active = 0 if state in TERMINAL_CANDIDATE_STATES or state == "COMPLETED" else 1
                conn.execute(
                    """
                    INSERT INTO candidate_reservations(candidate_id, root_commander, owner_slot, task_id, provider, state, active, created_at_utc, updated_at_utc)
                    VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(task_id) DO UPDATE SET
                        owner_slot=excluded.owner_slot, state=excluded.state, active=excluded.active, updated_at_utc=excluded.updated_at_utc
                    """,
                    (
                        f"cand-{task_id}", owner, owner, task_id, "devin",
                        LEGACY_TO_V2_KIND.get(state, state), is_active,
                        str(t.get("claimedAtUtc") or now_iso), now_iso,
                    ),
                )
            for sig in (doc.get("signals") or []):
                sid = str(sig.get("id") or "")
                if not sid:
                    continue
                if conn.execute("SELECT 1 FROM signals WHERE signal_id = ?", (sid,)).fetchone():
                    continue
                raw_kind = str(sig.get("kind") or "HEARTBEAT")
                v2_kind = raw_kind if raw_kind in CANONICAL_13_SIGNALS else LEGACY_TO_V2_KIND.get(raw_kind, "HEARTBEAT")
                conn.execute(
                    """
                    INSERT INTO signals(signal_id, kind, v2_kind, sender, target, task_id, session_id,
                        sender_generation, attempt, state_version, ownership_epoch, idempotency_key,
                        reply_to, parent_task_id, subagent_ids_json, at_utc, envelope_json)
                    VALUES(?,?,?,?,?,?,?, ?,1,1,?,?,?,?,?,?,?)
                    """,
                    (
                        sid, raw_kind, v2_kind, str(sig.get("from") or ""),
                        str(sig.get("to") or ""), str(sig.get("task") or ""),
                        str(sig.get("ownerInstance") or sig.get("receiverInstance") or ""),
                        int(sig.get("receiverGeneration") or sig.get("senderGeneration") or 0),
                        int(sig.get("ownershipRevision") or 1), "",
                        str(sig.get("replyTo") or ""), "", "[]",
                        str(sig.get("atUtc") or now_iso),
                        json.dumps({"schema": PROTOCOL_SCHEMA, "legacy": sig, "v2Kind": v2_kind}, ensure_ascii=False),
                    ),
                )
    finally:
        conn.close()


def _resolve_live_devin_cap(explicit_cap: int | None, active_exec: int = 0) -> tuple[int, str]:
    if explicit_cap is not None:
        raw_cap = max(0, int(explicit_cap))
        available = max(0, min(GLOBAL_DEVIN_EXECUTION_CAP, raw_cap - max(0, int(active_exec))))
        return available, "explicit_cap_clamped_20" if raw_cap - max(0, int(active_exec)) > GLOBAL_DEVIN_EXECUTION_CAP else "explicit_cap"
    try:
        from scripts.orch.passive_capacity import read_unified_devin_capacity  # type: ignore

        cap_doc = read_unified_devin_capacity()
        headroom = max(0, int(cap_doc.get("actionableHeadroom") or 0))
        reason = str(cap_doc.get("blockerReason") or "passive_capacity")
        if headroom <= 0:
            return 0, reason
        return max(0, min(GLOBAL_DEVIN_EXECUTION_CAP, headroom)), reason
    except Exception:
        return 0, "unconfirmed_default_fail_closed"


def emit_v2_signal(
    store_dir: Path,
    *,
    kind: str,
    sender: str,
    task_id: str,
    target: str = "",
    parent_task_id: str = "",
    attempt: int = 1,
    idempotency_key: str = "",
    session_id: str = "",
    sender_generation: int = 1,
    subagent_ids: list[str] | None = None,
    goal: str = "",
    paths: list[str] | None = None,
    deps: list[str] | None = None,
    provider: dict[str, Any] | None = None,
    model: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    rate_limit: dict[str, Any] | None = None,
    binding: dict[str, Any] | None = None,
    verification_evidence: dict[str, Any] | None = None,
    open_issues: list[str] | None = None,
    reply_to: str = "",
    verifier_slot: str = "",
    reason: str = "",
    live_execution_cap: int | None = None,
    terminal_complete: bool = False,
    now: datetime | None = None,
    notify_pipe: bool = False,
) -> dict[str, Any]:
    """Atomically validate, record, and apply one canonical 13-signal transition."""
    norm_kind = str(kind or "").upper().strip()
    if norm_kind not in CANONICAL_13_SIGNALS:
        raise ProtocolError(f"invalid-canonical-signal:{norm_kind}")
    if not task_id or not sender:
        raise ProtocolError("task-id-and-sender-required")
    attempt_num = max(1, int(attempt))
    now_dt = _utc_now(now)
    now_iso = now_dt.isoformat()
    norm_paths = sorted({str(p).replace("\\", "/").casefold() for p in (paths or []) if str(p).strip()})
    norm_deps = sorted({str(d).strip() for d in (deps or []) if str(d).strip()})
    subagents = [str(s) for s in (subagent_ids or []) if str(s).strip()]
    prov = dict(provider or {})
    mod = dict(model or {})
    cons = dict(constraints or {})
    rl = dict(rate_limit or {})
    bnd = dict(binding or {})
    verif = dict(verification_evidence or {})
    issues = [str(x) for x in (open_issues or []) if str(x).strip()]

    payload_digest = _sha256_json({
        "kind": norm_kind,
        "sender": sender,
        "target": target,
        "taskId": task_id,
        "attempt": attempt_num,
        "parentTaskId": parent_task_id,
        "sessionId": session_id,
        "senderGeneration": sender_generation,
        "goal": goal,
        "paths": norm_paths,
        "deps": norm_deps,
        "provider": prov,
        "model": mod,
        "constraints": cons,
        "rateLimit": rl,
        "binding": bnd,
        "openIssues": issues,
        "verificationEvidence": verif,
        "verifierSlot": verifier_slot,
        "liveExecutionCap": live_execution_cap,
        "terminalComplete": bool(terminal_complete),
        "replyTo": reply_to,
        "reason": reason,
    })
    idem_key = idempotency_key or f"{norm_kind}:{task_id}:{attempt_num}:{payload_digest[:16]}"

    conn = connect_protocol_db(store_dir)
    try:
        with begin_immediate(conn):
            prior_idem = conn.execute(
                "SELECT payload_sha256, response_json FROM idempotency_receipts WHERE idempotency_key = ?",
                (idem_key,),
            ).fetchone()
            if prior_idem:
                if str(prior_idem["payload_sha256"]) != payload_digest:
                    raise ProtocolError("idempotency-payload-mismatch", 3)
                cached = json.loads(str(prior_idem["response_json"]))
                cached["idempotentReplay"] = True
                return cached

            task_row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            root_cmd = str(task_row["root_commander"]) if task_row else _ensure_root_commander(conn, sender, parent_task_id)

            if norm_deps and _has_dependency_cycle(conn, task_id, norm_deps):
                raise ProtocolError("dependency-cycle-detected", 3)

            # Enforce model/provider immutability monotonically when task already pins them.
            if task_row:
                old_cons = json.loads(task_row["constraints_json"] or "{}")
                old_mod = json.loads(task_row["model_json"] or "{}")
                old_prov = json.loads(task_row["provider_json"] or "{}")
                if old_cons.get("allowModelSwitch") is False:
                    if cons.get("allowModelSwitch") is True:
                        raise ProtocolError("pinned-model-switch-forbidden", 3)
                    pinned_m = old_mod.get("requested") or old_mod.get("selected")
                    next_m = mod.get("selected") or mod.get("requested")
                    if pinned_m and next_m and next_m != pinned_m:
                        raise ProtocolError("pinned-model-switch-forbidden", 3)
                    allowed_ps = old_cons.get("allowedProviders") or []
                    if allowed_ps and cons.get("allowedProviders") and set(cons["allowedProviders"]) - set(allowed_ps):
                        raise ProtocolError("disallowed-provider-substitution", 3)
                    next_p = prov.get("selected") or prov.get("requested")
                    if allowed_ps and next_p and next_p not in allowed_ps:
                        raise ProtocolError("disallowed-provider-substitution", 3)
                # Preserve non-empty goal/paths/deps unless updated safely.
                if not goal:
                    goal = str(task_row["goal"] or "")
                if not norm_paths:
                    norm_paths = json.loads(task_row["paths_json"] or "[]")
                if not norm_deps:
                    norm_deps = json.loads(task_row["deps_json"] or "[]")
                merged_prov = {**old_prov, **{k: v for k, v in prov.items() if v not in (None, "", [], {})}}
                merged_mod = {**old_mod, **{k: v for k, v in mod.items() if v not in (None, "", [], {})}}
                merged_cons = {**old_cons, **{k: v for k, v in cons.items() if v not in (None, "", [], {})}}
                if old_cons.get("allowModelSwitch") is False:
                    merged_cons["allowModelSwitch"] = False
                    if old_cons.get("allowedProviders"):
                        merged_cons["allowedProviders"] = list(old_cons["allowedProviders"])
            else:
                merged_prov = prov
                merged_mod = mod
                merged_cons = cons

            # Prevent duplicate multi-commander dispatch on the same logical taskKey.
            merged_bnd_check = {**(json.loads(task_row["binding_json"] or "{}") if task_row else {}), **bnd}
            task_key_val = str(merged_bnd_check.get("taskKey") or "").strip()
            if task_key_val and norm_kind in ("REQUEST", "RESERVED", "RUNNING"):
                for other in conn.execute(
                    "SELECT task_id, owner_slot, state, binding_json FROM tasks WHERE task_id != ?",
                    (task_id,),
                ):
                    if str(other["state"]).upper() in TERMINAL_CANDIDATE_STATES:
                        continue
                    other_bnd = json.loads(other["binding_json"] or "{}")
                    if str(other_bnd.get("taskKey") or "").strip() == task_key_val:
                        raise ProtocolError(f"duplicate-task-key:{other['owner_slot']}", 3)

            # Enforce 6x20=120 candidate pool whenever creating/reactivating a non-terminal candidate row.
            cand_row = conn.execute("SELECT * FROM candidate_reservations WHERE task_id = ?", (task_id,)).fetchone()
            usage = _candidate_usage(conn)
            if norm_kind not in TERMINAL_CANDIDATE_STATES and not (norm_kind == "COMPLETED" and terminal_complete):
                if not cand_row or int(cand_row["active"]) == 0:
                    if usage["perRoot"].get(root_cmd, 0) >= COMMANDER_CANDIDATE_CAP:
                        raise ProtocolError("commander-candidate-limit-exceeded", 3)
                    if usage["totalOpen"] >= usage["globalLimit"]:
                        raise ProtocolError("global-candidate-limit-exceeded", 3)

            # Enforce execution concurrency & UNKNOWN/rate-limit fences cleanly separate from candidates.
            prov_name = str(merged_prov.get("selected") or merged_prov.get("requested") or "devin")
            if norm_kind in ("RESERVED", "RUNNING"):
                existing_exec = conn.execute(
                    "SELECT attempt, state FROM execution_runs WHERE task_id = ? AND state IN ('RESERVED','RUNNING','HEARTBEAT','UNKNOWN')",
                    (task_id,),
                ).fetchone()
                if existing_exec:
                    if str(existing_exec["state"]) == "UNKNOWN":
                        raise ProtocolError("unknown-state-must-reconcile-first", 3)
                    if int(existing_exec["attempt"]) != attempt_num:
                        raise ProtocolError("duplicate-active-execution-blocked", 3)
                if task_row:
                    prior_rl = json.loads(task_row["rate_limit_json"] or "{}")
                    http_st = prior_rl.get("httpStatus")
                    if http_st in (401, 403):
                        raise ProtocolError("auth-failure-no-retry", 3)
                    retry_at = _parse_iso(prior_rl.get("retryAtUtc"))
                    if retry_at and now_dt < retry_at:
                        raise ProtocolError("rate-limit-cooldown-active", 3)
                    elif http_st == 429 and not retry_at:
                        raise ProtocolError("rate-limit-cooldown-active", 3)
                if not existing_exec:
                    active_exec = _active_execution_count(conn, prov_name)
                    if prov_name == "devin":
                        avail_slots, cap_reason = _resolve_live_devin_cap(live_execution_cap, active_exec=active_exec)
                        if avail_slots <= 0:
                            raise ProtocolError(f"execution-headroom-exhausted:{cap_reason}", 3)
                    else:
                        cap = int(live_execution_cap) if live_execution_cap is not None else GLOBAL_SOL62_SESSION_TARGET
                        cap_reason = "explicit_or_provider_default"
                        if active_exec >= cap:
                            raise ProtocolError(f"execution-headroom-exhausted:{cap_reason}", 3)
                    ultra_usage = _ultra_unit_usage(conn)
                    if (root_cmd.startswith("agy-") or ultra_usage["unitCap"] == ANTIGRAVITY_ULTRA_UNIT_CAP) and ultra_usage["usedUnits"] >= ultra_usage["unitCap"]:
                        raise ProtocolError(f"antigravity-ultra-unit-cap-exceeded:{ultra_usage['unitCap']}", 3)

            old_ver = int(task_row["state_version"]) if task_row else 0
            old_epoch = int(task_row["ownership_epoch"]) if task_row else 1
            new_ver = old_ver + 1
            new_epoch = old_epoch
            owner_slot = str(task_row["owner_slot"]) if task_row else sender

            # Enforce UNKNOWN reconciliation evidence across ALL attempts for task_id before FAILED/CANCELLED clears UNKNOWN.
            reconcile_unknown = False
            if norm_kind in ("FAILED", "CANCELLED"):
                unk_row = conn.execute(
                    "SELECT state FROM execution_runs WHERE task_id = ? AND state = 'UNKNOWN' LIMIT 1",
                    (task_id,),
                ).fetchone()
                if unk_row:
                    has_rec_ev = bool(
                        reason.strip() and (verif.get("evidenceRef") or verif.get("receipt") or bnd.get("reconciledReceipt"))
                    )
                    if not has_rec_ev:
                        raise ProtocolError("unknown-reconciliation-evidence-required", 3)
                    reconcile_unknown = True

            # Enforce explicit non-empty independent evidence on VERIFIED (never inherit owner's prior draft).
            if norm_kind == "VERIFIED" and not verif:
                raise ProtocolError("verification-evidence-required", 3)

            # Enforce HANDOFF / ACK / ACCEPTED invariants.
            handoff_transfer = False
            if norm_kind == "HANDOFF":
                if not target or target == sender:
                    raise ProtocolError("handoff-target-invalid", 3)
            elif norm_kind == "ACK" and reply_to:
                orig = conn.execute("SELECT * FROM signals WHERE signal_id = ?", (reply_to,)).fetchone()
                if not orig or str(orig["task_id"]) != task_id or str(orig["target"]) not in ("", sender):
                    raise ProtocolError("ack-target-mismatch", 3)
                if str(orig["v2_kind"]) == "HANDOFF":
                    if (not task_row or str(orig["target"]) != sender or sender == owner_slot
                            or str(orig["sender"]) != owner_slot
                            or int(orig["ownership_epoch"]) != old_epoch):
                        raise ProtocolError("handoff-ack-mismatch", 3)
                    if sender != root_cmd and usage["perRoot"].get(sender, 0) >= COMMANDER_CANDIDATE_CAP:
                        raise ProtocolError("handoff-recipient-candidate-cap", 3)
                    handoff_transfer = True
            elif norm_kind == "ACCEPTED":
                ver_row = conn.execute(
                    "SELECT sender, envelope_json FROM signals WHERE task_id = ? AND v2_kind = 'VERIFIED' AND attempt = ? AND ownership_epoch = ? ORDER BY seq DESC LIMIT 1",
                    (task_id, attempt_num, old_epoch),
                ).fetchone()
                if not ver_row:
                    raise ProtocolError("independent-verification-required", 3)
                ver_env = json.loads(str(ver_row["envelope_json"] or "{}"))
                ver_sender = str(ver_row["sender"] or "")
                ver_ev = ver_env.get("verificationEvidence") or {}
                if not ver_ev:
                    raise ProtocolError("independent-verification-required", 3)
                if not ver_sender or ver_sender == owner_slot:
                    raise ProtocolError("verifier-must-be-independent", 3)

            # Ownership and root candidate charge transfer ONLY AFTER strict HANDOFF+ACK verification.
            if handoff_transfer:
                new_epoch += 1
                owner_slot = sender
                root_cmd = _ensure_root_commander(conn, sender, "")

            scope_sha = str(merged_cons.get("scopeSha256") or _sha256_json(norm_paths))
            merged_cons["scopeSha256"] = scope_sha

            merged_rl = rl if norm_kind == "THROTTLED" else (json.loads(task_row["rate_limit_json"] or "{}") if task_row else rl)
            if norm_kind == "THROTTLED" and not merged_rl.get("retryAtUtc"):
                wait_sec = int(rl["retryAfterSec"]) if rl.get("retryAfterSec") else (300 if rl.get("httpStatus") == 429 else 0)
                if wait_sec > 0:
                    merged_rl["retryAtUtc"] = (now_dt + timedelta(seconds=wait_sec)).isoformat()

            if norm_kind == "VERIFIED":
                merged_verif = dict(verif)
            else:
                merged_verif = verif or (json.loads(task_row["verification_json"] or "{}") if task_row else {})
            new_state = norm_kind if norm_kind != "HEARTBEAT" else (str(task_row["state"]) if task_row else "RUNNING")
            if task_row and norm_kind == "ACK":
                new_state = str(task_row["state"])

            conn.execute(
                """
                INSERT INTO tasks(task_id, root_commander, owner_slot, mode, paths_json, state, state_version,
                    ownership_epoch, attempt, parent_task_id, goal, feature, deps_json, scope_sha256,
                    acceptance_sha256, base_commit, worktree_id, lease_ref, deadline_utc, provider_json,
                    model_json, constraints_json, rate_limit_json, binding_json, session_id,
                    subagent_ids_json, waiting_for, open_issues_json, verification_json, handoff_json,
                    claimed_at_utc, updated_at_utc)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(task_id) DO UPDATE SET
                    root_commander=excluded.root_commander, owner_slot=excluded.owner_slot, paths_json=excluded.paths_json, state=excluded.state,
                    state_version=excluded.state_version, ownership_epoch=excluded.ownership_epoch,
                    attempt=excluded.attempt, goal=excluded.goal, deps_json=excluded.deps_json,
                    scope_sha256=excluded.scope_sha256, provider_json=excluded.provider_json,
                    model_json=excluded.model_json, constraints_json=excluded.constraints_json,
                    rate_limit_json=excluded.rate_limit_json, binding_json=excluded.binding_json,
                    session_id=CASE WHEN excluded.session_id != '' THEN excluded.session_id ELSE tasks.session_id END,
                    subagent_ids_json=excluded.subagent_ids_json, waiting_for=excluded.waiting_for,
                    open_issues_json=excluded.open_issues_json, verification_json=excluded.verification_json,
                    updated_at_utc=excluded.updated_at_utc
                """,
                (
                    task_id, root_cmd, owner_slot, "edit" if norm_paths else "read",
                    json.dumps(norm_paths, ensure_ascii=False), new_state, new_ver, new_epoch,
                    attempt_num, parent_task_id, goal, "", json.dumps(norm_deps, ensure_ascii=False),
                    scope_sha, str(merged_cons.get("acceptanceSha256") or ""),
                    str(merged_cons.get("baseCommit") or ""), str(merged_cons.get("worktreeId") or ""),
                    str(merged_cons.get("leaseRef") or ""), str(merged_cons.get("deadlineUtc") or ""),
                    json.dumps(merged_prov, ensure_ascii=False), json.dumps(merged_mod, ensure_ascii=False),
                    json.dumps(merged_cons, ensure_ascii=False), json.dumps(merged_rl, ensure_ascii=False),
                    json.dumps(bnd, ensure_ascii=False), session_id, json.dumps(subagents, ensure_ascii=False),
                    reason if norm_kind in ("THROTTLED", "UNKNOWN", "HANDOFF") else "",
                    json.dumps(issues, ensure_ascii=False), json.dumps(merged_verif, ensure_ascii=False),
                    "{}", now_iso, now_iso,
                ),
            )

            # Update candidate_reservations atomically.
            cand_active = 0 if (
                norm_kind in TERMINAL_CANDIDATE_STATES or (norm_kind == "COMPLETED" and terminal_complete)
            ) else 1
            conn.execute(
                """
                INSERT INTO candidate_reservations(candidate_id, root_commander, owner_slot, task_id, provider, state, active, created_at_utc, updated_at_utc)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(task_id) DO UPDATE SET
                    root_commander=excluded.root_commander, owner_slot=excluded.owner_slot, state=excluded.state, active=excluded.active, updated_at_utc=excluded.updated_at_utc
                """,
                (f"cand-{task_id}", root_cmd, owner_slot, task_id, prov_name, new_state, cand_active, now_iso, now_iso),
            )

            # Update execution_runs cleanly: HEARTBEAT never creates a phantom execution row, and existing boot_id is preserved.
            exec_key = f"{task_id}#a{attempt_num}"
            if norm_kind == "HEARTBEAT":
                conn.execute(
                    "UPDATE execution_runs SET updated_at_utc = ? WHERE exec_key = ? AND state IN ('RESERVED','RUNNING','HEARTBEAT')",
                    (now_iso, exec_key),
                )
            elif norm_kind in ("RESERVED", "RUNNING", "THROTTLED", "UNKNOWN", "COMPLETED", "FAILED", "CANCELLED"):
                prev_exec = conn.execute(
                    "SELECT boot_id, native_run_id, native_session_id FROM execution_runs WHERE exec_key = ?",
                    (exec_key,),
                ).fetchone()
                if prev_exec is not None or norm_kind in ("RESERVED", "RUNNING"):
                    native_run_id = str(bnd.get("nativeRunId") or "")
                    native_session_id = str(bnd.get("nativeSessionId") or "")
                    if prev_exec and any(
                        incoming and stored and incoming != stored
                        for incoming, stored in (
                            (native_run_id, prev_exec["native_run_id"]),
                            (native_session_id, prev_exec["native_session_id"]),
                        )
                    ):
                        raise ProtocolError("execution-identity-conflict", 3)
                    existing_boot = str(prev_exec["boot_id"]) if prev_exec and prev_exec["boot_id"] else ""
                    eff_boot_id = str(bnd.get("bootId") or "").strip() or existing_boot
                    if not eff_boot_id and norm_kind in ("RESERVED", "RUNNING"):
                        eff_boot_id = f"host-pid-{os.getpid()}"
                    exec_state = new_state
                    conn.execute(
                        """
                        INSERT INTO execution_runs(exec_key, task_id, attempt, provider, root_commander, owner_slot,
                            state, reservation_id, native_run_id, native_session_id, boot_id, pid, started_at_utc, updated_at_utc)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(exec_key) DO UPDATE SET
                            state=excluded.state,
                            native_run_id=CASE WHEN excluded.native_run_id != '' THEN excluded.native_run_id ELSE execution_runs.native_run_id END,
                            native_session_id=CASE WHEN excluded.native_session_id != '' THEN excluded.native_session_id ELSE execution_runs.native_session_id END,
                            boot_id=CASE WHEN excluded.boot_id != '' THEN excluded.boot_id ELSE execution_runs.boot_id END,
                            updated_at_utc=excluded.updated_at_utc
                        """,
                        (
                            exec_key, task_id, attempt_num, prov_name, root_cmd, owner_slot,
                            exec_state, str(bnd.get("reservationId") or ""),
                            native_run_id, native_session_id,
                            eff_boot_id, int(bnd.get("pid") or 0), now_iso, now_iso,
                        ),
                    )
                if reconcile_unknown:
                    conn.execute(
                        "UPDATE execution_runs SET state = ?, updated_at_utc = ? WHERE task_id = ? AND state = 'UNKNOWN'",
                        (norm_kind, now_iso, task_id),
                    )

            sig_id = _next_signal_id(conn)
            rev = _bump_revision(conn, now_iso)
            envelope = {
                "schema": PROTOCOL_SCHEMA,
                "id": sig_id,
                "kind": norm_kind,
                "v2Kind": norm_kind,
                "from": sender,
                "sender": sender,
                "to": target or None,
                "target": target or None,
                "task": task_id,
                "taskId": task_id,
                "sessionId": session_id,
                "senderGeneration": sender_generation,
                "attempt": attempt_num,
                "stateVersion": new_ver,
                "ownershipEpoch": new_epoch,
                "idempotencyKey": idem_key,
                "replyTo": reply_to or None,
                "parentTaskId": parent_task_id or None,
                "subagentIds": subagents,
                "atUtc": now_iso,
                "provider": merged_prov,
                "model": merged_mod,
                "constraints": merged_cons,
                "rateLimit": merged_rl,
                "deps": norm_deps,
                "openIssues": issues,
                "verificationEvidence": merged_verif,
                "binding": bnd,
                "reason": reason,
            }
            cur = conn.execute(
                """
                INSERT INTO signals(signal_id, kind, v2_kind, sender, target, task_id, session_id,
                    sender_generation, attempt, state_version, ownership_epoch, idempotency_key,
                    reply_to, parent_task_id, subagent_ids_json, at_utc, envelope_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sig_id, norm_kind, norm_kind, sender, target, task_id, session_id,
                    sender_generation, attempt_num, new_ver, new_epoch, idem_key,
                    reply_to, parent_task_id, json.dumps(subagents, ensure_ascii=False),
                    now_iso, json.dumps(envelope, ensure_ascii=False),
                ),
            )
            seq = int(cur.lastrowid or 0)
            envelope["seq"] = seq
            conn.execute(
                "UPDATE signals SET envelope_json = ? WHERE seq = ?",
                (json.dumps(envelope, ensure_ascii=False), seq),
            )

            resp = {
                "ok": True,
                "schema": PROTOCOL_SCHEMA,
                "signal": sig_id,
                "seq": seq,
                "revision": rev,
                "kind": norm_kind,
                "taskId": task_id,
                "rootCommander": root_cmd,
                "owner": owner_slot,
                "attempt": attempt_num,
                "stateVersion": new_ver,
                "ownershipEpoch": new_epoch,
                "idempotencyKey": idem_key,
                "idempotentReplay": False,
                "candidates": _candidate_usage(conn),
            }
            conn.execute(
                """
                INSERT INTO idempotency_receipts(idempotency_key, task_id, attempt, payload_sha256, signal_id, signal_kind, response_json, created_at_utc)
                VALUES(?,?,?,?,?,?,?,?)
                """,
                (idem_key, task_id, attempt_num, payload_digest, sig_id, norm_kind, json.dumps(resp, ensure_ascii=False), now_iso),
            )
    finally:
        conn.close()

    if notify_pipe and is_valid_commander_slot(target):
        resp["pipeWakeup"] = notify_slot_pipe(store_dir, target, revision=int(resp["revision"]), seq=int(resp["seq"]))
    return resp


def reconcile_boot_orphans(store_dir: Path, current_boot_id: str, *, reason: str = "boot_changed_remote_unconfirmed") -> dict[str, Any]:
    """Transition prior-boot RUNNING/RESERVED runs to UNKNOWN without deleting remote run or worktree."""
    now_iso = _iso()
    transitioned: list[dict[str, Any]] = []
    conn = connect_protocol_db(store_dir)
    try:
        with begin_immediate(conn):
            rows = conn.execute(
                "SELECT * FROM execution_runs WHERE state IN ('RESERVED','RUNNING','HEARTBEAT') AND boot_id != ?",
                (current_boot_id,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "UPDATE execution_runs SET state='UNKNOWN', updated_at_utc=? WHERE exec_key=?",
                    (now_iso, r["exec_key"]),
                )
                conn.execute(
                    "UPDATE tasks SET state='UNKNOWN', state_version=state_version+1, waiting_for=?, updated_at_utc=? WHERE task_id=?",
                    (reason, now_iso, r["task_id"]),
                )
                sig_id = _next_signal_id(conn)
                _bump_revision(conn, now_iso)
                env = {
                    "schema": PROTOCOL_SCHEMA,
                    "id": sig_id,
                    "kind": "UNKNOWN",
                    "v2Kind": "UNKNOWN",
                    "from": str(r["owner_slot"]),
                    "to": None,
                    "task": str(r["task_id"]),
                    "taskId": str(r["task_id"]),
                    "attempt": int(r["attempt"]),
                    "atUtc": now_iso,
                    "reason": reason,
                    "binding": {
                        "reservationId": str(r["reservation_id"]),
                        "nativeRunId": str(r["native_run_id"]),
                        "priorBootId": str(r["boot_id"]),
                        "currentBootId": current_boot_id,
                        "pid": int(r["pid"]),
                    },
                }
                conn.execute(
                    """
                    INSERT INTO signals(signal_id, kind, v2_kind, sender, target, task_id, session_id,
                        sender_generation, attempt, state_version, ownership_epoch, idempotency_key,
                        reply_to, parent_task_id, subagent_ids_json, at_utc, envelope_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        sig_id, "UNKNOWN", "UNKNOWN", str(r["owner_slot"]), "", str(r["task_id"]),
                        str(r["native_session_id"]), 0, int(r["attempt"]), 1, 1,
                        f"BOOT_UNKNOWN:{r['exec_key']}:{current_boot_id}", "", "", "[]",
                        now_iso, json.dumps(env, ensure_ascii=False),
                    ),
                )
                transitioned.append({"taskId": r["task_id"], "attempt": int(r["attempt"]), "signal": sig_id})
            rev = _read_revision(conn)
    finally:
        conn.close()
    return {"ok": True, "revision": rev, "transitionedToUnknown": transitioned}


def get_symmetric_protocol_status(store_dir: Path, *, since_seq: int = 0) -> dict[str, Any]:
    """Return authoritative SQLite protocol snapshot exposing all 11 Sec-3 fields symmetrically."""
    conn = connect_protocol_db(store_dir)
    try:
        conn.execute("BEGIN;")
        rev = _read_revision(conn)
        usage = _candidate_usage(conn)
        eff_slots = _effective_commander_slots(conn)
        topo = _read_topology_conn(conn)
        role_hints = (topo or {}).get("roleHints") if isinstance((topo or {}).get("roleHints"), dict) else {}
        cmd_rows = {}
        profiles = {}
        for slot, (label, sol, cap) in eff_slots.items():
            row = conn.execute("SELECT * FROM commanders WHERE slot = ?", (slot,)).fetchone()
            base = dict(row) if row else {}
            prof = default_role_profile(slot)
            if slot in role_hints:
                prof["activeFocus"] = role_hints[slot]
            profiles[slot] = prof
            cmd_rows[slot] = {
                "commander": label,
                "defaultSol62": sol,
                "candidateLimit": cap,
                "openCandidates": usage["perRoot"].get(slot, 0),
                "status": base.get("status") or "UNREGISTERED",
                "instance": base.get("instance") or "",
                "generation": int(base.get("generation") or 0),
                "worktree": base.get("worktree") or "",
                "branch": base.get("branch") or "",
                "head": base.get("head") or "",
                "updatedAtUtc": base.get("updated_at_utc") or "",
            }
        tasks_out: dict[str, Any] = {}
        all_tasks = conn.execute("SELECT * FROM tasks ORDER BY updated_at_utc DESC").fetchall()
        dependents_map: dict[str, list[str]] = {}
        for tr in all_tasks:
            for dep in json.loads(tr["deps_json"] or "[]"):
                dependents_map.setdefault(dep, []).append(str(tr["task_id"]))
        for tr in all_tasks:
            tid = str(tr["task_id"])
            execs = [
                dict(er)
                for er in conn.execute("SELECT attempt, provider, state, reservation_id, native_run_id, native_session_id, boot_id, pid FROM execution_runs WHERE task_id = ? ORDER BY attempt ASC", (tid,))
            ]
            tasks_out[tid] = {
                "taskId": tid,
                "goal": tr["goal"],
                "rootCommander": tr["root_commander"],
                "owner": tr["owner_slot"],
                "sessionId": tr["session_id"],
                "subagentIds": json.loads(tr["subagent_ids_json"] or "[]"),
                "mode": tr["mode"],
                "paths": json.loads(tr["paths_json"] or "[]"),
                "state": tr["state"],
                "stateVersion": int(tr["state_version"]),
                "ownershipEpoch": int(tr["ownership_epoch"]),
                "attempt": int(tr["attempt"]),
                "dependsOn": json.loads(tr["deps_json"] or "[]"),
                "blocks": sorted(dependents_map.get(tid, [])),
                "provider": json.loads(tr["provider_json"] or "{}"),
                "model": json.loads(tr["model_json"] or "{}"),
                "constraints": json.loads(tr["constraints_json"] or "{}"),
                "rateLimit": json.loads(tr["rate_limit_json"] or "{}"),
                "verification": json.loads(tr["verification_json"] or "{}"),
                "openIssues": json.loads(tr["open_issues_json"] or "[]"),
                "executionRuns": execs,
                "peerConclusionAdvisoryOnly": True,
                "updatedAtUtc": tr["updated_at_utc"],
            }
        sig_rows = conn.execute(
            "SELECT seq, signal_id, kind, v2_kind, sender, target, task_id, at_utc, envelope_json FROM signals WHERE seq > ? ORDER BY seq ASC",
            (int(since_seq),),
        ).fetchall()
        signals = [json.loads(r["envelope_json"]) for r in sig_rows]
        active_exec = _active_execution_count(conn)
        ultra_pool = _ultra_unit_usage(conn)
        conn.execute("COMMIT;")
    finally:
        conn.close()
    return {
        "ok": True,
        "schema": PROTOCOL_SCHEMA,
        "revision": rev,
        "candidates": usage,
        "activeExecutions": active_exec,
        "ultraPool": ultra_pool,
        "topology": topo or {
            "schema": TOPOLOGY_SCHEMA,
            "configured": False,
            "agyTargetSessions": 3,
            "codexTargetSessions": 3,
            "sol62Pool": GLOBAL_SOL62_SESSION_TARGET,
            "devinPool": GLOBAL_DEVIN_EXECUTION_CAP,
            "centerOfGravity": "balanced",
            "desktopBoundAgents": False,
            "roleLock": False,
            "mutablePerWave": True,
            "roleHints": {},
        },
        "commanderProfiles": profiles,
        "canonicalSignals": list(CANONICAL_13_SIGNALS),
        "commanders": cmd_rows,
        "tasks": tasks_out,
        "signals": signals,
        "asOfUtc": _iso(),
    }


def pipe_name_for(store_dir: Path, slot: str) -> str:
    repo_tag = hashlib.sha256(str(Path(store_dir).resolve()).casefold().encode("utf-8")).hexdigest()[:8]
    clean_slot = re.sub(r"[^a-zA-Z0-9_-]", "-", str(slot))
    return rf"\\.\pipe\awx-orchestra-{repo_tag}-{clean_slot}"


def notify_slot_pipe(store_dir: Path, slot: str, *, revision: int, seq: int, timeout_ms: int = 40) -> dict[str, Any]:
    """Send non-blocking {revision, seq} wake-up hint over Win32 Named Pipe; fail soft if no listener."""
    if os.name != "nt":
        return {"sent": False, "reason": "non_windows"}
    import ctypes
    from ctypes import wintypes

    name = pipe_name_for(store_dir, slot)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitNamedPipeW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
    kernel32.WaitNamedPipeW.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.WriteFile.argtypes = (
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
    )
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    if not kernel32.WaitNamedPipeW(name, max(1, int(timeout_ms))):
        return {"sent": False, "reason": "no_listener", "pipe": name, "err": ctypes.get_last_error()}
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    handle = kernel32.CreateFileW(name, GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE or handle == -1:
        return {"sent": False, "reason": "open_failed", "pipe": name, "err": ctypes.get_last_error()}
    try:
        payload = (json.dumps({"schema": PIPE_SCHEMA, "slot": slot, "revision": revision, "seq": seq}, separators=(",", ":")) + "\n").encode("utf-8")
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(handle, payload, len(payload), ctypes.byref(written), None)
        return {"sent": bool(ok), "bytes": int(written.value), "pipe": name}
    finally:
        kernel32.CloseHandle(handle)


class PipeWakeupListener:
    """Win32 Named Pipe server for fail-soft local commander cursor hints."""

    def __init__(self, store_dir: Path, slot: str) -> None:
        self.store_dir = Path(store_dir)
        self.slot = slot
        self.pipe_name = pipe_name_for(self.store_dir, slot)
        self._handle: int | None = None
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateNamedPipeW.argtypes = (
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            )
            k32.CreateNamedPipeW.restype = wintypes.HANDLE
            PIPE_ACCESS_INBOUND = 0x00000001
            PIPE_TYPE_BYTE = 0x00000000
            PIPE_WAIT = 0x00000000
            PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
            INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
            h = k32.CreateNamedPipeW(
                self.pipe_name,
                PIPE_ACCESS_INBOUND,
                PIPE_TYPE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                1,
                PIPE_MAX_BYTES,
                PIPE_MAX_BYTES,
                50,
                None,
            )
            if h == INVALID_HANDLE_VALUE or h == -1:
                raise OSError(f"CreateNamedPipeW failed ({ctypes.get_last_error()}): {self.pipe_name}")
            self._handle = h

    def accept_one(self, timeout_ms: int = 0) -> dict[str, Any] | None:
        if os.name != "nt" or self._handle is None:
            return None
        import ctypes
        from ctypes import wintypes
        import time

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.ConnectNamedPipe.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        k32.ConnectNamedPipe.restype = wintypes.BOOL
        k32.PeekNamedPipe.argtypes = (
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        )
        k32.PeekNamedPipe.restype = wintypes.BOOL
        k32.ReadFile.argtypes = (
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
        )
        k32.ReadFile.restype = wintypes.BOOL
        k32.DisconnectNamedPipe.argtypes = (wintypes.HANDLE,)
        if timeout_ms and timeout_ms > 0:
            deadline = time.monotonic() + (timeout_ms / 1000.0)
            avail = wintypes.DWORD(0)
            while time.monotonic() < deadline:
                if k32.PeekNamedPipe(self._handle, None, 0, None, ctypes.byref(avail), None) and avail.value > 0:
                    break
                time.sleep(0.01)
            else:
                return None
        else:
            k32.ConnectNamedPipe(self._handle, None)
        buf = ctypes.create_string_buffer(PIPE_MAX_BYTES)
        read_bytes = wintypes.DWORD(0)
        ok = k32.ReadFile(self._handle, buf, PIPE_MAX_BYTES, ctypes.byref(read_bytes), None)
        k32.DisconnectNamedPipe(self._handle)
        if not ok or not read_bytes.value:
            return None
        raw = buf.raw[: read_bytes.value].decode("utf-8", errors="replace").strip()
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def close(self) -> None:
        if os.name == "nt" and self._handle is not None:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CloseHandle.argtypes = (wintypes.HANDLE,)
            k32.CloseHandle(self._handle)
            self._handle = None


def read_view_revision(coord_path: Path) -> int:
    """Extract revision integer from the first line of an existing TXT view for monotonic fencing."""
    if not coord_path.is_file():
        return -1
    try:
        first = coord_path.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        return -1
    m = re.search(r"\brevision\s+(\d+)\b", first)
    return int(m.group(1)) if m else -1


def render_overview_markdown(proto_status: dict[str, Any]) -> str:
    cand = proto_status["candidates"]
    lines = [
        f"# AbandonWare Multi-Commander Overview (revision {proto_status['revision']})",
        "",
        "> **Derived human view only** — authoritative state lives in `var/shared-vision/commanders/protocol.sqlite3`.",
        f"> Updated UTC: `{proto_status['asOfUtc']}` | Candidate Pool: **{cand['totalOpen']} / {cand['globalLimit']}** | Active Executions: **{proto_status['activeExecutions']}**",
        "",
        "## 1. Global Commander Capacity (Candidate Limit vs Execution Headroom)",
        "| Slot | Label | SOL 6.2 | Candidate Cap | Open Candidates | Status | Worktree |",
        "| --- | --- | ---: | ---: | ---: | --- | --- |",
    ]
    for slot, row in proto_status["commanders"].items():
        lines.append(
            f"| `{slot}` | {row['commander']} | {row['defaultSol62']} | {row['candidateLimit']} | {row['openCandidates']} | `{row['status']}` | `{row['worktree'] or '-'}` |"
        )
    lines.extend([
        "",
        "## 2. Active & Tracked Tasks (Symmetric 11-Field Summary)",
        "| Task ID | Owner | State | Attempt | Model | Provider | Deps | Open Issues | Updated UTC |",
        "| --- | --- | --- | ---: | --- | --- | --- | --- | --- |",
    ])
    for tid, t in list(proto_status["tasks"].items())[:40]:
        mod = t["model"].get("observed") or t["model"].get("selected") or t["model"].get("requested") or "-"
        prov = t["provider"].get("observed") or t["provider"].get("selected") or t["provider"].get("requested") or "-"
        deps = ",".join(t["dependsOn"]) or "-"
        issues = str(len(t["openIssues"]))
        lines.append(
            f"| `{tid}` | `{t['owner']}` | `{t['state']}` | {t['attempt']} | `{mod}` | `{prov}` | `{deps}` | {issues} | `{t['updatedAtUtc']}` |"
        )
    return "\n".join(lines) + "\n"
