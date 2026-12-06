# SOL-01 — Architecture & Java/Python Role Optimization

**판정은 Candidate G 채택이다.** Java 17 / Spring Boot / LangChain4j 1.0.1은 제품 실행을 담당하고, 기존 Python 도구는 관리 대상 프로세스의 시작·소유권·복구를 담당한다. `run/g2-runtime/manage.py`의 JVM 수명주기와 `scripts/agent_port_lease.py`의 동적 리스를 재사용하고, `scripts/safe_service_port_ctl.py`의 소유권 검증과 `scripts/multiagent_sandbox_allocator.py`의 샌드박스 배정을 같은 포트 계약에 연결한다. 변경 범위는 네 도구의 접점, 격리 런타임의 등록·복구 절차, Meta Display 프로필의 포트 설정 주입이다. `run/g2-runtime/manage.py:750–769`, `scripts/agent_port_lease.py:470–553`, `scripts/safe_service_port_ctl.py:608–649`, `scripts/multiagent_sandbox_allocator.py:496–591`

**증거 기준**은 2026-12-05 KST, `codex/owned-runtime-browser-restart`, `HEAD=10c49d72`의 공유 패킷이다. 정적 근거는 패킷에 포함된 작업자 보고서의 repo-relative 앵커를 사용했다. 원시 하네스 결과는 패킷에 파일 경로가 제시되지 않아 `awx.port-engine-harness.v1`, `baseline-pre-wp5`의 시나리오 번호로 인용한다. 아래 `NOT_RUN`은 해당 비교나 통합 검증의 실행 증거가 패킷에 없음을 뜻한다. 파일 변경은 0건이다.

## 1. Candidates A–G 비교

비용·유지보수성·장애 위험·재사용 평가는 **설계 판단**이다. 정량 열에는 패킷에서 해당 후보의 구성 요소와 직접 연결되는 관측만 넣었다. A~G 전체의 구현 비용, 제품 요청 지연, JVM 시작 시간, 종단 간 교체 시간을 동일 조건에서 비교한 결과는 `NOT_RUN`이다.

