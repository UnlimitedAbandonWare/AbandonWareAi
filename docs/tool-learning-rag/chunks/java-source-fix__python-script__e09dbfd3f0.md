---
id: e09dbfd3f0
task_type: java-source-fix
tool: python-script
tool_detail: script:ansi-strip
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [ansi-strip, log-analysis, postmortem, tui-recording]
source_session: [20261110-1438/devin-13]
---

# devin dispatch의 stdout.txt(TUI 녹화, ~1MB, ANSI/스피너 범벅)에서 사실을 확인할 때

- 도구 후보: **python-script** (script:ansi-strip)
- 이유: raw tail/head는 브라이유 스피너와 ANSI 잔해만 보여 판독 불가; \x1b\[[0-9;?]*[ -/]*[@-~] 정규식으로 스트립한 파일에 Select-String을 해야 Edited/BUILD/Exited 마커가 드러남
- 피할 것: 정제 없는 raw 로그 직독 — 시간만 쓰고 결론 못 냄
- 근거를 보고한 분석: 20261110-1438/devin-13 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt raw tail = 스피너/승인메뉴 ANSI 잔해; stdout.clean.txt 생성 후 Select-String으로 80개 마커 확보
