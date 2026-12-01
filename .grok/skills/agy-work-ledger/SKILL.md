---
name: agy-work-ledger
description: "demo-1 작업의 완료·보류 상태를 작업대장에 반영하거나 파일 변경의 journal·preimage·검증 기록을 남길 때 사용. Substantial application-source mutations by any agent (Codex, Devin, Grok, Notebook). 지시서 작성·완료 주장 심사·일반 질문에는 쓰지 않음."
---
# agy Work Ledger (Git-free work/backup/handoff procedure)

Ported from `.agents/skills/demo1-work-ledger/SKILL.md` for Grok/Antigravity use.
One consistent procedure so any agent can resume: what source/run paths are
live, which request changed which files, what is verified vs unverified, who
registered which scope, and where this change alone can be recovered from.
It reuses existing machinery — do not build a parallel VCS or new report tree.
Git is not the change log (`AGENTS.md` `DEMO1-GIT-LOCAL-FIRST`): preimage bytes,
SHA-256, and `difflib.unified_diff` in the cycle dir are the restore/diff evidence.
## When

- Use for substantial application-source mutations under the project root `<repo>`,
  by any agent (Codex, Devin, Grok, Notebook producers).
- Skip for read-only explanation, search, probes, or status checks — no journal, no
  preimage needed.
- Skip for single-file non-product edits, test fixtures, scripts, and simple local
  tasks under `DEMO1-LOCAL-QUICK-TASKS.md` — direct edit with quick verification.
- Application-source edits still require the existing gates
  (`agy-three-way-preflight`, target-scoped lease). This skill
  records work; it never grants mutation authority.
## Layout (one root per task)

```
data/agent-handoff/codex-autonomy/<taskId>/     # historical dir name; agent-neutral
  journal.json                                # who/purpose/scope/events (work_journal.py)
  decision.json                               # optional risk packet (checkpoint assess)
  <cycle>/                                    # one bounded change-set (codex_work_checkpoint.py)
    manifest.json  before/*.bin  change.diff  checkpoint.json
```

- `taskId` is issued by `work_journal.py` (`<slug>-<8hex>`); do not reuse
  sessionId/ctx.memory and do not copy raw conversation into records.
- Preimage bytes live only under the task dir — already outside build/agent
  search paths. A hash without restorable bytes is not a backup.
- Never record secret values or collect `.secrets`, `.env*`, key material
  (`.pem/.key/.pfx/.p12/.jks`) — the tools refuse them; env names only.
## 1. Work start

0. Entry peer-signal read (metadata/counts only): `python -B scripts/agent_preflight.py --root . --agent <name>` → `signals` shows bus inbox refs, `LEASE_RELEASE_REQUEST.md` locations addressed to owned tasks, active peer journals, and the goal-switch check summary.
1. Read `docs/PROJECT_STATUS.md` (single canonical status doc).
2. `python -B scripts/work_journal.py list --active` and
   `powershell -NoProfile -ExecutionPolicy Bypass -File __patch_drop__/source_edit_session.ps1 -Action status -Json`.
   That inventory is global. `sourceLeaseBlockingCount` = active+corrupt+expired
   and is **not** a repository-wide hold. Expired + `owner-evidence-needed`
   still blocks **overlapping** targets only — do not delete those locks.
   To know whether *your* paths may proceed:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File __patch_drop__/source_edit_session.ps1 `
     -Action status -Root . -Json -TargetManifest .\targets.json
   ```

   Proceed when `targetConflict.allowed` is true. `-Action` is only
   `begin|end|status|verify|bind-scope|heartbeat|recover` (no `open`).
   `-TargetManifest` is a JSON **file** `{ "targets": [{ "path", "sha256" }] }`
   (`sha256: null` = new still-absent file). There is no `-TargetPath`, and
   inline JSON is not a manifest. If Get-Help disagrees with param(), param()
   wins. `scripts/agent_preflight.py` prints the same rules as `leaseGuidance`.
3. Read only journals/checkpoints relevant to your scope; then inspect the
   actual target files — current files and live evidence beat old reports.
4. Register before changing anything — but gate the open first when this is a
   **new purpose** while your agent still holds `in_progress` journals:

```powershell
python -B scripts/demo1_goal_switch_barrier.py check --root . --agent <name>
# exit 7 / allowedOpen=false -> run `switch --new-purpose "<ask>"` first
# (closes owned journals superseded/abandoned + releases owned leases only)
python -B scripts/work_journal.py open --root . --task <slug> --agent <name> `
  --purpose "<one-line request>" --scope <rel/path> [--scope <rel/path> ...]
# returns taskId — record it in your reply and reuse it for the whole task
```
## 3. Verify and record

- Record the real command, exit code and time in `note --kind verify`.
  "modified" is not "verified"; a failed `finish` auto-rolls-back only targets
  whose sealed postimage is untouched.
- Bind each write with existing records: target + cycle + preimage, then
  postimage + verification runId. Required values must be present and valid;
  missing values matching as `None == None` are not evidence. A different target
  or cycle cannot reuse the earlier precheck. If an earlier WP changed this
  target, reconcile the current baseline with the existing lease/checkpoint
  procedure before its next write; unchanged independent targets need no reset.
- Keep procedure, behavior, sourceApplication and runtime judgments separate.
  A later unchanged PASS cannot retroactively validate an earlier write: retain
  its failed verify/prepared history. A new write from a verified fresh preimage
  can be accepted independently without erasing the original procedure FAIL.
- After related sources change, stale verification becomes `stale/재검증 필요`,
  not current-pass.
## Limits (say them, don't overclaim)

- Declared targets only: unwatched/unrecorded files are not tracked.
- Partial recovery of a named change-set, never whole-project time travel.
- `running` claims need live evidence of THIS build; stale JVM 200 proves none.
- Lease/hash checks narrow concurrent-edit risk; they are not an atomic
  filesystem transaction.
## Related

- `docs/agents-rules/DEMO1-WORK-LEDGER.md` — work-ledger procedure, checkpoint
  states, lease binding, rollback (canonical rule doc in this checkout).
- `agy-three-way-preflight` — pre-mutation gate for app source.
- `scoped-blocker-recovery` — lease lifecycle and blockage recovery details.
- `agy-goal-complete-stop` — end the turn when the goal is verified.
- `python -B scripts/checkpoint_doctor.py --run <cycle-dir>` (or `--latest`)
  inspects a sealed `checkpoint.json`; `--state <task>/state.md --check-complete`
  re-checks current delivery proof. Read-only checkpoint doctor.
## Parallel-lane preflight (additive)

When multiple chats may work this goal, run
`python -B scripts/codex_parallel_preflight.py --root . --goal-key <key>
--scope <paths> --agent <name> --json` before registering/changing anything —
same-goal duplicates come back as `VERIFIER`/`TAKEOVER`, and `UNCLAIMED_EDIT`
marks files changed recently with no claim, writer, or lease. Handoff packets
follow `work_journal.py handoff`; schema example in
`scripts/fixtures/parallel_lanes/handoff-packet-example.json`. See
`docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md`.

## 상세 (references)

상세 섹션은 원본 스킬의 참조 파일에 유지됨(삭제 없음):
`.agents/skills/demo1-work-ledger/references/procedures-detail.md`

- ## 2. Per change-set (bounded target group)
- ## 4. Status doc update (single controlled path)
- ## 5. Recovery
- ## 6. Interruption and handoff
- ## 7. Reports and synthesis
