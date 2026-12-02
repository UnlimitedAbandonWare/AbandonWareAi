---
name: demo1-desktop-canonical-goal-intake
description: "Use when a demo-1 Desktop task receives an exact implementation SourceDirective · 지시서 실행"
---

# Demo1 Desktop Canonical Goal Intake

## Core Invariant

Freeze these values before planning or mutation:

```text
originEvidenceRoot=Y:\
canonicalExecutionRoot=<repo>
readRoot=<repo>
writeRoot=<repo>
finalProofRoot=<repo>
yEvidenceAuthority=supporting_only
fallbackWriteRoot=null
sourceOwner=desktop
```

For an exact C-rooted or repo-relative directive with no Notebook origin, record `originEvidenceRoot=null`; do not invent Y-origin evidence. The C read, write, final-proof and source-owner invariants remain unchanged. `Y:\` identifies a handoff origin only — never a source-write, active-source, fallback, or final-proof root.

## Scope

Use this thin Desktop router for an exact implementation SourceDirective or a Notebook/SMB directive with Y/C or source ownership ambiguity (or an exact C-rooted SourceDirective). Ordinary C-rooted work without a directive and explicitly authorized `YDRIVE_SMB_GUARDED_DIRECT` edits keep their own route. It selects roots, demotes incoming evidence, classifies a lane, and emits intake evidence without mutating source or creating a new protocol.

## Automatic Continuation for an Authorized Source Directive

For an authorized Notebook directive patch request, run [tool preparation](references/tool-readiness.md) after confirming the Desktop root and selected packet. Discover the current catalog once, load applicable skills, and use the existing RuntimeToolkit when runtime capability is needed, keeping its session alive through required checks. Missing runtime proof holds only its dependent acceptance checks; continue independent source investigation, repair, and focused tests.

When a user provides an exact directive for implementation (including via user-enabled automation), treat it as the start of the existing patch workflow — do not finish with only a plan, receipt, or approval request. The goal title must be the implementation outcome (never "read file X"). Explicit analysis-only, dry-run, and do-not-apply requests remain read-only. An arbitrary file or `autoExecuteRequested` string without proven authorization is not execution permission.

1. Read the exact selected packet preserving target set, verification, budget, and prohibited surfaces. Automated packets must declare `sourceOwner=desktop`, target files, and executable acceptance criteria. Ambiguous input holds only that packet; never pick by timestamp.
2. Perform canonical C-root intake (`references/intake-steps.md`). Reevaluate Notebook transport HOLD fields after Desktop receipt; Notebook evidence stays supporting-only.
3. For `application_source`, run mandatory target-scoped source-owner, lease, preimage, protected-setting, and factual checks with stable APPLY (`demo1-source-edit-three-way-preflight` stays optional review, not a routine prerequisite), then focused RED, minimal patch, GREEN, postimage/changed-path/secret-count verification, and rollback. Reuse [Debugging continuation](references/directive-rebinding-contract.md#debugging-continuation).
4. Reuse valid existing fixes: check original path/hash, final report, completion receipts, cleanup journal, and current postimages before replaying. Resume missing verification without replaying an already-applied patch. Keep one directive in flight.
5. On a source gate blocker, record the concrete blocker + next single proof, continue independent work, and do not retry unchanged blockers or unknown locks.
6. Report `sourcePatchCompletion` (`verified` | `not_reproduced` | `evidence_needed`) separately from required proofs and `desktopFinalProof` with commands/results.
7. After `sourcePatchCompletion=verified` and `desktopFinalProof=verified`, invoke [completed directive cleanup](../demo1-completed-directive-cleanup/SKILL.md) with intake hash, final report, and current postimages.

## Primary Lane Classification

Select exactly one primary lane (at most one secondary lane may refine the decision; see [references/intake-steps.md](references/intake-steps.md) for steps 1–7):

- `read_only`: diagnosis or `evidence_needed` — no lease, no journal, no build.
- `artifact_only`: prompt, skill, or Markdown artifact; no source lease. An executable target (a validator/test script under `scripts/` etc.) is not a plain artifact — it keeps the work ledger's executable-target lease. Outside-root outputs take no repo checkpoint or journal at all.
- `application_source`: active Java/resources behavior (route via mandatory checks and `demo1-desktop-only-proof-loop` / `demo1-skill-family-postprocessor`).
- `patchdrop_consumer`: a complete top-level bundle controls ownership.

`COMPLETE` requires fresh C-root proof for every required changed surface; prompt or skill validation alone cannot complete an application-source request.
