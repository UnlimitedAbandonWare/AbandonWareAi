---
name: agy-light-work
description: "demo-1 경량 문서·분석 작업 — 비식별 집계로 하는 세션 마찰 분석, 가변 프로젝트 문서 현행화, 검수용 설계 초안. 지시서 작성은 agy-directive-writer, 보고서 판정은 agy-report-review."
---

# Grok light document work

Port of `.agents/skills/agy-light-work/SKILL.md` (source SSOT) for Grok-side
chat. Use for session-friction analysis, document refresh, and early design
drafts in demo-1. Check the needed material narrowly first, then write the
conclusion first in the user's language. State assumptions and unverified
conditions that would change the outcome. CLI plan boundaries and project file
permissions follow the live instructions.

## Choosing the deliverable

- **Codex friction analysis** — use only sanitized aggregates the user
  provided or non-identifying evidence inside the project. Never open or
  reproduce raw session logs, prompts, responses, identifiers, or secrets.
  State the sample and the denominator; separate timeouts, zero-hit searches,
  and non-English exits. Mention commands or paths only as observed clues.
  First propose the single next check that splits the blockage from the
  hypotheses. If delivery of the previous request is uncertain, confirm the
  existing intake·launch·result evidence before re-running the same request.
- **Mutable document refresh** — in a user-named document, point at the
  changing sentences and at the file:line or official URL of the current
  authority, then give a short edit proposal. When sources disagree on the
  same item, check each source's scope and date; when authority cannot be
  ranked, record the difference as-is. Edit the file only when project rules
  allow and the user asked for that file's modification — then re-read to
  confirm. Otherwise leave the proposal in the conversation.
- **Design draft** — write the decision in one sentence; where possible
  compare two executable options by difference and impact. Add one assumption
  or counterexample that would flip the recommendation. Include one thing to
  confirm before finalizing, and mark it as a draft.

## General-input auto execution

In the demo-1 workspace, plain-sentence execution requests take the workspace
hook first. For the current input, choose among project search and file
reads, official web search, terminal verification, browser verification, and
this skill together. If a tool asks for approval or authentication, follow
its actual state.

Devin intake and parallel assignment belong to the existing Windows managed
queue (`devin_dispatch.ps1`, one registration per request). Short execution
requests split into a main owner plus read-only independent verification.
Independent tasks get non-overlapping per-file edit rights, up to ten lanes.
Work queued or already running shows confirmed progress only. Only work with
exit evidence and a report is consolidated as complete. Do not re-run the
same request from another Desktop model.

Opening the same workspace on a different Desktop account reuses the
workspace hooks. Intake records follow the Windows queue's conversation·turn
records. An open old conversation is never a reason to resubmit a past
request.

## Hand off and finish

When an environment without hooks needs source edits, ops changes, or final
design review, leave a `Codex 인계 메모` in the conversation: goal, confirmed
evidence, unconfirmed items, next verification.

Per task, write result, evidence, and remaining checks once and briefly.
Separate verifications actually run from ones only proposed. Finish once the
evidence the goal needs is in place.
