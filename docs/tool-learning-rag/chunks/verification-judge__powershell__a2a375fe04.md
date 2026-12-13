---
id: a2a375fe04
task_type: verification-judge
tool: powershell
tool_detail: exec(powershell)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [handoff, minimal-probe, prior-evidence, reaffirm]
source_session: [20261110-1438/devin-04]
---

# 직전 run이 검증해 둔 canonical 경로·사실을 재확인하는 reaffirm 작업일 때

- 도구 후보: **powershell** (exec(powershell))
- 이유: data/agent-handoff/*/EVIDENCE.md를 먼저 조회해 canonical -cp를 가져오고 프로브는 최소만 — 재귀 재스캔은 보조로만 써서 5.5분 완주
- 피할 것: 전체 트리 재스캔만으로 canonical 경로를 재도출(시간·토큰 낭비)
- 근거를 보고한 분석: 20261110-1438/devin-04 (devin/DONE)
- 증거: conversation.export:1165 (handoff 디렉터리 검색); conversation.export:1281 (prior EVIDENCE 내용 재사용)
