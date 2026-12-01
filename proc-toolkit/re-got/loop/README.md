# re-got loop

Python 3.11 stdlib orchestrator; interface: `../_contract/CONTRACT.md`.
Run from the repository root:
```
python -B proc-toolkit/re-got/loop/re_got.py --case crash --run example --out proc-toolkit/re-got/loop/artifacts/example
python -B proc-toolkit/re-got/loop/re_got.py --fixture input.json --overlay overlay.json --run custom --out proc-toolkit/re-got/loop/artifacts/custom
python -B -m unittest discover -s proc-toolkit/re-got/loop/tests -p "test_*.py"
```
Source choices: `--case crash|zombie|timeout|permission|schema`, `--fixture`, or `--live`.
Required: `--run`, `--out`. Optional: `--overlay` with fixture, `--attempt N`, `--execute`.
Exit codes: PASS 0; internal error 1; RETRY 2; PROMOTE 3; ABANDON 4.
`--execute` enables runner execution/real queue use; it is never used by tests.
Without it, runner specs carry `dry_run: true`, and enqueue gets `--dry-run`
plus an explicit private queue/outbox beneath `--out`.

Reused: contract paths, base fixtures and overlays, sibling CLI entry points via
importlib (`main(argv)`), or their Python CLI if no argv-compatible main exists.
Missing components use local fixture classification, graph, judge, empty RAG,
breadcrumb, runner-plan, and outbox fallbacks. No expected verdict labels are read.
`run.json` has the contract's seven keys; `breadcrumb.diagnostics` contains
`missing:<contract module path>` and sanitized failure reason codes.
`rag_hits` is the hit count; full hits are in `rag.json`.
`next_spec` is the selected runner spec, or null when no runner is selected.
Context concatenates all six probe JSON files, graph JSON, and RAG JSON.
Breadcrumb budget is 60000 characters; compaction starts at 80 percent.
Raw context storage is explicitly scoped to `<out>/store`, including dry runs.
Missing live probes report unavailable evidence as schema; no live success is inferred.
Missing executors in execute mode are blocked; no local fallback launches an agent.

BLOCKED: none
