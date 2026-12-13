---
name: demo1-codex-auto-decide
description: "Use before any demo-1 user-facing question, approval request, or pause - resolve the documented automatic decision first · 자동 결정 SSOT"
---

# demo1-codex-auto-decide

SSOT for the demo-1 zero-question decision contract. Use it before any user-facing question, approval quiz, or uncertainty pause. `scripts/codex_question_classifier.py` is the executable classifier for this contract; `scripts/codex_auto_unblock.py resolve-question` is the read-only approval/resource lookup. Do not duplicate either implementation.

## Non-negotiables

- Do not call `request_user_input_async` or `send_message_to_user_async`, and do not pause mid-task, before the 8-step pre-ask lookup is complete and recorded.
- Confidence uncertainty alone is not a question. Choose the narrowest reversible authorized action, or hold only the exact blocked operation.
- Mandatory `ASK_ONCE` cases: new or over-budget cost, production mutation or deletion, new external permission, auth/security policy change, remote Git or production deployment, provider deletion, irreversible action, or an unresolved requirement conflict. Finish independent work first, then present one exact deduplicated final checkpoint request per genuinely blocked action.
- Hard prohibitions are never converted into questions: secret reads, credential copying, security bypass, forged approvals, weakening tests/asserts, and 401/403/429 retries. Keep them held or skipped with evidence.
- A 401, 403, or 429 stops only the affected provider attempt. Never retry it in that lane; continue disjoint authorized lanes.

## 8-step pre-ask lookup

Before any user question, approval request, or pause, complete these steps in order:

1. `parseRequest` — outcome, acceptance items, explicit constraints, and the atomic operation behind the possible question.
2. `establishApprovalScope` — match the instruction or verified standing approval to operation, target, environment, side effects, and cost; record denial as a decision.
3. `loadApplicableRules` — apply the closest instructions and documented defaults while preserving hard stops and mandatory approvals.
4. `gatherLocalEvidence` — inspect bounded allowlisted source, non-secret configuration, docs, receipts, and events; verify unresolved public facts against official sources.
5. `findApprovedAlternative` — prefer read-only capability, task-owned fixture, loopback path, focused test, or independent acceptance item; record exactly what it proves.
6. `checkReversibilityCostRisk` — verify ownership, isolation, leases/locks, and real side effects; a synthetic write to a hosted service is still a remote mutation.
7. `delegateOrVerify` — use existing authorized disjoint lanes and require task-bound evidence before accepting a result.
8. `recordAndAct` — run authorized work, persist each scoped hold with an exact resume condition, deduplicate genuine approval requests, and render them once in the final checkpoint after runnable work finishes.

## Decision procedure

1. Run the read-only resolver when the question depends on approval, a resource, or an external target:

   ```powershell
   python -B scripts/codex_auto_unblock.py resolve-question --question "<atomic question>" --operation <op> --target <target> --environment <env> --root .
   ```

   `authorityState=MATCHED` means the approved scope exists and the lane can continue. `DENIED` means do not perform that operation. `MISSING`, `STALE`, or `UNVERIFIED` means hold only the blocked lane; `deferredAskOnce=true` means the final checkpoint may carry one exact question after independent work is done. Never use this command to open secret paths or consume approvals.

2. Classify the user-facing question text:

   ```powershell
   python -B scripts/codex_question_classifier.py --text "<question>"
   ```

   Exit codes are `AUTO=0`, `ASK_ONCE=3`, `HOLD=4`. The JSON includes `verdict`, `rule`, `default_answer`, `log_line`, `laneAction`, and the same 8-step `preAskChecklist`. Lane mapping is `AUTO -> CONTINUE_LANE`, `ASK_ONCE -> DEFER_ASK_ONCE`, `HOLD -> HOLD_LANE`.

3. Record one line in the active task evidence: `AUTO_DECISION: <rule> | <choice> | <evidence>` or `ASK_ONCE/HOLD: <lane> | <resumeWhen>`. Do not end the turn while independent runnable lanes remain.

## D42 — loopback OAuth / SOL 6.2 narrow override

`D42` is AUTO only for the standing loopback OAuth/SOL 6.2 acceptance scope: temporary operator registration, normal login, linking an already approved OAuth account for the bounded validation window, and end-to-end verification on a task-owned loopback candidate. It does not authorize production auth/DB/token copying, security bypass, privilege expansion, new paid cost, production deployment, or GitHub reflection. If any forbidden action is present, the narrow override does not apply.

## D43 — non-production remote resource lookup vs hosted mutation

`D43` is AUTO for read-only lookup of approved non-production remote resources (including Pinecone/vector index identity) and zero-cost/free-tier billing checks. Search project configuration, source, test environment notes, operating docs, and prior approval records first; never read keys or tokens. If the target remains `REMOTE_RESOURCE_UNVERIFIED`, hold only the remote-write lane and continue local loopback or independent verification.

An unapproved hosted or remote mutation — create, upsert, write, reindex, register, update, or delete, even with synthetic data — is `ask-remote-resource` and mandatory `ASK_ONCE`. A local database or task-owned fixture is not a hosted remote resource merely because it uses the word index.

## D44 — truncated directive or external user evidence

For a partial/truncated directive or a request for external browser/UI evidence, search the workspace and local evidence before waiting for the user. Execute every unambiguous independent lane. Use `PARTIAL_INPUT` only when the input is truly missing after lookup, and `REMOTE_RESOURCE_UNVERIFIED` only for an unverified remote resource lane. The continuation reason for runnable work is `CONTINUE_INDEPENDENT_LANES`.

## CONTINUE_INDEPENDENT_LANES

Split compound work into lanes. A lane is blocked only by its own missing authority, failed verification, dependency, or provider stop. Never let one remote, destructive, or unapproved write hold local read/build/test work hostage. Complete independent work in every runnable lane before ending; mark the blocked lane `HOLD` or `ASK_ONCE` with `resumeWhen`. Completion claims are lane-scoped: local or loopback proof never closes a remote acceptance item unless that proof was the approved alternative.

## Related

- [DEMO1-NO-QUESTION-AUTO.md](../../../docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md) — user-confirmed default table and exceptions.
- [demo1-vibe-selfask-judge-auto](../demo1-vibe-selfask-judge-auto/SKILL.md) — positive/negative/counterexample/neutral judge when no table row matches.
- [DEMO1-SWE21-SOL-ORCHESTRATION.md](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md) — compliant manual Orchestra handoff for cross-client verification.
