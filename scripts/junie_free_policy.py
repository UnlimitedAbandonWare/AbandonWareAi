"""Offline admission, child environment, and diagnostics for Junie Lite."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


JUNIE_FREE_TIER = "junie-lite"
POLICY_RECHECK_UNTIL_KST = "2026-12-31T23:59:59+09:00"
OFFICIAL_DOCS_URLS = (
    "https://junie.jetbrains.com/docs/junie-lite.html",
    "https://junie.jetbrains.com/docs/junie-cli-model-selection.html",
    "https://junie.jetbrains.com/docs/environment-variables.html",
    "https://junie.jetbrains.com/docs/parameters.html",
)
BLOCKED_ENV_VARS = frozenset({
    "JUNIE_API_KEY", "JUNIE_OPENAI_API_KEY", "JUNIE_ANTHROPIC_API_KEY",
    "JUNIE_GOOGLE_API_KEY", "JUNIE_GROK_API_KEY", "JUNIE_META_API_KEY",
    "JUNIE_OPENROUTER_API_KEY", "JUNIE_LITELLM_API_KEY", "JUNIE_LITELLM_URL",
    "JUNIE_LLM_PROVIDER", "JUNIE_AUTH_LICENSE", "JUNIE_MODEL", "JUNIE_HOME",
    "JUNIE_MODEL_LOCATIONS", "JUNIE_CONFIG_LOCATION", "JUNIE_AGENT",
    "JUNIE_AGENT_LOCATIONS",
})
BLOCKED_FLAGS = frozenset({
    "--auth", "-a", "--auth-license", "--provider", "--openai-api-key",
    "--anthropic-api-key", "--grok-api-key", "--meta-api-key", "--openrouter-api-key",
    "--google-api-key", "--litellm-url", "--litellm-api-key",
    "--config-location", "--model-location", "--agent", "--agent-location",
    "--trust-project", "--model-default-locations", "--agent-default-location",
    "--config-default-locations", "--mcp-default-locations", "--mcp-location",
    "--extensions-default-location", "--project", "-p",
})
_BYOK_CONFIG_KEYS = frozenset({
    "provider", "byok", "apikey", "api_key", "openai", "anthropic", "google",
    "xai", "grok", "meta", "openrouter", "litellm", "copilot", "baseurl",
    "base_url", "auth", "authlicense", "auth_license", "models", "custommodels",
    "custom_models",
})
_MODEL_CONFIG_KEYS = frozenset({"model", "defaultmodel", "default_model"})


def is_allowed_junie_lite_model(model: object) -> bool:
    """Return True only for exact 'junie-lite' or 'junie-lite/<variant>' identifiers."""
    if not isinstance(model, str):
        return False
    norm = model.strip().lower()
    return norm == JUNIE_FREE_TIER or norm.startswith(JUNIE_FREE_TIER + "/")


def _scan_junie_config_node(node: object) -> str | None:
    if isinstance(node, Mapping):
        for raw_key, value in node.items():
            key_norm = str(raw_key).strip().lower()
            if key_norm in _BYOK_CONFIG_KEYS:
                if value not in (None, "", False, [], {}):
                    return "blocked_junie_config_byok"
            if key_norm in _MODEL_CONFIG_KEYS and isinstance(value, str) and value.strip():
                if not is_allowed_junie_lite_model(value):
                    return "blocked_junie_config_model"
            nested = _scan_junie_config_node(value)
            if nested is not None:
                return nested
    elif isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        for item in node:
            nested = _scan_junie_config_node(item)
            if nested is not None:
                return nested
    return None


def check_junie_config_files(
    project: Path | None = None,
    user_home: Path | None = None,
) -> dict[str, object]:
    """Audit user/project .junie config files without reading auth stores or echoing values."""
    home_dir = Path(os.environ.get("USERPROFILE") or Path.home()) if user_home is None else Path(user_home)
    roots = [home_dir / ".junie"]
    if project is not None:
        roots.append(Path(project) / ".junie")
    checked_paths: list[str] = []
    for junie_dir in roots:
        if not junie_dir.is_dir():
            continue
        for ext_name in ("config.yaml", "config.yml", "config.toml"):
            candidate = junie_dir / ext_name
            if candidate.is_file():
                checked_paths.append(str(candidate))
                try:
                    if candidate.read_text(encoding="utf-8-sig", errors="replace").strip():
                        return {"ok": False, "reason": "blocked_junie_config_format", "checkedPaths": checked_paths}
                except OSError:
                    return {"ok": False, "reason": "blocked_junie_config_format", "checkedPaths": checked_paths}
        for json_name in ("config.json", "models.json"):
            candidate = junie_dir / json_name
            if not candidate.is_file():
                continue
            checked_paths.append(str(candidate))
            if json_name == "models.json":
                return {"ok": False, "reason": "blocked_junie_config_byok", "checkedPaths": checked_paths}
            try:
                raw = candidate.read_text(encoding="utf-8-sig")
            except OSError:
                return {"ok": False, "reason": "unparseable_junie_config", "checkedPaths": checked_paths}
            if not raw.strip():
                continue
            try:
                parsed = json.loads(raw)
            except (ValueError, RecursionError):
                return {"ok": False, "reason": "unparseable_junie_config", "checkedPaths": checked_paths}
            err = _scan_junie_config_node(parsed)
            if err is not None:
                return {"ok": False, "reason": err, "checkedPaths": checked_paths}
    return {"ok": True, "reason": "config_clean", "checkedPaths": checked_paths}
BLOCKED_MODEL_RE = re.compile(
    r"sonnet|opus|fable|gpt-(?:sol|codex|astra|terra|5|6\.[12])|gemini-(?:pro|flash)|"
    r"grok|claude|lightning|ultrafast|cloud|paid|mix\.(?:hard|frontier|normal)",
    re.IGNORECASE,
)

# The published date covers the entire last second in KST.
_RECHECK_EXCLUSIVE = datetime.fromisoformat(POLICY_RECHECK_UNTIL_KST) + timedelta(seconds=1)
_NOTICE = "Junie Lite requires JetBrains account access and is subject to model capacity."


def _blocked_env_name(name: str) -> bool:
    # Keep Windows' case-insensitive semantics on all platforms.
    name = name.upper()
    return name in BLOCKED_ENV_VARS or (name.startswith("JUNIE_") and name.endswith("_API_KEY"))


def sanitized_junie_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy the environment without direct Junie credentials or route overrides."""
    source = os.environ if base_env is None else base_env
    return {name: source[name] for name in source if not _blocked_env_name(name)}


