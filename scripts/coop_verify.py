#!/usr/bin/env python3
"""coop_verify.py — cooperative deferred-verification rails for shared-worktree agents.

Contract DEMO1-DEVIN-COOP-VERIFY-RAILS-FOR-CODEX-20260928. One shared checkout is
edited by several agents; a tree that another session is mid-editing is not a
stable verification input. This tool adds writer edit_batch markers plus durable
verification tickets on top of the existing journal/lease layer — it never
replaces them (file ownership stays with __patch_drop__/source_edit_session.ps1
leases and work_journal.py; coop writer records only *reference* a leaseId).

Core rule: DEFERRED / QUIESCING / WAITING_FOR_RUNNER / BLOCKED_UNKNOWN_OWNER are
never VERIFIED_PASS. Exit 0 on status/request means transport success only; the
JSON `state` field is the verdict. run-once exits 0 only when a real verify
command passed on a fixed input and wrote a receipt.

Store (derived records, no secrets): data/agent-handoff/coop-verify/
  state.json      writers + tickets + runner + lastSourceChangeAtUtc
  .coop.lock      atomic state-transition mutex (xb create, dead-pid reclaim)
  .verify.lock    single heavy-verifier lease (max_heavy_verifiers = 1)
  runner.json     watch heartbeat
  receipts/       per-ticket verification receipts

run-once exit codes (project-local contract — map at hook boundary, never raw):
  0 VERIFIED_PASS · 10 DEFERRED/QUIESCING · 11 INVALIDATED · 20 FAILED ·
  21 ENVIRONMENT_ERROR/TIMEOUT · 30 BLOCKED_UNKNOWN_OWNER · 44 NO_PENDING_TICKET
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cp949_encoding_guard as _cp949_guard
import codex_work_checkpoint as ck
import run_verified_command as verified_runner

SCHEMA = "awx.coop-verify.v1"
DEFAULT_STORE = "data/agent-handoff/coop-verify"

DEFAULTS = {
    "cheap_state_poll_seconds": 2,
    "heartbeat_seconds": 10,
    "stale_suspect_seconds": 90,
    "source_quiet_seconds": 15,
    "validation_priority_after_seconds": 120,
    "max_heavy_verifiers": 1,
    "build_timeout_seconds": 900,
}

WRITER_OPEN = {"EDITING", "CHECKPOINT"}
TICKET_OPEN = {"DEFERRED", "QUIESCING", "WAITING_FOR_RUNNER"}
TICKET_INFLIGHT = {"VERIFYING"}
TICKET_CLOSED = {"VERIFIED_PASS", "FAILED", "INVALIDATED", "ENVIRONMENT_ERROR",
                 "TIMEOUT", "SUPERSEDED", "BLOCKED_UNKNOWN_OWNER"}

JOURNAL_LIVE_STATES = {"in_progress", "editing", "checkpoint", "active", "open"}
JOURNAL_RELEASED_STATES = {"closed", "released"}
FOREIGN_PRODUCT_NAMES = {"chatworkflow.java", "chat.js"}
SKIP_FOREIGN_JOURNAL = "SKIP_FOREIGN_JOURNAL"
PROCEED = "PROCEED"

EXIT_PASS = 0
EXIT_DEFERRED = 10
EXIT_INVALIDATED = 11
EXIT_FAILED = 20
EXIT_ENV = 21
EXIT_BLOCKED = 30
EXIT_NO_TICKET = 44

MAX_WRITERS = 64
MAX_TICKETS = 256
MAX_COVERED = 512
MAX_SCOPE_FILES = 512
MAX_HASH_BYTES = 8 * 1024 * 1024
RECEIPT_LOG_TAIL = 8192
SAFE_NAME = __import__("re").compile(r"[A-Za-z0-9_.:-]{1,120}")


class CoopError(ValueError):
    pass


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_ts(value: str):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def age_seconds(ts: str, now: datetime):
    parsed = parse_ts(ts)
    if parsed is None or parsed.tzinfo is None:
        return None
    return (now - parsed).total_seconds()


def clean_name(value, field: str) -> str:
    text = str(value or "").strip()
    ck.require(bool(SAFE_NAME.fullmatch(text)), field + "-invalid")
    ck.secret_free(text.encode("utf-8"))
    return text


def norm_rel(root: Path, value: str) -> str:
    path = ck.relative_path(root, value)
    return str(path.relative_to(root)).replace("\\", "/")


def store_dir(root: Path, store: str) -> Path:
    candidate = Path(store)
    if not candidate.is_absolute():
        candidate = ck.relative_path(root, store)
    return candidate


def empty_state() -> dict:
    return {"schemaVersion": SCHEMA, "writers": {}, "tickets": {}, "runners": {},
            "lastSourceChangeAtUtc": None, "validationIntentAtUtc": None}


def load_state(directory: Path) -> dict:
    raw = ck.contents(directory / "state.json")
    if raw is None:
        return empty_state()
    try:
        state = json.loads(raw)
    except ValueError as exc:
        raise CoopError("state-corrupt") from exc
    if state.get("schemaVersion") != SCHEMA:
        raise CoopError("state-schema-mismatch")
    return state


def save_state(directory: Path, state: dict):
    directory.mkdir(parents=True, exist_ok=True)
    ck.write_json(directory / "state.json", state)


def ticket_record(state: dict, directory: Path, ticket_id: str):
    ticket_id = clean_name(ticket_id, "ticket-id")
    if ticket_id in state["tickets"]:
        return state["tickets"][ticket_id]
    raw = ck.contents(directory / "closed-tickets" / (ticket_id + ".json"))
    if raw is None:
        return None
    ticket = json.loads(raw)
    ck.require(ticket.get("ticketId") == ticket_id and
               ticket.get("state") in TICKET_CLOSED - {"BLOCKED_UNKNOWN_OWNER"},
               "ticket-archive-invalid")
    return ticket


def _holder_pid(lock: Path):
    try:
        holder = json.loads(lock.read_bytes() or b"{}")
        pid = holder.get("pid")
        return pid if isinstance(pid, int) else None
    except (OSError, ValueError):
        return None


@contextmanager
def exclusive_lock(directory: Path, name: str, busy_error: str):
    """xb-create lock file holding this pid; reclaim only provably-dead holders."""
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / name
    handle = None
    for attempt in range(2):
        try:
            handle = lock.open("xb")
            handle.write(json.dumps(
                {"pid": os.getpid(), "at": utcnow()}).encode("utf-8"))
            handle.flush()
            break
        except FileExistsError:
            pid = _holder_pid(lock)
            if (attempt == 0 and type(pid) is int and pid > 0 and pid != os.getpid()
                    and verified_runner.pid_alive(pid) is False):
                try:
                    lock.unlink()
                    continue
                except OSError:
                    pass
            raise CoopError(busy_error) from None
    try:
        yield handle
    finally:
        if handle is not None:
            handle.close()
        try:
            lock.unlink()
        except OSError:
            pass


def classify_writers(state: dict, now: datetime, cfg: dict):
    active, suspect, blocked = [], [], []
    for writer in state["writers"].values():
        if writer.get("state") == "RELEASED":
            continue
        if writer.get("state") == "BLOCKED_UNKNOWN_OWNER":
            blocked.append(writer)
            continue
        hb_age = age_seconds(writer.get("heartbeatAtUtc", ""), now)
        if hb_age is None or hb_age > cfg["stale_suspect_seconds"]:
            suspect.append(writer)
        else:
            active.append(writer)
    return active, suspect, blocked


def runner_alive(state: dict, now: datetime, cfg: dict) -> bool:
    for runner in state["runners"].values():
        age = age_seconds(runner.get("heartbeatAtUtc", ""), now)
        if age is not None and age <= cfg["stale_suspect_seconds"]:
            pid = runner.get("pid")
            # ck.pid_alive reports False for our own pid; this process is alive.
            if isinstance(pid, int) and (pid == os.getpid() or ck.pid_alive(pid)):
                return True
    return False


def quiet_satisfied(state: dict, now: datetime, cfg: dict) -> bool:
    last = state.get("lastSourceChangeAtUtc")
    if not last:
        return True
    age = age_seconds(last, now)
    return age is None or age >= cfg["source_quiet_seconds"]


def paths_overlap(a: str, b: str) -> bool:
    a, b = a.casefold().rstrip("/"), b.casefold().rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def scope_overlaps(writer_paths, scope) -> bool:
    return any(paths_overlap(w, s) for w in writer_paths or [] for s in scope or [])


def _journal_released(journal: dict) -> bool:
    """Released marker without a live signal. Unknown status stays live."""
    signals = {str(journal.get(key) or "").strip().casefold()
               for key in ("status", "state")}
    signals.discard("")
    if signals & JOURNAL_LIVE_STATES:
        return False
    return bool(signals & JOURNAL_RELEASED_STATES) or bool(journal.get("endedAtUtc"))


def foreign_product_journal(journals) -> str:
    """Pure pre-flight gate over work_journal records — no I/O, no Gradle.

    A not-released journal whose plannedScope names ChatWorkflow.java or
    chat.js means that product surface is mid-edit under another lane, so a
    verify run now would collide. Reports SKIP_FOREIGN_JOURNAL so the caller
    defers; never mutates state, never emits a verdict.
    """
    for journal in journals or []:
        if not isinstance(journal, dict) or _journal_released(journal):
            continue
        scope = journal.get("plannedScope") or []
        if isinstance(scope, str):
            scope = [scope]
        names = {str(item).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                 .casefold() for item in scope}
        if names & FOREIGN_PRODUCT_NAMES:
            return SKIP_FOREIGN_JOURNAL
    return PROCEED


def _scope_is_high_risk(scope) -> bool:
    try:
        import risk_tier_oracle
    except ImportError:
        from scripts import risk_tier_oracle  # type: ignore
    return risk_tier_oracle.is_high_risk_scope(scope)


def _writer_affects_ticket(writer: dict, scope, high_risk: bool) -> bool:
    if high_risk or not scope:
        return True
    changed = writer.get("changedPaths") or []
    if not changed:
        return True
    return scope_overlaps(changed, scope)


def refresh_ticket_states(state: dict, now: datetime, cfg: dict):
    """Recompute every open ticket's derived state. Never emits PASS."""
    active, suspect, blocked = classify_writers(state, now, cfg)
    quiet_ok = quiet_satisfied(state, now, cfg)
    has_runner = runner_alive(state, now, cfg)
    all_writers = active + suspect + blocked
    writer_high_risk_all = any(
        _scope_is_high_risk(w.get("changedPaths") or []) for w in all_writers
    )
    for ticket in state["tickets"].values():
        if ticket.get("state") not in TICKET_OPEN:
            continue
        scope = ticket.get("scope") or []
        overlap_writer_high_risk = (
            writer_high_risk_all
            if not scope
            else any(
                _scope_is_high_risk(w.get("changedPaths") or [])
                and (not (w.get("changedPaths") or []) or scope_overlaps(w.get("changedPaths") or [], scope))
                for w in all_writers
            )
        )
        high_risk = bool(
            ticket.get("compileProduce")
            or ticket.get("compileReuse")
            or _scope_is_high_risk(scope)
            or overlap_writer_high_risk
        )
        ticket["riskTier"] = "HIGH" if high_risk else "MEDIUM"
        rel_active = [w for w in active + suspect if _writer_affects_ticket(w, scope, high_risk)]
        rel_blocked = [w for w in blocked if _writer_affects_ticket(w, scope, high_risk)]
        last_paths = state.get("lastSourcePaths")
        ticket_quiet_ok = quiet_ok or (
            not high_risk
            and bool(scope)
            and bool(last_paths)
            and not scope_overlaps(last_paths, scope)
        )
        if rel_active:
            ticket["state"] = "DEFERRED"
            ticket["deferReason"] = "writers-active"
            ticket["waitingOn"] = sorted(w["editBatchId"] for w in rel_active)
        elif rel_blocked:
            ticket["state"] = "DEFERRED"
            ticket["deferReason"] = "blocked-unknown-owner"
            ticket["waitingOn"] = sorted(w["editBatchId"] for w in rel_blocked)
        elif not ticket_quiet_ok:
            ticket["state"] = "QUIESCING"
            ticket["deferReason"] = "source-quiet-window"
            ticket["waitingOn"] = []
        elif not has_runner:
            ticket["state"] = "WAITING_FOR_RUNNER"
            ticket["deferReason"] = "no-runner"
            ticket["waitingOn"] = []
        else:
            ticket["state"] = "DEFERRED"
            ticket["deferReason"] = "eligible-queued"
            ticket["waitingOn"] = []
        ticket["updatedAtUtc"] = now.isoformat()


