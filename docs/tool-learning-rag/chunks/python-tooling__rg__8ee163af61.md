---
id: 8ee163af61
task_type: python-tooling
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [access-denied, classpath, static-analysis, workaround]
source_session: [20261110-1438/devin-15]
---

# 실행 중 서버가 어느 build 레이어/classpath를 쓰는지 판정하는데 프로세스 조회가 권한으로 막힐 때

- 도구 후보: **rg** (rg)
- 이유: Get-CimInstance access denied 후 dev_reload_watch.ps1:163-166(STATIC-tier 무재시작)과 런처 인자를 읽어 classpath를 귀속 — 정적 근거가 실행 근거를 대체
- 피할 것: Get-CimInstance/프로세스 attach 재시도, pid kill (금지)
- 근거를 보고한 분석: 20261110-1438/devin-15 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:1704 (Get-CimInstance call); conversation.export:1747 (access denied->launcher args)
