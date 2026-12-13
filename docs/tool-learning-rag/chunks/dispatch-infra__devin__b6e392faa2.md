---
id: b6e392faa2
task_type: dispatch-infra
tool: devin
tool_detail: rg + 파일 복사 + -DryRun 벤치 (devin read-only 정찰)
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [benchmark, dispatch-infra, dry-run, staged-patch]
source_session: [20261110-1438/devin-17]
---

# devin_dispatch.ps1 같은 실행 중인 디스패처/오케스트레이터 스크립트의 성능 최적화를 '패치 제안' 형태로 할 때

- 도구 후보: **devin** (rg + 파일 복사 + -DryRun 벤치 (devin read-only 정찰))
- 이유: 복사본 패치 + -DryRun 비교는 부작용 없이 재현 가능; state.json을 작업 디렉터리에 복사해야 ranAll이 비지 않아 후보-스킵 로직이 의미 있게 측정된다는 점을 세션이 확인
- 피할 것: 실 tick 실행, 원본 스크립트 직접 수정(lease/scope 밖)
- 근거를 보고한 분석: 20261110-1438/devin-17 (devin/FAILED)
- 증거: runs\20261101-122628_...\command.log; PROMPT.txt:48-51 (W1-W4: 복사본 작업, -DryRun 비교, 단일 테스트)
