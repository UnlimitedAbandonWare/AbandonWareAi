---
id: 303af36941
task_type: python-tooling
tool: devin
tool_detail: demo1-devin-detached-exit (skill) + timeout-bounded probe
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [descendants, dispatch-infra, stop-hygiene, timeout]
source_session: [20261110-1438/devin-19]
---

# devin-dispatch run이 작업을 끝냈는데도 자식 프로세스/세션 잔존이 우려될 때(종료 위생)

- 도구 후보: **devin** (demo1-devin-detached-exit (skill) + timeout-bounded probe)
- 이유: 본 세션은 DONE 출력까지 갔으나 descendants_unconfirmed로 exit 124 → TIMEOUT_DONE_STOP_UNCONFIRMED. 장수 프로세스·프로브는 반드시 timeout 한정 + 보고 전 exec 세션 종료, 디스패처는 '작업 DONE'과 'stop 미확인'을 분리 판정해야 재실행 유발을 막음
- 피할 것: 프로브를 무제한 대기로 두거나 마지막 순간까지 exec 세션 유지
- 근거를 보고한 분석: 20261110-1438/devin-19 (devin/TIMEOUT_DONE_STOP_UNCONFIRMED)
- 증거: dispatch-stop.json reason=descendants_unconfirmed; verdict.txt TIMEOUT_DONE_STOP_UNCONFIRMED; stdout tail 'STATUS: DONE'
