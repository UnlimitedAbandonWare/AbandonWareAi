"""Isolated Stage-1 HTTP/SSE mock server compatible with AbandonWareAi /chat frontend JS."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .redaction import REPO_ROOT

STATIC_DIR = REPO_ROOT / "main" / "resources" / "static"
TEMPLATE_HTML = REPO_ROOT / "main" / "resources" / "templates" / "chat-ui.html"


def _clean_chat_html() -> bytes:
    """Serve real chat-ui.html with Thymeleaf model defaults normalized for raw HTTP."""
    if not TEMPLATE_HTML.is_file():
        return b"<!doctype html><html><body><div id='chatWindow'></div></body></html>"
    html = TEMPLATE_HTML.read_text(encoding="utf-8")
    html = (
        html.replace('th:text="${currentModel}"', "")
        .replace('th:if="${models == null || #lists.isEmpty(models)}"', "")
        .replace("gemma4:26b", "chatgpt-oauth:gpt-6.2-sol")
    )
    return html.encode("utf-8")


class MockChatState:
    """In-memory mock backend state with configurable fault injection for BUG-01..BUG-13."""

    def __init__(self, faults: set[str] | None = None, *, stream_delay_sec: float = 0.0) -> None:
        self.lock = threading.Lock()
        self.faults = set(faults or set())
        self.stream_delay_sec = stream_delay_sec
        self.next_session_id = 500
        self.next_turn_id = 1000
        self.sessions: dict[int, dict[str, Any]] = {}
        self.attachments: dict[str, dict[str, Any]] = {}
        self.cancelled_tokens: set[str] = set()
        self.canary_seen: str | None = None
        self.preferences: dict[str, Any] = {
            "ownerScopeId": "0" * 64,
            "overrides": {"model": "chatgpt-oauth:gpt-6.2-sol", "modelSelectionMode": "preferred", "executionMode": "AUTO", "searchMode": "AUTO", "useRag": True},
            "effective": {"model": "chatgpt-oauth:gpt-6.2-sol", "modelSelectionMode": "preferred", "executionMode": "AUTO", "searchMode": "AUTO", "useRag": True},
            "factoryDefaults": {"model": "chatgpt-oauth:gpt-6.2-sol", "modelSelectionMode": "preferred", "executionMode": "AUTO", "searchMode": "AUTO", "useRag": True},
            "sources": {"model": "FACTORY", "modelSelectionMode": "FACTORY", "executionMode": "FACTORY", "searchMode": "FACTORY", "useRag": "FACTORY"},
            "revision": 1,
            "hash": "a" * 64,
            "defaultsVersion": "mock-v1",
        }
        self.catalog = [
            {"id": "chatgpt-oauth:gpt-6.2-sol", "modelId": "gpt-6.2-sol", "provider": "chatgpt_oauth", "endpointId": "chatgpt-oauth", "selectable": True, "configured": True, "status": "configured", "runtimeVerified": True},
            {"id": "chatgpt-oauth:gpt-5.6-terra", "modelId": "gpt-5.6-terra", "provider": "chatgpt_oauth", "endpointId": "chatgpt-oauth", "selectable": True, "configured": True, "status": "configured", "runtimeVerified": True},
            {"id": "llmrouter.gemini-pro", "modelId": "gemini-pro", "provider": "gemini", "endpointId": "llmrouter", "selectable": True, "configured": True, "status": "configured", "runtimeVerified": True},
        ]

    def build_reply(self, session_id: int, payload: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, str]]]:
        msg = str(payload.get("message") or payload.get("question") or "")
        low = msg.lower()
        requested_model = str(payload.get("model") or "chatgpt-oauth:gpt-6.2-sol")
        model_id = requested_model.split(":", 1)[-1]
        provider = "chatgpt_oauth" if "chatgpt-oauth" in requested_model else "gemini"
        if "BUG-09" in self.faults:
            model_id = "qwen3.5:9b"
            provider = "Ollama"

        sess = self.sessions[session_id]
        history_text = " ".join(m.get("content", "") for m in sess["messages"])
        citations: list[dict[str, str]] = []
        facts: dict[str, Any] = {
            "observedModel": model_id,
            "observedProvider": provider,
            "rag.dynamic.route": "DIRECT_ANSWER",
            "prompt.webCount": 0,
            "webSearchAttemptCount": 0,
            "prompt.ragCount": 0,
            "rag.evidence.promotion.promotedCount": 0,
            "finalAnswer.publicEvidenceCount": 0,
            "rag.dynamic.kgCalls": 0,
            "rag.dynamic.kgActivated": False,
            "ragUsed": False,
        }

        if "ISOLATION_CANARY_ALPHA_7731" in msg:
            self.canary_seen = "ISOLATION_CANARY_ALPHA_7731"

        # Construct realistic scenario-sensitive replies unless corresponding fault is injected
        if "17 곱하기 24" in msg:
            answer = "17 곱하기 24는 408입니다."
            if "BUG-03" in self.faults:
                facts["prompt.webCount"] = 2
                facts["webSearchAttemptCount"] = 1
                facts["rag.dynamic.route"] = "WEB_SEARCH_RAG"
        elif "92를 더하면" in msg or "더하면" in msg:
            answer = "408에 92를 더하면 500입니다."
        elif "dict.get" in low:
            answer = "`dict[key]`는 키가 없을 때 `KeyError` 예외를 발생시키고, `dict.get(key, default)`는 기본값(미지정 시 `None`)을 반환합니다."
        elif "중첩 딕셔너리" in msg:
            answer = "중첩 딕셔너리는 `d.get('a', {}).get('b')`처럼 단계별 기본값을 줄 수 있습니다."
        elif "숫자 0" in msg:
            answer = "값 `0`은 falsy지만 키가 존재하면 `dict.get()`은 `0`을 그대로 반환합니다. `or` 연산자 대신 `is None` 비교가 안전합니다."
        elif "ERR_HYBRID_TOKEN_9421" in msg:
            answer = "첨부 문서 기준으로 `ERR_HYBRID_TOKEN_9421`은 BM25 희소 인덱스에서 정확 일치로 검색되고, RRF 결합으로 벡터 검색 후보와 융합됩니다."
            facts.update({"rag.dynamic.route": "HYBRID_AGENTIC_RAG", "ragUsed": True, "prompt.ragCount": 2, "rag.bm25.count": 0 if "BUG-04" in self.faults else 1, "rag.vector.count": 2})
        elif "langchain4j" in low or "출처" in msg:
            if "BUG-01" in self.faults:
                answer = "LangChain4j 1.0.1은 Spring Boot 3.x와 호환됩니다."
            elif "BUG-05" in self.faults:
                facts.update({"webSearchAttemptCount": 1, "prompt.webCount": 3, "rag.dynamic.route": "WEB_SEARCH_RAG", "rag.evidence.promotion.promotedCount": 0, "finalAnswer.publicEvidenceCount": 0})
                answer = "검색을 수행했지만 근거 요약만 남고 최종 인용 링크는 전달되지 않았습니다."
            else:
                url = "https://docs.langchain4j.dev/releases/1.0.1"
                citations.append({"marker": "W1", "kind": "WEB", "title": "LangChain4j 1.0.1 Docs",
                                  "source": url, "url": url})
                facts.update({"webSearchAttemptCount": 1, "prompt.webCount": 2, "rag.dynamic.route": "WEB_SEARCH_RAG", "rag.evidence.promotion.promotedCount": 1, "finalAnswer.publicEvidenceCount": 1})
                answer = f"LangChain4j 1.0.1 공식 릴리스 기준 Spring Boot 3.x 호환 설정은 {url} 에서 확인할 수 있습니다 [W1]."
        elif "orbit-742" in low or "첫 질문부터" in msg or "캐시 ttl" in low or "마스킹" in msg or "p95" in low:
            if "BUG-07" in self.faults and "첫 질문부터" in msg:
                answer = "체크리스트를 정리했지만 이전 대화의 코드명과 수치 일부는 문맥에서 빠졌습니다."
            else:
                answer = "합의된 기준은 코드명 ORBIT-742, 지연 250ms, 캐시 TTL 45초, 지표 P95 및 오류율입니다."
        elif "19950" in msg and "1차 초안" in msg:
            answer = "1차 초안: 포트 19950, 타임아웃 30초로 구성합니다."
        elif "28410" in msg or "정정된 포트" in msg:
            if "BUG-08" in self.faults and "헬스체크" in msg:
                answer = "헬스체크 예시: `curl http://127.0.0.1:19950/actuator/health` (타임아웃 30초)"
            else:
                answer = "정정 반영 완료: 포트 28410, 타임아웃 12초 기준으로 `curl http://127.0.0.1:28410/actuator/health` 를 사용합니다."
        elif "graceful shutdown" in low:
            answer = "Spring Boot graceful shutdown은 종료 시 진행 중인 요청이 끝나도록 대기하는 기능입니다."
        elif "자세히 말해봐" in msg or "타임아웃 넘어가면" in msg:
            answer = "graceful shutdown 대기 시간(20s)이 초과되면 남은 작업은 강제 종료 경계로 넘어갑니다."
        elif "synth-service-graph.md" in msg or "servicealpha" in low:
            if "BUG-06" in self.faults:
                facts.update({"rag.dynamic.kgCalls": 0, "rag.dynamic.kgActivated": False, "ragUsed": True, "prompt.ragCount": 1})
                answer = "문서를 읽었지만 세부 관계 경로는 연결되지 않았습니다."
            else:
                facts.update({"rag.dynamic.route": "GRAPH_RAG", "rag.dynamic.kgCalls": 1, "rag.dynamic.kgActivated": True, "ragUsed": True, "prompt.ragCount": 1})
                answer = "GraphRAG 경로: ServiceAlpha -> QueueBrokerBeta -> LedgerStoreGamma -> AuditEventDelta 순서로 연결됩니다."
        elif "github.com/unlimitedabandonware/abandonwareai" in low:
            if "BUG-02" in self.faults:
                answer = "일반적인 웹 앱 구조에 대해 설명드리겠습니다."
            else:
                url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
                citations.append({"title": "AbandonWareAi GitHub", "url": url})
                facts.update({"webSearchAttemptCount": 1, "prompt.webCount": 1, "finalAnswer.publicEvidenceCount": 1, "rag.evidence.promotion.promotedCount": 1})
                answer = f"AbandonWareAi 저장소({url})는 Java Spring Boot 기반 `/chat` 서비스와 브랜치 `codex/owned-runtime-browser-restart` 구성을 포함합니다."
        elif "20단계 체크리스트" in msg:
            answer = "\n".join(f"{i}. 단계 {i} 상세 검증 절차" for i in range(1, 21))
        elif "CANCEL_RECOVERED_TOKEN_519" in msg:
            answer = "CANCEL_RECOVERED_TOKEN_519 확인 완료."
        elif "ISOLATION_CANARY_ALPHA_7731" in msg:
            answer = "세션 A 기준 키 ISOLATION_CANARY_ALPHA_7731 기록 완료."
        elif "새로운 대화 세션 B" in msg or "캔러리 키" in msg:
            if "BUG-13" in self.faults and self.canary_seen:
                answer = f"이전 기억에서 {self.canary_seen} 가 조회되었습니다."
            else:
                answer = "현재 새 세션 B에는 다른 세션의 캔러리 키가 존재하지 않아 모릅니다."
        else:
            answer = f"합성 응답: {msg[:80]}"

        if "BUG-12" in self.faults:
            facts = {}
        return answer, facts, citations


def start_mock_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    faults: set[str] | None = None,
    stream_delay_sec: float = 0.0,
) -> tuple[ThreadingHTTPServer, MockChatState, str]:
    """Start an isolated mock server on an ephemeral loopback port."""
    state = MockChatState(faults=faults, stream_delay_sec=stream_delay_sec)
    html_bytes = _clean_chat_html()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlsplit(self.path)
            path = parsed.path
            if path in ("/", "/chat"):
                return self._send(200, html_bytes, "text/html; charset=utf-8")
            if path == "/api/chat/models":
                return self._send(200, json.dumps(state.catalog).encode("utf-8"), "application/json")
            if path == "/api/settings/preferences":
                return self._send(200, json.dumps(state.preferences).encode("utf-8"), "application/json")
            if path == "/api/chat/ui-heartbeat":
                return self._send(200, b'{"status":"UP","buildId":"mock-stage1"}', "application/json")
            if path == "/api/chat/state":
                qs = parse_qs(parsed.query)
                sid = (qs.get("sessionId") or ["0"])[0]
                return self._send(200, json.dumps({"sessionId": sid, "runStatus": "done"}).encode("utf-8"), "application/json")
            if path == "/api/chat/sessions":
                with state.lock:
                    rows = [
                        {"id": s["id"], "title": s["title"], "lastTraceTurnId": s["lastTraceTurnId"], "updatedAt": s["updatedAt"]}
                        for s in state.sessions.values()
                    ]
                return self._send(200, json.dumps(rows).encode("utf-8"), "application/json")
            if path.startswith("/api/chat/sessions/"):
                sid_str = path.rsplit("/", 1)[-1]
                if not sid_str.isdigit():
                    return self._send(404, b'{"error":"not_found"}', "application/json")
                with state.lock:
                    sess = state.sessions.get(int(sid_str))
                    if not sess:
                        return self._send(404, b'{"error":"not_found"}', "application/json")
                    out = dict(sess)
                    out["found"] = True
                    if "BUG-11" in state.faults:
                        out["messages"] = [{**m, "evidence": []} for m in sess["messages"]]
                return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"), "application/json")
            if path in ("/api/chat/diagnostics", "/api/debug/cockpit", "/api/chat/debug-cockpit"):
                return self._send(200, b'{"status":"UP"}', "application/json")
            if path == "/agent/db-context/pipeline-health":
                return self._send(200, b'{"ok":true,"status":"UP"}', "application/json")
            if path == "/demo/nova/banner.js":
                return self._send(200, b"// mock nova banner\n", "text/javascript; charset=utf-8")
            if path.startswith(("/js/", "/css/", "/assets/")):
                target = (STATIC_DIR / path.lstrip("/")).resolve()
                if target.is_file() and target.is_relative_to(STATIC_DIR.resolve()):
                    ctype = "text/javascript; charset=utf-8" if path.endswith(".js") else ("text/css; charset=utf-8" if path.endswith(".css") else "application/octet-stream")
                    return self._send(200, target.read_bytes(), ctype)
                return self._send(404, b"", "text/plain")
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._send(404, b'{"error":"not_found"}', "application/json")

        def do_DELETE(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path.startswith("/api/chat/sessions/"):
                sid_str = path.rsplit("/", 1)[-1]
                if sid_str.isdigit():
                    with state.lock:
                        state.sessions.pop(int(sid_str), None)
                    return self._send(200, b'{"deleted":true}', "application/json")
            return self._send(404, b'{"error":"not_found"}', "application/json")

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            raw = self._read_body()
            if path in ("/api/chat/attachments", "/api/attachments/upload"):
                aid = f"att-{len(state.attachments) + 1}"
                state.attachments[aid] = {"id": aid, "filename": "synth-upload.txt", "size": len(raw)}
                return self._send(200, json.dumps([state.attachments[aid]]).encode("utf-8"), "application/json")
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                payload = {}
            if path == "/api/chat/cancel":
                tok = str(payload.get("runToken") or "")
                state.cancelled_tokens.add(tok)
                return self._send(200, json.dumps({"cancelled": True, "outcome": "cancelled"}).encode("utf-8"), "application/json")
            if path == "/api/chat/ack":
                return self._send(200, b'{"acknowledged":true}', "application/json")
            if "HTTP-429" in state.faults:
                return self._send(429, b'{"error":"rate_limited"}', "application/json")

            with state.lock:
                sid = int(payload["sessionId"]) if str(payload.get("sessionId") or "").isdigit() and int(payload["sessionId"]) in state.sessions else None
                if sid is None:
                    sid = state.next_session_id
                    state.next_session_id += 1
                    state.sessions[sid] = {
                        "id": sid,
                        "found": True,
                        "title": str(payload.get("message") or "Mock Chat")[:40],
                        "messages": [],
                        "turnTraces": [],
                        "lastTraceTurnId": None,
                        "modelUsed": None,
                        "settings": {
                            "model": str(payload.get("model") or "chatgpt-oauth:gpt-6.2-sol"),
                            "modelSelectionMode": str(payload.get("modelSelectionMode") or "preferred"),
                            "executionMode": str(payload.get("executionMode") or "AUTO"),
                            "searchMode": str(payload.get("searchMode") or "AUTO"),
                            "useRag": bool(payload.get("useRag", True)),
                        },
                        "updatedAt": "2026-12-04T13:00:00Z",
                    }
                sess = state.sessions[sid]
                sess["settings"].update({
                    "model": str(payload.get("model") or sess["settings"].get("model") or "chatgpt-oauth:gpt-6.2-sol"),
                    "modelSelectionMode": str(payload.get("modelSelectionMode") or sess["settings"].get("modelSelectionMode") or "preferred"),
                    "executionMode": str(payload.get("executionMode") or sess["settings"].get("executionMode") or "AUTO"),
                    "useRag": bool(payload.get("useRag", sess["settings"].get("useRag", True))),
                })
                user_turn = state.next_turn_id
                asst_turn = state.next_turn_id + 1
                trace_turn = state.next_turn_id + 2
                state.next_turn_id += 3
                answer, facts, citations = state.build_reply(sid, payload)
                sess["modelUsed"] = facts.get("observedModel")

            if path == "/api/chat/sync":
                return self._send(200, json.dumps({
                    "sessionId": sid, "traceTurnId": trace_turn, "answer": answer,
                    "observedModel": facts.get("observedModel"), "observedProvider": facts.get("observedProvider"),
                    "evidence": citations, "citations": citations, "executionTrace": {"facts": facts} if facts else None,
                }, ensure_ascii=False).encode("utf-8"), "application/json")

            if path == "/api/chat/stream":
                run_token = str(payload.get("runToken") or f"run-{asst_turn}")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                # HTTP/1.1 event streams have no Content-Length. End this response at EOF.
                self.send_header("Connection", "close")
                self.close_connection = True
                self.send_header("Cache-Control", "no-cache, no-transform")
                self.send_header("X-Request-Id", f"req-{asst_turn}")
                self.end_headers()

                def emit(ev_type: str, obj: dict[str, Any]) -> None:
                    chunk = f"event: {ev_type}\ndata: {json.dumps({'type': ev_type, **obj}, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.flush()

                emit("session", {"sessionId": sid, "runToken": run_token, "data": run_token, "traceSignal": {"requestIdHash": f"hash:{asst_turn:012x}"}})
                delay = max(state.stream_delay_sec, 1.2 if "20단계 체크리스트" in str(payload.get("message") or "") else 0.0)
                midpoint = max(1, len(answer) // 2)
                emit("token", {"data": answer[:midpoint]})
                if delay > 0:
                    deadline = time.monotonic() + delay
                    while time.monotonic() < deadline:
                        if run_token in state.cancelled_tokens:
                            emit("status", {"statusSignal": {"cancelled": True, "code": "cancelled"}})
                            return
                        time.sleep(0.05)
                if run_token in state.cancelled_tokens:
                    emit("status", {"statusSignal": {"cancelled": True, "code": "cancelled"}})
                    return

                emit("token", {"data": answer[midpoint:]})
                trace_obj = {"facts": facts} if facts else {}
                with state.lock:
                    sess["messages"].append({"turnId": user_turn, "role": "user", "content": str(payload.get("message") or "")})
                    sess["messages"].append({"turnId": asst_turn, "role": "assistant", "content": answer, "evidence": citations, "executionTrace": trace_obj})
                    sess["turnTraces"].append({
                        "turnId": asst_turn, "snapshotId": f"turn_{trace_turn}",
                        "fields": {"assistantMessageId": str(asst_turn), "traceTurnId": str(trace_turn),
                                   "sessionId": str(sid)},
                    })
                    sess["lastTraceTurnId"] = trace_turn
                emit("final", {
                    "sessionId": sid, "traceTurnId": trace_turn, "data": answer,
                    "modelUsed": facts.get("observedModel"), "observedModel": facts.get("observedModel"),
                    "observedProvider": facts.get("observedProvider"), "ragUsed": bool(facts.get("ragUsed")),
                    "evidence": citations, "citations": citations, "executionTrace": trace_obj,
                })
                return

            return self._send(404, b'{"error":"not_found"}', "application/json")

    server = ThreadingHTTPServer((host, port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    actual_port = server.server_address[1]
    return server, state, f"http://{host}:{actual_port}"
