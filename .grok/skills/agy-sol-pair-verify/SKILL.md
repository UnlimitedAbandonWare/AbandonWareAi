---
name: agy-sol-pair-verify
description: Use when judging whether a Devin/fleet result is really accepted — collect exact redacted receipts, require dual independent gpt-6.2-sol verification, and apply cooldown plus replaces=<run_id> recovery rules without retrying auth/quota failures.
---

# Dual SOL 6.2 pair verification

Devin DONE is not acceptance. For managed demo-1 implementation work, the final
judgment requires exact run-id evidence and, when the lane calls for SOL review,
two independent `gpt-6.2-sol` verifier rows bound to the same result digest.
Grok coordinates and grades evidence; it does not weaken checks to make a run
pass.

## Evidence order

1. Exact worker status/result receipt: `accepted=true`, terminal state, result
   digest, changedFiles + sha256 entries, and acceptance rows with evidence.
2. Redacted fleet packet: `agy_fleet_sol_packet(run_ids=[...])` or
   `agy_fleet_evidence_batch(run_ids=[...])`.
3. Dual SOL verifier rows when required: exactly one `k=1` and one `k=2`, both
   DONE/PASS/accepted, both `requestedModel=modelSeen=gpt-6.2-sol`, both tied
   to the same result digest.
4. Independent focused review when evidence is ambiguous:
   `python -B scripts/agy_codex_sol.py review --file <repo/path> --role sol-verifier`.

Useful commands/tools:

```powershell
# Managed fleet packets (preferred when MCP is configured)
# agy_fleet_sol_packet(run_ids=["<rid>"])
# agy_fleet_evidence_batch(run_ids=["<rid>"])
# devin_sub_result(run_id="<rid>") / devin_sub_verify(run_id="<rid>")

python -B scripts/agy_codex_sol.py status
python -B scripts/agy_codex_sol.py review --file <repo/path> --role sol-verifier
python -B scripts/grok_batch_review.py verdict --batch-dir var/grokbot-grok-runs --json

# Legacy compatibility fallback for direct devin_sub verification
python -B scripts/grok_devin_fleet.py verify <rid> -n 2
```

## devin-fleet-progress/v1 contract

A pinned `.fleet-progress.json` can bind `solReviewTask` through
`--sol-review`/`sol_review_task`. Its review state is meaningful only after the
anchor worker itself is PASS/accepted:

- `READY`/`SUBMITTING`/`ACTIVE`: review not complete; reconcile on the next tick.
- `PASS`: exact result digest matched and both independent SOL 6.2 verifier
  rows passed.
- `HOLD_ANCHOR_UNACCEPTED`: the worker result is not accepted; do not review or
  close it as complete.
- `HOLD_REVIEW_EVIDENCE` / `HOLD_REVIEW_DELIVERY_UNKNOWN` /
  `HOLD_REVIEW_MODEL_EVIDENCE`: verifier evidence is incomplete or not proven
  to be `gpt-6.2-sol`; collect exact receipts, do not infer PASS.
- `STOP_NO_REPLAY`: an auth/quota boundary occurred; stop that call path and
  preserve the receipt.

Advance or inspect the pinned manifest rather than launching a duplicate:

```powershell
python -B scripts/devin_fleet_orchestrate.py advance --plan <name>.plan.json --manifest <name>.fleet-progress.json --agy-intake
python -B scripts/devin_fleet_orchestrate.py finalize --manifest <name>.fleet-progress.json --rollup
```

## Cooldown and no-retry rules

- 401/403/429, quota, auth, and rate-limit boundaries are never retried in the
  same direction. Classify the boundary, preserve the redacted receipt, and
  continue independent work or hand off.
- Cooldown is a waiting/closure state, not failure proof and not success proof.
  Resume only when the managed cooldown window has cleared and the same
  acceptance evidence can be collected fresh.
- Never weaken acceptance, delete a failing check, substitute another model, or
  use a mock/fixture as live proof to escape review HOLD.

## `replaces=<run_id>` recovery rules

Context overflow or persistent-quality degradation may produce one compact
replacement attempt only when the progress manifest proves the recovery
preconditions: prior terminal unaccepted run, no boundary failure, no prior
replacement, no overlapping active writer, edit lease released, and worktree
isolation preserved for edit work.

The replacement goal carries lineage like:

```text
[replaces=<old-run-id>; checkpoint revision=N] <original goal>
```

This is not a silent retry. It must reuse verified evidence, cite the prior
result/trace paths or digest, and complete only pending checks. If the lineage
or lease/isolation evidence is absent, keep the lane on HOLD and escalate.

## Verdict format

```text
SOL_PAIR_VERDICT: PASS|HOLD|FAIL | anchor=<run-id> | digest=<sha256|missing> | pair=<k1-state/model,k2-state/model> | action=<accept|wait|collect-exact-receipt|replacement-review|escalate>
```

PASS requires both the worker acceptance evidence and the dual SOL 6.2 pair.
Anything less is HOLD/PARTIAL evidence, never DONE.
