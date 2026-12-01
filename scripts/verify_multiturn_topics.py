#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_multiturn_topics -- Turn 1->2->3 cross-topic continuity harness.

Replays the MultiTurnCrossTopicContinuityTest scenarios against
/api/chat/stream SSE and judges three things per turn:

  * body materialized   -- one non-blank final body on the original session
  * no sentinel         -- OutputSanitizer MISSING_BODY_NOTICE / BLANK_FALLBACK /
                           DIAGNOSTICS_REMOVED_FALLBACK never stands in as the body
  * topic signal        -- turns 2..3 match lexical indicators for the topic

Reports an SSE and lexical smoke check. Model and evidence metadata are
observations. Semantic continuity and source support require separate checks.

Four topics, three turns each (same session, follow-ups lean on prior turns):

  genshin-vesna   원신/베스나   character -> pairing -> weapon follow-up
  spring-tx       Spring        @Transactional -> propagation -> rollbackFor
  gpu-rtx3090     하드웨어      RTX 3090 TDP -> PSU wattage -> thermals
  policy-jobs     정책          국민취업지원제도 자격 -> 지원금 -> 신청처

Modes:
  --mock            (default) canned SSE per turn; zero network, exit 0 on PASS
  --live <base>     POST each turn to <base>/api/chat/stream, threading the
                    sessionId returned by the stream across turns (body field
                    + X-Session-Id header), one request per turn, no retry

Secret policy: raw prompts/bodies never reach stdout -- chars + sha12 only,
plus the scenario keyword ids that matched. Errors keep code-shaped data;
free-form error text is reported as sha12.

Usage:
  python -B scripts/verify_multiturn_topics.py --mock [--out result.json]
  python -B scripts/verify_multiturn_topics.py --live http://127.0.0.1:18180 \
      --model llmrouter.auto --mode auto --timeout 180