| 후보 | 변경 비용 | 유지보수성 | 장애 위험 | 지연·시작·교체 영향 | 기존 코드 재사용 | 판정 |
|---|---|---|---|---|---|---|
| **A — Java 중심 실행 개선** | 낮음~중간. JVM 안의 설정 소비, 커넥터, 종료 경로에 집중 | Spring 수명주기와 설정을 따라 추적하기 쉽다. 외부 할당기와 재시작 경합은 별도 관리가 필요하다. | JVM 내부 변경은 제한적이다. 외부 종료가 Spring 종료 경로를 타지 않거나 스케줄러가 관리 락을 우회하면 위험이 남는다. | Spring 종료 단계의 **20초는 설정값**이다. JVM 기동·요청 지연·교체 실측 `NOT_RUN`. | 높음. 기존 Spring 설정, Actuator, admission guard 활용 | **부분 채택.** JVM 내부 경계와 graceful 종료 의미를 유지한다. `main/resources/application.yml:3–7`, `main/resources/application.yml:24–29`, `run/g2-runtime/manage.py:1100–1102` |
| **B — Java 코어 + Python 실행 제어** | 낮음~중간. 기존 JVM 인자 전달, 락, 상태 영수증을 확장 | 제품 실행과 프로세스 제어의 담당이 분명하다. 관리 JVM과 동적 워커의 권한 계약을 맞춰야 한다. | 동적 할당기와 레거시 호출자가 서로 다른 소유권 판단을 유지하면 경합이 남는다. | CLI 포트 주입은 현행 기능이다. B 통합의 시작·교체·요청 지연 `NOT_RUN`. | 높음. `manage.py`, 런처, 소유권 검사 활용 | **G의 기본 구조.** `run/g2-runtime/manage.py:750–789`, `run/g2-runtime/launch.ps1:1–49`, `scripts/safe_service_port_ctl.py:656–673` |
| **C — 독립 Python 워커 확대** | 중간. 워커마다 시작·준비·종료와 소유권 전달 필요 | 격리된 작업의 변경은 쉽다. 워커별 복구·재시작 계약이 늘어날수록 운영 부담이 커진다. | 형제 워커에 대한 장애 전파를 줄일 수 있다. 동일 워커 동시 재시작과 공유 자원 경합은 남는다. | 하네스 `#12` 워커 교체 **1,719.2 ms**, 형제 PID 유지 및 HTTP 정상. 워커 수 증가에 따른 처리량·시작 시간 `NOT_RUN`. | 중간~높음. 기존 워커 제어·샌드박스 활용 | **선택 채택.** 독립 교체가 필요한 워커에 적용한다. `scripts/python_worker_ctl.py:704–749`, `scripts/multiagent_sandbox_allocator.py:416–496` |
| **D — Java + Python + Caddy 하이브리드** | 중간~높음. 프록시 설정, 준비 상태, upstream 전환과 스트림 검증 필요 | 고정 진입점과 교체 가능한 upstream의 경계가 명확하다. 전환·롤백 책임이 추가된다. | 부팅 실패 때 incumbent를 유지할 수 있다. 프록시 전환 실패와 SSE 재연결이 별도 장애 경로다. | 격리 하네스 `#04` 신규 포트 교체 p95 **526.779 ms**, 동일 포트 재바인드 p95 **638.209 ms**, 각각 **10회**. `#10` HTTP 실패 **2/200 → 0/200**. 제품 경로와 시스템 Caddy 전환 `NOT_RUN`. | 중간~높음. 기존 런처와 프록시 패턴 활용 | **격리 선택지.** 시스템 Caddy와 MAIN을 교체 대상에서 제외한다. `scripts/port_reload/port_registry.json:46–55`, `configs/startup.json:172–183` |
| **E — 기존 도구 통합** | 중간. **14개 도구·데이터 항목**의 호출자와 상태 계약 정리 | CLI를 보존하면서 중복된 리스 해석과 상태 권한을 합치면 개선된다. 전면 병합은 호출자 회귀 범위를 넓힌다. | 호환성을 유지하면 위험이 제한적이다. 정적 레지스트리를 실시간 소유권 근거로 쓰면 잘못된 판단이 남는다. | 14개는 감사 인벤토리 규모다. 통합 후 지연·시작·교체 `NOT_RUN`. | 매우 높음. 운영 도구와 검증 경로 재사용 | **G에 채택.** 실행 권한이 중복된 접점부터 정리한다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:18–31` |
| **F — Python 중심 제어면 재설계** | 높음. 호출자·스케줄러·락·복구 상태의 이관 필요 | 새 인터페이스를 일관되게 만들 여지는 있다. 이관기에는 기존 및 신규 상태·정책을 동시에 운영해야 한다. | 전역 상태나 상주 관리자에 의존하면 장애 범위가 커진다. 기동 순서와 수동 중지 의미의 회귀 위험도 있다. | 전체 재설계의 시작·교체·처리량 `NOT_RUN`. `#08`은 격리 관리자 종료 후 기존 워커의 HTTP 200 유지까지 관측했다. | 낮음~중간. 런처를 감싸더라도 제어 정책 이관이 필요 | **전면 재설계 REJECTED.** 관리자 종료와 워커 생존을 분리하는 원칙은 채택한다. `run/g2-runtime/manage.py:107–121`, `scripts/rag_bat_controller_bridge.py:641–657` |
| **G — 검증된 강점의 조합** | 낮음~중간. 네 도구의 계약과 포트 설정 접점으로 한정 | JVM 수명주기, 동적 리스, 종료 권한, 워커 배정을 기존 소유 도구에서 찾을 수 있다. | 통합 시 권한 이전과 상태 기록의 원자성이 관건이다. 기능별로 적용하고 되돌릴 수 있다. | `#01` 격리 경쟁에서 충돌 **22/100 → 0/100**, p95 **5.295 → 3.034 ms**. `#09` 요청 **4건 중 재시작 1건**, 중복 **3건** 병합. G 통합의 부팅·교체·제품 지연 `NOT_RUN`. | 매우 높음. 기존 도구·호출 규약·제품 스택 활용 | **채택.** 포트 경쟁과 상태 불일치가 발생하는 접점을 직접 개선한다. `scripts/agent_port_lease.py:39–41`, `scripts/multiagent_sandbox_allocator.py:154–208`, `run/g2-runtime/manage.py:750–769` |