def validation_intent(state: dict, now: datetime, cfg: dict) -> bool:
    oldest = None
    for ticket in state["tickets"].values():
        if ticket.get("state") in TICKET_OPEN:
            requested = parse_ts(ticket.get("requestedAtUtc", ""))
            if requested and (oldest is None or requested < oldest):
                oldest = requested
    if oldest is None:
        return False
    return (now - oldest).total_seconds() > cfg["validation_priority_after_seconds"]


def scope_manifest(root: Path, scope) -> dict:
    """Hash the actual verify inputs (bounded). Missing paths stay visible."""
    entries = []
    files = 0
    for item in scope or []:
        full = (root / item.replace("/", os.sep)).resolve()
        if full.is_dir():
            for child in sorted(full.rglob("*")):
                if files >= MAX_SCOPE_FILES:
                    entries.append({"path": item, "truncated": True})
                    break
                if not child.is_file():
                    continue
                files += 1
                entries.append(_file_entry(root, child))
        else:
            entries.append(_file_entry(root, full))
            files += 1
    digest = hashlib.sha256(
        json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    return {"entries": entries, "fileCount": files, "manifestSha256": digest}


def _file_entry(root: Path, path: Path) -> dict:
    try:
        rel = str(path.relative_to(root)).replace("\\", "/")
    except ValueError:
        rel = str(path)
    if not path.is_file():
        return {"path": rel, "missing": True}
    size = path.stat().st_size
    entry = {"path": rel, "bytes": size}
    entry["sha256"] = ck.digest(path.read_bytes()) if size <= MAX_HASH_BYTES else None
    return entry


def _sealed_manifest(root, scope):
    """Pin the existing exact-byte manifest; never turn an incomplete read into reuse."""
    if not scope:
        raise CoopError("input-seal-scope-required")
    checked = 0
    for name in scope:
        path = _compile_path(root, name, local=True)
        paths = path.rglob("*") if path.is_dir() else (path,)
        for child in paths:
            _compile_path(root, str(child), local=True)
            if child.is_file():
                checked += 1
                if checked > MAX_SCOPE_FILES:
                    raise CoopError("input-seal-incomplete")
    manifest = scope_manifest(root, scope)
    if any(row.get("missing") or row.get("truncated") or not row.get("sha256")
           for row in manifest["entries"]):
        raise CoopError("input-seal-incomplete")
    return manifest


def cmd_impact(root, directory, args, cfg):
    """Read-only reassignment plan for explicitly selected, sealed tickets.

    This is not a new verdict or a dispatcher. Existing receipts stay historical;
    only intersecting checks are proposed for a fresh request/run-once.
    """
    changed = sorted({norm_rel(root, path) for path in args.path})
    state = load_state(directory)
    rows = []
    for ticket_id in dict.fromkeys(args.ticket):
        ticket = ticket_record(state, directory, ticket_id)
        if not ticket or not ticket.get("inputSeal"):
            raise CoopError("input-seal-required")
        scope = ticket["scope"]
        affected = [path for path in changed if scope_overlaps([path], scope)]
        try:
            observed = _sealed_manifest(root, scope)
        except (OSError, ValueError):
            observed = None
        drift = observed != ticket["inputSeal"]
        invalidated = bool(affected) or drift
        rows.append({"ticketId": ticket_id, "storedState": ticket["state"],
            "state": "INVALIDATED" if invalidated else "UNCHANGED",
            "reassignRequired": invalidated, "affectedPaths": affected,
            "referenceOnlyPaths": [path for path in changed if path not in affected
                and scope_overlaps([path], ticket.get("referenceScope", []))],
            "inputRevision": ticket["inputSeal"]["manifestSha256"],
            "observedInputRevision": observed["manifestSha256"] if observed else None,
            "inputDrift": drift, "verificationStatus": "NOT_RUN"})
    return emit({"schemaVersion": SCHEMA, "action": "impact", "tickets": rows,
                 "reassignTicketIds": [row["ticketId"] for row in rows if row["reassignRequired"]],
                 "note": "read-only plan; submit fresh requests only for affected checks"})


def emit(payload) -> int:
    print(json.dumps(payload, ensure_ascii=True))
    return 0


def mask_token(value) -> str:
    """stdout은 스캐너에 잡히는 표면이라 토큰은 앞뒤 4자리만 남긴다.
    실제 값은 <store>/.coop-token-<batchId> 에만 기록한다."""
    text = str(value or "")
    if len(text) <= 8:
        return text
    return text[:4] + "..." + text[-4:]


def token_file(directory: Path, batch_id) -> Path:
    return directory / (".coop-token-" + clean_name(batch_id, "batch-id"))


def read_token_file(directory: Path, batch_id):
    try:
        doc = json.loads(token_file(directory, batch_id).read_bytes() or b"{}")
    except (OSError, ValueError):
        return None
    if isinstance(doc, dict) and doc.get("editBatchId") == batch_id:
        return doc.get("writerToken")
    return None


def cmd_status(root, directory, args, cfg) -> int:
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        refresh_ticket_states(state, now, cfg)
        save_state(directory, state)
    active, suspect, blocked = classify_writers(state, now, cfg)
    writers = {k: {**w, "writerToken": mask_token(w.get("writerToken")),
                  "writerTokenMasked": True,
                  "heartbeatAgeSeconds": age_seconds(w.get("heartbeatAtUtc", ""), now)}
               for k, w in state["writers"].items()}
    tickets = state["tickets"]
    if args.ticket:
        ticket = ticket_record(state, directory, args.ticket)
        tickets = {args.ticket: ticket} if ticket is not None else {}
    payload = {
        "schemaVersion": SCHEMA, "action": "status", "root": str(root),
        "generatedAtUtc": now.isoformat(),
        "writers": {"active": [w["editBatchId"] for w in active],
                    "staleSuspect": [w["editBatchId"] for w in suspect],
                    "blockedUnknownOwner": [w["editBatchId"] for w in blocked],
                    "all": writers},
        "tickets": tickets,
        "runnerAlive": runner_alive(state, now, cfg),
        "runners": state["runners"],
        "quietSatisfied": quiet_satisfied(state, now, cfg),
        "lastSourceChangeAtUtc": state.get("lastSourceChangeAtUtc"),
        "validationIntent": validation_intent(state, now, cfg),
        "note": "exit 0 = read ok; verdict lives in state fields, not this code",
    }
    if args.agent:
        mine_open = [w for w in active + suspect if w.get("agent") == args.agent]
        mine_pending = [t for t in state["tickets"].values()
                        if t.get("state") in TICKET_OPEN and t.get("agent") == args.agent]
        verified = [t for t in state["tickets"].values()
                    if t.get("state") == "VERIFIED_PASS" and t.get("agent") == args.agent]
        payload["turnEnd"] = {
            "agent": args.agent,
            "openWriters": [w["editBatchId"] for w in mine_open],
            "pendingTickets": [t["ticketId"] for t in mine_pending],
            "verifiedTickets": [t["ticketId"] for t in verified],
            "allowedToEnd": not mine_open,
            "reportState": ("APPLIED_PENDING_VERIFICATION" if mine_pending
                            else ("VERIFIED_PASS" if verified else "NOT_VERIFIED")),
            "rule": "DEFERRED/WAITING_FOR_RUNNER tickets persist with a resumable "
                    "owner; Stop must not convert them to VERIFIED_PASS",
            "reportTemplate": {
                "applied": "APPLIED|NOT_APPLIED",
                "verificationStatus": "<ticket state>",
                "target": "source identity + profile + scope",
                "waitingOn": "session/task/batch or none",
                "ticket": "ticketId + first requestedAtUtc",
                "resumeOwner": "runner identity or WAITING_FOR_RUNNER",
                "ranStages": "commands + exit codes + receipt paths",
                "skippedStages": "stage + reason",
                "sourceBuiltRunningOnGlasses": "separate evidence each",
            },
        }
    return emit(payload)


def _note_verification_interference(state, writer):
    # Record the actual mutation event under the same state lock. Clock equality
    # and later writer archival cannot erase this ticket-local batch identity.
    for ticket in state["tickets"].values():
        if (ticket.get("state") in TICKET_INFLIGHT and
                scope_overlaps(writer.get("changedPaths") or [], ticket.get("scope") or [])):
            batches = ticket.setdefault("interferingWriterBatches", [])
            if writer["editBatchId"] not in batches:
                batches.append(writer["editBatchId"])


def cmd_writer_begin(root, directory, args, cfg) -> int:
    agent = clean_name(args.agent, "agent")
    task_id = clean_name(args.task or "unknown", "task-id")
    session_id = clean_name(args.session or "", "session-id") if args.session else None
    batch_id = clean_name(args.batch_id or uuid.uuid4().hex[:12], "batch-id")
    paths = [norm_rel(root, p) for p in args.path or []]
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        ck.require(batch_id not in state["writers"] and not
                   (directory / "released-writers" / (batch_id + ".json")).exists(),
                   "edit-batch-id-taken")
        # Closed metadata must not consume a live writer slot forever. Archive
        # before removal; an archive failure leaves the saved state untouched.
        released = sorted(
            (w for w in state["writers"].values() if w.get("state") == "RELEASED"),
            key=lambda w: (w.get("endedAtUtc") or "", w["editBatchId"]))
        needed = max(0, len(state["writers"]) - MAX_WRITERS + 1)
        ck.require(len(released) >= needed, "writer-cap")
        for old in released[:needed]:
            old_id = clean_name(old["editBatchId"], "batch-id")
            (directory / "released-writers").mkdir(exist_ok=True)
            ck.write_json(directory / "released-writers" / (old_id + ".json"), old)
            state["writers"].pop(old_id)
        ck.require(len(state["writers"]) < MAX_WRITERS, "writer-cap")
        writer = {
            "editBatchId": batch_id, "agent": agent, "sessionId": session_id,
            "taskId": task_id, "leaseId": args.lease_id or None,
            "state": "EDITING", "writerToken": uuid.uuid4().hex,
            "begunAtUtc": now.isoformat(), "heartbeatAtUtc": now.isoformat(),
            "lastSourceChangeAtUtc": None, "endedAtUtc": None,
            "ownerPid": args.pid if isinstance(args.pid, int) else os.getpid(),
            "changedPaths": paths,
        }
        state["writers"][batch_id] = writer
        _note_verification_interference(state, writer)
        inflight = [t["ticketId"] for t in state["tickets"].values()
                    if t.get("state") in TICKET_INFLIGHT
                    and scope_overlaps(paths, t.get("scope") or [])]
        intent = validation_intent(state, now, cfg)
        if intent:
            state["validationIntentAtUtc"] = now.isoformat()
        save_state(directory, state)
        ck.write_json(token_file(directory, batch_id), {
            "schemaVersion": SCHEMA, "editBatchId": batch_id,
            "writerToken": writer["writerToken"], "writtenAtUtc": now.isoformat()})
    return emit({"schemaVersion": SCHEMA, "action": "writer-begin",
                 "editBatchId": batch_id,
                 "writerToken": mask_token(writer["writerToken"]),
                 "writerTokenMasked": True,
                 "tokenFile": token_file(directory, batch_id).name,
                 "state": "EDITING", "changedPaths": paths,
                 "inflightVerifyOverlap": inflight,
                 "validationIntent": intent})


def _owned_writer(state, batch_id: str, batch_token: str, directory=None) -> dict:
    writer = state["writers"].get(batch_id)
    ck.require(writer is not None, "writer-unknown")
    if not batch_token and directory is not None:
        # 마스킹된 stdout을 본 세션은 .coop-token-<batchId> 파일에서 토큰을 읽는다.
        batch_token = read_token_file(directory, batch_id)
    ck.require(batch_token and writer.get("writerToken") == batch_token,
               "writer-token-mismatch")
    return writer


def cmd_writer_heartbeat(root, directory, args, cfg) -> int:
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        writer = _owned_writer(state, args.batch_id, args.token, directory)
        ck.require(writer.get("state") in WRITER_OPEN, "writer-closed")
        writer["heartbeatAtUtc"] = now.isoformat()
        if args.source_changed:
            writer["lastSourceChangeAtUtc"] = now.isoformat()
            state["lastSourceChangeAtUtc"] = now.isoformat()
            state["lastSourcePaths"] = list(writer.get("changedPaths") or [])
            _note_verification_interference(state, writer)
        save_state(directory, state)
    return emit({"schemaVersion": SCHEMA, "action": "writer-heartbeat",
                 "editBatchId": args.batch_id, "state": writer["state"],
                 "heartbeatAtUtc": writer["heartbeatAtUtc"]})


def cmd_writer_checkpoint(root, directory, args, cfg) -> int:
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        writer = _owned_writer(state, args.batch_id, args.token, directory)
        ck.require(writer.get("state") in WRITER_OPEN, "writer-closed")
        writer["state"] = "CHECKPOINT"
        writer["heartbeatAtUtc"] = now.isoformat()
        writer["lastSourceChangeAtUtc"] = now.isoformat()
        state["lastSourceChangeAtUtc"] = now.isoformat()
        if args.path:
            writer["changedPaths"] = sorted(set(writer.get("changedPaths") or [])
                                            | {norm_rel(root, p) for p in args.path})
        _note_verification_interference(state, writer)
        save_state(directory, state)
    return emit({"schemaVersion": SCHEMA, "action": "writer-checkpoint",
                 "editBatchId": args.batch_id, "state": "CHECKPOINT"})


def cmd_writer_end(root, directory, args, cfg) -> int:
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        writer = _owned_writer(state, args.batch_id, args.token, directory)
        ck.require(writer.get("state") != "RELEASED", "writer-already-released")
        writer["state"] = "RELEASED"
        writer["endedAtUtc"] = now.isoformat()
        writer["heartbeatAtUtc"] = now.isoformat()
        writer["lastSourceChangeAtUtc"] = now.isoformat()
        state["lastSourceChangeAtUtc"] = now.isoformat()
        state["lastSourcePaths"] = list(writer.get("changedPaths") or [])
        _note_verification_interference(state, writer)
        refresh_ticket_states(state, now, cfg)
        save_state(directory, state)
        try:
            token_file(directory, args.batch_id).unlink()
        except OSError:
            pass
    return emit({"schemaVersion": SCHEMA, "action": "writer-end",
                 "editBatchId": args.batch_id, "state": "RELEASED",
                 "note": "release is not a success verdict"})


COMPILE_SCHEMA = "awx.coop-compile.v1"


def _compile_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _compile_path(root, name, *, local=False):
    if not isinstance(name, str) or not name:
        raise CoopError("compile-path-invalid")
    path = Path(os.path.abspath(root / name))
    if local and not path.is_relative_to(root):
        raise CoopError("compile-output-outside-root")
    if any(p.lower().startswith(".env") or p.lower() in
           {".secrets", ".git", ".codex", ".aws", "auth.json"} for p in path.parts):
        raise CoopError("compile-sensitive-path")
    ck.no_links(path)
    return path


def _compile_files(root, paths):
    rows = []
    for path in paths:
        path = _compile_path(root, str(path))
        if not path.is_file():
            raise CoopError("compile-input-missing")
        rows.append({"path": str(path), "sha256": _compile_hash(path),
                     "bytes": path.stat().st_size})
    return rows


def _compile_inventory(root, directory):
    directory = _compile_path(root, str(directory), local=True)
    if not directory.is_dir():
        raise CoopError("compile-classes-missing")
    rows = []
    for path in sorted(directory.rglob("*")):
        _compile_path(root, str(path))
        if path.is_file():
            if path.suffix != ".class":
                raise CoopError("compile-unexpected-output")
            rows.append({"path": path.relative_to(directory).as_posix(),
                         "sha256": _compile_hash(path)})
    if not rows:
        raise CoopError("compile-classes-empty")
    return rows


def _compile_context(root, contract_path):
    # Explicit javac inputs: no annotation processors, implicit compilation,
    # argument files, inherited classpath, or caller-supplied compiler switches.
    for key in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "JDK_JAVAC_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
        if os.environ.get(key):
            raise CoopError("compile-inherited-java-options")
    path = _compile_path(root, contract_path, local=True)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(doc, dict) or set(doc) !=
            {"schemaVersion", "jdkHome", "sources", "classpath", "release"}
            or doc["schemaVersion"] != COMPILE_SCHEMA or doc["release"] != 17):
        raise CoopError("compile-contract-invalid")
    for key in ("sources", "classpath"):
        if (not isinstance(doc[key], list) or not 0 < len(doc[key]) <= 128 or
                not all(isinstance(x, str) and x for x in doc[key])):
            raise CoopError("compile-input-list-invalid")
    sources = [_compile_path(root, x, local=True) for x in doc["sources"]]
    jars = [_compile_path(root, x) for x in doc["classpath"]]
    if (any(x.suffix != ".java" for x in sources) or
            any(x.suffix != ".jar" for x in jars) or
            len(set(sources + jars)) != len(sources + jars)):
        raise CoopError("compile-input-type-or-duplicate")
    import zipfile
    for jar in jars:
        with zipfile.ZipFile(jar) as archive:
            if "META-INF/MANIFEST.MF" in archive.namelist():
                entry = archive.getinfo("META-INF/MANIFEST.MF")
                if entry.file_size > 128 * 1024:
                    raise CoopError("compile-jar-manifest-too-large")
                manifest = archive.read(entry).decode("utf-8", "replace")
                if __import__("re").search(r"(?im)^Class-Path:", manifest):
                    raise CoopError("compile-transitive-classpath-not-supported")
    home = _compile_path(root, doc["jdkHome"])
    suffix = ".exe" if os.name == "nt" else ""
    java, javac = home / "bin" / ("java" + suffix), home / "bin" / ("javac" + suffix)
    # Hash the installed compiler/runtime implementation, not just java -version.
    jdk_files = [home / "release", java, javac]
    for folder in (home / "bin", home / "lib", home / "conf"):
        for item in sorted(folder.rglob("*")):
            _compile_path(root, str(item))
            if item.is_file() and item not in jdk_files:
                jdk_files.append(item)
    runner = Path(__file__).with_name("run_verified_command.py")
    identity = {"contract": _compile_files(root, [path]),
                "sources": _compile_files(root, sources),
                "classpath": _compile_files(root, jars),
                "jdk": _compile_files(root, jdk_files),
                "runner": _compile_files(root, [runner])}
    return doc, identity, java, javac, sources, jars


