#!/usr/bin/env python3
"""Jev 확률적 선택 블렌드 도구 (mock/오프라인 전용, 외부 실호출 0).

Jev /v1/evaluate의 ChoiceObservation.probability 규약을 스크립트 실행
파이프라인에 섞어넣는 러너: 후보별 휴리스틱 점수 -> 온도 softmax ->
blend-ratio로 결정적 argmax와 확률적 샘플링을 혼합 -> 선택 후보의 유효
확률이 --threshold 미달이면 안전 기본 옵션(candidates[0])으로 폴백한다.

사용:
  python -B scripts/jev_probabilistic_blend.py --mock --query "fix this error"
  python -B scripts/jev_probabilistic_blend.py --mock --query "explore graph" \
      --candidates FOCUS,EXPAND --threshold 0.65 --temperature 1.0 \
      --blend-ratio 0.5 --seed 42 --json

exit: 0=수락된 선택, 3=임계 미달/결함 폴백(선택은 항상 반환), 2=사용법 오류.
어떤 입력 결함에도 candidates[0](기본 FOCUS)로 fail-soft한다.
"""
import argparse
import json
import math
import random
import re
import sys

OK_EXIT, FALLBACK_EXIT, USAGE_EXIT = 0, 3, 2
DEFAULT_THRESHOLD = 0.65
DEFAULT_TEMPERATURE = 1.0
DEFAULT_BLEND_RATIO = 0.0  # 결정적 기본: 파이프라인 안전 우선
DEFAULT_CANDIDATES = ("FOCUS", "EXPAND")

_WORD = re.compile(r"[a-zA-Z가-힣\-]+")

# jev_focus_tool과 같은 큐어 세트 — 쿼리 성향을 후보 점수에 반영한다.
FOCUS_CUES = (
    "fix", "bug", "error", "fail", "broken", "this file", "this line", "now",
    "urgent", "regression", "stacktrace", "exception", "compile", "test",
    "수정", "오류", "버그", "지금", "이 파일", "고쳐", "당장", "실패", "컴파일",
)
EXPAND_CUES = (
    "explore", "compare", "alternatives", "research", "survey", "related",
    "graph", "multi-hop", "multihop", "expand", "broaden", "brainstorm",
    "what else", "discover", "latent", "확장", "비교", "탐색", "탐구", "관련",
    "대안", "조사", "그래프", "브레인스톰",
)


def _terms(text):
    return [t.lower() for t in _WORD.findall(str(text))]


def _cue_hits(terms, cues):
    return sum(1 for cue in cues if any(cue in t or t in cue for t in terms))


def _finite_float(value, default):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def candidate_scores(query, candidates):
    """후보별 관련 점수. 쿼리 큐어 성향 + 후보 토큰 오버랩 + 앞쪽 미세 우선."""
    terms = _terms(query)
    focus_hits = _cue_hits(terms, FOCUS_CUES)
    expand_hits = _cue_hits(terms, EXPAND_CUES)
    scores = []
    total = len(candidates)
    for index, name in enumerate(candidates):
        name_terms = _terms(name)
        overlap = sum(terms.count(t) for t in name_terms)
        # 후보 이름이 큐어 세트에 걸리면 그 성향의 쿼리 큐어 수를 점수에 합산.
        affinity = 0.15 * focus_hits if _cue_hits(name_terms, FOCUS_CUES) else 0
        affinity += 0.15 * expand_hits if _cue_hits(name_terms, EXPAND_CUES) else 0
        score = 0.5 + 0.15 * overlap + affinity + (total - index) * 1e-6
        scores.append(score if math.isfinite(score) else 0.0)
    return scores


def softmax(scores, temperature):
    """온도 softmax. 탈온도/빈 입력은 균등 분포로 fail-soft."""
    if not scores:
        return []
    temp = _finite_float(temperature, DEFAULT_TEMPERATURE)
    if temp <= 0:
        temp = 1e-9  # 사실상 argmax 원-핫
    peak = max(scores)
    exps = [math.exp(min(700.0, (s - peak) / temp)) for s in scores]
    total = sum(exps)
    if not total or not math.isfinite(total):
        return [1.0 / len(scores)] * len(scores)
    return [e / total for e in exps]


def blend_distribution(probs, argmax_index, blend_ratio):
    """유효 분포 = (1-lambda)*onehot(argmax) + lambda*softmax."""
    ratio = _finite_float(blend_ratio, 0.0)
    ratio = min(1.0, max(0.0, ratio))
    return [(1.0 - ratio) * (1.0 if i == argmax_index else 0.0)
            + ratio * p for i, p in enumerate(probs)]


def _parse_candidates(raw):
    if isinstance(raw, str):
        items = [c.strip() for c in raw.split(",") if c.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(c).strip() for c in raw if str(c).strip()]
    else:
        items = []
    return items or list(DEFAULT_CANDIDATES)


