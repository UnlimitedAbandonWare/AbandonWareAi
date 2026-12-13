---
id: 36898a4b54
task_type: java-source-fix
tool: powershell
tool_detail: script/powershell ANSI-strip + 패턴 검색
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [evidence, log-analysis, tty]
source_session: [20261110-1438/devin-20]
---

# devin-dispatch TTY 캡처 로그(스피너 ANSI)에서 증거를 뽑을 때

- 도구 후보: **powershell** (script/powershell ANSI-strip + 패턴 검색)
- 이유: 1MB stdout 대부분이 스피너 재렌더라 통째 읽기/head-tail로는 명령·결과 신호 추출 불가
- 피할 것: 큰 TTY 로그 통째 읽기
- 근거를 보고한 분석: 20261110-1438/devin-20 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt ANSI 스트립 후 BUILD/FAILED/테스트 XML 라인 확인
