# GROK_ANTIGRAVITY_PORT_GUIDE — Antigravity(agy) mechanism ported to Grok CLI (demo-1)

> Status: upgraded **2026-11-29 KST** for **Grok CLI 1.0.92** (`swe-2-1-max` Free promo through `2026-12-09 17:00 KST`, legacy `swe-2-max`/`swe-2-flash-max` switchback preserved, dual SOL 6.2 `gpt-6.2-sol` lead/verifier). SSOT rules: `.grok/rules/00-agy-mechanism-ssot.md`, `01-agy-devin20-orchestration.md`, `02-agy-role-routing-and-gates.md` (39 zero-reference legacy rule files archived under `docs/archive/grok-rules/20261129/`).
> Companion rule doc: `docs/agents-rules/DEMO1-GROK-CLI-AGY-MECHANISM.md` · Bilingual Runbook: `data/agent-handoff/agy-to-grok-20261129/MIGRATION_RUNBOOK.md`.

How the Antigravity operating model (coordinator + Devin `swe-2-1-max` workers + dual SOL 6.2 `gpt-6.2-sol` lead/verify lanes) runs independently inside **Grok CLI 1.0.92** on `C:\AbandonWare\demo-1\demo-1\src` with zero impact on Codex (`~/.codex/`, `.codex/`, `DOT_OUTBOX.md`) and full bidirectional Antigravity <-> Grok return continuity.

## 1. Architecture map

| Layer | Files | Role |
| --- | --- | --- |
| Rules (auto-load) | `.grok/rules/00-agy-mechanism-ssot.md`, `01-agy-devin20-orchestration.md`, `02-agy-role-routing-and-gates.md` (+ 3 legacy keepers) | Instruction precedence, Devin-20 `swe-2-1-max` orchestration, 3-lane role table, ATIF/cost/Codex isolation gates |
| Project Config & MCP | `.grok/config.toml`, `.grok/home-config-overlay.toml` | Stdio MCP wiring for `awx-control-tower`, `agy_fleet` (`agy_fleet_launch`/`agy_fleet_finalize` 210s timeout), and `devin_sub` |
| Isolated Launcher | `scripts/grok_agy_console.ps1` | Process-local isolation (`GROK_CODEX_SESSIONS_ENABLED=false`, `GROK_CURSOR_MCPS_ENABLED=false`, `GROK_CLAUDE_MCPS_ENABLED=false`), context refresh, inspect & headless modes |
| Lifecycle hooks | `.grok/hooks/agy-workflow-hooks.json` -> `scripts/grok_agy_hook.py` | GHAH-01..04: SessionStart fleet/context-pack banner, UserPromptSubmit fleet telemetry nudge, PreToolUse claim/secret guard, PostToolUse synthesis tracker, opt-in Stop gate |
| Agents (subagents) | `.grok/agents/agy-{conductor,directive-writer,light-editor,report-reviewer,request-router}.md` | Named agy roles (`model: inherit`, `agents_md: true`) updated for `swe-2-1-max` & MCP parity |
| Roles | `.grok/roles/agy-evidence-auditor.toml` (read-only), `agy-fleet-dispatcher.toml` (all) | Capability defaults for role runs |
| Personas | `.grok/personas/agy-directive-architect.toml`, `agy-light-doc-writer.toml`, `agy-verdict-judge.toml` | File-in/file-out contract prompts with `[[inputs]]`/`[[outputs]]` |
| Slash commands | `.grok/commands/devin20.md`, `agy-brief.md`, `agy-pulse.md`, `agy-review.md`, `agy-resume.md`, `browser-verify.md` | User-invoked workflows (see §4) |
| Skills | `.grok/skills/agy-*/SKILL.md` (24 dirs) + `demo1-grokbot-continuation` (25 total) | Recipe mirrors + alternatives (`agy-browser-alternative`, `agy-resume-continuity`, `agy-sol-pair-verify`, `agy-workflow-runner`) |
| Fleet & Context Tooling | `scripts/grok_devin_fleet.py`, `grok_devin20_planner.py`, `grok_fanout_bridge.py`, `grok_devin_supervisor_bridge.py`, `grok_agy_intake.py`, `grok_batch_review.py`, `agy_to_grok_bridge.py` | Thin front-ends over `devin_offload_cli.py`, `devin_sub.py`, `agy_fanout.py`, `devin_fleet_orchestrate.py`, and bidirectional `export-context` / `ingest-return` |
| Installer & Verifier | `scripts/grok_agy_port_install.py`, `scripts/verify_grok_agy_port.ps1`, `scripts/test_grok_agy_port_e2e.py` | Mirror `.grok` assets into `~/.grok` (excluding `.bak`/`.tmp`), `--sanitize-config` (`[privacy]` cleanup), strict E2E + `grok inspect --json` MCP/warning audit |

