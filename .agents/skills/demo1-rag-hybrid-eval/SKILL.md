---
name: demo1-rag-hybrid-eval
description: "Use to measure dense vs BM25 vs hybrid RRF retrieval with a golden set · 하이브리드 평가"
# Use to measure dense vs BM25 vs hybrid RRF retrieval with a golden set.
---
# demo1-rag-hybrid-eval

## When to use
- Brief PASTE_CODEX_rag-hybrid-eval-demo_* or any "is dense enough / add BM25 / new embedding API?" question.
- Interview demo verification of /chat with multiple headless sessions.

## Steps
1. Read C:\Users\nninn\grokbot-tools\rag-eval\retrieval_path_map.md (main /chat has NO BM25 leg; Pinecone dense + web + KG via WeightedReciprocalRankFuser).
2. Build golden set per golden_builder.md (schema: golden_template.jsonl). <30 rows -> HOLD comparison.
3. Produce runs JSONL {qid, config, ranked_doc_ids, latency_ms} for A dense / B BM25 / C RRF / D tuned / E +rerank.
4. Score: `python -B C:\Users\nninn\grokbot-tools\rag-eval\ir_metrics.py --runs runs.jsonl --golden golden.jsonl --baseline A --candidate C --out-md EVAL.md --out-json EVAL.json`
5. Top model: `python -B C:\Users\nninn\grokbot-tools\rag-eval\models_probe.py` -> models_snapshot.json `top_model`.
6. Demo: follow demo_session_runner.md (reuse npx-cache Playwright + ms-playwright chromium-1229; 8 Korean interview questions).

## Decision rule
Adopt candidate only if Recall@10 +5pp OR MRR@10 +0.05 over baseline (ir_metrics prints DECISION). New embedding/rerank API: proposal only, never buy or issue keys.

## Forbidden
- push/commit/reset/stash/clean; printing .env, keys, tokens; paid key issuance.
- Retrying 401/403/429; exceeding brief budgets (LLM 60 /chat calls, public 3).
- Editing grokbot-tools\rag-eval from product tasks (helper area); touching Caddy, DB schema, Nova Focus.
