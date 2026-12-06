**Candidate G.2 — Composable Execution Fabric은 설계 후보로 조건부 채택하고, 구현 묶음의 승격은 계속 보류해야 합니다.** Wave-1의 강점은 기존 실행 파츠를 재사용할 수 있다는 점입니다. 그러나 WP5-2/3/5에 남은 결함은 파츠를 더 연결할수록 종료 권한·세대·점유 상태의 불일치가 확대될 수 있음을 보여 줍니다. G.2의 우선순위는 연결 수를 늘리는 것이 아니라 **연결마다 권한과 증거가 보존되는 조건을 완성하는 것**입니다.

이번 산출물은 읽기 전용 설계·검토 결과입니다. 파일 수정·삭제, 서비스 제어, 에이전트 신규 배정은 수행하지 않았습니다. 현재 소스와 상속된 핵심 9개 SHA-12의 일치를 확인했고, 읽기 전용 소스 특성 검사 **15/15**, 관련 Python **14개 파일의 AST 파싱**을 확인했습니다. 이는 현행 코드의 구조와 결함 경계를 확인한 결과이며, G.2 구현이나 런타임 수락 결과가 아닙니다. Git 검사 도구가 `git-not-found`를 반환했으므로 브랜치·HEAD는 이번 실행에서 재확인하지 못했습니다.

**1. G에서 G.2로 바뀌어야 하는 판단**

Wave-1의 G는 JVM 수명주기, 포트 리스, 종료 검증, 샌드박스 할당의 접점을 결합하는 방향이었습니다. 기존 설계 자체도 통합 단위를 파일 개수가 아닌 호출·상태 계약으로 규정했습니다. `docs/ops/port-engine-redesign-20261205/sol01-architecture.md:21`

G.2는 이를 다음처럼 강화합니다.

| 판단 대상 | Wave-1에서 확보된 범위 | G.2에서 추가로 요구할 조건 |
|---|---|---|
| 파츠 재사용 | 각 도구의 개별 기능과 일부 격리 실험 | 생산자가 만든 증거를 소비자가 동일 대상·동일 세대로 해석 |
| 동적 할당 | 두 할당기의 잠금과 예약 상호 조회 | 할당 도메인, 손상 레코드, OS 리스너, 불명 소유권의 일관된 판정 |
| 프로세스 등록 | PID·포트·생성 시각 대조 | 발급 권한 검증과 관측 등록/종료 권한 분리 |
| 재시작 | 일부 요청 병합과 개별 워커 교체 | `start/stop/restart` 전체의 자원별 single-flight와 중단 복구 |
| freshness | 빌드·클래스·JVM·일부 live build ID 판정 | 산출물 재사용과 현재 실행 인스턴스 수락을 분리 |
| 프록시 교체 | 격리 Caddy·Spring 전환 관측 | 경로 CAS, 실제 데이터 경로 확인, 이전 세대 drain, 중단 후 readback |
| 완료 판정 | 도구별 성공·공통 검사 결과 | 필수 하위 영수증의 의미와 귀속을 검증한 개별 수락 |

SOL-05의 결론은 유지해야 합니다. **WP5-6·WP5-7·수정된 F06의 개별 수락을 WP5 전체 승격으로 확장할 수 없습니다.** WP5-2/3/5의 실패 경계는 현재 확인한 소스에도 남아 있습니다. `docs/ops/port-engine-redesign-20261205/sol05-verdict.md:99`, `docs/ops/port-engine-redesign-20261205/sol05-verdict.md:104`

G.2의 정의는 다음과 같습니다.

> **기존 소유 도구들이 자원별 Receipt + Lease + Generation + Scoped-Router 계약을 통해 실행 파츠를 연결·분리하는 구조. 실행 프로세스는 독립적으로 생존하고, 변경 명령만 소유권·세대·단계별 증거에 의해 제한한다.**

새 중앙 데몬은 필요하지 않습니다. 기존 CLI와 런처가 명령을 수행하고, 기존 저장소에 남긴 영수증을 다음 소유자가 검증하면 됩니다. `fixed_core`의 새 책임이나 새 상주 관리자를 전제로 하지 않습니다.

**2. 공통 계약: Receipt는 증거이고, Lease는 제한된 변경 권한이다**

현재 `register_bound()`는 호출자 제공 dict 또는 파일을 영수증으로 받고, PID·포트·생성 시각 대조 후 `killAllowed=True`를 기록합니다. 이 경로는 “그 프로세스가 존재한다”는 사실을 “호출자가 종료할 권한이 있다”는 결론으로 확장합니다. `scripts/agent_port_lease.py:1253`, `scripts/agent_port_lease.py:1269`, `scripts/agent_port_lease.py:1330`, `scripts/agent_port_lease.py:1348`

G.2에서는 다음 세 객체를 구분해야 합니다.

| 객체 | 의미 | 허용하지 않는 해석 |
|---|---|---|
| **Observation Receipt** | 특정 시점에 관측한 리스너·프로세스·HTTP·빌드 증거 | 존재 사실만으로 종료·전환 권한 생성 |
| **Mutation Request** | 특정 자원과 기대 상태에 대한 변경 요청 | `role="coordinator"` 같은 호출자 문자열만으로 승인 |
| **Owner Commit Receipt** | 기존 소유 도구가 권한·세대·실행 결과를 검증하고 확정한 결과 | `exit 0`, HTTP 200, 파일 존재만으로 최종 수락 |

아래는 **제안 스키마**입니다. 현행 도구가 이미 이 형식을 지원한다는 뜻이 아닙니다. 기존 payload는 유지하고 경계에서 공통 봉투로 감싸는 방식이 적합합니다.

| 필드 | 타입·필수 조건 | 검증 계약 |
|---|---|---|
| `schema` | 고정 문자열 `awx.execution-contract.v2` | 알 수 없는 버전은 변경 거부 |
| `kind` | `request / observation / commit` | 관측 영수증을 변경 권한으로 사용 금지 |
| `receiptId` | 비어 있지 않은 식별자 | 발급 후 불변 |
| `operationId` | 비어 있지 않은 식별자 | 동일 ID·동일 의도는 기존 결과 반환, 동일 ID·다른 의도는 충돌 |
| `intentHash` | 정규화된 변경 의도의 SHA-256 | 대상·동작·산출물·기대 세대 포함 |
| `parentReceipts` | `{receiptId, sha256, ref}` 배열 | 참조 경로의 경계와 내용 해시 검증 |
| `scope` | `{rootKey, allocationDomain, resourceKey, allowedActions}` | 경로·포트·서비스 범위를 소비자가 독립 검증 |
| `issuer` | `{ownerTool, ownerRunId}` | 식별 정보이며, 자체로 권한 증거가 아님 |
| `expected` | `{leaseId, epoch, generation, revision}` 또는 명시적 `absent` | 변경 요청에서 생략 불가 |
| `binding` | `{leaseId, owner, session, epoch, generation, revision}` | 소유 도구가 현재 상태와 대조 |
| `process` | 필요 시 `{pid, creationTime, exeIdentity, commandHash}` | PID 단독 식별 금지, 원문 명령 비노출 |
| `artifact` | 필요 시 `{sha256, buildId, inputFingerprint, inputManifestHash}` | 실행 대상과 빌드 대상의 결합 확인 |
| `phase` | 아래 단계 중 하나 | 선행 단계와 자원 귀속 검증 |
| `result` | `{status, reasonCode, proofLevel}` | `PASS / FAIL / HOLD / NOT_RUN`, 증거 수준 명시 |
| `payload` | 기존 도구의 원래 결과 | 기존 스키마와 의미를 보존 |

