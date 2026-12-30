# Hydrogen Execution Card, Stall Pivot & Matched Evaluation Reference

Load on demand from [agy-hydrogen-execution](../SKILL.md). Keep active prompts compact; `32 KiB` (`0.25x`) is a soft **byte** guidance, not an API/subscription token count.

## 1. Compact Task Card Schema (reuse existing handoff fields)

Include only verified facts needed for the next step (omit raw logs and secrets):

1. **Goal & Core Ask**: One sentence stating the user request and expected behavior.
2. **Checkout Anchor**: Repo root, branch/ref, `HEAD` SHA, and SHA-256 fingerprints of dirty/target files.
3. **Ownership & Prior State**: `taskId`, `revision`, current owner/leases, active `runId`s, and already-verified `PASS` receipts.
4. **Targeted Anchors**: 1–3 exact `file:line` references (definition + call site).
5. **First Failure / Repro**: Minimal input or command, expected result, actual result.
6. **Scope & Guards**: Allowed edit paths (`<= 2` for direct Hydrogen High), protected files, `no-auto-retry 401/403/429`, `no-paid-fallback`, `singleWriterPerFile`.
7. **Next Step & Exit Rule**: Exact runnable command/check, acceptance condition, and escalation (`sol-1` on 2nd identical failure) or rollback trigger.
8. **Evidence Split**: Separate `OBSERVED` (executed locally), `REPORTED` (worker claim), and `UNVERIFIED` / `NOT_RUN` / `UNKNOWN` (live UI, provider quota).

## 2. Two-Failure Stall-Pivot Checklist

- [ ] Is there a **new observation** since attempt 1? If not, do not repeat the same command.
- [ ] Attempt 1 failed on a confirmed narrow scope (`<= 2` files, non-security)? One bounded `extra` retry is permitted.
- [ ] Attempt 2 failed identically or revealed an ambiguous cross-module interface? Stop retrying and escalate one discriminating question + counterexample + first failure + source SHA-256s to `SOL 6.2` (`codex_sol:sol_review`).
- [ ] Compaction or session switch? Save `taskId`, `revision`, source SHA-256s, valid PASS, active HOLDs, lease owner, and the single next check to `work_journal.py` before continuing.
- [ ] Provider error `401/403/429`, `sharedGeminiExhausted`, or `hydrogenAvailable=false`? Freeze only the affected lane, preserve IDs, never rotate accounts or retry automatically.

## 3. Five-Archetype Matched Comparison Protocol

Evaluate changes with `python -B scripts/fleet_fallback_metrics.py compare-native --input <sanitized-pairs.json>`. Hold source, input, tools, time budget, and acceptance rubric identical in a frozen `basisSha256`.

| # | Archetype | Baseline (legacy delegate-all) | Candidate (`agy-hydrogen-execution`) |
|---|---|---|---|
| 1 | Narrow 1–2 file bugfix | `H1_HYDROGEN_DELEGATED_MICRO` (Devin spawn) | `H1_HYDROGEN_HIGH_DIRECT` (direct High + focused test) |
| 2 | MCP/tool read + compact card | Full re-read / repeated status | Compact card + hash/slice reuse |
| 3 | Multi-file complex defect | Repeated local Hydrogen retries | Compact SOL 6.2 counterexample + scoped fix |
| 4 | 2–3 disjoint independent tasks | Sequential single-agent work | Parallel Free Devin (`swe-2-1-max`, single writer/file) |
| 5 | Compaction/interruption resume | Fresh session restart (lost context) | Checkpoint resume preserving `taskId`, revision, hashes, PASS/HOLD |

### Honest Reporting Rules

- Label `evidenceKind` accurately: `"synthetic"` for local policy/routing simulations, `"native-receipts"` only for attributable live client executions with distinct `workerId` / `verifierId`.
- If Neon or Helium is unavailable in the current account, mark the cross-model arm `NOT_RUN` — never extrapolate API pricing benchmarks into Antigravity subscription deductions.
- Track: accepted unique tasks, completion rate, elapsed time (first result & acceptance), queue wait, rework count, duplicate tool calls / repeated file reads, and observed usage (`"UNKNOWN"` / `"NOT_OBSERVED"` when unavailable).
- Keep the direct path whenever delegation worsens latency or rework on low-difficulty tasks.
