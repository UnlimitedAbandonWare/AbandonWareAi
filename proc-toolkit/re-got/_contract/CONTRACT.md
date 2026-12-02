# re-got CONTRACT (read-only for all lanes; owner: Grok Bot)

Purpose: reverse-engineering backtrack skill for demo-1 PC process/port problems.
GOT = judge node that DECIDES ONLY. Executors include Codex CLI (SOL 6.2, fixed to `gpt-6.2-sol`) and managed Devin (default `swe-2-1-max`). Eligible managed alternates can use Grok CLI and read-only MCP/CLI tools.
Rule: 주력(fan-out) = Devin, 확정(confirm) = SOL 6.2 CLI. Stateless per call: spec file in -> result file + exit code out. No chat.

Python 3.11 stdlib only (psutil 7.2.2 is installed and MAY be used in --live only). No pip install. No new deps.
All paths below are relative to `src\proc-toolkit\re-got\`. Each lane writes ONLY inside its own folder.
Never read .env/.env.shared/.secrets/auth.json, never print secrets. Never kill/suspend/re-prioritize processes.
No live model/API calls in tests (dry-run only). 401/403/429 -> no retry, classify `permission`.

## Layout (folder = owning lane)
- `_contract/` Grok Bot (read-only). `_contract/fixtures/<case>.overlay.json`
- `got/graph/` lane judge-graph: `graph.py` build node graph JSON from probe results.
- `got/breakgate/` lane judge-breakgate: `judge.py` verdict + exit code.
- `runners/prehook/` lane prehook: `prehook.py` forced preamble injection.
- `runners/codex/` lane runner-codex: `run_codex.py` headless codex exec (gpt-6.2-sol fixed).
- `runners/devin/` lane runner-devin: `run_devin.py` managed Devin Sub adapter.
- `rag/` lane rag-fetch: `fetch.py` local BM25 over docs/ledgers/scoreboard.
- `breadcrumb/` lane breadcrumb: `compact.py`.
- `probes/portscan/`, `probes/deadpid/`, `probes/restartloop/`, `probes/reportstate/`, `probes/logfail/`, `probes/load/`: `probe.py` each, one lane each.
- `errnorm/` lane errnorm: `normalize.py` map raw text/exceptions to the 5 classes.
- `winners/` lane winners: `select.py` pick proc-toolkit winners from `proc-toolkit/scores/SCOREBOARD.md` (fallback: none -> adapters use own logic).
- `fallback/` lane fallback-enqueue: `enqueue.py` builds bounded Devin fan-out specs with the SOL 6.2 verification marker.
- `loop/` lane loop: `re_got.py` orchestrator (probes -> graph -> rag -> breadcrumb -> judge -> runner/fallback).
- `skills/` lane skills-doc: SKILL.md drafts `re-backtrack-got-sol61/SKILL.md`, `devin-cli-headless-spec/SKILL.md`.
- `tests/` lane integration: `run_all.py` (runs every `*/tests/test_*.py` + 5 fixture cases end-to-end).
- `confirm/` lane final-confirm: `CONFIRM.md`.
Every lane: put unit tests in `<own folder>/tests/test_*.py` (unittest, stdlib) and a `README.md` (<=40 lines).

## Fixtures
Base = `proc-toolkit/_shared/fixtures/<case>.json` (read-only, cases: crash, zombie, timeout, permission, schema).
Overlay = `_contract/fixtures/<case>.overlay.json` (agent_sessions, logs, load, expected_verdict, attempt).
Load helper semantics: merged = base dict updated with overlay keys (overlay wins; `expected` keys merged).
Reuse `proc-toolkit/_shared/schema.py` if helpful (read-only import).

## Probe CLI (all probes)
`python -B probes/<name>/probe.py (--fixture <case.json> [--overlay <overlay.json>] | --live) --out <dir> [--timeout-ms 800]`
Writes `<dir>/probe.json`:
{"probe":"<name>","ok":true,"error_class":null|"crash"|"zombie"|"timeout"|"permission"|"schema",
 "suspects":[{"pid":int|null,"port":int|null,"name":str|null,"score":0..1,"reason":str}],
 "evidence":[str], "meta":{"elapsed_ms":int,"source":"fixture|live|winner:<tool>/<impl>"}}
Exit 0 when handled (errors detected are still exit 0). Exit 1 only if probe itself crashed. Must honor timeout (hang_ms > timeout -> emit timeout, never sleep hang_ms).
Malformed input -> error_class "schema", never a traceback.
--live is read-only (Get-NetTCPConnection / netstat -ano / Win32_Process / psutil) and NOT part of acceptance.

## Graph JSON (got/graph)
`python -B got/graph/graph.py --probes <dir containing <probe>/probe.json> --out graph.json [--attempt N]`
{"run_id":str,"attempt":int,"nodes":[{"id":"probe:<name>","kind":"probe","error_class":...,"suspects":[...]},
  {"id":"suspect:<pid|port>","kind":"suspect","score":float}],
 "edges":[{"from":"probe:x","to":"suspect:y","rel":"implicates"}], "classes":[unique error classes]}

## Judge / break-gate (got/breakgate) — decides only, never executes
`python -B got/breakgate/judge.py --graph graph.json --out verdict.json [--max-retry 1]`
verdict.json: {"verdict":"PASS|RETRY|PROMOTE|ABANDON","score":0..1,"reasons":[str],"primary_class":...,
  "next":{"executor":"none|codex-sol61|devin-fanout|human","why":str}}
Exit codes: PASS 0, RETRY 2, PROMOTE 3, ABANDON 4, judge internal error 1.
Policy (break-gate): no classes -> PASS; schema -> RETRY if attempt<max_retry else ABANDON;
timeout -> RETRY if attempt<max_retry else PROMOTE; crash or zombie -> PROMOTE (SOL 6.2 confirms, using the preserved `codex-sol61` executor key);
permission -> ABANDON with next.executor "human" (no retry on 401/403/429/access denied).
Priority when several: permission > crash > zombie > timeout > schema.
Score = break-gate score: 1.0 PASS; else max suspect score weighted by class severity (crash .9, zombie .8, permission .7, timeout .5, schema .3).

## Headless runners (stateless)
Spec in: `spec.json` = {"id":str,"runner":"codex|devin","brief":str (text) or "brief_path":str,"workdir":str,
 "timeout_s":int,"dry_run":bool,"out_dir":str,"cap":20}
Out: `<out_dir>/result.json` {"id","runner","status":"ok|fail|timeout|dry_run|cap_full|blocked","exit_code":int,
 "model":str,"effort":str,"cmd":[...] (no secrets),"elapsed_ms":int,"error_class":null|5 classes,"last_message_path":str|null}
 and `<out_dir>/result.md` (<=30 lines). Exit: 0 ok/dry_run, 2 child failed/blocked/cap_full, 3 timeout, 1 internal.
Prehook is ALWAYS applied before the child sees the brief (runner calls `runners/prehook/prehook.py` as a module or CLI):
`python -B runners/prehook/prehook.py --in brief.txt --out final.txt --runner codex|devin` — prepends fixed preamble
(stateless, no-secrets, no-kill, exit/result contract, no 401/403/429 retry, `[AWX][api-spend]` tag line,
reuse text of `var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt` when present), idempotent (marker `## re-got prehook`).
Codex runner: model FIXED `gpt-6.2-sol`, effort `ultra`; reuse `C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1 -Wait`
or bundled codex.exe `exec --json -o <last_message> -m gpt-6.2-sol -c model_reasoning_effort="ultra" -C <workdir> -`. Never another model.
The Devin runner hands the prehook output to managed Devin Sub through `submit-brief` once and observes the returned run ID and brief SHA-256 via `status --run-id`. Live executions use the managed project root as their workdir. The default model is `swe-2-1-max`. A `swe-2-max` override stays subject to the host Free-model policy, and the dispatcher owns native admission. Dry runs materialize the prehook output and command without Sub calls.

