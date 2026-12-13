---
id: c0d3ad35d8
task_type: python-tooling
tool: python-script
tool_detail: script:served_asset_check.py
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [diagnostic-script, get-only, layer-check, served-vs-source]
source_session: [20261110-1438/devin-15]
---

# '서빙 파일이 소스와 같은가, 어느 build 산출물에서 왔나' 같은 배포 레이어 진단

- 도구 후보: **python-script** (script:served_asset_check.py)
- 이유: --layers 한 번으로 21 GET(cap 40) 내에서 served vs source vs build/* 레이어 판정을 자동화 — 재사용 가능하고 서버 restart 불필요
- 피할 것: 브라우저/수동 GET 비교, 18180 restart(금지)
- 근거를 보고한 분석: 20261110-1438/devin-15 (devin/EXITED_UNVERIFIED)
- 증거: stdout.txt:9 (A4: 21 assets, 6 stale, 0 unknown layer); PROMPT.txt:46-47 (WP3 설계)