## 2. Lifecycle hooks & Cockpit — `scripts/grok_agy_hook.py`

`.grok/hooks/agy-workflow-hooks.json` registers `python -B scripts/grok_agy_hook.py` (timeout 15s) on Grok CLI lifecycle events (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`). The hook reads one JSON event from stdin and **always exits 0 (fail-open)**.

- **Skip boundary**: Silent exit when cwd contains `grok-telegram` or `AWX_AGY_WORKER_ORIGIN=devin`.
- **GHAH-01 (`SessionStart`)**: Emits compact cockpit banner with active `.fleet-progress.json` counts, `grok-agy-context/latest.json` freshness/exportId/incomplete count, `pendingReturnCount`, stop-gate state, and pending synthesis count; appends JSONL telemetry to `var/grok-agy-hooks/events.jsonl`.
- **GHAH-02 (`UserPromptSubmit` / `PreToolUse`)**: Appends observe-only ledger telemetry, checks `agy_to_grok_bridge` pack staleness or active fleets, and warns softly on sensitive file paths or unleased edit paths without blocking normal read-only inspection.
- **GHAH-03 (`PostToolUse`)**: Surfaces `hookSpecificOutput.additionalContext` once when a `data/agent-handoff/devin-sub/<task>/result.json` finishes without a synthesis marker (`synthesis.json`, `synthesis.md`, `synthesized.marker`, `SYNTHESIZED`).
- **GHAH-04 (`Stop`)**: Only with `GROK_AGY_STOP_GATE=1` on a genuine main-agent `end_turn` (`!subagentType && !stopHookActive`) when active `.fleet-progress.json` jobs or unsynthesized Devin batches remain open.

Test env overrides: `GROK_AGY_HOOK_LEDGER_DIR`, `GROK_AGY_HOOK_DEVIN_SUB`, `GROK_AGY_STOP_GATE`.

## 3. Fleet tooling, MCP parity & `swe-2-1-max` policy

All Grok CLI sessions started via `scripts/grok_agy_console.ps1` have native stdio MCP access to **`agy_fleet`** (`agy_turn_cockpit`, `agy_batch_slice`, `agy_fleet_validate`, `agy_fleet_launch`, `agy_fleet_pulse`, `agy_fleet_rebalance`, `agy_fleet_evidence`, `agy_fleet_evidence_batch`, `agy_fleet_sol_packet`, `agy_fleet_finalize`) and **`devin_sub`**, plus the Python stdlib CLIs:

```powershell
# 0) Launch Grok CLI with Codex isolation + fresh Antigravity context pack
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/grok_agy_console.ps1 -RefreshContext -Inspect
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/grok_agy_console.ps1 -RefreshContext

# 1) Build/validate a <=20-worker file-disjoint plan (swe-2-1-max Free promo default)
python -B scripts/grok_devin20_planner.py plan --spec spec.json --out var/grok-devin20/plan-<ts>.json
python -B scripts/grok_devin20_planner.py validate --spec spec.json

# 2) Launch / advance managed fleet or wait/collect
python -B scripts/grok_devin_fleet.py fleet20 --plan var/grok-devin20/plan-<ts>.json [--dry-run]
python -B scripts/grok_devin_fleet.py status --run-id <id>...
python -B scripts/grok_devin_fleet.py collect <id>... --require-terminal --out aggregate.json
python -B scripts/grok_devin_fleet.py verify <id>... -n 2

# 3) Independent SOL 6.2 cross-verification (lead + verifier)
python -B scripts/agy_codex_sol.py exec --role sol-verifier --sandbox read-only --fleet-id <id> --timeout 600 "<prompt>"
```

- **Cost & Model Policy**: `swe-2-1-max` (`reasoningEffort="max"`, Free promo through `2026-12-09 17:00 KST`) checked by `C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py`. Legacy `swe-2-max` and `swe-2-flash-max` switchbacks stay intact; `*-lightning`/`--cloud`/paid fallback are blocked; STOP with zero retry on HTTP `401/403/429`.

## 4. Slash commands (`.grok/commands/`)

- `/agy-resume` — Reads `data/agent-handoff/grok-agy-context/latest.md` + `latest.json` (and refreshes via `agy_to_grok_bridge.py export-context`), resumes unfinished Antigravity fleet/conversation work immediately, and records return handoffs via `ingest-return`.
- `/devin20 <request>` — Splits work into file-disjoint `swe-2-1-max` task specs (`var/grok-devin20/`), runs `agy_fleet_validate` / `launch` / `pulse` (60-120s) / `finalize`, and enforces dual SOL 6.2 verification.
- `/agy-brief [DEVIN|CODEX] <kebab-topic> <request>` — Builds a compliant `PASTE_*` brief using `STANDARD_SKILL_PRESET` (`@demo1-vibe-max-agency`), `brief_save.py`, and `devin_brief_lint.py`.
- `/agy-pulse [pulse|manage|reap|approvals|batch|watch]` — Read-only fleet heartbeat across `.fleet-progress.json` & `grok_devin_supervisor_bridge.py`.
- `/agy-review [--batch-dir <dir>] [--run-id <id>]...` — Independent `gpt-6.2-sol` evidence review (`grok_batch_review.py`, exit 0 only on `PASS`).
- `/browser-verify` — Replaces Antigravity's `browser_subagent` using project browser scripts (`scripts/chat_patch_verify_cycle.py`, `tools/lens_visual_check/lens_visual_check.cjs`, `scripts/mrbd_visual_gate.py`, headless Playwright/Chromium checks).

## 5. Incompatible Antigravity Features -> Grok CLI Replacements

| Antigravity Native Mechanism | Grok CLI 1.0.92 Alternative |
| --- | --- |
| `browser_subagent` (built-in webview GUI) | `/browser-verify` + `.grok/skills/agy-browser-alternative/SKILL.md`: existing Playwright/Chromium scripts, `scripts/chat_patch_verify_cycle.py`, `node tools/lens_visual_check/lens_visual_check.cjs`, `scripts/mrbd_visual_gate.py`. |
| Native `/swarm` board | `.grok/config.toml` `agy_fleet` MCP + `scripts/devin_fleet_orchestrate.py` (`advance --take-handoff`, 60-120s `agy_fleet_pulse`, `agy_fleet_rebalance`, `agy_fleet_finalize`). |
| `run_workflow` Python fan-out | `.grok/skills/agy-workflow-runner/SKILL.md`: `devin_fleet_orchestrate.py` DAG (`after`/`dependsOn`), `scripts/grok_fanout_bridge.py`, `scripts/agy_codex_sol.py`. |
| `schedule` built-in cron/timer | Detached fleet supervisor (`take_handoff`), `devin_sub` `tick-loop`, and existing Windows scheduled tasks (no new daemons). |
| `ask_question` UI modal | `.grok/rules/00-agy-mechanism-ssot.md` Self-Ask (`scripts/codex_question_classifier.py`): AUTO for reversible work, ASK_ONCE text prompt only for irreversible/cost/policy decisions. |
| `generative_ui` / `ui-plugin-navigation` / `mcp-app-development` | Structured Markdown tables, artifacts under `data/agent-handoff/`, and CLI JSON reports (`--json`). |
| `list_plugin_accounts` | `C:\Users\nninn\grokbot-tools\live-state\Get-LiveState.ps1` + env-var-name inventory (never reading `auth.json`/`.env`). |

## 6. Bidirectional Context Bridge — `scripts/agy_to_grok_bridge.py`

- **AGY -> Grok (`export-context`)**: Reads `LIVE_STATE.md`, `DOT_MEMORY_PACK.md`, `docs/PROJECT_STATUS.md`, incomplete `data/agent-handoff/devin-fleet/*.fleet-progress.json` + `manifest-*.json`, metadata-only SQLite `mode=ro` (`conversation_summaries` id/title/modified/workspace only — no raw prompts or brain files), and top handoff headers. Redacts secrets strictly and writes `data/agent-handoff/grok-agy-context/latest.{md,json}` (`awx.agy-grok-continuity-pack.v1`, unique `exportId` + `packSha256_12`).
- **Grok -> AGY (`ingest-return`)**: Validates `awx.grok-agy-return-handoff.v1` JSON (`--file` or `--json-text`), enforces `DONE` evidence/artifact requirement, `BLOCKED` blocker+nextAction requirement, monotonic `revision` per `taskRef`, and `codexBoundary` (`dotOutboxMutated=false`, `codexFilesMutated=false`, `secretsRead=false`), appends fsynced JSONL to `data/agent-handoff/grok-agy-context/return-handoff.jsonl`, and regenerates `RETURN_HANDOFF.md`.
- **`DOT_OUTBOX.md` & Codex isolation**: Grok NEVER writes to `data/agent-handoff/DOT_OUTBOX.md`, `data/agent-handoff/codex-autonomy/*/state.md`, `~/.codex/`, or `.codex/`.

## 7. Install, verify, rollback — `scripts/grok_agy_port_install.py`

Mirrors `.grok/` assets into `~/.grok/` (or `--target-home <dir>`): `rules/0*.md`, `agents/agy-*.md`, `roles/agy-*.toml`, `personas/agy-*.toml`, `commands/*.md`, `skills/agy-*/SKILL.md` plus `hooks/agy-workflow.json`. Excludes `.bak` and `.tmp` clutter automatically, preserves `PROTECTED_NAMES` (`auth.json`, `config.toml`, `sessions`, `active_sessions.json`), and offers `--sanitize-config` to strip deprecated `[privacy]` / `privacy_banner_acked` keys from `config.toml` with backup.

```powershell
python -B scripts/grok_agy_port_install.py --check
python -B scripts/grok_agy_port_install.py --dry-run
python -B scripts/grok_agy_port_install.py --apply
python -B scripts/grok_agy_port_install.py --sanitize-config
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_grok_agy_port.ps1 -StrictComplete -Audit
python -B scripts/grok_agy_port_install.py --uninstall
```

Rollback:
1. Run `python -B scripts/grok_agy_port_install.py --uninstall` to remove mirrored files cleanly and restore `uaw-grokbot.md` from `.bak-*`.
2. Restore any archived rules from `docs/archive/grok-rules/20261129/` if older standalone rule files are needed (`data/agent-handoff/agy-to-grok-20261129/archived-rules/manifest.json` records SHA-256 checksums).
3. Restore `~/.grok/config.toml` from `~/.grok/config.toml.bak-*` if reverting home configuration.

## 8. Standing gates (apply to every lane)

Zero changes to `~/.codex/`, `.codex/`, `~/.gemini/antigravity/`, or `~/.grok/auth.json`; no git commit/push; no secret reads; no HTTP `401/403/429` retry; DONE claims require fresh command + exit + artifact receipts (`02-agy-role-routing-and-gates.md`).
