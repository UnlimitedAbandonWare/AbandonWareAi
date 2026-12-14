#!/usr/bin/env python3
"""Conditional local Git gate for the demo-1 canonical root.

The policy body is `.grok/rules/demo1-conditional-local-git.md`.
This tool classifies git commands and scans staged blobs before a local commit.
It does not push, rewrite history, unstage foreign paths, or delete `.git`.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from awx_paths import resolve as _awx_resolve

CANONICAL = _awx_resolve("repo.root")
POLICY_REL = Path(".grok/rules/demo1-conditional-local-git.md")
MAX_BLOB = 2 * 1024 * 1024
MAX_COMMIT_PATHS = 40
MAX_COMMIT_DELETIONS = 15
INTENDED_REMOTE = "AbandonWareAi"
INTENDED_REMOTE_URL = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
ALLOWED_REMOTE_NAME = "origin"
SCHEMA = "awx.conditional-local-git.v1"
LOCK_MARKER_PREFIX = b"conditional-local-git:"
LOCK_MARKER_VERSION = b"v2:"
MARKER_LOCK_SETTLE_SECONDS = 1.0  # marker lock 회수 전 관찰 정착 창(진행 중 publish 노출용)
DEFAULT_LOCK_WAIT_MS = 3000  # commit_selected index.lock 한시 대기 상한(ms); 0=즉시 실패
LOCK_WAIT_POLL_SECONDS = 0.25  # index.lock 해제 재확인 폴링 간격
DEFAULT_STALE_LOCK_DAYS = 0.25  # 6h: lock 서브커맨드와 오케스트레이터가 공유하는 TTL SSOT

READ_ONLY = {"status", "diff", "rev-parse", "ls-files", "show", "log", "version", "help"}
FORBIDDEN_CMDS = {
    "push", "pull", "fetch", "merge", "rebase", "cherry-pick", "revert",
    "clean", "stash", "init", "clone", "remote", "reset", "switch",
    "filter-branch", "filter-repo", "gc", "prune", "repack",
}
SECRET_PATTERNS = (
    ("private-key", re.compile(br"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(br"\bAKIA[0-9A-Z]{16}\b")),
    ("github-pat", re.compile(br"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("slack-token", re.compile(br"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("openai-sk", re.compile(br"\bsk-(?!local\b)[A-Za-z0-9]{20,}\b")),
)
LABELS = (
    ("이유:", "Reason:"),
    ("검증:", "Verify:"),
    ("제약:", "Constraint:"),
)


def emit(payload: dict, code: int) -> int:
    payload.setdefault("schemaVersion", SCHEMA)
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True))
    return code


GIT_FALLBACKS = (
    str(_awx_resolve("git.exe")),
    r"C:\Program Files\Git\cmd\git.exe",
    r"C:\Program Files (x86)\Git\cmd\git.exe",
)
_GIT_EXE: str | None = None


def git_exe() -> str:
    """Resolve git without asking: PATH first, then known install locations."""
    global _GIT_EXE
    if _GIT_EXE:
        return _GIT_EXE
    import shutil

    found = shutil.which("git")
    if not found:
        for candidate in GIT_FALLBACKS:
            if Path(candidate).is_file():
                found = candidate
                break
    _GIT_EXE = found or "git"
    return _GIT_EXE


# [WHY 2026-10-25] data는 `commit -F -` stdin 본문 전달용 옵션. 미지정 시 동작 동일.
def git(repo: Path, args: list[str], data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [git_exe(), "--no-optional-locks", "-C", str(repo), *args],
            input=data,
            capture_output=True,
            check=False,
        )
    except OSError:
        return subprocess.CompletedProcess(args, 127, b"", b"git-not-found")


def text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").strip()


def user_commit_window_open(repo: Path) -> dict | None:
    """var/git-commit-window.flag doc while the user commit window is open."""
    try:
        doc = json.loads((repo / "var" / "git-commit-window.flag")
                         .read_text(encoding="utf-8"))
        opened = datetime.fromisoformat(
            str(doc.get("openedAt", "")).replace("Z", "+00:00"))
        ttl = float(doc.get("ttlMinutes", 10))
    except (OSError, ValueError, TypeError):
        return None
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > opened + timedelta(minutes=ttl):
        return None
    return doc


def policy_path() -> Path:
    return Path(__file__).resolve().parents[1] / POLICY_REL


def repo_allowed(repo: Path) -> bool:
    if repo.resolve() == CANONICAL.resolve():
        return True
    proc = git(repo, ["config", "--local", "--get", "demo1.gittest"])
    return proc.returncode == 0 and text(proc.stdout) == "fixture"


def git_dir(repo: Path) -> Path | None:
    proc = git(repo, ["rev-parse", "--absolute-git-dir"])
    if proc.returncode != 0:
        proc = git(repo, ["rev-parse", "--git-dir"])
        if proc.returncode != 0:
            return None
        path = Path(text(proc.stdout))
        return path if path.is_absolute() else (repo / path)
    return Path(text(proc.stdout))


def normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return []
    if Path(argv[0]).name.lower() in {"git", "git.exe"}:
        argv = argv[1:]
    out: list[str] = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item in {"-C", "-c"} and index + 1 < len(argv):
            index += 2
            continue
        if item.startswith(("--git-dir", "--work-tree")) or (item.startswith("-C") and item != "-c"):
            index += 1
            continue
        out.append(item)
        index += 1
    return out


def classify(argv: list[str]) -> dict:
    args = normalize_argv(argv)
    if not args:
        return {"verdict": "forbid", "reason": "empty-command"}
    command = args[0]
    if command.startswith("-") or command in {"config", "credential"}:
        return {"verdict": "forbid", "reason": "forbidden-git-config"}
    if command in FORBIDDEN_CMDS:
        return {"verdict": "forbid", "reason": f"forbidden-{command}"}
    if command in {"checkout", "restore"}:
        return {"verdict": "forbid", "reason": "forbidden-worktree-restore"}
    if command in READ_ONLY:
        return {"verdict": "allow-local", "reason": "read-only"}
    if command == "add":
        return classify_add(args[1:])
    if command == "commit":
        return classify_commit(args[1:])
    return {"verdict": "forbid", "reason": "unlisted-command"}


def classify_add(args: list[str]) -> dict:
    flags: list[str] = []
    paths: list[str] = []
    after_dash = False
    for item in args:
        if item == "--":
            after_dash = True
            continue
        if not after_dash and item.startswith("-"):
            flags.append(item)
        else:
            paths.append(item)
    if flags or not paths or any(item in {".", "./"} for item in paths):
        return {"verdict": "forbid", "reason": "forbidden-broad-add"}
    if any(path_forbidden(item) for item in paths):
        return {"verdict": "forbid", "reason": "forbidden-path"}
    return {"verdict": "needs-scan", "reason": "selective-add"}


def classify_commit(args: list[str]) -> dict:
    blocked = {"-a", "--all", "--amend", "--no-verify", "-n"}
    if any(item in blocked for item in args):
        return {"verdict": "forbid", "reason": "forbidden-commit-bypass"}
    return {"verdict": "needs-scan", "reason": "local-commit"}


def path_forbidden(path: str) -> bool:
    normal = path.replace("\\", "/")
    if normal.startswith("../") or normal == ".." or Path(normal).is_absolute():
        return True
    lowered = normal.lower()
    while lowered.startswith("./"):
        lowered = lowered[2:]
    name = Path(lowered).name
    if lowered.startswith(".secrets/") or "/.secrets/" in f"/{lowered}":
        return True
    if name.startswith(".env") or name.startswith("apikey"):
        return True
    if name.endswith((".pem", ".key", ".pfx", ".p12", ".jks")):
        return True
    if "lmsdb" in name or lowered.startswith(".git/") or "/.git/" in f"/{lowered}":
        return True
    parts = lowered.split("/")
    if "__pycache__" in parts:
        return True
    if name.endswith(".pyc") or (name.endswith(".class") and "build" in parts):
        return True
    return False


def identity_present(repo: Path) -> bool:
    name = git(repo, ["config", "--get", "user.name"])
    email = git(repo, ["config", "--get", "user.email"])
    return (
        name.returncode == 0
        and bool(text(name.stdout))
        and email.returncode == 0
        and "@" in text(email.stdout)
    )


def staged_changes(repo: Path) -> tuple[list[dict], str | None]:
    head = git(repo, ["rev-parse", "--verify", "HEAD"])
    if head.returncode != 0:
        proc = git(repo, ["status", "--porcelain=v1", "-z", "--untracked-files=no"])
        if proc.returncode != 0:
            return [], "status-failed"
        return porcelain_records(repo, proc.stdout), None
    proc = git(repo, ["diff", "--cached", "--name-status", "-z"])
    if proc.returncode != 0:
        return [], "diff-cached-failed"
    return name_status_records(repo, proc.stdout), None


def porcelain_records(repo: Path, payload: bytes) -> list[dict]:
    parts = [item for item in payload.split(b"\0") if item]
    records: list[dict] = []
    index = 0
    while index < len(parts):
        rec = parts[index]
        index += 1
        if len(rec) < 4:
            continue
        status = rec[:2].decode("ascii", "replace")
        path = rec[3:].decode("utf-8", "surrogateescape")
        if status[0] in {"R", "C"} and index < len(parts):
            path = parts[index].decode("utf-8", "surrogateescape")
            index += 1
        if status[0] in {" ", "?"}:
            continue
        records.append(entry(repo, status[0], path))
    return records


def name_status_records(repo: Path, payload: bytes) -> list[dict]:
    parts = [item for item in payload.split(b"\0") if item]
    records: list[dict] = []
    index = 0
    while index < len(parts):
        status = parts[index].decode("utf-8", "surrogateescape")
        index += 1
        if index >= len(parts):
            break
        path = parts[index].decode("utf-8", "surrogateescape")
        index += 1
        code = status[:1]
        if code in {"R", "C"} and index < len(parts):
            path = parts[index].decode("utf-8", "surrogateescape")
            index += 1
        records.append(entry(repo, code, path))
    return records


def entry(repo: Path, code: str, path: str) -> dict:
    row = {
        "code": code,
        "path": path.replace("\\", "/"),
        "mode": "",
        "sha": "",
        "forbidden": path_forbidden(path),
    }
    if code == "D":
        return row
    listed = git(repo, ["ls-files", "--stage", "-z", "--", path])
    if listed.returncode != 0 or not listed.stdout:
        row["sha"] = "missing"
        return row
    stages = [item for item in listed.stdout.split(b"\0") if item]
    if len(stages) != 1:
        row["code"] = "U"
        return row
    meta, _found = stages[0].split(b"\t", 1)
    mode, sha, stage = meta.decode("ascii", "replace").split()
    if stage != "0":
        row["code"] = "U"
    row["mode"] = mode
    row["sha"] = sha
    return row


def snapshot(records: list[dict]) -> str:
    body = "\n".join(
        f"{row['code']} {row['mode']} {row['sha']} {row['path']}" for row in records
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def scan_records(repo: Path, records: list[dict]) -> dict:
    counts = {name: 0 for name, _pattern in SECRET_PATTERNS}
    blocked: list[str] = []
    oversized: list[str] = []
    missing: list[str] = []
    allow_entries = None
    for row in records:
        if row["forbidden"] or row["code"] == "U":
            blocked.append(row["path"])
        if row["mode"].startswith("120") or row["mode"].startswith("160"):
            blocked.append(row["path"])
        if row["code"] == "D":
            continue
        if not row["sha"] or row["sha"] == "missing":
            missing.append(row["path"])
            continue
        blob = git(repo, ["cat-file", "blob", row["sha"]])
        if blob.returncode != 0:
            missing.append(row["path"])
            continue
        if len(blob.stdout) > MAX_BLOB:
            oversized.append(row["path"])
            continue
        hits = [(name, len(pattern.findall(blob.stdout))) for name, pattern in SECRET_PATTERNS]
        matched_names = [name for name, cnt in hits if cnt > 0]
        if matched_names and not row["forbidden"]:
            if allow_entries is None:
                try:
                    import git_guard_fast as guard_fast
                    allow_entries = guard_fast.load_allow(repo)
                except ImportError:
                    allow_entries = []
            else:
                import git_guard_fast as guard_fast
            rule_key = ",".join(matched_names)
            if allow_entries and guard_fast.is_allowed(
                    {"path": row["path"], "rule": rule_key, "oid": row["sha"]}, allow_entries):
                continue
        for name, cnt in hits:
            counts[name] += cnt
    return {
        "secretCounts": counts,
        "secretTotal": sum(counts.values()),
        "blockedPaths": sorted(set(blocked)),
        "missingBlobPaths": sorted(set(missing)),
        "oversizedPaths": oversized,
    }


def worktree_counts(repo: Path) -> dict:
    """Whole-worktree dirty counts; informational only, never a hard gate."""
    counts = {"total": 0, "staged": 0, "unstaged": 0, "untracked": 0,
              "deleted": 0, "conflicted": 0}
    proc = git(repo, ["status", "--porcelain=v1", "-z"])
    if proc.returncode != 0:
        return {"error": "status-failed"}
    parts = [item for item in proc.stdout.split(b"\0") if item]
    index = 0
    while index < len(parts):
        rec = parts[index]
        index += 1
        if len(rec) < 4:
            continue
        status = rec[:2].decode("ascii", "replace")
        if status[0] in {"R", "C"} and index < len(parts):
            index += 1
        counts["total"] += 1
        if status == "??":
            counts["untracked"] += 1
            continue
        if "U" in status or status in {"AA", "DD"}:
            counts["conflicted"] += 1
        if status[0] != " ":
            counts["staged"] += 1
        if status[1] != " ":
            counts["unstaged"] += 1
        if "D" in status:
            counts["deleted"] += 1
    return counts


def remote_status(repo: Path) -> dict:
    """Remote observation feeding the commit gate; emits flags only, never URLs.

    Sole-remote allowlist: the only permitted remote is `origin` pointing at
    the intended upstream URL. Any other remote (any name, fetch or push)
    sets `forbiddenRemote`; an `origin` whose fetch or push URL differs from
    the sole intended remote sets `originMismatch`. Observation only —
    never mutates config.
    """
    proc = git(repo, ["remote"])
    names = ([line.strip() for line in text(proc.stdout).splitlines() if line.strip()]
             if proc.returncode == 0 else [])
    origin_urls: list[str] = []
    if ALLOWED_REMOTE_NAME in names:
        for extra in ([], ["--push"]):
            got = git(repo, ["remote", "get-url", *extra, ALLOWED_REMOTE_NAME])
            if got.returncode != 0:
                continue
            url = text(got.stdout).rstrip("/").lower()
            if url.endswith(".git"):
                url = url[:-4]
            origin_urls.append(url)
    return {
        "intendedRemote": INTENDED_REMOTE,
        "forbiddenRemote": any(name != ALLOWED_REMOTE_NAME for name in names),
        "originMismatch": bool(origin_urls) and any(
            url != INTENDED_REMOTE_URL.lower() for url in origin_urls),
    }


def inspect_index(repo: Path, expected: list[str] | None) -> dict:
    if not repo_allowed(repo):
        return {"ok": False, "exit": 3, "reason": "repo-not-allowed"}
    if git(repo, ["version"]).returncode != 0:
        return {"ok": False, "exit": 3, "reason": "git-not-found"}
    directory = git_dir(repo)
    if directory is None or not (directory / "HEAD").exists():
        return {"ok": False, "exit": 3, "reason": "not-a-git-repo"}
    lock = (directory / "index.lock").exists()
    if not identity_present(repo):
        return {"ok": False, "exit": 3, "reason": "missing-git-identity", "indexLock": lock}
    records, error = staged_changes(repo)
    if error:
        return {"ok": False, "exit": 3, "reason": error, "indexLock": lock}
    scanned = scan_records(repo, records)
    paths = [row["path"] for row in records]
    deletions = sum(1 for row in records if row["code"] == "D")
    wanted = None if expected is None else sorted(item.replace("\\", "/") for item in expected)
    foreign: list[str] = []
    if wanted is not None and sorted(paths) != wanted:
        foreign = sorted(set(paths) - set(wanted))
    remote = remote_status(repo)
    reason = "ok"
    code = 0
    if remote["forbiddenRemote"]:
        reason, code = "forbidden-remote", 2
    elif remote["originMismatch"]:
        reason, code = "origin-mismatch", 2
    elif lock:
        reason, code = "index-lock", 4
    elif scanned["missingBlobPaths"]:
        reason, code = "missing-blob", 3
    elif scanned["blockedPaths"] or scanned["oversizedPaths"]:
        reason, code = "blocked-path", 3
    elif scanned["secretTotal"]:
        reason, code = "secret-found", 2
    elif len(paths) > MAX_COMMIT_PATHS:
        reason, code = "blast-radius-paths", 2
    elif deletions > MAX_COMMIT_DELETIONS:
        reason, code = "blast-radius-deletions", 2
    elif wanted is not None and sorted(paths) != wanted:
        reason, code = "foreign-or-mismatched-staging", 2
    return {
        "ok": code == 0,
        "exit": code,
        "reason": reason,
        "indexLock": lock,
        "stagedPaths": paths,
        "foreignPaths": foreign,
        "candidatePathCount": len(paths),
        "candidateDeletionCount": deletions,
        "worktreeCounts": worktree_counts(repo),
        **remote,
        "snapshot": snapshot(records),
        "identityPresent": True,
        **scanned,
    }


def commit_message_text(path: Path) -> str | None:
    """커밋 메시지 원문; 파일이 없으면 None.

    [WHY 2026-10-25] utf-8-sig 디코드로 선행 UTF-8 BOM(U+FEFF) 1개를 제거한다.
    PowerShell `Set-Content -Encoding utf8` 메시지 파일의 BOM이 커밋 subject에
    남던 결함(18012e1b)을 막기 위함. BOM 없는 파일은 utf-8과 바이트 동일하다.
    """
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8-sig")


def message_ok(path: Path) -> bool:
    body = commit_message_text(path)
    return body is not None and all(
        any(label in body for label in group) for group in LABELS)


def message_hint(path: Path) -> str:
    """커밋 메시지 거절 힌트: 필요한 섹션 헤더와 실제로 빠진 헤더.

    [WHY 2026-10-25] message-missing-reason-verify-constraint 거절 JSON에 원인이
    없어 에이전트가 무엇을 고칠지 재시도로 알아내야 했다(wave4-clg-message-hint).
    LABELS 각 그룹에서 어느 라벨도 본문에 없으면 그 canonical 이름을 missing에
    싣는다. 파일 자체가 없으면 세 그룹 전부 missing이다.
    """
    body = commit_message_text(path)
    groups = [f"{english}|{korean}" for korean, english in LABELS]
    missing = [english for korean, english in LABELS
               if body is None or not any(label in body
                                          for label in (korean, english))]
    return ("required sections: " + ", ".join(groups)
            + "; missing: " + ", ".join(missing))


def do_commit(repo: Path, message_file: Path, paths: list[str]) -> dict:
    flag = user_commit_window_open(repo)
    if flag is not None:
        return {"ok": False, "exit": 4, "reason": "user-commit-window-open",
                "flag": {k: flag.get(k) for k in ("openedAt", "ttlMinutes", "by")}}
    first = inspect_index(repo, paths)
    if not first["ok"]:
        return first
    if not message_ok(message_file):
        # [WHY 2026-10-25] hint로 필요/누락 헤더를 알려 재시도 시행착오를 줄인다.
        return {"ok": False, "exit": 2, "reason": "message-missing-reason-verify-constraint",
                "hint": message_hint(message_file)}
    again = inspect_index(repo, paths)
    if again.get("snapshot") != first.get("snapshot"):
        return {"ok": False, "exit": 4, "reason": "index-changed-during-scan"}
    body = commit_message_text(message_file)
    if body is None:  # message_ok 통과 뒤 파일이 사라진 경우만
        return {"ok": False, "exit": 2, "reason": "message-missing-reason-verify-constraint",
                "hint": message_hint(message_file)}
    # [WHY 2026-10-25] BOM 제거본을 `-F -` stdin으로 넘겨 subject의 U+FEFF를 막는다.
    proc = git(repo, ["commit", "-F", "-"], data=body.encode("utf-8"))
    if proc.returncode != 0:
        return {"ok": False, "exit": 2, "reason": "commit-failed",
                "gitExit": proc.returncode,
                "errorDetail": git_stderr_tail(proc.stderr)}
    head = git(repo, ["rev-parse", "HEAD"])
    remaining = inspect_index(repo, [])
    if remaining.get("stagedPaths"):
        return {
            "ok": False,
            "exit": 4,
            "reason": "index-changed-after-commit",
            "commit": text(head.stdout),
        }
    return {
        "ok": True,
        "exit": 0,
        "reason": "committed",
        "commit": text(head.stdout),
        "snapshot": first["snapshot"],
        "candidatePathCount": first["candidatePathCount"],
        "candidateDeletionCount": first["candidateDeletionCount"],
        "worktreeCounts": first["worktreeCounts"],
        "intendedRemote": first["intendedRemote"],
        "originMismatch": first["originMismatch"],
    }



def redact_snippet(data: bytes, limit: int = 300) -> str:
    """짧은 진단 스니펫: 시크릿 패턴 치환 + 공백 압축 + 길이 상한."""
    for _name, pattern in SECRET_PATTERNS:
        data = pattern.sub(b"<redacted>", data)
    return " ".join(data.decode("utf-8", errors="replace").split())[:limit]


def index_sha256(directory: Path) -> str | None:
    index = directory / "index"
    return hashlib.sha256(index.read_bytes()).hexdigest() if index.exists() else None


def _index_lock_owner_start(pid: int):
    from agent_scope_lease import _process_start_ticks

    return _process_start_ticks(pid)


def _index_lock_host() -> str:
    return hashlib.sha256(socket.gethostname().casefold().encode()).hexdigest()


def _index_lock_marker(head, index_bytes, paths, task_id) -> bytes:
    evidence = {"generation": uuid.uuid4().hex, "host": _index_lock_host(),
                "pid": os.getpid(), "processStart": _index_lock_owner_start(os.getpid()),
                "createdAtUtc": datetime.now(timezone.utc).isoformat(), "head": head,
                "indexSha256": hashlib.sha256(index_bytes).hexdigest() if index_bytes is not None else None,
                "operation": "selected-commit", "taskId": task_id, "targets": sorted(paths)}
    return LOCK_MARKER_PREFIX + LOCK_MARKER_VERSION + json.dumps(evidence, sort_keys=True).encode()


def _release_index_marker(lock: Path, marker: bytes) -> None:
    if lock.exists() and lock.read_bytes() == marker:
        lock.unlink()


def git_stderr_tail(data: bytes, limit: int = 240) -> str:
    """git stderr 꼬리 redact 스니펫(진단 필드용). 미기록 외부 편집이 참조하는 이름."""
    return redact_snippet(data[-4096:] if data else b"", limit)


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except PermissionError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except PermissionError:
        return False


def _safe_inside_repo(repo: Path, target: Path) -> bool:
    try:
        return target.resolve().is_relative_to(repo)
    except PermissionError:
        repo_norm = os.path.normcase(os.path.normpath(str(repo)))
        target_norm = os.path.normcase(os.path.normpath(str(target)))
        return target_norm == repo_norm or target_norm.startswith(repo_norm + os.sep)


def commit_selected(repo: Path, message_file: Path, paths: list[str], *,
                    allow_noop: bool = False,
                    untrack_ignored: bool = False, task_id: str | None = None) -> dict:
    """Commit an isolated candidate and publish only owned entries to the shared index.

    untrack_ignored=True replaces the worktree `add` with an index-only removal:
    each declared path must be a regular HEAD-tracked entry, must match literal
    `git check-ignore --no-index`, and must sit in the shared index exactly as
    in HEAD (or already be absent); every declared path counts against the
    deletion cap and worktree bytes are never touched.
    """
    import tempfile

    def fail(reason: str, code: int = 4, **extra) -> dict:
        return {"ok": False, "exit": code, "reason": reason, **extra}

    # Never let ambient routing change which index/repository is protected.
    if any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                                      "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")):
        return fail("ambient-git-routing")
    repo = repo.resolve()
    if not repo_allowed(repo):
        return fail("repo-not-allowed", 3)
    if git(repo, ["version"]).returncode != 0:
        return fail("git-not-found", 3)
    flag = user_commit_window_open(repo)
    if flag is not None:
        return fail("user-commit-window-open", 4,
                    flag={k: flag.get(k) for k in ("openedAt", "ttlMinutes", "by")})
    directory = git_dir(repo)
    if directory is None or not identity_present(repo):
        return fail("missing-repository-or-identity", 3)
    remote = remote_status(repo)
    if remote["forbiddenRemote"]:
        return fail("forbidden-remote", 2)
    if remote["originMismatch"]:
        return fail("origin-mismatch", 2)
    if not message_ok(message_file):
        return fail("message-missing-reason-verify-constraint", 2,
                    hint=message_hint(message_file))
    message_text = commit_message_text(message_file)
    if message_text is None:  # message_ok 통과 뒤 파일이 사라진 경우만
        return fail("message-missing-reason-verify-constraint", 2,
                    hint=message_hint(message_file))
    wanted = set(paths)
    if len(wanted) != len(paths) or not wanted:
        return fail("invalid-selected-paths", 2)
    for name in wanted:
        p = Path(name)
        lowered = name.lower()
        in_git = lowered.startswith(".git/") or "/.git/" in f"/{lowered}"
        bad_path = (name.startswith("../") or name == ".." or Path(name).is_absolute() or in_git
                    if untrack_ignored else path_forbidden(name))
        if (bad_path or "\\" in name or ":" in name or p.as_posix() != name
                or any(x in ("", ".", "..") for x in name.split("/"))
                or _safe_is_dir(repo / p) or not _safe_inside_repo(repo, repo / p)):
            return fail("invalid-selected-path", 2)
    candidate_paths = sorted(wanted)
    candidate_deletions = (len(candidate_paths) if untrack_ignored
                           else sum(1 for name in candidate_paths
                                    if not _safe_exists(repo / name)))
    blast = {"candidatePathCount": len(candidate_paths),
             "candidateDeletionCount": candidate_deletions,
             "worktreeCounts": worktree_counts(repo)}
    if len(candidate_paths) > MAX_COMMIT_PATHS:
        return fail("blast-radius-paths", 2, **blast)
    if candidate_deletions > MAX_COMMIT_DELETIONS:
        return fail("blast-radius-deletions", 2, **blast)
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment["GIT_LITERAL_PATHSPECS"] = "1"

    def run(args, index=None, data=None):
        env = dict(environment)
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        # A private index omits foreign-only staged objects: automatic GC must never prune them.
        proc = subprocess.run([git_exe(), "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-C", str(repo), *args], input=data, env=env,
                              capture_output=True, timeout=120, check=False)
        if proc.returncode:
            detail = git_stderr_tail(proc.stderr)
            raise RuntimeError("selected-git-command-failed(exit="
                               + str(proc.returncode) + ")"
                               + (":" + detail if detail else ""))
        return proc.stdout

    def entries(index=None):
        rows = {}
        for row in run(["ls-files", "--stage", "-z"], index).split(b"\0"):
            if not row:
                continue
            meta, name = row.split(b"\t", 1)
            if meta.split()[2] != b"0":
                raise RuntimeError("unmerged-index")
            rows[name.decode("utf-8")] = row
        return rows

    shared = directory / "index"
    lock = directory / "index.lock"
    marker = b""
    acquired = False
    commit_attempted = False
    committed = None
    try:
        # [WHY 2026-11-01] gitopt-clg-lock-wait: 일시적 index.lock은
        # AWX_CLG_LOCK_WAIT_MS(기본 3000ms, 250ms 폴링) 한도 안에서 해제를 기다린다.
        # 0이면 종전 즉시 실패와 동일. 외국 lock은 절대 삭제하지 않고,
        # 사라진 뒤의 취득은 아래 xb-open + shared-index 재검증이 그대로 지킨다.
        try:
            wait_ms = max(0, int(os.environ.get("AWX_CLG_LOCK_WAIT_MS",
                                                str(DEFAULT_LOCK_WAIT_MS))))
        except ValueError:
            wait_ms = DEFAULT_LOCK_WAIT_MS
        deadline = time.monotonic() + wait_ms / 1000.0
        while lock.exists():
            if time.monotonic() >= deadline:
                return fail("index-lock")
            time.sleep(LOCK_WAIT_POLL_SECONDS)
        original = shared.read_bytes() if shared.exists() else None
        before = entries()
        head_result = git(repo, ["rev-parse", "--verify", "HEAD"])
        old_head = text(head_result.stdout) if head_result.returncode == 0 else None
        foreign = {p: row for p, row in before.items() if p not in wanted}
        with tempfile.TemporaryDirectory(prefix="awx-selected-commit-", dir=directory) as tmp:
            candidate = Path(tmp) / "candidate-index"
            publication = Path(tmp) / "publication-index"
            run(["read-tree", old_head] if old_head else ["read-tree", "--empty"], candidate)
            if untrack_ignored:
                head_entries = entries(candidate)
                non_regular = [name for name in sorted(wanted)
                               if (head_entries.get(name) or b"").split(b" ", 1)[0]
                               not in (b"100644", b"100755")]
                if non_regular:
                    return fail("untrack-not-tracked-regular", 2, paths=non_regular)
                # check-ignore rejects GIT_LITERAL_PATHSPECS; its stdin
                # operands are already matched as literal pathnames.
                check_env = {k: v for k, v in environment.items()
                             if k != "GIT_LITERAL_PATHSPECS"}
                check = subprocess.run(
                    [git_exe(), "-c", "gc.auto=0", "-c", "maintenance.auto=false",
                     "-C", str(repo), "check-ignore", "--no-index", "-z",
                     "--stdin"],
                    input=b"".join(name.encode("utf-8") + b"\0"
                                   for name in sorted(wanted)),
                    env=check_env, capture_output=True, timeout=120,
                    check=False)
                if check.returncode not in (0, 1):
                    raise RuntimeError("untrack-check-ignore-failed(exit="
                                       + str(check.returncode) + ")")
                ignored = {item.decode("utf-8")
                           for item in check.stdout.split(b"\0") if item}
                if ignored != wanted:
                    return fail("untrack-not-ignored", 2,
                                paths=sorted(wanted - ignored))
                conflicting = [name for name in sorted(wanted)
                               if name in before and before[name] != head_entries[name]]
                if conflicting:
                    return fail("untrack-conflicting-staging", 2, paths=conflicting)
                run(["update-index", "-z", "--index-info"], candidate,
                    b"".join(b"0 " + b"0" * 40 + b"\t" + name.encode("utf-8") + b"\0"
                             for name in sorted(wanted)))
            else:
                run(["add", "--", *sorted(wanted)], candidate)
            # Only the isolated candidate can identify a no-op with foreign staging present.
            if allow_noop:
                baseline = [old_head] if old_head else []
                changed = run(["diff", "--cached", "--name-only", "-z", *baseline], candidate)
                if not changed:
                    return {"ok": True, "exit": 0, "reason": "no-selected-changes", "commit": None}
            expected = Path(tmp) / "paths.json"
            expected.write_text(json.dumps(sorted(wanted)), encoding="utf-8")
            scan_env = dict(environment, GIT_INDEX_FILE=str(candidate))
            scanner = Path(__file__).with_name("git_staged_guard.py")
            scanned = subprocess.run([sys.executable, "-B", str(scanner), "--root", str(repo),
                                      "--expected-paths-file", str(expected)],
                                     env=scan_env, capture_output=True, timeout=120, check=False)
            try:
                scan_result = json.loads(scanned.stdout)
            except ValueError:
                scan_result = None
            if scanned.returncode or not (scan_result or {}).get("ok"):
                # 불투명 실패 방지: reason/findings(경로는 sha256 해시만) + redact된 stderr 꼬리만 싣는다.
                detail: dict = {}
                if scanned.returncode:
                    detail["scanExit"] = scanned.returncode
                if isinstance(scan_result, dict):
                    detail["scanReason"] = scan_result.get("reason") or "guard-findings"
                    detail["scanFindings"] = scan_result.get("findings", [])[:20]
                    if scan_result.get("changedCount") is not None:
                        detail["scanChangedCount"] = scan_result.get("changedCount")
                else:
                    detail["scanReason"] = "scanner-output-unreadable"
                hint = redact_snippet(scanned.stderr)
                if hint:
                    detail["scanStderr"] = hint
                return fail("selected-staged-scan-failed", 2, **detail)
            candidate_tree = text(run(["write-tree"], candidate))
            selected = entries(candidate)
            if original is None:
                run(["read-tree", "--empty"], publication)
            else:
                publication.write_bytes(original)
            # Keep every foreign entry (including partial staging and flags); update only selected entries.
            updates = b""
            for name in sorted(wanted):
                row = selected.get(name)
                updates += (row if row else b"0 " + b"0" * 40 + b"\t" + name.encode("utf-8")) + b"\0"
            run(["update-index", "-z", "--index-info"], publication, updates)
            if {p: row for p, row in entries(publication).items() if p not in wanted} != foreign:
                return fail("foreign-index-publication-drift")
            # Standard index lock: never remove a pre-existing lock or steal another writer.
            marker = _index_lock_marker(old_head, original, wanted, task_id)
            with lock.open("xb") as owned_lock:
                acquired = True
                owned_lock.write(marker)
                owned_lock.flush()
                os.fsync(owned_lock.fileno())
            if (shared.read_bytes() if shared.exists() else None) != original or entries() != before:
                return fail("shared-index-changed-before-commit")
            head_now = git(repo, ["rev-parse", "--verify", "HEAD"])
            if (text(head_now.stdout) if head_now.returncode == 0 else None) != old_head:
                return fail("head-changed-before-commit")
            # [WHY 2026-10-25] BOM 제거본을 `-F -` stdin으로 넘긴다(do_commit과 동일).
            commit_attempted = True
            run(["commit", "-F", "-"], candidate, message_text.encode("utf-8"))
            committed = text(run(["rev-parse", "HEAD"]))
            # Hooks remain enabled. A hook that unexpectedly changes the candidate is never hidden.
            if text(run(["rev-parse", "HEAD^{tree}"])) != candidate_tree:
                return fail("committed-tree-changed-by-hook", commit=committed)
            parents = text(run(["rev-list", "--parents", "-n", "1", "HEAD"])).split()[1:]
            if parents != ([] if old_head is None else [old_head]):
                return fail("head-parent-changed", commit=committed)
            if (shared.read_bytes() if shared.exists() else None) != original or lock.read_bytes() != marker:
                return fail("shared-index-changed-after-commit", commit=committed)
            with publication.open("rb+") as ready_index:
                os.fsync(ready_index.fileno())
            os.replace(publication, shared)
            _release_index_marker(lock, marker)
            acquired = False
            after = entries()
            if {p: row for p, row in after.items() if p not in wanted} != foreign:
                return fail("foreign-index-changed-after-commit", commit=committed)
            if any(after.get(p) != selected.get(p) for p in wanted):
                return fail("owned-index-publication-mismatch", commit=committed)
            return {"ok": True, "exit": 0, "reason": "committed-selected", "commit": committed,
                    "foreignStagingPreserved": True, "foreignEntryCount": len(foreign),
                    "selectedPathCount": len(wanted), "snapshot": scan_result["indexIdentity"],
                    "untrackIgnored": untrack_ignored,
                    "candidatePathCount": len(candidate_paths),
                    "candidateDeletionCount": candidate_deletions,
                    "worktreeCounts": worktree_counts(repo)}
    except FileExistsError:
        return fail("index-lock")
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        return fail("selected-commit-failed", commit=committed,
                    errorType=type(error).__name__,
                    errorDetail=redact_snippet(str(error).encode("utf-8", "replace")))
    finally:
        if acquired:
            try:
                # Keep evidence when HEAD may have advanced without index publication.
                if not commit_attempted or (_current_index_head(repo) == old_head and
                        index_sha256(directory) == (hashlib.sha256(original).hexdigest() if original is not None else None)):
                    _release_index_marker(lock, marker)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass


def _is_unsafe_reparse_or_link(path: Path) -> bool:
    import stat as stat_mod

    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return bool(stat_mod.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400)


def _arg_targets_other_repo(raw_arg: str, resolved_repo: Path) -> bool:
    cleaned = raw_arg.strip('"').strip("'").strip()
    if not cleaned:
        return False
    candidate = Path(cleaned)
    if not candidate.is_absolute():
        return False
    try:
        resolved = candidate.resolve()
    except OSError:
        return False
    return resolved != resolved_repo and resolved_repo not in resolved.parents


def _cmd_targets_other_repo(cmd: str, resolved_repo: Path) -> bool:
    import shlex

    try:
        tokens = shlex.split(cmd, posix=False)
    except ValueError:
        return False
    for idx, tok in enumerate(tokens):
        stripped = tok.strip('"').strip("'")
        clean = stripped.lower()
        if stripped == "-C" and idx + 1 < len(tokens):
            if _arg_targets_other_repo(tokens[idx + 1], resolved_repo):
                return True
        elif clean.startswith(("--git-dir=", "--work-tree=")):
            if _arg_targets_other_repo(stripped.split("=", 1)[1], resolved_repo):
                return True
        elif clean in ("--git-dir", "--work-tree") and idx + 1 < len(tokens):
            if _arg_targets_other_repo(tokens[idx + 1], resolved_repo):
                return True
    return False


def _cmd_is_non_writer(cmd: str) -> bool:
    import shlex

    if "fsmonitor--daemon" in cmd:
        return True
    try:
        tokens = [t.strip('"').strip("'") for t in shlex.split(cmd, posix=False)]
    except ValueError:
        return False
    norm = normalize_argv(tokens)
    if not norm:
        return False
    sub = norm[0].lower()
    return sub in (READ_ONLY | {
        "fsmonitor--daemon", "cat-file", "check-ignore", "for-each-ref",
        "branch", "config", "describe", "symbolic-ref", "ls-remote",
    })


def git_writer_pids(repo: Path) -> set[int] | None:
    """git.exe PIDs that may write this repo; None when process listing is unobservable."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='git.exe'\""
             " | Select-Object -Property ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.decode("utf-8", "replace").strip()
    if not raw:
        return set()
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    rows = data if isinstance(data, list) else ([data] if data else [])
    resolved_repo = repo.resolve()
    target = str(resolved_repo).lower()
    is_canonical = resolved_repo == CANONICAL.resolve()
    pids: set[int] = set()
    for row in rows:
        raw_cmd = str(row.get("CommandLine") or "")
        cmd = raw_cmd.lower().replace("/", "\\")
        if cmd and "fsmonitor--daemon" in cmd:
            continue
        # An unreadable command line is treated as a possible writer (fail-safe).
        # On the canonical repo, a plain mutating `git commit` from cwd without `-C`
        # is also treated as a possible writer unless scoped to another repo.
        unscoped_canonical_writer = (
            is_canonical
            and bool(cmd)
            and not _cmd_targets_other_repo(raw_cmd, resolved_repo)
            and not _cmd_is_non_writer(cmd)
        )
        if not cmd or target in cmd or unscoped_canonical_writer:
            pid = row.get("ProcessId")
            if isinstance(pid, int):
                pids.add(pid)
    return pids


