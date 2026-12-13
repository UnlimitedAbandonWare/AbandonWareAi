"""Replay fixed Q20 against an isolated /api/chat/stream endpoint."""

import argparse
from collections import Counter
from contextlib import suppress
from datetime import datetime
import hashlib
import http.client
import json
import math
from pathlib import Path
import re
import socket
import statistics
from tempfile import NamedTemporaryFile
from threading import Timer
import time
from urllib.parse import urlsplit
from uuid import uuid4

from settings_defaults_sse_observe import SseParser


ROOT = Path(__file__).resolve().parents[1]
BASELINES = ROOT / "var/chat-harmony-20261213/w0"
STREAM = "/api/chat/stream"
STOP_CODES = {401, 403, 429}
RAW_POLICY = (
    "raw query text is stored only in q20_queries.json; baseline and trace rows use "
    "queryHash and content hashes"
)
RESOLVER = "python -B scripts/test_model_policy.py resolve --purpose quality"
CATEGORIES = {
    "general", "complex_multi_hop", "insufficient_evidence", "graph_relation", "search_failure",
}
RISK_DOMAINS = {"medical", "legal", "financial"}
RELEASE_STATES = {
    "NOT_REQUIRED", "HOLD", "NOT_OBSERVED", "REJECT", "UNVERIFIED", "ANSWER",
    "RELEASED", "VERIFIED", "ABSTAIN",
}
REASONS = {
    "verification_not_required", "claim_source_binding_unresolved", "runtime_lineage_missing",
    "verification_rejected", "verification_insufficient", "verification_insufficient_guidance",
    "general_background_without_verified_evidence", "verification_passed",
}
RATE_LIMIT_EVENTS = {"rate_limit", "rate_limited", "rate-limit", "rate_limit_error", "rate-limit-error"}
EVENT_TYPES = {
    "message", "status", "transformer", "session", "selection_entropy", "thought",
    "execution_event", "token", "debug_fx", "trace", "final", "error", "heartbeat", "evidence",
} | RATE_LIMIT_EVENTS
PROVIDERS = {"chatgpt_oauth", "gemini", "openai", "ollama", "openrouter", "xai"}
RATE_LIMIT = re.compile(r"\b(?:429|too[ _-]+many[ _-]+requests|rate[ _-]*limit\w*)\b", re.I)

# Preserve recognizable public fields. Unknown keys and free-form strings retain
# their position, length, and/or digest without copying untrusted diagnostics.
PUBLIC_KEYS = set("""
    type data html answerMode debugFxSignal evidence executionEvent executionTrace
    fallbackCount fallbackReason learningContext modelUsed observedModel observedProvider
    observedReason pipelineSnapshot providerUsed ragUsed routeId scoreDelta
    selectionEntropySignal sessionId statusSignal traceSignal traceTurnId transformerBlocks
    answerPersistence code error message phase remainingMs tookMs cancelled facts
    stages executionEvents seq stage step component status durationMs eventType
    lifecycleState actorId taskIdHash occurredAtEpochMs count verdict narration title
    url snippet id source sourceType provider text content answer delta body releaseState
    abstainReason reason modelCalls searchCalls selectedModel requestedModel
    finalAnswer.releaseAllowed finalAnswer.releaseStatus finalAnswer.releaseReason
    finalAnswer.originalVerificationReleaseBlocked finalAnswer.memorySaveAllowed
    finalAnswer.presentationHeld finalAnswer.verificationStatus finalAnswer.evidenceReleaseState
    finalAnswer.publicEvidenceCount chat.llm.oauthTransports chat.llm.oauthResponses
    chat.llm.rejectedTransports rag.dynamic.searchCalls rag.dynamic.agentCalls
    executionMode.httpAttempts executionMode.queryCount serverElapsedMs inputTokens
    outputTokens totalTokens rag.stream.firstModelTokenMs rag.stream.firstSseTokenSentMs
    rag.stream.chunkCount planId route webCount vectorCount finalContextCount
    citationCoverage failureClass disabledReason contextUsage executionMode vectorRetrievals
    retrievalFusion oauthOptions requested effective queryCount httpAttempts expanded
    countMethod contextLimitTokens limitSource storeAttempts storeResponses rawMatchCount
    keptCount bindingVerified effortSent verbositySent effortEchoed verbosityEchoed
    rag.pipeline.preparation.latencyMs rag.pipeline.generation.latencyMs
    rag.pipeline.post_generation.latencyMs rag.pipeline.verification.latencyMs
    rag.pipeline.finalization.latencyMs
""".split())
TEXT_FIELDS = {"data", "html", "message", "text", "content", "answer", "delta", "body", "narration"}
PUBLIC_VALUES = {
    "type": EVENT_TYPES,
    "observedProvider": PROVIDERS,
    "providerUsed": PROVIDERS,
    "releaseState": RELEASE_STATES,
    "finalAnswer.releaseStatus": RELEASE_STATES,
    "finalAnswer.releaseReason": REASONS,
    "abstainReason": REASONS,
    "reason": REASONS,
    "stage": {"stream_delivery", "prompt_context", "memory", "evidence_promotion",
              "prompt_build", "final_answer"},
    "eventType": {"TASK_STARTED", "PLAN_UPDATED", "TASK_COMPLETED"},
    "status": {"ok", "failed", "skipped", "pending"},
}
MODEL_FIELDS = {"modelUsed", "observedModel", "requestedModel", "selectedModel"}


