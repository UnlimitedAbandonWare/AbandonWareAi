#!/usr/bin/env python3
"""Shadow-index validation harness for DEMO1-EMBEDDING-API-FIRST (E1/E2 gate).

Embeds one fixed doc corpus (<=100) and one query set (<=20) twice ??once with
the local baseline embedder and once with a candidate API embedder ??into two
separate temporary indexes, then reports hit@k overlap and recall@k against
the local baseline ranking. Refuses to report PASS on a dimension or
fingerprint mismatch (exit 2), so "議곗슜???ㅻ떟" cannot pass silently.

Embedder SPEC (``--baseline`` / ``--candidate``):
  fake:dim=D[,seed=S]   deterministic hash embedder ??offline proof, no network
  jsonl:FILE            pre-computed vectors: {"id","text","vector","meta"}
                        (same row shape as scripts/embed_reindex.py manifests;
                        lookup by id, then by exact text)
  ollama:model=M[,base=URL]   live Ollama /api/embeddings (default
                        http://127.0.0.1:11434)
  openai:model=M[,base=URL]   OpenAI-compatible POST {base}/embeddings; key is
                        read from env NAMES only ??EMBED_API_LANE_KEY, else
                        OPENAI_API_KEY ??and is never printed.

fake/jsonl lanes never touch the network. ollama/openai lanes only run when
explicitly named. ``--dry-run`` prints the full plan (counts, lane specs,
thresholds, network lanes) and exits 0 without embedding anything.

Exit: 0 PASS | 1 FAIL (below thresholds) | 2 REFUSE | 3 usage/io error.
Fingerprint convention reuses scripts/embed_reindex.py emb_id/fingerprint:
``provider|model|dim`` (+ ``|normalization=<mode>`` when non-default).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

try:
    from scripts import embed_reindex as _reidx
except ImportError:  # direct script run: python -B scripts/embed_shadow_eval.py
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts import embed_reindex as _reidx

DOC_LIMIT_CAP = 100          # mirrors embed_reindex.LIMIT_CAP
QUERY_LIMIT_CAP = 20
DEFAULT_OLLAMA_BASE = "http://127.0.0.1:11434"
DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"
KEY_ENV_NAMES = ("EMBED_API_LANE_KEY", "OPENAI_API_KEY")  # names only


class Refuse(Exception):
    """Hard refuse: never report PASS when this is raised."""


def _spec_kv(spec: str) -> tuple[str, dict]:
    kind, _, rest = spec.partition(":")
    kv = {}
    for part in rest.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            kv[k.strip()] = v.strip()
    return kind.strip().lower(), kv


class FakeEmbedder:
    """Deterministic hash embedder: text -> L2-normalized dim-D vector.

    Each token maps to 4 signed buckets via sha256(seed|token). Same seed ->
    identical vectors; different seed -> near-orthogonal random space.
    """

    def __init__(self, dim: int, seed: str = "0"):
        self.dim = int(dim)
        self.seed = seed
        self.provider = "fake"
        self.model = f"seed-{seed}"

    def embed_one(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in re.findall(r"\w+", text.lower()):
            h = hashlib.sha256(f"{self.seed}|{tok}".encode()).digest()
            for j in range(4):
                idx = int.from_bytes(h[j * 2:j * 2 + 2], "big") % self.dim
                v[idx] += 1.0 if h[8 + j] & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed(self, items: list) -> list[list[float]]:
        return [self.embed_one(it["text"] if isinstance(it, dict) else it)
                for it in items]


class JsonlEmbedder:
    """Vectors supplied by a manifest ??the authorized offline fill lane."""

    def __init__(self, path: str):
        self.by_id, self.by_text = {}, {}
        provider = model = "unknown"
        self.dim = 0
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            vec = row.get("vector")
            if not vec:
                continue
            meta = row.get("meta") or {}
            provider = meta.get("emb_provider") or provider
            model = meta.get("emb_model") or model
            self.dim = self.dim or int(meta.get("emb_dim") or len(vec))
            if "id" in row:
                self.by_id[str(row["id"])] = vec
            if "text" in row:
                self.by_text[row["text"]] = vec
        if not self.by_id and not self.by_text:
            raise Refuse(f"jsonl_lane_empty:{path}")
        self.provider, self.model = provider, model

    def embed(self, items: list) -> list[list[float]]:
        out = []
        for it in items:
            vec = self.by_id.get(it["id"]) or self.by_text.get(it["text"])
            if vec is None:
                raise Refuse(f"jsonl_lane_missing_vector:{it['id']}")
            out.append(vec)
        return out


class OllamaEmbedder:
    """POST {base}/api/embed (repo default), legacy /api/embeddings fallback."""

    def __init__(self, model: str, base: str = DEFAULT_OLLAMA_BASE):
        self.provider, self.model, self.base = "ollama", model, base
        self.dim = 0

    def embed(self, items: list) -> list[list[float]]:
        texts = [it["text"] if isinstance(it, dict) else it for it in items]
        try:
            body = json.dumps({"model": self.model, "input": texts}).encode()
            req = urllib.request.Request(
                f"{self.base}/api/embed", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                embs = json.loads(r.read())["embeddings"]
            self.dim = self.dim or len(embs[0])
            return embs
        except (OSError, KeyError, ValueError):
            pass
        out = []
        for t in texts:
            body = json.dumps({"model": self.model, "prompt": t}).encode()
            req = urllib.request.Request(f"{self.base}/api/embeddings", data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                vec = json.loads(r.read())["embedding"]
            self.dim = self.dim or len(vec)
            out.append(vec)
        return out


class OpenAiEmbedder:
    def __init__(self, model: str, base: str | None = None):
        self.provider, self.model = "api", model
        self.base = base or os.environ.get(
            "EMBED_API_LANE_BASE_URL", DEFAULT_OPENAI_BASE)
        self.dim = 0
        self._key = next((os.environ.get(n) for n in KEY_ENV_NAMES
                          if os.environ.get(n)), None)
        if not self._key:
            raise Refuse("missing_key:" + "|".join(KEY_ENV_NAMES))

    def embed(self, items: list) -> list[list[float]]:
        out = []
        for i in range(0, len(items), 16):
            batch = [it["text"] for it in items[i:i + 16]]
            body = json.dumps({"model": self.model, "input": batch}).encode()
            req = urllib.request.Request(
                f"{self.base}/embeddings", data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + self._key})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read())["data"]
            for row in data:
                vec = row["embedding"]
                self.dim = self.dim or len(vec)
                out.append(vec)
        return out


def build_embedder(spec: str):
    kind, kv = _spec_kv(spec)
    if kind == "fake":
        return FakeEmbedder(dim=int(kv.get("dim", 64)), seed=kv.get("seed", "0"))
    if kind == "jsonl":
        return JsonlEmbedder(kv.get("path") or spec.split(":", 1)[1])
    if kind == "ollama":
        return OllamaEmbedder(model=kv.get("model", ""),
                              base=kv.get("base", DEFAULT_OLLAMA_BASE))
    if kind == "openai":
        return OpenAiEmbedder(model=kv.get("model", ""), base=kv.get("base"))
    raise Refuse(f"unknown_embedder:{kind}")


def _fp(emb, dim: int) -> str:
    return _reidx.fingerprint(emb.provider, emb.model, dim,
                              _reidx.DEFAULT_NORMALIZATION)


def load_docs(args) -> list[dict]:
    docs = []
    if args.docs_manifest:
        for i, line in enumerate(
                Path(args.docs_manifest).read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            row = json.loads(line)
            if "id" not in row or "text" not in row:
                raise ValueError(f"docs manifest line {i + 1}: id/text required")
            docs.append({"id": str(row["id"]), "text": row["text"]})
    elif args.docs_dir:
        root = Path(args.docs_dir)
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() in (".txt", ".md") and p.is_file():
                rel = p.relative_to(root).as_posix()
                docs.append({"id": hashlib.sha256(rel.encode()).hexdigest()[:16],
                             "text": p.read_text(encoding="utf-8",
                                                 errors="replace"),
                             "_rel": rel})
    return docs[:min(args.doc_limit, DOC_LIMIT_CAP)]


def load_queries(args, docs: list[dict]) -> list[dict]:
    cap = min(args.query_limit, QUERY_LIMIT_CAP)
    if args.queries:
        out = []
        for line in Path(args.queries).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            q = {"id": str(row["id"]), "text": row["text"]}
            if row.get("relevant"):
                q["relevant"] = [str(x) for x in row["relevant"]]
            out.append(q)
        return out[:cap]
    if args.queries_from_docs:
        out = []
        for d in docs:
            first = next((ln.strip().lstrip("# ") for ln in
                          d["text"].splitlines() if ln.strip()), d["id"])
            q = {"id": f"auto-{d['id']}", "text": first[:200],
                 "relevant": [d["id"]]}
            out.append(q)
        return out[:cap]
    return []


def _topk(index: dict, qvec: list[float], k: int) -> list[str]:
    scored = []
    for did, vec in index.items():
        s = sum(a * b for a, b in zip(qvec, vec))
        scored.append((did, s))
    scored.sort(key=lambda r: (-r[1], r[0]))
    return [d for d, _ in scored[:k]]


def evaluate(base_idx, cand_idx, base_qv, cand_qv, queries, k):
    rows = []
    agg = {"top1": 0, "ov": 0.0, "rc": 0.0, "gold": 0.0}
    gold_n = 0
    for q, bv, cv in zip(queries, base_qv, cand_qv):
        bt = _topk(base_idx, bv, k)
        ct = _topk(cand_idx, cv, k)
        inter = len(set(bt) & set(ct))
        den = max(1, min(k, len(bt)))
        row = {"query": q["id"], "baseline_topk": bt, "candidate_topk": ct,
               "overlap_n": inter, "hit_at_k": round(inter / k, 4),
               "recall_at_k": round(inter / den, 4),
               "top1_same": bool(bt and ct and bt[0] == ct[0])}
        if q.get("relevant"):
            rel = set(q["relevant"])
            row["gold_recall_at_k"] = round(len(set(ct) & rel) /
                                            max(1, min(k, len(rel))), 4)
            agg["gold"] += row["gold_recall_at_k"]
            gold_n += 1
        agg["top1"] += int(row["top1_same"])
        agg["ov"] += row["hit_at_k"]
        agg["rc"] += row["recall_at_k"]
        rows.append(row)
    n = max(1, len(rows))
    metrics = {"queries": len(rows), "k": k,
               "top1_agree": round(agg["top1"] / n, 4),
               "hit_at_k_overlap": round(agg["ov"] / n, 4),
               "recall_at_k": round(agg["rc"] / n, 4)}
    if gold_n:
        metrics["gold_recall_at_k"] = round(agg["gold"] / gold_n, 4)
    return metrics, rows


def run(args) -> tuple[dict, int]:
    docs = load_docs(args)
    queries = load_queries(args, docs)
    if args.dry_run:
        lanes = []
        for side in ("baseline", "candidate"):
            kind, _ = _spec_kv(getattr(args, side))
            lanes.append({"side": side, "spec": getattr(args, side),
                          "network": kind in ("ollama", "openai")})
        return {"mode": "dry-run", "docs": len(docs),
                "queries": len(queries), "k": args.k,
                "thresholds": {"min_recall": args.min_recall,
                               "min_top1": args.min_top1},
                "embedders": lanes,
                "wouldEmbed": len(docs) + len(queries)}, 0

    reasons: list[str] = []
    if not docs:
        reasons.append("no_docs")
    if not queries:
        reasons.append("no_queries")
    if reasons:
        return {"verdict": "REFUSE", "reasons": reasons}, 2

    try:
        base = build_embedder(args.baseline)
        cand = build_embedder(args.candidate)
        base_dv = base.embed(docs)
        cand_dv = cand.embed(docs)
        base_qv = base.embed(queries)
        cand_qv = cand.embed(queries)
    except Refuse as exc:
        return {"verdict": "REFUSE", "reasons": [str(exc)]}, 2
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return {"verdict": "ERROR", "reasons": [f"{type(exc).__name__}:{exc}"]}, 3

    if args.slice:
        for vecs in (base_dv, cand_dv, base_qv, cand_qv):
            for i, v in enumerate(vecs):
                if len(v) < args.slice:
                    return {"verdict": "REFUSE",
                            "reasons": [f"slice_underflow:{len(v)}<{args.slice}"]}, 2
                vecs[i] = v[:args.slice]
        base.dim = cand.dim = args.slice

    base_dim = base.dim or (len(base_dv[0]) if base_dv else 0)
    cand_dim = cand.dim or (len(cand_dv[0]) if cand_dv else 0)
    base_fp = _fp(base, base_dim)
    cand_fp = _fp(cand, cand_dim)
    if base_dim != cand_dim:
        reasons.append(f"dim_mismatch:{base_dim}!={cand_dim}")
    for side, dv, dim in (("baseline", base_dv, base_dim),
                          ("candidate", cand_dv, cand_dim)):
        for i, vec in enumerate(dv):
            if len(vec) != dim:
                reasons.append(f"{side}_vector_dim:{i}:{len(vec)}!={dim}")
                break
    if args.baseline_fp and base_fp != args.baseline_fp:
        reasons.append(f"baseline_fp_mismatch:{base_fp}")
    if args.candidate_fp and cand_fp != args.candidate_fp:
        reasons.append(f"candidate_fp_mismatch:{cand_fp}")
    if reasons:
        return {"verdict": "REFUSE", "reasons": reasons,
                "baseline": {"fp": base_fp, "dim": base_dim},
                "candidate": {"fp": cand_fp, "dim": cand_dim}}, 2

    base_idx = {d["id"]: v for d, v in zip(docs, base_dv)}
    cand_idx = {d["id"]: v for d, v in zip(docs, cand_dv)}
    metrics, rows = evaluate(base_idx, cand_idx, base_qv, cand_qv,
                             queries, args.k)

    wdir = Path(args.work_dir) if args.work_dir else Path(
        tempfile.mkdtemp(prefix="embed-shadow-"))
    wdir.mkdir(parents=True, exist_ok=True)
    (wdir / "baseline-docs.json").write_text(json.dumps(
        {d["id"]: {"rel": d.get("_rel"), "dim": len(v)} for d, v in
         zip(docs, base_dv)}, ensure_ascii=False, indent=1), encoding="utf-8")
    (wdir / "candidate-docs.json").write_text(json.dumps(
        {d["id"]: {"rel": d.get("_rel"), "dim": len(v)} for d, v in
         zip(docs, cand_dv)}, ensure_ascii=False, indent=1), encoding="utf-8")

    verdict = "PASS" if (metrics["recall_at_k"] >= args.min_recall and
                         metrics["top1_agree"] >= args.min_top1) else "FAIL"
    report = {"verdict": verdict, "mode": "eval",
              "baseline": {"fp": base_fp, "dim": base_dim,
                           "spec": args.baseline},
              "candidate": {"fp": cand_fp, "dim": cand_dim,
                            "spec": args.candidate},
              "docs": len(docs), "metrics": metrics,
              "thresholds": {"min_recall": args.min_recall,
                             "min_top1": args.min_top1},
              "workDir": str(wdir), "per_query": rows}
    (wdir / "report.json").write_text(json.dumps(
        report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report, 0 if verdict == "PASS" else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--docs-manifest")
    src.add_argument("--docs-dir")
    ap.add_argument("--doc-limit", type=int, default=100)
    ap.add_argument("--queries")
    ap.add_argument("--queries-from-docs", action="store_true")
    ap.add_argument("--query-limit", type=int, default=20)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--baseline-fp", default="")
    ap.add_argument("--candidate-fp", default="")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--slice", type=int, default=0,
                    help="truncate every vector to N dims before indexing "
                         "(mirrors slice_to_configured_dim, e.g. 1536)")
    ap.add_argument("--min-recall", type=float, default=0.8)
    ap.add_argument("--min-top1", type=float, default=0.5)
    ap.add_argument("--work-dir", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    try:
        report, code = run(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        report, code = {"verdict": "ERROR",
                        "reasons": [f"{type(exc).__name__}:{exc}"]}, 3
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False,
                                             indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False)[:4000])
    return code


if __name__ == "__main__":
    raise SystemExit(main())
