#!/usr/bin/env python3
"""Dense retrieval evaluation against the LIVE Pinecone index used by /chat.

Uses the same embedding model (text-embedding-3-small, 1536 dims) and the same global-pool
filter (sid == active global SID) as LangChainRAGService's KB search, so a "before" and "after"
run measure whether approved knowledge documents are actually recalled.

Metrics per eval set: Recall@1/3/5/10, MRR@10, nDCG@10 (binary relevance, first hit per doc),
duplicate ratio in top-10, KB-doc share of top-10, Pinecone query latency P50/P95.
Regression set: top-10 ID overlap (Jaccard) of non-KB results between two runs.

Secrets: reads OPENAI_API_KEY / PINECONE_API_KEY from the process environment only; never
prints them. Network: OpenAI embeddings (one call per query batch) + Pinecone query/describe.
401/403/429 -> stop immediately, no retry.

Usage:
  python -B scripts/rag_kb/kb_dense_eval.py --label baseline
  python -B scripts/rag_kb/kb_dense_eval.py --label after --compare baseline
"""
from __future__ import annotations

import argparse
import hashlib
import re
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "var" / "rag-kb" / "eval"
HELDOUT = [ROOT / "data" / "rag-kb" / "eval" / "heldout-v1.jsonl",
           ROOT / "data" / "rag-kb" / "eval" / "heldout-exp-v1.jsonl"]
REGRESSION = [ROOT / "data" / "eval" / "search-bench" / "queries_ko.jsonl",
              ROOT / "data" / "agent-handoff" / "codex-autonomy" / "embed-doc-api4-5f599b1d" / "golden.jsonl"]
SID_STATE = ROOT / "data" / "vector-sid-state.json"
NAMESPACE = os.environ.get("PINECONE_NAMESPACE") or "rag-openai-3-small-v1"
MODEL = "text-embedding-3-small"
DIM = 1536
TOP_K = 10


class StopNoRetry(RuntimeError):
    pass


def http_json(url: str, body: dict | None, headers: dict, timeout: int = 30) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            raise StopNoRetry(f"http_{e.code}") from None
        raise RuntimeError(f"http_{e.code}") from None


def pinecone_headers() -> dict:
    key = os.environ.get("PINECONE_API_KEY", "")
    if not key:
        raise StopNoRetry("missing_PINECONE_API_KEY")
    return {"Api-Key": key, "X-Pinecone-API-Version": "2025-04"}


def discover_target() -> dict:
    cache = OUT / "pinecone-target.json"
    if cache.exists():
        pinned = json.loads(cache.read_text(encoding="utf-8"))
        if (pinned.get("namespace") != NAMESPACE
                or not re.fullmatch(r"https://[a-z0-9.-]+\.pinecone\.io", pinned.get("host", ""))):
            raise StopNoRetry("target_mismatch")
        return pinned
    listing = http_json("https://api.pinecone.io/indexes", None, pinecone_headers())
    best = None
    for idx in listing.get("indexes", []):
        if idx.get("dimension") != DIM or idx.get("metric") != "cosine":
            continue
        host = "https://" + idx["host"]
        stats = http_json(host + "/describe_index_stats", {}, pinecone_headers())
        ns = (stats.get("namespaces") or {}).get(NAMESPACE)
        if ns:
            cand = {"index": idx["name"], "host": host, "namespace": NAMESPACE,
                    "namespaceVectorCount": ns.get("vectorCount", ns.get("record_count", 0))}
            if best is None or cand["namespaceVectorCount"] > best["namespaceVectorCount"]:
                best = cand
    if best is None:
        raise RuntimeError("no_matching_index")
    OUT.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(best, indent=1), encoding="utf-8")
    return best


def active_sid() -> str:
    try:
        st = json.loads(SID_STATE.read_text(encoding="utf-8"))
        return (st.get("mappings") or {}).get("__PRIVATE__") or "__PRIVATE__"
    except Exception:  # noqa: BLE001
        return "__PRIVATE__"


