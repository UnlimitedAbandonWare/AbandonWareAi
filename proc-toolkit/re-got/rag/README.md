# re-got rag-fetch

Offline Python 3.11 stdlib BM25; no network, model calls, or package installs.

Usage from the repo root:
```powershell
python -B proc-toolkit/re-got/rag/fetch.py --query "프로세스 종료 port" --k 5 --out proc-toolkit/re-got/rag/rag.json
python -B proc-toolkit/re-got/rag/fetch.py --query "restart" --k 5 --roots "docs/agents-rules;proc-toolkit/scores" --out proc-toolkit/re-got/rag/rag.json
```
From re-got, the contract command `python -B rag/fetch.py ...` also works.
Import `fetch.py` via importlib and call `search(query, k=5, roots=None)`.
Explicit roots are cwd-relative paths (iterable, Path, or semicolon string).
Omitted roots are repo-anchored, in CONTRACT order: docs/agents-rules,
proc-toolkit/scores, proc-toolkit/_shared, var/re-store.

JSON: `{"query":str,"hits":[{"path":str,"line":int,"snippet":str,"score":float}]}`.
Paths are absolute; lines are 1-based; snippets are at most 320 characters.
Top-k contains matching files only, sorted by descending BM25 then path.
Tokenization splits non-word characters, casefolds, and retains Hangul bigrams.
Skips .env*, .secrets, auth.json, *.key, *.pem (case-insensitive, all ancestors),
symlinks/junctions, unreadable, binary, and invalid UTF-8 files; never retries.
Limits: 512 KiB/file (inclusive), 2,000 unique eligible file reads total.
Missing roots and no matches produce an empty hits list; k=0 is supported.

Exit codes: 0 success (including empty); 1 internal/output error; 2 invalid CLI.
CONTRACT specifies no RAG-specific error exits; these use Python CLI conventions.
Reused by import: scripts/rag_eval/hard_negative_mine.py bm25_index/bm25_scores.
Its optional YAML/config/cache/CLI paths are never called; imports use stdlib.
Local tokenization and file traversal add the required Korean/safety behavior.
Draft re-backtrack-got-sol61 SKILL.md was absent; CONTRACT is the interface SSOT.
Goal tracking is unavailable: goal tools require a persistent thread.

Verification:
`python -B -m unittest discover -s proc-toolkit/re-got/rag/tests -p "test_*.py"`
Tests use temporary corpora inside this lane; logs: verification-{red,green}.log.
BLOCKED: none
