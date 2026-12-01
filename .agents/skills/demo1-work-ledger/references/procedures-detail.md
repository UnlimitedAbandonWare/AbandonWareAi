# demo1-work-ledger — procedures-detail

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## 2. Per change-set (bounded target group)

Source/executable targets need the existing lease first (see
`docs/codex-autonomous-work.md`); `docs/`, `agent-prompts/`,
`.agents/skills/**.md`, root Markdown need none. Then run one checkpoint cycle:

Use separate tool calls for each dependency below. Read the actual returned
result before issuing the next call: the actual exit is integer 0, the required
outcome is successful and complete, and `isError` is not true. Nonzero, missing/
null exit, UNKNOWN, incomplete output, or a tool exception stops dependent
apply/seal/finish; independent read-only work can continue. Outer shell exit 0
alone cannot override a failed child. Declare an expected-negative oracle before execution;
retain its actual failure and runId, never relabel a surprise failure afterward.

Call 1 (assess), then inspect its result:

```powershell
python -B scripts/codex_work_checkpoint.py assess --decision <decision.json>
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

Call 2 only after successful assessment (unique cycle per bounded change):

```powershell
python -B scripts/codex_work_checkpoint.py begin --root . --run <cycle> `
  --decision <decision.json> --target <rel/path> [--target ...] [--lease <returned-lease-path>]
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

For source/executable edits, use a separate tool call for existing scoped lease
verification and inspect its result immediately before apply. A prepared
checkpoint preserves bytes; it does not replace this ownership check.

Call 3 only after all required prechecks succeed:

```powershell
python -B scripts/codex_work_checkpoint.py apply --root . --run <cycle> `
  --target <rel/path> --content-file <local-file-with-new-bytes>
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

After inspecting apply, call `seal --root . --run <cycle>` separately. Inspect
seal before a fresh `run_verified_command.py --output <fresh-out-dir>
[--source <rel/path>] -- <command>` call. Inspect the complete run receipt before
`finish --root . --run <cycle> --exit-code <observed-n> --command-id <id>`;
never substitute a later command's exit. Unexpected failure stops this chain;
classify it before any separate recovery action under section 5. Record the
actual cycle, verification runId and command in `work_journal.py note --kind
change --text "<what/why; actual outcome>" --ref <cycle>/checkpoint.json`.
Failure recovery records failure; it never turns the stopped chain into success.

- `begin` failing (backup cannot be preserved) means the change does not start.
- Create = `existed:false` → failed verify removes it; delete/move = postimage
  `null` on that target. Record a move as two targets (old path + new path).
- Files over the checkpoint 2 MiB limit: copy each preimage into
  `<taskId>/preimage/<name>.bin`, verify the copy's sha256 against the live
  file, and `note --kind preserve` with path+sha256 — still restorable bytes.
- Do not mark a checkpoint run "one consistent point in time" if foreign
  modification was detected mid-preserve; say which files were re-read.


## 4. Status doc update (single controlled path)

- In a parallel plan, `docs/PROJECT_STATUS.md` is INTEGRATOR-owned. OWNER writes
  only assigned targets; VERIFIER may write own assigned evidence and synthetic fixture
  paths, never product files, other candidates, peer evidence or shared status.
  Candidate/verifier lanes close with `work_journal.py close ... --no-status-doc`
  and hand off evidence; the INTEGRATOR alone uses the controlled status path.
  Independent reviewers never edit the files they review; same-file WPs stay
  with one writer. Existing owner/source guards remain mandatory.
- At change-set end and task close, the authorized status writer updates the
  task row in §4, §3 status levels, §6 last-verification, §5 holds.
- Keep levels distinct: `source`/`built`/`running`/`onGlasses` vs
  `unverified`/`failed`/`stale`. Record `docSavedAt` vs `evidenceCheckedAt`.
- Write rows only through `python -B scripts/status_doc.py`: `read --key <id>`
  returns the row + file sha256, then `update-row`/`append-row` with
  `--expect-sha256 <hash>` — a doc changed since the read conflicts instead of
  overwriting rows; a missing key is an error, never an auto-fill.
- The doc itself is still a change-set target; record its edit like any other.


## 5. Recovery

- Verification failure alone is not rollback evidence. Check whether finish actually ran
  and read `checkpoint.json` (`firstBlockingRule`) plus current target hashes.
  Record recovery UNKNOWN until confirmed; only actual recovery results establish
  `rolled_back` or `hold`. Preserve the original verification/procedure failure.
- Manual rollback of one cycle:
  `python -B scripts/codex_work_checkpoint.py restore --root . --run <cycle>`
  restores only targets still at their sealed postimage; any drifted target is
  reported as a conflict and left untouched. Add `--staging <scratch-dir>` to
  verify preimage copies in a separate location before touching live files.
- If any hash differs, STOP — another writer changed it; mark
  `미기록 외부 변경`, never invent author or reason.
- `restoring`/`hold` cycles resume by re-running `restore` (per-file idempotent)
  after reconciling hashes and the lease — never force-restore over a
  concurrent writer.


## 6. Interruption and handoff

- If the agent stops mid-task, `journal.json` (`in_progress`, events so far) and
  cycle states (`prepared`/`sealed`/`hold`/`restoring`) remain — the next agent
  resumes from the last `verified` cycle and the unfinished journal events.
- Emit a compact receiver packet with
  `python -B scripts/work_journal.py handoff --task <taskId>` →
  `<taskId>/handoff.json` (scope, per-file pre/post/current hashes,
  verification runs, unresolved holds, recovery dirs). Receivers re-read the
  files and compare `currentSha256` before editing — the packet is a map, not
  proof.
- A descriptive handoff, an execution receipt and independent-acceptance are
  different evidence. Reuse `run_verified_command.py` as producer and
  `run_verified_command.validate_bound_receipt` as validator; attach a correctly
  bound claim through `work_journal.py handoff --acceptance-ref <claim.json>`.
  Follow the existing verificationKind/scope, runId/commandId, candidateFiles/
  testFiles SHA-256 and verifierId contract; only independent-acceptance requires
  reviewer identity distinct from the writer. Caller-declared identity is not
  authenticated independence. A handoff command's exit 0 proves packet creation,
  not acceptance; ordinary execution receipts retain their own contract.
- Preserve run/attempt/suite/case/unit and count source; separate native tests,
  custom assertions, failures/errors, skip, cancel and not-reached. Missing
  totals stay unknown. Merge duplicates only for the same identity and outcome;
  contradictory outcomes remain CONFLICT, never first-value wins. A later PASS
  does not erase an earlier FAIL or convert skip/cancel/not-reached into PASS.
- Old journals/checkpoints alone never prove completion; an `in_progress`
  journal is `진행 여부 미확인`, not done and not free-to-overwrite.
- Session forensics: `python -B scripts/awx_session_evidence.py index` once,
  then `parents|search|sessions` (or MCP `session_evidence`) — read-only
  sources, bounded scans, byte-offset hits. Never replay old session commands.


## 7. Reports and synthesis

- Separate proposal / applied-claim / verified-result / held-item in every
  report and journal note. Repeated claims across reports are not independent
  verification; newest-dated docs are not automatically right.
- Select current evidence by an existing explicit latest block first. For
  multiple revisions, use existing task/scopeKey and lineage with
  currentRevisionRef/supersedes where needed. An explicit same-scope follow-up
  installation may be in another task. Directory order or mtime is no authority;
  absent, contradictory or unrelated-scope bindings stay UNKNOWN. Preserve prior
  procedure/behavior FAIL alongside current sourceApplication/runtime status.
- Bind each report's first result to the current request bundle; another bundle's
  success is supplementary and cannot complete this one. Keep sourceApplied and
  runtime separate. Journal/runner evidence may supply actual start, last activity,
  current phase, last/terminal exit and next action; absent data stays UNKNOWN,
  and elapsed wall time is not internal thinking time.
- Old reports stay untouched; the status doc records the current judgment and
  links superseded ones. Rebuild the doc from journals + checkpoints — do not
  re-summarize every raw report each time.