E의 통합 단위는 파일 개수보다 **호출과 상태의 계약**이다. D02의 `ACTIVE`는 `agent_port_lease.py`, `build_freshness_probe.py`, `smoke_isolated_jar.py`, `post_boot_recover.py`, `devin_fleet_rebalancer.py`다. `WEAK`는 `safe_service_port_ctl.py`, `PortWait.ps1`, `port_aware_reload.ps1`, `scoped_reload_router.py`, `python_worker_ctl.py`, `port_registry.json`이다. `ORPHAN`은 `verify_served_fresh.ps1`, `stack_evolution_advisor.py`, `agent_work_pipeline.py`다. `WEAK` 경로는 실제 호출자를 보존하면서 연결을 정리하고, `ORPHAN` 항목은 보존 또는 아카이브 대상으로 둔다. `ACTIVE`인 `devin_fleet_rebalancer.py`에는 `fixed_core` 보호가 적용된다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:18–35`, `configs/orchestration-zones.yaml:22`

## 2. Java / Python / PowerShell / Node.js / Caddy / MCP 경계

| 기술·구성 요소 | 분류 | 역할과 근거 |
|---|---|---|
| **Java 17 / Spring Boot / LangChain4j 1.0.1** | `JAVA_REQUIRED` | 기존 RAG·GraphRAG와 API 클라이언트를 실행한다. JVM 안에서 실제 Spring/HUD 커넥터를 바인드하고 Actuator 상태, 요청 admission, Spring graceful drain을 처리한다. Private DEV는 loopback과 허용 포트 검사를 통과해야 하며 기본 포트는 `18190`이다. `main/java/com/example/lms/config/MetaDisplayHttpPortConfig.java:12–30`, `main/resources/application-meta-display.yml:17–26`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:73`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100–105`, `main/resources/application.yml:3–7` |
| **Python** | `EXTERNAL_LAUNCH` | 역할별 포트 결정과 JVM CLI 인자 구성, 프로세스 영수증, 리스·세대 검사, 준비 상태 확인, 재기동·롤백을 담당한다. 외부 제어기는 종료를 요청하고 기다리며, 요청 drain은 Spring 컨텍스트가 수행한다. `run/g2-runtime/manage.py:750–789`, `run/g2-runtime/manage.py:1115–1151`, `run/g2-runtime/manage.py:1198–1293` |
| **PowerShell / BAT / Task Scheduler** | `EXTERNAL_LAUNCH` | Windows 실행·스케줄 진입점과 콘솔·프로세스 연결을 담당한다. 재시작 결정은 기존 소유자의 락과 정책을 거치게 하고, 대기·관측 도구는 공통 리스 조회를 사용한다. `Start-RAG.bat:155–158`, `run/g2-runtime/launch.ps1:1–49`, `scripts/port_reload/PortWait.ps1:60–131`, `scripts/rag_bat_controller_bridge.py:641–657` |
| **Node.js** | `EXTERNAL_LAUNCH` | 이 분석에서의 Node.js는 MemHub와 `dist/main.js` 같은 별도 서비스 런타임이다. 각 서비스의 리스·헬스·종료 범위만 관리 제어면과 접속한다. `scripts/port_reload/port_registry.json:58–67`, `scripts/port_reload/port_registry.json:106–115`, `docs/ops/port-engine-redesign-20261205/workers/d04-legacy-port-dup.md:40–42` |
| **Caddy** | `EXTERNAL_LAUNCH` | 프록시 라우팅과 upstream 전환을 담당한다. 시스템 Caddy의 `80/443` 및 MAIN upstream은 보호 대상이다. 전환 실패·SSE 검증은 격리 프록시에서 수행한다. `scripts/port_reload/port_registry.json:46–55`, `configs/startup.json:172–183` |
| **MCP** | `EXTERNAL_LAUNCH` | 호출·관측을 노출하는 프로토콜 경계다. 상태 조회나 작업 위임은 기존 소유 도구로 전달하며, MCP 연결 상태를 워커 소유권이나 readiness 증거로 사용하지 않는다. AWX MCP HTTP에는 Caddy의 포트 `80`을 피하는 제약이 있다. `scripts/agy_fleet_mcp.py:518–542`, `configs/startup.json:969–995`, `configs/post-boot.d/awx-mcp.json:81–91` |

**Spring RAG/GraphRAG의 Python 재작성은 REJECTED.** 확인된 결함은 포트 할당, 프로세스 식별, stale lease, 재시작 경합에 있다. 포트 계약은 이미 JVM CLI로 주입할 수 있으므로 제품 실행 경로를 이식해도 이 결함의 해결에 필요한 접점은 그대로 남는다. 이식에는 기존 API 클라이언트·테스트, 검색·그래프 실행, 응답과 스트리밍의 동등성 검증이 추가된다. Python 재작성으로 얻는 제품 성능 개선은 `NOT_RUN`이다. `run/g2-runtime/manage.py:750–769`, `scripts/agent_port_lease.py:470–553`, `scripts/python_worker_ctl.py:704–749`, `docs/ops/port-engine-redesign-20261205/workers/d01-java-lifecycle.md:52–53`

## 3. G 채택 범위와 검증 조건

### 기존 도구를 연결하는 계약

| 기존 도구 | G에서의 책임 |
|---|---|
| `run/g2-runtime/manage.py` | 관리 JVM의 역할별 포트, `operation.lock`, 기동·준비 확인·중지·롤백을 소유한다. MAIN의 수동 중지 및 정상 종료 경로를 보존한다. `run/g2-runtime/manage.py:43–55`, `run/g2-runtime/manage.py:107–121`, `run/g2-runtime/manage.py:1198–1293` |
| `scripts/agent_port_lease.py` | 동적 포트 리스의 기록·조회·갱신·회수를 소유한다. 보호 포트와 양쪽 할당기의 예약을 같은 트랜잭션에서 검사한다. 샌드박스가 포트를 요청할 때도 동일 계약을 거친다. `scripts/agent_port_lease.py:39–41`, `scripts/agent_port_lease.py:405–419`, `scripts/agent_port_lease.py:470–553` |
| `scripts/safe_service_port_ctl.py` | 관리 대상 리스너를 확인하고 종료 직전에 PID·생성 시각·명령 지문·리스 권한을 재검증한다. 검증할 수 없거나 외부 소유인 경우 종료를 거부한다. `scripts/safe_service_port_ctl.py:438–461`, `scripts/safe_service_port_ctl.py:608–673`, `scripts/safe_service_port_ctl.py:824–921` |
| `scripts/multiagent_sandbox_allocator.py` | 워커별 worktree·빌드 호스트·편집 범위를 계속 배정한다. 포트는 공통 리스 계약에서 받고 샌드박스 상태에는 리스 식별자를 보관한다. `scripts/multiagent_sandbox_allocator.py:416–496`, `scripts/multiagent_sandbox_allocator.py:496–591`, `scripts/multiagent_sandbox_allocator.py:625–667` |

### 채택 순서

1. **보호 포트와 리스너 식별부터 정리한다.** `agent_port_lease.py`의 기본 범위 `25000–25999`는 프리뷰의 `25080–25083`을 포함한다. 샌드박스의 기본 범위 `49152–65535`와 기본값이 달라도 명시 포트 및 사용자 지정 범위는 충돌할 수 있다. 두 할당기가 보호 포트·예약을 동일 판정으로 조회하게 하고, 커널의 실제 `LISTEN`과 영수증으로 소유권을 검증한다. `TIME_WAIT`의 PID 0은 리스너 소유자 집합에서 제외한다. MAIN 식별 시 관리 `java.args`와 `--awx.runtime.role=main`을 프로세스 지문과 함께 검증한다. `scripts/agent_port_lease.py:39–41`, `scripts/preview_runtime.py:24–25`, `scripts/multiagent_sandbox_allocator.py:496–591`, `scripts/runtime_launcher_classify.py:39–41`, `proc-toolkit/pex/ports/ports.py:107–143`
2. **`bind-then-register`를 격리 워커에 도입한다.** 사전 예약은 협력 호출자 간 충돌을 줄인다. `running` 등록은 실제 서비스가 바인드한 소켓과 일치하는 프로세스 영수증을 확인한 뒤 수행하고, 트래픽 전환은 readiness와 빌드 지문 확인 뒤에 수행한다. 탐사용 소켓을 열었다 닫고 다시 띄우는 방식에는 경쟁 구간이 남는다. Spring의 관리 포트 묶음은 기존 CLI 경로를 사용하며 새 바인드 방식의 통합 검증은 `NOT_RUN`이다. 하네스 `#01`, `#05`, `#06`. `run/g2-runtime/manage.py:750–769`, `scripts/preview_runtime.py:199–247`
3. **`generation`과 `--expected-generation`으로 지연된 명령을 거부한다.** 리스의 소유 세대가 바뀔 때마다 값을 전진시키고, 등록·중지·갱신·해제는 동일 락 안에서 소유자·리스 식별자·기대 세대를 비교한다. 동일 요청은 한 번만 적용하고 이전 세대의 요청은 거부한다. 기존 세대 없는 레코드는 PID·생성 시각 등으로 다시 검증한 뒤 편입하며, 검증할 수 없는 상태는 변경을 보류한다. `#09`는 격리 요청 병합을 관측했고 `#13`은 기존 스키마에 세대 필드가 없음을 확인했다. 실제 통합의 stale 명령 거부는 `NOT_RUN`이다. `scripts/agent_port_lease.py:405–410`, `scripts/agent_port_lease.py:593–600`, `scripts/agent_port_lease.py:630–682`
4. **시작과 자동 복구의 할당 단계에 앞서 stale lease를 정리한다.** 부팅 식별자, PID 생성 시각, 현재 리스너, 예약 만료를 리스 락 안에서 대조한다. 사망이 확인된 소유자와 만료된 예약의 메타데이터를 정리하고, 살아 있는 외부 프로세스나 신원을 확정할 수 없는 리스너는 점유 상태로 보존한다. `#11`에서 죽은 PID의 레코드는 명시적 reap 전까지 `running`으로 남았다. `#02`, `#03`, `#14`에서 관측된 외부 프로세스·재사용 PID 보호를 수락 조건으로 둔다. `scripts/agent_port_lease.py:1133–1164`, `scripts/safe_service_port_ctl.py:824–921`
5. **Meta Display 포트는 런처 설정으로 주입한다.** `application-meta-display.yml`의 `18180/18181/18182` 리터럴을 기존 `server.port`, `management.server.port`, `netty.port` 계약이 외부 값을 해석하도록 정리한다. 관리 MAIN의 실제 포트 묶음과 loopback 관리 바인딩을 보존하고, 기존 비관리 실행은 호환 기본값을 확인한다. Private DEV의 loopback·허용 포트 검사도 유지한다. 프로필·CLI 우선순위와 MAIN/DEV/후보의 회귀 검증은 `NOT_RUN`이다. `main/resources/application-meta-display.yml:11`, `main/resources/application-meta-display.yml:19`, `main/resources/application-meta-display.yml:28`, `run/g2-runtime/manage.py:750–769`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100–105`

**통합 수락 조건.** 격리 후보에서 포트 경쟁, 세대 불일치, 재부팅 후 stale 에러, 관리자 비정상 종료를 검증한다. 후보의 health 또는 빌드 지문이 실패하면 기존 인스턴스를 유지하고, 롤백 중 소유권 확인이 실패하면 외부 리스너를 보존한다. 별도 프록시가 필요한 경우 하네스 `#07`의 실패한 reload 뒤 기존 route 유지와 `#10`의 HTTP·SSE를 재검증한다. `#10`의 설정 없는 reload는 **1.720 ms**, `0.8s`의 `stream_close_delay`를 적용한 reload는 **1.986 ms**였다. 두 조건에서 SSE 이벤트는 각각 **18개** 관측됐고, 연결 끊김 시점은 `NOT_RUN`이다. 제품 적용 후 검증도 `NOT_RUN`이다. 하네스 `#02–#03`, `#05–#08`, `#10–#11`, `#13–#14`.