def embed(texts: list[str]) -> list[list[float]]:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise StopNoRetry("missing_OPENAI_API_KEY")
    out: list[list[float]] = []
    for i in range(0, len(texts), 64):
        resp = http_json("https://api.openai.com/v1/embeddings",
                         {"model": MODEL, "input": texts[i:i + 64], "dimensions": DIM},
                         {"Authorization": f"Bearer {key}"}, timeout=60)
        out.extend(d["embedding"] for d in sorted(resp["data"], key=lambda d: d["index"]))
    return out


EMB_FP: str = ""


def query(target: dict, vec: list[float], sid: str) -> tuple[list[dict], float]:
    t0 = time.perf_counter()
    flt: dict = {"sid": {"$eq": sid}}
    if EMB_FP:  # mirrors PineconeVectorStoreAdapter's accepted-fingerprint filter
        flt = {"$and": [flt, {"emb_fp": {"$eq": EMB_FP}}]}
    resp = http_json(target["host"] + "/query",
                     {"namespace": target["namespace"], "vector": vec, "topK": TOP_K,
                      "includeMetadata": True, "filter": flt},
                     pinecone_headers())
    ms = (time.perf_counter() - t0) * 1000
    rows = [{"id": m.get("id"), "score": m.get("score"),
             "docId": (m.get("metadata") or {}).get("doc_id", ""),
             "docType": (m.get("metadata") or {}).get("doc_type", ""),
             "sourceTag": (m.get("metadata") or {}).get("source_tag", ""),
             "embFp": (m.get("metadata") or {}).get("emb_fp", ""),
             "textHash": _text_key(m)} for m in resp.get("matches", [])]
    return rows, ms


def _text_key(m: dict) -> str:
    md = m.get("metadata") or {}
    text = (md.get("text_segment") or md.get("text") or "").strip()
    return hashlib.sha256(text.encode()).hexdigest() if text else "id:" + str(m.get("id"))


def score(rows: list[dict], gold: set[str]) -> dict:
    seen: list[str] = []
    for r in rows:
        if r["docId"] and r["docId"] not in seen:
            seen.append(r["docId"])
    rank = next((i + 1 for i, r in enumerate(rows) if r["docId"] in gold), None)
    dcg = 0.0
    credited: set[str] = set()
    for i, r in enumerate(rows):
        if r["docId"] in gold and r["docId"] not in credited:
            credited.add(r["docId"])
            dcg += 1.0 / math.log2(i + 2)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(min(len(gold), TOP_K)))
    return {"rank": rank, "rr": (1.0 / rank) if rank else 0.0, "ndcg": dcg / idcg if idcg else 0.0}


def load_jsonl(p: Path, limit: int | None = None) -> list[dict]:
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1)


def corpus() -> tuple[list, list]:
    heldout = [r for p in HELDOUT for r in load_jsonl(p)]
    regression: list[dict] = []
    for p in REGRESSION:
        regression += [{"qid": r.get("id") or r.get("qid"), "query": r["query"]} for r in load_jsonl(p, 30)]
    for items, expected in [(heldout, 38), (regression, 60)]:
        if len(items) != expected or len({r["qid"] for r in items if r["qid"]}) != expected:
            raise ValueError("frozen_corpus_incomplete")
    if any(len(r["gold_doc_ids"]) != 1 for r in heldout):
        raise ValueError("single_gold_required")
    return heldout, regression


