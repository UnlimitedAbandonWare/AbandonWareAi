# Embedding bakeoff

This is the reviewed repository integration of the user-supplied
`C:/Users/nninn/grokbot-tools/embed-kit/embed_bakeoff.py`. The external kit remains
unchanged. Reuse its `chunk_variants.py` and `rag-eval/ir_metrics.py`; the application
embedding beans, caching decorators, fingerprint rules, and vector stores are unchanged.

```powershell
python -B -m unittest discover -s tools/embed-bakeoff -p test_bakeoff.py -v
python -B tools/embed-bakeoff/bakeoff.py --chunks data/agent-handoff/codex-autonomy/embed-model-bakeoff-46f56928/chunks_1000_12.jsonl --golden data/agent-handoff/codex-autonomy/embed-model-bakeoff-46f56928/golden.jsonl --gold-doc --model openai:text-embedding-3-small --model openai:text-embedding-3-large --model gemini:gemini-embedding-001 --model ollama:qwen3-embedding:4b --model ollama:bge-m3 --model ollama:nomic-embed-text --dimensions 1536 --cache-epoch 20261011-pinned-inputs-v1 --max-api 6000 --out data/agent-handoff/codex-autonomy/embed-model-bakeoff-46f56928/baseline
```

Use existing process environment credentials. The tool never prints their values.
API budget counts input texts, with separate HTTP request counters. An HTTP
401/403/429 stops that provider for the run, including its later models; no retry.
The default local endpoint is port 11435. Pass OLLAMA_URL only for a verified lane.
`gemini:gemini-embedding-2` uses Google's documented asymmetric retrieval text
format. `gateway:provider/model` uses the Gateway catalog ID and existing
AI_GATEWAY_API_KEY; Cohere/Voyage document and query input types are explicit.
Gateway response cost and per-model tokens are recorded when present, without
entering the quality decision. Pin the catalog/date alongside each report.

Vectors must be finite, nonzero, complete, and dimensionally consistent. Documents
and queries from one model form an isolated index. Different model spaces are
never mixed, even if their dimensions match. Cloud `--dimensions` requests an
explicit output size; local models retain native dimensions. Their scores are
comparisons between separate indexes, not evidence of fallback compatibility.

Cache keys include provider/model, endpoint, dimension, document/query task,
input, and the required `--cache-epoch`. Pin revisions/endpoint configuration and
change the epoch when either changes. Both query and document embeddings cache.
Latency includes cache lookup or embedding plus in-memory exhaustive ranking.
Warm-cache latency is not provider latency. Float32 bytes describe vector payload
only; index overhead and measured billing remain unknown (`cost_usd=null`).
Raw Ollama runs omit model-specific retrieval instructions, and Qwen retains its
native dimension rather than the application's Matryoshka slice. These local
results are unoptimized exploratory baselines, not production quality rankings.

Golden JSONL accepts q/query plus gold/relevant/relevant_doc_ids. ID membership is
checked before calls. `--gold-doc` uses explicit doc metadata and deduplicates
document rankings. These are document-level metrics, not chunk-level judgments.
Use only approved public/synthetic text for external providers.

The reused chunk generator is a Python fixed-character-window experiment. It is
not the production Java UTF-16 semantic-boundary splitter. The 500/1000/2000 size,
0/15% overlap and prefix sweep therefore remains exploratory.

Source versions checked 2026-10-11: Java 17, Boot 3.3.4, LangChain4j 1.0.1;
Ollama live 0.32.13. Official API contracts:
[Ollama](https://docs.ollama.com/api/embed),
[OpenAI](https://developers.openai.com/api/reference/resources/embeddings/methods/create),
[Gemini](https://ai.google.dev/gemini-api/docs/embeddings).

Quality chooses the API candidate; cost is recorded separately. Reports always
say EVIDENCE_NEEDED until an independent production evaluation and E1 shadow
100-document validation exist. Then E1 must bind provider/model/dimension and
new index namespace in one switch, preserve the old index, and supply rollback.