def git_writers(repo: Path) -> int | None:
    """Confirmed git writers: a PID must survive two samples ~0.6s apart.

    Freshly-exited git children can linger in the process list with an empty
    command line; requiring the same PID in both samples drops those zombies
    while a real writer (a `git add`/`commit` still running) persists.
    """
    import time

    first = git_writer_pids(repo)
    if first is None:
        return None
    if not first:
        return 0
    time.sleep(0.6)
    second = git_writer_pids(repo)
    if second is None:
        return None
    return len(first & second)


def _current_index_head(repo: Path) -> str:
    result = git(repo, ["rev-parse", "--verify", "HEAD"])
    head = text(result.stdout)
    if result.returncode or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        raise ValueError("index-head-unproven")
    return head


def _lock_result(reason: str, action: str = "preserved", **detail) -> dict:
    return {"ok": action != "preserved", "exit": 4 if action == "preserved" else 0,
            "action": action, "reason": reason, **detail}


def _index_lock_snapshot(lock: Path):
    import stat

    first = lock.lstat()
    if not stat.S_ISREG(first.st_mode) or getattr(first, "st_file_attributes", 0) & 0x400:
        raise ValueError("unsafe-lock-path")
    identity = (first.st_dev, first.st_ino, first.st_size, first.st_ctime_ns, first.st_mtime_ns)
    if not first.st_ino:
        raise ValueError("lock-file-identity-unproven")
    with lock.open("rb") as stream:
        data = stream.read(32769)
        opened = os.fstat(stream.fileno())
    if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_ctime_ns, opened.st_mtime_ns) != identity:
        raise ValueError("lock-changed")
    return identity, data


