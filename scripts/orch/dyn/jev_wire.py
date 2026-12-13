#!/usr/bin/env python3
"""Wire client, request builder/guard, and Bayesian-prior fusion for dynamic JEV orchestration.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, ZDR-omitted and fail-closed on live spend.
"""
from __future__ import annotations

import json, math, os, re, sys, time, uuid
import urllib.error, urllib.parse, urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts import jev_campaign_budget, jev_payload_guard, jev_probabilistic_blend, jev_probabilistic_mixin  # noqa: E402
from scripts.apikit import jev_ledger  # noqa: E402
from scripts.orch.contracts import (  # noqa: E402
    JEV_ALLOWED_GATEWAY_PROVIDERS, JEV_MODEL_ID, JEV_MODES, JEV_QUESTION_IDS,
    JevDecisionResult, JevQuestionSpec, clamp, priority_to_int, validate_jev_request_wire,
)

DEFAULT_LIVE_ENDPOINT = "https://ai-gateway.vercel.sh/v1/evaluate"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
NO_RETRY_STATUSES = frozenset({401, 402, 403, 429})
JEV_MODEL_ALIASES = frozenset({
    JEV_MODEL_ID,
    "typesafe-ai/jev-1.13.0",
    "typesafe-ai/jev-1.14.0",
    "jev-1.13.0",
    "jev-1.14.0",
})
PROB_SUM_TOL = 1e-6
_MAX_RESPONSE_BYTES = 262_144

_ORCH_QUESTION_TEMPLATES: dict[str, tuple[str, dict[str, str]]] = {
    "route_strategy": ("Select highest-EV execution route strategy.", {
        "DEVIN_WORKER": "swe-2-1-max Devin workers", "CODEX_SOL": "Codex SOL 6.2 audit/core",
        "HYBRID_PARTY": "Multi-stage party", "LOCAL_HARNESS": "Focused local test harness",
    }),
    "task_success_likelihood": ("Estimate first-pass completion likelihood.", {"HIGH": "High >=0.75", "MEDIUM": "Moderate 0.45-0.75", "LOW": "Low <0.45"}),
    "parallel_vs_sequential": ("Choose execution concurrency mode.", {"SINGLE_AGENT": "Single agent", "PARALLEL_WAVE": "Concurrent wave", "STAGGERED_BATCH": "Staggered batch", "SEQUENTIAL_CHAIN": "Sequential chain"}),
    "swap_or_keep": ("Decide whether an active worker continues, resets, or escalates.", {"KEEP": "Continue worker", "SWAP_RESET": "Respawn fresh", "ESCALATE_SOL": "Escalate to SOL 6.2"}),
    "loadout_selection": ("Pick minimal tailored skill/MCP/verify loadout.", {"MINIMAL_FOCUSED": "Minimal read+verify", "STANDARD_PARTY": "Standard loadout", "FULL_SUPPORT": "Full pre-support+verify"}),
    "priority_recalibration": ("Recalibrate queue priority by blocker pressure.", {"KEEP_PRIORITY": "Maintain tier", "PROMOTE": "Promote blocker", "DEFER": "Defer behind unblocked"}),
}

_UTILITY_WEIGHTS: dict[str, dict[str, float]] = {
    "route_strategy": {"HYBRID_PARTY": 0.90, "CODEX_SOL": 0.85, "DEVIN_WORKER": 0.80, "LOCAL_HARNESS": 0.70},
    "task_success_likelihood": {"HIGH": 0.92, "MEDIUM": 0.60, "LOW": 0.22},
    "parallel_vs_sequential": {"PARALLEL_WAVE": 0.90, "STAGGERED_BATCH": 0.82, "SINGLE_AGENT": 0.68, "SEQUENTIAL_CHAIN": 0.58},
    "swap_or_keep": {"KEEP": 0.78, "SWAP_RESET": 0.72, "ESCALATE_SOL": 0.65},
    "loadout_selection": {"MINIMAL_FOCUSED": 0.85, "STANDARD_PARTY": 0.80, "FULL_SUPPORT": 0.74},
    "priority_recalibration": {"PROMOTE": 0.90, "KEEP_PRIORITY": 0.75, "DEFER": 0.45},
}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def default_orchestration_questions(include_swap: bool = False) -> list[JevQuestionSpec]:
    """Return canonical JevQuestionSpec objects for orchestration decisions."""
    ids = [q for q in JEV_QUESTION_IDS if include_swap or q != "swap_or_keep"]
    return [JevQuestionSpec(qid, "choice", _ORCH_QUESTION_TEMPLATES[qid][0], dict(_ORCH_QUESTION_TEMPLATES[qid][1])) for qid in ids]


