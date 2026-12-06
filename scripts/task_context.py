"""Offline task-scoped derived context. Original evidence is never rewritten."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr
from datetime import datetime, timezone, timedelta
import hashlib
import heapq
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid

import awx_paths
from git_branch_context import run_git
from log_redact import redact_text

JOURNAL_LIMIT = 4 * 1024 * 1024
EVENT_LIMIT = 2000
RECEIPT_LIMIT = 200
JSON_LIMIT = 64 * 1024
MD_LIMIT = 12 * 1024
TASK_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
CHECKOUT_PATH_RE = re.compile(
    r"(?:(?:scripts|main/java|src/test|docs)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*"
    r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:py|java|js|mjs|cjs|ts|md)"
    r"|UAW\.txt"
    r"|\.agents/(?:skills/[A-Za-z0-9_-][A-Za-z0-9_.-]*/SKILL\.md"
    r"|rules/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.md))\Z")
GIT_HEAD_RE = re.compile(r"[0-9a-f]{40,64}\Z")
HANDOFF_SCHEMAS = ("awx.task-handoff-input.v1", "awx.task-handoff-input.v2")
CHECKOUT_LIMIT = 16
CHECKOUT_FILE_LIMIT = 2 * 1024 * 1024


class ContextError(Exception):
    def __init__(self, reason, code=2):
        super().__init__(reason)
        self.code = code


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def clean(value):
    text = str(value or "")
    text = re.sub(r"(?is)\b(prompt|response|conversation|messages|raw_body)\s*[:=].*", r"\1=[OMITTED]", text)
    text = redact_text(text)[0]
    text = re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", text)
    text = re.sub(r"(?i)[A-Z]:[\\/][^\s|<>\"']*|\\\\[^\s|<>\"']+|/(?:Users|home)/[^\s|<>\"']*", "[PATH]", text)
    return re.sub(r"[\x00-\x1f\x7f|]", " ", text)[:240]


def safe_path(base, name):
    """No traversal, credential paths, or links escaping the selected root."""
    value = str(name).replace("\\", "/")
    parts = value.split("/")
    if not value or value.startswith("/") or ":" in value or any(p in ("", ".", "..") for p in parts):
        raise ContextError("unsafe-relative-path")
    if any(p.casefold().startswith((".env", ".secrets")) or p.casefold() == "auth.json" for p in parts):
        raise ContextError("protected-path")
    if Path(value).suffix.lower() in (".pem", ".key", ".p12", ".pfx", ".jks", ".db"):
        raise ContextError("protected-path")
    path = base.joinpath(*parts)
    if not path.resolve().is_relative_to(base.resolve()):
        raise ContextError("path-outside-root")
    return path


def locations(root, task=None):
    root = Path(root).resolve()
    if task is not None and (not TASK_RE.fullmatch(task) or task in (".", "..")):
        raise ContextError("invalid-task-id")
    registry_file = root / "configs/agent-paths.yaml"
    registry = awx_paths.load_registry(registry_file if registry_file.exists() else None)
    selected = {}
    for key in ("journal.base", "handoff.root"):
        entry = dict(registry[key])
        for field in ("path",):
            if entry.get(field) and not Path(entry[field]).is_absolute():
                entry[field] = str(root / entry[field])
        entry["old_paths"] = [str(root / p) if not Path(p).is_absolute() else p for p in entry.get("old_paths", [])]
        with redirect_stderr(io.StringIO()):
            path = awx_paths.resolve(key, registry={key: entry})
        selected[key] = (root / path).resolve() if not path.is_absolute() else path.resolve()
    directory = safe_path(selected["journal.base"], task) if task else None
    return root, selected["journal.base"], selected["handoff.root"], directory


def read_doc(path, label, sources, counts):
    try:
        with path.open("rb") as stream:
            raw = stream.read(JOURNAL_LIMIT + 1)
        if len(raw) > JOURNAL_LIMIT:
            counts["oversize"] += 1
            counts["unreadable"] += 1
            sources.append({"path": clean(label), "state": "unreadable", "reason": "size-cap"})
            return None
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
        sources.append({"path": clean(label), "sha256": sha(raw), "bytes": len(raw), "state": "read"})
        return value
    except FileNotFoundError:
        state = "missing"
    except (OSError, ValueError, UnicodeError):
        state = "unreadable"
    counts[state] += 1
    sources.append({"path": clean(label), "state": state})
    return None


def binding(root, name, expected, absent=False):
    expected = expected if isinstance(expected, str) and SHA_RE.fullmatch(expected) else None
    result = {"path": clean(name), "sha256": expected, "absent": absent, "currentApplicable": None}
    try:
        path = safe_path(root, name)
        if result["path"] != name:
            raise ContextError("redacted-path")
        if absent:
            result["currentApplicable"] = not path.exists()
        elif isinstance(expected, str) and SHA_RE.fullmatch(expected):
            result["currentApplicable"] = path.is_file() and sha(path.read_bytes()) == expected
    except (OSError, ContextError):
        pass
    return result


def evidence_row(root, name, receipt, code, bindings, valid=True, tier=None):
    applicable = (all(b["currentApplicable"] is True for b in bindings)
                  if bindings and all(b["currentApplicable"] is not None for b in bindings) and valid else None)
    if valid and any(b["currentApplicable"] is False for b in bindings):
        applicable = False
    code = code if type(code) is int else None
    passed = valid and code == 0 and receipt in ("VERIFIED_PASS", "verified")
    state = ("STALE_PASS" if applicable is False else "VERIFIED_PASS" if applicable is True else "UNKNOWN") if passed else (
        "NOT_RUN" if code is None else "FAILED" if code != 0 else "UNKNOWN")
    return {"item": clean(name), "reported": None, "exitCode": code if type(code) is int else None,
            "receipt": {"status": clean(receipt), "source": tier or "coop", "valid": valid},
            "currentApplicable": applicable, "state": state, "bindings": bindings}


def handoff_input_path(root, directory, name=None):
    if name is not None and name.replace("\\", "/").rsplit("/", 1)[-1] != "handoff-input.json":
        raise ContextError("handoff-input-filename-required")
    path = safe_path(root, name) if name is not None else safe_path(directory, "handoff-input.json")
    if path.name != "handoff-input.json":
        raise ContextError("handoff-input-filename-required")
    for entry in (path, *path.parents):
        if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
            raise ContextError("handoff-input-reparse-path")
        if entry == root:
            break
    return path


def request_revision(value):
    # Producers share a task-local monotonic rN counter; arbitrary labels are unordered.
    if not isinstance(value, str) or not re.fullmatch(r"r(?:0|[1-9][0-9]{0,17})", value):
        raise ContextError("handoff-input-revision-contract: expected task-local rN")
    return int(value[1:])


def checkout_paths(names):
    if (not isinstance(names, list) or not 1 <= len(names) <= CHECKOUT_LIMIT
            or any(not isinstance(name, str) or len(name) > 200 or not CHECKOUT_PATH_RE.fullmatch(name)
                   or any(re.search(r"(?i)(?:secret|credential|token|password|private[_-]?key)", part)
                          for part in name.split("/")) for name in names)
            or len({name.casefold() for name in names}) != len(names)):
        raise ContextError("checkout-path-scope")
    return sorted(names)


def git_value(root, *args):
    code, value, _ = run_git(root, list(args), timeout=5)
    if code:
        raise ContextError("checkout-git-unavailable")
    return value


def checkout_revision(root):
    head = git_value(root, "rev-parse", "--verify", "HEAD").strip()
    branch = git_value(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if not GIT_HEAD_RE.fullmatch(head) or not re.fullmatch(r"[A-Za-z0-9_./-]{1,120}", branch):
        raise ContextError("checkout-ref-not-portable")
    return {"head": head, "branch": None if branch == "HEAD" else branch}


def checkout_file_hash(root, name):
    path = safe_path(root, name)
    for entry in (path, *path.parents):
        info = entry.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ContextError("checkout-reparse-path")
        if entry == root:
            break
    if not path.is_file() or path.stat().st_size > CHECKOUT_FILE_LIMIT:
        raise ContextError("checkout-file-unavailable")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read(CHECKOUT_FILE_LIMIT + 1)
        after = os.fstat(stream.fileno())
    if len(raw) > CHECKOUT_FILE_LIMIT or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ContextError("checkout-file-changed")
    return sha(raw)


def capture_checkout(root, names):
    root = Path(root).resolve()
    names = checkout_paths(names)
    if any(os.environ.get(key) for key in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS",
    )):
        raise ContextError("checkout-git-namespace-override")
    # The Desktop injects credential and HTTP policy for Git. Local reads do not use these sections.
    count = os.environ.get("GIT_CONFIG_COUNT", "0")
    if not re.fullmatch(r"[0-9]{1,3}", count) or any(
        not re.fullmatch(r"(?:credential\..+|http\..+|safe\.directory)",
                         os.environ.get(f"GIT_CONFIG_KEY_{index}", "").casefold())
        for index in range(int(count))
    ):
        raise ContextError("checkout-git-config-override")
    if Path(git_value(root, "rev-parse", "--show-toplevel").strip()).resolve() != root:
        raise ContextError("checkout-root-mismatch")
    revision = checkout_revision(root)
    staged = git_value(root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", *names)
    entries = [entry.partition("\t") for entry in staged.split("\0") if entry]
    if (len(entries) != len(names) or sorted(name for _, _, name in entries) != names
            or any(not re.fullmatch(r"100(?:644|755) [0-9a-f]{40,64} 0", meta) for meta, _, _ in entries)):
        raise ContextError("checkout-target-not-tracked-regular-file")
    try:
        files = {name: checkout_file_hash(root, name) for name in names}
    except OSError:
        raise ContextError("checkout-file-unavailable") from None
    if revision != checkout_revision(root):
        raise ContextError("checkout-ref-changed", 10)
    return dict(revision, files=files)


def require_current_checkout(root, expected, targets):
    if (not isinstance(expected, dict) or set(expected) != {"head", "branch", "files"}
            or not isinstance(expected["files"], dict) or checkout_paths(targets) != sorted(expected["files"])
            or any(not isinstance(value, str) or not SHA_RE.fullmatch(value)
                   for value in expected["files"].values())):
        raise ContextError("checkout-target-binding-invalid")
    if capture_checkout(root, targets) != expected:
        raise ContextError("checkout-STALE: refresh selected scope in Desktop", 10)


def handoff_metadata(root, directory, task, name, sources):
    """Project caller-maintained facts; never resolve or execute declared targets."""
    result = {"status": "NOT_PROVIDED", "authority": "DECLARATIVE_ONLY",
              "scope": "TASK_DECLARATION", "ownerApplicability": "UNKNOWN",
              "retryPolicy": "NO_AUTOMATIC_RETRY", "request": None, "denials": []}
    history = []
    previous_binding = None
    try:
        previous_path, previous = load_current(root, task)
    except ContextError as exc:
        if exc.code != 4:
            raise
    else:
        old_facts = previous.get("handoff", {})
        if not isinstance(old_facts, dict) or not isinstance(old_facts.get("denials", []), list):
            raise ContextError("handoff-history-invalid")
        history = old_facts.get("denials", [])
        previous_binding = old_facts.get("requestBinding")
        if previous_binding is None and old_facts.get("request") is not None:
            old_request = old_facts["request"]
            if not isinstance(old_request, dict):
                raise ContextError("handoff-history-invalid")
            revision = old_request.get("revision")
            previous_binding = {"revision": revision, "revisionSequence": request_revision(revision),
                                "sourceRefSha256": None, "requestSha256": None, "scope": "TASK_DECLARATION"}
        if previous_binding is not None:
            if (not isinstance(previous_binding, dict)
                    or set(previous_binding) != {"revision", "revisionSequence", "sourceRefSha256", "requestSha256", "scope"}
                    or type(previous_binding["revisionSequence"]) is not int
                    or request_revision(previous_binding["revision"]) != previous_binding["revisionSequence"]
                    or previous_binding["scope"] not in ("TASK_DECLARATION", "CHECKOUT_DECLARATION")
                    or any(value is not None and (not isinstance(value, str) or not SHA_RE.fullmatch(value))
                           for value in (previous_binding["sourceRefSha256"], previous_binding["requestSha256"]))):
                raise ContextError("handoff-history-binding-invalid")
            # Preserve only the sequence/digest watermark, never prior request permissions.
            result["requestBinding"] = dict(previous_binding)
        result["denials"] = list(history)
        if history:
            result["denialHistory"] = {"revision": previous_path.name, "factsSha256": sha(encoded(history))}
    path = handoff_input_path(root, directory, name)
    relative = path.relative_to(root).as_posix() if name is not None else "handoff-input.json"
    if clean(relative) != relative:
        raise ContextError("handoff-input-path-not-exportable")
    input_binding = {"origin": "project" if name is not None else "task", "path": relative,
                     "sha256": None, "absent": True}
    result["inputBinding"] = input_binding
    try:
        with path.open("rb") as stream:
            raw = stream.read(JSON_LIMIT + 1)
    except FileNotFoundError:
        if name is None:
            return result
        raise ContextError("handoff-input-missing") from None
    except OSError:
        raise ContextError("handoff-input-unreadable") from None
    if len(raw) > JSON_LIMIT:
        raise ContextError("handoff-input-size-cap")
    input_binding.update(sha256=sha(raw), absent=False)
    try:
        def unique_object(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("duplicate key")
                value[key] = item
            return value
        value = json.loads(raw, object_pairs_hook=unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError):
        raise ContextError("handoff-input-invalid-json") from None

    def fields(item, expected):
        if not isinstance(item, dict) or set(item) != set(expected):
            raise ContextError("handoff-input-fields")

    def text(item):
        if not isinstance(item, str) or not item.strip() or len(item) > 240:
            raise ContextError("handoff-input-text-bounds")
        return clean(item)

    def texts(items):
        if not isinstance(items, list) or len(items) > 20:
            raise ContextError("handoff-input-list-bounds")
        return [text(item) for item in items]

    schema = value.get("schemaVersion") if isinstance(value, dict) else None
    bound = schema == HANDOFF_SCHEMAS[1]
    fields(value, ("schemaVersion", "taskId", "request", "denials") + (("checkout",) if bound else ()))
    if schema not in HANDOFF_SCHEMAS or value["taskId"] != task:
        raise ContextError("handoff-input-task-or-schema-mismatch")
    request = value["request"]
    scalar_fields = ("sourceRef", "revision", "summary", "role")
    list_fields = ("targets", "allowedActions", "excludedActions", "prerequisites")
    fields(request, scalar_fields + list_fields)
    result["request"] = {key: text(request[key]) for key in scalar_fields}
    result["request"].update({key: texts(request[key]) for key in list_fields})
    if bound:
        require_current_checkout(root, value["checkout"], request["targets"])
        result["checkout"] = value["checkout"]
    fingerprint = [request, value["checkout"]] if bound else request
    current_binding = {"revision": request["revision"], "revisionSequence": request_revision(request["revision"]),
                       "sourceRefSha256": sha(encoded(request["sourceRef"])),
                       "requestSha256": sha(encoded(fingerprint)),
                       "scope": "CHECKOUT_DECLARATION" if bound else "TASK_DECLARATION"}
    if previous_binding is not None:
        if not bound and previous_binding["scope"] == "CHECKOUT_DECLARATION":
            raise ContextError("handoff-input-checkout-required")
        if current_binding["revisionSequence"] < previous_binding["revisionSequence"]:
            raise ContextError("handoff-input-STALE: task revision regressed")
        if (current_binding["revisionSequence"] == previous_binding["revisionSequence"]
                and (current_binding["requestSha256"] != previous_binding["requestSha256"]
                     or current_binding["sourceRefSha256"] != previous_binding["sourceRefSha256"])):
            raise ContextError("handoff-input-CONFLICT: same task revision has different or unbound content")
    result["requestBinding"] = current_binding
    denials = value["denials"]
    if not isinstance(denials, list) or len(denials) > 20:
        raise ContextError("handoff-input-denial-bounds")
    result["denials"] = []
    for denial in denials + history:
        fields(denial, ("action", "target", "reasonCode", "state", "executionState", "completed",
                        "independentWork", "resumeEvidence", "httpStatus"))
        if denial["state"] not in ("DENIED", "PENDING", "OUTCOME_UNKNOWN"):
            raise ContextError("handoff-input-denial-state")
        if denial["executionState"] not in ("NOT_RUN", "FAILED", "UNKNOWN"):
            raise ContextError("handoff-input-execution-state")
        status = denial["httpStatus"]
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            raise ContextError("handoff-input-http-status")
        row = {key: text(denial[key]) for key in ("action", "target", "reasonCode", "state", "executionState")}
        row.update({key: texts(denial[key]) for key in ("completed", "independentWork", "resumeEvidence")})
        row["httpStatus"] = status
        if row not in result["denials"]:
            result["denials"].append(row)
    if len(result["denials"]) > 20:
        raise ContextError("handoff-input-denial-history-bounds")
    result["status"] = "RECORDED"
    sources.append({"path": "handoff-input/" + input_binding["origin"] + "/" + relative,
                    "sha256": sha(raw), "bytes": len(raw), "state": "read"})
    return result


def handoff_freshness(root, task, document):
    """Check only recorded metadata bytes/absence; owner and user-request authority stay unknown."""
    result = {"state": "UNKNOWN", "scope": "RECORDED_INPUT_BYTES", "ownerApplicability": "UNKNOWN"}
    facts = document.get("handoff", {})
    binding_data = facts.get("inputBinding") if isinstance(facts, dict) else None
    if not isinstance(binding_data, dict) or set(binding_data) != {"origin", "path", "sha256", "absent"}:
        return result
    try:
        root, _, _, directory = locations(root, task)
        origin, name = binding_data["origin"], binding_data["path"]
        if origin not in ("task", "project") or not isinstance(name, str) or clean(name) != name:
            return result
        if origin == "task" and name != "handoff-input.json":
            return result
        expected = binding_data["sha256"]
        absent = binding_data["absent"]
        if type(absent) is not bool or (absent and expected is not None) or (not absent and (not isinstance(expected, str) or not SHA_RE.fullmatch(expected))):
            return result
        path = handoff_input_path(root, directory, name if origin == "project" else None)
        try:
            with path.open("rb") as stream:
                raw = stream.read(JSON_LIMIT + 1)
        except FileNotFoundError:
            result["state"] = "FRESH" if absent else "STALE"
        else:
            result["state"] = "FRESH" if not absent and len(raw) <= JSON_LIMIT and sha(raw) == expected else "STALE"
        if "checkout" in facts:
            result["scope"] = "RECORDED_INPUT_AND_CHECKOUT"
            try:
                require_current_checkout(root, facts["checkout"], facts["request"]["targets"])
            except (ContextError, KeyError, TypeError):
                result["state"] = "STALE"
    except (OSError, ContextError, ValueError, TypeError):
        pass
    return result


def collect(root, task, checkpoint_root=None, coop_store=None, handoff_input=None):
    root, base, handoff, directory = locations(root, task)
    sources, rows = [], []
    counts = dict.fromkeys(("missing", "unreadable", "unknown", "oversize", "eventsOmitted", "receiptsOmitted"), 0)
    journal = read_doc(directory / "journal.json", "journal/journal.json", sources, counts)
    if journal and (journal.get("taskId") != task or journal.get("schemaVersion") != "awx.work_journal.v1"):
        counts["unknown"] += 1
        journal = None
    journal = journal or {}
    handoff_facts = handoff_metadata(root, directory, task, handoff_input, sources)
    events = journal.get("events", [])
    if not isinstance(events, list):
        counts["unknown"] += 1
        events = []
    counts["eventsOmitted"] = max(0, len(events) - EVENT_LIMIT)
    selected_events = events[-EVENT_LIMIT:]
    event_views = []
    for event in reversed(selected_events):
        if not isinstance(event, dict):
            counts["unknown"] += 1
            continue
        text = clean(event.get("text"))
        event_views.append({"at": clean(event.get("at")), "kind": clean(event.get("kind")), "text": text})
        if event.get("kind") == "verify" or re.search(r"\b(PASS|FAIL|NOT_RUN)\b", text):
            reported = "PASS" if re.search(r"\bPASS\b", text) else "FAIL" if re.search(r"\bFAIL\b", text) else text
            rows.append({"item": text, "reported": reported, "exitCode": None, "receipt": None,
                         "currentApplicable": None, "state": "NOT_RUN", "bindings": []})

    store = Path(coop_store) if coop_store else handoff / "coop-verify"
    state = read_doc(store / "state.json", "coop/state.json", sources, counts) or {}
    tickets = state.get("tickets", {})
    if not isinstance(tickets, dict):
        tickets = {}
        counts["unknown"] += 1
    matching = [(key, t) for key, t in tickets.items()
                if isinstance(t, dict) and t.get("taskId") == task and t.get("ticketId") == key]
    counts["receiptsOmitted"] = max(0, len(matching) - RECEIPT_LIMIT)
    for key, ticket in sorted(matching, key=lambda pair: str(pair[1].get("updatedAtUtc", "")), reverse=True)[:RECEIPT_LIMIT]:
        try:
            receipt_path = safe_path(store, ticket.get("receiptPath", ""))
        except ContextError:
            counts["unknown"] += 1
            continue
        receipt = read_doc(receipt_path, "coop/" + ticket["receiptPath"], sources, counts)
        if not receipt:
            continue
        before, after = receipt.get("inputManifestBefore", {}), receipt.get("inputManifestAfter", {})
        entries = after.get("entries", []) if isinstance(after, dict) else []
        valid = (receipt.get("ticketId") == key and receipt.get("cwd") == str(root)
                 and receipt.get("schemaVersion") == "awx.coop-verify.v1.receipt"
                 and isinstance(before, dict) and isinstance(after, dict) and isinstance(entries, list)
                 and isinstance(ticket.get("verifyCommand"), list) and bool(ticket["verifyCommand"])
                 and receipt.get("verifyCommand") == ticket["verifyCommand"])
        if valid:
            for manifest in (before, after):
                valid = valid and manifest.get("manifestSha256") == sha(json.dumps(manifest.get("entries"), sort_keys=True, ensure_ascii=True).encode())
            valid = valid and before.get("manifestSha256") == after.get("manifestSha256") and not receipt.get("interferingWriters")
        bindings = [binding(root, e.get("path", ""), e.get("sha256"), e.get("missing") is True)
                    for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
        valid = valid and len(bindings) == len(entries) and not any(e.get("truncated") for e in entries if isinstance(e, dict))
        scope = ticket.get("scope", [])
        scope = [s.replace("\\", "/").rstrip("/").casefold() for s in scope if isinstance(s, str)] if isinstance(scope, list) else []
        valid = bool(valid and scope and all(any(
            b["path"].casefold() == s or b["path"].casefold().startswith(s + "/") or s == "."
            for s in scope) for b in bindings))
        if not valid:
            counts["unknown"] += 1
        rows.append(evidence_row(root, key, receipt.get("verdict"), receipt.get("exitCode"), bindings, valid))

    checkpoint_directory = Path(checkpoint_root or os.environ.get("AWX_TASK_CONTEXT_CHECKPOINT_ROOT", directory))
    decision = read_doc(directory / "decision.json", "journal/decision.json", sources, counts) or {}
    expected_goal = decision.get("goalId", task)
    if not checkpoint_directory.is_dir():
        counts["unreadable"] += 1
        sources.append({"path": "checkpoints/", "state": "unreadable"})
    else:
        # Only the selected task subtree; skip derived context and byte backups.
        checkpoint_limit = max(0, RECEIPT_LIMIT - min(len(matching), RECEIPT_LIMIT))
        found = []
        for parent, dirs, files in os.walk(checkpoint_directory, followlinks=False):
            dirs[:] = [d for d in dirs if d not in ("context", "before", "preimage") and not Path(parent, d).is_symlink()]
            if "checkpoint.json" in files:
                found.append(Path(parent) / "checkpoint.json")
                if len(found) > checkpoint_limit:
                    counts["receiptsOmitted"] += 1
                    break
        for path in found[:checkpoint_limit]:
            label = "checkpoints/" + path.relative_to(checkpoint_directory).as_posix()
            checkpoint = read_doc(path, label, sources, counts)
            manifest = read_doc(path.parent / "manifest.json", label.replace("checkpoint.json", "manifest.json"), sources, counts)
            if not checkpoint or not manifest:
                continue
            manifest_decision = manifest.get("decision")
            valid = (isinstance(manifest_decision, dict) and checkpoint.get("goalId") == expected_goal
                     and manifest_decision.get("goalId") == expected_goal
                     and manifest.get("root") == str(root) and manifest.get("version") == 1
                     and checkpoint.get("manifestSha256") == sources[-1].get("sha256"))
            if not valid:
                counts["unknown"] += 1
                continue
            postimages = checkpoint.get("postimages", {})
            targets = manifest.get("targets", [])
            valid = isinstance(postimages, dict) and isinstance(targets, list)
            if not valid:
                counts["unknown"] += 1
                continue
            valid = set(postimages) == {t.get("path") for t in targets if isinstance(t, dict)}
            bindings = [binding(root, name, value, value is None) for name, value in postimages.items()]
            rows.append(evidence_row(root, label, checkpoint.get("status"), checkpoint.get("verificationExitCode"),
                                     bindings, valid, checkpoint.get("verificationEvidenceMode", "checkpoint")))

    stale = sorted({b["path"] for r in rows for b in r["bindings"] if b["currentApplicable"] is False})
    result = {"schemaVersion": "awx.task-context.v1", "taskId": task,
              "projectRoot": {"alias": "project", "sha256": sha(str(root).encode())},
              "goal": clean(journal.get("purpose")), "taskStatus": clean(journal.get("status", "unknown")),
              "builtAtUtc": datetime.now(timezone.utc).isoformat(), "events": event_views,
              "state": "STALE_PASS" if any(r["state"] == "STALE_PASS" for r in rows) else "EVIDENCE_ONLY",
              "verification": rows, "sources": sources, "counts": counts, "handoff": handoff_facts,
              "handoffFreshness": {"state": "SNAPSHOT_ONLY", "scope": "RECORDED_INPUT_BYTES", "ownerApplicability": "UNKNOWN"},
              "truncated": any(counts[k] for k in ("oversize", "eventsOmitted", "receiptsOmitted")),
              "nextCheck": stale or ["Run the task's focused verification; reported text alone is not proof."],
              "warnings": ["Dirty/foreign lease state: not_observed; inspect ownership before editing."]}
    return result


def markdown(result):
    events = result["events"]
    last = events[0]["at"] if events else ""
    try:
        last = datetime.fromisoformat(last.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=9))).isoformat()
    except ValueError:
        last = "unknown"
    lines = ["# Current goal", result["goal"] or "unknown", "", "## Status",
             result["taskStatus"] + "; last event KST: " + last,
             "Evidence state: " + result["state"], "", "## Verification",
             "| Item | reported | exitCode | receipt | currentApplicable |",
             "|---|---|---|---|---|"]
    for row in result["verification"]:
        receipt = row["receipt"]
        lines.append("| " + " | ".join(str(v) for v in (
            clean(row["item"]), row["reported"], row["exitCode"],
            receipt["status"] if receipt else None, row["currentApplicable"])) + " |")
    lines += ["", "## STALE and failure history"]
    repeated = {}
    for row in result["verification"]:
        if row["state"] in ("STALE_PASS", "FAILED") or row["reported"] == "FAIL":
            key = (row["item"], row["state"])
            repeated[key] = repeated.get(key, 0) + 1
    lines += [f"- {clean(key[0])}: {key[1]}; attempts={count}" for key, count in repeated.items()]
    handoff = result.get("handoff", {})
    lines += ["", "## Request and denial facts", "DECLARATIVE_ONLY; NO_AUTOMATIC_RETRY",
              "Caller-recorded context; verify the current request separately. No permission is granted.",
              "Denials do not authorize an alternate path or command. UNKNOWN requires a permitted state check first.",
              "scope=TASK_DECLARATION; ownerApplicability=UNKNOWN; owner isolation NOT_RUN",
              "Input freshness: " + result.get("handoffFreshness", {}).get("state", "UNKNOWN") + "; recorded bytes only, not latest user authority."]
    if handoff.get("request"):
        for key, value in handoff["request"].items():
            lines.append("- " + key + ": " + ("; ".join(value) if isinstance(value, list) else value))
    else:
        lines.append("- request: NOT_PROVIDED")
    for denial in handoff.get("denials", []):
        lines.append("- denial: " + json.dumps(denial, ensure_ascii=False, sort_keys=True))
    lines += ["", "## Next check"] + ["- " + clean(s) for s in result["nextCheck"]]
    lines += ["", "## Warnings"] + ["- " + clean(s) for s in result["warnings"]]
    lines += ["- truncated=" + str(result["truncated"]).lower() + "; counts=" + json.dumps(result["counts"], sort_keys=True)]
    lines += ["", "## Sources"]
    lines += ["- " + s["path"] + " " + s.get("sha256", s["state"])[:12] for s in result["sources"]]
    return "\n".join(lines) + "\n"


def bounded(result):
    unique = {}
    for row in result["verification"]:
        for item in row.pop("bindings"):
            item["id"] = sha(encoded([item["path"], item["sha256"], item["absent"]]))
            row.setdefault("bindingIds", []).append(item["id"])
            unique[(item["path"], item["sha256"], item["absent"])] = item
    bindings = list(unique.values())
    result["counts"]["bindingsOmitted"] = max(0, len(bindings) - 128)
    result["bindings"] = bindings[:128]
    result["truncated"] |= bool(result["counts"]["bindingsOmitted"])
    for key in ("events", "verification", "sources", "nextCheck"):
        result["counts"].setdefault(key + "Omitted", 0)
    # Remove oldest projections until BOTH serialized limits fit. Originals stay untouched.
    while len(encoded(result)) > JSON_LIMIT or len(markdown(result).encode("utf-8")) > MD_LIMIT:
        key = next((k for k in ("events", "verification", "sources", "nextCheck")
                    if len(result[k]) > (1 if k == "nextCheck" else 0)), None)
        if key is None:
            result["counts"]["bindingsOmitted"] += len(result["bindings"])
            result["bindings"] = []
            break
        result[key].pop()
        result["counts"][key + "Omitted"] += 1
        result["truncated"] = True
    if len(encoded(result)) > JSON_LIMIT or len(markdown(result).encode("utf-8")) > MD_LIMIT:
        # Do not silently discard caller scope or denial facts to fit the projection.
        raise ContextError("context-budget-exceeded")
    return result


def _write_file(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def validate_revision(directory, manifest):
    if not isinstance(manifest, dict) or set(manifest.get("files", {})) != {"context.json", "context.md", "sources.json"}:
        raise ContextError("CORRUPT", 20)
    for name, item in manifest["files"].items():
        path = safe_path(directory, name)
        limit = MD_LIMIT if name == "context.md" else JSON_LIMIT if name == "context.json" else JOURNAL_LIMIT
        if path.stat().st_size > limit:
            raise ContextError("CORRUPT", 20)
        raw = path.read_bytes()
        if len(raw) != item.get("bytes") or sha(raw) != item.get("sha256"):
            raise ContextError("CORRUPT", 20)


def previous_relay_revision(root, task, result):
    """Reuse an identical bound import while holding the existing build lock."""
    if "checkout" not in result["handoff"]:
        return None
    try:
        _, previous = load_current(root, task)
    except ContextError as exc:
        if exc.code == 4:
            return None
        raise

    def comparable(document):
        payload = {key: value for key, value in document.items() if key != "builtAtUtc"}
        payload["handoff"] = {key: value for key, value in payload["handoff"].items() if key != "denialHistory"}
        return payload

    return previous if comparable(result) == comparable(previous) else None


def publish(root, task, collect_result):
    directory = locations(root, task)[3]
    context = safe_path(directory, "context")
    context.mkdir(parents=True, exist_ok=True)
    lock = context / ".build.lock"
    # Windows owns deletion for the lifetime of this handle, including a crash.
    # CREATE_EXCLUSIVE still preserves pre-existing/legacy owners unchanged.
    temporary_flag = getattr(os, "O_TEMPORARY", 0)
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary_flag, 0o600)
    except FileExistsError:
        # Unknown or dead owners are never removed blindly; no age-based stealing.
        raise ContextError("BUSY: inspect the lock owner PID before recovery", 3)
    lock_owner = encoded({"pid": os.getpid(), "nonce": uuid.uuid4().hex})
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(lock_owner)
        result = collect_result()
        facts = result["handoff"]
        if "checkout" in facts:
            previous = previous_relay_revision(root, task, result)
            if previous is not None:
                if handoff_freshness(root, task, result)["state"] != "FRESH":
                    raise ContextError("handoff-input-changed-before-publish", 10)
                return previous
        numbers = [int(p.name[1:]) for p in context.iterdir() if re.fullmatch(r"r[0-9]{6}", p.name)]
        number = max(numbers, default=0) + 1
        if number > 999999:
            raise ContextError("revision-limit")
        revision = f"r{number:06d}"
        temporary = context / (".tmp-" + uuid.uuid4().hex)
        temporary.mkdir()
        artifacts = {"context.json": encoded(result), "context.md": markdown(result).encode("utf-8"),
                     "sources.json": encoded({"sources": result["sources"], "bindings": result["bindings"],
                                              "bindingCoverageIncomplete": bool(result["counts"]["bindingsOmitted"])})}
        manifest = {"schemaVersion": "awx.task-context.manifest.v1", "taskId": task,
                    "files": {name: {"bytes": len(raw), "sha256": sha(raw)} for name, raw in artifacts.items()}}
        for name, raw in artifacts.items():
            _write_file(temporary / name, raw)
        manifest_bytes = encoded(manifest)
        _write_file(temporary / "manifest.json", manifest_bytes)
        validate_revision(temporary, manifest)
        temporary.rename(context / revision)
        pointer = context / (".current-" + uuid.uuid4().hex + ".tmp")
        _write_file(pointer, encoded({"revision": revision, "manifestSha256": sha(manifest_bytes)}))
        if "checkout" in facts and handoff_freshness(root, task, result)["state"] != "FRESH":
            pointer.unlink()
            raise ContextError("handoff-input-changed-before-publish", 10)
        os.replace(pointer, context / "current.json")
        return result
    finally:
        try:
            if not temporary_flag and lock.exists() and lock.read_bytes() == lock_owner:
                lock.unlink()
        finally:
            os.close(fd)


def build(root, task, dry_run=False, **kwargs):
    collect_result = lambda: bounded(collect(root, task, **kwargs))
    return collect_result() if dry_run else publish(root, task, collect_result)

def load_current(root, task):
    directory = locations(root, task)[3] / "context"
    pointer_path = directory / "current.json"
    if not pointer_path.exists():
        raise ContextError("No context; run build --task " + task, 4)
    try:
        if pointer_path.stat().st_size > JSON_LIMIT:
            raise ContextError("CORRUPT", 20)
        pointer = json.loads(pointer_path.read_bytes())
        revision = pointer["revision"]
        if not isinstance(revision, str) or not re.fullmatch(r"r[0-9]{6}", revision):
            raise ContextError("CORRUPT", 20)
        path = safe_path(directory, revision)
        manifest_path = safe_path(path, "manifest.json")
        if manifest_path.stat().st_size > JSON_LIMIT:
            raise ContextError("CORRUPT", 20)
        raw = manifest_path.read_bytes()
        manifest = json.loads(raw)
        if sha(raw) != pointer["manifestSha256"] or manifest.get("taskId") != task:
            raise ContextError("CORRUPT", 20)
        validate_revision(path, manifest)
        document = json.loads((path / "context.json").read_bytes())
        if document["taskId"] != task or document["projectRoot"]["sha256"] != sha(str(Path(root).resolve()).encode()):
            raise ContextError("CORRUPT", 20)
        return path, document
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ContextError) as exc:
        if isinstance(exc, ContextError) and exc.code == 4:
            raise
        raise ContextError("CORRUPT", 20) from None


def verify(root, task):
    try:
        path, document = load_current(root, task)
        sources = json.loads((path / "sources.json").read_bytes())
        bindings = sources["bindings"]
        if not isinstance(bindings, list):
            raise ValueError()
        checks = [binding(Path(root).resolve(), b["path"], b["sha256"], b["absent"]) for b in bindings]
        stale = sorted({b["path"] for b in checks if b["currentApplicable"] is not True})
        target_state = "STALE" if stale or sources.get("bindingCoverageIncomplete") else "FRESH"
        metadata = handoff_freshness(root, task, document)
        state = "FRESH" if target_state == "FRESH" and metadata["state"] == "FRESH" else "STALE"
        return {"state": state, "exitCode": 10 if state == "STALE" else 0, "changed": stale,
                "targetState": target_state, "handoffFreshness": metadata,
                "scope": "revision-integrity-recorded-target-hashes-and-handoff-input-bytes; not task completion or owner/request authority"}
    except (ContextError, OSError, ValueError, KeyError, TypeError):
        return {"state": "CORRUPT", "exitCode": 20, "changed": []}


def refresh_pass(row, applicability):
    if row["state"] not in ("VERIFIED_PASS", "STALE_PASS"):
        return row
    if False in applicability:
        return dict(row, state="STALE_PASS", currentApplicable=False)
    if applicability and all(value is True for value in applicability):
        return dict(row, state="VERIFIED_PASS", currentApplicable=True)
    return dict(row, state="UNKNOWN", currentApplicable=None)


def current_view(root, task, document):
    checks = {entry["id"]: binding(Path(root).resolve(), entry["path"], entry["sha256"], entry["absent"])
              for entry in document["bindings"]}
    rows = [refresh_pass(row, [checks.get(key, {}).get("currentApplicable") for key in row.get("bindingIds", [])])
            for row in document["verification"]]
    stale = sorted({item["path"] for item in checks.values() if item["currentApplicable"] is False})
    state = "STALE_PASS" if any(row["state"] == "STALE_PASS" for row in rows) else "EVIDENCE_ONLY"
    # Stored revisions remain immutable snapshots. Only the live view gets current labels.
    current_checks = stale or ["Run the task's focused verification; reported text alone is not proof."]
    refreshed = [dict(entry, currentApplicable=checks[entry["id"]]["currentApplicable"]) for entry in document["bindings"]]
    return dict(document, verification=rows, bindings=refreshed, state=state, nextCheck=current_checks,
                handoffFreshness=handoff_freshness(root, task, document))


def relay_card(root, task, targets):
    locations(root, task)
    checkout = capture_checkout(root, targets)
    card = {"schemaVersion": "awx.task-context-relay.v1", "taskId": task,
            "checkout": checkout, "authority": "ADVISORY_ONLY", "delivery": "LOCAL_ARTIFACT",
            "request": None, "verification": None}
    try:
        revision, document = load_current(root, task)
    except ContextError as exc:
        if exc.code != 4:
            raise
        require_current_checkout(root, checkout, targets)
        return card
    facts = document["handoff"]
    request = facts.get("requestBinding")
    accepted_checkout = facts.get("checkout")
    if (facts.get("status") == "RECORDED" and request and isinstance(accepted_checkout, dict)
            and set(accepted_checkout["files"]) == set(checkout["files"])):
        card["request"] = {key: request[key] for key in ("revision", "requestSha256")}
        card["request"]["freshness"] = ("FRESH" if accepted_checkout == checkout
                                         and handoff_freshness(root, task, document)["state"] == "FRESH" else "STALE")
    counts = dict.fromkeys(("VERIFIED_PASS", "STALE_PASS", "FAILED", "NOT_RUN", "UNKNOWN"), 0)
    # Only receipt rows whose complete declared input scope is in this card are exportable.
    bindings = {entry["id"]: entry for entry in document["bindings"]}
    for row in document["verification"]:
        ids = row.get("bindingIds", [])
        if ids and all(bindings.get(key, {}).get("path") in checkout["files"] for key in ids):
            applicable = [checkout["files"][bindings[key]["path"]] == bindings[key]["sha256"] for key in ids]
            counts[refresh_pass(row, applicable)["state"]] += 1
    card["verification"] = {"revision": revision.name, "contextSha256": sha(encoded(document)),
                            "scopedCounts": counts, "incomplete": document["truncated"]}
    require_current_checkout(root, checkout, targets)
    return card


def list_contexts(root, since_hours=None, limit=20):
    if limit <= 0:
        return []
    limit = min(limit, 200)
    base = locations(root)[1]
    cutoff = (datetime.now(timezone.utc).timestamp() - since_hours * 3600
              if since_hours is not None else float("-inf"))
    def hints():
        if not base.is_dir():
            return
        with os.scandir(base) as entries:
            for item in entries:
                if not item.is_dir(follow_symlinks=False) or not TASK_RE.fullmatch(item.name):
                    continue
                pointer = Path(item.path) / "context/current.json"
                try:
                    timestamp = pointer.stat().st_mtime
                    if timestamp >= cutoff and pointer.stat().st_size <= JSON_LIMIT:
                        yield timestamp, item.name, pointer
                except OSError:
                    continue
    rows = []
    for stamp, task, path in heapq.nlargest(limit, hints()):
        try:
            pointer = json.loads(path.read_bytes())
            revision = pointer.get("revision")
            if isinstance(revision, str) and re.fullmatch(r"r[0-9]{6}", revision):
                rows.append({"taskId": task, "revision": revision, "modifiedAt": stamp})
        except (OSError, ValueError, AttributeError):
            continue
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=os.environ.get("AWX_ROOT", str(Path(__file__).resolve().parents[1])))
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("build", "show", "verify", "list", "relay"):
        sub = commands.add_parser(action)
        sub.add_argument("--root", default=argparse.SUPPRESS)
        sub.add_argument("--json", action="store_true")
        if action != "list":
            sub.add_argument("--task", required=True)
        if action == "build":
            sub.add_argument("--dry-run", action="store_true")
            sub.add_argument("--checkpoint-root", help="Explicit selected task checkpoint directory (AWX_TASK_CONTEXT_CHECKPOINT_ROOT)")
            sub.add_argument("--coop-store")
            sub.add_argument("--handoff-input", help="Repo-relative handoff-input.json; caller-recorded facts only. Default: selected task directory")
        if action == "list":
            sub.add_argument("--since-hours", type=float)
            sub.add_argument("--limit", type=int, default=20)
        if action == "relay":
            sub.add_argument("--path", action="append", required=True,
                             help="Explicit tracked repository-relative file (repeat for each target)")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            result = build(args.root, args.task, dry_run=args.dry_run,
                           checkpoint_root=args.checkpoint_root, coop_store=args.coop_store,
                           handoff_input=args.handoff_input)
            print(encoded(result).decode("utf-8").rstrip() if args.json else markdown(result), end="\n" if args.json else "")
        elif args.command == "show":
            _, document = load_current(args.root, args.task)
            display = current_view(args.root, args.task, document)
            sys.stdout.write(encoded(display).decode("utf-8") if args.json else markdown(display))
        elif args.command == "relay":
            sys.stdout.write(encoded(relay_card(args.root, args.task, args.path)).decode("utf-8"))
        elif args.command == "verify":
            result = verify(args.root, args.task)
            print(json.dumps(result, ensure_ascii=True) if args.json else result["state"])
            return result["exitCode"]
        else:
            print(json.dumps(list_contexts(args.root, args.since_hours, args.limit), ensure_ascii=True))
        return 0
    except ContextError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        print("task-context: unreadable input or invalid metadata", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
