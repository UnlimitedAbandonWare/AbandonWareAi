---
name: devin-cli-headless-spec
description: "Dispatch stateless, file-disjoint Devin fan-out specs with forced prehook injection and require CLI-fixed SOL 6.2 confirmation."
---
# Dispatch a headless Devin spec

Read `_contract/CONTRACT.md`; resolve re-got source paths relative to `proc-toolkit/re-got`.
Use spec-in/result-and-exit-out calls only. Keep GOT deciding only, Devin fan-out as 주력, and SOL 6.2 CLI as 확정.
Keep model/API verification dry-run only. Read no secrets, install no packages, and never kill, suspend, or re-prioritize processes.
Partition files before fan-out; permit up to 20 sessions only when their write targets are disjoint. Keep one owner per file.

1. Write one spec.json per child with exactly the contracted input fields; choose brief text OR brief_path.
   Use `{"id":"<id>","runner":"devin","brief_path":"<brief.txt>","workdir":"<repo>","timeout_s":90,"dry_run":true,"out_dir":"<out_dir>","cap":20}`.
   Substitute `brief` for `brief_path` when supplying inline text; keep timeout_s an integer and dry_run a boolean.
   Include bounded ownership, Acceptance, evidence destinations, [ANTI-STOP], and verify: SOL 6.2 CLI in the brief text.
   Deliver the spec to `runners/devin/run_devin.py` through the caller integration; CONTRACT does not specify runner wrapper argument spellings.
   Use the contracted orchestration CLI below when a command-line entry point is needed; do not invent runner options.
2. Force `runners/prehook/prehook.py` before the child sees any brief.
   Use the synopsis `python -B runners/prehook/prehook.py --in brief.txt --out final.txt --runner codex|devin`; choose one runner value.
   Require the idempotent marker `## re-got prehook`, stateless/no-secrets/no-kill rules, and the exit/result contract.
   Inject no-retry on 401/403/429 and the [AWX][api-spend] tag line; reuse the existing dispatch preamble when present.
3. Count live devin.exe roots containing --prompt-file before starting a child; compare against cap, never exceeding 20.
   At count >= cap, emit status cap_full with exit 2; keep all running processes intact and route to fallback.
   Use devin.exe with `--prompt-file <final.txt>`, swe-2-max, and accept-edits; do not use -p.
   Honor timeout_s; report timeout without claiming completion or killing a session.
4. Require result.json and result.md (<=30 lines) beneath out_dir on each runner call.
   Require result.json keys `id, runner, status, exit_code, model, effort, cmd, elapsed_ms, error_class, last_message_path`.
   Accept status only ok|fail|timeout|dry_run|cap_full|blocked; preserve null error_class/last_message_path where appropriate.
   Require error_class null or crash|zombie|timeout|permission|schema, an integer exit_code/elapsed_ms, and a redacted cmd array.
   Exit: 0 ok/dry_run, 2 child failed/blocked/cap_full, 3 timeout, 1 internal.
   Distinguish runner exit 3 (timeout) from judge exit 3 (PROMOTE); read the producing component's JSON.
5. Fill missing facts through `rag/fetch.py`; use local evidence with query/hits and path/line/snippet/score, never fabricated findings.
   Check `breadcrumb/compact.py` before context reaches its limit; at >=80%, preserve raw in `var/re-store/<run_id>/raw/<n>.txt`.
   Keep breadcrumb.md <=40 lines with goal, decisions, verdicts, open suspects and raw pointers; use a temporary store in tests.
6. When no analyst slot is available, use `fallback/enqueue.py` to stage external Devin briefs with verify: SOL 6.2 CLI.
   Use the synopsis `python -B fallback/enqueue.py --verdict verdict.json --graph graph.json --run <id> [--fanout N<=20] [--queue <path>] [--cap 20] [--dry-run]`.
   Omit unused bracketed options; select --dry-run and temporary --queue/--outbox in tests; use --assume-no-slot to simulate exhaustion.
   Preserve [ANTI-STOP], Acceptance, @skill devin-cli-headless-spec; suffix existing filenames rather than overwriting them.
   Never append the real queue during dry-run or outside assigned write authority; never treat queued work as completed analysis.
7. Send confirmation through `runners/codex/run_codex.py` with model gpt-6.2-sol and effort ultra fixed by CLI.
   Apply the same prehook; use the existing dispatcher -Wait or bundled codex.exe with `exec --json -o <last_message> -m gpt-6.2-sol -c model_reasoning_effort="ultra" -C <workdir> -`.
   Require fresh SOL 6.2 result evidence for confirmation; mark execution/model checks NOT_RUN when only a dry-run was performed.

Use the full-chain synopsis `python -B loop/re_got.py (--case <name> | --fixture <f> [--overlay <o>] | --live) --run <id> --out <dir> [--attempt N] [--execute]`.
Choose one input alternative and omit --execute for tests; launch no real agent and write no real queue.
Consume `got/breakgate/judge.py` verdict.json `verdict, score, reasons, primary_class, next`, with next.executor and next.why.
Exit codes: PASS 0, RETRY 2, PROMOTE 3, ABANDON 4, judge internal error 1.
Apply permission > crash > zombie > timeout > schema; PASS on no classes. For schema/timeout, RETRY only while attempt < max_retry.
After retry exhaustion, ABANDON schema and PROMOTE timeout; PROMOTE crash/zombie for SOL confirmation; ABANDON permission to human.
Check five attempt-0/max_retry-1 cases: crash -> PROMOTE(3); zombie -> PROMOTE(3); timeout -> RETRY(2); permission -> ABANDON(4); schema -> RETRY(2).
Classify 401/403/429/access denied as permission and never retry. Return evidence pointers, actual status, and exit code without a chat.