_SENSITIVE_KEY_RE = re.compile(
    r"(secret|password|passwd|api_?key|authorization|bearer|cookie|private_?key|"
    r"auth_?header|credential|^token$|_token$|auth_?token|access_?token|refresh_?token|id_?token|session_?token)",
    re.I,
)
_QVAL_PAT = r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|(?!Authorization\s*[:=]|Bearer\b)\S+)"
_BEARER_VALUE_RE = re.compile(rf"(?i)\bBearer[ \t]+{_QVAL_PAT}")
_AUTH_HDR_RE = re.compile(rf"(?i)\bAuthorization[ \t]*[:=][ \t]*(?:(?:Bearer|Basic|Token|ApiKey)[ \t]+)?(?:{_QVAL_PAT})?")
_SK_LOOSE_RE = re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{6,}")


def _redact_string(text: str) -> str:
    cleaned = _AUTH_HDR_RE.sub("[REDACTED]", text)
    cleaned = _BEARER_VALUE_RE.sub("[REDACTED]", cleaned)
    cleaned = _SK_LOOSE_RE.sub("[REDACTED]", cleaned)
    for _, pat in jev_payload_guard.SECRET_KINDS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    for pat in (jev_payload_guard.EMAIL, jev_payload_guard.PHONE, jev_payload_guard.RRN):
        cleaned = pat.sub("[REDACTED]", cleaned)
    for m in jev_payload_guard.DIGITS.finditer(cleaned):
        if jev_payload_guard._luhn(m.group(0)):
            cleaned = cleaned.replace(m.group(0), "[REDACTED]")
    return cleaned


def _redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): _redact_value(v) for k, v in value.items()
            if str(k).lower() not in jev_payload_guard.FORBIDDEN_KEYS
            and not _SENSITIVE_KEY_RE.search(str(k))
            and not any(t in str(k).lower() for t in ("zdr", "zerodata", "zero_data", "zero-data"))
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value if isinstance(value, (int, float, bool)) or value is None else _redact_string(str(value))


def build_orch_jev_request(state: dict[str, Any], questions: list[JevQuestionSpec]) -> dict[str, Any]:
    """Build and guard a /v1/evaluate request using contracts + jev_payload_guard."""
    if not isinstance(state, dict):
        raise ValueError("state_must_be_dict")
    if not questions:
        raise ValueError("questions_missing")
    payload: dict[str, Any] = {
        "model": JEV_MODEL_ID,
        "state": _redact_value(state),
        "questions": {q.question_id: q.to_wire() for q in questions},
        "providerOptions": {"gateway": {"only": list(JEV_ALLOWED_GATEWAY_PROVIDERS)}},
    }
    ok, reason = validate_jev_request_wire(payload)
    if not ok:
        raise ValueError(f"wire_contract_rejected:{reason}")
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    violations = [v for v in jev_payload_guard.inspect(payload, len(raw_bytes)) if v.get("kind") != "synthetic-marker"]
    if violations:
        raise ValueError("payload_guard_rejected:" + ",".join(str(v.get("kind")) for v in violations))
    return payload


def _candidates_for(q: JevQuestionSpec) -> list[str]:
    if q.criteria:
        return list(q.criteria.keys())
    return list(_ORCH_QUESTION_TEMPLATES[q.question_id][1].keys()) if q.question_id in _ORCH_QUESTION_TEMPLATES else ["OPTION_A", "OPTION_B"]


def _bump(scores: dict[str, float], key: str, delta: float) -> None:
    if key in scores:
        scores[key] += delta


