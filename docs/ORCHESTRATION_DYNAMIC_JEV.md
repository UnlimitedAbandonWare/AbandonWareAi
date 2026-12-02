# Dynamic Party Orchestration + JEV Integration — Architecture Reference

> Non-rule technical reference (T2 design doc). Snapshot: 2026-11-28, DESKTOP-M5NOV6K.
> Scope: `scripts/orch/**` dynamic-orchestration stack. This document describes how the
> pieces fit together; it does not override any rule in `docs/agents-rules/`.

## 1. Layering

```
scripts/orch/contracts.py          shared schemas, constants, validation (single source of truth)
scripts/orch/<name>.py             stable orchestration-level facades (no drift-prone reimplementation)
scripts/orch/dyn/<name>.py         kernels: empirical math, wire protocol, pacing, hazard
scripts/devin_fleet_orchestrate.py CLI host; dyn bridges attach opt-in flags onto its subcommands
```

Facade-over-kernel pattern (verified in source):

| Stable facade | Kernel it delegates to |
|---|---|
| `scripts/orch/jev_orch_client.py` (`scripts/orch/jev_orch_client.py:4-9`) | `scripts/orch/dyn/jev_wire.py` |
| `scripts/orch/swap_hazard.py` (`scripts/orch/swap_hazard.py:4-8`) | `scripts/orch/dyn/pacing_hazard.py` |
| `scripts/orch/ablation_bench.py` (`scripts/orch/ablation_bench.py:4-11`) | `scripts/orch/dyn/ablation_bench.py` |
| `scripts/orch/party_composer.py` (dependency-injected stable API, `scripts/orch/party_composer.py:4-11`) | `scripts/orch/dyn/party_loadout.py` equivalent kernel |

New orchestration features must be added to the kernel or the stable facade — never as a
third parallel implementation (`scripts/orch/swap_hazard.py:4-8` states this invariant
explicitly for the hazard kernel).

## 2. Shared contracts (`scripts/orch/contracts.py`)

Schema version `awx.orch.dynamic-jev.v1` (`contracts.py:12`). Core dataclasses:

| Contract | Lines | Purpose |
|---|---|---|
| `TelemetryObservation` | `contracts.py:113-146` | Redacted per-execution row across Devin/Codex/AGY/subagents |
| `AgentCapabilityProfile` | `contracts.py:149-188` | 8-stat Bayesian + EWMA profile per `(agent, model, task_class)` |
| `TaskDescriptor` | `contracts.py:191-249` | Normalized task input; `infer_task_class` maps access+paths+goal (`contracts.py:91-110`) |
| `WeaponArtifactLoadout` | `contracts.py:252-283` | Minimal tailored skill/MCP/CLI/search/memory/verify bundle |
| `JevQuestionSpec` / `JevDecisionResult` | `contracts.py:286-320` | `/v1/evaluate` question wire spec + decision result |
| `PartyStagePlan` / `PartyComposition` | `contracts.py:323-365` | One stage vs. the complete party plan |
| `SwapHazardDecision` | `contracts.py:368-384` | In-flight worker health + replacement EV verdict |

`validate_jev_request_wire` (`contracts.py:387-405`) is the fail-closed envelope guard:
exact model id, gateway `only` list, questions present, and any ZDR-named gateway key
rejected as `zdr_forbidden_on_hobby`.

## 3. The 8-stat capability model

Canonical stat names (`contracts.py:14-23`), all normalized to 0–100:

| Stat | What it measures | Derivation (`scripts/orch/dyn/capability.py`) |
|---|---|---|
| `attack` | Edit/write execution quality | Beta posterior over edit-lane outcomes, `100*(1+edit_s)/(2+edit_s+edit_f)` (`capability.py:270`) |
| `attack_speed` | Completion pace | log-scaled duration 15s–2400s blended 70/30 with steps-per-minute; failed runs count at 25% (`capability.py:221-231,272`) |
| `burst` | Fast narrow-scope throughput | rapid-completion score scaled by scope width; failures floor at 15 (`capability.py:233-236,273`) |
| `support` | Read-only/analysis quality | Beta posterior over read-only lane outcomes (`capability.py:271`) |
| `defense` | Defect avoidance | inverse of weighted defect mix `0.55*rework + 0.25*drift + 0.20*loop` (`capability.py:237-242,274`) |
| `recovery` | Resilience / cache-aware continuation | mix of cache-hit %, duplicate-read avoidance, loop-free acceptance (`capability.py:243-253,275`) |
| `synergy` | Lift when prior support exists | posterior-with-support minus posterior-without, recentered at 50 (`capability.py:276-282`) |
| `sustain` | Long-run stamina vs. cooldown | 45% cooldown survival + 55% token-efficiency/loop-free execution (`capability.py:283-289`) |