def _recoverable_index_lock(repo: Path, directory: Path, *, empty_only=False):
    lock = directory / "index.lock"
    identity, data = _index_lock_snapshot(lock)
    if not data:
        raise ValueError("lock-owner-unproven")
    if empty_only:
        raise ValueError("lock-nonempty")
    prefix = LOCK_MARKER_PREFIX + LOCK_MARKER_VERSION
    if not data.startswith(prefix):
        raise ValueError("lock-owner-unproven" if data.startswith(LOCK_MARKER_PREFIX) else "lock-nonempty")
    try:
        marker = json.loads(data[len(prefix):])
    except (ValueError, UnicodeError):
        raise ValueError("lock-owner-unproven") from None
    if (not isinstance(marker, dict) or marker.get("operation") != "selected-commit"
            or not re.fullmatch(r"[0-9a-f]{32}", str(marker.get("generation")))
            or marker.get("host") != _index_lock_host() or type(marker.get("pid")) is not int
            or not 0 < marker["pid"] < 2**32 or type(marker.get("processStart")) is not int
            or marker["processStart"] <= 0):
        raise ValueError("lock-owner-unproven")
    observed = _index_lock_owner_start(marker["pid"])
    if observed == marker["processStart"]:
        raise ValueError("lock-owner-active")
    if observed != "exited" and (type(observed) is not int or observed <= marker["processStart"]):
        raise ValueError("lock-owner-unproven")
    current_index = index_sha256(directory)
    if _current_index_head(repo) != marker.get("head") or current_index != marker.get("indexSha256"):
        raise ValueError("index-or-head-reconciliation-required")
    return identity, data, current_index