One timeout covers submission and observation. Timeouts return exit 3 and preserve the existing attempt for reconciliation. A 401, 403, or 429 on a started attempt returns a terminal permission outcome. Observe that attempt by ID and do not submit it again. A matching, confirmed clean native completion can satisfy the runner's `ok` status while Sub records `NEEDS_CONFIRM`. Independent acceptance remains a separate verdict. When available, `last_message_path` points to the managed run's verified export location.

## RAG (rag/fetch.py)
`python -B rag/fetch.py --query "<text>" --k 5 [--roots r1;r2] --out rag.json` -> {"query","hits":[{"path","line","snippet","score"}]}
Default roots: `docs/agents-rules`, `proc-toolkit/scores`, `proc-toolkit/_shared`, `var/re-store`. Stdlib BM25/TF-IDF; if an existing repo
retrieval helper is light and stdlib-only, reuse it (check `scripts/` first, read-only). Deny list: .env*, .secrets, auth.json, *.key, *.pem.
Cap file size 512KB, total files 2000.

## Breadcrumb (breadcrumb/compact.py)
`python -B breadcrumb/compact.py --run <run_id> --context <file> --budget-chars <int> [--store-root var/re-store] --out <dir>`
usage = len(context)/budget. If usage >= 0.80: copy raw to `<store-root>/<run_id>/raw/<n>.txt`, write `<out>/breadcrumb.md`
(<=40 lines: goal, decisions, verdicts, open suspects, pointers to raw files) and print JSON {"compacted":true,"usage":..}.
Else {"compacted":false}. Default store-root = `src/var/re-store`. Tests must use a temp store-root.

