---
name: agy-review
description: Evidence-grade completed fleet or batch results against acceptance criteria using agy_fleet evidence/SOL packets, devin_sub receipts, dual SOL 6.2 semantics, and optional agy_codex_sol.py adjunct review. Use for /agy-review.
argument-hint: [--manifest <fleet-progress.json>] [--batch-dir <dir>] [--run-id <id>]...
---

# /agy-review — evidence-graded result review

Request: $ARGUMENTS

Act as the agy-report-reviewer (`.grok/agents/agy-report-reviewer.md`) —
read-only verdict work. Review lanes may use Grok native `task` subagents for
bounded, disjoint read-only analysis; they never edit files.

## Inputs and evidence order

1. Parse $ARGUMENTS into `--manifest` (preferred managed fleet input),
   `--batch-dir` (legacy Grok batch directory), and `--run-id` filters.
2. Managed fleet evidence:
   - `agy_fleet_pulse(manifest_path=<manifest>, compact=true)` for stage
     counts, `solReview`, `reviewReceiptGaps`, and ATIF state.
   - `agy_fleet_evidence_batch(run_ids=[...])` or
     `agy_fleet_sol_packet(run_ids=[...])` for exact-run redacted packets.
   - `devin_sub_result` / `devin_sub_results_batch` and verifier receipts for
     exact states when needed.
3. Optional adjunct local SOL Ultra review:
   `python -B scripts/agy_codex_sol.py review --file <path>` or a bounded
   `exec` prompt. Treat the artifact as independent evidence only.
4. Legacy batch directories (`var/grokbot-grok-runs`) may still use:
   - dispatch lanes: `python -B scripts/grok_batch_review.py review --batch-dir <dir> [--run-id <id>]...`
   - lane status: `python -B scripts/grok_batch_review.py status --batch-dir <dir> [--run-id <id>]...`
   - verdict: `python -B scripts/grok_batch_review.py verdict --batch-dir <dir> [--run-id <id>]...`
   This lane is not a substitute for managed fleet solReview receipts.

## Grading (never relax)

- Grade every claim: command+exit executed / focused tests only / static read /
  mock only / NOT_RUN. NOT_RUN blocks DONE; an exit code of 0 alone is never
  PASS; "focused green" is not a full-suite pass.
- Managed fleet completion requires a pinned plan+manifest pair, DAG-safe
  continuation, no unordered overlapping write scopes, no rebound run ids,
  and managed `swe-2-1-max`/`auto` routing evidence. Lightning/cloud/paid
  fallback is forbidden; legacy swe-2 use needs verified Free-pool evidence.
- Dual SOL 6.2 acceptance requires `solReview.stage=PASS`, no
  `reviewReceiptGaps`, exactly one accepted PASS verifier in each k=1/k=2
  angle, exact anchor result digest match, and
  `requestedModel=modelSeen=gpt-6.2-sol` with `modelCheckState=OK`.
- `/chat` acceptance requires fresh evidence on the primary `/chat` surface.
  `/interview` results are auxiliary and cannot close a P0 `/chat` verdict.
- Brief drift check: the current worker preset is `@demo1-vibe-max-agency`;
  the removed 18-skill `@objective-executor ... @SKILL.md` line is stale. If a
  fresh Grok lane is needed for evidence review, prefer the Codex-isolated
  `scripts/grok_agy_console.ps1` launcher.
- Offline sanity for the legacy lane: `python -B scripts/grok_batch_review.py self-test`.

Answer order: verdict line first, then remaining checks, then receipts or
packet paths. No git writes, no secret reads, no 401/403/429 retries.