def _compile_read_scope(root, bundle, *, classes=True):
    # Content validators hash the complete read set; coordinator scope also
    # needs these paths so registered write/restore events cannot disappear.
    paths = [Path(row["path"]) for group in bundle.get("inputs", {}).values()
             for row in group]
    if classes:
        output = Path(bundle["output"])
        paths.extend(output / name for name in (
            "classes", "receipt/run.json", "receipt/command.log", "empty-sourcepath"))
    return sorted({path.relative_to(root).as_posix() for path in paths
                   if path.is_relative_to(root)})


def _compile_argv(javac, sources, jars, output):
    return [str(javac), "-encoding", "UTF-8", "--release", "17", "-proc:none",
            "-implicit:none", "-sourcepath", str(output / "empty-sourcepath"),
            "-classpath", os.pathsep.join(map(str, jars)), "-d", str(output / "classes"),
            *map(str, sources)]


def _produce_compile(root, args):
    import run_verified_command as runner
    output = _compile_path(root, args.output, local=True)
    doc, before, java, javac, sources, jars = _compile_context(root, args.contract)
    if any(Path(row["path"]).is_relative_to(output)
           for group in before.values() for row in group):
        raise CoopError("compile-output-input-overlap")
    output.mkdir(parents=True, exist_ok=False)
    (output / "classes").mkdir()
    (output / "empty-sourcepath").mkdir()
    argv = _compile_argv(javac, sources, jars, output)
    report = runner.run(argv, root, output / "receipt", execution_phase="compile",
                        timeout=args.timeout_seconds, sources=sources)
    try:
        after = _compile_context(root, args.contract)[1]
    except (OSError, ValueError):
        after = {}
    accepted = (report.get("exitCode") == 0 and report.get("verificationExitCode") == 0
                and report.get("compilerOutcome") == "clean" and before == after)
    try:
        inventory = _compile_inventory(root, output / "classes") if accepted else []
    except (OSError, ValueError):
        accepted, inventory = False, []
    bundle = {"schemaVersion": COMPILE_SCHEMA, "cwd": str(root), "output": str(output),
              "contract": str(_compile_path(root, args.contract)), "inputs": before,
              "inputsAfter": after, "argv": argv, "classInventory": inventory,
              "runId": report["runId"], "receiptSha256": _compile_hash(output / "receipt/run.json"),
              "logSha256": _compile_hash(output / "receipt/command.log"),
              "accepted": accepted, "executionKind": "FRESH_COMPILE",
              "rawExit": report.get("exitCode"), "verificationExit": report.get("verificationExitCode"),
              "compilerOutcome": report.get("compilerOutcome"), "createdAtUtc": utcnow()}
    return report, bundle


