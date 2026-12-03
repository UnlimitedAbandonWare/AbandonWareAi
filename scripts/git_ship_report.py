#!/usr/bin/env python3
"""Structured Korean final report and receipt writer for git-ship-easy.

Public API:
  render_final_summary(summary) -> str
  print_final_summary(summary, out=print)
  write_ship_receipt(root, summary, *, live_foreign_lock=False) -> Path
  redact_text(text, root=None) -> str

The receipt is additive: every legacy last-ship.json key remains present while
branch/SHA/domain/remaining/next-action fields are normalized for consumers.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

if __package__:
    from .git_ship_concurrency import replace_metadata
else:
    from git_ship_concurrency import replace_metadata

LAST_SHIP_JSON = Path("var") / "git-ship-easy" / "last-ship.json"
LAST_SUCCESS_JSON = LAST_SHIP_JSON.with_name("last-success.json")
LAST_FAILED_ATTEMPT_JSON = LAST_SHIP_JSON.with_name("last-failed-attempt.json")
MAIN_SHIP_DIR = Path("var") / "git-ship-main"
MAIN_LAST_SHIP_JSON = MAIN_SHIP_DIR / "last-ship.json"
MAIN_LAST_SUCCESS_JSON = MAIN_SHIP_DIR / "last-success.json"
MAIN_LAST_FAILED_ATTEMPT_JSON = MAIN_SHIP_DIR / "last-failed-attempt.json"
REDACTED = "[redacted]"
UNKNOWN = "확인 필요"
UNINSPECTED = "미확인"
NONE = "없음"
NOOP_ACTION = "추가 조치 없음"

_LOCK_FAILURE_LABELS = {
    "active_owner": "활성 작업 대기 초과",
    "lingering_child_handle": "비정상 종료 후 파일 핸들 잔류",
    "permission_denied": "접근 권한 오류",
    "same_process_duplicate": "동일 프로세스 중복 실행",
    "sharing_violation": "파일 공유 잠금",
}

LEGACY_KEYS = (
    "holds", "excludedCount", "excluded", "shipped", "stagedThenHeld",
    "unstaged", "commitSha", "pushed", "verified", "failedStep", "error",
    "atUtc",
)

SECRET_VALUE_PATTERNS = (
    re.compile(r"sk-(?:proj-|ant-|svcacct-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs|ghr|ght)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"vck_[A-Za-z0-9]{20,}"),
    re.compile(r"gsk_[A-Za-z0-9_-]{20,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
    re.compile(r"(?:pcsk_|sb_secret_|sb_publishable_|sbp_)[A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{4,}", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),
)

_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(['\"]?(?:[A-Za-z0-9_]+[_-])?(?:authorization|password|passwd|api[_-]?key|"
    r"access[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|"
    r"owner[_-]?token|secret|token)['\"]?)"
    r"\s*[:=]\s*(?:\"(?:[^\"\\\r\n]|\\.)*\"|'(?:[^'\\\r\n]|\\.)*'|[^\s,;\]\}\"']+)")
_SECRET_URL_PARAM_RE = re.compile(
    r"(?i)([?&](?:access_token|token|api[_-]?key|key|signature|sig|password|secret)=)"
    r"[^&#\s]+")
_COOKIE_HEADER_RE = re.compile(r"(?im)((?:^|[;\s])(?:cookie|set-cookie)\s*[:=]\s*)[^\r\n]+")
_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[@-_]"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_URL_USERINFO_RE = re.compile(r"([a-z][a-z0-9+.-]*://)[^/@\s]+@", re.IGNORECASE)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|authorization|password|passwd|credential|cookie|"
    r"bearer|private[_-]?key|secret|token)")


def _root_variants(root):
    if root is None:
        return []
    raw = str(root)
    variants = {raw, raw.replace("/", "\\"), raw.replace("\\", "/")}
    try:
        resolved = str(Path(root).resolve())
        variants.update((resolved, resolved.replace("/", "\\"), resolved.replace("\\", "/")))
    except (OSError, RuntimeError, ValueError):
        pass
    return sorted((v for v in variants if len(v) > 2), key=len, reverse=True)


def redact_text(text, root=None):
    """Return text with provider tokens, credentials, and local root paths removed."""
    if text is None:
        return ""
    out = str(text)
    for pattern in SECRET_VALUE_PATTERNS:
        out = pattern.sub(REDACTED, out)
    out = _COOKIE_HEADER_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _SECRET_ASSIGNMENT_RE.sub(lambda m: m.group(1) + "=" + REDACTED, out)
    out = _SECRET_URL_PARAM_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _URL_USERINFO_RE.sub(lambda m: m.group(1) + REDACTED + "@", out)
    for variant in _root_variants(root):
        out = re.sub(re.escape(variant), "<root>", out, flags=re.IGNORECASE)
    return out


def _sanitize_inline(value, root=None):
    if value is None:
        return ""
    cleaned = redact_text(str(value), root=root)
    cleaned = _ANSI_ESCAPE_RE.sub(" ", cleaned)
    cleaned = _CONTROL_CHAR_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _first(mapping, *names):
    for name in names:
        if isinstance(mapping, dict) and name in mapping:
            value = mapping[name]
            if value is not None and value != "":
                return value
    return None


def _section(summary, *names):
    for name in names:
        value = summary.get(name)
        if isinstance(value, dict):
            return value
    return {}


def _text(value):
    if value is None:
        return ""
    return str(value).strip()


def _int(value, default=0):
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _bool_or_none(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    return bool(value)


def _listify(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        return [str(k) for k in value]
    if isinstance(value, (list, tuple, set)):
        items = []
        for item in value:
            if isinstance(item, dict):
                path = _first(item, "path", "file", "name")
                items.append(str(path if path is not None else item))
            elif item is not None and str(item).strip():
                items.append(str(item))
        return items
    return [str(value)]


def _dedup(items):
    seen = set()
    out = []
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _verify(summary):
    return _section(summary, "verify", "verification", "verifyResult")


def _push(summary):
    return _section(summary, "push", "pushResult")


def _status(summary):
    return _section(summary, "status", "statusResult")


def _branch(summary):
    verify = _verify(summary)
    push = _push(summary)
    status = _status(summary)
    return _text(_first(
        summary, "branch", "branchName") or _first(
        verify, "branch") or _first(push, "branch") or _first(status, "branch"))


def _http_repo_base(url):
    u = _text(url)
    if not u:
        return None
    if u.startswith("git@"):
        host, sep, path = u[4:].partition(":")
        if sep:
            u = "https://" + host + "/" + path
    elif u.startswith("ssh://git@"):
        host, separator, path = u[len("ssh://git@"):].partition("/")
        u = "https://" + host.removesuffix(":22") + separator + path
    try:
        parsed = urlsplit(u)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    netloc = parsed.netloc.rsplit("@", 1)[-1]
    path = parsed.path[:-4] if parsed.path.endswith(".git") else parsed.path
    return parsed.scheme + "://" + netloc + path.rstrip("/")


def _derived_branch_url(remote_url, branch):
    base = _http_repo_base(remote_url)
    if not base or not branch:
        return None
    return base + "/tree/" + quote(str(branch), safe="/")


def _branch_url(summary):
    verify = _verify(summary)
    explicit = _first(
        summary, "branchUrl", "branchURL", "branch_url", "branchHtmlUrl",
        "branchLink") or _first(verify, "branchUrl", "branchURL", "branch_url")
    if explicit:
        return str(explicit)
    branch = _branch(summary)
    remote_url = _first(
        summary, "remoteUrl", "remoteURL", "remote_url", "repoUrl", "repoURL",
        "repositoryUrl") or _first(verify, "remoteUrl", "remoteURL", "remote_url")
    derived = _derived_branch_url(remote_url, branch)
    if derived:
        return derived
    return _text(_first(summary, "prUrl", "prURL") or _first(verify, "prUrl", "prURL"))


def _local_sha(summary):
    verify = _verify(summary)
    push = _push(summary)
    status = _status(summary)
    return _text(_first(
        summary, "localSha", "localSHA", "local_sha", "head", "headSha") or _first(
        verify, "head", "localSha", "local_sha") or _first(
        push, "head", "localSha", "local_sha") or _first(
        status, "head", "localSha", "local_sha") or summary.get("commitSha"))


def _remote_sha(summary):
    verify = _verify(summary)
    push = _push(summary)
    status = _status(summary)
    return _text(_first(
        summary, "remoteSha", "remoteSHA", "remote_sha") or _first(
        verify, "remoteSha", "remoteSHA", "remote_sha") or _first(
        push, "remoteSha", "remoteSHA", "remote_sha") or _first(
        status, "remoteSha", "remoteSHA", "remote_sha"))


def _domain_for_path(path):
    p = str(path).replace("\\", "/").strip()
    p = re.sub(r"^\[[^\]]+\]\s*", "", p)
    parts = [part for part in p.split("/") if part]
    if not parts:
        return "root"
    joined = "/".join(parts[:3])
    if joined.startswith("main/java") or joined.startswith("src/main/java"):
        return "java"
    if joined.startswith("main/resources") or joined.startswith("src/main/resources"):
        return "resources"
    if joined.startswith("src/test") or parts[0] in ("test", "tests"):
        return "test"
    if parts[0] == "main" and len(parts) > 1:
        return parts[1]
    return parts[0]


def _coerce_domain_counts(value):
    counts = {}
    if isinstance(value, dict):
        for key, count in value.items():
            if isinstance(count, (list, tuple, set)):
                number = len(count)
            else:
                number = _int(count, 0)
            if number:
                counts[str(key)] = number
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                key = _first(item, "domain", "name", "key")
                count = _first(item, "count", "files", "fileCount")
                if key is not None:
                    number = len(count) if isinstance(count, (list, tuple, set)) else _int(count, 1)
                    counts[str(key)] = counts.get(str(key), 0) + number
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                counts[str(item[0])] = counts.get(str(item[0]), 0) + _int(item[1], 0)
    return counts


def _domain_counts(summary):
    for key in ("domainCounts", "domain_counts", "domains"):
        if key in summary:
            return _coerce_domain_counts(summary.get(key)), True
    paths = []
    for key in ("shippedFiles", "shippedPaths", "committedFiles", "files"):
        if key in summary:
            paths = _listify(summary.get(key))
            break
    counts = {}
    for path in paths:
        domain = _domain_for_path(path)
        counts[domain] = counts.get(domain, 0) + 1
    return counts, bool(paths) or ("shipped" in summary and _int(summary.get("shipped"), 0) == 0)


def _reason_text(value):
    if isinstance(value, (list, tuple, set)):
        return "; ".join(str(v) for v in value if str(v).strip()) or UNKNOWN
    return str(value).strip() if value is not None and str(value).strip() else UNKNOWN


def _excluded_items(summary):
    raw = summary.get("excluded")
    items = []
    if isinstance(raw, dict):
        for path, reason in raw.items():
            items.append((str(path), _reason_text(reason)))
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                path = _first(item, "path", "file", "name")
                reason = _first(item, "reason", "why", "rule", "rules")
                if path is not None:
                    items.append((str(path), _reason_text(reason)))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                items.append((str(item[0]), _reason_text(item[1])))
            elif item is not None and str(item).strip():
                items.append((str(item), UNKNOWN))
    by_path = {}
    for path, reason in items:
        if path:
            by_path.setdefault(path, []).append(reason)
    return [(path, _reason_text(_dedup(reasons))) for path, reasons in by_path.items()]


def _excluded_count(summary, items):
    if not items or (summary.get("excludedCountsByReason") and "holdsTotalCount" in summary):
        # Legacy count-only reports and compact receipts can omit paths.
        return max(_int(summary.get("excludedCount"), 0), len(items))
    return len(items)


def _holds(summary):
    holds = summary.get("holds")
    return holds if isinstance(holds, dict) else {}


def _remaining_items(summary):
    for key in (
            "remainingChanges", "remainingUnreflectedChanges", "remainingUnreflected",
            "unreflectedChanges", "unreflected", "unreflectedPaths", "remaining",
            "remainingPaths", "pendingChanges", "notShipped", "unshipped", "notReflected"):
        if key in summary:
            return _dedup(_listify(summary.get(key)))
    items = []
    items.extend(_listify(summary.get("unstaged")))
    items.extend(str(path) for path in _holds(summary))
    items = _dedup(items)
    if items:
        return items
    for key in ("remainingStaged", "remainingChangedCount"):
        count = _int(summary.get(key), 0)
        if count > 0:
            return ["stage에 남은 변경 " + str(count) + "개"]
    return []


def _next_actions(summary, remaining=None):
    lock_failure = summary.get("lockFailure")
    if isinstance(lock_failure, dict):
        action = {
            "active_owner": "앞선 Git 작업의 종료를 확인한 뒤 다시 실행",
            "lingering_child_handle": "남은 파일 핸들이 닫힌 뒤 다시 실행",
            "permission_denied": "잠금 경로와 쓰기 권한을 확인한 뒤 다시 실행",
            "same_process_duplicate": "현재 실행을 완료한 뒤 다시 실행",
        }.get(lock_failure.get("category"), "잠금 파일을 사용 중인 작업을 확인한 뒤 다시 실행")
        return [action, *_dedup(_listify(summary.get("nextActions")))]
    for key in ("nextActions", "next_actions", "nextSteps", "next_steps", "actions"):
        if key in summary:
            actions = _dedup(_listify(summary.get(key)))
            return actions or [NOOP_ACTION]
    remaining = _remaining_items(summary) if remaining is None else remaining
    actions = []
    failed = _text(summary.get("failedStep"))
    error = _text(summary.get("error"))
    if failed or error:
        step = failed or UNKNOWN
        actions.append("실패 단계(" + step + ")의 원인을 해결한 뒤 다시 실행")
    else:
        holds_count = len(_holds(summary))
        if remaining:
            actions.append("남은 미반영 변경 " + str(len(remaining)) + "개를 검토한 뒤 다시 실행")
        if holds_count:
            actions.append("보류된 파일 " + str(holds_count) + "개의 사유를 확인하고 필요하면 수동 반영")
        if summary.get("commitSha") and summary.get("pushed") is not True:
            actions.append("push 필요 여부를 확인하고 승인된 경로로만 push")
        if summary.get("verified") is False:
            actions.append("로컬 SHA와 원격 SHA를 다시 확인")
        elif summary.get("verified") is None and (summary.get("commitSha") or summary.get("pushed")):
            actions.append("원격 일치 여부를 확인")
    return actions or [NOOP_ACTION]


def format_lock_failure(failure, root=None):
    label = _LOCK_FAILURE_LABELS.get(failure.get("category"), "작업 잠금 오류")
    path = _sanitize_inline(failure.get("lockPath"), root=root) or UNKNOWN
    details = []
    for field, name, suffix in (("ownerPid", "PID", ""), ("ownerStage", "단계", ""),
                                ("ownerAcquiredAtUtc", "잠금 획득 UTC", ""),
                                ("waitedSeconds", "대기", "초")):
        value = failure.get(field)
        if value is not None and value != "":
            safe_value = _sanitize_inline(value, root=root)
            if safe_value:
                details.append(f"{name} {safe_value}{suffix}")
    if details:
        label += " (" + ", ".join(details) + ")"
    return redact_text(f"{path} - {label}", root=root)


def _report_failed(summary):
    return (summary.get("failedStep") == "report"
            or summary.get("outcome") in ("receipt-write-failed", "report-write-failed")
            or summary.get("error") in ("receipt-write-failed", "report-write-failed")
            or bool(summary.get("receiptError")))


def _publication_status(summary):
    if _bool_or_none(summary.get("pushed")):
        if _bool_or_none(summary.get("verified")):
            return "verified-remote"
        return "unverified-remote"
    if summary.get("commitSha") and summary.get("status") != "noop":
        return "local-commit-only"
    if _bool_or_none(summary.get("verified")):
        return "verified-remote"
    return "not-published"


def _scope_outcome(summary, publication):
    status = _text(summary.get("status"))
    if _report_failed(summary):
        return "receipt-write-failed"
    if summary.get("planOnly"):
        return "plan-only"
    if summary.get("failedStep") or summary.get("error"):
        return publication if publication != "not-published" else "failed"
    if status in {"cancelled", "conflict", "error", "auth-error", "push-failed", "verify-incomplete"}:
        return status
    outcome = _text(summary.get("outcome"))
    if outcome in {"blocked-only", "partial-ship", "noop", "already-published-candidate"}:
        return outcome
    if summary.get("partialShip") or (_holds(summary) and _int(summary.get("shipped")) > 0):
        return "partial-ship"
    if _holds(summary) or (publication == "not-published" and _excluded_count(summary, _excluded_items(summary))):
        return "blocked-only"
    return status if status == "noop" else publication


def _status_line(summary):
    if not summary:
        return UNKNOWN + " - 입력된 최종 상태가 없습니다."
    failed = _text(summary.get("failedStep"))
    error = redact_text(summary.get("error"))
    commit = _text(summary.get("commitSha"))
    shipped = _int(summary.get("shipped"), 0)
    pushed = summary.get("pushed")
    verified = summary.get("verified")
    publication = _publication_status(summary)
    outcome = _scope_outcome(summary, publication)
    if outcome == "receipt-write-failed":
        return "보고서 저장 실패 - 반영 상태: " + publication
    if isinstance(summary.get("lockFailure"), dict):
        return "실패 - " + format_lock_failure(summary["lockFailure"], root=summary.get("root"))
    if failed or error:
        step = failed or UNKNOWN
        detail = (": " + error) if error else ""
        progress = {
            "local-commit-only": "로컬 커밋 완료, ",
            "unverified-remote": "push 완료, 원격 미검증, ",
            "verified-remote": "원격 일치 확인, ",
        }.get(publication, "")
        return "실패 - " + progress + step + " 단계에서 멈췄습니다" + detail
    if summary.get("planOnly"):
        return "미리보기 - 스테이징, 커밋, push 없이 범위를 확인했습니다."
    if summary.get("status") == "pr-branch-pushed" and pushed is True and verified is True:
        return "PR 브랜치 반영 완료 - 보호 규칙에 따라 " + (_branch(summary) or UNKNOWN) + " (" + (commit or UNKNOWN) + ")를 push했고 원격 일치를 확인했습니다."
    if outcome == "partial-ship" and pushed is True and verified is True:
        rem_cnt = _int(summary.get("remainingTotalCount"), len(_remaining_items(summary)))
        return ("부분 반영 완료 - 확정 커밋 " + (commit or _local_sha(summary) or UNKNOWN)
                + " (" + str(shipped) + "개 변경)을 반영했고, 작업 중인 변경 " + str(rem_cnt) + "개는 보류했습니다.")
    if outcome == "partial-ship" and publication == "local-commit-only":
        return "부분 커밋 완료 - " + commit + ", 남은 변경은 보류했습니다."
    if outcome == "blocked-only":
        return "보류 - 반영 대상 변경이 보류 또는 제외되었습니다."
    if publication == "unverified-remote" and not commit:
        return "push 완료 - 원격 검증은 확인 필요합니다."
    if outcome == "verify-incomplete":
        return "원격 검증 미완료 - 현재 원격 SHA를 확인하세요."
    if outcome in {"cancelled", "conflict", "error", "auth-error", "push-failed"}:
        return "반영 중단 - " + outcome
    if verified is True and pushed is True and not commit:
        return "완료 - 기존 로컬 커밋을 push했고 원격 일치를 확인했습니다."
    if verified is True and summary.get("status") == "noop":
        if _remaining_items(summary):
            return "보류 - 추가 push 없이 기존 원격 반영 상태를 확인했습니다."
        return "변경 없음 - 추가 push 없이 원격 반영 상태를 확인했습니다."
    if commit:
        if pushed is True and verified is True:
            return "완료 - 커밋 " + commit + " 파일 " + str(shipped) + "개를 push했고 원격 일치를 확인했습니다."
        if pushed is True:
            return "push 완료 - 커밋 " + commit + " 파일 " + str(shipped) + "개; 원격 검증은 확인 필요합니다."
        return "커밋 완료 - " + commit + " 파일 " + str(shipped) + "개; push는 완료되지 않았습니다."
    remaining = _remaining_items(summary)
    noop_evidence = any(
        key in summary for key in (
            "shipped", "commitSha", "pushed", "verified", "remainingChanges",
            "remainingUnreflectedChanges", "remainingUnreflected", "unreflectedChanges",
            "unreflected", "unreflectedPaths", "unstaged", "holds"))
    if shipped == 0 and noop_evidence and not remaining and not _holds(summary):
        if verified is True:
            return "변경 없음 - 새 커밋 없이 로컬과 원격이 이미 같습니다."
        return "변경 없음 - 커밋·push할 항목이 없습니다."
    if verified is True and pushed is True:
        return "완료 - 새 커밋 없이 원격 일치를 확인했습니다."
    return UNKNOWN + " - 최종 상태를 단정할 입력이 부족합니다."


def render_final_summary(summary):
    """Render the eight final ship-status items as a Korean plain-text report."""
    summary = dict(summary or {})
    branch_url = _branch_url(summary) or UNKNOWN
    local_sha = _local_sha(summary) or UNKNOWN
    remote_sha = _remote_sha(summary) or UNKNOWN
    counts, counts_known = _domain_counts(summary)
    excluded = _excluded_items(summary)
    excluded_count = _excluded_count(summary, excluded)
    remaining = _remaining_items(summary)
    actions = _next_actions(summary, remaining)

    uninspected = summary.get("scopeInspected") is False
    if uninspected:
        domain_text = UNINSPECTED
    elif counts:
        domain_text = ", ".join(
            str(domain) + " " + str(counts[domain]) + "개" for domain in sorted(counts))
    elif counts_known or ("shipped" in summary and _int(summary.get("shipped"), 0) == 0):
        domain_text = NONE
    else:
        domain_text = UNKNOWN

    lines = [
        "최종 반영 보고",
        "1. 최종 결과: " + _status_line(summary),
    ]
    if _text(summary.get("failureCategory")):
        lines.append("  - 원인 분류: " + _sanitize_inline(summary.get("failureCategory")))
    res_info = summary.get("resumeInfo")
    if isinstance(res_info, dict) and res_info.get("state"):
        skipped = ", ".join(str(s) for s in (res_info.get("skippedSteps") or []) if str(s).strip())
        chk = (f"상태={_sanitize_inline(res_info.get('state'))}, "
               f"완료단계={_sanitize_inline(res_info.get('lastCompletedStep') or NONE)}, "
               f"재개지점={_sanitize_inline(res_info.get('resumableFrom') or NONE)}")
        if skipped:
            chk += f", 생략단계={_sanitize_inline(skipped)}"
        lines.append("  - 체크포인트: " + chk)
    lines.extend([
        "2. 브랜치 URL: " + branch_url,
        "3. 로컬 SHA: " + local_sha,
        "4. 원격 SHA: " + remote_sha,
        "5. 도메인별 파일 수: " + domain_text,
    ])
    if uninspected:
        lines.extend(["6. 제외된 파일/변경과 이유: " + UNINSPECTED,
                      "7. 남은 미반영 변경: " + UNINSPECTED])
    else:
        _append_scope_details(lines, summary, excluded, excluded_count, remaining)
    if len(actions) == 1:
        lines.append("8. 다음 행동: " + actions[0])
    else:
        lines.append("8. 다음 행동: " + str(len(actions)) + "개")
        lines.extend("  - " + item for item in actions)
    root = _first(summary, "root", "repoRoot", "repositoryRoot")
    redacted = redact_text("\n".join(lines), root=root)
    return redacted.encode("cp949", errors="backslashreplace").decode("cp949")


CONSOLE_INLINE_LIMIT = 15
CONSOLE_SAMPLE_LIMIT = 8
BULK_NOISE_REASONS = ("crlf-only", "quarantined:bulk-delete-wave")


def _diverse_samples(pairs, limit=CONSOLE_SAMPLE_LIMIT):
    selected, seen_paths, seen_reasons = [], set(), set()
    ordered = sorted(pairs, key=lambda pr: (any(pr[1].startswith(b) for b in BULK_NOISE_REASONS), pr[0]))
    for path, reason in ordered:
        if path not in seen_paths and reason not in seen_reasons and len(selected) < limit:
            selected.append((path, reason))
            seen_paths.add(path)
            seen_reasons.add(reason)
    for path, reason in ordered:
        if path not in seen_paths and len(selected) < limit:
            selected.append((path, reason))
            seen_paths.add(path)
    return selected


def _append_scope_details(lines, summary, excluded, excluded_count, remaining):
    if excluded:
        if len(excluded) <= CONSOLE_INLINE_LIMIT and excluded_count <= CONSOLE_INLINE_LIMIT:
            lines.append("6. 제외된 파일/변경과 이유: " + str(excluded_count) + "개")
            for path, reason in excluded[:CONSOLE_INLINE_LIMIT]:
                lines.append("  - " + path + " - " + reason)
            if excluded_count > len(excluded):
                lines.append("  - ... 외 " + str(excluded_count - len(excluded)) + "개")
        else:
            total_excl = excluded_count
            by_reason = summary.get("excludedCountsByReason") or {}
            if not by_reason:
                for _p, r in excluded:
                    by_reason[r] = by_reason.get(r, 0) + 1
            reason_summary = ", ".join(f"{r} {n}개" for r, n in sorted(by_reason.items(), key=lambda x: (-x[1], x[0]))[:6])
            lines.append(f"6. 제외된 파일/변경과 이유: {total_excl}개 (사유별 요약)")
            lines.append(f"  - [사유 요약] {reason_summary}")
            samples = _diverse_samples(excluded)
            for path, reason in samples:
                lines.append("  - " + path + " - " + reason)
            if total_excl > len(samples):
                lines.append(f"  - ... 외 {total_excl - len(samples)}개 (상세 영수증 참조)")
    else:
        lines.append("6. 제외된 파일/변경과 이유: " + (f"{excluded_count}개" if excluded_count else NONE))
    total_rem = _int(summary.get("remainingTotalCount"), len(remaining))
    if remaining:
        holds = _holds(summary)
        if len(remaining) <= CONSOLE_INLINE_LIMIT and total_rem <= CONSOLE_INLINE_LIMIT:
            lines.append("7. 남은 미반영 변경: " + str(len(remaining)) + "개")
            lines.extend("  - " + item + (" - " + _reason_text(holds[item]) if item in holds else "")
                         for item in remaining[:CONSOLE_INLINE_LIMIT])
        else:
            pairs = [(item, _reason_text(holds[item]) if item in holds else "unshipped") for item in remaining]
            by_reason = summary.get("holdsCountsByReason") or {}
            if not by_reason:
                for _p, r in pairs:
                    by_reason[r] = by_reason.get(r, 0) + 1
            reason_summary = ", ".join(f"{r} {n}개" for r, n in sorted(by_reason.items(), key=lambda x: (-x[1], x[0]))[:6])
            lines.append(f"7. 남은 미반영 변경: {max(total_rem, len(remaining))}개 (사유별 요약)")
            lines.append(f"  - [보류 요약] {reason_summary}")
            samples = _diverse_samples(pairs)
            for item, reason in samples:
                lines.append("  - " + item + (" - " + reason if item in holds else ""))
            omitted = max(total_rem, len(remaining)) - len(samples)
            if omitted > 0:
                lines.append(f"  - ... 외 {omitted}개 (상세 영수증 참조)")
    else:
        lines.append("7. 남은 미반영 변경: " + NONE)


def print_final_summary(summary, out=print):
    """Print render_final_summary one line at a time through the supplied sink."""
    for line in render_final_summary(summary).splitlines():
        out(line)


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _redact_value(value, root=None, key=None):
    if key and _SENSITIVE_KEY_RE.search(key) and value not in (None, ""):
        return REDACTED
    if isinstance(value, dict):
        redacted = {}
        for raw_key, item in value.items():
            key_text = str(raw_key)
            safe_key = redact_text(key_text, root=root) or key_text
            redacted[safe_key] = _redact_value(item, root=root, key=key_text)
        return redacted
    if isinstance(value, list):
        return [_redact_value(v, root=root) for v in value]
    if isinstance(value, str):
        return redact_text(value, root=root)
    return value


def _receipt_excluded(summary):
    return [{"path": path, "reason": reason} for path, reason in _excluded_items(summary)]


def _compact_receipt_collections(receipt, excluded, remaining, holds):
    excl_counts, hold_counts = {}, {}
    for row in excluded:
        excl_counts[row["reason"]] = excl_counts.get(row["reason"], 0) + 1
    for path in remaining:
        r = _reason_text(holds[path]) if path in holds else "unshipped"
        hold_counts[r] = hold_counts.get(r, 0) + 1
    capped_holds, seen_bulk = {}, {}
    for path, val in holds.items():
        r = _reason_text(val)
        if r in BULK_NOISE_REASONS:
            seen_bulk[r] = seen_bulk.get(r, 0) + 1
            if seen_bulk[r] > 20:
                continue
        capped_holds[path] = val
    capped_rem, rem_bulk = [], {}
    for path in remaining:
        r = _reason_text(holds[path]) if path in holds else "unshipped"
        if r in BULK_NOISE_REASONS:
            rem_bulk[r] = rem_bulk.get(r, 0) + 1
            if rem_bulk[r] > 20:
                continue
        capped_rem.append(path)
    receipt.update(excludedCountsByReason=excl_counts, holdsCountsByReason=hold_counts,
                   remainingTotalCount=len(remaining), holdsTotalCount=len(holds),
                   holds=capped_holds, remainingChanges=capped_rem, excluded=excluded[:100])


def _build_receipt(summary):
    summary = _jsonable(summary or {})
    if not isinstance(summary, dict):
        summary = {}
    receipt = dict(summary)
    compact = bool(receipt.pop("compactReceipt", False))

    excluded = _receipt_excluded(summary)
    remaining = _remaining_items(summary)
    counts, _counts_known = _domain_counts(summary)
    actions = _next_actions(summary, remaining)

    receipt["branch"] = _branch(summary) or None
    receipt["branchUrl"] = _branch_url(summary) or None
    receipt["localSha"] = _local_sha(summary) or None
    receipt["remoteSha"] = _remote_sha(summary) or None
    receipt["domainCounts"] = counts
    receipt["remainingChanges"] = remaining
    receipt["nextActions"] = actions

    holds = summary.get("holds")
    holds_dict = holds if isinstance(holds, dict) else {}
    receipt["holds"] = holds_dict
    receipt["excluded"] = excluded
    receipt["excludedCount"] = _excluded_count(summary, excluded)
    excluded_paths = {row["path"] for row in excluded}
    held_paths = set(holds_dict)
    quarantined = set(_listify(summary.get("quarantined")))
    if not (summary.get("excludedCountsByReason") and "holdsTotalCount" in summary):
        receipt["uniqueScopeCounts"] = {
            "excluded": receipt["excludedCount"] - len(excluded_paths & (held_paths | quarantined)),
            "held": len(held_paths - quarantined),
            "quarantined": len(quarantined),
            "total": receipt["excludedCount"] + len((held_paths | quarantined) - excluded_paths),
        }
    receipt["holdsTotalCount"] = max(len(holds_dict), _int(summary.get("holdsTotalCount"))
                                     if summary.get("holdsCountsByReason") else 0)
    if compact and (len(holds_dict) > 60 or len(remaining) > 60 or len(excluded) > 100):
        _compact_receipt_collections(receipt, excluded, remaining, holds_dict)
    receipt["shipped"] = _int(summary.get("shipped"), 0)
    receipt["stagedThenHeld"] = _int(summary.get("stagedThenHeld"), 0)
    receipt["unstaged"] = _dedup(_listify(summary.get("unstaged")))
    receipt["commitSha"] = summary.get("commitSha")
    receipt["pushed"] = bool(_bool_or_none(summary.get("pushed")))
    receipt["verified"] = _bool_or_none(summary.get("verified"))
    receipt["failedStep"] = summary.get("failedStep")
    receipt["error"] = str(summary.get("error") or "")
    receipt["publicationStatus"] = _publication_status(receipt)
    receipt["outcome"] = _scope_outcome(receipt, receipt["publicationStatus"])
    receipt["atUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    for key in LEGACY_KEYS:
        if key not in receipt:
            receipt[key] = None
    return receipt


def _successful(receipt):
    publication = _publication_status(receipt)
    return (not receipt.get("failedStep") and not receipt.get("error")
            and receipt.get("status") not in {"cancelled", "conflict", "error", "auth-error",
                                              "push-failed", "verify-incomplete"}
            and _scope_outcome(receipt, publication) not in {"receipt-write-failed", "blocked-only", "plan-only"}
            and publication in {"verified-remote", "local-commit-only"})


def _real_push_success(receipt):
    return (_successful(receipt)
            and receipt.get("status") != "noop"
            and receipt.get("pushMode") != "noop"
            and receipt.get("pushed") is True and receipt.get("verified") is True)


def _receipt_paths(receipt_dir=None):
    if receipt_dir is None:
        return LAST_SHIP_JSON, LAST_SUCCESS_JSON, LAST_FAILED_ATTEMPT_JSON
    rel_dir = Path(receipt_dir)
    return (
        rel_dir / "last-ship.json",
        rel_dir / "last-success.json",
        rel_dir / "last-failed-attempt.json",
    )


def _extract_success_snapshot(root, *, receipt_dir=None):
    ship_rel, success_rel, _failed_rel = _receipt_paths(receipt_dir)
    for rel in (success_rel, ship_rel):
        try:
            prior = json.loads((root / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(prior, dict) or not _successful(prior):
            continue
        keys = ("atUtc", "status", "branch", "branchUrl", "commitSha", "localSha", "remoteSha",
                "pushed", "verified", "outcome", "publicationStatus")
        return {key: prior[key] for key in keys if key in prior}
    return None


def _write_json(target, receipt, *, create_only=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                         prefix=target.name + ".", suffix=".tmp", dir=target.parent) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        if create_only:
            try:
                os.link(temporary, target)
            except FileExistsError:
                return False
        else:
            replace_metadata(temporary, target)
            temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return True


def write_ship_receipt(root, summary, *, live_foreign_lock: bool = False, receipt_dir=None):
    """Record the attempt separately from the latest successful ship."""
    root = Path(root)
    ship_rel, success_rel, failed_rel = _receipt_paths(receipt_dir)
    target = root / ship_rel
    receipt = _build_receipt(summary)
    prior_success = _extract_success_snapshot(root, receipt_dir=receipt_dir)
    if _successful(receipt):
        redacted = _redact_value(receipt, root=root)
        real_push = _real_push_success(receipt)
        success_target = root / success_rel
        try:
            if not real_push and not success_target.exists() and prior_success is not None:
                _write_json(success_target, _redact_value(prior_success, root=root), create_only=True)
            _write_json(target, redacted)
            _write_json(success_target, redacted, create_only=not real_push)
        except OSError:
            receipt.update(shipOutcome=receipt["outcome"], outcome="receipt-write-failed",
                           failedStep="report", error="receipt-write-failed")
            try:
                _write_failed_receipt(root, receipt, ship_rel, success_rel, failed_rel,
                                      prior_success, live_foreign_lock)
            except OSError:
                pass  # The caller still receives the original report-write failure.
            raise
        return target

    return _write_failed_receipt(root, receipt, ship_rel, success_rel, failed_rel,
                                 prior_success, live_foreign_lock)


def _write_failed_receipt(root, receipt, ship_rel, success_rel, failed_rel,
                          prior_success, live_foreign_lock):
    target = root / ship_rel
    if prior_success is not None:
        receipt["lastSuccessfulShip"] = prior_success
    redacted = _redact_value(receipt, root=root)
    failed_target = root / failed_rel
    _write_json(failed_target, redacted)
    if live_foreign_lock and target.exists():
        return failed_target
    # Migrate a legacy success before last-ship.json is replaced by a failure.
    success_target = root / success_rel
    if prior_success is not None and not success_target.exists():
        _write_json(success_target, _redact_value(prior_success, root=root), create_only=True)
    return target if _write_json(target, redacted, create_only=live_foreign_lock) else failed_target


__all__ = [
    "LEGACY_KEYS",
    "LAST_SHIP_JSON",
    "LAST_SUCCESS_JSON",
    "LAST_FAILED_ATTEMPT_JSON",
    "MAIN_SHIP_DIR",
    "MAIN_LAST_SHIP_JSON",
    "MAIN_LAST_SUCCESS_JSON",
    "MAIN_LAST_FAILED_ATTEMPT_JSON",
    "UNINSPECTED",
    "redact_text",
    "render_final_summary",
    "print_final_summary",
    "write_ship_receipt",
]
