---
name: agy-report-review
description: "에이전트 보고서·로그 주장과 Acceptance 근거 비교 판정·남은 검증 작성. Grok CLI 배치 실행은 grok_batch_review.py의 gpt-6.2-sol 두 레인 검수. 보고서 판정·문장 생산 전용(STRICT_ZERO, 읽기 전용)."
---

# Grok report review / resume sentences

Port of `.agents/skills/demo1-agy-report-review/SKILL.md` (source SSOT,
read-only) plus the Grok CLI batch verdict tool. Review work is STRICT_ZERO:
judge and draft sentences only — never touch product source, secrets, or
another lane's files.

## A. Agent report / progress-log verdict

Verification commands (all $0, read-only):

```powershell
python -B scripts/agent_signal_digest.py --json      # live lease·journal·handoff digest
python -B scripts/work_journal.py show --task <id>   # journal state·events
Get-Content docs/PROJECT_STATUS.md -TotalCount 40    # status rows
Get-ChildItem data/agent-handoff/<taskId> -Recurse   # ledger·checkpoint evidence
```

Verdict procedure:

1. Identify the task, contract and the directive it followed. Where possible
   confirm the live tree (`docs/PROJECT_STATUS.md`, cited diagnostics,
   `data/agent-handoff/`, journal status).
2. Grade every claim: executed command + exit code / focused test only /
   static read / mock only / NOT_RUN. "focused green" ≠ "full suite".
3. Check the cliché failure modes: read-the-goal-and-stop / early exit on a
   HOLD·SKIP wall / weakened protected test / pushing 401·403·429 onto
   external state / touching others' files or leases / push·`add -A`·printing
   secrets·paid calls.
4. Answer order: **one verdict line** → remaining work / real location / HOLD /
   verification steps (≤3 lines) → next action (paste-ready reply or "finish
   now") → `말로: 「…」` → `한 줄:`.
5. If it is still running, judge only whether to wait or send a short nudge
   ("CONTINUE"). Never tell a second session to open the same file.

## B. User draft review ("이대로내도 돼?")

1. Compare the draft against the active directive and project policy
   (PROTO_OPEN, single remote AbandonWareAi, spend-guard, role ownership).
2. List lines to delete or fix, with reasons.
3. List what may stay.
4. Hand back the **full corrected text**, paste-ready.
5. "이대로면 CONTINUE 보내세요" or state remaining risk → `한 줄:`.

## C. Resume sentences / session continuity

- Resume the same session only when context is short and the goal already
  narrow. Otherwise advise a new session: `이전 세션 재개. 이전 스레드 로그 전체
  생략 가능` + Root + directive path + out-of-scope + report keywords.
- Session-end sentence: `이 세션은 여기서 종료한다. SESSION_END: STOP | next:
  new session + PASTE | no_further_edits`.
- Scope-expansion brake: `STOP EXPAND. 새 기능/다른 WP 시작 금지`.
- Codex goal files change only when the user asks — one-line nudge into the
  Codex window, then backup + §N append.

## D. Grok CLI batch verdict — `scripts/grok_batch_review.py`

Completed Grok CLI batch runs (`var/grokbot-grok-runs/<run>/` holding
`meta.json`, `exit_code.txt`, `BRIEF.txt`, `last_message.md`) are judged by
two read-only SOL review lanes dispatched on **`gpt-6.2-sol`**
(`REVIEW_MODEL`, `scripts/grok_batch_review.py:27`):

- `evidence` lane — each cited file:line must support the worker finding.
- `decision` lane — independent judgment of impact, missing checks and
  counterexamples; gives the batch verdict.

Managed Devin fleet receipts use the same dual-review principle but start from
redacted exact-id packets: collect `agy_fleet_sol_packet(run_ids=[...])` (or
`agy_fleet_evidence_batch`) and, when a file-level independent read is needed,
run `python -B scripts/agy_codex_sol.py review --file <repo/path> --role
sol-verifier`. A pinned `devin-fleet-progress/v1` `solReviewTask` is complete
only when two independent `gpt-6.2-sol` verifier rows (`k=1,2`) are present,
accepted, and matched to the same result digest; use `agy-sol-pair-verify` for
that decision and for cooldown/`replaces=<run_id>` recovery rules.

```powershell
python -B scripts/grok_batch_review.py review  --batch-dir var/grokbot-grok-runs [--run-id <id>] [--dry-run] --json
python -B scripts/grok_batch_review.py status  --batch-dir var/grokbot-grok-runs --json
python -B scripts/grok_batch_review.py verdict --batch-dir var/grokbot-grok-runs --json   # PASS/PARTIAL/HOLD/FAIL; writes <batch-dir>/reviews/verdict.json
python -B scripts/grok_batch_review.py self-test --json
```

- Claim grades: `command` / `focused` / `static` / `mock` / `NOT_RUN`.
  Any NOT_RUN blocks DONE; an exit code of 0 alone is never PASS.
- Write boundary: the tool writes only under `<batch-dir>/reviews/`; batch
  evidence and every other path stay read-only.

## Forbidden (STRICT_ZERO)

- Verdict without reading the file (only what was read is evidence; unseen
  stays `evidence_needed`).
- Sending a verdict directly to an agent (reply drafts go to the user or to
  `GROK_DOT_CHANNEL.md`/`GROK_INBOX_FOR_DOT.md`).
- Product-source edits — verdict and sentence production only.
