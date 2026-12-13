"""Six Desktop commander slots (Antigravity 3 + Codex 3) for the Shared Vision hub."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path, PureWindowsPath
from uuid import UUID

from central_exec_coordinator import DEFAULT_STORE as CENTRAL_STORE, CoordError, Store as CentralStore, read_status
from central_exec_coordinator import windows_last_boot_time
from orchestra_paste import render_continuation
from orchestra_signal import SignalError, load_signal, secret_free
from owned_file_lock import owned_file_lock
from shared_vision_hub import (
    DEFAULT_STORE, ROOT, HubError, Store, is_secret_path, parse_iso,
    paths_overlap, redacted_string, require_id, run_git, utc_now,
)

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch import commander_state as proto_db  # noqa: E402

SLOTS = dict(proto_db.COMMANDER_SLOTS)


def valid_slot_arg(raw: str) -> str:
    """Validate baseline or adaptive commander slot names (agy-01..12, codex-01..12)."""
    val = str(raw or "").strip()
    if not proto_db.is_valid_commander_slot(val):
        raise argparse.ArgumentTypeError(f"invalid commander slot: {raw}")
    return val


def valid_signal_slot_arg(raw: str) -> str:
    """Validate commander slot or system/sol sender for v2 signals."""
    val = str(raw or "").strip()
    if val in ("sol", "system") or proto_db.is_valid_commander_slot(val):
        return val
    raise argparse.ArgumentTypeError(f"invalid signal slot: {raw}")


def _slot_spec(slot: str) -> tuple[str, int, int]:
    return SLOTS.get(slot) or proto_db.default_slot_spec(slot)


def _effective_v1_slots(doc: dict, topology: dict | None = None) -> dict[str, tuple[str, int, int]]:
    eff = dict(SLOTS)
    topo = topology if isinstance(topology, dict) and topology.get("configured") else None
    if topo:
        for i in range(1, max(1, min(12, int(topo.get("agyTargetSessions") or 6))) + 1):
            s = f"agy-{i:02d}"
            eff.setdefault(s, _slot_spec(s))
        for i in range(1, max(1, min(12, int(topo.get("codexTargetSessions") or 3))) + 1):
            s = f"codex-{i:02d}"
            eff.setdefault(s, _slot_spec(s))
    for cand in list((doc.get("sessions") or {}).keys()) + [
        t.get("owner") for t in (doc.get("tasks") or {}).values() if isinstance(t, dict)
    ]:
        if proto_db.is_valid_commander_slot(str(cand or "")):
            eff.setdefault(str(cand), _slot_spec(str(cand)))
    ordered = sorted(eff, key=lambda s: (0 if s.startswith("agy-") else 1, int(s.split("-", 1)[1])))
    return {k: eff[k] for k in ordered}
SIGNALS = {
    "READY": "Available for work",
    "CLAIMED": "Task reserved by one commander",
    "WORKING": "In progress",
    "WAITING": "Waiting for a prerequisite or result",
    "REVIEW_REQUEST": "Independent review requested",
    "HANDOFF": "Transfer proposed",
    "ACK": "Receipt recorded by the addressed commander",
    "CONFLICT": "Task or scope already reserved",
    "RATE_LIMIT": "Provider reported a usage limit",
    "BLOCKED": "Work is held pending resolution",
    "STALE": "Commander liveness is unconfirmed",
    "COMPLETED": "Owner recorded a passing acceptance receipt",
    "RELEASED": "Owner relinquished the task after reconciling work",
}
OUTBOUND = ("REVIEW_REQUEST", "HANDOFF", "CONFLICT", "RATE_LIMIT", "BLOCKED")
REASONS = ("RATE_LIMIT", "AUTHENTICATION", "LOCAL_TIMEOUT", "DELIVERY_UNKNOWN",
           "DEPENDENCY", "SCOPE_CONFLICT", "OTHER")
SCHEMA = "awx.shared-vision.commanders.v1"
FRESH_FOR = timedelta(minutes=15)
WINDOWS_VIEWS = Path(r"D:\auto\abandonware-agent-coordination")
ORCHESTRA_STORE = ROOT / "data" / "agent-handoff" / "orchestra"
SENSITIVE = re.compile(
    r"(?i)\b(?:authorization|cookie|set-cookie|oauth(?:[_ -]?token)?|"
    r"(?:api|access|private|secret)[_ -]?key|(?:access|refresh|id)[_ -]?token|"
    r"password|passwd|client[_ -]?secret)\b[\s\"']*[:=]|\b(?:basic|bearer)\s+\S+|"
    r"https?://|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
)


def safe_text(value: str | None, field: str, limit: int = 400):
    if value is None:
        return None
    if not value.strip() or len(value) > limit or any(not c.isprintable() for c in value):
        raise HubError(f"invalid-{field}")
    try:
        secret_free(value, field)
    except SignalError as exc:
        raise HubError(f"unsafe-{field}") from exc
    if SENSITIVE.search(value) or redacted_string(value, limit) != value:
        raise HubError(f"unsafe-{field}")
    return value


def reference(value, field):
    return require_id(safe_text(value, field, 120), field)


def scope_path(raw, worktree):
    raw = safe_text(raw, "path", 240).replace("\\", "/")
    parts = raw.split("/")
    if (any(p in ("", ".", "..") or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
            for p in parts) or re.search(r'[:*?<>|\"]', raw)
            or any(p.casefold() in (".git", ".codex", "openssl", "opnessl") for p in parts)
            or is_secret_path(raw)):
        raise HubError("unsafe-path")
    current = worktree
    for part in parts:
        current /= part
        try:
            attrs = getattr(current.lstat(), "st_file_attributes", 0)
        except FileNotFoundError:
            continue
        if attrs & 0x400 or current.is_symlink():
            raise HubError("unsafe-path")
    return current.resolve().relative_to(worktree).as_posix().casefold()


def workspace(cwd):
    raw, _ = run_git(cwd, ["rev-parse", "--path-format=absolute", "--show-toplevel",
                           "--git-common-dir", "HEAD", "--abbrev-ref", "HEAD"])
    if not raw:
        raise HubError("workspace-unobserved")
    lines = raw.decode("utf-8", "strict").splitlines()
    if len(lines) != 4:
        raise HubError("workspace-unobserved")
    top, common, head, branch = lines
    expected, _ = run_git(ROOT, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if (Path(top).resolve() != ROOT or not expected
            or Path(common).resolve() != Path(expected.decode().strip()).resolve()
            or not re.fullmatch(r"[0-9a-f]{40,64}", head)):
        raise HubError("workspace-unverified")
    return {"cwd": safe_text(str(cwd), "cwd", 500), "worktree": safe_text(top, "worktree", 500),
            "branch": safe_text(branch, "branch", 200), "head": head}


def identity(slot, supplied, fixture):
    native = os.environ.get("CODEX_THREAD_ID") if slot.startswith("codex-") else None
    if supplied and slot.startswith("codex-") and not fixture:
        raise HubError("codex-thread-environment-required")
    try:
        canonical = UUID(supplied or native or "").hex
    except ValueError as exc:
        raise HubError("commander-instance-unobserved") from exc
    origin = "fixture" if fixture else "codex-thread-environment-reported" if native else "agy-manual"
    return hashlib.sha256(canonical.encode("ascii")).hexdigest(), origin


def atomic_write(path: Path, body: str):
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                                         suffix=".tmp", delete=False) as handle:
            staged = Path(handle.name)
            handle.write(body.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "nt":
            import ctypes
            move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
            move.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
            if not move(str(staged), str(path), 0x1 | 0x8):  # REPLACE_EXISTING | WRITE_THROUGH
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def load(store):
    try:
        doc = json.loads(store.state_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": SCHEMA, "revision": 0, "sessions": {}, "tasks": {}, "signals": []}
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA
            or not isinstance(doc.get("revision"), int)
            or not isinstance(doc.get("sessions"), dict) or not isinstance(doc.get("tasks"), dict)
            or not isinstance(doc.get("signals"), list)):
        raise HubError("commander-state-invalid")
    return doc


def fresh(timestamp, now, boot):
    seen = parse_iso(timestamp)
    return (seen is not None and seen.tzinfo is not None and timedelta(0) <= now - seen <= FRESH_FOR
            and (boot is None or seen >= boot - timedelta(seconds=2)))


def snapshot(doc, now, boot, *, topology=None):
    slots = {}
    for slot, (label, sol, devin) in _effective_v1_slots(doc, topology=topology).items():
        row = doc["sessions"].get(slot, {})
        live = fresh(row.get("updatedAtUtc"), now, boot)
        counts = {k: v for k, v in row.get("counts", {}).items()
                  if live and fresh(v["atUtc"], now, boot)}
        slots[slot] = {**row, "commander": label, "defaultSol62": sol, "defaultDevin": devin,
                       "status": row["status"] if live else "STALE" if row else "UNREGISTERED",
                       "counts": {k: counts.get(k) for k in ("sol62", "devin")}}
    tasks = {key: {**task, "observedState": "STALE" if task["state"] not in ("COMPLETED", "RELEASED")
                   and slots[task["owner"]]["status"] == "STALE" else task["state"]}
             for key, task in doc["tasks"].items()}
    for key, row in slots.items():
        row["tasks"] = [task_id for task_id, task in tasks.items() if task["owner"] == key
                        and task["state"] not in ("COMPLETED", "RELEASED")]
    return {**doc, "asOfUtc": now.isoformat(), "sessions": slots, "tasks": tasks}


def publish_views(folder, view, proto_status=None):
    if folder.parent != WINDOWS_VIEWS.parent or not folder.parent.is_dir():
        raise HubError("views-parent-unavailable")
    for location in (folder.parent, folder, folder / "SESSION_STATUS"):
        try:
            attrs = getattr(location.lstat(), "st_file_attributes", 0)
        except FileNotFoundError:
            continue
        if location.is_symlink() or attrs & 0x400:
            raise HubError("views-reparse-path")
    (folder / "SESSION_STATUS").mkdir(parents=True, exist_ok=True)
    with owned_file_lock(folder / ".publish.lock", timeout=5.0):
        existing_rev = proto_db.read_view_revision(folder / "AGENT_COORDINATION.txt")
        view_rev = max(int(view.get("revision") or 0), int((proto_status or {}).get("revision") or 0))
        if existing_rev > view_rev:
            return "skipped-stale-revision"
        eff_slots = dict(SLOTS)
        if isinstance(proto_status, dict) and isinstance(proto_status.get("commanders"), dict):
            for key, crow in proto_status["commanders"].items():
                if proto_db.is_valid_commander_slot(key):
                    eff_slots[key] = (
                        crow.get("commander") or key,
                        int(crow.get("defaultSol62") or 1),
                        int(crow.get("candidateLimit") or proto_db.COMMANDER_CANDIDATE_CAP),
                    )
            eff_slots = {
                k: eff_slots[k]
                for k in sorted(eff_slots, key=lambda s: (0 if s.startswith("agy-") else 1, int(s.split("-", 1)[1])))
            }
        header = f"Shared Vision | revision {view_rev} | {view['asOfUtc']}\n"
        coordination = ["Default SOL 6.2 / Devin candidate allocation (candidate ceiling only; live runs follow admission)"]
        total_sol = sum(sol for _, sol, _ in eff_slots.values())
        total_devin = sum(devin for _, _, devin in eff_slots.values())
        coordination += [f"{key} | {label} | {sol} / {devin}" for key, (label, sol, devin) in eff_slots.items()]
        coordination += [f"Total | {total_sol} / {total_devin}", "", "Signals (v1 legacy + v2 canonical 13-signal protocol)"]
        coordination += [f"{key} | {meaning}" for key, meaning in SIGNALS.items()]
        coordination += ["Canonical13 | " + ", ".join(proto_db.CANONICAL_13_SIGNALS)]
        coordination += ["", "Use Shared Vision commander commands or protocol.sqlite3. Views are derived human snapshots only."]
        dump = lambda obj: json.dumps(obj, ensure_ascii=False, indent=2)
        entries = {"AGENT_COORDINATION.txt": "\n".join(coordination),
                   "AGENT_STATUS.txt": dump(view["sessions"]), "TASK_OWNERSHIP.txt": dump(view["tasks"]),
                   "SIGNAL.txt": dump(view["signals"]),
                   "HANDOFF.txt": dump([row for row in view["signals"] if row["kind"] in {"HANDOFF", "ACK"}])}
        entries.update({f"SESSION_STATUS/{key}.txt": dump(row) for key, row in view["sessions"].items()})
        for name, body in entries.items():
            atomic_write(folder / name, header + body + "\n")
        if proto_status is not None:
            patched_proto = {**proto_status, "revision": view_rev}
            atomic_write(folder / "ORCHESTRATION_OVERVIEW.md", proto_db.render_overview_markdown(patched_proto))
    return "published"


def event(doc, now, kind, sender, task=None, target=None, **details):
    row = {"id": f"s{len(doc['signals']) + 1:08}", "kind": kind, "from": sender,
           "task": task, "to": target, "atUtc": now.isoformat(), **details}
    doc["signals"].append(row)
    return row["id"]


def find_event(doc, signal):
    return next((row for row in doc["signals"] if row["id"] == signal), None)


def pulse(doc, args, now, boot, fingerprint, origin):
    sessions = doc["sessions"]
    old = sessions.get(args.slot, {})
    if any(row["instance"] == fingerprint for key, row in sessions.items() if key != args.slot):
        raise HubError("instance-already-bound", 3)
    was_stale = bool(old) and not fresh(old["updatedAtUtc"], now, boot)
    rotating = bool(old) and old["instance"] != fingerprint
    if rotating and (not was_stale or args.previous != old["instance"] or not args.reconciled):
        raise HubError("slot-already-bound", 3)
    if args.previous and not rotating:
        raise HubError("recovery-instance-mismatch", 3)
    task = owned_task(doc, args.task, args.slot) if args.task else None
    if args.state in ("WORKING", "WAITING") and task is None:
        raise HubError("owned-task-required", 3)
    if was_stale:
        for item in doc["tasks"].values():
            if item["owner"] == args.slot and item["state"] not in ("COMPLETED", "RELEASED"):
                item.update(state="WAITING", waitingFor="Reconcile source and available run receipts")
                item["ownershipRevision"] += 1
                if rotating:
                    item["reconciled"] = reference(args.reconciled, "reconciled")
    default_state = "WAITING" if was_stale else old.get("status", "READY")
    row = {**old, **workspace(Path.cwd()), "instance": fingerprint, "origin": origin,
           "generation": old.get("generation", 0) + (1 if was_stale or not old else 0),
           "updatedAtUtc": now.isoformat(), "status": args.state or default_state,
           "canHandoff": args.can_handoff if args.can_handoff is not None else old.get("canHandoff", False),
           "counts": {k: v for k, v in old.get("counts", {}).items() if not rotating and fresh(v["atUtc"], now, boot)}}
    if args.clear_incident:
        row.pop("incident", None)
    if getattr(args, "role_focus", None):
        row["roleFocus"] = safe_text(args.role_focus, "role-focus", 120)
    for name, count in (("sol62", args.sol62), ("devin", args.devin)):
        if count is not None:
            if count < 0 or not args.count_ref:
                raise HubError("count-evidence-required")
            row["counts"][name] = {"value": count, "ref": reference(args.count_ref, "count-ref"),
                                   "atUtc": now.isoformat(), "provenance": "commander-reported"}
    if task and args.state in ("WORKING", "WAITING"):
        previous = task["state"]
        task.update(state=args.state, waitingFor=safe_text(args.waiting_for, "waiting-for"))
        if previous != args.state:
            event(doc, now, args.state, args.slot, args.task)
    if rotating:
        row["reconciled"] = reference(args.reconciled, "reconciled")
    if row["status"] == "READY" and (not old or was_stale or old.get("status") != "READY"):
        event(doc, now, "READY", args.slot)
    sessions[args.slot] = row
    return {"instance": fingerprint, "slot": args.slot}


def owned_task(doc, task_id, slot):
    task = doc["tasks"].get(task_id)
    if not task or task["owner"] != slot or task["state"] in ("COMPLETED", "RELEASED"):
        raise HubError("owned-task-required", 3)
    return task


def lease_check(paths):
    command = []
    for path in paths:
        command += ["--reserve-path", path]
    proc = subprocess.run([os.sys.executable, "-B", str(ROOT / "scripts/agent_scope_lease.py"),
                           "check", "--no-cache", *command], cwd=ROOT, capture_output=True, timeout=20)
    if proc.returncode not in (0, 7):
        raise HubError("source-lease-unobserved")
    if proc.returncode != 0:
        return False
    try:
        central = read_status(CentralStore(CENTRAL_STORE), read_only=True)
    except CoordError as exc:
        raise HubError("central-claims-unobserved") from exc
    return not any(paths_overlap(path, other) for claim in central["claims"]
                   for other in claim["paths"] for path in paths)


def claim(doc, args, now, actor, *, proto_usage=None):
    task_id = reference(args.task, "task")
    paths = sorted({scope_path(p, Path(actor["worktree"]).resolve()) for p in args.path})
    mode = "read" if args.read_only else "write"
    if mode == "write" and not paths:
        raise HubError("write-scope-required")
    existing = doc["tasks"].get(task_id)
    conflicts = [key for key, task in doc["tasks"].items()
                 if task["state"] not in ("COMPLETED", "RELEASED") and task["mode"] == mode == "write"
                 and any(paths_overlap(p, q) for p in paths for q in task["paths"])]
    if existing or conflicts or (mode == "write" and not lease_check(paths)):
        reason = "TASK_EXISTS" if existing else "SHARED_SCOPE" if conflicts else "SOURCE_LEASE"
        owner = (existing or doc["tasks"].get(next(iter(conflicts), "")) or {}).get("owner")
        signal = event(doc, now, "CONFLICT", args.slot, task_id, owner, reason=reason, conflicts=conflicts)
        return {"reason": reason, "signal": signal}, 3
    v1_slot_open = sum(1 for item in doc["tasks"].values()
                       if item["owner"] == args.slot and item["state"] not in ("COMPLETED", "RELEASED"))
    v1_total_open = sum(1 for item in doc["tasks"].values() if item["state"] not in ("COMPLETED", "RELEASED"))
    sq_per = (proto_usage or {}).get("perRoot") or {}
    slot_open = max(v1_slot_open, int(sq_per.get(args.slot) or 0))
    total_open = max(v1_total_open, int((proto_usage or {}).get("totalOpen") or 0))
    global_cap = max(proto_db.GLOBAL_CANDIDATE_CAP, int((proto_usage or {}).get("globalLimit") or proto_db.GLOBAL_CANDIDATE_CAP))
    if slot_open >= _slot_spec(args.slot)[2] or total_open >= global_cap:
        signal = event(doc, now, "CONFLICT", args.slot, task_id, args.slot, reason="CANDIDATE_LIMIT_EXCEEDED")
        return {"reason": "CANDIDATE_LIMIT_EXCEEDED", "signal": signal}, 3
    doc["tasks"][task_id] = {"owner": args.slot, "mode": mode, "paths": paths,
                             "state": "CLAIMED", "ownershipRevision": 1, "feature": safe_text(args.feature, "feature"),
                             "goal": safe_text(args.goal, "goal"), "claimedAtUtc": now.isoformat(),
                             "source": workspace(Path.cwd()), "waitingFor": None,
                             "acceptanceCommandSha256": command_digest(args.accept_command),
                             "prerequisites": [reference(x, "prerequisite") for x in args.depends_on]}
    if actor["status"] == "READY":
        actor["status"] = "CLAIMED"
    return {"signal": event(doc, now, "CLAIMED", args.slot, task_id)}, 0


def handoff_details(doc, args, actor):
    task = owned_task(doc, args.task, args.slot)
    if not actor["canHandoff"] or not args.to or args.to == args.slot:
        raise HubError("handoff-unavailable", 3)
    orchestra = args.orchestra
    if orchestra:
        if not re.fullmatch(r"[0-9a-f]{12}", orchestra):
            raise HubError("orchestra-id-invalid")
        store = (ROOT / args.orchestra_store).resolve() if args.orchestra_store else ORCHESTRA_STORE
        if not store.is_relative_to(ORCHESTRA_STORE.resolve()):
            raise HubError("unsafe-orchestra-store")
        signal, _ = load_signal(store, orchestra)
        parent = load_signal(store, signal["parentId"])[0] if signal.get("parentId") else None
        target_family = args.to.split("-", 1)[0]
        sender_family = args.slot.split("-", 1)[0]
        render_continuation(target_family, signal, parent)
        scopes = task["paths"]
        signal_paths = [scope_path(raw, ROOT) for raw in signal["files"]]
        if (signal.get("fromTask") != args.task or signal.get("from") != sender_family
                or any(not any(path == scope or path.startswith(scope + "/") for scope in scopes) for path in signal_paths)):
            raise HubError("orchestra-handoff-mismatch", 3)
    elif args.slot.split("-", 1)[0] != args.to.split("-", 1)[0]:
        raise HubError("orchestra-continuation-required", 3)
    if not args.confirmed or not args.next_check or not args.evidence:
        raise HubError("handoff-checkpoint-required")
    changed = [scope_path(p, Path(actor["worktree"]).resolve()) for p in args.changed]
    return {"orchestra": orchestra, "ownerInstance": actor["instance"],
            "orchestraStore": store.relative_to(ROOT).as_posix() if orchestra else None,
            "ownershipRevision": task["ownershipRevision"],
            "checkpoint": {"goal": task["goal"], "scope": task["paths"],
                           "changed": changed,
                           "postimages": postimages(changed, task["paths"]),
                           "confirmed": safe_text(args.confirmed, "confirmed"),
                           "evidence": reference(args.evidence, "evidence"),
                           "open": safe_text(args.open_item, "open-item"),
                           "next": safe_text(args.next_check, "next-check"),
                           "source": workspace(Path.cwd())}}


def send(doc, args, now, actor):
    task_id = reference(args.task, "task") if args.task else None
    kind = args.kind
    details = {"note": safe_text(args.note, "note"), "reason": args.reason,
               "ref": reference(args.ref, "ref") if args.ref else None}
    if kind == "HANDOFF":
        details.update(handoff_details(doc, args, actor))
    if kind == "REVIEW_REQUEST" and (not args.to or args.to == args.slot or task_id not in doc["tasks"]):
        raise HubError("review-target-and-task-required")
    if kind == "RATE_LIMIT" and (not args.provider or not args.ref or args.reason not in (None, "RATE_LIMIT")):
        raise HubError("rate-limit-evidence-required")
    if kind in {"BLOCKED", "RATE_LIMIT"}:
        if kind == "BLOCKED" and not args.reason:
            raise HubError("failure-kind-required")
        details["reason"] = args.reason or kind
        details["provider"] = args.provider
        actor.update(status=kind, incident={**details, "atUtc": now.isoformat()})
        if task_id:
            task = owned_task(doc, task_id, args.slot)
            task.update(state="WAITING", waitingFor=details["reason"])
    return {"signal": event(doc, now, kind, args.slot, task_id, args.to, **details)}, 0


def acknowledge(doc, args, now, actor):
    target = find_event(doc, args.signal)
    if not target or target["to"] != args.slot or target["kind"] not in OUTBOUND or target["task"] != args.task:
        raise HubError("ack-target-mismatch", 3)
    receipt = reference(args.receipt, "receipt")
    previous = next((r for r in doc["signals"] if r.get("replyTo") == args.signal and r["kind"] == "ACK"), None)
    if previous:
        if (previous["receiverInstance"], previous["receiverGeneration"], previous["receipt"]) != (
                actor["instance"], actor["generation"], receipt):
            raise HubError("ack-already-recorded", 3)
        return {"signal": previous["id"], "unchanged": True}, 0
    signal = event(doc, now, "ACK", args.slot, args.task, target["from"], replyTo=args.signal,
                   receiverInstance=actor["instance"], receiverGeneration=actor["generation"], receipt=receipt)
    return {"signal": signal}, 0


def transfer(doc, args, now, boot, actor):
    task = owned_task(doc, args.task, args.slot)
    handoff = find_event(doc, args.signal)
    ack = find_event(doc, args.ack)
    if (not handoff or handoff["kind"] != "HANDOFF" or handoff["task"] != args.task
            or handoff["from"] != args.slot or handoff["ownerInstance"] != actor["instance"]
            or handoff["ownershipRevision"] != task["ownershipRevision"] or not actor["canHandoff"]
            or not ack or ack["kind"] != "ACK" or ack["replyTo"] != args.signal):
        raise HubError("handoff-ack-mismatch", 3)
    recipient = doc["sessions"].get(handoff["to"], {})
    if (recipient.get("instance") != ack["receiverInstance"]
            or recipient.get("generation") != ack["receiverGeneration"]
            or not fresh(recipient.get("updatedAtUtc"), now, boot)):
        raise HubError("handoff-recipient-unconfirmed", 3)
    check = handoff["checkpoint"]
    if check["source"]["head"] != actor["head"] or recipient["head"] != actor["head"]:
        raise HubError("handoff-source-changed", 3)
    if postimages(check["changed"], task["paths"]) != check["postimages"]:
        raise HubError("handoff-source-changed", 3)
    if task["mode"] == "write" and not lease_check(task["paths"]):
        raise HubError("source-lease-still-held", 3)
    if handoff["to"] != args.slot:
        recv_open = sum(1 for item in doc["tasks"].values()
                        if item["owner"] == handoff["to"] and item["state"] not in ("COMPLETED", "RELEASED"))
        if recv_open >= _slot_spec(handoff["to"])[2]:
            raise HubError("handoff-recipient-candidate-cap", 3)
    task.update(owner=handoff["to"], state="WAITING", handoff=args.signal, handoffAck=args.ack,
                ownershipRevision=task["ownershipRevision"] + 1,
                waitingFor="Receiver to reconcile checkpoint and acquire source lease before editing")
    return {"signal": event(doc, now, "CLAIMED", handoff["to"], args.task, replyTo=args.signal)}, 0


def postimages(paths, scopes):
    if not isinstance(paths, (tuple, list)) or len(paths) > 100:
        raise HubError("postimage-paths-invalid")
    result = {}
    for raw in paths:
        path = scope_path(raw, ROOT)
        if not any(path == scope or path.startswith(scope + "/") for scope in scopes):
            raise HubError("postimage-outside-scope")
        try:
            with (ROOT / path).open("rb") as file:
                result[path] = hashlib.file_digest(file, "sha256").hexdigest()
        except FileNotFoundError:
            result[path] = None
    return result


def receipt_path(store, receipt):
    return store.dir / scope_path(f"receipts/{reference(receipt, 'receipt')}.json", store.dir)


def command_digest(arguments):
    if not arguments:
        return None
    command = [safe_text(arg, "check-argument", 500) for arg in arguments]
    return hashlib.sha256(json.dumps(command).encode("utf-8")).hexdigest()


def acceptance(store, args, actor, task):
    path = receipt_path(store, args.receipt)
    try:
        with path.open("rb") as handle:
            raw = handle.read(64 * 1024 + 1)
    except FileNotFoundError as exc:
        raise HubError("acceptance-receipt-missing", 3) from exc
    if len(raw) > 64 * 1024:
        raise HubError("acceptance-receipt-too-large")
    record = json.loads(raw)
    if (not isinstance(record, dict) or record.get("schema") != SCHEMA + ".acceptance"
            or record.get("task") != args.task or record.get("ownershipRevision") != task["ownershipRevision"]
            or record.get("worktree") != actor["worktree"] or record.get("ownerInstance") != actor["instance"]
            or record.get("head") != actor["head"] or record.get("scope") != task["paths"]
            or type(record.get("exitCode")) is not int or record["exitCode"] != 0
            or record.get("commandSha256") != task.get("acceptanceCommandSha256")
            or any(not re.fullmatch(r"[0-9a-f]{64}", str(record.get(key)))
                   for key in ("commandSha256", "stdoutSha256", "stderrSha256"))
            or not isinstance(record.get("postimages"), dict)
            or task["mode"] == "write" and not record["postimages"]
            or postimages(list(record["postimages"]), task["paths"]) != record["postimages"]):
        raise HubError("acceptance-receipt-mismatch", 3)
    return {"result": "PASS", "receipt": args.receipt, "receiptSha256": hashlib.sha256(raw).hexdigest(),
            "head": actor["head"], "provenance": "local-command-receipt"}


def verify_subject(store, args):
    doc = load(store)
    now = utc_now()
    actor = bound_actor(doc, args, now, windows_last_boot_time(now))
    task = owned_task(doc, args.task, args.slot)
    workspace_now = workspace(Path.cwd())
    if task["mode"] == "write" and not args.postimage:
        raise HubError("verification-postimages-required")
    return {"schema": SCHEMA + ".acceptance", "task": args.task,
            "ownershipRevision": task["ownershipRevision"], "scope": task["paths"],
            "ownerInstance": actor["instance"], "worktree": workspace_now["worktree"], "head": workspace_now["head"],
            "postimages": postimages(args.postimage, task["paths"]),
            "commandSha256": task.get("acceptanceCommandSha256")}


def verify_command(store, args):
    command = args.run
    if not command or not 1 <= args.timeout <= 600:
        raise HubError("verification-command-or-timeout-invalid")
    path = receipt_path(store, args.receipt)
    with store.mutex(read_only=True):
        before = verify_subject(store, args)
        if before["commandSha256"] != command_digest(command):
            raise HubError("verification-command-not-registered", 3)
        if path.exists():
            raise HubError("verification-receipt-already-exists", 3)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                              timeout=args.timeout, shell=False)
        out.seek(0)
        err.seek(0)
        outputs = {"stdoutSha256": hashlib.file_digest(out, "sha256").hexdigest(),
                   "stderrSha256": hashlib.file_digest(err, "sha256").hexdigest()}
    with store.mutex():
        if before != verify_subject(store, args) or path.exists():
            raise HubError("verification-inputs-changed", 3)
        path.parent.mkdir(exist_ok=True)
        record = {**before, **outputs, "exitCode": proc.returncode, "finishedAtUtc": utc_now().isoformat()}
        atomic_write(path, json.dumps(record, indent=2) + "\n")
    return {"receipt": args.receipt, "exitCode": proc.returncode}, 0 if proc.returncode == 0 else 3


def bound_actor(doc, args, now, boot):
    fingerprint, _ = identity(args.slot, args.instance, bool(args.store))
    actor = doc["sessions"].get(args.slot, {})
    if actor.get("instance") != fingerprint or not fresh(actor.get("updatedAtUtc"), now, boot):
        raise HubError("commander-pulse-required", 3)
    return actor


def mutate(store, doc, args, now, boot):
    if args.action == "pulse":
        fingerprint, origin = identity(args.slot, args.instance, bool(args.store))
        return pulse(doc, args, now, boot, fingerprint, origin), 0
    actor = bound_actor(doc, args, now, boot)
    actor.update(workspace(Path.cwd()), updatedAtUtc=now.isoformat())
    if args.action == "claim":
        proto_usage = proto_db.get_symmetric_protocol_status(store.dir).get("candidates")
        return claim(doc, args, now, actor, proto_usage=proto_usage)
    if args.action == "send":
        return send(doc, args, now, actor)
    if args.action == "ack":
        return acknowledge(doc, args, now, actor)
    if args.action == "transfer":
        return transfer(doc, args, now, boot, actor)
    task = owned_task(doc, args.task, args.slot)
    if args.action == "plan-check":
        if task["acceptanceCommandSha256"] or not args.accept_command:
            raise HubError("acceptance-command-already-set-or-empty", 3)
        task["acceptanceCommandSha256"] = command_digest(args.accept_command)
        return {"task": args.task, "acceptanceRegistered": True}, 0
    if args.action == "release":
        if task["mode"] == "write" and not lease_check(task["paths"]):
            raise HubError("source-lease-still-held", 3)
        reason = safe_text(args.reason, "release-reason")
        receipt = reference(args.receipt, "receipt")
        task.update(state="RELEASED", release={"reason": reason, "receipt": receipt, "atUtc": now.isoformat()})
        return {"signal": event(doc, now, "RELEASED", args.slot, args.task, receipt=receipt)}, 0
    result = acceptance(store, args, actor, task)
    task.update(state="COMPLETED", verification={**result, "atUtc": now.isoformat()})
    return {"signal": event(doc, now, "COMPLETED", args.slot, args.task, receipt=result["receipt"])}, 0


def parser():
    cli = argparse.ArgumentParser(prog="shared_vision_hub.py commander", description=__doc__)
    cli.add_argument("--store", type=Path, help="isolated fixture Shared Vision directory")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("status")
    sub.add_parser("publish")
    sub.add_parser("inbox").add_argument("--slot", type=valid_slot_arg, required=True)
    base = argparse.ArgumentParser(add_help=False)
    base.add_argument("--slot", type=valid_slot_arg, required=True)
    base.add_argument("--instance", help="UUID for the operator-led Antigravity session or fixture")
    p = sub.add_parser("pulse", parents=[base])
    p.add_argument("--state", choices=("READY", "WORKING", "WAITING"))
    p.add_argument("--task")
    p.add_argument("--waiting-for")
    p.add_argument("--can-handoff", action=argparse.BooleanOptionalAction)
    p.add_argument("--sol62", type=int)
    p.add_argument("--devin", type=int)
    p.add_argument("--count-ref")
    p.add_argument("--role-focus", help="Optional fluid role focus label for adaptive sessions")
    p.add_argument("--previous", help="previous instance fingerprint for explicit stale-slot recovery")
    p.add_argument("--reconciled", help="existing checkpoint/reconciliation receipt ID")
    p.add_argument("--clear-incident", action="store_true")
    p = sub.add_parser("claim", parents=[base])
    p.add_argument("--task", required=True)
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--read-only", action="store_true")
    p.add_argument("--goal", required=True)
    p.add_argument("--feature")
    p.add_argument("--depends-on", action="append", default=[])
    p.add_argument("--accept-command", nargs=argparse.REMAINDER, help="acceptance command and arguments, last option")
    p = sub.add_parser("send", parents=[base])
    p.add_argument("--kind", choices=OUTBOUND, required=True)
    p.add_argument("--task")
    p.add_argument("--to", type=valid_slot_arg)
    p.add_argument("--note")
    p.add_argument("--reason", choices=REASONS)
    p.add_argument("--provider", choices=("devin", "codex", "antigravity"))
    p.add_argument("--ref")
    p.add_argument("--orchestra")
    p.add_argument("--orchestra-store")
    p.add_argument("--evidence")
    p.add_argument("--changed", action="append", default=[])
    p.add_argument("--confirmed")
    p.add_argument("--open-item")
    p.add_argument("--next-check")
    p = sub.add_parser("verify", parents=[base])
    p.add_argument("--task", required=True)
    p.add_argument("--receipt", required=True)
    p.add_argument("--postimage", action="append", default=[])
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--run", nargs=argparse.REMAINDER, required=True)
    p = sub.add_parser("plan-check", parents=[base])
    p.add_argument("--task", required=True)
    p.add_argument("--accept-command", nargs=argparse.REMAINDER, required=True)
    p = sub.add_parser("release", parents=[base])
    p.add_argument("--task", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--receipt", required=True)
    for name in ("ack", "transfer", "complete"):
        p = sub.add_parser(name, parents=[base])
        p.add_argument("--task", required=name != "ack")
        if name in ("ack", "transfer"):
            p.add_argument("--signal", required=True)
        p.add_argument("--ack" if name == "transfer" else "--receipt", required=True)
    sub.add_parser("protocol-status").add_argument("--since-seq", type=int, default=0)
    rb = sub.add_parser("reconcile-boot")
    rb.add_argument("--boot-id", help="override boot id for testing")
    rb.add_argument("--reason", default="boot_changed_remote_unconfirmed")
    sig = sub.add_parser("signal")
    sig.add_argument("--slot", type=valid_signal_slot_arg, required=True)
    sig.add_argument("--kind", choices=proto_db.CANONICAL_13_SIGNALS, required=True)
    sig.add_argument("--task", required=True)
    sig.add_argument("--to", default="")
    sig.add_argument("--parent-task", default="")
    sig.add_argument("--attempt", type=int, default=1)
    sig.add_argument("--idempotency-key", default="")
    sig.add_argument("--session-id", default="")
    sig.add_argument("--generation", type=int, default=1)
    sig.add_argument("--goal", default="")
    sig.add_argument("--path", action="append", default=[])
    sig.add_argument("--dep", action="append", default=[])
    sig.add_argument("--open-issue", action="append", default=[])
    sig.add_argument("--provider", default="")
    sig.add_argument("--model", default="")
    sig.add_argument("--allow-model-switch", action=argparse.BooleanOptionalAction, default=None)
    sig.add_argument("--allowed-provider", action="append", default=[])
    sig.add_argument("--http-status", type=int)
    sig.add_argument("--retry-after-sec", type=int)
    sig.add_argument("--reply-to", default="")
    sig.add_argument("--verifier", default="")
    sig.add_argument("--evidence-ref", default="")
    sig.add_argument("--reason", default="")
    sig.add_argument("--live-cap", type=int)
    sig.add_argument("--boot-id", default="")
    sig.add_argument("--native-run-id", default="")
    sig.add_argument("--native-session-id", default="")
    sig.add_argument("--pid", type=int, default=0)
    sig.add_argument("--reconciled-receipt", default="")
    sig.add_argument("--terminal", action="store_true")
    sig.add_argument("--notify-pipe", action="store_true")
    lp = sub.add_parser("listen-pipe")
    lp.add_argument("--slot", type=valid_slot_arg, required=True)
    lp.add_argument("--timeout-ms", type=int, default=200)
    top = sub.add_parser("topology")
    top.add_argument("--agy-sessions", type=int, default=6)
    top.add_argument("--codex-sessions", type=int, default=3)
    top.add_argument("--sol-pool", type=int, default=5)
    top.add_argument("--devin-pool", type=int, default=20)
    top.add_argument("--center", choices=("agy-focused", "balanced", "codex-focused", "demand-scaled"), default="agy-focused")
    top.add_argument("--reason", default="")
    top.add_argument("--status-only", action="store_true")
    return cli


def _handle_protocol_action(store, args, views, now, boot):
    if args.action == "topology":
        if args.status_only:
            return proto_db.get_commander_topology(store.dir), 0
        result = proto_db.configure_commander_topology(
            store.dir,
            agy_sessions=args.agy_sessions,
            codex_sessions=args.codex_sessions,
            sol62_pool=args.sol_pool,
            devin_pool=args.devin_pool,
            center_of_gravity=args.center,
            reason=safe_text(args.reason, "reason", 200) if args.reason else "",
        )
        if views:
            try:
                with store.mutex(read_only=True):
                    doc = load(store)
                publish_views(views, snapshot(doc, now, boot, topology=result["topology"]),
                              proto_status=proto_db.get_symmetric_protocol_status(store.dir))
                result["views"] = "published"
            except (OSError, HubError):
                result["views"] = "publish-required"
        return result, 0
    if args.action == "protocol-status":
        return proto_db.get_symmetric_protocol_status(store.dir, since_seq=args.since_seq), 0
    if args.action == "listen-pipe":
        listener = proto_db.PipeWakeupListener(store.dir, args.slot)
        try:
            hint = listener.accept_one(timeout_ms=max(1, min(10000, int(args.timeout_ms))))
            return {"ok": True, "slot": args.slot, "pipe": listener.pipe_name, "hint": hint}, 0
        finally:
            listener.close()
    if args.action == "reconcile-boot":
        bid = safe_text(args.boot_id, "boot-id", 120) if args.boot_id else (boot.isoformat() if boot else f"boot-{os.getpid()}")
        result = proto_db.reconcile_boot_orphans(store.dir, bid, reason=safe_text(args.reason, "reason", 200))
        if views:
            try:
                publish_views(views, snapshot(load(store), now, boot),
                              proto_status=proto_db.get_symmetric_protocol_status(store.dir))
            except (OSError, HubError):
                pass
        return result, 0
    if args.action == "signal":
        task_id = reference(args.task, "task")
        target = reference(args.to, "target") if args.to else ""
        parent_task = reference(args.parent_task, "parent-task") if args.parent_task else ""
        idem_key = safe_text(args.idempotency_key, "idempotency-key", 160) if args.idempotency_key else ""
        session_id = safe_text(args.session_id, "session-id", 120) if args.session_id else ""
        clean_deps = [reference(d, "dep") for d in args.dep]
        clean_issues = [safe_text(x, "open-issue", 240) for x in args.open_issue]
        ev_ref = reference(args.evidence_ref, "evidence-ref") if args.evidence_ref else ""
        clean_reason = safe_text(args.reason, "reason", 240) if args.reason else ""
        prov = {"requested": safe_text(args.provider, "provider", 40), "selected": safe_text(args.provider, "provider", 40)} if args.provider else {}
        mod = {"requested": safe_text(args.model, "model", 80), "selected": safe_text(args.model, "model", 80)} if args.model else {}
        cons = {}
        if args.allow_model_switch is not None:
            cons["allowModelSwitch"] = bool(args.allow_model_switch)
        if args.allowed_provider:
            cons["allowedProviders"] = [safe_text(p, "allowed-provider", 40) for p in args.allowed_provider]
        rl = {}
        if args.http_status is not None:
            rl["httpStatus"] = int(args.http_status)
        if args.retry_after_sec is not None:
            rl["retryAfterSec"] = int(args.retry_after_sec)
        verif = {"evidenceRef": ev_ref, "verifier": args.verifier or args.slot} if ev_ref else {}
        bnd = {}
        if args.boot_id:
            bnd["bootId"] = safe_text(args.boot_id, "boot-id", 120)
        elif args.kind in ("RESERVED", "RUNNING") and boot is not None:
            bnd["bootId"] = boot.isoformat()
        if args.native_run_id:
            bnd["nativeRunId"] = reference(args.native_run_id, "native-run-id")
        if args.native_session_id:
            bnd["nativeSessionId"] = safe_text(args.native_session_id, "native-session-id", 120)
        if args.pid:
            bnd["pid"] = int(args.pid)
        if args.reconciled_receipt:
            bnd["reconciledReceipt"] = reference(args.reconciled_receipt, "reconciled-receipt")
        result = proto_db.emit_v2_signal(
            store.dir,
            kind=args.kind,
            sender=args.slot,
            task_id=task_id,
            target=target,
            parent_task_id=parent_task,
            attempt=args.attempt,
            idempotency_key=idem_key,
            session_id=session_id,
            sender_generation=args.generation,
            goal=safe_text(args.goal, "goal") or "" if args.goal else "",
            paths=list(args.path),
            deps=clean_deps,
            provider=prov,
            model=mod,
            constraints=cons,
            rate_limit=rl,
            binding=bnd,
            verification_evidence=verif,
            open_issues=clean_issues,
            reply_to=reference(args.reply_to, "reply-to") if args.reply_to else "",
            verifier_slot=args.verifier,
            reason=clean_reason,
            live_execution_cap=args.live_cap,
            terminal_complete=bool(args.terminal),
            now=now,
            notify_pipe=bool(args.notify_pipe),
        )
        if views:
            try:
                with store.mutex(read_only=True):
                    doc = load(store)
                publish_views(views, snapshot(doc, now, boot),
                              proto_status=proto_db.get_symmetric_protocol_status(store.dir))
                result["views"] = "published"
            except (OSError, HubError):
                result["views"] = "publish-required"
        return result, 0
    return None, 0


def main(argv=None):
    args = parser().parse_args(argv)
    store = Store((args.store or DEFAULT_STORE) / "commanders")
    views = WINDOWS_VIEWS if not args.store and os.name == "nt" else None
    try:
        if args.store and store.dir == (DEFAULT_STORE / "commanders").resolve():
            raise HubError("fixture-store-collides-with-live")
        if args.action in {"protocol-status", "reconcile-boot", "signal", "listen-pipe", "topology"}:
            now = utc_now()
            boot = windows_last_boot_time(now)
            result, code = _handle_protocol_action(store, args, views, now, boot)
            print(json.dumps(result, ensure_ascii=True))
            return code
        if args.action == "verify":
            result, code = verify_command(store, args)
            print(json.dumps(result, ensure_ascii=True))
            return code
        read = args.action in {"status", "inbox"}
        with store.mutex(read_only=read):
            now = utc_now()
            boot = windows_last_boot_time(now)
            doc = load(store)
            topo = proto_db.get_commander_topology(store.dir) if proto_db.db_path_for(store.dir).is_file() else None
            if read:
                view = snapshot(doc, now, boot, topology=topo)
                result = view if args.action == "status" else [r for r in view["signals"] if r["to"] == args.slot]
                code = 0
            else:
                result, code = ({}, 0) if args.action == "publish" else mutate(store, doc, args, now, boot)
                if args.action != "publish" and not result.get("unchanged"):
                    doc["revision"] += 1
                    atomic_write(store.state_path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
                proto_db.sync_v1_doc(store.dir, doc)
                proto_stat = proto_db.get_symmetric_protocol_status(store.dir)
                result["revision"] = doc["revision"]
                if os.name == "nt" and proto_db.is_valid_commander_slot(getattr(args, "to", None) or "") and result.get("signal"):
                    proto_db.notify_slot_pipe(store.dir, args.to, revision=int(doc["revision"]), seq=len(doc["signals"]))
                if views:
                    try:
                        status_v = publish_views(views, snapshot(doc, now, boot, topology=topo), proto_status=proto_stat)
                        result["views"] = status_v
                    except (OSError, HubError):
                        result["views"] = "publish-required"
                        if args.action == "publish":
                            code = 6
        print(json.dumps(result, ensure_ascii=True))
        return code
    except (HubError, proto_db.ProtocolError) as exc:
        msg = exc.reason if isinstance(exc, proto_db.ProtocolError) else str(exc)
        print(json.dumps({"error": msg}))
        return exc.code
    except (OSError, ValueError, KeyError, TypeError, SignalError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": type(exc).__name__}))
        return 6
