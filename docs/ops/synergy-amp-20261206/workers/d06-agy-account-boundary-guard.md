# Devin-06 — Antigravity Account Boundary Guard Verification

- **run**: `devin-sub/20261206-002758-devin-06-antigravity-account-pro-74faf5`
- **date**: 2026-12-06 KST
- **verdict**: **PASS** — zero active headless Antigravity spawn and zero Antigravity OAuth reuse found in the scoped static scan and live scheduled-task inspection.
- **machine-readable scan**: `var/synergy-amp-poc/d06-agy-account-boundary-guard/compliance.json` (`overallVerdict: PASS`, 10/10 checks PASS) — compliance.json:5, compliance.json:107-463.

## Scope and method

Scoped inputs were `AGENTS.md:120-127`, `scripts/agy_headless.py`, `scripts/post_boot_recover.py` (especially line 217), `configs/orchestration-legacy-registry.json`, post-boot account-protection configs, and Windows scheduled tasks `AgyAutoTriggerTick` / `DEMO1AgyDevinSuccessor`. The scan was static plus read-only Task Scheduler inspection. It did not open secrets or credential files, did not perform git writes, and did not start Antigravity.

## Compliance findings

| Check | Result | Evidence |
|---|---:|---|
| Account-protection rule exists and is the controlling boundary | PASS | `AGENTS.md:120-127`: users work in official Antigravity IDE/CLI; Codex/Devin/Grok/product servers/MCP/schedulers/recovery tools must not spawn Antigravity or read/copy/reuse OAuth material; 401/403/429 must not trigger account switching or Antigravity recovery. |
| Retired headless entrypoint is inert | PASS | `scripts/agy_headless.py:1-11` contains only a retired shim. Runtime probe `python -B scripts\agy_headless.py` exited `3` and printed `{"status": "antigravity_external_execution_disabled"}` with empty stderr; recorded in compliance.json:109-143. |
| Post-boot drop-ins cannot recruit Antigravity | PASS | `scripts/post_boot_recover.py:216-218` returns `None` when the service name or any launch command argument contains `antigravity`; recorded in compliance.json:145-159. |
| Credential/OAuth boundary in recovery | PASS | `scripts/post_boot_recover.py:5-8` says the module never reads credential material. OAuth recovery is scoped to ChatGPT keepalive (`scripts/post_boot_recover.py:39`, `scripts/post_boot_recover.py:1515-1522`), not Antigravity. Checkpoint keys matching secret/token/password/credential/api-key/authorization are redacted at `scripts/post_boot_recover.py:1931-1932`. |
| `-Headless` is not an Antigravity spawn in post-boot recovery | PASS | The literal `-Headless` occurrence is part of the existing core sweep launcher `check_and_autostart_services.ps1` at `scripts/post_boot_recover.py:1499-1506`; its context contains no Antigravity executable or OAuth reference. |
| Legacy orchestration registry retires external headless spawn | PASS | Current registry entry `configs/orchestration-legacy-registry.json:212-215` marks `AgyAutoTriggerTick / external headless agy spawn` as `DISABLED_CANCELLED`, replaced by official user-operated Antigravity Desktop plus managed Devin/Codex lanes. |
| Post-boot configs encode the account boundary | PASS | `configs/post-boot.d/hubs.json:4-6` and `configs/post-boot.d/desktop-helpers.json:4-6` exclude Antigravity and state that those owners never access or reuse Antigravity OAuth state. |
| Legacy cutover manifest keeps the old trigger disabled | PASS | `configs/post_boot_legacy_tasks.json:83-87` sets `AgyAutoTriggerTick` to `disable` with rollback policy `keep-disabled`; `configs/post_boot_legacy_tasks.json:147` forbids registering or re-enabling Antigravity tasks during rollback. |
| Live scheduled tasks show zero active Antigravity spawn | PASS | Read-only `Get-ScheduledTask` scan exited `0`: `AgyAutoTriggerTick` is `Disabled` / `enabled=False`; `DEMO1AgyDevinSuccessor` is `Ready`, but its action only writes `var\agy\DEVIN_SUCCESSOR_ACTIVE` and does not invoke an Antigravity executable, `agy_headless`, OAuth, token, or credential path. Details are embedded in compliance.json:316-373. |
| Scoped scripts have zero Antigravity-OAuth reuse lines | PASS | Static regex scan over `scripts/agy_headless.py` and `scripts/post_boot_recover.py` found `matchCount=0` lines combining Antigravity with OAuth/token/credential access; compliance.json:374-388. |

## Official Antigravity Desktop extension seams

The official supported customization seams are **Rules, Skills, Plugins, Hooks, and MCP servers**. Public documentation availability was verified with unauthenticated `curl.exe` probes: all six pages returned HTTP `200` with curl exit `0` (`rules/`, `skills/`, `customization-discovery/`, `hooks/`, `mcp/`, `build-plugins/`); recorded in compliance.json:390-461.

| Seam | Supported path / meaning | Local evidence |
|---|---|---|
| Rules | Persistent workspace or global instructions discovered from `AGENTS.md`, `GEMINI.md`, or `.agents/rules/*.md`. | Root rule boundary in `AGENTS.md:120-127`; plugin rule restatement in `.agents/plugins/demo1-agy-fleet-orchestrator/rules/AGENTS.md:9-11`. |
| Skills | Directory bundles with `SKILL.md`; the agent sees name/description and reads the full skill when relevant. | `.agents/plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md:1-8`. |
| Plugins | Versioned plugin directories can bundle skills, rules, custom agents, hooks, and MCP servers. | `.agents/plugins/demo1-agy-fleet-orchestrator/plugin.json:1-7`; discovery summary in `docs/ops/synergy-amp-20261206/sol/sol-02-agy-architecture.md:16-18`. |
| Hooks | `hooks.json` lifecycle command hooks in workspace/global/plugin scope. | `.agents/plugins/demo1-agy-fleet-orchestrator/hooks.json:1-11` and workspace `.agents/hooks.json:1-39`. |
| MCP | `mcp_config.json` registers Model Context Protocol servers/tools for the official client. | `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:1-11` registers `agy_fleet` using `scripts/agy_fleet_mcp.py`. |

Important boundary: `execution_owner="agy"` in MCP/orchestration metadata is a work-ownership label, not permission to open a new Antigravity session. This distinction is already documented in `docs/ops/synergy-amp-20261206/sol/sol-02-agy-architecture.md:18` and `.agents/plugins/demo1-agy-fleet-orchestrator/rules/AGENTS.md:9-11`.

## Residual observations (not active violations)

1. `AgyAutoTriggerTick` still exists as a **Disabled** scheduled task with a legacy `agy_intake.py` action. It is inactive, and the cutover manifest says `keep-disabled` / never re-enable.
2. `DEMO1AgyDevinSuccessor` remains **Ready**, but the current action only creates a local marker file. It does not start Antigravity and does not touch OAuth material.
3. The active registry still describes official user-operated Antigravity as the Main Orchestrator in the architecture. That is compatible with the account boundary only because external automation is limited to managed Devin/Codex/SOL lanes and the user opens official Antigravity sessions directly.

## Acceptance evidence

- Static compliance scan JSON: `var/synergy-amp-poc/d06-agy-account-boundary-guard/compliance.json` — valid JSON, `overallVerdict=PASS`, 10 checks, 0 failures (`python json.load` verification exit `0`).
- This report: `docs/ops/synergy-amp-20261206/workers/d06-agy-account-boundary-guard.md`.