def sha256(value):
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()


def digest(value):
    return {"chars": len(value), "sha256": sha256(value)}


def public_label(value, allowed):
    if not isinstance(value, str) or not value:
        return None
    return value if value in allowed else "sha256:" + sha256(value)


def redact(value, models, field=None):
    if isinstance(value, dict):
        return {
            key if key in PUBLIC_KEYS else "sha256:" + sha256(key): redact(item, models, key)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, models, field) for item in value]
    if isinstance(value, str):
        allowed = models if field in MODEL_FIELDS else PUBLIC_VALUES.get(field, ())
        return value if value in allowed else digest(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if type(value) in {int, float} and (field not in PUBLIC_KEYS or field in TEXT_FIELDS):
        return digest(str(value))
    return value


def load_inputs(query_path, pin_path):
    queries = json.loads(query_path.read_text(encoding="utf-8-sig"))["queries"]
    if not isinstance(queries, list) or not queries:
        raise ValueError("missing Q20 rows")
    seen = set()
    for query in queries:
        if (
            not re.fullmatch(r"Q[0-9]{2}", query["id"])
            or query["category"] not in CATEGORIES
            or type(query["highRisk"]) is not bool
            or query.get("riskDomain") not in RISK_DOMAINS | {None}
            or not query["query"].strip()
            or query["queryHash"] != sha256(query["query"])
            or query["queryHash"] in seen
        ):
            raise ValueError("invalid Q20 row")
        seen.add(query["queryHash"])

    pin = json.loads(pin_path.read_text(encoding="utf-8-sig"))
    model = pin["modelPin"]
    search = pin["searchPin"]
    if (
        model["modelSelectionMode"] != "strict"
        or model["strictModelSelection"] is not True
        or model["resolverCommand"] != RESOLVER
        or type(model["resolverExit"]) is not int or model["resolverExit"] != 0
        or not isinstance(model["alternates"], list)
        or any(not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_.-]+", name)
               for name in [model["selected"], *model["alternates"]])
    ):
        raise ValueError("invalid model pin")
    if (
        any(type(search[key]) is not bool for key in ("useRag", "useWebSearch"))
        or any(type(search[key]) is not int or search[key] <= 0 for key in ("webTopK", "maxTokens"))
        or search["searchMode"] not in {"AUTO", "ON", "OFF"}
        or not isinstance(search["webProviders"], list)
        or any(provider not in {"NAVER", "BRAVE", "BING", "TAVILY", "GOOGLE"}
               for provider in search["webProviders"])
        or search["memoryMode"] != "ephemeral"
        or search["mode"] not in {"balanced", "fact", "creative"}
        or search["inputType"] != "text"
    ):
        raise ValueError("invalid search pin")
    model = {key: model[key] for key in (
        "selected", "alternates", "resolverCommand", "resolverExit",
        "modelSelectionMode", "strictModelSelection",
    )}
    search = {key: search[key] for key in (
        "useRag", "useWebSearch", "searchMode", "webProviders", "webTopK", "memoryMode",
        "mode", "maxTokens", "inputType",
    )}
    return queries, model, search


