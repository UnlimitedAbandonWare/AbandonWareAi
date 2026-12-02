# devin_offload_cli — patterns and contracts

Wrapper: `python -B scripts/devin_offload_cli.py <subcommand>` (repo root `C:\AbandonWare\demo-1\demo-1\src`). Invokes `python -B C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py <cmd>` per call and parses stdout JSON (`--devin-sub` / env `DEVIN_SUB_PY` overrides). Fleet subcommands (`validate`/`launch`/`status`/`finalize`/`reallocate`) and MCP batch contracts live in [fleet-commands.md](fleet-commands.md).

## Plan JSON schema (`--plan`)

```json
{
  "tasks": [
    {
      "title": "3-6-word-kebab",
      "goal": "imperative: WHAT + WHY, exact files/functions (>=15 chars)",
      "context": "facts Codex already verified; Devin must not redo them",
      "access": "edit | read-only",
      "allowed_paths": ["scripts/foo.py", "docs/bar.md"],
      "acceptance": ["python -B scripts/foo_test.py -> PASS"]
    }
  ]
}
```

Inline variants: repeatable `--task '<json object>'`, or single spec via `--goal/--accept/--allow/--access/--title/--context`.

## `plan-check`

Mirrors `devin_sub` delegate guards before anything launches:
- `goal >= 15` chars; 1..8 non-empty acceptance checks
- `access=edit` requires non-empty `allowed_paths`; `read-only` drops them
- Path normalization = `devin_sub.norm_path`: repo-relative, `/` separators, no `..`, no `.git`, refuses `.env*`/`*secret*`/`*token*`/`auth.json`/`*credential*`/`*.pem`/`*.key`
- Secret-like token regex in goal/context refused
- Scope-disjoint across all `edit` tasks; `read-only` tasks never conflict

Output: `{ok, issues[], conflicts[], tasks[{title,access,allowed_paths,acceptance}]}`; `--dry-run` adds `delegate_argv`.

## `delegate` / `batch-status` / `collect-results`

- `delegate`: runs `plan-check` internally; calls `devin_sub delegate` per surviving task and returns `{ok, dryRun, delegated[{title,ok,run_id,state,reason,deduped,result_dir}]}`. `--force` bypasses dedupe only, never validation.
- `batch-status <rid...> [--run-id <rid>]`: compact batch status; `--watch --interval 15 --timeout 900` re-polls until terminal (`DONE`/`NEEDS_CONFIRM`/`FAILED`/`BLOCKED`/`STOPPED`).
- `collect-results <rid...>`: aggregates `devin_sub result <rid>` with `--out file.json` and `--require-accepted` / `--require-terminal` exit gating.

## Plan fields (`devin_fleet_orchestrate.py`)

Adds `worker` / `id`, `priority` (`P0`..`P3` / `critical|high|medium|low` / `0..9`; edit default `P1`, read-only `P2`), `difficulty` (`low|medium|high`), `model` (`auto|swe-2-1-max|swe-2-max|swe-2-flash-max`; `swe-2-1-max` active Free promo default through `2026-12-09 17:00 KST`; legacy `swe-2-max`/`swe-2-flash-max` switchable preserved; `*-lightning`/Cloud/paid auto-fallback blocked).

## Typical fan-out

1. Split into N scope-disjoint specs -> `validate --plan p.json --auto-route`.
2. `launch --plan p.json --auto-route --manifest m.json` -> record `run_id`s.
3. `status --manifest m.json --watch` (or MCP `devin_sub_wait` / `agy_fleet_pulse`) -> wait for terminal.
4. `finalize --manifest m.json --rollup --sol-digest digest.md` -> release claims + SOL digest; `reallocate --manifest m.json` for failures (`401`/`403`/`429` never retried); add `--verify-chat` only when primary `/chat` verification is needed.