Mechanics:

- Priors are exactly `Beta(1,1)`; posterior means come from accumulated outcomes
  (`capability.py:267-268`).
- Evidence is time-decayed with default half-life 14 days (`capability.py:122-125,187-188`);
  out-of-order observations get down-weighted instead (`capability.py:315-330`).
- Sparse stats are shrunk toward the 50.0 prior with weight `prior_w=2` (`capability.py:99-100`).
- Profiles are keyed `(agent_id, task_class)` plus an aggregated `all` row; unknown agents
  fall back to a family-pooled empirical-Bayes prior with strength `kappa=6` (`capability.py:356-387`).
- `rank_candidates` blends posterior accept probability with a task-dependent stat mix
  (read-only → support-heavy; high-difficulty edit → attack/defense-heavy; P0 → burst-heavy),
  then multiplies by cooldown availability (`capability.py:392-433`).
- Persistence is atomic JSON write (tmp + `os.replace`) with a 5000-entry receipt dedupe ring
  (`capability.py:136-143,167-185`).

## 4. Decision math

### 4.1 Bayesian calibration (`scripts/orch/dyn/calib_bandit.py`)

Success probability is computed in logit space (`calib_bandit.py:53-97`):

```
logit(p_exec) = logit(posterior_mean)
              + difficulty_adj  (low +0.15 / high -0.25)
              + stat_adj        (0.25 * normalized attack|support)
              - path_penalty    (see 4.4)
              - 0.35 * min(4, repeated_failures)
```

If a JEV probability is available it is fused with weight
`w_jev = clamp(0.45/(1 + obs_n/10), 0.18, 0.45)` — JEV dominates cold-start and is
overridden by empirical evidence as observations accumulate (`calib_bandit.py:74-77`).
Availability `= cooldown_survival * (1 - 0.65 * cooldown_pressure)`, and
`p_effective = p_exec * availability`. Support density below 0.20 on wide unsupported
scopes yields `abstain_off_support` (`calib_bandit.py:87-97`).

Platt scaling `(scale, shift)` is grid-searched against LogLoss + 0.5*Brier on an inner
validation slice — never on the holdout (`calib_bandit.py:209-226`,
`dyn/ablation_bench.py:129-148`). Brier/ECE/log-loss come from
`compute_calibration_metrics` (`calib_bandit.py:144-179`).

### 4.2 Thompson MAB (`calib_bandit.py:258-389` / stable variant `scripts/orch/ev_bandit.py`)

- Arms are `(task_class, agent_id[, loadout_id])` with empirical Beta posteriors seeded
  from capability profiles, not fake random priors.
- Selection: sample `Beta(alpha, beta)` per arm, subtract optional cost penalty, pick max
  (`calib_bandit.py:350-353`).
- Arms below `min_support_density` (0.15) abstain unless `force_fallback` (`calib_bandit.py:340-348`).
- Every selection logs a Monte-Carlo propensity estimate (64 samples) for later off-policy
  analysis (`calib_bandit.py:304-320`).
- Rewards are fractional in `[0,1]`; censored observations (rate-limit, dedupe, preboot,
  infra) update nothing (`calib_bandit.py:369-384`). The `ev_bandit.py` variant adds a
  forgetting factor (0.98 default) and a cold-start sample floor (`ev_bandit.py:228-314`).

### 4.3 Expected utility (`calib_bandit.py:229-255`)

```
EV = value * p_eff
   - 0.35 * value * rework_p * (1 - 0.5*p_eff)     # expected rework
   - 8  * est_total_sec / 600                       # time
   - 25 * min(2, overrun_ratio)                     # deadline overrun, if any
   - 4  * est_tokens / 1.5M                         # token scarcity
   - 20 * cooldown_risk
```

`value = priority_base(P0=100, P1=70, P2=45, P3=30) * difficulty_mult(0.85/1.0/1.2)`.
The extended variant in `ev_bandit.py:74-155` additionally regularizes `p` toward the
profile posterior in proportion to observation count and scales token cost by lane
(subscription/OAuth lanes are cheap but never zero-cost).

### 4.4 Path-scope penalty (wide-scope grief trap)

