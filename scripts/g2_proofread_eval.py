"""G2 문장 교정(g2-proofread) 출력을 오프라인 결정적으로 채점한다.

Usage:
  python -B scripts/g2_proofread_eval.py --pred preds.jsonl \
      [--cases data/eval/g2-proofread/cases.jsonl] [--json out.json]

cases JSONL: {"id","input","expected","category","must_keep":[str,...]}
preds JSONL: {"id": <case id>, "output"|"pred"|"text": <교정 결과>}

지표: exact / 정규화(공백 계열 단일 공백 축약) 일치, must_keep 보존률,
no_change 카테고리 과교정률, 카테고리별 표. 네트워크·프로바이더 호출 0.
Exit: 0 = 채점 완료, 2 = 입력 오류(파일 없음/JSON 파손/필드 누락/중복 id).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "data" / "eval" / "g2-proofread" / "cases.jsonl"
PRED_KEYS = ("output", "pred", "text")
REQUIRED_CASE_FIELDS = ("id", "input", "expected", "category", "must_keep")


def _die(msg: str) -> "SystemExit":
    print(f"[g2-proofread-eval] 입력 오류: {msg}", file=sys.stderr)
    raise SystemExit(2)


def norm(s: Any) -> str:
    """공백 계열(스페이스·탭·줄바꿈)을 단일 공백으로 축약하고 양끝을 자른다."""
    if not isinstance(s, str):
        return ""
    return " ".join(s.split())


def _iter_jsonl(path: Path):
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            for lineno, raw in enumerate(f, 1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as e:
                    _die(f"{path.name}:{lineno} JSON 파싱 실패 ({e.msg})")
                if not isinstance(obj, dict):
                    _die(f"{path.name}:{lineno} 객체가 아님")
                yield lineno, obj
    except FileNotFoundError:
        _die(f"파일 없음: {path}")


def load_cases(path: Path | str) -> dict[str, dict[str, Any]]:
    cases: dict[str, dict[str, Any]] = {}
    for lineno, obj in _iter_jsonl(Path(path)):
        for field in REQUIRED_CASE_FIELDS:
            if field not in obj:
                _die(f"{Path(path).name}:{lineno} 필수 필드 '{field}' 누락")
        cid = obj["id"]
        if not isinstance(cid, str) or not cid:
            _die(f"{Path(path).name}:{lineno} id가 빈 문자열이거나 문자열이 아님")
        if cid in cases:
            _die(f"{Path(path).name}:{lineno} 중복 id '{cid}'")
        if not isinstance(obj["input"], str) or not isinstance(obj["expected"], str):
            _die(f"{Path(path).name}:{lineno} input/expected가 문자열이 아님")
        if not isinstance(obj["category"], str):
            _die(f"{Path(path).name}:{lineno} category가 문자열이 아님")
        mk = obj["must_keep"]
        if not isinstance(mk, list) or not all(isinstance(x, str) for x in mk):
            _die(f"{Path(path).name}:{lineno} must_keep이 문자열 리스트가 아님")
        cases[cid] = {
            "id": cid,
            "input": obj["input"],
            "expected": obj["expected"],
            "category": obj["category"],
            "must_keep": mk,
        }
    if not cases:
        _die(f"케이스가 0건: {path}")
    return cases


def load_pred(path: Path | str) -> dict[str, str]:
    preds: dict[str, str] = {}
    for lineno, obj in _iter_jsonl(Path(path)):
        cid = obj.get("id")
        if not isinstance(cid, str) or not cid:
            _die(f"{Path(path).name}:{lineno} id 누락 또는 문자열 아님")
        value = None
        for key in PRED_KEYS:
            if isinstance(obj.get(key), str):
                value = obj[key]
                break
        if value is None:
            _die(f"{Path(path).name}:{lineno} output/pred/text 중 문자열 필드 없음")
        if cid in preds:
            _die(f"{Path(path).name}:{lineno} 중복 id '{cid}'")
        preds[cid] = value
    return preds


def score(cases: dict[str, dict[str, Any]], preds: dict[str, str]) -> dict[str, Any]:
    per_case: list[dict[str, Any]] = []
    cat_stats: dict[str, dict[str, Any]] = {}
    nc_total = nc_changed = 0
    missing = 0

    for cid, case in cases.items():
        cat = case["category"]
        st = cat_stats.setdefault(
            cat, {"n": 0, "exact": 0, "norm": 0, "mk_hit": 0, "mk_total": 0}
        )
        st["n"] += 1
        out = preds.get(cid)
        miss = out is None
        if miss:
            missing += 1
            out = ""

        exact = out == case["expected"]
        nmatch = norm(out) == norm(case["expected"])
        mk_hit = sum(1 for k in case["must_keep"] if norm(k) and norm(k) in norm(out))
        st["exact"] += int(exact)
        st["norm"] += int(nmatch)
        st["mk_hit"] += mk_hit
        st["mk_total"] += len(case["must_keep"])

        changed = norm(out) != norm(case["input"])
        if case["category"] == "no_change":
            nc_total += 1
            nc_changed += int(changed)

        per_case.append(
            {
                "id": cid,
                "category": cat,
                "exact": exact,
                "norm_match": nmatch,
                "must_keep_hit": mk_hit,
                "must_keep_total": len(case["must_keep"]),
                "changed_vs_input": changed,
                "missing": miss,
            }
        )

    n = len(cases)
    exact_n = sum(r["exact"] for r in per_case)
    norm_n = sum(r["norm_match"] for r in per_case)
    mk_hit = sum(r["must_keep_hit"] for r in per_case)
    mk_total = sum(r["must_keep_total"] for r in per_case)
    return {
        "total_cases": n,
        "predictions": len(preds),
        "missing_predictions": missing,
        "extra_predictions": len([k for k in preds if k not in cases]),
        "exact": {"hit": exact_n, "rate": exact_n / n if n else 0.0},
        "norm_match": {"hit": norm_n, "rate": norm_n / n if n else 0.0},
        "must_keep": {"hit": mk_hit, "total": mk_total, "rate": mk_hit / mk_total if mk_total else 1.0},
        "overcorrection": {
            "total": nc_total,
            "changed": nc_changed,
            "rate": nc_changed / nc_total if nc_total else 0.0,
        },
        "per_category": cat_stats,
        "per_case": per_case,
    }


def print_report(result: dict[str, Any]) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    print("== g2-proofread 채점 결과 ==")
    print(
        f"케이스 {result['total_cases']} | 예측 {result['predictions']} | "
        f"누락 {result['missing_predictions']} | 잉여 {result['extra_predictions']}"
    )
    print(
        f"exact {result['exact']['hit']}/{result['total_cases']} ({result['exact']['rate']:.1%}) | "
        f"정규화 {result['norm_match']['hit']}/{result['total_cases']} ({result['norm_match']['rate']:.1%}) | "
        f"must_keep {result['must_keep']['hit']}/{result['must_keep']['total']} ({result['must_keep']['rate']:.1%})"
    )
    oc = result["overcorrection"]
    print(f"과교정(no_change 변경) {oc['changed']}/{oc['total']} ({oc['rate']:.1%})")
    print("category        n  exact  norm  mk_rate")
    for cat in sorted(result["per_category"]):
        st = result["per_category"][cat]
        rate = st["mk_hit"] / st["mk_total"] if st["mk_total"] else 1.0
        print(f"{cat:<15} {st['n']:>3} {st['exact']:>6} {st['norm']:>5} {rate:>8.1%}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="G2 proofread 오프라인 채점기")
    ap.add_argument("--cases", default=str(DEFAULT_CASES), help="cases.jsonl 경로")
    ap.add_argument("--pred", required=True, help="예측 JSONL: {id, output|pred|text}")
    ap.add_argument("--json", default="", help="결과 JSON 저장 경로(선택)")
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    preds = load_pred(args.pred)
    result = score(cases, preds)
    print_report(result)
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
