#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""multi_agent_compare_eval.py - 2~3개 에이전트 출력(AgentResult JSON) 비교 채점기.

uaw-10 (Devin), SSOT: docs/kb/2026-11-12-product-agent-roster-multiselect.md
Contract: main/java/com/example/lms/agent/roster/ProductAgent.java
  AgentResult(agentId, status[OK|PARTIAL|FAILED|SKIPPED], text,
              citations[{title,url,source}], provider, model,
              latencyMs, reasonCode, trace)

지표(D1): 문자 n-gram 일치도 / 공통 인용 URL / 서로 모순되는 숫자 / 지연 순위.
출력(D2): 마크다운 표 + 추천 merge 순서. 네트워크·외부 의존 0, 결정적.

Usage:
  python -B scripts/multi_agent_compare_eval.py a.json b.json [c.json]
      각 파일은 AgentResult 객체 1개 또는 객체 리스트.
  python -B scripts/multi_agent_compare_eval.py --input results.json
  python -B scripts/multi_agent_compare_eval.py --out report.md a.json b.json
  python -B scripts/multi_agent_compare_eval.py --json a.json b.json
"""
import argparse
import json
import math
import re
import sys
from urllib.parse import urlsplit, urlunsplit

NGRAM = 3
# mergeScore 가중치: 합의 유사도 0.5, 인용 커버리지 0.25, 속도 0.25.
W_SIM, W_CITE, W_SPEED = 0.50, 0.25, 0.25

_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_WORD_BEFORE_RE = re.compile(r"([가-힣A-Za-z]{1,16})\s*$")
_UNIT_AFTER_RE = re.compile(r"^\s*([가-힣A-Za-z%]{1,8})")


def normalize_result(obj):
    """AgentResult JSON dict -> 결측 방어 정규화 dict. 알 수 없는 키는 버린다."""
    if not isinstance(obj, dict):
        return normalize_result({"text": str(obj)})
    cites = []
    for c in obj.get("citations") or []:
        if isinstance(c, dict):
            cites.append(
                {
                    "title": str(c.get("title") or ""),
                    "url": normalize_url(c.get("url") or ""),
                    "source": str(c.get("source") or ""),
                }
            )
        elif c:
            cites.append({"title": "", "url": normalize_url(str(c)), "source": ""})
    lat = obj.get("latencyMs")
    try:
        lat = int(lat) if lat is not None else None
    except (TypeError, ValueError):
        lat = None
    return {
        "agentId": str(obj.get("agentId") or obj.get("agent_id") or "unknown"),
        "status": str(obj.get("status") or "FAILED").upper(),
        "text": str(obj.get("text") or ""),
        "citations": cites,
        "provider": obj.get("provider"),
        "model": obj.get("model"),
        "latencyMs": lat,
        "reasonCode": obj.get("reasonCode"),
        "trace": obj.get("trace") if isinstance(obj.get("trace"), dict) else {},
    }


def is_ok(res):
    """ProductAgent.AgentResult#ok() == status OK or PARTIAL."""
    return res["status"] in ("OK", "PARTIAL")


def normalize_url(url):
    """비교용 URL 정규화: scheme/host 소문자, 끝 '/' 제거, 공백 제거."""
    u = str(url).strip()
    if not u:
        return ""
    try:
        p = urlsplit(u)
        if p.scheme and p.netloc:
            return urlunsplit(
                (
                    p.scheme.lower(),
                    p.netloc.lower(),
                    p.path.rstrip("/"),
                    p.query,
                    "",
                )
            )
    except ValueError:
        pass
    return u.rstrip("/")


def _ngram_text(text):
    """n-gram 비교용 정규화: 소문자 + 모든 공백 제거(공백 trigram 충돌 방지)."""
    return re.sub(r"\s+", "", str(text).lower())


def char_ngrams(text, n=NGRAM):
    t = _ngram_text(text)
    if len(t) < n:
        return {t} if t else set()
    return {t[i : i + n] for i in range(len(t) - n + 1)}


def jaccard(a, b):
    """두 집합의 Jaccard. 둘 다 비어 있으면 1.0(내용 없음 = 동일)."""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def text_similarity(ta, tb):
    return jaccard(char_ngrams(ta), char_ngrams(tb))


def pairwise_similarity(ok_results):
    """ok 결과들의 쌍별 유사도 {idA:{idB:sim}} (대칭, 자기 자신=1.0)."""
    ids = [r["agentId"] for r in ok_results]
    grams = {r["agentId"]: char_ngrams(r["text"]) for r in ok_results}
    mat = {i: {} for i in ids}
    for i in ids:
        for j in ids:
            mat[i][j] = 1.0 if i == j else jaccard(grams[i], grams[j])
    return mat


def consensus_scores(ok_results, mat):
    """각 에이전트의 '나머지와의 평균 유사도'. 단독 ok면 1.0."""
    ids = [r["agentId"] for r in ok_results]
    scores = {}
    for i in ids:
        others = [mat[i][j] for j in ids if j != i]
        scores[i] = sum(others) / len(others) if others else 1.0
    return scores