`path_count_penalty` (`party_composer.py:251-271`): 2–3 paths without pre-support cost
`0.10*(n-1)` logit; **4+ paths without pre-support cost `0.90 + 0.25*(n-4)` — deliberately
severe**; with pre-support the residual is `max(0, 0.18 + 0.05*(n-4) - 0.15*synergy_norm)`.
This is the quantitative backbone of the party model: wide scopes must be decomposed or
pre-supported, never thrown raw at a burst agent.

### 4.5 Parallel vs. sequential (`scripts/orch/execution_mode_eval.py`)

- Per-task durations are lognormal, fitted from p50/p90 with conservative fallback ratio
  1.8x (`execution_mode_eval.py:59-74`).
- Overlap intensity = max(path overlap, 0.8 * semantic Jaccard) (`execution_mode_eval.py:173-206`).
- Adjusted rate-limit pressure `p_rl = base + 0.08*cooldown_hits + 0.02*queue_depth`,
  clamped to 0.95 (`execution_mode_eval.py:342-351`).
- Mode parameters: `PARALLEL_WAVE` full-width; `STAGGERED_BATCH` throttles width by
  pressure and spaces starts `20 + 70*p_rl + 12*cd_hits + 4*queue` seconds, buying up to
  70% per-window rate-limit relief; `SEQUENTIAL_CHAIN` width 1 at 20% residual risk
  (`execution_mode_eval.py:354-402`).
- Total cost = makespan + expected cooldown + expected rework (temporal overlap exposure)
  + memory penalty (4 GB/slot, 240 s penalty at zero headroom) + queue cost; optional
  seeded Monte Carlo replaces the deterministic makespan (`execution_mode_eval.py:453-588`).
- Guards: `PARALLEL_WAVE` can never win with zero free RAM slots or when
  `p_rl >= 0.55` / `cooldown_hits >= 5` (`execution_mode_eval.py:738-751`).

### 4.6 Swap hazard (`scripts/orch/dyn/pacing_hazard.py:267-349`)

Terminal invariants are checked before any EV math and always win
(`pacing_hazard.py:267-294`):

- 401/403/429, rate-limit or quota evidence → `STOP_NO_RETRY` (never silently retried)
- `DELIVERY_UNKNOWN` → `RECONCILE_DELIVERY` (exact-id receipt required)
- `DONE` without acceptance verification → `VERIFY_FIRST`

Otherwise survival is exponential in a weighted hazard score over ATIF signals
(steps, cache-hit %, tool-repeat streak, identical-error loops, duplicate reads, scope
drift, unread token burn, idle seconds, hot loop — `pacing_hazard.py:220-264,297-309`):

```
survival = clamp(exp(-0.55 * hazard), 0.01, 0.99)
KEEP_EV           = V*survival*quality - degradation_costs
COMPACT_RESPAWN_EV = V*p_fresh*time_factor - 18
HOT_SWAP_SOL_EV    = V*p_sol*time_factor  - (34 or 15 depending on drift/loops)
```

Highest EV wins; `COMPACT_RESPAWN` emits a compressed handoff hint `replaces=<run_id>`
(`pacing_hazard.py:337-348`). `scripts/orch/swap_hazard.py` is the stable facade that
normalizes real ATIF export shapes before calling this kernel.

## 5. JEV `/v1/evaluate` integration

### 5.1 Wire contract (`scripts/orch/jev_surface_schema.py`, `scripts/orch/dyn/jev_wire.py`)

- Endpoint: `https://ai-gateway.vercel.sh/v1/evaluate` (`dyn/jev_wire.py:25`); model is
  exactly `typesafe-ai/jev` (`contracts.py:52`).
- `providerOptions.gateway.only` must be exactly `["typesafe-ai"]` (`contracts.py:53,399-401`).
- **ZDR = OFF, structurally**: the request builders never emit a zero-data-retention key
  in any spelling, and validation fails closed if one appears anywhere in the payload
  (`jev_surface_schema.py:240-277`, `contracts.py:397-398`). Policy SSOT:
  `docs/API_ROUTING_SPEC.md:262-270` — Hobby-plan accounts get HTTP 403 `plan_gate` if the
  Pro-only retention flag is sent, so the flag stays omitted unless an explicit config
  gate (`jev.gateway.zero-data-retention`, default false) enables it on a Pro+ plan.
  Never write the flag with a literal true value anywhere in the tree — `scripts/zdr_guard.py`
  enforces this.
- Payloads pass through `jev_payload_guard` (secret/PII/size screen); state is recursively
  redacted and sensitive keys dropped before transmission (`dyn/jev_wire.py:64-123`).

### 5.2 The six orchestration questions (`jev_surface_schema.py:60-117`, all type `choice`)