def isolated_target(base_url):
    url = urlsplit(base_url)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or url.username is not None or url.password is not None
        or url.path not in {"", "/"} or url.query or url.fragment
        or not url.port or url.port in {18180, 18190}
    ):
        raise ValueError("expected an isolated loopback HTTP origin")
    host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
    return host, url.port, f"http://{url.netloc}{STREAM}"


def count(value):
    return value if type(value) is int and value >= 0 else None


def is_rate_limit(value):
    if isinstance(value, dict):
        return any(is_rate_limit(value.get(key)) for key in (
            "code", "status", "httpStatus", "statusCode", "errorCode", "type",
            "data", "message", "reason", "error",
        ))
    return value == 429 or (isinstance(value, str) and RATE_LIMIT.search(value) is not None)


def event_payload(event):
    try:
        value = json.loads(event["data"])
    except (json.JSONDecodeError, RecursionError):
        return event["data"], False
    return value, True


def elapsed_ms(start):
    return round((time.monotonic() - start) * 1000, 1)


def consume_stream(response, row, start, models, emit):
    parser = SseParser()
    token_hash = hashlib.sha256()
    saw_token_body = False
    while True:
        chunk = response.read1(65536)
        arrival = elapsed_ms(start)
        for event in parser.feed(chunk) if chunk else parser.flush():
            payload, parsed = event_payload(event)
            fields = payload if isinstance(payload, dict) else {}
            wire_name = event["event"]
            payload_type = fields.get("type")
            name = payload_type if wire_name == "message" and isinstance(payload_type, str) else wire_name
            label = public_label(name, EVENT_TYPES)
            data = fields.get("data") if isinstance(payload, dict) else payload
            body = data if isinstance(data, str) else None
            safe_payload = redact(payload, models)
            evidence = fields.get("evidence")
            evidence = evidence if isinstance(evidence, list) else []
            data_digest = digest(event["data"])
            metadata = {}
            if isinstance(safe_payload, dict):
                for key in (
                    "modelUsed", "ragUsed", "sessionId", "answerMode", "traceTurnId", "evidence",
                    "observedProvider", "observedModel", "providerUsed", "routeId", "fallbackCount",
                    "fallbackReason", "executionTrace", "pipelineSnapshot", "traceSignal",
                    "statusSignal", "executionEvent", "selectionEntropySignal", "answerPersistence",
                ):
                    if key in safe_payload:
                        metadata[key] = safe_payload.pop(key)
            index = row["eventCount"]
            row["eventCount"] += 1
            row["eventTypes"][label] += 1
            emit({
                "rowType": "sse_event", "queryHash": row["queryHash"], "eventIndex": index,
                "event": public_label(wire_name, EVENT_TYPES), "type": label,
                "arrivalMs": arrival, "truncated": event["truncated"],
                "dataChars": data_digest["chars"], "dataSha256": data_digest["sha256"],
                "jsonParse": parsed, "evidenceCount": len(evidence), "payload": safe_payload,
                **metadata,
            })
            if name in RATE_LIMIT_EVENTS or (
                (name == "error" or payload_type == "error") and is_rate_limit(payload)
            ):
                row.update(terminalType="error", clientError="http_rate_limit")
                return "http_rate_limit"
            if event["truncated"]:
                continue

            if name in {"token", "final"} and body and body.strip() and row["firstBodyEvent"] is None:
                row["firstBodyEvent"] = name
            if name == "token" and body:
                token_hash.update(body.encode("utf-8", errors="surrogatepass"))
                saw_token_body = True
                if body.strip() and row["ttftMs"] is None:
                    row["ttftMs"] = row["firstTokenMs"] = arrival
            if name == "error":
                row.update(terminalType="error", clientError="sse_error")
                return None
            if name == "final":
                answer_hash = (sha256(body) if body is not None
                               else token_hash.hexdigest() if saw_token_body else None)
                finish_row(row, fields, answer_hash, len(evidence), index, data_digest, models)
                return None
        if not chunk:
            row["clientError"] = "missing_terminal_event"
            return None