def _feature_logits(qid: str, candidates: list[str], state: dict[str, Any]) -> list[float]:
    s = {c: 0.0 for c in candidates}
    tc, acc = str(state.get("task_class") or "").lower(), str(state.get("access") or "read-only").lower()
    prio, fails = priority_to_int(state.get("priority"), 2), int(state.get("repeated_failures") or 0)
    hot = bool(state.get("hot_loop") or state.get("error_loop"))
    stall, slots = float(state.get("stall_sec") or 0.0), int(state.get("free_slots") or 4)
    deps, n_paths = int(state.get("depends_on_count") or 0), int(state.get("n_allowed_paths") or 0)
    p_acc = clamp(float(state.get("posterior_accept_mean", 0.65)), 0.05, 0.95)
    if qid == "route_strategy":
        _bump(s, "CODEX_SOL", 1.6 if tc in ("java_core_edit", "orch_core_edit") else 0.0)
        _bump(s, "HYBRID_PARTY", 1.3 if n_paths >= 3 else 0.0)
        _bump(s, "DEVIN_WORKER", 1.0 if acc.startswith("read") else 0.0)
        _bump(s, "LOCAL_HARNESS", 0.9 if "test" in tc else 0.0)
    elif qid == "task_success_likelihood":
        _bump(s, "HIGH", 2.0 * (p_acc - 0.5) - 0.8 * fails - (1.2 if hot else 0.0))
        _bump(s, "MEDIUM", 0.5)
        _bump(s, "LOW", 0.9 * fails + (1.4 if hot else 0.0))
    elif qid == "parallel_vs_sequential":
        _bump(s, "SEQUENTIAL_CHAIN" if deps > 0 else ("PARALLEL_WAVE" if slots >= 4 else "STAGGERED_BATCH"), 1.3)
    elif qid == "swap_or_keep":
        _bump(s, "SWAP_RESET", 1.5 if (hot or stall > 300.0) else 0.0)
        _bump(s, "ESCALATE_SOL", 1.7 if fails >= 2 else 0.0)
        _bump(s, "KEEP", 1.3 if (not hot and fails == 0) else 0.0)
    elif qid == "loadout_selection":
        _bump(s, "FULL_SUPPORT" if (prio == 0 or tc in ("java_core_edit", "orch_core_edit")) else "MINIMAL_FOCUSED", 1.2)
    elif qid == "priority_recalibration":
        _bump(s, "PROMOTE" if prio <= 1 else ("DEFER" if fails >= 3 else "KEEP_PRIORITY"), 1.0)
    return [s[c] for c in candidates]


def _empirical_prior(qid: str, candidates: list[str], state: dict[str, Any]) -> dict[str, float]:
    explicit = (state.get("priors") or {}).get(qid) if isinstance(state.get("priors"), dict) else None
    if isinstance(explicit, dict):
        vals = [max(1e-6, float(explicit.get(c, 1e-6))) for c in candidates]
        total = math.fsum(vals) or 1.0
        return {c: v / total for c, v in zip(candidates, vals)}
    accept_mean = clamp(float(state.get("posterior_accept_mean", 0.6)), 0.05, 0.95)
    cooldown = clamp(float(state.get("cooldown_survival", 0.8)), 0.05, 0.95)
    logits = [0.0] * len(candidates)
    for idx, name in enumerate(candidates):
        if qid == "task_success_likelihood":
            logits[idx] = 1.5 * accept_mean if name == "HIGH" else (0.4 if name == "MEDIUM" else 1.2 * (1.0 - accept_mean))
        elif qid == "parallel_vs_sequential" and name in ("STAGGERED_BATCH", "PARALLEL_WAVE"):
            logits[idx] = 0.7 * (1.0 - cooldown) + 0.3 if name == "STAGGERED_BATCH" else 0.9 * cooldown
        elif idx == 0:
            logits[idx] = 0.1
    return dict(zip(candidates, jev_probabilistic_mixin.softmax(logits, temperature=1.0)))


