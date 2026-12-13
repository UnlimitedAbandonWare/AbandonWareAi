---
id: 4d79b0de6b
task_type: verification-judge
tool: powershell
tool_detail: 복사 직후 Test-Path 레이아웃 스모크
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [copy-item, powershell-pitfall, staging]
source_session: [20261110-1438/devin-07]
---

# PowerShell Copy-Item -Recurse로 작업용 미러를 만들 때

- 도구 후보: **powershell** (복사 직후 Test-Path 레이아웃 스모크)
- 이유: Copy-Item이 scripts\scripts처럼 중첩시키는 함정이 실제로 발생해 baseline이 깨졌고, Test-Path 확인 후 Move-Item 한 번으로 복구했다
- 피할 것: Copy-Item -Recurse 후 검증 없이 바로 테스트 실행
- 근거를 보고한 분석: 20261110-1438/devin-07 (devin/CHANNEL_DONE)
- 증거: conversation.export:1275 scripts\scripts 중첩 발견; conversation.export:1312 Move-Item으로 복구