def cmd_compile_java(root, directory, args, cfg):
    # Use the existing durable admission, writer interference and single runner
    # for compilation too. Only that final verdict may seal an accepted bundle.
    from contextlib import redirect_stdout
    from io import StringIO
    contract = _compile_path(root, args.contract, local=True).relative_to(root).as_posix()
    output = _compile_path(root, args.output, local=True)
    _, identity, _, javac, sources, jars = _compile_context(root, contract)
    if output.exists():
        raise CoopError("compile-output-already-exists")
    request = build_parser().parse_args(["request", "--agent", "compile-java",
        "--task", "compile-" + uuid.uuid4().hex[:16], "--profile", "compile-java",
        "--target-mode", "exact", "--timeout-seconds", str(args.timeout_seconds),
        "--command-json", json.dumps(_compile_argv(javac, sources, jars, output)),
        *[item for path in _compile_read_scope(root, {"inputs": identity}, classes=False)
            for item in ("--scope", path)]])
    request.compile_produce = {"contract": contract, "output": output.relative_to(root).as_posix()}
    capture = StringIO()
    with redirect_stdout(capture):
        cmd_request(root, directory, request, cfg)
    ticket_id = json.loads(capture.getvalue())["ticketId"]
    code, result = run_once(root, directory, argparse.Namespace(ticket=ticket_id), cfg)
    if (output / "compile.json").is_file():
        bundle = json.loads((output / "compile.json").read_text(encoding="utf-8"))
        emit({"action": "compile-java", "ticketId": ticket_id, "state": result["state"],
              "accepted": bundle["accepted"], "rawExit": bundle["rawExit"],
              "verificationExit": bundle["verificationExit"], "compilerOutcome": bundle["compilerOutcome"],
              "bundle": str(output / "compile.json"), "bundleSha256": _compile_hash(output / "compile.json"),
              "classCount": len(bundle["classInventory"]), "executionKind": "FRESH_COMPILE"})
    else:
        emit({**result, "action": "compile-java", "accepted": False})
    return code


