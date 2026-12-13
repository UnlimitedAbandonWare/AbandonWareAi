---
id: ffa254be6c
task_type: dispatch-infra
tool: devin
tool_detail: devin
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [acceptance-fit, duration-fit, prescription-check]
source_session: [20261110-1438/devin-09]
---

# 성공 조건이 세션 지속시간(예: >=10분 유지)에 달린 트리거 작업을 고를 때

- 도구 후보: **devin** (devin)
- 이유: 투입할 PASTE/작업 자체가 요구 지속시간 이상으로 돌아가는지 사전 확인이 필요; 2분짜리 스킬설치는 >=10분 처방을 구조적으로 만족 불가 — PARTAL 확정
- 피할 것: 짧은 유틸 PASTE를 duration 처방에 충당용으로 투입
- 근거를 보고한 분석: 20261110-1438/devin-09 (devin/PARTIAL)
- 증거: stdout.txt 미달 사유: 처방 >=10분 vs 실제 ~2분, consolidation agent 재사망