def _blocked_flag(flag: str) -> bool:
    return (
        flag in BLOCKED_FLAGS
        or (flag.startswith("-a") and not flag.startswith("--"))
        or (flag.startswith("--") and flag.endswith("-api-key"))
    )


def _extra_args_reason(args: Sequence[str]) -> str | None:
    for index, arg in enumerate(args):
        option, equals, value = arg.partition("=")
        flag = option.lower()
        if flag == "--" or _blocked_flag(flag):
            return "blocked_cli_option"
        if flag == "--model":
            if not equals:
                value = args[index + 1] if index + 1 < len(args) else ""
            if value != JUNIE_FREE_TIER:
                return "blocked_model_override"
    return None


def check_free_tier_policy(
    requested_tier: str = JUNIE_FREE_TIER,
    model_arg: str = "",
    extra_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    allow_after_expiry: bool = False,
    policy_recheck_kst: str | None = None,
) -> dict[str, object]:
    """Return an admission receipt. On success, launch with its explicit modelArg."""
    source = os.environ if env is None else env
    current = datetime.now(timezone.utc) if now is None else now
    recheck_text = (policy_recheck_kst or POLICY_RECHECK_UNTIL_KST).strip()
    recheck_exclusive: datetime | None = _RECHECK_EXCLUSIVE
    if policy_recheck_kst is not None:
        try:
            parsed_recheck = datetime.fromisoformat(recheck_text)
            if parsed_recheck.utcoffset() is None:
                recheck_exclusive = None
            else:
                recheck_exclusive = parsed_recheck.astimezone(timezone.utc) + timedelta(seconds=1)
        except ValueError:
            recheck_exclusive = None

    reason = "free_tier_allowed"
    if requested_tier != JUNIE_FREE_TIER:
        reason = "blocked_tier"
    elif model_arg not in ("", JUNIE_FREE_TIER):
        reason = "blocked_model"
    elif any(_blocked_env_name(name) for name in source):
        reason = "blocked_environment"
    elif (args_reason := _extra_args_reason(extra_args)) is not None:
        reason = args_reason
    elif current.utcoffset() is None:
        reason = "invalid_policy_time"
    elif recheck_exclusive is None and not allow_after_expiry:
        reason = "policy_recheck_required"
    elif recheck_exclusive is not None and current.astimezone(timezone.utc) >= recheck_exclusive and not allow_after_expiry:
        reason = "policy_recheck_required"

    ok = reason == "free_tier_allowed"
    return {
        "ok": ok,
        "tier": JUNIE_FREE_TIER,
        "modelArg": JUNIE_FREE_TIER if ok else None,
        "observedModel": None,
        "paidFallbackBlocked": True,
        "policyRecheckKst": recheck_text,
        "notice": _NOTICE,
        "reason": reason,
    }


