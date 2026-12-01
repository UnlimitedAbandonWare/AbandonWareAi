# RAG ranking evaluation and bounded /chat demo

This tool measures exported rankings. It does not create a second retriever,
read application history, connect to a database, embed documents, or call an LLM.

The checked-in corpus is three existing **synthetic** interview fixtures. Its six
questions are document-grounded interface examples. `replay.json` contains
**declared example rankings**, not results returned by dense/BM25 retrieval.
The replay checks metric arithmetic and report generation; its scores cannot
support a production quality improvement or default change.

```powershell
python -B -m unittest discover -s tools/rag-eval -p test_evaluate.py -v
python -B tools/rag-eval/evaluate.py --golden tools/rag-eval/golden.json --runs tools/rag-eval/replay.json --baseline dense --current-dense-weight 0.5 --out data/agent-handoff/rag-eval-replay.json
```

For a real comparison, supply independently judged questions and actual ordered
document IDs from the existing retrievers on the same frozen corpus. Relevance
keys must use the exact exported document ID granularity (document vs chunk).
`evidence` identifies the source passage for each judgment; `type` groups query
classes. Record `surface`, `capturedAt`, `corpusSha256`, `sourceSha256`, and
`datasetKind` in the ranking export's `provenance`. These are caller-supplied
provenance, not proof created by this evaluator.

Each export row must have `id`, `dense`, and `bm25` arrays. Missing results are an
input error; an explicitly empty array is a measured miss. Reranker E is measured
only when every query supplies `reranked`; those IDs must belong to the candidate
union. The exporter must additionally prove the actual parent candidate window
and reranker configuration. Union membership alone does not prove that lineage.
Optional `latencyMs` and `costUsd` maps use `dense`, `bm25`, `C_current_rrf`,
`D_rrf_0.3` through `D_rrf_0.7`, and `reranked` keys. Missing measurements remain
null, rather than becoming free calls or zero latency. `fusionMs` measures local
metric/fusion computation, not provider or end-to-end request latency.

The report compares dense, BM25, current weighted RRF, a 0.3–0.7 sweep, and the
optional current reranker using Recall@5/@10, MRR@10, nDCG@10, query types, and
measured p50/p95 latency/cost. RRF defaults to k=60 and preserves first encounter
order for ties. Only production-labeled sets of at least 30 questions can produce
a recommendation, and the improvement threshold is 0.05 Recall@10 or MRR@10.
**Sweep winners are always exploratory.** Calling the same rows `holdout` does
not make selecting a weight on them independent validation. A frozen weight
needs a separate, disjoint validation experiment before application adoption.
Even `RECOMMEND` does not change the application. New API adoption is not evaluated.

The current `/chat` path does not expose an independent BM25 ranking leg.
`UnifiedRagOrchestrator` has a separate optional legacy `Bm25Index` path;
`QueryTrace` provides vector/BM25/pool/fused/rerank stages for programmatic
inspection there. The 2026-10-11 local probe reported `missing_bm25Index`.
Do not treat positional weight names, metadata filters, or a separate API's
diagnostic count as proof of BM25 recall on `/chat`.

The browser smoke uses the existing model-selection and spend-policy helpers,
fresh non-persistent Edge contexts, synthetic prompts, and allowlisted metadata.
It exports no cookies, tokens, auth state, or response bodies. Screenshots and
reports go to this task's local journal directory and must not be committed.

```powershell
# Set NODE_PATH to the bundled runtime's dependencies/node/node_modules path.
node tools/rag-eval/browser_demo.cjs --sessions 1 --questions 3 --label dry-run
# --live sends bounded real requests; --public allows exactly one public send.
```

The tool is a four-question smoke, not the reference's six-to-ten-question
interview acceptance. A timeout, non-200 generation response, missing terminal
event, or model mismatch fails; missing request/trace correlation is NOT_PROVEN.
No saved administrator authentication is loaded. Full login/logout protection
is checked through the repository's isolated production-DAO browser verifier;
the primary runtime's PROTO_OPEN behavior is reported separately.

Applicable versions checked 2026-10-11: Java 17, Spring Boot 3.3.4, Spring
Security 6.3, LangChain4j 1.0.1, bundled Playwright 1.62.1. Official web references
are recorded with the task evidence; newer Pinecone Documents/BM25 API examples
were not transplanted into the current dense vector adapter.
