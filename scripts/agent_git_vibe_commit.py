#!/usr/bin/env python3
"""One-call local commit orchestrator for agents (awx.agent-git-vibe-commit.v1).

Once an agent decides "this owned work may be committed" (goal met, or the
user said 커밋해/git 정리), this is the ONLY entry point it needs:

    python -B scripts/agent_git_vibe_commit.py --repo . \
        --path <owned-path> [--path ...] --message-file <file>

Flow: repo gate -> stale 0-byte index.lock soft-clear -> owned-path
add+scan+commit through scripts/conditional_local_git.py. The default staging
mode preserves foreign staged entries byte-identical (commit
--preserve-foreign-staged); --strict-staging switches to the exact-match
staged-set contract. --untrack-ignored instead asks commit_selected to drop
ignored-but-tracked selected paths from the index only (worktree kept);
every selected path counts as a deletion and it cannot combine with
--strict-staging. --dry-run prints the add/scan/commit plan without
mutating the index.

stdout is exactly one JSON line:
  {"outcome":"committed","committed":"<sha>","deferred":null,...}
  {"outcome":"noop","committed":null,"deferred":null,"reason":"no-selected-changes",...}
  {"outcome":"deferred","committed":null,"deferred":"<reason>",...}
  {"outcome":"plan","dryRun":true,"deferred":<reason|null>,...}

Never pushes, never unstages foreign paths, never deletes .git internals; a
non-empty or actively-written index.lock is preserved, not removed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conditional_local_git as gate  # noqa: E402
from codex_git_inspect import (EXPERIENCE_TRAILERS, EXPERIENCE_VALUE_BYTES,  # noqa: E402
                               experience_secret)

SCHEMA = "awx.agent-git-vibe-commit.v1"
DEFAULT_STALE_LOCK_DAYS = gate.DEFAULT_STALE_LOCK_DAYS  # TTL SSOT는 게이트 소유(6h)
TASK_ID_LABEL = "Task-Id"
TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
DOCTOR_TIMEOUT_SECONDS = 60
PUBLISH_REVIEW_TIMEOUT_SECONDS = 180
REPEATED_TRAILERS = {"Failed-Approach", "Pattern", "Follow-Up", "Report-Ref", "Metric-Delta"}
_REPORT_REF_RE = re.compile(
    r"^(?:docs/|portfolio/|\.ai-context/|scripts/|README\.md|AGENTS\.md)"
    r"[A-Za-z0-9._/-]*(?::\d+(?:-\d+)?|#[A-Za-z0-9_.-]+)?$"
)
MAX_TRAILER_VALUES = 8
MAX_EXPERIENCE_JSON_BYTES = 32768
MAX_EXPERIENCE_SUMMARY_CHARS = 1200
DIFF_LINE = re.compile(
    r"(?im)^\s*(?:diff --git |@@ |--- [ab]/|\+\+\+ [ab]/|index [0-9a-f]{7,}\.\."
    r"|(?:Changed-Files|Files|Modified-Files)\s*:)"
)
MESSAGE_LABEL_KEYS = {"reason", "verify", "constraint", "이유", "검증", "제약"}


def emit(payload: dict, code: int) -> int:
    payload.setdefault("schemaVersion", SCHEMA)
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True))
    return code


def deferred(reason: str, code: int = 2, **extra) -> dict:
    return {"outcome": "deferred", "committed": None, "deferred": reason,
            "reason": reason, "exit": code, **extra}


def normalize_paths(raw_paths: list[str], *, allow_untrack: bool = False) -> tuple[list[str] | None, dict | None]:
    paths: list[str] = []
    for raw in raw_paths:
        norm = raw.strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm or norm.startswith("-"):
            return None, deferred("invalid-selected-path", 2, badPath=raw)
        lowered = norm.lower()
        if (lowered.startswith("../") or lowered == ".." or Path(norm).is_absolute()
                or lowered.startswith(".git/") or "/.git/" in f"/{lowered}"
                or (not allow_untrack and gate.path_forbidden(norm))):
            return None, deferred("forbidden-path", 2, badPath=norm)
        if norm not in paths:
            paths.append(norm)
    if not paths:
        return None, deferred("no-owned-paths", 2)
    return paths, None


def assess_lock(repo: Path, directory: Path, days: float) -> dict:
    """Read-only mirror of clear_stale_lock's conditions; never moves anything."""
    lock = directory / "index.lock"
    if not lock.exists():
        return {"action": "absent", "reason": "no-lock"}
    stat = lock.stat()
    info = {"lockSizeBytes": stat.st_size,
            "lockAgeSeconds": int(time.time() - stat.st_mtime)}
    marker = False
    if stat.st_size != 0:
        try:
            with lock.open("rb") as handle:
                head = handle.read(64)
        except OSError:
            return {"action": "preserved", "reason": "lock-unreadable", **info}
        if not head.startswith(gate.LOCK_MARKER_PREFIX):
            return {"action": "preserved", "reason": "lock-nonempty", **info}
        marker = True
    if not marker and info["lockAgeSeconds"] < days * 86400:
        return {"action": "preserved", "reason": "lock-fresh", **info}
    writers = gate.git_writers(repo)
    if writers is None:
        return {"action": "preserved", "reason": "writers-unobservable", **info}
    if writers:
        return {"action": "preserved", "reason": "git-writer-active",
                "writers": writers, **info}
    if marker:
        # 실제 회수는 게이트가 정착 창 뒤 수행; 여기선 index 안정만 한 번 확인.
        index_before = gate.index_sha256(directory)
        time.sleep(gate.MARKER_LOCK_SETTLE_SECONDS)
        try:
            again = lock.stat()
        except OSError:
            return {"action": "absent", "reason": "lock-vanished", **info}
        if again.st_size != stat.st_size or again.st_mtime != stat.st_mtime:
            return {"action": "preserved", "reason": "lock-changed", **info}
        if gate.index_sha256(directory) != index_before:
            return {"action": "preserved", "reason": "index-changed", **info}
        return {"action": "would-clear", "reason": "self-orphaned-marker-lock", **info}
    return {"action": "would-clear", "reason": "stale-lock", **info}