def finish_row(row, fields, answer_hash, citations, index, data_digest, models):
    trace = fields.get("executionTrace")
    facts = trace.get("facts") if isinstance(trace, dict) else None
    facts = facts if isinstance(facts, dict) else {}
    state = facts.get("finalAnswer.releaseStatus", fields.get("releaseState"))
    reason = facts.get("finalAnswer.releaseReason", fields.get("abstainReason", fields.get("reason")))
    row.update(
        terminalType="final",
        executionState="EXECUTED",
        releaseState=state if isinstance(state, str) and state in RELEASE_STATES else "NOT_OBSERVED",
        abstainReason=public_label(reason, REASONS) or "runtime_lineage_missing",
        citationCount=citations,
        modelCalls=count(facts.get("chat.llm.oauthResponses", fields.get("modelCalls"))),
        searchCalls=count(facts.get("rag.dynamic.searchCalls", fields.get("searchCalls"))),
        answerBodySha256=answer_hash,
        observedModel=public_label(fields.get("observedModel"), models),
        observedProvider=public_label(fields.get("observedProvider"), PROVIDERS),
        routeId=public_label(fields.get("routeId"), models),
        fallbackCount=count(fields.get("fallbackCount")),
        fallbackReason=public_label(fields.get("fallbackReason"), REASONS),
        sessionId=count(fields.get("sessionId")),
        traceTurnId=count(fields.get("traceTurnId")),
        ragUsed=fields["ragUsed"] if type(fields.get("ragUsed")) is bool else None,
        answerMode=public_label(fields.get("answerMode"), {"balanced", "fact", "creative"}),
        finalEventIndex=index,
        finalDataChars=data_digest["chars"],
        finalDataSha256=data_digest["sha256"],
    )