def validate_compile_bundle(root, bundle_path, expected_sha256, contract_path):
    """Integrity of a caller-pinned local receipt; hashes are not an authorship signature."""
    import run_verified_command as runner
    path = _compile_path(root, bundle_path, local=True)
    if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64
            or _compile_hash(path) != expected_sha256):
        raise CoopError("compile-bundle-hash-mismatch")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    doc, identity, java, javac, sources, jars = _compile_context(root, contract_path)
    output = _compile_path(root, bundle["output"], local=True)
    if (bundle.get("schemaVersion") != COMPILE_SCHEMA or bundle.get("cwd") != str(root)
            or bundle.get("contract") != str(_compile_path(root, contract_path))
            or path != output / "compile.json" or bundle.get("accepted") is not True
            or bundle.get("executionKind") != "FRESH_COMPILE"
            or bundle.get("coordinationVerdict") != "VERIFIED_PASS"
            or not bundle.get("coordinationTicketId")
            or bundle.get("inputs") != identity or bundle.get("inputsAfter") != identity):
        raise CoopError("compile-input-identity-mismatch")
    if (list(_compile_path(root, str(output / "empty-sourcepath"), local=True).iterdir()) or
            bundle.get("argv") != _compile_argv(javac, sources, jars, output)):
        raise CoopError("compile-argv-mismatch")
    receipt_path = _compile_path(root, str(output / "receipt/run.json"), local=True)
    log_path = _compile_path(root, str(output / "receipt/command.log"), local=True)
    if (_compile_hash(receipt_path) != bundle.get("receiptSha256") or
            _compile_hash(log_path) != bundle.get("logSha256")):
        raise CoopError("compile-receipt-hash-mismatch")
    report = json.loads(receipt_path.read_text(encoding="utf-8"))
    if (report.get("cwd") != str(root) or report.get("runId") != bundle.get("runId")
            or report.get("commandArgv") != bundle.get("argv")
            or report.get("executionPhase") != "compile" or report.get("status") != "passed"
            or any(type(report.get(k)) is not int or report[k] != 0
                   for k in ("exitCode", "verificationExitCode"))
            or report.get("compilerOutcome") != "clean"
            or runner.compiler_outcome(log_path.read_text(encoding="utf-8"), report) != "clean"
            or (bundle.get("rawExit"), bundle.get("verificationExit"), bundle.get("compilerOutcome")) != (0, 0, "clean")):
        raise CoopError("compile-outcome-not-clean")
    if _compile_inventory(root, output / "classes") != bundle.get("classInventory"):
        raise CoopError("compile-class-inventory-mismatch")
    return bundle


def cmd_check_compile(root, directory, args, cfg):
    bundle = validate_compile_bundle(root, args.bundle, args.bundle_sha256, args.contract)
    return emit({"accepted": True, "runId": bundle["runId"], "executionKind": "IMMUTABLE_COMPILE_REUSE",
                 "newCompileExecuted": False, "classCount": len(bundle["classInventory"])})


def _compile_test_argv(root, reuse):
    bundle = validate_compile_bundle(root, reuse["bundle"], reuse["sha256"], reuse["contract"])
    doc = json.loads(_compile_path(root, reuse["contract"]).read_text(encoding="utf-8"))
    output = _compile_path(root, reuse["testOutput"], local=True)
    # All mutable test output is disjoint from compiler input and output.
    compile_output = Path(bundle["output"])
    if output == root or output.is_relative_to(compile_output) or compile_output.is_relative_to(output):
        raise CoopError("compile-test-output-overlap")
    for group in bundle["inputs"].values():
        if any(Path(row["path"]).is_relative_to(output) for row in group):
            raise CoopError("compile-test-input-overlap")
    inventory = {row["path"] for row in bundle["classInventory"]}
    names = reuse["suites"] + reuse["origins"]
    if (not reuse["suites"] or not reuse["origins"] or
            any(not __import__("re").fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+", name)
                or name.replace(".", "/") + ".class" not in inventory for name in names)):
        raise CoopError("compile-test-class-not-owned")
    java = Path(doc["jdkHome"]) / "bin" / ("java.exe" if os.name == "nt" else "java")
    cp = [str(compile_output / "classes"), *[row["path"] for row in bundle["inputs"]["classpath"]]]
    log = (output / "origins.log").relative_to(root).as_posix()
    if any(c in log for c in (":", ",", "=", "%")):
        raise CoopError("compile-origin-log-path-invalid")
    argv = [str(java), "-Xlog:class+load=info:file=" + log, "-cp", os.pathsep.join(cp),
            "org.junit.platform.console.ConsoleLauncher", "execute", "--disable-banner",
            "--disable-ansi-colors", "--fail-if-no-tests", "--reports-dir", str(output / "junit")]
    argv += [arg for suite in reuse["suites"] for arg in ("--select-class", suite)]
    return bundle, argv, output


def _execute_compile_tests(root, reuse, expected_argv, timeout):
    import run_verified_command as runner
    import xml.etree.ElementTree as ET
    bundle, argv, output = _compile_test_argv(root, reuse)
    if argv != expected_argv:
        raise CoopError("compile-consumer-argv-mismatch")
    output.mkdir(parents=True, exist_ok=False)
    report = runner.run(argv, root, output / "receipt", suites=["JUnit Jupiter"],
                        xml_dir=output / "junit", timeout=timeout,
                        xml_names={"JUnit Jupiter": "TEST-junit-jupiter.xml"})
    evidence = {"executionKind": "IMMUTABLE_COMPILE_REUSE", "newCompileExecuted": False,
                "compileRunId": bundle["runId"], "bundleSha256": reuse["sha256"],
                "originalRawExit": bundle["rawExit"], "originalVerificationExit": bundle["verificationExit"],
                "compilerOutcome": bundle["compilerOutcome"], "testRunId": report["runId"],
                "testRawExit": report["exitCode"], "testVerificationExit": report["verificationExitCode"],
                "testReceipt": str(output / "receipt/run.json"), "tests": report["totals"],
                "testEvidenceValid": False}
    try:
        validate_compile_bundle(root, reuse["bundle"], reuse["sha256"], reuse["contract"])
    except (OSError, ValueError, KeyError) as exc:
        evidence["identityError"] = str(exc)
        return report, evidence
    if report["verificationExitCode"] != 0:
        return report, evidence
    try:
        xml = ET.parse(output / "junit/TEST-junit-jupiter.xml").getroot()
        runner.junit_counts(xml, "JUnit Jupiter", strict=True)
        cases = xml.findall("testcase")
        selected = {case.get("classname") for case in cases}
        if selected != set(reuse["suites"]) or report["totals"]["skipped"]:
            evidence["reason"] = "compile-selected-tests-not-executed"
            return report, evidence
        origins = (output / "origins.log").read_text(encoding="utf-8")
        expected_origin = (Path(bundle["output"]) / "classes").as_uri() + "/"
        observed = {}
        for line in origins.splitlines():
            match = __import__("re").search(r"\[class,load\] ([\w.$]+) source: (.+)$", line)
            if match and match[1] in reuse["suites"] + reuse["origins"]:
                observed.setdefault(match[1], []).append(match[2])
        # HotSpot prints file:/C:/ while pathlib emits file:///C:/; normalize the URI path.
        from urllib.parse import unquote, urlparse
        expected_path = unquote(urlparse(expected_origin).path).rstrip("/")
        valid = all(name in observed and all(unquote(urlparse(value).path).rstrip("/") == expected_path
                    for value in observed[name]) for name in reuse["suites"] + reuse["origins"])
        evidence.update(testEvidenceValid=valid, origins=observed,
                        originLogSha256=_compile_hash(output / "origins.log"),
                        reason=None if valid else "compile-class-origin-mismatch")
        return report, evidence
    except (OSError, ValueError, ET.ParseError) as exc:
        evidence["reason"] = "compile-test-evidence-invalid:" + type(exc).__name__
        return report, evidence



def _parse_command(args):
    if args.command_json:
        argv = json.loads(args.command_json)
        ck.require(isinstance(argv, list) and argv and
                   all(isinstance(x, str) and x for x in argv), "command-json-invalid")
        return argv
    if args.command:
        argv = [x for x in shlex.split(args.command, posix=False) if x]
        ck.require(bool(argv), "command-empty")
        return argv
    raise CoopError("command-required")


