---
name: demo1-vibe-selfask-judge-auto
description: "Use when a demo-1 task is about to ask an approval quiz or resolve a gated conflict - run Self-Ask judge first · 자기 판정 — triad engine: scripts/selfask_triad.py"
---

# demo1-vibe-selfask-judge-auto

Contract `DEMO1-DEVIN-SELFASK-JUDGE-AUTO-VIBE-20260929`. Purpose: reduce approval quizzes during vibe work. Before asking the user, run the decision path below. Reversible local/minimal work proceeds as `AUTO`; only genuinely irreversible, costly, or policy-owned work can become one final `ASK_ONCE`.

This skill is the judgment layer, not the default-answer table. First use [demo1-codex-auto-decide](../demo1-codex-auto-decide/SKILL.md) and `scripts/codex_question_classifier.py`; if a table row such as `D42`, `D43`, or `D44` matches, follow that row and record `AUTO_DECISION` instead of running a redundant deliberation.

## Mandatory loop before any user-facing ASK

1. **POSITIVE** — choose one minimal, local, reversible implementation and write its evidence: live file, command output, receipt, or existing SSOT path.
2. **NEGATIVE** — write the HOLD/shrink alternative and its risk. Name every boundary the positive path touches: lease, foreign journal, secret, hard rule, remote write, production, paid cost.
3. **COUNTEREXAMPLE** — write one or two concrete failure modes that would break POSITIVE, such as a foreign lease, stale preimage, dry-run/write mismatch, hidden hosted mutation, or missing approval scope. A live counterexample shrinks or discards POSITIVE.
4. **NEUTRAL JUDGE** — output exactly one verdict, with no option list or metaphor:
   - `AUTO:<choice> + reason + evidence` — proceed without asking.
   - `ASK_ONCE:<irreversible target> + question(1 only)` — only when no reversible local path exists and the target truly needs user authority. Two questions means HOLD.
   - `HOLD:<blocker> + resume condition` — when neither AUTO nor one fair question is justified.

## Classifier and D42-D44 alignment

- Run `python -B scripts/codex_question_classifier.py --text "<question>"` when a user-facing question is forming. `AUTO` continues the lane, `ASK_ONCE` is deferred to the final checkpoint, and `HOLD` holds only the blocked lane.
- `D42`: loopback OAuth/SOL 6.2 acceptance work inside the standing approved scope is AUTO. Production auth/DB/token copying, security bypass, privilege expansion, new paid cost, production deployment, or GitHub reflection keeps the lane in `ASK_ONCE`/hard hold.
- `D43`: read-only non-production remote-resource lookup and zero-cost/free-tier billing checks are AUTO. Unapproved hosted/remote create, write, upsert, reindex, registration, update, or delete — even with synthetic data — is `ask-remote-resource` and mandatory `ASK_ONCE`.
- `D44`: truncated directives and external UI-evidence requests are resolved by searching the workspace/local evidence first. Execute unambiguous lanes and use `CONTINUE_INDEPENDENT_LANES`; use `PARTIAL_INPUT` or `REMOTE_RESOURCE_UNVERIFIED` only for the lane that remains blocked.
- If resolver evidence is needed, use `python -B scripts/codex_auto_unblock.py resolve-question ...` read-only. `MATCHED` continues; `DENIED` does not run; `MISSING/STALE/UNVERIFIED` holds only the affected lane with `resumeWhen`.

## AUTO-eligible when local, reversible, and evidence-backed

- Local additive DDL through the existing dry-run/apply path, with no destructive migration edits.
- Gate/probe scripts, read-only diagnostics, snapshots, focused tests, loopback verification.
- Narrow patches inside declared scope with preserved preimage and passing preflight/lease gates.
- Skill, docs, agent-prompt, and task-evidence artifacts inside the approved write scope.
- Own lease heartbeat/wait and soft index-lock waiting.
- Independent lanes that can finish while another lane is held.

## ASK_ONCE / STOP — never AUTO

- Production or shared mutation/deletion, `DELETE`/`TRUNCATE`/`DROP`, or editing applied migration bodies.
- Git writes or remote reflection outside the single approved local-commit path; push is never automatic in dispatched work.
- New or over-budget cost, provider deletion, new external permission, auth/security policy change, production deployment, or irreversible action.
- Secret value reads, output, logs, or commits; credential copying; security bypass; forged approvals; 401/403/429 retries.
- Foreign lease or foreign in-progress journal takeover.
- Unapproved hosted resource mutation, even for synthetic data.

## Journal line after every verdict

```powershell
python -B scripts/work_journal.py note --root . --task <taskId> --kind plan `
  --text "SELFASK_JUDGE AUTO|ASK_ONCE|HOLD | <reason> | <paths>"
```

Record `AUTO` too. The verdict is evidence and prevents repeated questioning. In dispatched runs that prohibit extra writes, record the same line in the allowed task result file instead.

## Manual Orchestra / Antigravity linkage

Cross-client Antigravity work uses the manual Orchestra path only: `scripts/orchestra_signal.py` plus `scripts/orchestra_paste.py --continuation`; returns use `verify-finding` or `patch-report`, parent/task IDs are linked, currentness is checked, and resumed file state is reconciled with `scripts/lease_resume_check.py`. Never launch Antigravity as a hidden sub-executor, reuse or copy its OAuth material, auto-type into open windows, or accept unsigned/forged approvals. Those conditions are hard holds, not user questions.

## Selective triad activation

`scripts/selfask_triad.py` may be used for unresolved material conflicts after local checks: `dot_memory_source_conflict`, `patch_currency_uncertain`, `unverified_delivery_claim`, `repeated_unexplained_failure`, or `memory_regression_risk`. Routine relays, terminal ACK/RECEIPT cards, one authoritative deterministic check, and decisions matching a verified receipt or `decisionFingerprint` bypass triad execution. A verified T1/T2 opposing counterexample on a distinct `file:line` anchor holds `AUTO`.

## Historical-vs-current optimal-solution protocol (7 steps)

When a choice revisits a prior validated decision (or `AUTO_TRIGGER`/`know.py` surfaces `CDR-*`):
1. Read prior intent & metrics via `python -B scripts/orch/know.py <topic> --json` (`configs/decision-rationale-registry.json`, SHA-256 verified).
2. Contrast against live source & runtime environment; never inject unverified history.
3. Evaluate `validConditions` vs current constraints; treat context hints as advisory context, never an override vote.
4. Search for concrete counterexamples (`CDR.counterexamples` + independent focused check).
5. Run a paired experiment on identical conditions only when `revalidateWhen` triggers are met.
6. Select & apply the optimal strategy for the current environment (preserve working paths; avoid legacy bias and novelty bias alike).
7. Record verified conditions + `revalidateWhen` back into scoped docs/registry rather than prompt bloat.

## Anti-patterns

- Turning a reversible local choice into “choose 1/2/3”.
- Packing two questions into one `ASK_ONCE` card.
- Ending a turn because one lane is uncertain while independent runnable lanes remain.
- Weakening lease, secret, Git, security, or cost boundaries through the loop.
- Omitting the counterexample because POSITIVE looks safe.
- Re-asking after the same conditions already have a recorded `SELFASK_JUDGE` or `AUTO_DECISION` verdict.
