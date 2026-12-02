#!/usr/bin/env python3
"""Adapted from the user-supplied embed-kit: isolated vectors, no vector-store writes."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

CALLS = {'api': 0}
DIMENSIONS, TASK, EPOCH, METRICS = 0, 'document', '', None


class Stop(Exception):
    pass


def post(url, body, headers):
    request = urllib.request.Request(url, json.dumps(body).encode(),
                                    {'Content-Type': 'application/json', **headers})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise Stop('http_' + str(error.code)) from None


def embed(prov, texts, cap):
    kind, model = prov.split(':', 1)
    if kind not in ('ollama', 'openai', 'gemini', 'gateway'):
        raise Stop('unknown_provider')
    if kind != 'ollama':
        if CALLS['api'] + len(texts) > cap:
            raise Stop('api_cap_reached')
        key_name = {'openai': 'OPENAI_API_KEY', 'gemini': 'GEMINI_API_KEY',
                    'gateway': 'AI_GATEWAY_API_KEY'}[kind]
        if not os.environ.get(key_name):
            raise Stop('provider_key_missing')
        CALLS['api'] += len(texts)
    CALLS[prov] = CALLS.get(prov, 0) + 1
    if kind == 'ollama':
        url = os.environ.get('OLLAMA_URL', 'http://127.0.0.1:11435') + '/api/embed'
        return post(url, {'model': model, 'input': texts, 'truncate': False}, {})['embeddings']
    if kind in ('openai', 'gateway'):
        body = {'model': model, 'input': texts, 'encoding_format': 'float'}
        if DIMENSIONS:
            body['dimensions'] = DIMENSIONS
        url = (os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1')
               if kind == 'openai' else 'https://ai-gateway.vercel.sh/v1') + '/embeddings'
        if kind == 'gateway' and model.startswith('cohere/'):
            body['providerOptions'] = {'cohere': {'inputType': 'search_query' if TASK == 'query' else 'search_document'}}
        if kind == 'gateway' and model.startswith('voyage/'):
            body['providerOptions'] = {'voyage': {'inputType': 'query' if TASK == 'query' else 'document'}}
        result = post(url, body, {'Authorization': 'Bearer ' + os.environ[key_name]})
        tokens = result.get('usage', {}).get('total_tokens')
        if tokens is not None:
            CALLS[prov + ':tokens'] = CALLS.get(prov + ':tokens', 0) + tokens
        cost = result.get('providerMetadata', {}).get('gateway', {}).get('cost')
        if cost is not None and math.isfinite(float(cost)) and float(cost) >= 0:
            CALLS[prov + ':cost_usd'] = CALLS.get(prov + ':cost_usd', 0) + float(cost)
        if sorted(row['index'] for row in result['data']) != list(range(len(texts))):
            raise Stop('response_indices_invalid')
        return [row['embedding'] for row in sorted(result['data'], key=lambda row: row['index'])]
    if model == 'gemini-embedding-2':
        texts = [('task: search result | query: ' if TASK == 'query' else 'title: none | text: ') + text for text in texts]
    requests = [{'model': 'models/' + model, 'content': {'parts': [{'text': text}]}} for text in texts]
    for request in requests:
        if DIMENSIONS:
            request['outputDimensionality'] = DIMENSIONS
        if model == 'gemini-embedding-001':
            request['taskType'] = 'RETRIEVAL_QUERY' if TASK == 'query' else 'RETRIEVAL_DOCUMENT'
    url = 'https://generativelanguage.googleapis.com/v1beta/models/' + model + ':batchEmbedContents'
    return [row['values'] for row in post(url, {'requests': requests},
                                        {'x-goog-api-key': os.environ[key_name]})['embeddings']]


def norm(vector):
    if not isinstance(vector, list) or not vector or any(type(x) not in (int, float) or not math.isfinite(x) for x in vector):
        raise Stop('invalid_vector')
    length = math.sqrt(sum(x * x for x in vector))
    if not math.isfinite(length) or length == 0:
        raise Stop('invalid_vector_norm')
    return [x / length for x in vector]


def cached(prov, texts, cache, cap, bs=32):
    out, todo = [None] * len(texts), []
    for index, text in enumerate(texts):
        identity = json.dumps(['v2', prov, DIMENSIONS, TASK, EPOCH, text,
                               os.environ.get('OLLAMA_URL', 'http://127.0.0.1:11435'),
                               os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1')])
        path = Path(cache) / (hashlib.sha256(identity.encode()).hexdigest() + '.json') if cache else None
        if path and path.exists():
            out[index] = norm(json.loads(path.read_text(encoding='utf-8')))
        else:
            todo.append((index, text, path))
    for start in range(0, len(todo), bs):
        part = todo[start:start + bs]
        vectors = embed(prov, [text for _, text, _ in part], cap)
        if not isinstance(vectors, list) or len(vectors) != len(part):
            raise Stop('response_cardinality_mismatch')
        vectors = [norm(vector) for vector in vectors]
        if len({len(vector) for vector in vectors}) != 1:
            raise Stop('dimension_mismatch')
        for (index, _, path), vector in zip(part, vectors):
            out[index] = vector
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(vector, allow_nan=False), encoding='utf-8')
    if not out or len({len(vector) for vector in out}) != 1:
        raise Stop('dimension_mismatch')
    if DIMENSIONS and not prov.startswith('ollama:') and len(out[0]) != DIMENSIONS:
        raise Stop('requested_dimension_mismatch')
    return out


def metrics(ranked, gold):
    ranked = list(dict.fromkeys(ranked))
    return {'r@5': METRICS.recall_at_k(ranked, gold, 5), 'r@10': METRICS.recall_at_k(ranked, gold, 10),
            'mrr@10': METRICS.mrr_at_k(ranked, gold, 10), 'ndcg@10': METRICS.ndcg_at_k(ranked, gold, 10)}


def is_ko(text):
    return any('\uac00' <= char <= '\ud7a3' for char in text)


def main():
    global METRICS, DIMENSIONS, TASK, EPOCH
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('chunks', 'golden'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--model', action='append', required=True)
    parser.add_argument('--max-api', type=int, default=6000)
    parser.add_argument('--cache', default='var/embed-bakeoff-cache')
    parser.add_argument('--prefix-title', action='store_true')
    parser.add_argument('--gold-doc', action='store_true')
    parser.add_argument('--metrics-path', default=str(Path.home() / 'grokbot-tools/rag-eval/ir_metrics.py'))
    parser.add_argument('--dimensions', type=int, default=0)
    parser.add_argument('--cache-epoch', required=True)
    parser.add_argument('--out', required=True, type=Path)
    options = parser.parse_args()
    if not 0 <= options.max_api <= 6000 or options.dimensions < 0:
        parser.error('invalid_budget_or_dimension')
    spec = importlib.util.spec_from_file_location('ir_metrics', options.metrics_path)
    METRICS = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(METRICS)
    DIMENSIONS, EPOCH = options.dimensions, options.cache_epoch
    chunks = [json.loads(line) for line in options.chunks.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    golden = [json.loads(line) for line in options.golden.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if not chunks or len(chunks) > 1500 or not golden:
        parser.error('empty_or_oversized_dataset')
    ids = [chunk['id'] for chunk in chunks]
    texts = [((chunk.get('title', '') + '\n') if options.prefix_title else '') + chunk['text'] for chunk in chunks]
    if len(set(ids)) != len(ids) or any(not isinstance(text, str) or not text.strip() for text in texts):
        parser.error('invalid_chunks')
    universe = {chunk.get('doc', chunk['id'].rsplit('#', 1)[0]) if options.gold_doc else chunk['id'] for chunk in chunks}
    for row in golden:
        row['q'] = row.get('q') or row.get('query')
        row['gold'] = row.get('gold') or row.get('relevant') or row.get('relevant_doc_ids')
        if not isinstance(row['q'], str) or not row['q'].strip() or not isinstance(row['gold'], list) or not row['gold'] or not set(row['gold']) <= universe:
            parser.error('invalid_golden_or_corpus_ids')
    results, stopped_providers = {}, set()
    for prov in options.model:
        if prov.split(':', 1)[0] in stopped_providers:
            results[prov] = {'stopped': 'provider_already_stopped'}
            continue
        try:
            TASK, started = 'document', time.perf_counter()
            documents = cached(prov, texts, options.cache, options.max_api)
            index_s = time.perf_counter() - started
            rows, latency = {'all': [], 'ko': [], 'en': []}, []
            for row in golden:
                TASK, started = 'query', time.perf_counter()
                query = cached(prov, [row['q']], options.cache, options.max_api)[0]
                if len(query) != len(documents[0]):
                    raise Stop('query_index_dimension_mismatch')
                order = sorted(range(len(documents)), key=lambda i: -sum(x * y for x, y in zip(query, documents[i])))
                ranked = [chunks[i].get('doc', ids[i].rsplit('#', 1)[0]) if options.gold_doc else ids[i] for i in order]
                latency.append((time.perf_counter() - started) * 1000)
                score = metrics(ranked, row['gold'])
                rows['all'].append(score)
                rows['ko' if is_ko(row['q']) else 'en'].append(score)
            results[prov] = {group: {key: sum(score[key] for score in scores) / len(scores) for key in scores[0]} if scores else None for group, scores in rows.items()}
            results[prov].update(dim=len(documents[0]), index_s=index_s, index_s_per_1000=index_s * 1000 / len(chunks),
                                 vector_float32_bytes=len(documents) * len(documents[0]) * 4,
                                 cost_usd=CALLS.get(prov + ':cost_usd'), input_tokens=CALLS.get(prov + ':tokens'),
                                 q_p50_ms=METRICS.percentile(latency, .5), q_p95_ms=METRICS.percentile(latency, .95))
        except (Stop, urllib.error.URLError, KeyError, ValueError, TypeError) as error:
            results[prov] = {'stopped': str(error) if isinstance(error, Stop) else type(error).__name__}
            if str(error) in ('http_401', 'http_403', 'http_429'):
                stopped_providers.add(prov.split(':', 1)[0])
        print(prov, results[prov], flush=True)
    report = {'res': results, 'calls': CALLS, 'api_calls': CALLS['api'], 'chunks': len(chunks), 'golden': len(golden),
              'prefix_title': options.prefix_title, 'decision': 'EVIDENCE_NEEDED', 'production_writes': 0,
              'latency_scope': 'cache_lookup_or_embedding_plus_memory_rank',
              'input_sha256': {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (options.chunks, options.golden)}}
    options.out.mkdir(parents=True, exist_ok=True)
    target = options.out / ('RESULTS_' + time.strftime('%Y%m%d-%H%M%S') + '.json')
    target.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    print('RESULTS', str(target), 'api_calls', CALLS['api'])
    return 2 if any('stopped' in result for result in results.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
