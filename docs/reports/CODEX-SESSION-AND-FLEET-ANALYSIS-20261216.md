# Codex session and fleet failure analysis — 2026-12-16

Status: consolidated from already verified read-only evidence packs; no provider calls, no secret-file reads, no git writes, and no re-scan of raw session prompts. Counts below are exact only for the bounded windows stated by the source packs.

## Evidence inputs

- Codex Desktop telemetry: `data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:7-17` defines the bounded windows and warns that denominators are not interchangeable.
- Antigravity/Desktop fleet evidence: `data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:4-12` defines the read-only probes.
- Handoff/journal evidence: `data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:11-21` lists the read-only commands.
- Approval/HOLD/continuity evidence: `data/agent-handoff/devin-sub/20261216-132050-d-cmd-1-approval-hold-friction-bee7e9/result.md:8-18` lists the direct probes.

## Executive root-cause statement

The dominant failures are lifecycle and evidence-binding failures, not proof of bad model quality: native terminal receipts are missing, strict adoption gates correctly refuse weak proof, journal/signal closure is manual, capped views are misread as totals, duplicate suppression has identity gaps, and cross-session continuity is fragile. The reliable success pattern is exact scoped registration, preserved run identity, verdict/native completion proof, evidence-bearing results, independent verification, and explicit journal/signal closure.

## 1. Codex Desktop command and turn telemetry