def _same_intent(a, b):
    """Only complete, typed verification contracts can cover one another."""
    fields = {"taskId": (str,), "profile": (str,), "targetMode": (str,),
              "targetIdentity": (str, type(None)), "scope": (list,),
              "verifyCommand": (list,), "requiredStages": (list,),
              "timeoutSeconds": (int, float)}
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    for key, types in fields.items():
        if key not in a or key not in b or type(a[key]) not in types \
                or type(a[key]) is not type(b[key]):
            return False
        if isinstance(a[key], list) and any(type(v) is not str for v in a[key] + b[key]):
            return False
    if a["taskId"] in ("", "unknown") or b["taskId"] in ("", "unknown"):
        return False
    return (a.get("compileProduce") == b.get("compileProduce")
            and a.get("compileReuse") == b.get("compileReuse")
            and a.get("inputSeal") == b.get("inputSeal")
            and sorted(a["scope"]) == sorted(b["scope"])
            and all(a[k] == b[k] for k in fields if k != "scope"))


def cmd_request(root, directory, args, cfg) -> int:
    agent = clean_name(args.agent, "agent")
    task_id = clean_name(args.task or "unknown", "task-id")
    profile = clean_name(args.profile or "default", "profile")
    scope = sorted({norm_rel(root, s) for s in args.scope or []})
    reuse = None
    if getattr(args, "compile_bundle", None):
        if args.command or args.command_json or not args.compile_sha256 or not args.compile_contract or not args.test_output:
            raise CoopError("compile-consumer-contract-required")
        reuse = {"bundle": norm_rel(root, args.compile_bundle), "sha256": args.compile_sha256,
                 "contract": norm_rel(root, args.compile_contract), "testOutput": norm_rel(root, args.test_output),
                 "suites": sorted(set(args.junit_suite)), "origins": sorted(set(args.origin_class))}
        bundle, argv_cmd, _ = _compile_test_argv(root, reuse)
        scope = sorted(set(scope + _compile_read_scope(root, bundle)
                           + [reuse["contract"], reuse["bundle"]]))
    else:
        if any(getattr(args, key, None) for key in ("compile_sha256", "compile_contract", "test_output", "junit_suite", "origin_class")):
            raise CoopError("compile-bundle-required")
        argv_cmd = _parse_command(args)
    mode = args.target_mode
    identity = args.target_identity or None
    intent = {"taskId": task_id, "profile": profile, "scope": scope,
              "targetMode": mode, "targetIdentity": identity,
              "verifyCommand": argv_cmd,
              "requiredStages": args.stage or ["verifyCommand"],
              "timeoutSeconds": args.timeout_seconds or cfg["build_timeout_seconds"]}
    if getattr(args, "compile_produce", None):
        intent["compileProduce"] = args.compile_produce
        intent["requiredStages"] = ["fresh-compile", "compile-identity-validation"]
    if reuse:
        intent["compileReuse"] = reuse
        intent["requiredStages"] = ["compile-reuse-validation", "focused-junit"]
    if getattr(args, "seal_inputs", False):
        # Compile consumers already expand scope with the complete existing
        # read-set, including contract/bundle/classes. Do not reimplement ABA.
        intent["inputSeal"] = _sealed_manifest(root, scope)
        intent["referenceScope"] = sorted({norm_rel(root, path)
            for path in getattr(args, "reference_scope", [])})
    elif getattr(args, "reference_scope", []):
        raise CoopError("input-seal-required")
    now = datetime.now(timezone.utc)
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        refresh_ticket_states(state, now, cfg)
        if mode == "latest":
            for ticket in state["tickets"].values():
                if (ticket.get("state") in TICKET_OPEN
                        and _same_intent(intent, ticket)):
                    covered = ticket.setdefault("coveredRequests", [])
                    ck.require(len(covered) < MAX_COVERED, "covered-cap")
                    covered.append({"requester": agent, "taskId": task_id,
                                    "requestedAtUtc": now.isoformat(),
                                    "verifyCommand": argv_cmd})
                    if "referenceScope" in intent:
                        ticket["referenceScope"] = sorted(set(ticket.get("referenceScope", []))
                                                          | set(intent["referenceScope"]))
                    ticket["updatedAtUtc"] = now.isoformat()
                    save_state(directory, state)
                    return emit({"schemaVersion": SCHEMA, "action": "request",
                                 "merged": True, "ticketId": ticket["ticketId"],
                                 "state": ticket["state"],
                                 "requestedAtUtc": ticket["requestedAtUtc"],
                                 "note": "exit 0 = ticket stored, not verified"})
        # Preserve terminal history before reclaiming only the slots needed.
        # Pending, inflight and unresolved ownership records remain indexed.
        closed = sorted(
            (t for t in state["tickets"].values()
             if t.get("state") in TICKET_CLOSED - {"BLOCKED_UNKNOWN_OWNER"}),
            key=lambda t: (t.get("updatedAtUtc") or "", t["ticketId"]))
        needed = max(0, len(state["tickets"]) - MAX_TICKETS + 1)
        ck.require(len(closed) >= needed, "ticket-cap")
        for old in closed[:needed]:
            old_id = clean_name(old["ticketId"], "ticket-id")
            (directory / "closed-tickets").mkdir(exist_ok=True)
            ck.write_json(directory / "closed-tickets" / (old_id + ".json"), old)
            state["tickets"].pop(old_id)
        ck.require(len(state["tickets"]) < MAX_TICKETS, "ticket-cap")
        ticket_id = "cv-" + uuid.uuid4().hex[:16]
        ticket = {
            "ticketId": ticket_id, "requester": agent, "agent": agent,
            **intent,
            "requestedAtUtc": now.isoformat(), "updatedAtUtc": now.isoformat(),
            "state": "DEFERRED", "deferReason": "new", "waitingOn": [],
            "coveredRequests": [], "receiptPath": None, "supersededBy": None,
        }
        state["tickets"][ticket_id] = ticket
        refresh_ticket_states(state, now, cfg)
        save_state(directory, state)
    return emit({"schemaVersion": SCHEMA, "action": "request", "merged": False,
                 "ticketId": ticket_id, "state": ticket["state"],
                 "deferReason": ticket.get("deferReason"),
                 "waitingOn": ticket.get("waitingOn"),
                 "note": "exit 0 = ticket stored, not verified; "
                         "read `state` for the verdict"})


def _supersede_stale_open(state, done_ticket, now):
    if done_ticket.get("state") != "VERIFIED_PASS":
        return
    for ticket in state["tickets"].values():
        if ticket["ticketId"] == done_ticket["ticketId"]:
            continue
        if ticket.get("state") in TICKET_OPEN and ticket.get("targetMode") == "latest" \
                and _same_intent(ticket, done_ticket):
            ticket["state"] = "SUPERSEDED"
            ticket["supersededBy"] = done_ticket["ticketId"]
            ticket["updatedAtUtc"] = now.isoformat()


def run_once(root, directory, args, cfg):
    """One verification pass. Returns (exit_code, payload)."""
    now = datetime.now(timezone.utc)
    lock_name = ".verify.lock"
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        # A manual run-once IS the executor for this pass: register a transient
        # runner marker so WAITING_FOR_RUNNER tickets are pickable here.
        if not runner_alive(state, now, cfg):
            state["runners"]["runonce-" + str(os.getpid())] = {
                "runnerId": "runonce-" + str(os.getpid()), "pid": os.getpid(),
                "heartbeatAtUtc": now.isoformat(), "manual": True}
        refresh_ticket_states(state, now, cfg)
        open_tickets = [t for t in state["tickets"].values()
                        if t.get("state") in TICKET_OPEN | TICKET_INFLIGHT]
        archived_ticket = (ticket_record(state, directory, args.ticket)
                           if args.ticket and args.ticket not in state["tickets"] else None)
        if not open_tickets and archived_ticket is None:
            save_state(directory, state)
            return EXIT_NO_TICKET, {"schemaVersion": SCHEMA, "action": "run-once",
                                    "state": "NO_PENDING_TICKET"}
        ticket = None
        if args.ticket:
            ticket = next((t for t in open_tickets
                           if t["ticketId"] == args.ticket), None)
            if ticket is None:
                closed = state["tickets"].get(args.ticket) or archived_ticket
                ck.require(closed is not None, "ticket-unknown")
                closed_exit = {"VERIFIED_PASS": EXIT_PASS, "FAILED": EXIT_FAILED,
                               "INVALIDATED": EXIT_INVALIDATED,
                               "ENVIRONMENT_ERROR": EXIT_ENV, "TIMEOUT": EXIT_ENV,
                               "BLOCKED_UNKNOWN_OWNER": EXIT_BLOCKED
                               }.get(closed.get("state"), EXIT_DEFERRED)
                save_state(directory, state)
                return closed_exit, {
                    "schemaVersion": SCHEMA, "action": "run-once",
                    "ticketId": closed["ticketId"], "state": closed.get("state"),
                    "alreadyClosed": True,
                    "receiptPath": closed.get("receiptPath"),
                    "note": "recorded verdict replayed; not a new verification"}
        else:
            eligible = [t for t in open_tickets
                        if t.get("deferReason") == "eligible-queued"]
            pool = eligible or sorted(
                (t for t in open_tickets if t["state"] in TICKET_OPEN),
                key=lambda t: t.get("requestedAtUtc", ""))
            ticket = pool[0] if pool else None
        if ticket is None or ticket.get("state") != "DEFERRED" \
                or ticket.get("deferReason") != "eligible-queued":
            save_state(directory, state)
            head = ticket or sorted(
                state["tickets"].values(),
                key=lambda t: t.get("requestedAtUtc", ""))[0]
            return EXIT_DEFERRED, {
                "schemaVersion": SCHEMA, "action": "run-once",
                "state": head.get("state"), "deferReason": head.get("deferReason"),
                "waitingOn": head.get("waitingOn"), "ticketId": head.get("ticketId")}
        # Decision + verify-lease acquisition in one atomic transition.
        handle = None
        try:
            handle = (directory / lock_name).open("xb")
        except FileExistsError:
            pid = _holder_pid(directory / lock_name)
            if isinstance(pid, int) and pid != os.getpid() and not ck.pid_alive(pid):
                try:
                    (directory / lock_name).unlink()
                    handle = (directory / lock_name).open("xb")
                except OSError:
                    handle = None
            if handle is None:
                ticket["state"] = "DEFERRED"
                ticket["deferReason"] = "verifier-busy"
                ticket["updatedAtUtc"] = now.isoformat()
                save_state(directory, state)
                return EXIT_DEFERRED, {
                    "schemaVersion": SCHEMA, "action": "run-once",
                    "state": "DEFERRED", "deferReason": "verifier-busy",
                    "ticketId": ticket["ticketId"]}
        handle.write(json.dumps({"pid": os.getpid(),
                                 "ticketId": ticket["ticketId"],
                                 "at": now.isoformat()}).encode("utf-8"))
        handle.flush()
        ticket["state"] = "VERIFYING"
        ticket["verifyStartedAtUtc"] = now.isoformat()
        ticket["interferingWriterBatches"] = []
        ticket["verifierPid"] = os.getpid()
        save_state(directory, state)
    try:
        return _execute_verify(root, directory, ticket, cfg)
    finally:
        try:
            handle.close()
        except OSError:
            pass
        try:
            (directory / lock_name).unlink()
        except OSError:
            pass


