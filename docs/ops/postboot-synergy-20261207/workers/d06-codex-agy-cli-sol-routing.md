# d06 Codex/AGY CLI SOL 6.1-6.2 라우팅 감사

## 결론 (3줄)
1. HEAD 기준 `agy_continuous_engine.py:334`는 `gpt-6.1-sol`을 managed Devin Free 모델군도, 비관리 허용군도 아닌 legacy/unknown으로 분류해 `managed_model_id()`(현재 `swe-2-1-max`)로 침묵 치환했다.
2. 현재 작업트리는 외부/기존 미커밋 diff로 `gpt-6.1-sol`을 preserve하고 unknown explicit model은 fail-closed하지만, engine은 model을 routing/wave/receipt wire에 쓰지 않고 allocator는 `gpt-6.2-sol` 고정이라 6.1/6.2 조건 라우팅은 아직 없다.
3. `agy_codex_sol.py`는 explicit `--model`을 `-m`에 그대로 전달하는 반면, named files 안에 Carbon commander 라우팅은 없다(`carbon` 0건).

## 검증 범위와 방법
- 대상: `scripts/agy_codex_sol.py`, `scripts/agy_continuous_engine.py`, `scripts/orch/dyn/adaptive_allocator.py`, `Vibe.bat`.
- 정적 file:line, literal count, `git show` HEAD 대비, in-memory probe만 사용했다. provider/API 호출, Gradle, 서버 재시작, git write, secret read는 하지 않았다.
- 중요한 동시 변경: 현재 `scripts/agy_continuous_engine.py` sha256=`32d5be89f0fc82727d246b5174081485b77c9492623fcd585e0207e042e13d5e`이며 `git --no-optional-locks diff -- scripts/agy_continuous_engine.py`(exit 0)는 HEAD 대비 model sanitizer 변경을 보여준다. 감사 중 3단계 상태(HEAD mutation → intermediate preserve/fallback → current preserve/fail-closed)를 관측했고, 이 감사 세션은 해당 소스를 수정하지 않았다.

## Verified evidence

### 1. line 334 mutation의 원인과 현재 counterexample
- HEAD 원인: `model`은 `raw["model"]` 또는 `managed_model_id()`로 정규화되고, managed family/`gpt-6.2-sol`/`agy-native`/`codex-subdealer`/`auto` 밖이면 `managed_model_id()`로 치환되는 구조였다. 현재 diff가 보여주는 HEAD 위치는 `HEAD:scripts/agy_continuous_engine.py:331-335`다.
- managed family는 `swe-2-1-max`, `swe-2-max`, `swe-2-flash-max`뿐이고 default는 `swe-2-1-max`다: `scripts/devin_free_model_policy.py:14-19`, `scripts/devin_free_model_policy.py:38-39`.
- HEAD in-memory probe(exit 0): `gpt-6.1-sol -> swe-2-1-max`, `gpt-6.2-sol -> gpt-6.2-sol`, `bogus-model -> swe-2-1-max`.
- 중간 작업트리 probe(exit 0): `gpt-6.1-sol -> gpt-6.1-sol`, `bogus-model -> swe-2-1-max`였다. 이 상태는 곧이어 관측된 추가 외부 패치로 대체됐다.
- 현재 probe(exit 0): `gpt-6.1-sol -> gpt-6.1-sol`, `gpt-6.2-sol -> gpt-6.2-sol`, `bogus-model -> ValueError:unsupported-explicit-model`. 현재 코드는 `raw_model`을 분리하고 unknown explicit model을 치환 대신 거부한다: `scripts/agy_continuous_engine.py:331-336`.

