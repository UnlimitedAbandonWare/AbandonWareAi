"""orchestra_signal.py — awx.orchestra-signal.v1 signal store for the orchestra layer.

Signals carry one work item between user / Grok Bot / agy / GPT Pro / Devin /
Codex / Clean / Grok CLI. The schema embeds every awx.parallel-handoff.v1
field and adds routing fields (lane, kind, evidenceTier, budget, parentId).

Store layout (relative to --store, default data/agent-handoff/orchestra):
  inbox/<agent>/<id>.json   — waiting for that agent
  outbox/<agent>/<id>.json  — produced by that agent, ready to hand on
  archive/<id>.json         — done/dropped stems

Commands: new | validate | link | move | list. Read/list are read-only.
Mutations hold a per-signal lock file and verify a content fingerprint before
replacing, so a concurrent agent's write is never silently overwritten
(lost-update conflicts fail with exit 2 instead of clobbering).
This tool never calls the network and never posts anything to another agent;
the user pastes generated lines by hand. Secret-looking content is refused.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone, timedelta
from functools import wraps
from pathlib import Path

from owned_file_lock import OwnerLockBusy, owned_file_lock

SCHEMA = "awx.orchestra-signal.v1"
HANDOFF_SCHEMA = "awx.parallel-handoff.v1"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass

AGENTS = ("user", "grokbot", "agy", "gptpro", "devin", "codex", "clean", "grokcli")
KINDS = ("idea", "amplified", "research-question", "web-evidence", "gptpro-brief",
         "codex-brief", "devin-signal", "patch-report", "verify-finding", "question")
LANES = ("DEVIN", "CODEX_DIRECT", "GPTPRO_THEN_CODEX", "AGY_RESEARCH",
         "GROKBOT_AMPLIFY", "AGY_AS_GROKBOT", "ASK_USER")
PRIORITIES = ("P0", "P1", "P2")
EVIDENCE_TIERS = ("확인됨", "보고됨", "공식", "추론", "evidence_needed")
STATUSES = ("new", "routed", "in-progress", "done", "hold", "dropped")
STORE_PARTS = ("inbox", "outbox", "archive")
GIT_MEMORY_RESTORE_REQUIRED = "git-memory-requires-pinned-restore"
NATIVE_ROLES = ("coordinate", "direct", "measure", "main-orchestrator", "sub-dealer")
NATIVE_MODES = ("standalone", "orchestrator", "surgical-subdealer")
NATIVE_WRITE_ROLES = ("direct", "sub-dealer")

# Fields inherited verbatim from awx.parallel-handoff.v1 (fixtures/
# parallel_lanes/handoff-packet-example.json). Kept so a signal can be
# transcribed into a lane handoff packet without losing data.
HANDOFF_FIELDS = ("fromTask", "toTask", "fromChat", "lastCheckpoint",
                  "ownedChanges", "smokeUsed", "restartUsed", "openItems",
                  "askOnceAnswers", "findings", "atUtc")

SECRET_PATTERNS = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}",
    r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{8,}",
    r"\bsk-[A-Za-z0-9]{20,}",
    r"\bAIza[0-9A-Za-z_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{16,}",
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
    r"\brt_[A-Za-z0-9]{20,}",
    r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"password|passwd)\s*[:=]\s*['\"]?[^\s'\"]{8,}",
)
SECRET_RES = tuple(re.compile(p) for p in SECRET_PATTERNS)


class SignalError(ValueError):
    pass


def now_utc():
    return datetime.now(timezone.utc)


def kst(ts):
    return ts.astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")


def secret_free(text, where):
    if text and any(rx.search(text) for rx in SECRET_RES):
        raise SignalError("secret-like-content:" + where)


def signal_id(payload):
    """Creation content hash (12 hex); link preserves the original parent input."""
    identity = {
        "from": payload.get("from"),
        "kind": payload.get("kind"),
        "summary": payload.get("summary", ""),
        "files": sorted(payload.get("files") or []),
        "parentId": payload.get("identityParentId", payload.get("parentId")),
    }
    if payload.get("continuation") is True:
        identity.update(continuation=True, fromTask=payload.get("fromTask"), notes=payload.get("notes"))
        if "nativeProfile" in payload:
            identity["nativeProfile"] = payload["nativeProfile"]
    canon = json.dumps(identity, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def git_memory_only(sig):
    if not isinstance(sig, dict) or sig.get("kind") != "verify-finding":
        return False
    summary = sig.get("summary")
    if not isinstance(summary, str):
        return False
    if sig.get("continuation") is True and summary.startswith("git-memory "):
        return True
    return (sig.get("from") == "gptpro"
            and summary.startswith(("event=source_verified; commit=", "event=ack; commit=")))


def valid_native_profile(sig):
    profile = sig.get("nativeProfile")
    if not isinstance(profile, dict):
        return False
    keys = {"role", "mode", "requestedModel"}
    pair_keys = {"requestedPlannerEffort", "requestedExecutorModel"}
    if set(profile) == keys | pair_keys:
        executor = profile["requestedExecutorModel"]
        if (profile["mode"] != "orchestrator"
                or profile["requestedPlannerEffort"] not in ("low", "medium", "high", "xhigh")
                or not isinstance(executor, str)
                or re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,95}", executor) is None):
            return False
    elif set(profile) != keys:
        return False
    return (sig.get("continuation") is True and sig.get("from") in ("codex", "agy")
            and sig.get("kind") in ("codex-brief", "patch-report", "verify-finding", "amplified")
            and isinstance(sig.get("files"), list) and bool(sig["files"])
            and "methodPolicy" not in sig
            and profile["role"] in NATIVE_ROLES and profile["mode"] in NATIVE_MODES
            and isinstance(profile["requestedModel"], str)
            and re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,95}", profile["requestedModel"]) is not None)


def validate_signal(sig):
    if not isinstance(sig, dict):
        return ["signal-not-object"]
    errs = []
    if "continuation" in sig and sig["continuation"] is not True:
        errs.append("continuation-not-true")
    if sig.get("continuation") is True:
        for field in ("fromTask", "notes"):
            if not isinstance(sig.get(field), str) or not sig[field].strip():
                errs.append("continuation-field-required:" + field)
    if "nativeProfile" in sig and not valid_native_profile(sig):
        errs.append("invalid-native-profile")
    if sig.get("schemaVersion") != SCHEMA:
        errs.append("schemaVersion!=" + SCHEMA)
    if sig.get("from") not in AGENTS:
        errs.append("from-not-in-agents")
    if sig.get("kind") not in KINDS:
        errs.append("kind-unknown")
    if sig.get("lane") is not None and sig.get("lane") not in LANES:
        errs.append("lane-unknown")
    if sig.get("priority") not in PRIORITIES:
        errs.append("priority-unknown")
    if sig.get("evidenceTier") not in EVIDENCE_TIERS:
        errs.append("evidenceTier-unknown")
    if sig.get("status") not in STATUSES:
        errs.append("status-unknown")
    if not isinstance(sig.get("files"), list):
        errs.append("files-not-list")
    elif any(not isinstance(item, str) for item in sig["files"]):
        errs.append("files-not-strings")
    budget = sig.get("budget")
    if not (isinstance(budget, dict) and isinstance(budget.get("liveCalls"), int)
            and isinstance(budget.get("restarts"), int)):
        errs.append("budget-missing")
    if sig.get("parentId") is not None and (not isinstance(sig["parentId"], str)
            or not re.fullmatch(r"[0-9a-f]{12}", sig["parentId"])):
        errs.append("parentId-not-12hex")
    identity_parent = sig.get("identityParentId")
    if identity_parent is not None and (not isinstance(identity_parent, str)
            or not re.fullmatch(r"[0-9a-f]{12}", identity_parent)):
        errs.append("identityParentId-not-12hex")
    if not isinstance(sig.get("id"), str) or not re.fullmatch(r"[0-9a-f]{12}", sig["id"]):
        errs.append("id-not-12hex")
    else:
        try:
            if sig["id"] != signal_id(sig):
                errs.append("id-content-hash-mismatch")
        except (TypeError, ValueError):
            errs.append("canonical-content-invalid")
    for field in HANDOFF_FIELDS:
        if field not in sig:
            errs.append("handoff-field-missing:" + field)
    for text_field in ("summary", "notes"):
        if sig.get(text_field) is not None and not isinstance(sig[text_field], str):
            errs.append(text_field + "-not-string")
            continue
        try:
            secret_free(sig.get(text_field), text_field)
        except SignalError as exc:
            errs.append(str(exc))
    return errs


def _native_request(args, now):
    from agy_native_policy import (
        HYDROGEN, capture_current_observation, default_orchestrator_pair, evaluate_native_policy,
    )

    bounded = args.native_mode != "orchestrator" and args.native_role in ("measure", "sub-dealer")
    usage_arg = getattr(args, "native_usage_json", None)
    direct_observation = getattr(args, "native_observed_now", False)
    usage = json.loads(usage_arg) if usage_arg else None
    if direct_observation:
        usage = capture_current_observation(usage, now=now)
    recommendation = evaluate_native_policy(
        usage, bounded_work=bounded, selected_model=args.native_model, now=now, observed_now=direct_observation,
    )
    selected = args.native_model or recommendation["requestedModel"]
    hydrogen = selected in (HYDROGEN, "hydrogen") or selected.startswith((HYDROGEN + "-", "hydrogen-"))
    if usage_arg and (
            (recommendation["recommendedCommander"] == "codex"
             and not (bounded and hydrogen and recommendation["requestedModel"] == HYDROGEN))
            or (not recommendation["hydrogenAllowed"] and (hydrogen or args.native_mode == "orchestrator"))):
        reason = recommendation["reason"] if recommendation["recommendedCommander"] == "codex" else "hydrogen_unavailable"
        raise SignalError("native-gemini-policy-hold:" + reason)

    profile = {"role": args.native_role, "mode": args.native_mode}
    if args.native_model is None and args.native_mode == "orchestrator":
        profile.update(default_orchestrator_pair())
    else:
        profile["requestedModel"] = selected
    return profile


def blank_signal(args):
    ts = now_utc()
    sig = {
        "schemaVersion": SCHEMA,
        "fromTask": args.from_task, "toTask": None, "fromChat": args.from_chat,
        "lastCheckpoint": None, "ownedChanges": [], "smokeUsed": 0,
        "restartUsed": 0, "openItems": [], "askOnceAnswers": [], "findings": [],
        "atUtc": ts.isoformat(),
        "id": None, "parentId": args.parent,
        "from": args.sender, "kind": args.kind or "idea", "lane": args.lane,
        "priority": args.priority, "evidenceTier": args.evidence_tier,
        "summary": args.summary, "notes": args.notes or "",
        "files": args.files or [],
        "budget": {"liveCalls": args.budget_live, "restarts": args.budget_restarts},
        "budgetUsed": {"liveCalls": 0, "restarts": 0},
        "status": "new", "pasteFile": None, "atKst": kst(ts),
        "children": [], "roundtrips": 0,
    }
    if getattr(args, "continuation", False):
        sig["continuation"] = True
    if getattr(args, "native_role", None):
        sig["nativeProfile"] = _native_request(args, ts)
    sig["id"] = signal_id(sig)
    return sig


def store_dir(root, store):
    return Path(root) / store


def signal_path(store, part, agent, sid):
    base = Path(store) / part
    if part in ("inbox", "outbox"):
        base = base / (agent or "orchestra")
    return base / (sid + ".json")


def find_signal(store, sid):
    base = Path(store)
    for part in ("inbox", "outbox"):
        part_dir = base / part
        if part_dir.is_dir():
            for path in sorted(part_dir.glob("*/" + sid + ".json")):
                return path
    hit = base / "archive" / (sid + ".json")
    return hit if hit.is_file() else None


def load_signal(store, sid_or_path):
    sig, path, _ = load_signal_snapshot(store, sid_or_path)
    return sig, path


def load_signal_snapshot(store, sid_or_path):
    path = Path(sid_or_path)
    if not path.is_file():
        path = find_signal(store, sid_or_path)
    if not path or not path.is_file():
        raise SignalError("signal-not-found:" + str(sid_or_path))
    return read_signal_snapshot(path)


def read_signal_snapshot(path):
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig")), path, content_fingerprint(raw)


def iter_signals(store):
    base = Path(store)
    for part in STORE_PARTS:
        part_dir = base / part
        if not part_dir.is_dir():
            continue
        for path in sorted(part_dir.rglob("*.json")):
            try:
                yield json.loads(path.read_text(encoding="utf-8")), path
            except (OSError, ValueError):
                continue


LOCK_TIMEOUT_SECONDS = 8.0


def fingerprint(path):
    """Content identity for CAS checks; None when the file is absent."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return content_fingerprint(data)


