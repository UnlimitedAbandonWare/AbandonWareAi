**5개 Antigravity 세션은 목표·우선순위·수락 기준을 지휘하고, 등록·시작 배분은 기존 dispatcher 한 경로에서 집행하는 설계를 권장합니다.** 먼저 세션 식별을 끝까지 전달하고 MCP 등록을 하나로 정리합니다. Supervisor 공정 배분은 기본 OFF를 유지합니다. 워커 14개 PASS와 별개로 SOL-5는 세 차례 REJECT했고, 실시간 3·4·5세션 수락은 **NOT_RUN**입니다. `REPORT.md:148–166`, `sol-05-final{,-round2,-round3}.launch.log:4`, `devin_fleet_supervisor_helper.py:1040–1042`

## 1. 지휘 판단과 공유 상태의 충돌

| 경계 | 확인한 충돌과 권장 책임 |
|---|---|
| **세션 지휘 ↔ 훅** | `agy_continuous_engine`이 캠페인 intent·revision·SOL-5 수락을 관리하는데 훅도 `yield to Codex`와 수락 소유권을 주입합니다. d10의 한 transcript에서 yield 183회가 관측됐고, 12세션 표본에도 반복이 있습니다. 훅은 manifest 소유권을 읽어 한 번 안내하고, `AUTO_TRIGGER`는 `resolve_ask`/`resolve` 계약을 맞춰 추천만 반환하게 합니다. `agy_continuous_engine.py:1592–1605,1741–1773`, `agy_fleet_hook.py:223–227,282–295`, `awx_auto_trigger_engine.py:442–451`, `demo1_vibe_skill_router.py:782`, `d10:40–57`, `session_trace_corpus.json:2,23–42` |
| **Supervisor·Commander ↔ Dispatcher** | Supervisor의 `ACTIVE`는 등록 영수증만으로도 설정됩니다. Commander SQLite는 별도로 `RESERVED/RUNNING`과 headroom을 검사합니다. 이 상태는 같은 작업의 진행 기록으로 연결하고, 전역 배분은 native 예약에서 한 번 집행합니다. 3차 REJECT 이후 동명 wave 식별은 캠페인 경로를 포함하지만, 실행 수 미관측 시 `inflight` 대체와 epoch별 독립 배정은 남아 있습니다. `devin_fleet_progress.py:1318–1337`, `commander_state.py:725–757`, `devin_fleet_supervisor_helper.py:1198–1215,1259–1287`, `sol-05-final-round3.launch.log:10–20` |
| **Agent Eye ↔ 입장 판단** | d12에서 일반 조회는 snapshot을 공유했고, 동시 강제 갱신은 5회 직렬 수집됐습니다. `compact=false`가 강제 조회를 유발하는 경로를 분리하고, Eye는 TTL·seq가 붙은 관측으로 사용합니다. 시작 예약은 dispatcher에서 대조합니다. d09의 중복 stdio도 같은 공유 원장을 호출합니다. `agy_fleet_mcp.py:493–501`, `snapshot_bus.py:244–258,323–356`, `d12:27–38,64–66`, `d09:35,48–58` |
| **Coordinator ↔ 캠페인·Intent** | d13 격리 100건 중 88건이 `state-lock-busy`였고 파일 lost update는 0이었으나, stale 재바인딩·무펜스 반납을 재현했습니다. Coordinator에 claim·verify·포트 권한을 두고 bind/release에는 generation·acquiredAt·run ID를 요구합니다. Intent와 `know`는 충돌 예고와 근거 탐색에 사용합니다. `central_exec_coordinator.py:494–528,587–613,725–745,1082–1087`, `intent.py:126–130,237`, `know.py:11–19`, `d13:71–77,93–102` |

## 2. 두 격리 패치안

**A. Dispatcher 세션 식별.** 단건과 fleet가 같은 renderer를 거쳐 `- owner: codex-sub` 및 `PASTE_DEVIN_codexsub-*`로 수렴합니다. Watch의 owner 정규식은 `- ` 접두사를 받지 않아 이 brief에서는 파일명 `codexsub`로 폴백합니다. fleet가 실제 타는 `devin_sub → -Brief` 경로는 우선순위·복구·등록 시각으로 정렬하므로 헤더만 바꿔도 배분은 그대로입니다. `devin_sub.py:429–446,1022–1039,1976–1987`, `devin_dispatch.ps1:4051–4067`, `d05:3–6`

