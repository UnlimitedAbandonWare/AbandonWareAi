#!/usr/bin/env python3
"""jev_sdk_bridge.py — TypeSafe SDK (Jev System One) Python Integration Bridge.

Integrates the official `typesafe-sdk` library into demo-1's Jev toolkit.
Provides typed decision questions (Choice, Noul, Score), offline mock fallback,
and safe execution with zero external spend unless explicitly requested.

Usage:
  python -B scripts/jev_sdk_bridge.py --status
  python -B scripts/jev_sdk_bridge.py --mock --query "fix this bug now" --task focus
  python -B scripts/jev_sdk_bridge.py --mock --query "latest news today" --task search --json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

try:
    import typesafe_sdk
    from typesafe_sdk import Choice, Noul, Score, TypeSafeClient
    SDK_AVAILABLE = True
    SDK_VERSION = getattr(typesafe_sdk, "__version__", "unknown")
except ImportError:
    typesafe_sdk = None
    Choice = Noul = Score = TypeSafeClient = None
    SDK_AVAILABLE = False
    SDK_VERSION = None

# Optional ledger integration from demo-1 apikit
try:
    from apikit import jev_ledger
except ImportError:
    try:
        import jev_ledger
    except ImportError:
        jev_ledger = None

# Known task schemas for demo-1 Jev decision routing
TASK_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "focus": {
        "description": "당면 과제 포커스(FOCUS) vs 잠재 확장(EXPAND) 게이트",
        "question_id": "focus_balance",
        "type": "choice",
        "instructions": "Determine if the utterance demands immediate local focus (fixing, compiling, error) or permits latent expansion (exploring, comparing, multi-hop).",
        "criteria": {
            "FOCUS": "Requires immediate focus on local context, error fixing, or current files.",
            "EXPAND": "Permits broader exploratory search, multi-hop graph traversal, or comparative research.",
        },
        "default_choice": "FOCUS",
    },
    "search": {
        "description": "웹 검색 필요도 판정 (NONE / LIGHT / DEEP)",
        "question_id": "search_need",
        "type": "choice",
        "instructions": "Classify the web search depth needed for this query.",
        "criteria": {
            "NONE": "No web search needed; self-contained, conversational, or local context.",
            "LIGHT": "Light fact lookup or single verification needed.",
            "DEEP": "In-depth multi-source real-time search required.",
        },
        "default_choice": "NONE",
    },
    "route": {
        "description": "RAG 검색 경로 분류 (RECENT_ONLY / SCOPED_RAG / WEB / HYBRID / CLARIFY)",
        "question_id": "routeDecision",
        "type": "choice",
        "instructions": "Classify the confirmed question's retrieval route.",
        "criteria": {
            "RECENT_ONLY": "Recent conversation context alone can answer; no retrieval.",
            "SCOPED_RAG": "Needs retrieval over the caller-authorized prepared/scoped material only.",
            "WEB": "Needs current public web information.",
            "HYBRID": "Needs recent context plus retrieval.",
            "CLARIFY": "Too ambiguous to route; keep the deterministic baseline.",
        },
        "default_choice": "RECENT_ONLY",
    },
    "complexity": {
        "description": "질문 복잡도 수준 분류 (SIMPLE / MODERATE / COMPLEX)",
        "question_id": "complexityLevel",
        "type": "choice",
        "instructions": "Assess the reasoning complexity required for this request.",
        "criteria": {
            "SIMPLE": "Direct lookup, single step, or simple answer.",
            "MODERATE": "Multi-step reasoning or moderate synthesis required.",
            "COMPLEX": "Deep analytical, multi-hop, or high-ambiguity problem.",
        },
        "default_choice": "SIMPLE",
    },
}

_WORD = re.compile(r"[a-zA-Z가-힣\-]+")
FOCUS_CUES = {
    "fix", "bug", "error", "fail", "broken", "this file", "this line", "now",
    "urgent", "regression", "stacktrace", "exception", "compile", "test",
    "수정", "오류", "버그", "지금", "이 파일", "고쳐", "당장", "실패", "컴파일",
}
EXPAND_CUES = {
    "explore", "compare", "alternatives", "research", "survey", "related",
    "graph", "multi-hop", "multihop", "expand", "broaden", "brainstorm",
    "what else", "discover", "latent", "확장", "비교", "탐색", "탐구", "관련",
    "대안", "조사", "그래프", "브레인스톰",
}


def _terms(text: str) -> List[str]:
    return [t.lower() for t in _WORD.findall(str(text or ""))]


def evaluate_mock(query: str, task: str = "focus") -> Dict[str, Any]:
    """Offline heuristic evaluation with zero external calls."""
    terms = _terms(query)
    schema = TASK_SCHEMAS.get(task, TASK_SCHEMAS["focus"])

    if task == "focus":
        if not terms:
            return {
                "task": task,
                "choice": "FOCUS",
                "probability": 1.0,
                "reason": "empty_query_focus_default",
                "mock": True,
            }
        f_hits = sum(1 for c in FOCUS_CUES if any(c in t or t in c for t in terms))
        e_hits = sum(1 for c in EXPAND_CUES if any(c in t or t in c for t in terms))
        score = 0.5 + 0.15 * f_hits - 0.15 * e_hits
        prob = min(1.0, max(0.0, score))
        verdict = "FOCUS" if prob >= 0.65 else "EXPAND"
        return {
            "task": task,
            "choice": verdict,
            "probability": round(prob, 4),
            "reason": f"heuristic focus_cues={f_hits} expand_cues={e_hits}",
            "mock": True,
        }

    elif task == "search":
        web_cues = {"날씨", "뉴스", "최신", "주가", "today", "news", "current", "weather", "release", "2026"}
        hits = sum(1 for c in web_cues if any(c in t for t in terms))
        if hits >= 2:
            verdict, prob = "DEEP", 0.88
        elif hits == 1:
            verdict, prob = "LIGHT", 0.75
        else:
            verdict, prob = "NONE", 0.90
        return {
            "task": task,
            "choice": verdict,
            "probability": prob,
            "reason": f"heuristic web_cues={hits}",
            "mock": True,
        }

    elif task == "complexity":
        length = len(terms)
        if length > 25:
            verdict, prob = "COMPLEX", 0.82
        elif length > 10:
            verdict, prob = "MODERATE", 0.70
        else:
            verdict, prob = "SIMPLE", 0.85
        return {
            "task": task,
            "choice": verdict,
            "probability": prob,
            "reason": f"heuristic term_count={length}",
            "mock": True,
        }

    else:  # route
        if any(c in terms for c in ("최신", "news", "today", "weather")):
            verdict = "WEB"
        elif any(c in terms for c in ("규칙", "문서", "코드", "설정", "guide", "rule")):
            verdict = "SCOPED_RAG"
        else:
            verdict = "RECENT_ONLY"
        return {
            "task": task,
            "choice": verdict,
            "probability": 0.80,
            "reason": "heuristic route pattern",
            "mock": True,
        }


def check_status() -> Dict[str, Any]:
    """Reports SDK status, installed version, and safe key presence."""
    has_typesafe_key = bool(os.getenv("TYPESAFE_API_KEY"))
    has_gateway_key = bool(os.getenv("AI_GATEWAY_API_KEY"))

    return {
        "sdk_available": SDK_AVAILABLE,
        "sdk_version": SDK_VERSION,
        "supported_tasks": list(TASK_SCHEMAS.keys()),
        "auth_present": {
            "TYPESAFE_API_KEY": has_typesafe_key,
            "AI_GATEWAY_API_KEY": has_gateway_key,
        },
        "live_ready": SDK_AVAILABLE and (has_typesafe_key or has_gateway_key),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="TypeSafe SDK Jev Integration Bridge")
    parser.add_argument("--status", action="store_true", help="SDK 설치 및 키 상태 확인")
    parser.add_argument("--query", default="", help="평가할 쿼리/텍스트")
    parser.add_argument("--task", default="focus", choices=list(TASK_SCHEMAS.keys()),
                        help="평가할 Jev 태스크 (focus, search, route, complexity)")
    parser.add_argument("--mock", action="store_true", default=True,
                        help="오프라인 모의 평가 모드 (외부 호출 0)")
    parser.add_argument("--live", action="store_true", help="실제 TypeSafe API 호출 (키 필요)")
    parser.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")
    args = parser.parse_args(argv)

    if args.status:
        st = check_status()
        if args.json:
            print(json.dumps(st, indent=2, ensure_ascii=False))
        else:
            print("=== TypeSafe SDK (Jev) Bridge Status ===")
            print(f"SDK Installed: {st['sdk_available']} (version: {st['sdk_version']})")
            print(f"Supported Tasks: {', '.join(st['supported_tasks'])}")
            print(f"Auth Present: TYPESAFE_API_KEY={st['auth_present']['TYPESAFE_API_KEY']}, AI_GATEWAY_API_KEY={st['auth_present']['AI_GATEWAY_API_KEY']}")
            print(f"Live Ready: {st['live_ready']}")
        return 0

    if args.live:
        print("ERROR: Live execution requires explicit budget permit and ledger gate. Use --mock for safe evaluation.", file=sys.stderr)
        return 2

    # Run mock evaluation
    result = evaluate_mock(args.query, task=args.task)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"[{result['task'].upper()}] Choice={result['choice']} Probability={result.get('probability', 'n/a')} ({result['reason']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
