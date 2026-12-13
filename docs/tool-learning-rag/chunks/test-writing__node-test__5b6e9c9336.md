---
id: 5b6e9c9336
task_type: test-writing
tool: node-test
tool_detail: node:test + 기존 fixture 재사용(실제 모듈 마운트 + fake DOM/client/navigator)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [display, fake-dom, node-test, timing]
source_session: [20261110-1438/devin-18]
---

# demo-1 display JS(display-focus-controls/display-snapshot 등)의 비동기·취소 타이밍 테스트 작성

- 도구 후보: **node-test** (node:test + 기존 fixture 재사용(실제 모듈 마운트 + fake DOM/client/navigator))
- 이유: 실제 DisplaySnapshot과 controls를 마운트하고 getUserMedia를 deferred로 제어해 진짜 cleanup/identity-guard 경로를 검증; 브라우저·Gradle 없이 node 1회 실행으로 끝남
- 피할 것: Gradle이나 전체 test suite — scoped node 실행이면 수 초
- 근거를 보고한 분석: 20261110-1438/devin-18 (devin/HOLD)
- 증거: src/test/js/display-capture-cancel-late.test.cjs:1-10; stdout.txt:10-12
