# demo1-work-ledger — Handoff & Report Synthesis

Split from `references/procedures-detail.md` to stay under the 8,192-byte per-file skill budget.

## 6. Interruption and handoff

- If the agent stops mid-task, `journal.json` (`in_progress`, events so far) and cycle states (`prepared`/`sealed`/`hold`/`restoring`) remain — the next agent resumes from the last `verified` cycle and the unfinished journal events.
- Emit a compact receiver packet with `python -B scripts/work_journal.py handoff --task <taskId>` → `<taskId>/handoff.json` (scope, per-file pre/post/current hashes, verification runs, unresolved holds, recovery dirs). Receivers re-read the files and compare `currentSha256` before editing — the packet is a map, not proof.
- A descriptive handoff, an execution receipt and independent-acceptance are different evidence. Reuse `run_verified_command.py` as producer and `run_verified_command.validate_bound_receipt` as validator; attach a correctly bound claim through `work_journal.py handoff --acceptance-ref <claim.json>`. Follow the existing `verificationKind`/scope, `runId`/`commandId`, `candidateFiles`/`testFiles` SHA-256 and `verifierId` contract; only independent-acceptance requires reviewer identity distinct from the writer. Caller-declared identity is not authenticated independence. A handoff command's exit 0 proves packet creation, not acceptance; ordinary execution receipts retain their own contract.
- Preserve run/attempt/suite/case/unit and count source; separate native tests, custom assertions, failures/errors, skip, cancel and not-reached. Missing totals stay unknown. Merge duplicates only for the same identity and outcome; contradictory outcomes remain `CONFLICT`, never first-value wins. A later `PASS` does not erase an earlier `FAIL` or convert skip/cancel/not-reached into `PASS`.
- Old journals/checkpoints alone never prove completion; an `in_progress` journal is `진행 여부 미확인`, not done and not free-to-overwrite.
- Session forensics: `python -B scripts/awx_session_evidence.py index` once, then `parents|search|sessions` (or MCP `session_evidence`) — read-only sources, bounded scans, byte-offset hits. Never replay old session commands.

## 7. Reports and synthesis

- Separate proposal / applied-claim / verified-result / held-item in every report and journal note. Repeated claims across reports are not independent verification; newest-dated docs are not automatically right.
- Select current evidence by an existing explicit latest block first. For multiple revisions, use existing `task`/`scopeKey` and lineage with `currentRevisionRef`/`supersedes` where needed. An explicit same-scope follow-up installation may be in another task. Directory order or mtime is no authority; absent, contradictory or unrelated-scope bindings stay `UNKNOWN`. Preserve prior procedure/behavior `FAIL` alongside current `sourceApplication`/runtime status.
- Bind each report's first result to the current request bundle; another bundle's success is supplementary and cannot complete this one. Keep `sourceApplied` and runtime separate. Journal/runner evidence may supply actual start, last activity, current phase, last/terminal exit and next action; absent data stays `UNKNOWN`, and elapsed wall time is not internal thinking time.
- Old reports stay untouched; the status doc records the current judgment and links superseded ones. Rebuild the doc from journals + checkpoints — do not re-summarize every raw report each time.
