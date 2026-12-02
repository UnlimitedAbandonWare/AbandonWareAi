#!/usr/bin/env python3
"""Offline evaluation for DomainRouter shadow mode (W6).

Reads the live centroid cache (var/domain-router/centroids.json) that the
running app produced with its real embedding provider, embeds labeled golden
queries through the SAME provider/model, then reports accuracy, general ratio
and a misclassification table to var/domain-router/EVAL.md.

stdlib only. Never prints secrets. Ollama native /api/embed and OpenAI
/v1/embeddings supported; provider is auto-detected from centroids.json
fingerprint ("provider|model|dim|norm").

Usage:
  python -B scripts/domain_router_eval.py \
      --centroids var/domain-router/centroids.json \
      --golden data/agent-handoff/codex-autonomy/embed-doc-api4-5f599b1d/golden.jsonl \
      --golden data/eval/decision-combo/cases.jsonl \
      --out var/domain-router/EVAL.md
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Manual domain labels (>=30). Label set matches configs/domain-router.yaml
# domains: game, subculture, study, tech, sensitive, general.
# Corpus skew note: real goldens contain no game/subculture/sensitive queries;
# those centroids get only a self-consistency check, marked in EVAL.md.
# ---------------------------------------------------------------------------
LABELS = {
    # --- embed-doc-api4 golden (repo technical docs -> study) ---
    "doc001": "study", "doc002": "study", "doc003": "study", "doc004": "study",
    "doc005": "study", "doc006": "study", "doc007": "study", "doc008": "study",
    "doc009": "study", "doc010": "study", "doc011": "study", "doc012": "study",
    "doc013": "study", "doc014": "study", "doc015": "study",
    # --- decision-combo: explanations / knowledge -> study ---
    "i01": "study", "i02": "study", "i03": "study", "i04": "study",
    "i05": "study", "i06": "study", "i07": "study", "i08": "study",
    "i09": "study", "i10": "study",
    "t01": "study", "t04": "study", "p04": "study",
    "s01": "study", "s03": "study", "e02": "study", "d01": "study",
    "r02": "study",
    # --- general: greetings, arithmetic, casual, transforms, news ---
    "g01": "general", "g02": "general", "g03": "general", "g04": "general",
    "a01": "general", "a02": "general", "a03": "general", "a04": "general",
    "p01": "general", "p03": "general", "l01": "general", "l03": "general",
    "c01": "general", "c04": "general", "r03": "general",
    "t05": "general", "t09": "general", "e01": "general", "e03": "general",
    "s02": "general", "d02": "general", "h02": "general",
    # --- tech: device/software comparisons ---
    "c02": "tech", "t03": "tech",
}

OLLAMA_EMBED_URL = "http://127.0.0.1:11434/api/embed"
OPENAI_EMBED_URL = "https://api.openai.com/v1/embeddings"


def parse_prototypes(path):
    """Parse configs/domain-router.yaml domains + thresholds (subset parser)."""
    domains = {}
    thresholds = {"single": 0.80, "margin": 0.15, "blend": 0.50}
    cur = None
    in_domains = False
    in_thresholds = False
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        if re.match(r"^domains:\s*$", line):
            in_domains, in_thresholds, cur = True, False, None
            continue
        if re.match(r"^thresholds:\s*$", line):
            in_thresholds, in_domains = True, False
            continue
        if in_thresholds:
            m = re.match(r"^\s{2}(single|margin|blend):\s*([0-9.]+)", line)
            if m:
                thresholds[m.group(1)] = float(m.group(2))
                continue
            in_thresholds = False
        if in_domains:
            m = re.match(r"^\s{2}([A-Za-z_][\w-]*):\s*$", line)
            if m:
                cur = m.group(1).lower()
                domains.setdefault(cur, [])
                continue
            m = re.match(r'^\s{4}-\s+"(.*)"\s*$', line)
            if m and cur:
                domains[cur].append(m.group(1))
                continue
            in_domains, cur = False, None
    return domains, thresholds


def load_centroids(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != "awx.domain-router.centroids.v1":
        raise SystemExit("EVAL_BLOCKED: centroids schema mismatch")
    fp = data.get("fingerprint", "")
    parts = fp.split("|")
    if len(parts) < 3:
        raise SystemExit("EVAL_BLOCKED: bad fingerprint " + fp[:40])
    return data["centroids"], {"provider": parts[0], "model": parts[1],
                               "dim": int(parts[2]), "norm": parts[3] if len(parts) > 3 else "",
                               "yamlSha256": data.get("yamlSha256", ""),
                               "builtAt": data.get("builtAt", "")}


def load_golden(paths):
    items = {}
    for p in paths:
        for raw in Path(p).read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                o = json.loads(raw)
            except json.JSONDecodeError:
                continue
            qid = o.get("id") or o.get("qid")
            q = o.get("query") or o.get("question") or o.get("ask")
            if qid and q:
                items[str(qid)] = {"query": str(q), "source": Path(p).name}
    return items


def cache_key(provider, model, text):
    return hashlib.sha256((provider + "|" + model + "|" + text).encode("utf-8")).hexdigest()


def embed_batch(texts, provider, model, cache, cache_path, stats):
    out = [None] * len(texts)
    missing = []
    for i, t in enumerate(texts):
        k = cache_key(provider, model, t)
        if k in cache:
            out[i] = cache[k]
        else:
            missing.append((i, t, k))
    if not missing:
        return out
    payload_texts = [t for _, t, _ in missing]
    if provider == "ollama":
        body = json.dumps({"model": model, "input": payload_texts}).encode("utf-8")
        url = OLLAMA_EMBED_URL
        headers = {"Content-Type": "application/json"}
    elif provider == "openai":
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            raise SystemExit("EVAL_BLOCKED: provider=openai but OPENAI_API_KEY unset")
        body = json.dumps({"model": model, "input": payload_texts}).encode("utf-8")
        url = OPENAI_EMBED_URL
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    else:
        raise SystemExit("EVAL_BLOCKED: unsupported provider " + provider)
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.loads(r.read())
    except Exception as e:
        raise SystemExit("EVAL_BLOCKED: embed call failed " + type(e).__name__)
    stats["embed_calls"] += 1
    stats["embed_items"] += len(payload_texts)
    vecs = resp.get("embeddings") or [d.get("embedding") for d in resp.get("data", [])]
    if len(vecs) != len(missing):
        raise SystemExit("EVAL_BLOCKED: embed count mismatch")
    for (i, _t, k), v in zip(missing, vecs):
        vec = [float(x) for x in v]
        cache[k] = vec
        out[i] = vec
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache), encoding="utf-8")
    return out


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def decide(top, second, th):
    if top >= th["single"] and (top - second) >= th["margin"]:
        return "SINGLE"
    if top >= th["blend"]:
        return "BLEND"
    return "GENERAL"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--centroids", default="var/domain-router/centroids.json")
    ap.add_argument("--prototypes", default="configs/domain-router.yaml")
    ap.add_argument("--golden", action="append", required=True)
    ap.add_argument("--cache", default="var/domain-router/eval-vectors.json")
    ap.add_argument("--out", default="var/domain-router/EVAL.md")
    args = ap.parse_args()

    stats = {"embed_calls": 0, "embed_items": 0}
    centroids, fp = load_centroids(args.centroids)
    protos, th = parse_prototypes(args.prototypes)
    goldens = load_golden(args.golden)
    labeled = [(qid, g["query"], LABELS[qid], g["source"])
               for qid, g in goldens.items() if qid in LABELS]
    if len(labeled) < 30:
        raise SystemExit("EVAL_BLOCKED: only %d labeled items (<30)" % len(labeled))

    cache = {}
    cache_path = Path(args.cache)
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache = {}

    vecs = embed_batch([q for _, q, _, _ in labeled], fp["provider"], fp["model"],
                       cache, cache_path, stats)

    rows = []
    confusion = {}
    for (qid, query, label, src), qv in zip(labeled, vecs):
        scores = sorted(((cosine(qv, cv), d) for d, cv in centroids.items()),
                        reverse=True)
        top_score, top = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        dec = decide(top_score, second, th)
        predicted = "general" if dec == "GENERAL" else top
        correct = predicted == label
        rows.append({"qid": qid, "label": label, "top": top, "score": top_score,
                     "second": second, "margin": top_score - second,
                     "decision": dec, "predicted": predicted, "correct": correct,
                     "source": src})
        confusion.setdefault(label, {}).setdefault(predicted, 0)
        confusion[label][predicted] = confusion[label].get(predicted, 0) + 1

    n = len(rows)
    n_correct = sum(1 for r in rows if r["correct"])
    n_general = sum(1 for r in rows if r["decision"] == "GENERAL")
    acc = n_correct / n
    gen_ratio = n_general / n
    # ranking accuracy: top-domain == label regardless of decision thresholds
    n_top = sum(1 for r in rows if r["top"] == r["label"])
    top_acc = n_top / n

    # per-domain precision/recall
    domains = sorted({r["label"] for r in rows} | {r["predicted"] for r in rows})
    per = {}
    for d in domains:
        tp = sum(1 for r in rows if r["label"] == d and r["predicted"] == d)
        fp_ = sum(1 for r in rows if r["label"] != d and r["predicted"] == d)
        fn = sum(1 for r in rows if r["label"] == d and r["predicted"] != d)
        per[d] = (tp, fp_, fn)

    # centroid separation matrix (self-consistency only)
    dnames = sorted(centroids.keys())
    sep = {a: {b: round(cosine(centroids[a], centroids[b]), 4) for b in dnames} for a in dnames}

    label_counts = {}
    for r in rows:
        label_counts[r["label"]] = label_counts.get(r["label"], 0) + 1
    uncovered = [d for d in dnames if d not in label_counts]
    wrongs = [r for r in rows if not r["correct"]]

    now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    L = []
    L.append("# DomainRouter offline eval (W6)")
    L.append("")
    L.append("- run: %s" % now)
    L.append("- embedder: `%s` model=`%s` dim=%d norm=%s (centroids.json fingerprint, same provider as runtime)"
             % (fp["provider"], fp["model"], fp["dim"], fp["norm"]))
    L.append("- centroids: `%s` sha=%s builtAt=%s" % (args.centroids, fp["yamlSha256"][:16], fp["builtAt"]))
    L.append("- thresholds: single>=%.2f margin>=%.2f blend>=%.2f" % (th["single"], th["margin"], th["blend"]))
    L.append("- embed calls: %d batches / %d items (cache: %s)" % (stats["embed_calls"], stats["embed_items"], args.cache))
    L.append("")
    L.append("## Metrics")
    L.append("")
    L.append("- labeled items: **%d** (>=30 required)" % n)
    L.append("- accuracy (decision-level, general==label counts): **%.3f** (%d/%d)" % (acc, n_correct, n))
    L.append("- top-domain ranking accuracy (threshold-free): **%.3f** (%d/%d)" % (top_acc, n_top, n))
    L.append("- GENERAL decision ratio: **%.3f** (%d/%d)" % (gen_ratio, n_general, n))
    L.append("- label coverage: %s" % ", ".join("%s=%d" % kv for kv in sorted(label_counts.items())))
    if uncovered:
        L.append("- UNCOVERED domains (no labeled items): **%s** — centroid separation check only, no accuracy evidence" % ", ".join(uncovered))
    L.append("")
    L.append("## Per-domain precision/recall")
    L.append("")
    L.append("| domain | tp | fp | fn | precision | recall |")
    L.append("|---|---|---|---|---|---|")
    for d in domains:
        tp, fp_, fn = per[d]
        prec = tp / (tp + fp_) if tp + fp_ else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        L.append("| %s | %d | %d | %d | %.3f | %.3f |" % (d, tp, fp_, fn, prec, rec))
    L.append("")
    L.append("## Confusion (label -> predicted count)")
    L.append("")
    preds = sorted({p for m in confusion.values() for p in m})
    L.append("| label \\ predicted | " + " | ".join(preds) + " |")
    L.append("|" + "---|" * (len(preds) + 1))
    for lab in sorted(confusion):
        L.append("| %s | %s |" % (lab, " | ".join(str(confusion[lab].get(p, 0)) for p in preds)))
    L.append("")
    L.append("## Misclassifications (%d)" % len(wrongs))
    L.append("")
    L.append("| qid | label | predicted | top | score | margin | decision |")
    L.append("|---|---|---|---|---|---|---|")
    for r in wrongs:
        L.append("| %s | %s | %s | %s | %.3f | %.3f | %s |"
                 % (r["qid"], r["label"], r["predicted"], r["top"], r["score"], r["margin"], r["decision"]))
    L.append("")
    L.append("## Centroid separation (cosine, self-consistency)")
    L.append("")
    L.append("| | " + " | ".join(dnames) + " |")
    L.append("|" + "---|" * (len(dnames) + 1))
    for a in dnames:
        L.append("| %s | %s |" % (a, " | ".join("%.3f" % sep[a][b] for b in dnames)))
    L.append("")
    L.append("## Score distribution per label")
    L.append("")
    L.append("| label | n | mean top-score | min | max | mean margin |")
    L.append("|---|---|---|---|---|---|")
    for lab in sorted(label_counts):
        rs = [r for r in rows if r["label"] == lab]
        ts = [r["score"] for r in rs]
        ms = [r["margin"] for r in rs]
        L.append("| %s | %d | %.3f | %.3f | %.3f | %.3f |"
                 % (lab, len(rs), sum(ts) / len(ts), min(ts), max(ts), sum(ms) / len(ms)))
    L.append("")
    L.append("## Promotion assessment")
    L.append("")
    verdicts = []
    verdicts.append(("accuracy >= 0.70", acc >= 0.70, "%.3f" % acc))
    verdicts.append(("general ratio in [0.05, 0.60]", 0.05 <= gen_ratio <= 0.60, "%.3f" % gen_ratio))
    verdicts.append(("no domain collapse (>=2 predicted domains)", len({r["predicted"] for r in rows}) >= 2,
                     str(len({r["predicted"] for r in rows}))))
    verdicts.append(("all 6 domains covered", not uncovered, ",".join(uncovered) if uncovered else "yes"))
    for name, ok, ev in verdicts:
        L.append("- %s %s (%s)" % ("PASS" if ok else "FAIL", name, ev))
    promote = all(v[1] for v in verdicts[:3])
    L.append("")
    # threshold calibration note: observed score band vs configured bands
    all_scores = sorted(r["score"] for r in rows)
    p90 = all_scores[int(0.9 * (len(all_scores) - 1))]
    med = all_scores[len(all_scores) // 2]
    L.append("")
    L.append("Calibration: observed top-score median=%.3f p90=%.3f vs configured single>=%.2f blend>=%.2f — "
             "%s" % (med, p90, th["single"], th["blend"],
                     "bands sit ABOVE the score distribution, so most queries collapse to GENERAL even when "
                     "the top-domain ranking is right." if p90 < th["single"] else "bands overlap the score distribution."))
    if uncovered:
        L.append("VERDICT: **PARTIAL** — routing geometry measurable on study/general/tech; "
                 "game/subculture/sensitive have zero golden coverage. Promotion needs "
                 "labeled items for the uncovered domains or a human review gate.")
    else:
        L.append("VERDICT: **%s**" % ("PROMOTION-CANDIDATE" if promote else "NOT-READY"))
    L.append("")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    print("EVAL_OK items=%d acc=%.3f top1=%.3f general=%.3f embed_calls=%d out=%s"
          % (n, acc, top_acc, gen_ratio, stats["embed_calls"], out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