`proofLevel`은 최소 `source / synthetic / isolated-runtime / product-runtime`을 구분해야 합니다. 격리 fixture 영수증이 제품 RAG·MCP·SSE 수락을 대신할 수 없습니다.

원문 명령·환경·토큰을 봉투에 넣지 않습니다. 특히 현재 런처 분류기의 `SECRETISH`는 `Bearer`와 `key=value`·`key:value` 형태 중심이므로, 공백 구분 비밀 플래그를 안전하게 처리하기 전에는 명령 문자열을 공통 영수증으로 전파하면 안 됩니다. `scripts/runtime_launcher_classify.py:34`

**권한 판정의 한계도 명시해야 합니다.** 영수증 해시는 무결성을 확인할 뿐 발급자를 인증하지 않습니다. 동일 Windows 사용자 권한으로 실행되고 동일 저장소를 자유롭게 수정하는 악성 프로세스까지 방어하려면 별도의 OS 보안 경계가 필요합니다. G.2는 그 보안 경계를 새로 만들었다고 주장해서는 안 됩니다. 현재 범위에서는 승인된 소유 런처의 실행 기록·현재 프로세스 신원·저장소 경계를 결합하고, 출처가 불명한 외부 등록은 **관측 전용, 종료 권한 없음**으로 제한하는 것이 안전합니다.

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 공통 봉투가 도구별 payload를 보존하면서 대상·세대·증거 수준을 연결하므로 기존 산출물 재사용이 쉬워집니다. |
| **부정 관점** | 호출자가 봉투 전체를 위조할 수 있다면 형식 통일은 권한 세탁을 더 쉽게 만듭니다. 소비자는 발급자 문자열 대신 기존 소유 경로와 실행 증거를 검증해야 합니다. |
| **역발상 관점** | 단일 런처 내부에서 끝나는 작업은 기존 영수증만으로 충분할 수 있습니다. 공통 봉투는 소유자가 바뀌는 경계에 우선 적용하는 편이 비용과 회귀 범위가 작습니다. |

**3. Generation·Revision·Single-flight의 정확한 역할**

세대 하나로 모든 경합을 해결할 수는 없습니다.

- **Generation**: 실행 인스턴스 또는 소유권이 교체되는 경계.
- **Revision**: 같은 세대 내부의 상태 전이 순서.
- **Operation ID**: 동일 변경 요청의 재전달 식별.
- **Epoch**: 저장소 초기화·복구·부팅 경계에서 과거 세대와 충돌하지 않게 하는 식별.

권장 식별 튜플은 다음과 같습니다.

```text
(allocationDomain, resourceKey, epoch, generation, leaseId)
```

`resourceKey`는 포트 번호만으로 만들면 안 됩니다. 새 포트로 옮기는 교체 작업도 같은 논리 서비스의 single-flight에 속해야 하기 때문입니다. 서비스·할당 도메인을 안정적인 키로 사용하고, 실제 포트는 해당 실행 세대의 binding으로 관리합니다.

현재 세대 검사에는 두 가지 추가 경계가 있습니다.

1. `_check_expected_generation()`은 기대 세대를 생략하면 검사를 통과시킵니다. G.2 변경 경로에서는 기대 세대 또는 `expected absent`를 필수로 해야 합니다. 레거시 호출은 별도 호환 경로로 남기고 G.2 권한을 자동 부여하면 안 됩니다. `scripts/agent_port_lease.py:534`
2. `_next_generation()`은 카운터 JSON 파싱 실패 시 빈 카운터로 시작합니다. 손상 뒤 세대 재사용 가능성을 차단하려면 변경을 거부하고, 검증된 기록에 근거한 명시적 복구만 허용해야 합니다. `scripts/agent_port_lease.py:491`

현재 `health()`는 HTTP 실패 후 저장소를 다시 읽어 `unhealthy`를 기록하지만, 관측 당시 세대·revision과의 일치를 확인하지 않습니다. 오래 걸린 이전 관측이 새 상태를 덮어쓸 수 있습니다. G.2에서는 관측 자체를 읽기 전용으로 두거나, 소유자가 관측 대상 튜플과 revision을 재검증한 뒤 상태를 반영해야 합니다. `scripts/agent_port_lease.py:1059`, `scripts/agent_port_lease.py:1070`

잠금은 다음처럼 분리합니다.

| 잠금 | 범위 | 보유 중 허용할 작업 |
|---|---|---|
| 기존 `manage.py operation.lock` | 관리 JVM 수명주기 | 기존 소유자의 시작·중지·복구 |
| 워커별 operation lock — 제안 | 동일 논리 Python 워커의 `start/stop/restart` | 워커 수명주기와 해당 작업의 중단 복구 |
| 샌드박스 store mutex | 샌드박스 할당 레코드 | 짧은 조회·갱신 |
| 공통 allocation lock | 포트 예약·리스 상태 commit | 짧은 검증·상태 전이 |
| 기존 safe-port authority lock | 기존 종료 도구의 신원·권한 재검증 | 기존 소유 경로의 종료 작업 |
| 격리 프록시별 writer lock — 제안 | 해당 프록시의 경로 변경 | readback·CAS·경로 확인 |

현행 샌드박스의 **store mutex → allocation lock** 순서는 보존합니다. allocation lock을 쥔 상태에서 샌드박스 mutex를 역으로 취득하는 경로를 추가하면 안 됩니다. `scripts/multiagent_sandbox_allocator.py:617`

상위 router·MCP·복구 도구는 하위 수명주기 락을 잡고 다시 같은 소유 도구를 호출하지 않습니다. 잠금은 실제 변경을 수행하는 소유자가 취득합니다. 포트 저장소 락을 쥔 채 JVM 기동·HTTP readiness·Caddy 응답을 기다리지 않도록, 짧은 intent commit과 긴 외부 실행을 분리해야 합니다.

프로세스 시작과 디스크 commit은 하나의 원자적 트랜잭션이 아닙니다. 따라서 목표는 **자원별 활성 변경 최대 1개와 중단 후 부작용 대조·복구**입니다. 별도 증명 없이 exactly-once 실행을 약속하면 안 됩니다.

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 서로 다른 워커는 병렬 실행하면서 동일 워커의 교체만 직렬화합니다. 오래된 health·stop·release도 명확히 거부할 수 있습니다. |
| **부정 관점** | 포트별 락만 추가하면 포트 이동 중 같은 서비스가 중복 시작될 수 있습니다. 전역 락을 추가하면 독립 워커까지 지연됩니다. 세대 손상·락 순서·외부 호출 중 락 보유를 함께 검증해야 합니다. |
| **역발상 관점** | 관리 JVM의 기존 `operation.lock`은 이미 명확한 직렬화 경계입니다. 역할별 락으로 분할하는 변경은 이번 범위에서 불필요합니다. 먼저 잠금이 없는 Python 워커 경계만 보완하는 편이 낫습니다. |

