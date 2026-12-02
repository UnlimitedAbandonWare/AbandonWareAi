> MERGED 2026-11-02 -> canonical: .agents/skills/demo1-agent-api-spend-guard/SKILL.md (archive copy - do not edit or re-merge).
---
name: demo1 agent API spend guard
description: >-
  Use during Codex/Devin/agent vibe-coding or verification on demo-1 to pick
  models and APIs in the current order (Devin swe-2-max → OAuth
  (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth) → paid API → free → local
  Ollama last), skip successful replay, cap live calls
  per brief, classify failures before retry, and log [AWX][api-spend]
  attribution without hard-capping production traffic.
---
# demo1 agent API spend guard

## When
Codex, Devin, Grok CLI or Clean doing vibe coding or verification on AbandonWare demo-1, whenever a step will call a model or cloud API (probes, soak loops, multi-model compares, browser self-checks).

## Read
- `C:\AbandonWare\demo-1\demo-1\src\docs\AGENT_API_SPEND_GUARD.md`
- `configs/agent-api-spend-guard.yaml`
- Related: `docs/API_ROUTING_SPEC.md`

## Priority order (user decision 2026-10-03, firepower first)
1. Codex credits first (balance 62,500 as of 2026-10-03). Strong models and parallel work are fine.
2. External paid cloud APIs second.
3. Free tiers third.
4. Local Ollama (RTX 3090) last, as an exception fallback only.
The old "free/local first, block paid unless `AWX_AGENT_ALLOW_PAID_MODELS=1`" rule is retired for agent work. If the repo's guard config or docs still say otherwise, treat that as stale and route the fix to Devin (rules/guard) or Codex (product routing), not as a reason to downgrade.

## Rules
1. Do not replay a verification that already succeeded in the same session.
2. Each brief sets a live API call cap (about 25 for a full browser self-check).
3. On 401/403/429 do not retry; find the root cause and put an `외부 API:` line at the top of the report. A mock pass is not live verification.
4. Classify other failures before retry; at most one classified retry.
5. Never add arbitrary hard caps on production chat/RAG paths.
6. Always emit `[AWX][api-spend]` attribution (why/provider/model/tokens/errorClass) without logging secrets.
7. Never buy credits or change billing plans; that is a user decision.
8. Agent test/verification model: until 2026-12-30 23:59 KST use API lanes (`python -B scripts/test_model_policy.py resolve --purpose <p>`); a silent fallback to local means no PASS. From 2026-12-31 local lanes are legal again.

## Activation
`AWX_AGENT_HOST` set (smokes already do) or `AWX_AGENT_SPEND_GUARD=1`.

## Update 2026-10-14 → 10-17 (newer user decisions; override amounts above where they conflict)
- Agent model calls: unlimited OAuth/login lanes first (ChatGPT login, Codex credits, Devin SWE-2 Max free until 2026-11-30). Paid Gemini API only for what OAuth can't do (vision, embedding).
- Paid API is a **cap, not a target**. Brief wording: "기본은 무료, 무료로 안 되는 일에만 유료 호출, 하루 <cap>원 이하, 꼭 쓸 필요 없음". Never write "paid 0" by default, and never a bare number that reads like a budget to spend.
- Amounts in KRW (KST day): latest user statement 2026-10-17 = about 1,000원/day for paid services; Gemini governor was set to 2,000원/day; AI Studio project monthly cap ₩20,000 (resets 1st, PT). Use the tighter of day and month (remaining month ÷ remaining days). Confirm the current number in memory before writing it.
- Gemini spend governor (Devin-built tool): count cost locally per call from tokens **including thinking tokens**, keep sub-won decimals; ≥70% → cheaper Flash, ≥90% → mock/free only, 100% → block; log usage in the channel before calls. Don't scrape the AI Studio console (login + hours of delay).
- PC doc `DEMO1-TEST-SPEND-CAP.md` may lag; queue a fix brief rather than trusting it.


- **Update 2026-10-24 11:56 (OAuth-first + unlimited Devin):** Devin (`swe-2-max`) is unlimited — use it freely and aggressively in parallel (~10 file-disjoint sessions standing per user 2026-10-31, cap = dispatch.config.json maxConcurrent 20). For model/API quota, ALWAYS use OAuth (`chatgpt-oauth:*`, `gpt-5.6-luna`, Codex OAuth) first before any paid API.
