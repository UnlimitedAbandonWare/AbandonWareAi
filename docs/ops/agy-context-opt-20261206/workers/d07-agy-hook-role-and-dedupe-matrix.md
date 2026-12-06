# d07 — agy hook 역할·예산·중복억제 24케이스 매트릭스

## 결론 (3줄 이내)

1. `scripts/agy_fleet_hook.py`와 `scripts/awx_auto_trigger_engine.py`를 읽고 만든 **24케이스 한/영 지시서 평가는 24/24 PASS**다: `var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix/summary.json:24-29`.
2. RC-1/RC-3에서 지적된 네 축 — 한국어 ultra 지휘서 인식, 반복 `yield to Codex`, `subagent_router.py --status`, 장시간 컨텍스트 skill 오라우팅 — 이 현재 소스 기준으로는 재현되지 않았다.
3. 단, 이번 결과는 네트워크·Gradle·라이브 Antigravity 없이 synthetic hook event와 로컬 함수 호출로 확인한 분석 매트릭스다. 라이브 장시간 코호트 판정은 기존 캠페인 증거를 따른다.

## 범위와 재사용한 기준선

- 캠페인 지시대로 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md`를 먼저 읽고 640개 brain 디렉터리를 재스캔하지 않았다. RC-1은 `ULTRA_TEXT_HINT`가 `지휘서`, `SOL 6.2 ... 출격시켜`, `직접 연구/설계/적용` 류 한국어 지휘서를 놓쳐 `handoff_only=true`/`yield to Codex`를 넣었다고 기록돼 있다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:20`.
- RC-3은 과거 `awx_auto_trigger_engine.py`가 `python -B scripts/subagent_router.py --status`를 넣고 context optimization을 `demo1-cross-subsystem-guard`로 오라우팅했다고 기록돼 있다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:22`.
- 사전 검증 보고는 두 파일이 이미 고도화됐다고 적는다. `agy_fleet_hook.py`에는 한국어 `ULTRA_TEXT_HINT` 확장, compaction wrapper 제외, reactive wakeup 중복 배너 차단이 있고, `awx_auto_trigger_engine.py`에는 `--status -> health` 교정과 compaction 라우팅 교정이 있다: `docs/ops/agy-context-opt-20261206/REPORT.md:67-68`.
- d10의 기준선은 `yield to Codex` 반복이 commander transcript 한 개에서 183회/91,686B였고, 기본 메시지와 ultra/plugin 규칙이 충돌했다는 점만 재사용했다: `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:5-7`, `:42-44`.
- 이번 실행은 제품 소스, `scripts/*.py`, 설정, `~/.gemini`를 수정하지 않았다. 네트워크/유료 API/Gradle/서버 재시작은 모두 `NOT_RUN`이다. 임시 hook state는 허용된 `var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix` 아래 tempfile sandbox에만 만들고 정리했다: `summary.json:5-12`.

## 실행 방법과 산출물

- 실행 명령: `python -B var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix/evaluate_directives.py` → exit `0`: `var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix/verify.log:1-3`.
- JSON 파싱 및 집계 확인: `json_parse=ok`, `cases=24`, `passed=24`, `failed=0`: `verify.log:4-6`.
- 전체 매트릭스: `var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix/matrix.md:5-28`, 총계는 `matrix.md:30`.
- 평가 스크립트: `var/agy-context-opt-20261206/d07-agy-hook-role-and-dedupe-matrix/evaluate_directives.py`. SHA-256은 `verify.log:8-10`.

## 카테고리별 pass/fail 매트릭스 요약

| 범주 | 케이스 | 결과 | 핵심 관측 |
| --- | --- | --- | --- |
| `ULTRA_TEXT_HINT` | U01-U05 | 5/5 PASS | 한국어 캠페인 지휘서·`SOL 6.2`+데빈 배치·English Ultra는 매칭, 좁은 로컬 MCP 요청은 비매칭 |
| `yield_invocation` | Y01-Y05 | 5/5 PASS | 기본 3, low advisory 5, metadata budget 7, positive `patch`는 3 복귀, `do not patch`는 5 유지 |
| `prompt_budget` | P01-P06 | 6/6 PASS | 비-ultra >12KiB는 yield, invocation>8 정적 경고 억제, mid-turn hold는 유지, compaction wrapper는 false yield 없음, ultra는 128KiB 예산 사용 |
| `dedupe` | D01-D02 | 2/2 PASS | 같은 UUID+같은 prompt 재호출은 억제, prompt hash가 다르면 초기 지시 주입 허용 |
| `cli_health` | C01-C02 | 2/2 PASS | engine은 canonical `health`를 추천하고 `--status`를 넣지 않음, router CLI는 `health`와 `--status` alias를 모두 표시 |
| `skill_routing` | S01-S04 | 4/4 PASS | 장시간 context는 compaction skill, sparse BM25는 `rag-evidence-tracer`, source-write gate는 three-way preflight |

기계 판독 원본은 `summary.json:30-61`이다.

## 소스 앵커 대조

1. `ULTRA_TEXT_HINT`는 현재 `Antigravity Ultra`, `Antigravity ... 메인 오케스트레이터/총괄 지휘`, `Antigravity Desktop ... 직접 연구/설계/적용/검증/지휘`, `SOL 6.[12] ... Devin/데빈 N개 ... 출격/배치`, `[agy-main]` 패턴을 포함한다: `scripts/agy_fleet_hook.py:62-70`. 활성화 판정은 manifest 소유권, tier/role/mode, boolean metadata와 explicit text를 함께 본다: `scripts/agy_fleet_hook.py:148-159`.
2. 예산 상수는 일반 `12 * 1024`, main orchestrator `128 * 1024`, 기본 yield invocation `3`, low advisory `5`, 최대 `8`이다: `scripts/agy_fleet_hook.py:31-36`. low advisory는 metadata/opt-in 텍스트와 positive high-risk 부재를 요구하고 budget은 5..8로 clamp한다: `scripts/agy_fleet_hook.py:201-226`.
3. `managed_pre`는 compaction wrapper를 제외한 `user_text`로 예산을 계산하고, forced budget/mid-turn hold, support scope, ultra branch, invocation yield, invocation0 기본 branch를 순서대로 선택한다: `scripts/agy_fleet_hook.py:348-399`. invocation0에서는 UUID 세션에 한해 AUTO_TRIGGER 힌트를 499B 미만 후보로만 추가한다: `scripts/agy_fleet_hook.py:401-410`.
4. 중복 억제는 verified transcript가 있는 UUID 세션에서 slot+prompt hash token을 `var/agy-hook-dedupe/session-once`에 기록해 같은 invocation0 배너를 막는다: `scripts/agy_fleet_hook.py:251-274`. 이번 D01/D02는 그 동작을 sandbox root에서만 확인했다.
5. agent failure 시나리오는 현재 `python -B scripts/subagent_router.py health`를 넣는다: `scripts/awx_auto_trigger_engine.py:496-500`. 장시간 continuity는 `demo1-codex-context-compaction`으로 보정한다: `scripts/awx_auto_trigger_engine.py:502-508`. hook hint는 필드 단위로 `MAX_HOOK_BYTES` 안에 맞춘다: `scripts/awx_auto_trigger_engine.py:571-583`.
6. `subagent_router.py`는 `--status` backward-compatible alias와 `health`, `status`, `route` 하위명령을 노출한다: `scripts/subagent_router.py:438-467`. 따라서 engine의 canonical `health` 추천과 router의 호환 surface가 모두 확인됐다.

## 개별 관측 메모

- U01-U04는 ultra hint 매칭 `true`, U05는 `false`였다: `summary.json:63-170`.
- Y01-Y05는 각각 `3/5/7/3/5`였다: `summary.json:183-293`.
- P01-P06의 prompt byte는 `12,289 / 12,289 / 12,289 / 13,312 / 20,480 / 131,200`였다. 비-ultra >12KiB는 invocation0 yield `true`, invocation>8 정적 경고는 empty, `scopeChanged`는 yield 유지, compaction wrapper는 empty, ultra 20KiB는 main-orchestrator, ultra 131,200B는 prompt-budget guard였다: `summary.json:307-477`.
- D01은 firstStepCount `2` -> secondStepCount `0`, D02는 다른 prompt에서 둘 다 `2`였다: `summary.json:493-530`.
- C01의 hookHint는 `cmd=\`python -B scripts/subagent_router.py health\``였고 `--status`가 없었다: `summary.json:545-563`. C02의 `subagent_router.py --help`는 exit `0`, `health`/`--status` 표시가 모두 true였다: `summary.json:577-587`.
- S01/S02는 `primarySkill=demo1-codex-context-compaction`, S03는 `rag-evidence-tracer`, S04는 `demo1-source-edit-three-way-preflight`였다: `summary.json:602-704`.

## NOT_RUN / 해석 경계

- 실제 Antigravity Desktop 장시간 세션 주입: NOT_RUN(이번 d07은 synthetic event 매트릭스). 라이브 종단 증거는 캠페인 보고서의 기존 측정에 있다: `docs/ops/agy-context-opt-20261206/REPORT.md:83-89`.
- `python -B scripts/subagent_router.py --status` 실제 health probe 실행: NOT_RUN(라이브 provider probe/계정 상태 접촉을 피하기 위해 `--help` surface와 engine 추천 문자열만 검증).
- Gradle, 서버 재시작, 외부 API, brain 전체 재스캔: NOT_RUN(지시 범위가 분석/증거 전용).
- 현재 24/24 PASS는 “과거 RC-1/RC-3 패치가 이 좁은 회귀 매트릭스에서 유지된다”는 뜻이지, 모든 자연어 지휘서 변형이나 모든 라우팅 조합이 완전히 해결됐다는 뜻은 아니다.
