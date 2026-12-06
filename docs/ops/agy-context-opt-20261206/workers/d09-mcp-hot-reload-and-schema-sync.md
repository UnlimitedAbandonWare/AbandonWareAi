# d09 — MCP hot-reload·schema sync / 장수명 stdio 세션 staleness 감사

`실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0`

## 결론 (3줄 이내)

1. `scripts/agy_fleet_mcp.py`의 `_refresh_modules()`는 helper 4개와 `agy_fleet_mcp_core`만 갱신한다. stdio 서버가 시작될 때 FastMCP에 등록된 `__main__` tool handler·closure·입력 스키마는 갱신하지 못하므로, 디스크 소스를 고쳐도 이미 떠 있는 프로세스의 handler 분기/검증/스키마는 몇 시간이 지나도 시작 시 bytecode에 남는다.
2. 현재 소스에서 `commander` 판정은 `_commander_digest`의 thin trampoline → `agy_fleet_mcp_core.commander_digest` 위임 구조라 **새 façade를 가진 프로세스에서는** core 파일만 바꾸면 핫리로드된다. 그러나 관측된 기존 stdio 프로세스들은 core 파일 생성보다 먼저 시작됐으므로 최소 1회 재접속/재시작 없이는 이 수정을 얻을 수 없다.
3. `devin_sub_mcp.py`는 이미 worker-module delegation을 사용해 `devin_sub.py` 로직을 매 호출 늦게 해석하지만, wrapper의 coercion/compaction/wait/schema와 `_fresh_attr` 자체는 여전히 고정 bytecode이며 full-file reread, race, interface 미검증, dependency 캐시 잔여 위험이 있다.

## 범위·재사용 기준선

- 본 감사는 읽기 전용이다. `main/java`, `scripts/*.py`, config, `~/.gemini`를 수정하지 않았고 Gradle, 서버 재시작, provider/유료 API 호출, 비밀파일 열람은 모두 `NOT_RUN`이다: `var/agy-context-opt-20261206/d09-mcp-hot-reload-and-schema-sync/summary.json:5-12`, `:560-565`.
- 캠페인 지시대로 640개 brain 디렉터리를 재스캔하지 않고 고정 사실을 재사용했다. RC-4는 “`_refresh_modules()`가 helper는 reload하지만 `__main__` tool function은 시작 bytecode에 고정돼, live `commander:` pulse가 갱신된 디스크 소스에도 stale `commander-requires-codex-owner`를 반환했다”고 기록돼 있다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:23`.
- 최종 캠페인 보고도 같은 경계를 명시한다: 이미 기동된 stdio MCP는 구 엔트리포인트를 유지하고, 1회 재기동 후에만 core 핫리로드가 적용된다: `docs/ops/agy-context-opt-20261206/REPORT.md:95`.
- 선행 d09는 `agy_fleet` 이중 등록, 10/10 중복 도구명, `agy_fleet_evidence_batch`의 host cache schema 불일치(`parameters:null`)를 확인했다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:31-35`. 또한 `devin_sub`의 213KB full-source reread 비용을 확인했다: 같은 파일 `:43-46`.
- 입력 파일 해시/크기는 `summary.json:13-46`에 있다. 현재 `scripts/agy_fleet_mcp.py`는 SHA-256 `067ac4a42b5236fe606c5ac87e5c2cfec1c4231acd8af6ab90498d279bf0ffe0`, `devin_sub_mcp.py`는 `69bfd25769101586b5c6775d061824679b1d7b3d95d94f4d394de80bfabe38d1`이다.

## 실행·산출물

- 생성 명령: `python -B var/agy-context-opt-20261206/d09-mcp-hot-reload-and-schema-sync/build_summary.py` -> exit `0`.
- 검증 명령: JSON parse -> exit `0`, `json_parse=ok`, `agy_handlers=10`, `devin_handlers=10`; summary SHA-256 `d10a4d433784f0cb2c94cb5d9ca993d1748f76daf6fb3c53e2c5dd7622c3ba55`.
- 기계판 handler staleness map: `var/agy-context-opt-20261206/d09-mcp-hot-reload-and-schema-sync/summary.json:213-372` (`agy_fleet` 10개), `:399-518` (`devin_sub` 10개).
- 프로세스 관측 명령: `Get-CimInstance Win32_Process`에서 `agy_fleet_mcp.py`/`devin_sub_mcp.py` 필터 -> exit `0`; 요약은 `summary.json:65-124`에 기록했다.

