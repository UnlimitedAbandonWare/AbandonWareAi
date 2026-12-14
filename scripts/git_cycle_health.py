"""Read Git cycle status, ownership, publication readiness, and daily receipts."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from git_auto_commit_policy import CycleError, emit, exact_root, gate, git_text, run, safe_regular
from git_backlog_triage import ownership
from git_conditional_push import targets_match

TASK = "AWX-DailyGitAutoCommit"


def scheduled_state(repo):
    if os.name != "nt":
        return "Unavailable"
    script = (
        f"try {{ $task = Get-ScheduledTask -TaskName '{TASK}' -TaskPath '\\' -ErrorAction Stop; "
        "if ($null -eq $task) { 'Missing' } else { [string]$task.State } } "
        "catch { if ($_.CategoryInfo.Category -eq 'ObjectNotFound' -and "
        "$_.FullyQualifiedErrorId -notmatch '0x80041003|AccessDenied') { 'Missing' } else { 'Unknown' } }"
    )
    try:
        state = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], repo, 20)
        return state.stdout.decode("ascii").strip() if state.returncode == 0 else "Unknown"
    except (CycleError, UnicodeError):
        return "Unknown"


def latest_daily(repo):
    for path in sorted((repo / "var" / "git-autocommit" / "daily").glob("????-??-??.json"), reverse=True):
        relative = path.relative_to(repo).as_posix()
        if not safe_regular(repo, relative):
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {"path": relative, "outcome": "unreadable"}
        if not isinstance(row, dict):
            return {"path": relative, "outcome": "unreadable"}
        units = row.get("units") if isinstance(row.get("units"), list) else []
        reasons = [u.get("deferred") for u in units if isinstance(u, dict) and isinstance(u.get("deferred"), str)]
        return {"path": relative, **{k: row.get(k) for k in (
            "outcome", "dryRun", "finishedAtUtc", "committedCount", "deferredCount")},
            "unitDeferredReasons": reasons}
    return None


def divergence(repo, ref):
    counts = git_text(repo, "rev-list", "--left-right", "--count", "HEAD..." + ref).split()
    return {"ahead": int(counts[0]), "behind": int(counts[1])} if len(counts) == 2 else None


def health(repo):
    if not exact_root(repo):
        canonical = gate.CANONICAL.resolve()
        if repo == canonical.parent / "main":
            return {"outcome": "legacy-snapshot", "warning": "main is the non-Git 2025-08-28 snapshot",
                    "canonicalRepo": str(canonical)}
        return {"outcome": "deferred", "deferred": "not-repo-root"}
    branch = git_text(repo, "branch", "--show-current")
    timestamp = git_text(repo, "log", "-1", "--format=%ct")
    git_dir = gate.git_dir(repo)
    target = git_text(repo, "config", "--local", "--get", "publish.allowTarget")
    ref = git_text(repo, "config", "--local", "--get", "publish.allowRef")
    try:
        _, lease_counts, claim_count = ownership(repo)
        ownership_deferred = None
    except CycleError as exc:
        lease_counts, claim_count, ownership_deferred = None, None, str(exc)
    return {"outcome": "observed", "branch": branch or None,
            "head": git_text(repo, "rev-parse", "--verify", "HEAD") or None,
            "lastCommitAgeSeconds": max(0, int(datetime.now(timezone.utc).timestamp()) - int(timestamp))
            if timestamp.isdecimal() else None,
            "trackingDivergence": divergence(repo, "refs/remotes/origin/" + branch) if branch else None,
            "originMainDivergence": divergence(repo, "refs/remotes/origin/main"),
            "indexLocked": (git_dir / "index.lock").exists() if git_dir else None,
            "userCommitWindowOpen": gate.user_commit_window_open(repo) is not None,
            "leaseCounts": lease_counts, "coordinatorClaimCount": claim_count,
            "ownershipDeferred": ownership_deferred, "latestDaily": latest_daily(repo),
            "scheduledTask": {"name": TASK, "state": scheduled_state(repo)},
            "publish": {"targetConfigured": bool(target), "refConfigured": bool(ref),
                        "refMatchesBranch": bool(branch and ref == "refs/heads/" + branch),
                        "ready": bool(branch and branch.casefold() not in {"main", "master"}
                                      and ref == "refs/heads/" + branch and target and targets_match(repo, target))}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = health(args.repo.resolve())
        return emit(report, 2 if report["outcome"] == "deferred" else 0)
    except CycleError as exc:
        return emit({"outcome": "deferred", "deferred": str(exc)}, 2)


if __name__ == "__main__":
    raise SystemExit(main())