근거: `run/g2-runtime/manage.py:107`, `scripts/python_worker_ctl.py:704`, `scripts/agent_port_lease.py:155`

**4. Composability Contract Matrix — 기존 14개 도구·데이터 항목**

14개는 D02의 인벤토리 집합을 그대로 사용합니다. `manage.py`·샌드박스 할당기·런처 분류기는 별도의 필수 접점으로 뒤에 추가합니다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:14`

표의 **봉투**는 앞서 제안한 공통 계약이며, **현행**은 실제 소스에 존재하는 결과 형식입니다. 읽기 전용 도구에 수명주기 락이나 종료 권한을 새로 부여하지 않습니다.

| # / 도구 | 입력 영수증·요청 | Authority check | Single-flight / 상태 경계 | 출력 영수증 | Downstream consumer |
|---|---|---|---|---|---|
| **1. `safe_service_port_ctl.py`** | 현재 inspect 결과 + 소유 lease binding + 기대 process identity | 소유 런처·리스·리스너 집합·신원 재검증. G.2의 JVM 수명주기는 `manage.py`에 위임하며 이 도구를 우회 종료기로 쓰지 않음 | 기존 authority lock 보존. 이번 범위 **수정 제외** | 현행 `awx.safe-port-ctl.v1`; 봉투에서는 관측/기존 소유 작업 결과로 구분 | 기존 lifecycle·검증 소비자. `scripts/safe_service_port_ctl.py:636`, `:656`, `:873` |
| **2. `agent_port_lease.py`** | reserve/start/register/stop/release 요청 + 기대 binding | owner·session 문자열 외에 소유 실행 증거 확인. 외부 제공 receipt는 관측 전용 | allocation lock 안에서 검증·generation/revision commit | 현행 `awx.agent-port-lease.v1` 보존. G.2 결과는 별도 봉투 | allocator, launcher, worker, smoke, 조회 facade. `scripts/agent_port_lease.py:534`, `:1253`, `:1625` |
| **3. `PortWait.ps1`** | 포트·리스 저장소·관측 대상 | 관측만 허용. 조회 실패를 free로 해석 금지 | 수명주기 락 없음. 결과를 특정 관측 시점에 귀속 | 현행 문자열/null 호환 유지; G.2에서는 `held/free/unknown` 관측 결과 | reload·served-fresh. `scripts/port_reload/PortWait.ps1:60`, `:86`, `:123` |
| **4. `port_aware_reload.ps1`** | 변경 경로 + registry snapshot hash + owner request | 경로·서비스 정책·실제 소유자 대조. G.2에서 레거시 MAIN restart 명령을 새 승인으로 사용 금지 | 기존 reload lock 유지. 하위 owner lock 선취득 금지 | 현행 `awx.port-reload-result.v1` + 단계별 결과 참조 | router·기존 reload 소비자. `scripts/port_aware_reload.ps1:278`, `:416`, `:424` |
| **5. `scoped_reload_router.py`** | 변경 경로·target·입력 manifest hash·기대 binding | 경로 분류·허용 target·현재 소유 권한. role 문자열은 권한 증명 아님 | router 자체의 전역 수명주기 락 없음. 각 owner에 위임 | 현행 plan `awx.scoped-reload-router.v1`, execution 접미 형식 + 필수 하위 receipt 수락 결과 | 기존 owner CLI·smoke. `scripts/scoped_reload_router.py:425`, `:470`, `:526`, `:615` |
| **6. `python_worker_ctl.py`** | command 의도 hash·worker key·lease·expected identity | Python 프로세스·런처 관계·단일 리스너·대상 범위 검증 | **제안:** 동일 worker의 start/stop/restart를 하나의 operation lock으로 직렬화 | 현행 `ok/port/pid/identity/health` payload + owner commit 봉투 | router·MCP owner·worker verifier. `scripts/python_worker_ctl.py:584`, `:690`, `:704` |
| **7. `build_freshness_probe.py`** | 정확한 artifact·input manifest·대상 runtime binding | 읽기 전용 판정. cache 기록은 별도 명시 동작으로 한정 | 일반 probe는 무잠금 관측. 공유 cache 갱신 시 경쟁·원자성 검증 필요 | 현행 `awx.build-freshness-probe.v1`; runtime binding은 봉투에 결합 | smoke·router 수락 게이트·build reuse 판정. `scripts/build_freshness_probe.py:166`, `:582`, `:592` |
| **8. `smoke_isolated_jar.py`** | jar hash·실행 범위·보호 대상·lease | 소유한 격리 실행만 시작·정리. fixture 증거 수준 명시 | 실행별 고유 run/output. 포트는 기존 lease 경유 | 현행 runtime 결과의 `status`, `jarSha256`, `ownedProcessExited`, `leasesReleased` 보존 | candidate acceptance·측정 소비자. `scripts/smoke_isolated_jar.py:509`, `:535`, `:790`, `:815` |
| **9. `verify_served_fresh.ps1`** | 명시적 base URL·source/asset snapshot·runtime binding | served bytes와 관측 JVM에 대한 읽기만 허용 | 수명주기 락 없음. 관측 전후 대상 변경 시 불안정 판정 | 현행 `awx.served-fresh.v1` + 증거 범위 | 선택적 UI/정적 자산 검증. 자동 복구 권한 없음. `scripts/verify_served_fresh.ps1:3`, `:18`, `:369` |
| **10. `post_boot_recover.py`** | boot context·선택 service·기존 recovery 상태 | 복구 요청 생성자. 실제 실행 권한은 canonical owner가 재검증 | 기존 `recover.lock` 보존. owner 작업과 중첩 권한 생성 금지 | 기존 recovery 결과 + owner operation/commit 참조 | 다음 watchdog tick·상태 소비자. `scripts/post_boot_recover.py:385`, `:1494`, `:2003` |
| **11. `stack_evolution_advisor.py`** | brief·stack role matrix snapshot | 자문 전용. 실행·승격 권한 없음 | 읽기 전용, 수명주기 락 없음 | 현행 `awx.stack-evolution-advisory.v1` | pipeline·설계 검토자. `scripts/stack_evolution_advisor.py:1`, `:19`, `:342` |
| **12. `agent_work_pipeline.py`** | 정규화된 작업·phase·acceptance 참조 | phase 계획과 완료 증거 검증. 원래 소유 도구의 권한을 대신하지 않음 | 실행 상태는 작업별 단일 소유. 포트·manifest 락 추가 금지 | 현행 `awx.agent-work-pipeline.v1`, 기존 done-check 결과 | integrator·작업 완료 판정. `scripts/agent_work_pipeline.py:98`, `:357` |
| **13. `devin_fleet_rebalancer.py`** | 기존 fleet manifest·정확한 run IDs·검증 결과 | 기존 fixed-core 정책 그대로 사용. G.2의 새 실행 권한 부여 금지 | 기존 manifest apply mutex 유지. **sealed integration** | 기존 inspect/rebalance payload를 외부 소비자가 해시와 run ID로 참조 | 기존 MCP·fleet supervisor·integrator. `scripts/devin_fleet_rebalancer.py:938`, `:1040`, `:1353` |
| **14. `port_registry.json`** | 정적 서비스 선언 | 실행 권한 증거 아님. 보호·정책·후보 분류 입력 | 실행 락 없음. 소비자는 읽은 snapshot hash를 기록 | 현행 `awx.port-registry.v1` 그대로 보존 | allocator·reload·smoke. `scripts/port_reload/port_registry.json:2`, `:46`, `:118` |

다음 접점은 14개 인벤토리 밖에 있지만 G.2 완성에 필수입니다.

| 접점 | 입력 → 검증 → 출력 계약 | 소유권·제약 |
|---|---|---|
| **`run/g2-runtime/manage.py`** | 검증된 release/selection → 현재 process identity·기존 operation lock → launch/ready/stop 결과를 봉투에 연결 | JVM 수명주기 owner 유지. 기존 promotion authority 보존. MAIN 실행 변경 제외. `run/g2-runtime/manage.py:62`, `:100`, `:617`, `:750` |
| **`multiagent_sandbox_allocator.py`** | worker/run/edit scope → central claim·registry·lease·OS 점유 검증 → allocation ID·port lease 참조 | sandbox store와 port store의 중복 최종 권한을 제거하는 접점. `scripts/multiagent_sandbox_allocator.py:495`, `:617`, `:693` |
| **`runtime_launcher_classify.py`** | 포트·프로세스·런처 receipt → 경로·내용 hash·process binding 검증 → 분류 관측 | 분류 결과가 종료 권한을 발급하지 않음. `scripts/runtime_launcher_classify.py:80`, `:110`, `:118` |
| **`proc-toolkit/pex/ports/ports.py`** | 포트·listen 선택자 → 실제 listener 관측 → PID 집합 | 관측 helper. WP5-6 호환 유지. `proc-toolkit/pex/ports/ports.py:238` |
| **격리 Caddy** | 준비된 upstream receipt + 이전 route ETag → 격리 인스턴스·admin 소유권·CAS → route readback + 실제 경로 관측 | 시스템 `80/443` 및 운영 Caddy 무접촉. 기존 격리 실험 범위 활용. `docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:21`, `:40` |
| **MCP bridge** | bounded request → 기존 owner에 위임 → 정확한 operation/run 결과 참조 | transport 연결과 작업 수락을 구분. fixed-core bridge 수정 없이 소비 경계에서 적용. `scripts/agy_fleet_mcp.py:527`, `:532` |

이 행렬을 관통하는 3원 판단은 다음과 같습니다.

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 실행·관측·자문·정적 선언을 같은 연결 규약으로 다루되, 각 파츠의 권한은 구분할 수 있습니다. 언어·프로세스 종류가 달라도 downstream 검증 방식이 명확해집니다. |
| **부정 관점** | 14개 모두에 동일한 변경 API를 부여하면 advisor·registry·MCP 조회가 실행 권한을 얻는 역전이 발생합니다. “동일한 계약 형식”과 “동일한 권한”을 구분해야 합니다. |
| **역발상 관점** | 14개를 한 번에 개조할 이유는 없습니다. 자주 교차하는 launcher–lease–allocator–worker–verifier 경계부터 적용하고, 나머지는 기존 결과 참조만으로 참여시키는 것이 더 단순합니다. |

**5. 숨은 상태 drift를 제거할 구체적 계약**

**5.1 포트와 샌드박스: 7상태를 보존하는 보수적 합성**

현재 `_active_lease_ports()`는 JSON dict 여부만 확인한 뒤 `state`를 읽습니다. `{}`는 유효한 dict여서 점유 레코드로 처리되지 않습니다. `scripts/multiagent_sandbox_allocator.py:495`

또한 반대 방향 조회인 `_sandbox_held_ports()`도 일부 잘못된 항목을 건너뛰며 만료 시각을 기준으로 제외합니다. 양방향이 서로 다른 유효성 기준으로 “사용 가능”을 계산하면 공통 락만으로는 의미 불일치를 막을 수 없습니다. `scripts/agent_port_lease.py:510`

| 상태 | 할당 판정 | 후속 처리 |
|---|---|---|
| 1. 유효한 active lease | held | 현재 binding 유지 |
| 2. 정상 released/stopped | OS 점유도 없을 때 후보 | 과거 기록 보존 |
| 3. expired | 즉시 free 금지 | owner·process·listener 대조 후 명시적 정리 |
| 4. `cleanup_pending` | held | TTL만으로 해제 금지 |
| 5. 손상·필수 키 누락 | unknown/quarantined | 신뢰 가능한 포트가 있으면 해당 자원, 없으면 해당 할당 도메인의 신규 변경 제한 |
| 6. 외부 OS listener | occupied | 종료·탈취 금지 |
| 7. 소유권 입증 불가 | unknown | 관측·진단만 수행 |

`free`는 단일 파일에 레코드가 없다는 뜻이 아닙니다.

```text
allocatable =
    정책상 허용
    AND 양쪽 저장소 판정 일치
    AND 관련 unknown/quarantine 없음
    AND 실제 바인딩 조건 충족
