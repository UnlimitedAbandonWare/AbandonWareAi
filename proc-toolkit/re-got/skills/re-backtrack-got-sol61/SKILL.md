---
name: re-backtrack-got-sol61
description: "Backtrack process and port failures through the re-got decision graph; fan out with Devin and confirm with CLI-fixed SOL 6.2."
---
# Backtrack with GOT and SOL 6.2

Read `_contract/CONTRACT.md` as the interface SSOT. Resolve source paths below relative to `proc-toolkit/re-got`.
Treat command lines below as CONTRACT synopses: choose one parenthesized alternative and omit unused bracketed options.
Keep each call stateless: spec file in, result files and exit code out. Do not open a chat or reuse conversational state.
Keep GOT as a judge that DECIDES ONLY; assign execution to runners. Use Devin fan-out as 주력 and SOL 6.2 CLI as 확정.
Restrict writes to assigned, file-disjoint ownership. Allow at most 20 concurrent sessions; never reclaim a slot by killing a process.
Never read .env/.env.shared/.secrets/auth.json or print secrets. Never kill, suspend, or re-prioritize processes. Install no dependencies.
Use fixtures and dry-run only for verification; make no live model or paid API calls.

1. Collect the six probes: portscan, deadpid, restartloop, reportstate, logfail, load.
   Use `python -B probes/<name>/probe.py (--fixture <case.json> [--overlay <overlay.json>] | --live) --out <dir> [--timeout-ms 800]`.
   Require probe.json keys: `probe, ok, error_class, suspects, evidence, meta`; require meta `elapsed_ms, source`.
   Require each suspect's `pid, port, name, score, reason`. Preserve nulls and error classes; do not invent evidence.
   Treat handled findings as exit 0, probe-internal crash as exit 1, and malformed input as schema without traceback.
   Keep --live read-only and outside acceptance; honor timeouts without sleeping for a fixture's hang_ms.
2. Build the evidence graph with `python -B got/graph/graph.py --probes <dir containing <probe>/probe.json> --out graph.json [--attempt N]`.
   Require graph keys `run_id, attempt, nodes, edges, classes`; preserve node `id, kind` and edge `from, to, rel`.
3. Fill factual gaps with `python -B rag/fetch.py --query "<text>" --k 5 [--roots r1;r2] --out rag.json`.
   Require `query, hits` and hit keys `path, line, snippet, score`; use local BM25/TF-IDF evidence, not a model call.
   Search docs/ledgers/scoreboard and prior raw records; keep unresolved gaps explicit. Quote a semicolon-separated roots value in a real shell.
   Deny .env*, .secrets, auth.json, *.key, *.pem; enforce 512KB per file and 2000 files total.
4. Check context with `python -B breadcrumb/compact.py --run <run_id> --context <file> --budget-chars <int> [--store-root var/re-store] --out <dir>`.
   At len(context)/budget >= 0.80, preserve raw in `var/re-store/<run_id>/raw/<n>.txt` and write breadcrumb.md, <=40 lines.
   Retain goal, decisions, verdicts, open suspects, raw pointers; consume {"compacted":true,"usage":...}, otherwise {"compacted":false}.
   Resolve the default raw store from the repository root; use a temporary --store-root for tests.
5. Decide with `python -B got/breakgate/judge.py --graph graph.json --out verdict.json [--max-retry 1]`.
   Require verdict.json keys `verdict, score, reasons, primary_class, next`; require next `executor, why`.
   Accept only PASS|RETRY|PROMOTE|ABANDON and next.executor none|codex-sol61|devin-fanout|human.
   Exit codes: PASS 0, RETRY 2, PROMOTE 3, ABANDON 4, judge internal error 1.
   Apply priority permission > crash > zombie > timeout > schema; return PASS if classes are empty.
   Retry schema/timeout only while attempt < max_retry; otherwise ABANDON schema and PROMOTE timeout.
   PROMOTE crash/zombie for codex-sol61 confirmation; ABANDON permission with next.executor human. Never retry 401/403/429/access denied.
   Preserve score 1.0 for PASS; otherwise weight max suspect score by crash .9, zombie .8, permission .7, timeout .5, schema .3.
6. Confirm through `runners/codex/run_codex.py`, fixed to gpt-6.2-sol and effort ultra; never substitute another model.
   Require the runner's forced `runners/prehook/prehook.py` injection before any child sees a brief.
   Use the existing dispatcher with -Wait or bundled codex.exe with `exec --json -o <last_message> -m gpt-6.2-sol -c model_reasoning_effort="ultra" -C <workdir> -`.
   Keep Devin execution in `runners/devin/run_devin.py`; hand off spec files without inventing runner CLI flags absent from CONTRACT.
7. When no analyst slot remains, stage an external-agent fallback with `python -B fallback/enqueue.py --verdict verdict.json --graph graph.json --run <id> [--fanout N<=20] [--queue <path>] [--cap 20] [--dry-run]`.
   Use --assume-no-slot for a synthetic no-slot check and temporary --queue/--outbox destinations in tests; include --dry-run.
   Require [ANTI-STOP], Acceptance, @skill devin-cli-headless-spec, and verify: SOL 6.2 CLI in every staged brief.
   Keep fan-out <=20 and file-disjoint; preserve existing files with suffixes. Append the real queue only outside dry-run and with write authority.

Drive the full chain with `python -B loop/re_got.py (--case <name> | --fixture <f> [--overlay <o>] | --live) --run <id> --out <dir> [--attempt N] [--execute]`.
Omit --execute for verification: launch no Codex/Devin child and write no real queue. Require run.json `run_id, verdict, exit, probes, rag_hits, breadcrumb, next_spec` plus report.md; propagate judge exit.
Check the five fixture cases at attempt 0, max_retry 1: crash -> PROMOTE(3); zombie -> PROMOTE(3); timeout -> RETRY(2); permission -> ABANDON(4); schema -> RETRY(2).
Report evidence paths and exit codes; mark unrun runtime/model confirmation NOT_RUN rather than claiming a repair.
