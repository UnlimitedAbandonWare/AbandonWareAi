---
id: 43e831b85e
task_type: debug-rootcause
tool: python-script
tool_detail: python-urllib
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [http, runtime-proof, served-bytes, static-assets]
source_session: [20261110-1438/sol-03]
---

# 정적 자산 수정이 실제 서비스에 반영됐는지 판단할 때는 해당 URL에서 받은 바이트를 직접 검사한다.

- 도구 후보: **python-script** (python-urllib)
- 이유: 18180의 G2 모듈을 내려받아 sourceSha256=servedSha256을 확인한 뒤 받은 파일로 회귀 12건을 통과시켰다.
- 피할 것: 소스 테스트나 HTTP 200만으로 서비스 반영과 동작 성공을 동시에 추정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:342