**보호 범위.** MAIN `18180`과 관리·HUD 포트 묶음, 시스템 Caddy `80/443`, 기존 Java RAG/GraphRAG/LangChain4j `1.0.1`, 기존 API 클라이언트와 테스트를 보호한다. `fixed_core`의 `central_exec_coordinator.py`, `devin_fleet_orchestrate.py`, `devin_fleet_rebalancer.py`, `vibe_chat_refresh.py`, `agy_fleet_mcp.py`, `agy_fleet_hook.py`는 변경 범위에서 제외한다. 서비스 관계가 필요한 경우 D12의 단일 typed `dependencyEdges` 제안을 기존 startup/registry에 적용할 수 있다. 현재 `startup.json`에는 **32개 서비스 중 1개**만 비어 있지 않은 `dependsOn`을 갖고 있으며, 관측·프록시·재시작 위임 관계를 hard readiness 의존성으로 바꾸면 부팅 결합도가 높아진다. `configs/orchestration-zones.yaml`, `docs/ops/port-engine-redesign-20261205/workers/d12-service-dep-graph.md:27–29`, `docs/ops/port-engine-redesign-20261205/workers/d12-service-dep-graph.md:81–87`

## 복잡도 증가·성능 저하·현행 유지 우위 반례 (Counterexamples)

