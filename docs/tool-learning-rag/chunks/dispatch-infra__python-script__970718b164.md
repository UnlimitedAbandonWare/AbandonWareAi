---
id: 970718b164
task_type: dispatch-infra
tool: python-script
tool_detail: python -B 인라인 스크립트
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [powershell, python-fallback, quoting]
source_session: [20261110-1438/devin-09]
---

# PowerShell 5.1 인라인 쿼리/파이프에서 quoting 충돌이 날 때

- 도구 후보: **python-script** (python -B 인라인 스크립트)
- 이유: quoting 디버깅에 시간을 쓰지 않고 즉시 우회; 세션에서 실제로 sqlite 필터를 python으로 바꿔 진행
- 피할 것: PS quoting과 장기 사투
- 근거를 보고한 분석: 20261110-1438/devin-09 (devin/PARTIAL)
- 증거: stdout.txt: 'Quoting issue — let me filter in Python instead'
