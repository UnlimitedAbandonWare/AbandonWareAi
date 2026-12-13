---
id: 0ed7331da2
task_type: verification-judge
tool: +-not_run
tool_detail: 범위 축소(top-N)+점진 산출, 나머지는 NOT_RUN 명시
confidence: 0.7
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [brief-design, scope-cut, timebox]
source_session: [20261110-1438/devin-12]
---

# 예상 스윕 시간이 타임박스의 절반을 넘는 측정 브리프를 받았을 때

- 도구 후보: **+-not_run** (범위 축소(top-N)+점진 산출, 나머지는 NOT_RUN 명시)
- 이유: 15개 x ~60s+ = ~15분이 25분 박스의 60%; 전체를 다 돌리려다 보고를 못 쓰는 실패 모드를 반복하지 않으려면 시작 시 top-N으로 잘라야 한다
- 피할 것: 브리프 리스트를 무조건 끝까지 돌리고 보고는 나중에 쓰는 순서
- 근거를 보고한 분석: 20261110-1438/devin-12 (devin/TIMEOUT)
- 증거: stdout.txt: 'Sweep running (~15 min at W21 rates)'; verdict.txt=TIMEOUT
