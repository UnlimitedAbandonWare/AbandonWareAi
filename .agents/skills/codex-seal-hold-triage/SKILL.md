---
name: codex-seal-hold-triage
description: "Use when checkpoint apply/Seal refuses a source write on secret-pattern or defensive-literal scan · 씰 보류 분류"
---

# Codex Seal-Hold Triage

Recurring (≥10 events in the 7d journal mine): `codex_work_checkpoint.py
begin/apply` or Seal refuses a write with `secret-pattern` /
`defensive-literal` (raise site `scripts/codex_work_checkpoint.py:1084`)
and the journal ends `HOLD`/`blocked` with no retry — even when the
flagged line is an inherited synthetic fixture, a test literal, or a
defensive guard string, not a real secret. The scan is doing its job;
the gap is the missing triage procedure after it fires.

## When

- `codex_work_checkpoint.py begin/apply`, `Seal`, or native apply refuses
  with `secret-pattern`, `defensive-literal`, `project-local
  secret-pattern`, or `apply refuses` at file:line.
- A run ends `HOLD`/`blocked`/`PARTIAL` solely on the refusal while the
  flagged literal is plausibly a fixture or guard string.
- NOT for: a line that could be live credential material — that routes
  to `demo1-git-secret-guard` and never gets rewritten to fit.

## Do

1. Read only the flagged line + ±3 context — never dump the file, never
   print the literal itself into the report (describe shape:
   `key-name-like`, `hex-long`, `url-with-token`, `fixture-string`).
2. Classify:
   - `real-secret-shape`: could be live credential material → stop, mark
     `secret-suspect`, route to `demo1-git-secret-guard`; do not rewrite.
   - `synthetic-fixture`: inside `src/test`, `fixtures/`, `red/`,
     `harness/` paths or obviously dummy values → re-issue apply scoped
     to that path class, or relocate the literal behind the existing
     allowlisted fixture pattern (path-scoped recognition already exists
     per the b9-fixture-r2 case).
   - `defensive-code-literal`: a guard string in product source (e.g.
     "Authorization" label checks) → split the change so the flagged
     literal arrives via the smallest standalone preimage commit path
     the checker accepts, or request a scoped seal exception in the
     journal.
   - `scan-bug`: flagged line matches nothing secret-shaped → record
     `policy-conflict` with file:line + pattern id, keep the write
     pending, surface in handoff — no silent bypass.
3. Re-issue exactly once per classification; a second identical HOLD
   means escalate with the classification evidence attached, not retry.
4. Journal the triage: `seal-hold -> class -> action -> exit`.

## Rules

- Never paste, log, or echo the flagged literal; pattern id + file:line
  + shape only.
- Never edit the scanner/seal to make a write pass; never bypass.
- Fixture literals stay synthetic — no real-looking values invented to
  satisfy a test.
- One retry per classification, then escalate; `HOLD` retained is a
  valid outcome, not a failure of the run.

## Output

`seal-hold[class] file:line -> action -> exit|escalated` plus journal
ref. Verdict keeps the refusal honest: a retained HOLD with a recorded
classification is `PARTIAL`(blocked), never silently `DONE`.

## Boundary (vs existing skills/rules — no duplication)

- `demo1-git-secret-guard` owns the scan side (staged-blob/tree/history
  secret detection); this skill owns the post-refusal triage on the
  worker side and defers `real-secret-shape` cases back to it.
- `codex-candidate-live-promotion` Do step 3 already calls into this
  flow ("switch to the seal-hold triage flow"); this skill is that flow.
- `scripts/codex_work_checkpoint.py` seal mechanics stay untouched — no
  scanner edits, no exception flags, no `--no-verify`-style bypass.

## Evidence basis (7d journal mine, file:line anchors)

- `data/agent-handoff/codex-autonomy/astra-ctrl01-r2-8f9e85d4/journal.json:26`
  — CHECKPOINT_SEAL BLOCKED, secret-pattern at own
  `test_real_procedure.py:L47`, exit2, no retry/bypass.
- `data/agent-handoff/codex-autonomy/astra-independent-p03-r2-20261031-1e355926/journal.json:26`
  — seal HOLD at `P03R2PropagationTest.java:62`,
  `local-validation-failed`, retained without retry.
- `data/agent-handoff/codex-autonomy/astra-a01a02-20261031-49c984d9/journal.json:26`
  — seal HOLD at `candidate/scripts/run_verified_command.py:L525`,
  source unchanged.
- `data/agent-handoff/codex-autonomy/fourview10-clean-r1-e63a68be/journal.json:18`
  — apply denied exit2 at
  `candidate/scripts/chat_rag_golden_browser.js:L154`.
- `data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv:L41`
  — b9-fixture-r2: project-local secret-pattern at isolated fixture L3,
  inherited synthetic fixture, path-scoped recognition exists.
- `data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv:L46`
  — c10-relay-ux-candidate: seal secret-pattern at test L94, exit1
  twice, PARTIAL.
- `data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv:L18`
  — a9-source-integration: native checkpoint begin secret-pattern false
  positive.
- `data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv:L105`
  — devin-wave5: checkpoint begin HOLD, firstBlockingRule=secret-*.
- `data/agent-handoff/devin-skills-gap-261031/journal-mine.tsv:L350`
  — s10-state-contract-review: guard seal HOLD reviewed without bypass.