def run(label: str) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", label) or (OUT / f"{label}.json").exists():
        raise StopNoRetry("label_invalid_or_exists")
    heldout, regression = corpus()
    target = discover_target()
    sid = active_sid()
    queries = [r["query"] for r in heldout] + [r["query"] for r in regression]
    vectors = embed(queries)
    if len(vectors) != len(queries) or any(len(v) != DIM for v in vectors):
        raise StopNoRetry("embedding_batch_mismatch")
    lat: list[float] = []
    per_query = []
    for i, r in enumerate(heldout):
        rows, ms = query(target, vectors[i], sid)
        lat.append(ms)
        s = score(rows, set(r["gold_doc_ids"]))
        dup = len(rows) - len({x["textHash"] for x in rows})
        kb = sum(1 for x in rows if x["sourceTag"] == "KB_DOC")
        per_query.append({"qid": r["qid"], "lang": r.get("language"), "gold": r["gold_doc_ids"],
                          **s, "dup": dup, "kbInTop10": kb, "top3": [x["docId"] or x["id"] for x in rows[:3]]})
    reg = []
    fp_counts: dict[str, int] = {}
    for j, r in enumerate(regression):
        rows, ms = query(target, vectors[len(heldout) + j], sid)
        lat.append(ms)
        for x in rows:
            fp_counts[x["embFp"] or "none"] = fp_counts.get(x["embFp"] or "none", 0) + 1
        reg.append({"qid": r["qid"], "ids": [x["id"] for x in rows],
                    "kbInTop10": sum(1 for x in rows if x["sourceTag"] == "KB_DOC"),
                    "dup": len(rows) - len({x["textHash"] for x in rows})})
    n = len(per_query) or 1

    def recall(k: int) -> float:
        return round(sum(1 for q in per_query if q["rank"] and q["rank"] <= k) / n, 4)

    summary = {
        "label": label, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "index": target["index"],
        "namespace": target["namespace"], "activeSidIsDefault": sid == "__PRIVATE__",
        "conditions": hashlib.sha256(json.dumps([MODEL, DIM, TOP_K, EMB_FP, sid, heldout, regression],
                                                sort_keys=True).encode()).hexdigest(),
        "heldoutQueries": len(per_query), "regressionQueries": len(reg),
        "recall@1": recall(1), "recall@3": recall(3), "recall@5": recall(5), "recall@10": recall(10),
        "mrr@10": round(sum(q["rr"] for q in per_query) / n, 4),
        "ndcg@10": round(sum(q["ndcg"] for q in per_query) / n, 4),
        "dupRatioTop10": round(sum(q["dup"] for q in per_query + reg) / (TOP_K * (len(per_query) + len(reg)) or 1), 4),
        "regressionKbShareTop10": round(sum(q["kbInTop10"] for q in reg) / (TOP_K * (len(reg) or 1)), 4),
        "latencyMsP50": pct(lat, 0.5), "latencyMsP95": pct(lat, 0.95),
        "embeddingCalls": math.ceil(len(queries) / 64), "pineconeQueries": len(queries),
        "embFpFilter": EMB_FP[:12], "regressionEmbFpCounts": {k[:12]: v for k, v in fp_counts.items()},
    }
    result = {"summary": summary, "heldout": per_query, "regression": reg}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{label}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def validate_pair(cur: dict, base: dict) -> None:
    for key in ("index", "namespace", "activeSidIsDefault", "embFpFilter", "conditions"):
        if cur["summary"].get(key) != base["summary"].get(key):
            raise ValueError("condition_mismatch:" + key)
    for group, size in (("heldout", 38), ("regression", 60)):
        def keys(arm):
            return [(r["qid"], r.get("gold")) for r in arm[group]]
        if (keys(cur) != keys(base) or len(cur[group]) != size
                or len({r["qid"] for r in cur[group]}) != size):
            raise ValueError("unpaired_" + group)


def compare(cur: dict, base_label: str) -> dict:
    base = json.loads((OUT / f"{base_label}.json").read_text(encoding="utf-8"))
    validate_pair(cur, base)
    bmap = {r["qid"]: r for r in base["regression"]}
    jacc = []
    for r in cur["regression"]:
        b = bmap.get(r["qid"])
        a_ids = {i for i in r["ids"] if not str(i).startswith("kbdoc:")}
        b_ids = {i for i in b["ids"] if not str(i).startswith("kbdoc:")}
        if a_ids or b_ids:
            jacc.append(len(a_ids & b_ids) / len(a_ids | b_ids))
    keys = ["recall@1", "recall@3", "recall@5", "recall@10", "mrr@10", "ndcg@10", "dupRatioTop10",
            "regressionKbShareTop10", "latencyMsP50", "latencyMsP95"]
    return {"base": base_label, "delta": {k: round(cur["summary"][k] - base["summary"][k], 4) for k in keys},
            "informativePairs": len(jacc),
            "conditionHashPresent": bool(cur["summary"].get("conditions")),
            "nonKbMissingPairs": sum(x == 0 for x in jacc),
            "regressionReturned": sum(len(r["ids"]) for r in cur["regression"]),
            "regressionKbRows": sum(r["kbInTop10"] for r in cur["regression"]),
            "originalFirstStillFirst": sum(bool(r["ids"] and bmap[r["qid"]]["ids"])
                    and r["ids"][0] == bmap[r["qid"]]["ids"][0] for r in cur["regression"]),
            "retrievalGate": "PASS" if (cur["summary"].get("conditions") and len(jacc) == 60
                    and statistics.mean(jacc) >= 0.8
                    and cur["summary"]["recall@5"] >= 0.6
                    and cur["summary"]["recall@5"] > base["summary"]["recall@5"]
                    and cur["summary"]["mrr@10"] > base["summary"]["mrr@10"]) else "HOLD",
            "regressionNonKbJaccardMean": round(statistics.mean(jacc), 4) if jacc else None,
            "regressionNonKbJaccardMin": round(min(jacc), 4) if jacc else None}


