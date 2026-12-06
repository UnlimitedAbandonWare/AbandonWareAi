# d09 MCP tool surface / latency inventory (2026-12-06)

## 결론 (3줄)

`agy_fleet`는 같은 구현체를 가리키는 전역 등록과 플러그인 등록이 함께 활성화되어 Antigravity 캐시에 같은 10개 도구명이 중복 노출됐다.
`devin_sub` 도구명은 중복이 없지만 큐·ledger·active index·manifest/verify lock이 많고, 대규모 run 저장소와 반복 source reread가 5세션 동시 호출 지연을 키운다.
권고는 `agy_fleet` 등록 **combine**(단일 등록 원천만 유지), `devin_sub` 읽기 경로 **patch**, 공식 Antigravity MCP catalog 재확인은 **needs-evidence**이다.

## 범위와 방법

- 캠페인 고정 사실만 재사용했다. 기준선 재계산, MCP 실호출, Gradle, 서버 재기동, provider 호출, 비밀파일 열람은 하지 않았다.
- 조사 루트는 `.agents/plugins`, `C:\Users\nninn\.gemini\antigravity\mcp`, `C:\Users\nninn\.gemini\config\mcp_config.json`, `scripts/agy_fleet_mcp.py`, `C:\Users\nninn\grokbot-tools\devin-sub\devin_sub_mcp.py`, `devin_sub.py`다.
- Antigravity 문서상 전역 MCP는 `~/.gemini/config/mcp_config.json`, 플러그인 MCP는 활성 플러그인의 `mcp_config.json`이다(`C:/Users/nninn/.gemini/antigravity/builtin/skills/agy-customizations/docs/mcp_servers.md:19-22`); 연결 후 도구 discovery/injection/execution이 일어난다(`같은 파일:77-83`).

## 서버 소스와 등록 인벤토리

| 서버/캐시명 | 등록 | 실제 실행 소스 | 증거 |
| --- | --- | --- | --- |
| `devin_sub` | 전역 `C:/Users/nninn/.gemini/config/mcp_config.json:3-8` | `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py` | MCP 객체 `devin_sub` 생성 `devin_sub_mcp.py:24`, 실제 로직 import `devin_sub_mcp.py:14-15` |
| `agy_fleet` | 전역 `C:/Users/nninn/.gemini/config/mcp_config.json:10-15` | `scripts/agy_fleet_mcp.py` | MCP 객체 `agy_fleet` 생성 `scripts/agy_fleet_mcp.py:52` |
| `demo1-agy-fleet-orchestrator_agy_fleet` | 플러그인 `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:3-8` | 같은 `scripts/agy_fleet_mcp.py` | 플러그인 활성 `.agents/plugins/demo1-agy-fleet-orchestrator/plugin.json:6` |

실행 해시(읽기 전용 관찰): `scripts/agy_fleet_mcp.py` SHA256 `c6e8bd55843ad51008f5f4167de7c34ca95edff7d3080fc5cec13d32402278b7`, `devin_sub_mcp.py` SHA256 `69bfd25769101586b5c6775d061824679b1d7b3d95d94f4d394de80bfabe38d1`.

## 중복 도구 매트릭스 요약

상세 기계판: `var/agy5-parallel-poc/d09-mcp-tool-surface-latency/duplicate-tool-matrix.json`.

| 도구군 | 결과 |
| --- | --- |
| `agy_fleet` vs `demo1-agy-fleet-orchestrator_agy_fleet` | 10/10 같은 도구명: `agy_batch_slice`, `agy_fleet_evidence`, `agy_fleet_evidence_batch`, `agy_fleet_finalize`, `agy_fleet_launch`, `agy_fleet_pulse`, `agy_fleet_rebalance`, `agy_fleet_sol_packet`, `agy_fleet_validate`, `agy_turn_cockpit` |
| byte 수준 스키마 | 9/10 완전 동일. `agy_fleet_evidence_batch`만 다름: 전역 캐시는 typed parameters, 플러그인 캐시는 `parameters:null` (`C:/Users/nninn/.gemini/antigravity/mcp/agy_fleet/agy_fleet_evidence_batch.json:1`, `C:/Users/nninn/.gemini/antigravity/mcp/demo1-agy-fleet-orchestrator_agy_fleet/agy_fleet_evidence_batch.json:1`) |
| `devin_sub`와의 이름 충돌 | 없음. `devin_sub`는 `delegate_to_devin`, template/status/wait/result/verify 및 batch 도구 10개다 |

