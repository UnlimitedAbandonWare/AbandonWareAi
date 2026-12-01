# Loop lane acceptance
RESULT: PASS
Ownership: all writes confined to proc-toolkit/re-got/loop/.
Implemented: six probes -> graph -> local RAG -> breadcrumb -> judge -> runner/fallback.
Sibling reuse: importlib main(argv), Python CLI fallback, then local missing-module fallback.
Missing component markers: run.json breadcrumb.diagnostics.
CLI: exact contract source choices, required flags, optional flags and seven run.json keys.
Dry-run safety: runner dry_run true; fallback dry-run with explicit private queue/outbox.
Breadcrumb: all six probe JSON files + graph + RAG, 60000 characters, 80% threshold.
Required unittest discovery: 23 tests, 0 failures, exit 0; test-results.log.
Fresh CLI results: crash PROMOTE(3), zombie PROMOTE(3), timeout RETRY(2), permission ABANDON(4), schema RETRY(2).
CLI evidence: artifacts/cli-summary.json and artifacts/cli/<case>/run.json + report.md.
RED -> GREEN: malformed input masked by healthy probes; import failure skipping sibling CLI.
README: <=40 lines. Python AST checks passed. Artifacts include pre-edit backups and hashes.
Contract deviations: none.
Live probes, live models, paid APIs, real queue writes, Git writes: NOT_RUN.
Goal lifecycle: NOT_RUN; get_goal and completion both rejected: persistent thread required.
Named skill: draft initially absent, subsequently read once when it landed; CONTRACT remained SSOT.
BLOCKED: none
NEXT: none; acceptance complete.
