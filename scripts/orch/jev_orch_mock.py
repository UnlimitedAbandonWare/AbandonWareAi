#!/usr/bin/env python3
"""Loopback-only JEV /v1/evaluate mock for multi-question orchestration tests.

The server binds strictly to 127.0.0.1. Request bodies are parsed only long
enough to shape the synthetic response and are then discarded; retained
metadata is limited to byte counts, question ids, path, status, ZDR-key
presence, and whether an Authorization header existed. It never calls Vercel.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.orch.contracts import JEV_MODEL_ID, JEV_QUESTION_IDS, priority_to_int  # noqa: E402

FAULT_SCENARIOS: tuple[str, ...] = (
    "401",
    "403_plan_gate",
    "429",
    "timeout",
    "bad_prob_sum",
)

DEFAULT_QUESTION_CHOICES: dict[str, tuple[str, ...]] = {
    "route_strategy": ("DEVIN_WORKER", "CODEX_SOL", "HYBRID_PARTY", "LOCAL_HARNESS"),
    "task_success_likelihood": ("HIGH", "MEDIUM", "LOW"),
    "parallel_vs_sequential": (
        "SINGLE_AGENT",
        "PARALLEL_WAVE",
        "STAGGERED_BATCH",
        "SEQUENTIAL_CHAIN",
    ),
    "swap_or_keep": ("KEEP", "SWAP_RESET", "ESCALATE_SOL"),
    "loadout_selection": ("MINIMAL_FOCUSED", "STANDARD_PARTY", "FULL_SUPPORT"),
    "priority_recalibration": ("KEEP_PRIORITY", "PROMOTE", "DEFER"),
}

_PLAN_GATE_MSG = (
    "Zero Data Retention (ZDR) is only available for Pro and Enterprise plans. "
    "Current plan: hobby. Please upgrade your plan."
)
_MAX_BODY_BYTES = 1_048_576


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _is_zdr_key(key: Any) -> bool:
    low = str(key).lower()
    return "zdr" in low or "zerodata" in low or "zero_data" in low or "zero-data" in low


def _detect_zdr(payload: dict[str, Any]) -> bool:
    """Return True when providerOptions or its gateway object has a ZDR-named key."""
    provider = payload.get("providerOptions")
    if not isinstance(provider, dict):
        return False
    if any(_is_zdr_key(key) for key in provider.keys()):
        return True
    gateway = provider.get("gateway")
    return isinstance(gateway, dict) and any(_is_zdr_key(key) for key in gateway.keys())


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    """Normalize non-negative weights and repair rounding drift on the modal key."""
    clean = {str(k): max(1e-9, _as_float(v, 1e-9)) for k, v in weights.items() if str(k)}
    if not clean:
        return {}
    total = math.fsum(clean.values()) or 1.0
    probs = {key: round(value / total, 8) for key, value in clean.items()}
    top_key = max(probs, key=lambda key: probs[key])
    drift = round(1.0 - math.fsum(probs.values()), 8)
    probs[top_key] = round(_clamp01(probs[top_key] + drift), 8)
    return probs


def _choice_logit_bumps(qid: str, choices: list[str], state: dict[str, Any]) -> dict[str, float]:
    """Feature-driven deterministic logits for the orchestration choice questions."""
    logits = {choice: 0.0 for choice in choices}
    task_class = str(state.get("task_class") or "").lower()
    access = str(state.get("access") or "read-only").lower()
    priority = priority_to_int(state.get("priority"), 2)
    failures = _as_int(state.get("repeated_failures"), 0)
    hot_loop = bool(state.get("hot_loop") or state.get("error_loop"))
    stall_sec = _as_float(state.get("stall_sec"), 0.0)
    free_slots = _as_int(state.get("free_slots"), 4)
    dependencies = _as_int(state.get("depends_on_count"), 0)
    path_count = _as_int(state.get("n_allowed_paths"), 0)

    if qid == "route_strategy":
        if task_class in ("java_core_edit", "orch_core_edit") and "CODEX_SOL" in logits:
            logits["CODEX_SOL"] += 1.4
        elif access.startswith("read") and "DEVIN_WORKER" in logits:
            logits["DEVIN_WORKER"] += 0.9
        if path_count >= 3 and "HYBRID_PARTY" in logits:
            logits["HYBRID_PARTY"] += 1.2
        if "test" in task_class and "LOCAL_HARNESS" in logits:
            logits["LOCAL_HARNESS"] += 0.7
    elif qid == "task_success_likelihood":
        if failures == 0 and not hot_loop and "HIGH" in logits:
            logits["HIGH"] += 1.1
        elif (failures >= 2 or hot_loop) and "LOW" in logits:
            logits["LOW"] += 1.4
        elif "MEDIUM" in logits:
            logits["MEDIUM"] += 0.8
    elif qid == "parallel_vs_sequential":
        key = "SEQUENTIAL_CHAIN" if dependencies > 0 else ("PARALLEL_WAVE" if free_slots >= 4 else "STAGGERED_BATCH")
        if key in logits:
            logits[key] += 1.2
    elif qid == "swap_or_keep":
        if (hot_loop or stall_sec > 300.0) and "SWAP_RESET" in logits:
            logits["SWAP_RESET"] += 1.2
        if failures >= 2 and "ESCALATE_SOL" in logits:
            logits["ESCALATE_SOL"] += 1.5
        if not hot_loop and failures == 0 and "KEEP" in logits:
            logits["KEEP"] += 1.3
    elif qid == "loadout_selection":
        key = "FULL_SUPPORT" if (priority == 0 or task_class in ("java_core_edit", "orch_core_edit")) else "MINIMAL_FOCUSED"
        if key in logits:
            logits[key] += 1.0
    elif qid == "priority_recalibration":
        key = "PROMOTE" if priority <= 1 else ("DEFER" if failures >= 3 else "KEEP_PRIORITY")
        if key in logits:
            logits[key] += 0.9
    return logits


def _criteria_keys(q_spec: Any) -> list[str]:
    if not isinstance(q_spec, dict):
        return []
    criteria = q_spec.get("criteria")
    if isinstance(criteria, dict):
        return [str(key) for key in criteria.keys() if str(key)]
    if isinstance(criteria, (list, tuple)):
        return [str(key) for key in criteria if str(key)]
    return []


def _resolve_choices(qid: str, q_spec: Any) -> list[str]:
    keys = _criteria_keys(q_spec)
    if keys:
        return keys
    if qid in DEFAULT_QUESTION_CHOICES:
        return list(DEFAULT_QUESTION_CHOICES[qid])
    return ["OPTION_A", "OPTION_B"]


def _copy_json(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _corrupt_prob_sum(probs: dict[str, float]) -> None:
    if not probs:
        return
    key = min(probs, key=lambda item: probs[item])
    probs[key] = round(min(1.0, _as_float(probs[key]) + 0.25), 6)


def _override_probabilities(override: dict[str, Any] | None) -> dict[str, float] | None:
    if not isinstance(override, dict) or not isinstance(override.get("probabilities"), dict):
        return None
    return {str(key): _as_float(value) for key, value in override["probabilities"].items()}


def _choice_answer(qid: str, q_spec: Any, state: dict[str, Any], override: dict[str, Any] | None, bad_prob_sum: bool) -> dict[str, Any]:
    choices = _resolve_choices(qid, q_spec)
    probs = _override_probabilities(override)
    if probs is None:
        probs = _normalize_weights(_choice_logit_bumps(qid, choices, state))
    if bad_prob_sum:
        _corrupt_prob_sum(probs)
    if not probs:
        probs = _normalize_weights({choice_name: 1.0 for choice_name in choices})
    choice = str(override.get("choice")) if isinstance(override, dict) and override.get("choice") in probs else ""
    if not choice:
        choice = max(probs, key=lambda key: probs[key])
    return {
        "type": "choice",
        "choice": choice,
        "probability": probs[choice],
        "probabilities": probs,
    }


def _boolean_answer(qid: str, state: dict[str, Any], override: dict[str, Any] | None, bad_prob_sum: bool) -> dict[str, Any]:
    del qid
    probs = _override_probabilities(override)
    if probs is None:
        accept = _clamp01(_as_float(state.get("posterior_accept_mean"), 0.65))
        failures = max(0, _as_int(state.get("repeated_failures"), 0))
        hot_loop = bool(state.get("hot_loop") or state.get("error_loop"))
        p_true = _clamp01(accept - min(0.30, failures * 0.06) - (0.12 if hot_loop else 0.0))
        probs = _normalize_weights({"true": p_true, "false": 1.0 - p_true})
    else:
        probs = {str(key): _as_float(value) for key, value in probs.items()}
    if bad_prob_sum:
        _corrupt_prob_sum(probs)
    if isinstance(override, dict) and isinstance(override.get("value"), bool):
        value = override["value"]
    else:
        value = probs.get("true", 0.0) >= probs.get("false", 0.0)
    branch = "true" if value else "false"
    probability = probs.get(branch, probs.get(branch.title(), 0.0))
    return {
        "type": "boolean",
        "value": value,
        "probability": probability,
        "probabilities": probs,
    }


def _score_labels(q_spec: Any) -> list[str]:
    labels = _criteria_keys(q_spec)
    return labels or ["0", "1", "2", "3", "4"]


def _score_answer(qid: str, q_spec: Any, state: dict[str, Any], override: dict[str, Any] | None, bad_prob_sum: bool) -> dict[str, Any]:
    del qid
    labels = _score_labels(q_spec)
    probs = _override_probabilities(override)
    if probs is None:
        accept = _clamp01(_as_float(state.get("posterior_accept_mean"), 0.65))
        failures = max(0, _as_int(state.get("repeated_failures"), 0))
        center = max(0.0, min(float(len(labels) - 1), accept * (len(labels) - 1) - failures * 0.35))
        weights = {label: max(0.03, 1.0 - abs(index - center) * 0.45) for index, label in enumerate(labels)}
        probs = _normalize_weights(weights)
    if bad_prob_sum:
        _corrupt_prob_sum(probs)
    ordered = list(probs.keys())
    expectation_index = math.fsum(index * probs[key] for index, key in enumerate(ordered))
    score = expectation_index
    if isinstance(q_spec, dict):
        min_raw, max_raw = q_spec.get("min"), q_spec.get("max")
        if isinstance(min_raw, (int, float)) and isinstance(max_raw, (int, float)) and not isinstance(min_raw, bool) and not isinstance(max_raw, bool):
            low, high = float(min_raw), float(max_raw)
            if math.isfinite(low) and math.isfinite(high) and high > low and len(ordered) > 1:
                score = low + (expectation_index / (len(ordered) - 1)) * (high - low)
    if isinstance(override, dict) and isinstance(override.get("score"), (int, float)) and not isinstance(override.get("score"), bool):
        score = float(override["score"])
    modal_probability = max(probs.values()) if probs else 0.0
    probability = _as_float(override.get("probability"), modal_probability) if isinstance(override, dict) else modal_probability
    return {
        "type": "score",
        "score": round(float(score), 6),
        "probability": probability,
        "probabilities": probs,
    }


def _build_answers(
    questions: dict[str, Any],
    state: dict[str, Any],
    overrides: dict[str, dict[str, Any]],
    bad_prob_sum: bool,
) -> dict[str, Any]:
    """Construct deterministic primitive distributions for every requested question."""
    answers: dict[str, Any] = {}
    for qid_raw, q_spec in questions.items():
        qid = str(qid_raw)
        override = overrides.get(qid)
        if isinstance(override, dict) and isinstance(override.get("answer"), dict):
            answer = _copy_json(override["answer"])
            if bad_prob_sum and isinstance(answer.get("probabilities"), dict):
                probs = {str(key): _as_float(value) for key, value in answer["probabilities"].items()}
                _corrupt_prob_sum(probs)
                answer["probabilities"] = probs
            answers[qid] = answer
            continue
        q_type = str(q_spec.get("type") or "choice").lower() if isinstance(q_spec, dict) else "choice"
        if q_type == "boolean":
            answers[qid] = _boolean_answer(qid, state, override, bad_prob_sum)
        elif q_type == "score":
            answers[qid] = _score_answer(qid, q_spec, state, override, bad_prob_sum)
        else:
            answers[qid] = _choice_answer(qid, q_spec, state, override, bad_prob_sum)
    return answers


def _fault_response(fault: str) -> tuple[int, dict[str, str], dict[str, Any]]:
    if fault == "401":
        return 401, {}, {
            "error": {"type": "auth_invalid", "code": "auth_invalid", "message": "Invalid credential."}
        }
    if fault == "403_plan_gate":
        return 403, {}, {
            "error": {"type": "plan_gate", "code": "plan_gate", "message": _PLAN_GATE_MSG}
        }
    if fault == "429":
        return 429, {"Retry-After": "1"}, {
            "error": {"type": "rate_limited", "code": "rate_limited", "message": "Too many requests."}
        }
    return 400, {}, {"error": {"type": "bad_request", "message": "Unsupported fault"}}


class _LoopbackHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class JevOrchMockServer:
    """Thread-safe loopback-only HTTP mock server for orchestration JEV wire tests."""

    def __init__(
        self,
        port: int = 0,
        host: str = "127.0.0.1",
        *,
        fault: str | None = None,
        scenario: str | None = None,
        timeout_delay_sec: float = 1.5,
        latency_ms: int = 0,
        cost_usd: str = "0.0000197",
        overrides: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("loopback_only_127_0_0_1_required")
        selected_fault = fault if fault is not None else scenario
        if selected_fault is not None and selected_fault not in FAULT_SCENARIOS:
            raise ValueError(f"unknown_fault_scenario:{selected_fault}")
        self._fault = selected_fault
        self._timeout_delay_sec = max(0.05, float(timeout_delay_sec))
        self._latency_ms = max(0, int(latency_ms))
        self._cost_usd = str(cost_usd)
        self._overrides = dict(overrides or {})
        self._records: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._httpd = _LoopbackHTTPServer((host, int(port)), self._make_handler())
        if self._httpd.server_address[0] != "127.0.0.1":
            self._httpd.server_close()
            raise RuntimeError("bind_not_loopback")
        self._thread: threading.Thread | None = None
        self.start()

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1/evaluate"

    @property
    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._records]

    @property
    def fault(self) -> str | None:
        return self._fault

    @fault.setter
    def fault(self, value: str | None) -> None:
        if value is not None and value not in FAULT_SCENARIOS:
            raise ValueError(f"unknown_fault_scenario:{value}")
        self._fault = value

    def start(self) -> JevOrchMockServer:
        if self._thread is None or not self._thread.is_alive():
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._httpd.serve_forever,
                name="jev-orch-mock",
                daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._httpd.shutdown()
        except Exception:
            pass
        try:
            self._httpd.server_close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def __enter__(self) -> JevOrchMockServer:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def _append_record(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._records.append(record)

    def _record(
        self,
        *,
        path: str,
        body_bytes: int,
        auth_present: bool,
        question_ids: list[str],
        question_count: int,
        zdr_present: bool,
        status: int,
    ) -> None:
        self._append_record({
            "method": "POST",
            "path": path,
            "bodyBytes": body_bytes,
            "authHeaderPresent": auth_present,
            "authorizationPresent": auth_present,
            "questionIds": question_ids,
            "questionCount": question_count,
            "zdrKeyPresent": zdr_present,
            "status": status,
            "fault": self._fault,
        })

    def _build_http_payload(self, parsed: dict[str, Any], raw_len: int) -> tuple[int, dict[str, str], dict[str, Any], list[str], int, bool]:
        questions = parsed.get("questions") if isinstance(parsed.get("questions"), dict) else {}
        state = parsed.get("state") if isinstance(parsed.get("state"), dict) else {}
        zdr_present = _detect_zdr(parsed)
        model = parsed.get("model")
        question_ids = sorted(str(key) for key in questions.keys() if str(key) in JEV_QUESTION_IDS)
        question_count = len(questions)
        active_fault = self._fault
        headers: dict[str, str] = {}
        if zdr_present:
            status, headers, body_obj = _fault_response("403_plan_gate")
        elif active_fault in ("401", "403_plan_gate", "429"):
            status, headers, body_obj = _fault_response(active_fault)
        elif model != JEV_MODEL_ID or not questions:
            status = 400
            body_obj = {"error": {"type": "bad_request_shape", "message": "Invalid model or questions"}}
        else:
            status = 200
            answers = _build_answers(questions, state, self._overrides, bad_prob_sum=(active_fault == "bad_prob_sum"))
            input_tokens = max(16, raw_len // 4)
            output_tokens = 12 * len(answers)
            body_obj = {
                "model": JEV_MODEL_ID,
                "answers": answers,
                "usage": {
                    "inputTokens": input_tokens,
                    "outputTokens": output_tokens,
                    "totalTokens": input_tokens + output_tokens,
                },
                "providerMetadata": {"gateway": {"cost": self._cost_usd}},
            }
        return status, headers, body_obj, question_ids, question_count, zdr_present

    def _process_evaluate(self, raw: bytes, path: str, auth_present: bool) -> tuple[int, dict[str, str], bytes]:
        """Inspect request metadata safely and compute mock HTTP response bytes."""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        if not isinstance(parsed, dict):
            self._record(
                path=path,
                body_bytes=len(raw),
                auth_present=auth_present,
                question_ids=[],
                question_count=0,
                zdr_present=False,
                status=400,
            )
            return 400, {}, json.dumps({"error": {"type": "bad_request"}}).encode("utf-8")
        status, headers, body_obj, question_ids, question_count, zdr_present = self._build_http_payload(parsed, len(raw))
        del parsed
        self._record(
            path=path,
            body_bytes=len(raw),
            auth_present=auth_present,
            question_ids=question_ids,
            question_count=question_count,
            zdr_present=zdr_present,
            status=status,
        )
        return status, headers, json.dumps(body_obj, ensure_ascii=False).encode("utf-8")

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path != "/v1/evaluate":
                    self._send_json(404, {}, b'{"error":{"type":"not_found"}}')
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                if length > _MAX_BODY_BYTES:
                    self._send_json(413, {}, b'{"error":{"type":"payload_too_large"}}')
                    return
                raw = self.rfile.read(length) if length > 0 else b""
                auth_present = self.headers.get("Authorization") is not None
                if parent._fault == "timeout":
                    parent._record(
                        path=path,
                        body_bytes=len(raw),
                        auth_present=auth_present,
                        question_ids=[],
                        question_count=0,
                        zdr_present=False,
                        status=504,
                    )
                    del raw
                    parent._stop_event.wait(parent._timeout_delay_sec)
                    if not parent._stop_event.is_set():
                        self._send_json(504, {}, b'{"error":{"type":"timeout"}}')
                    return
                if parent._latency_ms > 0:
                    parent._stop_event.wait(parent._latency_ms / 1000.0)
                status, headers, body = parent._process_evaluate(raw, path, auth_present)
                del raw
                self._send_json(status, headers, body)

            def do_GET(self) -> None:  # noqa: N802
                self._send_json(405, {}, b'{"error":{"type":"method_not_allowed"}}')

            def _send_json(self, status: int, headers: dict[str, str], body: bytes) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    for key, value in headers.items():
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        return _Handler


def serve(port: int = 0, **kwargs: Any) -> JevOrchMockServer:
    """Start a loopback mock server; port=0 selects an ephemeral loopback port."""
    return JevOrchMockServer(port=port, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="127.0.0.1-only orchestration JEV evaluate mock; zero outbound calls.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--fault", choices=FAULT_SCENARIOS)
    parser.add_argument("--scenario", choices=FAULT_SCENARIOS)
    parser.add_argument("--timeout-delay-sec", type=float, default=1.5)
    parser.add_argument("--latency-ms", type=int, default=0)
    parser.add_argument("--cost-usd", default="0.0000197")
    args = parser.parse_args(argv)
    if args.fault and args.scenario and args.fault != args.scenario:
        parser.error("--fault and --scenario disagree")
    server = serve(
        port=args.port,
        fault=args.fault or args.scenario,
        timeout_delay_sec=args.timeout_delay_sec,
        latency_ms=args.latency_ms,
        cost_usd=args.cost_usd,
    )
    print(json.dumps({
        "bind": "127.0.0.1",
        "port": server.port,
        "url": server.url,
        "fault": server.fault,
        "vercelCalls": 0,
    }, ensure_ascii=True), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


assert set(DEFAULT_QUESTION_CHOICES.keys()) == set(JEV_QUESTION_IDS)


if __name__ == "__main__":
    raise SystemExit(main())
