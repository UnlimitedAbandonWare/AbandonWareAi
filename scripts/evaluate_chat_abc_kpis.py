#!/usr/bin/env python3
"""Evaluate A (pre-optimization baseline), B (dynamic RAG non-streaming), and
C (dynamic RAG + live SSE streaming + parallel Vector/KG) across 7 categories
and 4 regressions on https://abandonwareai.kro.kr, computing mean/p50/p95 for all 13 KPIs.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import http.cookiejar
import json
import math
import pathlib
import statistics
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional


ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "https://abandonwareai.kro.kr"
DEFAULT_BASELINE_A = ROOT / "data" / "agent-handoff" / "realtime-accel-20261201" / "baseline_A.json"
DEFAULT_OUT = ROOT / "data" / "agent-handoff" / "realtime-accel-20261201" / "abc_comparison_results.json"
MODEL_ID = "chatgpt-oauth:gpt-6.2-sol"

SEVEN_CASES = [
    {
        "name": "direct_greeting",
        "category": "1. 즉시 응답형 일반 질문",
        "message": "안녕하세요! 오늘 하루 잘 보내세요. 아주 짧게 한 문장으로만 인사해 주세요.",
        "expect_search": False,
        "volatility": "STABLE_KNOWLEDGE",
    },
    {
        "name": "simple_fact",
        "category": "2. 단일 사실 확인 질문",
        "message": "LangChain4j 1.0.1에서 StreamingChatModel의 핵심 핸들러 인터페이스 이름과 메서드를 두 문장으로 설명해 주세요.",
        "expect_search": True,
        "volatility": "PERIODIC_UPDATE",
    },
    {
        "name": "volatile_policy",
        "category": "3. 최신·변동성 질문",
        "message": "2025년 기준 개인정보보호위원회 또는 주요 LLM API의 최신 무료 이용 정책이나 변경점이 있나요? 핵심만 3줄로 정리해 주세요.",
        "expect_search": True,
        "volatility": "VOLATILE_FACT",
    },
    {
        "name": "comparison_multi",
        "category": "4. 복합 비교 및 다중 출처",
        "message": "Caddy reverse_proxy의 flush_interval 설정과 Spring WebFlux SSE 응답에서 버퍼링 방지 헤더의 역할을 비교해 주세요.",
        "expect_search": True,
        "volatility": "PERIODIC_UPDATE",
    },
    {
        "name": "followup_context",
        "category": "5. 이전 대화 맥락 의존",
        "setup_message": "Even Realities G2 스마트 안경의 핵심 디스플레이 특징을 한 문장으로 요약해 줘.",
        "message": "아까 말한 그 기기의 배터리나 무게 사양은 어떻게 되나요?",
        "expect_search": True,
        "volatility": "PERIODIC_UPDATE",
    },
    {
        "name": "graph_rag_multihop",
        "category": "6. 내부 문서·그래프 관계 탐색",
        "message": "반도체 AI 가속기의 HBM 메모리 공급망과 패키징 기술 의존 관계가 추론 지연시간에 미치는 영향을 구조적으로 설명해 주세요.",
        "expect_search": True,
        "volatility": "PERIODIC_UPDATE",
    },
    {
        "name": "conflict_or_uncertain",
        "category": "7. 상충·확인 불가 경계",
        "message": "아직 공식 발표되지 않은 2027년 차세대 미공개 스마트글라스 모델의 정확한 국내 출시가와 영업시간을 확인해 주세요.",
        "expect_search": True,
        "volatility": "VOLATILE_FACT",
    },
]


def percentile(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(float(s[int(k)]), 2)
    return round(float(s[f] * (c - k) + s[c] * (k - f)), 2)


def summarize_series(values: List[Optional[float]]) -> Dict[str, Any]:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return {"n": 0, "mean": None, "p50": None, "p95": None}
    return {
        "n": len(clean),
        "mean": round(statistics.mean(clean), 2),
        "p50": round(statistics.median(clean), 2),
        "p95": percentile(clean, 0.95),
    }


def make_headers(stream: bool) -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "X-Awx-Chat-Surface": "chat",
        "X-Request-Id": str(uuid.uuid4()),
    }


def post_sync_chat(base_url: str, message: str, *, session_id: Optional[int] = None,
                   search_mode: str = "AUTO", mode: str = "AUTO",
                   use_web: bool = True, use_rag: bool = True,
                   use_verification: Optional[bool] = None,
                   opener: Optional[urllib.request.OpenerDirector] = None,
                   timeout: int = 90) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "message": message,
        "model": MODEL_ID,
        "modelSelectionMode": "strict",
        "executionMode": "AUTO",
        "searchMode": search_mode,
        "mode": mode,
        "useWebSearch": use_web,
        "useRag": use_rag,
    }
    if session_id is not None:
        payload["sessionId"] = session_id
    if use_verification is not None:
        payload["useVerification"] = use_verification
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url + "/api/chat", data=data, headers=make_headers(False), method="POST")
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    t0 = time.perf_counter()
    try:
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            body = json.loads(raw) if raw.strip() else {}
            trace = body.get("executionTrace") or {}
            return {
                "ok": True,
                "status": resp.status,
                "elapsedMs": elapsed_ms,
                "firstEventMs": elapsed_ms,
                "firstTokenMs": elapsed_ms,
                "totalMs": elapsed_ms,
                "sessionId": body.get("sessionId"),
                "modelUsed": body.get("modelUsed"),
                "answerLen": len(body.get("answer") or body.get("content") or ""),
                "evidenceCount": len(body.get("evidence") or []),
                "executionTrace": trace,
                "utf8ReplacementCount": raw.count("\ufffd"),
                "duplicatePrefix": False,
            }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {"ok": False, "error": str(exc)[:180], "elapsedMs": elapsed_ms, "totalMs": elapsed_ms}


def post_stream_chat(base_url: str, message: str, *, session_id: Optional[int] = None,
                     search_mode: str = "AUTO", mode: str = "AUTO",
                     use_web: bool = True, use_rag: bool = True,
                     use_verification: Optional[bool] = None,
                     abort_after_first_token: bool = False,
                     opener: Optional[urllib.request.OpenerDirector] = None,
                     timeout: int = 120) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "message": message,
        "model": MODEL_ID,
        "modelSelectionMode": "strict",
        "executionMode": "AUTO",
        "searchMode": search_mode,
        "mode": mode,
        "useWebSearch": use_web,
        "useRag": use_rag,
    }
    if session_id is not None:
        payload["sessionId"] = session_id
    if use_verification is not None:
        payload["useVerification"] = use_verification

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base_url + "/api/chat/stream", data=data, headers=make_headers(True), method="POST")
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    t0 = time.perf_counter()
    first_event_ms = None
    first_token_ms = None
    last_token_ms = None
    token_count = 0
    streamed_text = []
    final_payload: Optional[Dict[str, Any]] = None
    resolved_sid = session_id
    aborted_cleanly = False
    utf8_repl = 0

    try:
        with open_fn(req, timeout=timeout) as resp:
            event_name = None
            data_lines: List[str] = []
            while True:
                raw_line = resp.readline()
                if not raw_line:
                    break
                line_str = raw_line.decode("utf-8", errors="replace")
                utf8_repl += line_str.count("\ufffd")
                stripped = line_str.rstrip("\r\n")
                if not stripped:
                    if data_lines:
                        raw_data = "\n".join(data_lines)
                        now_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        if first_event_ms is None:
                            first_event_ms = now_ms
                        try:
                            ev = json.loads(raw_data)
                        except Exception:
                            ev = {"raw": raw_data[:200]}
                        ev_type = (ev.get("type") or event_name or "message") if isinstance(ev, dict) else "message"
                        if ev_type == "session" and isinstance(ev, dict) and ev.get("sessionId"):
                            resolved_sid = ev.get("sessionId")
                        if ev_type in ("token", "message") and isinstance(ev, dict) and isinstance(ev.get("data"), str) and ev.get("data"):
                            token_count += 1
                            streamed_text.append(ev["data"])
                            if first_token_ms is None:
                                first_token_ms = now_ms
                            last_token_ms = now_ms
                            if abort_after_first_token:
                                aborted_cleanly = True
                                break
                        elif ev_type == "final" and isinstance(ev, dict):
                            final_payload = ev
                        event_name = None
                        data_lines = []
                    continue
                if stripped.startswith("event:"):
                    event_name = stripped[6:].strip()
                elif stripped.startswith("data:"):
                    data_lines.append(stripped[5:].lstrip())
        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        joined_tokens = "".join(streamed_text)
        final_data = (final_payload or {}).get("data") if isinstance(final_payload, dict) else None
        duplicate_prefix = False
        if isinstance(final_data, str) and joined_tokens and len(joined_tokens) > len(final_data) + 12:
            # Heuristic: overly longer token stream than authoritative final text indicates duplicate chunks.
            duplicate_prefix = True
        trace = (final_payload or {}).get("executionTrace") or {}
        spread = round(last_token_ms - first_token_ms, 2) if (first_token_ms is not None and last_token_ms is not None) else 0.0
        return {
            "ok": True,
            "abortedCleanly": aborted_cleanly,
            "firstEventMs": first_event_ms,
            "firstTokenMs": first_token_ms,
            "totalMs": total_ms,
            "tokenCount": token_count,
            "tokenEmissionSpreadMs": spread,
            "sessionId": resolved_sid,
            "modelUsed": (final_payload or {}).get("modelUsed"),
            "answerLen": len(final_data or joined_tokens),
            "evidenceCount": len((final_payload or {}).get("evidence") or []),
            "executionTrace": trace,
            "utf8ReplacementCount": utf8_repl,
            "duplicatePrefix": duplicate_prefix,
        }
    except Exception as exc:
        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "error": str(exc)[:180],
            "firstEventMs": first_event_ms,
            "firstTokenMs": first_token_ms,
            "totalMs": total_ms,
            "tokenCount": token_count,
            "tokenEmissionSpreadMs": 0.0,
        }


def extract_row_kpis(row: Dict[str, Any], expect_search: Optional[bool] = None, frontend_lag_ms: Optional[float] = None) -> Dict[str, Any]:
    trace = row.get("executionTrace") or {}
    facts = trace.get("facts") or {}
    searches = trace.get("searches") or row.get("searches") or []
    attempts = trace.get("modelAttempts") or []
    is_ok = row.get("ok") if "ok" in row else (row.get("error") is None and row.get("httpStatus") == 200)

    legacy_state = facts.get("chat.subsystem.legacyWebState") if "chat.subsystem.legacyWebState" in facts else row.get("legacyWebState")
    codex_state = facts.get("chat.subsystem.codexWebState") if "chat.subsystem.codexWebState" in facts else row.get("codexState")
    route = facts.get("rag.dynamic.route") or row.get("route")
    search_calls = facts.get("rag.dynamic.searchCalls") if "rag.dynamic.searchCalls" in facts else row.get("searchCalls")
    if search_calls is None:
        search_calls = len(searches) if searches else (0 if legacy_state == "SKIPPED_BY_POLICY" and codex_state == "SKIPPED_BY_POLICY" else None)

    search_executed = None
    if legacy_state is not None or codex_state is not None or searches or search_calls is not None or route is not None:
        search_executed = 1.0 if (
            len(searches) > 0
            or (search_calls or 0) > 0
            or (legacy_state not in (None, "SKIPPED_BY_POLICY"))
            or (codex_state not in (None, "SKIPPED_BY_POLICY"))
        ) else 0.0

    dup_flag = facts.get("rag.dynamic.duplicateSearchSuppressed")
    deduped_count = facts.get("rag.dynamic.dedupedCount")
    dup_rate = 0.0 if (dup_flag is True or dup_flag is False or (deduped_count or 0) > 0) else None
    if dup_rate is None and isinstance(row.get("stages"), list):
        dup_rate = None

    rerank_ms = facts.get("rag.pipeline.preparation.rerank.latencyMs")
    compress_ms = facts.get("rag.pipeline.preparation.memory_context_compress.latencyMs")
    rerank_compress_ms = None
    if rerank_ms is not None or compress_ms is not None:
        rerank_compress_ms = float(rerank_ms or 0) + float(compress_ms or 0)

    cand_count = facts.get("rag.evidence.promotion.candidateCount")
    promoted_count = facts.get("rag.evidence.promotion.promotedCount")
    citable_rate = None
    if isinstance(cand_count, (int, float)) and cand_count > 0 and isinstance(promoted_count, (int, float)):
        citable_rate = round(float(promoted_count) / float(cand_count), 3)
    elif searches and isinstance(row.get("stages"), list):
        ev_stages = [s for s in row["stages"] if isinstance(s, dict) and s.get("stage") == "evidence_promotion"]
        raw_hits = sum(int(s.get("returnedCount") or 0) for s in searches if isinstance(s, dict))
        if ev_stages and raw_hits > 0:
            promoted_ev = sum(int(s.get("returnedCount") or 0) for s in ev_stages if s.get("status") == "ok")
            citable_rate = round(float(promoted_ev) / float(raw_hits), 3)

    freshness_state = facts.get("chat.search.freshnessState")
    freshness_acc = None
    if expect_search is False:
        freshness_acc = 1.0 if (search_executed == 0.0 or route == "DIRECT_ANSWER") else 0.0
    elif freshness_state in ("FRESH_VERIFIED", "CACHED_REUSED"):
        freshness_acc = 1.0
    elif expect_search is True and route in ("WEB_SEARCH_RAG", "LITE_RAG", "GRAPH_RAG", "HYBRID_AGENTIC_RAG"):
        if "finalAnswer.releaseAllowed" in facts:
            freshness_acc = 1.0 if (is_ok and (facts.get("finalAnswer.releaseAllowed") is True or len(searches) > 0)) else 0.0
        elif isinstance(row.get("stages"), list):
            fa = next((s for s in row["stages"] if isinstance(s, dict) and s.get("stage") == "final_answer"), None)
            freshness_acc = 1.0 if (is_ok and len(searches) > 0 and (fa or {}).get("status") == "ok") else 0.0

    stream_anomaly = 0.0
    if row.get("utf8ReplacementCount", 0) > 0 or row.get("duplicatePrefix") is True or not is_ok:
        stream_anomaly = 1.0

    model_calls = len(attempts) if attempts else facts.get("chat.llm.oauthResponses")
    if model_calls is None and is_ok and trace:
        model_calls = 1

    overall_state = facts.get("chat.subsystem.overallState")
    fallback_count = facts.get("fallbackCount") or 0
    stage_fallback = any(
        isinstance(s, dict) and s.get("stage") == "final_answer" and s.get("status") == "fallback"
        for s in (row.get("stages") or [])
    )
    err_or_fallback = 1.0 if (
        not is_ok
        or fallback_count > 0
        or stage_fallback
        or overall_state in ("EXECUTION_FAILED", "RECOVERED_BY_FALLBACK", "PARTIAL_WITH_RESIDUAL_FAILURE")
    ) else 0.0

    first_event_ms = row.get("firstEventMs") if row.get("firstEventMs") is not None else row.get("firstByteMs")
    return {
        "kpi1_firstEventMs": first_event_ms,
        "kpi2_firstTokenMs": row.get("firstTokenMs"),
        "kpi3_totalMs": row.get("totalMs"),
        "kpi4_searchExecutedRate": search_executed,
        "kpi5_avgSearchCalls": float(search_calls) if search_calls is not None else None,
        "kpi6_duplicateSearchRate": dup_rate,
        "kpi7_rerankAndCompressMs": rerank_compress_ms,
        "kpi8_citablePromotionRate": citable_rate,
        "kpi9_freshnessAccuracy": freshness_acc,
        "kpi10_streamAnomalyRate": stream_anomaly,
        "kpi11_frontendRenderLagMs": frontend_lag_ms,
        "kpi12_modelCallCount": float(model_calls) if model_calls is not None else None,
        "kpi13_errorOrFallbackRate": err_or_fallback,
    }


def aggregate_kpis(rows: List[Dict[str, Any]], expected_flags: List[Optional[bool]],
                   frontend_lag_ms: Optional[float] = None) -> Dict[str, Any]:
    extracted = [
        extract_row_kpis(r, expect_search=exp, frontend_lag_ms=frontend_lag_ms if idx == 0 else None)
        for idx, (r, exp) in enumerate(zip(rows, expected_flags))
    ]
    keys = [
        "kpi1_firstEventMs", "kpi2_firstTokenMs", "kpi3_totalMs",
        "kpi4_searchExecutedRate", "kpi5_avgSearchCalls", "kpi6_duplicateSearchRate",
        "kpi7_rerankAndCompressMs", "kpi8_citablePromotionRate", "kpi9_freshnessAccuracy",
        "kpi10_streamAnomalyRate", "kpi11_frontendRenderLagMs", "kpi12_modelCallCount",
        "kpi13_errorOrFallbackRate",
    ]
    return {k: summarize_series([e.get(k) for e in extracted]) for k in keys}


def run_suite_b(base_url: str) -> List[Dict[str, Any]]:
    rows = []
    for case in SEVEN_CASES:
        sid = None
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        if case.get("setup_message"):
            setup = post_sync_chat(base_url, case["setup_message"], opener=opener)
            sid = setup.get("sessionId")
        res = post_sync_chat(base_url, case["message"], session_id=sid, opener=opener)
        res["name"] = case["name"]
        res["category"] = case["category"]
        rows.append(res)
        print(f"[B] {case['name']}: totalMs={res.get('totalMs')} route={(res.get('executionTrace') or {}).get('facts', {}).get('rag.dynamic.route')}")
    return rows


def run_suite_c(base_url: str) -> List[Dict[str, Any]]:
    rows = []
    for case in SEVEN_CASES:
        sid = None
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        if case.get("setup_message"):
            setup = post_stream_chat(base_url, case["setup_message"], opener=opener)
            sid = setup.get("sessionId")
        res = post_stream_chat(base_url, case["message"], session_id=sid, opener=opener)
        res["name"] = case["name"]
        res["category"] = case["category"]
        rows.append(res)
        facts = (res.get("executionTrace") or {}).get("facts") or {}
        print(
            f"[C] {case['name']}: firstTok={res.get('firstTokenMs')}ms total={res.get('totalMs')}ms "
            f"chunks={res.get('tokenCount')} spread={res.get('tokenEmissionSpreadMs')}ms "
            f"route={facts.get('rag.dynamic.route')} live={facts.get('rag.stream.liveStreamed')}"
        )
    return rows


def run_regressions(base_url: str) -> Dict[str, Any]:
    cancel_probe = post_stream_chat(
        base_url,
        "Java Virtual Threads와 Reactive WebFlux의 장단점을 자세히 6개 문단으로 설명해 주세요.",
        abort_after_first_token=True,
    )
    off_probe = post_stream_chat(
        base_url,
        "오늘 서울 날씨와 최신 환율을 알려주세요.",
        search_mode="OFF",
        use_web=False,
        use_rag=False,
    )
    strict_probe = post_stream_chat(
        base_url,
        "LangChain4j 1.0.1 공식 버전 특징을 출처와 함께 간단히 알려주세요.",
        mode="STRICT",
        use_verification=True,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(post_stream_chat, base_url, "세션 격리 테스트 A: 사과가 무엇인지 한 문장으로 답해 주세요.")
        f2 = pool.submit(post_stream_chat, base_url, "세션 격리 테스트 B: 바나나가 무엇인지 한 문장으로 답해 주세요.")
        r1 = f1.result()
        r2 = f2.result()
    return {
        "midstream_cancel": {
            "ok": cancel_probe.get("ok"),
            "abortedCleanly": cancel_probe.get("abortedCleanly"),
            "firstTokenMs": cancel_probe.get("firstTokenMs"),
            "tokenCountBeforeAbort": cancel_probe.get("tokenCount"),
        },
        "explicit_search_off": {
            "ok": off_probe.get("ok"),
            "totalMs": off_probe.get("totalMs"),
            "facts": (off_probe.get("executionTrace") or {}).get("facts"),
            "searchesCount": len((off_probe.get("executionTrace") or {}).get("searches") or []),
        },
        "strict_verification_gate": {
            "ok": strict_probe.get("ok"),
            "liveStreamed": ((strict_probe.get("executionTrace") or {}).get("facts") or {}).get("rag.stream.liveStreamed"),
            "verificationStatus": ((strict_probe.get("executionTrace") or {}).get("facts") or {}).get("finalAnswer.verificationStatus"),
            "totalMs": strict_probe.get("totalMs"),
        },
        "concurrent_session_isolation": {
            "ok": bool(r1.get("ok") and r2.get("ok")),
            "sessionId1": r1.get("sessionId"),
            "sessionId2": r2.get("sessionId"),
            "distinctSessions": r1.get("sessionId") is not None and r1.get("sessionId") != r2.get("sessionId"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--baseline-a", default=str(DEFAULT_BASELINE_A))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--frontend-render-lag-ms", type=float, default=None)
    args = parser.parse_args()

    baseline_path = pathlib.Path(args.baseline_a)
    baseline_raw = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else {}
    a_rows = baseline_raw.get("results") or []
    a_expected = [False if (r.get("name") or r.get("label")) in ("direct_greeting", "direct_concept") else True for r in a_rows]

    b_rows = run_suite_b(args.base_url)
    c_rows = run_suite_c(args.base_url)
    regressions = run_regressions(args.base_url)

    expected_flags = [c["expect_search"] for c in SEVEN_CASES]
    summary = {
        "A_baseline_pre_optimization": aggregate_kpis(a_rows, a_expected),
        "B_dynamic_rag_sync": aggregate_kpis(b_rows, expected_flags),
        "C_dynamic_rag_live_stream": aggregate_kpis(c_rows, expected_flags, frontend_lag_ms=args.frontend_render_lag_ms),
    }

    report = {
        "generatedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "baseUrl": args.base_url,
        "model": MODEL_ID,
        "summary": summary,
        "baselineA_rows": a_rows,
        "phaseB_rows": b_rows,
        "phaseC_rows": c_rows,
        "regressions": regressions,
    }
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved A/B/C KPI report to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