_HTTP_STATUS = r"(?:http(?:/\d+(?:\.\d+)?)?(?:\s+(?:status(?:\s+code)?|error))?|status[ _-]?code|status|code)"
_OUTCOME_PATTERNS = tuple((outcome, re.compile(pattern, re.IGNORECASE | re.MULTILINE))
                          for outcome, pattern in (
    ("AUTH_FAILED_401", rf"\b{_HTTP_STATUS}\s*[:=]?\s*401\b|^\s*401\b|\b401\s+unauthori[sz]ed\b|\bunauthori[sz]ed\b"),
    ("ACCESS_DENIED_403", rf"\b{_HTTP_STATUS}\s*[:=]?\s*403\b|^\s*403\b|\b403\s+forbidden\b|\bforbidden\b|\baccess[ _-]denied\b"),
    ("CAPACITY_EXHAUSTED", r"\bcapacity[ _-](?:limit|exhausted|exceeded|reached)\b|\b(?:out of|at) capacity\b"),
    ("RATE_LIMITED_429", rf"\b{_HTTP_STATUS}\s*[:=]?\s*429\b|^\s*429\b|\btoo many requests\b|\brate[ _-]limit(?:ed|ing)?\b"),
    (
        "HEADLESS_FREE_AUTH_UNSUPPORTED",
        r"\bheadless_free_auth_unsupported\b|"
        r"^(?=.*\b(?:headless|non[ -]interactive)\b)"
        r"(?=.*\b(?:auth\w*|login|account|api[ _-]key)\b)"
        r"(?=.*\b(?:unsupported|not supported|required|requires)\b)",
    ),
    ("AUTH_REQUIRED", r"\bcannot find authorization\b|\bnot (?:logged|signed) in\b|\b(?:auth(?:entication|ori[sz]ation)?|login|sign[ -]in|jetbrains account)[ _-]+required\b"),
    ("TIMEOUT", r"\btimed?[ _-]?out\b|\btime[ _-]?out\b|\bdeadline exceeded\b"),
))
_BILLING_SIGNAL = re.compile(
    r"\bpayment required\b|\b(?:falling|falls|fell) back to (?:a )?paid\b|"
    r"\bpaid[ _-]fallback[ _-](?:enabled|used|attempted)\b",
    re.IGNORECASE,
)
_FAILURE_STATUS = re.compile(
    r"^(?:[45]\d\d|error|fail(?:ed|ure)?|exception|cancel(?:l)?ed|aborted)$", re.IGNORECASE
)


class _DuplicateJsonKeyError(ValueError):
    """Raised when a JSON object repeats a key or canonical billing/status field."""


_COST_KEYS_LOWER = frozenset({"cost", "costusd", "totalcost", "totalcostusd"})
_SENSITIVE_CI_KEYS = frozenset({
    "cost", "costusd", "totalcost", "totalcostusd", "model", "modelid",
    "model_name", "paidfallback", "llmusage", "usage", "error", "errors",
    "status", "statuscode", "httpstatus", "httpstatuscode", "ok", "success", "is_error",
})


