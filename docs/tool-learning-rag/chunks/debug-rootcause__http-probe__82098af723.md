---
id: 82098af723
task_type: debug-rootcause
tool: http-probe
tool_detail: http-probe
confidence: 0.75
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [live-probe, model-routing, quota, spend-guard]
source_session: [20261110-1438/devin-10]
---

# 브리프가 허용한 라이브 모델 호출이 1회뿐일 때

- 도구 후보: **http-probe** (http-probe)
- 이유: 정보량이 가장 큰 엔드포인트(POST /api/chat/sync의 X-Model-Used)에 쓰면 모델 라우팅 이상(groq가 기본 라우트를 서빙)까지 잡아낸다
- 피할 것: 쿼터를 단순 GET/헬스 반복에 소비
- 근거를 보고한 분석: 20261110-1438/devin-10 (devin/PARTIAL)
- 증거: runs/20261102-212651_PASTE_DEVIN_launcher-asr-gate-2115_20261102_172ec3d4/stdout.txt:16
