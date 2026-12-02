# agy Devin fleet orchestration (Grok CLI port, current 2026-11-29)

How a Grok CLI / agy supervisor drives managed Devin work on demo-1. SSOT:
`docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`,
`docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`,
`scripts/agy_fleet_mcp.py`, `scripts/devin_fleet_orchestrate.py`,
`scripts/devin_fleet_progress.py`, `scripts/devin_fleet_rebalancer.py`, and
`C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py`.

## Model and admission policy

- Default managed Devin model: **`swe-2-1-max` with `reasoningEffort=max`**.
  The Free promo is valid through `2026-12-09T17:00:00+09:00` exclusive;
  expiry warning/recheck is owned by `swe21_policy.py`, not by copied prose.
- `swe21_policy.py` is the billing/admission SSOT. A model is admitted only
  when the live or cached Devin catalog verifies `cost_tier == "Free"` and the
  promo window is open. Fail closed when catalog proof is unavailable.
- Legacy `swe-2-max` and `swe-2-flash-max` are preserved switchback/fallback
  paths only when the managed Free-pool policy verifies them. Do not delete
  their mappings; do not choose them through old Grok heuristics.
- Lightning/ultrafast/fast names, `--cloud` or cloud sessions, paid/unknown
  models, and paid auto-fallback are blocked. No silent downgrade or paid retry.
- Prefer no explicit model or `model=auto` in managed fleet tasks so
  `devin_fleet_orchestrate validate --auto-route` resolves the managed model.
  Direct `devin_sub` compatibility calls should likewise omit model and inherit
  the configured `swe-2-1-max` default plus the swe21 admission gate.
- Never restate dated numeric concurrency caps as truth. Read
  `data/agent-handoff/LIVE_STATE.md` and the live dispatcher configs at runtime.
  The old "Devin-20" name is a role-coverage target, not a fixed concurrency or
  token quota; actual starts are bounded by live resources, claims, and pacing.

## Canonical control plane: agy_fleet + devin_sub MCPs

Use MCP tools by name when available. Do not treat `agy_fleet_mcp.py` as a CLI
and do not reimplement its logic in Grok wrappers.

| phase | canonical call |
| --- | --- |
| plan validation | `agy_fleet_validate(plan_path, auto_route=true, max_workers=20)` |
| initial launch / DAG continuation | `agy_fleet_launch(plan_path, manifest_path=<stem>.fleet-progress.json, auto_route=true, instruction_ref=<optional>, sol_review_task=<optional>, handoff_only=false)` |
| status / queue state | `agy_fleet_pulse(manifest_path, compact=true)` |
| ATIF triage / recovery | `agy_fleet_rebalance(manifest_path, apply=false)` first; `apply=true` only for exact approved bounded actions |
| evidence | `agy_fleet_evidence`, `agy_fleet_evidence_batch`, `agy_fleet_sol_packet` |
| finalize / continuation | `agy_fleet_finalize(manifest_path, verify_chat=<optional>, continuation_plan=<optional>)` |
| exact run status/result/verify receipt | `devin_sub` MCP / `devin_sub.py` compatibility path |

`scripts/grok_devin_fleet.py` is a compatibility shim only. It may support an
explicitly bounded legacy single-run action, but managed fleet parity requires
`agy_fleet_launch` and the central manifest/claim substrate. Never bypass central
claims with direct `devin_offload_cli delegate` fan-out for fleet work.

## devin-fleet-progress/v1 DAG contract

- One fleet = one pinned `*.plan.json` plus one matching `*.fleet-progress.json`.
  Preserve the pair across ticks; never rebind an existing `run_id` or launch a
  duplicate wave.
- Preserve worker fields: `worker`, `title`, `goal`, `context`, `access`,
  `allowed_paths`, `acceptance`, `model`, `priority`, `difficulty`,
  `after`/`dependsOn`/`depends_on`, `on_failure`, and `existing_run_id` when
  present. Do not normalize them away.
- Concurrent edit scopes must be disjoint unless the DAG dependency order makes
  the overlap safe; unordered overlapping writes fail validation.
- A progress manifest is advanced through the same pinned plan. `instruction_ref`
  binds checkpointed recovery context; `handoff_only=true` is only for quota or
  context pressure after detached-supervisor continuity exists.
- `finalize(continuation_plan=...)` is a write because it can advance ownership;
  treat it as coordinator work, not passive inspection.

## ATIF rebalancer and recovery

- Use `agy_fleet_pulse` for queue/progress state and `agy_fleet_rebalance`
  `apply=false` for health triage before any mutation.
- The rebalancer may classify hot loops, stalls, token/cache pollution,
  unconfirmed DONE runs, missing exports, and degraded workers. `apply=true` is
  limited to the exact verified actions named by the dry run: batch verify or
  compact+respawn with a fresh managed-model spec.
- 401/403/429 is STOP_NO_RETRY. Record the class and continue independent work;
  never silently retry, respawn, or downgrade auth/quota failures.
- Replacement workers inherit the pinned acceptance, priority, file scope, and
  managed model policy. A `replaces=<run id>` follow-up is for recovery, not a
  duplicate claim on the same files.

## Dual SOL 6.2 verification

- Managed fleets bind launch argument `sol_review_task` to the anchor worker;
  the progress field is `solReviewTask`. Treat `solReview.stage=PASS` with no
  `reviewReceiptGaps` as the only clean dual-SOL completion signal.
- Canonical verification is `devin_sub verify <run> -n 2` with
  `gpt-6.2-sol` ultra: one accepted DONE/PASS verifier in angle k=1
  (correctness) and one in k=2 (regressions/side effects), exact anchor result
  digest match, and `requestedModel=modelSeen=gpt-6.2-sol` with
  `modelCheckState=OK`.
- `scripts/agy_codex_sol.py` is the CLI adjunct for SOL architecture/review
  packets and escalation. `grok_batch_review.py` may add independent batch
  review, but neither substitutes for exact fleet verifier receipts.
- Evidence packet generation (`agy_fleet_sol_packet`/`evidence_batch`) is input
  packaging only; it is not verification by itself.

## Supervisor lifecycle

1. Anchor the goal, exact acceptance commands, expected evidence, write scope,
   priority, and owner.
2. Validate one DAG plan through `agy_fleet_validate`; resolve claim collisions
   before launch.
3. Launch/continue through `agy_fleet_launch` and track DISPATCH -> RUNNING ->
   REVIEW -> terminal state with exact run IDs.
4. Preempt stalls/loops through the rebalancer dry-run path; escalate wrong
   direction or repeated identical errors instead of retrying.
5. Collect exact receipts, compare hashes and acceptance evidence, run/confirm
   dual SOL where required, then finalize or hand off with `replaces=<run id>`.
6. Parent verdicts remain evidence-based: DONE only with current-revision
   receipts; otherwise PARTIAL/BLOCKED/NOT_RUN.

## `/chat` priority boundary

`/chat` (`https://abandonwareai.kro.kr/chat`, local 18180) is P0. Fleet workers
analyze, implement, and run focused tests inside disjoint file scopes; they do
not manipulate service ports or promote releases. Candidate verification,
graceful restart, public browser proof, rollback, and final release belong to
the authorized coordinator path (`chat_patch_verify_cycle.py --target main` and
related central tools). Device adapters are P1 and must not displace `/chat` P0.
