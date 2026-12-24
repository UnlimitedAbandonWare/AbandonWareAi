"""Prepare and restore immutable, commit-bound Orchestra memories for Desktop and GPT Pro."""

import argparse
import hashlib
import json
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from codex_git_inspect import Denied, experience_secret, normalize_paths, run_git
from orchestra_signal import SignalError, blank_signal, signal_lock, validate_signal, write_signal

FORMAT = "awx.orchestra-git-memory.v1"
STORE = Path("data/agent-handoff/orchestra")
AGENTS = ("codex", "gptpro")
MAX_RECORD = 32 * 1024
HEX = {12: re.compile(r"[0-9a-f]{12}"), 40: re.compile(r"[0-9a-f]{40}"),
       64: re.compile(r"[0-9a-f]{64}")}
TEXT_LISTS = ("requirements", "decisions", "changes", "checks", "openItems", "owners")
REQUIRED = {"phase", "sender", "recipient", "baseCommit", "sourceCommit", "files", "next"}
PRIVATE = re.compile(r"(?i)(?:\b[a-z]:[\\/]|\\\\|\b(?:session|thread|run)[_-]?id\s*[:=]|"
                     r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://[^\s/@]+:[^\s/@]+@|"
                     r"https?://(?:www\.)?(?:chatgpt\.com|chat\.openai\.com)/(?:share|c)/|"
                     r"(?<![\w:/])/(?:home|Users|private|tmp|var/tmp)/)")


@dataclass(frozen=True)
class Scope:
    repository: str
    branch: str
    task: str

    def fields(self):
        return {"repository": self.repository, "branch": self.branch, "task": self.task}


def require(condition, reason):
    if not condition:
        raise SignalError(reason)


def is_hex(value, size):
    return isinstance(value, str) and HEX[size].fullmatch(value) is not None


def safe_text(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 500 and len(value) <= 500
            and not any(ord(ch) < 32 for ch in value)
            and not PRIVATE.search(value) and not experience_secret(value), "unsafe-memory-text")


def json_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate-json-key")
            result[key] = value
        return result

    require(0 < len(raw) <= MAX_RECORD, "memory-size-invalid")
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise SignalError("memory-json-invalid") from None
    require(isinstance(result, dict), "memory-object-required")
    return result


def git(root, *args):
    return run_git(root, ["--no-replace-objects", "--no-lazy-fetch", *args])


def git_bytes(root, reason, *args):
    result = git(root, *args)
    require(result.returncode == 0, reason)
    return result.stdout


