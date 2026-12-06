# d10 — Antigravity 훅 오버헤드(5세션) 분석

## 결론 (3줄 이내)

1. 5세션 동시 운용에서 훅은 실제 경쟁원이다: 동기화된 invocation wave당 **15개 Python 프로세스**, **10회 dedupe lock 획득**, 웹서치 tail 읽기 최대 **1.31MiB**가 반복된다.
2. 가장 큰 프롬프트 팽창은 `yield to Codex` 반복 주입이다. commander transcript 한 개에서 이미 **183회 / 91,686바이트**가 SYSTEM_MESSAGE로 남아 있다.
3. 전부 폐기보다 **patch + merge**가 맞다: 소유권 문구·1회 주입·AUTO_TRIGGER 라우터를 패치하고, PreInvocation/Stop의 중복 프로세스를 합쳐야 한다.

## 범위와 inventory

- 캠페인 지시와 공통 baseline은 재계산하지 않고 재사용했다. 기준: `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:9-23`; baseline SHA-256은 캠페인 값과 동일하게 `FEA11012E6A9E4BC8042CEC6F58FBBC464644A3214002013DCF7D865326A9A9D`를 확인했다.
- `.agents/plugins/*/hooks` 디렉터리는 두 플러그인 모두 **없다**. 실제 런타임 플러그인 훅은 `hooks/hooks.json`이 아니라 플러그인 루트의 `hooks.json`이다: `var/agy5-parallel-poc/d10-hook-overhead-multi-session/summary.json:6-39`, `C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/plugins.md:59-70`.
- `~/.gemini/antigravity/hooks.json`과 `~/.gemini/antigravity/hooks`도 없다. 사용자 레벨 활성 훅은 `C:/Users/nninn/.gemini/config/hooks.json:12-30`에 있다.
- 훅은 같은 이벤트의 여러 named hook이 merge되어 순차 실행된다: `C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/hooks.md:58-60`.

## 훅 테이블 — trigger / cost / injected bytes / conflicts

