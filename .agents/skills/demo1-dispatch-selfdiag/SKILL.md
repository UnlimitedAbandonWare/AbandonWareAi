---
name: demo1-dispatch-selfdiag
description: "Use when devin_dispatch.ps1 itself misbehaves — same brief dispatched twice, QUEUED stalls with free slots, orphan run folders, vanished state.runs entries, lock or timeout misclassification — to diagnose the runner internals (runlock ordering, Save-State map writes, dedup markers, singleton gate, maxConcurrent) before any fix brief · 디스패처 자가진단"
---

# demo1 Devin Dispatch Self-Diagnosis

Diagnose the dispatch runner (`C:\Users\nninn\grokbot-tools\devin-dispatch\`: `devin_dispatch.ps1`, `state.json`, `locks\`, `runs\`, `dispatch.config.json`, scheduled task `DevinDispatchWatch`) — not the briefs it executes. Read-only by default: output is evidence plus a staged sibling candidate; live edits of the dispatcher require a separate apply brief.

## Boundary — route elsewhere when the ask is really

- Queueing / deduping / judging a dispatched run -> `demo1-devin-dispatch-executor` (docs/grokbot-handoff/skills).
- Brief writing or scope pinning -> `demo1-agent-brief-writer`, `demo1-brief-scope-pinning`; ordering -> `demo1-brief-sequencer`.
- Agent session-store failure patterns (rollout jsonl) -> `agent-session-watchdog`.
- File-scope lease/claim conflicts -> `agent-scope-lease`, `demo1-lease-conflict-autoflow`.
- Verdict/verdict-separation rules -> `demo1-devin-directive-loop`.

## Symptom -> where to look (line numbers drift; grep, don't memorize)

1. Same brief re-dispatched (re-CLAIM in channel, two run dirs, same hash): compare `child.ps1` `"hash"` fields; check whether the `state.runs` entry existed at the re-dispatch tick. Suspect whole-map `Save-State` from a stale in-process snapshot erasing peers' fresh entries (`Load-State` once per process ~:761, `Save-State` ~:87-90, call sites ~:754-755; key checks ~:543/:825).
2. Orphan run folders (`admission.json` / `build-receipt.json` / `child.ps1` / `PROMPT.txt` only — no `meta.json`, no `verdict.txt`, no runner-output): TOCTOU between the `already_running` check (~:555-556) and the run-lock `CreateNew` publish much later (~:748). Run-dir mtimes ~1 s apart over the same brief set = >=2 concurrent enumerations.
3. QUEUED stall with free slots: `Test-Busy` only feeds `-Status` (~:764), never gates `-Watch` (~:782). `MultipleInstances=IgnoreNew` on the scheduled task covers task-vs-task only — a manual `-Watch` sweep still races the 5-min tick.
4. Lock anomalies: a live runlock is `locks\<sha12>.json` with a held `CreateNew` handle; legacy `dispatch.lock.json` counts as one live run. Dead-pid lock files are reclaim candidates — never delete a lock whose pid is alive or unproven.
5. Timeout/verdict misclassification: read the run folder's own verdict evidence before trusting the channel line; a configured path or exit 0 is not a completed run (dispatcher v2 verdict kinds: DONE / CHANNEL_DONE / HOLD / FAILED / EXITED_UNVERIFIED).

## Method

1. Inventory first, no writes: `locks\*.json` (pid/mtime), `runs\<ts>_*` artifact completeness, `state.json` `state.runs` keys vs run dirs, `dispatch.config.json` `maxConcurrent`, channel CLAIM/DONE lines for the window.
2. Reconstruct concurrency: sort run-dir mtimes + channel timestamps + `Get-ScheduledTask DevinDispatchWatch` Last/NextRunTime; overlapping enumerations prove concurrent entry points (scheduled tick + manual sweep).
3. Read the code path for the exact check-then-act window; cite live file:line from the current file, never from memory.
4. Fix shape (when asked): staged sibling only, e.g. `devin_dispatch.staged-*.ps1` — singleton `CreateNew` lock on `locks\_dispatch.singleton.lock` for `-Watch`/`-Brief`, reservation publish before runDir artifacts, atomic `Save-State` via `tmp-$PID` + `IO.File::Replace`. Verify on a temp mirror with synthetic tests (reference: `data/agent-handoff/devin-dispatch-dup-diag-261101b/test_dedupe.ps1`, 11/11 PASS). Never touch the live dispatcher in a diag run.
5. Report: symptom -> root cause file:line -> staged artifact path -> explicit NOT_RUN list (live apply, live `-Watch`, devin.exe runs).

## Reference incident

2026-11-01 01:21 double dispatch: TOCTOU orphans + `Save-State` clobber erased {manage, dot-handoff} state entries -> re-dispatch at :26/:31. Evidence: `data/agent-handoff/devin-dispatch-dup-diag-261101b/REPORT.md` (+ `devin_dispatch.staged-dedupe.ps1`, `test_dedupe.ps1`).