#!/usr/bin/env python3
"""Loopback-only HTTP mock server for dynamic JEV /v1/evaluate orchestration."""
from __future__ import annotations

import json
import math
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[3]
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


def _detect_zdr(payload: dict[str, Any]) -> bool:
    """Return True when providerOptions.gateway contains any ZDR-named key."""
    po = payload.get("providerOptions")
    if not isinstance(po, dict):
        return False
    gw = po.get("gateway")
    targets = [gw] if isinstance(gw, dict) else []
    targets.append(po)
    for mapping in targets:
        for key in mapping:
            low = str(key).lower()
            if "zdr" in low or "zerodata" in low or "zero_data" in low or "zero-data" in low:
                return True
    return False


def _normalize_logits(logits: dict[str, float]) -> dict[str, float]:
    """Convert raw logits to normalized probabilities summing to 1.0."""
    if not logits:
        return {}
    peak = max(logits.values())
    exps = {k: math.exp(min(60.0, v - peak)) for k, v in logits.items()}
    total = math.fsum(exps.values()) or 1.0
    probs = {k: round(val / total, 8) for k, val in exps.items()}
    top_key = max(probs, key=lambda k: probs[k])
    diff = round(1.0 - math.fsum(probs.values()), 8)
    probs[top_key] = round(max(0.0, min(1.0, probs[top_key] + diff)), 8)
    return probs


def _logit_bumps(qid: str, choices: list[str], state: dict[str, Any]) -> dict[str, float]:
    """Compute feature-driven logit offsets for one question."""
    logits = {c: 0.0 for c in choices}
    tclass = str(state.get("task_class") or "").lower()
    access = str(state.get("access") or "read-only").lower()
    prio = priority_to_int(state.get("priority"), 2)
    failures = int(state.get("repeated_failures") or 0)
    hot_loop = bool(state.get("hot_loop") or state.get("error_loop"))
    stall_sec = float(state.get("stall_sec") or 0.0)
    free_slots = int(state.get("free_slots") or 4)
    deps = int(state.get("depends_on_count") or 0)
    n_paths = int(state.get("n_allowed_paths") or 0)
    if qid == "route_strategy":
        if tclass in ("java_core_edit", "orch_core_edit") and "CODEX_SOL" in logits:
            logits["CODEX_SOL"] += 1.4
        elif access.startswith("read") and "DEVIN_WORKER" in logits:
            logits["DEVIN_WORKER"] += 0.9
        if n_paths >= 3 and "HYBRID_PARTY" in logits:
            logits["HYBRID_PARTY"] += 1.2
        if "test" in tclass and "LOCAL_HARNESS" in logits:
            logits["LOCAL_HARNESS"] += 0.7
    elif qid == "task_success_likelihood":
        if failures == 0 and not hot_loop and "HIGH" in logits:
            logits["HIGH"] += 1.1
        elif (failures >= 2 or hot_loop) and "LOW" in logits:
            logits["LOW"] += 1.4
        elif "MEDIUM" in logits:
            logits["MEDIUM"] += 0.8
    elif qid == "parallel_vs_sequential":
        key = "SEQUENTIAL_CHAIN" if deps > 0 else ("PARALLEL_WAVE" if free_slots >= 4 else "STAGGERED_BATCH")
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
        key = "FULL_SUPPORT" if (prio == 0 or tclass in ("java_core_edit", "orch_core_edit")) else "MINIMAL_FOCUSED"
        if key in logits:
            logits[key] += 1.0
    elif qid == "priority_recalibration":
        key = "PROMOTE" if prio <= 1 else ("DEFER" if failures >= 3 else "KEEP_PRIORITY")
        if key in logits:
            logits[key] += 0.9
    return logits


def _score_question(qid: str, choices: list[str], state: dict[str, Any]) -> dict[str, float]:
    """Produce deterministic feature-driven probabilities for an orchestration question."""
    return _normalize_logits(_logit_bumps(qid, choices, state))


def _resolve_choices(qid: str, q_spec: Any) -> list[str]:
    if isinstance(q_spec, dict) and isinstance(q_spec.get("criteria"), dict):
        keys = [str(k) for k in q_spec["criteria"].keys() if str(k)]
        if keys:
            return keys
    if qid in DEFAULT_QUESTION_CHOICES:
        return list(DEFAULT_QUESTION_CHOICES[qid])
    return ["OPTION_A", "OPTION_B"]