```

멀티포트 JVM은 server·management·netty를 하나의 실행 bundle로 취급합니다. 한 포트만 등록됐다고 JVM 전체를 ready로 인정하면 안 됩니다. 기존 런처는 이미 세 포트를 함께 검사·주입합니다. `run/g2-runtime/manage.py:750`, `run/g2-runtime/manage.py:769`

추가로, 현재 `reap_allocations()`는 비활성 allocation을 목록에서 제거합니다. 이번 요구의 **파일·작업 삭제 0건**을 확실히 지키려면 G.2 정리 작업은 역사적 증거를 보존하는 상태 전이로 정의해야 하며, 이 함수를 그대로 호출하는 것을 무해한 조회로 취급해서는 안 됩니다. `scripts/multiagent_sandbox_allocator.py:402`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 두 저장소·실제 리스너가 같은 상태 의미를 사용하므로 연결·분리 후 재사용 판단이 일관됩니다. |
| **부정 관점** | 손상 레코드 하나로 저장소 전체를 영구 중단하면 정상 할당까지 교착됩니다. 반대로 포트를 모르는 손상을 임의의 한 포트에만 격리하면 위험이 남습니다. 격리 범위는 증거에 따라 자원 또는 할당 도메인으로 정해야 합니다. |
| **역발상 관점** | 고정 포트와 단일 소유자가 충분한 서비스는 동적 할당에 편입하지 않는 편이 낫습니다. MAIN·기존 DEV·preview의 예약과 소유 경계를 유지할 수 있습니다. |

**5.2 등록과 종료: 관측 권한에서 종료 권한으로의 자동 승격 금지**

현재 `register_bound()`는 `pid in owners_found`만 요구합니다. 다른 PID가 함께 listen하는 경우도 통과할 수 있습니다. `scripts/agent_port_lease.py:1318`, `scripts/agent_port_lease.py:1324`

G.2 수락 조건은 다음과 같습니다.

1. 실제 리스너 PID 집합이 정확히 기대 집합과 일치해야 합니다.
2. 소유 런처의 원래 launch intent와 실제 process binding이 일치해야 합니다.
3. 임의 dict·임의 경로 영수증은 종료 권한을 생성하지 못해야 합니다.
4. 종료 직전에도 binding·리스너·기대 세대를 재검증해야 합니다.
5. 프로세스 query 실패를 사망 확인으로 취급하지 않아야 합니다.
6. Windows 종료 신호는 검증한 프로세스 객체와 결합해야 합니다. PID 재조회 후 PID 기반 신호를 보내는 틈을 별도로 검증해야 합니다.

현재 lease 도구의 process identity는 PID·생성 시각만 반환하며 핸들을 닫습니다. `_stop_locked()`는 재조회 후 `kill_process(pid)`를 호출합니다. 이 경계의 최종 신호 안전성은 아직 수락되지 않았습니다. `scripts/agent_port_lease.py:333`, `scripts/agent_port_lease.py:366`, `scripts/agent_port_lease.py:780`

기존 safe-port 도구에는 per-signal 신원·외부 리스너 확인이 있지만, 이를 G.2의 새로운 범용 종료 경로로 확장하지 않습니다. 이번 범위는 해당 파일 보존이며, 그 설계를 참고하되 기존 owner 안에서 필요한 최소 수정을 별도 검증해야 합니다. `scripts/safe_service_port_ctl.py:780`, `scripts/safe_service_port_ctl.py:790`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 파츠를 분리한 뒤에도 원래 소유 인스턴스만 정리하고 형제·외부 프로세스를 보존할 수 있습니다. |
| **부정 관점** | owner 문자열·receipt hash·PID 생성 시각을 각각 확인해도 발급 출처와 최종 신호 대상이 끊기면 권한 오남용이 가능합니다. |
| **역발상 관점** | bind-then-register를 모든 실행기에 강제하기보다, 기존 관리 런처가 시작한 프로세스만 변경 가능하게 하고 외부 발견 프로세스는 관측 전용으로 두는 편이 더 강한 기본값입니다. |

**5.3 Scoped-Router: 계획 성공·위임 성공·실행 수락의 분리**

현재 router는 하위 명령 종료 코드가 0이면 action을 `ok`로 기록하고, 최종 `ok`는 실패 수가 0인지로 계산합니다. 위임과 skip도 별도 집계하지만, 소비자가 최상위 `ok`만 읽으면 필수 검증이 실행됐는지 알 수 없습니다. `scripts/scoped_reload_router.py:563`, `scripts/scoped_reload_router.py:592`, `scripts/scoped_reload_router.py:615`

G.2는 다음 결과를 분리해야 합니다.

```text
planValid
delegationAccepted
executionCompleted
verificationAccepted
```

최종 수락은 필수 action별로 다음을 모두 만족할 때만 성립합니다.

```text
실행 결과 도착
AND 하위 payload 스키마 유효
AND 입력 receipt 및 대상 binding 일치
AND 필수 검증 PASS
AND 필수 단계에 skipped / manual-verify / NOT_RUN 없음
```

현행 `--role`과 worker/coordinator 분기는 계획 라우팅에 유용하지만, 호출자 role 값 자체를 소유 권한으로 해석하면 안 됩니다. 실제 변경 owner가 권한을 재확인해야 합니다. `scripts/scoped_reload_router.py:199`, `scripts/scoped_reload_router.py:224`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 변경 파일에 필요한 파츠만 재검증하고, 무관한 JVM·워커·프록시 재시작을 줄일 수 있습니다. |
| **부정 관점** | 분류 누락·빈 action·위임만 성공·수동 검증 누락이 성공으로 보일 수 있습니다. 필수 action manifest와 의미 기반 결과 검증이 필요합니다. |
| **역발상 관점** | 워커 하나의 명확한 재시작은 owner CLI 직접 호출이 더 단순할 수 있습니다. router는 다중 seam 변경이나 변경 범위에 따른 선택이 필요할 때 사용합니다. |

**6. Dynamic attach/detach: 단계별 확정과 보상 계약**

G.2의 attach는 아래 순서로 정의합니다.

```text
INTENT
  → RESERVED
  → STARTED
  → BOUND
  → VERIFIED
  → ATTACHED
