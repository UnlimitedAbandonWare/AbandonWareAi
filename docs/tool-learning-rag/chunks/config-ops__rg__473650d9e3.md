---
id: 473650d9e3
task_type: config-ops
tool: rg
tool_detail: rg
confidence: 0.76
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [cost, provider, rate-limit]
source_session: [20261110-2246/sol-02]
---

# 채팅 요청에 rate_limited 또는 provider_error가 나타나면 추가 호출 전에 기존 진단 로그로 실제 경로를 확인한다.

- 도구 후보: **rg** (rg)
- 이유: 당시 보고서는 ndjson에서 groq 시도를 확인했으며 추가 재시도에도 503이 지속됐다고 기록한다. provider 순서 전체는 이 분석에서 독립 검증하지 않았다.
- 피할 것: 쿨다운 중 동일 호출을 반복하거나 실패한 마지막 provider만으로 최초 라우팅을 단정하지 않는다.
- 근거를 보고한 분석: 20261110-2246/sol-02 (devin/PARTIAL)
- 증거: %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/stdout.txt:5; %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/stdout.txt:10