def interrupt_socket(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def measure(host, port, query, model, search, timeout, request_id, emit):
    request = {
        "message": query["query"], "model": model["selected"],
        "modelSelectionMode": model["modelSelectionMode"],
        "strictModelSelection": model["strictModelSelection"],
        **search,
    }
    body = json.dumps(request, ensure_ascii=False).encode("utf-8")
    model_ids = {model["selected"], *model["alternates"], "ui-mode:local:evidence"}
    model_ids.update(name.split(":")[-1] for name in list(model_ids))
    row = {
        "queryId": query["id"], "queryHash": query["queryHash"], "category": query["category"],
        "highRisk": query["highRisk"], "riskDomain": query.get("riskDomain"),
        "releaseState": "NOT_OBSERVED", "citationCount": 0, "eventCount": 0,
        "eventTypes": Counter(), "requestedModel": model["selected"],
        "requestHash": hashlib.sha256(body).hexdigest()[:16], "executionState": "INCOMPLETE",
    }
    row.update(dict.fromkeys("""
        httpStatus clientError terminalType abstainReason ttftMs firstTokenMs firstBodyEvent
        totalMs modelCalls searchCalls answerBodySha256 observedModel observedProvider routeId
        fallbackCount fallbackReason sessionId traceTurnId ragUsed answerMode finalEventIndex
        finalDataChars finalDataSha256
    """.split()))
    started = time.monotonic()
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    timer = None
    stop = None
    try:
        connection.connect()
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            raise TimeoutError
        # The deadline also covers a peer that continually sends non-answer data.
        timer = Timer(remaining, interrupt_socket, (connection.sock,))
        timer.daemon = True
        timer.start()
        connection.request("POST", STREAM, body=body, headers={
            "Accept": "text/event-stream", "Content-Type": "application/json",
            "Connection": "close", "X-Request-Id": request_id,
        })
        with connection.getresponse() as response:
            row["httpStatus"] = response.status
            if response.status in STOP_CODES:
                stop = row["clientError"] = f"http_{response.status}"
            elif response.status != 200:
                row["clientError"] = f"http_{response.status}"
            elif response.headers.get_content_type() != "text/event-stream":
                row["clientError"] = "unexpected_content_type"
            else:
                stop = consume_stream(response, row, started, model_ids, emit)
    except TimeoutError:
        row["clientError"] = "request_timeout"
    except (OSError, http.client.HTTPException):
        row["clientError"] = "transport_error"
    finally:
        if timer is not None:
            timer.cancel()
        connection.close()
    if row["clientError"] and not stop and time.monotonic() - started >= timeout:
        row["clientError"] = "request_timeout"
    row["totalMs"] = elapsed_ms(started)
    emit({
        "rowType": "query_summary",
        **{key: row[key] for key in (
            "queryId", "queryHash", "httpStatus", "clientError", "totalMs", "eventCount", "requestHash",
        )},
    })
    return row, stop


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def benchmark(args, trace):
    host, port, target = isolated_target(args.base_url)
    queries, model, search = load_inputs(args.queries, args.pin_from)
    run_id = "chat-harmony-q20-" + uuid4().hex
    started = timestamp()
    rows = []
    stop = None
    for query in queries[:args.cap]:
        row, stop = measure(
            host, port, query, model, search, args.timeout_sec, f"{run_id}-{query['id']}",
            lambda event: trace.write(json.dumps(event, allow_nan=False) + "\n"),
        )
        rows.append(row)
        if stop:
            break
    if not stop:
        if len(rows) < len(queries):
            stop = "request_cap"
        elif any(row["clientError"] for row in rows):
            stop = "request_errors"
    timing = {}
    for metric, field in (("ttft", "ttftMs"), ("total", "totalMs")):
        values = [row[field] for row in rows if row[field] is not None]
        timing[metric + "Mean"] = round(statistics.mean(values), 2) if values else None
        timing[metric + "Max"] = max(values) if values else None
    return {
        "schema": f"awx.chat-harmony.{args.arm.lower()}.v1", "runId": run_id,
        "baseline": args.arm, "status": "COMPLETE" if stop is None else "PARTIAL",
        "startedAt": started, "completedAt": timestamp(), "finished": stop is None,
        "stopReason": stop, "target": target, "requestCap": args.cap, "requestsAttempted": len(rows),
        "modelPin": model, "searchPin": search,
        "categoryCounts": Counter(query["category"] for query in queries),
        "releaseStateCounts": Counter(row["releaseState"] for row in rows),
        "timingSummaryMs": timing, "rawQueryTextPolicy": RAW_POLICY, "results": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--queries", type=Path, default=BASELINES / "d03/q20_queries.json")
    parser.add_argument("--pin-from", type=Path, default=BASELINES / "d03/baseline_B0.json")
    parser.add_argument("--arm", choices=("B1", "B2"), required=True)
    parser.add_argument("--cap", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--timeout-sec", type=float, default=120)
    args = parser.parse_args(argv)
    if args.cap < 0 or not math.isfinite(args.timeout_sec) or args.timeout_sec <= 0:
        parser.error("--cap must be nonnegative and --timeout-sec must be finite and positive")
    temp_paths = []
    try:
        output = [args.traces.resolve(), args.out.resolve()]
        sources = {args.queries.resolve(), args.pin_from.resolve()}
        if len(set(output)) != 2 or any(
            path in sources or path.is_dir() or BASELINES in path.parents for path in output
        ):
            raise ValueError("output paths overlap")
        for path in output:
            path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output[0].parent, delete=False) as trace:
            temp_paths.append(Path(trace.name))
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output[1].parent, delete=False) as report:
                temp_paths.append(Path(report.name))
                result = benchmark(args, trace)
                json.dump(result, report, indent=2, allow_nan=False)
                report.write("\n")
        for temporary, final in zip(temp_paths, output):
            temporary.replace(final)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        parser.exit(2, "Q20 benchmark failed to read configuration or write artifacts.\n")
    finally:
        for temporary in temp_paths:
            temporary.unlink(missing_ok=True)
    return 0 if result["finished"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