def journal_note(repo: Path, task_id: str, text: str, *, commit: str | None = None) -> str:
    tool = Path(__file__).with_name("work_journal.py")
    if not tool.is_file():
        return "unavailable"
    argv = [sys.executable, "-B", str(tool), "note", "--root", str(repo),
            "--task", task_id, "--kind", "info", "--text", text]
    if commit is not None:
        argv += ["--commit", commit]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "failed:exec"
    return "ok" if proc.returncode == 0 else f"failed:{proc.returncode}"


def task_id_safe(task_id: str) -> bool:
    """Trailer id must be a bounded token and never match a secret pattern."""
    return bool(TASK_ID_RE.fullmatch(task_id)) and not experience_secret(task_id)


def _clean_trailer(value: str) -> str:
    if not isinstance(value, str) or DIFF_LINE.search("\n".join(value.splitlines())):
        raise ValueError("invalid-experience-trailer")
    clean = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    if DIFF_LINE.search(clean):
        raise ValueError("invalid-experience-trailer")
    if experience_secret(value) or experience_secret(clean):
        raise ValueError("experience-trailer-secret")
    try:
        size = len(clean.encode("utf-8"))
    except UnicodeError:
        raise ValueError("invalid-experience-trailer") from None
    if not clean or size > EXPERIENCE_VALUE_BYTES:
        raise ValueError("invalid-experience-trailer")
    return clean


def _validate_trailer_value(key: str, clean: str) -> str:
    if key == "Report-Ref":
        if ("\\" in clean or ".." in clean or clean.startswith("/")
                or any(p in clean.lower() for p in (".env", ".secret", "auth.json", "var/", "__patch_drop__/"))
                or not _REPORT_REF_RE.fullmatch(clean)):
            raise ValueError("invalid-experience-trailer")
    return clean