def assert_scope(root, scope):
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", scope.repository)
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", scope.task),
            "memory-scope-invalid")
    require(git(root, "check-ref-format", "refs/heads/" + scope.branch).returncode == 0,
            "memory-branch-invalid")
    url = git_bytes(root, "repository-unverified", "config", "--get", "remote.origin.url").strip()
    match = re.fullmatch(rb"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                         rb"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?", url)
    require(match and match[1].decode().lower() == scope.repository.lower(),
            "repository-mismatch")
    branch = git_bytes(root, "branch-unverified", "symbolic-ref", "--quiet", "--short", "HEAD")
    require(branch.decode("utf-8").strip() == scope.branch, "branch-mismatch")


def assert_commit(root, sha, reason):
    require(is_hex(sha, 40), "full-commit-sha-required")
    resolved = git_bytes(root, reason, "rev-parse", "--verify", sha + "^{commit}").strip()
    require(resolved == sha.encode(), reason)


def ancestor(root, older, newer):
    code = git(root, "merge-base", "--is-ancestor", older, newer).returncode
    require(code in (0, 1), "source-ancestry-unavailable")
    return code == 0


def source_blobs(root, commit, paths):
    raw = git_bytes(root, "cannot-read-commit-tree", "ls-tree", "-z", commit, "--", *paths)
    found = {}
    for entry in raw.split(b"\0"):
        if entry:
            metadata, path = entry.decode("utf-8").split("\t", 1)
            mode, kind, oid = metadata.split()
            if kind == "blob" and mode in ("100644", "100755"):
                found[path] = oid
    return found


def assert_files(files):
    require(isinstance(files, dict) and 0 < len(files) <= 32, "memory-files-invalid")
    for path, oid in files.items():
        require(re.fullmatch(r"[\w./-]{1,220}", path) and
                not any(part in ("", ".", "..") for part in path.split("/")) and
                not path.lower().startswith(("data/", "var/", "scratch/")) and is_hex(oid, 40),
                "memory-file-invalid")
        try:
            require(normalize_paths([path]) == [path], "memory-file-invalid")
        except Denied:
            raise SignalError("memory-file-invalid") from None


def verify_source(root, document):
    base, source = document["baseCommit"], document["sourceCommit"]
    assert_commit(root, base, "base-commit-unavailable")
    assert_commit(root, source, "source-commit-unavailable")
    require(ancestor(root, base, source), "base-source-history-mismatch")
    files = document["files"]
    paths = sorted(files)
    require(source_blobs(root, source, paths) == files, "source-blob-mismatch")
    return source, files, paths


def source_status(root, document):
    source, files, paths = verify_source(root, document)
    head = git_bytes(root, "head-unavailable", "rev-parse", "HEAD").decode().strip()
    if not ancestor(root, source, head) or source_blobs(root, head, paths) != files:
        return "historical-source-scope"
    tracked = git_bytes(root, "source-index-unavailable", "ls-files", "-v", "-z", "--", *paths)
    if (set(tracked.split(b"\0")) != {b"", *(b"H " + p.encode() for p in paths)}
            or git(root, "diff", "--no-ext-diff", "--quiet", "--cached", head, "--", *paths).returncode
            or git(root, "diff", "--no-ext-diff", "--quiet", "--", *paths).returncode
            or git_bytes(root, "head-unavailable", "rev-parse", "HEAD").decode().strip() != head):
        return "historical-source-scope"
    return "current-source-scope"


def check_draft(draft):
    require(isinstance(draft, dict) and REQUIRED <= draft.keys()
            and not (draft.keys() - REQUIRED - set(TEXT_LISTS) - {"parent"}), "memory-fields-invalid")
    require(draft["phase"] in ("handoff", "restored"), "memory-phase-invalid")
    require(draft["sender"] in AGENTS and draft["recipient"] in AGENTS
            and draft["sender"] != draft["recipient"], "direction-mismatch")
    assert_files(draft["files"])
    require(is_hex(draft["baseCommit"], 40) and is_hex(draft["sourceCommit"], 40),
            "full-commit-sha-required")
    safe_text(draft["next"])
    for key in TEXT_LISTS:
        values = draft.get(key, [])
        require(isinstance(values, list) and len(values) <= 12, "memory-list-invalid")
        for value in values:
            safe_text(value)
    if "parent" in draft:
        ref = draft["parent"]
        require(isinstance(ref, dict) and set(ref) == {"id", "sender", "publicationCommit", "sha256"}
                and is_hex(ref["id"], 12) and ref["sender"] in AGENTS
                and is_hex(ref["publicationCommit"], 40) and is_hex(ref["sha256"], 64),
                "parent-reference-invalid")
    if draft["phase"] == "restored":
        require("parent" in draft and draft.get("checks"), "restore-check-required")


def record_path(sender, sid):
    require(sender in AGENTS and is_hex(sid, 12), "memory-locator-invalid")
    return (STORE / "outbox" / sender / (sid + ".json")).as_posix()


def publication_bytes(root, publication, sender, sid, snapshot=None):
    path = record_path(sender, sid)
    require(is_hex(publication, 40), "full-publication-sha-required")
    if snapshot is not None:
        raw, oid = snapshot
        require(0 < len(raw) <= MAX_RECORD and is_hex(oid, 40), "snapshot-invalid")
        actual = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        require(actual == oid, "snapshot-blob-mismatch")
        resolved = git(root, "rev-parse", "--verify", publication + "^{commit}")
        if resolved.returncode == 1 or resolved.returncode == 128:
            return raw, "snapshot-unbound"
        require(resolved.returncode == 0 and resolved.stdout.strip() == publication.encode(),
                "publication-commit-unavailable")
        committed = source_blobs(root, publication, [path]).get(path)
        require(committed, "publication-file-missing")
        require(committed == oid, "publication-blob-mismatch")
        return raw, "git-object"
    assert_commit(root, publication, "publication-commit-unavailable")
    oid = source_blobs(root, publication, [path]).get(path)
    require(oid, "publication-file-missing")
    size = git_bytes(root, "publication-blob-unavailable", "cat-file", "-s", oid)
    require(0 < int(size) <= MAX_RECORD, "memory-size-invalid")
    raw = git_bytes(root, "publication-blob-unavailable", "cat-file", "blob", oid)
    return raw, "git-object"


def legacy_document(sig, notes, scope):
    require(notes.get("repository") == scope.repository and notes.get("branch") == scope.branch
            and notes.get("origin") == sig["from"] == "gptpro", "memory-scope-mismatch")
    event = notes.get("event")
    require(event in ("source_verified", "ack") and notes.get("verification") == "static_only",
            "legacy-memory-format-unknown")
    require(isinstance(notes.get("files"), list)
            and all(isinstance(row, dict) and set(row) == {"path", "blob_sha"}
                    and isinstance(row["path"], str) for row in notes["files"]), "memory-files-invalid")
    files = {row["path"]: row["blob_sha"] for row in notes["files"]}
    assert_files(files)
    require(sorted(sig["files"]) == sorted(files) and len(files) == len(notes["files"]),
            "memory-files-mismatch")
    source = notes.get("source_commit")
    require(is_hex(source, 40) and ("commit=" + source + ";") in sig["summary"]
            and ("event=" + event + ";") in sig["summary"], "legacy-identity-mismatch")
    require((sig.get("parentId") is None if event == "source_verified" else
             is_hex(sig.get("parentId"), 12) and sig["parentId"] == notes.get("in_reply_to")),
            "legacy-parent-mismatch")
    return dict(scope.fields(), phase="legacy-" + event, sender="gptpro", recipient="codex",
                baseCommit=source, sourceCommit=source, files=files)


def decode_record(raw, scope, sender, sid):
    sig = json_object(raw)
    require(not validate_signal(sig) and sig["id"] == sid and sig["from"] == sender
            and sig.get("fromTask") == scope.task and "identityParentId" not in sig,
            "signal-identity-mismatch")
    require(isinstance(sig.get("notes"), str), "memory-notes-required")
    notes = json_object(sig["notes"].encode("utf-8"))
    if notes.get("format") != FORMAT:
        return legacy_document(sig, notes, scope), sig.get("parentId")
    for key, value in scope.fields().items():
        require(notes.get(key) == value, "memory-scope-mismatch")
    draft = {key: value for key, value in notes.items() if key not in {*scope.fields(), "format"}}
    check_draft(draft)
    parent_id = draft.get("parent", {}).get("id")
    require(sig.get("continuation") is True and sig.get("parentId") == parent_id
            and sig.get("summary") == f"git-memory {draft['phase']} {scope.task}"
            and sig.get("kind") == "verify-finding" and sig.get("fromChat") is None
            and draft["sender"] == sender and sorted(sig["files"]) == sorted(draft["files"]),
            "memory-signal-mismatch")
    return notes, parent_id


def check_parent(root, scope, document, parent_id, publication=None, snapshot=None):
    if parent_id is None:
        return "none"
    link = document.get("parent")
    if link is None:
        raw, _ = publication_bytes(root, publication, "gptpro", parent_id, snapshot)
        previous, _ = decode_record(raw, scope, "gptpro", parent_id)
        require(previous["phase"] == "legacy-source_verified"
                and previous["sourceCommit"] == document["sourceCommit"]
                and previous["files"] == document["files"], "legacy-parent-mismatch")
        return "legacy-self-ack"
    raw, evidence = publication_bytes(root, link["publicationCommit"], link["sender"],
                                      parent_id, snapshot)
    require(evidence == "git-object", "parent-publication-unverified")
    require(hashlib.sha256(raw).hexdigest() == link["sha256"], "parent-blob-mismatch")
    previous, _ = decode_record(raw, scope, link["sender"], parent_id)
    verify_source(root, previous)
    require(ancestor(root, previous["sourceCommit"], link["publicationCommit"]),
            "parent-publication-source-mismatch")
    if publication is not None:
        require(ancestor(root, link["publicationCommit"], publication), "publication-history-mismatch")
    require(ancestor(root, previous["sourceCommit"], document["sourceCommit"]),
            "parent-source-history-mismatch")
    if document["phase"] == "restored":
        require(previous["phase"] in ("handoff", "legacy-source_verified")
                and previous["sender"] == document["recipient"]
                and previous["recipient"] == document["sender"]
                and previous["baseCommit"] == document["baseCommit"]
                and previous["sourceCommit"] == document["sourceCommit"]
                and previous["files"] == document["files"], "receipt-parent-mismatch")
        return "receipt-matches-publication"
    return "linked-publication"


def restore(root, scope, publication, sender, sid, receiver, *, snapshot=None, parent_snapshot=None):
    assert_scope(root, scope)
    raw, evidence = publication_bytes(root, publication, sender, sid, snapshot)
    document, parent_id = decode_record(raw, scope, sender, sid)
    require(document["recipient"] == receiver, "direction-mismatch")
    status = source_status(root, document)
    bound = evidence == "git-object"
    if bound:
        require(ancestor(root, document["sourceCommit"], publication), "publication-source-mismatch")
    if bound or document["phase"].startswith("legacy-"):
        parent_status = check_parent(root, scope, document, parent_id, publication, parent_snapshot)
    else:
        parent_status = "publication-unverified" if parent_id else "none"
    sha = hashlib.sha256(raw).hexdigest()
    restore_evidence = "not-observed"
    if document["phase"] == "legacy-ack":
        restore_evidence = "historical-self-ack"
    elif bound and document["phase"] == "restored":
        restore_evidence = "reported"
    reference = {"id": sid, "sender": sender, "publicationCommit": publication, "sha256": sha}
    return {"format": FORMAT, "signalId": sid, "publicationCommit": publication,
            "publicationEvidence": evidence, "sourceCommit": document["sourceCommit"],
            "sourceStatus": status, "parentStatus": parent_status,
            "restoreEvidence": restore_evidence,
            "resumeAllowed": bound and status == "current-source-scope" and document["phase"] == "handoff",
            "reference": reference if bound else None,
            "memory": document}


def check_output_path(path):
    # On Windows a missing parent can appear between the native lookups made
    # by resolve(), retaining a DOS device prefix for the same physical path.
    # Inspect the existing components directly, allowing a suffix to be absent.
    require(path.is_absolute() and ".." not in path.parts, "memory-output-path-invalid")
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            return
        except OSError:
            raise SignalError("memory-output-path-invalid") from None
        require(not stat.S_ISLNK(info.st_mode)
                and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                "memory-output-path-invalid")


def prepare(root, scope, draft, *, parent_snapshot=None):
    assert_scope(root, scope)
    check_draft(draft)
    require(source_status(root, draft) == "current-source-scope", "source-scope-not-current")
    parent_id = draft.get("parent", {}).get("id")
    check_parent(root, scope, draft, parent_id, snapshot=parent_snapshot)
    notes = json.dumps(dict(draft, **scope.fields(), format=FORMAT), ensure_ascii=False,
                       sort_keys=True, separators=(",", ":"))
    require(len(notes.encode("utf-8")) <= MAX_RECORD // 2, "memory-size-invalid")
    sender = draft["sender"]
    args = SimpleNamespace(sender=sender, kind="verify-finding", lane=None, priority="P2",
                           evidence_tier="보고됨", summary=f"git-memory {draft['phase']} {scope.task}",
                           notes=notes, files=sorted(draft["files"]), parent=parent_id,
                           from_task=scope.task, from_chat=None, budget_live=0, budget_restarts=0,
                           continuation=True)
    sig = blank_signal(args)
    sig["status"] = "hold"
    require(not validate_signal(sig), "prepared-signal-invalid")
    relpath = record_path(sender, sig["id"])
    path = root / relpath
    check_output_path(path)
    with signal_lock(path.with_name(path.stem + ".prepare")):
        check_output_path(path)
        created = not path.exists()
        if created:
            write_signal(root / STORE, "outbox", sender, sig, expect="absent")
        raw = bounded_read(path)
        saved, _ = decode_record(raw, scope, sender, sig["id"])
        require(saved == json.loads(notes), "immutable-memory-conflict")
    return {"format": FORMAT, "signalId": sig["id"], "path": relpath, "created": created,
            "blobSha256": hashlib.sha256(raw).hexdigest(), "publicationEvidence": "not-observed"}


def bounded_read(path):
    full = path.absolute()
    try:
        require(full.suffix.lower() == ".json" and full == full.resolve(), "memory-input-path-invalid")
        normalize_paths(["/".join(full.parts[1:])])
    except Denied:
        raise SignalError("memory-input-path-invalid") from None
    with full.open("rb") as handle:
        raw = handle.read(MAX_RECORD + 1)
    require(len(raw) <= MAX_RECORD, "memory-size-invalid")
    return raw


def snapshot(path, oid):
    require(bool(path) == bool(oid), "snapshot-path-and-blob-required")
    return (bounded_read(path), oid) if path else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--repository", required=True)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--parent-snapshot", type=Path)
    parser.add_argument("--parent-blob")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("prepare").add_argument("--draft", required=True, type=Path)
    reader = commands.add_parser("restore")
    reader.add_argument("--publication", required=True)
    reader.add_argument("--sender", choices=AGENTS, required=True)
    reader.add_argument("--receiver", choices=AGENTS, required=True)
    reader.add_argument("--id", required=True)
    reader.add_argument("--snapshot", type=Path)
    reader.add_argument("--blob")
    args = parser.parse_args()
    root = args.root.resolve()
    scope = Scope(args.repository, args.branch, args.task)
    try:
        parent = snapshot(args.parent_snapshot, args.parent_blob)
        if args.action == "prepare":
            result = prepare(root, scope, json_object(bounded_read(args.draft)), parent_snapshot=parent)
        else:
            result = restore(root, scope, args.publication, args.sender, args.id, args.receiver,
                             snapshot=snapshot(args.snapshot, args.blob), parent_snapshot=parent)
    except (SignalError, OSError, UnicodeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, SignalError) else "memory-read-or-validation-failed"
        print(json.dumps({"format": FORMAT, "status": "error", "reason": reason}))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