def _strict_json_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    seen_lower: set[str] = set()
    for k, v in pairs:
        kl = str(k).strip().lower()
        if k in obj or (kl in _SENSITIVE_CI_KEYS and kl in seen_lower):
            raise _DuplicateJsonKeyError(f"duplicate_json_key:{k}")
        obj[k] = v
        seen_lower.add(kl)
    return obj


_RAW_COST_TOKEN_RE = re.compile(
    r"""(?si)(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)'|(?<![A-Za-z0-9_\\])(cost|costUsd|totalCost|totalCostUsd))\s*:\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)'|([\{\[]|[^\{\}\[\],"'\s]+))|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'"""
)
_RAW_FIELD_KEY_RE = re.compile(
    r"""(?si)(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)'|(?:^|[{,]\s*)(paidFallback|model|modelId|model_name|status|statusCode|httpStatus|httpStatusCode|errors|error|is_error|isError|ok|success))\s*:|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'"""
)


def _extract_value_at(text: str, idx: int) -> str:
    n = len(text)
    while idx < n and text[idx].isspace():
        idx += 1
    if idx >= n:
        return ""
    ch = text[idx]
    if ch in ('"', "'"):
        i = idx + 1
        esc = False
        while i < n:
            c = text[i]
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == ch:
                return text[idx + 1 : i].strip()
            i += 1
        return text[idx:].strip()
    if ch in ("{", "["):
        i = idx
        depth = 0
        in_q: str | None = None
        esc = False
        while i < n:
            c = text[i]
            if in_q is not None:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == in_q:
                    in_q = None
            else:
                if c in ('"', "'"):
                    in_q = c
                elif c in ("{", "["):
                    depth += 1
                elif c in ("}", "]"):
                    depth -= 1
                    if depth == 0:
                        return text[idx : i + 1].strip()
            i += 1
        return text[idx:].strip()
    end = idx
    while end < n and text[end] not in (",", "}", "]", "\r", "\n"):
        end += 1
    return text[idx:end].strip()


_RAW_JSON_TOKEN_RE = re.compile(
    r"""(?s)"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{}\[\]:,]|[^\s{}\[\]:,"']+"""
)


def _has_raw_duplicate_keys(segment: str) -> bool:
    if not segment or not segment.strip():
        return False
    tokens = _RAW_JSON_TOKEN_RE.findall(segment)
    stack: list[dict[str, object]] = []
    n = len(tokens)
    for idx, t in enumerate(tokens):
        if t == "{":
            stack.append({"kind": "obj", "keys": set(), "expect_key": True})
        elif t == "[":
            stack.append({"kind": "arr", "expect_key": False})
        elif t in ("}", "]"):
            if stack:
                stack.pop()
        elif t == ",":
            if stack and stack[-1]["kind"] == "obj":
                stack[-1]["expect_key"] = True
        elif t == ":":
            continue
        elif stack and stack[-1]["kind"] == "obj" and stack[-1]["expect_key"]:
            if idx + 1 < n and tokens[idx + 1] == ":":
                raw_k = t
                if len(raw_k) >= 2 and (
                    (raw_k[0] == '"' and raw_k[-1] == '"') or (raw_k[0] == "'" and raw_k[-1] == "'")
                ):
                    raw_k = raw_k[1:-1]
                k = re.sub(r"\\u([0-9a-fA-F]{4})", lambda u: chr(int(u.group(1), 16)), raw_k).strip().lower()
                keys: set[str] = stack[-1]["keys"]  # type: ignore[assignment]
                if k in keys:
                    return True
                keys.add(k)
                stack[-1]["expect_key"] = False
    return False


