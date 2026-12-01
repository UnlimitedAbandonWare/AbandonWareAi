---
name: agy-devin-offload
description: >-
  Use when Grok Bot plans and delegates scoped, repeatable demo-1 tasks to
  swe-2-1-max Devin workers through scripts/devin_offload_cli.py or the
  devin_sub MCP — small-plan offload validation with scope-disjoint edit paths,
  exact receipts, and SOL 6.2 verification.
---

# Grok devin_sub offload planning

`python -B scripts/devin_offload_cli.py` is the small-plan wrapper over
`C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py`
(`delegate`/`status`/`result`/`verify`). Use it for one task or a small batch
(the wrapper's own plan limit is 3). For up to 20 workers, a DAG, or continuation,
use `agy-devin20-fleet` and the `agy_fleet` MCP instead.

When the `devin_sub` MCP is configured, prefer its exact run-id tools for
receipts (`devin_sub_status`, `devin_sub_result`, `devin_sub_verify`,
`devin_sub_results_batch`). The CLI remains the fallback and the place where
plan validation is easiest to audit.

## When

- One to three non-overlapping scoped tasks (code patch, doc, focused test)
  should run on Devin workers while Grok keeps planning/coordination.
- One CLI should do plan validation + delegation + polling + result
  aggregation without inventing another queue.
- NOT for: single-file local edits, final verdicts (independent SOL 6.2 lanes
  judge), large fleets, or anything needing live source preflight the worker
  brief does not own.

## Commands

```powershell
python -B scripts/devin_offload_cli.py plan-check --plan plan.json      # guards + scope-disjoint check
python -B scripts/devin_offload_cli.py plan-check --plan plan.json --dry-run
python -B scripts/devin_offload_cli.py delegate   --plan plan.json
python -B scripts/devin_offload_cli.py delegate   --plan plan.json --dry-run
python -B scripts/devin_offload_cli.py batch-status <rid...> [--watch] [--timeout N]
python -B scripts/devin_offload_cli.py collect-results <rid...> --out agg.json [--require-accepted] [--require-terminal]
```

Spec schema: `goal` (imperative, names files), `acceptance` (1..8
`cmd -> expected` checks), `allowed_paths` (repo-relative, mandatory when
`access` is `edit`), `access` (`edit`|`read-only`). Optional `model` may be
`auto`, `swe-2-1-max`, `swe-2-max`, or `swe-2-flash-max`; use `auto`/omit it
unless the routing policy requires a legacy family.

## Live facts (2026-11-29)

- Managed default worker model is `swe-2-1-max`. `swe-2-max` and
  `swe-2-flash-max` remain valid managed legacy families for explicit routing,
  but there is no swe-2-max-first automatic fallback chain to document or rely
  on. Lightning/cloud/paid fallback is blocked.
- Live concurrent worker ceiling is 999, gated by free RAM plus dispatcher
  cooldown — the plan-check/delegate path enforces admission; do not
  hand-parallelize past it.
- Worker DONE means the run finished, not that acceptance passed. Gate on
  `accepted` via `collect-results --require-accepted`, then use dual SOL 6.2
  evidence review (`devin_sub_verify`/`verify <rid> -n 2`, or the fleet
  `solReviewTask` flow) before calling implementation work complete.

## Do not

- Do not bypass or duplicate devin_sub guards — this CLI is a wrapper, not a
  new orchestration frame.
- Do not batch two edit specs whose `allowed_paths` overlap; split the paths
  and re-run plan-check.
- No secrets in goal/context/acceptance; `.env`, `auth.json`, git paths and
  `..` are refused automatically. No retry on 401/403/429, no git writes inside
  worker briefs.
- Re-delegate a non-accepted run only after strengthening its spec or following
  a `devin-fleet-progress/v1` `replaces=<run_id>` recovery lineage — never
  resubmit the identical brief silently.
