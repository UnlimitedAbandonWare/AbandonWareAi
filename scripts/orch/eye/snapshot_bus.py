#!/usr/bin/env python3
"""Double-checked singleflight shared snapshot store, TTL guard, GC, and delta engine."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Callable

from scripts.orch.eye.hysteresis_governor import evaluate_hysteresis_admission, inspect_registered_sol_models
from scripts.orch.eye.port_server_guard import collect_port_table, precheck_server_restart, verify_post_restart
from scripts.orch.eye.schema import (
    DELTA_SCHEMA,
    SERVER_GUARD_SCHEMA,
    SNAPSHOT_SCHEMA,
    compute_state_hash,
    fit_utf8_budget,
    redact_text,
    utc_epoch_ms,
    utc_now_iso,
)
from scripts.orch.eye.state_classifier import link_and_classify_workspace, read_coordinator_readonly
from scripts.orch.eye.tree_collapser import build_logical_trees, collect_raw_process_table

DEFAULT_TTL_MS = 5000
HISTORY_RING_MAX = 16
LOCK_WAIT_SEC = 12.0
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}
# Match the native dispatcher headless switches in the already-redacted process sample.
_DEVIN_HEADLESS_SWITCH = re.compile(r"(?:^|\s)(?:--prompt-file(?:=|\s)|-p(?:\s|$)|--print(?:\s|$))", re.IGNORECASE)


def _get_thread_lock(lock_path: Path) -> threading.Lock:
    key = str(lock_path.resolve()).lower()
    with _THREAD_LOCKS_GUARD:
        lk = _THREAD_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _THREAD_LOCKS[key] = lk
        return lk


@contextmanager
def _singleflight_lock(lock_path: Path, timeout_sec: float = LOCK_WAIT_SEC):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.05, float(timeout_sec))
    t_lock = _get_thread_lock(lock_path)
    if not t_lock.acquire(timeout=max(0.05, float(timeout_sec))):
        raise TimeoutError("agent_eye_thread_lock_timeout")
    fd = -1
    os_locked = False
    try:
        fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o666)
        os.lseek(fd, 0, os.SEEK_SET)
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    os_locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("agent_eye_lock_timeout")
                    time.sleep(0.015)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    os_locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("agent_eye_lock_timeout")
                    time.sleep(0.015)
        yield
    finally:
        if os_locked and fd >= 0:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        t_lock.release()


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_name, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _read_snapshot_file(path: Path, now_ms: int, ttl_ms: int) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    doc = None
    for attempt in range(3):
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            break
        except PermissionError:
            if attempt == 2:
                return None
            time.sleep(0.008 * (attempt + 1))
        except (OSError, ValueError):
            return None
    if not isinstance(doc, dict) or doc.get("schema") != SNAPSHOT_SCHEMA:
        return None
    try:
        taken_ms = int(doc.get("collectedEpochMs") or 0)
        saved_ttl = int(doc.get("ttlMs") or ttl_ms)
        eff_ttl = max(int(ttl_ms), saved_ttl) if int(ttl_ms) > DEFAULT_TTL_MS else saved_ttl
    except (TypeError, ValueError, OverflowError):
        return None
    age_ms = max(0, now_ms - taken_ms) if taken_ms > 0 else eff_ttl + 1
    return {
        **doc,
        "ageMs": age_ms,
        "ttlMs": eff_ttl,
        "stale": age_ms > eff_ttl,
    }


def _gc_history_ring(history_dir: Path, keep: int = HISTORY_RING_MAX) -> int:
    if not history_dir.is_dir():
        return 0
    files = sorted(history_dir.glob("seq_*.json"), key=lambda p: p.stat().st_mtime)
    removed = 0
    for old in files[:-max(2, int(keep))]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            continue
    return removed


UNCONFIRMED_CAPACITY_REASONS = frozenset({
    "state_unconfirmed",
    "snapshot_unavailable",
    "unsupported_snapshot",
})


def _read_provider_capacity(repo_root: Path) -> dict[str, Any]:
    """Read dispatcher capacity, marking any synthesized ceiling as unconfirmed."""
    try:
        import sys
        scripts_dir = str((repo_root / "scripts").resolve())
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import devin_fleet_supervisor_helper as sup_helper
        cap = sup_helper.read_live_dispatcher_capacity()
        if not isinstance(cap, dict) or not cap:
            raise ValueError("empty_dispatcher_capacity")
    except Exception:
        return {
            "effectiveModelCap": 20,
            "configuredCap": 20,
            "reason": "default_fallback",
            "capacityConfirmed": False,
            "capacitySource": "default_fallback",
            "stateUnconfirmed": True,
        }
    out = dict(cap)
    reason = str(out.get("reason") or "")
    if "capacityConfirmed" not in out:
        out["capacityConfirmed"] = (
            not bool(out.get("stateUnconfirmed"))
            and reason not in UNCONFIRMED_CAPACITY_REASONS
        )
    out.setdefault(
        "capacitySource",
        "dispatcher" if out["capacityConfirmed"] else "unconfirmed_dispatcher_state",
    )
    return out


def build_live_snapshot(
    repo_root: Path,
    *,
    store_dir: Path | None = None,
    ttl_ms: int = DEFAULT_TTL_MS,
    prev_seq: int = 0,
    raw_collector_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect one cohesive OS + port + coordinator + fleet + admission snapshot."""
    t0 = time.perf_counter()
    s_dir = store_dir or (repo_root / "var" / "agent-eye")
    raw = (raw_collector_fn or collect_raw_process_table)()
    raw_procs = raw.get("processes") if isinstance(raw.get("processes"), dict) else {}
    trees = build_logical_trees(raw_procs, repo_root=repo_root)
    coord_doc = read_coordinator_readonly(repo_root)
    ports_res = collect_port_table(raw_procs, repo_root, coord_status=coord_doc)
    linked = link_and_classify_workspace(
        repo_root=repo_root,
        logical_entities=trees["logicalEntities"],
        raw_processes=raw_procs,
        port_rows=ports_res["ports"],
    )
    p0_or_ver = sum(
        1 for t in linked["tasks"]
        if t.get("canonicalState") in ("VERIFYING", "RETURNED")
    )
    # Read live dispatcher capacity if helper is available; synthesized ceilings stay explicit.
    prov_cap = _read_provider_capacity(repo_root)

    observed_headless = sum(
        1 for row in raw_procs.values()
        if (row.get("name") or "").casefold() == "devin.exe"
        and _DEVIN_HEADLESS_SWITCH.search(row.get("cmdline") or "")
    )
    admission = evaluate_hysteresis_admission(
        raw.get("hostMetrics"),
        prov_cap,
        state_path=s_dir / "hysteresis_state.json",
        pending_p0_or_verifying=p0_or_ver,
        peer_occupied=observed_headless,
    )
    # Native admission also counts launch reservations that are absent from the OS sample.
    admission["providerObservedHeadless"] = observed_headless
    admission["providerHeadroomIsUpperBound"] = True
    admission["capacityConfirmed"] = bool(prov_cap.get("capacityConfirmed", True))
    admission["capacitySource"] = str(prov_cap.get("capacitySource") or "dispatcher")
    admission["providerCapIsAssumedCeiling"] = not admission["capacityConfirmed"]
    if not admission["capacityConfirmed"]:
        admission["capacityFallbackReason"] = str(prov_cap.get("reason") or "unconfirmed_capacity")
    sol_models = inspect_registered_sol_models()

    seq = int(prev_seq) + 1
    now_ms = utc_epoch_ms()
    snap: dict[str, Any] = {
        "ok": bool(raw.get("ok", True)),
        "schema": SNAPSHOT_SCHEMA,
        "snapshotSeq": seq,
        "hostHash": raw.get("hostHash") or "",
        "collectedAtUtc": utc_now_iso(),
        "collectedEpochMs": now_ms,
        "ttlMs": int(ttl_ms),
        "ageMs": 0,
        "stale": False,
        "degraded": not bool(raw.get("ok", True)),
        "cacheHit": False,
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        "hostMetrics": raw.get("hostMetrics") or {},
        "loadAttribution": trees["loadAttribution"],
        "recycledPpids": trees["recycledPpids"],
        "unobserved": raw.get("unobserved") or [],
        "unobservedCount": int(raw.get("unobservedCount") or 0),
        "entities": linked["entities"],
        "tasks": linked["tasks"],
        "solSessions": linked["solSessions"],
        "solModelCatalog": {
            "sol62Available": sol_models["sol62Available"],
            "sol61Available": sol_models["sol61Available"],
            "fetchedAt": sol_models["fetchedAt"],
        },
        "ports": ports_res["ports"],
        "portObservationAvailable": ports_res.get("errors") == [],
        "devinSub": linked["devinSub"],
        "coordinator": linked["coordinator"],
        "canonicalStateCounts": linked["canonicalStateCounts"],
        "conflicts": linked["conflicts"],
        "directives": linked["directives"],
        "admission": admission,
    }
    snap["stateHash"] = compute_state_hash(snap)
    return snap


