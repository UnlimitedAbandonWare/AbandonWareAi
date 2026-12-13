---
id: baea22f67c
task_type: verification-judge
tool: devin
tool_detail: devin + script:기존 probe.ps1 -replace 복사 재사용
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [api-smoke, delta-report, dispatch, probe-reuse]
source_session: [20261110-1438/devin-05]
---

# 무인·시간박스·엄격스코프 dispatch로 라이브 서버의 반복 헬스 스모크를 돌릴 때

- 도구 후보: **devin** (devin + script:기존 probe.ps1 -replace 복사 재사용)
- 이유: probe map이 run 간 동일해야 DELTA 비교가 유효하고, 스크립트 재작성 없이 바로 실행돼 3.5분 내 완료됐다
- 피할 것: 매번 새 프로브 스크립트 작성(맵 drift로 DELTA 무의미), codex-sol-ultra(소스 추론이 필요 없는 순수 실행 작업)
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: conversation.export:1133; conversation.export:1171; stdout.txt:1