def _fuse_probabilities(
    candidates: list[str], raw_probs: dict[str, float], prior_probs: dict[str, float],
    raw_weight: float = 0.70, blend_ratio: float = 1.0,
) -> dict[str, float]:
    """Fuse JEV likelihoods with empirical priors via probabilistic mixin + blend."""
    logits = [
        raw_weight * math.log(max(raw_probs.get(c, 0.0), 1e-6)) + (1.0 - raw_weight) * math.log(max(prior_probs.get(c, 0.0), 1e-6))
        for c in candidates
    ]
    fused = jev_probabilistic_mixin.softmax(logits, temperature=1.0)
    blended = jev_probabilistic_blend.blend_distribution(fused, max(range(len(candidates)), key=lambda i: fused[i]), blend_ratio)
    total = math.fsum(blended) or 1.0
    return {c: round(v / total, 8) for c, v in zip(candidates, blended)}


def _expected_utility(qid: str, probs: dict[str, float]) -> float:
    weights = _UTILITY_WEIGHTS.get(qid, {})
    return round(math.fsum(p * weights.get(c, 0.5) for c, p in probs.items()), 6)


def _is_loopback_url(endpoint: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(endpoint)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in LOOPBACK_HOSTS and parsed.port is not None


def _parse_cost_usd(payload: dict[str, Any]) -> float | None:
    meta = payload.get("providerMetadata")
    gw = meta.get("gateway") if isinstance(meta, dict) else None
    raw = gw.get("cost") if isinstance(gw, dict) else (payload["gateway"].get("cost") if isinstance(payload.get("gateway"), dict) else None)
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return val if math.isfinite(val) and val >= 0.0 else None
    except ValueError:
        return None


def _parse_usage(payload: dict[str, Any]) -> dict[str, int]:
    usage = payload.get("usage")
    return {k: usage[k] for k in ("inputTokens", "outputTokens") if isinstance(usage, dict) and isinstance(usage.get(k), int) and not isinstance(usage.get(k), bool)}


def _classify_http_error(status: int, raw_body: bytes) -> tuple[str, str]:
    text = raw_body.decode("utf-8", errors="replace").lower()
    if status == 401:
        return "error", "http_401:auth_invalid"
    if status == 402:
        return "blocked", "http_402:billing_blocked"
    if status == 403:
        is_plan = any(tok in text for tok in ("plan_gate", "zdr", "upgrade your plan", "hobby"))
        return "blocked", "http_403:plan_gate" if is_plan else "http_403:permission_denied"
    if status == 429:
        return "error", "http_429:rate_limited"
    return "error", f"http_{status}:upstream_error" if status >= 500 else f"http_{status}:bad_request"


def _error_results(questions: list[JevQuestionSpec], mode: str, verdict: str, reason: str, latency_ms: float = 0.0) -> dict[str, JevDecisionResult]:
    return {q.question_id: JevDecisionResult(q.question_id, mode, verdict, latency_ms=round(latency_ms, 3), reason=reason) for q in questions}


def _validate_probs_dict(probs_raw: Any) -> tuple[dict[str, float] | None, str | None]:
    if not isinstance(probs_raw, dict) or not probs_raw:
        return None, "invalid_answer_shape"
    probs: dict[str, float] = {}
    for key, val in probs_raw.items():
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            return None, "invalid_prob_value"
        fval = float(val)
        if not 0.0 <= fval <= 1.0:
            return None, "prob_out_of_range"
        probs[str(key)] = fval
    if abs(math.fsum(probs.values()) - 1.0) > PROB_SUM_TOL:
        return None, "invalid_prob_sum"
    return probs, None


def _parse_answer_entry(
    q: JevQuestionSpec, ans: Any, state: dict[str, Any], mode: str,
    cost_usd: float | None, usage: dict[str, int], latency_ms: float,
) -> JevDecisionResult:
    def _bad(reason: str) -> JevDecisionResult:
        return JevDecisionResult(q.question_id, mode, "invalid_response", latency_ms=latency_ms, reason=reason)
    if not isinstance(ans, dict):
        return _bad("answer_missing")
    choice = ans.get("choice")
    if not isinstance(choice, str) or not choice:
        return _bad("invalid_answer_shape")
    if q.criteria and choice not in q.criteria:
        return _bad("choice_outside_criteria")
    probs, prob_err = _validate_probs_dict(ans.get("probabilities"))
    if prob_err or probs is None:
        return _bad(prob_err or "invalid_prob")
    if q.criteria and any(k not in q.criteria for k in probs):
        return _bad("probabilities_outside_criteria")
    prob = ans.get("probability")
    if prob is not None:
        if isinstance(prob, bool) or not isinstance(prob, (int, float)) or not math.isfinite(float(prob)):
            return _bad("invalid_prob_scalar")
        prob_f = float(prob)
        if choice in probs and abs(prob_f - probs[choice]) > PROB_SUM_TOL:
            return _bad("probability_mismatch")
    else:
        prob_f = probs.get(choice, 0.0)
    cands = list(probs.keys())
    calibrated = _fuse_probabilities(cands, probs, _empirical_prior(q.question_id, cands, state))
    return JevDecisionResult(
        q.question_id, mode, "ok", choice, prob_f, probs, calibrated,
        _expected_utility(q.question_id, calibrated), cost_usd, dict(usage), round(latency_ms, 3), "ok",
    )


class JevOrchClient:
    """Strict mode-gated client for dynamic JEV party orchestration decisions."""

    def __init__(self, mode: str = "local_calibrated", endpoint: str | None = None,
                 allow_loopback: bool = True, timeout_sec: float = 5.0) -> None:
        if mode not in JEV_MODES:
            raise ValueError(f"unsupported_jev_mode:{mode}")
        if timeout_sec <= 0:
            raise ValueError("timeout_sec_must_be_positive")
        if mode == "loopback" and endpoint is not None and not _is_loopback_url(endpoint):
            raise ValueError("loopback_mode_requires_loopback_endpoint")
        self.mode = mode
        self.endpoint = endpoint or (DEFAULT_LIVE_ENDPOINT if mode == "live" else None)
        self.allow_loopback = bool(allow_loopback)
        self.timeout_sec = float(timeout_sec)
        self._disabled_reason: str | None = None
        self._mixer = jev_probabilistic_mixin.JevProbabilisticMixin()

    def evaluate(self, state: dict[str, Any], questions: list[JevQuestionSpec], *,
                 session_id: str | None = None, campaign_id: str | None = None,
                 allow_live_spend: bool = False) -> dict[str, JevDecisionResult]:
        if not questions:
            return {}
        if self.mode == "off":
            return self._eval_off(questions)
        if self.mode == "local_calibrated":
            return self._eval_local_calibrated(state, questions)
        if self.mode == "loopback":
            return self._eval_loopback(state, questions)
        return self._eval_live(state, questions, session_id=session_id, campaign_id=campaign_id, allow_live_spend=allow_live_spend)

    def _eval_off(self, questions: list[JevQuestionSpec]) -> dict[str, JevDecisionResult]:
        out: dict[str, JevDecisionResult] = {}
        for q in questions:
            cands = _candidates_for(q)
            probs = dict(zip(cands, jev_probabilistic_blend.blend_distribution([1.0 / len(cands)] * len(cands), 0, 0.0)))
            out[q.question_id] = JevDecisionResult(q.question_id, "off", "ok", cands[0], 1.0, probs, dict(probs), _expected_utility(q.question_id, probs), reason="mode_off_baseline")
        return out

    def _eval_local_calibrated(self, state: dict[str, Any], questions: list[JevQuestionSpec]) -> dict[str, JevDecisionResult]:
        t0, clean_state = time.monotonic(), build_orch_jev_request(state, questions)["state"]
        out: dict[str, JevDecisionResult] = {}
        for q in questions:
            cands = _candidates_for(q)
            raw_probs = dict(zip(cands, jev_probabilistic_mixin.softmax(_feature_logits(q.question_id, cands, clean_state), 1.0)))
            calibrated = _fuse_probabilities(cands, raw_probs, _empirical_prior(q.question_id, cands, clean_state))
            choice = self._mixer.sample_choice(cands, [calibrated[c] for c in cands], temperature=0.0, blend_ratio=0.0)
            prob = calibrated[choice]
            reason = "local_calibrated" if jev_probabilistic_mixin.evaluate_gate(prob, 0.5) == "FOCUS" else "local_calibrated_low_conf"
            out[q.question_id] = JevDecisionResult(q.question_id, "local_calibrated", "ok", choice, prob, raw_probs, calibrated, _expected_utility(q.question_id, calibrated), latency_ms=round((time.monotonic() - t0) * 1000.0, 3), reason=reason)
        return out

    def _post_json(self, url: str, body_bytes: bytes, api_key: str | None = None) -> tuple[int | None, bytes, str | None]:
        """Execute one HTTP POST without proxy or redirects (zero retries)."""
        headers = {"Content-Type": "application/json; charset=utf-8", **({"Authorization": f"Bearer {api_key}"} if api_key else {})}
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        try:
            with opener.open(req, timeout=self.timeout_sec) as resp:
                return int(resp.status), resp.read(_MAX_RESPONSE_BYTES), None
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read(4096) if exc.fp is not None else b"", None
        except TimeoutError:
            return None, b"", "timeout"
        except urllib.error.URLError as exc:
            is_to = isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason).lower()
            return None, b"", "timeout" if is_to else "network_error"
        except OSError:
            return None, b"", "network_error"

    def _parse_http_results(self, mode: str, questions: list[JevQuestionSpec], state: dict[str, Any],
                            status: int | None, resp_bytes: bytes, err: str | None, latency_ms: float) -> dict[str, JevDecisionResult]:
        if err is not None or status is None:
            return _error_results(questions, mode, "error", err or "network_error", latency_ms)
        if status != 200:
            verdict, reason = _classify_http_error(status, resp_bytes)
            return _error_results(questions, mode, verdict, reason, latency_ms)
        try:
            parsed = json.loads(resp_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error_results(questions, mode, "invalid_response", "invalid_json", latency_ms)
        if not isinstance(parsed, dict) or str(parsed.get("model") or "") not in JEV_MODEL_ALIASES:
            return _error_results(questions, mode, "invalid_response", "wrong_model", latency_ms)
        answers = parsed.get("answers")
        if not isinstance(answers, dict):
            return _error_results(questions, mode, "invalid_response", "answers_missing", latency_ms)
        cost_usd, usage = _parse_cost_usd(parsed), _parse_usage(parsed)
        return {q.question_id: _parse_answer_entry(q, answers.get(q.question_id), state, mode, cost_usd, usage, latency_ms) for q in questions}

    def _eval_loopback(self, state: dict[str, Any], questions: list[JevQuestionSpec]) -> dict[str, JevDecisionResult]:
        if not self.allow_loopback:
            return _error_results(questions, "loopback", "blocked", "loopback_disabled")
        if not self.endpoint or not _is_loopback_url(self.endpoint):
            return _error_results(questions, "loopback", "blocked", "loopback_endpoint_required")
        req = build_orch_jev_request(state, questions)
        raw_bytes = json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        t0 = time.monotonic()
        status, resp_bytes, err = self._post_json(self.endpoint, raw_bytes)
        return self._parse_http_results("loopback", questions, req["state"], status, resp_bytes, err, (time.monotonic() - t0) * 1000.0)

    def _eval_live(self, state: dict[str, Any], questions: list[JevQuestionSpec], *,
                   session_id: str | None, campaign_id: str | None, allow_live_spend: bool) -> dict[str, JevDecisionResult]:
        if self._disabled_reason:
            return _error_results(questions, "live", "blocked", self._disabled_reason)
        if not allow_live_spend:
            return _error_results(questions, "live", "blocked", "live_spend_not_allowed")
        if str(os.environ.get("AWX_DEVTOOL_JEV_BLOCK") or "").strip() == "1" and str(os.environ.get("AWX_PRODUCT_SPRING_OWNED") or "").strip() != "1":
            return _error_results(questions, "live", "blocked", "developer_tool_jev_forbidden")
        if os.environ.get("AWX_JEV_ALLOW_LIVE") != "1":
            return _error_results(questions, "live", "blocked", "env_live_flag_missing")
        endpoint = self.endpoint or DEFAULT_LIVE_ENDPOINT
        parsed_ep = urllib.parse.urlsplit(endpoint)
        if parsed_ep.scheme != "https" or (parsed_ep.hostname or "").lower() != jev_ledger.GATEWAY_HOST:
            return _error_results(questions, "live", "blocked", "invalid_live_gateway_host")
        env_view = {**os.environ, "AWX_AGENT_SESSION": session_id} if session_id else dict(os.environ)
        if (ledger_refusal := jev_ledger.gate(jev_ledger.GATEWAY_HOST, env=env_view)) is not None:
            return _error_results(questions, "live", "blocked", f"ledger_gate:{ledger_refusal}")
        if not campaign_id:
            return _error_results(questions, "live", "blocked", "campaign_id_missing")
        if (preflight_err := jev_campaign_budget.preflight(campaign_id)) is not None:
            return _error_results(questions, "live", "blocked", f"budget_preflight:{preflight_err}")
        call_id = f"jev-orch-{uuid.uuid4().hex[:12]}"
        res_out = jev_campaign_budget.reserve(campaign_id, call_id, Decimal(str(jev_ledger.RESERVED_USD)), provider="jev", model=JEV_MODEL_ID)
        if not res_out.get("ok"):
            return _error_results(questions, "live", "blocked", f"budget_reserve:{res_out.get('reason')}")
        return self._dispatch_live(endpoint, state, questions, session_id=env_view.get("AWX_AGENT_SESSION"), campaign_id=campaign_id, call_id=call_id)

    def _dispatch_live(self, endpoint: str, state: dict[str, Any], questions: list[JevQuestionSpec], *,
                       session_id: str | None, campaign_id: str, call_id: str) -> dict[str, JevDecisionResult]:
        api_key = (os.environ.get("AI_GATEWAY_API_KEY") or "").strip()
        if not api_key:
            jev_campaign_budget.release_undispatched(campaign_id, call_id, "missing-api-key")
            return _error_results(questions, "live", "blocked", "missing_api_key")
        try:
            req = build_orch_jev_request(state, questions)
        except ValueError as exc:
            jev_campaign_budget.release_undispatched(campaign_id, call_id, "request-guard-rejected")
            return _error_results(questions, "live", "blocked", str(exc))
        raw_bytes = json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        md = jev_campaign_budget.mark_dispatched(campaign_id, call_id)
        if not isinstance(md, dict) or not md.get("ok") or md.get("noop"):
            jev_campaign_budget.release_undispatched(campaign_id, call_id, "dispatch-refused")
            return _error_results(questions, "live", "blocked", f"budget_dispatch:{(md or {}).get('reason') or 'refused'}")
        t0 = time.monotonic()
        status, resp_bytes, err = self._post_json(endpoint, raw_bytes, api_key=api_key)
        results = self._parse_http_results("live", questions, req["state"], status, resp_bytes, err, (time.monotonic() - t0) * 1000.0)
        first = next(iter(results.values()))
        jev_ledger.append(jev_ledger.new_entry(session=session_id, purpose="orch-dyn-jev", caller="jev_wire.py", http_status=status, reason=err or first.reason, usage=first.usage, cost=first.cost_usd))
        if status in NO_RETRY_STATUSES:
            self._disabled_reason = f"no_retry:{first.reason}"
            if first.cost_usd is not None:
                jev_campaign_budget.settle(campaign_id, call_id, f"{first.cost_usd:.10f}")
            else:
                jev_campaign_budget.hold_unknown(campaign_id, call_id, first.reason)
        elif err == "timeout" or status is None:
            jev_campaign_budget.hold_unknown(campaign_id, call_id, "timeout")
        elif first.cost_usd is not None:
            jev_campaign_budget.settle(campaign_id, call_id, f"{first.cost_usd:.10f}")
        else:
            jev_campaign_budget.hold_unknown(campaign_id, call_id, "abandoned")
        return results
