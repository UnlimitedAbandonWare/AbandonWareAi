---
id: a61c629ac2
task_type: research-readonly
tool: python-script
tool_detail: script:출력을 파일로 저장 후 head/tail 슬라이스
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [conhost, output-truncation, tui-loop]
source_session: [20261110-1438/devin-16]
---

# conhost TUI에서 도구 출력이 깨져 같은 명령을 다시 치고 싶을 때

- 도구 후보: **python-script** (script:출력을 파일로 저장 후 head/tail 슬라이스)
- 이유: 재실행해도 출력은 또 잘림. 파일 저장 + 부분 읽기가 유일한 탈출. 이 세션은 그걸 못해 루프
- 피할 것: 동일 명령 3회 이상 재실행
- 근거를 보고한 분석: 20261110-1438/devin-16 (devin/FAILED)
- 증거: stdout L386,405,438,462,545,625,649,672,694,716,734 동일 블록