def _canonical_experience_key(key: str) -> str | None:
    compact = re.sub(r"[-_]", "", key).casefold()
    for name in EXPERIENCE_TRAILERS:
        if re.sub(r"[-_]", "", name).casefold() == compact:
            return name
    return None


def _experience_json_text(raw: str) -> str:
    """Return bounded JSON text from an inline object or an explicit .json file."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("invalid-experience-json")
    text = raw.strip().lstrip("\ufeff")
    if text.startswith("{"):
        try:
            oversized = len(text.encode("utf-8")) > MAX_EXPERIENCE_JSON_BYTES
        except UnicodeError:
            raise ValueError("invalid-experience-json") from None
        if oversized:
            raise ValueError("invalid-experience-json")
        return text
    path = Path(text)
    parts = [part.casefold() for part in path.parts]
    protected = any(
        part.startswith(".env") or part in {"auth.json", "credentials", "credentials.json"}
        or "secret" in part or "token" in part or "credential" in part
        or "keystore" in part or "api-key" in part or "api_key" in part
        or "private-key" in part or "private_key" in part
        for part in parts
    )
    if protected or path.suffix.lower() != ".json":
        raise ValueError("invalid-experience-json")
    try:
        data = path.read_bytes() if path.is_file() else None
    except (OSError, ValueError):
        raise ValueError("invalid-experience-json") from None
    if data is None or not data or len(data) > MAX_EXPERIENCE_JSON_BYTES:
        raise ValueError("invalid-experience-json")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("invalid-experience-json") from None


def _experience_summary(trailers: dict[str, list[str]]) -> str:
    lines = []
    for key in EXPERIENCE_TRAILERS[1:]:
        lines.extend(f"{key}: {value}" for value in trailers.get(key, []))
    summary = "\n".join(lines)
    suffix = "...[truncated]"
    if len(summary) > MAX_EXPERIENCE_SUMMARY_CHARS:
        cut = summary[:MAX_EXPERIENCE_SUMMARY_CHARS - len(suffix) - 1]
        cut = cut.rsplit("\n", 1)[0] if "\n" in cut else cut
        summary = cut.rstrip() + "\n" + suffix
    return summary


def _experience_options(args) -> dict[str, list[str]]:
    supplied = {}
    if args.experience_json is not None:
        try:
            doc = json.loads(_experience_json_text(args.experience_json))
        except (ValueError, RecursionError):
            raise ValueError("invalid-experience-json") from None
        if not isinstance(doc, dict):
            raise ValueError("invalid-experience-json")
        for key, value in doc.items():
            canonical = _canonical_experience_key(key) if isinstance(key, str) else None
            if canonical in (None, TASK_ID_LABEL) or canonical in supplied:
                raise ValueError("invalid-experience-json")
            values = value if isinstance(value, list) and canonical in REPEATED_TRAILERS else [value]
            supplied[canonical] = [_validate_trailer_value(canonical, _clean_trailer(item)) for item in values]

    trailers = {TASK_ID_LABEL: [args.task_id]} if args.task_id else {}
    for key in EXPERIENCE_TRAILERS[1:]:
        cli = getattr(args, key.lower().replace("-", "_"))
        values = supplied.get(key, [])
        if cli is not None:
            if key in REPEATED_TRAILERS:
                values += [_validate_trailer_value(key, _clean_trailer(item)) for item in cli]
            else:
                values = [_validate_trailer_value(key, _clean_trailer(cli))]
        if len(values) > MAX_TRAILER_VALUES:
            raise ValueError("too-many-experience-trailers")
        if values:
            trailers[key] = list(dict.fromkeys(values))
    return trailers


def _message_with_experience(repo: Path, message: Path, trailers: dict[str, list[str]]) -> str | None:
    body = gate.commit_message_text(message)
    if body is None:
        raise OSError("message-unreadable")
    if DIFF_LINE.search(body):
        raise ValueError("invalid-experience-trailer")
    # Parse only input trailers. Local trailer commands are never applied.
    parsed = gate.git(repo, ["-c", "trailer.separators=:", "interpret-trailers",
                            "--parse", "--no-divider"], data=body.encode("utf-8"))
    if parsed.returncode:
        raise ValueError("experience-trailer-parse-failed")
    parsed_text = parsed.stdout.decode("utf-8", "replace")
    if experience_secret(parsed_text):
        raise ValueError("experience-trailer-secret")
    existing: set[tuple[str, str]] = set()
    has_trailer_block = False
    for trailer_line in parsed_text.splitlines():
        trailer_key, _sep, trailer_val = trailer_line.partition(":")
        if _sep and DIFF_LINE.search(trailer_val.lstrip()):
            raise ValueError("invalid-experience-trailer")
        key_name = trailer_key.strip().casefold()
        if _sep and key_name not in MESSAGE_LABEL_KEYS:
            has_trailer_block = True
        canonical = _canonical_experience_key(trailer_key.strip()) if _sep else None
        if canonical is not None:
            existing.add((canonical, " ".join(trailer_val.split())))
    if not trailers:
        return None
    lines = []
    for key, values in trailers.items():
        for value in values:
            identity = (key, value)
            if identity not in existing:
                lines.append(f"{key}: {value}")
                existing.add(identity)
    if not lines:
        return None
    separator = "\n" if has_trailer_block else "\n\n"
    return body.rstrip() + separator + "\n".join(lines) + "\n"


def _temporary_message(body: str) -> Path:
    fd, name = tempfile.mkstemp(prefix="awx-vibe-msg-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
    except OSError:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name)


def _tool_json(tool_name: str, argv: list[str], timeout: int):
    """Run a sibling read-only tool; return (json-dict|None, exit-code|None)."""
    tool = Path(__file__).with_name(tool_name)
    if not tool.is_file():
        return None, None
    env = dict(os.environ)
    env["PATH"] = str(Path(gate.git_exe()).parent) + os.pathsep + env.get("PATH", "")
    try:
        proc = subprocess.run([sys.executable, "-B", str(tool), *argv],
                              capture_output=True, timeout=timeout, check=False,
                              env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None, proc.returncode
    return (data if isinstance(data, dict) else None), proc.returncode


def doctor_summary(repo: Path, owned_paths: list[str]) -> dict:
    """Read-only git_doctor attach for deferred outcomes; soft-fails closed so a
    doctor failure never hides the original deferred reason."""
    argv = ["--root", str(repo), "--json"]
    for path in owned_paths:
        argv += ["--owned-path", path]
    data, code = _tool_json("git_doctor.py", argv, DOCTOR_TIMEOUT_SECONDS)
    if data is None:
        out = {"ok": False,
               "reason": "doctor-unavailable" if code is None
               else "doctor-output-unreadable"}
        if code is not None:
            out["exit"] = code
        return out
    issues = data.get("issues") if isinstance(data.get("issues"), list) else []
    return {"ok": True, "decision": data.get("decision"), "exit": code,
            "issueCount": len(issues),
            "issues": [{"code": str(item.get("code"))[:80],
                        "nextOwner": str(item.get("nextOwner"))[:40],
                        "detail": str(item.get("detail") or "")[:160]}
                       for item in issues[:8] if isinstance(item, dict)]}


def publish_review_summary(repo: Path) -> dict:
    """Opt-in read-only git_publish_review verdict attach; never pushes/fetches."""
    data, code = _tool_json("git_publish_review.py",
                            ["--root", str(repo), "--json"],
                            PUBLISH_REVIEW_TIMEOUT_SECONDS)
    if data is None:
        out = {"ok": False,
               "reason": "publish-review-unavailable" if code is None
               else "publish-review-output-unreadable"}
        if code is not None:
            out["exit"] = code
        return out
    reasons = data.get("reasons") if isinstance(data.get("reasons"), list) else []
    return {"ok": True, "verdict": data.get("verdict"), "exit": code,
            "reasons": [str(item)[:120] for item in reasons[:12]]}


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except PermissionError:
        return False


def build_plan(repo: Path, directory: Path, paths: list[str], args,
               lock_report: dict, trailers: dict[str, list[str]]) -> dict:
    mode = "strict" if args.strict_staging else "preserve-foreign-staged"
    message_file = Path(args.message_file)
    message_ok = gate.message_ok(message_file)
    deletions = (len(paths) if args.untrack_ignored
                 else sum(1 for p in paths if not _safe_exists(repo / p)))
    staged = gate.inspect_index(repo, None)
    staged_paths = staged.get("stagedPaths", [])
    plan: dict = {
        "mode": mode,
        "untrackIgnored": args.untrack_ignored,
        "paths": paths,
        "lock": lock_report,
        "messageOk": message_ok,
        "candidatePathCount": len(paths),
        "candidateDeletionCount": deletions,
        "maxPaths": gate.MAX_COMMIT_PATHS,
        "maxDeletions": gate.MAX_COMMIT_DELETIONS,
        "remainingPathCapacity": max(0, gate.MAX_COMMIT_PATHS - len(paths)),
        "stagedPaths": staged_paths,
        "foreignStagedPaths": sorted(set(staged_paths) - set(paths)),
        "missingBlobPaths": staged.get("missingBlobPaths", []),
        "blockedPaths": staged.get("blockedPaths", []),
        "secretTotal": staged.get("secretTotal", 0),
        "worktreeCounts": staged.get("worktreeCounts", {}),
        "intendedRemote": staged.get("intendedRemote"),
        "forbiddenRemote": staged.get("forbiddenRemote"),
        "originMismatch": staged.get("originMismatch"),
        "steps": [],
    }
    plan["steps"].append({"step": "lock", "action": lock_report["action"],
                          "reason": lock_report["reason"]})
    if args.untrack_ignored:
        plan["steps"].append({"step": "untrack",
                              "via": "isolated-candidate-index",
                              "detail": "index-only untrack; worktree files kept",
                              "eligibilityChecked": False})
    elif mode == "strict":
        plan["steps"].append({"step": "add", "argv": ["git", "add", "--", *paths]})
    else:
        plan["steps"].append({"step": "add", "via": "isolated-candidate-index"})
    plan["steps"].append({"step": "scan",
                          "via": "git_staged_guard.py on the candidate index"
                          if mode != "strict" else "inspect_index on shared index"})
    argv = ["conditional_local_git.py", "commit", "--repo", str(args.repo),
            "--message-file", args.message_file,
            "--preserve-foreign-staged" if mode != "strict" else "--strict-staging"]
    if args.untrack_ignored:
        argv.append("--untrack-ignored")
    for path in paths:
        argv += ["--path", path]
    if args.task_id:
        plan["taskTrailer"] = f"{TASK_ID_LABEL}: {args.task_id}"
    if trailers:
        plan["experienceTrailers"] = trailers
        plan["steps"].append({"step": "message-trailer", "trailers": trailers})
    plan["steps"].append({"step": "commit", "argv": argv})

    if staged.get("forbiddenRemote"):
        plan["deferredReason"] = "forbidden-remote"
    elif staged.get("originMismatch"):
        plan["deferredReason"] = "origin-mismatch"
    elif lock_report["action"] not in ("absent", "would-clear"):
        plan["deferredReason"] = "index-lock"
    elif not message_ok:
        plan["deferredReason"] = "message-missing-reason-verify-constraint"
    elif len(paths) > gate.MAX_COMMIT_PATHS:
        plan["deferredReason"] = "blast-radius-paths"
    elif deletions > gate.MAX_COMMIT_DELETIONS:
        plan["deferredReason"] = "blast-radius-deletions"
    elif mode == "strict" and plan["foreignStagedPaths"]:
        # After `git add <paths>` the staged set still holds foreign entries,
        # so the exact-match contract cannot pass.
        plan["deferredReason"] = "foreign-or-mismatched-staging"
    elif mode == "strict" and not staged.get("ok") \
            and staged.get("reason") != "index-lock":
        plan["deferredReason"] = staged.get("reason", "scan-failed")
    else:
        plan["deferredReason"] = None
    return plan


def orchestrate(args) -> dict:
    repo = Path(args.repo).resolve()
    if not gate.repo_allowed(repo):
        return deferred("repo-not-allowed", 3)
    if gate.user_commit_window_open(repo) is not None:
        return deferred("user-commit-window-open", 4)
    if gate.git(repo, ["version"]).returncode != 0:
        return deferred("git-not-found", 3)
    directory = gate.git_dir(repo)
    if directory is None or not (directory / "HEAD").exists():
        return deferred("not-a-git-repo", 3)
    remote = gate.remote_status(repo)
    if remote["forbiddenRemote"]:
        return deferred("forbidden-remote", 2, remote=remote)
    if remote["originMismatch"]:
        return deferred("origin-mismatch", 2, remote=remote)
    paths, failure = normalize_paths(args.path, allow_untrack=args.untrack_ignored)
    if failure is not None:
        return failure
    if args.task_id is not None and not task_id_safe(args.task_id):
        return deferred("invalid-task-id", 2)

    message_file = Path(args.message_file)
    try:
        trailers = _experience_options(args)
        body = _message_with_experience(repo, message_file, trailers)
    except (OSError, UnicodeError):
        return deferred("message-unreadable", 2)
    except ValueError as exc:
        return deferred(str(exc), 2)

    backup_dir = (Path(args.backup_dir) if args.backup_dir
                  else repo / "data" / "agent-handoff" / "stale-index-lock")
    if args.dry_run:
        lock_report = assess_lock(repo, directory, args.stale_lock_days)
    elif (directory / "index.lock").exists():
        lock_report = gate.clear_stale_lock(repo, args.stale_lock_days, backup_dir)
    else:
        lock_report = {"action": "absent", "reason": "no-lock"}

    if args.dry_run:
        plan = build_plan(repo, directory, paths, args, lock_report, trailers)
        return {"outcome": "plan", "dryRun": True, "committed": None,
                "deferred": plan["deferredReason"], "plan": plan, "exit": 0}
    if lock_report["action"] == "preserved":
        return deferred("index-lock", 4, lock=lock_report)

    trailer_message: Path | None = None
    if body is not None:
        try:
            trailer_message = _temporary_message(body)
        except OSError:
            return deferred("message-unreadable", 2)
        message_file = trailer_message
    try:
        if args.strict_staging:
            add = gate.git(repo, ["add", "--", *paths])
            if add.returncode != 0:
                return deferred("add-failed", 2, lock=lock_report)
            scan = gate.inspect_index(repo, paths)
            if not scan["ok"]:
                return deferred(scan["reason"], scan["exit"], scan=scan,
                                lock=lock_report)
            result = gate.do_commit(repo, message_file, paths)
        elif args.untrack_ignored:
            result = gate.commit_selected(repo, message_file, paths,
                                          allow_noop=True, untrack_ignored=True)
        else:
            result = gate.commit_selected(repo, message_file, paths, allow_noop=True)
    finally:
        if trailer_message is not None:
            trailer_message.unlink(missing_ok=True)

    payload = {key: value for key, value in result.items() if key != "exit"}
    if result["ok"]:
        return {"outcome": "committed" if result.get("commit") else "noop",
                "committed": result.get("commit"),
                "deferred": None, "exit": 0, "lock": lock_report,
                "taskId": args.task_id,
                "mode": "strict" if args.strict_staging
                else "preserve-foreign-staged", "_experienceTrailers": trailers, **payload}
    return {"outcome": "deferred", "committed": result.get("commit"),
            "deferred": result.get("reason", "commit-failed"),
            "reason": result.get("reason", "commit-failed"),
            "exit": result["exit"], "lock": lock_report, "detail": payload}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--path", action="append", required=True,
                        help="repo-relative path this session owns (repeatable)")
    parser.add_argument("--message-file", required=True,
                        help="commit message file carrying Reason/Verify/Constraint labels")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the add/scan/commit plan without mutating")
    parser.add_argument("--preserve-foreign-staged", action="store_true",
                        help="default mode, may be stated explicitly: keep other "
                             "sessions' staged entries byte-identical")
    parser.add_argument("--strict-staging", action="store_true",
                        help="exact-match staged set instead of preserving foreign staging")
    parser.add_argument("--untrack-ignored", action="store_true",
                        help="untrack the selected ignored files, keeping them "
                             "on disk. Each counts as a deletion. Incompatible "
                             "with --strict-staging.")
    parser.add_argument("--stale-lock-days", type=float,
                        default=DEFAULT_STALE_LOCK_DAYS,
                        help="min age for a 0-byte writerless index.lock to be archived")
    parser.add_argument("--backup-dir", default=None,
                        help="where a cleared stale lock is moved (never deleted)")
    parser.add_argument("--task-id", default=None,
                        help="work_journal taskId; records one AUTO: journal "
                             "line and appends a Task-Id trailer to the commit "
                             "message (git log --grep=<taskId>)")
    for key in EXPERIENCE_TRAILERS[1:]:
        parser.add_argument("--" + key.lower(),
                            action="append" if key in REPEATED_TRAILERS else "store",
                            help=f"{key} trailer (max {EXPERIENCE_VALUE_BYTES} UTF-8 bytes)")
    parser.add_argument("--experience-json", metavar="JSON_OR_FILE",
                        help="inline JSON object or .json file with experience trailer "
                             "fields; repeatable fields accept arrays and are combined "
                             "with CLI values")
    parser.add_argument("--attach-publish-review", action="store_true",
                        help="on a deferred outcome also attach a read-only "
                             "git_publish_review verdict summary (never pushes)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.preserve_foreign_staged and args.strict_staging:
        return emit({"outcome": "deferred", "committed": None,
                     "deferred": "conflicting-staging-flags",
                     "reason": "conflicting-staging-flags"}, 2)
    if args.untrack_ignored and args.strict_staging:
        return emit({"outcome": "deferred", "committed": None,
                     "deferred": "untrack-ignored-conflicts-strict-staging",
                     "reason": "untrack-ignored-conflicts-strict-staging"}, 2)
    result = orchestrate(args)
    experience_trailers = result.pop("_experienceTrailers", {})
    code = result.pop("exit", 2)
    # Read-only diagnosis attach: deferred outcomes carry a bounded git_doctor
    # summary (soft-fail keeps the original reason). Dry-run never invokes it.
    if not args.dry_run and result.get("outcome") == "deferred":
        result["doctor"] = doctor_summary(Path(args.repo).resolve(),
                                          args.path or [])
        if args.attach_publish_review:
            result["publishReview"] = publish_review_summary(
                Path(args.repo).resolve())
    if args.task_id and task_id_safe(args.task_id) and not args.dry_run:
        if result["outcome"] in ("committed", "deferred"):
            sha = result.get("committed")
            if result["outcome"] == "committed":
                text = f"AUTO:committed={sha}"
            else:
                text = (f"AUTO:deferred={result['deferred']} committed={sha}"
                        if sha else f"AUTO:deferred={result['deferred']}")
            if sha:
                result["journalNote"] = journal_note(
                    Path(args.repo).resolve(), args.task_id, text, commit=sha)
            else:
                result["journalNote"] = journal_note(Path(args.repo).resolve(),
                                                     args.task_id, text)
            if result["outcome"] == "committed":
                summary = _experience_summary(experience_trailers)
                if summary:
                    result["journalNoteExperience"] = journal_note(
                        Path(args.repo).resolve(), args.task_id,
                        f"AUTO:experience committed={result['committed']}\n{summary}",
                        commit=result["committed"])
        lock = result.get("lock") or {}
        if lock.get("reason") == "self-orphaned-marker-lock-archived":
            name = Path(lock.get("backup", "")).name
            result["journalNoteLock"] = journal_note(
                Path(args.repo).resolve(), args.task_id,
                f"AUTO:self-orphaned-lock-cleared={name}")
    return emit(result, code)


if __name__ == "__main__":
    sys.exit(main())
