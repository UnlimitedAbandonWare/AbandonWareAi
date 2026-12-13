---
id: 67e551fc48
task_type: verification-judge
tool: gradle-focused
tool_detail: gradle-focused (온라인 gradlew, -P 인자 따옴표)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [gradle, isolated-cache, offline]
source_session: [20261110-1438/devin-11]
---

# devin-dispatch가 격리된 per-run GRADLE_USER_HOME을 주는 환경에서 Gradle 컴파일

- 도구 후보: **gradle-focused** (gradle-focused (온라인 gradlew, -P 인자 따옴표))
- 이유: 격리 홈은 캐시가 비어 --offline 플러그인 해석이 불가하고 온라인 재시도로 exit 0을 받았다
- 피할 것: --offline (빈 격리 캐시에서는 반드시 실패)
- 근거를 보고한 분석: 20261110-1438/devin-11 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt: isolated gradle-user-home, retrying online; meta.json: gradleUserHome=run dir
