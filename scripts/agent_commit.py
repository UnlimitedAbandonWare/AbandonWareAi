"""agent_commit.py — 에이전트용 단일 선택-커밋 진입점(thin wrapper).

[WHY 2026-11-01] gitopt-agent-commit-helper: gitopt-commit-helper-design REPORT §3
계약을 기존 헬퍼 수정 없이 새 래퍼로 구현한다(brief: "do not edit existing
helpers"). 정책 판정·격리 커밋은 conditional_local_git.py(commit_selected,
--preserve-foreign-staged 경로)에 위임하고, 스캔 규칙은 git_staged_guard.py
단일 소스를 재사용한다.

- 기본은 dry-run plan(`--apply` 없으면 커밋하지 않음).
- 외국 staged 경로는 절대 건드리지 않는다(commit_selected가 바이트 보존).
- guard 사전 스캔에서 걸린 자기 경로만 후보에서 빼고 `excludedPaths`에
  path+rule로 보고한다(값/내용은 절대 출력하지 않음). 런타임 스캔 실패가
  나면 pathHash를 후보 경로로 역매핑해 같은 방식으로 빼고 1회 재시도한다.
- push/remote 동사는 없다. `publish` 필드가 사용자 레인(git_ship.py)을 가리킨다.
"""
from __future__ import annotations

import argparse
import codecs
import fnmatch
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conditional_local_git as gate  # noqa: E402
import git_staged_guard as guard  # noqa: E402

SCHEMA = "awx.agent-commit.v1"
# [WHY] design C6/§3.4: 5MB는 '커밋 후보' 워크트리 상한(신규). guard staged-blob
# 2MB 한도는 그대로며 2~5MB 파일은 blob-size-limit로 빠진다.
MAX_CANDIDATE_BYTES = 5_000_000
BINARY_PROBE_BYTES = 8192
BAK_LEAF_GLOBS = ("*.bak", "*.bak-*", "*.bak_*", "*.bak.*")
EXCLUDED_PREFIXES = (
    ("scratch/", "scratch-path"),
    ("w6f257/", "w6f257-path"),
    ("_rescue/", "rescue-path"),
    ("backups/", "backups-path"),
)
PUBLISH_NOTE = "not-in-scope; AWX_PUBLISH_APPROVED-gated lane = git_ship.py push --apply"


def emit(outcome: str, code: int, **fields) -> int:
    payload = {"schema": SCHEMA, "outcome": outcome, "publish": PUBLISH_NOTE, **fields}
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True))
    return code


def parse_paths_file(path: Path) -> tuple[list[str], str | None]:
    """BOM-free paths-file을 읽는다. LF/CRLF + '#' 주석, 또는 NUL 분리."""
    try:
        raw = path.read_bytes()
    except OSError:
        return [], "paths-file-unreadable"
    if raw.startswith(codecs.BOM_UTF8):
        return [], "paths-file-bom"
    try:
        if b"\0" in raw:
            entries = [e.strip() for e in raw.decode("utf-8").split("\0")]
            return [e for e in entries if e], None
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return [], "paths-file-unreadable"
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")], None


def invalid_path_reason(repo: Path, rel: str) -> str | None:
    """gate.commit_selected :618-623와 동일한 허용 형식."""
    p = PurePosixPath(rel)
    if (not rel or "\\" in rel or ":" in rel or rel.startswith("/")
            or p.as_posix() != rel
            or any(x in ("", ".", "..") for x in rel.split("/"))):
        return "invalid-path"
    try:
        if not (repo / rel).resolve().is_relative_to(repo.resolve()):
            return "invalid-path"
    except OSError:
        return "invalid-path"
    if (repo / rel).is_dir():
        return "invalid-path"
    return None


def exclusion_rule(repo: Path, rel: str) -> str | None:
    """새 제외표(design §3.4). 첫 매칭 규칙이 이긴다."""
    lowered = rel.lower()
    for prefix, rule in EXCLUDED_PREFIXES:
        if lowered.startswith(prefix):
            return rule
    parts = PurePosixPath(lowered).parts
    if "__pycache__" in parts:
        return "pycache-path"
    leaf = parts[-1]
    if any(fnmatch.fnmatchcase(leaf, glob) for glob in BAK_LEAF_GLOBS):
        return "bak-leaf"
    if gate.path_forbidden(rel):
        return "forbidden-path"
    rule = guard.path_rule(rel)
    if rule:
        return rule
    target = repo / rel
    if target.is_file():
        size = target.stat().st_size
        if size > MAX_CANDIDATE_BYTES:
            return "oversized-candidate"
        with target.open("rb") as fh:
            head = fh.read(BINARY_PROBE_BYTES)
        if b"\0" in head and not guard._small_report_image(rel, size):
            return "binary-candidate"
    return None