def _build_answers(
    questions: dict[str, Any],
    state: dict[str, Any],
    overrides: dict[str, dict[str, Any]],
    bad_prob_sum: bool,
) -> dict[str, Any]:
    """Construct /v1/evaluate answers map across requested orchestration questions."""
    answers: dict[str, Any] = {}
    for qid, q_spec in questions.items():
        choices = _resolve_choices(qid, q_spec)
        override = overrides.get(qid)
        if isinstance(override, dict) and isinstance(override.get("probabilities"), dict):
            probs = {str(k): float(v) for k, v in override["probabilities"].items()}
        else:
            probs = _score_question(qid, choices, state)
        choice = (
            str(override["choice"])
            if isinstance(override, dict) and override.get("choice") in probs
            else max(probs, key=lambda k: probs[k])
        )
        if bad_prob_sum:
            min_key = min(probs, key=lambda k: probs[k])
            probs[min_key] = round(min(1.0, probs[min_key] + 0.25), 6)
        answers[qid] = {
            "type": str(q_spec.get("type") or "choice") if isinstance(q_spec, dict) else "choice",
            "choice": choice,
            "probability": probs[choice],
            "probabilities": probs,
        }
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

    def _build_http_payload(
        self,
        parsed: dict[str, Any],
        raw_len: int,
    ) -> tuple[int, dict[str, str], dict[str, Any], list[str], bool]:
        questions = parsed.get("questions") if isinstance(parsed.get("questions"), dict) else {}
        state = parsed.get("state") if isinstance(parsed.get("state"), dict) else {}
        zdr_present = _detect_zdr(parsed)
        model = parsed.get("model")
        qids = sorted(str(k) for k in questions.keys())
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
            answers = _build_answers(
                questions, state, self._overrides, bad_prob_sum=(active_fault == "bad_prob_sum")
            )
            body_obj = {
                "model": JEV_MODEL_ID,
                "answers": answers,
                "usage": {"inputTokens": max(16, raw_len // 4), "outputTokens": 12 * len(answers)},
                "providerMetadata": {"gateway": {"cost": self._cost_usd}},
            }
        return status, headers, body_obj, qids, zdr_present

    def _process_evaluate(
        self,
        raw: bytes,
        path: str,
        auth_present: bool,
    ) -> tuple[int, dict[str, str], bytes]:
        """Inspect request metadata safely and compute mock HTTP response bytes."""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None
        if not isinstance(parsed, dict):
            self._append_record({
                "method": "POST", "path": path, "bodyBytes": len(raw),
                "authHeaderPresent": auth_present, "questionIds": [],
                "zdrKeyPresent": False, "status": 400, "fault": self._fault,
            })
            return 400, {}, json.dumps({"error": {"type": "bad_request"}}).encode("utf-8")
        status, headers, body_obj, qids, zdr_present = self._build_http_payload(parsed, len(raw))
        del parsed
        self._append_record({
            "method": "POST", "path": path, "bodyBytes": len(raw),
            "authHeaderPresent": auth_present, "questionIds": qids,
            "zdrKeyPresent": zdr_present, "status": status, "fault": self._fault,
        })
        return status, headers, json.dumps(body_obj, ensure_ascii=False).encode("utf-8")

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path != "/v1/evaluate":
                    self._send_json(404, {}, b'{"error":{"type":"not_found"}}')
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length > _MAX_BODY_BYTES:
                    self._send_json(413, {}, b'{"error":{"type":"payload_too_large"}}')
                    return
                raw = self.rfile.read(length) if length > 0 else b""
                auth_present = self.headers.get("Authorization") is not None
                if parent._fault == "timeout":
                    parent._append_record({
                        "method": "POST", "path": path, "bodyBytes": len(raw),
                        "authHeaderPresent": auth_present, "questionIds": [],
                        "zdrKeyPresent": False, "status": 504, "fault": "timeout",
                    })
                    del raw
                    parent._stop_event.wait(parent._timeout_delay_sec)
                    if not parent._stop_event.is_set():
                        self._send_json(504, {}, b'{"error":{"type":"timeout"}}')
                    return
                if parent._latency_ms > 0:
                    parent._stop_event.wait(parent._latency_ms / 1000.0)
                status, hdrs, body = parent._process_evaluate(raw, path, auth_present)
                del raw
                self._send_json(status, hdrs, body)

            def do_GET(self) -> None:  # noqa: N802
                self._send_json(405, {}, b'{"error":{"type":"method_not_allowed"}}')

            def _send_json(self, status: int, headers: dict[str, str], body: bytes) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        return _Handler


assert set(DEFAULT_QUESTION_CHOICES.keys()) == set(JEV_QUESTION_IDS)
