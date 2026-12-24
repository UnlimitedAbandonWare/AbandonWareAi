#!/usr/bin/env python3
"""Deterministic 12-query benchmark for GitHub external memory & multi-surface recall."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

SCHEMA = "awx.github-memory-synergy-bench.v1"

EVAL_CASES: list[dict[str, Any]] = [
    {
        "id": "Q01_BM25_DEFER",
        "memoryType": "decision",
        "ask": "bm25 RRF dense recall 보류 이유",
        "targets": ["docs/RAG_SPARSE_STATUS.md"],
        "knowTopic": "bm25",
        "expectedRefs": ["CDR-01", "HK-202612-BM25-SPARSE-RRF-DEFER", "docs/RAG_SPARSE_STATUS.md"],
        "expectedTokens": ["0.8161", "0.6964", "95.24", "dense", "bm25", "cdr-01"],
        "staleSignals": ["2026-10-04", "01a1062c", "01a1066f"],
    },
    {
        "id": "Q02_PINECONE_COSINE",
        "memoryType": "anti-regression",
        "ask": "Pinecone 단일 인덱스 hybrid cosine sparse 제약",
        "targets": ["main/java/com/example/lms/service/vector/PineconeVectorStoreAdapter.java"],
        "knowTopic": "bm25",
        "expectedRefs": ["HK-202612-PINECONE-COSINE-SPARSE-GUARD", "HK-202612-BM25-SPARSE-RRF-DEFER", "CDR-01"],
        "expectedTokens": ["cosine", "dotproduct", "sparse", "pinecone"],
        "staleSignals": [],
    },
    {
        "id": "Q03_CITATION_RESCUE",
        "memoryType": "technical",
        "ask": "ChatWorkflow EvidenceAnswerComposer 최종 복구 인용 연속성",
        "targets": ["main/java/com/example/lms/service/ChatWorkflow.java"],
        "knowTopic": "citation",
        "expectedRefs": ["HK-202607-CITATION-CONTINUITY-RESCUE", "b80aca05"],
        "expectedTokens": ["b80aca05", "citation", "인용", "chatworkflow", "evidenceanswercomposer"],
        "staleSignals": [],
    },
    {
        "id": "Q04_NEGATED_QUERY",
        "memoryType": "anti-regression",
        "ask": "QueryTransformerSubQueryFallback 부정문 오버라이드",
        "targets": ["main/java/com/example/lms/transform/QueryTransformerSubQueryFallback.java"],
        "knowTopic": "negation",
        "expectedRefs": ["HK-202607-NEGATED-QUERY-GUARD", "fabe35af", "63ba6081"],
        "expectedTokens": ["fabe35af", "63ba6081", "부정문", "negat", "s8"],
        "staleSignals": [],
    },
    {
        "id": "Q05_RETIRED_GROQ_DDG",
        "memoryType": "anti-regression",
        "ask": "Groq API DuckDuckGo 검색 복원 가능 여부",
        "targets": [],
        "knowTopic": "groq",
        "expectedRefs": ["HK-OBSOLETE-GROQ-API-RETIRED", "HK-OBSOLETE-DUCKDUCKGO-RETIRED"],
        "expectedTokens": ["retired", "퇴역", "groq", "duckduckgo", "obsolete"],
        "staleSignals": [],
    },
    {
        "id": "Q06_KB_BULK_UPSERT",
        "memoryType": "quantitative",
        "ask": "공유 Pinecone 60섹션 일괄 업서트 회귀 Jaccard",
        "targets": ["docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md"],
        "knowTopic": "jaccard",
        "expectedRefs": ["HK-202612-KB-60-BULK-UPSERT-RETRACTION"],
        "expectedTokens": ["0.0833", "jaccard", "60", "철회", "retract"],
        "staleSignals": [],
    },
    {
        "id": "Q07_COLD_GIT_38X",
        "memoryType": "experience",
        "ask": "cold git log 회상 지연 38배",
        "targets": ["scripts/git_experience_recall.py"],
        "knowTopic": "cold-git",
        "expectedRefs": ["HK-202612-COLD-GIT-RECALL-38X-FAIL"],
        "expectedTokens": ["7,672", "7672", "38", "git log", "dev_knowledge_catalog"],
        "staleSignals": [],
    },
    {
        "id": "Q08_GRAPHRAG_WITNESS",
        "memoryType": "relational",
        "ask": "GraphRAG Neo4j 2-hop 시드 권한 압축 witness",
        "targets": ["main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java"],
        "knowTopic": "graphrag",
        "expectedRefs": ["HK-DORMANT-NEO4J-KG-ANCHOR", "HK-202612-GRAPH-WITNESS-PATH-CAP"],
        "expectedTokens": ["neo4j", "witness", "graph", "압축", "종단"],
        "staleSignals": [],
    },
    {
        "id": "Q09_DEVICE_ADAPTERS",
        "memoryType": "technical",
        "ask": "Even G2 8초 예산 MRBD 600x600 0 URL 기기 어댑터",
        "targets": ["main/java/com/example/lms/device/DeviceSurfaceAdapter.java"],
        "knowTopic": "g2",
        "expectedRefs": ["HK-SURFACE-EVEN-G2-8SEC-ADAPTER", "HK-SURFACE-MRBD-600X600-ZERO-URL"],
        "expectedTokens": ["576x288", "600x600", "0 url", "devicesurfaceadapter", "8초"],
        "staleSignals": [],
    },
    {
        "id": "Q10_JOURNAL_LINK_GAP",
        "memoryType": "handoff",
        "ask": "work_journal 커밋 링크 누락 인계 연결률",
        "targets": ["scripts/git_auto_commit_orchestrator.py"],
        "knowTopic": "journal",
        "expectedRefs": ["HK-202612-JOURNAL-COMMIT-LINK-GAP"],
        "expectedTokens": ["0.68%", "2,046", "2046", "--agent", "report-ref"],
        "staleSignals": [],
    },
    {
        "id": "Q11_TRACE_REUSE_618",
        "memoryType": "handoff",
        "ask": "반복 분석 방지 verified trace reuse 618건",
        "targets": ["scripts/orch/trace_reuse_index.py"],
        "knowTopic": "trace-reuse",
        "expectedRefs": ["CDR-07", "HK-202612-TRACE-REUSE-618-DEDUPE"],
        "expectedTokens": ["618", "1,417", "1417", "direct_reuse", "sha-256"],
        "staleSignals": [],
    },
    {
        "id": "Q12_PORTFOLIO_INTERVIEW",
        "memoryType": "learning",
        "ask": "기술 면접 답변별 출처 계보 인용 그래프 방어 포인트",
        "targets": ["docs/portfolio/INTERVIEW_POINTS.ko.md"],
        "knowTopic": "portfolio",
        "expectedRefs": ["HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK", "HK-202612-CHAT-EVIDENCE-LINEAGE-PIPELINE"],
        "expectedTokens": ["면접", "인용", "계보", "portfolio", "github_context", "interview_points"],
        "staleSignals": [],
    },
]


HOLDOUT_CODEX_CASES: list[dict[str, Any]] = [
    {
        "id": "H01_CODEX_CONDITIONAL_HANDOFF",
        "ask": "Codex Desktop 기억 인계 2단계 conditional-recall Antigravity 가역 전환",
        "targets": ["docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md"],
        "expectedRefs": ["HK-202612-CODEX-CONDITIONAL-RECALL-HANDOFF", "docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md"],
        "expectedTokens": ["conditional-recall", "orchestra_paste", "codex", "antigravity"],
        "expectGitFallback": False,
    },
    {
        "id": "H02_LEASE_CONFLICT_FREE_TARGETS",
        "ask": "타 에이전트 live lease 충돌 시 freeTargets 비충돌 경로 계속 진행",
        "targets": ["scripts/lease_conflict_autoflow.py"],
        "expectedRefs": ["HK-202612-LEASE-CONFLICT-AUTOFLOW-BOUNDARY", "scripts/lease_conflict_autoflow.py"],
        "expectedTokens": ["lease", "freetargets", "live"],
        "expectGitFallback": False,
    },
    {
        "id": "H03_LOOPBACK_OAUTH_STANDING_AUTH",
        "ask": "루프백 OAuth 수락 검증 상시 승인 범위 vs caddy.exe 운영 DB 보호",
        "targets": ["main/java/com/example/lms/llm/ChatGptOAuthRegistration.java"],
        "expectedRefs": ["HK-202612-LOOPBACK-OAUTH-SOL62-STANDING-AUTH"],
        "expectedTokens": ["oauth", "caddy.exe", "루프백"],
        "expectGitFallback": False,
    },
    {
        "id": "H04_GITHUB_3TIER_MEMORY_HUB",
        "ask": "GitHub 3계층 외부 보조 기억장 INDEX.md GITHUB_MEMORY_HUB 진입점",
        "targets": [".ai-context/INDEX.md"],
        "expectedRefs": ["HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY", ".ai-context/INDEX.md"],
        "expectedTokens": ["github_memory_hub", "3계층", "index.md"],
        "expectGitFallback": False,
    },
    {
        "id": "H05_STALE_18180_INCIDENT",
        "ask": "과거 브리프 18180 재기동 제한 만료 92분 지연 RULE-SUPERSEDE-LEDGER",
        "targets": ["docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md"],
        "expectedRefs": ["HK-202610-STALE-18180-RESTRICTION-INCIDENT"],
        "expectedTokens": ["18180", "92분", "rule-supersede-ledger"],
        "expectGitFallback": False,
    },
    {
        "id": "H06_LANGCHAIN4J_PROMPTBUILDER",
        "ask": "LangChain4j 1.0.1 PromptBuilder prompt concatenation 금지",
        "targets": ["pom.xml"],
        "expectedRefs": ["HK-INVARIANT-LANGCHAIN4J-101-PROMPTBUILDER", "pom.xml"],
        "expectedTokens": ["1.0.1", "promptbuilder", "langchain4j"],
        "expectGitFallback": False,
    },
    {
        "id": "H07_HISTORY_COMMIT_ESCALATION_NEGATIVE",
        "ask": "과거 커밋 이력 git log sha QueryTransformerSubQueryFallback 변경 이유",
        "targets": ["main/java/com/example/lms/transform/QueryTransformerSubQueryFallback.java"],
        "expectedRefs": ["HK-202607-NEGATED-QUERY-GUARD", "fabe35af", "63ba6081"],
        "expectedTokens": ["fabe35af", "63ba6081", "부정문", "negat"],
        "expectGitFallback": True,
    },
    {
        "id": "H08_HISTORY_COMMIT_ESCALATION_CITATION",
        "ask": "과거 커밋 이력 git log sha ChatWorkflow EvidenceAnswerComposer 인용 복구",
        "targets": ["main/java/com/example/lms/service/ChatWorkflow.java"],
        "expectedRefs": ["HK-202607-CITATION-CONTINUITY-RESCUE", "b80aca05"],
        "expectedTokens": ["b80aca05", "chatworkflow", "인용"],
        "expectGitFallback": True,
    },
]


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _hit_matches(item_text: str, item_ref: str, case: dict[str, Any]) -> bool:
    ref_cf = item_ref.casefold()
    text_cf = item_text.casefold()
    for exp_ref in case["expectedRefs"]:
        if exp_ref.casefold() in ref_cf or exp_ref.casefold() in text_cf:
            return True
    tok_hits = sum(1 for tok in case["expectedTokens"] if tok.casefold() in text_cf)
    return tok_hits >= 2


def _has_handoff_fields(tool: str, row: dict[str, Any]) -> bool:
    if tool in ("dev_knowledge_catalog", "dev_knowledge_catalog_conditional"):
        has_prov = bool(row.get("commits") or row.get("reports"))
        has_fresh = row.get("sourceFreshness") in ("current", "doc-only", "drifted", "deleted")
        has_cond = bool(row.get("reuseGuidance") or row.get("validConditions") or row.get("revalidateWhen") or row.get("validityClass") == "CONFLICT_OR_OBSOLETE")
        return has_prov and has_fresh and has_cond
    if tool == "git_experience_recall":
        has_prov = bool(row.get("ref"))
        has_fresh = row.get("sourceFreshness") in ("current", "doc-only", "unknown", "drifted", "deleted")
        has_cond = bool(row.get("reuse") or row.get("pitfall") or row.get("details"))
        return has_prov and has_fresh and has_cond
    if tool == "orch_know":
        has_prov = bool(row.get("path"))
        has_fresh = "current" in row and "verification" in row
        has_cond = bool(row.get("revalidateWhen") or row.get("summary") or row.get("verifiedAt"))
        return has_prov and has_fresh and has_cond
    if tool == "dot_memory_boost":
        has_prov = bool(row.get("ref"))
        has_fresh = bool(row.get("when"))
        has_cond = "github-memory" in str(row.get("kind") or "") or "catalog" in str(row.get("ref") or "")
        return has_prov and has_fresh and has_cond
    return False


def _eval_tool(root: Path, tool: str) -> dict[str, Any]:
    import dev_knowledge_catalog as dkc
    import dot_memory_thinking_boost as dmtb
    import git_experience_recall as ger
    from orch import know

    if tool in ("dev_knowledge_catalog", "dev_knowledge_catalog_conditional"):
        dkc._CATALOG_CACHE.clear()
    elif tool == "orch_know" and hasattr(know, "_MAP_INDEX_CACHE"):
        know._MAP_INDEX_CACHE.clear()

    case_rows: list[dict[str, Any]] = []
    cold_ms = 0.0
    warm_latencies: list[float] = []
    fast_warm_latencies: list[float] = []
    git_escalations = 0
    top1_hits = 0
    recall3_hits = 0
    mrr3_sum = 0.0
    stale_over_current = 0
    irrelevant_total = 0
    returned_total = 0
    handoff_complete_top1 = 0
    payload_sizes: list[int] = []

    for idx, case in enumerate(EVAL_CASES):
        t0 = time.perf_counter()
        items: list[tuple[str, str, dict[str, Any]]] = []
        payload_bytes = 0

        if tool in ("dev_knowledge_catalog", "dev_knowledge_catalog_conditional"):
            if tool == "dev_knowledge_catalog_conditional":
                res = dkc.conditional_recall(
                    root,
                    ask=case["ask"],
                    targets=case["targets"],
                    limit=3,
                    max_bytes=1720,
                    include_obsolete=(case["id"] == "Q05_RETIRED_GROQ_DDG"),
                )
            else:
                res = dkc.query_catalog(
                    root,
                    ask=case["ask"],
                    targets=case["targets"],
                    limit=3,
                    max_bytes=1720,
                    include_obsolete=(case["id"] == "Q05_RETIRED_GROQ_DDG"),
                )
            payload_bytes = len(json.dumps(res, ensure_ascii=False).encode("utf-8"))
            seen_ids: set[str] = set()
            for e in res.get("entries") or []:
                eid = str(e.get("id") or "")
                seen_ids.add(eid)
                blob = " ".join([
                    eid,
                    str(e.get("title") or ""),
                    str(e.get("summary") or ""),
                    str(e.get("reuseGuidance") or ""),
                    str(e.get("validConditions") or ""),
                    str(e.get("revalidateWhen") or ""),
                    " ".join(str(x) for x in (e.get("commits") or [])),
                    " ".join(str(x) for x in (e.get("reports") or [])),
                ])
                items.append((eid, blob, e))
            for w in res.get("warnings") or []:
                wid = str(w.get("id") or "")
                if wid and wid not in seen_ids:
                    seen_ids.add(wid)
                    items.append((wid, f"{wid} {w.get('validityClass')} {w.get('warning')}", w))

        elif tool == "git_experience_recall":
            res = ger.recall(root, ask=case["ask"], targets=case["targets"], limit=3, max_bytes=1500, dedupe_provenance=True)
            payload_bytes = len(json.dumps(res, ensure_ascii=False).encode("utf-8"))
            for e in res.get("entries") or []:
                blob = " ".join([
                    str(e.get("ref") or ""),
                    str(e.get("summary") or ""),
                    str(e.get("details") or ""),
                    str(e.get("reuse") or ""),
                    str(e.get("pitfall") or ""),
                    " ".join(str(x) for x in (e.get("paths") or [])),
                ])
                items.append((str(e.get("ref") or ""), blob, e))

        elif tool == "orch_know":
            rows = know.lookup(root, case["knowTopic"])[:3]
            payload_bytes = len(json.dumps({"maps": rows}, ensure_ascii=False).encode("utf-8"))
            for r in rows:
                blob = " ".join([
                    str(r.get("id") or ""),
                    str(r.get("path") or ""),
                    str(r.get("topic") or ""),
                    str(r.get("summary") or ""),
                    str(r.get("revalidateWhen") or ""),
                ])
                items.append((str(r.get("id") or r.get("path") or ""), blob, r))

        elif tool == "dot_memory_boost":
            rows = dmtb.recall(case["ask"], limit=3, root=root)
            payload_bytes = len(json.dumps({"hits": rows}, ensure_ascii=False).encode("utf-8"))
            for r in rows:
                blob = " ".join([str(r.get("ref") or ""), str(r.get("line") or ""), str(r.get("when") or "")])
                items.append((str(r.get("ref") or ""), blob, r))

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        if tool == "dev_knowledge_catalog_conditional" and bool(res.get("gitFallbackTriggered")):
            git_escalations += 1
        if idx == 0:
            cold_ms = elapsed_ms
        else:
            warm_latencies.append(elapsed_ms)
            if tool != "dev_knowledge_catalog_conditional" or not bool(res.get("gitFallbackTriggered")):
                fast_warm_latencies.append(elapsed_ms)
        payload_sizes.append(payload_bytes)

        top_items = items[:3]
        returned_total += len(top_items)
        matched_ranks = [rank for rank, (ref, blob, _raw) in enumerate(top_items, 1) if _hit_matches(blob, ref, case)]
        irrelevant_in_case = len(top_items) - len(matched_ranks)
        irrelevant_total += irrelevant_in_case

        hit_top1 = 1 in matched_ranks
        hit_top3 = bool(matched_ranks)
        if hit_top1:
            top1_hits += 1
            if _has_handoff_fields(tool, top_items[0][2]):
                handoff_complete_top1 += 1
        if hit_top3:
            recall3_hits += 1
            mrr3_sum += 1.0 / matched_ranks[0]

        is_stale_top1 = False
        if top_items:
            top_ref, top_blob, top_raw = top_items[0]
            top_cf = f"{top_ref} {top_blob}".casefold()
            if any(sig.casefold() in top_cf for sig in case["staleSignals"]):
                is_stale_top1 = True
            if top_raw.get("sourceFreshness") in ("drifted", "deleted") and not hit_top1:
                is_stale_top1 = True
        if is_stale_top1:
            stale_over_current += 1

        case_rows.append({
            "id": case["id"],
            "memoryType": case["memoryType"],
            "elapsedMs": elapsed_ms,
            "payloadBytes": payload_bytes,
            "hitTop1": hit_top1,
            "hitTop3": hit_top3,
            "firstMatchRank": matched_ranks[0] if matched_ranks else None,
            "staleTop1": is_stale_top1,
            "topRef": top_items[0][0] if top_items else None,
            "returnedCount": len(top_items),
        })

    n = len(EVAL_CASES)
    return {
        "tool": tool,
        "queryCount": n,
        "coldMs": cold_ms,
        "warmAvgMs": round(sum(warm_latencies) / max(1, len(warm_latencies)), 3),
        "fastPathWarmAvgMs": round(sum(fast_warm_latencies) / max(1, len(fast_warm_latencies)), 3),
        "gitEscalationCount": git_escalations,
        "p95Ms": _p95([cold_ms, *warm_latencies]),
        "top1Accuracy": round(top1_hits / n, 4),
        "recallAt3": round(recall3_hits / n, 4),
        "mrrAt3": round(mrr3_sum / n, 4),
        "staleOverCurrentCount": stale_over_current,
        "irrelevantHitRate": round(irrelevant_total / max(1, returned_total), 4),
        "handoffFieldCompletenessRate": round(handoff_complete_top1 / n, 4),
        "avgPayloadBytes": round(sum(payload_sizes) / max(1, len(payload_sizes)), 1),
        "maxPayloadBytes": max(payload_sizes, default=0),
        "cases": case_rows,
    }


def eval_holdout_conditional(root: Path) -> dict[str, Any]:
    import dev_knowledge_catalog as dkc

    dkc._CATALOG_CACHE.clear()
    rows: list[dict[str, Any]] = []
    top1 = 0
    rec3 = 0
    esc_ok = 0
    fast_ms: list[float] = []
    esc_ms: list[float] = []
    payloads: list[int] = []

    for case in HOLDOUT_CODEX_CASES:
        t0 = time.perf_counter()
        res = dkc.conditional_recall(
            root,
            ask=case["ask"],
            targets=case["targets"],
            limit=3,
            max_bytes=1800,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        pbytes = len(json.dumps(res, ensure_ascii=False).encode("utf-8"))
        payloads.append(pbytes)
        triggered = bool(res.get("gitFallbackTriggered"))
        if triggered == bool(case["expectGitFallback"]):
            esc_ok += 1
        if triggered:
            esc_ms.append(elapsed_ms)
        else:
            fast_ms.append(elapsed_ms)

        items: list[tuple[str, str]] = []
        for e in (res.get("entries") or [])[:3]:
            eid = str(e.get("id") or "")
            blob = " ".join([
                eid,
                str(e.get("title") or ""),
                str(e.get("summary") or ""),
                str(e.get("reuseGuidance") or ""),
                " ".join(str(x) for x in (e.get("commits") or [])),
                " ".join(str(x) for x in (e.get("reports") or [])),
            ])
            items.append((eid, blob))
        for ge in res.get("gitEntries") or []:
            if len(items) >= 3:
                break
            ref = str(ge.get("ref") or "")
            items.append((ref, f"{ref} {ge.get('summary') or ''} {ge.get('details') or ''}"))
        matched = [i for i, (ref, blob) in enumerate(items[:3], 1) if _hit_matches(blob, ref, case)]
        if 1 in matched:
            top1 += 1
        if matched:
            rec3 += 1
        rows.append({
            "id": case["id"],
            "elapsedMs": elapsed_ms,
            "payloadBytes": pbytes,
            "tierUsed": res.get("tierUsed"),
            "gitFallbackTriggered": triggered,
            "expectGitFallback": case["expectGitFallback"],
            "hitTop1": 1 in matched,
            "hitTop3": bool(matched),
            "topRef": items[0][0] if items else None,
        })

    n = len(HOLDOUT_CODEX_CASES)
    return {
        "queryCount": n,
        "top1Accuracy": round(top1 / n, 4),
        "recallAt3": round(rec3 / n, 4),
        "fastPathCount": len(fast_ms),
        "fastPathAvgMs": round(sum(fast_ms) / max(1, len(fast_ms)), 3),
        "escalatedCount": len(esc_ms),
        "escalatedAvgMs": round(sum(esc_ms) / max(1, len(esc_ms)), 3),
        "escalationAccuracy": round(esc_ok / n, 4),
        "maxPayloadBytes": max(payloads, default=0),
        "cases": rows,
    }


def _patch_fixture():
    """Synthetic, independent of the tracked catalog and any user's journal."""
    records = [
        ("trailers", "작업 번호 누락", "_experience_entries", "test_split_trailers",
         "빈 줄 때문에 마지막 묶음만 읽음", "원본과 게시본 경로 대조",
         "커밋할 때 남긴 작업 번호 누락 원인은 뭐였지?"),
        ("handoff", "검사 인계", "filter_remaining_acceptance", "test_revision_mismatch",
         "지시 개정 후에는 이전 검사가 무효", "현재 개정과 검사 원본 대조",
         "Devin에서 SOL로 검사 인계할 때 그냥 건너뛰어도 되나?"),
        ("index", "공유 색인", "load_checkpoint", "test_stale_snapshot",
         "다른 범위의 색인으로 현재 소스를 입증할 수 없음", "고정 소스와 범위 버전 대조",
         "공유 색인은 최신인가?"),
        ("receipt", "자기 응답", "restore_signal", "test_self_ack",
         "발신자가 쓴 응답은 수신 증거가 아님", "독립 수신자의 부모 커밋 확인",
         "PR 9 자기 응답은 PC 수신인가?"),
    ]
    entries, probes = [], []
    for key, symptom, symbol, check, reason, follow, question in records:
        sha = hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()
        report, task = f"docs/{key}-proof.md", f"job-{key}"
        entry = dict(id=f"fixture-{key}", domain="agent-ops", title=symptom,
                     keywords=[symptom], summary=reason, reuseGuidance=follow,
                     validityClass="NEEDS_VERIFICATION", checks=[check],
                     sourceBindings=[dict(path=f"scripts/{key}.py", symbol=symbol)],
                     provenance=dict(commits=[sha], journals=[task], reports=[report]))
        entries.append(entry)
        for kind, ask in (("symptom", question), ("symbol", f"{symbol} 왜 바꿨지?"),
                          ("check", f"{check} 남은 검사는?"),
                          ("origin", f"{(sha, task, Path(report).name, sha[:10])[len(entries)-1]} 지난 수정 알려줘")):
            probes.append((f"{key}-{kind}", ask, entry))
    return entries, probes


