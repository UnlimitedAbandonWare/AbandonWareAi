---
id: 1abf5f6041
task_type: java-source-fix
tool: gradle-focused
tool_detail: gradle-focused
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [dispatch-args, gradle, powershell, quoting]
source_session: [20261110-1438/devin-13]
---

# PowerShell에서 gradlew.bat에 -Pname=value 형태의 프로젝트 프로퍼티를 넘길 때

- 도구 후보: **gradle-focused** (gradle-focused)
- 이유: 미따옴표 인자는 PS가 마침표에서 분해해 gradle이 '.splitBuildOutputs=true'를 task로 오인해 BUILD FAILED; 따옴표 처리 후 같은 명령이 BUILD SUCCESSFUL이 됨이 로그로 확인됨
- 피할 것: 따옴표 없는 -P 인자 — 첫 실행부터 실패 + 격리 캐시 재다운로드 비용
- 근거를 보고한 분석: 20261110-1438/devin-13 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.clean.txt:11727 (Task '.splitBuildOutputs=true' not found); stdout.clean.txt:12453 (quoted args retry); stdout.clean.txt:20618 (BUILD SUCCESSFUL in 3m 31s)