def content_fingerprint(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


@contextmanager
def signal_lock(*paths):
    """Hold the owner lock for each path in a consistent order."""
    with ExitStack() as stack:
        for path in sorted({Path(p) for p in paths}, key=str):
            path.parent.mkdir(parents=True, exist_ok=True)
            lock_file = path.parent / (path.name + ".lock")
            try:
                stack.enter_context(owned_file_lock(lock_file, timeout=LOCK_TIMEOUT_SECONDS))
            except OwnerLockBusy as exc:
                raise SignalError("signal-lock-timeout:" + lock_file.name) from exc
        yield


def _atomic_write_bytes(path, data):
    staged = None
    try:
        # Keep staging files outside the reader's JSON glob and close before replacing on Windows.
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, suffix=".tmp", delete=False,
        ) as handle:
            staged = Path(handle.name)
            handle.write(data)
        staged.replace(path)
        staged = None
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _payload_bytes(payload):
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return text.replace("\n", os.linesep).encode("utf-8")


def _atomic_write(path, payload):
    _atomic_write_bytes(path, _payload_bytes(payload))


def _restore_file_preimages(preimages, written):
    failed = []
    for path, data in reversed(list(preimages.items())):
        original_fp = content_fingerprint(data)
        try:
            current_fp = fingerprint(path)
            if current_fp == original_fp:
                continue
            if path not in written or current_fp != written[path]:
                failed.append(path.stem)
                continue
            _atomic_write_bytes(path, data)
            if fingerprint(path) != original_fp:
                failed.append(path.stem)
        except OSError:
            failed.append(path.stem)
    return failed