## 라이브 프로세스 관측

관측된 `agy_fleet_mcp.py` 프로세스 쌍은 `2026-12-05 16:48:54`, `16:49:47`, `16:49:48`, `16:53:13`에 시작됐다. 반면 현재 `agy_fleet_mcp.py` mtime은 `2026-12-06 16:13:00`, `agy_fleet_mcp_core.py` 생성/수정 시각은 `2026-12-06 15:48:36`이다: `summary.json:64-124`. 즉 이 프로세스들은 hot-swappable core 파일이 생기기 전에 시작됐고, 현재 façade를 소급 탑재할 방법이 없다. 이 감사는 읽기 전용이라 재시작하지 않았다.

`devin_sub_mcp.py` 프로세스도 같은 날짜에 오래 살아 있지만, wrapper mtime(`2026-12-04 18:06:50`)과 worker mtime(`2026-12-05 11:22:17`)은 관측된 프로세스 시작보다 빠르다. 따라서 현재 시점의 장시성 위험은 “이미 새 worker를 읽었는가”보다 “앞으로 wrapper/dependency/schema가 바뀔 때 무엇이 고정되는가”로 해석해야 한다: `summary.json:90-124`.

## 왜 `_refresh_modules()`가 `__main__` handler를 stale하게 남기는가

1. **등록은 시작 시 1회다.** `mcp = FastMCP("agy_fleet")`는 `scripts/agy_fleet_mcp.py:53`에서 만들어진다. `_register_tool`은 SDK v2 worker가 있으면 startup `handler`를 closure로 붙잡는 `invoke`를 등록하고(`:60-70`), 없으면 원래 function object를 그대로 등록한다. 모든 `agy_*` tool은 모듈 초기 실행 중 `:257-804`에서 정의된다.
2. **Python function/code object는 immutable에 가깝다.** 파일을 나중에 편집해도 이미 만들어진 함수 객체의 bytecode, default argument, type annotation, docstring이 바뀌지 않는다. `_refresh_modules()`가 global `mcp_core`를 새 모듈로 바꾸면 기존 bytecode가 `mcp_core.xxx`를 조회할 때만 새 구현을 만난다. 반대로 handler 안의 `if` 분기, 문자열, 반복문, argument assembly는 그대로다.
3. **`__main__`을 in-place reload해도 해결이 안 된다.** reload가 모듈을 재실행하면 FastMCP 객체, ThreadPoolExecutor, import, tool registration까지 다시 실행돼 상태를 초기화하거나 중복 등록/요청 중 붕괴 위험을 만든다. 무엇보다 host/registry가 이미 붙잡은 old closure/function object는 새 객체로 자동 교체되지 않는다. 따라서 현재 설계가 `__main__`을 건드리지 않는 것 자체는 타당하다. 문제는 그 안에 mutable policy가 남아 있다는 점이다.
4. **현재 reload 대상은 제한적이다.** `_refresh_modules()`는 `coord`, `progress`, `rebalancer`, `pkt`를 mtime 비교 후 `importlib.reload`하고(`scripts/agy_fleet_mcp.py:95-109`), core만 SHA-256 비교·candidate compile/exec·인터페이스 검증·atomic swap한다(`:111-137`).
5. **안전성도 부분적이다.** core는 validation 후 swap하지만 helper 4개는 unvalidated in-place reload라서 half-written/syntax-error 파일이 structured HOLD 대신 호출 예외가 될 수 있다. 단일 tool worker도 `AWX_MCP_SDK_V2_PATH`가 있을 때만 존재한다: `scripts/agy_fleet_mcp.py:40-46`, `:57-70`.

## `agy_fleet` handler staleness map 요약

상세 기계판은 `summary.json:213-372`다.

