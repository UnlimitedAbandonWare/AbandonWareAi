"""Measure exported retriever doc-ID rankings, without replacing any retriever.

The input must contain actual, same-corpus dense and BM25 rankings. Empty
rankings are measured misses; missing rankings are evidence errors. No network,
embedding, database, or LLM calls. Reports omit query and document bodies.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import time


def unique(ids):
    if not isinstance(ids, list) or any(not isinstance(x, str) or not x for x in ids):
        raise ValueError('invalid_document_ids')
    return list(dict.fromkeys(ids))


def metrics(ids, relevance):
    ids = unique(ids)
    if not relevance or any(not isinstance(v, (int, float)) or
                            not math.isfinite(v) or v <= 0 for v in relevance.values()):
        raise ValueError('invalid_judgments')
    relevant = set(relevance)
    dcg = sum((2 ** relevance.get(doc, 0) - 1) / math.log2(i + 2)
              for i, doc in enumerate(ids[:10]))
    ideal = sum((2 ** grade - 1) / math.log2(i + 2)
                for i, grade in enumerate(sorted(relevance.values(), reverse=True)[:10]))
    return {'recall5': len(set(ids[:5]) & relevant) / len(relevant),
            'recall10': len(set(ids[:10]) & relevant) / len(relevant),
            'mrr10': next((1 / (i + 1) for i, doc in enumerate(ids[:10]) if doc in relevant), 0),
            'ndcg10': dcg / ideal}


def rrf(dense, lexical, dense_weight, k):
    if not math.isfinite(dense_weight) or not 0 <= dense_weight <= 1 or k < 1:
        raise ValueError('invalid_rrf_parameters')
    scores = {}
    for ids, weight in ((dense, dense_weight), (lexical, 1 - dense_weight)):
        if weight == 0:
            continue
        for rank, doc in enumerate(unique(ids), 1):
            scores[doc] = scores.get(doc, 0) + weight / (k + rank)
    # Python stable sort preserves first encounter for tied scores.
    return sorted(scores, key=lambda doc: -scores[doc])


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    return values[max(0, math.ceil(len(values) * p) - 1)]


def summarize(rows):
    result = {name: statistics.mean(r[name] for r in rows)
              for name in ('recall5', 'recall10', 'mrr10', 'ndcg10')}
    result['queries'] = len(rows)
    for key in ('latencyMs', 'fusionMs'):
        vals = [r[key] for r in rows if r.get(key) is not None]
        result[key] = {'p50': percentile(vals, .5), 'p95': percentile(vals, .95),
                       'observedQueries': len(vals)}
    costs = [r['costUsd'] for r in rows if r.get('costUsd') is not None]
    result['costUsd'] = sum(costs) if len(costs) == len(rows) else None
    return result


def measured(run, field, config):
    value = run.get(field, {}).get(config)
    if value is not None and (not isinstance(value, (int, float)) or
                              not math.isfinite(value) or value < 0):
        raise ValueError('invalid_measurement')
    return value


def evaluate(golden, runs, baseline, current_weight, k, dataset_kind):
    if not golden or dataset_kind not in ('production', 'synthetic'):
        raise ValueError('empty_or_invalid_dataset')
    by_id = {r['id']: r for r in runs}
    if len(by_id) != len(runs) or len({q['id'] for q in golden}) != len(golden):
        raise ValueError('duplicate_query_id')
    configurations = {'A_dense': None, 'B_bm25': None, 'C_current_rrf': current_weight}
    configurations.update({f'D_rrf_{w:.1f}': w for w in (.3, .4, .5, .6, .7)})
    if all('reranked' in by_id.get(q['id'], {}) for q in golden):
        configurations['E_current_rrf_reranked'] = None
    baseline_name = {'dense': 'A_dense', 'bm25': 'B_bm25', 'rrf': 'C_current_rrf',
                     'reranked': 'E_current_rrf_reranked'}.get(baseline)
    if baseline_name not in configurations:
        raise ValueError('unmeasured_baseline')
    collected = {name: [] for name in configurations}
    for q in golden:
        if not q.get('evidence') or not q.get('type'):
            raise ValueError('judgment_evidence_missing')
        run = by_id.get(q['id'])
        if run is None or 'dense' not in run or 'bm25' not in run:
            raise ValueError('missing_run:' + q['id'])
        dense, bm25 = unique(run['dense']), unique(run['bm25'])
        if 'reranked' in run and not set(unique(run['reranked'])) <= set(dense + bm25):
            raise ValueError('rerank_membership')
        for name, weight in configurations.items():
            started = time.perf_counter()
            if name == 'A_dense':
                ids, measurement = dense, 'dense'
            elif name == 'B_bm25':
                ids, measurement = bm25, 'bm25'
            elif name.startswith('E_'):
                ids, measurement = unique(run['reranked']), 'reranked'
            else:
                ids, measurement = rrf(dense, bm25, weight, k), name
            row = metrics(ids, q['relevance'])
            row.update(type=q['type'], latencyMs=measured(run, 'latencyMs', measurement),
                       costUsd=measured(run, 'costUsd', measurement),
                       fusionMs=(time.perf_counter() - started) * 1000)
            collected[name].append(row)
    configs = {}
    for name, rows in collected.items():
        configs[name] = {'all': summarize(rows), 'byType': {
            category: summarize([r for r in rows if r['type'] == category])
            for category in sorted({r['type'] for r in rows})}}
    winner = max(configs, key=lambda name: (configs[name]['all']['mrr10'],
                                           configs[name]['all']['recall10']))
    current, best = configs[baseline_name]['all'], configs[winner]['all']
    delta_recall, delta_mrr = best['recall10'] - current['recall10'], best['mrr10'] - current['mrr10']
    enough = dataset_kind == 'production' and len(golden) >= 30
    # Selecting a weight on these rows also tunes on them, even if called holdout.
    holdout = all(r.get('split') == 'holdout' for r in runs)
    adopt = enough and not winner.startswith('D_') and (
        delta_recall >= .05 - 1e-12 or delta_mrr >= .05 - 1e-12)
    return {'schemaVersion': 'demo1.rag-eval.v1', 'datasetKind': dataset_kind,
            'queryCount': len(golden), 'baseline': baseline_name, 'winner': winner,
            'deltaRecall10': delta_recall, 'deltaMrr10': delta_mrr, 'rrfK': k,
            'adopt': adopt, 'decision': ('RECOMMEND' if adopt else 'KEEP_CURRENT')
            if enough else 'EVIDENCE_NEEDED', 'configs': configs,
            'sweepHoldoutObserved': holdout,
            'sweepDecision': 'EXPLORATORY_ONLY',
            'reranker': 'MEASURED' if 'E_current_rrf_reranked' in configs else 'NOT_RUN',
            'newApiDecision': 'NOT_EVALUATED', 'providerCallsByEvaluator': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--golden', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--baseline', choices=['dense', 'bm25', 'rrf', 'reranked'], required=True)
    parser.add_argument('--current-dense-weight', type=float, required=True)
    parser.add_argument('--k', type=int, default=60)
    args = parser.parse_args()
    try:
        gold, export = json.loads(args.golden.read_text(encoding='utf-8-sig')), json.loads(
            args.runs.read_text(encoding='utf-8-sig'))
        provenance = export['provenance']
        required = ('surface', 'capturedAt', 'corpusSha256', 'sourceSha256')
        if any(not provenance.get(key) for key in required):
            raise ValueError('incomplete_provenance')
        if gold['corpusSha256'] != provenance['corpusSha256']:
            raise ValueError('corpus_mismatch')
        report = evaluate(gold['queries'], export['runs'], args.baseline,
                          args.current_dense_weight, args.k, provenance['datasetKind'])
        report['provenance'] = provenance
        report['inputSha256'] = {str(path.name): hashlib.sha256(path.read_bytes()).hexdigest()
                                  for path in (args.golden, args.runs)}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({key: report[key] for key in ('decision', 'queryCount', 'winner', 'adopt')}))
        return 0
    except (ValueError, KeyError, TypeError, OverflowError) as error:
        print(json.dumps({'decision': 'EVIDENCE_NEEDED', 'reason': str(error)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
