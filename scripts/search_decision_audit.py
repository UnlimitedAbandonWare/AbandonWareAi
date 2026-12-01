# -*- coding: utf-8 -*-
"""SearchDecision 판정 감사 도구 (DEVIN uaw-15).

`main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` 의
AUTO 모드 휴리스틱을 파이썬으로 미러해 `data/eval/search-decision/cases.jsonl`
40문항 기대값과 대조한다. `--live N` 을 주면 앞에서부터 N건만 라이브
`/api/internal/search/decision` 드라이런 엔드포인트(실제 decide() 호출,
프로바이더 검색 실행 없음)로 실서버 판정과도 대조한다.

미러 출처(파일:라인)는 각 함수 주석에 남긴다. 감사 전용 도구이며 제품
코드가 아니다. 미러와 라이브가 다르면 라이브가 정답이다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request

# --- SearchDecisionService.java:23-28 ------------------------------------
SELF_CONTAINED_ARITHMETIC = re.compile(
    r"[+-]?\d{1,12}(?:\.\d{1,12})?\s*(?:더하기|빼기|곱하기|나누기|[+*/x×÷−-])\s*"
    r"[+-]?\d{1,12}(?:\.\d{1,12})?\s*(?:은|는)?\s*"
    r"(?:(?:의\s*)?(?:답|값|결과)(?:을|은|는|이)?\s*)?"
    r"(?:숫자\s*(?:한\s*개)?\s*(?:로)?\s*(?:만)?\s*)?"
    r"(?:(?:알려|답해|계산해)\s*줘|(?:얼마|몇)(?:야|이야|인가요)?|=)?\s*[?!.]*$")

# --- SearchDecisionService.java:30-34 ------------------------------------
KOREAN_SEARCH_COMMAND = re.compile(
    r"(?:^|\s)검색(?:해서(?=\s)|해\s*(?:줘|주세요)(?=\s|[.!?]|$)|하라(?=\s|[.!?]|$)|하여(?=\s))")
KOREAN_SEARCH_PROHIBITION = re.compile(
    r"(?:^|\s)검색(?:해서|하여)[^.!?\n]*하지\s*(?:마|말)")

# --- SearchDecisionService.java:36-69 ------------------------------------
# Java 경계 [\p{L}\p{N}\p{M}\p{Pc}] 는 파이썬 \w 로 근사한다(결합표지 M만 차이).
ENGLISH_RECENCY_INTENT = re.compile(
    r"(?<!\w)(?:latest|recent|update|release|news|current|today)(?!\w)")
LOCAL_UPDATE_COMMAND = re.compile(
    r"^\s*(?:please\s+)?update\s+(?:"
    r"(?:my|your)\s+(?:profile|account|settings)\b"
    r"|(?:the\s+)?(?:profile|account|settings)(?=\s*(?:[.!?]|please|now)?\s*$)"
    r"|local\s+(?:state|session|configuration|config|runtime)\b)")
POSSESSIVE_UPDATE_CONTEXT = re.compile(
    r"(?<!\w)update[\t ]+(?:my|your)[\t ]+(?:profile|account|settings)(?!\w)")
NOUN_UPDATE_COMMAND = re.compile(
    r"^\s*(?:profile|account|settings)[\t ]+update\s*[.!?]?\s*$")
LOCAL_STATE_CONTEXT = re.compile(
    r"(?<!\w)local[\t ]+(?:state|session|configuration|config|runtime)(?!\w)")
CURRENT_LOCAL_STATE_CONTEXT = re.compile(
    r"(?<!\w)current[\t ]+(?:profile|account|settings|state|session|configuration|config|runtime)(?!\w)")
ENGLISH_LOCAL_INTENT = re.compile(
    r"(?<!\w)(?:near me|best|recommend\w*|price|review|opening hours)(?!\w)")

RECENCY_MARKERS = (
    "최신", "최근", "업데이트", "패치", "출시", "발표", "뉴스", "근황", "현재", "지금", "오늘")
LOCAL_REC_MARKERS = (
    "맛집", "추천", "근처", "가격", "얼마", "영업시간", "영업 시간",
    "위치", "가는 법", "가는법", "후기", "리뷰", "예약")
FACT_VERIFY_MARKERS = (
    "사실관계", "팩트체크", "팩트 체크", "교차 검증", "교차검증",
    "fact check", "fact-check", "cross-check", "cross check",
    "verify the facts", "verify facts")
WEB_LOOKUP_EN_MARKERS = (
    "search the web", "browse the web", "look up online", "lookup online",
    "find online", "web lookup")
WEB_LOOKUP_KO_MARKERS = ("찾아", "찾아보", "검색해", "검색하", "가져오", "확인해", "확인하")
SESSION_META_MARKERS = (
    "기억", "세션", "대화", "맥락", "방금", "아까", "직전", "이전", "앞서",
    "저장", "earlier", "previous message", "last message",
    "this session", "the session", "our conversation", "conversation",
    "you said", "i said", "we talked", "remember when", "chat history")
SESSION_FOLLOWUP_MARKERS = (
    "그럼", "그러면", "그래서", "그런데", "이제", "계속", "그거", "그것",
    "다음", "다시", "then", "now what", "what now", "continue",
    "and then", "so what", "what should")
SESSION_RECALL_MARKERS = (
    "뭐라고", "뭐라 했", "말했", "물어봤", "질문", "얘기", "말한",
    "did i say", "did i ask", "what i said", "what did i")
GENERAL_QUESTION_MARKERS = ("무엇", "어떻게", "왜")


def contains_any(q, markers):
    """SearchDecisionService.java:257-267."""
    if not q:
        return False
    return any(m and m in q for m in markers)


def has_explicit_web_lookup(q):
    """SearchDecisionService.java:183-192."""
    korean_web_lookup = "웹" in q and contains_any(q, WEB_LOOKUP_KO_MARKERS)
    korean_search_command = (
        KOREAN_SEARCH_COMMAND.search(q) is not None
        and KOREAN_SEARCH_PROHIBITION.search(q) is None)
    return (korean_web_lookup or korean_search_command
            or contains_any(q, WEB_LOOKUP_EN_MARKERS))


def has_fact_verification(q):
    """SearchDecisionService.java:194-200."""
    return contains_any(q, FACT_VERIFY_MARKERS)


def has_recency(q):
    """SearchDecisionService.java:202-218."""
    local_update = (LOCAL_UPDATE_COMMAND.search(q)
                    or POSSESSIVE_UPDATE_CONTEXT.search(q)
                    or NOUN_UPDATE_COMMAND.search(q))
    if local_update and not contains_any(q, ("latest", "recent", "release", "news")):
        return False
    if ((LOCAL_STATE_CONTEXT.search(q) or CURRENT_LOCAL_STATE_CONTEXT.search(q))
            and not contains_any(q, ("latest", "recent", "release", "news", "today"))):
        return False
    return contains_any(q, RECENCY_MARKERS) or ENGLISH_RECENCY_INTENT.search(q) is not None


def has_local_or_recommendation(q):
    """SearchDecisionService.java:220-226."""
    return contains_any(q, LOCAL_REC_MARKERS) or ENGLISH_LOCAL_INTENT.search(q) is not None


def looks_like_session_context(q):
    """SearchDecisionService.java:235-255."""
    if not q or not q.strip():
        return False
    if not contains_any(q, SESSION_META_MARKERS):
        return False
    return (contains_any(q, SESSION_FOLLOWUP_MARKERS)
            or contains_any(q, SESSION_RECALL_MARKERS))


def simulate_decision(query, infer_general=True):
    """SearchDecisionService.decide AUTO 분기 미러 (java:133-179).

    반환: {"shouldSearch": bool, "depth": "LIGHT"|"DEEP", "reason": str, "rule": str}
    """
    q = (query or "").lower()
    ends_with_question = q.strip().endswith("?")
    contains_comparative = " vs " in q or "비교" in q or "뭐가 더" in q
    explicit_web_lookup = has_explicit_web_lookup(q)
    fact_verification = has_fact_verification(q)
    recency_intent = has_recency(q)
    if explicit_web_lookup and fact_verification:
        return {"shouldSearch": True, "depth": "DEEP", "rule": "explicit+factcheck",
                "reason": "Explicit web fact-check intent triggers deep search"}
    if contains_comparative:
        return {"shouldSearch": True, "depth": "DEEP", "rule": "comparative",
                "reason": "Comparative query triggers deep search"}
    if explicit_web_lookup:
        return {"shouldSearch": True, "depth": "LIGHT", "rule": "explicit-lookup",
                "reason": "Explicit web lookup intent triggers light search"}
    if recency_intent:
        return {"shouldSearch": True, "depth": "LIGHT", "rule": "recency",
                "reason": "Explicit recency intent triggers light search"}
    if SELF_CONTAINED_ARITHMETIC.match(q.strip()):
        return {"shouldSearch": False, "depth": "LIGHT", "rule": "arithmetic",
                "reason": "Self-contained arithmetic does not require web evidence"}
    if has_local_or_recommendation(q):
        if looks_like_session_context(q):
            return {"shouldSearch": False, "depth": "LIGHT", "rule": "session-context(local)",
                    "reason": "Session-context follow-up does not need web evidence"}
        return {"shouldSearch": True, "depth": "LIGHT", "rule": "local/rec",
                "reason": "Local/recommendation intent triggers light search"}
    if infer_general and (ends_with_question
                          or contains_any(q, GENERAL_QUESTION_MARKERS)):
        if looks_like_session_context(q):
            return {"shouldSearch": False, "depth": "LIGHT", "rule": "session-context(question)",
                    "reason": "Session-context follow-up does not need web evidence"}
        return {"shouldSearch": True, "depth": "LIGHT", "rule": "general-question",
                "reason": "Question detected triggers light search"}
    return {"shouldSearch": False, "depth": "LIGHT", "rule": "none",
            "reason": "No search needed (heuristic)"}


def load_cases(path):
    """cases.jsonl 로드: {id, query, expect_search, expect_depth, note}."""
    cases = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            cases.append(json.loads(line))
    return cases


def fetch_live_decision(query, base="http://127.0.0.1:18180", timeout=10.0):
    """GET /api/internal/search/decision 드라이런. 실패 시 {"error": ...} 반환."""
    url = (base.rstrip("/") + "/api/internal/search/decision?"
           + urllib.parse.urlencode({"q": query, "mode": "AUTO"}))
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return {"ok": True, "status": resp.status,
                    "shouldSearch": body.get("shouldSearch"),
                    "depth": body.get("depth"),
                    "reason": body.get("reason")}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": "http_%d" % e.code}
    except Exception as e:  # noqa: BLE001 - 감사 도구, 실패는 데이터로 기록
        return {"ok": False, "status": None, "error": type(e).__name__}


def audit_cases(cases):
    """코드 규칙 미러 기준 감사. 반환: per-case 결과 + 요약."""
    rows = []
    for c in cases:
        sim = simulate_decision(c.get("query", ""))
        exp = bool(c.get("expect_search"))
        depth_ok = True
        if exp and sim["shouldSearch"] and c.get("expect_depth"):
            depth_ok = (sim["depth"] == c["expect_depth"])
        match = (sim["shouldSearch"] == exp) and depth_ok
        rows.append({
            "id": c.get("id"), "query": c.get("query"),
            "expect_search": exp, "expect_depth": c.get("expect_depth"),
            "sim_search": sim["shouldSearch"], "sim_depth": sim["depth"],
            "sim_rule": sim["rule"], "sim_reason": sim["reason"],
            "match": match,
        })
    mismatches = [r for r in rows if not r["match"]]
    return {
        "total": len(rows),
        "expected_search": sum(1 for c in cases if c.get("expect_search")),
        "expected_no_search": sum(1 for c in cases if not c.get("expect_search")),
        "mismatch_count": len(mismatches),
        "mismatch_rate": (len(mismatches) / len(rows)) if rows else 0.0,
        "false_negatives": [r["id"] for r in mismatches if r["expect_search"]],
        "false_positives": [r["id"] for r in mismatches if not r["expect_search"]],
        "rows": rows,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="SearchDecision 40문항 판정 감사")
    ap.add_argument("--cases", default="data/eval/search-decision/cases.jsonl")
    ap.add_argument("--live", type=int, default=0,
                    help="앞에서부터 N건만 /api/internal/search/decision 라이브 대조")
    ap.add_argument("--live-base", default="http://127.0.0.1:18180")
    ap.add_argument("--live-ids", default="",
                    help="쉼표 구분 id 목록이면 그 케이스만 라이브 대조")
    ap.add_argument("--out", default="", help="결과 JSON 저장 경로")
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    report = audit_cases(cases)

    live_rows = []
    if args.live > 0 or args.live_ids:
        wanted = [i.strip() for i in args.live_ids.split(",") if i.strip()]
        targets = [c for c in cases if (c.get("id") in wanted)] if wanted else cases[: args.live]
        for c in targets:
            live = fetch_live_decision(c.get("query", ""), base=args.live_base)
            exp = bool(c.get("expect_search"))
            match = (live.get("ok") and live.get("shouldSearch") == exp
                     and (not exp or not c.get("expect_depth")
                          or live.get("depth") == c["expect_depth"]))
            live_rows.append({"id": c.get("id"), "query": c.get("query"),
                              "expect_search": exp, "live": live, "match": match})
        live_mismatch = [r for r in live_rows if not r["match"]]
        report["live"] = {
            "checked": len(live_rows),
            "mismatch_count": len(live_mismatch),
            "mismatch_rate": (len(live_mismatch) / len(live_rows)) if live_rows else 0.0,
            "mismatches": [r["id"] for r in live_mismatch],
            "rows": live_rows,
        }

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    json.dump({k: v for k, v in report.items() if k != "rows"},
              sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if report["mismatch_count"] == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
