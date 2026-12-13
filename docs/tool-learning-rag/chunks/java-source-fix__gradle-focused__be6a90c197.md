---
id: be6a90c197
task_type: java-source-fix
tool: gradle-focused
tool_detail: gradle-focused 호출을 한 커맨드로 묶기 (compileJava compileTestJava test --tests ...)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [cold-cache, dispatch, gradle, timebox]
source_session: [20261110-1438/devin-20]
---

# per-run 격리 gradle-user-home/project-cache가 지정된 디스패치 환경

- 도구 후보: **gradle-focused** (gradle-focused 호출을 한 커맨드로 묶기 (compileJava compileTestJava test --tests ...))
- 이유: 런마다 Gradle 8.7 래퍼 ~150MB+데몬 콜드스타트라 호출 횟수가 곧 타임박스 소모
- 피할 것: 여러 번의 개별 Gradle 호출
- 근거를 보고한 분석: 20261110-1438/devin-20 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: compile.log wrapper download 로그; BUILD SUCCESSFUL in 2m57s
