"""Verify and commit an explicit owned unit through agent_git_vibe_commit.py."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import time
import uuid

from agent_git_vibe_commit import journal_note, task_id_safe
from central_exec_coordinator import CoordError, Store
from conditional_local_git import DEFAULT_LOCK_WAIT_MS, LOCK_WAIT_POLL_SECONDS
from git_auto_commit_policy import (
    CycleError, MAX_DELETIONS, MAX_PATHS, OID, emit, exact_root, format_commit_message, gate, git,
    area, git_text, infer_verify_commands, postimages, run, safe_regular, selectable, tool_json,
    valid_path, write_json,
)
from git_backlog_triage import bulk_areas, overlap, ownership, tracked_entries

VERIFY_TIMEOUT = 420
HELPER_TIMEOUT = 270
PUBLISH_TIMEOUT = 1600
VERIFY_RECEIPT_MAX_AGE_S = 1800
VERIFY_RECEIPT_MAX_BYTES = 1024 * 1024
SCHEMA = "awx.git-auto-commit.v1"


def load_selection(args):
    if bool(args.path) == bool(args.unit_plan):
        raise CycleError("selection-required")
    plan = {}
    if args.unit_plan:
        try:
            plan = json.loads(args.unit_plan.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise CycleError("invalid-unit-plan") from exc
        if isinstance(plan, dict) and "safeUnits" in plan:
            units = plan["safeUnits"]
            plan = units[0] if isinstance(units, list) and len(units) == 1 else None
        if not isinstance(plan, dict) or not isinstance(plan.get("paths"), list):
            raise CycleError("invalid-unit-plan")
    paths = args.path or plan["paths"]
    if (not paths or not all(valid_path(p) for p in paths)
            or len({p.casefold() for p in paths}) != len(paths)):
        raise CycleError("invalid-selected-paths")
    if len(paths) > MAX_PATHS:
        raise CycleError("blast-radius-paths")
    explicit_source = bool(args.path and args.verify_cmd and not args.queue_daily)
    if not all(selectable(p, explicit=explicit_source) for p in paths):
        raise CycleError("forbidden-or-temp-path")
    return sorted(paths), plan


def hooks_active(repo, name):
    hooks = git_text(repo, "config", "--path", "--get", "core.hooksPath")
    return (bool(hooks) and (repo / hooks).resolve() == repo / ".githooks"
            and safe_regular(repo, f".githooks/{name}")
            and (os.name == "nt" or os.access(repo / ".githooks" / name, os.X_OK)))


def selected_diff(repo, paths, images, allow_verified_deletions=False):
    tracked = tracked_entries(repo, paths)
    if any(row["status"][0] != " " for row in tracked):
        raise CycleError("selected-staging-conflict")
    dirty = {row["path"] for row in tracked}
    unknown = sorted(set(paths) - dirty)
    if unknown:
        result = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", *unknown)
        if result.returncode:
            raise CycleError("untracked-check-failed")
        dirty.update(item.decode("utf-8") for item in result.stdout.split(b"\0") if item)
    selected = [path for path in paths if path in dirty]
    deletions = [path for path in selected if images[path] is None]
    if len(deletions) > MAX_DELETIONS:
        raise CycleError("blast-radius-deletions")
    if deletions and not allow_verified_deletions:
        areas = bulk_areas(tracked_entries(repo))
        if any(area(path) in areas for path in deletions):
            raise CycleError("bulk-deletion-area")
    return selected


def wait_for_index(directory, receipt):
    if directory is None:
        raise CycleError("index-lock")
    lock = directory / "index.lock"
    started = time.monotonic()
    used_ms = receipt.get("indexLockWaitMs", 0)
    deadline = started + max(0, DEFAULT_LOCK_WAIT_MS - used_ms) / 1000
    while lock.exists():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            receipt["indexLockWaitMs"] = DEFAULT_LOCK_WAIT_MS
            raise CycleError("index-lock")
        time.sleep(min(LOCK_WAIT_POLL_SECONDS, remaining))
    receipt["indexLockWaitMs"] = used_ms + round((time.monotonic() - started) * 1000)


def recover_stale_empty_index_lock(repo, directory, receipt):
    import stat as stat_mod

    if directory is None:
        return False
    lock = directory / "index.lock"
    try:
        info = lock.lstat()
    except OSError:
        return False
    if (stat_mod.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not stat_mod.S_ISREG(info.st_mode) or info.st_size != 0):
        return False
    backup_rel = "data/agent-handoff/stale-index-lock"
    if not all(safe_regular(repo, rel, missing=True, directory=True)
               for rel in ("data", "data/agent-handoff", backup_rel)):
        return False
    report = gate.clear_stale_lock(
        repo, gate.DEFAULT_STALE_LOCK_DAYS, repo / backup_rel, empty_only=True
    )
    receipt["indexLockRecovery"] = {
        k: report.get(k) for k in ("action", "reason", "indexUnchanged") if k in report
    }
    return bool(report.get("ok")) and report.get("action") == "moved" and not lock.exists()


def guard_commit(repo, args, paths, receipt):
    directory = gate.git_dir(repo)
    lock_deferred = False
    try:
        wait_for_index(directory, receipt)
    except CycleError as exc:
        if str(exc) != "index-lock" or getattr(args, "dry_run", False):
            raise
        lock_deferred = True
    if gate.user_commit_window_open(repo) is not None:
        raise CycleError("user-commit-window-open")
    remote = gate.remote_status(repo)
    if remote["forbiddenRemote"] or remote["originMismatch"]:
        raise CycleError("repository-remote-policy")
    if not hooks_active(repo, "pre-commit"):
        raise CycleError("commit-hook-inactive")
    blocked, _, _ = ownership(repo, args.task_id, args.agent, live=True)
    if any(overlap(path, foreign) for path in paths for foreign in blocked):
        raise CycleError("foreign-lease-or-claim")
    if lock_deferred and not recover_stale_empty_index_lock(repo, directory, receipt):
        raise CycleError("index-lock")


def verify(repo, commands, receipt):
    for index, command in enumerate(commands, 1):
        started = time.monotonic()
        try:
            result = run(command, repo, VERIFY_TIMEOUT)
            code = result.returncode
            failure = None
        except CycleError as exc:
            code = None
            failure = str(exc)
        row = {"ordinal": index, "exit": code, "elapsedMs": round((time.monotonic() - started) * 1000)}
        if failure:
            row["reason"] = failure
        receipt["verification"].append(row)
        if code != 0:
            raise CycleError("verification-failed")
    receipt["verificationCompletedAtUtc"] = datetime.now(timezone.utc).isoformat()


def reuse_verification(repo, path, receipt):
    """Reuse a complete passing run tied to this HEAD, commands and byte hashes."""
    if path is None:
        return False
    receipt["verificationReuse"] = "invalidated"
    try:
        relative = (repo / path).absolute().relative_to(repo).as_posix()
        if (not valid_path(relative) or not relative.endswith(".json")
                or (not re.fullmatch(r"var/git-autocommit/runs/[0-9a-f]{32}\.json", relative)
                    and not selectable(relative))
                or not safe_regular(repo, relative)):
            return False
        with (repo / relative).open("rb") as stream:
            body = stream.read(VERIFY_RECEIPT_MAX_BYTES + 1)
        if len(body) > VERIFY_RECEIPT_MAX_BYTES:
            return False
        candidate = json.loads(body)
        completed = datetime.fromisoformat(candidate["verificationCompletedAtUtc"])
        age_s = (datetime.now(timezone.utc) - completed).total_seconds()
        rows = candidate["verification"]
        if (candidate.get("schemaVersion") != SCHEMA or candidate.get("dryRun") is not False
                or not 0 <= age_s <= VERIFY_RECEIPT_MAX_AGE_S
                or any(candidate.get(key) != receipt[key] for key in (
                    "branch", "headBefore", "paths", "postimages", "verificationContext", "verificationCount"))
                or any(image is None for image in receipt["postimages"].values())
                or not isinstance(rows, list) or len(rows) != receipt["verificationCount"]
                or any(row.get("ordinal") != i or type(row.get("exit")) is not int or row["exit"] != 0
                       for i, row in enumerate(rows, 1))):
            return False
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False
    receipt.update(verification=[{"ordinal": i, "exit": 0, "elapsedMs": 0, "reused": True}
                                 for i in range(1, len(rows) + 1)],
                   verificationCompletedAtUtc=candidate["verificationCompletedAtUtc"],
                   verificationReuse="reused")
    return True


def _evaluate_materiality(args, selected, commands):
    try:
        from dev_knowledge_catalog import evaluate_publication_materiality
    except ModuleNotFoundError:
        from scripts.dev_knowledge_catalog import evaluate_publication_materiality
    reports = getattr(args, "report_ref", None) or []
    deltas = getattr(args, "metric_delta", None) or []
    return evaluate_publication_materiality({
        "verifiedCheckCount": len(commands),
        "reliabilityTier": "test-verified" if commands else "",
        "decision": getattr(args, "decision", None) or "",
        "reportRef": reports[0] if reports else "",
        "metricDelta": deltas[0] if deltas else "",
        "paths": selected,
    })


def commit(repo, args, paths, message, receipt):
    # The daily runner generates a new task ID, unlike callers with an open journal.
    # Reserve that ID before invoking the helper so a replay cannot commit twice.
    if (args.agent == "daily-git-autocommit" and args.auto_verify and not args.dry_run
            and re.fullmatch(r"daily-(?:auto-[0-9a-f]{12}-[1-9][0-9]*|[0-9a-f]{32})", args.task_id)):
        from work_journal import open_journal
        try:
            open_journal(repo, args.task_id, args.agent, "Preserve verified daily unit", paths)
        except (OSError, ValueError) as exc:
            raise CycleError("daily-journal-needs-reconciliation") from exc
        receipt["dailyJournalOpened"] = True
    with tempfile.TemporaryDirectory(prefix="awx-auto-commit-") as folder:
        msg = Path(folder) / "message.txt"
        msg.write_text(message, encoding="utf-8", newline="\n")
        cmd = ["--repo", str(repo), "--message-file", str(msg), "--task-id", args.task_id,
               "--agent", args.agent, "--preserve-foreign-staged", "--no-stale-lock-clear"]
        if getattr(args, "decision", None):
            cmd.extend(("--decision", args.decision))
        for ref in (getattr(args, "report_ref", None) or []):
            cmd.extend(("--report-ref", ref))
        for delta in (getattr(args, "metric_delta", None) or []):
            cmd.extend(("--metric-delta", delta))
        if args.experience_json:
            cmd.extend(("--experience-json", args.experience_json))
        for path in paths:
            cmd.extend(("--path", path))
        code, result = tool_json(repo, "agent_git_vibe_commit.py", cmd, HELPER_TIMEOUT)
    sha = result.get("committed") or (result.get("detail") or {}).get("commit")
    receipt.update(committed=sha, helperExit=code,
                   foreignStagingPreserved=result.get("foreignStagingPreserved"),
                   journalNote=result.get("journalNote"),
                   journalNoteExperience=result.get("journalNoteExperience"))
    if code or result.get("outcome") not in {"committed", "noop"}:
        # A post-commit failure can already have advanced HEAD. Retain that SHA.
        raise CycleError("commit-recorded-needs-reconciliation" if sha else
                         result.get("deferred", "commit-helper-deferred"))
    receipt["outcome"] = result["outcome"]


def _link_verification_receipt(repo, task_id, receipt):
    """Link the persisted audit to its exact commit, even if publication stopped."""
    sha = receipt.get("committed")
    ref = receipt["receipt"]
    rows = receipt["verification"]
    if (not isinstance(sha, str) or not OID.fullmatch(sha) or not task_id_safe(task_id)
            or not rows or len(rows) != receipt.get("verificationCount")
            or not receipt.get("verificationCompletedAtUtc")
            or any(type(row.get("exit")) is not int or row["exit"] != 0 for row in rows)):
        return
    receipt["journalNoteVerification"] = journal_note(
        repo, task_id, f"AUTO:verification-receipt committed={sha}", commit=sha, ref=ref)


def publish_if_requested(repo, args, receipt):
    if not args.push_approved_branch or args.dry_run or receipt.get("outcome") not in {"committed", "noop"}:
        return
    cmd = ["--repo", str(repo), "--json", "--apply"]
    if getattr(args, "allow_clean_projection", False):
        cmd.append("--allow-clean-projection")
    if getattr(args, "verify_remote_api", False):
        cmd.append("--verify-remote-api")
    try:
        code, result = tool_json(repo, "git_conditional_push.py", cmd, PUBLISH_TIMEOUT)
        receipt["publish"] = {**result, "exit": code}
    except CycleError as exc:
        receipt["publish"] = {"outcome": "deferred", "statusClass": "publish_failed", "deferred": str(exc)}
        raise CycleError("publish-" + str(exc)) from exc
    if code or result.get("outcome") not in {"pushed", "noop"}:
        reason = str(result.get("deferred") or result.get("outcome") or "failed")
        if reason == "remote-verify-incomplete":
            raise CycleError("remote-verify-incomplete")
        raise CycleError(reason if reason.startswith("publish-") else "publish-" + reason)
    if result.get("outcome") == "pushed":
        receipt["statusClass"] = result.get("statusClass", "published_verified")


def run_unit(repo, args, receipt):
    paths, plan = load_selection(args)
    branch = git_text(repo, "branch", "--show-current")
    head = git_text(repo, "rev-parse", "--verify", "HEAD")
    receipt.update(branch=branch, headBefore=head)
    if not branch or plan.get("branch", branch) != branch:
        raise CycleError("branch-changed-or-detached")
    images = postimages(repo, paths, scan=True)
    if "postimages" in plan and plan["postimages"] != images:
        raise CycleError("unit-postimage-changed")
    allow_del = bool(getattr(args, "allow_verified_deletions", False)
                     and args.path and args.verify_cmd and not args.queue_daily)
    selected = selected_diff(repo, paths, images, allow_verified_deletions=allow_del)
    receipt["paths"] = selected
    unchanged = [p for p in paths if p not in selected]
    if unchanged:
        receipt["unchangedSkippedPaths"] = unchanged
    if not selected:
        receipt["outcome"] = "noop"
        receipt["statusClass"] = "noop"
        publish_if_requested(repo, args, receipt)
        return
    if not task_id_safe(args.task_id) or not task_id_safe(args.agent):
        raise CycleError("invalid-task-or-agent")
    purpose = args.purpose or plan.get("purpose")
    if not isinstance(purpose, str) or not 1 <= len(purpose.strip()) <= 260:
        raise CycleError("purpose-required")
    commands = list(args.verify_cmd or [])
    if args.auto_verify:
        commands.extend(infer_verify_commands(repo, selected))
    commands = list(dict.fromkeys(commands))
    if not commands or len(commands) > 24:
        raise CycleError("verification-required")
    parsed = [shlex.split(command) for command in commands]
    if any(not command for command in parsed):
        raise CycleError("invalid-verification-command")
    # On Windows a bare python child may resolve to the venv's base interpreter.
    for command in parsed:
        if command[0] == "python":
            command[0] = sys.executable
    scripts = {token for command in parsed for token in command[1:]
               if token.startswith("scripts/") and valid_path(token)}
    verification_images = postimages(repo, sorted(scripts), scan=True)
    message = format_commit_message(purpose, purpose,
                                    f"{len(commands)} focused check(s) passed (audit {receipt['runId']})",
                                    "Owned paths only. Preserve foreign staging and require active hooks.")
    receipt.update(postimages={name: images[name] for name in selected},
                   verificationCount=len(commands),
                   verificationContext=sha256(json.dumps([parsed, verification_images],
                                                          sort_keys=True).encode("utf-8")).hexdigest())
    guard_commit(repo, args, selected, receipt)
    if getattr(args, "require_materiality", False):
        mat = _evaluate_materiality(args, selected, commands)
        receipt["materiality"] = mat
        if not mat.get("publishAllowed"):
            raise CycleError("materiality-threshold-not-met")
    if args.dry_run:
        receipt["outcome"] = "plan"
        receipt["statusClass"] = "plan_only"
        if args.queue_daily:
            relative = f"var/git-autocommit/daily-queue/{receipt['runId']}.json"
            if not safe_regular(repo, relative, missing=True):
                raise CycleError("queue-path-unsafe")
            write_json(repo / relative, {"branch": branch, "paths": selected,
                                         "postimages": receipt["postimages"], "purpose": purpose})
            receipt["queuedUnit"] = relative
        return
    if not reuse_verification(repo, args.reuse_verify_receipt, receipt):
        verify(repo, parsed, receipt)
    guard_commit(repo, args, selected, receipt)
    if (postimages(repo, paths, scan=True) != images
            or postimages(repo, sorted(scripts), scan=True) != verification_images
            or selected_diff(repo, paths, images, allow_verified_deletions=allow_del) != selected
            or git_text(repo, "rev-parse", "--verify", "HEAD") != head
            or git_text(repo, "branch", "--show-current") != branch):
        raise CycleError("candidate-changed-after-verification")
    commit(repo, args, selected, message, receipt)
    receipt["statusClass"] = "committed_local" if receipt["outcome"] == "committed" else "noop"
    publish_if_requested(repo, args, receipt)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", type=Path)
    parser.add_argument("--path", action="append")
    parser.add_argument("--unit-plan", type=Path)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--agent", default="codex")
    parser.add_argument("--purpose")
    parser.add_argument("--verify-cmd", action="append")
    parser.add_argument("--auto-verify", action="store_true")
    parser.add_argument("--reuse-verify-receipt", type=Path,
                        help="Reuse a passing orchestrator JSON receipt inside the repo for up to 1800 seconds")
    parser.add_argument("--experience-json")
    parser.add_argument("--decision", default=None, help="Selected Decision trailer")
    parser.add_argument("--report-ref", action="append", default=None, help="Verified repo-relative Report-Ref trailer")
    parser.add_argument("--metric-delta", action="append", default=None, help="Verified Metric-Delta trailer")
    parser.add_argument("--require-materiality", action="store_true",
                        help="Defer low-value/unsubstantiated churn via dev_knowledge_catalog materiality gate")
    parser.add_argument("--push-approved-branch", action="store_true")
    parser.add_argument("--allow-clean-projection", action="store_true")
    parser.add_argument("--verify-remote-api", action="store_true")
    parser.add_argument("--allow-verified-deletions", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--queue-daily", action="store_true",
                        help="Queue the reviewed postimages for the daily task during an auto-verify dry run")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    receipt = {"schemaVersion": SCHEMA, "runId": uuid.uuid4().hex,
               "startedAtUtc": datetime.now(timezone.utc).isoformat(), "dryRun": args.dry_run,
               "verification": [], "paths": [], "committed": None, "deferred": None}
    if task_id_safe(args.task_id):
        receipt["taskId"] = args.task_id
    log = None
    code = 0
    try:
        if not exact_root(repo) or not gate.repo_allowed(repo):
            raise CycleError("repo-not-allowed")
        audit_path = repo / "var" / "git-autocommit" / "runs" / (receipt["runId"] + ".json")
        if not safe_regular(repo, audit_path.relative_to(repo).as_posix(), missing=True):
            raise CycleError("audit-path-unsafe")
        # Reserve the receipt before any commit. The shared cycle lock serializes
        # concurrent verified units; the existing helper owns the Git index lock.
        write_json(audit_path, {**receipt, "outcome": "started"})
        log = audit_path
        if args.queue_daily and (not args.dry_run or not args.auto_verify or args.verify_cmd):
            raise CycleError("queue-requires-auto-verify-preview")
        if not safe_regular(repo, "var/git-autocommit/state.lock", missing=True):
            raise CycleError("cycle-lock-path-unsafe")
        with Store(log.parent.parent).mutex():
            run_unit(repo, args, receipt)
    except CycleError as exc:
        reason = str(exc)
        status_class = "pushed_verify_incomplete" if reason == "remote-verify-incomplete" else "deferred_hold"
        receipt.update(outcome="deferred", deferred=reason, statusClass=status_class)
        code = 2
    except CoordError:
        receipt.update(outcome="deferred", deferred="cycle-lock-busy", statusClass="deferred_hold")
        code = 2
    except (OSError, ValueError):
        receipt.update(outcome="deferred", deferred="cycle-input-or-io-error", statusClass="deferred_hold")
        code = 2
    if log is not None and log.exists():
        pending_link = receipt.get("dailyJournalOpened") and receipt.get("committed")
        hold = dict(outcome="deferred", deferred="commit-recorded-needs-reconciliation",
                    statusClass="deferred_hold")
        try:
            receipt["receipt"] = log.relative_to(repo).as_posix()
            # Persist the SHA before linking. Interruption must leave a recoverable
            # hold, never a successful audit with an unconfirmed journal link.
            write_json(log, {**receipt, **hold} if pending_link else receipt)
        except OSError:
            receipt.update(outcome="deferred", deferred="audit-write-failed", statusClass="deferred_hold")
            code = 2
        else:
            _link_verification_receipt(repo, args.task_id, receipt)
            if receipt.get("dailyJournalOpened"):
                from work_journal import close_journal
                linked = receipt.get("journalNoteVerification") == "ok" and receipt.get("helperExit") == 0
                try:
                    if linked or not pending_link:
                        close_journal(repo, args.task_id, "verified" if linked else "partial",
                                      f"Daily unit {receipt['runId']} verification link: {linked}",
                                      touch_status=False)
                except (OSError, ValueError):
                    linked = False
                if not linked and pending_link:
                    receipt.update(hold)
                    code = 2
            if pending_link:
                try:
                    write_json(log, receipt)
                except OSError:
                    receipt.update(outcome="deferred", deferred="audit-write-failed", statusClass="deferred_hold")
                    code = 2
    return emit(receipt, code)


if __name__ == "__main__":
    raise SystemExit(main())