### (a) 현행 구조를 유지하는 것이 더 나은 경우

**고정 포트와 단일 소유자가 이미 유효한 경우다.** 정상 MAIN은 `operation.lock`으로 관리 작업을 직렬화하고 수동 중지 표시를 존중한다. 여기서 동적 할당이나 프록시 전환을 의무화하면 기존 복구 경로에 새 의존성이 생긴다. G는 MAIN의 기존 계약을 유지하고 격리 워커·후보에서 개선을 검증한다. 레거시 `Demo1-ElevatedReload`의 락 밖 종료는 별도 우회 경로로 추적한다. `run/g2-runtime/manage.py:43–55`, `run/g2-runtime/manage.py:107–121`, `docs/ops/port-engine-redesign-20261205/workers/d03-ps-bat-schedtask-deps.md:60`, `docs/ops/port-engine-redesign-20261205/workers/d13-restart-actor-census.md:52–55`

### (b) Python 전환으로 오히려 복잡도가 증가하는 경우

**Java의 내부 기능이나 Windows의 실행 계약을 Python으로 복제하는 경우다.** Python에서 admission이나 graceful drain을 다시 구현하면 JVM 내부 판정과 외부 판정의 일치까지 검증해야 한다. Task Scheduler와 콘솔 실행까지 함께 대체하면 기존 Windows 동작에 대한 호환 검증이 추가된다. 현행 DEV의 `stop_dev()`에서 확인된 차이는 외부 종료 경로의 호출 옵션에 있으며, 제품 스택 이식 없이 해당 경로를 검증할 수 있다. 변경 후 DEV drain 시간은 `NOT_RUN`이다. `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100–105`, `run/g2-runtime/manage.py:566–590`, `run/g2-runtime/manage.py:1100–1102`, `run/g2-runtime/launch.ps1:1–49`