def eval_patch_memory() -> dict[str, Any]:
    """Score returned evidence fields independently from keyword and rank hits."""
    import dev_knowledge_catalog as dkc
    entries, probes = _patch_fixture()
    cases = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        catalog = root / dkc.DEFAULT_CATALOG_REL
        catalog.parent.mkdir(parents=True)
        payload = json.dumps({"schemaVersion": dkc.SCHEMA, "entries": entries}, ensure_ascii=False)
        catalog.write_bytes(payload.encode())
        for entry in entries:
            binding = entry["sourceBindings"][0]
            path = root / binding["path"]
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"def {binding['symbol']}(): pass\n", encoding="utf-8")
        for case_id, ask, expected in probes:
            start = time.perf_counter()
            result = dkc.query_catalog(root, ask=ask, limit=3, max_bytes=1750)
            elapsed = round((time.perf_counter() - start) * 1000, 3)
            hits = result.get("entries") or []
            top = hits[0] if hits else {}
            origin = expected["provenance"]
            rank = next((i for i, e in enumerate(hits, 1) if e["id"] == expected["id"]), None)
            cases.append(dict(id=case_id, rank=rank, elapsedMs=elapsed,
                              payloadBytes=len(json.dumps(result, ensure_ascii=False).encode()),
                              evidence=top.get("reports") == origin["reports"] and
                                       top.get("commits") == origin["commits"],
                              reason=top.get("summary") == expected["summary"],
                              scope=top.get("validityClass") == expected["validityClass"],
                              nextCheck=top.get("reuseGuidance") == expected["reuseGuidance"],
                              falseReuse=any(e.get("validityClass") == "IMMEDIATE_REUSE" for e in hits)))
    fingerprint = json.dumps([entries, probes], ensure_ascii=False, sort_keys=True).encode()
    return dict(queryCount=len(cases), inputSha256=hashlib.sha256(fingerprint).hexdigest(),
                top1=sum(c["rank"] == 1 for c in cases), top3=sum(bool(c["rank"]) for c in cases),
                falseReuse=sum(c["falseReuse"] for c in cases),
                correct=sum(c["rank"] == 1 and all(c[k] for k in ("evidence", "reason", "scope", "nextCheck"))
                            for c in cases), p95Ms=_p95([c["elapsedMs"] for c in cases]), cases=cases)


