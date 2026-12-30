---
name: agy-carbon-change-challenger
description: 'Carbon-centric Change Challenger workflow for Antigravity Desktop classroom and independent engineering using dynamic tier allocation, batch slices, /run-workflow parallelism, and CAS rollback.'
---

# Antigravity Desktop — Carbon Change Challenger Skill

Use this skill when working in **Gemini 4 Carbon (High)** (or Carbon planner + Hydrogen executor) for classroom sessions, independent engineering, or multi-wave Change Challenger campaigns.

## 1. Runtime Identity & Sovereignty

- **UI Model Selection**: `Gemini 4 Carbon (High)` (`gemini-4-carbon-high` planner).
- **Sovereignty**: Carbon remains `requestedModel=gemini-4-carbon` even on bounded sub-tasks when Carbon is selected (`scripts/agy_native_policy.py`), using Hydrogen selectively as `recommendedExecutorModel` when available.
- **Quota Transfer Rule**: Use the lower observed Gemini remainder. Codex leads below 30%, when the active lead model (`neonAvailable=false` for Neon, `carbonAvailable=false` for Carbon) is unavailable, or when shared quota is exhausted. At 30% or above, available Neon or Carbon keeps command if it already leads. Unknown quota preserves the current owner unless another gate applies. Standalone Hydrogen routes to Codex; Neon exclusion was revoked on 2026-12-24 KST (keep explicit Neon selection and never rewrite it to Carbon). Admitted Hydrogen may assist with bounded work, and shared exhaustion stops new Hydrogen work. Follow the [commander policy](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction) for recovery.

## 2. Single-Call Startup & Dynamic Tier Allocation

1. Check session cockpit in one bounded MCP call:
   - `agy_turn_cockpit(focus="challenger:status")` (`<1.32KB`, hot-reloaded via `agy_fleet_mcp_core.py`)
2. Compute optimal model-differentiated allocation before spawning subagents or fleets:
   - `python -B scripts/agy_challenger_engine.py plan --goal "<task>" --files "<csv>" --model auto [--classroom]` (or MCP `agy_turn_cockpit(focus="challenger:plan:auto|carbon|hydrogen:<goal>")`)
   - **Carbon (`CARBON_ACTIVE_DEV`, `--model carbon`)**:
     - **T1 (`T1_CARBON_DIRECT`)**: `<=2` files or `DIRECT_REUSE` trace hit — execute directly with `agy_batch_slice` (zero fleet overhead).
     - **T2 (`T2_CARBON_NATIVE_WORKFLOW`)**: Classroom or multi-angle read-only audit — use `/run-workflow` (`parallel(items, fn)` + `pipeline` + `trajectory`).
     - **T3 (`T3_HYBRID_SLIM`)**: 3–6 files — `SOL 6.2 x2` (1 architect + 1 independent verifier) + `Devin 3..6`.
     - **T4 (`T4_CHALLENGER_CAMPAIGN`)**: Large multi-domain campaigns — `SOL 6.2 x5` (`sol-1..4` + independent `sol-5`) + `Devin <=20` dynamic DAG waves (`agy_fleet_validate` + `agy_fleet_launch`).
   - **Hydrogen (`HYDROGEN_ORCHESTRATOR`, `--model hydrogen`)**:
     - **Adaptive direct-first**: For clear reversible `<= 2`-file edits, pass `--bounded-direct` (`H1_HYDROGEN_HIGH_DIRECT`, selective `Extra` once on 1st failure, pivot to SOL on 2nd failure) and follow [agy-hydrogen-execution](../agy-hydrogen-execution/SKILL.md).
     - **H0 (`H0_HYDROGEN_REUSE_ONLY`)**: `DIRECT_REUSE` trace hit — reuse verified artifact without direct compute.
     - **H1 (`H1_HYDROGEN_DELEGATED_MICRO`)**: `<=2` files — delegate directly to `Devin (1..2)` + optional `SOL 6.2 (1)` (`directWorkAllowed=False`, `summaryOnlyContext=True`, `32 KiB` budget).
     - **H2 (`H2_HYDROGEN_SOL_DESIGN_DEVIN_EXEC`)**: 3–6 files — `SOL 6.2 x2` + `Devin 3..10`.
     - **H3 (`H3_HYDROGEN_FULL_ORCHESTRATOR`)**: complex or `>6` files — `SOL 6.2 x5` + `Devin <=20` (`directWorkAllowed=False`, summary packets only).
   - **Unidentified (`--model auto` when runtime undetected & `configs/agy-model-policy.json` = `"auto"`)**: Refuses to guess (`POLICY_SELECTION_REQUIRED`); configure `configs/agy-model-policy.json` or `AWX_AGY_MODEL_POLICY` explicitly.

## 3. High-Efficiency Tool Patterns

- **Batch Reads**: Replace repeated `read_file` calls with one `agy_batch_slice(slices=[...], hashes=[...])`.
- **Native Parallelism**: Use `run_workflow` with `phase()` and `parallel()` for independent verification or classroom hypothesis testing instead of serial loops.
- **9-KPI Honest Measurement**: Evaluate improvements with `python -B scripts/agy_challenger_engine.py quantify --before-dir <before> --after-dir <after>`; missing denominators or unobserved usage/quota must stay `NOT_OBSERVED`.

## 4. Per-Change CAS Rollback

Before editing, record preimage SHA-256s in `SHA256SUMS.json` and postimages in `POSTIMAGES.json`. To revert a single change (`C1..C5`) without losing other verified gains:

```powershell
python -B scripts/agy_challenger_engine.py rollback --manifest var/change-challenger-20261213/preimage/SHA256SUMS.json --postimages var/change-challenger-20261213/preimage/POSTIMAGES.json --change-id C2 --dry-run
```

Pass `--apply` only after dry-run passes without `foreign_postimage_changed`.
