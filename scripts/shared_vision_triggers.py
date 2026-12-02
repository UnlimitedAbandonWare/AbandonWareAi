#!/usr/bin/env python3
"""Shared-vision T1-T7 conditional trigger handoffs.

Events are deliberately tiny allowlisted receipts: opaque IDs, controlled outcome
and reason codes, timestamps, and approved hashes only.  The evaluator never
copies raw goals, paths, argv, prompts, credentials, writer tokens, or log tails
into events.jsonl or per-agent inboxes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    import shared_vision_arbiter as arbiter
except ImportError:  # pragma: no cover - namespace-package import style
    from scripts import shared_vision_arbiter as arbiter  # type: ignore

SCHEMA = "awx.shared-vision.event.v1"
EVAL_SCHEMA = "awx.shared-vision.trigger-eval.v1"
TRIGGER_IDS = frozenset({"T1", "T2", "T3", "T4", "T5", "T6", "T7"})
TRIGGER_NAMES = {
    "T1": "T1_START_OVERLAP",
    "T2": "T2_VERIFIER_BUSY",
    "T3": "T3_DUPLICATE_MERGED",
    "T4": "T4_WRITER_RELEASED_PENDING",
    "T5": "T5_OWNER_DEAD_OR_ORPHAN",
    "T6": "T6_INPUT_INVALIDATED",
    "T7": "T7_INTEGRATION_READY",
}
OUTCOMES = frozenset({
    "DEFERRED", "MERGED", "APPLIED_PENDING_VERIFICATION",
    "BLOCKED_UNKNOWN_OWNER", "INVALIDATED", "FAILED", "INTEGRATION_READY",
})
REASON_CODES = frozenset({
    "foreign_writer_editing", "verifier_busy", "duplicate_request",
    "pending_ticket", "orphan_writer", "input_changed", "stage_failed",
    "integration_ready",
})
EVENT_KEYS = frozenset({
    "schemaVersion", "eventId", "occurredAtUtc", "triggerId", "goalId",
    "ticketId", "outcome", "reasonCode", "receiptSha256",
})
OPEN_TICKET_STATES = frozenset({"DEFERRED", "QUIESCING", "WAITING_FOR_RUNNER"})
FAILED_TICKET_STATES = frozenset({"FAILED", "ENVIRONMENT_ERROR", "TIMEOUT"})
ACTIVE_WRITER_STATES = frozenset({"EDITING", "CHECKPOINT"})
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class TriggerError(ValueError):
    def __init__(self, reason, code=6):
        super().__init__(reason)
        self.code = code


def utc_now():
    return datetime.now(timezone.utc)


def parse_time(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def iso_time(value=None):
    moment = parse_time(value) if value else None
    return (moment or utc_now()).astimezone(timezone.utc).isoformat()


def _list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _rows(value):
    if isinstance(value, dict):
        return [row for row in value.values() if isinstance(row, dict)]
    return [row for row in _list(value) if isinstance(row, dict)]


def _canon_paths(value):
    return sorted({path for path in (arbiter.canon_path(item) for item in _list(value)) if path})


def safe_opaque_id(value, fallback):
    text = str(value or "").strip()
    if text and len(text) <= 120 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", text) \
            and not arbiter.SECRET_RE.search(text):
        return text
    if text:
        return fallback + "-" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:20]
    return fallback + "-unknown"


def safe_agent_name(value):
    text = str(value or "").strip() or "unknown"
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}", text) and not arbiter.SECRET_RE.search(text):
        return text
    return "agent-" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:20]


def validate_event(event):
    if not isinstance(event, dict) or set(event) != EVENT_KEYS:
        return False
    if event.get("schemaVersion") != SCHEMA:
        return False
    if event.get("triggerId") not in TRIGGER_IDS:
        return False
    if event.get("outcome") not in OUTCOMES or event.get("reasonCode") not in REASON_CODES:
        return False
    if parse_time(event.get("occurredAtUtc")) is None:
        return False
    for key in ("eventId", "goalId", "ticketId", "outcome", "reasonCode"):
        value = event.get(key)
        if not isinstance(value, str) or not value or len(value) > 160 or arbiter.SECRET_RE.search(value):
            return False
    receipt = event.get("receiptSha256")
    if receipt is not None and (not isinstance(receipt, str) or not SHA256_RE.fullmatch(receipt)):
        return False
    return True


def make_event(trigger_id, goal_id, ticket_id, outcome, reason_code, receipt_sha256,
               occurred_at, inbox_agent):
    goal = safe_opaque_id(goal_id, "goal")
    ticket = safe_opaque_id(ticket_id, "ticket")
    agent = safe_agent_name(inbox_agent)
    basis = {
        "agent": agent, "triggerId": trigger_id, "goalId": goal, "ticketId": ticket,
        "outcome": outcome, "reasonCode": reason_code, "receiptSha256": receipt_sha256,
    }
    digest = hashlib.sha256(json.dumps(basis, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    event = {
        "schemaVersion": SCHEMA,
        "eventId": "sv-" + digest[:32],
        "occurredAtUtc": iso_time(occurred_at),
        "triggerId": trigger_id,
        "goalId": goal,
        "ticketId": ticket,
        "outcome": outcome,
        "reasonCode": reason_code,
        "receiptSha256": receipt_sha256.lower() if isinstance(receipt_sha256, str) else None,
    }
    if not validate_event(event):
        raise TriggerError("event-schema-or-redaction-invalid")
    return {"agent": agent, "event": event}


def _state_has_coop_shape(node):
    return isinstance(node, dict) and (
        isinstance(node.get("tickets"), (dict, list)) or isinstance(node.get("writers"), (dict, list))
    )


def coop_views(state):
    views, seen = [], set()

    def add(node, label):
        if _state_has_coop_shape(node) and id(node) not in seen:
            seen.add(id(node))
            views.append({"label": label, "state": node})

    add(state, "state")
    for key in ("coop", "coopVerify", "coop_verify", "coop-verify", "verification"):
        child = (state or {}).get(key) if isinstance(state, dict) else None
        add(child, key)
        if isinstance(child, dict):
            for nested_key in ("state", "snapshot", "coop", "coopVerify"):
                add(child.get(nested_key), key + "." + nested_key)
    for container_key in ("stores", "sources", "projections", "coordination"):
        container = (state or {}).get(container_key) if isinstance(state, dict) else None
        if isinstance(container, dict):
            for name, child in container.items():
                add(child, container_key + "." + str(name))
                if isinstance(child, dict):
                    for nested_key in ("state", "snapshot"):
                        add(child.get(nested_key), container_key + "." + str(name) + "." + nested_key)
    return views


def _ticket_id(ticket, fallback):
    return ticket.get("ticketId") or ticket.get("id") or fallback


def _ticket_agent(ticket):
    return ticket.get("agent") or ticket.get("requester") or ticket.get("worker") or "unknown"


def _writer_id(writer, fallback):
    return writer.get("editBatchId") or writer.get("id") or writer.get("batchId") or fallback


def _writer_agent(writer):
    return writer.get("agent") or writer.get("worker") or writer.get("requester") or "unknown"


def _writer_paths(writer):
    return _canon_paths(writer.get("changedPaths") or writer.get("paths") or writer.get("targetPaths"))


def _ticket_scope(ticket):
    return _canon_paths(ticket.get("scope") or ticket.get("paths") or ticket.get("targetPaths"))


def _overlaps(left, right):
    return any(arbiter.paths_overlap(a, b) for a in left or [] for b in right or [])


def _receipt_hash(store_dir, receipt_path):
    text = str(receipt_path or "").strip()
    if not text:
        return None
    if any(part.lower() in arbiter.SENSITIVE_PARTS or part.lower().startswith(".env")
           for part in Path(text.replace("\\", "/")).parts):
        return None
    path = Path(text)
    if not path.is_absolute():
        path = Path(store_dir) / text.replace("/", os.sep)
    try:
        if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _first_time(*values):
    for value in values:
        if parse_time(value) is not None:
            return value
    return None


def generate_trigger_events(state, store_dir, now=None):
    del now  # occurrence times come from durable state; missing times use emission time
    rows = []
    for view in coop_views(state or {}):
        view_state = view["state"]
        tickets = _rows(view_state.get("tickets"))
        writers = _rows(view_state.get("writers"))
        writer_by_id = {_writer_id(writer, "writer-" + str(index)): writer
                        for index, writer in enumerate(writers)}
        active_writers = [writer for writer in writers
                          if str(writer.get("state") or "").upper() in ACTIVE_WRITER_STATES]
        released_writers = [writer for writer in writers
                            if str(writer.get("state") or "").upper() == "RELEASED"]
        open_tickets = [ticket for ticket in tickets
                        if str(ticket.get("state") or "").upper() in OPEN_TICKET_STATES]

        for index, ticket in enumerate(tickets):
            ticket_id = _ticket_id(ticket, "ticket-" + str(index))
            ticket_state = str(ticket.get("state") or "").upper()
            defer_reason = str(ticket.get("deferReason") or ticket.get("defer_reason") or "").lower()
            goal_id = ticket.get("taskId") or ticket.get("goalId") or ticket.get("task") or ticket_id
            agent = _ticket_agent(ticket)
            scope = _ticket_scope(ticket)
            occurred = _first_time(ticket.get("updatedAtUtc"), ticket.get("requestedAtUtc"), ticket.get("verifyStartedAtUtc"))
            receipt = _receipt_hash(store_dir, ticket.get("receiptPath"))

            if ticket_state == "DEFERRED" and defer_reason in (
                    "writers-active", "writer-active", "foreign-writer-editing", "foreign_writer_editing"):
                waiting = [writer_by_id[item] for item in _list(ticket.get("waitingOn")) if item in writer_by_id]
                if not waiting:
                    waiting = [writer for writer in active_writers if not scope or _overlaps(_writer_paths(writer), scope)]
                foreign = [writer for writer in waiting if _writer_agent(writer) != agent]
                if foreign:
                    rows.append(make_event(
                        "T1", goal_id, ticket_id, "DEFERRED", "foreign_writer_editing",
                        None, occurred, agent))

            if ticket_state == "DEFERRED" and defer_reason in ("verifier-busy", "verifier_busy"):
                rows.append(make_event(
                    "T2", goal_id, ticket_id, "DEFERRED", "verifier_busy",
                    None, occurred, agent))

            covered = [row for row in _rows(ticket.get("coveredRequests"))]
            for covered_index, request in enumerate(covered):
                requester = request.get("requester") or request.get("agent") or agent
                request_task = request.get("taskId") or goal_id
                rows.append(make_event(
                    "T3", request_task, ticket_id, "MERGED", "duplicate_request",
                    None, _first_time(ticket.get("requestedAtUtc"), request.get("requestedAtUtc"), occurred),
                    requester))
                if covered_index >= 511:
                    break

            relevant_released = [writer for writer in released_writers
                                 if not scope or not _writer_paths(writer) or _overlaps(_writer_paths(writer), scope)]
            active_relevant = [writer for writer in active_writers
                               if not scope or not _writer_paths(writer) or _overlaps(_writer_paths(writer), scope)]
            writers_busy = defer_reason in (
                "writers-active", "writer-active", "foreign-writer-editing", "foreign_writer_editing")
            verifier_busy = defer_reason in ("verifier-busy", "verifier_busy")
            release_marked = bool(ticket.get("writersReleased") or ticket.get("writerReleased")
                                  or ticket.get("writersReleasedAtUtc") or ticket.get("writerReleasedAtUtc"))
            if (ticket_state in OPEN_TICKET_STATES and not writers_busy and not verifier_busy
                    and not active_relevant and (relevant_released or release_marked)):
                rows.append(make_event(
                    "T4", goal_id, ticket_id, "APPLIED_PENDING_VERIFICATION", "pending_ticket",
                    None, occurred, agent))

            if ticket_state == "INVALIDATED":
                rows.append(make_event(
                    "T6", goal_id, ticket_id, "INVALIDATED", "input_changed",
                    receipt, occurred, agent))

            if ticket_state in FAILED_TICKET_STATES:
                rows.append(make_event(
                    "T7", goal_id, ticket_id, "FAILED", "stage_failed",
                    receipt, occurred, agent))

            if ticket_state == "VERIFIED_PASS":
                rows.append(make_event(
                    "T7", goal_id, ticket_id, "INTEGRATION_READY", "integration_ready",
                    receipt, occurred, agent))

        for index, writer in enumerate(writers):
            writer_state = str(writer.get("state") or "").upper()
            batch_id = _writer_id(writer, "writer-" + str(index))
            probe_entry = {
                "pid": writer.get("ownerPid", writer.get("pid")),
                "pidStart": writer.get("pidStart"),
                "hostHash": writer.get("hostHash", writer.get("ownerHostHash")),
            }
            probe = arbiter.owner_probe(probe_entry)
            dead_or_orphan = writer_state == "BLOCKED_UNKNOWN_OWNER" or bool(probe.get("dead") or probe.get("reused"))
            if not dead_or_orphan or writer_state == "RELEASED":
                continue
            impacted = next((ticket for ticket in open_tickets if batch_id in set(_list(ticket.get("waitingOn")))), None)
            target_agent = _ticket_agent(impacted) if impacted else _writer_agent(writer)
            ticket_id = _ticket_id(impacted, batch_id) if impacted else batch_id
            goal_id = (impacted or writer).get("taskId") or writer.get("goalId") or ticket_id
            rows.append(make_event(
                "T5", goal_id, ticket_id, "BLOCKED_UNKNOWN_OWNER", "orphan_writer",
                None, _first_time(writer.get("updatedAtUtc"), writer.get("heartbeatAtUtc"), writer.get("begunAtUtc")),
                target_agent))

    unique = {}
    for row in rows:
        unique[(row["agent"], row["event"]["eventId"])] = row
    return [unique[key] for key in sorted(unique, key=lambda item: (item[0], item[1]))]


def read_jsonl(path):
    events, malformed = [], 0
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return [], 0
    except OSError:
        return [], 1
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if validate_event(event):
            events.append(event)
        else:
            malformed += 1
    return events, malformed


def _append_lines(path, events):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n")


def append_events(store_dir, rows):
    store_dir = Path(store_dir)
    events_path = store_dir / "events.jsonl"
    inbox_dir = store_dir / "inbox"
    emitted, duplicates, invalid = [], 0, 0
    with arbiter.state_mutex(store_dir, write=True):
        existing, malformed = read_jsonl(events_path)
        seen = {event["eventId"] for event in existing}
        global_append, inbox_appends = [], {}
        for row in rows:
            event = row["event"]
            if not validate_event(event):
                invalid += 1
                continue
            if event["eventId"] in seen:
                duplicates += 1
                continue
            seen.add(event["eventId"])
            emitted.append(row)
            global_append.append(event)
            inbox_appends.setdefault(row["agent"], []).append(event)
        if global_append:
            _append_lines(events_path, global_append)
        for agent, events in inbox_appends.items():
            _append_lines(inbox_dir / (safe_agent_name(agent) + ".jsonl"), events)
    return {
        "emitted": emitted, "emittedCount": len(emitted), "duplicatesSkipped": duplicates,
        "invalidSkipped": invalid, "preexistingMalformedLines": malformed,
    }


def evaluate(store):
    store_dir, _state_path = arbiter.resolve_store(store)
    snapshot = arbiter.load_snapshot(store)
    if Path(store_dir).resolve() == arbiter.DEFAULT_STORE.resolve() and not coop_views(snapshot):
        coop_path = arbiter.ROOT / "data" / "agent-handoff" / "coop-verify" / "state.json"
        if coop_path.is_file():
            try:
                coop_doc = json.loads(coop_path.read_text(encoding="utf-8-sig"))
                if isinstance(coop_doc, dict) and isinstance(snapshot, dict):
                    snapshot = dict(snapshot)
                    snapshot["coop"] = coop_doc
            except (OSError, ValueError):
                pass
    rows = generate_trigger_events(snapshot, store_dir)
    result = append_events(store_dir, rows)
    meta = arbiter.snapshot_meta(snapshot)
    return {
        "schemaVersion": EVAL_SCHEMA,
        "action": "evaluate",
        "status": "ok",
        "generatedAtUtc": iso_time(),
        "emittedCount": result["emittedCount"],
        "duplicatesSkipped": result["duplicatesSkipped"],
        "invalidSkipped": result["invalidSkipped"],
        "events": [row["event"] for row in result["emitted"]],
        "routes": [{"eventId": row["event"]["eventId"], "agent": row["agent"]}
                   for row in result["emitted"]],
        "triggerNames": TRIGGER_NAMES,
        "loadErrors": list(meta.get("loadErrors") or []),
        "redaction": "allowlisted ids/codes/hashes only; no raw goals, paths, argv, tokens, or logs",
    }


def history(store):
    store_dir, _state_path = arbiter.resolve_store(store)
    events, malformed = read_jsonl(Path(store_dir) / "events.jsonl")
    return {
        "schemaVersion": EVAL_SCHEMA,
        "action": "history",
        "status": "ok",
        "count": len(events),
        "events": events,
        "malformedLinesSkipped": malformed,
    }


def drain_inbox(store, agent):
    store_dir, _state_path = arbiter.resolve_store(store)
    safe_agent = safe_agent_name(agent)
    inbox = Path(store_dir) / "inbox" / (safe_agent + ".jsonl")
    with arbiter.state_mutex(store_dir, write=True):
        events, malformed = read_jsonl(inbox)
        if inbox.exists():
            tmp = inbox.with_name(inbox.name + ".tmp." + str(os.getpid()))
            tmp.write_text("", encoding="utf-8")
            os.replace(tmp, inbox)
    return {
        "schemaVersion": EVAL_SCHEMA,
        "action": "drain-inbox",
        "status": "ok",
        "agent": safe_agent,
        "count": len(events),
        "events": events,
        "malformedLinesSkipped": malformed,
    }


def build_parser():
    parser = argparse.ArgumentParser(prog="shared_vision_triggers.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)

    def common(p):
        p.add_argument("--store", default=str(arbiter.DEFAULT_STORE), help="shared-vision store dir or state.json")
        p.add_argument("--json", action="store_true", help="emit JSON (default)")

    evaluate_parser = sub.add_parser("evaluate")
    common(evaluate_parser)
    drain = sub.add_parser("drain-inbox")
    common(drain)
    drain.add_argument("--agent", required=True)
    history_parser = sub.add_parser("history")
    common(history_parser)
    return parser


def _stdio_replace_errors():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _print(payload):
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True))


def main(argv=None):
    _stdio_replace_errors()
    args = build_parser().parse_args(argv)
    try:
        if args.action == "evaluate":
            _print(evaluate(args.store))
            return 0
        if args.action == "drain-inbox":
            _print(drain_inbox(args.store, args.agent))
            return 0
        if args.action == "history":
            _print(history(args.store))
            return 0
        raise TriggerError("action-unknown")
    except (OSError, ValueError, KeyError, TypeError, TriggerError) as exc:
        _print({"schemaVersion": EVAL_SCHEMA, "status": "error",
                "reason": "trigger-io-or-args:" + exc.__class__.__name__})
        return getattr(exc, "code", 6)


if __name__ == "__main__":
    sys.exit(main())
