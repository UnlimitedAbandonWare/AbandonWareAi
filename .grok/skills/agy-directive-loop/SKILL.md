---
name: agy-directive-loop
description: "외부 에이전트(Devin 등) 구현 보고서의 완료 주장·증거를 검토해 판정 또는 후속 답장 지시서를 작성할 때. PASTE_DEVIN 첫 줄은 @demo1-vibe-max-agency. 보고서 없는 신규 지시서는 agy-directive-writer, 주장별 판정 근거는 agy-report-review."
---

# Grok directive loop

Port of `.agents/skills/demo1-devin-directive-loop/SKILL.md` (source SSOT).
Institutionalizes the handoff cycles: draft directives, review external-agent
reports, and close loops without regressing to pre-fix instructions or
re-auditing verified items.

## When

- A Devin/external-agent work report arrives and the user (or Codex) asks what
  to answer.
- A source-modification directive (지시서) must be handed to an external agent.
- A multi-round patch-review loop shows repeated friction (test-count disputes,
  provenance disputes, scope creep).

Not for: single-seam live debugging in this checkout, Meta Display lens content,
PatchDrop bundle ingestion, or report verdict grading itself (use
`agy-report-review` / `scripts/grok_batch_review.py` / `agy-sol-pair-verify`).

## Mode classification (pick exactly one first)

| Mode | Trigger | Output |
| --- | --- | --- |
| DRAFT | New ZIP/brief, directive needed | Directive doc with boundary + priority table (see `agy-directive-writer`; PASTE_DEVIN_* gets `@demo1-vibe-max-agency` as the first line) |
| REVIEW | Agent report arrived, reply needed | Delta-only reply covering new gaps |
| CLOSE | Acceptance criteria met | Confirm under Project Root, stop |

PASTE_DEVIN_* directives carry this exact first line — no omission, no added
skill list, no substitution:

```text
@demo1-vibe-max-agency
```

The old multi-skill preset is retired. Do not cite it as a current contract.

## REVIEW mode rules (delta-only)

1. Split the report's claims into the evidence tiers below; reply only to items
   whose tier is unproven or internally contradictory.
2. Never re-audit items already accepted with linked evidence; list them as
   kept (유지). Never widen scope to dissolve a blocked lane.
3. Every challenged claim gets at least one falsifying condition or a
   counterexample source (official docs with 확인일), not bare skepticism.
4. Check the recurring-pitfall set before writing the reply — test-count
   disputes, provenance (preimage vs reconstruction) disputes, scope creep,
   `historical` runs re-presented as current; skip entries whose premise is
   absent from this report.
5. Independent claim grading / batch review of worker output runs on
   `gpt-6.2-sol` SOL review lanes (`agy-report-review` §D,
   `scripts/grok_batch_review.py`, `agy_fleet_sol_packet`, or
   `scripts/agy_codex_sol.py` for a focused independent review); the reply only
   cites their verdicts.
6. Reply skeleton (short, Korean unless the user asked otherwise):
   - 확인·유지할 성과 (1-2 lines)
   - Numbered remaining targets, each with: observation / why still unproven /
     exact verification or minimal fix / forbidden workarounds
   - Close conditions and report split: source edited / tests / runtime
     reflected / remaining blockers

## Evidence tiers (every claim maps to one)

- `live_success`: real app path, requestId-linked from input to delivery.
- `degraded_honest`: insufficient-evidence/fallback returned honestly.
- `provider_direct_only`: direct provider call succeeded; Java adapter/router
  path unproven.
- `auth_blocked`: owner session or credential required (local/owner lane);
  never resolve by weakening security. External provider API 401/403 are not
  this tier — classify per `docs/API_ROUTING_SPEC.md` §External API failure
  classification (401=`KEY_INVALID_OR_EXPIRED`; 403 body → `PLAN_GATE` vs
  `FORBIDDEN_REGION_OR_IP`).
- `not_observed`: cause undetermined; leave as-is instead of guessing.
- Side labels: `billing_unverified` (billing not proven either way),
  `baseline_missing` (no comparison baseline), `historical` (ran before the
  final source state).

## Test-accounting integrity

- Bind each run to its XML path, command, exit code, and source state; never
  sum different runs into one pass count. State subset relations (B ⊂ F)
  explicitly.
- Mark pre-final-source runs `historical`; re-verify only the affected surface
  on final source.
- Preserve prior result dirs before reruns; distinguish cache/UP-TO-DATE from
  real execution.

## Provenance and authority

- A reverse-engineered original is `reconstructed_preimage`, never a preserved
  preimage. Lease/checkpoint-scope violations keep the original record and link
  to a new cycle; no overwrites.
- Git stays fully excluded in this loop, read commands included, unless the
  active brief explicitly names a read-only repo-inspection command.

## DRAFT mode skeleton

1. Scope/integrity table (SHA-256, file counts) and unverified limits.
2. No-change boundary: Git forbidden, secrets/ports/namespaces preserved, do
   not redo already-fixed seams.
3. Priority table: confirmed / conditional (with trigger conditions) /
   not-reproduced.
4. Per item: evidence (file·line) → reproduce failure first → minimal fix →
   regression test → completion condition. Control cases mandatory (conditions
   that hide the symptom).
5. Report format: changed files + hashes, and a table separating mock / build /
   live boot / real API / browser evidence.
6. Preserve current scope/non-goals and per-artifact required delivery methods,
   environments, exact destinations, versions and proof in the task's state
   record. DRAFT and final delivery use the same state; attachment never
   substitutes for a required local save.

## Anti-regression close-out

- On CLOSE, record accepted results in `docs/PROJECT_STATUS.md` via
  `scripts/status_doc.py` when that file is explicitly in scope; otherwise keep
  the result in the task handoff folder. When an instruction changes, land it
  in AGENTS.md or skill BEGIN/END markers only when those files are explicitly
  in scope. The next session starts from the new baseline and never
  re-litigates closed items without new evidence.
- Follow goal-complete-stop for termination. Do not expand work to erase a
  `not_observed` or `auth_blocked` item.
- Before claiming all deliveries complete, run the task-aware reject-complete
  check with the latest actual user instruction ref/revision and verified
  environment. Missing proof stays incomplete; report matching pre-existing
  files without claiming authorship.

## Devin queue intake (2026-11-29 live)

Current intake for auto-accepted Devin work is the single managed queue of
`devin_dispatch.ps1`; the same request is registered exactly once. Grok Bot's
amplified `PASTE_DEVIN_*` directives route there with `@demo1-vibe-max-agency`
as the first line. Execution status and evidence then flow through the
`agy_fleet` MCP / `devin_sub` exact receipts, with `devin-fleet-progress/v1`
for pinned continuation DAGs. The older `data/agent-queue/devin.md` +
`scripts/devin_queue.py` path is historical — confirm the live intake via
`data/agent-handoff/LIVE_STATE.md` §0.

## Channel

Draft replies and verdict notices to the user go through the normal reply; ops
coordination lines go to `GROK_DOT_CHANNEL.md` via `chan.py` or
`GROK_INBOX_FOR_DOT.md` — one line, never a re-litigation of closed items.