## Fallback (fallback/enqueue.py)
`python -B fallback/enqueue.py --verdict verdict.json --graph graph.json --run <id> [--fanout N<=20] [--queue <path>] [--cap 20] [--dry-run]`
With `--assume-no-slot` and positive Devin headroom, write bounded `PASTE_DEVIN_re-got-<run>-<k>_<yyyymmdd>.txt` briefs and specs into `--outbox` (default `fallback/outbox/`). Each brief carries `[ANTI-STOP]`, `Acceptance`, `@skill devin-cli-headless-spec`, and `verify: SOL 6.2 CLI (gpt-6.2-sol)`. A live enqueue appends `상태: QUEUED #50` entries to `data/agent-queue/devin.md` by default. A dry run leaves the queue file untouched. Name collisions use suffixes `-2`, `-3`, and so on.

Enqueue reads the managed dispatcher's account and selected-model deadlines from `ratelimit-cooldown.json`. It waits through the deadline and through any unconfirmed recovery epoch or probe in `recovery-drain.json`. At cooldown expiry the dispatcher permits one native recovery probe. A matching clean native completion confirms recovery before more launches follow the default ramp `1 -> 2 -> 4 -> 8 -> 12 -> 16 -> 20`. Enqueue limits staging to the current persisted cap and observed headroom. A hold or full capacity returns exit 2 with a typed reason, without writing a Devin brief or queue entry. A permission verdict also returns exit 2 and stays with the human lane.

For eligible deferred work, the hold receipt reports the managed alternate order `sol`, `grok`, `mcp_cli`. Managed Sub considers Codex SOL 6.2 first, then read-only Grok CLI, then an allowed read-only MCP/CLI backend. Managed alternate handoffs use existing scope and headroom checks. Enqueue's own queue entries represent prepared Devin fan-out work. Tests use temporary destinations and synthetic dispatcher state.

## Orchestrator (loop/re_got.py)
`python -B loop/re_got.py (--case <name> | --fixture <f> [--overlay <o>] | --live) --run <id> --out <dir> [--attempt N] [--execute]`
Steps: run 6 probes -> graph -> rag(query from primary class + suspects) -> breadcrumb check (budget 60000 chars) -> judge ->
if PROMOTE: codex runner spec (dry_run unless --execute) ; if no slot / ABANDON human: fallback (dry-run unless --execute).
Writes `<out>/run.json` {run_id, verdict, exit, probes:{...}, rag_hits, breadcrumb, next_spec} and `<out>/report.md`. Exit = judge exit.
Without --execute it NEVER launches codex/devin and NEVER writes the real queue.

## Expected end-to-end verdicts (attempt 0, max_retry 1)
crash -> PROMOTE(3); zombie -> PROMOTE(3); timeout -> RETRY(2); permission -> ABANDON(4); schema -> RETRY(2).
