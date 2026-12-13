---
id: 23bb2538d0
task_type: test-writing
tool: devin
tool_detail: devin(swe-2-max) 무인 dispatch
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [dispatch, js-test, race-condition, red-first]
source_session: [20261110-1438/devin-18]
---

# 취소/레이스 같은 타이밍 버그를 실패 테스트 1개로 증명 또는 반증하는 RED-first 작업

- 도구 후보: **devin** (devin(swe-2-max) 무인 dispatch)
- 이유: pre-check, 소스 fence 확인, 테스트 작성, 실행, 판정, 채널 보고를 5.7분 한 세션에서 끝냈고 허용 범위(테스트 파일만)를 정확히 지킴
- 피할 것: 승인을 묻는 대화형 세션 — 무인 one-shot이 이 유형에 더 적합
- 근거를 보고한 분석: 20261110-1438/devin-18 (devin/HOLD)
- 증거: runs/20261018-154650_PASTE_DEVIN_capture-cancel-late-response_20261017/stdout.txt:7-20; meta.json (mode=dangerous, 15:46:50 start); digest: start/end 5.7 min