def extract_number_claims(text):
    """문장에서 (key, value) 숫자 주장 추출.

    key = 숫자 앞의 마지막 단어(label) + '|' + 숫자 뒤 단위(unit).
    같은 문맥(label+unit)에 다른 값이 오면 모순 후보가 된다.
    """
    claims = []
    for m in _NUM_RE.finditer(text):
        vb = _WORD_BEFORE_RE.search(text[: m.start()])
        label = vb.group(1) if vb else ""
        ua = _UNIT_AFTER_RE.match(text[m.end() :])
        unit = ua.group(1) if ua else ""
        if unit and unit[0].isdigit():
            unit = ""
        if not label and not unit:
            key = "__num__"
        else:
            key = f"{label}|{unit}"
        raw = m.group(0)
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        claims.append({"key": key, "value": value, "raw": raw, "label": label, "unit": unit})
    return claims


def find_number_conflicts(ok_results):
    """같은 key인데 값이 다른 (key, {agentId: raw}) 목록. 값이 같으면 합의 -> 제외."""
    by_key = {}
    for r in ok_results:
        for c in extract_number_claims(r["text"]):
            slot = by_key.setdefault(c["key"], {})
            # 같은 에이전트가 같은 key를 여러 번 말하면 첫 값만 비교에 쓴다.
            slot.setdefault(r["agentId"], {"value": c["value"], "raw": c["raw"]})
    conflicts = []
    for key, slot in by_key.items():
        if len(slot) < 2:
            continue
        vals = {v["value"] for v in slot.values()}
        if len(vals) > 1:
            conflicts.append(
                {
                    "key": key,
                    "values": {a: v["raw"] for a, v in slot.items()},
                    "agents": sorted(slot.keys()),
                }
            )
    return conflicts


def citation_stats(ok_results):
    """per-agent URL 집합, >=2 에이전트 공통 URL, 전체 합집합."""
    per_agent = {}
    for r in ok_results:
        per_agent[r["agentId"]] = {c["url"] for c in r["citations"] if c["url"]}
    union = set().union(*per_agent.values()) if per_agent else set()
    common = set()
    for u in union:
        holders = [a for a, urls in per_agent.items() if u in urls]
        if len(holders) >= 2:
            common.add(u)
    shared_count = {
        a: len(urls & set().union(*[v for k, v in per_agent.items() if k != a]))
        if len(per_agent) > 1
        else 0
        for a, urls in per_agent.items()
    }
    coverage = {a: (len(urls & union) / len(union) if union else 0.0) for a, urls in per_agent.items()}
    return {
        "per_agent": per_agent,
        "union": union,
        "common": common,
        "shared_count": shared_count,
        "coverage": coverage,
        "holders": {u: sorted(a for a, urls in per_agent.items() if u in urls) for u in common},
    }


def latency_ranking(results):
    """latencyMs 오름차순 순위. latency 없는 결과는 마지막. 반환 {agentId: rank}."""
    with_lat = [(r["agentId"], r["latencyMs"]) for r in results if r["latencyMs"] is not None]
    with_lat.sort(key=lambda x: (x[1], x[0]))
    ranks = {}
    for idx, (aid, _) in enumerate(with_lat, start=1):
        ranks[aid] = idx
    return ranks


def merge_order(results):
    """추천 merge 순서: ok 결과만, mergeScore 내림차순.

    mergeScore = 0.5*합의유사도 + 0.25*인용커버리지 + 0.25*속도(1=최속).
    비-ok(FAILED/SKIPPED)는 excluded로 분리한다.
    """
    ok = [r for r in results if is_ok(r)]
    excluded = [r for r in results if not is_ok(r)]
    if not ok:
        return {"order": [], "scores": {}, "excluded": [r["agentId"] for r in excluded]}
    mat = pairwise_similarity(ok)
    cons = consensus_scores(ok, mat)
    cs = citation_stats(ok)
    lats = [r["latencyMs"] for r in ok if r["latencyMs"] is not None]
    lmin, lmax = (min(lats), max(lats)) if lats else (0, 0)
    scores = {}
    for r in ok:
        lat = r["latencyMs"]
        if lat is None or lmax == lmin:
            speed = 1.0
        else:
            speed = 1.0 - (lat - lmin) / (lmax - lmin)
        scores[r["agentId"]] = (
            W_SIM * cons.get(r["agentId"], 0.0)
            + W_CITE * cs["coverage"].get(r["agentId"], 0.0)
            + W_SPEED * speed
        )
    order = sorted(ok, key=lambda r: (-scores[r["agentId"]], r["agentId"]))
    return {
        "order": [r["agentId"] for r in order],
        "scores": {a: round(s, 4) for a, s in scores.items()},
        "consensus": {a: round(v, 4) for a, v in cons.items()},
        "excluded": [r["agentId"] for r in excluded],
    }