| tool | freshness 판정 | fresh하게 되는 것 | stale로 남는 것 |
| --- | --- | --- | --- |
| `agy_turn_cockpit` (`scripts/agy_fleet_mcp.py:258`) | PARTIAL_CORE_DELEGATION | `continuity:`는 hot core로 위임(`:260-263`) | campaign/eye 분기, 예산 trim, subprocess 인자, schema |
| `agy_batch_slice` (`:304`) | FROZEN_MAIN_SUBPROCESS_FRESH | `codex_batch_exec.py` subprocess는 디스크 최신본 실행 | list coercion, budget bound, schema |
| `agy_fleet_validate` (`:342`) | FROZEN_MAIN_SUBPROCESS_FRESH | orchestrator validate subprocess | plan 경로/CLI 인자/coordinator digest/schema |
| `agy_fleet_launch` (`:367`) | PARTIAL_HELPER_RELOAD_FROZEN_CONTROL_FLOW | orchestrate subprocess, reloaded `progress`, core 오류 시 mutation HOLD(`:384-386`) | owner/handoff decision tree(`:388-448`), manifest-plan 검사, fallback policy, schema |
| `agy_fleet_pulse` (`:504`) | PARTIAL_CORE_DELEGATION_WITH_DEPENDENCY_GAPS | commander/sentinel 핵심 규칙은 core 위임(`:535-540`) | selector/cursor 분기, legacy compaction, supervisor helper/eye/campaign dependency cache, schema |
| `agy_fleet_rebalance` (`:566`) | FROZEN_MAIN_ONE_UNVALIDATED_WORKER_RELOAD | `rebalancer`는 매번 reload(`:580`) | option clamp/path 검사, reload 실패 semantics, schema |
| `agy_fleet_evidence` (`:593`) | FROZEN_MAIN_NO_REFRESH | 다른 tool이 먼저 `_refresh_modules()`를 호출했을 때만 간접 | `_fleet_evidence` 전체, `ds`/packet freshness, redaction/projection/schema |
| `agy_fleet_evidence_batch` (`:715`) | FROZEN_MAIN_NO_REFRESH | 없음(간접만 가능) | batch status/resumeHash/compaction, `ds` 초기 import, schema |
| `agy_fleet_sol_packet` (`:758`) | FROZEN_MAIN_ALIAS_NO_REFRESH | 없음 | evidence_batch alias와 그 하부 전체 |
| `agy_fleet_finalize` (`:764`) | PARTIAL_HELPER_RELOAD_FROZEN_CONTROL_FLOW | orchestrate subprocess, core 오류 시 mutation HOLD(`:772-774`) | continuation/verify option 분기, coordinator merge, schema |

## `commander` stale 오류와 worker-module delegation의 관계

- 과거 stale 사유는 commander 판정이 startup `__main__` helper bytecode에 있었기 때문이다. 지금 `_commander_digest`는 `return mcp_core.commander_digest(...)` 한 줄 위임이다: `scripts/agy_fleet_mcp.py:482-484`.
- 실제 owner/status/nextAction 정책은 hot-reload 대상인 `agy_fleet_mcp_core.commander_digest`에 있다: `scripts/agy_fleet_mcp_core.py:57-112`. 현재 소스는 owner로 `codex`와 `agy`를 모두 허용한다(`:59-61`).
- core 모듈은 “side-effect-free module”로 분리됐다고 명시돼 있고(`scripts/agy_fleet_mcp_core.py:1-5`), `_refresh_modules()`는 파일 SHA-256이 바뀌면 candidate를 만들고 필요한 callable 3개를 검증한 뒤 `sys.modules`와 global을 바꾼다: `scripts/agy_fleet_mcp.py:118-137`.
- 이 구조에서는 기존 handler bytecode가 변하지 않아도 `mcp_core` global lookup이 새 모듈을 가리키므로 core 범위 정책은 fresh해진다. syntax error면 읽기는 last-known-good로 유지하고 mutation은 HOLD다: `scripts/agy_fleet_mcp.py:130-133`, `:384-386`, `:772-774`; 회귀 테스트는 `scripts/test_agy_context_sentinel.py:464-498`, exact-byte 복구는 `:728-731`에 있다.
- 남은 dependency gap도 있다. core가 내부에서 import하는 `agy_context_sentinel`(`scripts/agy_fleet_mcp_core.py:33`, `:119`), pulse가 import하는 `project_progress_manifest_digest`(`scripts/agy_fleet_mcp.py:537-538`), eye/campaign helper(`:219`, `:251`)는 `_refresh_modules`의 stamp 대상이 아니라 `sys.modules` 캐시에 남을 수 있다.

## `devin_sub_mcp.py`의 worker-module delegation 감사

