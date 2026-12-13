---
id: 4038343b7b
task_type: python-tooling
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [mutable-spec, pre-impl-check, source-of-truth]
source_session: [20261110-1438/devin-19]
---

# 브리프에 적힌 경로/포트/명세가 라이브 소스와 다를 수 있을 때(구현 전 확인 단계)

- 도구 후보: **rg** (rg)
- 이유: 브리프의 /chat/stream을 실 소스에서 검색해 /api/chat/stream(chat.js:7668, POST+JSON+Accept:text/event-stream)으로 교정 — mutable-spec-policy의 '스펙은 변수, SSOT 재확인'을 정확히 수행
- 피할 것: 브리프 명세를 그대로 구현 — 존재하지 않는 경로에 프로브를 붙는 결과
- 근거를 보고한 분석: 20261110-1438/devin-19 (devin/TIMEOUT_DONE_STOP_UNCONFIRMED)
- 증거: REPORT.md '브리프의 /chat/stream은 실 라이브 경로가 /api/chat/stream(chat.js:7668)'; FOR_GROK.md L5