def get_shared_snapshot(
    repo_root: Path | None = None,
    *,
    store_dir: Path | None = None,
    ttl_ms: int = DEFAULT_TTL_MS,
    force_refresh: bool = False,
    collector_fn: Callable[[int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return fresh shared snapshot using double-checked singleflight locking and fail-soft fallback."""
    root = (repo_root or Path(__file__).resolve().parents[3]).resolve()
    s_dir = (store_dir or (root / "var" / "agent-eye")).resolve()
    snap_path = s_dir / "snapshot.json"
    lock_path = s_dir / "snapshot.lock"
    hist_dir = s_dir / "history"

    now_ms = utc_epoch_ms()
    if not force_refresh:
        cached = _read_snapshot_file(snap_path, now_ms, ttl_ms)
        if cached is not None and not cached["stale"]:
            return {**cached, "cacheHit": True, "singleflightRole": "fast_reader"}

    try:
        with _singleflight_lock(lock_path):
            now_ms = utc_epoch_ms()
            prior = _read_snapshot_file(snap_path, now_ms, ttl_ms)
            if not force_refresh and prior is not None and not prior["stale"]:
                return {**prior, "cacheHit": True, "singleflightRole": "follower_reused"}

            prev_seq = int((prior or {}).get("snapshotSeq") or 0)
            if collector_fn is not None:
                fresh = collector_fn(prev_seq)
            else:
                fresh = build_live_snapshot(root, store_dir=s_dir, ttl_ms=ttl_ms, prev_seq=prev_seq)
            _atomic_write_json(snap_path, fresh)
            hist_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_json(hist_dir / f"seq_{int(fresh['snapshotSeq']):06d}.json", fresh)
            _gc_history_ring(hist_dir, HISTORY_RING_MAX)
            return {**fresh, "cacheHit": False, "singleflightRole": "leader_collected"}
    except Exception as exc:
        fallback = _read_snapshot_file(snap_path, utc_epoch_ms(), ttl_ms)
        err_code = redact_text(f"{type(exc).__name__}:{exc}", max_len=120)
        if fallback is not None:
            return {
                **fallback,
                "stale": True,
                "degraded": True,
                "cacheHit": True,
                "collectorError": err_code,
                "singleflightRole": "fail_soft_stale",
            }
        return {
            "ok": False,
            "schema": SNAPSHOT_SCHEMA,
            "snapshotSeq": 0,
            "stale": True,
            "degraded": True,
            "cacheHit": False,
            "reason": "snapshot_unavailable",
            "collectorError": err_code,
            "collectedAtUtc": utc_now_iso(),
        }


def compute_delta(baseline: dict[str, Any] | None, current: dict[str, Any], *, requested_seq: int = 0) -> dict[str, Any]:
    """Compute deterministic diff between two confirmed snapshots of the same host."""
    if not isinstance(baseline, dict) or baseline.get("schema") != SNAPSHOT_SCHEMA:
        return {
            "ok": True, "schema": DELTA_SCHEMA, "resetRequired": True,
            "reason": "baseline_missing_or_evicted", "requestedSeq": requested_seq,
            "toSeq": current.get("snapshotSeq"), "toStateHash": current.get("stateHash"),
        }
    if baseline.get("hostHash") != current.get("hostHash"):
        return {
            "ok": True, "schema": DELTA_SCHEMA, "resetRequired": True,
            "reason": "host_identity_changed", "fromSeq": baseline.get("snapshotSeq"),
            "toSeq": current.get("snapshotSeq"),
        }

    unobs_pids = {int(u.get("pid") or 0) for u in (current.get("unobserved") or []) if isinstance(u, dict)}
    old_ents = {int(e["rootPid"]): e for e in (baseline.get("entities") or []) if isinstance(e, dict) and "rootPid" in e}
    new_ents = {int(e["rootPid"]): e for e in (current.get("entities") or []) if isinstance(e, dict) and "rootPid" in e}

    added_ents, exited_ents, reused_pids = [], [], []
    for pid, ent in new_ents.items():
        if pid not in old_ents:
            added_ents.append({"rootPid": pid, "rootUid": ent.get("rootUid"), "kind": ent.get("kind")})
        elif old_ents[pid].get("rootUid") != ent.get("rootUid"):
            reused_pids.append({
                "pid": pid, "priorUid": old_ents[pid].get("rootUid"), "priorKind": old_ents[pid].get("kind"),
                "newUid": ent.get("rootUid"), "newKind": ent.get("kind"),
            })
    for pid, ent in old_ents.items():
        if pid not in new_ents and pid not in unobs_pids and not current.get("degraded"):
            exited_ents.append({"rootPid": pid, "rootUid": ent.get("rootUid"), "kind": ent.get("kind")})

    old_tasks = {str(t["taskId"]): t for t in (baseline.get("tasks") or []) if isinstance(t, dict) and "taskId" in t}
    new_tasks = {str(t["taskId"]): t for t in (current.get("tasks") or []) if isinstance(t, dict) and "taskId" in t}
    task_transitions = [
        {
            "taskId": tid, "runId": t.get("runId") or "",
            "fromState": old_tasks[tid].get("canonicalState") if tid in old_tasks else None,
            "toState": t.get("canonicalState"), "reason": t.get("stateReason") or "",
        }
        for tid, t in new_tasks.items()
        if tid not in old_tasks or old_tasks[tid].get("canonicalState") != t.get("canonicalState")
    ]

    old_ports = {int(p["port"]): p for p in (baseline.get("ports") or []) if isinstance(p, dict) and "port" in p}
    new_ports = {int(p["port"]): p for p in (current.get("ports") or []) if isinstance(p, dict) and "port" in p}
    port_changes = [
        {
            "port": port, "priorOwnerUid": (old_ports.get(port) or {}).get("ownerUid"),
            "newOwnerUid": (new_ports.get(port) or {}).get("ownerUid"),
            "listening": bool((new_ports.get(port) or {}).get("listening")),
        }
        for port in sorted(set(old_ports) | set(new_ports))
        if (old_ports.get(port) or {}).get("ownerUid") != (new_ports.get(port) or {}).get("ownerUid")
        or (old_ports.get(port) or {}).get("listening") != (new_ports.get(port) or {}).get("listening")
    ]

    return {
        "ok": True, "schema": DELTA_SCHEMA, "resetRequired": False,
        "fromSeq": baseline.get("snapshotSeq"), "toSeq": current.get("snapshotSeq"),
        "fromStateHash": baseline.get("stateHash"), "toStateHash": current.get("stateHash"),
        "unchanged": baseline.get("stateHash") == current.get("stateHash"),
        "addedEntities": added_ents, "exitedEntities": exited_ents, "reusedPids": reused_pids,
        "taskStateTransitions": task_transitions, "portChanges": port_changes,
        "conflicts": current.get("conflicts") or [], "directives": current.get("directives") or [],
        "collectedAtUtc": current.get("collectedAtUtc"), "stale": bool(current.get("stale")),
    }


def query_eye(
    view: str = "summary", *, target_id: str = "", port: int = 0, since_seq: int = 0,
    requester: str = "agy-coordinator", role: str = "coordinator",
    ttl_ms: int = DEFAULT_TTL_MS, force_refresh: bool = False, cap_bytes: int = 2400,
    repo_root: Path | None = None, store_dir: Path | None = None,
) -> dict[str, Any]:
    """Selective, wire-budget-bounded common observation query for MCP and CLI callers."""
    root = (repo_root or Path(__file__).resolve().parents[3]).resolve()
    s_dir = (store_dir or (root / "var" / "agent-eye")).resolve()
    snap = get_shared_snapshot(root, store_dir=s_dir, ttl_ms=ttl_ms, force_refresh=force_refresh)
    if not snap.get("ok") and "entities" not in snap:
        return fit_utf8_budget(snap, cap_bytes)

    mode = str(view or "summary").strip().lower()
    meta = {
        "ok": True, "schema": SNAPSHOT_SCHEMA, "view": mode,
        "snapshotSeq": snap.get("snapshotSeq"), "stateHash": snap.get("stateHash"),
        "collectedAtUtc": snap.get("collectedAtUtc"), "ageMs": snap.get("ageMs"),
        "ttlMs": snap.get("ttlMs"), "stale": snap.get("stale"),
        "degraded": snap.get("degraded"), "cacheHit": snap.get("cacheHit"),
    }

    if mode == "delta":
        base = None
        if int(since_seq or 0) > 0:
            cand = s_dir / "history" / f"seq_{int(since_seq):06d}.json"
            if cand.is_file():
                try:
                    base = json.loads(cand.read_text(encoding="utf-8-sig"))
                except Exception:
                    base = None
        delta_doc = compute_delta(base, snap, requested_seq=int(since_seq or 0))
        return fit_utf8_budget(delta_doc, cap_bytes, trim_keys=("taskStateTransitions", "addedEntities", "exitedEntities"))

    if mode == "admission":
        return fit_utf8_budget({
            **meta, "admission": snap.get("admission"), "loadAttribution": snap.get("loadAttribution"),
            "solModelCatalog": snap.get("solModelCatalog"), "directives": snap.get("directives"),
        }, cap_bytes)

    if mode == "port":
        p_num = int(port or (int(target_id) if str(target_id).isdigit() else 0))
        rows = [p for p in (snap.get("ports") or []) if p_num <= 0 or int(p.get("port") or 0) == p_num]
        return fit_utf8_budget({**meta, "ports": rows, "coordinator": snap.get("coordinator")}, cap_bytes, trim_keys=("ports",))

    if mode == "server-guard":
        p_num = int(port or (int(target_id) if str(target_id).isdigit() else 18180))
        if snap.get("stale") or snap.get("degraded") or snap.get("portObservationAvailable") is not True:
            guard = {
                "schema": SERVER_GUARD_SCHEMA,
                "ok": False,
                "decision": "DEFER_OBSERVATION_UNAVAILABLE",
                "port": p_num,
                "requester": requester,
                "reason": "current_process_or_port_observation_unavailable",
                "checkedAtUtc": utc_now_iso(),
            }
            return fit_utf8_budget({**meta, "ok": False, "serverGuard": guard}, cap_bytes)
        guard = precheck_server_restart(
            p_num, requester=requester, role=role, repo_root=root,
            port_table=snap.get("ports"), coord_status=read_coordinator_readonly(root),
        )
        return fit_utf8_budget({**meta, "serverGuard": guard}, cap_bytes)

    if mode == "agent":
        needle = str(target_id or "").strip().lower()
        ents = [
            e for e in (snap.get("entities") or [])
            if not needle or needle in str(e.get("kind") or "").lower()
            or needle in str(e.get("name") or "").lower() or needle == str(e.get("rootPid"))
        ]
        sol = [
            s for s in (snap.get("solSessions") or [])
            if not needle or needle in str(s.get("sessionId") or "").lower() or needle in str(s.get("threadId") or "").lower()
        ]
        return fit_utf8_budget({**meta, "entities": ents, "solSessions": sol, "devinSub": snap.get("devinSub")}, cap_bytes, trim_keys=("entities", "solSessions"))

    if mode == "task":
        needle = str(target_id or "").strip().lower()
        matched = [
            t for t in (snap.get("tasks") or [])
            if not needle or needle in str(t.get("taskId") or "").lower()
            or needle in str(t.get("runId") or "").lower() or needle in str(t.get("worker") or "").lower()
        ]
        return fit_utf8_budget({**meta, "tasks": matched, "conflicts": snap.get("conflicts")}, cap_bytes, trim_keys=("tasks",))

    active_counts = {k: v for k, v in (snap.get("canonicalStateCounts") or {}).items() if v > 0}
    adm = snap.get("admission") or {}
    cat_rank = {"agent_worker": 0, "agent_runtime": 1, "supervisor_daemon": 2, "service_runtime": 3}
    ranked_ents = sorted(
        (e for e in (snap.get("entities") or []) if e.get("category") in cat_rank),
        key=lambda x: (cat_rank.get(str(x.get("category")), 9), -float(x.get("treeRssMb") or 0.0), int(x.get("rootPid") or 0)),
    )
    key_agents = [{"pid": e["rootPid"], "kind": e["kind"], "members": e["memberCount"], "state": e["canonicalState"], "ramMb": e["treeRssMb"]} for e in ranked_ents]
    listening_ports = [{"port": p["port"], "pid": p["ownerPid"], "name": p["ownerName"], "repoOwned": p["repoOwned"]} for p in (snap.get("ports") or []) if p.get("listening")]
    summary_doc = {
        **meta,
        "admission": {
            "mode": adm.get("mode"), "constraint": adm.get("constraintSource"),
            "effectiveSlots": adm.get("effectiveSlots"), "action": adm.get("recommendedAction"),
            "capacityConfirmed": adm.get("capacityConfirmed"), "capacitySource": adm.get("capacitySource"),
            "cpuPct": (adm.get("hostMetrics") or {}).get("cpuPercent"), "freeRamGB": (adm.get("hostMetrics") or {}).get("freeRamGB"),
        },
        "loadAttribution": snap.get("loadAttribution"), "canonicalStateCounts": active_counts,
        "devinSub": snap.get("devinSub"), "solModelCatalog": snap.get("solModelCatalog"),
        "coordinator": snap.get("coordinator"),
        "conflictCount": len(snap.get("conflicts") or []),
        "conflicts": snap.get("conflicts") or [],
        "directives": snap.get("directives") or [], "logicalRuntimes": key_agents[:12], "listeningPorts": listening_ports[:10],
    }
    return fit_utf8_budget(
        summary_doc,
        cap_bytes,
        trim_keys=(
            "logicalRuntimes",
            "listeningPorts",
            "directives",
            "conflicts",
            "loadAttribution",
            "devinSub",
            "solModelCatalog",
            "coordinator",
        ),
    )