라이브 증거: `Get-CimInstance Win32_Process` 필터( exit 0 )에서 Antigravity `language_server.exe` pid 15832 아래 `agy_fleet` shim 2개(pid 31284/22488, 각 child 1316/20964)와 `devin_sub` shim 1개(pid 20216, child 23756)가 동시에 있었다. 즉 중복은 설정 파일만의 문제가 아니라 현재 프로세스 표면에도 나타난다.

## 호출 비용과 공유 상태/lock 요약

상세 기계판: `var/agy5-parallel-poc/d09-mcp-tool-surface-latency/shared-state-locks.json`.

### 공통 구조

- `agy_fleet`는 `_run_script`가 매 호출마다 `sys.executable -B scripts/<tool>.py`를 spawn한다(`scripts/agy_fleet_mcp.py:106-121`). cockpit/slice/validate/launch/finalize가 이 경로를 쓴다(`scripts/agy_fleet_mcp.py:218-310`, `323-420`, `747-774`).
- pulse/rebalance/evidence는 대체로 in-process지만 manifest, devin-sub record, Agent Eye, result 파일을 읽는다(`scripts/agy_fleet_mcp.py:489-635`).
- `devin_sub` wrapper는 mutation worker 1개와 read-only worker 4개를 두지만(`devin_sub_mcp.py:24-31`) 이는 프로세스 안 직렬화일 뿐이다. 5개 세션/프로세스 간 직렬화는 파일 lock에 의존한다.
- `devin_sub` wrapper는 bridge call마다 `devin_sub.py` 전체를 읽고 SHA256을 계산한다(`devin_sub_mcp.py:43-70`). 현재 `devin_sub.py`는 213,630 bytes다. `devin_sub_results_batch`는 run마다 `result()`를 호출하므로 20건이면 source reread만 약 4.27MB다(`devin_sub_mcp.py:325-350`).

### 주요 공유 상태와 lock

| 공유 상태 | lock/동시성 | 근거 |
| --- | --- | --- |
| `var/central-coord/state.json` | `state.lock` byte-range mutex, writer는 atomic replace | `scripts/central_exec_coordinator.py:236-245`, `263-285`, `300-319` |
| Agent Eye snapshot/history | thread lock + OS singleflight `snapshot.lock`; refresh 시 snapshot/history write | `scripts/orch/eye/snapshot_bus.py:39-55`, `57-102`, `318-342` |
| progress fleet manifest | `<manifest>.lock` 안에서 tick, handoff는 `<manifest>.supervisor` mutex | `scripts/devin_fleet_progress.py:1628-1631`, `1915-1928`, `1960-1967` |
| legacy rebalance apply | apply일 때만 같은 manifest lock; merge는 `write_text` direct write | `scripts/devin_fleet_rebalancer.py:1353-1368`, `1285-1310` |
| devin-sub `ledger.json` | `ledger.json.lock` byte-range lock; delegate가 내부에서 ledger read/write | `devin_sub.py:140-152`, `2777-2784`, `2910-2919` |
| run record / active index | `sub-run.json.lock`, replica write, `active_index.json.lock` | `devin_sub.py:589-603`, `662-720` |
| queue mutation ticker | `tick.lock` byte0 sole mutation authority, byte1 startup serialization | `devin_sub.py:1579-1590`, `2100-2151`, `2184-2235` |
| verifier launch | run별 `verify-launch.lock`; brief/write/record update | `devin_sub.py:3698-3708`, `3793-3804`, `3840-3855` |

현재 규모 관찰(명령 exit 0): `run_dirs=14777`, `ledger.json=2,030,349 bytes`, `ledger_keys=16203`, `active_index_ids=261`. active index가 유효해도 많은 record를 hydrate하고, miss/stale이면 큰 runs 디렉터리 재스캔 위험이 있다(`devin_sub.py:696-720`).

## 도구별 5세션 경합 판단

