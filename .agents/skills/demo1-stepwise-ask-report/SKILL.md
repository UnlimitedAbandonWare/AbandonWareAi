---
name: demo1-stepwise-ask-report
description: "Use when a demo-1 step grows in scope or stays ambiguous after web search · 단계별 질문"
# Use when a demo-1 step grows in scope or stays ambiguous after web search.
---

# Demo1 Stepwise Ask Report

## When
- Scope about to grow past the current small step
- Ambiguity after web search
- Needs plugin/login/secret/DNS/cert/device action
- Irreversible or hard-to-roll-back change

## Do
1. Web-search (Exa when available) for facts.
2. Report in short bullets: known / unknown / options / risks / **plugins that may be required**.
3. Ask go/no-go or which option.
   SUPERSEDED(2026-10-11, `docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md`): 되돌릴 수 있는 범위 확장·모호함은 AUTO 기본값(`AUTO_DECIDED` 한 줄 기록 후 계속) — go/no-go 질문은 ASK_ONCE 세트(비가역·결제·외부 발송·공개 인증·플러그인/비밀 요구)에만 남긴다.
4. On approval, execute **only that step**, then report again.

## Do not
- Silent autograder sweeps
- Proceed on irreversible branches without an answer
- Say "mode"