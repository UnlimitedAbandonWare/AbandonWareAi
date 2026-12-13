---
id: 421f9b9226
task_type: python-tooling
tool: python-script
tool_detail: python-unittest
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [naming-collision, red-first, unittest]
source_session: [20261110-1438/devin-15]
---

# unittest 기반 테스트에 헬퍼 메서드를 추가할 때

- 도구 후보: **python-script** (python-unittest)
- 이유: 헬퍼명 run이 TestCase.run과 충돌해 6 errors로 즉시 드러남 — 구현 전 RED 실행이 충돌을 조기 발견시킴
- 피할 것: 테스트 없이 구현 먼저 — 충돌이 GREEN 단계까지 숨음
- 근거를 보고한 분석: 20261110-1438/devin-15 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:1348-1350 (run collides -> rename)