```

detach는 다음 순서입니다.

```text
ATTACHED
  → DETACHING
  → 경로에서 제거됨을 확인
  → 기존 작업 drain 확인
  → STOPPED
  → RELEASED
```

이 상태 이름을 기존 lease v1에 무조건 추가하는 대신, **작업 영수증의 phase로 우선 표현**하는 편이 호환성을 지키기 쉽습니다. 기존 lease 상태는 실제 소유 도구가 관리합니다.

| 단계 | 필요한 증거 | 실패·중단 시 계약 |
|---|---|---|
| `INTENT` | 범위·operation ID·기대 binding·의도 hash | 부작용 없음. 같은 ID의 다른 의도 거부 |
| `RESERVED` | 포트 bundle·sandbox·owner 참조 | 시작 여부 불명 시 자동 반환 금지 |
| `STARTED` | 소유 런처의 실제 process receipt | commit 유실 시 intent·프로세스·리스너를 대조 |
| `BOUND` | 실제 endpoint와 기대 process 집합 일치 | 부분 bind·외부 공동 점유 시 attach 금지 |
| `VERIFIED` | 같은 실행 인스턴스의 readiness·freshness·필수 smoke | incumbent 유지, 후보 정리는 소유 증거가 있을 때만 |
| `ATTACHED` | route/config readback + 실제 소비 경로 확인 | 응답 유실 시 재전송보다 상태 readback 우선 |
| `DETACHING` | 새 작업 유입 중단 확인 | 단순 registry 제거만으로 detach 완료 금지 |
| `STOPPED` | 기대 process 종료와 endpoint 점유 재확인 | foreign listener 등장 시 lease 자동 해제 금지 |
| `RELEASED` | 참조·소유 작업 종료 확인 | 기록은 보존, 오래된 명령은 거부 |

파츠별 attach 완료 의미도 달라야 합니다.

| 파츠 | attach 완료 | detach 완료 |
|---|---|---|
| Spring Boot | 포트 bundle·빌드·해당 표면의 readiness 검증 | 기존 owner의 종료·drain 확인 |
| Python worker | 단일 소유 worker·health·lease binding 확인 | 해당 worker만 종료, 형제 보존 |
| 격리 Caddy upstream | admin readback와 새 실제 요청의 backend identity 일치 | 새 요청 유입 중단과 이전 연결 처리 확인 |
| MCP bridge | 연결 뒤 필요한 최소 protocol/tool 동작까지 검증 | 기존 owner가 관리하는 호출·연결 종료 확인 |
| port/sandbox allocator | 검증된 자원 예약·소유 참조 확정 | 실행·참조 해소 후 반환 |
| freshness/smoke verifier | 대상 binding에 귀속된 검증 결과 생성 | 검사 종료와 task-owned 자원 정리 확인 |

MCP 연결 성공은 bridge readiness의 일부일 뿐, bridge가 호출한 작업의 완료 증거가 아닙니다. 재연결도 진행 중 작업의 자동 재전달을 뜻하면 안 됩니다.

격리 Caddy는 다음 계약이 적합합니다.

- 프록시/admin 포트와 PID가 해당 격리 인스턴스 소유임을 확인.
- 현재 upstream·ETag를 읽고 기대 이전 경로와 대조.
- 조건부 변경 후 admin readback과 새 데이터 요청을 모두 확인.
- 응답이 불명확하면 현재 상태부터 조회.
- 롤백도 현재 ETag에 대한 새로운 조건부 변경으로 수행.

기존 D09 실험은 **9개 stale 조건부 변경의 412 거부**와 기존 SSE 완주를 기록했습니다. 새 SSE는 `B:0`에서 시작했으므로 제품 스트림의 세대 간 이어받기를 증명하지 않습니다. `docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:23`, `:31`

D10의 **298요청 중 실패 0건**, 전환 30.466ms·롤백 28.727ms는 격리 Spring 실험의 결과입니다. 제품 RAG·GraphRAG·MCP·동일 세대 SSE 수락으로 확장할 수 없습니다. `docs/ops/port-engine-redesign-20261205/workers/d10-blue-green-spring.md:16`, `:33`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 새 파츠를 먼저 검증하고 연결한 뒤 이전 파츠를 정리하므로 독립 교체·실패 격리·재사용성이 높아집니다. |
| **부정 관점** | 경로 변경·프로세스 시작·파일 commit 사이에는 중단 지점이 있습니다. drain 없는 detach, readback 없는 attach, 세대가 다른 smoke 수락이 대표적 실패입니다. |
| **역발상 관점** | 외부 연결이 없는 단일 배치 워커는 프록시·다단계 route commit이 필요 없습니다. `start → verify → consume → stop`만으로 계약을 만족할 수 있습니다. |

**7. Freshness와 artifact reuse: 재빌드 생략과 실행 수락을 분리**

현재 probe에는 입력 fingerprint·artifact hash 기반 재사용 판정이 있습니다. 그러나 기본 fingerprint 설정 입력은 Gradle 파일 세 개이며, 완전한 빌드 입력 집합을 자동 증명하는 것은 아닙니다. `scripts/build_freshness_probe.py:166`

또한 다음 경계가 존재합니다.

- `--warn-only`는 verdict와 무관하게 프로세스 종료 코드를 0으로 만듭니다. `scripts/build_freshness_probe.py:625`
- live build ID 비교는 두 ID가 모두 있을 때 불일치를 검출합니다. ID 부재가 항상 실행 수락 실패로 강제되는 구조는 아닙니다. `scripts/build_freshness_probe.py:569`
- 현재 freshness payload에는 PID가 있지만 G.2의 lease·generation binding은 없습니다. `scripts/build_freshness_probe.py:592`

G.2는 재사용을 세 등급으로 나눠야 합니다.

| 재사용 대상 | 재사용 조건 | 재사용하면 안 되는 증거 |
|---|---|---|
| **빌드 산출물** | 완전한 input manifest·toolchain·resolved dependency·빌드 옵션·artifact hash 일치 | 과거 health·과거 PID |
| **정적 검증 결과** | 검증기 hash·입력 hash·검사 범위 일치 | 다른 sourceSet·다른 profile의 결과 |
| **실행 검증 결과** | 같은 process binding·lease·generation·허용된 관측 유효기간 | 새로 시작한 PID에 대한 이전 인스턴스 PASS |

빌드 키와 실행 검증 키를 분리합니다.

```text
BuildKey =
  H(inputManifest, toolchainIdentity, dependencyIdentity, buildOptions)