| 훅 | trigger | 프로세스·파일 비용 | injected bytes / 출력 | 충돌·위험 | 권고 |
| --- | --- | --- | --- | --- | --- |
| `demo1-agy-fleet-session-cockpit` | SessionStart, 8s timeout (`.agents/plugins/demo1-agy-fleet-orchestrator/hooks.json:2-10`) | 세션당 1개 프로세스. 실측 배너 생성 254.96ms, 환경상태 HELD 16/23. TCP 4종과 receipt/state 8-20+ 파일 추정: `summary.json:223-230`, `summary.json:495-505`, `scripts/env_session_ensure.py:84-95`, `scripts/env_session_ensure.py:571-640` | 현재 text 240B / wire 299B, cap 580B: `summary.json:223-230` | 5세션이 같은 포트/같은 receipt를 각각 probe한다. cross-session cache 없음 | **combine**: 30-60초 TTL 공유 스냅샷 사용, 배너는 keep |
| `demo1-desktop-workflow` managed-pre | PreInvocation, 5s timeout (`.agents/hooks.json:2-10`) | invocation마다 1개 Python 프로세스. stdin 최대 1MiB. dedupe lock+stamp, invocation0 AUTO_TRIGGER가 UAW/lease/central/git/해시 파일을 읽을 수 있음: `summary.json:506-516` | default 448B, yield 296B, ultra 292B, support 406B: `summary.json:231-239` | 기본은 “Codex owns/yield”, ultra/plugin rule은 “Antigravity main orchestrator”. 게다가 yield가 commander transcript에 183회 반복됨: `summary.json:406-461` | **patch**: 역할을 명시 metadata/manifest로 결정, yield는 conversation/turn당 1회만 주입 |
| `demo1-task-completion` agy-intake | PreInvocation, 5s timeout (`.agents/hooks.json:22-29`) | invocation마다 1개 Python 프로세스. managed-pre와 같은 `.dedupe.lock`을 공유: `scripts/task_completion_gate.py:257-265`, `scripts/awx_auto_trigger_engine.py:609-647` | invocation0 identity 212B: `summary.json:291-300` | managed-pre와 별도 프로세스/별도 lock 획득이라 5세션 wave당 lock 획득이 10회로 증가 | **merge**: managed-pre와 한 프로세스로 합치거나 lock namespace 분리 |
| `awx-websearch-default` | PreInvocation, 5s timeout (`C:/Users/nninn/.gemini/config/hooks.json:12-20`) | invocation마다 transcript tail 256KiB, USER_INPUT이 tail 밖이면 전체 재스캔. 로그 p50 15ms / p95 31ms / max 78ms: `summary.json:325-345`, `C:/Users/nninn/.gemini/config/hooks/agy_websearch_hook.py:25`, `:76-84`, `:117-127` | reminder 520B / wire 565B. 최근 로그에서는 608개 pre decision 중 53회(8.72%) inject: `summary.json:301-305`, `summary.json:325-345` | 공개 웹 필요 여부를 먼저 분류하지 않고 tail을 읽는다. commander transcript에는 reminder marker가 27회/20,655B 누적됨: `summary.json:406-461` | **patch**: payload의 현재 사용자 입력으로 공개웹 필요 여부를 먼저 분류하고 turn당 1회 주입 |
| `demo1-night-learning-registration` | Stop, 5s timeout (`.agents/hooks.json:12-20`) | stdin 최대 256KiB+1, transcript stat 후 marker 생성. 11-18시 KST만: `D:/auto/auto-reinforce/register_agy_night_session.py:31-54`, `:62-69` | 모델 주입 없음, `{"decision":"allow"}` | 아래 `--register-stop`과 같은 목적이지만 파일명 규약이 다름(`<uuid>` vs `<uuid>.mark`) | **merge**: marker namespace를 한쪽으로 통합 |
| `demo1-task-completion` register-stop | Stop, 4s timeout (`.agents/hooks.json:31-36`) | stdin 최대 1MiB, transcript 검증 후 `<uuid>.mark` 생성 시도: `scripts/agy_fleet_hook.py:348-360`, `scripts/agy_fleet_hook.py:113-126` | `{}` | night-registration과 중복/분절된 marker 체계 | **merge**: night-registration으로 통합하거나 retire |
| `ecosystem_synergy_quantifier --agy-stop-hook` | Stop, 5s timeout (`.agents/hooks.json:37-41`) | stdin 256KiB cap, JSONL 1줄 append만: `scripts/ecosystem_synergy_quantifier.py:308-335`, `:406-410` | `{}` | 직접 충돌은 낮음. 다만 Stop fanout의 1개 프로세스 | **keep** |
| `task_completion_gate hook agy` | Stop, 10s timeout (`.agents/hooks.json:42-47`) | unarmed면 가볍지만 armed면 binding+checkpoint+최대 20개 source/fleet/runtime receipt를 읽고 binding state를 씀: `summary.json:538-548`, `scripts/task_completion_gate.py:451-485`, `:722-804` | 필요 시 `decision=continue` | citation gate와 서로 다른 목적의 continue를 독립 circuit breaker로 발행 | **combine**: continuation arbiter가 두 사유를 한 번에 우선순위화 |
| `awx-uaw-citation-gate` | Stop, 5s timeout (`C:/Users/nninn/.gemini/config/hooks.json:22-30`) | transcript tail 256KiB + turn state 파일 read/write/GC. stdin 1MiB cap: `C:/Users/nninn/.gemini/config/hooks/agy_websearch_hook.py:233-277`, `:323` | continue reason 193B / wire 231B: `summary.json:301-305` | completion gate의 acceptance continue와 citation continue가 분리되어 Stop 루프를 길게 만들 수 있음 | **combine**: completion gate 아래 continuation arbiter로 통합 |
| `awx-desktop-devin-intake` | PreInvocation이지만 `enabled:false` (`C:/Users/nninn/.gemini/config/hooks.json:2-10`) | 활성 비용 0 | 없음 | 비활성 legacy | **retire 후보**; 실사용 evidence 없음 |

## 5세션 스케일링 수치

- PreInvocation: 세션·invocation wave당 3개 프로세스 × 5세션 = **15개 프로세스**, serial timeout budget은 세션당 15초/5세션 합계 75초: `summary.json:143-169`.
- SessionStart: 5개 프로세스, timeout 합계 40초: `summary.json:170-183`.
- Stop: 5개 프로세스/세션 × 5세션 = **25개 프로세스**, serial timeout budget은 세션당 29초/5세션 합계 145초: `summary.json:184-220`.
- 웹서치 tail만 선형합산하면 invocation wave당 `5 × 256KiB = 1,310,720B`; stdin theoretical upper bound는 `5 × 3 × 1MiB = 15,728,640B`: `summary.json:652-659`.
- 같은 dedupe lock을 managed-pre와 agy-intake가 각각 잡으므로 wave당 10회 lock 획득이다. lock waiter는 최대 2초까지 기다릴 수 있고, 이는 5초 훅 timeout의 40%다: `summary.json:652-659`, `scripts/awx_auto_trigger_engine.py:618-647`.
- invocation0에 3개 훅이 모두 주입하면 wire JSON 기준 **1,225B/세션**, 5세션 **6,125B**다: `summary.json:315-323`.

