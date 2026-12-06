---
name: virtual-chat-user
description: 'Run adaptive multi-turn virtual user conversations against AbandonWareAi /chat in a real Playwright browser or isolated mock server.'
---

# Virtual Chat User

Use when running simulated multi-turn conversations across the 10 synthetic user personas (`configs/virtual-chat-personas.json` and `configs/virtual-chat-scenarios.json`) via `scripts/virtual_chat_cli.py` and `scripts/virtual_chat_browser_driver.mjs`.

## Prerequisites (Reuse Existing Policies)

1. Read `demo1-test-model-policy` (`configs/agent-test-model-policy.yaml`): never send tests with the default local model (`qwen3.5:9b`) before the 2026-12-30 cutoff; resolve models via `scripts/test_model_policy.py`.
2. Read `demo1-vibe-browser-auth`: reuse `var/vibe-browser-profiles/virtual-chat-test` for persistent browser verification without admin elevation.
3. For public `https://abandonwareai.kro.kr/chat`, pass `--public` (adds `[virtual-chat-test] ` isolation tag and caps sends at 3 per run). Never inject real user PII or production load tests.

## Commands

```powershell
# 1. Stage 1: isolated mock server + real Playwright browser across all 10 personas
python -B scripts/virtual_chat_cli.py run --mock --driver browser --scenarios SCN-01-casual-no-oversearch,SCN-04-web-search-citation-reload,SCN-09-cancel-and-resend,SCN-10-model-routing-session-isolation

# 2. Stage 2/3: loopback live /chat with deterministic or Codex CLI adaptive user
python -B scripts/virtual_chat_cli.py env-check --base http://127.0.0.1:18180
python -B scripts/virtual_chat_cli.py run --base http://127.0.0.1:18180 --driver browser --generator codex-cli --scenarios SCN-04-web-search-citation-reload --auto-handoff
```

## Session Correlation Rule

Always track `virtualRunId`, `codexSessionId` (from `codex exec --json`), and AbandonWareAi `chatSessionId` as distinct fields in `var/virtual-chat-runs/<runId>/sessions.json`.
