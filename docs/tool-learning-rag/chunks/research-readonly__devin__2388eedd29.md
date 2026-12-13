---
id: 2388eedd29
task_type: research-readonly
tool: devin
tool_detail: script:scripts/devin_report_gate.py
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [noise-filtering, report-gate, self-check]
source_session: [20261110-1438/devin-06]
---

# 자기 산출물의 형식·규칙 준수를 종료 전에 확인할 때

- 도구 후보: **devin** (script:scripts/devin_report_gate.py)
- 이유: 게이트가 전체 레인을 스캔하므로 출력을 자기 레인으로 좁혀야 함 — 1473 problems는 타 레인 기존 노이즈였고 자기 레인은 clean으로 확인됐다
- 피할 것: 전체 문제 카운트를 그대로 판정 근거로 사용 — 기존 노이즈를 자기 결함으로 오인한다
- 근거를 보고한 분석: 20261110-1438/devin-06 (devin/CHANNEL_DONE)
- 증거: stdout.txt: 'The gate scans every lane — 1473 problems are pre-existing noise. My lane is clean per the gate'; conversation.export ~line 1601-1639: devin_report_gate.py --root . 실행
