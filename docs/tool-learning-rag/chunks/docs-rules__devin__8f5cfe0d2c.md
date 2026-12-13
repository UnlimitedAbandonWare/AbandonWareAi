---
id: 8f5cfe0d2c
task_type: docs-rules
tool: devin
tool_detail: devin
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [compaction, docs-rules, marker-contract, staged-patch]
source_session: [20261110-1438/devin-08]
---

# 규칙/지시문 텍스트를 계약 마커 보존하며 압축·정리하는 STAGED 패치 작업

- 도구 후보: **devin** (devin)
- 이유: 읽기->계약 테스트 확인->자작 측정/검증 스크립트->temp copy 반복 검증까지 25스텝/18분에 완결, 빌드 불필요
- 피할 것: 인라인 sed식 편집 — 검증 재현이 안 되고 마커 손상을 못 잡음
- 근거를 보고한 분석: 20261110-1438/devin-08 (devin/PARTIAL)
- 증거: run/stdout.txt:13-15 (490-line diff, 118/118+15/15 markers); conversation.export edit tool_call on measure.py