RuntimeProofKey =
  H(BuildKey, artifactSha256, leaseId, epoch, generation,
    processIdentity, verifierHash, scenarioHash, runtimeConfigIdentity)
```

런타임 설정은 허용된 이름·비민감 식별 정보로만 표현합니다. 비밀값을 fingerprint 목적으로 수집하거나 영수증에 넣지 않습니다.

실제 sourceSet은 `main/java`, `main/resources`, `src/test/java`로 선언돼 있습니다. fingerprint 범위는 이 선언과 실제 빌드 입력을 기준으로 검증해야 합니다. `build.gradle.kts:910`

실행 수락은 다음 조건을 요구해야 합니다.

```text
freshnessPassed = true
AND 필요한 artifact verdict = FRESH
AND 기대 artifact/process/lease binding 일치
AND 필수 build identity 확보
AND 필수 smoke PASS
```

`warnOnly=true`는 진단 모드 표시이며 이 조건을 완화하지 않습니다.

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 같은 JAR을 여러 격리 시나리오가 공유하고, 필요한 runtime 검증만 다시 실행할 수 있습니다. 빌드와 기동 비용이 큰 현재 구조에 적합합니다. |
| **부정 관점** | 누락된 생성 소스·리소스·의존성·profile을 무시하면 빠른 오수락이 됩니다. 검사 전후 입력이 바뀌면 동일 artifact의 provenance도 무효가 될 수 있습니다. |
| **역발상 관점** | 입력 완전성을 증명할 수 없는 경우 재빌드가 더 단순하고 안전합니다. 캐시는 확신이 부족할 때 miss로 처리하고 기존 빌드 경로로 돌아가야 합니다. |

Wave-1 D16의 `bootJar` 중앙값 약 25.6초, cold start 약 37.8초, build→served-FRESH 약 65.4초는 재사용 우선순위를 정하는 근거입니다. G.2 도입 후 성능 개선은 **NOT_RUN**입니다. `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:34`

**8. Antigravity + SOL 5역할 + Devin 20슬롯 + Codex Sub-Dealer의 소유권 분담**

여기서 SOL-01~05와 “SOL 6.1 ×5”는 요청된 역할 편성으로 사용합니다. 실제 실행 모델은 별도 dispatch receipt로 확인해야 합니다. 읽은 live-state 파일은 `gpt-6.2-sol` 설정을 기록하고 있으므로 역할명만으로 SOL 6.1 실행을 주장할 수 없습니다. `data/agent-handoff/LIVE_STATE.md:13`, `:42`

| 역할 | 책임 | 편집·실행 경계 |
|---|---|---|
| **Antigravity** | 사용자 공식 세션에서 전체 설계·상충 요구 검토 | 외부 자동 입력·붙여넣기·하위 실행 금지. 검토 결과는 원래 신호에 연결된 산출물로 회수 |
| **SOL-01** | G.2 계약·불변식·구조 완전성 | 아키텍처 정본과 seam 정의 |
| **SOL-02** | lease·generation·process authority 반례 검증 | 실제 구현 작성자와 분리 |
| **SOL-03** | attach/detach·경로 CAS·복구 상태 검토 | 프록시·MCP·중단 복구 검증 |
| **SOL-04** | freshness·artifact reuse·검증 provenance | 빌드·검사 재사용의 유효 범위 판정 |
| **SOL-05** | 개별 수락·묶음 승격 거부권 | 작성한 변경을 스스로 독립 수락하지 않음 |
| **Devin 최대 20슬롯** | 독립적인 bounded 구현·합성 반례·테스트 산출 | live admission과 파일별 독점 lease 적용 |
| **Codex Sub-Dealer** | 작업 분해·exact run ID 회수·검증 패킷 구성 | 기존 큐의 소비·배정 역할. 별도 supervisor·새 큐·자동 재귀 위임 금지 |
| **통합 owner 1명** | 공통 파일 패치·preimage 확인·최종 통합 | 파일당 writer 1명, 실제 runtime 적용 책임 |

Antigravity의 공식 세션 보호는 현재 저장소 규칙에도 명시돼 있습니다. `AGENTS.md:120`, `AGENTS.md:124`, `AGENTS.md:125`

20슬롯을 20개의 source writer로 해석하면 안 됩니다. 다음 편성이 충돌과 중복 조사를 줄입니다.

| 슬롯 묶음 | 독립 산출물 | source writer |
|---|---|---|
| D01–04 | 위조 receipt·복수 listener·최종 신호·query 실패 반례 | `agent_port_lease.py` writer 1명 |
| D05–08 | 7상태·손상 저장소·양방향 점유·락 순서 검사 | allocator writer 1명 |
| D09–12 | 워커 중복 start/stop/restart·중단 복구·형제 보존 | worker controller writer 1명 |
| D13–16 | freshness·cache 오수락·warn-only·입력 변동 검사 | freshness writer 1명 |
| D17–20 | router 의미 검증·DEV recovery owner·proxy/MCP 경계 | 관련 파일을 서로 나누거나 순차 편집 |

특히 `agent_port_lease.py`처럼 공통 hot file은 여러 명에게 함수별로 나누지 않습니다. 나머지 슬롯은 독립 테스트·반례·패치 제안만 반환하고 해당 writer가 통합합니다.

각 작업 패킷에는 다음 항목이 필요합니다.

```text
taskId / runId
allowedPaths / forbiddenPaths
base source digests
계약 버전과 입력 receipt hashes
검증할 반례와 기대 거부 사유
산출물 경로와 postimage hashes
실행한 검사 / NOT_RUN
```

수락된 산출물은 파일명·최신 시각이 아니라 **task ID + source digest + scenario hash**로 재사용합니다. 파일이 바뀌면 어떤 검증의 유효성이 소멸했는지도 함께 판정해야 합니다.

이번 조사 중 live-state 파일의 admission 표시는 바뀌었습니다. 이는 20슬롯 목표와 실제 시작 가능 수를 분리해야 한다는 근거입니다. 파일에 기록된 admission은 dispatch 시 재확인할 입력이며, 이번 보고서는 새 작업을 시작하지 않았습니다. `data/agent-handoff/LIVE_STATE.md:3`, `:37`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 구현·반례·독립 수락을 분리하면서 같은 fixture와 빌드 산출물을 재사용할 수 있습니다. |
| **부정 관점** | 다섯 SOL이 같은 검토를 반복하거나 Sub-Dealer가 두 번째 supervisor가 되면 비용과 상태 충돌이 늘어납니다. 역할·파일·run ID별 책임을 고정해야 합니다. |
| **역발상 관점** | 현재 결함은 소수 hot file에 집중돼 있습니다. 구현 writer 3~4명과 독립 검증 역할만으로 충분할 수 있으며, 나머지는 실제 독립 작업이 생길 때 채우는 편이 효율적입니다. |

**9. Tool consolidation: 실행기 병합보다 권한 해석 중복 제거**

통합 대상은 파일 수보다 다음 중복입니다.

- 같은 포트를 여러 저장소가 서로 다르게 free로 판정.
- 같은 프로세스를 런처·분류기·종료기가 서로 다르게 소유 판정.
- 같은 작업을 router·복구기·fleet가 서로 다르게 완료 판정.
- 같은 artifact를 서로 다른 freshness 의미로 수락.

이번 범위에서 적합한 통합은 **기존 owner의 조회·판정 함수를 경계에서 재사용하고, 소비자 쪽 독자 해석을 줄이는 것**입니다. 새 범용 실행 프레임워크나 모든 CLI를 대체하는 facade는 필요하지 않습니다.

`verify_served_fresh.ps1`, `stack_evolution_advisor.py`, `agent_work_pipeline.py`의 Wave-1 ORPHAN 분류는 삭제 근거가 아닙니다. 좁은 조사 범위에서 호출 근거가 부족했다는 뜻이며, 이번 요구에서는 모두 보존합니다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:23`, `:25`, `:26`