Exit codes: 0 = every scenario PASS, 1 = any scenario FAIL, 2 = transport/usage.
"""
from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings_defaults_sse_observe as obs

SCHEMA = "awx.verify-multiturn-topics.v1"
ERROR_TYPES = {"error", "stream_failed"}
OTHER_TERMINAL_TYPES = obs.TERMINAL_TYPES - ERROR_TYPES - {"final"}
BODY_KEYS = ("data", "delta", "text", "content", "answer", "body", "chunk",
             "html", "message")

# OutputSanitizer.java:14-20 -- the three canned bodies a degraded pipeline can
# stand in for the answer. Matched as substrings so locale/whitespace variants
# and the "evidence answer body" variant still count as sentinels.
SENTINEL_MARKERS = (
    "응답 본문을 확보하지 못했습니다",
    "answer body was blank",
    "answer body was removed",
)

ERROR_CODE_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.\-]{1,60}$")

# Scenarios mirror src/test/java/.../MultiTurnCrossTopicContinuityTest.java.
# retainKeywords: a turn-2/3 body that hits none of these has drifted off the
# topic the earlier turns anchored (Generous domain words keep false positives
# low; a real drift -- e.g. answering about GPUs on the policy topic -- hits 0).
TOPICS = [
    {
        "id": "genshin-vesna",
        "label": "원신/베스나",
        "anchor": "베스나",
        "retainKeywords": [
            "베스나", "vesna", "원신", "스네즈나야", "스커크", "한손검",
            "나비의 우화", "별 확산", "겨울군", "무기",
        ],
        "turns": [
            "원신에서 베스나는 누구냐?",
            "조화가 좋은 캐릭터는 누구냐?",
            "그 캐릭터 무기는 뭐가 좋아?",
        ],
        "mockAnswers": [
            "베스나(Vesna)는 원신의 스네즈나야 출신 캐릭터다.",
            "베스나와 조합할 캐릭터는 보유 캐릭터와 팀 역할을 기준으로 고를 수 있다.",
            "베스나에게 맞는 무기는 운용하는 역할과 보유 장비에 따라 달라진다.",
        ],
    },
    {
        "id": "spring-tx",
        "label": "Spring/@Transactional",
        "anchor": "Spring @Transactional",
        "retainKeywords": [
            "@transactional", "transactional", "트랜잭션", "propagation",
            "rollback", "rollbackfor", "required", "requires_new",
            "spring", "스프링", "프록시", "커밋", "전파",
        ],
        "turnKeywords": {
            1: ("propagation", "required", "전파"),
            2: ("rollbackfor", "rollback", "롤백"),
        },
        "turns": [
            "@Transactional은 어떻게 동작해?",
            "propagation 속성은 어떻게 설정해?",
            "rollbackFor는 언제 써야 해?",
        ],
        "mockAnswers": [
            "@Transactional은 프록시가 메서드 진입 시 트랜잭션을 열고 반환 시 커밋한다.",
            "propagation은 REQUIRED, REQUIRES_NEW 등으로 트랜잭션 전파 방식을 정한다.",
            "rollbackFor는 checked 예외까지 트랜잭션 롤백 대상으로 확장할 때 지정한다.",
        ],
    },
    {
        "id": "gpu-rtx3090",
        "label": "하드웨어/RTX 3090",
        "anchor": "RTX 3090",
        "retainKeywords": [
            "rtx", "3090", "tdp", "파워", "750w", "350w", "발열",
            "그래픽", "gpu", "전력", "쿨링", "전원부", "팬",
        ],
        "turns": [
            "RTX 3090의 TDP는 몇 W야?",
            "그 카드에 맞는 파워 용량은?",
            "발열 관리 방법도 알려줘",
        ],
        "mockAnswers": [
            "RTX 3090의 TDP는 약 350W다.",
            "RTX 3090에는 750W 이상 파워가 권장된다.",
            "RTX 3090은 350W급 발열이 크므로 케이스 흡기·배기 팬 구성과 팬 커브 조정이 중요하다.",
        ],
    },
    {
        "id": "policy-jobs",
        "label": "정책/국민취업지원제도",
        "anchor": "국민취업지원제도",
        "retainKeywords": [
            "국민취업지원제도", "구직촉진수당", "지원금", "수당", "신청",
            "자격", "취업", "50만", "고용센터", "고용24",
        ],
        "turns": [
            "국민취업지원제도 신청 자격이 어떻게 돼?",
            "월 지원금은 얼마야?",
            "신청은 어디서 해?",
        ],
        "mockAnswers": [
            "국민취업지원제도는 소득과 연령 등 유형별 자격 요건이 있다.",
            "국민취업지원제도는 유형에 따라 월 50만 원 수준의 구직촉진수당을 지급한다.",
            "국민취업지원제도는 고용센터 방문 또는 고용24 온라인으로 신청할 수 있다.",
        ],
    },
]


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _event_text(payload):
    """Body text out of one SSE payload; ChatStreamEvent.data wins."""
    if isinstance(payload, dict):
        for key in BODY_KEYS:
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    if isinstance(payload, str) and payload:
        return payload
    return None


def _coerce_session_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if raw.lower().startswith("chat-"):
            raw = raw[5:].strip()
        if raw.isdigit():
            return int(raw)
    return None


def _model_id(value):
    if isinstance(value, str) and ERROR_CODE_RE.fullmatch(value.replace(":", "-").replace("/", "-")):
        return None if obs.SECRETISH_RE.search(value) else value
    return None


def extract_turn(raw_sse: str) -> dict:
    """Saved/live SSE text -> measurement dict (no network in this path)."""
    events = obs.parse_sse(raw_sse)
    errors = []
    event_types = {}
    terminal = None
    final_payload = {}
    session_ids = set()
    assembled = ""
    truncated = 0

    for index, event in enumerate(events):
        payload = None
        try:
            payload = json.loads(event["data"])
        except json.JSONDecodeError:
            pass
        event_name = event["event"]
        payload_type = payload.get("type") if isinstance(payload, dict) else None
        if not isinstance(payload_type, str):
            payload_type = None
        etype = (payload_type or event_name) if event_name == "message" else event_name
        event_types[etype] = event_types.get(etype, 0) + 1
        if event.get("truncated"):
            truncated += 1
        if etype in ERROR_TYPES or payload_type in ERROR_TYPES:
            body = _event_text(payload if payload is not None else event["data"])
            errors.append(body or (etype if etype in ERROR_TYPES else payload_type))
        if etype in {"session", "final"} and isinstance(payload, dict):
            session_id = _coerce_session_id(payload.get("sessionId"))
            if session_id is not None:
                session_ids.add(session_id)
        if etype == "final":
            final_payload = payload if isinstance(payload, dict) else {}
            final_data = final_payload.get("data")
            assembled = final_data if isinstance(final_data, str) else ""
            terminal = {"event": etype, "eventIndex": index}

    tail = raw_sse.replace("\r\n", "\n").rsplit("\n\n", 1)[-1]
    if not truncated and re.search(r"(?m)^(?:event|data):", tail):
        truncated = 1

    observation = final_payload.get("observation")
    nested_model = observation.get("observedModel") if isinstance(observation, dict) else None
    evidence = final_payload.get("evidence")
    sentinel_hits = [marker for marker in SENTINEL_MARKERS
                     if marker in assembled.casefold()]
    return {
        "body": assembled,
        "bodyChars": len(assembled),
        "bodySha12": sha12(assembled) if assembled else None,
        "sessionId": _coerce_session_id(final_payload.get("sessionId")),
        "sessionConflict": len(session_ids) > 1,
        "reportedModelUsed": _model_id(final_payload.get("modelUsed")),
        "observedModel": _model_id(final_payload.get("observedModel") or nested_model),
        "evidenceCount": len(evidence) if isinstance(evidence, list) else None,
        "generationTerminated": final_payload.get("generationTermination") is not None,
        "terminal": terminal,
        "eventCount": len(events),
        "eventTypes": event_types,
        "errorCount": len(errors),
        "errors": [part if ERROR_CODE_RE.match(part) else "sha12:" + sha12(part)
                   for part in errors],
        "sentinelHits": sentinel_hits,
        "truncatedEvents": truncated,
    }


def judge_turn(extract: dict, topic: dict, turn_index: int) -> dict:
    """extract + scenario contract -> PASS/FAIL verdict with reason codes."""
    reasons = []
    if extract["eventCount"] == 0:
        reasons.append("no_sse_events")
    elif extract["terminal"] is None:
        reasons.append("no_final_event")
    elif extract["eventTypes"].get("final") != 1:
        reasons.append("multiple_final_events")
    if OTHER_TERMINAL_TYPES.intersection(extract["eventTypes"]):
        reasons.append("extra_terminal_events")
    if extract["truncatedEvents"]:
        reasons.append("truncated_events")
    if extract["errorCount"] > 0:
        reasons.append("sse_error_events")
    if extract["generationTerminated"]:
        reasons.append("generation_terminated")
    if not extract["body"].strip():
        reasons.append("empty_body")
    if extract["sentinelHits"]:
        reasons.append("sentinel_body")
    if extract["sessionId"] is None or extract["sessionId"] <= 0:
        reasons.append("session_unobserved")
    if extract["sessionConflict"]:
        reasons.append("session_conflict")
    matched = matched_keywords(extract["body"], topic, turn_index)
    require_turns = topic.get("requireTopicTurns", (1, 2))
    require_topic = bool(require_turns) and turn_index in require_turns
    if require_topic and not matched and extract["body"].strip():
        reasons.append("topic_drift")
    return {
        "turn": turn_index + 1,
        "status": "PASS" if not reasons else "FAIL",
        "reasons": reasons,
        "matchedKeywords": matched,
        "bodyChars": extract["bodyChars"],
        "bodySha12": extract["bodySha12"],
        "sessionId": extract["sessionId"],
        "reportedModelUsed": extract["reportedModelUsed"],
        "observedModel": extract["observedModel"],
        "evidenceCount": extract["evidenceCount"],
        "terminal": extract["terminal"],
        "eventCount": extract["eventCount"],
        "sentinelHits": extract["sentinelHits"],
        "_requireTopic": require_topic,
    }


def matched_keywords(body: str, topic: dict, turn_index: int) -> list:
    lowered = body.lower()
    candidates = topic.get("turnKeywords", {}).get(turn_index, topic["retainKeywords"])
    return [kw for kw in candidates if kw.lower() in lowered]


def mock_sse(body: str, session_id: int) -> str:
    """Server-shaped SSE: session + token chunks + final (ChatStreamEvent)."""
    events = [
        ("session", {"type": "session", "sessionId": session_id}),
    ]
    chunk = max(1, len(body) // 3)
    for offset in range(0, len(body), chunk):
        events.append(("token", {"type": "token",
                                 "data": body[offset:offset + chunk]}))
    events.append(("final", {"type": "final", "data": body,
                             "sessionId": session_id}))
    return "".join(
        "event: %s\ndata: %s\n\n" % (name, json.dumps(payload, ensure_ascii=False))
        for name, payload in events)


class MockTransport:
    """Canned per-turn SSE; answers default to each topic's mockAnswers."""

    def __init__(self, answers: dict | None = None, session_id: int = 42):
        # answers: {topic_id: [turn1_body, turn2_body, turn3_body]}
        self._answers = answers or {}
        self._session_id = session_id
        self.requests = []

    def send(self, topic: dict, turn_index: int, message: str,
             session_id: int | None) -> dict:
        self.requests.append({"topicId": topic["id"], "turn": turn_index + 1,
                              "sessionId": session_id})
        bodies = self._answers.get(topic["id"], topic["mockAnswers"])
        body = bodies[turn_index] if turn_index < len(bodies) else ""
        return {"httpStatus": 200, "sse": mock_sse(body, self._session_id),
                "elapsedMs": 0.0}


