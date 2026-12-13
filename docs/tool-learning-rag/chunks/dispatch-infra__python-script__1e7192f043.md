---
id: 1e7192f043
task_type: dispatch-infra
tool: python-script
tool_detail: script:demo1-brief-scope-pinning (파일명 직접 열거)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [brief-writing, dispatch-infra, scope-admission]
source_session: [20261110-1438/devin-17]
---

# 디스패치 브리프의 '수정 허용' 범위를 지정해 scope admission이 파일을 바인딩하게 할 때

- 도구 후보: **python-script** (script:demo1-brief-scope-pinning (파일명 직접 열거))
- 이유: 이 run의 admission.json은 허용 파일 2개(bench.md, test_bench.ps1)만 바인딩 — 디렉터리 경로만 쓰면 ledger/패치 파일이 바인딩에서 새는 문서화된 약점
- 피할 것: 수정 허용에 폴더 경로만 적는 브리프
- 근거를 보고한 분석: 20261110-1438/devin-17 (devin/FAILED)
- 증거: runs\20261101-122628_...\admission.json:14-16; PROMPT.txt:41 (수정 허용이 디렉터리 경로)