| question_id | Decision | Choices |
|---|---|---|
| `route_strategy` | Highest-EV execution route | `DEVIN_WORKER`, `CODEX_SOL`, `HYBRID_PARTY`, `LOCAL_HARNESS` |
| `task_success_likelihood` | First-pass completion estimate | `HIGH` (≥0.75), `MEDIUM` (0.45–0.75), `LOW` (<0.45) |
| `parallel_vs_sequential` | Concurrency mode | `SINGLE_AGENT`, `PARALLEL_WAVE`, `STAGGERED_BATCH`, `SEQUENTIAL_CHAIN` |
| `swap_or_keep` | Active-worker decision | `KEEP`, `SWAP_RESET`, `ESCALATE_SOL` |
| `loadout_selection` | Skill/MCP/verify bundle | `MINIMAL_FOCUSED`, `STANDARD_PARTY`, `FULL_SUPPORT` |
| `priority_recalibration` | Queue priority under blocker pressure | `KEEP_PRIORITY`, `PROMOTE`, `DEFER` |

Answers are strict: `choice` inside criteria, `probabilities` covering exactly the criteria
keys, summing to 1 within `EPSILON=1e-6`, chosen key at the distribution max, optional scalar
`probability` matching the chosen branch (`jev_surface_schema.py:326-380`). Cost is parsed
as a non-negative textual decimal from `providerMetadata.gateway.cost` (or top-level
`gateway.cost`); usage accepts only non-negative int token counters (`jev_surface_schema.py:400-452`).

### 5.3 Modes and failure handling (`scripts/orch/jev_orch_client.py:54-63`)

| Mode | Behavior |
|---|---|
| `off` | Deterministic uniform baseline, no network |
| `local_calibrated` | Feature-logit softmax fused 70/30 with empirical priors (`dyn/jev_wire.py:137-198,340-350`) |
| `loopback` | One POST to strict `http://127.0.0.1:<port>` only — no proxy, no redirect, no retry |
| `live` | All gates required: `allow_live_spend`, `AWX_JEV_ALLOW_LIVE=1`, ledger gate (`AWX_AGENT_SESSION` mandatory), campaign preflight + reserve/dispatch/settle (`dyn/jev_wire.py:401-455`) |

Non-200 outcomes classify into the repo vocabulary — 401 `auth_invalid`, 402 billing,
403 `plan_gate` vs `permission_denied` by body wording, 429 `rate_limited` with Retry-After,
5xx `upstream_error` (`jev_surface_schema.py:549-572`) — and 401/402/403/429 disable the
live client for the rest of the process (`no_retry`, `dyn/jev_wire.py:27,447-449`).
One bounded call per run; see `docs/API_ROUTING_SPEC.md:264-266` for the smoke path.

## 6. Genshin-style party composition

Analogy: a burst carry is never sent in raw — supports set up the field first, the carry
uses their cooldown window, a shielder/healer verifies and recovers, then the rotation
recirculates. Canonical stage order (`contracts.py:25-32`), selection rules
(`party_composer.py:595-606`):

| Stage | Role | Entered when | Stat affinity (`party_composer.py:61-108`) |
|---|---|---|---|
| `pre_support` | Cheap scout de-risks scope, gathers facts, shrinks the path penalty | always in a party | support, synergy, recovery |
| `burst_attack` | The main implementation burst on the prepared window | always | attack, burst, attack_speed |
| `parallel_linkage` | Lane coordination when the scope splits | ≥4 paths or dependencies | synergy, support |
| `defense_verify` | Independent judgment/verification of the burst output | any edit or P0 | defense, sustain |
| `recovery_swap` | Hazard watch, compact-respawn or hot-swap | repeated failures or cooldown pressure ≥0.40 | recovery, sustain |
| `recirculate` | Ledger/memory writeback feeding the next rotation | P0 or repeated failures | support, recovery, synergy |

Party trigger: `len(paths) >= 4` or `(P0 and high difficulty)` or `repeated_failures >= 1`
(`party_composer.py:586-592`); otherwise a `SINGLE_AGENT` burst plan is optimal
(`party_composer.py:971-990`). Wide scopes split deterministically into lane slices of ~3
paths (`party_composer.py:574-583`). Total EV = burst EV + `40 * synergy_lift` − 4 per extra
stage (`party_composer.py:1010-1021`); synergy lift is measured from paired support/burst
posteriors when available, else the calibrated with/without-support delta weighted by
evidence (`party_composer.py:895-936`).

