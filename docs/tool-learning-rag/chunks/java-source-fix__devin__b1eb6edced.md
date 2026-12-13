---
id: b1eb6edced
task_type: java-source-fix
tool: devin
tool_detail: devin
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [approval-gate, headless, report-first, timebox]
source_session: [20261110-1438/devin-13]
---

# 헤드리스 devin-dispatch(accept-edits) 실행 막바지에 필수 산출물보다 선택적 게이트/신규 명령을 먼저 돌리려 할 때

- 도구 후보: **devin** (devin)
- 이유: 신규 명령 패턴은 승인 메뉴(Approve once/bypass/No)를 띄우고 헤드리스는 응답 불가 → 25분 hard kill로 DONE이 TIMEOUT_STOP_UNCONFIRMED로 전락. 필수 산출물(REPORT/채널라인)을 먼저 쓰고 선택적 점검은 마지막에
- 피할 것: 타임박스 말미의 미검증 신규 셸 명령(미허용 python 등) — 응답할 사람이 없음
- 근거를 보고한 분석: 20261110-1438/devin-13 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.clean.txt:21152-21173 (rulecheck 명령 + 승인 메뉴 대기); dispatch-stop.json (reason=descendants_unconfirmed); verdict.txt TIMEOUT_STOP_UNCONFIRMED, exit_code.txt 124
