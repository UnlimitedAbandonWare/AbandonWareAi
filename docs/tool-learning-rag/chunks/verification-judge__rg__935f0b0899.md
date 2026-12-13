---
id: 935f0b0899
task_type: verification-judge
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [browser, scope-preflight, side-effects]
source_session: [20261110-1438/sol-04]
---

# 기존 브라우저 러너를 제한된 쓰기 경로·정확한 프롬프트·전송 예산 안에서 실행해야 할 때는 시작 전에 인자와 부수 쓰기 지점을 확인한다.

- 도구 후보: **rg** (rg)
- 이유: 원본의 인자 표에는 프롬프트·출력 경로 재정의가 없고 출력 디렉터리가 고정되어 있어, 검색과 읽기만으로 실행 전 범위 충돌을 찾았다.
- 피할 것: 러너 파일이 존재한다는 이유만으로 바로 실행하지 않는다. 스크린샷 경로뿐 아니라 사용량 기록도 허용 범위를 벗어날 수 있다.
- 근거를 보고한 분석: 20261110-1438/sol-04 (codex/FAIL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T15-07-28-01a1beeb-353a-7ac1-ad2f-00e4951a45c9.jsonl:40; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T15-07-28-01a1beeb-353a-7ac1-ad2f-00e4951a45c9.jsonl:44; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T15-07-28-01a1beeb-353a-7ac1-ad2f-00e4951a45c9.jsonl:49
