# d08 — 웹서치 REMINDER 오주입 및 Stop continuation 중재 감사

`실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0`

## 결론 (3줄)

1. 라이브 `~/.gemini` 웹서치 훅은 `devin_search_plugin.py research`를 `run_command`로 실행해도 웹검색 완료로 인식하지 못해, 12개 장시간 세션에서 엄격한 REMINDER `721회/627,239B` 중 **`219회/195,736B`(30.37%)**가 플러그인 실행 이후의 false 주입이었다.
2. Stop 측은 citation gate가 정상 종료 `NO_TOOL_CALL`을 인식하지 못하고, 회로차단 키가 256KiB tail 안의 가변 인덱스라서 오프라인 fixture에서는 같은 사용자 턴에 `160→90→20`으로 drift하며 **3회 연속 continue**가 재현됐다.
3. `task_completion_gate`는 자체 progress-token으로 무변화 반복은 닫지만 citation gate와 독립적으로 `continue`를 내므로 단일 중재자가 없다. `candidate.patch`(295줄)에 웹서치 훅 후보와 completion→citation 우선순위의 격리 Stop arbiter 후보를 작성했다.

## 범위·방법

- 캠페인 지시대로 전체 brain을 다시 훑지 않고 기존 12개 세션 접두어만 사용했다. 기준선: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-24`; 사전 검증 자산 재사용: `docs/ops/agy-context-opt-20261206/REPORT.md:83-97`, `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:21-28`.
- 분석은 읽기 전용이며 원문 프롬프트/도구 출력은 저장하지 않았다. 집계 스크립트: `var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/analyze_hooks.py`; 출력: `summary.json`.
- `~/.gemini/config/hooks/agy_websearch_hook.py`는 수정하지 않았다. 현재 라이브 해시는 `15a36b9a44395ecb017f117666e9ee3f6684826e873b100c1b810f5b3ad004c3`로 기존 보존 증거와 동일하다: `var/agy-context-opt-20261206/global_hook_unchanged_proof.json:2-7`.

## 라이브 PreInvocation 정적 결함

1. REMINDER 자체가 `python -B scripts/devin_search_plugin.py research`를 먼저 쓰라고 지시한다: `C:/Users/nninn/.gemini/config/hooks/agy_websearch_hook.py:65-71`.
2. 그러나 `_web_done()`은 step type과 `tool_calls[].name`이 네이티브 웹검색 이름인 경우만 인정한다: `C:/Users/nninn/.gemini/config/hooks/agy_websearch_hook.py:170-180`. `run_command`의 `CommandLine`은 보지 않는다.
3. live `decide()`는 `_web_done`이 false면 곧바로 `inject`를 반환하고 UUID 턴당 1회 상한도 없다: `C:/Users/nninn/.gemini/config/hooks/agy_websearch_hook.py:107-137`.
4. 공식 hook 문서상 `ephemeralMessage`도 hidden system message로 변환되어 trajectory에 남는다: `C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/hooks.md:340-351`. 따라서 false 주입은 일회성 로그가 아니라 후속 컨텍스트 오염이다.

## PreInvocation 정량 결과

- 원본 측정 명령: `python -B var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/analyze_hooks.py` → exit `0` (`analyze.log`).
- 12개 세션 통합: strict REMINDER `721회/627,239B`, 플러그인 실행 기록 `20건`, 플러그인 이후 false REMINDER **`219회/195,736B`**, 비율 `30.37%`: `var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/summary.json:1161-1168`.
- 세션 편중이 크다. `eadcff57`은 strict `186회` 중 `179회`가 플러그인 이후 false다: `summary.json:1175-1179`. `a6d0d77b`는 `258회` 중 `7회`만 플러그인 이후라, 기존 RC-2의 “258회”는 총 REMINDER 수이지 전부 plugin-after false는 아니라고 구분해야 한다.
- planner-boundary 결정 replay에서는 live 규칙 `723회` 주입, 그중 plugin-after false `218회`였다. 후보 규칙(플러그인 인식 + 턴당 1회)은 `26회`로 감소했다: `summary.json:1169-1174`. 이 replay는 실제 주입 row와 1건 차이가 나는 모델이며, 본 보고서의 1차 수치는 직접 ordering row `219회`다.

## Stop/PreInvocation의 `task_completion_gate` 동작

1. AGY intake는 workspace가 repo 안이고 `lastUserInput`이 있는 invocation에만 세션+프롬프트 해시 실행 키를 만든다: `scripts/task_completion_gate.py:238-254`. invocation0에서만 identity 안내를 넣고, 같은 invocation/prompt는 짧은 TTL dedupe한다: `scripts/task_completion_gate.py:257-274`.
2. Stop에서는 `terminationReason`이 있고 `fullyIdle`이 true일 때만 AGY 키를 만든다: `scripts/task_completion_gate.py:232-235`. 정상 종료는 `model_stop`과 `NO_TOOL_CALL` 둘 다로 정의돼 있다: `scripts/task_completion_gate.py:39-44`.
3. armed binding이 없으면 `{}`다. armed binding이 있으면 checkpoint/source/fleet 상태를 읽어 `CONTINUE/VERIFYING` progress token을 만들고, 새 token이면 1회 저장 후 계속시킨다: `scripts/task_completion_gate.py:757-791`.
4. 같은 token이 반복되고 pivot/recovery도 없으면 AGY binding을 닫고 `{}`를 반환하므로, completion gate 단독의 무변화 무한루프는 아니다: `scripts/task_completion_gate.py:779-785`. 그래도 마지막에는 독립적으로 `{"decision":"continue"}`를 낸다: `scripts/task_completion_gate.py:799-804`.
5. 공식 문서는 `continuationActive`가 true면 같은 턴 continuation 중이라고 명시하고 루프 방지 확인을 요구한다: `C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/hooks.md:397-408`. citation gate와 completion gate는 이 필드를 공동 중재에 사용하지 않는다.

## Stop citation gate 정량·루프 증거

- 현재 hook log 2,545줄의 decision은 `skip_searched 2,214`, `ok 197`, `inject 134`이며 `continue_citation`은 0이다. Stop state dir도 존재하지 않는다: `summary.json:1181-1195`.
- 12개 transcript에서 citation 문자열은 all-type `7건`이지만 실제 hook-shaped system row는 `1건`뿐이고 completion gate system row는 `0건`이다. all-type `6/7` 상당수는 CHECKPOINT/GENERIC echo이므로 직접 루프 증거로 과대해석하면 안 된다: `summary.json:1196-1201`.
- 잠재 수요는 있다. native web 턴 `23개` 중 `8개`가 요구 인용 형식이 없고, plugin 턴 `20개` 중 `7개`도 없다. live Stop은 plugin-only 검색을 `_web_done`으로 인정하지 않아 이런 턴을 아예 보지 못한다: `summary.json:1202-1205`.
- compact transcript byte-growth 표본에서는 마지막 USER_INPUT의 tail index가 같은 턴 안에서 변하는 경우가 `25개 중 11개`, 최대 `3개` 서로 다른 키였다. 회로차단 우회 상한 추정은 `12회`다: `summary.json:1206-1212`.

## 오프라인 fixture 재현(라이브 파일/설정 미변경)

명령: `python -B var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/fixture_probe.py` → exit `0` (`fixture_results.json`).

| 검사 | 라이브 결과 | 후보 결과 | 해석 |
|---|---:|---:|---|
| plugin `run_command` 후 PreInvocation | inject `true` | inject `false` | PRE-1 재현/차단 |
| 정상 종료 `NO_TOOL_CALL` citation | continue `false` | continue `true` | live는 정상 종료를 놓침 |
| `continuationActive=true` | continue `true` | continue `false` | live는 공식 루프 가드 무시 |
| plugin-only 검색 후 citation | continue `false` | continue `true` | plugin 검색 인식 |
| tail drift | `160→90→20` 모두 continue | 첫 1회만 continue | 가변 index 회로차단 우회 재현/차단 |

기계 근거: `summary.json:1215-1289`. live drift는 같은 사용자 턴이 `160`, `90`, `20`으로 저장되며 3회 continue했다. 후보는 안정 키 `0:fixture-t0`를 유지해 두 번째부터 모두 stop을 허용했다.

## 후보 패치와 Stop arbiter

- 패치: `var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/candidate.patch` (`295줄`, SHA-256 `3e37b44a30a23a38198c970b2dc3852f72e6bd4b68072303c53b08b60d77308b`): `summary.json:1297-1310`.
- 웹서치 후보는 ① `devin_search_plugin.py research` 실행 인식 및 echo 스푸핑 배제, ② UUID 턴당 PreInvocation 1회 상한, ③ `NO_TOOL_CALL` 정상 종료 인식, ④ `continuationActive` 가드, ⑤ stable USER_INPUT key, ⑥ plugin 검색도 citation 필요 검색으로 인정한다: `candidate.patch:15-21`, `:58-77`, `:87-110`, `:118-159`.
- arbiter 후보 `stop_arbiter_candidate.py`는 completion/acceptance continuation을 먼저 평가하고, completion이 stop을 허용한 경우에만 citation continuation을 평가해 Stop 이벤트당 최대 1개 continuation만 낸다: `candidate.patch:173-295`.
- arbiter smoke: unarmed completion 상태에서 citation 첫 stop은 `continue`, 같은 턴 두 번째는 suppress, `continuationActive`는 suppress, bad stdin도 exit `0`: `summary.json:1290-1295`; 명령 `python -B var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/arbiter_probe.py` → exit `0`.

## 권고

1. **patch 후보 채택 검토**: 먼저 웹서치 후보만 installer 경로로 적용해도 plugin-after REMINDER를 차단하고 citation gate의 정상 종료 인식/회로차단을 바로잡을 수 있다.
2. **중재자는 별도 배포 계약 필요**: `stop_arbiter_candidate.py`는 격리 reference implementation이다. 실제 적용은 `~/.gemini/config/hooks.json`과 `.agents/hooks.json`의 continuation-producing Stop 항목을 한 명령으로 합치는 설정 migration이 필요하므로 이번 범위에서 적용하지 않았다.
3. **completion gate 직접 수정은 비권고**: 무변화 반복은 이미 progress-token으로 닫힌다. `continuationActive`를 무조건 차단하면 새 evidence가 있는 다단계 acceptance continuation까지 막을 수 있으므로, 단일 arbiter에서 우선순위를 정하는 편이 안전하다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d08-websearch-and-stop-arbiter-audit/summary.json + candidate patch diff` — PASS. `summary.json:1161-1344`, `candidate.patch:1-295`.
2. Korean report — PASS. 이 파일.

## NOT_RUN / 한계

- Gradle, server restart, live external/provider API, brain 전체 재스캔: NOT_RUN(분석 전용 범위).
- 실제 Antigravity 종단에서 후보 훅 적용: NOT_RUN(`~/.gemini` 직접 수정 금지). fixture는 종단이 아니라 offline proof다.
- hook 내부 prompt 조합 로그: NOT_AVAILABLE. strict REMINDER bytes는 durable transcript row 기준이며 모델 입력 token과 1:1은 아니다.
- Stop continuation transcript row는 system echo와 model/checkpoint 인용이 섞일 수 있어, 직접 루프 횟수는 fixture와 상태키 drift 시뮬레이션으로 분리해 보고했다.
