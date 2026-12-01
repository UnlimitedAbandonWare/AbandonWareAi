---
name: codex-candidate-live-promotion
description: "Use when an isolated candidate went GREEN but canonical install / live 18180 verify is still NOT_RUN · 후보→실물 승격"
---

# Codex Candidate → Live Promotion

The single most common PARTIAL ending in codex-autonomy journals (7d mine,
431 journals 2026-10-24..31: 57/314 non-verified reports end with
`NOT_RUN`, 75 mention live-verify missing): an isolated fixture candidate
goes GREEN, then the task closes as "canonical install / shared
integration / live18180 NOT_RUN" — and the next task re-does the same
RED→GREEN on canonical. This skill is the promotion ladder that turns a
verified candidate into a verified install, inside the same scope whenever
the brief allows writes to the named targets.

## When

- The report would end with `candidate verified; live/shared/canonical
  NOT_RUN`, `live18180 not run by scope`, `product writes0`, or
  `deployment0` while the brief names writable canonical targets.
- An isolated fixture passed RED→GREEN and the remaining Acceptance item
  is "install to canonical path" or "verify on live 18180".
- NOT for: briefs scoped to candidate-only/handoff, HOLD targets, or
  targets under a foreign live lease.

## Do

1. Preflight the canonical targets exactly as an ordinary source write:
   three-way preflight (`$demo1-source-edit-three-way-preflight` →
   NEUTRAL_QUERY must return APPLY), source-owner/lease claim via
   `agent_scope_lease.py claim`, journal scope registered via
   `scripts/work_journal.py`. Promotion grants no extra authority.
2. Preimage the canonical targets (`scripts/codex_work_checkpoint.py`
   backup or `scope-targets` preimage) and record base SHA-256. If the
   live target SHA differs from the candidate's base SHA, stop promotion,
   mark `drift`, and rebase the candidate first — the staged-copy
   staleness check `python -B scripts/patch_rebase_check.py file --base
   <preimage> --staged <candidate> --live <target>` is the decider
   (FAIL → hunk-by-hunk 3-way, never a blind whole-file copy).
3. Install via the native checkpoint apply path only — no manual
   copy. If the seal/secret-pattern/defensive-literal scan refuses, do
   not retry the same payload; switch to the seal-hold triage flow
   (classify the flagged literal, never edit the scanner).
4. Re-run the same focused test set against the installed source with
   per-run Gradle outputs (`-Pawx.splitBuildOutputs=true`
   `-Pawx.buildHostId=<run>`). GREEN on the identical input SHA is
   required; a fresh XML under `build/<hostId>/test-results/` is the
   proof — a configured path is not a completed build.
5. Live verify (free by user rule 2026-10-22; standard path
   `C:\Users\nninn\grokbot-tools\reload\Request-Reload.ps1` or scoped
   PID kill after command-line check): restart only processes whose
   command line resolves to this root, run the scoped smoke/verify
   script, and record `live=PASS|auth-blocked|not_observed` separately
   from `build=PASS`. 401/403 → `auth-blocked`, never DOWN, never retry.
6. Journal: `install` event with preimage SHA + test XML path + live
   evidence path. Verdict DONE only when every declared Acceptance line
   has its own evidence; unrun items stay `run=not_observed` (verify-v2
   field separation, never merged into a pass count).

## Rules

- Never promote a candidate whose preimage SHA mismatches the live file.
- Minimal diff on canonical: install exactly the candidate diff — no
  drive-by edits, no formatting normalization.
- One failure class per report line; "isolated GREEN" never counts as
  "live verified".
- Existing gates unchanged: work-ledger journal, checkpoint preimage,
  three-way preflight, redaction, no secret literals in logs.

## Output

`install=done|skipped(reason)`, `focused=<pass>/<total> @xml-path`,
`live=PASS|auth-blocked|not_observed`, plus evidence paths.

## Boundary (vs existing skills — no duplication)

- `regression-check` covers focused RED→GREEN only; it ends before
  install. This skill starts where it ends.
- `demo1-dev-reload` owns compile+ForceRestart mechanics; this skill owns
  the decision/ladder (when promotion is allowed and what evidence each
  rung needs).
- `demo1-work-ledger` / `demo1-source-edit-three-way-preflight` /
  `demo1-lease-conflict-autoflow` are invoked as gates, not replaced.
- `demo1-agent-code-evidence-gate` is a review-only verdict gate; it
  grants no apply/promotion authority and stays unchanged.

## Evidence basis (7d journal mine, data/agent-handoff/codex-autonomy/*/journal.json)

Counts: 431 journal files mined; 57/314 non-verified reports contain
`NOT_RUN`, 75 mention live-verify missing (see
`data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv`,
`partial-reasons.tsv`, drafts/README.md).
Anchors: `a1a2-source-install-20261026-c9286019` (live18180 not run by
scope), `b10-display-evidence-20261026-sol61`, `b6-engine-boundary-20261026`,
`b8-p2-production-zero-20261026-9c382412`, `c14-m6-20261026-d284c023`,
`sol-auto10-wp08-caller-r2-20261031-50da5d33`.