class LiveTransport:
    """POST each turn to <base>/api/chat/stream; thread sessionId; no retry."""

    def __init__(self, base: str, model: str, mode: str, max_tokens: int,
                 timeout: float, use_rag: bool = False, use_web: bool = False):
        self.base = base.rstrip("/")
        self.model = model
        self.mode = mode
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.use_rag = bool(use_rag)
        self.use_web = bool(use_web)
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar)
        )

    def send(self, topic: dict, turn_index: int, message: str,
             session_id: int | None) -> dict:
        request_id = "devin-mt20-w19-%d-%d" % (int(time.time() * 1000), os.getpid())
        body = {
            "message": message,
            "model": self.model,
            "modelSelectionMode": self.mode,
            "useRag": self.use_rag,
            "useWebSearch": self.use_web,
            "maxTokens": self.max_tokens,
        }
        if session_id is not None:
            body["sessionId"] = session_id
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "X-Request-Id": request_id,
        }
        if session_id is not None:
            headers["X-Session-Id"] = str(session_id)
        request = urllib.request.Request(
            self.base + "/api/chat/stream",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            method="POST", headers=headers)
        started = time.monotonic()
        chunks, status = [], 0
        try:
            with self._opener.open(request, timeout=self.timeout) as resp:
                status = resp.status
                read_chunk = getattr(resp, "read1", resp.read)
                while True:
                    chunk = read_chunk(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
        except urllib.error.HTTPError as failure:
            status = failure.code
            try:
                chunks.append(failure.read())
            except OSError:
                pass
        except OSError as failure:
            return {"httpStatus": 0, "sse": "",
                    "elapsedMs": (time.monotonic() - started) * 1000.0,
                    "transportError": type(failure).__name__}
        return {"httpStatus": status,
                "sse": b"".join(chunks).decode("utf-8", errors="replace"),
                "elapsedMs": (time.monotonic() - started) * 1000.0,
                "requestHash": sha12(request_id)}


def run_scenario(topic: dict, transport, scenario_index: int) -> dict:
    """Turn 1->2->3 on one session; returns per-turn verdicts + status."""
    turns, session_id = [], None
    for index, message in enumerate(topic["turns"]):
        result = transport.send(topic, index, message, session_id)
        if "transportError" in result:
            turns.append({
                "turn": index + 1, "status": "FAIL",
                "reasons": ["transport_error"],
                "transportError": result["transportError"],
                "matchedKeywords": [], "bodyChars": 0, "bodySha12": None,
                "sessionId": session_id, "terminal": None, "eventCount": 0,
                "sentinelHits": [],
            })
            if index == 0:
                break
            continue
        extract = extract_turn(result["sse"])
        verdict = judge_turn(extract, topic, index)
        if session_id is not None and extract["sessionId"] != session_id:
            verdict["status"] = "FAIL"
            verdict["reasons"].append("session_changed")
        verdict["httpStatus"] = result["httpStatus"]
        if result["httpStatus"] != 200:
            verdict["status"] = "FAIL"
            if "http_error" not in verdict["reasons"]:
                verdict["reasons"].append("http_error")
        verdict["elapsedMs"] = round(result.get("elapsedMs", 0.0), 1)
        verdict.pop("_requireTopic", None)
        turns.append(verdict)
        if index == 0 and verdict["status"] == "PASS":
            session_id = extract["sessionId"]
        if result["httpStatus"] in {401, 403, 429} or (index == 0 and session_id is None):
            break
    status = "PASS" if len(turns) == len(topic["turns"]) and all(
        t["status"] == "PASS" for t in turns) else "FAIL"
    return {
        "topicId": topic["id"], "label": topic["label"],
        "anchor": topic["anchor"], "status": status,
        "turns": turns, "finalSessionId": session_id,
    }


def run_all(transport, topics=None, mode: str = "mock") -> dict:
    topics = TOPICS if topics is None else topics
    scenarios = []
    for i, topic in enumerate(topics):
        scenario = run_scenario(topic, transport, i)
        scenarios.append(scenario)
        if any(turn.get("httpStatus") in {401, 403, 429} for turn in scenario["turns"]):
            break
    passed = sum(1 for s in scenarios if s["status"] == "PASS")
    total_turns = sum(len(s["turns"]) for s in scenarios)
    failed_turns = sum(1 for s in scenarios for t in s["turns"]
                       if t["status"] == "FAIL")
    return {
        "schema": SCHEMA,
        "toolId": "verify_multiturn_topics",
        "mode": mode,
        "status": "PASS" if passed == len(topics) else "FAIL",
        "judgmentScope": "sse_and_lexical_smoke",
        "scenarioCount": len(scenarios),
        "passCount": passed,
        "failCount": len(scenarios) - passed,
        "unrunScenarioCount": len(topics) - len(scenarios),
        "turnCount": total_turns,
        "failedTurns": failed_turns,
        "sentinelMarkers": list(SENTINEL_MARKERS),
        "scenarios": scenarios,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Turn 1->2->3 multi-topic continuity verifier "
                    "for /api/chat/stream (offline --mock default)")
    mode_group = ap.add_mutually_exclusive_group()
    mode_group.add_argument("--mock", action="store_true",
                            help="canned SSE, zero network (default)")
    mode_group.add_argument("--live", metavar="BASE_URL",
                            help="POST each turn to BASE_URL/api/chat/stream")
    ap.add_argument("--model", default="llmrouter.auto")
    ap.add_argument("--mode", default="auto",
                    choices=["strict", "preferred", "auto"])
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--topic", default="",
                    help="run only this topic id (default: all four)")
    ap.add_argument("--use-rag", action="store_true",
                    help="set useRag=true on --live requests")
    ap.add_argument("--use-web", action="store_true",
                    help="set useWebSearch=true on --live requests")
    ap.add_argument("--out", default="", help="write JSON summary to this path")
    args = ap.parse_args(argv)

    topics = TOPICS
    if args.topic:
        topics = [t for t in TOPICS if t["id"] == args.topic]
        if not topics:
            print(json.dumps({"schema": SCHEMA, "status": "FAIL",
                              "error": "unknown_topic",
                              "topic": args.topic}, ensure_ascii=False))
            return 2

    if args.live:
        transport = LiveTransport(args.live, args.model, args.mode,
                                  args.max_tokens, args.timeout,
                                  use_rag=args.use_rag, use_web=args.use_web)
        mode = "live"
    else:
        transport = MockTransport()
        mode = "mock"

    summary = run_all(transport, topics, mode=mode)
    if mode == "live":
        summary["base"] = args.live
        summary["model"] = args.model
        summary["modelSelectionMode"] = args.mode

    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
