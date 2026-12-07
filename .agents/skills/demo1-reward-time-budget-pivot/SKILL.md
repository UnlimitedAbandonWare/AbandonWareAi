---
name: demo1-reward-time-budget-pivot
description: Evaluate marginal reward vs remaining time budget, stop blind retry/budget inflation, trigger 8-state pivot/compaction/handoff, and preserve parent deadlines across SOL 6.2, Devin, and Antigravity multi-agent work · 보상·시간예산 피벗
---

# Demo-1 Reward & Time-Budget Marginal Pivot (`demo1-reward-time-budget-pivot`)

Use this skill ONLY for complex multi-seam analysis, long-running campaigns, repeated-failure stalls, or multi-agent (`Antigravity` + `SOL 6.2` + `Devin`) coordination. **Skip completely on narrow single-file quick fixes or simple direct questions.**

> **Runtime Isolation Rule**: Development-agent time budgets (`scripts/reward_time_budget_pivot.py`, `scripts/dynamic_time_budget_advisor.py`) and `/chat` product request budgets (`TimeBudget`, `TimeBudgetPivotPolicy`) share conceptual semantics (`CONTINUE..STOP`) but NEVER share runtime objects, singletons, or configuration keys.

## 1. Success Criteria & Verifiable Reward Definition
- Separate **estimated reward** (`expectedGain * pSuccess * (1 - uncertainty)`) from **verified realized reward** (backed by exit-0 test receipts, live `sha256` postimages, or verified citations).
- Never mutate or re-normalize raw RL/router/memory rewards (`RewardScoringEngine`, `NeedleOutcomeRewarder`, `LlmRouterBandit`).
- Deduplicate concurrent multi-agent reward claims by `(taskId, criterionId, targetSha256, evidenceId)` so identical accomplishments are credited **once** (`deduplicate_agent_rewards`).

## 2. Initial Time Budget & Parent Reserve
- Estimate baseline recommendation via `scripts/dynamic_time_budget_advisor.py`, then clamp strictly against `approvedParentBudgetSec` and `parentRemainingSec`:
  ```powershell
  python -B scripts/dynamic_time_budget_advisor.py --goal "<goal>" --files "<paths>" --approved-parent-budget-sec 1800 --parent-remaining-sec 1200 --reserve-sec 90 --json
  ```
- Always reserve `reserveSec` (verification + integration + cleanup) upfront. Child timeout NEVER exceeds `max(0, parentRemainingSec - reserveSec)`.
- Check scope/deadline advice via `python -B scripts/deadline_scope_guard.py --task-type <type> --target <path> --est-seconds <sec> [--deadline YYYY-MM-DD] --json` (never inject expired historical dates when `--deadline` is unpinned).

## 3. Mid-Flight Evaluation & Marginal Investment Value
At each wave or failure boundary, evaluate marginal net investment value (ignoring sunk time):
```powershell
python -B scripts/reward_time_budget_pivot.py evaluate --current-route "devin:swe-2-1-max" --alternate-route "codex:gpt-6.2-sol" --wall-elapsed-sec 300 --cumulative-agent-sec 1200 --parent-budget-sec 1800 --realized-score 0.45 --expected-gain 0.40 --success-prob 0.75 --parallel-workers 4
```
- **3-Regime Scaling Curve**:
  1. *Early sufficiency*: when `realizedVerifiedScore >= 0.80` with no open prerequisites -> `STOP` (complete immediately; do not chase extra score).
  2. *Prerequisite steep-gain*: when a hard multi-seam task has low initial score because a prerequisite is being unlocked (`--has-prerequisite`, `pSuccess >= 0.40`) -> `DEEPEN` within parent budget.
  3. *Diminishing returns / high-reward low-prob trap*: when retries repeat the same cause (`--same-cause`), add zero new evidence, or chase high expected reward at `<0.25` probability -> `PIVOT`, `REDUCE`, `RETURN_PARTIAL`, or `STOP`.

## 4. Parallelism Scaling & Accounting
- Track **both** `wallElapsedSec` (user wait) and `cumulativeAgentSec` (`sum` of all parallel workers: 20 workers × 10m = 200 agent-minutes, NOT 10m).
- Scale parallelism down (`REDUCE`) when `usableRemainingSec < 2 * estNextStepSec` or overlap/rate-limit hazard rises; widen only for file-disjoint ready work with positive marginal gain.

## 5. Repeated Failure, 429/401/403, & Pollution Classification
- `401 / 403`: `AUTH_OR_FORBIDDEN` -> immediate `STOP` (zero retry, zero budget inflation).
- `429 / cooldown`: `PROVIDER_RATE_LIMIT_429` -> distinct from time-budget exhaustion; zero blind same-route retry; `PIVOT` only to an eligible unvisited lane within remaining parent budget.
- `LOCAL_WAIT_EXPIRED`: local poll window ended while remote process termination is unconfirmed -> `remoteTerminationConfirmed=false`; reconcile exact `runId` before reassigning.
- `LATE_AFTER_DEADLINE`: quarantine late responses arriving after fallback/deadline (`quarantine_late_arrival`); never spawn new work or overwrite committed output.
- `CONTEXT_POLLUTION`: hot-loop, repeated identical error, or scope drift -> trigger `COMPACT` / `COMPACT_AND_RESPAWN` (`demo1-codex-context-compaction` + `fleet_context_policy.preserve_parent_budget_across_compaction`).

## 6. 8-State Pivot & Contamination-Safe 10-Field Compaction
Transitions (`CONTINUE | DEEPEN | REDUCE | PIVOT | COMPACT | HANDOFF | RETURN_PARTIAL | STOP`) follow:
1. Save verified PASSes & `sha256` postimages (`STALE_PASS` if file hash diverged).
2. Separate verified facts from unverified hypotheses and strip foreign `taskId` logs (`build_clean_compaction_packet`).
3. Preserve all 10 handoff fields in `RESUME.md` (`<= 40 lines`, `<= 3 KB`): identity (`taskId`/`runId`), goal & approved scope, monotonic parent budget & remaining sec (`reset=False`), base commit & file hashes, verified PASSes, remaining items, failed approaches (`no-reuse`), current owner, next independent check, and user model directives.
4. Block A->B->A ping-pong via `visitedRoutes`.

## 7. Post-Run Accounting & Policy Comparison
- Compare realized verified completion rate, `wallElapsedSec`, `cumulativeAgentSec`, marginal quality per 100 agent-seconds, overrun rate, sunk-cost retries, post-pivot recovery rate, compaction retention, and rework count (`python -B scripts/reward_time_budget_pivot.py compare-bench`). Record unverified provider token/billing spend as `UNMEASURED`.
