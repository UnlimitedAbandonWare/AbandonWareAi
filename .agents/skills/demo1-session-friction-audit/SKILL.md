---
name: demo1-session-friction-audit
description: "Use when asked to quantify Codex session friction, efficiency, or doc-read stats — run the one-shot bounded telemetry scripts (codex_efficiency_audit, codex_session_friction, codex_session_read_stats) instead of ad-hoc repeated loops · 세션 마찰 감사"
---

# Codex 세션 마찰·효율 1회 감사

세션 friction·efficiency·read 지표 요청은 즉석 반복 호출(3일 friction 40회 사례) 대신 아래 bounded 스크립트를 요청당 1회 실행하고 집계 결과만 보고한다.

## 표준 1회 절차

1. 프로젝트 전용 세션 폴더의 범위와 스캔 허용 여부를 먼저 확인한다. 구분할 수 없으면 합성 입력으로만 검사한다. 추천, 지시서 작성, 로그인 장애, 게임 스킬 요청으로 세션을 읽지 않는다.
2. `python -B scripts/codex_efficiency_audit.py --sessions-dir "<project-session-dir>" --isolate-repo-root --days 3 --max-files 24 --tail-kib 1024 --json --out "<task>/efficiency.json"`으로 한 번 수집한다. 프로젝트 모드는 헤더로 소속을 확인한 뒤 본문 표본을 공유한다. 각 집계의 날짜 조건에 따라 표본이 줄 수 있다. 헤더 탐색과 본문 관찰을 구분하고 선택·관찰·잘림·오류 수를 보고한다. 이름 언급만으로 선택·본문 로드·실행·수락을 추정하지 않는다.
3. 같은 입력과 범위에서는 저장된 결과를 재사용한다. 추천 시 신선한 v3 캐시를 한 번만 읽는다. 출처, 일수, 기준일, 후보 집합 또는 전체 집계, 집계 규칙 버전을 확인한다. 7일 결과를 1일 조회에 사용해 1건이 섞였던 사례는 재검사에서 7일·1일·1일 갱신 순으로 1·0·0건이었다. 만료·범위 불일치·읽기 오류에는 정적 순서를 유지한다. 명시한 집계에서만 다시 수집한다.

`--days`는 사용자가 지정한 기간을 우선한다. 에이전트·스킬 로그 분석과 브라우저 검증을 함께 요청하면 이 경로를 주 경로로 삼고 [오류·취소 검사](../demo1-browser-quality/SKILL.md)를 연결한다. 금지된 동작은 추천에서도 뺀다. 카탈로그는 정적 적합도가 같은 후보에만 보조 근거를 쓴다. 정적 4점이 1점에 밀린 반례와 기존 정답을 함께 재검사한다. `python -B scripts/tests/test_vibe_router_golden.py`의 100건 이상·95% 이상·대상 스킬 존재 조건과 기존 정답을 유지하지 못하면 해당 변경을 철회한다.

## 보고 규칙 (session-evidence-analysis와 동일)

- `AWX_SESSION_ANALYSIS_DISABLE=1`이거나 사용자가 metrics 스킵을 원하면 스캔하지 않고 그 사유만 기록한다.
- 집계 수치만 보고한다: counts·비율·구조화된 failure class. 원문 프롬프트/응답·세션 ID·raw rollout 경로는 로컬에 둔다.
- 분모·창·커버리지(eligible/selected/read, tail cut, invalid record)를 함께 쓴다. coverage가 빠지면 미검증이다.
- 401/403/429나 스크립트 부재는 재시도 0, `NOT_RUN`+사유로 남긴다.

지표 뜻·플래그·출력 스키마·장애 분류는 [references/metrics-guide.md](references/metrics-guide.md)를 따른다.