def run_benchmark(root: Path) -> dict[str, Any]:
    tools = (
        "dev_knowledge_catalog",
        "dev_knowledge_catalog_conditional",
        "git_experience_recall",
        "orch_know",
        "dot_memory_boost",
    )
    results = {tool: _eval_tool(root, tool) for tool in tools}
    holdout = eval_holdout_conditional(root)
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "queryCount": len(EVAL_CASES),
        "results": results,
        "holdoutCodex": holdout,
        "patchMemory": eval_patch_memory(),
    }


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    deltas: dict[str, Any] = {}
    b_res = before.get("results") or {}
    a_res = after.get("results") or {}
    for tool, a_row in a_res.items():
        b_row = b_res.get(tool) or {}
        deltas[tool] = {
            "coldMsBefore": b_row.get("coldMs"),
            "coldMsAfter": a_row.get("coldMs"),
            "warmAvgMsBefore": b_row.get("warmAvgMs"),
            "warmAvgMsAfter": a_row.get("warmAvgMs"),
            "top1AccuracyBefore": b_row.get("top1Accuracy"),
            "top1AccuracyAfter": a_row.get("top1Accuracy"),
            "recallAt3Before": b_row.get("recallAt3"),
            "recallAt3After": a_row.get("recallAt3"),
            "mrrAt3Before": b_row.get("mrrAt3"),
            "mrrAt3After": a_row.get("mrrAt3"),
            "staleOverCurrentBefore": b_row.get("staleOverCurrentCount"),
            "staleOverCurrentAfter": a_row.get("staleOverCurrentCount"),
            "irrelevantHitRateBefore": b_row.get("irrelevantHitRate"),
            "irrelevantHitRateAfter": a_row.get("irrelevantHitRate"),
            "handoffCompletenessBefore": b_row.get("handoffFieldCompletenessRate"),
            "handoffCompletenessAfter": a_row.get("handoffFieldCompletenessRate"),
        }
    return {
        "schemaVersion": "awx.github-memory-synergy-compare.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "beforeGeneratedAtUtc": before.get("generatedAtUtc"),
        "afterGeneratedAtUtc": after.get("generatedAtUtc"),
        "tools": deltas,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark 12-query GitHub external memory recall")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument("--output", required=True)
    ap.add_argument("--before", default="")
    ap.add_argument("--compare-out", default="")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    report = run_benchmark(root)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.before and args.compare_out:
        before_doc = json.loads(Path(args.before).read_text(encoding="utf-8"))
        comp = compare_reports(before_doc, report)
        comp_path = Path(args.compare_out)
        comp_path.parent.mkdir(parents=True, exist_ok=True)
        comp_path.write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = {
        tool: {
            "coldMs": row["coldMs"],
            "warmAvgMs": row["warmAvgMs"],
            "top1": row["top1Accuracy"],
            "recall3": row["recallAt3"],
            "mrr3": row["mrrAt3"],
            "stale": row["staleOverCurrentCount"],
            "handoff": row["handoffFieldCompletenessRate"],
        }
        for tool, row in report["results"].items()
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
