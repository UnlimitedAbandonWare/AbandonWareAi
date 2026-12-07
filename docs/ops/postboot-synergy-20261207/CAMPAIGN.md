# Post-Boot Recovery & AbandonWareAi Synergy Campaign (2026-12-07)

- **Repository / Branch**: `UnlimitedAbandonWare/AbandonWareAi` / `codex/owned-runtime-browser-restart`
- **Local Baseline HEAD**: `9fa1e806a6f7b8137c45cef05fe67fcd1b2f6317` (454 commits ahead of pre-analysis SHA `ea7fbde05a88f581f98318be6d0fbe9eee7c3ef3`; local edits/receipts strictly preserved)
- **Commander**: Antigravity Desktop (`Gemini 4 Carbon (High)`, `executionOwner="agy"`)
- **SOL Allocation (2)**:
  - `SOL-01` (`sol-architect`, explicit `gpt-6.1-sol` verified live while preserving `gpt-6.2-sol` global default): Post-boot recovery DAG, core source & policy boundaries, root-cause synthesis
  - `SOL-02` (`sol-verifier`, independent read-only adversarial judge): Counterexample verification, cross-validation, regression & live `/chat` final acceptance
- **Devin Allocation (20, `swe-2-1-max` Free, 3-Wave Staged DAG — never simultaneous 20-dump)**:
  - **Wave 1 (`d01..d08`, Ready immediately, ramped by dispatcher admission)**:
    - `d01..d04`: Boot DAG/drop-ins, live process/port owners, Scheduled Tasks/holds, BHT (`봇`/automation) & account-protection audit
    - `d05..d08`: MCP HTTP(8765)/STDIO & plugin dedupe, CLI/SOL 6.1-6.2 routing, Playwright persistent browser auth, dispatcher/coordinator/memsync/LiveState
  - **Wave 2 (`d09..d16`, Dependency-gated on Wave 1)**:
    - `d09..d12`: Codex session friction, Antigravity hook contradiction/context waste, tool-pick/trace-reuse, adaptive allocator & synergy quantifier baselines
    - `d13..d16`: Conditional OverdriveGuard, BodeClamp active sourceSet & skew gating, conditional Self-Ask risk triggers, conditional neutral judge & review
  - **Wave 3 (`d17..d20`, Dependency-gated on Wave 2)**:
    - `d17..d20`: `/chat` core surface & SHA delta audit, focused regression matrix, live `18180`/public `/chat` verification checks, matched synergy quantification

## Non-Negotiable Guardrails
- Preserve all local edits, active leases, run IDs, and `HOLD_FATAL` (`grok-telegram-bridge` 429 — zero auto-retry).
- Never restart healthy `spring-main` (`18180`, PID 29720), `spring-dev` (`18190`, PID 7300), or `caddy.exe` (PID 16724).
- Never spawn Antigravity headlessly or touch `~/.gemini` auth/keyring; never read `.env`/`.secrets`/`auth.json`; zero git commit/push/reset.