def _execute_verify(root, directory, ticket, cfg):
    before = scope_manifest(root, ticket.get("scope") or [])
    started = datetime.now(timezone.utc)
    argv = ticket.get("verifyCommand") or []
    exit_code, out_tail, err_tail, env_error = None, "", "", None
    compile_evidence, reuse_error, produced_bundle = None, None, None
    seal_error = ("sealed-input-revision-mismatch" if ticket.get("inputSeal")
                  and before != ticket["inputSeal"] else None)
    try:
        if seal_error:
            pass  # INVALIDATED below; no command executes on another revision.
        elif ticket.get("compileProduce"):
            produced = ticket["compileProduce"]
            report, produced_bundle = _produce_compile(root, argparse.Namespace(
                contract=produced["contract"], output=produced["output"],
                timeout_seconds=ticket.get("timeoutSeconds") or cfg["build_timeout_seconds"]))
            exit_code = report["exitCode"]
            if produced_bundle["argv"] != argv:
                reuse_error = "compile-producer-argv-mismatch"
            elif produced_bundle["inputs"] != produced_bundle["inputsAfter"]:
                reuse_error = "compile-producer-input-drift"
            elif not produced_bundle["accepted"]:
                env_error = "FOCUSED_TEST_EVIDENCE_FAILED"
        elif ticket.get("compileReuse"):
            report, compile_evidence = _execute_compile_tests(root, ticket["compileReuse"], argv,
                ticket.get("timeoutSeconds") or cfg["build_timeout_seconds"])
            exit_code = report["exitCode"]
            reuse_error = compile_evidence.get("identityError")
            if not compile_evidence["testEvidenceValid"]:
                env_error = "FOCUSED_TEST_EVIDENCE_FAILED"
        else:
            proc = subprocess.run(argv, cwd=str(root), capture_output=True,
                                  timeout=ticket.get("timeoutSeconds")
                                  or cfg["build_timeout_seconds"])
            exit_code = proc.returncode
            out_tail = proc.stdout.decode("utf-8", "replace")[-RECEIPT_LOG_TAIL:]
            err_tail = proc.stderr.decode("utf-8", "replace")[-RECEIPT_LOG_TAIL:]
    except (ValueError, KeyError) as exc:
        if not (ticket.get("compileReuse") or ticket.get("compileProduce")):
            raise
        reuse_error = str(exc)
    except subprocess.TimeoutExpired:
        exit_code, env_error = None, "TIMEOUT"
    except OSError as exc:
        exit_code, env_error = None, "ENVIRONMENT_ERROR:" + exc.__class__.__name__
    ended = datetime.now(timezone.utc)
    after = scope_manifest(root, ticket.get("scope") or [])
    now = ended
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        # Any writer whose batch began or touched scoped paths inside the verify
        # window invalidates the result — even if hashes match (A→B→A drift).
        start = ticket["verifyStartedAtUtc"]
        interfering = [
            w["editBatchId"] for w in state["writers"].values()
            if (w.get("begunAtUtc", "") > start
                or (w.get("lastSourceChangeAtUtc") or "") > start)
            and scope_overlaps(w.get("changedPaths") or [],
                               ticket.get("scope") or [])]
        interfering = sorted(set(interfering) | set(state["tickets"].get(ticket["ticketId"], {}).get("interferingWriterBatches", [])))
        drifted = before["manifestSha256"] != after["manifestSha256"]
        if interfering or drifted or reuse_error or seal_error:
            verdict, code = "INVALIDATED", EXIT_INVALIDATED
        elif env_error and env_error.startswith("TIMEOUT"):
            verdict, code = "TIMEOUT", EXIT_ENV
        elif env_error == "FOCUSED_TEST_EVIDENCE_FAILED":
            verdict, code = "FAILED", EXIT_FAILED
        elif env_error:
            verdict, code = "ENVIRONMENT_ERROR", EXIT_ENV
        elif exit_code == 0:
            verdict, code = "VERIFIED_PASS", EXIT_PASS
        else:
            verdict, code = "FAILED", EXIT_FAILED
        if produced_bundle is not None:
            produced_bundle["accepted"] = produced_bundle["accepted"] and verdict == "VERIFIED_PASS"
            produced_bundle["coordinationTicketId"] = ticket["ticketId"]
            produced_bundle["coordinationVerdict"] = verdict
            bundle_path = Path(produced_bundle["output"]) / "compile.json"
            ck.write_json(bundle_path, produced_bundle)
        receipt_rel = None
        receipt = {
            "schemaVersion": SCHEMA + ".receipt", "ticketId": ticket["ticketId"],
            "profile": ticket.get("profile"),
            "requiredStages": ticket.get("requiredStages"),
            "verifyCommand": argv, "cwd": str(root),
            "exitCode": exit_code, "verdict": verdict,
            "startedAtUtc": started.isoformat(), "endedAtUtc": ended.isoformat(),
            "durationMs": int((ended - started).total_seconds() * 1000),
            "inputManifestBefore": before, "inputManifestAfter": after,
            **({"sealedInputRevision": ticket["inputSeal"]["manifestSha256"],
                "referenceScope": ticket.get("referenceScope", []), "inputSealError": seal_error}
               if ticket.get("inputSeal") else {}),
            "interferingWriters": interfering,
            "stdoutTail": out_tail, "stderrTail": err_tail,
            **({"compileProduce": {"bundle": str(bundle_path), "sha256": _compile_hash(bundle_path),
                  "runId": produced_bundle["runId"], "accepted": produced_bundle["accepted"],
                  "compilerOutcome": produced_bundle["compilerOutcome"]}}
               if produced_bundle is not None else {}),
            **({"compileReuse": compile_evidence, "compileReuseError": reuse_error}
               if ticket.get("compileReuse") else {}),
        }
        receipt_rel = "receipts/" + ticket["ticketId"] + ".json"
        (directory / "receipts").mkdir(parents=True, exist_ok=True)
        ck.write_json(directory / receipt_rel.replace("/", os.sep), receipt)
        current = state["tickets"].get(ticket["ticketId"])
        if current is not None:
            current["state"] = verdict
            current["exitCode"] = exit_code
            current["receiptPath"] = receipt_rel
            current["updatedAtUtc"] = now.isoformat()
            current.pop("verifyStartedAtUtc", None)
            current.pop("verifierPid", None)
            _supersede_stale_open(state, current, now)
        refresh_ticket_states(state, now, cfg)
        save_state(directory, state)
    return code, {"schemaVersion": SCHEMA, "action": "run-once",
                  "ticketId": ticket["ticketId"], "state": verdict,
                  "exitCode": exit_code, "receiptPath": receipt_rel,
                  "interferingWriters": interfering, "inputDrift": drifted}


def cmd_run_once(root, directory, args, cfg) -> int:
    code, payload = run_once(root, directory, args, cfg)
    print(json.dumps(payload, ensure_ascii=True))
    return code