def _probe_raw_risk_or_error(segment: str) -> tuple[bool, list[str], bool]:
    if not segment or not segment.strip():
        return False, [], False
    risk = _has_raw_bad_cost(segment) or _has_raw_duplicate_keys(segment)
    diag: list[str] = []
    failed = False
    for m in _RAW_FIELD_KEY_RE.finditer(segment):
        raw_key = m.group(1) or m.group(2) or m.group(3)
        if not raw_key:
            continue
        k = re.sub(r"\\u([0-9a-fA-F]{4})", lambda u: chr(int(u.group(1), 16)), raw_key).strip().lower()
        val = _extract_value_at(segment, m.end())
        if k == "paidfallback" and val.lower() == "true":
            risk = True
        elif k in ("model", "modelid", "model_name") and val and not is_allowed_junie_lite_model(val):
            risk = True
        elif k in ("status", "statuscode", "httpstatus", "httpstatuscode") and val:
            diag.append(f"status: {val}")
            if _FAILURE_STATUS.fullmatch(val.strip()):
                failed = True
        elif k in ("errors", "error") and val and val.lower() not in ("null", "[]", "{}", "false"):
            failed = True
            hm = re.search(r"\b(401|403|429)\b", val)
            if hm:
                diag.append(f"code: {hm.group(1)}")
            diag.append(val[:200])
        elif (k in ("is_error", "iserror") and val.lower() == "true") or (k in ("ok", "success") and val.lower() == "false"):
            failed = True
            diag.append("junie_output_error")
    return risk, diag, failed


def _has_raw_bad_cost(segment: str) -> bool:
    for m in _RAW_COST_TOKEN_RE.finditer(segment):
        raw_key = m.group(1) or m.group(2) or m.group(3)
        if not raw_key:
            continue
        key = re.sub(r"\\u([0-9a-fA-F]{4})", lambda u: chr(int(u.group(1), 16)), raw_key).strip().lower()
        if key not in _COST_KEYS_LOWER:
            continue
        val = (m.group(4) or m.group(5) or m.group(6) or "").strip()
        if not val or val.lower() == "null":
            continue
        if not _parse_exact_zero_cost(val):
            return True
    return False


def _extract_brace_segments_with_unclosed(text: str, max_restarts: int = 64) -> tuple[list[str], list[str]]:
    """Extract balanced {...} segments plus any unclosed outer {... tails truncated before EOF."""
    if not text:
        return [], []
    segments: list[str] = []
    unclosed: list[str] = []
    n = len(text)
    i = 0
    depth = 0
    start = -1
    in_quote: str | None = None
    escaped = False
    restarts = 0
    while i < n:
        ch = text[i]
        if depth > 0:
            if in_quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
            else:
                if ch in ('"', "'"):
                    in_quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        segments.append(text[start : i + 1])
                        start = -1
        else:
            if ch == "{":
                start = i
                depth = 1
                in_quote = None
                escaped = False
        i += 1
        if i == n and depth > 0 and start >= 0 and restarts < max_restarts:
            unclosed.append(text[start:])
            restarts += 1
            i = start + 1
            depth = 0
            start = -1
            in_quote = None
            escaped = False
    return segments, unclosed


def _extract_brace_segments(text: str, max_restarts: int = 64) -> list[str]:
    """Extract balanced {...} segments supporting TUI prefixes (with apostrophes) and pretty-printed JSON."""
    return _extract_brace_segments_with_unclosed(text, max_restarts=max_restarts)[0]


def parse_strict_junie_json(text: str) -> tuple[Mapping | None, bool]:
    """Parse JSON object with Decimal floats and duplicate-key rejection."""
    try:
        doc = json.loads(text, parse_float=Decimal, object_pairs_hook=_strict_json_object_pairs)
    except _DuplicateJsonKeyError:
        return None, True
    except (ValueError, RecursionError):
        return None, False
    return (doc, False) if isinstance(doc, Mapping) else (None, False)


def iter_strict_json_objects(text: str):
    """Yield (doc_or_None, dup_or_raw_risk) across compact, multi-line, or bare-key brace objects."""
    if not text or not text.strip():
        return
    for seg in _extract_brace_segments(text):
        doc, dup = parse_strict_junie_json(seg)
        if dup:
            yield None, True
        elif doc is not None:
            yield doc, False
        elif _has_raw_bad_cost(seg) or _has_raw_duplicate_keys(seg):
            yield None, True