`devin_fleet_rebalancer.py`와 MCP bridge는 fixed-core protected path입니다. 공통 봉투를 이유로 이 내부를 고치지 않고, 기존 결과의 허용 필드를 소비 경계에서 참조합니다. `configs/orchestration-zones.yaml:7`, `:22`, `:27`

| 관점 | 분석 |
|---|---|
| **긍정 관점** | 중복 상태 해석을 줄여 도구 간 drift와 반례 수를 줄일 수 있습니다. CLI 호환성과 기존 운영 경로도 유지됩니다. |
| **부정 관점** | 공통 helper 하나의 오류가 모든 실행기에 전파될 수 있습니다. 공통화는 실제로 같은 의미인 규칙에 한정하고 owner별 종료·drain 의미는 유지해야 합니다. |
| **역발상 관점** | 사용 빈도가 낮고 교차하지 않는 도구는 그대로 두는 편이 낫습니다. 현재 필요한 seam을 연결하는 작은 변경이 14개 전체 재설계보다 검증하기 쉽습니다. |

**10. 구체적 패치 계약과 승격 순서 — 이번에는 적용하지 않음**

각 패치는 한 원인·최소 파일·고유 반례를 가져야 합니다. 서로 관련 있다는 이유로 한 묶음 수락으로 합치지 않습니다.