- **등록.** `logicalOwner`는 신뢰된 로컬 등록의 배분 그룹, `orchestrationSession`은 그 그룹 내 지휘 세션의 불투명 ID로 정의합니다. Fleet은 wave 생성 때, 단건은 등록 어댑터에서 같은 값을 붙이고 미바인딩 레거시는 공용 묶음으로 둡니다. 기존 `orchestrationSession`은 24자리 hex 검증과 `grok-session:`의 20건 누적 제한에도 쓰이므로, 신규 식별을 그 제한에 자동 연결하지 않습니다. 작업 권한은 기존 `access`·claim·preimage, 공급자 권한은 native 정책이 집행합니다. `devin_offload_cli.py:146–151,324–342`, `devin_sub.py:2769–2777,2847–2852,2878–2899`
- **실행→완료.** `sub-run.json →` 구조화된 dispatcher 인자 `→` 예약·`meta.json →` exact-ID 완료/status에 두 필드를 보존합니다. 기존 run의 등록자는 불변으로 두고, 다른 세션의 동일 작업은 기존 exact-ID·workIdentity로 회수합니다. 기존 큐 잠금 안에서 배분하고 `PENDING`, 시작 예약, PID 확인 실행을 각각 집계합니다. 격리 수락은 `15 외부 실행 + 5 미시작 → 신규 0`, 동명 wave 분리, 마지막 한 슬롯 경쟁, 단건·fleet 완료 필드 일치입니다. 타 세션의 `refresh_strategy=bool(ok)`는 보존합니다. `devin_sub.py:2790–2808,2885–2904`, `devin_dispatch.ps1:3291–3298,3334–3343,3371`, `devin_sub_mcp.py:37–40`, `devin_fleet_supervisor_helper.py:755–762,1259–1287`, `sol-05-final-round3.launch.log:10–20`

**B. MCP 등록과 반복 해시.** 전역과 플러그인이 동일한 `agy_fleet_mcp.py`를 실행합니다. d09에서 공통 도구명 10개가 확인됐고, 현재 캐시의 `agy_fleet_evidence_batch`는 전역이 `run_ids` 필수·`cap_bytes` 선택, 플러그인은 `parameters:null`입니다. 구현에는 두 인자가 선언돼 있습니다. 캐시가 갈라진 시점과 호스트의 선택 우선순위는 **NOT_RUN**입니다. `~/.gemini/config/mcp_config.json:10–15`, `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:3–8`, `agy_fleet_mcp.py:699`, `양쪽 agy_fleet_evidence_batch.json:1`, `d09:25–35,88`

- **등록 정리.** 격리 stdio에서 `initialize → initialized → tools/list`로 스키마를 확인합니다. 전역 typed 등록을 우선 유지하고 플러그인의 **MCP 항목만** 비활성화하는 안을 선택합니다. 적용 승인 후 해당 설정을 백업하고, 진행 중 run ID를 기록한 뒤 사용자 공식 Desktop 재연결로 도구 한 세트·typed schema·기존 영수증 조회를 확인합니다. 실패 시 설정 한 건을 복원합니다. 전역/플러그인 설정 변경, 캐시 조작, 활성 세션 재연결은 각각 이 읽기 전용 분석 밖의 별도 승인 범위입니다. `d09:83–95`, `mcp_servers.md:19–22,77–83`, `mcp_lifecycle.txt:1`, `AGENTS.md:120–125`
- **해시 비용.** `_fresh_attr`는 매 bridge 호출에서 **`devin_sub.py` 213,630바이트**를 통째로 읽고 SHA-256을 계산합니다. stamp lock은 변경 시 컴파일 교체만 보호합니다. 결과 배치는 ID별 bridge를 호출하고 `result()`는 reconcile까지 수행할 수 있습니다. 첫 패치는 배치당 검증된 모듈 스냅샷 하나와 기존 passive `batch_result()`를 사용합니다. 배치 내부 일관성·다음 호출 갱신·잘못된 소스의 fail-closed를 확인한 뒤, 파일 메타데이터 캐시 최적화는 별도로 평가합니다. `devin_sub_mcp.py:43–70,325–350`, `devin_sub.py:3628–3635,3659–3664`, `d09:45–46,81–87`

## 3. 외부 원리의 채택 판단

- **Kubernetes APF**의 nominal shares와 제한된 대여·차용은 채택합니다. 유휴 몫은 빌려주고 반환은 다음 빈 슬롯에서 처리합니다. APF의 우선순위 수준별 seats·shuffle sharding은 기각합니다. 현재 병목은 snapshot별 배정 경쟁이므로 기존 dispatcher에서 예약을 한 번 확정하는 데 집중합니다. `ext_docs/k8s_apf.txt:1`, `devin_fleet_supervisor_helper.py:1074–1100,1259–1291`
- **MCP Lifecycle**의 연결별 초기화·capability 협상·정상 종료를 채택합니다. 같은 명령을 가리키는 두 등록은 별개의 stdio 연결이 될 수 있으므로, 재연결 뒤 실제 `tools/list`를 수락 증거로 삼습니다. `ext_docs/mcp_lifecycle.txt:1`, `agy_fleet_mcp.py:779`, `d09:19–35`
- **Google SRE Overload**의 중요도별 선제 감속을 채택합니다. 현행 CPU/RAM·회복·provider gate는 유지하고, 저우선순위 등록과 강제 폴링부터 늦춥니다. 429 재시도와 별도 adaptive-throttling 제어기는 기각합니다. 격리 패치·재연결·성능 개선폭은 **NOT_RUN**입니다. `ext_docs/sre_overload.txt:1`, `devin_sub.py:1972–2005`, `devin_fleet_progress.py:1811–1827`, `AGENTS.md:127`

LOOP_CHECKS: 3/3