def assess_index_lock(repo: Path, directory: Path, *, empty_only=False) -> dict:
    """Read-only decision, shared by the two recovery entry points."""
    try:
        _recoverable_index_lock(repo, directory, empty_only=empty_only)
        writers = git_writers(repo)
        if writers is None:
            return _lock_result("writers-unobservable")
        if writers:
            return _lock_result("git-writer-active", writers=writers)
        return _lock_result("self-orphaned-marker-lock", "would-clear")
    except FileNotFoundError:
        return _lock_result("no-lock", "absent")
    except ValueError as error:
        return _lock_result(str(error))
    except OSError:
        return _lock_result("lock-unreadable")


@contextmanager
def _index_recovery_mutex(directory: Path):
    # The OS releases this lock if recovery is interrupted. The file may remain.
    path = directory / "awx-index-recovery.mutex"
    if _is_unsafe_reparse_or_link(path):
        raise ValueError("unsafe-lock-path")
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def clear_stale_lock(repo: Path, days: float, backup_dir: Path, *, empty_only: bool = False) -> dict:
    """Archive only an identity-bound, inactive managed lock. Age is advisory."""
    if not repo_allowed(repo):
        return _lock_result("repo-not-allowed")
    directory = git_dir(repo)
    if directory is None:
        return _lock_result("not-a-git-repo")
    lock = directory / "index.lock"
    try:
        decision = assess_index_lock(repo, directory, empty_only=empty_only)
        if decision["action"] != "would-clear":
            return decision
        with _index_recovery_mutex(directory):
            initial = _recoverable_index_lock(repo, directory, empty_only=empty_only)
            time.sleep(MARKER_LOCK_SETTLE_SECONDS)
            # An orphaned parent can leave a Git child running, such as commit hooks.
            writers = git_writer_pids(repo)
            if writers is None:
                return _lock_result("writers-unobservable")
            if writers:
                return _lock_result("git-writer-active", writers=len(writers))
            if any(_is_unsafe_reparse_or_link(p) for p in (backup_dir, *backup_dir.parents)):
                return _lock_result("unsafe-backup-dir")
            backup_dir.mkdir(parents=True, exist_ok=True)
            if backup_dir.stat().st_dev != initial[0][0]:
                return _lock_result("backup-cross-volume")
            if _recoverable_index_lock(repo, directory, empty_only=empty_only) != initial:
                return _lock_result("lock-changed")
            dest = backup_dir / f"index.lock.bak-{uuid.uuid4().hex}"
            # Same-volume rename is the commit point. The archived marker is the receipt.
            os.rename(lock, dest)
        return _lock_result("self-orphaned-marker-lock-archived", "moved",
                            backup=str(dest), indexUnchanged=True, indexSha256=initial[2])
    except FileNotFoundError:
        return _lock_result("lock-changed")
    except ValueError as error:
        return _lock_result(str(error))
    except OSError:
        return _lock_result("recovery-busy-or-unavailable")


