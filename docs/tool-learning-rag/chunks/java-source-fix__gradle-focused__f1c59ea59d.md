---
id: f1c59ea59d
task_type: java-source-fix
tool: gradle-focused
tool_detail: gradlew --% (stop-parsing) 또는 스크립트 래퍼
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [arg-parsing, dispatch, gradle, powershell]
source_session: [20261110-1438/devin-20]
---

# PowerShell 5.1에서 Gradle -P/-D 프로퍼티 인자를 넘길 때

- 도구 후보: **gradle-focused** (gradlew --% (stop-parsing) 또는 스크립트 래퍼)
- 이유: 생 인자가 =에서 쪼개져 .splitBuildOutputs=true가 task명으로 오인돼 44s+래퍼 다운로드 낭비; --% 재시도는 즉시 정상 동작
- 피할 것: bare .\gradlew.bat -P... 직접 호출
- 근거를 보고한 분석: 20261110-1438/devin-20 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: data/agent-handoff/devin-g2-lane3-hud-formatter-20261109/compile.log; stdout.txt BUILD FAILED 44s -> --% 후 BUILD SUCCESSFUL 2m57s