def _assert_stored_bidirectional_link(cpath, ppath, old_path, parent_id, child_id):
    child, _, _ = read_signal_snapshot(cpath)
    parent, _, _ = read_signal_snapshot(ppath)
    errors = []
    if child.get("parentId") != parent_id:
        errors.append("child-parent")
    children = parent.get("children", [])
    if not isinstance(children, list) or children.count(child_id) != 1:
        errors.append("parent-child")
    if old_path is not None:
        old_parent, _, _ = read_signal_snapshot(old_path)
        old_children = old_parent.get("children", [])
        if not isinstance(old_children, list) or child_id in old_children:
            errors.append("old-parent-child")
    if errors:
        raise SignalError("link-consistency:" + ",".join(errors))


def _assert_unchanged(watched):
    changed = [p.stem for p, fp in watched.items() if fingerprint(p) != fp]
    if changed:
        raise SignalError("lost-update-conflict:" + ",".join(sorted(changed)))


def write_signal(store, part, agent, sig, expect=None):
    """Publish atomically under the signal's lock.

    expect=None: unconditional write; "absent": fail if the file exists;
    a fingerprint() dict: fail with lost-update-conflict unless unchanged.
    """
    path = signal_path(store, part, agent, sig["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with signal_lock(path):
        if expect == "absent":
            if fingerprint(path) is not None:
                raise SignalError("lost-update-conflict:" + sig["id"])
        elif expect is not None and fingerprint(path) != expect:
            raise SignalError("lost-update-conflict:" + sig["id"])
        _atomic_write(path, sig)
    return path


def store_mutation(handler):
    @wraps(handler)
    def mutate(args):
        with signal_lock(Path(args.store) / ".signal-store"):
            return handler(args)
    return mutate


@store_mutation
def cmd_new(args):
    sig = blank_signal(args)
    for field in ("summary", "notes"):
        secret_free(sig.get(field), field)
    errs = validate_signal(sig)
    if errs:
        raise SignalError("invalid:" + ",".join(errs))
    if sig.get("continuation") is True and sig["parentId"]:
        try:
            parent, _ = load_signal(args.store, sig["parentId"])
        except SignalError as exc:
            raise SignalError("continuation-parent-task-mismatch") from exc
        if validate_signal(parent) or parent["id"] != sig["parentId"] or parent["fromTask"] != sig["fromTask"]:
            raise SignalError("continuation-parent-task-mismatch")
    # Current context must be unambiguous, valid, and match the requested parent.
    matches = []
    for existing, path in iter_signals(args.store):
        if not isinstance(existing, dict):
            continue
        try:
            current_id = signal_id(dict(existing, identityParentId=existing.get("parentId")))
        except (TypeError, ValueError):
            if existing.get("id") == sig["id"]:
                raise SignalError("invalid-existing:canonical-content-invalid")
            continue
        if existing.get("id") == sig["id"] or current_id == sig["id"]:
            errs = validate_signal(existing)
            if errs:
                raise SignalError("invalid-existing:" + ",".join(errs))
            matches.append((existing, path, current_id))
    if len(matches) > 1:
        raise SignalError("ambiguous-signal-context:" + sig["id"])
    if matches:
        existing, path, current_id = matches[0]
        if current_id != sig["id"]:
            raise SignalError("identity-context-conflict:" + existing["id"])
        return {"schemaVersion": SCHEMA, "action": "new", "stored": False,
                "duplicateOf": str(path), "id": existing["id"]}
    path = write_signal(args.store, "inbox", args.to, sig, expect="absent")
    return {"schemaVersion": SCHEMA, "action": "new", "stored": True,
            "path": str(path), "id": sig["id"], "signal": sig}


def cmd_validate(args):
    sig, path = load_signal(args.store, args.id or args.file)
    errs = validate_signal(sig)
    return {"schemaVersion": SCHEMA, "action": "validate", "path": str(path),
            "id": sig.get("id"), "valid": not errs, "errors": errs}


@store_mutation
def cmd_link(args):
    parent, ppath, parent_fp = load_signal_snapshot(args.store, args.parent)
    child, cpath, child_fp = load_signal_snapshot(args.store, args.child)
    watched = {ppath: parent_fp, cpath: child_fp}
    for sig in (parent, child):
        if git_memory_only(sig):
            raise SignalError(GIT_MEMORY_RESTORE_REQUIRED)
        errs = validate_signal(sig)
        if errs:
            raise SignalError("invalid:" + ",".join(errs))
    if child["id"] == parent["id"]:
        raise SignalError("self-link")
    if child.get("continuation") is True and child["fromTask"] != parent["fromTask"]:
        raise SignalError("continuation-parent-task-mismatch")
    ancestor, seen = parent, {child["id"]}
    while ancestor:
        if ancestor["id"] in seen:
            raise SignalError("cycle-link")
        seen.add(ancestor["id"])
        if not ancestor.get("parentId"):
            break
        ancestor, ancestor_path, ancestor_fp = load_signal_snapshot(args.store, ancestor["parentId"])
        watched[ancestor_path] = ancestor_fp
    target_id = signal_id(dict(child, identityParentId=parent["id"]))
    for existing, _ in iter_signals(args.store):
        if not isinstance(existing, dict) or existing.get("id") == child["id"]:
            continue
        try:
            current_id = signal_id(dict(existing, identityParentId=existing.get("parentId")))
        except (TypeError, ValueError):
            continue
        if current_id == target_id:
            raise SignalError("duplicate-link-target:" + existing["id"])
    old_parent, old_path = None, None
    if child.get("parentId") and child["parentId"] != parent["id"]:
        old_parent, old_path, old_fp = load_signal_snapshot(args.store, child["parentId"])
        watched[old_path] = old_fp
        errs = validate_signal(old_parent)
        if errs:
            raise SignalError("invalid:" + ",".join(errs))
        old_parent["children"] = [sid for sid in old_parent.get("children", []) if sid != child["id"]]
    # Freeze before changing the edge: IDs, paths and external receipts stay valid.
    child.setdefault("identityParentId", child.get("parentId"))
    child["parentId"] = parent["id"]
    child["roundtrips"] = int(parent.get("roundtrips", 0)) + (
        1 if child.get("from") != parent.get("from") else 0)
    if child["id"] not in parent.setdefault("children", []):
        parent["children"].append(child["id"])
    mutation_preimages = {cpath: cpath.read_bytes(), ppath: ppath.read_bytes()}
    if old_parent is not None:
        mutation_preimages[old_path] = old_path.read_bytes()
    with signal_lock(*watched):
        _assert_unchanged(watched)
        written = {}
        try:
            _atomic_write(cpath, child)
            written[cpath] = fingerprint(cpath)
            _atomic_write(ppath, parent)
            written[ppath] = fingerprint(ppath)
            if old_parent is not None:
                _atomic_write(old_path, old_parent)
                written[old_path] = fingerprint(old_path)
            _assert_stored_bidirectional_link(
                cpath, ppath, old_path if old_parent is not None else None,
                parent["id"], child["id"])
        except Exception as exc:
            failed = _restore_file_preimages(mutation_preimages, written)
            if failed:
                raise SignalError("link-rollback-incomplete:" + ",".join(sorted(failed))) from exc
            raise
    return {"schemaVersion": SCHEMA, "action": "link", "parent": parent["id"],
            "child": child["id"], "childRoundtrips": child["roundtrips"]}


@store_mutation
def cmd_move(args):
    sig, path, source_fp = load_signal_snapshot(args.store, args.id)
    if git_memory_only(sig):
        raise SignalError(GIT_MEMORY_RESTORE_REQUIRED)
    part, _, agent = args.to.partition("/")
    if part not in STORE_PARTS or (part in ("inbox", "outbox") and not agent):
        raise SignalError("bad-destination:" + args.to)
    if args.status:
        if args.status not in STATUSES:
            raise SignalError("bad-status:" + args.status)
        sig["status"] = args.status
    if args.lane:
        if args.lane not in LANES:
            raise SignalError("bad-lane:" + args.lane)
        sig["lane"] = args.lane
    new_path = signal_path(args.store, part, agent, sig["id"])
    new_path.parent.mkdir(parents=True, exist_ok=True)
    watched = {path: source_fp}
    if new_path != path:
        watched[new_path] = None
    with signal_lock(*watched):
        _assert_unchanged(watched)
        _atomic_write(new_path, sig)
        if new_path != path:
            path.unlink()
    return {"schemaVersion": SCHEMA, "action": "move", "id": sig["id"],
            "from": str(path), "to": str(new_path), "status": sig["status"]}


def cmd_list(args):
    out = []
    for sig, path in iter_signals(args.store):
        if args.kind and sig.get("kind") != args.kind:
            continue
        if args.status and sig.get("status") != args.status:
            continue
        if args.agent and args.agent not in str(path).replace("\\", "/"):
            continue
        out.append({"id": sig.get("id"), "from": sig.get("from"),
                    "kind": sig.get("kind"), "lane": sig.get("lane"),
                    "status": sig.get("status"), "priority": sig.get("priority"),
                    "summary": (sig.get("summary") or "")[:80],
                    "path": str(path), "atKst": sig.get("atKst")})
    return {"schemaVersion": SCHEMA, "action": "list", "count": len(out),
            "signals": out}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("new", "validate", "link", "move", "list"))
    parser.add_argument("--store", default="data/agent-handoff/orchestra")
    parser.add_argument("--root", default=".")
    parser.add_argument("--id", default=None)
    parser.add_argument("--file", default=None, help="validate: signal json path")
    parser.add_argument("--text-file", default=None,
                        help="new: read summary/notes from a text or PASTE file")
    parser.add_argument("--continuation", action="store_true",
                        help="new: bind a development handoff ID to its task and resume notes")
    parser.add_argument("--native-role", choices=NATIVE_ROLES, help="native Antigravity responsibility")
    parser.add_argument("--native-mode", choices=NATIVE_MODES, help="requested official client mode")
    parser.add_argument("--native-model", help="requested model or Orchestrator planner (defaults to project policy)")
    parser.add_argument("--native-usage-json", help="observed local or official native usage receipt as structured JSON")
    parser.add_argument("--native-observed-now", action="store_true",
                        help="capture observations entered directly from the current official screen without expiry")
    parser.add_argument("--from", dest="sender", default="user", choices=AGENTS)
    parser.add_argument("--from-task", dest="from_task", default=None)
    parser.add_argument("--from-chat", dest="from_chat", default=None)
    parser.add_argument("--to", default="orchestra",
                        help="new: inbox agent; move: inbox/<agent>|outbox/<agent>|archive")
    parser.add_argument("--agent", default=None,
                        help="list: filter to paths containing this agent name")
    parser.add_argument("--kind", default=None, choices=KINDS,
                        help="new: signal kind (default idea); list: filter")
    parser.add_argument("--lane", default=None, choices=LANES)
    parser.add_argument("--priority", default="P1", choices=PRIORITIES)
    parser.add_argument("--evidence-tier", dest="evidence_tier",
                        default="evidence_needed", choices=EVIDENCE_TIERS)
    parser.add_argument("--summary", default="")
    parser.add_argument("--notes", default=None)
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--parent", default=None)
    parser.add_argument("--child", default=None)
    parser.add_argument("--status", default=None)
    parser.add_argument("--budget-live", dest="budget_live", type=int, default=0)
    parser.add_argument("--budget-restart", dest="budget_restarts", type=int, default=0)
    args = parser.parse_args()
    if args.continuation and args.action != "new":
        parser.error("--continuation requires new")
    if args.native_observed_now and not args.native_usage_json:
        parser.error("--native-observed-now requires --native-usage-json")
    native_fields = (args.native_role, args.native_mode, args.native_model, args.native_usage_json)
    if any(field is not None for field in native_fields):
        if not (args.native_role and args.native_mode and args.continuation and args.to == "agy"
                and args.native_model != ""):
            parser.error("native role and mode require a continuation to agy")

    if args.text_file:
        body = Path(args.text_file).read_text(encoding="utf-8-sig")
        if not args.summary:
            args.summary = body.splitlines()[0][:200] if body.splitlines() else ""
        if args.notes is None:
            args.notes = body
    try:
        handler = {"new": cmd_new, "validate": cmd_validate, "link": cmd_link,
                   "move": cmd_move, "list": cmd_list}[args.action]
        result = handler(args)
    except (SignalError, OSError, ValueError) as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "action": args.action,
                          "status": "error", "reason": str(exc)},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
