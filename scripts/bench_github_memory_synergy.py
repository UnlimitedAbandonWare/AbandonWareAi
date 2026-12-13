#!/usr/bin/env python3
"""Deterministic 12-query benchmark for GitHub external memory & multi-surface recall."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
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
        "targets": ["docs/rag_sparse_status.md"],
        "knowTopic": "bm25",
        "expectedRefs": ["CDR-01", "HK-202612-BM25-SPARSE-RRF-DEFER", "docs/rag_sparse_status.md"],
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
    if tool == "dev_knowledge_catalog":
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

    if tool == "dev_knowledge_catalog":
        dkc._CATALOG_CACHE.clear()
    elif tool == "orch_know" and hasattr(know, "_MAP_INDEX_CACHE"):
        know._MAP_INDEX_CACHE.clear()

    case_rows: list[dict[str, Any]] = []
    cold_ms = 0.0
    warm_latencies: list[float] = []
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

        if tool == "dev_knowledge_catalog":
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
        if idx == 0:
            cold_ms = elapsed_ms
        else:
            warm_latencies.append(elapsed_ms)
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


def run_benchmark(root: Path) -> dict[str, Any]:
    tools = ("dev_knowledge_catalog", "git_experience_recall", "orch_know", "dot_memory_boost")
    results = {tool: _eval_tool(root, tool) for tool in tools}
    return {
        "schemaVersion": SCHEMA,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "queryCount": len(EVAL_CASES),
        "results": results,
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