| 패치 단위 | 최소 대상·구현 계약 | 필수 RED → GREEN / 보존 증거 |
|---|---|---|
| **P1. 등록 권한** | `agent_port_lease.py`: 관측 등록과 종료 권한 분리, caller receipt의 자동 권한 승격 제거 | 위조 dict·임의 파일·동일 PID 정보만으로 종료 권한 획득 불가 |
| **P2. 리스너·최종 신호** | 같은 파일, P1 이후 순차 작업: 정확한 listener 집합·process identity·최종 신호 결합 | 복수 listener·PID 교체·query 실패 모두 종료 0회 |
| **P3. 세대 fencing** | 같은 파일, 별도 패치: G.2 mutator 기대 binding 필수·health 반영 revision 검증·counter 손상 거부 | 늦은 health/stop/release, 세대 생략, 손상 counter의 오수락 0 |
| **P4. 7상태 해석** | allocator와 lease의 해당 판독 seam: 필수 필드·상태 의미·격리 범위 통일 | `{}`, 잘못된 port, unknown state, expired+live listener, `cleanup_pending` 보존 |
| **P5. 런처 경계·비노출** | `runtime_launcher_classify.py`: 상위 경로·중간 경로·reparse 경계 검증, 진단 비밀값 비노출 | junction escape·receipt 변조·공백 플래그·인용 비밀값 반례 모두 거부/비노출 |
| **P6. 워커 single-flight** | `python_worker_ctl.py`: 동일 worker의 모든 변경 entrypoint 직렬화·중단 상태 대조 | concurrent start/stop/restart에서 활성 변경 1개, 형제 PID 보존 |
| **P7. Router 의미 수락** | `scoped_reload_router.py`: 필수 action과 하위 receipt 의미 검증 | `exit 0 + stale`, delegated-only, skipped required, 잘못된 binding 수락 금지 |
| **P8. DEV owner 정렬** | `post_boot_recover.py`의 DEV 경로를 기존 `manage.py ensure-dev`로 정렬 | 복구 호출이 정확한 canonical owner에 도달하고 외부 listener를 보존 |
| **P9. DEV graceful** | `manage.py stop_dev()`의 종료 옵션을 별도 검토·검증 | 기존 `stop(recorded)` 대비 drain 중 요청·후손·foreign 포트 보존 |
| **P10. Reuse와 실행 수락** | freshness 소비 경계 및 필요한 최소 probe 확장 | cache 일치+새 PID, missing build ID, warn-only stale, 입력 중간 변경을 구분 |
| **P11. 격리 attach/detach** | 기존 격리 하네스·비보호 소비 seam | 모든 단계 중단, route CAS 충돌, 응답 유실, 롤백, drain 검증 |

P8·P9의 현재 원인은 직접 확인됐습니다. DEV recovery는 `initialize-dev`를 호출하고, `stop_dev()`는 `stop(recorded)`를 호출합니다. `scripts/post_boot_recover.py:1494`, `run/g2-runtime/manage.py:1101`

검증은 기존 suite를 출발점으로 삼되 신규 반례를 추가해야 합니다. 아래는 **후속 구현 환경에서 실행할 명령이며 이번 실행에서는 NOT_RUN**입니다.

```powershell
python -B -m unittest scripts.test_port_engine_redesign_wp5 scripts.test_agent_port_lease_owner_lookup
python -B -m unittest scripts.test_multiagent_sandbox_allocator
python -B -m unittest scripts.test_python_worker_ctl scripts.test_scoped_reload_router
python -B -m unittest scripts.test_build_freshness_probe scripts.test_build_freshness_probe_identity
python -B -m unittest scripts.test_post_boot_recover_hardening
python -B -m unittest scripts.test_smoke_isolated_jar_freshness
```

suite 통과만으로 아래 신규 수락 조건이 충족되었다고 판정하면 안 됩니다.

| 검증 계층 | 필요한 수락 조건 | 이번 상태 |
|---|---|---|
| 소스 특성 확인 | 14개 인벤토리·9개 상속 digest·주요 결함 경계·v1 필드·fixed-core 선언 대조 | **15/15 확인** |
| Python 구문 | 관련 14개 파일 AST 파싱 | **확인** |
| 기존 회귀 suite | 해당 변경별 기존 suite 통과 | **NOT_RUN** |
| 계약 반례 | 위조·손상·stale·unknown·복수 listener·비밀 비노출 | **NOT_RUN** |
| 실제 경합 | 두 할당기·워커 lifecycle의 다중 프로세스 경합, 실제 bind 포함 | **NOT_RUN** |
| 중단 복구 | 각 phase 직후 종료·재개, 중복 시작·오해제 없음 | **NOT_RUN** |
| 격리 proxy/MCP | 실제 attach/detach·CAS·readback·최소 protocol 검증 | **NOT_RUN** |
| DEV | graceful·새 build freshness·인증 RAG/GraphRAG/MCP/SSE | **NOT_RUN** |
| MAIN·운영 Caddy | 전환·롤백 | **NOT_RUN, 적용 범위 제외** |

“zero-defect”는 현재 달성 결과가 아니라 위 반례 집합에 대한 수락 목표로만 사용해야 합니다. 유한한 검사 통과를 모든 장애 부재의 증명으로 표현하지 않습니다.

**11. 보존 불변식과 최종 판정**

이번 설계와 후속 패치 범위는 다음을 보존해야 합니다.

- **MAIN `18180–18182`와 시스템 Caddy `80/443` 무접촉.** G.2의 동적 등록·프록시 실험 대상으로 편입하지 않습니다.
- **`configs/orchestration-zones.yaml`과 `fixed_core` 수정 없음.** rebalancer·coordinator·MCP fixed-core 내부에 새 계약 책임을 추가하지 않습니다.
- **`main/java/**` 수정 없음.** 제품 Spring/RAG 내부를 Python 제어면으로 이전하지 않습니다.
- **`safe_service_port_ctl.py` 수정 없음.** WP5-4 재추진을 G.2에 숨겨 넣지 않습니다.
- **v1 `lookup_port_owner` 기본 8키 보존:** `port`, `owner`, `session`, `service`, `pid`, `state`, `leaseId`, `expiresAtUtc`. G.2 필드는 별도 봉투 또는 기존 명시적 opt-in 경계에 둡니다. `scripts/agent_port_lease.py:1625`
- **파일·작업 삭제 0건.** quarantine·release·detach는 증거 보존과 상태 전이로 표현합니다.
- **새 중앙 데몬·새 큐·새 supervisor 없음.**
- **실행하지 않은 검증은 모두 `NOT_RUN`.**

보호 포트는 현행 lease 도구에도 선언되어 있고, 시스템 Caddy는 registry에서 `NEVER_RESTART`입니다. `scripts/agent_port_lease.py:39`, `scripts/port_reload/port_registry.json:46`

**최종 판정은 G.2 설계 조건부 채택, 구현·운영 승격 보류입니다.** 먼저 WP5-2/3/5의 권한·상태·경로·비노출 경계를 개별 수정·수락하고, 그 위에 worker single-flight와 router의 의미 기반 수락을 연결해야 합니다. 이후 격리 파츠에서 attach/detach의 단계별 중단 복구를 검증하면 됩니다. 이 순서가 기존 파츠의 재사용성을 높이면서 SOL-05가 거부한 묶음 승격의 문제를 반복하지 않는 가장 작은 경로입니다.

아래 집계는 요청된 읽기 전용 산출물의 8개 항목—G.2 재평가, 14개 행렬, 필수 접점, 소유권 분담, 3원 분석, 패치 계약, 검증 계약, 보존·증거 경계—의 작성·대조 완료를 뜻합니다. 위 `NOT_RUN` 구현·런타임 검증은 향후 승격 게이트이며 이 집계의 PASS로 계산하지 않았습니다.

LOOP_CHECKS: 8/8
