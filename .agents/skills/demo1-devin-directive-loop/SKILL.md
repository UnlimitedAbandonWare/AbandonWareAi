---
name: demo1-devin-directive-loop
description: "demo-1 Devin 등 외부 에이전트 구현 보고서의 완료 주장·증거를 검토해 판정 또는 후속 답장 지시서를 작성할 때. 보고서 없는 신규 지시서·목표 계약·일반 테스트 로그 판정에는 쓰지 않음."
---

# Demo1 Devin Directive Loop

Institutionalizes the 2026-09-21/22 madwain + ma33in handoff cycles: draft
directives, review external-agent reports, and close loops without regressing
to pre-fix instructions or re-auditing verified items.

## When

- User pastes a Devin/external-agent work report and asks what to answer.
- User asks for a source-modification directive (지시서) to hand to an external agent.
- A multi-round patch-review loop shows repeated friction (test-count disputes,
  provenance disputes, scope creep).

Not for: single-seam live debugging in this checkout (use the seam's primary
skill), Meta Display lens content, or PatchDrop bundle ingestion.

## Mode classification (pick exactly one first)

| Mode | Trigger | Output |
| --- | --- | --- |
| DRAFT | New ZIP/brief, directive needed | Directive doc with boundary + priority table |
| REVIEW | Agent report arrived, user asks for reply | Delta-only reply covering new gaps |
| CLOSE | Acceptance criteria met | Confirm under Project Root, update status doc, stop |

## REVIEW mode rules (delta-only)

1. Split the report's claims into the evidence tiers below; reply only to
   items whose tier is unproven or internally contradictory.
2. Never re-audit items already accepted with linked evidence; list them as
   kept (유지). Never widen scope to dissolve a blocked lane.
3. Every challenged claim gets at least one falsifying condition or a
   counterexample source (official docs with 확인일), not bare skepticism.
4. Check the recurring-pitfall catalog in
   `references/review-loop-patterns.md` before writing the reply; skip entries
   whose premise is absent from this report.
5. Reply skeleton (short, Korean unless the user asked otherwise):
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
  preimage. Lease/checkpoint-scope violations keep the original record and
  link to a new cycle; no overwrites.
- Git stays fully excluded in this loop, read commands included.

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
   environments, exact destinations, versions and proof in the existing task
   `state.md` via `demo1-session-state-checkpoint`. DRAFT and final delivery use
   the same state; attachment never substitutes for a required local save.

## Anti-regression close-out

- On CLOSE, record accepted results in `docs/PROJECT_STATUS.md` via
  `scripts/status_doc.py`; when an instruction changes, land it in AGENTS.md
  or skill BEGIN/END markers. The next session starts from the new baseline
  and never re-litigates closed items without new evidence
  (DEMO1-STALE-HANDOFF-REFERENCE).
- Follow `$demo1-goal-complete-stop` for termination. Do not expand work to
  erase a `not_observed` or `auth_blocked` item.
- Before claiming all deliveries complete, run the task-aware `reject-complete`
  command documented in `demo1-session-state-checkpoint` with the latest actual
  user instruction ref/revision and verified environment. Missing proof stays
  incomplete; report matching pre-existing files without claiming authorship.

## Devin queue intake (ECONOMY §2, 2026-10-11)

Devin 세션은 시작할 때 `data/agent-queue/devin.md` 맨 위 `[ ]` 1건을 꺼내(`python -B scripts/devin_queue.py next --claim --session <이름>`) 처리하고, 끝나면 `done`으로 표시한 뒤 다음 항목으로 넘어간다. Grok Bot이 증폭한 `PASTE_DEVIN_*` 지시서가 이 큐로 들어온다.

## References

- `references/review-loop-patterns.md` — recurring failure-pattern catalog
  with official-contract notes.

## 병합 노트 (2026-10-11)

`demo1-devin-task-fit`은 이 스킬로 redirect 병합 — 붙여넣은 지시서 분류 잘 맞음/조건부/안 맞음은 `devin_brief_lint.py` GOOD·SPLIT·HANDOFF로 판정.

다음: demo1-agy-directive-writer, demo1-devin-source-orchestrator
