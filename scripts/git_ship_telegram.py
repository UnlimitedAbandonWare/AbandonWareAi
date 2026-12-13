"""Locally approved Git shipping and SHA-bound handoff for the Telegram bridge."""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from urllib.error import URLError
from urllib.request import build_opener

import git_ship
import git_ship_concurrency as concurrency
import git_ship_easy as easy
import git_ship_env
import git_ship_main as main_ship
import git_ship_report
import git_ship_reviewed_main as reviewed
import git_ship_scope
import git_ship_sync as sync
import git_shared_context as shared


REPOSITORY = "UnlimitedAbandonWare/AbandonWareAi"
GITHUB = f"https://github.com/{REPOSITORY}"
STATE = Path("var/git-ship-telegram")
LOCK = (f"{STATE.as_posix()}/ship.lock",)
OID = re.compile(r"[0-9a-f]{40}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
TASK = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\Z")
OPERATIONS = {"main", "easy"}
CONTEXT_BRANCHES = {"codex/owned-runtime-browser-restart", "codex/git-shared-context-20261130"}
PROTECTED_CONTROL_PATHS = frozenset({
    ".gitignore", ".gitattributes", ".gitmodules", "configs/git-branch-context.json",
    "configs/git-guard-allow.json", "scripts/git_guard_fast.py", "scripts/git_staged_guard.py",
    "scripts/git_publish_review.py", "scripts/git_secret_guard.ps1",
})
REASONS = frozenset({
    "unsafe-state-path", "local-approval-required", "invalid-approval", "branch-or-head-changed",
    "remote-baseline-changed", "approved-path-held-or-changed", "approved-content-changed",
    "unapproved-local-commits-or-remote-drift", "approved-file-unavailable", "sensitive-content",
    "approved-blob-unavailable", "approved-file-not-text", "protected-or-private-path",
    "remote-baseline-unavailable", "context-origin-outside-scope", "approval-operation-mismatch",
    "publish-approval-required", "initial-integration-requires-local-review", "git-operation-active",
    "interrupted-review-required", "branch-head-or-remote-changed", "remote-main-changed-before-push",
    "remote-source-changed", "remote-conflict", "remote-diverged", "remote-changed-before-push",
    "auth-required", "rate-limit", "remote-auth-failed", "remote-rate-limited", "git-timeout",
    "sensitive-content-or-guard", "git-or-receipt-unavailable", "invalid-update-id",
    "request-predates-approval", "request-expired", "reconciled-locally", "no-interrupted-operation",
    "merge-conflict", "initial-merge-conflict", "candidate-test-failed", "configured-snapshot-base-unavailable",
    "remote-verify-incomplete", "remote-postimage-mismatch", "quarantined-bulk-delete-wave",
    "worktree-secret-or-guard-blocked", "ownership-changed-before-commit", "index-lock",
    "publication-guard-missing", "publication-guard-outdated", "publication-guard-changed",
})


def hold(reason):
    raise git_ship.ShipError(git_ship.EXIT_POLICY, reason)


def state_dir(root):
    directory = root / STATE
    for entry in (directory.parent, directory, directory / "selection.json", directory / "requests.sqlite3"):
        if entry.is_symlink() or (entry.exists() and concurrency._has_reparse_bit(entry)):
            hold("unsafe-state-path")
    return directory


def full_sha(value, pattern=OID):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


@dataclass(frozen=True)
class Approval:
    task: str
    operation: str
    branch: str
    head: str
    source: str
    main: str | None
    hashes: dict
    blobs: dict
    issued_at: int
    approval_id: str

    @classmethod
    def load(cls, path):
        try:
            if path.stat().st_size > 128 * 1024:
                hold("invalid-approval")
            value = cls(**json.loads(path.read_bytes()))
        except FileNotFoundError:
            hold("local-approval-required")
        except (ValueError, TypeError):
            hold("invalid-approval")
        if (not isinstance(value.task, str) or not TASK.fullmatch(value.task)
                or not isinstance(value.operation, str) or value.operation not in OPERATIONS
                or not isinstance(value.branch, str) or not value.branch
                or not full_sha(value.head) or not full_sha(value.source)
                or (value.operation == "main" and not full_sha(value.main))
                or not isinstance(value.hashes, dict) or not isinstance(value.blobs, dict)
                or type(value.issued_at) is not int or not 0 < value.issued_at <= time.time()
                or not isinstance(value.approval_id, str) or not re.fullmatch(r"[0-9a-f]{32}", value.approval_id)
                or value.hashes.keys() != value.blobs.keys() or len(value.hashes) > 80):
            hold("invalid-approval")
        for name, digest in value.hashes.items():
            if (not public_path(name) or not full_sha(digest, SHA256)
                    or not full_sha(value.blobs[name])):
                hold("invalid-approval")
        return value

    def check_base(self, git, source, *, main=None):
        if self.branch != easy._ship_branch(git) or self.head != git_ship.head_sha(git):
            hold("branch-or-head-changed")
        if self.source != source or (main is not None and self.main != main):
            hold("remote-baseline-changed")

    def require_paths(self, paths):
        if set(paths) != self.hashes.keys():
            hold("approved-path-held-or-changed")

    def select(self, ready):
        chosen = {path: row for path, row in ready.items() if path in self.hashes}
        self.require_paths(chosen)
        return chosen


def public_path(path):
    try:
        return (concurrency.normalize_repo_path(path) == path and reviewed.path_class(path) == "selectable"
                and path.lower() not in PROTECTED_CONTROL_PATHS)
    except ValueError:
        return False


def remote_tip(git, root, branch):
    return sync._ls_remote_sha(git, root, "origin", branch)


def verify_source_ownership(git, root, head, source):
    if head == source:
        return
    # Ship Easy stores this mapping after a verified clean projection.
    prior = main_ship.main_source.conditional_push._load_state(root, easy._ship_branch(git))
    if prior.get("sourceHead") != head or prior.get("publishedOid") != source:
        hold("unapproved-local-commits-or-remote-drift")


def approve_file(git, root, path, digest):
    target = root / path
    if not digest or not target.is_file() or target.stat().st_size > 2 * 1024 * 1024:
        hold("approved-file-unavailable")
    body = target.read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        hold("approved-content-changed")
    if b"\0" in body or reviewed.private_content(body):
        hold("sensitive-content")
    try:
        body.decode("utf-8-sig")
    except UnicodeError:
        hold("approved-file-not-text")
    proc = concurrency._run_git(git, root, ["hash-object", f"--path={path}", "--stdin"], data=body)
    blob = proc.stdout.decode("ascii", errors="replace").strip()
    if proc.returncode or not full_sha(blob):
        hold("approved-blob-unavailable")
    return blob


def create_approval(git, root, operation, task, paths):
    if not TASK.fullmatch(task) or len(paths) > 80 or len(set(paths)) != len(paths):
        hold("invalid-approval")
    if not all(public_path(path) for path in paths):
        hold("protected-or-private-path")
    branch, head = easy._ship_branch(git), git_ship.head_sha(git)
    configured = main_ship.main_merge.load_branch_config(root)["workBranch"]
    if branch != configured or branch in sync.PROTECTED_BRANCHES or not full_sha(head):
        hold("branch-or-head-changed")
    source = remote_tip(git, root, branch)
    main = remote_tip(git, root, "main") if operation == "main" else None
    if not full_sha(source) or (operation == "main" and not full_sha(main)):
        hold("remote-baseline-unavailable")
    verify_source_ownership(git, root, head, source)
    hashes = concurrency.hash_worktree_files(root, paths)
    blobs = {path: approve_file(git, root, path, hashes[path]) for path in paths}
    result = Approval(task, operation, branch, head, source, main, hashes, blobs, int(time.time()), uuid.uuid4().hex)
    git_ship_report._write_json(state_dir(root) / "selection.json", vars(result))
    return {"status": "approved", "task": task, "branch": branch, "pathCount": len(paths)}


def stable_receipt(operation, approval, summary, code):
    branch = summary.get("branch")
    expected_branch = "main" if operation == "main" else approval.branch
    local, remote = summary.get("localSha"), summary.get("remoteSha")
    candidate = summary.get("publishedOid") or summary.get("commitSha") or local
    verified = code == 0 and summary.get("verified") is True and full_sha(remote) and candidate == remote
    fallback = verified and operation == "main" and branch == f"release/main-sync-{remote[:12]}"
    status = "verified" if verified and branch == expected_branch else "pr-required" if fallback else "held"
    error = str(summary.get("error") or "").partition(" | ")[0].partition(":")[0].lower().replace("_", "-")
    step = summary.get("failedStep")
    classified = {"auth": "auth-required", "lock": "git-operation-active", "scan": "sensitive-content-or-guard"}
    reason = error if error in REASONS else classified.get(step, "verification-incomplete")
    if status == "held" and code == git_ship.EXIT_SECRET:
        reason = "sensitive-content-or-guard"
    return {"status": status, "task": approval.task, "operation": operation,
            "branch": branch if verified and (fallback or branch == expected_branch) else expected_branch,
            "localSha": local if full_sha(local) else None, "remoteSha": remote if verified else None,
            "sourceLocalSha": summary.get("sourceLocalSha") if full_sha(summary.get("sourceLocalSha")) else None,
            "sourceRemoteSha": summary.get("sourceRemoteSha") if full_sha(summary.get("sourceRemoteSha")) else None,
            "reason": reason if status == "held" else None, "shipped": int(summary.get("shipped", 0))}


def execute(git, root, operation, approval, *, fixture=False, out=lambda _: None):
    summary = {}
    approval.check_base(git, remote_tip(git, root, approval.branch))
    verify_source_ownership(git, root, approval.head, approval.source)
    if concurrency.hash_worktree_files(root, approval.hashes) != approval.hashes:
        hold("approved-content-changed")
    options = dict(allow_local_remote=fixture, max_retries=0, out=out, approval=approval, result_out=summary)
    if operation == "main":
        code = main_ship.one_click_main_flow(git, root, **options)
    else:
        code = easy.one_click_ship_flow(git, root, non_interactive=True, **options)
    return stable_receipt(operation, approval, summary, code)


def check_publication_guard(git, root):
    try:
        shared.verify_hook(root)
    except shared.ContextError as exc:
        hold(exc.reason if exc.reason in REASONS else "publication-guard-changed")
    if git.run(["diff-index", "--quiet", "HEAD", "--", ".githooks/pre-commit", "scripts/git_staged_guard.py"])[0]:
        hold("publication-guard-changed")


def connect(directory):
    db = sqlite3.connect(directory / "requests.sqlite3", timeout=2)
    db.execute("CREATE TABLE IF NOT EXISTS requests (seq INTEGER PRIMARY KEY, id INTEGER UNIQUE, "
               "approval TEXT UNIQUE, task TEXT NOT NULL, result TEXT)")
    return db


def known_request(db, update_id, digest):
    prior = db.execute("SELECT task, result FROM requests WHERE id = ? OR approval = ?",
                       (update_id, digest)).fetchone()
    if prior:
        if prior[1] is None:
            return {"status": "held", "reason": "interrupted-review-required", "task": prior[0]}
        return {**json.loads(prior[1]), "replay": True}
    if db.execute("SELECT 1 FROM requests WHERE result IS NULL LIMIT 1").fetchone():
        return {"status": "held", "reason": "interrupted-review-required"}
    return None


def dispatch(git, root, operation, update_id, sent_at, *, fixture=False):
    directory = state_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with concurrency.ShipLock(root, timeout_s=0, lock_paths=LOCK), closing(connect(directory)) as db:
            prior = known_request(db, update_id, None)
            if prior:
                return prior
            approval = Approval.load(directory / "selection.json")
            if approval.operation != operation:
                hold("approval-operation-mismatch")
            if sent_at <= approval.issued_at:
                hold("request-predates-approval")
            if not -30 <= time.time() - sent_at <= 300:
                hold("request-expired")
            digest = shared.digest(shared.encoded(vars(approval)))
            prior = known_request(db, update_id, digest)
            if prior:
                return prior
            with db:
                db.execute("INSERT INTO requests (id, approval, task) VALUES (?, ?, ?)",
                           (update_id, digest, approval.task))
            try:
                result = execute(git, root, operation, approval, fixture=fixture)
            except (git_ship.ShipError, sync.SyncFailure) as exc:
                error = getattr(exc, "message", None) or getattr(exc, "reason", None)
                result = stable_receipt(operation, approval, {"error": error}, 1)
            with db:
                db.execute("UPDATE requests SET result = ? WHERE id = ?", (json.dumps(result), update_id))
            return result
    except concurrency.ShipLockTimeout:
        return {"status": "held", "reason": "git-operation-active"}


def reconcile(git, root, task, local, source, main):
    directory = state_dir(root)
    if not (directory / "requests.sqlite3").is_file():
        hold("no-interrupted-operation")
    with concurrency.ShipLock(root, timeout_s=0, lock_paths=LOCK), closing(connect(directory)) as db:
        pending = db.execute("SELECT id FROM requests WHERE task = ? AND result IS NULL", (task,)).fetchone()
        if not pending:
            hold("no-interrupted-operation")
        branch = easy._ship_branch(git)
        if (not branch or local != git_ship.head_sha(git) or source != remote_tip(git, root, branch)
                or main != remote_tip(git, root, "main")):
            hold("remote-baseline-changed")
        result = {"status": "held", "task": task, "reason": "reconciled-locally", "localSha": local}
        with db:
            db.execute("UPDATE requests SET result = ? WHERE id = ?", (json.dumps(result), pending[0]))
        return result


def checkpoint(git, root, branch, source, *, fixture=False):
    if not fixture and branch not in CONTEXT_BRANCHES:
        return {"contextState": "unsupported-branch"}
    tip = remote_tip(git, root, f"ai-context/{branch}")
    if not full_sha(tip):
        return {"contextState": "pending"}
    raw = git.try_out(["show", f"{tip}:CHECKPOINT.json"])
    if not raw and not fixture:
        url = f"https://raw.githubusercontent.com/{REPOSITORY}/{tip}/CHECKPOINT.json"
        try:
            with build_opener(git_ship_env._NoRedirect()).open(url, timeout=6) as response:
                raw = response.read(16385)
        except (OSError, URLError):
            return {"contextState": "checkpoint-unavailable"}
    try:
        value = json.loads(raw) if raw and len(raw) <= 16384 else None
    except (ValueError, UnicodeError):
        value = None
    if (not isinstance(value, dict) or value.get("state") != "published"
            or value.get("branch") != branch or value.get("sourceSha") != source):
        return {"contextState": "stale-or-unverified"}
    return {"contextState": "current", "contextUrl": f"{GITHUB}/blob/{tip}/CHECKPOINT.json"}


def status(git, root, signal=False, *, fixture=False):
    branch, head = easy._ship_branch(git), git_ship.head_sha(git)
    if not branch or not full_sha(head):
        hold("branch-or-head-changed")
    source, main = remote_tip(git, root, branch), remote_tip(git, root, "main")
    rows = git_ship_scope._parse_porcelain_z(git.out(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"]))
    result = {"status": "observed", "branch": branch, "localSha": head, "remoteSha": source,
              "mainSha": main, "changes": len(rows), "staged": sum(row["status"][0] not in " ?" for row in rows)}
    db_path = state_dir(root) / "requests.sqlite3"
    if db_path.is_file():
        with closing(sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=2)) as db:
            last = db.execute("SELECT task, result FROM requests ORDER BY seq DESC LIMIT 1").fetchone()
        if last:
            result["last"] = json.loads(last[1]) if last[1] else {"task": last[0], "status": "interrupted-or-running"}
    if signal and full_sha(source):
        result.update(checkpoint(git, root, branch, source, fixture=fixture))
        if result.get("contextUrl") and remote_tip(git, root, branch) != source:
            result.pop("contextUrl")
            result["contextState"] = "source-changed-during-observation"
        else:
            result["sourceUrl"] = f"{GITHUB}/commit/{source}"
    return result


def render(result):
    state = result["status"]
    lines = [{"verified": "원격 반영 확인", "pr-required": "PR용 브랜치 반영 확인. main 병합 대기",
              "held": "Git 작업 보류", "observed": "Git 상태"}[state]]
    if result.get("replay"):
        lines[0] += " · 기존 실행 결과"
    for key, label in (("task", "작업"), ("branch", "브랜치"), ("localSha", "로컬 SHA"),
                       ("remoteSha", "원격 SHA"), ("mainSha", "main SHA"),
                       ("sourceLocalSha", "작업 브랜치 로컬 SHA"), ("sourceRemoteSha", "작업 브랜치 원격 SHA"),
                       ("reason", "사유")):
        if result.get(key) is not None:
            lines.append(f"{label} {result[key]}")
    if "changes" in result:
        lines.append(f"변경 {result['changes']}개 · staging {result['staged']}개")
    if result.get("shipped"):
        lines.append(f"승인된 커밋 경로 {result['shipped']}개")
    if state in {"verified", "pr-required"}:
        lines.append(f"{GITHUB}/commit/{result['remoteSha']}")
    if result.get("sourceUrl"):
        lines.append(result["sourceUrl"])
    if result.get("contextState"):
        lines.append(result.get("contextUrl") or f"GitHub 인계 상태 {result['contextState']}")
    if result.get("last"):
        last = result["last"]
        current = last.get("remoteSha") is not None and (
            (last.get("branch") == result["branch"] and last["remoteSha"] == result["remoteSha"])
            or (last.get("branch") == "main" and last["remoteSha"] == result["mainSha"]))
        lines.append(f"최근 실행 {last.get('task', '-')} · {last['status']} · {'현재 ref 일치' if current else '현재 ref 반영 근거 없음'}")
    return "\n".join(lines)


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    approval = commands.add_parser("approve")
    approval.add_argument("operation", choices=sorted(OPERATIONS))
    approval.add_argument("task")
    approval.add_argument("paths", nargs="*")
    run = commands.add_parser("run")
    run.add_argument("operation", choices=sorted(OPERATIONS))
    run.add_argument("update_id", type=int)
    run.add_argument("sent_at", type=int)
    recovery = commands.add_parser("reconcile")
    for argument in ("task", "local", "source", "main"):
        recovery.add_argument(argument)
    commands.add_parser("status")
    commands.add_parser("signal")
    args = parser.parse_args()
    os.environ.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_OPTIONAL_LOCKS="0")
    root = Path(__file__).resolve().parent.parent
    git = reviewed.one_click_git(root)
    try:
        if Path(git.out(["rev-parse", "--show-toplevel"]).strip()).resolve() != root:
            hold("git-or-receipt-unavailable")
        shared.approved_remote(root, "origin")
        shared.approved_remote(root, "origin", push=True)
        if args.action in {"approve", "run"}:
            check_publication_guard(git, root)
        if args.action == "approve":
            print(json.dumps(create_approval(git, root, args.operation, args.task, args.paths)))
            return
        if args.action == "run":
            if not 0 < args.update_id <= 2**63 - 1:
                hold("invalid-update-id")
            os.environ["AWX_PUBLISH_APPROVED"] = "1"
            result = dispatch(git, root, args.operation, args.update_id, args.sent_at)
        elif args.action == "reconcile":
            if not all(full_sha(oid) for oid in (args.local, args.source, args.main)):
                hold("remote-baseline-unavailable")
            result = reconcile(git, root, args.task, args.local, args.source, args.main)
        else:
            result = status(git, root, signal=args.action == "signal")
    except (git_ship.ShipError, sync.SyncFailure, shared.ContextError) as exc:
        reason = getattr(exc, "message", None) or getattr(exc, "reason", None)
        result = {"status": "held", "reason": reason if reason in REASONS else "git-policy"}
    except concurrency.ShipLockTimeout:
        result = {"status": "held", "reason": "git-operation-active"}
    except (OSError, sqlite3.Error, ValueError):
        result = {"status": "held", "reason": "git-or-receipt-unavailable"}
    print(render(result))
    return git_ship.EXIT_POLICY if args.action == "approve" or (
        args.action == "reconcile" and result.get("reason") != "reconciled-locally"
    ) else 0


if __name__ == "__main__":
    raise SystemExit(cli())
