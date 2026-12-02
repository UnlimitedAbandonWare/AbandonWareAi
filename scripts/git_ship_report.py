#!/usr/bin/env python3
"""Structured Korean final report and receipt writer for git-ship-easy.

Public API:
  render_final_summary(summary) -> str
  print_final_summary(summary, out=print)
  write_ship_receipt(root, summary) -> Path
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

LAST_SHIP_JSON = Path("var") / "git-ship-easy" / "last-ship.json"
REDACTED = "[redacted]"
UNKNOWN = "확인 필요"
NONE = "없음"
NOOP_ACTION = "추가 조치 없음"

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
    r"(?i)(?<![A-Za-z0-9_])(['\"]?(?:authorization|password|passwd|api[_-]?key|"
    r"access[_-]?token|refresh[_-]?token|client[_-]?secret|secret|token)['\"]?)"
    r"\s*[:=]\s*(?:\"(?:[^\"\\\r\n]|\\.)*\"|'(?:[^'\\\r\n]|\\.)*'|[^\s,;\]\}\"']+)")
_SECRET_URL_PARAM_RE = re.compile(
    r"(?i)([?&](?:access_token|token|api[_-]?key|key|signature|sig|password|secret)=)"
    r"[^&#\s]+")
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
    out = _SECRET_ASSIGNMENT_RE.sub(lambda m: m.group(1) + "=" + REDACTED, out)
    out = _SECRET_URL_PARAM_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _URL_USERINFO_RE.sub(lambda m: m.group(1) + REDACTED + "@", out)
    for variant in _root_variants(root):
        out = re.sub(re.escape(variant), "<root>", out, flags=re.IGNORECASE)
    return out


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
    return items


def _excluded_count(summary, items):
    count = _int(summary.get("excludedCount"), len(items))
    return max(count, len(items))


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


def _status_line(summary):
    if not summary:
        return UNKNOWN + " - 입력된 최종 상태가 없습니다."
    failed = _text(summary.get("failedStep"))
    error = redact_text(summary.get("error"))
    commit = _text(summary.get("commitSha"))
    shipped = _int(summary.get("shipped"), 0)
    pushed = summary.get("pushed")
    verified = summary.get("verified")
    if failed or error:
        step = failed or UNKNOWN
        detail = (": " + error) if error else ""
        return "실패 - " + step + " 단계에서 멈췄습니다" + detail
    if summary.get("planOnly"):
        return "미리보기 - 스테이징, 커밋, push 없이 범위를 확인했습니다."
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

    if counts:
        domain_text = ", ".join(
            str(domain) + " " + str(counts[domain]) + "개" for domain in sorted(counts))
    elif counts_known or ("shipped" in summary and _int(summary.get("shipped"), 0) == 0):
        domain_text = NONE
    else:
        domain_text = UNKNOWN

    lines = [
        "최종 반영 보고",
        "1. 최종 결과: " + _status_line(summary),
        "2. 브랜치 URL: " + branch_url,
        "3. 로컬 SHA: " + local_sha,
        "4. 원격 SHA: " + remote_sha,
        "5. 도메인별 파일 수: " + domain_text,
    ]
    if excluded:
        lines.append("6. 제외된 파일/변경과 이유: " + str(excluded_count) + "개")
        for path, reason in excluded[:200]:
            lines.append("  - " + path + " - " + reason)
        if excluded_count > len(excluded):
            lines.append("  - ... 외 " + str(excluded_count - len(excluded)) + "개")
    else:
        lines.append("6. 제외된 파일/변경과 이유: " + NONE)
    if remaining:
        lines.append("7. 남은 미반영 변경: " + str(len(remaining)) + "개")
        holds = _holds(summary)
        lines.extend("  - " + item + (" - " + _reason_text(holds[item]) if item in holds else "")
                     for item in remaining[:200])
    else:
        lines.append("7. 남은 미반영 변경: " + NONE)
    if len(actions) == 1:
        lines.append("8. 다음 행동: " + actions[0])
    else:
        lines.append("8. 다음 행동: " + str(len(actions)) + "개")
        lines.extend("  - " + item for item in actions)
    root = _first(summary, "root", "repoRoot", "repositoryRoot")
    redacted = redact_text("\n".join(lines), root=root)
    return redacted.encode("cp949", errors="backslashreplace").decode("cp949")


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


def write_ship_receipt(root, summary):
    """Write var/git-ship-easy/last-ship.json and return its Path.

    Legacy keys are always present. New normalized fields are additive:
    branch, branchUrl, localSha, remoteSha, domainCounts, remainingChanges,
    nextActions. Every string is redacted before persistence.
    """
    summary = _jsonable(summary or {})
    if not isinstance(summary, dict):
        summary = {}
    receipt = dict(summary)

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
    receipt["holds"] = holds if isinstance(holds, dict) else {}
    receipt["excluded"] = excluded
    receipt["excludedCount"] = _excluded_count(summary, excluded)
    receipt["shipped"] = _int(summary.get("shipped"), 0)
    receipt["stagedThenHeld"] = _int(summary.get("stagedThenHeld"), 0)
    receipt["unstaged"] = _dedup(_listify(summary.get("unstaged")))
    receipt["commitSha"] = summary.get("commitSha")
    receipt["pushed"] = bool(_bool_or_none(summary.get("pushed")))
    receipt["verified"] = _bool_or_none(summary.get("verified"))
    receipt["failedStep"] = summary.get("failedStep")
    receipt["error"] = str(summary.get("error") or "")
    receipt["atUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    for key in LEGACY_KEYS:
        if key not in receipt:
            receipt[key] = None
    redacted = _redact_value(receipt, root=root)

    target = Path(root) / LAST_SHIP_JSON
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(redacted, ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                         prefix=target.name + ".", suffix=".tmp", dir=target.parent) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


__all__ = [
    "LEGACY_KEYS",
    "LAST_SHIP_JSON",
    "redact_text",
    "render_final_summary",
    "print_final_summary",
    "write_ship_receipt",
]