### 2. 파일별 SOL 6.1/6.2 처리
- `agy_codex_sol.py`: 기본은 `DEFAULT_MODEL="gpt-6.2-sol"`(`scripts/agy_codex_sol.py:61`). `--model`은 exact override로 노출되고(`scripts/agy_codex_sol.py:1205-1233`), argv 생성은 `if model: -m model`이다(`scripts/agy_codex_sol.py:251-252`). receipt는 requested `model`과 `observedModel`을 분리한다(`scripts/agy_codex_sol.py:924-948`, `scripts/agy_codex_sol.py:984-1004`).
- 같은 파일의 비대칭: auto effort/compact는 `model == DEFAULT_MODEL` 조건에 묶여 있다(`scripts/agy_codex_sol.py:96-117`, `scripts/agy_codex_sol.py:253-258`). argv probe(exit 0)에서 6.1 exact `-m`은 보존됐지만 effort omitted은 `ultra`, compact limit은 없었고 6.2는 dynamic `high`+compact였다.
- `agy_continuous_engine.py`: model은 task state에 저장되지만(`scripts/agy_continuous_engine.py:369-370`) dealer 선택은 `assignedDealer`, priority, paths, goal, access만 본다(`scripts/agy_continuous_engine.py:554-590`). wave plan row(`scripts/agy_continuous_engine.py:620-629`)와 subdealer packet(`scripts/agy_continuous_engine.py:1146-1165`)에도 model이 없다.
- route probe(exit 0): 같은 architecture/read-only task에서 model을 6.1/6.2/swe로 바꿔도 모두 `sol-1`/`deep_architecture_sol62`였다. SOL role receipt도 SOL 6.2 outcome 기준으로 쓰여 있고 model을 저장하지 않는다(`scripts/agy_continuous_engine.py:1581-1629`).
- `adaptive_allocator.py`: `SOL62_MODEL="gpt-6.2-sol"` 고정(`scripts/orch/dyn/adaptive_allocator.py:27`). effort selector는 항상 이 모델을 반환하고(`:107-123`), pool/fallback/recovery도 `SOL62` 이름으로 고정한다(`:148-170`, `:444-462`). trace 학습은 requested와 actual이 모두 6.2일 때만 받아 6.1을 학습하지 않는다(`:372-385`).
- `Vibe.bat`: `gpt-6.1-sol`은 menu echo 한 줄뿐이다(`Vibe.bat:105`). 실행은 `Start-Codex-CLI.bat` 호출이며(`Vibe.bat:142-147`, `Vibe.bat:208-212`) 그 launcher도 모델 인자 없이 `codex`만 호출한다(`Start-Codex-CLI.bat:65-82`). 따라서 표시는 stale/오해성이다.

### 3. empirical count 요약
- `agy_codex_sol.py`: `gpt-6.1-sol` 0건, `gpt-6.2-sol` literal 2건(lines 5,61), `SOL 6.2` text 17건, `carbon/commander` 0건.
- `agy_continuous_engine.py` current: `gpt-6.1-sol` 1건(line 335), `gpt-6.2-sol` 1건(line 335), `managed_model_id` 3건(lines 46,332,336), `agy-commander` 1건(line 997), `carbon` 0건. HEAD는 `gpt-6.1-sol` 0건이다.
- `adaptive_allocator.py`: `gpt-6.1-sol` 0건, `gpt-6.2-sol` literal 2건(lines 27,108), `SOL62` identifier 16건, `carbon/commander` 0건.
- `Vibe.bat`: `gpt-6.1-sol` 1건(line 105), `gpt-6.2-sol` 0건, `carbon/commander` 0건. 전체 count/line matrix는 `var/postboot-synergy-20261207/workers/d06-codex-agy-cli-sol-routing/summary.json`에 있다.