def dry_run_summary(repo: Path, files: list[str]) -> int:
    """Emit one compact preflight line; strictly read-only, never mutates git state.

    [WHY 2026-10-25] 디스패치형 러너가 selective commit 직전 게이트를 git 쓰기 없이
    한 줄로 확인할 수 있어야 한다: lock 유무, foreign staged 수, denylist,
    target 존재/디렉터리 여부를 검사해 PREFLIGHT_OK|PREFLIGHT_BLOCKED 를 출력.
    """
    targets = sorted({
        re.sub(r"^\./+", "", item.replace("\\", "/")) for item in files
    })

    def blocked(reason: str, code: int, foreign: int = 0,
                lock: str = "unknown") -> int:
        print(f"PREFLIGHT_BLOCKED reason={reason} targets={len(targets)} "
              f"foreign_staged={foreign} lock={lock}")
        return code

    if not targets:
        return blocked("no-targets", 2)
    for name in targets:
        if path_forbidden(name):
            return blocked(f"forbidden-path:{name}", 2)
    if git(repo, ["version"]).returncode != 0:
        return blocked("git-not-found", 3)
    if not repo_allowed(repo):
        return blocked("repo-not-allowed", 3)
    directory = git_dir(repo)
    if directory is None:
        return blocked("not-a-git-repo", 3)
    lock_state = "present" if (directory / "index.lock").exists() else "free"
    if lock_state == "present":
        return blocked("index-lock", 4, lock=lock_state)
    for name in targets:
        if (repo / name).is_dir():
            return blocked(f"target-is-dir:{name}", 2, lock=lock_state)
    records, error = staged_changes(repo)
    if error:
        return blocked(f"status-{error}", 3, lock=lock_state)
    foreign = len({row["path"] for row in records} - set(targets))
    for name in targets:
        if (repo / name).exists() or name in {row["path"] for row in records}:
            continue
        listed = git(repo, ["ls-files", "-z", "--", name])
        if listed.returncode != 0 or not listed.stdout:
            return blocked(f"target-missing:{name}", 2,
                           foreign=foreign, lock=lock_state)
    print(f"PREFLIGHT_OK targets={len(targets)} foreign_staged={foreign} "
          f"lock={lock_state}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Conditional local Git gate")
    # [WHY 2026-10-25] 최상위 --dry-run-summary는 subcommand 없이 단독 동작해야
    # 하므로 subparsers를 optional로 두고, 없을 때는 기존과 동일하게 error(exit 2).
    parser.add_argument("--dry-run-summary", action="store_true",
                        help="emit one PREFLIGHT_OK/PREFLIGHT_BLOCKED line for "
                             "--files then exit; performs no git mutation")
    parser.add_argument("--files", nargs="*", default=None,
                        help="target paths checked by --dry-run-summary / preflight")
    parser.add_argument("--repo", default=None,
                        help="repo root for standalone --dry-run-summary "
                             "(default: canonical root)")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("policy")
    check = sub.add_parser("check")
    check.add_argument("git_args", nargs=argparse.REMAINDER)
    scan = sub.add_parser("scan")
    scan.add_argument("--repo", required=True)
    scan.add_argument("--path", action="append", default=[])
    commit = sub.add_parser("commit")
    commit.add_argument("--repo", required=True)
    commit.add_argument("--message-file", required=True)
    commit.add_argument("--path", action="append", required=True)
    commit.add_argument("--preserve-foreign-staged", action="store_true",
                        help="add/scan/commit only selected paths; preserve all other staging")
    commit.add_argument("--strict-staging", action="store_true",
                        help="explicit exact-match staged-set contract (the default mode)")
    commit.add_argument("--untrack-ignored", action="store_true",
                        help="selected mode only: commit the untracking of declared "
                             "ignored HEAD-tracked regular files (index removal "
                             "only; worktree bytes are preserved)")
    lock = sub.add_parser("lock")
    lock.add_argument("--repo", required=True)
    lock.add_argument("--days", type=float, default=DEFAULT_STALE_LOCK_DAYS)
    lock.add_argument("--backup-dir", default=None)
    # [WHY 2026-10-25] preflight는 --dry-run-summary의 subcommand 형태 별칭.
    preflight = sub.add_parser("preflight",
                             help="read-only one-line preflight summary "
                                  "(same output as --dry-run-summary)")
    preflight.add_argument("--repo", default=None)
    preflight.add_argument("--files", nargs="*", default=None)
    preflight.add_argument("--dry-run-summary", action="store_true",
                           help="accepted for symmetry; preflight already "
                                "emits the summary line")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # [WHY 2026-10-25] 요약 선은 subcommand 여부와 무관하게 최우선으로 처리한다.
    if args.dry_run_summary or args.cmd == "preflight":
        files = args.files if args.files is not None else []
        repo = Path(args.repo) if args.repo else Path(CANONICAL)
        return dry_run_summary(repo, files)
    if args.cmd is None:
        parser.error("the following arguments are required: cmd")
    if args.cmd == "policy":
        path = policy_path()
        if not path.is_file():
            return emit({"ok": False, "reason": "policy-missing"}, 3)
        sys.stdout.buffer.write(path.read_bytes())
        return 0
    if args.cmd == "check":
        git_args = list(args.git_args)
        if git_args[:1] == ["--"]:
            git_args = git_args[1:]
        result = classify(git_args)
        code = 2 if result["verdict"] == "forbid" else 0
        return emit({"ok": result["verdict"] != "forbid", **result}, code)
    repo = Path(args.repo)
    if args.cmd == "scan":
        result = inspect_index(repo, args.path or None)
        visible = {key: value for key, value in result.items() if key != "exit"}
        return emit(visible, result["exit"])
    if args.cmd == "lock":
        backup = (Path(args.backup_dir) if args.backup_dir
                  else repo / "data" / "agent-handoff" / "stale-index-lock")
        result = clear_stale_lock(repo, args.days, backup)
        visible = {key: value for key, value in result.items() if key != "exit"}
        return emit(visible, result["exit"])
    if args.preserve_foreign_staged and args.strict_staging:
        return emit({"ok": False, "reason": "conflicting-staging-flags"}, 2)
    if args.untrack_ignored and not args.preserve_foreign_staged:
        return emit({"ok": False,
                     "reason": "untrack-ignored-requires-preserve-foreign-staged"}, 2)
    flag = user_commit_window_open(repo)
    if flag is not None:
        return emit({"status": "blocked", "reason": "user-commit-window-open",
                     "flag": {k: flag.get(k) for k in ("openedAt", "ttlMinutes", "by")}}, 4)
    result = (commit_selected(repo, Path(args.message_file), args.path,
                              untrack_ignored=args.untrack_ignored)
              if args.preserve_foreign_staged
              else do_commit(repo, Path(args.message_file), args.path))
    visible = {key: value for key, value in result.items() if key != "exit"}
    return emit(visible, result["exit"])


if __name__ == "__main__":
    sys.exit(main())
