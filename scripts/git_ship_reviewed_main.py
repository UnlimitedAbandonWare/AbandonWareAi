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

import git_safe_publish_candidate as candidate
import git_publish_review as review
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
    if not paths or len(paths) > 50 or len({p.casefold() for p in paths}) != len(paths):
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


def capture_files(root, base, paths):
    entries = {}
    preimages = candidate.tree_entries(root, base, paths)
    for path in paths:
        if not safe_regular(root, path):
            raise GitError("selected-path-missing-or-not-regular")
        with (root / path).open("rb") as handle:
            payload = handle.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES or b"\0" in payload:
            raise GitError("selected-path-large-or-binary")
        if any(re.search(pattern, payload) for _, pattern in review.PATTERNS):
            raise GitError("selected-path-failed-secret-scan")
        if private_content(payload):
            raise GitError("selected-path-contains-private-data")
        mode = preimages.get(path, ("100644",))[0]
        if mode not in {"100644", "100755"}:
            raise GitError("selected-path-nonregular-base")
        oid = git(root, "hash-object", "-w", "--stdin", payload=payload).decode().strip()
        entries[path] = (mode, "blob", oid)
    return entries


def write_receipt(root, name, receipt):
    path = f"{RECEIPTS}/{name}.json"
    if not safe_regular(root, path, missing=True):
        raise GitError("candidate-receipt-path-unsafe")
    write_json(root / path, {**receipt, "recordedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    print(f"Receipt {path}")


def publication_history(root):
    if not safe_regular(root, RECEIPTS, missing=True, directory=True):
        raise GitError("candidate-receipt-directory-unsafe")
    records = []
    for path in (root / RECEIPTS).glob("*.json"):
        if not re.fullmatch(r"(?:candidate|published|held)-[a-z0-9-]{1,80}\.json", path.name):
            continue
        if not safe_regular(root, f"{RECEIPTS}/{path.name}"):
            continue
        try:
            with path.open("rb") as handle:
                raw = handle.read(RECEIPT_MAX + 1)
                if len(raw) > RECEIPT_MAX:
                    continue
                row = json.loads(raw)
            if not isinstance(row, dict) or row.get("state") not in {"approval-pending", "published", "held"}:
                continue
            values = (row.get("baseSha"), row.get("candidateSha"), row.get("remoteSha"))
            if any(value is not None and (not isinstance(value, str) or not candidate.OID.fullmatch(value))
                   for value in values):
                continue
            stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            fields = (stamp.isoformat(timespec="seconds"), path.stem, row["state"], *(v or "-" for v in values))
            records.append((stamp, " | ".join(fields)))
        except (UnicodeError, ValueError, OSError):
            continue
    print("Local observations | time | receipt | state | base | candidate | observed remote")
    for _, line in sorted(records, reverse=True)[:25]:
        print(line)
    if not records:
        print("No publication receipts yet.")


def prepare(root, args):
    if not candidate.SLUG.fullmatch(args.prepare):
        raise GitError("invalid-task-id")
    base = remote_tip(root)
    if args.base and full_oid(args.base) != base:
        raise GitError("remote-base-changed")
    head = candidate.commit_oid(root, "HEAD")
    check_selection(root, args.take)
    entries = capture_files(root, base, args.take)
    check_selection(root, args.take)
    subject = f"Prepare reviewed publication {args.prepare}"
    receipt = {"taskId": args.prepare, "state": "verification", "messageDraft": subject}
    try:
        candidate.build_candidate(root, base, head, args.prepare, {}, receipt,
                                  worktree_entries=entries, message=subject)
        receipt["state"] = "approval-pending"
    except (GitError, review.ReviewError, OSError, subprocess.SubprocessError) as error:
        receipt.update(state="held", reason=str(error) if isinstance(error, GitError) else "candidate-review-unavailable")
        write_receipt(root, f"held-{args.prepare}", receipt)
        raise
    write_receipt(root, f"candidate-{receipt['candidateSha']}", receipt)
    print(json.dumps(receipt, ensure_ascii=True, indent=2))
    return base, receipt["candidateSha"]


def reviewed_delta(root, base, oid):
    if git(root, "rev-list", "--parents", "-n", "1", oid).decode().split() != [oid, base]:
        raise GitError("candidate-must-have-one-exact-parent")
    record = git(root, "cat-file", "commit", oid)
    if len(record) > MAX_BYTES or any(re.search(pattern, record) for _, pattern in review.PATTERNS):
        raise GitError("candidate-commit-metadata-failed-scan")
    if private_content(record):
        raise GitError("candidate-commit-metadata-contains-private-data")
    rows = list(delta_rows(root, base, oid))
    if not rows or any(status not in {"A", "M"} or prev is not None for status, _, prev in rows):
        raise GitError("deletion-rename-type-change-requires-separate-review")
    paths = [path for _, path, _ in rows]
    require_public_paths(root, paths)
    entries = candidate.tree_entries(root, oid, paths)
    if set(entries) != set(paths) or any(entry[:2] not in
           {("100644", "blob"), ("100755", "blob")} for entry in entries.values()):
        raise GitError("candidate-path-requires-separate-review")
    reader = candidate.SelectedBlobReader(root)
    for _, _, blob in entries.values():
        size, body = reader.read(blob, MAX_BYTES)
        if size > MAX_BYTES or b"\0" in body:
            raise GitError("candidate-selected-path-large-or-binary")
        if private_content(body):
            raise GitError("candidate-selected-path-contains-private-data")
    checked = candidate.verify_review(root, base, oid, REF, entries)
    print(f"Candidate {oid} | parent {base} | tree {optional_text(root, 'rev-parse', oid + '^{tree}')}")
    for status, path, _ in rows:
        print(f"  {status} {path} [{entries[path][2]}]")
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


def menu_prepare(root):
    task = input("Task ID (for example issue-123): ").strip()
    paths = []
    print("Enter one repository-relative changed file per line. Enter a blank line when finished.")
    for _ in range(50):
        path = input("File: ")
        if not path:
            break
        paths.append(path)
    base, oid = prepare(root, argparse.Namespace(prepare=task, take=paths, base=None))
    compare_candidate(root, base, oid)
    print(f"Approval pending for {oid}")


def interactive_menu(root):
    print_status(root, False)
    while True:
        print("\n1  Refresh status with GitHub main\n2  Select files and prepare a candidate\n"
              "3  Compare a candidate\n4  Approve and publish\n5  Verify or resume\n"
              "6  Local publication history\n0  Exit")
        try:
            choice = input("Select: ").strip()
            if choice in {"0", ""}:
                return
            if choice == "1":
                print_status(root, True)
            elif choice == "2":
                menu_prepare(root)
            elif choice in {"3", "4", "5"}:
                oid = full_oid(input("Candidate full SHA: ").strip())
                base = full_oid(input("Reviewed base full SHA: ").strip())
                if choice == "5":
                    resume_candidate(root, base, oid)
                    continue
                compare_candidate(root, base, oid)
                if choice == "4":
                    print(f"Target GitHub main | candidate {oid}")
                    if input(f"To approve, type PUBLISH {oid}: ").strip() == f"PUBLISH {oid}":
                        publish(root, base, oid, oid)
                    else:
                        print("Approval pending.")
            elif choice == "6":
                publication_history(root)
            else:
                print("Choose a displayed option.")
        except (EOFError, KeyboardInterrupt):
            return
        except (GitError, review.ReviewError) as error:
            print(f"HELD {error}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--git-exe")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--status", action="store_true")
    modes.add_argument("--plan-only", action="store_true", help="alias for read-only status")
    modes.add_argument("--prepare", metavar="TASK")
    modes.add_argument("--review-candidate", metavar="SHA")
    modes.add_argument("--publish-candidate", metavar="SHA")
    modes.add_argument("--verify-candidate", metavar="SHA")
    modes.add_argument("--compare-candidate", metavar="SHA")
    modes.add_argument("--resume-candidate", metavar="SHA")
    modes.add_argument("--history", action="store_true")
    modes.add_argument("--menu", action="store_true")
    parser.add_argument("--base", metavar="SHA")
    parser.add_argument("--approve", metavar="SHA")
    parser.add_argument("--take", metavar="PATH", action="append", default=[])
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args(argv)
    if args.take and not args.prepare:
        parser.error("--take requires --prepare")
    if args.approve and not args.publish_candidate:
        parser.error("--approve requires --publish-candidate")
    if args.base and not any((args.prepare, args.review_candidate, args.publish_candidate,
                              args.compare_candidate, args.resume_candidate)):
        parser.error("--base requires a candidate action")
    if args.online and any((args.prepare, args.review_candidate, args.publish_candidate, args.verify_candidate,
                            args.compare_candidate, args.resume_candidate, args.history, args.menu)):
        parser.error("--online is a status option")
    if args.git_exe:
        os.environ["AWX_GIT_EXE"] = args.git_exe
    try:
        root = args.root.resolve()
        if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
            raise GitError("repository-root-required")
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
            publication_history(root)
        elif args.menu and sys.stdin.isatty() and not os.environ.get("AWX_NONINTERACTIVE"):
            interactive_menu(root)
        else:
            print_status(root, args.online)
    except (GitError, review.ReviewError) as error:
        print(f"HELD {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError):
        print("HELD I/O or timeout. Use --verify-candidate after an interrupted push.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
