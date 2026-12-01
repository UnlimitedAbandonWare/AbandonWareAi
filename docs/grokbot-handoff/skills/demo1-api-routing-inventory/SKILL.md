> MERGED 2026-11-02 -> canonical: .agents/skills/demo1-api-routing-inventory/SKILL.md (archive copy - do not edit or re-merge).
---
name: demo1 API routing inventory
description: >-
  Use when working on AbandonWare demo-1 search, RAG, ASR, embedding, or LLM
  routing: reuse existing env APIs, follow the current agent cost order (Devin
  swe-2-max → OAuth (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth) → paid API
  → free tier → local Ollama last),
  never log secret values; read docs/API_ROUTING_SPEC.md and
  configs/api-routing.yaml under C:\AbandonWare\demo-1\demo-1\src.
---
# demo1 API routing inventory

## When
Any change that adds or adjusts search, RAG, transcription, embedding, LLM, vision, or hint generation for the local AbandonWare demo-1 tree.

## Required context
- Project root: `C:\AbandonWare\demo-1\demo-1\src`
- Read first: `docs/API_ROUTING_SPEC.md`, `configs/api-routing.yaml`, root `AGENTS.md` **Ollama Model Lock**
- Repo skill (if present): `.agents/skills/demo1-api-routing-inventory/`
- Related: `.agents/skills/demo1-local-llm-gpu-gateway`, `.agents/skills/demo1-rag-platform`
- Enforcement: `scripts/check-model-lock.ps1`

## Policy
1. Prefer APIs already configured in env / `.secrets/providers.json` / Spring props (names and presence only; never open values).
2. Order (current — user 10/24 quota-first; supersedes the 2026-10-03 firepower-first record): Devin (swe-2-max unlimited) → OAuth (`chatgpt-oauth:*` / `gpt-5.6-luna` / Codex OAuth first) → external paid cloud API → free tier → local Ollama last as an exception fallback (Codex credits = occasional lane; SSOT `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` §3 / DEMO1-RULE-SUPERSEDE-LEDGER.md).
3. Product runtime routing (`api-routing.yaml` `policy.order`, `application-llm.yaml`) still carried the old local-first order as of 2026-10-02; changing it is Codex's product-source work (Plan9). Do not patch it from a rules/tools session; note it as FOR_CODEX.
4. Never hardcode or log API key values; reference env var names only (`keyPresent`, `keySource`, lengths).
5. Do not delete existing keys or invent parallel provider stacks.
6. Free-tier claims: before calling a route "free", check per-minute and per-day limits, whether retries double-charge, and whether exhaustion falls back to a paid/default key.

## MODEL LOCK (Meta Display + RAG)
- **Banned as defaults/probes:** `qwen3:8b`, `qwen3:30b`, `qwen3-coder:*`, `gemma3:*`, `qwen2.5:7b-instruct` (not installed; break Display latency and RAG light).
- **Live map:** fast/light/cheap=`qwen3.5:9b`; chat=`gemma4:26b` (alt `gemma4:31b`); judge/coder=`qwen3.8:27b`; vision=`qwen3-vl:8b`; embed=`qwen3-embedding:4b`.
- Alias only: `qwen3:8b` → `qwen3.5:9b`. Never wire the left-hand dead tag into Spring defaults or Display conversate.
- Historical `agent-prompts/*` session logs are not model SoT.

## Workflow
1. Confirm machine inventory: `ollama ls`; env name presence/length only.
2. Map purpose to route list in `configs/api-routing.yaml` (`search|asr|embed|llm`).
3. Apply Ollama alias map (`qwen3:8b` → `qwen3.5:9b`, etc.); never leave banned tags as runtime defaults.
4. Patch existing seams (`KeyResolver`, Brave/Naver search, Conversate ASR, `OllamaEmbeddingModel`, `LlmRouterAspect`).
5. On 401/403/429: no retry, root-cause it, and fall to the next tier; on 404/timeout/empty: log `errorClass` via `ApiRoutingDebug.failure` and fall back to the next tier.
6. After model-default edits, run `scripts/check-model-lock.ps1`.

## Debug
Use `com.example.lms.routing.ApiRoutingDebug` and startup inventory from `ApiRoutingInventoryLogger`. Never print Authorization headers or key material.

