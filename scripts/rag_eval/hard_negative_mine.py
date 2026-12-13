#!/usr/bin/env python3
"""Hard-negative miner for the shared golden set (offline, zero live API).

Three retrieval paths are scored per question over the chunk corpus and folded
to doc level (best chunk wins, matching bakeoff --gold-doc behaviour):

  - bm25   : Okapi BM25 over tokenized chunk text (Bm25LocalIndex family)
  - dense  : cached Cohere Embed 5 Pro vectors in var/embed-bakeoff-cache
             (cache-key formula identical to tools/embed-bakeoff/bakeoff.py,
             so every hit is a $0 lookup; misses are counted, never fetched)
  - hybrid : dense_weight * minmax(dense) + (1 - dense_weight) * minmax(bm25)

A non-gold doc inside top-k is a hard negative unless the false-negative rules
(title/text token-Jaccard vs the question's gold docs) mark it a probable
near-duplicate; excluded candidates are recorded with a reason, not kept.

Outputs under <out.dir>:
  golden_hn.jsonl : {qid, traps:[{doc_id,title,source,best_rank,paths}], excluded:[...]}
  runs.jsonl      : {"qid","config","ranked_doc_ids","latency_ms"} (ir_metrics.py format)
  scores.jsonl    : per-(qid,path) top-k entries + gold/trap rank+score + margin
  mine_stats.json : corpus/question counts, dense cache hits, trap stats
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CFG_PATH = ROOT / 'configs' / 'hard-negative.yaml'

TOKEN_RE = re.compile(r"[0-9a-zA-Z_가-힣]+")


def tokenize(text):
    return TOKEN_RE.findall((text or '').lower())


def load_jsonl(path):
    rows = []
    with open(path, encoding='utf-8-sig') as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def doc_of_chunk(chunk):
    return chunk.get('doc') or chunk['id'].rsplit('#', 1)[0]


# ---------- BM25 (Okapi) ----------

def bm25_index(docs_tokens, k1=1.5, b=0.75):
    df = Counter()
    for toks in docs_tokens:
        for t in set(toks):
            df[t] += 1
    n = len(docs_tokens)
    avgdl = (sum(len(t) for t in docs_tokens) / n) if n else 0.0
    return {'df': df, 'dl': [len(t) for t in docs_tokens],
            'tf': [Counter(t) for t in docs_tokens],
            'avgdl': avgdl, 'n': n, 'k1': k1, 'b': b}


def bm25_scores(q_tokens, index):
    k1, b = index['k1'], index['b']
    n_docs, avgdl = index['n'], index['avgdl'] or 1.0
    scores = []
    for tf, dl in zip(index['tf'], index['dl']):
        s = 0.0
        for t in set(q_tokens):
            f = tf.get(t, 0)
            if not f:
                continue
            n_q = index['df'].get(t, 0)
            idf = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))
            s += idf * f * (k1 + 1.0) / (f + k1 * (1.0 - b + b * dl / avgdl))
        scores.append(s)
    return scores


# ---------- dense cache (bakeoff key formula, read-only) ----------

def cache_key(provider, dimensions, task, epoch, text, ollama_url, openai_base):
    identity = json.dumps(['v2', provider, dimensions, task, epoch, text,
                           ollama_url, openai_base])
    return hashlib.sha256(identity.encode()).hexdigest()


def load_cached_vector(cache_dir, provider, dimensions, task, epoch, text,
                       ollama_url, openai_base):
    p = Path(cache_dir) / (cache_key(provider, dimensions, task, epoch, text,
                                     ollama_url, openai_base) + '.json')
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding='utf-8'))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


# ---------- ranking helpers ----------

def ranked_docs(chunk_scores, chunk_docids):
    """Fold chunk scores to doc level (best chunk wins) and sort desc."""
    best = {}
    for s, d in zip(chunk_scores, chunk_docids):
        if not math.isfinite(s):
            continue
        if d not in best or s > best[d]:
            best[d] = s
    return sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))


def minmax_map(scored):
    vals = [s for _, s in scored]
    if not vals:
        return {}
    lo, hi = min(vals), max(vals)
    span = hi - lo
    return {d: ((s - lo) / span if span else 0.0) for d, s in scored}


def hybrid_scores(dense_map, bm25_map, dense_weight):
    """Weighted min-max fusion over doc-id -> normalized score maps."""
    out = {}
    for d in set(dense_map) | set(bm25_map):
        out[d] = dense_weight * dense_map.get(d, 0.0) \
            + (1.0 - dense_weight) * bm25_map.get(d, 0.0)
    return sorted(out.items(), key=lambda kv: (-kv[1], kv[0]))


def jaccard_tokens(a_tokens, b_tokens):
    sa, sb = set(a_tokens), set(b_tokens)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def false_negative_reason(cand, gold_docs, fn_cfg):
    """Return exclusion reason if cand looks like a duplicate of any gold doc."""
    cand_title = tokenize(cand.get('title', ''))
    cand_text = tokenize(cand.get('text', ''))
    for g in gold_docs:
        g_title = tokenize(g.get('title', ''))
        tj = jaccard_tokens(cand_title, g_title)
        if (cand.get('source') == g.get('source')
                and tj >= fn_cfg['same_source_title_jaccard']):
            return 'same_source_title_dup'
        if tj >= fn_cfg['title_jaccard']:
            return 'title_near_dup'
        if jaccard_tokens(cand_text, tokenize(g.get('text', ''))) \
                >= fn_cfg['text_jaccard']:
            return 'text_near_dup'
    return None


def mine_for_question(gold_ids, gold_docs, ranks_by_path, doc_meta, cfg):
    """Pick hard negatives from the union of per-path top-k lists."""
    top_k = int(cfg['mining']['top_k'])
    want = int(cfg['mining']['negatives_per_question'])
    cand = {}
    for path, ranked in ranks_by_path.items():
        for rank, (d, _s) in enumerate(ranked[:top_k]):
            if d in gold_ids:
                continue
            slot = cand.setdefault(d, {'paths': [], 'best_rank': rank})
            if path not in slot['paths']:
                slot['paths'].append(path)
            slot['best_rank'] = min(slot['best_rank'], rank)
    traps, excluded = [], []
    for d, info in sorted(cand.items(), key=lambda kv: kv[1]['best_rank']):
        meta = doc_meta.get(d, {'id': d})
        reason = false_negative_reason(meta, gold_docs, cfg['false_negative'])
        if reason:
            excluded.append({'doc_id': d, 'reason': reason})
            continue
        traps.append({'doc_id': d, 'title': meta.get('title', ''),
                      'source': meta.get('source', ''),
                      'best_rank': info['best_rank'], 'paths': info['paths']})
        if len(traps) >= want:
            break
    return traps, excluded


# ---------- config ----------

DEFAULTS = {
    'dataset': {'dir': 'data/agent-handoff/codex-autonomy/embed-doc-api4-5f599b1d',
                'documents': 'documents.jsonl', 'chunks': 'chunks_1000_12.jsonl',
                'golden': 'golden.jsonl'},
    'out': {'dir': 'data/eval/hard-negative'},
    'mining': {'top_k': 10, 'negatives_per_question': 3},
    'bm25': {'k1': 1.5, 'b': 0.75},
    'dense': {'provider': 'gateway:cohere/embed-v5.0-pro', 'dimensions': 1536,
              'cache_dir': 'var/embed-bakeoff-cache',
              'cache_epoch': '20261011-actual-909feb556f2f-0edbd35b7b9b',
              'ollama_url': 'http://127.0.0.1:11435',
              'openai_base_url': 'https://api.openai.com/v1'},
    'hybrid': {'dense_weight': 0.7},
    'false_negative': {'title_jaccard': 0.60, 'text_jaccard': 0.50,
                       'same_source_title_jaccard': 0.40},
    'shadow': {'enabled': False,
               'path': 'data/eval/hard-negative/mined_shadow.jsonl',
               'top_k': 10, 'min_drop': 1},
}


def deep_merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=None):
    path = Path(path) if path else DEFAULT_CFG_PATH
    if path.exists():
        try:
            import yaml
            return deep_merge(DEFAULTS, yaml.safe_load(path.read_text(encoding='utf-8')) or {})
        except ImportError:
            pass
    return dict(DEFAULTS)


def percentile(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * p
    lo, hi = math.floor(i), math.ceil(i)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def score_paths(q_tokens, q_vec, index, chunk_vecs, chunk_docids, dense_weight):
    """Return {path: [(doc_id, score), ...] sorted desc} for bm25/dense/hybrid."""
    bm25_ranked = ranked_docs(bm25_scores(q_tokens, index), chunk_docids)
    return combine_paths(bm25_ranked, q_vec, chunk_vecs, chunk_docids, dense_weight)


def combine_paths(bm25_ranked, q_vec, chunk_vecs, chunk_docids, dense_weight):
    """Add dense and hybrid rankings only when the cache supplies a scored document."""
    paths = {'bm25': bm25_ranked}
    if chunk_vecs is None or q_vec is None:
        return paths
    scores = (dot(q_vec, v) if v is not None else float('-inf') for v in chunk_vecs)
    dense_ranked = ranked_docs(scores, chunk_docids)
    if dense_ranked:
        paths['dense'] = dense_ranked
        paths['hybrid'] = hybrid_scores(minmax_map(dense_ranked),
                                        minmax_map(bm25_ranked), dense_weight)
    return paths


def best_gold_and_traps(norm_scores, ranked, gold_ids, trap_ids):
    """(best_gold {doc_id,rank,score}, best_trap {...}) from a ranked list."""
    rank_of = {d: i for i, (d, _s) in enumerate(ranked)}
    gold_best = None
    for g in gold_ids:
        r = rank_of.get(g)
        if r is not None and (gold_best is None or r < gold_best['rank']):
            gold_best = {'doc_id': g, 'rank': r, 'score': norm_scores.get(g, 0.0)}
    trap_best = None
    for t in trap_ids:
        r = rank_of.get(t)
        if r is not None and (trap_best is None or r < trap_best['rank']):
            trap_best = {'doc_id': t, 'rank': r, 'score': norm_scores.get(t, 0.0)}
    return gold_best, trap_best


def confusion_at_k(trap_ids, ranked, gold_ids, k):
    """True if a trap ranks above the best gold within the first k slots."""
    top = [d for d, _s in ranked[:k]]
    rank_of = {d: i for i, d in enumerate(top)}
    gold_ranks = [rank_of[g] for g in gold_ids if g in rank_of]
    trap_ranks = [rank_of[t] for t in trap_ids if t in rank_of]
    if not trap_ranks:
        return False
    if not gold_ranks:
        return False  # recall miss is tracked separately, not as confusion
    return min(trap_ranks) < min(gold_ranks)


def margin(gold_best, trap_best):
    if gold_best is None or trap_best is None:
        return None
    return gold_best['score'] - trap_best['score']


def main(argv=None):
    cfg = load_config(os.environ.get('HARD_NEGATIVE_CONFIG'))
    ds = ROOT / cfg['dataset']['dir']
    out_dir = ROOT / cfg['out']['dir']
    out_dir.mkdir(parents=True, exist_ok=True)

    chunks = load_jsonl(ds / cfg['dataset']['chunks'])
    docs = load_jsonl(ds / cfg['dataset']['documents'])
    golden = load_jsonl(ds / cfg['dataset']['golden'])
    doc_meta = {d['id']: d for d in docs}
    chunk_docids = [doc_of_chunk(c) for c in chunks]
    chunk_tokens = [tokenize(c.get('title', '') + ' ' + c.get('text', '')) for c in chunks]

    index = bm25_index(chunk_tokens, cfg['bm25']['k1'], cfg['bm25']['b'])

    dc = cfg['dense']
    cache_dir = ROOT / dc['cache_dir']
    chunk_vecs, dense_hits, dense_miss = [], 0, 0
    for c in chunks:
        v = load_cached_vector(cache_dir, dc['provider'], dc['dimensions'], 'document',
                               dc['cache_epoch'], c['text'], dc['ollama_url'],
                               dc['openai_base_url'])
        if v is None:
            dense_miss += 1
        else:
            dense_hits += 1
        chunk_vecs.append(v)

    dense_weight = float(cfg['hybrid']['dense_weight'])
    runs, score_rows, hn_rows = [], [], []
    trap_counts = []
    api_calls = 0
    for q in golden:
        qid = q['qid']
        q_text = q.get('query') or q.get('q') or ''
        gold_ids = list(q.get('relevant_doc_ids') or q.get('gold') or [])
        gold_docs = [doc_meta.get(g, {'id': g}) for g in gold_ids]
        q_tokens = tokenize(q_text)

        started = time.perf_counter()
        q_vec = load_cached_vector(cache_dir, dc['provider'], dc['dimensions'], 'query',
                                   dc['cache_epoch'], q_text, dc['ollama_url'],
                                   dc['openai_base_url'])
        if q_vec is None:
            dense_miss += 1
        else:
            dense_hits += 1
        paths = score_paths(q_tokens, q_vec, index, chunk_vecs, chunk_docids, dense_weight)
        latency_ms = (time.perf_counter() - started) * 1000.0

        traps, excluded = mine_for_question(set(gold_ids), gold_docs, paths, doc_meta, cfg)
        trap_ids = [t['doc_id'] for t in traps]
        trap_counts.append(len(traps))
        hn_rows.append({'qid': qid, 'traps': traps, 'excluded': excluded,
                        'n_traps': len(traps)})

        for path, ranked in paths.items():
            norm = minmax_map(ranked)
            gold_best, trap_best = best_gold_and_traps(norm, ranked, set(gold_ids), trap_ids)
            m = margin(gold_best, trap_best)
            score_rows.append({
                'qid': qid, 'path': path,
                'best_gold': gold_best, 'best_trap': trap_best,
                'margin': m,
                'confused@5': confusion_at_k(trap_ids, ranked, set(gold_ids), 5),
                'confused@10': confusion_at_k(trap_ids, ranked, set(gold_ids), 10),
                'gold_in_top10': gold_best is not None and gold_best['rank'] < 10,
                'top': [{'rank': i, 'doc_id': d,
                         'kind': 'gold' if d in set(gold_ids)
                                 else ('trap' if d in set(trap_ids) else 'other'),
                         'score': round(norm.get(d, 0.0), 6)}
                        for i, (d, _s) in enumerate(ranked[:10])],
            })
            runs.append({'qid': qid, 'config': path,
                         'ranked_doc_ids': [d for d, _s in ranked],
                         'latency_ms': round(latency_ms, 3)})

    def write_jsonl(name, rows):
        with open(out_dir / name, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')

    write_jsonl('golden_hn.jsonl', hn_rows)
    write_jsonl('runs.jsonl', runs)
    write_jsonl('scores.jsonl', score_rows)
    stats = {
        'questions': len(golden), 'documents': len(docs), 'chunks': len(chunks),
        'traps_per_question_mean': (sum(trap_counts) / len(trap_counts)) if trap_counts else 0.0,
        'traps_total': sum(trap_counts),
        'dense_cache_hits': dense_hits, 'dense_cache_misses': dense_miss,
        'embedding_api_calls': api_calls, 'embedding_cost_usd': 0.0,
        'paths': sorted({r['config'] for r in runs}),
    }
    (out_dir / 'mine_stats.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2),
                                             encoding='utf-8')
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
