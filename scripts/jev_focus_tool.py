#!/usr/bin/env python3
"""Jev 포커스-확장 밸런스 평가 도구 (mock/오프라인 전용, 외부 실호출 0).

쿼리·태스크 지시문의 "당면 과제 포커스(FOCUS)" 필요도를 [0,1] 확률로 추정하고,
`--threshold` 이상이면 FOCUS(잠재 확장 보류, 로컬/당면 컨텍스트 우선), 미만이면
EXPAND(잠재 데이터 확장 허용)로 판정한다. Jev /v1/evaluate의 ChoiceObservation
probability>=threshold 게이트와 같은 규약을 에이전트 작업 루프에 재현한다.

사용:
  python -B scripts/jev_focus_tool.py --mock --query "fix this error" [--threshold 0.65]
  python -B scripts/jev_focus_tool.py --mock --query ... --probability 0.9 --json
  python -B scripts/jev_focus_tool.py --task-file <path> ...
  python -B scripts/jev_focus_tool.py --classify-brief --task-file <brief> [--json]
      PASTE_DEVIN/브리프 텍스트를 판정하고 추천 스킬 태그 목록을 함께 출력한다.

exit: 0=FOCUS, 3=EXPAND, 2=사용법 오류. 어떤 입력 결함에도 FOCUS로 fail-soft.
"""
import argparse
import json
import math
import os
import re
import sys

FOCUS_EXIT, EXPAND_EXIT, USAGE_EXIT = 0, 3, 2
DEFAULT_THRESHOLD = 0.65

# 당면 과제(지금 여기의 결함·대상)를 가리키는 단서: 포커스 필요도 상승.
FOCUS_CUES = (
    "fix", "bug", "error", "fail", "broken", "this file", "this line", "now",
    "urgent", "regression", "stacktrace", "exception", "compile", "test",
    "수정", "오류", "버그", "지금", "이 파일", "고쳐", "당장", "실패", "컴파일",
)
# 잠재 데이터 확장(탐색·비교·그래프·멀티홉)을 가리키는 단서: 포커스 필요도 하강.
EXPAND_CUES = (
    "explore", "compare", "alternatives", "research", "survey", "related",
    "graph", "multi-hop", "multihop", "expand", "broaden", "brainstorm",
    "what else", "discover", "latent", "확장", "비교", "탐색", "탐구", "관련",
    "대안", "조사", "그래프", "브레인스톰",
)
_WORD = re.compile(r"[a-zA-Z가-힣\-]+")

# 브리프 분류 시 항상 선두에 붙는 기본 실행자 태그.
BASELINE_BRIEF_TAGS = ("@objective-executor",)
# 브리프 본문 단서 → 추천 스킬 태그 (앞쪽이 우선, FOCUS_CUES와 같은 양방향 부분일치).
BRIEF_SKILL_TAG_CUES = (
    ("@demo1-staged-method", ("paste_devin", "paste_grok", "staged", "지시서")),
    ("@demo1-evidence-debugging", ("debug", "디버그", "stacktrace", "traceback")),
    ("@demo1-meta-display-simple-caption", ("lens", "렌즈", "caption", "캡션", "안경")),
    ("@demo1-meta-display-verification", ("18180", "simulator", "시뮬레이터")),
    ("@demo1-nova-focus", ("nova", "노바", "wake-word")),
    ("@demo1-conversate-hint-context", ("hint", "힌트", "conversate")),
    ("@demo1-rag-strategy-orchestration", ("rag", "moe", "extremez", "self-ask")),
    ("@demo1-api-routing-inventory", ("provider", "ollama", "gemini", "chatgpt-oauth", "라우팅")),
    ("@demo1-db-agent-cli", ("lmsdb", "데이터베이스")),
    ("@demo1-runtime-health-recover", ("health", "재시작")),
    ("@demo1-git-vibe-workflow", ("git", "commit", "커밋")),
    ("@demo1-work-ledger", ("journal", "ledger", "저널", "대장")),
    ("@demo1-devin-source-orchestrator", ("multi-seam", "seam", "오케스트")),
    ("@regression-check", ("regression", "회귀")),
    ("@compile-verify-smoke", ("compile", "컴파일", "smoke", "스모크")),
)


def _terms(query):
    return [t.lower() for t in _WORD.findall(str(query))]


