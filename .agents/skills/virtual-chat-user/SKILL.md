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

## Visitor evidence · 2026-12-25

For first visits use `--driver browser --visitor-default` in a fresh context without a profile or explicit model. Keep forced-model, sync API and returning-profile checks separate. Start listening before one send. Bind one terminal event to one new visible answer and generate follow-ups from visible text. Keep wire and displayed text separate.

Use the same public run directory across scenarios and resumes. Reserve one of three slots before each attempt, including an interrupted one. Stop the affected lane on 401, 403 or 429. Never reset the count to repeat a question. Recheck with `python -B scripts/test_virtual_chat_run_budget.py` after launcher or driver changes.

## Reuse the run

Pass the same scenario, ordered turns, visitor mode and build to [quality review](../conversation-quality-review/SKILL.md). If a matching bundle exists, inspect it before sending another question. Use a new run only for an uncovered case or a changed input.

## Commands

```powershell
# 1. Stage 1: isolated mock server + real Playwright browser across all 10 personas
python -B scripts/virtual_chat_cli.py run --mock --driver browser --scenarios SCN-01-casual-no-oversearch,SCN-04-web-search-citation-reload,SCN-09-cancel-and-resend,SCN-10-model-routing-session-isolation

# 2. Stage 2/3: loopback live /chat with deterministic or Codex CLI adaptive user
python -B scripts/virtual_chat_cli.py env-check --base http://127.0.0.1:18180
python -B scripts/virtual_chat_cli.py run --base http://127.0.0.1:18180 --public --driver browser --generator codex-cli --scenarios SCN-04-web-search-citation-reload --auto-handoff
```

## Session Correlation Rule

Keep run, Codex, chat and turn identifiers distinct. Persist only redacted identifiers for correlation.
