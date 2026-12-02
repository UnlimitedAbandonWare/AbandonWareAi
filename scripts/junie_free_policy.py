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
    "--extensions-default-location",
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


def _json_object(text: str) -> Mapping | None:
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, Mapping) else None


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
    failed = bool(errors) or doc.get("success") is False or doc.get("ok") is False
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
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return False
    try:
        amount = Decimal(str(value).strip())
        return amount.is_finite() and amount == 0
    except InvalidOperation:
        return False


def _has_invalid_or_positive_cost(scope: Mapping) -> bool:
    for name in ("cost", "costUsd", "totalCost", "totalCostUsd"):
        if name in scope and scope.get(name) is not None:
            if not _parse_exact_zero_cost(scope.get(name)):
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
        parsed = _json_object(stream)
        if parsed is None:
            # When --json-output-file produced a valid error-free JSON document with exit 0,
            # stdout holds the TUI/progress transcript and assistant prose (e.g. "Forbidden operations");
            # do not false-positive prose keywords as HTTP 401/403/429 transport failures.
            if idx == 0 and clean_doc_ok:
                continue
            lines.append(stream)
        else:
            diagnostics, s_failed = _document_diagnostics(parsed)
            lines.extend(diagnostics)
            failed |= s_failed
            billing_risk |= _document_billing_risk(parsed)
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