def compare(results):
    """AgentResult dict 리스트 -> 전체 비교 보고 dict."""
    norm = [normalize_result(r) for r in results]
    ok = [r for r in norm if is_ok(r)]
    mo = merge_order(norm)
    return {
        "count": len(norm),
        "okCount": len(ok),
        "results": norm,
        "pairwise": pairwise_similarity(ok),
        "consensus": mo.get("consensus", {}),
        "citations": citation_stats(ok),
        "conflicts": find_number_conflicts(ok),
        "latencyRank": latency_ranking(norm),
        "merge": mo,
    }


def render_markdown(report):
    lines = []
    lines.append("# multi-agent compare eval")
    lines.append(f"- inputs: {report['count']} (ok {report['okCount']}, excluded {report['count'] - report['okCount']})")
    lines.append("")
    lines.append("| agent | status | latencyMs | latRank | chars | cites | sharedCites | consensus | mergeScore | merge# |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    merge_rank = {aid: i + 1 for i, aid in enumerate(report["merge"]["order"])}
    for r in report["results"]:
        aid = r["agentId"]
        lines.append(
            "| {a} | {s} | {lat} | {lr} | {ch} | {ci} | {sh} | {cs} | {sc} | {mr} |".format(
                a=aid,
                s=r["status"],
                lat=r["latencyMs"] if r["latencyMs"] is not None else "-",
                lr=report["latencyRank"].get(aid, "-"),
                ch=len(r["text"]),
                ci=len(r["citations"]),
                sh=report["citations"]["shared_count"].get(aid, "-"),
                cs=report["consensus"].get(aid, "-"),
                sc=report["merge"]["scores"].get(aid, "-"),
                mr=merge_rank.get(aid, "-"),
            )
        )
    lines.append("")
    ok_ids = [r["agentId"] for r in report["results"] if r["agentId"] in report["pairwise"]]
    if len(ok_ids) >= 2:
        lines.append("## pairwise similarity (char %d-gram Jaccard)" % NGRAM)
        lines.append("| | " + " | ".join(ok_ids) + " |")
        lines.append("|" + "---|" * (len(ok_ids) + 1))
        for a in ok_ids:
            row = [f"{report['pairwise'][a][b]:.3f}" for b in ok_ids]
            lines.append("| " + a + " | " + " | ".join(row) + " |")
        lines.append("")
    if report["citations"]["common"]:
        lines.append("## common citation URLs (>=2 agents)")
        for u in sorted(report["citations"]["common"]):
            lines.append(f"- {u} (agents: {', '.join(report['citations']['holders'][u])})")
        lines.append("")
    if report["conflicts"]:
        lines.append("## contradictory numbers")
        for c in report["conflicts"]:
            vals = ", ".join(f"{a}={v}" for a, v in sorted(c["values"].items()))
            lines.append(f"- `{c['key']}` -> {vals}")
        lines.append("")
    lines.append("## recommended merge order")
    if report["merge"]["order"]:
        for i, aid in enumerate(report["merge"]["order"], start=1):
            sc = report["merge"]["scores"].get(aid, 0.0)
            lines.append(f"{i}. {aid} (score {sc})")
    else:
        lines.append("(no OK/PARTIAL results)")
    if report["merge"]["excluded"]:
        ex = []
        for r in report["results"]:
            if r["agentId"] in report["merge"]["excluded"]:
                rc = r["reasonCode"] or ""
                ex.append(f"{r['agentId']}({r['status']}{'/' + rc if rc else ''})")
        lines.append("")
        lines.append("excluded: " + ", ".join(ex))
    return "\n".join(lines) + "\n"


def load_results(paths):
    """파일들에서 AgentResult 로드. 각 파일 = 객체 1개 또는 리스트."""
    out = []
    for p in paths:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            out.extend(data)
        else:
            out.append(data)
    return out


def _force_utf8_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare 2-3 AgentResult JSON outputs (offline, deterministic).")
    ap.add_argument("files", nargs="*", help="JSON files: each one AgentResult object or a list of them")
    ap.add_argument("--input", dest="input_file", help="single JSON file containing a list of AgentResult")
    ap.add_argument("--json", action="store_true", help="print machine-readable JSON instead of markdown")
    ap.add_argument("--out", help="write markdown report to this file (also prints summary)")
    args = ap.parse_args(argv)

    paths = list(args.files)
    if args.input_file:
        paths.append(args.input_file)
    if not paths:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else []
        results = data if isinstance(data, list) else [data]
    else:
        results = load_results(paths)

    report = compare(results)
    _force_utf8_stdout()
    if args.json:
        slim = {
            "count": report["count"],
            "okCount": report["okCount"],
            "mergeOrder": report["merge"]["order"],
            "mergeScores": report["merge"]["scores"],
            "excluded": report["merge"]["excluded"],
            "conflicts": report["conflicts"],
            "commonCitations": sorted(report["citations"]["common"]),
            "consensus": report["consensus"],
            "latencyRank": report["latencyRank"],
        }
        text = json.dumps(slim, ensure_ascii=False, indent=2) + "\n"
    else:
        text = render_markdown(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(render_markdown(report))
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