### (c) 중앙 관리자가 새로운 SPOF가 되는 경우

**모든 기동·복구 또는 요청 처리가 한 상주 관리자와 한 전역 락에 묶이는 경우다.** 하네스 `#08`에서 격리 관리자가 종료된 뒤 워커는 HTTP `200`을 계속 반환했다. G는 이 성질을 유지하도록 기존 서비스가 독립 실행하게 하고, 공통 락은 리스 상태 전이에 한정한다. 락이나 영수증을 확인할 수 없는 동안 신규 변경은 보류하고 살아 있는 서비스는 계속 요청을 처리하도록 설계한다. 관리자 재기동 이후의 상태 복구, 락 장애 시 대기 시간, 제품 경로 가용성은 `NOT_RUN`이다. 하네스 `#08`. `run/g2-runtime/manage.py:107–121`, `scripts/agent_port_lease.py:405–419`

### (d) 분리된 도구가 서로 다른 상태를 관리하는 경우

**각 저장소가 같은 포트에 대해 독립적으로 최종 권한을 주장할 때다.** 현행 두 할당기는 상대 저장소를 조회하지 않으며, 정적 `port_registry.json`의 스냅샷은 `11435`, `18182`, `18310`, `18290`에 대한 관측과 어긋났다. 정적 서비스 선언, 동적 예약, 실시간 `LISTEN`은 각각 목적이 다르므로 모두 유지할 수 있다. 종료·할당 결정은 공통 계약에서 세 근거를 대조하고, 불일치하면 변경을 보류해야 한다. `scripts/multiagent_sandbox_allocator.py:154–208`, `scripts/agent_port_lease.py:470–553`, `scripts/port_reload/port_registry.json:34–115`, `docs/ops/port-engine-redesign-20261205/workers/d04-legacy-port-dup.md:47–58`

### (e) 에이전트 병렬화가 오히려 전체 실행 성능을 떨어뜨리는 경우

**여러 에이전트가 같은 리스·빌드 호스트·서비스를 동시에 변경하는 경우다.** D13이 매핑한 **31개 재시작·종료 경로**에는 동일 워커 재시작을 직렬화하지 않는 경로가 있다. 하네스 `#09`에서는 요청 **4건**을 받았지만 필요한 재시작은 **1건**이었고 **3건**은 병합됐다. 같은 소유 자원의 변경은 직렬화하거나 병합하고, 서로 독립된 워커 작업은 병렬화할 수 있다. 워커 수에 따른 전체 처리량·빌드 대기·p95 완료 시간은 `NOT_RUN`이므로 고정 병렬도나 처리량 개선 수치를 채택 근거로 삼을 수 없다. 하네스 `#09`, `#12`. `docs/ops/port-engine-redesign-20261205/workers/d13-restart-actor-census.md:41`, `docs/ops/port-engine-redesign-20261205/workers/d13-restart-actor-census.md:50–56`

`LOOP_CHECKS: 4/4`