def heuristic_probability(query):
    """큐어 가중치로 포커스 필요도 확률을 추정한다. 확장 큐어는 포커스를 낮춘다."""
    terms = _terms(query)
    if not terms:
        return 1.0, "empty_query_focus_default"
    focus_hits = sum(1 for cue in FOCUS_CUES if any(cue in t or t in cue for t in terms))
    expand_hits = sum(1 for cue in EXPAND_CUES if any(cue in t or t in cue for t in terms))
    score = 0.5 + 0.15 * focus_hits - 0.15 * expand_hits
    probability = min(1.0, max(0.0, score))
    reason = "heuristic focus_cues=%d expand_cues=%d" % (focus_hits, expand_hits)
    return probability, reason


def evaluate(query, probability=None, threshold=DEFAULT_THRESHOLD):
    """FOCUS/EXPAND 판정. 어떤 결함에도 FOCUS로 fail-soft한다."""
    try:
        threshold = float(threshold)
        if not math.isfinite(threshold) or threshold < 0 or threshold > 1:
            threshold = DEFAULT_THRESHOLD
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    mode = "mock"
    if probability is None:
        probability, reason = heuristic_probability(query if query is not None else "")
    else:
        try:
            probability = float(probability)
        except (TypeError, ValueError):
            probability = float("nan")
        if not math.isfinite(probability) or probability < 0 or probability > 1:
            return {"verdict": "FOCUS", "probability": None, "threshold": threshold,
                    "mode": mode, "reason": "invalid_probability_fail_soft"}
        reason = "injected_probability"
    verdict = "FOCUS" if probability >= threshold else "EXPAND"
    return {"verdict": verdict, "probability": probability,
            "threshold": threshold, "mode": mode, "reason": reason}


def classify_brief(text, probability=None, threshold=DEFAULT_THRESHOLD):
    """브리프/PASTE 텍스트를 FOCUS·EXPAND로 판정하고 추천 스킬 태그를 붙인다.

    evaluate()와 동일한 임계 규약·fail-soft를 따르고, 결과에 briefKind
    (paste_devin/paste_grok/brief/empty)·skillTags·matchedTags를 덧붙인다.
    """
    raw = text if isinstance(text, str) else str(text if text is not None else "")
    result = evaluate(raw, probability=probability, threshold=threshold)
    lowered = raw.lower()
    if "paste_devin" in lowered:
        brief_kind = "paste_devin"
    elif "paste_grok" in lowered:
        brief_kind = "paste_grok"
    elif raw.strip():
        brief_kind = "brief"
    else:
        brief_kind = "empty"
    terms = [t for t in _terms(raw) if len(t) >= 2]  # 한 글자 토큰은 태그 오탐 제외
    matched = [tag for tag, cues in BRIEF_SKILL_TAG_CUES
               if any(cue in t or t in cue for t in terms for cue in cues)]
    tags = list(BASELINE_BRIEF_TAGS)
    if brief_kind == "paste_grok":
        tags.append("@demo1-grok-executor")
    tags.extend(tag for tag in matched if tag not in tags)
    result["briefKind"] = brief_kind
    result["skillTags"] = tags
    result["matchedTags"] = matched
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Jev focus-vs-expand gate (mock only)")
    parser.add_argument("--mock", action="store_true",
                        help="모의 평가 모드 (유일 모드; 외부 호출 없음)")
    parser.add_argument("--query", default="", help="평가할 쿼리/지시문")
    parser.add_argument("--task-file", default=None, help="지시문 파일 경로 (query 대신)")
    parser.add_argument("--probability", type=float, default=None,
                        help="모의 포커스 확률 직접 주입 [0,1]")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                        help="FOCUS 판정 임계값 (기본 0.65)")
    parser.add_argument("--classify-brief", action="store_true",
                        help="브리프/PASTE 판정 + 추천 스킬 태그 목록 산출")
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    args = parser.parse_args(argv)

    query = args.query
    if args.task_file:
        try:
            with open(args.task_file, "r", encoding="utf-8", errors="replace") as handle:
                query = handle.read()
        except OSError:
            query = ""  # 읽기 실패도 FOCUS로 fail-soft

    if args.classify_brief:
        result = classify_brief(query, probability=args.probability,
                                threshold=args.threshold)
    else:
        result = evaluate(query, probability=args.probability,
                          threshold=args.threshold)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        probability = result["probability"]
        shown = "n/a" if probability is None else "%.3f" % probability
        if args.classify_brief:
            print("%s kind=%s probability=%s threshold=%.3f tags=%s (%s)" % (
                result["verdict"], result["briefKind"], shown,
                result["threshold"], ",".join(result["skillTags"]),
                result["reason"]))
        else:
            print("%s probability=%s threshold=%.3f (%s)" % (
                result["verdict"], shown, result["threshold"], result["reason"]))
    return FOCUS_EXIT if result["verdict"] == "FOCUS" else EXPAND_EXIT


if __name__ == "__main__":
    sys.exit(main())