`devin_sub` 쪽은 이미 올바른 방향의 delegation이다. `_fresh_attr`가 `devin_sub.py` 전체 bytes를 읽어 SHA-256을 만들고, 새 `types.ModuleType`에 compile/exec한 뒤 `ds`를 교체한다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py:43-63`. `_bridge_call`은 매 호출 `_fresh_attr(name)`로 worker attribute를 늦게 해석한다: 같은 파일 `:66-70`. 따라서 `delegate`(`devin_sub.py:2708`), `batch_status`(`:3547`), `result`(`:3628`), `verify`(`:3698`) 같은 worker 로직은 startup function object에 묶이지 않는다.

그러나 네 가지 잔여 위험이 있다.

1. **성능**: 모든 bridge call이 213,630B `devin_sub.py`를 다시 읽는다. 선행 d09는 20건 batch에서 약 4.27MB source reread를 측정했다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:45-46`.
2. **race**: read/hash는 `_stamp_lock` 밖에서 하고 swap만 lock 안에서 한다. 연속 버전을 읽은 두 read-only worker가 역순으로 lock에 들어가면 오래된 snapshot으로 회귀할 수 있다: `devin_sub_mcp.py:49-59`.
3. **interface 미검증**: compile/exec 성공만으로 swap하고 필수 callable(`delegate`, `batch_status`, `result`, `verify`)을 검증하지 않는다. syntactically valid하지만 interface가 깨진 worker는 swap 후 `getattr`에서 실패한다: `devin_sub_mcp.py:55-63`.
4. **dependency/adapter/schema 고정**: `devin_sub.py`는 `provider_fallback`을 import하지만(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:39`) 재실행만으로 dependency가 refresh되지는 않는다. 또 wrapper의 `_coerce_*`, `_compact_*`, `_wait_for_runs`, `_RUN_ROW_KEYS`, `_MAX_WAIT_SEC`, schema/docstring, `_fresh_attr` 자체는 모두 startup bytecode다. 상세 tool map은 `summary.json:399-518`에 있다.

## schema sync 판정

hot reload는 **behavior sync**다. host가 연결 시점에 discovery한 tool 이름/parameter schema/docstring은 `_refresh_modules()`로 바꿀 수 없다. 선행 d09의 `agy_fleet_evidence_batch` cache 불일치(`parameters:null`)는 이것이 코드만의 문제가 아니라 host cache/registration 문제임을 보여준다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:31-35`.

따라서 안전한 운영 기준은 다음과 같다.

1. tool 이름과 typed signature는 가능한 한 고정한다.
2. mutable policy는 worker module로 옮기고 versioned result field로 관측 가능하게 한다.
3. schema 자체를 바꾸거나 tool를 추가/삭제하면 host reconnect/process restart를 배포 절차로 명시한다.
4. 이중 등록을 단일화해 host가 어떤 registration/schema를 선택하는지 ambiguity를 없앤다.

## 권고 우선순위

1. **즉시 운영 조치(별도 승인/실행):** 기존 long-lived stdio MCP를 1회 reconnect/restart해 현재 thin-core façade를 탑재한다. 이번 감사에서는 실행하지 않았다.
2. **`agy_fleet` 남은 policy 이동:** launch owner/handoff 결정, pulse selector/cursor plumbing, evidence projection을 worker module 또는 fresh subprocess entry point로 옮긴다. schema는 바꾸지 않는다.
3. **dependency manifest 추가:** `agy_context_sentinel`, `devin_fleet_supervisor_helper`, `agy_continuous_engine`, eye query, `devin_sub`까지 stamp/한다. in-place reload는 candidate validation + atomic swap으로 바꾼다.
4. **`devin_sub` wrapper hardening:** mtime/size cache, lock 내부 재-stat, 필수 interface 검증, dependency stamping을 추가한다. compaction/coercion adapter도 worker 또는 명시 version으로 옮긴다.
5. **registration 단일화:** `agy_fleet` 전역/플러그인 중복 등록을 하나로 정리하고 schema 변경 배포 시 host cache refresh를 검증한다.

## NOT_RUN

- live MCP tool invocation: NOT_RUN(queue/manifest를 전진시킬 수 있어 읽기 전용 감사 범위 밖).
- MCP process restart/reconnect: NOT_RUN(브리프가 금지한 runtime 변경; 필요 조치로만 기록).
- Gradle/test suite: NOT_RUN(분석 전용 브리프; 기존 테스트 앵커만 인용).
- provider/유료 외부 API: NOT_RUN(브리프 금지).
