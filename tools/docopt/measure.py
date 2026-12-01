#!/usr/bin/env python3
"""measure.py - docopt P7 before/after regression measurement (offline, stdlib).

Models two agent behaviours on the same golden question set:
  before: naive `rg`-style keyword hit count, ties by mtime (no index, no
          stale exclusion) over the full doc corpus.
  after : P1 score + P5 DOC-PRIORITY-INDEX membership boost + P3 stale/loser
          exclusion (RETRIEVAL-GUIDE behaviour).

Metrics: hit@1, hit@3, stale-top1 ratio, first-read estimated tokens
(BASELINE bundle vs RETRIEVAL-GUIDE+role pack), external calls (P4 replay
citation, not re-run), and wall time.

Run: python -B tools\docopt\measure.py --root . [--out <metrics.json>]
     [--pack-dir <dir>]  (default: docs/agent-context-packs)
"""
import argparse
import io
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", ".."))

from tools.docopt import doc_inventory as di  # noqa: E402  BASELINE_BUNDLE
from tools.docopt import context_pack as cp  # noqa: E402  parse_conflicts/loser_paths

LEDGER = os.path.join("data", "agent-handoff", "devin-docopt-6c7db31a")
PACK_DIR = os.path.join("docs", "agent-context-packs")

# 튜닝은 여기만 (HOLD 절차: after < before 이면 WEIGHTS 1회 조정 후 수치 그대로 보고)
WEIGHTS = {
    "index_bonus": 60,   # DOC-PRIORITY-INDEX/packs.json 등재 파일 가산점
    "cat_bonus": 100,    # 질문 카테고리(8종) 소속 파일 가산점 — 가이드의 표 1개 선택 모사
    "hit_w": 1,          # guided 랭크의 키워드 적중 가중치 (tie-break 용)
}

# P4 replay (search_inventory 200q) 인용 — 재실행 아님:
P4_EXTERNAL = {"before": 200, "after": 55,
               "evidence": "data/agent-handoff/devin-docopt-6c7db31a/P4 (replay -72.5%)"}


def est_tokens(nbytes):
    """P1 규칙 그대로: bytes // 3."""
    return nbytes // 3


def expected_path(expected):
    """'path:line' -> 'path'."""
    return expected.rsplit(":", 1)[0]


def hit_at(ranked_paths, expected, k):
    ep = expected_path(expected)
    return ep in [p for p in ranked_paths[:k]]


def stale_top1(ranked_paths, excluded):
    return bool(ranked_paths) and ranked_paths[0] in excluded


def _line_hits(text, keywords):
    """rg 유사: 어떤 키워드든 매칭된 줄 수(union)."""
    lows = [k.lower() for k in keywords]
    n = 0
    for ln in text.splitlines():
        l = ln.lower()
        if any(k in l for k in lows):
            n += 1
    return n


def naive_rank(corpus, meta, keywords):
    """before: 키워드 적중 줄 수 내림차순, 동점 mtime 최신 우선."""
    rows = []
    for path, text in corpus.items():
        h = _line_hits(text, keywords)
        if h:
            rows.append((path, h))
    mt = {p: meta.get(p, {}).get("mtime", 0.0) for p in corpus}
    rows.sort(key=lambda r: (-r[1], -mt[r[0]], r[0]))
    return rows


def cat_map(paths):
    """path -> category id — context_pack.CATEGORIES 첫 매칭 승리와 동일 규칙."""
    out = {}
    for p in paths:
        for cid, _t, pats, _kw in cp.CATEGORIES:
            if any(re.search(pt, p) for pt in pats):
                out[p] = cid
                break
    return out


def guided_rank(corpus, meta, keywords, excluded, index_paths,
                cat=None, cat_of=None):
    """after: stale/loser/backup/archive 제외 -> 카테고리 소속 + P1 score + index 가산.

    키워드는 관련성 게이트(≥1)로만 쓴다 — 대형 T4 기록물의 적중 수 역전 방지.
    cat 은 질문의 카테고리 id (RETRIEVAL-GUIDE '표 1개만' 모사)."""
    cat_of = cat_of or {}
    rows = []
    for path, text in corpus.items():
        if path in excluded:
            continue
        if set(meta.get(path, {}).get("flags", [])) & {"backup", "archive"}:
            continue
        h = _line_hits(text, keywords)
        if not h:
            continue
        s = meta.get(path, {}).get("score", 0)
        if path in index_paths:
            s += WEIGHTS["index_bonus"]
        if cat and cat_of.get(path) == cat:
            s += WEIGHTS["cat_bonus"]
        rows.append((path, s))
    mt = {p: meta.get(p, {}).get("mtime", 0.0) for p in corpus}
    rows.sort(key=lambda r: (-r[1], -mt[r[0]], r[0]))
    return rows


def first_read_tokens(meta, baseline_paths, pack_dir=PACK_DIR):
    """(before, after) 첫 읽기 추정 토큰: 기본 묶음 합 vs guide+devin pack."""
    before = sum(meta.get(p, {}).get("est_tokens", 0) for p in baseline_paths)
    after = sum(meta.get(p, {}).get("est_tokens", 0) for p in
                (os.path.join(pack_dir, "RETRIEVAL-GUIDE.md").replace("\\", "/"),
                 os.path.join(pack_dir, "PACK-devin.md").replace("\\", "/")))
    return before, after


def _load_json(path, default):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return default


