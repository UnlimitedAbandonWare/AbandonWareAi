---
name: agy-devin20-fleet
description: >-
  Use when Grok Bot launches or tracks a batch of up to 20 file-disjoint Devin
  workers on demo-1 through the agy_fleet MCP or scripts/devin_fleet_orchestrate.py —
  swe-2-1-max managed fleet orchestration with devin-fleet-progress/v1
  continuation and dual SOL 6.2 verification.
---

# Grok 20-Devin fleet orchestration

Primary lane: the `agy_fleet` MCP (`agy_fleet_validate`, `agy_fleet_launch`,
`agy_fleet_pulse`, `agy_fleet_rebalance`, `agy_fleet_evidence_batch`,
`agy_fleet_sol_packet`, `agy_fleet_finalize`). Its CLI backbone is
`scripts/devin_fleet_orchestrate.py` over `devin_sub` and
`central_exec_coordinator`; it is not a new queue and it never bypasses dispatcher
admission, leases, or scope guards. Use the `devin_sub` MCP only for exact
run-id receipts (`devin_sub_status`, `devin_sub_result`, `devin_sub_verify`)
when the fleet packet is insufficient.

`python -B scripts/grok_devin_fleet.py ...` is the legacy compatibility wrapper
for older Grok lanes. Do not treat it as the primary control plane when
`agy_fleet` is available.

## When

- A user asks Grok Bot to run many Devin workers at once ("데빈 20개",
  "fleet", "batch Devin") on a plan or inline task list.
- Splitting a large scoped brief into disjoint write scopes and delegating
  them together.
- Continuing a pinned DAG/progress manifest without re-analyzing completed
  workers.
- NOT for: a single quick local edit, read-only triage, or final completion
  judgment (that stays with the independent SOL/Codex verify lane).

## Build and validate the plan

`python -B scripts/grok_devin20_planner.py` is present and is the preferred
spec normalizer/render helper:

```powershell
python -B scripts/grok_devin20_planner.py validate    --spec spec.json
python -B scripts/grok_devin20_planner.py plan        --spec spec.json --out plan.json
python -B scripts/grok_devin20_planner.py render-briefs --spec spec.json --dry-run
```

A plan is `{"tasks": [...]}` or a bare task list. Each task needs an imperative
`goal`, 1..8 `acceptance` checks, `access` (`edit`|`read-only`), and
repo-relative `allowed_paths` for edit work. Validate before launch:

```powershell
python -B scripts/devin_fleet_orchestrate.py validate --plan plan.json --auto-route
# MCP equivalent: agy_fleet_validate(plan_path="plan.json", auto_route=true)
```

## Launch, continue, and finalize

```powershell
python -B scripts/devin_fleet_orchestrate.py launch   --plan plan.json --auto-route
python -B scripts/devin_fleet_orchestrate.py status   --manifest <manifest.json> --watch
python -B scripts/devin_fleet_orchestrate.py finalize --manifest <manifest.json> --rollup
python -B scripts/devin_fleet_orchestrate.py reallocate --manifest <manifest.json>
```

For resumable DAG work use a pinned `<name>.fleet-progress.json` manifest and
sibling `<name>.plan.json`; schema is `devin-fleet-progress/v1`. Advance it in
place instead of starting a duplicate fleet:

```powershell
python -B scripts/devin_fleet_orchestrate.py advance --plan <name>.plan.json --manifest <name>.fleet-progress.json --agy-intake
# MCP equivalent: agy_fleet_launch(plan_path=<name>.plan.json, manifest_path=<name>.fleet-progress.json)
```

`instruction_ref` plus `sol_review_task` binds continuity and the one accepted
result that must receive two independent SOL reviews. A handoff-only tick binds
the manifest without consuming the next step.

Legacy fallback when MCP/orchestrator access is unavailable:

```powershell
python -B scripts/grok_devin_fleet.py fleet20 --plan plan.json --dry-run
python -B scripts/grok_devin_fleet.py fleet20 --plan plan.json
python -B scripts/grok_devin_fleet.py status <rid...>
python -B scripts/grok_devin_fleet.py collect <rid...> --out agg.json --require-accepted
python -B scripts/grok_devin_fleet.py verify <rid> -n 2
```

## Live facts (2026-11-29)

- Per-batch cap is 20 (`FLEET_MAX`); the live concurrent Devin worker ceiling is
  999, admitted only while free RAM and dispatcher cooldown permit it. Pulse or
  cockpit output is the source of current headroom.
- Managed default worker model is `swe-2-1-max` (`devin_free_model_policy.py`).
  `swe-2-max` and `swe-2-flash-max` remain valid legacy managed families for
  explicit routing/compat, but they are not the default promotion path and must
  not be described as an automatic swe-2-max-first chain. Lightning/cloud/paid
  fallbacks are blocked.
- Worker DONE means the run finished, not that acceptance passed. Require exact
  run-id receipts with `accepted=true`; for a pinned `solReviewTask`, require
  exactly two independent `gpt-6.2-sol` verifier rows with PASS evidence before
  treating review as complete.
- The progress manifest may compact and replace a context-polluted or degraded
  terminal attempt once, with `[replaces=<run_id>; checkpoint revision=N]` in
  the follow-up goal. This is recovery lineage, not a silent retry.

## Do not

- Do not pass secrets, keys, `.env`/`auth.json`/`..`/git paths in specs —
  wrappers refuse them, and raw values must never appear in prompts or logs.
- Do not retry 401/403/429. Classify as auth/quota/cooldown, preserve the
  receipt, and continue independent work or hand off.
- Do not hand-edit run folders, steal another fleet's lease, or start a second
  fleet whose edit `allowed_paths` overlap. Scope-disjoint validation is
  mandatory.
- Recursion guard: `DEVIN_SUB_DEPTH>=1` or `DEVIN_SUB_DISABLE=1` refuses
  launches; telegram work-dir launches require the explicit outside-job path.
