#!/usr/bin/env python3
"""Hard-negative report: margin, confusion@k, MRR per retrieval path + W4 tuning.

Reads the outputs of hard_negative_mine.py (golden_hn.jsonl, runs.jsonl,
scores.jsonl, mine_stats.json) and writes:

  REPORT.md                 : question/trap counts, 3-path table, tuning pick,
                              alternatives one-pager (W6)
  metrics.json              : machine-readable copy of the same numbers
  tuning_results.json       : per-candidate rescore table
  suggested_thresholds.json : winning candidate values (proposal only)

Scoring reuse: MRR@10/Recall@k come from the existing ir_metrics.py module
(C:\\Users\\nninn\\grokbot-tools\\rag-eval\\ir_metrics.py) loaded via importlib,
the same pattern tools/embed-bakeoff/bakeoff.py uses.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hard_negative_mine as HN  # noqa: E402

IR_METRICS_DEFAULT = Path.home() / 'grokbot-tools' / 'rag-eval' / 'ir_metrics.py'


def load_ir_metrics(path=None):
    path = Path(path) if path else IR_METRICS_DEFAULT
    spec = importlib.util.spec_from_file_location('ir_metrics', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text(encoding='utf-8-sig').splitlines()
            if l.strip()]


def path_metrics(score_rows, path):
    rows = [r for r in score_rows if r['path'] == path]
    margins = [r['margin'] for r in rows if r['margin'] is not None]
    return {
        'n': len(rows),
        'margin_mean': (sum(margins) / len(margins)) if margins else None,
        'margin_p10': HN.percentile(margins, 0.10) if margins else None,
        'margin_n': len(margins),
        'confusion@5': sum(1 for r in rows if r['confused@5']) / len(rows) if rows else None,
        'confusion@10': sum(1 for r in rows if r['confused@10']) / len(rows) if rows else None,
        'gold_missing_top10': sum(1 for r in rows if not r['gold_in_top10']),
    }


# ---------- W4: offline rescore candidates (proposal only) ----------

def rescore_candidate(cand, chunks, chunk_docids, chunk_tokens, index, doc_meta,
                      chunk_vecs, golden, cfg):
    """Recompute hybrid ranking with candidate knobs; returns per-path score rows.

    title_boost : bm25 *= (1 + boost) when a query token hits the doc title.
    dup_demote  : score *= (1 - demote) for a doc sharing its source path with a
                  strictly-better-ranked doc (result-list dedupe pressure).
    dense_weight: hybrid mixing weight.
    """
    title_boost = float(cand.get('title_boost', 0.0))
    dup_demote = float(cand.get('dup_demote', 0.0))
    dense_weight = float(cand.get('dense_weight', cfg['hybrid']['dense_weight']))
    chunk_titles = [HN.tokenize(c.get('title', '')) for c in chunks]
    doc_source = {d: doc_meta.get(d, {}).get('source', '') for d in set(chunk_docids)}

    dc = cfg['dense']
    cache_dir = ROOT / dc['cache_dir']
    out_rows = []
    for q in golden:
        qid = q['qid']
        q_text = q.get('query') or ''
        gold_ids = set(q.get('relevant_doc_ids') or [])
        q_tokens = HN.tokenize(q_text)
        q_vec = HN.load_cached_vector(cache_dir, dc['provider'], dc['dimensions'], 'query',
                                      dc['cache_epoch'], q_text, dc['ollama_url'],
                                      dc['openai_base_url'])

        raw = HN.bm25_scores(q_tokens, index)
        if title_boost:
            qset = set(q_tokens)
            raw = [s * (1.0 + title_boost) if (s > 0 and qset & set(chunk_titles[i])) else s
                   for i, s in enumerate(raw)]
        bm25_ranked = HN.ranked_docs(raw, chunk_docids)

        if dup_demote:
            seen_source = set()
            demoted = []
            for d, s in bm25_ranked:
                src = doc_source.get(d, '')
                if src and src in seen_source:
                    demoted.append((d, s * (1.0 - dup_demote)))
                else:
                    demoted.append((d, s))
                    if src:
                        seen_source.add(src)
            bm25_ranked = sorted(demoted, key=lambda kv: (-kv[1], kv[0]))

        paths = {'bm25': bm25_ranked}
        if q_vec is not None and chunk_vecs is not None:
            dense_ranked = HN.ranked_docs(
                [HN.dot(q_vec, v) if v is not None else float('-inf') for v in chunk_vecs],
                chunk_docids)
            paths['dense'] = dense_ranked
            paths['hybrid'] = HN.hybrid_scores(HN.minmax_map(dense_ranked),
                                               HN.minmax_map(bm25_ranked), dense_weight)

        traps = [t['doc_id'] for t in _TRAP_INDEX.get(qid, [])]
        for path, ranked in paths.items():
            norm = HN.minmax_map(ranked)
            gold_best, trap_best = HN.best_gold_and_traps(norm, ranked, gold_ids, traps)
            out_rows.append({
                'qid': qid, 'path': path,
                'mrr10_rank': _first_gold_rank(ranked, gold_ids),
                'margin': HN.margin(gold_best, trap_best),
                'confused@10': HN.confusion_at_k(traps, ranked, gold_ids, 10),
            })
    return out_rows


def _first_gold_rank(ranked, gold_ids):
    for i, (d, _s) in enumerate(ranked):
        if d in gold_ids:
            return i
    return None


_TRAP_INDEX = {}


def cand_summary(rows, path):
    sel = [r for r in rows if r['path'] == path]
    margins = [r['margin'] for r in sel if r['margin'] is not None]
    mrrs = [1.0 / (r['mrr10_rank'] + 1) if (r['mrr10_rank'] is not None and r['mrr10_rank'] < 10)
            else 0.0 for r in sel]
    return {'n': len(sel),
            'mrr@10': sum(mrrs) / len(mrrs) if mrrs else None,
            'margin_mean': sum(margins) / len(margins) if margins else None,
            'margin_p10': HN.percentile(margins, 0.10) if margins else None,
            'confusion@10': (sum(1 for r in sel if r['confused@10']) / len(sel)) if sel else None}


def pick_best(cand_rows):
    """Objective: maximize hybrid margin_mean, then minimize confusion@10."""
    def key(item):
        s = item['summary']['hybrid']
        return (-(s['margin_mean'] if s['margin_mean'] is not None else -1e9),
                s['confusion@10'] if s['confusion@10'] is not None else 1.0)
    return min(cand_rows, key=key)


# ---------- report ----------

def fmt(x, digits=4):
    return '-' if x is None else f'{x:.{digits}f}'


def build_report(stats, table, mrr_table, tuning_rows, best_cand, cfg):
    L = []
    L.append('# Hard-negative evaluation report')
    L.append('')
    L.append(f"- questions: {stats['questions']}  documents: {stats['documents']}  chunks: {stats['chunks']}")
    L.append(f"- traps mined: {stats['traps_total']}  (mean {stats['traps_per_question_mean']:.2f}/question)")
    L.append(f"- dense cache: {stats['dense_cache_hits']} hits / {stats['dense_cache_misses']} misses "
             f"(embedding API calls: {stats['embedding_api_calls']}, cost USD {stats['embedding_cost_usd']})")
    L.append(f"- dense provider: `{cfg['dense']['provider']}` epoch `{cfg['dense']['cache_epoch']}`")
    L.append('')
    L.append('## Path comparison (margin = best gold score - best trap score, min-max normalized)')
    L.append('')
    L.append('| path | n | MRR@10 | margin mean | margin p10 | confusion@5 | confusion@10 | gold miss top10 |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for path in ('bm25', 'dense', 'hybrid'):
        t = table.get(path)
        if t is None:
            continue
        L.append(f"| {path} | {t['n']} | {fmt(mrr_table.get(path))} | {fmt(t['margin_mean'])} | "
                 f"{fmt(t['margin_p10'])} | {fmt(t['confusion@5'])} | {fmt(t['confusion@10'])} | "
                 f"{t['gold_missing_top10']} |")
    L.append('')
    L.append('## W4 threshold candidates (offline rescore, proposal only - not applied)')
    L.append('')
    L.append('| candidate | dense_w | title_boost | dup_demote | hybrid MRR@10 | hybrid margin | hybrid p10 | hybrid confusion@10 |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for row in tuning_rows:
        c = row['candidate']
        s = row['summary'].get('hybrid', {})
        L.append(f"| {c['name']} | {c['dense_weight']} | {c['title_boost']} | {c['dup_demote']} | "
                 f"{fmt(s.get('mrr@10'))} | {fmt(s.get('margin_mean'))} | {fmt(s.get('margin_p10'))} | "
                 f"{fmt(s.get('confusion@10'))} |")
    L.append('')
    b = best_cand['candidate']
    L.append(f"**Recommended candidate: `{b['name']}`** "
             f"(dense_weight={b['dense_weight']}, title_boost={b['title_boost']}, "
             f"dup_demote={b['dup_demote']}) - see suggested_thresholds.json; apply requires a separate directive.")
    L.append('')
    L.append('## W6 alternatives review (one page)')
    L.append('')
    L.append('| alternative | est. cost | expected effect |')
    L.append('|---|---|---|')
    L.append('| (i) LLM judge filters false negatives | ~84q x 3 traps x ~1k tok ≈ $0.10-0.30/run (gpt-4o-mini class) | removes remaining near-dup traps the token-Jaccard rules miss; adds a live call + latency to eval pipeline |')
    L.append('| (ii) API rerank evaluated only on trap set | Cohere Rerank ~ $1-2 per 84q x top-20 | directly measures margin gain from a strong cross-encoder without touching product |')
    L.append('| (iii) 3090 local reranker trained on mined traps | GPU-hours + training pipeline upkeep | best long-term: free rerank scored by hard negatives, but needs trainer + ONNX export path |')
    L.append('')
    L.append('**Recommended: (ii)** - cheapest measurable answer on today\'s data; (iii) is the follow-up once the trap set proves stable across runs.')
    L.append('')
    L.append('## Notes')
    L.append('')
    L.append('- margin uses per-query min-max normalized scores of each path; p10 = 10th percentile (worst decile).')
    L.append('- confusion@k = share of questions where a mined trap outranks the best gold inside top-k (gold absent from top-k is counted as gold miss, not confusion).')
    L.append('- shadow path: `mined_shadow.jsonl` is appended only when `hard_negative.shadow.enabled=true` (default false) - hashes only, no raw queries.')
    L.append('')
    return '\n'.join(L)


def main(argv=None):
    cfg = HN.load_config(os.environ.get('HARD_NEGATIVE_CONFIG'))
    out_dir = ROOT / cfg['out']['dir']
    score_rows = load_jsonl(out_dir / 'scores.jsonl')
    runs = load_jsonl(out_dir / 'runs.jsonl')
    hn_rows = load_jsonl(out_dir / 'golden_hn.jsonl')
    stats = json.loads((out_dir / 'mine_stats.json').read_text(encoding='utf-8'))

    global _TRAP_INDEX
    _TRAP_INDEX = {r['qid']: r['traps'] for r in hn_rows}

    # MRR@10 / Recall per path via existing ir_metrics module
    metrics_mod = load_ir_metrics()
    golden = load_jsonl(ROOT / cfg['dataset']['dir'] / cfg['dataset']['golden'])
    res, _g = metrics_mod.per_query(runs, golden, [10])
    mrr_table = {}
    for path in ('bm25', 'dense', 'hybrid'):
        qs = res.get(path, {})
        vals = [qs[q]['mrr@10'] for q in qs]
        mrr_table[path] = sum(vals) / len(vals) if vals else None

    table = {p: path_metrics(score_rows, p) for p in ('bm25', 'dense', 'hybrid')}

    # W4 rescore
    chunks = load_jsonl(ROOT / cfg['dataset']['dir'] / cfg['dataset']['chunks'])
    docs = load_jsonl(ROOT / cfg['dataset']['dir'] / cfg['dataset']['documents'])
    doc_meta = {d['id']: d for d in docs}
    chunk_docids = [HN.doc_of_chunk(c) for c in chunks]
    chunk_tokens = [HN.tokenize(c.get('title', '') + ' ' + c.get('text', '')) for c in chunks]
    index = HN.bm25_index(chunk_tokens, cfg['bm25']['k1'], cfg['bm25']['b'])
    dc = cfg['dense']
    cache_dir = ROOT / dc['cache_dir']
    chunk_vecs = [HN.load_cached_vector(cache_dir, dc['provider'], dc['dimensions'],
                                        'document', dc['cache_epoch'], c['text'],
                                        dc['ollama_url'], dc['openai_base_url'])
                  for c in chunks]

    tuning_rows = []
    for cand in (cfg.get('tuning', {}).get('candidates') or [{'name': 'baseline',
                 'dense_weight': cfg['hybrid']['dense_weight'], 'title_boost': 0.0,
                 'dup_demote': 0.0}]):
        rows = rescore_candidate(cand, chunks, chunk_docids, chunk_tokens, index,
                                 doc_meta, chunk_vecs, golden, cfg)
        tuning_rows.append({'candidate': cand,
                            'summary': {p: cand_summary(rows, p)
                                        for p in ('bm25', 'dense', 'hybrid')}})

    best = pick_best(tuning_rows)
    report = build_report(stats, table, mrr_table, tuning_rows, best, cfg)
    (out_dir / 'REPORT.md').write_text(report, encoding='utf-8')
    (out_dir / 'metrics.json').write_text(json.dumps(
        {'table': table, 'mrr@10': mrr_table, 'stats': stats},
        ensure_ascii=False, indent=2), encoding='utf-8')
    (out_dir / 'tuning_results.json').write_text(json.dumps(
        tuning_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    (out_dir / 'suggested_thresholds.json').write_text(json.dumps(
        {'recommended': best['candidate'],
         'objective': cfg.get('tuning', {}).get('objective'),
         'applied': False, 'note': 'proposal only - product config untouched'},
        ensure_ascii=False, indent=2), encoding='utf-8')
    sys.stdout.buffer.write(report.encode('utf-8', errors='replace') + b'\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
