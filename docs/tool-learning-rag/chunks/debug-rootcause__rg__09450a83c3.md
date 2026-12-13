---
id: 09450a83c3
task_type: debug-rootcause
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [error-literal, powershell, rg, root-cause]
source_session: [20261110-1438/devin-10]
---

# 로그의 에러 reason/stage 라벨로 스크립트 실패의 근본원인을 추적할 때

- 도구 후보: **rg** (rg)
- 이유: throw 리터럴('no-gpu-watchers-unproven')을 rg하면 throw 지점과 모든 호출 지점이 한 번에 나오고, 잔류 stage 라벨에 속지 않고 함수 본문으로 바로 들어갈 수 있다
- 피할 것: 로그 파일 위-아래 통독이나 stage 라벨 문자열을 그대로 원인으로 채택
- 근거를 보고한 분석: 20261110-1438/devin-10 (devin/PARTIAL)
- 증거: runs/20261102-212651_PASTE_DEVIN_launcher-asr-gate-2115_20261102_172ec3d4/stdout.txt:10; scripts/chat_ui_vibe_lifecycle.ps1:74-128
