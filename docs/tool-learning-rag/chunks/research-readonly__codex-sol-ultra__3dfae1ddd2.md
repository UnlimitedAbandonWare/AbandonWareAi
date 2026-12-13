---
id: 3dfae1ddd2
task_type: research-readonly
tool: codex-sol-ultra
tool_detail: codex-sol-ultra
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [architecture, contract-boundary, reuse, source-audit]
source_session: [20261110-1438/sol-05]
---

# 제품 전달 경로와 호스트 작업 큐처럼 이름은 비슷하지만 책임이 다른 계층의 재사용 여부를 판단할 때 사용한다.

- 도구 후보: **codex-sol-ultra** (codex-sol-ultra)
- 이유: 이 모델의 읽기 전용 판정은 Meta relay와 호스트 큐를 구분하고, seal을 편집 직전 preimage 검증으로 오인하지 않았으며 미입증 계약을 EVIDENCE_NEEDED로 남겼다.
- 피할 것: 이름이 비슷하다는 이유로 새 공통 서비스나 구현 작업부터 시작하지 않는다. 다른 모델 대비 성능 우위는 NOT_RUN이다.
- 근거를 보고한 분석: 20261110-1438/sol-05 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:10; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:62; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:75