# Offline counterfactual only. Use subject names from the reviewed public catalog.
# The decision gets query text only. Neither relevance labels nor the query group are inputs.
PUBLIC_SUBJECT = re.compile(
    r"(?<![a-z0-9])(?:pinecone|text-embedding-3(?:-small|-large)?|langchain4j|spring boot|"
    r"conditionalonproperty|rrf|reciprocal rank fusion|chunking|cross.encoder|bi.encoder|"
    r"ndcg|mrr|self.ask|hyde|query2doc)(?![a-z0-9])|청킹|교차 인코더|역순위 융합", re.I)


def topic_replay(cur: dict, baseline: str) -> dict:
    base = json.loads((OUT / f"{baseline}.json").read_text(encoding="utf8"))
    validate_pair(cur, base)
    heldout, regression = corpus()
    projected = {"summary": dict(cur["summary"])}
    counts = {}
    for group, queries in (("heldout", heldout), ("regression", regression)):
        rows, enabled = [], 0
        for i, q in enumerate(queries):
            if q["qid"] != cur[group][i]["qid"]:
                raise ValueError("query_sequence_changed")
            use_kb = bool(PUBLIC_SUBJECT.search(q["query"]))
            enabled += int(use_kb)
            rows.append((cur if use_kb else base)[group][i])
        projected[group] = rows
        counts[group] = enabled
    h = projected["heldout"]
    metrics = {f"recall@{k}": round(sum(bool(r["rank"] and r["rank"] <= k) for r in h) / len(h), 4)
               for k in (1, 3, 5, 10)}
    metrics.update({name: round(statistics.mean(r[key] for r in h), 4)
                    for name, key in [("mrr@10", "rr"), ("ndcg@10", "ndcg")]})
    projected["summary"].update(metrics)
    matched = compare(projected, baseline)
    return {"mode": "offline_topic_replay", "routed": counts, "metrics": metrics,
            "nonKbJaccard": matched["regressionNonKbJaccardMean"],
            "informativePairs": matched["informativePairs"], "liveAcceptance": False}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--label", required=True)
    ap.add_argument("--compare")
    ap.add_argument("--replay", action="store_true", help="read saved measurements only; never call a provider")
    ap.add_argument("--topic-replay", action="store_true", help="estimate conditional routing on paired saved results")
    ap.add_argument("--emb-fp", default="", help="restrict to one embedding fingerprint (production filter)")
    a = ap.parse_args(argv)
    global EMB_FP
    EMB_FP = a.emb_fp
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]+", s) for s in (a.label, a.compare or "none")):
        ap.error("invalid label")
    try:
        if a.topic_replay:
            if not a.compare:
                ap.error("--topic-replay requires --compare")
            saved = json.loads((OUT / f"{a.label}.json").read_text(encoding="utf8"))
            print(json.dumps(topic_replay(saved, a.compare), indent=2))
            return 0
        res = json.loads((OUT / f"{a.label}.json").read_text(encoding="utf8")) if a.replay else run(a.label)
    except StopNoRetry as e:
        print(json.dumps({"ok": False, "stop": str(e), "retry": "none"}))
        return 2
    out = {"ok": True, "summary": res["summary"]}
    if a.compare:
        out["compare"] = compare(res, a.compare)
        if not a.replay:
            (OUT / f"{a.label}-vs-{a.compare}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