def content_rules(repo: Path, rel: str) -> list[str]:
    """guard PATTERNS를 워크트리 내용에 적용 — 걸린 파일은 스테이지 자체를 안 한다."""
    target = repo / rel
    try:
        if not target.is_file() or target.stat().st_size > guard.MAX_BYTES:
            return []
        data = target.read_bytes()
    except OSError:
        return []
    return [name for name, pattern in guard.PATTERNS if re.search(pattern, data)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent_commit.py",
        description="Selective path-owned local commit (dry-run plan by default; never pushes).")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--path", action="append", default=[],
                        help="repo-relative posix path; repeatable")
    parser.add_argument("--paths-file", help="UTF-8 no-BOM list; LF/CRLF or NUL separated")
    parser.add_argument("--message-file", required=True,
                        help="commit message; Reason/Verify/Constraint(이유/검증/제약) labels required")
    parser.add_argument("--task-id", help="append 'Task-Id: <id>' trailer")
    parser.add_argument("--apply", action="store_true",
                        help="perform the local commit (default: dry-run plan)")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    file_entries: list[str] = []
    if args.paths_file:
        file_entries, error = parse_paths_file(Path(args.paths_file))
        if error:
            return emit("error", 2, reason=error)
    entries = file_entries + [p.strip() for p in args.path]
    if not entries:
        return emit("error", 2, reason="no-paths")
    for rel in entries:
        reason = invalid_path_reason(repo, rel)
        if reason:
            return emit("error", 2, reason=reason, path=rel)

    if not gate.repo_allowed(repo):
        return emit("deferred", 3, reason="repo-not-allowed")
    window = gate.user_commit_window_open(repo)
    if window is not None:
        return emit("deferred", 4, reason="user-commit-window-open",
                    userCommitWindow=window)

    # Task-Id trailer는 gate에 넘길 최종 메시지에 붙인다.
    message_file = Path(args.message_file)
    effective = message_file
    tmp_message = None
    if args.task_id:
        body = gate.commit_message_text(message_file) or ""
        fd, name = tempfile.mkstemp(prefix="agent-commit-msg-", suffix=".txt")
        tmp_message = Path(name)
        with open(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body.rstrip("\n") + f"\n\nTask-Id: {args.task_id}\n")
        effective = tmp_message
    try:
        if not gate.message_ok(effective):
            return emit("error", 2, reason="message-missing-reason-verify-constraint",
                        hint=gate.message_hint(effective))

        excluded: list[dict] = []
        candidates: list[str] = []
        for rel in sorted(set(entries)):
            rule = exclusion_rule(repo, rel)
            if rule is None:
                rules = content_rules(repo, rel)
                rule = ",".join(rules) if rules else None
            if rule is None:
                candidates.append(rel)
            else:
                excluded.append({"path": rel, "rule": rule})

        common = {"candidatePaths": candidates,
                  "candidatePathCount": len(candidates),
                  "candidateDeletionCount": sum(1 for c in candidates
                                                if not (repo / c).exists()),
                  "excludedPaths": excluded,
                  "pathsFileCount": len(file_entries)}
        if not candidates:
            return emit("deferred", 4, reason="no-eligible-paths", **common)
        if len(candidates) > gate.MAX_COMMIT_PATHS:
            return emit("deferred", 2, reason="blast-radius-paths", **common)
        if common["candidateDeletionCount"] > gate.MAX_COMMIT_DELETIONS:
            return emit("deferred", 2, reason="blast-radius-deletions", **common)
        if not args.apply:
            return emit("plan", 0, **common)

        for _ in range(4):
            result = gate.commit_selected(repo, effective, candidates)
            if result.get("ok"):
                merged = {k: v for k, v in result.items()
                          if k not in ("ok", "exit", "reason") and k not in common}
                return emit("committed", 0, reason=result.get("reason"), **common, **merged)
            findings = (result.get("scanFindings") or []) if \
                result.get("reason") == "selected-staged-scan-failed" else []
            hashed = {hashlib.sha256(c.encode()).hexdigest(): c for c in candidates}
            newly = [(hashed[f["pathHash"]], f.get("rule", "guard-finding"))
                     for f in findings if f.get("pathHash") in hashed]
            if not newly:
                code = int(result.get("exit", 4))
                detail = {k: v for k, v in result.items()
                          if k not in ("ok", "exit") and k not in common}
                return emit("deferred", code, **common, **detail)
            for path, rule in newly:
                excluded.append({"path": path, "rule": rule})
                candidates.remove(path)
            if not candidates:
                return emit("deferred", 4, reason="no-eligible-paths", **common)
        return emit("deferred", 4, reason="guard-findings-unresolved", **common)
    finally:
        if tmp_message is not None:
            try:
                tmp_message.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