def cmd_watch(root, directory, args, cfg) -> int:
    runner_id = clean_name(args.runner_id or ("runner-" + str(os.getpid())), "runner-id")
    iterations = args.iterations
    poll = args.poll or cfg["cheap_state_poll_seconds"]
    ran = 0
    last = {"state": "IDLE"}
    try:
        while iterations is None or ran < iterations:
            now = datetime.now(timezone.utc)
            with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
                state = load_state(directory)
                state["runners"][runner_id] = {
                    "runnerId": runner_id, "pid": os.getpid(),
                    "heartbeatAtUtc": now.isoformat()}
                save_state(directory, state)
            code, last = run_once(root, directory, args, cfg)
            ran += 1
            if iterations is None:
                time.sleep(poll)
    except KeyboardInterrupt:
        pass
    finally:
        with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
            state = load_state(directory)
            state["runners"].pop(runner_id, None)
            save_state(directory, state)
    return emit({"schemaVersion": SCHEMA, "action": "watch",
                 "runnerId": runner_id, "iterations": ran,
                 "lastResult": last})


def cmd_recover(root, directory, args, cfg) -> int:
    now = datetime.now(timezone.utc)
    report = {"blockedUnknown": [], "releasedDead": [], "keptAlive": [],
              "verifyLockReclaimed": False}
    with exclusive_lock(directory, ".coop.lock", "coordination-locked"):
        state = load_state(directory)
        for writer in state["writers"].values():
            if writer.get("state") not in WRITER_OPEN | {"BLOCKED_UNKNOWN_OWNER"}:
                continue
            hb_age = age_seconds(writer.get("heartbeatAtUtc", ""), now)
            stale = hb_age is None or hb_age > cfg["stale_suspect_seconds"]
            if not stale:
                report["keptAlive"].append(writer["editBatchId"])
                continue
            pid = writer.get("ownerPid")
            dead = type(pid) is int and pid > 0 and pid != os.getpid() and verified_runner.pid_alive(pid) is False
            if not dead:
                report["keptAlive"].append(writer["editBatchId"])
                continue
            if args.release:
                writer["state"] = "RELEASED"
                writer["endedAtUtc"] = now.isoformat()
                writer["recoveryReason"] = "dead-owner-evidence"
                report["releasedDead"].append(writer["editBatchId"])
            elif writer.get("state") != "BLOCKED_UNKNOWN_OWNER":
                writer["state"] = "BLOCKED_UNKNOWN_OWNER"
                writer["recoveryReason"] = "stale-heartbeat-dead-owner"
                report["blockedUnknown"].append(writer["editBatchId"])
        # Initial absence is required; reclaiming a dead lock is not absence proof.
        if not os.path.lexists(directory / ".verify.lock"):
            for ticket in state["tickets"].values():
                pid = ticket.get("verifierPid")
                if ticket.get("state") == "VERIFYING" and type(pid) is int \
                        and pid > 0 and pid != os.getpid() and verified_runner.pid_alive(pid) is False:
                    ticket["state"] = "INVALIDATED"
        lock = directory / ".verify.lock"
        if lock.is_file():
            pid = _holder_pid(lock)
            if type(pid) is int and pid > 0 and pid != os.getpid() and verified_runner.pid_alive(pid) is False:
                try:
                    lock.unlink()
                    report["verifyLockReclaimed"] = True
                except OSError:
                    pass
        refresh_ticket_states(state, now, cfg)
        save_state(directory, state)
    report.update({"schemaVersion": SCHEMA, "action": "recover",
                   "releaseMode": bool(args.release)})
    return emit(report)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", default=".")
    p.add_argument("--store", default=DEFAULT_STORE,
                   help="ticket/receipt store (default data/agent-handoff/coop-verify)")
    p.add_argument("--config", help="JSON file overriding timing knobs")
    p.add_argument("--set", dest="overrides", action="append", default=[],
                   metavar="name=seconds", help="timing knob override (tests)")
    sub = p.add_subparsers(dest="action", required=True)

    s = sub.add_parser("compile-java", help="compile explicit Java17 inputs once into a fresh immutable bundle")
    s.add_argument("--contract", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--timeout-seconds", type=int, default=300)
    s.set_defaults(func=cmd_compile_java)

    s = sub.add_parser("check-compile", help="validate pinned compile bytes; never a fresh test verdict")
    s.add_argument("--bundle", required=True)
    s.add_argument("--bundle-sha256", required=True)
    s.add_argument("--contract", required=True)
    s.set_defaults(func=cmd_check_compile)

    s = sub.add_parser("status", help="world view + per-agent turnEnd block")
    s.add_argument("--agent")
    s.add_argument("--ticket")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("writer-begin", help="register an edit_batch before first write")
    s.add_argument("--agent", required=True)
    s.add_argument("--task")
    s.add_argument("--session")
    s.add_argument("--batch-id")
    s.add_argument("--lease-id")
    s.add_argument("--pid", type=int)
    s.add_argument("--path", action="append", default=[])
    s.set_defaults(func=cmd_writer_begin)

    s = sub.add_parser("writer-heartbeat", help="liveness only; never resets quiet")
    s.add_argument("--batch-id", required=True)
    s.add_argument("--token", help="생략 시 <store>/.coop-token-<batchId>를 읽는다")
    s.add_argument("--source-changed", action="store_true")
    s.set_defaults(func=cmd_writer_heartbeat)

    s = sub.add_parser("writer-checkpoint", help="close a logical batch; yields verify slot")
    s.add_argument("--batch-id", required=True)
    s.add_argument("--token", help="생략 시 <store>/.coop-token-<batchId>를 읽는다")
    s.add_argument("--path", action="append", default=[])
    s.set_defaults(func=cmd_writer_checkpoint)

    s = sub.add_parser("writer-end", help="release the batch (not a success verdict)")
    s.add_argument("--batch-id", required=True)
    s.add_argument("--token", help="생략 시 <store>/.coop-token-<batchId>를 읽는다")
    s.set_defaults(func=cmd_writer_end)

    s = sub.add_parser("request", help="store/merge a durable verify ticket")
    s.add_argument("--agent", required=True)
    s.add_argument("--task")
    s.add_argument("--profile")
    s.add_argument("--scope", action="append", default=[])
    s.add_argument("--seal-inputs", action="store_true",
                   help="pin exact execution input bytes at request time")
    s.add_argument("--reference-scope", action="append", default=[],
                   help="reference-only paths; never removed from execution scope")
    s.add_argument("--command")
    s.add_argument("--command-json")
    s.add_argument("--compile-bundle")
    s.add_argument("--compile-sha256")
    s.add_argument("--compile-contract")
    s.add_argument("--test-output")
    s.add_argument("--junit-suite", action="append", default=[])
    s.add_argument("--origin-class", action="append", default=[])
    s.add_argument("--stage", action="append", default=[])
    s.add_argument("--target-mode", choices=("latest", "exact"), default="latest")
    s.add_argument("--target-identity")
    s.add_argument("--timeout-seconds", type=int)
    s.set_defaults(func=cmd_request)

    s = sub.add_parser("impact", help="read-only affected-check plan for sealed tickets")
    s.add_argument("--ticket", action="append", required=True)
    s.add_argument("--path", action="append", required=True)
    s.set_defaults(func=cmd_impact)

    s = sub.add_parser("run-once", help="verify one eligible ticket; 0==VERIFIED_PASS")
    s.add_argument("--ticket")
    s.set_defaults(func=cmd_run_once)

    s = sub.add_parser("watch", help="single-runner ticket consumer loop")
    s.add_argument("--runner-id")
    s.add_argument("--iterations", type=int)
    s.add_argument("--poll", type=float)
    s.add_argument("--ticket")
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("recover", help="bounded reclaim of dead writers/verify locks")
    s.add_argument("--release", action="store_true",
                   help="release writers only when ownerPid is provably dead")
    s.set_defaults(func=cmd_recover)
    return p


def load_config(args) -> dict:
    cfg = dict(DEFAULTS)
    if args.config:
        data = json.loads(Path(args.config).read_text(encoding="utf-8"))
        ck.require(isinstance(data, dict), "config-invalid")
        cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    for item in args.overrides or []:
        key, _, value = item.partition("=")
        ck.require(key in DEFAULTS and value, "config-key-unknown:" + key)
        cfg[key] = float(value) if "." in value else int(value)
    return cfg


def main(argv=None) -> int:
    # UTF-8 console setup lives here, never at import: mutating pytest capture
    # streams crashes teardown (ValueError: I/O operation on closed file).
    _cp949_guard.ensure_utf8_streams()
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    ck.require(root.is_dir() and not str(root).startswith("\\\\"), "local-root-required")
    cfg = load_config(args)
    directory = store_dir(root, args.store)
    try:
        return args.func(root, directory, args, cfg)
    except CoopError as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(exc)}, ensure_ascii=True))
        return EXIT_BLOCKED if "locked" in str(exc) else 2
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(exc)}, ensure_ascii=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