| 도구 | 비용/상태 | 5세션 경합 |
| --- | --- | --- |
| `agy_turn_cockpit` | subprocess + coordinator read + optional eye refresh | eye/coordinator lock과 Python spawn 증가 |
| `agy_batch_slice` | bounded 파일 slice/hash subprocess | 공유 쓰기 없음, CPU/IO만 증가 |
| `agy_fleet_validate` | orchestrate validate subprocess + coordinator | 읽기 위주지만 subprocess 중복 |
| `agy_fleet_launch` | manifest/central claim/devin-sub registration/supervisor | 최고 위험. manifest/ledger/tick lock 대기와 중복 spawn |
| `agy_fleet_pulse` | manifest + exact status/eye 읽기 | 읽기 amplification; eye refresh 시 singleflight |
| `agy_fleet_rebalance` | apply 시 verify/respawn/manifest write | apply는 lock되지만 읽기/쓰기 interleave 가능 |
| `agy_fleet_evidence*`/`sol_packet` | run status + result/telemetry packet | lock은 적지만 20건 batch read amplification |
| `agy_fleet_finalize` | finalize subprocess + coordinator/verification | 같은 manifest 동시 finalize는 외부 직렬화 필요 |
| `delegate_to_devin`/`delegate_batch` | allowed file 전체 hash + ledger/record/index/tick write | ledger/tick lock에 강하게 직렬; spec 동일하면 dedupe되지만 lock 이후다 |
| `devin_sub_status` | pool/run_ids는 passive, 단일/no-arg는 tick 가능 | passive batch를 쓰지 않으면 queue mutation lock과 얽힘 |
| `devin_sub_wait*` | 최대 145초 server-side poll | long RPC + 반복 record read; batch wait가 safer |
| `devin_sub_result*` | tick/reconcile 가능 + result/verifier files | 읽기처럼 보여도 record/tick write 경합 가능 |
| `devin_sub_verify*` | verify lock + PowerShell/Codex spawn | 같은 run은 verify lock, 다른 run은 process fanout |

특히 `devin_sub_result`는 `tick(start=False)` 후 delivery를 reconcile하고(`devin_sub.py:3628-3635`), 변경 관찰 시 tick byte0를 잡아 `save_rec`까지 할 수 있다(`devin_sub.py:3428-3448`). 반면 `batch_status`는 exact IDs를 queue 진행 없이 읽는다고 명시돼 있다(`devin_sub.py:3547-3549`).

## 권고

1. **combine**: demo-1 Antigravity에서는 `agy_fleet` 등록 원천을 하나만 남긴다. 플러그인 skill/rules/hook이 필요하면 플러그인 등록을 남기고 전역 Antigravity 등록을 해당 세션에서 제외하거나, 반대로 전역만 남기고 플러그인 MCP를 끈다. 둘 동시는 유지하지 않는다.
2. **patch**: `devin_sub_mcp.py`의 `_fresh_attr`는 full-file reread 대신 mtime/size+hash cache로 바꾸고, `devin_sub_results_batch`는 passive `batch_result()` 경로(`devin_sub.py:3659-3664`)를 사용하거나 mutating/non-mutating 경로를 명확히 분리한다.
3. **patch**: poll loop은 single-run `status/result` 대신 `run_ids`/`pool` batch passive API를 기본으로 하고, terminal reconciliation만 단일 readback으로 제한한다.
4. **patch/needs-evidence**: `agy_fleet_evidence_batch`의 plugin cache `parameters:null`은 재연결/재생성 후에도 남는지 공식 MCP catalog에서 확인한다. 현재 정적 증거만으로는 host가 어느 registration을 우선 선택하는지 확정하지 못했다.
5. **keep**: `devin_sub` 자체는 고유 도구군이므로 retire 대상이 아니다. 다만 5세션 병행 시 delegate/verify/finalize는 owner별 lane으로 나누고 같은 manifest/run에 대한 apply/finalize/verify는 하나만 둔다.

## NOT_RUN

- live MCP tool invocation: inventory-only brief이며 queue mutation/provider 부작용을 피하기 위해 실행하지 않음.
- synthetic 5-session load test: shared queue를 실제로 오염시킬 수 있어 실행하지 않음.
- Gradle/server restart/provider call: brief에서 금지.
