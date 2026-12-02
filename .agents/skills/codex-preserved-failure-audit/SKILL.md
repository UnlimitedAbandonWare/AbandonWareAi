---
name: codex-preserved-failure-audit
description: "Use when a run preserves pre-existing/corrupt-pinned test failures across cycles · 고정 실패 감사"
---

# Codex Preserved-Failure Audit

40/314 non-verified 7d reports contain `preserved` — the same pinned
failures (e.g. old22=21/22, 71=68/71, "four corrupt-pinned expectation
conflicts, unmodified and preserved") are re-carried every cycle without
a per-failure decision. "All pre-existing" is never a verdict (verify-v2
rule); each preserved failure needs a classification and an owner action.

## When

- A focused suite keeps the same failure count across runs and the
  report says `preserved`, `retained`, `unmodified`, `baseline fail`, or
  `corrupt-pinned`.
- You are tempted to write "pre-existing failures" as a blanket excuse
  for a PARTIAL.
- A pinned expectation may itself be corrupt (fixture drift, stale
  golden, renamed contract) — the failure is the pin's, not the
  product's.

## Do

1. List each preserved failure: test id, first-seen run, expectation
   literal/hash, and the input SHA it was pinned against.
2. Classify per failure, with evidence:
   - `pin-corrupt`: expectation contradicts current contract/spec SSOT →
     fix the pin (minimal line), re-run RED→GREEN on that single test.
   - `real-regression`: product drifted from a still-valid pin → route
     to a source brief; do not weaken the assert.
   - `environmental`: missing device/auth/live dependency →
     `run=not_observed` or `auth-blocked`, excluded from pass counts.
   - `unproven`: cannot classify from available evidence → stays out of
     "pre-existing" claims; report as its own line with
     `stale-candidate` semantics (suspicion, not confirmed staleness).
3. For each `pin-corrupt` fix keep the original failing assertion text
   in the journal preimage so the drift is auditable.
4. Verdict math: PASS counts only tests actually run this cycle;
   `pin-corrupt`-fixed tests count after their own GREEN; every other
   bucket keeps its own count line.

## Rules

- Never delete or skip a pinned test to reach GREEN; never weaken an
  assertion to match the product.
- A failure preserved in ≥2 consecutive runs without classification is a
  defect in the report, not in the code.
- Suite-wide "all pre-existing" claims need per-failure evidence refs.

## Output

Failure table `id | class | evidence | action`; verdict counts split by
`run-pass / run-fail / pin-fixed / not_observed / auth-blocked`.

## Boundary (vs existing skills/rules — no duplication)

- `regression-check` step 5 issues a single `PRE_EXISTING` ticket per
  re-run baseline failure; this skill is the audit pass that classifies
  those tickets instead of re-carrying them.
- verify-v2 (`awx.debug.verify.v2` hard rule) forbids blanket
  "all pre-existing" claims; this skill operationalizes the required
  per-failure evidence. Consistent — it reuses the same field names
  (`not_observed`, `auth-blocked`, `stale-candidate`).
- `demo1-behavior-ratchet` handles landed-behavior reverts; this skill
  handles the report-side classification of recurring failures.

## Evidence basis (7d journal mine, data/agent-handoff/codex-autonomy/*/journal.json)

Counts: 40/314 non-verified reports contain `preserved` (journal-mine
line-level `preserved` mentions: 118; see
`data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv`,
`partial-reasons.tsv`, drafts/README.md).
Anchors: `a3-initialscope-20261026-01808314` (21/22, 68/71
corrupt-pinned), `a3-r5-register-doc-update-20261026-f455e030`,
`b5-test-alignment-20261026-fc3b9240`,
`b10-display-evidence-20261026-sol61` (wiki lint100 preserved),
`chrome-local-incident-20261025-8b62d941`.
