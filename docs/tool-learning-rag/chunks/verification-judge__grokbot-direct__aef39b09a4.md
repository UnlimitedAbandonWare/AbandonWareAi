---
id: aef39b09a4
task_type: verification-judge
tool: grokbot-direct
tool_detail: grokbot-direct로 restart+resmoke 승격 브리프 발행(같은 스모크 재실행 아님)
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [diminishing-returns, escalation, restart-needed]
source_session: [20261110-1438/devin-05]
---

# 읽기 전용 스모크가 N회 연속 class-for-class replay만 보고할 때

- 도구 후보: **grokbot-direct** (grokbot-direct로 restart+resmoke 승격 브리프 발행(같은 스모크 재실행 아님))
- 이유: 07:47→10:43→13:46 세 창이 동일 클래스라 정보 증분이 0이었다; read-only로는 원인 제거가 불가능해 다음 단계는 승격된 재시작 브리프뿐이다
- 피할 것: 같은 read-only 스모크 무한 반복(런 비용 대비 신규 정보 0)
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: stdout.txt:10; devinrun_134752_apismoke-1346 digest:3