Loadouts ("weapon & artifact"): at most 3 skills, stage-scoped tools, ROI =
`success_rate − overhead_pen − scatter_pen` with a hard SKILL_SCATTER penalty at ≥5 skills;
chronically failing loadouts (`runs ≥ 3`, `success < 0.35`) are demoted to a single skill
(`party_composer.py:429-446,524-571`).

## 7. Ablation gating rule (`scripts/orch/ablation_bench.py`)

- Replay is a leak-free temporal holdout: oldest train → newest holdout, all counterfactual
  parameters fitted on train only, seeded and deterministic, zero synthetic gain
  (`ablation_bench.py:4-11`, `dyn/ablation_bench.py:66-75,382-404`).
- Canonical policies: `baseline_static` vs `full_dynamic_jev_party` plus one ablation per
  technique (`ablation_bench.py:42-83`).
- Positive deltas mean the technique helped: completion ↑, p50/p90 time ↓, tokens ↓,
  rework/cooldown waste ↓, Brier/ECE ↓, EV ↑ (`ablation_bench.py:164-175`).
- **Gating rule** (`ablation_bench.py:178-204`): KEEP only if at least one measured
  criterion improves beyond threshold (`EV > 1e-4`, completion `> 1e-4`, Brier/ECE `> 1e-4`,
  p50/p90 `> 1s`, tokens `> 100`, waste `> 1e-4`) **and** there is no material regression
  (`delta_ev ≥ -0.05`, `delta_completion ≥ -0.01`). Otherwise PRUNE. A flat replay is a
  prune — absence of evidence is never read as a keep.

## 8. CLI integration entrypoints

| Entrypoint | What it does |
|---|---|
| `python -B scripts/devin_fleet_orchestrate.py validate --plan <plan.json> [--party-optimize] [--jev-mode off\|local_calibrated\|loopback] [--jev-endpoint <url>] [--capability-store <path>] [--role-catalog <json>]` | Plan validation enriched with `partyOptimization` (pacing, party plans, loadouts, EV rankings) and optional `roleRouting`; model policy preserved (`devin_fleet_orchestrate.py:143`, `dyn/bridges.py:197-252,476-486`) |
| `python -B scripts/devin_fleet_orchestrate.py launch ...` (same dyn flags) | Pre-launch party optimization attached; invalid loopback endpoint fails closed before any delegation (`devin_fleet_orchestrate.py:193-195`) |
| `python -B scripts/devin_fleet_orchestrate.py finalize --manifest <m> [--capability-store <path>]` | Terminal receipts converted to `TelemetryObservation`s and folded into the capability store, idempotent per receipt (`devin_fleet_orchestrate.py:361`, `dyn/bridges.py:367-406,489-498`) |
| `python -B scripts/orch/ablation_bench.py [--dataset traces.jsonl] [--loopback] [--jev-mode ...] [--holdout-frac 0.3] [--seed 42] [--no-monte-carlo] [--out result.json]` | Canonical ablation benchmark; omitting `--dataset` collects local telemetry (`ablation_bench.py:412-437`) |
| `python -B scripts/orch/jev_orch_mock.py [--port N] [--fault scenario] [--latency-ms N] [--cost-usd x]` | Strict 127.0.0.1 `/v1/evaluate` mock for loopback mode; prints its URL as JSON (`jev_orch_mock.py:570-601`) |
| `python -B scripts/orch/session_telemetry_extract.py` / `devin_telemetry_extract.py` | Redacted telemetry extraction feeding `TelemetryObservation` JSONL |
| Python API | `JevOrchClient(mode=...).evaluate(questions, state, ...)`, `compose_party(task, profiles, ...)`, `evaluate_swap_hazard(worker, status, telemetry)`, `compare_execution_modes(tasks, ...)` |

Flags are registered onto the validate/launch/finalize subparsers only when the dyn bridge
imports cleanly (`devin_fleet_orchestrate.py:426-427`); dynamic orchestration is always
opt-in and never changes dispatch, model policy, or the legacy 3-line subagent inject block
(`dyn/bridges.py:1-8,476-486`).

## 9. Invariants summary

1. 401/403/429 → no retry, ever; terminal invariants beat EV math.
2. ZDR omitted by construction; Hobby-plan `plan_gate` is a policy violation, not a network error.
3. Live JEV spend needs all gates (flag + session ledger + campaign budget); `off`/`local_calibrated`/`loopback` are free and offline-safe.
4. No fabricated gains: ablation KEEP requires measured improvement on redacted real telemetry.
5. Burst agents never eat a raw wide scope — pre-support or lane split first.
6. Everything stdlib-only, Python 3.11 `-B` safe, UTF-8 safe; secrets never enter state payloads.
