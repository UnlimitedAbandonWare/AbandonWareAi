---
id: bf70552a9c
task_type: debug-rootcause
tool: powershell
tool_detail: powershell-ast-parse-check
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [parse-check, powershell, skip-gradle, timebox]
source_session: [20261110-1438/devin-10]
---

# Java를 건드리지 않는 .ps1 런처/운영 스크립트 수정을 검증할 때

- 도구 후보: **powershell** (powershell-ast-parse-check)
- 이유: PowerShell Parser.ParseFile 0 에러가 문법 검증으로 충분하고 Gradle 빌드는 변경 표면과 무관해 시간만 쓴다
- 피할 것: 습관적 ./gradlew build — 이 세션은 25분 타임박스에서 9분 만에 끝낼 수 있었던 이유가 Gradle 생략
- 근거를 보고한 분석: 20261110-1438/devin-10 (devin/PARTIAL)
- 증거: runs/20261102-212651_PASTE_DEVIN_launcher-asr-gate-2115_20261102_172ec3d4/stdout.txt:12