### 4. Carbon commander conditional routing
- named files에는 `carbon` literal이 0건이고, `commander`는 lease guard의 `agy-commander` 문자열 하나뿐이다(`scripts/agy_continuous_engine.py:997`). `route_agent_specialty`는 `agy`를 선택할 뿐 Carbon 모델을 조건으로 고르지 않는다(`scripts/agy_continuous_engine.py:554-590`).
- 인접 컨텍스트: 캠페인은 commander를 `Gemini 4 Carbon (High)`로 지정한다(`docs/ops/postboot-synergy-20261207/CAMPAIGN.md:5`). 정책 문서는 Carbon을 primary commander로 둔다(`docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:152-156`). bridge default profile에는 `agy:gemini-4-carbon-high` commander가 있다(`scripts/orch/dyn/bridges.py:122-127`). hook은 carbon-commander/agy-carbon role을 인식한다(`scripts/agy_fleet_hook.py:62-77`, `:151-160`).
- counterexample probe(exit 0, 인접 파일 기준): default party math는 complex/retry synthetic task에서 Carbon을 pre_support뿐 아니라 defense_verify/recovery/recirculate에도 선택했다. 이는 명시적 commander 조건 라우팅이 아니라 EV/bonus 기반 emergent selection이며 production routing 증거는 아니다.

## Positive / negative / counterexample
- Positive: CLI bridge의 exact `--model` override와 observedModel trace가 있다; allocator의 strict 6.2 trace filter는 6.1 실행을 6.2 학습 데이터로 오염시키지 않는다; 현재 3개 Python 파일은 ast.parse PASS다.
- Negative: continuous engine model 필드는 dead-end이며, 6.1/6.2 per-role 계약이 없다. `Vibe.bat` label은 실제 실행과 불일치한다. named files에는 Carbon 라우팅이 없다.
- Counterexample: HEAD는 6.1을 치환하지만 현재 작업트리는 보존하고 unknown을 거부한다. 같은 task의 model을 바꿔도 route는 동일하다. explicit 6.1은 `-m`이 정확하지만 effort/compact 정책은 6.2와 비대칭이다.

## Concrete patch/ops recommendations
1. P0: 6.1 예외의 승인 주체/범위를 schema에 명시하고 현재 fail-closed allowlist diff를 그 의도에 맞게 확정하거나 되돌린다. HEAD/current normalize matrix 테스트를 둔다.
2. P0: `_build_wave_plan_task`, subdealer packet, SOL receipt에 `model`/`modelRoute`를 전달해 SOL-01=`gpt-6.1-sol`, SOL-02/기본=`gpt-6.2-sol`, Devin=`swe-2-1-max`를 명시 계약으로 만든다.
3. P1: `agy_codex_sol.py`에서 non-default model의 `--effort auto` 의미를 정하고, observedModel != requested model이면 warn/fail로 기록한다.
4. P1: allocator를 6.1/6.2 이중 차선으로 확장할지 결정한다. 확장하지 않으면 6.1 lane은 adaptive learning 대상이 아님을 명시하고, 확장하면 profile/budget/trace bucket을 분리한다.
5. P1: `Vibe.bat` menu label을 중립형 또는 live default 반영형으로 수정한다.
6. P1: Carbon commander를 campaign state/routing receipt에 명시하고 architecture/integration은 Carbon commander, independent defense/final acceptance는 SOL verifier로 분리하는 route/party 테스트를 추가한다.
7. Ops P0: 현재 미커밋 `agy_continuous_engine.py` diff를 만든 owner/lease를 확인해 후속 패치를 직렬화한다.

## NOT_RUN
- live codex exec/provider call: NOT_RUN — analysis/evidence mode, 불필요한 계정/API 호출 금지.
- Gradle/test suite/server restart: NOT_RUN — brief가 명시적으로 금지.
- production Carbon commander end-to-end routing: NOT_RUN — 공식 Antigravity Desktop/native 관측이 필요.
- `Vibe.bat` 실행: NOT_RUN — interactive launcher/server 기동 가능성이 있어 정적 감사로 한정.

상세 machine-readable evidence/count/probe/recommendation: `var/postboot-synergy-20261207/workers/d06-codex-agy-cli-sol-routing/summary.json`.