def _fail_soft(candidates, threshold, temperature, blend_ratio, reason):
    """어떤 결함에도 기본 결정적 옵션(candidates[0])을 돌려준다."""
    picked = candidates[0]
    return {"query": None, "candidates": list(candidates), "scores": [],
            "probabilities": [], "effectiveProbabilities": [],
            "selected": picked, "selectedIndex": 0,
            "selectedProbability": None, "threshold": threshold,
            "temperature": temperature, "blendRatio": blend_ratio,
            "mode": "fail_soft", "accepted": False, "reason": reason}


def evaluate(query=None, candidates=None, threshold=DEFAULT_THRESHOLD,
             temperature=DEFAULT_TEMPERATURE, blend_ratio=DEFAULT_BLEND_RATIO,
             seed=None):
    """확률 블렌드 선택. 결함 입력은 전부 fail_soft로 떨어진다."""
    threshold = _finite_float(threshold, DEFAULT_THRESHOLD)
    if threshold < 0 or threshold > 1:
        threshold = DEFAULT_THRESHOLD
    cand = _parse_candidates(candidates if candidates is not None
                             else list(DEFAULT_CANDIDATES))
    if not isinstance(query, str) or not query.strip() or not _terms(query):
        return _fail_soft(cand, threshold, temperature, blend_ratio,
                          "invalid_query_fail_soft")
    temp = _finite_float(temperature, float("nan"))
    if not math.isfinite(temp) or temp <= 0:
        return _fail_soft(cand, threshold, temperature, blend_ratio,
                          "invalid_temperature_fail_soft")
    ratio_raw = blend_ratio
    ratio = _finite_float(blend_ratio, float("nan"))
    if not math.isfinite(ratio):
        return _fail_soft(cand, threshold, temperature, blend_ratio,
                          "invalid_blend_ratio_fail_soft")
    ratio = min(1.0, max(0.0, ratio))
    try:
        scores = candidate_scores(query, cand)
        probs = softmax(scores, temp)
        argmax_index = max(range(len(cand)), key=lambda i: scores[i])
        effective = blend_distribution(probs, argmax_index, ratio)
        if ratio <= 0.0:
            mode = "deterministic"
            index = argmax_index
        else:
            mode = "probabilistic" if ratio >= 1.0 else "blend"
            rng = random.Random(seed) if seed is not None else random.Random()
            index = rng.choices(range(len(cand)), weights=effective, k=1)[0]
        picked_p = effective[index]
        if picked_p >= threshold:
            accepted, reason = True, "probability_meets_threshold"
        else:
            index = argmax_index
            effective = blend_distribution(probs, argmax_index, 0.0)
            picked_p = 1.0
            accepted, reason = False, "below_threshold_fallback"
            mode += "_fallback"
    except Exception as exc:  # 어떤 계산 결함에도 안전 폴백
        return _fail_soft(cand, threshold, temperature, blend_ratio,
                          "error:%s" % type(exc).__name__)
    return {"query": query, "candidates": list(cand), "scores": scores,
            "probabilities": probs, "effectiveProbabilities": effective,
            "selected": cand[index], "selectedIndex": index,
            "selectedProbability": picked_p, "threshold": threshold,
            "temperature": temp, "blendRatio": ratio,
            "blendRatioInput": ratio_raw, "mode": mode, "accepted": accepted,
            "seed": seed, "reason": reason}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Jev probabilistic selection blend (mock only)")
    parser.add_argument("--mock", action="store_true",
                        help="모의 평가 모드 (유일 모드; 외부 호출 없음)")
    parser.add_argument("--query", default="", help="평가할 쿼리/지시문")
    parser.add_argument("--candidates", default=",".join(DEFAULT_CANDIDATES),
                        help="콤마구분 선택 후보 (기본 FOCUS,EXPAND)")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                        help="선택 수락 임계값 (기본 0.65)")
    parser.add_argument("--temperature", type=float,
                        default=DEFAULT_TEMPERATURE,
                        help="softmax 온도 (기본 1.0)")
    parser.add_argument("--blend-ratio", type=float, default=DEFAULT_BLEND_RATIO,
                        dest="blend_ratio",
                        help="0.0=결정적 ~ 1.0=순수 확률적 (기본 0.0)")
    parser.add_argument("--seed", type=int, default=None,
                        help="재현용 난수 시드 (미지정 시 비결정)")
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    args = parser.parse_args(argv)

    result = evaluate(query=args.query, candidates=args.candidates,
                      threshold=args.threshold, temperature=args.temperature,
                      blend_ratio=args.blend_ratio, seed=args.seed)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        shown = "n/a" if result["selectedProbability"] is None \
            else "%.3f" % result["selectedProbability"]
        print("%s p=%s mode=%s accepted=%s threshold=%.3f blend=%.3f (%s)" % (
            result["selected"], shown, result["mode"], result["accepted"],
            result["threshold"], result["blendRatio"], result["reason"]))
    return OK_EXIT if result["accepted"] else FALLBACK_EXIT


if __name__ == "__main__":
    sys.exit(main())