- Bounded command evidence: 1,085 command executions, 152 failures, command success rate 0.8599; tool outcomes were 1,100 observed / 948 succeeded / 152 failed with decided-outcome success/failure rates 0.8618 / 0.1382 (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:30-36`).
- The supplemental turn reducer grouped 75 turns, 1,063 command items and 149 failed commands; lifecycle events were 58 starts, 63 completions and 10 aborts (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:98-104`).
- Turn outcomes: 11 clean-complete with command evidence, 49 completed despite failed commands, 10 aborted, 3 completed without command evidence in the bounded tail, 1 open-in-tail, and 1 partial-evidence turn (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:102-105`, `data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:123-126`).
- Repeated operational pressure was concentrated in broad search/read, shell/runtime verification and git/version-control operations; lease/checkpoint and glasses/display clusters each appeared in 7 turns and had no clean-complete-with-command-evidence row (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:107-121`).
- Useful successful rows did exist: `work_journal.py`, `codex_sandbox_doctor_tests.ps1`, `dot_tool_pick.py`, `vibe_browser_session.py`, `wiki_lint.py`, `wiki_refresh.py`, and one `gradlew.bat` row had zero failures in the top rows; repeated failures were instead led by `agent_scope_lease.py`, `run/g2-runtime/manage.py`, and `test_codex_sandbox_prepare_preflight.py` (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:123-130`).
- Interpretation guard: a task completion event does not prove acceptance, tail cutting can omit earlier events, and newest-mtime live rollout selection can shift between passes (`data/agent-handoff/devin-sub/20261216-131930-d-ses-1-codex-telemetry-f7764e/result.md:165-171`).

## 2. Antigravity Desktop declarations and unresolved RUNNING matches

- Coverage was 155 registered conversations, 128 eligible, 32 selected/read, 22,879,588 bytes read, 12 tail-cut files and 18 compaction checkpoints (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:31-34`).
- Tool evidence: 6,754 declarations, 6,752 positional step matches, and only 2 declarations without a step (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:33-35`).
- Outcomes were 6,294 done, 47 error and 413 unresolved. The unresolved count is not a failure count: 410 were positional `RUNNING` matches (`run_command=395`, `schedule=14`, `run_workflow=1`), one was an unknown MCP step, and two were unmatched declarations (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:35-36`).
- Decided-outcome success was 6,294/6,341 = 99.26%; failure rate was 0.74%. Repeated identical calls increased from 0.49% early to 1.84% late, a real but small drift signal (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:36-38`).
- Operational rule: never convert `RUNNING` into either success or failure; keep it unresolved until the native step terminates or independent evidence binds the result.

## 3. devin_sub fleet reconciliation backlog

- Pool evidence showed `NEEDS_CONFIRM=200`, `DELIVERY_UNKNOWN=81`, `RUNNING=11`, `PENDING=4`; delivery-unknown provider split was devin 77, sol 1, mcp_cli 1, junie 2 (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:14-21`).
- All 200 `NEEDS_CONFIRM` rows had queue verdict `PID_GONE_NO_VERDICT`; that verdict is separate from the directory-artifact partition. Artifact probes found 184/200 with no `verdict.txt`, no `run.json`, and no stop/recovery/nonlaunch artifacts; 13/200 with `run.json` only and no verdict; 2/200 with verdict+`run.json`+stop; and 1/200 with `run.json`+stop but no verdict. Separately, 165/200 still had `result.json` status DONE, while 0/200 were fully archive-recoverable (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:60-65`).
- This backlog persists because acceptance intentionally requires queue state DONE plus native completion proof; strict archive adoption requires exact Sub id, pid, brief hash, generation, dispatcher state, archive metadata, confirmed native completion and DONE result (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:63-67`).
- The 81 `DELIVERY_UNKNOWN` rows split into `native_dedupe_unconfirmed=57`, `sub_registration_owner_exited=16`, fallback unknown/receipt unavailable 2+2, and `no_json=4`; none could be passively recovered (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:69-82`).
- Duplicate execution is mostly fenced: duplicate execution rate was 0.0, no duplicate run ids were observed, and ordinary typed registrations use work identity/hash ledger checks; byte-identical copied original briefs instead create reconciliation cost through native dedupe (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:94-100`).
- Successful fleet pattern: exact native Devin registration + generation/pid/brief binding + `verdict.txt` + evidence-bearing DONE. Independently verified SOL fallback also works (33/50 = 66.0%). Failure/unconfirmed patterns are missing native proof, untyped copied originals, owner-exited registrations, unverified fallback exits, atomic state-write failures and rate-limit/admission holds (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:101-113`).

## 4. Work-journal inventory and continuity

- Direct inventory found 4,754 schema-valid journals: 4,373 closed, 380 `in_progress`, and 1 `PAUSED_REBOOT`. The visible 256 count is a bounded projection because `MAX_JOURNALS=256`, not the total inventory (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:5-9`).
- Only 45 active rows were updated since 2026-12-13T00:00Z, 32 since 2026-12-14T00:00Z, and 2 since 2026-12-15/16; 257 of all 380 active rows were >=14 days old (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:7-9`).
- Root causes: close is opt-in rather than automatic, lease claiming auto-opens generic journals, slug opens receive unique UUID suffixes, bounded status views hide the long tail, and journal/lease lifecycles are separate by design (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:38-44`).
- Two genuinely stale lease rows remained blocking with owner evidence needed; the durable lease store and journal narrative diverged for at least one task, so neither side may be treated as sole truth (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:46-62`).
- Operational rule: use `python -B scripts/work_journal.py status --task "<task-id>" --compact` for one exact task and treat `list --active` as a bounded scan, not a census. The CLI contract explicitly has `status`, not `show` (`scripts/work_journal.py:1313-1325`, `scripts/work_journal.py:1340-1346`).

## 5. Orchestra, board, and memsync handoff gaps

- Store scan: 161 inbox JSON files, 1 outbox JSON and 5 archive JSON; 160 inbox rows remained `status=new`. Ages of the new inbox rows were 99 >=14 days, 38 7-14 days, 4 3-7 days and 19 1-3 days (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:97-109`).
- A concrete continuation chain was structurally coherent but operationally unmoved: parent, continuation and verify response all remained `new`; the continuation had null `toTask`/`lastCheckpoint`, while `orchestra_resume.py freeze` still exited 0 (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:111-118`).
- Causes: the signal store is not a transport, status movement is manual, validation is structural rather than operational, duplicate defense is content-hash based only, and resume tooling verifies frozen inputs but does not execute recovery (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:119-125`).
- Board duplicates can pass when `files_write` and `topics` are empty because conflicts depend on overlapping write paths/topics and `declare` rejects only the exact same session id (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:83-95`; `scripts/orch/intent/intent.py:500-508`).
- Memsync output files can look fresh while reader state is old: `agent=auto` ticks regenerate digests but do not clear the Grok session-change flag or update dot/grok/devin read receipts; `DOT_OUTBOX.md` is fully consumed but no longer receives current December handoffs (`data/agent-handoff/devin-sub/20261216-131951-d-ses-4-handoff-channels-journal-a3a0e0/result.md:64-81`).

## 6. codex_sol/uaw/intent serialization and write-gate interaction

- `codex_sol_mcp.py` builds review briefs with `- sandbox: read-only`, `Access: read-only`, `SCOPE`, `RESEARCH`, and an explicit `READ-ONLY. No edits` instruction (`C:/Users/nninn/grokbot-tools/codex-sol/codex_sol_mcp.py:130-139`). `_launch` enforces `read-only` for review and `workspace-write` for write work (`C:/Users/nninn/grokbot-tools/codex-sol/codex_sol_mcp.py:153-161`).
- Pipe/serialization behavior: launches use `subprocess.run(..., capture_output=True, timeout=...)`, so stdout/stderr are drained by the blocking call rather than left as undrained pipes; ordinary non-shared launches are additionally serialized inside `_LAUNCH_LOCK` for brief-preflight intent registration, while shared-task launches intentionally bypass that lock but still use `capture_output` (`C:/Users/nninn/grokbot-tools/codex-sol/codex_sol_mcp.py:183-201`).
- The UAW trap is narrower: `UawReReadOnly` is a line-oriented regex (`C:/Users/nninn/grokbot-tools/uaw-gate/uaw_gate_lib.ps1:143-147`), but the non-Devin `uawWrite` test inspects only each scope-like line and clears the write suspicion only when that same line matches read-only (`C:/Users/nninn/grokbot-tools/uaw-gate/uaw_gate_lib.ps1:180-184`). Therefore a read-only SOL review whose `SCOPE:` line names `UAW*.txt` can be rejected as `uaw_txt_write` even when another line says `READ-ONLY`.
- Intent registration serializes row writes under `registry_lock`, rejects an exact already-declared session unless resuming a matching waiting launch-gate row, and then updates launch reservation/status atomically enough for the board projection (`scripts/orch/intent/intent.py:497-526`). It does not by itself prove same-goal dedupe under a fresh dispatch id.
- Practical rule: do not put `UAW*.txt` in a SOL review scope unless the gate contract is fixed or the same scope line is unambiguously read-only; preserve active diffs in `scripts/codex_question_classifier.py` and related test files because lane-mode implementation work can be in flight outside this documentation lane.

## Cross-cutting successful vs failed patterns

| Pattern | Verified outcome | Operational rule |
|---|---|---|
| Exact native registration, stable run identity, terminal verdict, evidence-bearing DONE, independent verification | Dominant fleet success; 217 DONE and 211 accepted in the recent 300-run snapshot (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:101-110`) | Preserve original run IDs and receipts; never re-register merely because delivery is uncertain. |
| Bounded SOL fallback plus independent verification | 33/50 verified PASS = 66.0% (`data/agent-handoff/devin-sub/20261216-131936-d-ses-2-agy-devin-fleet-a090d4/result.md:108-110`) | Treat fallback process exit as unaccepted until exact receipt and verification bind. |
| Bounded, exact journal status/handoff commands | `status` is the supported exact-task command; close remains explicit (`scripts/work_journal.py:1313-1325`, `scripts/work_journal.py:1440-1450`) | Close journals deliberately with `--no-status-doc` in dispatched runs when required; do not infer closure from lease release. |
| Compound natural-language approval requests | Current default can lane-wide HOLD on compound ASK_ONCE text (`data/agent-handoff/devin-sub/20261216-132050-d-cmd-1-approval-hold-friction-bee7e9/result.md:20-25`) | Use lane-mode only when the installed classifier actually supports it; otherwise decompose manually and continue independent lanes. |
| Regex-only approval/risk decisions | Risk inflation and order-sensitive exceptions reproduced in probes (`data/agent-handoff/devin-sub/20261216-132050-d-cmd-1-approval-hold-friction-bee7e9/result.md:24-31`) | Prefer structured operation/target/environment evidence and exact decision fingerprints where available. |
| Session-scoped continuity only | Cross-session resets can lose progress or repeat reports (`data/agent-handoff/devin-sub/20261216-132050-d-cmd-1-approval-hold-friction-bee7e9/result.md:31-35`) | Preserve task/run IDs, file hashes, failed approaches, next probes and exact resume commands in handoff cards. |

## Immediate documentation consequences

1. Entry docs must point to exact status/resume commands, not capped inventory counts.
2. Devin model admission must reference the external canonical policy `C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py`; its CLI is `check`, `window`, or `trace` (`C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py:823-865`).
3. `--lane-mode` is an opt-in classifier capability, not a reason to overwrite active classifier diffs or assume support in an older checkout; verify `python -B scripts/codex_question_classifier.py --help` or the focused unit-test receipt before relying on it.
4. Handoff writers must protect active diffs: record preimage hashes, do not revert foreign hunks, and re-check ownership immediately before writing.
