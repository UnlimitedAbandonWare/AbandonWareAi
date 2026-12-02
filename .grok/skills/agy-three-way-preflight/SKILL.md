---
name: agy-three-way-preflight
description: "Use before any Desktop demo-1 source write: three-way preflight gate · 소스 쓰기 전"
---

# agy Source-Edit Three-Way Preflight

Ported from `.agents/skills/demo1-source-edit-three-way-preflight/SKILL.md` for
Grok/Antigravity use. Freeze one redacted EvidenceSnapshot and create exactly
three logical review packets before application-source mutation. The default
process mode is `single-agent-logical-roles`; do not spawn mandatory subagents.

## Fast-Path Exemptions (Skip Gate Completely)

Do NOT run this three-way preflight for:
1. **Read-only / Verification**: Analysis, log review, testing, status probes, and report generation.
2. **Non-Product / Documentation / Scripts**: Edits to Markdown (`*.md`), scripts (`scripts/*`, `tools/*`), configuration fixtures, or test assets outside production Java roots.
3. **Simple Local Quick Tasks**: Single reversible non-product files per `DEMO1-LOCAL-QUICK-TASKS.md`.
4. **Isolated Test Harnesses**: Focused unit tests or mock fixtures with dedicated target leases.
When exempt, proceed directly to target lease/preimage verification and execute with integer 0 exit.

## Fixed workflow

1. Confirm Desktop root, active sourceSets, declared targets, live file hashes,
   applicable source-owner guard, and verification commands. Do not run
   `git status`/`branch` as an ordinary source-edit gate (`AGENTS.md`
   `DEMO1-GIT-LOCAL-FIRST`). Git index/ref writes still use their own lock
   contract; an `index.lock` observation alone does not fail this preflight.
2. Freeze at most 20 evidence rows and one `evidenceSnapshotHash`. Use paths,
   hashes, counts, booleans, timings, and redacted reason codes only.
3. Run `POSITIVE_QUERY` over the frozen snapshot. Create two to four falsifiable
   scenario IDs.
4. Run `NEGATIVE_QUERY` over the same snapshot and exact Positive scenario-ID
   set. Acquire no evidence.
5. Run `NEUTRAL_QUERY` over Positive-Negative and Negative-Positive. Acquire no
   evidence and apply the fixed goal-score formula.
6. Set HOLD when order or decisive-evidence sets differ, score is below 50,
   ownership/verification is missing, or a safety gate fails.
7. On stable APPLY, emit `nextWorkflow=existing-source-owner-guard`; this skill
   never edits source itself. On HOLD/REJECT emit `nextWorkflow=none` and one
   `nextSingleProof`.

## Invariants

```text
canonicalQueryCount=3
processMode=single-agent-logical-roles
no-fourth-reviewer=true
majorityVote=false
neutralMayAcquireEvidence=false
rawPromptStored=false
rawResponseStored=false
largeArtifactMode=path-plus-hash
desktopFinalProof=evidence_needed
```

Read `.agents/skills/demo1-source-edit-three-way-preflight/references/preflight-contract.md`
for exact packet fields, size bounds, score, and failure classes. Route an
explicitly authorized Notebook Y-drive source edit to the existing repository
guard; do not create a second lease, compare-and-swap, PatchDrop, or mutation
protocol.

## Stop conditions

Stop with HOLD for `source-owner-unproven`, `dirty-overlap`,
an index-dependent operation with `index-lock-present`, `snapshot-unfrozen`, `scenario-coverage-mismatch`,
`order-unstable`, `canonical-query-count-invalid`, missing verification, or
`tri-preflight-timeout` after `preflightWallClockMaxSeconds=120`. Reject on
redaction failure or undeclared source write.

For an index-independent edit or a prior GPU HOLD, verify the declared file target
manifest directly (`__patch_drop__/source_edit_session.ps1 -Action status -TargetManifest <file>`)
without invoking external deprecated skills. A lock observation alone does not fail this
preflight: require the existing scoped lease, writer, target-manifest and immediate
preimage checks. This changes no query count, score, order-stability, or authority gate.


Inspect the returned scoped lease/preimage verification before the next separate tool call.
Required precheck actual exit must be integer 0 with complete success; `isError`,
nonzero, missing/null exit or UNKNOWN stops dependent apply/seal/finish. A stable
APPLY packet alone is not the source-owner gate. Preserve the failed receipt and
any later attempt's distinct runId; do not chain a write after an uninspected result.
