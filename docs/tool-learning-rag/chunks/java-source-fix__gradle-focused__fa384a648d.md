---
id: fa384a648d
task_type: java-source-fix
tool: gradle-focused
tool_detail: gradle-focused
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [first-run-cost, gradle-wrapper, isolated-cache]
source_session: [20261110-1438/devin-13]
---

# per-run 격리 gradle-user-home/project-cache로 첫 Gradle 실행을 할 때

- 도구 후보: **gradle-focused** (gradle-focused)
- 이유: 격리 홈이라 wrapper가 gradle-8.7 배포판을 새로 다운로드(로그 Downloading 확인) — 첫 빌드 비용 ~30s+를 예상하고 인자 실수로 이중 비용을 내지 않아야 함
- 피할 것: 인자 오타로 인한 재실행 — 다운로드+구성 비용을 두 번 지불
- 근거를 보고한 분석: 20261110-1438/devin-13 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.clean.txt:11701 ([wrapper] Downloading gradle-8.7-bin.zip); meta.json (gradleUserHome/projectCache per-run 경로)
