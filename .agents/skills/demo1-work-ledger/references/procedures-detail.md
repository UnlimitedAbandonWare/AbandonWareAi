# demo1-work-ledger — procedures-detail

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01. §6–7: [handoff-and-reports.md](handoff-and-reports.md).

## 2. Per change-set (bounded target group)

### demo1-nova-focus
노바 집중 대화는 기존 전사에서 호출어, `focus` 전환, 방 소유자·게스트와 기억 범위, 순차 표시 완료까지 같은 세션으로 추적한다. `presentation_done` 이후 대기 시간과 일반 대화 복귀를 검사한다. `NovaFocusSettings`의 실제 저장값을 유지하고 원문 전사 없이 상태 전이만 기록한다. 제품 수정은 아래 소유권과 사전 검사를 따른다.

### Common checks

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

## 6–7. Interruption, handoff & Reports

Moved verbatim to [handoff-and-reports.md](handoff-and-reports.md).
