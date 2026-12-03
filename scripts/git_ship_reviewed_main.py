#!/usr/bin/env python3
"""Review selected files and publish an explicitly approved one-parent commit."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import git_safe_publish_candidate as candidate
import git_publish_review as review
import git_ship_easy as easy
import git_ship_main as git_ship_main
import git_ship_report as ship_report
from git_auto_commit_policy import classify_path, safe_regular, valid_path, write_json
from git_ship_concurrency import load_unified_ownership
from git_staged_guard import MAX_BYTES, path_rule

REF = "refs/heads/main"
REMOTE = "origin"
RECEIPTS = "var/git-ship-main"
RECEIPT_MAX = 128 * 1024
PREVIEW_MAX = 16 * 1024
GITHUB_ORIGIN = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"unlimitedabandonware/abandonwareai(?:\.git)?", re.IGNORECASE
)
LOCAL_ROOTS = {
    ".agent", ".agents", ".cline", ".codex", ".devin", ".greptile", ".grok",
    "downloads", "scratch", "__patch_drop__", "_patch_artifacts", "toss",
    "data", "logs", "run", "var", "uploads", "backups", "build",
}
PRIVATE_EXPORT_NAME = re.compile(
    r"(?:conversations(?:-\d+)?\.json|chat(?:gpt)?[-_]export(?:[-_]\d+)?\.(?:html?|json|md|txt|zip))"
)
EXPORT_HEADER = re.compile(rb"(?im)^#{1,3}[ \t]+(?:chatgpt|chat)[ \t]+(?:conversation[ \t]+)?export\b")
EXPORT_USER = re.compile(rb"(?im)^#{1,6}[ \t]+(?:user|human)[ \t]*\r?$")
EXPORT_ASSISTANT = re.compile(rb"(?im)^#{1,6}[ \t]+(?:assistant|chatgpt)[ \t]*\r?$")
PERSONAL_ID = re.compile(
    rb"^[ \t]*(?:[-+*][ \t]+)?"
    rb"(?:(?i:ssn|social security number)[ \t]*[:=][ \t]*\d{3}-\d{2}-\d{4}"
    + r"|주민등록번호[ \t]*[:=][ \t]*[0-9]{6}-[1-8][0-9]{6})\b".encode("utf-8"),
    re.MULTILINE,
)
GitError = candidate.CandidateError
git = candidate.git
run_git = candidate.run_git
DELETE_ENTRY = ("0", "delete", candidate.ZERO_OID)
REGULAR_BLOBS = {("100644", "blob"), ("100755", "blob")}


def _force_utf8():
    easy._force_utf8()


def one_click_git(root):
    return easy._OneClickGit(str(root), os.environ.get("AWX_GIT_EXE") or "git")


def _is_delete_entry(entry):
    return entry[0] == "0" or entry[1] == "delete"


def _hold(holds, path, reason):
    values = holds.setdefault(path, [])
    if reason not in values:
        values.append(reason)


def path_class(path):
    if not valid_path(path) or path_rule(path):
        return "protected"
    category = classify_path(path)
    if category == "forbidden":
        return "protected"
    parts = path.lower().split("/")
    if (category == "temp_junk" or LOCAL_ROOTS.intersection(parts)
            or PRIVATE_EXPORT_NAME.fullmatch(parts[-1])):
        return "local-review"
    if parts[0] in {".github", ".githooks"} or parts[-1] in {"agents.md", "agents.override.md"}:
        return "policy-review"
    return "selectable"


def private_content(body):
    body = body.removeprefix(b"\xef\xbb\xbf")
    if PERSONAL_ID.search(body):
        return True
    if EXPORT_HEADER.search(body) and EXPORT_USER.search(body) and EXPORT_ASSISTANT.search(body):
        return True
    if not body.lstrip().startswith((b"{", b"[")) or b'"mapping"' not in body:
        return False
    try:
        export = json.loads(body)
    except (ValueError, RecursionError):
        return False
    conversations = export if isinstance(export, list) else [export]
    for conversation in conversations:
        mapping = conversation.get("mapping") if isinstance(conversation, dict) else None
        if not isinstance(mapping, dict):
            continue
        for node in mapping.values():
            message = node.get("message") if isinstance(node, dict) else None
            if not isinstance(message, dict):
                continue
            author, content = message.get("author"), message.get("content")
            if (isinstance(author, dict) and author.get("role") in ("user", "assistant")
                    and isinstance(content, dict) and isinstance(content.get("parts"), list)):
                return True
    return False


def full_oid(value):
    if not value or not candidate.OID.fullmatch(value):
        raise GitError("full-sha-required")
    return value


def optional_text(root, *args):
    result = run_git(root, *args)
    return result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else None


def remote_tip(root):
    target = review.review_remote(root, REMOTE, candidate.TARGET)
    fetch_urls = git(root, "remote", "get-url", "--all", REMOTE).decode().splitlines()
    push_urls = git(root, "remote", "get-url", "--push", "--all", REMOTE).decode().splitlines()
    if (not target["ok"] or len(fetch_urls) != 1 or len(push_urls) != 1
            or not all(GITHUB_ORIGIN.fullmatch(url) for url in fetch_urls + push_urls)):
        raise GitError("remote-target-not-verified")
    result = run_git(root, "ls-remote", "--refs", REMOTE, REF)
    if result.returncode:
        raise GitError(remote_error(result.stderr, "remote-read-failed"))
    fields = result.stdout.decode("ascii").split()
    if len(fields) != 2 or fields[1] != REF:
        raise GitError("remote-main-not-observed")
    return full_oid(fields[0])


def remote_error(stderr, fallback):
    message = stderr.decode("utf-8", "replace").lower()
    if re.search(r"\b(?:401|403|429)\b|authentication failed|permission denied", message):
        return "remote-auth-or-limit-stop"
    if "push-expected-remote-oid-mismatch" in message or "non-fast-forward" in message or "stale info" in message:
        return "remote-base-changed"
    if "protected branch" in message or "gh006" in message or "gh013" in message:
        return "remote-branch-policy"
    return fallback


def worktree_rows(root):
    raw = git(root, "-c", "core.fsmonitor=false", "status", "--porcelain=v2", "-z",
              "--untracked-files=all", "--renames")
    rows = []
    records = iter(raw.decode("utf-8", "surrogateescape").split("\0"))
    for entry in records:
        if entry.startswith("? "):
            rows.append(("??", entry[2:], None))
        elif entry.startswith(("1 ", "u ")):
            fields = entry.split(" ", 8 if entry[0] == "1" else 10)
            rows.append((fields[1], fields[-1], None))
        elif entry.startswith("2 "):
            fields = entry.split(" ", 9)
            rows.append((fields[1], fields[-1], next(records)))
    return rows


def delta_rows(root, base, oid):
    fields = iter(git(root, "diff-tree", "-r", "--no-commit-id", "--name-status",
                      "-z", "-M", base, oid).decode("utf-8", "surrogateescape").split("\0"))
    for status in fields:
        if not status:
            break
        path = next(fields)
        if status.startswith(("R", "C")):
            yield status, next(fields), path
        else:
            yield status, path, None


def visible(path):
    if path_class(path) == "selectable":
        return path
    return f"<{path_class(path)}:{hashlib.sha256(os.fsencode(path)).hexdigest()[:12]}>"


def intersects(path, held):
    left, right = path.casefold(), held.casefold()
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def ownership(root):
    reader = load_unified_ownership
    if "allow_writer_fence" in inspect.signature(reader).parameters:
        state = reader(root, allow_writer_fence=True)
    else:
        state = reader(root)
    if not state.get("ok"):
        raise GitError("path-ownership-unavailable")
    return state["blocked"]


def print_status(root, online):
    head = candidate.commit_oid(root, "HEAD")
    branch = optional_text(root, "symbolic-ref", "--quiet", "--short", "HEAD") or "(detached)"
    base = optional_text(root, "rev-parse", "--verify", "refs/remotes/origin/main")
    rows = worktree_rows(root)
    try:
        held = ownership(root)
        ownership_state = "checked"
    except GitError:
        held, ownership_state = set(), "unavailable"
    states = Counter([path_class(path) for _, path, _ in rows])
    staged = sum(status[0] not in ".?" for status, _, _ in rows)
    print(f"Read-only status | branch {branch} | HEAD {head}")
    print(f"Cached origin/main {base or 'unavailable'} | staged {staged} | changes {len(rows)}")
    index_entries = git(root, "ls-files", "--stage", "-z")
    print(f"Index entries SHA-256 {hashlib.sha256(index_entries).hexdigest()}")
    print("Index file metadata can change independently of staging.")
    upstream = optional_text(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if upstream:
        print(f"Tracking {upstream} at {optional_text(root, 'rev-parse', '@{upstream}')}")
    if base:
        counts = optional_text(root, "rev-list", "--left-right", "--count", f"{head}...{base}")
        if counts:
            ahead, behind = counts.split()
            print(f"Against cached main | local-only commits {ahead} | main-only commits {behind}")
    print(f"Change codes {dict(Counter(status for status, _, _ in rows))}")
    print("Code legend | first character: index | second: working files | ? new, M modified, D deleted, R moved")
    print(f"Path classes {dict(states)} | ownership {ownership_state}")
    ordered = sorted(rows, key=lambda row: (row[0][0] in ".?", path_class(row[1]) != "selectable"))
    for status, path, previous in ordered[:40]:
        names = [item for item in (previous, path) if item is not None]
        labels = ["owner-held"] if any(intersects(item, scope) for item in names for scope in held) else []
        if status[0] not in ".?":
            labels.append("staged")
        print(f"  {status:>2} {' -> '.join(map(visible, names))}" + (" [" + ", ".join(labels) + "]" if labels else ""))
    if len(rows) > 40:
        print(f"  ... {len(rows) - 40} more changes")
    if online:
        print(f"Live GitHub main {remote_tip(root)}")
    print("Use --prepare TASK --take PATH, then --review-candidate SHA --base SHA.")


def require_public_paths(root, paths):
    if not paths or len({p.casefold() for p in paths}) != len(paths):
        raise GitError("select-1-to-50-distinct-paths")
    if any(path_class(p) != "selectable" for p in paths):
        raise GitError("selected-path-requires-separate-review")
    payload = b"".join(path.encode("utf-8") + b"\0" for path in paths)
    result = run_git(root, "check-ignore", "--no-index", "--stdin", "-z", payload=payload, literal=False)
    if result.returncode == 0:
        raise GitError("selected-path-ignored-by-repository")
    if result.returncode != 1:
        raise GitError("selected-path-ignore-check-unavailable")


def check_selection(root, paths):
    require_public_paths(root, paths)
    held = ownership(root)
    rows = worktree_rows(root)
    staged = {item for status, path, prev in rows if status[0] not in ".?"
              for item in (path, prev) if item}
    if any(intersects(path, reserved) for path in paths for reserved in held | staged):
        raise GitError("selected-path-staged-or-owner-held")


def _capture_file(root, path, preimages):
    preimage = preimages.get(path)
    if not safe_regular(root, path):
        if preimage is not None:
            if preimage[:2] in REGULAR_BLOBS:
                return DELETE_ENTRY
            raise GitError("selected-path-nonregular-base")
        raise GitError("selected-path-missing-or-not-regular")
    with (root / path).open("rb") as handle:
        payload = handle.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES or b"\0" in payload:
        raise GitError("selected-path-large-or-binary")
    if any(re.search(pattern, payload) for _, pattern in review.PATTERNS):
        raise GitError("selected-path-failed-secret-scan")
    if private_content(payload):
        raise GitError("selected-path-contains-private-data")
    mode = preimage[0] if preimage else "100644"
    if mode not in {"100644", "100755"}:
        raise GitError("selected-path-nonregular-base")
    header = f"blob {len(payload)}\0".encode("ascii")
    oid = hashlib.sha1(header + payload).hexdigest()
    return mode, "blob", oid


def write_captured_blobs(root, entries):
    paths = [path for path, entry in sorted(entries.items()) if not _is_delete_entry(entry)]
    for start in range(0, len(paths), 200):
        batch = paths[start:start + 200]
        payload = "".join(path + "\n" for path in batch).encode("utf-8")
        output = git(root, "hash-object", "-w", "--no-filters", "--stdin-paths", payload=payload)
        observed = output.decode("ascii").splitlines()
        if len(observed) != len(batch):
            raise GitError("selected-path-hash-batch-incomplete")
        for path, oid in zip(batch, observed):
            if not candidate.OID.fullmatch(oid):
                raise GitError("selected-path-hash-batch-incomplete")
            if oid != entries[path][2]:
                raise GitError("selected-path-content-changed")


def capture_files(root, base, paths, *, partial=False):
    entries, holds = {}, {}
    preimages = candidate.tree_entries(root, base, paths)
    for path in paths:
        try:
            entries[path] = _capture_file(root, path, preimages)
        except GitError as error:
            if not partial:
                raise
            _hold(holds, path, str(error))
    write_captured_blobs(root, entries)
    return (entries, holds) if partial else entries


def write_receipt(root, name, receipt):
    path = f"{RECEIPTS}/{name}.json"
    if not safe_regular(root, path, missing=True):
        raise GitError("candidate-receipt-path-unsafe")
    write_json(root / path, {**receipt, "recordedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    print(f"Receipt {path}")


def collect_publication_receipts(root):
    if not safe_regular(root, RECEIPTS, missing=True, directory=True):
        raise GitError("candidate-receipt-directory-unsafe")
    records, oversized, invalid = [], [], []
    for path in (root / RECEIPTS).glob("*.json"):
        if not re.fullmatch(r"(?:candidate|published|held)-[a-z0-9-]{1,80}\.json", path.name):
            continue
        if not safe_regular(root, f"{RECEIPTS}/{path.name}"):
            invalid.append(path.name)
            continue
        try:
            size = path.stat().st_size
            if size > RECEIPT_MAX:
                oversized.append({"receipt": path.name, "sizeBytes": size})
                continue
            raw = path.read_bytes()
            if len(raw) > RECEIPT_MAX:
                oversized.append({"receipt": path.name, "sizeBytes": len(raw)})
                continue
            row = json.loads(raw)
            if not isinstance(row, dict) or row.get("state") not in {"approval-pending", "published", "held"}:
                invalid.append(path.name)
                continue
            values = (row.get("baseSha"), row.get("candidateSha"), row.get("remoteSha"))
            if any(value is not None and (not isinstance(value, str) or not candidate.OID.fullmatch(value))
                   for value in values):
                invalid.append(path.name)
                continue
            stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            fields = (stamp.isoformat(timespec="seconds"), path.stem, row["state"], *(v or "-" for v in values))
            records.append((stamp, " | ".join(fields)))
        except (UnicodeError, ValueError, OSError):
            invalid.append(path.name)
    return records, oversized, invalid


def last_ship_receipt(root):
    rel = ship_report.MAIN_LAST_SHIP_JSON
    target = root / rel
    result = {"path": rel.as_posix(), "available": False}
    try:
        if not target.is_file():
            return {**result, "reason": "missing"}
        size = target.stat().st_size
        if size > RECEIPT_MAX:
            return {**result, "reason": "oversized", "sizeBytes": size}
        data = json.loads(target.read_bytes())
    except (OSError, UnicodeError, ValueError):
        return {**result, "reason": "unreadable-or-invalid"}
    if not isinstance(data, dict):
        return {**result, "reason": "unreadable-or-invalid"}
    keys = ("status", "branch", "sourceBranch", "commitSha", "localSha", "remoteSha",
            "pushed", "verified", "failedStep", "error", "shipped", "partialShip",
            "pushMode", "outcome", "atUtc")
    summary = {key: data.get(key) for key in keys if key in data}
    verification = data.get("verification")
    if isinstance(verification, dict):
        summary["verification"] = {key: verification.get(key) for key in
                                   ("ok", "remoteCommitSha", "remoteTreeSha") if key in verification}
    resume = data.get("resumeInfo")
    if isinstance(resume, dict):
        summary["resumeInfo"] = {key: resume.get(key) for key in
                                 ("taskId", "state", "lastCompletedStep", "resumableFrom") if key in resume}
    return {**result, "available": True, "sizeBytes": size, "summary": summary}


def print_last_ship_receipt(root):
    info = last_ship_receipt(root)
    print(f"Latest main auto-ship receipt | {info['path']}")
    if not info["available"]:
        detail = f" ({info.get('sizeBytes')} bytes, cap {RECEIPT_MAX})" if info.get("reason") == "oversized" else ""
        print(f"Unavailable: {info['reason']}{detail}")
        return
    print(json.dumps(info["summary"], ensure_ascii=False, indent=2, sort_keys=True))


def publication_history(root, *, as_json=False):
    records, oversized, invalid = collect_publication_receipts(root)
    lines = [line for _, line in sorted(records, reverse=True)[:25]]
    if as_json:
        print(json.dumps({
            "receipts": lines,
            "receiptCount": len(records),
            "oversizedReceipts": oversized,
            "invalidReceiptCount": len(invalid),
            "lastShip": last_ship_receipt(root),
        }, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print("Local observations | time | receipt | state | base | candidate | observed remote")
    for line in lines:
        print(line)
    if not records:
        print("No publication receipts yet.")
    for row in oversized[:10]:
        print(f"Oversized receipt not decoded: {row['receipt']} ({row['sizeBytes']} bytes, cap {RECEIPT_MAX})")
    if len(oversized) > 10:
        print(f"  ... {len(oversized) - 10} more oversized receipts")
    if invalid:
        print(f"Invalid or unreadable receipts skipped: {len(invalid)}")
    print_last_ship_receipt(root)


def prepare_tree(root, base, entries):
    records_root = sorted(entries)
    with tempfile.TemporaryDirectory(prefix="awx-publish-index-") as folder:
        index = Path(folder) / "index"
        git(root, "read-tree", base, index=index)
        for batch in candidate.tree_path_batches(records_root):
            if not batch:
                continue
            records = []
            for path in batch:
                mode, kind, oid = entries[path]
                encoded = path.encode("utf-8")
                if _is_delete_entry((mode, kind, oid)):
                    records.append(b"0 " + candidate.ZERO_OID.encode("ascii") + b"\t" + encoded + b"\0")
                else:
                    records.append(f"{mode} {oid}\t".encode("ascii") + encoded + b"\0")
            git(root, "update-index", "-z", "--index-info", index=index, payload=b"".join(records))
        return git(root, "write-tree", index=index).decode("ascii").strip()


def verify_prepared_delta(root, base, tree, entries):
    raw = git(root, "diff-tree", "-r", "--no-commit-id", "--no-renames", "--name-status",
              "-z", base, tree)
    fields = iter(raw.rstrip(b"\0").split(b"\0")) if raw else iter(())
    changed = {}
    for status, path in zip(fields, fields):
        changed[path.decode("utf-8", "surrogateescape")] = status.decode("ascii")
    normal = {path: entry for path, entry in entries.items() if not _is_delete_entry(entry)}
    deleted = {path: entry for path, entry in entries.items() if _is_delete_entry(entry)}
    if (not changed or not set(changed).issubset(entries)
            or any(status not in {"A", "M", "D"} for status in changed.values())
            or any((status == "D") != (path in deleted) for path, status in changed.items())):
        raise GitError("candidate-delta-outside-approval-or-empty")
    if normal and candidate.tree_entries(root, tree, sorted(normal)) != normal:
        raise GitError("candidate-delta-outside-approval-or-empty")
    if deleted:
        if candidate.tree_entries(root, tree, sorted(deleted)):
            raise GitError("candidate-delta-outside-approval-or-empty")
        base_entries = candidate.tree_entries(root, base, sorted(deleted))
        if (set(base_entries) != set(deleted)
                or any(entry[:2] not in REGULAR_BLOBS for entry in base_entries.values())):
            raise GitError("candidate-delta-outside-approval-or-empty")
    return sorted(changed)


def build_reviewed_candidate(root, base, source, slug, entries, receipt, *, message=None):
    if not candidate.SLUG.fullmatch(slug):
        raise GitError("invalid-slug")
    if base != "origin/main" and not candidate.OID.fullmatch(base):
        raise GitError("base-must-be-origin-main-or-full-oid")
    base, source = candidate.commit_oid(root, base), candidate.commit_oid(root, source)
    ref = f"refs/publish-candidates/{slug}"
    receipt.update(baseSha=base, sourceSha=source, requestedLocalRef=ref)
    current = candidate.existing_ref(root, ref)
    receipt["approvedBlobs"] = {path: {"mode": mode, "oid": oid}
                                for path, (mode, _, oid) in sorted(entries.items())}
    tree = prepare_tree(root, base, entries)
    receipt["changedPaths"] = verify_prepared_delta(root, base, tree, entries)
    if current is None:
        oid = git(root, "commit-tree", tree, "-p", base, "-m",
                  message or f"Prepare local publication candidate {slug}").decode("ascii").strip()
    else:
        lineage = git(root, "rev-list", "--parents", "-n", "1", current).decode("ascii").split()
        if lineage != [current, base] or git(root, "rev-parse", current + "^{tree}").decode().strip() != tree:
            raise GitError("candidate-ref-already-exists")
        oid = current
    intended_ref = f"refs/heads/publish/approved/{base}/{oid}"
    receipt.update(candidateSha=oid, intendedGitHubRef=intended_ref)
    checked = candidate.verify_review(root, base, oid, intended_ref, entries)
    receipt["publishReview"] = checked
    if (checked["exitCode"] != 0 or checked["verdict"] != "CLEAN"
            or checked["treeFindingCount"] or checked["historyFindingCount"]
            or checked["newAllowedFindingCount"] or not checked["remoteTargetVerified"]):
        raise GitError("publish-review-did-not-pass")
    if not current:
        git(root, "update-ref", "--no-deref", ref, oid, candidate.ZERO_OID)
    if candidate.existing_ref(root, ref) != oid:
        raise GitError("candidate-ref-verification-failed")
    receipt["localRef"] = ref


def _ignored_paths(root, paths):
    payload = b"".join(path.encode("utf-8") + b"\0" for path in paths)
    result = run_git(root, "check-ignore", "--no-index", "--stdin", "-z", payload=payload, literal=False)
    if result.returncode == 1:
        return set()
    if result.returncode != 0:
        raise GitError("selected-path-ignore-check-unavailable")
    raw = result.stdout
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return {part.decode("utf-8", "surrogateescape") for part in raw.split(b"\0") if part}


def isolate_candidate_paths(root, paths, prior_holds=None):
    unique, seen = [], set()
    for path in paths:
        key = path.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    holds = {}
    for path in unique:
        for held_path, reasons in (prior_holds or {}).items():
            if intersects(path, held_path):
                for reason in ([reasons] if isinstance(reasons, str) else reasons or ["held-by-auto-selection"]):
                    _hold(holds, path, str(reason))
        if path_class(path) != "selectable":
            _hold(holds, path, "selected-path-requires-separate-review")
    public = [path for path in unique if path not in holds]
    for path in _ignored_paths(root, public) if public else set():
        _hold(holds, path, "selected-path-ignored-by-repository")
    held_scopes = ownership(root)
    rows = worktree_rows(root)
    staged = {item for status, path, prev in rows if status[0] not in ".?"
              for item in (path, prev) if item}
    reserved = held_scopes | staged
    for path in unique:
        if path in holds:
            continue
        if any(intersects(path, scope) for scope in reserved):
            _hold(holds, path, "selected-path-staged-or-owner-held")
    return [path for path in unique if path not in holds], holds


def _merge_holds(target, source):
    for path, reasons in (source or {}).items():
        for reason in ([reasons] if isinstance(reasons, str) else reasons or ["held"]):
            _hold(target, path, str(reason))


def prepare(root, args, *, partial=False):
    if not candidate.SLUG.fullmatch(args.prepare):
        raise GitError("invalid-task-id")
    base = remote_tip(root)
    if getattr(args, "base", None) and full_oid(args.base) != base:
        raise GitError("remote-base-changed")
    head = candidate.commit_oid(root, "HEAD")
    paths = list(args.take or [])
    holds = {}
    if partial:
        paths, holds = isolate_candidate_paths(root, paths, getattr(args, "selection_holds", None))
        if not paths:
            raise GitError("no-shippable-selected-paths")
    check_selection(root, paths)
    if partial:
        entries, capture_holds = capture_files(root, base, paths, partial=True)
        _merge_holds(holds, capture_holds)
        paths = list(entries)
        if not paths:
            raise GitError("no-shippable-selected-paths")
    else:
        entries = capture_files(root, base, paths)
    check_selection(root, paths)
    subject = f"Prepare reviewed publication {args.prepare}"
    receipt = {"taskId": args.prepare, "state": "verification", "messageDraft": subject}
    try:
        build_reviewed_candidate(root, base, head, args.prepare, entries, receipt, message=subject)
        receipt["state"] = "approval-pending"
        if holds:
            receipt["heldPaths"] = {path: reasons for path, reasons in sorted(holds.items())}
    except (GitError, review.ReviewError, OSError, subprocess.SubprocessError) as error:
        receipt.update(state="held", reason=str(error) if isinstance(error, GitError) else "candidate-review-unavailable")
        if holds:
            receipt["heldPaths"] = {path: reasons for path, reasons in sorted(holds.items())}
        write_receipt(root, f"held-{args.prepare}", receipt)
        raise
    write_receipt(root, f"candidate-{receipt['candidateSha']}", receipt)
    print(json.dumps(receipt, ensure_ascii=True, indent=2))
    result = base, receipt["candidateSha"]
    return (*result, holds) if partial else result


def reviewed_delta(root, base, oid):
    if git(root, "rev-list", "--parents", "-n", "1", oid).decode().split() != [oid, base]:
        raise GitError("candidate-must-have-one-exact-parent")
    record = git(root, "cat-file", "commit", oid)
    if len(record) > MAX_BYTES or any(re.search(pattern, record) for _, pattern in review.PATTERNS):
        raise GitError("candidate-commit-metadata-failed-scan")
    if private_content(record):
        raise GitError("candidate-commit-metadata-contains-private-data")
    rows = list(delta_rows(root, base, oid))
    if not rows or any(status not in {"A", "M", "D"} or prev is not None for status, _, prev in rows):
        raise GitError("deletion-rename-type-change-requires-separate-review")
    paths = [path for _, path, _ in rows]
    require_public_paths(root, paths)
    changed = {path: status for status, path, _ in rows}
    deleted = {path for path, status in changed.items() if status == "D"}
    live_paths = [path for path in paths if path not in deleted]
    entries = candidate.tree_entries(root, oid, live_paths) if live_paths else {}
    if set(entries) != set(live_paths) or any(entry[:2] not in REGULAR_BLOBS for entry in entries.values()):
        raise GitError("candidate-path-requires-separate-review")
    if deleted:
        if candidate.tree_entries(root, oid, sorted(deleted)):
            raise GitError("candidate-path-requires-separate-review")
        base_entries = candidate.tree_entries(root, base, sorted(deleted))
        if (set(base_entries) != deleted
                or any(entry[:2] not in REGULAR_BLOBS for entry in base_entries.values())):
            raise GitError("candidate-path-requires-separate-review")
        entries.update({path: DELETE_ENTRY for path in sorted(deleted)})
    reader = candidate.SelectedBlobReader(root)
    for _, kind, blob in entries.values():
        if kind == "delete":
            continue
        size, body = reader.read(blob, MAX_BYTES)
        if size > MAX_BYTES or b"\0" in body:
            raise GitError("candidate-selected-path-large-or-binary")
        if private_content(body):
            raise GitError("candidate-selected-path-contains-private-data")
    checked = candidate.verify_review(root, base, oid, REF, entries)
    print(f"Candidate {oid} | parent {base} | tree {optional_text(root, 'rev-parse', oid + '^{tree}')}")
    for status, path, _ in rows:
        suffix = "deleted" if status == "D" else entries[path][2]
        print(f"  {status} {path} [{suffix}]")
    print(f"Publish review {json.dumps(checked, sort_keys=True)}")
    if (checked["exitCode"] or checked["verdict"] != "CLEAN" or checked["treeFindingCount"]
            or checked["historyFindingCount"] or checked["newAllowedFindingCount"]
            or not checked["remoteTargetVerified"]):
        raise GitError("publish-review-did-not-pass")
    return paths


def compare_candidate(root, base, oid):
    paths = reviewed_delta(root, base, oid)
    reader = candidate.SelectedBlobReader(root)
    for _, kind, blob in candidate.tree_entries(root, base, paths).values():
        if kind != "blob":
            continue
        size, body = reader.read(blob, MAX_BYTES)
        if (size > MAX_BYTES or b"\0" in body or private_content(body)
                or any(re.search(pattern, body) for _, pattern in review.PATTERNS)):
            print("Text preview withheld. Review the before-file locally for sensitive or oversized data.")
            return
    print(git(root, "diff", "--no-ext-diff", "--no-textconv", "--stat", base, oid).decode("utf-8", "replace").rstrip())
    diff = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", base, oid)
    if (any(re.search(pattern, diff) for _, pattern in review.PATTERNS) or b"Binary files " in diff):
        print("Text preview withheld. Review the before-file locally for sensitive or binary data.")
        return
    preview = diff[:PREVIEW_MAX].decode("utf-8", "replace")
    print("".join(ch if ch in "\n\t" or ch.isprintable() else f"\\u{ord(ch):04x}" for ch in preview), end="\n")
    if len(diff) > PREVIEW_MAX:
        print("Preview capped. Inspect the remaining diff locally before approval.")


def resume_candidate(root, base, oid):
    if git(root, "rev-list", "--parents", "-n", "1", oid).decode().split() != [oid, base]:
        raise GitError("candidate-must-have-one-exact-parent")
    tip = remote_tip(root)
    if tip == oid:
        record_publication(root, base, oid)
    elif tip == base:
        reviewed_delta(root, base, oid)
        print(f"Approval pending for {oid}")
    else:
        raise GitError("remote-base-changed")


def require_active_hook(root):
    hook = ".githooks/pre-push"
    hook_path = optional_text(root, "config", "--get", "core.hooksPath")
    if not hook_path or (root / hook_path).resolve() != (root / ".githooks").resolve():
        raise GitError("repository-pre-push-guard-not-active")
    if not safe_regular(root, hook) or not os.access(root / hook, os.X_OK):
        raise GitError("repository-pre-push-guard-not-executable")
    if run_git(root, "diff", "--quiet", "HEAD", "--", hook).returncode != 0:
        raise GitError("repository-pre-push-guard-changed")


def record_publication(root, base, oid):
    print(f"Published and remote SHA verified {oid}")
    write_receipt(root, f"published-{oid}", {"state": "published", "baseSha": base,
                                           "candidateSha": oid, "remoteSha": oid, "remoteRef": REF})


def publish(root, base, oid, approval):
    if approval != oid:
        raise GitError("exact-candidate-approval-required")
    tip = remote_tip(root)
    if tip == oid:
        if optional_text(root, "rev-list", "--parents", "-n", "1", oid) != f"{oid} {base}":
            raise GitError("already-published-parent-unconfirmed")
        record_publication(root, base, oid)
        return
    if tip != base:
        raise GitError("remote-base-changed")
    reviewed_delta(root, base, oid)
    require_active_hook(root)
    result = run_git(root, "-c", f"publish.expectedRemoteOid={base}",
                     "-c", f"publish.allowTarget={candidate.TARGET}", "-c", f"publish.allowRef={REF}",
                     "-c", "publish.contextParent=", "-c", "publish.knownRemoteParent=",
                     "push", "--no-follow-tags", "--recurse-submodules=no", REMOTE, f"{oid}:{REF}",
                     timeout=180, env_extra={"AWX_PUBLISH_APPROVED": "1"})
    if result.returncode:
        raise GitError(remote_error(result.stderr + result.stdout, "push-failed-check-remote-before-retry"))
    if remote_tip(root) != oid:
        raise GitError("push-returned-but-remote-sha-unconfirmed")
    record_publication(root, base, oid)


def print_status_json(root, online):
    head = candidate.commit_oid(root, "HEAD")
    branch = optional_text(root, "symbolic-ref", "--quiet", "--short", "HEAD") or "(detached)"
    base = optional_text(root, "rev-parse", "--verify", "refs/remotes/origin/main")
    rows = worktree_rows(root)
    states = Counter(path_class(path) for _, path, _ in rows)
    payload = {
        "ok": True,
        "branch": branch,
        "head": head,
        "cachedOriginMain": base,
        "staged": sum(status[0] not in ".?" for status, _, _ in rows),
        "changes": len(rows),
        "changeCodes": dict(Counter(status for status, _, _ in rows)),
        "pathClasses": dict(states),
        "online": bool(online),
    }
    if online:
        payload["liveGitHubMain"] = remote_tip(root)
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def load_easy_selection(root):
    g = one_click_git(root)
    lease_paths, _lease_state, _lease_count = easy.load_active_lease_paths(root)
    return easy.build_auto_ship_selection(g, root, lease_paths)


def fallback_selection(root):
    candidates, excluded = [], []
    for status, path, _previous in worktree_rows(root):
        entry = {"xy": status, "path": path}
        if path_class(path) == "selectable":
            candidates.append(entry)
        else:
            excluded.append((entry, path_class(path)))
    return {"candidates": candidates, "excluded": excluded, "staged": [],
            "holds": {}, "paths": sorted(entry["path"] for entry in candidates)}


def selection_snapshot(root):
    try:
        return load_easy_selection(root)
    except (easy.git_ship.ShipError, OSError, ValueError, subprocess.SubprocessError):
        return fallback_selection(root)


def _unique_sorted(paths):
    return sorted(dict.fromkeys(paths), key=str.casefold)


def print_selection_overview(selection):
    shippable = _unique_sorted(selection.get("paths") or [])
    holds = selection.get("holds") or {}
    excluded = selection.get("excluded") or []
    print(f"Shippable paths {len(shippable)} | held {len(holds)} | excluded {len(excluded)}")
    for index, path in enumerate(shippable[:40], 1):
        print(f"  {index:>3}. {visible(path)}")
    if len(shippable) > 40:
        print(f"  ... {len(shippable) - 40} more shippable paths")
    for path in sorted(holds, key=str.casefold)[:20]:
        reasons = holds[path]
        reason = "; ".join(map(str, reasons if isinstance(reasons, list) else [reasons]))
        print(f"  HELD {visible(path)} -- {reason}")
    if len(holds) > 20:
        print(f"  ... {len(holds) - 20} more held paths")
    for entry, reason in excluded[:10]:
        print(f"  EXCLUDED {visible(entry['path'])} -- {reason}")
    if len(excluded) > 10:
        print(f"  ... {len(excluded) - 10} more excluded paths")
    return shippable


def read_menu_selection():
    print("선택 입력: auto=자동 안전 선택, all=표시된 후보 전체, 번호/범위/콤마 가능, 경로는 한 줄에 하나씩.")
    first = input("Selection (blank=auto): ").strip()
    if (not first or first.casefold() in {"auto", "all", "q", "quit", "x"}
            or re.fullmatch(r"[\d\s,\-]+", first) or "," in first or "\n" in first):
        return first
    lines = [first]
    while True:
        path = input("File (blank when finished): ")
        if not path:
            break
        lines.append(path)
    return "\n".join(lines)


def parse_menu_selection(text, shippable, selection):
    compact = (text or "").strip()
    lowered = compact.casefold()
    if lowered in {"q", "quit", "x"}:
        return [], "cancel"
    if not compact or lowered == "auto":
        return list(shippable), "auto"
    if lowered == "all":
        paths = {entry["path"] for entry in selection.get("candidates") or []}
        paths.update(path for _status, path in selection.get("staged") or [])
        return _unique_sorted(paths or shippable), "all"
    if re.fullmatch(r"[\d\s,\-]+", compact):
        try:
            picks = easy.parse_selection(compact.replace("\n", " "), len(shippable))
        except ValueError as error:
            raise GitError("invalid-selection-input") from error
        if picks == "cancel":
            return [], "cancel"
        return [shippable[index - 1] for index in sorted(picks)], "indices"
    paths = []
    for line in compact.splitlines():
        for piece in line.split(","):
            piece = piece.strip()
            if piece:
                paths.append(piece)
    return list(dict.fromkeys(paths)), "paths"


def print_isolated_holds(holds):
    if not holds:
        return
    print(f"Held paths isolated; safe files continue: {len(holds)}")
    for path in sorted(holds, key=str.casefold)[:20]:
        reasons = holds[path]
        reason = "; ".join(map(str, reasons if isinstance(reasons, list) else [reasons]))
        print(f"  HELD {visible(path)} -- {reason}")
    if len(holds) > 20:
        print(f"  ... {len(holds) - 20} more held paths")


def menu_prepare(root):
    task = input("Task ID (for example issue-123): ").strip()
    selection = selection_snapshot(root)
    shippable = print_selection_overview(selection)
    text = read_menu_selection()
    paths, mode = parse_menu_selection(text, shippable, selection)
    if mode == "cancel":
        print("Selection cancelled.")
        return
    if not paths:
        print("No shippable paths selected.")
        return
    args = argparse.Namespace(prepare=task, take=paths, base=None,
                              selection_holds=selection.get("holds") or {})
    prepared = prepare(root, args, partial=True)
    base, oid = prepared[:2]
    holds = prepared[2] if len(prepared) > 2 else {}
    print(f"Prepared candidate from {len(paths)} selected path(s) using {mode} selection.")
    print_isolated_holds(holds)
    compare_candidate(root, base, oid)
    print(f"Approval pending for {oid}")


def print_diff_preview(diff):
    if (any(re.search(pattern, diff) for _, pattern in review.PATTERNS) or b"Binary files " in diff
            or private_content(diff)):
        print("Text preview withheld. Review the compared files locally for sensitive or binary data.")
        return
    preview = diff[:PREVIEW_MAX].decode("utf-8", "replace")
    print("".join(ch if ch in "\n\t" or ch.isprintable() else f"\\u{ord(ch):04x}" for ch in preview), end="\n")
    if len(diff) > PREVIEW_MAX:
        print("Preview capped. Inspect the remaining diff locally before approval.")


def compare_worktree_to_main(root):
    base = optional_text(root, "rev-parse", "--verify", "refs/remotes/origin/main")
    if not base or not candidate.OID.fullmatch(base):
        raise GitError("cached-origin-main-unavailable")
    print(f"Cached origin/main {base} | worktree comparison")
    stat = git(root, "diff", "--no-ext-diff", "--no-textconv", "--stat", base, "--").decode("utf-8", "replace").rstrip()
    print(stat or "  (no tracked diff)")
    diff = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", base, "--")
    print_diff_preview(diff)
    untracked = sorted(path for status, path, _ in worktree_rows(root) if status == "??")
    if untracked:
        print(f"Untracked paths not included in git diff: {len(untracked)}")
        for path in untracked[:30]:
            print(f"  ?? {visible(path)}")
        if len(untracked) > 30:
            print(f"  ... {len(untracked) - 30} more untracked paths")


def input_base_with_default(root):
    cached = optional_text(root, "rev-parse", "--verify", "refs/remotes/origin/main")
    answer = input("Reviewed base full SHA (blank = cached origin/main): ").strip()
    return full_oid(answer or (cached or ""))


def menu_compare(root):
    raw = input("Candidate full SHA (blank = compare worktree with cached origin/main): ").strip()
    if not raw:
        compare_worktree_to_main(root)
        return
    oid = full_oid(raw)
    compare_candidate(root, input_base_with_default(root), oid)


def resume_state_info(root):
    rel = git_ship_main.RESUME_STATE_JSON
    target = root / rel
    result = {"path": rel.as_posix(), "available": False}
    try:
        if not target.is_file():
            return {**result, "reason": "missing"}
        size = target.stat().st_size
        if size > RECEIPT_MAX:
            return {**result, "reason": "oversized", "sizeBytes": size}
        data = json.loads(target.read_bytes())
    except (OSError, UnicodeError, ValueError):
        return {**result, "reason": "unreadable-or-invalid"}
    if not isinstance(data, dict):
        return {**result, "reason": "unreadable-or-invalid"}
    keys = ("schemaVersion", "taskId", "state", "resumableFrom", "lastCompletedStep",
            "localSha", "remoteSha", "failureCategory", "updatedAtUtc")
    summary = {key: data.get(key) for key in keys if key in data}
    candidate_doc = data.get("candidate")
    if isinstance(candidate_doc, dict):
        summary["candidate"] = {key: candidate_doc.get(key) for key in ("candidateOid", "candidateTree")
                                if key in candidate_doc}
    if isinstance(data.get("skippedSteps"), list):
        summary["skippedSteps"] = data["skippedSteps"]
    return {**result, "available": True, "sizeBytes": size, "summary": summary}


def print_resume_state(root):
    info = resume_state_info(root)
    print(f"Main auto-ship resume state | {info['path']}")
    if not info["available"]:
        detail = f" ({info.get('sizeBytes')} bytes, cap {RECEIPT_MAX})" if info.get("reason") == "oversized" else ""
        print(f"Unavailable: {info['reason']}{detail}")
        return
    print(json.dumps(info["summary"], ensure_ascii=False, indent=2, sort_keys=True))


def menu_verify_resume(root):
    print_resume_state(root)
    raw = input("Candidate full SHA to verify/resume (blank = state only): ").strip()
    if not raw:
        return
    resume_candidate(root, input_base_with_default(root), full_oid(raw))


def interactive_menu(root):
    print_status(root, False)
    while True:
        print("\n1. 대부분 자동 선택 -> 커밋 -> main 푸시\n"
              "2. 파일 직접 선택 및 후보 커밋 생성\n"
              "3. main 브랜치와 변경 사항 비교\n"
              "4. 수동 승인 및 업로드\n"
              "5. 검증 및 중단된 작업 재개\n"
              "6. 업로드 기록 확인\n"
              "7. GitHub main 상태 새로고침\n"
              "0. 종료")
        try:
            choice = input("Select: ").strip()
            if choice in {"0", ""}:
                return
            if choice == "1":
                code = git_ship_main.one_click_main_flow(one_click_git(root), root,
                                                         interactive=True, approve_initial=True)
                if code:
                    print(f"Main auto-ship incomplete (exit {code}).")
            elif choice == "2":
                menu_prepare(root)
            elif choice == "3":
                menu_compare(root)
            elif choice == "4":
                oid = full_oid(input("Candidate full SHA: ").strip())
                base = input_base_with_default(root)
                compare_candidate(root, base, oid)
                print(f"Target GitHub main | candidate {oid}")
                if input(f"To approve, type PUBLISH {oid}: ").strip() == f"PUBLISH {oid}":
                    publish(root, base, oid, oid)
                else:
                    print("Approval pending.")
            elif choice == "5":
                menu_verify_resume(root)
            elif choice == "6":
                publication_history(root)
            elif choice == "7":
                print_status(root, True)
            else:
                print("Choose a displayed option.")
        except (EOFError, KeyboardInterrupt):
            return
        except (GitError, review.ReviewError) as error:
            print(f"HELD {error}", file=sys.stderr)


def build_arg_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--git-exe")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--status", action="store_true")
    modes.add_argument("--prepare", metavar="TASK")
    modes.add_argument("--review-candidate", metavar="SHA")
    modes.add_argument("--publish-candidate", metavar="SHA")
    modes.add_argument("--verify-candidate", metavar="SHA")
    modes.add_argument("--compare-candidate", metavar="SHA")
    modes.add_argument("--resume-candidate", metavar="SHA")
    modes.add_argument("--history", action="store_true")
    modes.add_argument("--menu", action="store_true")
    modes.add_argument("--one-click", action="store_true")
    parser.add_argument("--plan-only", action="store_true", help="read-only status, or one-click plan mode")
    parser.add_argument("--base", metavar="SHA")
    parser.add_argument("--approve", metavar="SHA")
    parser.add_argument("--take", metavar="PATH", action="append", default=[])
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--approve-initial", action="store_true")
    parser.add_argument("--non-interactive", "-NonInteractive", dest="non_interactive", action="store_true")
    return parser


def main(argv=None):
    _force_utf8()
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.take and not args.prepare:
        parser.error("--take requires --prepare")
    if args.approve and not args.publish_candidate:
        parser.error("--approve requires --publish-candidate")
    if args.base and not any((args.prepare, args.review_candidate, args.publish_candidate,
                              args.compare_candidate, args.resume_candidate)):
        parser.error("--base requires a candidate action")
    if args.plan_only and any((args.status, args.prepare, args.review_candidate, args.publish_candidate,
                               args.verify_candidate, args.compare_candidate, args.resume_candidate,
                               args.history, args.menu)):
        parser.error("--plan-only cannot be combined with another action")
    if args.online and any((args.prepare, args.review_candidate, args.publish_candidate, args.verify_candidate,
                            args.compare_candidate, args.resume_candidate, args.history, args.menu, args.one_click)):
        parser.error("--online is a status option")
    if args.git_exe:
        os.environ["AWX_GIT_EXE"] = args.git_exe
    try:
        root = args.root.resolve()
        if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
            raise GitError("repository-root-required")
        if args.one_click:
            interactive = (not args.non_interactive and not os.environ.get("AWX_NONINTERACTIVE")
                           and sys.stdin.isatty())
            return git_ship_main.one_click_main_flow(
                one_click_git(root), root, plan_only=args.plan_only,
                approve_initial=args.approve_initial, interactive=interactive)
        if args.prepare:
            prepare(root, args)
        elif args.review_candidate:
            base, oid = full_oid(args.base), full_oid(args.review_candidate)
            reviewed_delta(root, base, oid)
            if remote_tip(root) != base:
                raise GitError("remote-base-changed")
            print(f"Approval pending for {oid}")
        elif args.publish_candidate:
            publish(root, full_oid(args.base), full_oid(args.publish_candidate), args.approve)
        elif args.verify_candidate:
            oid = full_oid(args.verify_candidate)
            if remote_tip(root) != oid:
                raise GitError("remote-candidate-not-observed")
            print(f"Published and remote SHA verified {oid}")
        elif args.compare_candidate:
            compare_candidate(root, full_oid(args.base), full_oid(args.compare_candidate))
        elif args.resume_candidate:
            resume_candidate(root, full_oid(args.base), full_oid(args.resume_candidate))
        elif args.history:
            publication_history(root, as_json=args.json)
        elif args.menu and sys.stdin.isatty() and not os.environ.get("AWX_NONINTERACTIVE") and not args.non_interactive:
            interactive_menu(root)
        elif args.json:
            print_status_json(root, args.online)
        else:
            print_status(root, args.online)
    except (GitError, review.ReviewError) as error:
        if args.json:
            print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"HELD {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError):
        if args.json:
            print(json.dumps({"ok": False, "error": "io-or-timeout"}, ensure_ascii=False), file=sys.stderr)
        else:
            print("HELD I/O or timeout. Use --verify-candidate after an interrupted push.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
