#!/usr/bin/env python3
"""Multi-layer stale lock inspector and conservative reclaimer.

Layers covered:
  1. var/central-coord/state.json claims and portAuth;
  2. __patch_drop__/source-edit-locks/*.lock through lease_conflict_autoflow;
  3. var/rag-launcher/mutex-owner.json and lifecycle-state.json;
  4. run/g2-runtime/pending-main-launch.json and transaction.json.

The tool never kills processes and never strips live or unproven owners.  A
mutation requires --apply, a stable file/entry fingerprint, and fresh proof at
the mutation point.  File removal is copy-to-quarantine plus unlink, never an
unrecoverable delete.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as central  # noqa: E402
import lease_conflict_autoflow as lease_flow  # noqa: E402
import post_boot_runtime_state as boot_state  # noqa: E402

SCHEMA = "awx.rag-stale-lock-reclaimer.v1"
TERMINAL_STATES = frozenset({
    "done", "failed", "cancelled", "canceled", "stopped",
    "passed", "complete", "completed", "exited", "success", "succeeded",
})
ACTIVE_STATES = frozenset({
    "running", "started", "starting", "queued", "pending", "in_progress",
    "in-progress", "active", "launching", "working",
})
MAX_EVIDENCE_FILES = 512
MAX_FLEET_FILES = 256
MAX_JSON_BYTES = 2 * 1024 * 1024
LAUNCHER_FILES = ("mutex-owner.json", "lifecycle-state.json")
RUNTIME_PORTS = (18180, 18181, 18182)
TERMINAL_TRANSACTION_PHASES = frozenset({"complete", "rolled-back"})

Probe = Callable[[int], Mapping[str, Any]]
Listeners = Callable[[Sequence[int]], Optional[Iterable[int]]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utcnow().isoformat()


def parse_iso(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def rel(root: Path, path: Path) -> str:
    try:
        return str(Path(path).relative_to(root)).replace("\\", "/")
    except (ValueError, OSError):
        return str(path)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return sha256_bytes(raw)


def read_json(path: Path) -> Tuple[Optional[Any], bytes, str]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, b"", type(exc).__name__
    if len(raw) > MAX_JSON_BYTES:
        return None, raw, "json-too-large"
    try:
        return json.loads(raw.decode("utf-8-sig")), raw, ""
    except (UnicodeDecodeError, ValueError):
        return None, raw, "json-invalid"


def base_row(layer: str, kind: str, row_id: str, path: Path, root: Path) -> Dict[str, Any]:
    return {
        "layer": layer,
        "kind": kind,
        "id": row_id,
        "path": rel(root, path),
        "exists": Path(path).exists(),
        "status": "missing",
        "reason": "missing",
        "action": "keep",
        "reclaimable": False,
        "mutated": False,
        "sha256": None,
        "pid": None,
        "ownerState": "none",
    }


def positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        pid = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def probe_process(pid: int) -> Dict[str, Any]:
    """Default PID probe; returns post_boot_runtime_state-shaped evidence."""
    if getattr(boot_state, "psutil", None) is not None:
        return dict(boot_state.probe_pid(int(pid)))
    state, ticks = central.pid_state(pid)
    return {
        "pid": int(pid),
        "state": state,
        "create_time": boot_state.parse_time_value(ticks),
        "pidStart": ticks,
        "name": "",
        "exe": "",
        "cmdline": "",
        "command_hash": None,
        "error": None if state in ("alive", "exited") else "pid-state-unproven",
    }


# ---------------------------------------------------------------------------
# Devin/fleet terminal-evidence lookup (bounded, redaction-safe)


def default_devin_roots(root: Path) -> List[Path]:
    configured = os.environ.get("AWX_RAG_STALE_LOCK_DEVIN_ROOTS", "").strip()
    roots: List[Path] = []
    if configured:
        roots.extend(Path(part) for part in configured.split(os.pathsep) if part.strip())
    home = Path.home()
    roots.extend([
        Path(root) / "data" / "agent-handoff" / "devin-fleet",
        home / "grokbot-tools" / "devin-sub" / "runs",
        home / "grokbot-tools" / "devin-dispatch" / "runs",
    ])
    out: List[Path] = []
    seen = set()
    for item in roots:
        key = os.path.normcase(str(item))
        if key not in seen:
            seen.add(key)
            out.append(Path(item))
    return out


def _iter_dict_records(value: Any, depth: int = 0, budget: Optional[List[int]] = None) -> Iterable[Mapping[str, Any]]:
    if budget is None:
        budget = [1000]
    if budget[0] <= 0 or depth > 6:
        return
    if isinstance(value, Mapping):
        budget[0] -= 1
        yield value
        for child in value.values():
            yield from _iter_dict_records(child, depth + 1, budget)
    elif isinstance(value, list):
        for child in value[:256]:
            yield from _iter_dict_records(child, depth + 1, budget)


def _scalar_text(value: Any, limit: int = 180) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if not isinstance(value, (str, int)):
        return ""
    text = str(value).strip()
    return text if 0 < len(text) <= limit else ""


def record_terminal_state(record: Mapping[str, Any]) -> Tuple[str, bool]:
    state = ""
    for key in ("state", "status"):
        state = _scalar_text(record.get(key), 80).lower()
        if state:
            break
    if state in TERMINAL_STATES:
        return state, True
    if state in ACTIVE_STATES:
        return state, False
    if record.get("terminal") is True:
        return state or "terminal-flag", True
    if isinstance(record.get("exitCode"), int):
        return state or "exit-code", True
    process_exit = record.get("processExit")
    if isinstance(process_exit, Mapping) and process_exit.get("confirmed") is True:
        return state or "process-exit-confirmed", True
    return state, False


def record_identifiers(record: Mapping[str, Any]) -> set:
    out = set()
    for key in (
        "runId", "run_id", "subRunId", "dispatchRunId", "worker", "workerId",
        "id", "taskId", "jobId", "name", "tag", "fleetId",
    ):
        text = _scalar_text(record.get(key))
        if text:
            out.add(text)
    for key in ("runDir", "runDirectory", "devin_run_dir", "resultDir", "brief"):
        text = _scalar_text(record.get(key), 500)
        if text:
            tail = re.split(r"[\\/]", text)[-1]
            if tail:
                out.add(tail)
    return out


def _consider_devin_record(doc: Any, source: str, needed: set,
                           observations: Dict[str, List[Dict[str, Any]]]) -> None:
    budget = [1000]
    for record in _iter_dict_records(doc, budget=budget):
        identifiers = record_identifiers(record)
        found = {key for key in needed if key in identifiers}
        if not found:
            found = {key for key in needed if len(key) >= 12 and key in source}
        if not found:
            continue
        state, terminal = record_terminal_state(record)
        if not state and not terminal:
            continue
        row = {"state": state or "terminal", "terminal": terminal, "source": source}
        for key in found:
            observations.setdefault(key, []).append(row)


def _read_evidence_json(path: Path) -> Optional[Any]:
    try:
        if not path.is_file() or path.stat().st_size > MAX_JSON_BYTES:
            return None
        data, _raw, err = read_json(path)
    except OSError:
        return None
    return data if err == "" else None


def collect_devin_terminal_evidence(keys: Iterable[str], root: Path,
                                    extra_roots: Optional[Sequence[Path]] = None) -> Dict[str, Dict[str, Any]]:
    """Return terminal/active observations for exact runId/worker-like keys.

    Evidence is only a hint for entries that have no process binding.  Active
    evidence wins over terminal evidence; terminal evidence plus an expired TTL
    is required before an unbound central entry is reclaimable.
    """
    needed = {str(k) for k in keys if _scalar_text(k)}
    if not needed:
        return {}
    roots = ([Path(p) for p in extra_roots]
             if extra_roots is not None else default_devin_roots(Path(root)))
    observations: Dict[str, List[Dict[str, Any]]] = {}

    def consider_file(path: Path, forced_source: Optional[str] = None) -> None:
        data = _read_evidence_json(path)
        if data is None:
            return
        source = forced_source or str(path)
        _consider_devin_record(data, source, needed, observations)

    for base in roots:
        try:
            if not base.is_dir():
                continue
        except OSError:
            continue
        # Fleet progress manifests live directly below data/agent-handoff/devin-fleet.
        try:
            fleet_files = sorted(base.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            fleet_files = []
        for path in fleet_files[:MAX_FLEET_FILES]:
            consider_file(path)

        # devin-sub run directories carry sub-run.json; dispatch run dirs carry
        # runner-output/run.json.  Both scans are one level deep and capped.
        try:
            children = sorted((p for p in base.iterdir() if p.is_dir()),
                              key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            children = []
        for child in children[:MAX_EVIDENCE_FILES]:
            consider_file(child / "sub-run.json", str(child))
            consider_file(child / "runner-output" / "run.json", str(child))
            consider_file(child / "result.json", str(child))

    evidence: Dict[str, Dict[str, Any]] = {}
    for key, rows in observations.items():
        active = next((r for r in rows if not r.get("terminal") and r.get("state") in ACTIVE_STATES), None)
        terminal = next((r for r in rows if r.get("terminal")), None)
        other = next((r for r in rows if not r.get("terminal")), None)
        if active is not None:
            evidence[key] = {**active, "terminal": False, "decision": "active-evidence"}
        elif terminal is not None:
            evidence[key] = {**terminal, "terminal": True, "decision": "terminal-evidence"}
        elif other is not None:
            evidence[key] = {**other, "terminal": False, "decision": "nonterminal-evidence"}
    return evidence


# ---------------------------------------------------------------------------
# Layer 1: central coordinator claims/portAuth


def _central_keys(entry: Mapping[str, Any]) -> List[str]:
    keys = []
    for field in ("runId", "worker", "taskId"):
        text = _scalar_text(entry.get(field))
        if text:
            keys.append(text)
    return keys


def _classify_central_entry(entry: Mapping[str, Any], kind: str, path: Path,
                            root: Path, now: datetime,
                            evidence: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    worker = _scalar_text(entry.get("worker")) or "unknown"
    row_id = _scalar_text(entry.get("id")) or ("portAuth" if kind == "portAuth" else worker)
    row = base_row("central", kind, row_id, path, root)
    row.update({
        "exists": True,
        "worker": worker,
        "runId": entry.get("runId"),
        "taskId": entry.get("taskId"),
        "expiresAt": entry.get("expiresAt"),
        "acquiredAt": entry.get("acquiredAt"),
        "fingerprint": canonical_fingerprint(entry),
        "paths": list(entry.get("paths") or [])[:32],
    })
    pid = positive_int(entry.get("pid"))
    row["pid"] = pid
    probe = central._owner_probe(entry)
    row["ownerState"] = probe.get("state")
    row["ownerBound"] = bool(probe.get("bound"))
    expires = central.parse_iso(entry.get("expiresAt"))
    expired = bool(expires is not None and expires <= now)
    row["expired"] = expired
    if expires is not None:
        row["expiredSeconds"] = max(0, int((now - expires).total_seconds())) if expired else 0

    if probe.get("dead"):
        row.update(status="stale", reclaimable=True, action="would-reclaim",
                   reason="owner-pid-reused" if probe.get("reused") else "owner-process-exited")
        return row
    if probe.get("live"):
        row.update(status="live", reason="owner-pid-live")
        return row
    if probe.get("bound"):
        row.update(status="unproven", reason="owner-state-%s" % (probe.get("state") or "unknown"))
        return row

    if not expired:
        row.update(status="live", reason="ttl-active-owner-unproven")
        return row
    keys = _central_keys(entry)
    row["evidenceKeys"] = keys
    terminal_hit = None
    for key in keys:
        hit = evidence.get(key)
        if hit and hit.get("terminal"):
            terminal_hit = {**hit, "key": key}
            break
    if terminal_hit:
        row.update(status="stale", reclaimable=True, action="would-reclaim",
                   reason="terminal-unbound-expired",
                   terminalEvidence={"key": terminal_hit["key"],
                                      "state": terminal_hit.get("state"),
                                      "source": terminal_hit.get("source")})
    else:
        active_hit = next((evidence[k] for k in keys if k in evidence), None)
        row.update(status="unproven", reason="unbound-terminal-evidence-missing")
        if active_hit:
            row["terminalEvidence"] = {"state": active_hit.get("state"),
                                       "terminal": bool(active_hit.get("terminal")),
                                       "decision": active_hit.get("decision")}
    return row


def scan_central(root: Path, now: datetime,
                 devin_roots: Optional[Sequence[Path]] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    store_dir = Path(root) / "var" / "central-coord"
    state_path = store_dir / "state.json"
    meta: Dict[str, Any] = {"path": rel(root, state_path), "entries": 0, "error": None}
    rows: List[Dict[str, Any]] = []
    if not state_path.is_file():
        row = base_row("central", "store", "central-store", state_path, root)
        rows.append(row)
        return rows, meta
    try:
        store = central.Store(store_dir)
        with store.mutex(read_only=True):
            doc = store.load()
    except Exception as exc:
        row = base_row("central", "store", "central-store", state_path, root)
        row.update(exists=True, status="unproven", reason="state-unreadable:%s" % type(exc).__name__)
        rows.append(row)
        meta["error"] = type(exc).__name__
        return rows, meta

    entries: List[Tuple[str, Mapping[str, Any]]] = []
    for claim in doc.get("claims") or []:
        if isinstance(claim, Mapping):
            entries.append(("claim", claim))
    if isinstance(doc.get("portAuth"), Mapping):
        entries.append(("portAuth", doc["portAuth"]))

    evidence_keys = []
    for _kind, entry in entries:
        probe = central._owner_probe(entry)
        expires = central.parse_iso(entry.get("expiresAt"))
        if not probe.get("bound") and expires is not None and expires <= now:
            evidence_keys.extend(_central_keys(entry))
    evidence = collect_devin_terminal_evidence(evidence_keys, root, devin_roots)
    for kind, entry in entries:
        rows.append(_classify_central_entry(entry, kind, state_path, root, now, evidence))
    meta["entries"] = len(rows)
    return rows, meta


def apply_central(root: Path, scanned_rows: Sequence[Mapping[str, Any]],
                  devin_roots: Optional[Sequence[Path]] = None) -> List[Dict[str, Any]]:
    candidates = [dict(r) for r in scanned_rows if r.get("reclaimable")]
    if not candidates:
        return []
    store_dir = Path(root) / "var" / "central-coord"
    state_path = store_dir / "state.json"
    actions: List[Dict[str, Any]] = []
    try:
        store = central.Store(store_dir)
        with store.mutex():
            doc = store.load()
            keys = []
            for row in candidates:
                keys.extend(row.get("evidenceKeys") or [])
            evidence = collect_devin_terminal_evidence(keys, root, devin_roots)
            changed = False
            now = utcnow()
            for row in candidates:
                action = {"layer": "central", "kind": row.get("kind"), "id": row.get("id"),
                          "path": row.get("path"), "action": "skipped", "mutated": False,
                          "reason": "entry-changed"}
                fingerprint = row.get("fingerprint")
                target: Optional[Mapping[str, Any]] = None
                if row.get("kind") == "claim":
                    matches = [c for c in (doc.get("claims") or [])
                               if isinstance(c, Mapping) and canonical_fingerprint(c) == fingerprint]
                    if len(matches) == 1:
                        target = matches[0]
                elif row.get("kind") == "portAuth":
                    current = doc.get("portAuth")
                    if isinstance(current, Mapping) and canonical_fingerprint(current) == fingerprint:
                        target = current
                if target is None:
                    actions.append(action)
                    continue
                fresh = _classify_central_entry(target, str(row.get("kind")), state_path,
                                                Path(root), now, evidence)
                if not fresh.get("reclaimable"):
                    action["reason"] = "no-longer-stale:" + str(fresh.get("reason"))
                    actions.append(action)
                    continue
                if row.get("kind") == "claim":
                    doc["claims"] = [c for c in (doc.get("claims") or [])
                                     if not (isinstance(c, Mapping) and canonical_fingerprint(c) == fingerprint)]
                else:
                    doc["portAuth"] = None
                changed = True
                action.update(action="reclaimed", mutated=True, reason=fresh.get("reason"))
                actions.append(action)
            if changed:
                store.save(doc)
    except Exception as exc:
        actions.append({"layer": "central", "kind": "store", "id": "central-store",
                        "path": rel(Path(root), state_path), "action": "error",
                        "mutated": False, "reason": type(exc).__name__})
    return actions


# ---------------------------------------------------------------------------
# Layer 2: PatchDrop source-edit leases


@contextlib.contextmanager
def _scope_snapshot_disabled():
    """Keep scan/reclaim inspection from writing the lease status cache."""
    key = "AWX_SCOPE_SNAPSHOT"
    prior = os.environ.get(key)
    os.environ[key] = "0"
    try:
        yield
    finally:
        if prior is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = prior


def scan_source_leases(root: Path, grace_seconds: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {"entries": 0, "error": None, "sessionStatusObserved": False}
    try:
        with _scope_snapshot_disabled():
            report = lease_flow.scan_report(Path(root), [], my_task=None)
        now = lease_flow.parse_time(report.get("generatedAtUtc")) or lease_flow.utcnow()
        pending, skipped = lease_flow.reclaim_leases(
            Path(root), report, report.get("leases") or [], grace_seconds,
            include_orphan=False, execute=False, now=now)
        pending_by_lock = {r.get("lockDir"): r for r in pending}
        skipped_by_lock = {r.get("lockDir"): r for r in skipped}
        meta["sessionStatusObserved"] = bool(report.get("sessionStatusObserved"))
        for item in report.get("leases") or []:
            lock_dir = str(item.get("lockDir") or item.get("topic") or "unknown")
            path = Path(root) / "__patch_drop__" / "source-edit-locks" / lock_dir
            row = base_row("source-edit-leases", "lease", lock_dir, path, root)
            row.update({
                "exists": path.exists(),
                "topic": item.get("topic"),
                "leaseId": item.get("leaseId"),
                "ownerTaskId": item.get("ownerTaskId"),
                "ownerProcessId": item.get("ownerProcessId"),
                "ownerUnbound": bool(item.get("ownerUnbound")),
                "ownerState": item.get("ownerState"),
                "lifecycle": item.get("lifecycle"),
                "expiresAtUtc": item.get("expiresAtUtc"),
                "expiredSeconds": item.get("expiredSeconds"),
                "heartbeatState": item.get("heartbeatState"),
            })
            if lock_dir in pending_by_lock:
                row.update(status="stale", reclaimable=True, action="would-reclaim",
                           reason=item.get("staleReason") or "stale-lease")
            elif item.get("lifecycle") == "live":
                row.update(status="live", reason="live-lease")
            else:
                skip = skipped_by_lock.get(lock_dir) or {}
                row.update(status="unproven", reason=skip.get("reason") or item.get("lifecycle") or "unproven")
            rows.append(row)
        if not rows:
            path = Path(root) / "__patch_drop__" / "source-edit-locks"
            row = base_row("source-edit-leases", "directory", "source-edit-locks", path, root)
            row.update(status="missing" if not path.exists() else "live",
                       reason="missing" if not path.exists() else "no-leases")
            rows.append(row)
        meta["entries"] = max(0, len(rows) - (0 if (Path(root) / "__patch_drop__" / "source-edit-locks").exists() else 1))
    except Exception as exc:
        path = Path(root) / "__patch_drop__" / "source-edit-locks"
        row = base_row("source-edit-leases", "directory", "source-edit-locks", path, root)
        row.update(exists=path.exists(), status="unproven", reason="lease-scan-error:%s" % type(exc).__name__)
        rows.append(row)
        meta["error"] = type(exc).__name__
    return rows, meta


def apply_source_leases(root: Path, grace_seconds: int) -> List[Dict[str, Any]]:
    actions: List[Dict[str, Any]] = []
    try:
        with _scope_snapshot_disabled():
            report = lease_flow.scan_report(Path(root), [], my_task=None)
        now = lease_flow.parse_time(report.get("generatedAtUtc")) or lease_flow.utcnow()
        reclaimed, skipped = lease_flow.reclaim_leases(
            Path(root), report, report.get("leases") or [], grace_seconds,
            include_orphan=False, execute=True, now=now)
        reclaimed_by_lock = {r.get("lockDir"): r for r in reclaimed}
        skipped_by_lock = {r.get("lockDir"): r for r in skipped}
        for item in report.get("leases") or []:
            lock_dir = str(item.get("lockDir") or item.get("topic") or "unknown")
            base = {"layer": "source-edit-leases", "kind": "lease", "id": lock_dir,
                    "path": rel(Path(root), Path(root) / "__patch_drop__" / "source-edit-locks" / lock_dir),
                    "mutated": False}
            if lock_dir in reclaimed_by_lock:
                outcome = reclaimed_by_lock[lock_dir]
                base.update(action="reclaimed" if outcome.get("state") == "quarantined" else "skipped",
                            mutated=outcome.get("state") == "quarantined",
                            reason=outcome.get("reason") or outcome.get("staleReason") or "stale-lease")
                if outcome.get("receipt"):
                    base["receipt"] = outcome.get("receipt")
            else:
                outcome = skipped_by_lock.get(lock_dir) or {}
                base.update(action="skipped", reason=outcome.get("reason") or "not-reclaimable")
            actions.append(base)
    except Exception as exc:
        actions.append({"layer": "source-edit-leases", "kind": "directory",
                        "id": "source-edit-locks", "path": "__patch_drop__/source-edit-locks",
                        "action": "error", "mutated": False, "reason": type(exc).__name__})
    return actions


# ---------------------------------------------------------------------------
# Layer 3: rag launcher owner files


def extract_owner_pid(data: Mapping[str, Any]) -> Optional[int]:
    preferred = ("launcherPid", "pid", "processId", "ownerPid", "ownerProcessId")
    for key in preferred:
        pid = positive_int(data.get(key))
        if pid:
            return pid
    for parent_key in ("launcher", "owner", "process"):
        nested = data.get(parent_key)
        if isinstance(nested, Mapping):
            for key in preferred:
                pid = positive_int(nested.get(key))
                if pid:
                    return pid
    return None


def _first_timestamp(data: Mapping[str, Any]) -> Optional[float]:
    for key in ("startedAtUtc", "startedAt", "started", "time", "updatedAtUtc", "updatedAt"):
        stamp = boot_state.parse_time_value(data.get(key))
        if stamp is not None:
            return stamp
    return None


def classify_launcher_data(data: Mapping[str, Any], probe: Probe) -> Tuple[str, str, Optional[int], str]:
    pid = extract_owner_pid(data)
    if not pid:
        return "unproven", "owner-pid-missing", None, "none"
    proc = dict(probe(pid) or {})
    state = str(proc.get("state") or "unknown")
    if state == "exited":
        return "stale", "owner-process-exited", pid, state
    if state != "alive":
        return "unproven", "owner-state-unproven", pid, state

    recorded_start = None
    for key in ("pidStart", "processStartedAtUtc", "ownerProcessStartedAtUtc", "createTime", "created"):
        recorded_start = boot_state.parse_time_value(data.get(key))
        if recorded_start is not None:
            break
    create_time = proc.get("create_time")
    if recorded_start is not None and isinstance(create_time, (int, float)):
        if abs(float(create_time) - recorded_start) > 3.0:
            return "stale", "owner-pid-reused-create-time-mismatch", pid, state

    cmdline = str(proc.get("cmdline") or "").lower().replace("/", "\\")
    if cmdline:
        if "start_rag_stack.ps1" in cmdline or "start-rag.bat" in cmdline or "start-meta-display.bat" in cmdline:
            return "live", "owner-pid-live", pid, state
        return "stale", "owner-pid-reused-identity-mismatch", pid, state

    started = _first_timestamp(data)
    if isinstance(create_time, (int, float)) and started is not None:
        if float(create_time) > started + 120.0:
            return "stale", "owner-pid-reused-process-newer-than-owner-file", pid, state
        return "live", "owner-process-create-time-consistent", pid, state
    return "unproven", "owner-identity-unverifiable", pid, state


def scan_launcher(root: Path, probe: Probe = probe_process) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    meta = {"entries": 0, "error": None}
    launcher_dir = Path(root) / "var" / "rag-launcher"
    for name in LAUNCHER_FILES:
        path = launcher_dir / name
        row = base_row("launcher", "owner-file", name, path, root)
        if not path.is_file():
            rows.append(row)
            continue
        data, raw, err = read_json(path)
        row.update(exists=True, sha256=sha256_bytes(raw) if raw else None)
        if err or not isinstance(data, Mapping):
            row.update(status="unproven", reason="json-invalid" if err else "json-top-level-not-object")
            rows.append(row)
            continue
        status, reason, pid, process_state = classify_launcher_data(data, probe)
        row.update(status=status, reason=reason, pid=pid, ownerState=process_state,
                   reclaimable=status == "stale",
                   action="would-reclaim" if status == "stale" else "keep")
        rows.append(row)
    meta["entries"] = len(rows)
    return rows, meta


def quarantine_target_file(path: Path, root: Path, stamp: str, target_id: str,
                           expected_sha256: Optional[str]) -> Dict[str, str]:
    archive_root = Path(root) / "var" / "rag-stale-lock-reclaimer" / "quarantine"
    return boot_state.quarantine_file(Path(path), archive_root, stamp, target_id, expected_sha256)


def apply_launcher(root: Path, scanned_rows: Sequence[Mapping[str, Any]],
                   probe: Probe, stamp: str) -> List[Dict[str, Any]]:
    candidates = [dict(r) for r in scanned_rows
                  if r.get("layer") == "launcher" and r.get("reclaimable")]
    if not candidates:
        return []
    fresh_rows, _meta = scan_launcher(root, probe)
    fresh_by_id = {r.get("id"): r for r in fresh_rows}
    actions: List[Dict[str, Any]] = []
    for row in candidates:
        action = {"layer": "launcher", "kind": row.get("kind"), "id": row.get("id"),
                  "path": row.get("path"), "action": "skipped", "mutated": False,
                  "reason": "entry-changed"}
        fresh = fresh_by_id.get(row.get("id"))
        if not fresh or fresh.get("sha256") != row.get("sha256"):
            actions.append(action)
            continue
        if not fresh.get("reclaimable"):
            action["reason"] = "no-longer-stale:" + str(fresh.get("reason"))
            actions.append(action)
            continue
        path = Path(root) / str(row.get("path"))
        try:
            archived = quarantine_target_file(path, root, stamp, "launcher-" + str(row.get("id")),
                                              str(row.get("sha256") or ""))
            action.update(action="reclaimed", mutated=True, reason=fresh.get("reason"),
                          archivePath=rel(Path(root), Path(archived["path"])))
        except Exception as exc:
            action.update(action="error", reason=type(exc).__name__)
        actions.append(action)
    return actions


# ---------------------------------------------------------------------------
# Layer 4: g2 runtime pending launch / transaction state


def default_listeners(ports: Sequence[int]) -> Optional[List[int]]:
    psutil = getattr(boot_state, "psutil", None)
    if psutil is None:
        return None
    wanted = {int(p) for p in ports}
    owners = set()
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if getattr(conn, "status", "") != "LISTEN":
                continue
            laddr = getattr(conn, "laddr", None)
            port = getattr(laddr, "port", None)
            if port in wanted and getattr(conn, "pid", None):
                owners.add(int(conn.pid))
    except Exception:
        return None
    return sorted(owners)


def _runtime_lock_state(runtime_dir: Path) -> str:
    return str(boot_state.probe_byte_lock(runtime_dir / "operation.lock").get("state") or "unknown")


def _classify_pending_main_launch(path: Path, root: Path, boot_time: Optional[float],
                                  listeners: Listeners, lock_state: str) -> Dict[str, Any]:
    row = base_row("runtime", "pending-main-launch", "pending-main-launch.json", path, root)
    if not path.is_file():
        return row
    data, raw, err = read_json(path)
    row.update(exists=True, sha256=sha256_bytes(raw) if raw else None)
    if err or not isinstance(data, Mapping):
        row.update(status="unproven", reason="json-invalid" if err else "json-top-level-not-object")
        return row
    row["run"] = data.get("run")
    recorded_boot = boot_state.parse_time_value(data.get("boot"))
    prior_boot = False
    if recorded_boot is not None and boot_time:
        prior_boot = recorded_boot < float(boot_time) - 5.0
        row["bootProof"] = "recorded-boot-preboot" if prior_boot else "recorded-boot-current"
    else:
        row["bootProof"] = "boot-unproven"
    row["preboot"] = prior_boot
    if not prior_boot:
        row.update(status="live" if recorded_boot is not None else "unproven",
                   reason="current-boot-intent" if recorded_boot is not None else "prior-boot-unproven")
        return row
    owners = listeners(RUNTIME_PORTS)
    row["listenerOwners"] = len(owners) if owners is not None else None
    if owners is None:
        row.update(status="unproven", reason="listener-state-unproven")
        return row
    if owners:
        row.update(status="unproven", reason="runtime-ports-still-owned")
        return row
    row["lockState"] = lock_state
    if lock_state != "unheld":
        row.update(status="unproven", reason="runtime-lock-held-or-unproven")
        return row
    row.update(status="stale", reclaimable=True, action="would-reclaim",
               reason="prior-boot-pending-launch-no-listeners")
    return row


def _classify_transaction(path: Path, root: Path, boot_time: Optional[float],
                          probe: Probe, lock_state: str) -> Dict[str, Any]:
    row = base_row("runtime", "transaction", "transaction.json", path, root)
    if not path.is_file():
        return row
    data, raw, err = read_json(path)
    row.update(exists=True, sha256=sha256_bytes(raw) if raw else None)
    if err or not isinstance(data, Mapping):
        row.update(status="unproven", reason="json-invalid" if err else "json-top-level-not-object")
        return row
    try:
        file_mtime = path.stat().st_mtime
    except OSError:
        file_mtime = 0.0
    preboot, boundary, detail = boot_state.file_boot_boundary(path, data, boot_time)
    row.update(preboot=preboot, bootProof=boundary, phase=data.get("phase"))
    if detail.get("mtime"):
        row["mtime"] = detail["mtime"]
    phase = str(data.get("phase") or "")
    if phase not in TERMINAL_TRANSACTION_PHASES:
        row.update(status="live", reason="nonterminal-transaction-recovery-state")
        return row
    pid = positive_int(data.get("pid"))
    row["pid"] = pid
    if not pid:
        row.update(status="unproven", reason="pid-missing")
        return row
    evidence = boot_state.evaluate_pid_record(pid, data, file_mtime, preboot, "g2", probe)
    row.update(pidState=evidence.get("processState"), pidProof=list(evidence.get("proof") or []),
               ownerState=evidence.get("processState"))
    if evidence.get("status") not in ("dead", "reused"):
        if evidence.get("status") == "live":
            row.update(status="live", reason="pid-live")
        else:
            row.update(status="unproven", reason="pid-state-unproven")
        return row
    if not preboot:
        row.update(status="unproven", reason="dead-pid-but-prior-boot-unproven")
        return row
    row["lockState"] = lock_state
    if lock_state != "unheld":
        row.update(status="unproven", reason="runtime-lock-held-or-unproven")
        return row
    row.update(status="stale", reclaimable=True, action="would-reclaim",
               reason="terminal-transaction-%s-preboot" % evidence.get("status"))
    return row


def scan_runtime(root: Path, probe: Probe = probe_process,
                 boot_time: Optional[float] = None,
                 listeners: Listeners = default_listeners,
                 lock_state: Optional[str] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    runtime_dir = Path(root) / "run" / "g2-runtime"
    actual_boot = float(boot_time) if boot_time is not None else boot_state.system_boot_time()
    state = lock_state if lock_state is not None else _runtime_lock_state(runtime_dir)
    rows = [
        _classify_pending_main_launch(runtime_dir / "pending-main-launch.json", Path(root),
                                      actual_boot, listeners, state),
        _classify_transaction(runtime_dir / "transaction.json", Path(root),
                              actual_boot, probe, state),
    ]
    meta = {"entries": len(rows), "error": None, "bootTime": actual_boot, "lockState": state}
    return rows, meta


def apply_runtime(root: Path, scanned_rows: Sequence[Mapping[str, Any]],
                  probe: Probe, boot_time: Optional[float], listeners: Listeners,
                  stamp: str) -> List[Dict[str, Any]]:
    candidates = [dict(r) for r in scanned_rows
                  if r.get("layer") == "runtime" and r.get("reclaimable")]
    if not candidates:
        return []
    runtime_dir = Path(root) / "run" / "g2-runtime"
    operation_lock = runtime_dir / "operation.lock"
    held_lock = boot_state.ByteLock(operation_lock)
    actions: List[Dict[str, Any]] = []
    if not held_lock.acquire():
        for row in candidates:
            actions.append({"layer": "runtime", "kind": row.get("kind"), "id": row.get("id"),
                            "path": row.get("path"), "action": "skipped", "mutated": False,
                            "reason": "runtime-lock-held-or-unproven"})
        return actions
    try:
        fresh_rows, _meta = scan_runtime(root, probe, boot_time, listeners, lock_state="unheld")
        fresh_by_id = {r.get("id"): r for r in fresh_rows}
        for row in candidates:
            action = {"layer": "runtime", "kind": row.get("kind"), "id": row.get("id"),
                      "path": row.get("path"), "action": "skipped", "mutated": False,
                      "reason": "entry-changed"}
            fresh = fresh_by_id.get(row.get("id"))
            if not fresh or fresh.get("sha256") != row.get("sha256"):
                actions.append(action)
                continue
            if not fresh.get("reclaimable"):
                action["reason"] = "no-longer-stale:" + str(fresh.get("reason"))
                actions.append(action)
                continue
            path = Path(root) / str(row.get("path"))
            try:
                archived = quarantine_target_file(path, root, stamp, "runtime-" + str(row.get("id")),
                                                  str(row.get("sha256") or ""))
                action.update(action="reclaimed", mutated=True, reason=fresh.get("reason"),
                              archivePath=rel(Path(root), Path(archived["path"])))
            except Exception as exc:
                action.update(action="error", reason=type(exc).__name__)
            actions.append(action)
    finally:
        held_lock.release()
    return actions


# ---------------------------------------------------------------------------
# Layer 5: coop-verify active writer entries with proven-dead ownerPid

COOP_TERMINAL_STATES = frozenset({"RELEASED", "RECLAIMED", "CLOSED", "DONE", "CANCELLED", "CANCELED"})


def scan_coop_verify(root: Path, probe: Probe = probe_process) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    state_path = Path(root) / "data" / "agent-handoff" / "coop-verify" / "state.json"
    rows: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {"entries": 0, "error": None}
    if not state_path.is_file():
        return rows, meta
    data, raw, err = read_json(state_path)
    if err or not isinstance(data, Mapping):
        meta["error"] = err or "json-not-object"
        return rows, meta
    file_sha = sha256_bytes(raw)
    writers = data.get("writers")
    if not isinstance(writers, Mapping):
        return rows, meta
    for wid, entry in sorted(writers.items()):
        if not isinstance(entry, Mapping):
            continue
        wstate = str(entry.get("state") or "").strip().upper()
        if wstate in COOP_TERMINAL_STATES:
            continue
        row = base_row("coopVerify", "coop-writer", str(wid), state_path, root)
        row.update(exists=True, sha256=canonical_fingerprint(entry), fileSha256=file_sha)
        pid = positive_int(entry.get("ownerPid"))
        if pid is None:
            row.update(status="unproven", reason="missing-owner-pid")
            rows.append(row)
            continue
        proc = probe(pid)
        pstate = str(proc.get("state") or "unknown").lower()
        row.update(pid=pid, ownerState=pstate)
        if pstate in ("exited", "dead", "missing"):
            row.update(status="stale", reason="dead_pid", reclaimable=True, action="would-reclaim")
        elif pstate == "alive":
            row.update(status="live", reason="owner-pid-live")
        else:
            row.update(status="unproven", reason="pid-state-unproven")
        rows.append(row)
    meta["entries"] = len(rows)
    return rows, meta


def apply_coop_verify(root: Path, scanned_rows: Sequence[Mapping[str, Any]],
                      probe: Probe, stamp: str) -> List[Dict[str, Any]]:
    coop_dir = Path(root) / "data" / "agent-handoff" / "coop-verify"
    stray_byte_lock = coop_dir / "state.lock"
    try:
        if stray_byte_lock.is_file() and stray_byte_lock.read_bytes() == b"0":
            stray_byte_lock.unlink()
    except OSError:
        pass
    candidates = [dict(r) for r in scanned_rows
                  if r.get("layer") == "coopVerify" and r.get("reclaimable")]
    if not candidates:
        return []
    state_path = coop_dir / "state.json"
    coop_lock = coop_dir / ".coop.lock"
    actions: List[Dict[str, Any]] = []
    coop_dir.mkdir(parents=True, exist_ok=True)
    lock_handle = None
    for attempt in range(2):
        try:
            lock_handle = coop_lock.open("xb")
            try:
                lock_handle.write(json.dumps({"pid": os.getpid(), "at": iso_now()}).encode("utf-8"))
                lock_handle.flush()
            except BaseException:
                try:
                    lock_handle.close()
                except BaseException:
                    pass
                lock_handle = None
                try:
                    coop_lock.unlink()
                except OSError:
                    pass
                raise
            break
        except FileExistsError:
            holder_pid = None
            try:
                holder_doc = json.loads(coop_lock.read_bytes() or b"{}")
                if isinstance(holder_doc, dict) and isinstance(holder_doc.get("pid"), int):
                    holder_pid = holder_doc["pid"]
            except (OSError, ValueError):
                holder_pid = None
            if (attempt == 0 and holder_pid and holder_pid > 0 and holder_pid != os.getpid()
                    and str(probe(holder_pid).get("state") or "").lower() in ("exited", "dead", "missing")):
                try:
                    coop_lock.unlink()
                    continue
                except OSError:
                    pass
            for row in candidates:
                actions.append({"layer": "coopVerify", "kind": row.get("kind"), "id": row.get("id"),
                                "path": row.get("path"), "action": "skipped", "mutated": False,
                                "reason": "coop-verify-lock-held"})
            return actions
    try:
        data, raw, err = read_json(state_path)
        if err or not isinstance(data, dict) or not isinstance(data.get("writers"), dict):
            for row in candidates:
                actions.append({"layer": "coopVerify", "kind": row.get("kind"), "id": row.get("id"),
                                "path": row.get("path"), "action": "skipped", "mutated": False,
                                "reason": err or "coop-state-unreadable"})
            return actions
        fresh_rows, _ = scan_coop_verify(root, probe)
        fresh_by_id = {r.get("id"): r for r in fresh_rows}
        archive_dir = Path(root) / "var" / "rag-stale-lock-reclaimer" / "quarantine"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archive_file = archive_dir / f"coop-verify-{stamp}.json"
        mutated_any = False
        now_str = iso_now()
        for row in candidates:
            wid = str(row.get("id") or "")
            action = {"layer": "coopVerify", "kind": row.get("kind"), "id": wid,
                      "path": row.get("path"), "action": "skipped", "mutated": False,
                      "reason": "entry-changed"}
            fresh = fresh_by_id.get(wid)
            if not fresh or fresh.get("sha256") != row.get("sha256"):
                actions.append(action)
                continue
            if not fresh.get("reclaimable"):
                action["reason"] = "no-longer-stale:" + str(fresh.get("reason"))
                actions.append(action)
                continue
            entry = data["writers"].get(wid)
            if not isinstance(entry, dict):
                actions.append(action)
                continue
            if not mutated_any:
                archive_file.write_bytes(raw)
                mutated_any = True
            entry["state"] = "RELEASED"
            entry["endedAtUtc"] = entry.get("endedAtUtc") or now_str
            entry["reclaimedAtUtc"] = now_str
            entry["reclaimedReason"] = str(fresh.get("reason") or "dead_pid")
            action.update(action="reclaimed", mutated=True, reason=fresh.get("reason"),
                          archivePath=rel(Path(root), archive_file))
            actions.append(action)
        if mutated_any:
            tmp_path = state_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_path, state_path)
    finally:
        if lock_handle is not None:
            try:
                lock_handle.close()
            except BaseException:
                pass
        try:
            coop_lock.unlink()
        except OSError:
            pass
    return actions


# ---------------------------------------------------------------------------
# Combined scan/reclaim/report


def _merge_layers(*row_groups: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for group in row_groups:
        rows.extend(dict(row) for row in group)
    return rows


def summarize(entries: Sequence[Mapping[str, Any]], actions: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    return {
        "entries": len(entries),
        "live": sum(1 for r in entries if r.get("status") == "live"),
        "stale": sum(1 for r in entries if r.get("status") == "stale"),
        "unproven": sum(1 for r in entries if r.get("status") == "unproven"),
        "missing": sum(1 for r in entries if r.get("status") == "missing"),
        "reclaimable": sum(1 for r in entries if r.get("reclaimable")),
        "actions": len(actions),
        "reclaimed": sum(1 for a in actions if a.get("action") == "reclaimed"),
        "skipped": sum(1 for a in actions if a.get("action") == "skipped"),
        "errors": sum(1 for a in actions if a.get("action") == "error"),
        "mutated": sum(1 for a in actions if a.get("mutated")),
    }


def scan_all(root: Path, grace_seconds: int = 120,
             devin_roots: Optional[Sequence[Path]] = None,
             probe: Probe = probe_process,
             boot_time: Optional[float] = None,
             listeners: Listeners = default_listeners) -> Dict[str, Any]:
    root = Path(root).resolve()
    now = utcnow()
    central_rows, central_meta = scan_central(root, now, devin_roots)
    lease_rows, lease_meta = scan_source_leases(root, grace_seconds)
    launcher_rows, launcher_meta = scan_launcher(root, probe)
    runtime_rows, runtime_meta = scan_runtime(root, probe, boot_time, listeners)
    coop_rows, coop_meta = scan_coop_verify(root, probe)
    entries = _merge_layers(central_rows, lease_rows, launcher_rows, runtime_rows, coop_rows)
    actions = [{"layer": r.get("layer"), "kind": r.get("kind"), "id": r.get("id"),
                "path": r.get("path"), "action": "would-reclaim", "mutated": False,
                "reason": r.get("reason")}
               for r in entries if r.get("reclaimable")]
    return {
        "schemaVersion": SCHEMA,
        "action": "scan",
        "mode": "read-only",
        "root": str(root),
        "generatedAtUtc": iso_now(),
        "entries": entries,
        "actions": actions,
        "summary": summarize(entries, actions),
        "layers": {
            "central": central_meta,
            "sourceEditLeases": lease_meta,
            "launcher": launcher_meta,
            "runtime": runtime_meta,
            "coopVerify": coop_meta,
        },
    }


def reclaim_all(root: Path, apply: bool = False, grace_seconds: int = 120,
                devin_roots: Optional[Sequence[Path]] = None,
                probe: Probe = probe_process,
                boot_time: Optional[float] = None,
                listeners: Listeners = default_listeners) -> Dict[str, Any]:
    root = Path(root).resolve()
    scan = scan_all(root, grace_seconds, devin_roots, probe, boot_time, listeners)
    entries = scan["entries"]
    if not apply:
        scan.update(action="reclaim", mode="dry-run")
        return scan

    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    actions: List[Dict[str, Any]] = []
    actions.extend(apply_central(root, entries, devin_roots))
    actions.extend(apply_source_leases(root, grace_seconds))
    actions.extend(apply_launcher(root, entries, probe, stamp))
    actions.extend(apply_runtime(root, entries, probe, boot_time, listeners, stamp))
    actions.extend(apply_coop_verify(root, entries, probe, stamp))
    # Re-scan after mutation so the report is postimage truth, not the preimage plan.
    post = scan_all(root, grace_seconds, devin_roots, probe, boot_time, listeners)
    post.update({
        "action": "reclaim",
        "mode": "apply",
        "actions": actions,
        "summary": summarize(post["entries"], actions),
    })
    return post


def print_human(report: Mapping[str, Any]) -> None:
    summary = report.get("summary") or {}
    print("%s %s: entries=%s stale=%s reclaimable=%s reclaimed=%s skipped=%s errors=%s" % (
        report.get("action"), report.get("mode"), summary.get("entries", 0),
        summary.get("stale", 0), summary.get("reclaimable", 0),
        summary.get("reclaimed", 0), summary.get("skipped", 0), summary.get("errors", 0)))
    rows = report.get("actions") or []
    for row in rows[:30]:
        print("%s/%s %s: %s (%s)" % (row.get("layer"), row.get("kind"), row.get("id"),
                                      row.get("action"), row.get("reason")))
    if len(rows) > 30:
        print("... %s more actions" % (len(rows) - 30))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rag_stale_lock_reclaimer.py",
                                     description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="inspect all lock layers without reclaiming")
    scan.add_argument("--root", default=str(DEFAULT_ROOT))
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--grace-seconds", type=int, default=120)

    reclaim = sub.add_parser("reclaim", help="quarantine only proven stale lock state")
    reclaim.add_argument("--root", default=str(DEFAULT_ROOT))
    reclaim.add_argument("--apply", action="store_true")
    reclaim.add_argument("--dry-run", action="store_true")
    reclaim.add_argument("--json", action="store_true")
    reclaim.add_argument("--grace-seconds", type=int, default=120)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root)
    if args.command == "scan":
        report = scan_all(root, grace_seconds=args.grace_seconds)
    else:
        if args.apply and args.dry_run:
            print("reclaim: --apply and --dry-run are mutually exclusive", file=sys.stderr)
            return 2
        report = reclaim_all(root, apply=bool(args.apply), grace_seconds=args.grace_seconds)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, separators=(",", ":")))
    else:
        print_human(report)
    summary = report.get("summary") or {}
    return 6 if summary.get("errors") else 0


if __name__ == "__main__":
    sys.exit(main())