## 실측 프롬프트 팽창과 충돌

1. commander transcript(800,071B, 647 JSONL, USER_INPUT 1개)에서 SYSTEM_MESSAGE는 250개였다. `yield to Codex`는 전부 SYSTEM_MESSAGE로 **183회 / 91,686B**, web-search marker는 **27회 / 20,655B**, AUTO_TRIGGER는 **8회 / 3,120B**였다: `summary.json:393-461`.
2. hook 계약상 `systemMessage`는 trajectory에 남고, deprecated `ephemeralMessage`도 hidden system message로 변환된다. 따라서 반복 주입은 일회성 로그가 아니라 후속 프롬프트 컨텍스트 후보가 된다: `C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/hooks.md:340-351`.
3. 소유권 충돌은 문구 수준에서 확인된다. 기본 메시지는 “Codex owns assignments and acceptance”이고 yield 메시지는 “yield to Codex”인 반면, ultra branch와 플러그인 규칙은 Antigravity Main Orchestrator를 기본으로 선언한다: `scripts/agy_fleet_hook.py:223-227`, `scripts/agy_fleet_hook.py:282-295`, `.agents/plugins/demo1-agy-fleet-orchestrator/rules/AGENTS.md:3-4`.

## AUTO_TRIGGER 관찰

- `awx_auto_trigger_engine.py`는 `vsr.resolve_ask`를 호출하지만 live router는 `resolve`만 노출한다. broad exception이 삼키므로 deterministic skill routing이 사실상 빠진다: `scripts/awx_auto_trigger_engine.py:444-450`, `scripts/demo1_vibe_skill_router.py:782`, `summary.json:347-350`.
- 합성 probe에서도 `primarySkill`은 빈 문자열이었고, source-path sample만 214B hint를 만들었다. plain 12.29ms, source_paths 3.76ms, port_conflict 0.82ms였다: `summary.json:347-392`.
- 별도 관찰: 영어 `devin 20 parallel multi wave campaign`은 trigger되지 않았다. 한글/형태 의존 가능성이 있으므로 multi-wave detector도 같은 patch에서 확인해야 한다: `summary.json:382-390`.

## 권고 우선순위

1. **patch — 반복 yield 차단**: `agy_fleet_hook.py`의 yield/default 주입을 conversation+prompt hash 기준 1회로 제한하고, forced 반복과 invocation equality의 실제 semantics를 transcript 기준으로 재검증한다.
2. **patch — 역할 SSOT 분리**: “기본 yield to Codex”와 “Antigravity Main Orchestrator”를 텍스트 힌트가 아니라 manifest/session metadata로만 선택하게 한다. 5개 commander가 서로 다른 역할 문구를 받는 것을 막는다.
3. **patch — AUTO_TRIGGER router mismatch**: `resolve_ask` 호출을 live `resolve` 계약에 맞게 고치고, 영어 multi-wave 문구 감지 실패를 focused test로 고정한다.
4. **merge/combine — PreInvocation 축소**: managed-pre와 agy-intake를 한 프로세스로 합치거나, 최소한 dedupe namespace/lock을 분리한다. 현재 구조는 동일 prompt를 두 번 parse하고 같은 lock을 두 번 잡는다.
5. **combine — SessionStart probe cache**: env probe 결과를 30-60초 TTL로 공유해 5개 세션이 같은 TCP/receipt probe를 반복하지 않게 한다.
6. **patch — websearch 선분류**: 현재 사용자 입력이 로컬 코드 작업이면 transcript tail을 읽기 전에 skip하고, 공개웹 요청일 때만 tail 검사/주입한다. Stop citation은 keep하되 completion continuation과 한 arbiter에서 합친다.
7. **merge/retire — Stop 등록 정리**: `<uuid>`와 `<uuid>.mark` 이중 marker를 한 namespace로 합치고, `awx-desktop-devin-intake`는 사용 evidence가 없으면 retire한다.

## 검증 한계

- hook process의 실제 CPU 시간은 전용 OS trace가 없어 정적 timeout, script 로그, bounded live probe로 대체했다. `summary.json`의 file-read 수치는 소스상 min/max 모델이며 전체 시스템 콜 계측이 아니다.
- 반복 SYSTEM_MESSAGE가 매번 모델 입력에 얼마나 포함됐는지는 Antigravity 내부 prompt 조립 로그가 없어 정확한 token 비용으로 환산하지 않았다. 그러나 계약상 trajectory에 남는 SYSTEM_MESSAGE라는 점은 확인됐다.
