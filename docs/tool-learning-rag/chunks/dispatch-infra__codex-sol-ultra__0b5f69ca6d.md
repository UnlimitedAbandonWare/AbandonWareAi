---
id: 0b5f69ca6d
task_type: dispatch-infra
tool: codex-sol-ultra
tool_detail: script:codex_dispatch.ps1 -Wait
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [codex-kick, dispatch, one-shot]
source_session: [20261110-1438/devin-09]
---

# 상한 1회로 제한된 PASTE 소비·세션 kick·다른 에이전트 기동이 필요할 때

- 도구 후보: **codex-sol-ultra** (script:codex_dispatch.ps1 -Wait)
- 이유: 블로킹 대기+exit_code.txt 기록+산출물 회수가 한 명령으로 끝남; 수동 codex exec 단축 프로브는 과거 failed_agent를 유발(5초 pong 사례)
- 피할 것: 수동 codex exec로 짧은 프로브를 쏘는 방식 — 세션이 조기 종료되어 후속 job이 함께 죽는다
- 근거를 보고한 분석: 20261110-1438/devin-09 (devin/PARTIAL)
- 증거: var/grokbot-codex-runs/20261104-213826-codexkick-h21/summary.json (exit 0, 121s, ephemeral=false); stdout.txt A1 PASS 항목
