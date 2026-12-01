"""Offline legacy Jev wire validation and immutable mock/replay receipts.

Used by answer_quality_eval.py. Live transport deliberately stays HOLD until
the existing budget ledger, recipient and model-version admission are proven.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import multiprocessing
import time
from urllib.parse import urlsplit

from .core import ContractError, canonical, digest, metric_status, require, score_distribution, strict_loads, validate_cases

MODEL = "typesafe-ai/jev"
WIRE = "vercel-evaluate-v1"
ADAPTER_VERSION = "answer-quality-offline-v2"


def prepare_request(case: dict, candidate: dict, questions: list, approved_case_hash: str) -> dict:
    """Bind every component to a pinned synthetic fixture before constructing state."""
    validate_cases([case])
    require(digest(case) == approved_case_hash, "provenance_mismatch")
    require(candidate in case["candidates"], "candidate_identity_mismatch")
    require(isinstance(questions, list) and bool(questions)
            and all(isinstance(name, str) and name for name in questions)
            and len(questions) == len(set(questions)), "invalid_questions")
    state = {"dataClass": "synthetic_public", "synthetic": True, "marker": "[SYNTHETIC]",
             "question": case["question"], "instruction": case["instruction"],
             "actualOutput": candidate["actualOutput"], "contexts": case["retrievedContexts"],
             "reference": case.get("reference")}
    require(len(canonical(state)) <= 8192, "state_oversized")
    body = {"model": MODEL, "state": state, "questions": {
        name: {"type": "score", "instructions": "Evaluate only the named rubric dimension: " + name,
               "criteria": ["unsupported", "poor", "partial", "good", "fully_supported"]}
        for name in questions}, "providerOptions": {"gateway": {"only": ["typesafe-ai"]}}}
    require(len(canonical(body)) <= 65536, "request_oversized")
    return body


def _fixture_http_worker(pipe, endpoint: str, body: bytes, timeout: float) -> None:
    """Reuse the existing HTTP owner with process-local bounds and no credential lookup."""
    import sys
    import urllib.request
    from scripts.apikit import common

    allowed = urlsplit(endpoint)

    def socket_boundary(event, args):
        if event == 'socket.connect':
            address = args[1]
            if address[0] != '127.0.0.1' or address[1] != allowed.port:
                raise OSError('fixture_socket_boundary')

    sys.addaudithook(socket_boundary)
    # These overrides exist only in the disposable child, never in shared callers.
    common.MAX_BODY_BYTES = 65536
    common._OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), common._NoRedirect)
    try:
        pipe.send({'phase': 'dispatched'})
        result = common.http_request('POST', endpoint, headers={'Content-Type': 'application/json'},
                                     body=body, timeout=timeout)
        pipe.send({'phase': 'result', 'data': result})
    except (OSError, ValueError, EOFError):
        pipe.send({'phase': 'worker_error'})
    finally:
        pipe.close()


def evaluate_fixture(endpoint: str, case: dict, candidate: dict, questions: list,
                     approved_case_hash: str, *, timeout_ms: int = 5000, cancel_event=None) -> dict:
    """Exercise one synthetic loopback POST through the existing owner, then reap its worker.

    This fixture-only boundary never selects a provider, resolves credentials, or admits live traffic.
    A total monotonic deadline includes spawn, headers and the entire body, even a drip-fed body.
    """
    from scripts import jev_payload_guard

    try:
        target = urlsplit(endpoint)
        allowed = (target.scheme == 'http' and target.hostname == '127.0.0.1'
                   and target.port is not None and 1024 <= target.port <= 65535
                   and target.port not in (18180, 18181, 18182)
                   and target.path == '/answer-quality-fixture'
                   and not (target.username or target.password or target.query or target.fragment))
    except ValueError:
        allowed = False
    require(allowed, 'fixture_endpoint_required')
    require(type(timeout_ms) is int and 100 <= timeout_ms <= 10000, 'invalid_fixture_deadline')
    body = prepare_request(case, candidate, questions, approved_case_hash)
    raw = canonical(body)
    require(not jev_payload_guard.inspect(body, len(raw)), 'payload_guard_rejected')
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    attempts, reply, reason, cancelled = 0, None, None, False
    context = multiprocessing.get_context('spawn')
    reader, writer = context.Pipe(duplex=False)
    worker = context.Process(target=_fixture_http_worker,
                             args=(writer, endpoint, raw, timeout_ms / 1000))
    cleanup, worker_pid, worker_exit = True, None, None
    try:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
        else:
            worker.start()
            writer.close()
            while reply is None and reason is None and not cancelled:
                cancelled = cancel_event is not None and cancel_event.is_set()
                if cancelled:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    reason = 'deadline_exceeded'
                    break
                if reader.poll(min(.02, remaining)):
                    message = reader.recv()
                    if message.get('phase') == 'dispatched':
                        attempts = 1
                    elif message.get('phase') == 'result':
                        reply = message['data']
                    else:
                        reason = 'fixture_worker_failed'
                elif not worker.is_alive():
                    reason = 'fixture_worker_failed'
    except (OSError, EOFError, ValueError):
        reason = 'fixture_worker_failed'
    finally:
        if worker.pid is not None:
            worker_pid = worker.pid
            if reply is not None:
                worker.join(.25)
            if worker.is_alive():
                worker.terminate()
                worker.join(2)
            if worker.is_alive():
                worker.kill()
                worker.join(2)
            cleanup = not worker.is_alive()
            worker_exit = worker.exitcode
        if cleanup:
            worker.close()
        reader.close()
        writer.close()
    # Result acceptance is the cancellation cutoff, not the last pre-receive poll.
    cancelled = cancelled or (cancel_event is not None and cancel_event.is_set())
    if not cleanup:
        reason, cancelled = 'fixture_cleanup_failed', False
    elif cancelled:
        reason = 'evaluation_cancelled'
    elif reply is not None:
        if reply.get('error_kind') == 'timeout' or time.monotonic() > deadline:
            reason = 'deadline_exceeded'
        elif reply.get('status') is None:
            reason = 'fixture_network_error'
        elif reply.get('truncated'):
            reason = 'oversized_response'
        elif '\ufffd' in (reply.get('text') or ''):
            reason = 'invalid_response_encoding'
    if reason:
        metrics = {name: metric_status('CANCELLED' if cancelled else 'ERROR', reason) for name in questions}
    else:
        metrics = decode_response((reply.get('text') or '').encode('utf-8'), questions,
                                  reply['status'], int((time.monotonic() - started) * 1000))
    state = 'CANCELLED' if cancelled else 'ERROR' if any(m['executionStatus'] == 'ERROR' for m in metrics.values()) else 'SCORED'
    return {'status': state, 'reasonCode': reason or next(iter(metrics.values()))['reasonCode'],
            'judgeMode': 'fixture_http', 'metrics': metrics, 'fixtureAttempts': attempts, 'retryCount': 0,
            'externalCalls': 0, 'cleanupConfirmed': cleanup, 'workerPid': worker_pid,
            'workerExitCode': worker_exit, 'elapsedMs': int((time.monotonic() - started) * 1000)}


def _metadata(response: dict) -> None:
    require(response.get("model") == MODEL, "model_mismatch")
    gateway = response.get("providerMetadata", {}).get("gateway", {})
    require(isinstance(gateway, dict), "invalid_metadata")
    require(gateway.get("routing", {}).get("resolvedProvider") == "typesafe-ai", "provider_mismatch")
    try:
        cost = Decimal(str(gateway["cost"]))
        require(cost.is_finite() and cost >= 0, "cost_unknown")
    except (KeyError, InvalidOperation):
        raise ContractError("cost_unknown") from None
    usage = response.get("usage")
    require(isinstance(usage, dict), "invalid_usage")
    for name in ("inputTokens", "outputTokens"):
        require(type(usage.get(name)) is int and usage[name] >= 0, "invalid_usage")
    if 'totalTokens' in usage:
        require(type(usage['totalTokens']) is int
                and usage["inputTokens"] + usage["outputTokens"] == usage["totalTokens"], "invalid_usage")


def decode_response(raw: bytes, question_ids: list, http_status: int = 200, elapsed_ms: int = 0) -> dict:
    """Validate a bounded legacy response; failure returns null metrics, never retries."""
    try:
        require(http_status == 200, "redirect_rejected" if 300 <= http_status < 400 else f"http_{http_status}")
        require(0 <= elapsed_ms <= 10000, "deadline_exceeded")
        response = strict_loads(raw, 65536)
        require(isinstance(response, dict), "invalid_response")
        _metadata(response)
        answers = response.get("answers")
        require(isinstance(answers, dict) and set(answers) == set(question_ids), "question_identity_mismatch")
        return {name: score_distribution(answers[name]) for name in question_ids}
    except (ContractError, AttributeError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, ContractError) else "invalid_metadata"
        return {name: metric_status("ERROR", reason) for name in question_ids}


def _receipt(identity: dict, response: dict) -> dict:
    data = {"schemaVersion": "demo1.answer-quality.receipt.v1", "identity": identity,
            "identityHash": digest(identity), "response": response, "responseHash": digest(response),
            "originalObservedAt": datetime.now(timezone.utc).isoformat(),
            "originalRunId": identity.get("originalRunId", "mock-fixture"),
            "originalJudgeMode": "mock", "judgeIdentity": "fixture-mock-v1",
            "adapterVersion": ADAPTER_VERSION, "wireContract": WIRE}
    return dict(data, receiptHash=digest(data))


def _replay(identity: dict, receipt: dict) -> dict:
    require(isinstance(receipt, dict), "missing_replay")
    fields = {key: value for key, value in receipt.items() if key != "receiptHash"}
    require(digest(fields) == receipt.get("receiptHash"), "receipt_hash_mismatch")
    require(receipt.get("schemaVersion") == "demo1.answer-quality.receipt.v1", "receipt_schema")
    require(receipt.get("identityHash") == digest(identity) and receipt.get("identity") == identity,
            "cache_identity_mismatch")
    require(receipt.get("adapterVersion") == ADAPTER_VERSION and receipt.get("wireContract") == WIRE,
            "cache_contract_mismatch")
    require(receipt.get("originalJudgeMode") == "mock" and receipt.get("judgeIdentity") == "fixture-mock-v1",
            "unverified_receipt_origin")
    require(digest(receipt.get("response")) == receipt.get("responseHash"), "response_hash_mismatch")
    return receipt["response"]


def evaluate(mode: str, identity: dict, questions: list, fixture: dict | None = None,
             replay: dict | None = None, cancelled: bool = False) -> dict:
    """Evaluate fixed responses; no mode can silently make a provider call."""
    if cancelled:
        return {"status": "CANCELLED", "outboundCalls": 0,
                "metrics": {name: metric_status("CANCELLED", "evaluation_cancelled") for name in questions}}
    if mode == "live":
        return {"status": "HOLD", "reasonCode": "live_budget_contract_unverified", "outboundCalls": 0,
                "metrics": {name: metric_status("NOT_RUN", "live_budget_contract_unverified") for name in questions}}
    require(mode in ("mock", "replay"), "invalid_judge_mode")
    try:
        response = _replay(identity, replay) if mode == "replay" else fixture
        require(isinstance(response, dict), "missing_mock_response")
        metrics = decode_response(canonical(response), questions)
        receipt = replay if mode == "replay" else _receipt(identity, response)
        return {"status": "ERROR" if any(m["executionStatus"] == "ERROR" for m in metrics.values()) else "SCORED",
                "judgeMode": mode, "metrics": metrics, "receipt": receipt,
                "cacheHit": mode == "replay", "outboundCalls": 0}
    except ContractError as exc:
        return {"status": "ERROR", "judgeMode": mode, "cacheHit": False, "outboundCalls": 0,
                "metrics": {name: metric_status("ERROR", str(exc)) for name in questions}}