def _json_object(text: str) -> Mapping | None:
    return parse_strict_junie_json(text)[0]


def _error_lines(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for name in ("code", "errorCode", "status", "statusCode", "httpStatus", "httpStatusCode"):
            code = value.get(name)
            if isinstance(code, (int, str)):
                yield f"code: {code}"
        for name in ("message", "type", "reason", "error", "errors", "details", "cause"):
            yield from _error_lines(value.get(name))
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _error_lines(item)
    elif type(value) is int:
        yield f"code: {value}"


def _document_diagnostics(doc: Mapping) -> tuple[list[str], bool]:
    errors = [doc.get(name) for name in ("error", "errors", "errorCode") if doc.get(name)]
    lines = list(_error_lines(errors))
    failed = (
        bool(errors)
        or doc.get("success") is False
        or doc.get("ok") is False
        or doc.get("is_error") is True
        or doc.get("isError") is True
    )
    for name in ("status", "statusCode", "httpStatus", "httpStatusCode"):
        value = doc.get(name)
        if isinstance(value, (str, int)):
            status = str(value)
            lines.append(f"status: {status}")
            failed |= _FAILURE_STATUS.fullmatch(status.strip()) is not None
    if failed:
        lines.extend(_error_lines(doc.get("message")))
    return lines, failed


def _parse_exact_zero_cost(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return False
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        return amount.is_finite() and amount == 0
    except InvalidOperation:
        return False


def _has_invalid_or_positive_cost(scope: Mapping) -> bool:
    for raw_key, val in scope.items():
        if str(raw_key).strip().lower() in _COST_KEYS_LOWER and val is not None:
            if not _parse_exact_zero_cost(val):
                return True
    return False


def _document_billing_risk(doc: Mapping) -> bool:
    usage = doc.get("usage")
    scopes = (doc, usage) if isinstance(usage, Mapping) else (doc,)
    if any(scope.get("paidFallback") is True or _has_invalid_or_positive_cost(scope) for scope in scopes):
        return True
    for key in ("model", "modelId", "model_name"):
        top_model = doc.get(key)
        if isinstance(top_model, str) and top_model.strip() and not is_allowed_junie_lite_model(top_model):
            return True
    llm_usage = doc.get("llmUsage")
    if isinstance(llm_usage, Sequence) and not isinstance(llm_usage, (str, bytes)):
        for entry in llm_usage:
            if not isinstance(entry, Mapping):
                return True
            if _has_invalid_or_positive_cost(entry):
                return True
            if not is_allowed_junie_lite_model(entry.get("model")):
                return True
            if "cost" not in entry or not _parse_exact_zero_cost(entry.get("cost")):
                return True
    elif llm_usage is not None:
        return True
    return False


def validate_junie_execution_telemetry(doc: Mapping | None) -> dict[str, object]:
    """Fail closed if nominal-exit-0 telemetry is missing, lacks zero-cost llmUsage, or has billing risk."""
    if not isinstance(doc, Mapping):
        return {"ok": False, "reason": "missing_json_output", "billingRisk": False}
    if _document_billing_risk(doc):
        return {"ok": False, "reason": "billing_risk_detected", "billingRisk": True}
    llm_usage = doc.get("llmUsage")
    if not isinstance(llm_usage, Sequence) or isinstance(llm_usage, (str, bytes)) or not llm_usage:
        return {"ok": False, "reason": "missing_usage_telemetry", "billingRisk": False}
    for entry in llm_usage:
        if (
            not isinstance(entry, Mapping)
            or not is_allowed_junie_lite_model(entry.get("model"))
            or "cost" not in entry
            or not _parse_exact_zero_cost(entry.get("cost"))
        ):
            return {"ok": False, "reason": "billing_risk_detected", "billingRisk": True}
    telemetry = extract_junie_telemetry(doc)
    return {"ok": True, "reason": "telemetry_verified", "billingRisk": False, **telemetry}


def extract_junie_telemetry(doc: Mapping | None) -> dict[str, object]:
    """Extract sessionId, observedModels, cost, and token totals strictly from Junie JSON output."""
    if not isinstance(doc, Mapping):
        return {
            "sessionId": None,
            "observedModels": [],
            "totalCost": 0.0,
            "calls": 0,
            "inputTokens": 0,
            "outputTokens": 0,
        }
    sid = doc.get("sessionId") or doc.get("session_id") or doc.get("id")
    session_id = sid.strip() if isinstance(sid, str) and sid.strip() else None
    models: list[str] = []
    total_cost = Decimal("0")
    calls = 0
    input_tokens = 0
    output_tokens = 0
    llm_usage = doc.get("llmUsage")
    if isinstance(llm_usage, Sequence) and not isinstance(llm_usage, (str, bytes)):
        for entry in llm_usage:
            if not isinstance(entry, Mapping):
                continue
            model = entry.get("model")
            if isinstance(model, str) and model.strip() and model.strip() not in models:
                models.append(model.strip())
            cost_val = entry.get("cost")
            if not isinstance(cost_val, bool) and isinstance(cost_val, (int, float, str)):
                try:
                    d = Decimal(str(cost_val))
                    if d.is_finite():
                        total_cost += d
                except InvalidOperation:
                    pass
            if isinstance(entry.get("calls"), int) and not isinstance(entry.get("calls"), bool):
                calls += max(0, entry["calls"])
            if isinstance(entry.get("inputTokens"), int) and not isinstance(entry.get("inputTokens"), bool):
                input_tokens += max(0, entry["inputTokens"])
            if isinstance(entry.get("outputTokens"), int) and not isinstance(entry.get("outputTokens"), bool):
                output_tokens += max(0, entry["outputTokens"])
    for key in ("model", "modelId", "model_name"):
        top_m = doc.get(key)
        if isinstance(top_m, str) and top_m.strip() and top_m.strip() not in models:
            models.append(top_m.strip())
    return {
        "sessionId": session_id,
        "observedModels": models,
        "totalCost": float(total_cost),
        "calls": calls,
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
    }


def classify_junie_outcome(
    exit_code: int | None,
    stdout: str,
    stderr: str,
    json_doc: Mapping | None = None,
) -> dict[str, object]:
    """Classify CLI diagnostics without returning raw text or a paid retry route."""
    lines = []
    failed = False
    billing_risk = False
    has_clean_json_doc = isinstance(json_doc, Mapping)
    if has_clean_json_doc:
        diagnostics, doc_failed = _document_diagnostics(json_doc)
        lines.extend(diagnostics)
        failed |= doc_failed
        billing_risk |= _document_billing_risk(json_doc)
    else:
        doc_failed = False

    clean_doc_ok = has_clean_json_doc and not doc_failed and exit_code == 0
    for idx, stream in enumerate((stdout, stderr)):
        if not stream:
            continue
        eval_stream = stream
        if idx == 0 and clean_doc_ok:
            # Drop Junie TUI tool-output gutter lines ("| ...") so inspected repo JSON
            # errors (e.g. validator/router output) do not masquerade as CLI failures.
            eval_stream = "\n".join(
                ln for ln in stream.splitlines() if not ln.lstrip().startswith("| ")
            )
            if not eval_stream.strip():
                continue
        closed_segs, unclosed_tails = _extract_brace_segments_with_unclosed(eval_stream)
        saw_structured = False
        for seg in closed_segs:
            parsed, dup_key = parse_strict_junie_json(seg)
            if dup_key:
                saw_structured = True
                billing_risk = True
                failed = True
                lines.append("duplicate_json_key")
            elif isinstance(parsed, Mapping):
                # When clean_doc_ok is True, ignore non-Junie schema payloads printed in stdout
                # unless they carry billing risk.
                if idx == 0 and clean_doc_ok and ("schema" in parsed or "schemaVersion" in parsed) and not _document_billing_risk(parsed):
                    continue
                saw_structured = True
                diagnostics, s_failed = _document_diagnostics(parsed)
                lines.extend(diagnostics)
                failed |= s_failed
                billing_risk |= _document_billing_risk(parsed)
            else:
                u_risk, u_diag, u_failed = _probe_raw_risk_or_error(seg)
                if u_risk or u_failed:
                    saw_structured = True
                    billing_risk |= u_risk
                    failed |= u_failed
                    lines.extend(u_diag)
        for u_seg in unclosed_tails:
            u_risk, u_diag, u_failed = _probe_raw_risk_or_error(u_seg)
            if u_risk or u_failed:
                saw_structured = True
                billing_risk |= u_risk
                failed |= u_failed
                lines.extend(u_diag)
        if not saw_structured:
            # When --json-output-file produced a valid error-free JSON document with exit 0,
            # stdout holds the TUI/progress transcript and assistant prose (e.g. "Forbidden operations");
            # do not false-positive prose keywords as HTTP 401/403/429 transport failures.
            if idx == 0 and clean_doc_ok:
                continue
            lines.append(eval_stream)
    if exit_code in (401, 403, 429):
        lines.append(f"code: {exit_code}")

    diagnostics = "\n".join(lines)
    billing_risk |= _BILLING_SIGNAL.search(diagnostics) is not None
    outcome = next((name for name, pattern in _OUTCOME_PATTERNS if pattern.search(diagnostics)), None)
    if outcome is None:
        if exit_code in (None, 124):
            outcome = "TIMEOUT"
        elif exit_code != 0 or failed or billing_risk:
            outcome = "EXECUTION_FAILED"
        else:
            outcome = "OK"
    summary = "billing_risk_detected" if billing_risk else outcome.lower()
    return {
        "outcome": outcome,
        "retrySafe": outcome == "TIMEOUT" and not billing_risk,
        "billingRisk": billing_risk,
        "summaryReason": summary,
    }


_REDACTED = "[REDACTED]"
_SENSITIVE_NAME = (
    r"(?:[\w-]+[_-])?(?:api[_-]?key|token|secret|password|passwd|pwd)"
    r"|auth(?:[_-]license|ori[sz]ation)?|(?:proxy[_-])?authorization"
    r"|(?:set[_-])?cookie|(?:junie[_-])?litellm[_-]url"
)
_SECRET_VALUE = (
    r"""(?P<value>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|"""
    r"""(?:Bearer|Basic)[ \t]+[^\s,;}\]"')]+|[^\s,;}\]"']+)"""
)
_SECRET_ASSIGNMENT = re.compile(
    rf"""(?P<prefix>(?<![\w-])["']?(?:{_SENSITIVE_NAME}|JUNIE_AUTH_LICENSE)["']?\s*[:=]\s*)"""
    + _SECRET_VALUE,
    re.IGNORECASE,
)
_SECRET_FLAG = re.compile(
    r"(?P<prefix>(?<![\w-])(?:--(?:auth(?:-license)?|[\w-]*api-key|litellm-url)"
    r"(?:=|[ \t]+)|-a(?:=|[ \t]+)?))" + _SECRET_VALUE,
    re.IGNORECASE,
)
_SECRET_HEADER = re.compile(
    r"(?im)^([ \t]*(?:authorization|proxy-authorization|cookie|set-cookie)[ \t]*:[ \t]*)[^\r\n]+"
)
_URL_CREDENTIAL = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s\"'<>@]+:[^/\s\"'<>@]+@")
_INLINE_TOKEN = re.compile(
    r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]+={0,3}"
    r"|\b(?:perm|sk|ghp)[-_][A-Za-z0-9_-]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
)


def _redact_value(match: re.Match) -> str:
    value = match.group("value")
    quote = value[0] if value[0] in "\"'" else ""
    return f"{match.group('prefix')}{quote}{_REDACTED}{quote}"


def redact_junie_text(text: str) -> str:
    """Mask common Junie credential forms while keeping diagnostic context."""
    text = _SECRET_HEADER.sub(r"\g<1>" + _REDACTED, text)
    text = _SECRET_FLAG.sub(_redact_value, text)
    text = _SECRET_ASSIGNMENT.sub(_redact_value, text)
    text = _URL_CREDENTIAL.sub(r"\g<1>" + _REDACTED + "@", text)
    return _INLINE_TOKEN.sub(_REDACTED, text)