def build_index_paths(root, pack_dir=PACK_DIR):
    """P5 산출물에서 인덱스 등재 경로 집합: packs.json sources + INDEX 표 path."""
    out = set()
    packs = _load_json(os.path.join(root, pack_dir, "packs.json"), {})
    out |= set(packs.get("sources", {}).keys())
    idx = os.path.join(root, pack_dir, "DOC-PRIORITY-INDEX.md")
    try:
        with io.open(idx, encoding="utf-8") as f:
            for ln in f:
                for cell in re.findall(r"\|\s*([^\s|]+\.(?:md|yaml|yml|txt))\s*\|", ln):
                    if cell not in ("path", "---") and "/" in cell or cell == "AGENTS.md":
                        out.add(cell)
    except OSError:
        pass
    return out


def build_corpus(root, files, pack_dir=PACK_DIR):
    # docs/agent-context-packs 제외: before 시점엔 미존재, after 에선 지도 자체(정답 후보 아님)
    corpus, meta = {}, {}
    for it in files:
        rp = it["path"]
        if rp.startswith(pack_dir.replace("\\", "/") + "/"):
            continue
        ap = os.path.join(root, rp.replace("/", os.sep))
        try:
            with io.open(ap, encoding="utf-8", errors="replace") as f:
                corpus[rp] = f.read()
        except OSError:
            continue
        try:
            mtime = os.path.getmtime(ap)
        except OSError:
            mtime = 0.0
        meta[rp] = {"score": it.get("score", 0), "mtime": mtime,
                    "flags": it.get("flags", []), "est_tokens": it.get("est_tokens", 0)}
    return corpus, meta


def run(root, inv_path, conflicts_path, stale_path, gold_path,
        pack_dir=PACK_DIR):
    t0 = time.time()
    inv = _load_json(inv_path, {})
    files = inv.get("files", [])
    corpus, meta = build_corpus(root, files, pack_dir)

    conf_txt = ""
    try:
        with io.open(conflicts_path, encoding="utf-8") as f:
            conf_txt = f.read()
    except OSError:
        pass
    conflicts = cp.parse_conflicts(conf_txt)
    stale_rows = _load_json(stale_path, [])
    excluded = cp.loser_paths(conflicts, stale_rows)
    index_paths = build_index_paths(root, pack_dir)

    gold = _load_json(gold_path, {})
    questions = gold.get("questions", [])

    # 첫 읽기 토큰: P1 BASELINE_BUNDLE vs guide+pack (팩은 인벤토리 이후 생성 → 실측 바이트)
    before_tok, _ = first_read_tokens(meta, di.BASELINE_BUNDLE, pack_dir)
    pack_bytes = 0
    for rel in ("RETRIEVAL-GUIDE.md", "PACK-devin.md"):
        try:
            pack_bytes += os.path.getsize(os.path.join(root, pack_dir, rel))
        except OSError:
            pass
    after_tok = est_tokens(pack_bytes)

    cat_of = cat_map(corpus.keys())
    rows, agg = [], {"b1": 0, "b3": 0, "a1": 0, "a3": 0, "bs": 0, "as": 0}
    for q in questions:
        nb = [p for p, _ in naive_rank(corpus, meta, q["keywords"])]
        ga = [p for p, _ in guided_rank(corpus, meta, q["keywords"],
                                        excluded, index_paths,
                                        cat=q.get("cat"), cat_of=cat_of)]
        row = {"id": q["id"], "expected": expected_path(q["expected"]),
               "b_top": nb[:3], "a_top": ga[:3],
               "b_hit1": hit_at(nb, q["expected"], 1),
               "b_hit3": hit_at(nb, q["expected"], 3),
               "a_hit1": hit_at(ga, q["expected"], 1),
               "a_hit3": hit_at(ga, q["expected"], 3),
               "b_stale": stale_top1(nb, excluded),
               "a_stale": stale_top1(ga, excluded)}
        rows.append(row)
        for k, key in (("b1", "b_hit1"), ("b3", "b_hit3"), ("a1", "a_hit1"),
                       ("a3", "a_hit3"), ("bs", "b_stale"), ("as", "a_stale")):
            agg[k] += int(bool(row[key]))

    n = max(1, len(rows))
    metrics = {
        "questions": len(rows),
        "corpus_files": len(corpus),
        "hit_at_1": {"before": round(agg["b1"] / n, 3), "after": round(agg["a1"] / n, 3)},
        "hit_at_3": {"before": round(agg["b3"] / n, 3), "after": round(agg["a3"] / n, 3)},
        "stale_top1": {"before": round(agg["bs"] / n, 3), "after": round(agg["as"] / n, 3)},
        "first_read_tokens": {"before": before_tok, "after": after_tok},
        "external_calls": dict(P4_EXTERNAL),
        "wall_seconds": round(time.time() - t0, 2),
        "per_question": rows,
    }
    return metrics


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--inv", default=os.path.join(LEDGER, "P1", "inventory.json"))
    ap.add_argument("--conflicts", default=os.path.join(LEDGER, "P3", "CONFLICTS.md"))
    ap.add_argument("--stale", default=os.path.join(LEDGER, "P3", "stale.json"))
    ap.add_argument("--gold", default=os.path.join("tools", "docopt",
                                                 "golden_questions.json"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--pack-dir", default=PACK_DIR,
                    help="context-pack dir to read (default: %(default)s)")
    a = ap.parse_args(argv)
    m = run(a.root, a.inv, a.conflicts, a.stale, a.gold, pack_dir=a.pack_dir)
    txt = json.dumps(m, ensure_ascii=False, indent=1)
    if a.out:
        with io.open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt + "\n")
    print(txt[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
