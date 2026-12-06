# SOL-02 — Dynamic Port Detach, Lease Schema & Generation Ownership

논리 서비스 ID는 호출과 운영 정책의 기준으로 사용하고, 실제 리스너는 실행 세대별로 등록한다. 첫 적용 대상은 격리 후보의 루프백 리스너다. MAIN `18180`, 시스템 Caddy `80/443`, 기존 클라이언트가 직접 호출하는 포트는 고정 계약으로 유지한다. 두 할당기는 동일한 포트 충돌 판정을 사용하고, 시작·중지·복구는 각 서비스의 기존 소유자가 수행한다.

**근거 기준** — 2026-12-05 KST 공유 증거 패킷, `codex/owned-runtime-browser-restart` @ `10c49d72`. 실측값은 패킷의 격리 하네스 결과다. 아래 스키마와 전환 절차는 설계이며, 구현·회귀 테스트·운영 검증은 `NOT_RUN`이다.

## 1. 논리 서비스 ID와 물리 포트

카탈로그는 서비스 ID, 기존 별칭, 리스너 역할, 고정 포트 정책과 담당 소유자를 정의한다. 실행 리스는 해당 부팅에서 검증된 실제 포트와 프로세스 세대를 기록한다. 하나의 서비스가 HTTP·management·HUD 리스너를 가질 수 있으므로 조회 키는 `logicalService + endpointRole`을 사용한다. 병렬 격리 후보는 `slot`으로 구분한다. 기존 서비스의 활성 세대와 검증 중인 후보 세대는 동시에 존재할 수 있다.

| 논리 서비스 ID | 기존 포트 또는 접점 | 적용 정책과 근거 |
|---|---|---|
| `spring-main` | `18180` HTTP, `18181` management, `18182` HUD | 고정. 기존 공개 `/chat`과 로컬 `:18180` 계약, `manage.py` 소유권을 유지한다. `meta-display-spring`, `rag-backend-18180`은 조회 별칭으로 해석한다. `run/g2-runtime/manage.py:750-769`, `main/resources/application-meta-display.yml:11`, `main/resources/application-meta-display.yml:19`, `main/resources/application-meta-display.yml:28`, `scripts/post_boot_recover.py:292-295` |
| `spring-dev` | `18190/18191/18192` | 고정. 루프백 및 허용 포트 검사를 유지하고 현재 dev 호출자는 기존 포트를 사용한다. `run/g2-runtime/manage.py:750-789`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:73`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100-105` |
| `isolated-candidate` | 관리형 검증 후보 `19950/19951/19952` | 기존 호출은 고정 포트 경로를 유지한다. 명시적으로 동적 실행을 요청한 격리 호출자부터 바인딩 영수증으로 접속한다. `run/g2-runtime/manage.py:11`, `run/g2-runtime/manage.py:750-789`, `run/g2-runtime/manage.py:1630-1650` |
| `private-preview` | 접속 `25080`, management `25081`, 프리뷰 후보 `25082/25083` | 네 포트 모두 즉시 예약한다. 이 서비스의 후보는 `isolated-candidate`와 별개다. 안정된 루프백 접점이 검증된 뒤에만 내부 후보를 동적 포트로 전환한다. `scripts/preview_runtime.py:21-27`, `scripts/preview_runtime.py:166-190`, `scripts/preview_runtime.py:199-247` |
| `rationale-hub` | `18310` | 고정. 기존 허브 소유자가 수명주기를 관리한다. `scripts/port_reload/port_registry.json:94-103`, `configs/post-boot.d/hubs.json:51-145` |
| `memhub` | `18790` | 고정. `MemHub`는 별칭이다. 동일 포트에 대한 G2 정적 프리뷰 요청은 충돌로 거부한다. `scripts/port_reload/port_registry.json:58-79`, `configs/post-boot.d/hubs.json:53-55` |
| `node-dist-main` | `18290` | 고정. 현재 헬스 판정과 관리 범위를 유지한다. `scripts/port_reload/port_registry.json:106-115` |
| `ollama-llm` | `11434` | 고정·외부 소유. 할당에서 제외하고 상태만 관측한다. `scripts/port_reload/port_registry.json:22-31` |
| `ollama-embed` | `11435` | 고정·외부 소유. 할당에서 제외하고 임베딩 접점을 유지한다. `scripts/port_reload/port_registry.json:34-43` |
| `caddy-https` | `80/443` | 고정·시스템 소유. 할당과 리스 기반 중지에서 제외한다. 공개 호스트·TLS·URL은 기존 경로를 사용한다. `scripts/port_reload/port_registry.json:46-55` |

기존 HTTP 경로·메서드·인증·응답 형식과 직접 접속 URL은 유지한다. 동적 포트를 이해하는 호출자만 실행 영수증에서 엔드포인트를 조회한다. 카탈로그의 별칭은 이름 해석에만 사용하며 종료 권한을 부여하지 않는다. 변경 범위는 포트·리스·수명주기 연결부로 제한하고 `configs/orchestration-zones.yaml`의 `fixed_core`, Java RAG·GraphRAG 및 LangChain4j `1.0.1` 보호 경계를 지킨다.

## 2. Execution-Generation Ownership 스키마

아래 13개 필드를 v2 실행 소유권 레코드의 필수 키로 둔다. 바인딩 완료 레코드에는 검증된 실측 포트를 기록한다. `null`을 허용하는 준비 단계에는 라우팅이나 종료 권한을 부여하지 않는다.

| 필드 | 타입과 계약 |
|---|---|
| `logicalService` | 문자열. 카탈로그 정규 ID. 병렬 실행은 별도 `slot`으로 구분한다. |
| `port` | 정수 또는 `null`. OS가 실제로 부여한 로컬 TCP 포트. 미바인딩 준비 단계에서만 `null`이며 설정값 `0`을 저장 포트로 사용하지 않는다. |
| `pid` | 양의 정수 또는 준비 단계의 `null`. 실제 리스너 프로세스의 PID. |
| `processCreateTime` | 10진 문자열 또는 준비 단계의 `null`. Windows `GetProcessTimes`의 생성 FILETIME 원시 틱을 정밀도 손실 없이 저장한다. |
| `exe` | 문자열 또는 준비 단계의 `null`. 프로세스 핸들에서 확인한 정규화된 실행 파일 경로. |
| `commandHash` | SHA-256 또는 준비 단계의 `null`. 확인한 실행 인자와 해당 실행의 argfile 내용에 대한 버전 고정 지문. 원문 명령은 응답이나 로그에 싣지 않는다. |
| `owner` | 문자열. 서비스별 권한을 검증한 소유자 ID. 호출자가 전달한 문자열만으로 권한을 부여하지 않는다. |
| `taskId` | 문자열. 같은 실행 의도의 재전달을 식별하는 작업 ID. 한 번 더 실행하려는 의도에는 새 작업 ID를 사용한다. |
| `generation` | 10진 문자열. `logicalService + slot`마다 영속적으로 단조 증가하는 실행 번호. 재부팅·포트 재사용·롤백 뒤에도 발급 번호를 되돌리지 않는다. |
| `buildHash` | SHA-256. 실제 실행한 JAR 또는 승인된 실행 산출물의 내용 지문. 기대 빌드와 일치해야 준비 완료로 전이한다. |
| `bootTicks` | 10진 문자열. 현 Windows 부팅 시각을 UTC FILETIME 단위로 정규화한 부팅 식별 값. 신뢰 가능한 부팅 식별이 불가능하면 소유권 변경을 보류한다. |
| `bindMode` | 열거형 `fixed` 또는 `ephemeral`. OS에 요청한 바인딩 방식. |
| `state` | 열거형 `reserved`, `bound`, `ready`, `running`, `draining`, `cleanup_pending`, `stopped`, `released`. `running`은 접점에 게시된 세대이며, 실제 접속 해석에도 검증된 활성 세대 참조가 필요하다. |

레코드 봉투에 스키마 버전과 `endpointRole`, `slot`을 둔다. 동일 프로세스의 여러 리스너는 세대와 프로세스 지문을 공유하고 각자의 실제 포트를 가진다. 외부 소유 서비스의 관측 기록은 할당 제외 판정에 사용할 수 있지만, 그 관측으로 실행 리스를 발급하거나 종료 권한을 얻을 수 없다. PID 재사용 방지와 기존 관리형 식별의 근거는 `scripts/agent_port_lease.py:630-682`, `scripts/safe_service_port_ctl.py:608-649` 및 패킷 F03이다.

### v1 호환 계약

- `lookup_port_owner(port, store_dir)`의 기본 반환은 기존 필드 `leaseId`, `owner`, `session`, `service`, `port`, `pid`, `state`, `expiresAtUtc`만 투영한다. v2 전용 필드와 내부 메타데이터는 명시적으로 v2 조회를 선택한 호출에만 반환한다. `owner-of --json`의 기존 응답 구조와 종료 코드를 유지한다.
- `stopped`, `released`, 일반 만료 리스는 기존대로 조회에서 제외하고, 만료된 `cleanup_pending`은 계속 보이게 한다. 없는 저장소 조회는 빈 조회 결과를 반환하며 디렉터리를 만들지 않는다. 레거시 조회가 보여 주는 소유자 행은 종료 권한의 근거로 사용하지 않는다.
- 기존 `acquire`의 루프백·와일드카드 외부 리스너 거부와 `port_bindable` 판단 경계를 유지한다. v2 도입을 이유로 기존 `acquire` 경로에 추가 소켓 프로브를 삽입하지 않는다. `scripts/test_agent_port_lease_owner_lookup.py`는 수정 없이 적용할 회귀 기준이며, 기존 조회·상태 판정 근거는 `scripts/agent_port_lease.py:374-385`, `scripts/agent_port_lease.py:1309-1325`다.

## 3. 기본 범위 충돌과 이중 할당

`agent_port_lease.py`의 기본 범위 `25000–25999`에는 프리뷰가 쓰는 `25080–25083`이 들어 있다. 기존 보호 집합 `{18180, 18181, 18182}`은 프리뷰가 내려가 있을 때 해당 포트를 막지 못한다. 샌드박스 할당기의 기본 범위 `49152–65535`는 이 범위와 겹치지 않지만, 두 할당기는 명시 포트와 사용자 지정 범위를 지원하고 서로의 예약을 확인하지 않는다. 따라서 기본 범위 조정만으로는 교차 예약 경쟁이 남는다. `scripts/agent_port_lease.py:39-41`, `scripts/agent_port_lease.py:470-553`, `scripts/preview_runtime.py:24-25`, `scripts/multiagent_sandbox_allocator.py:44-62`, `scripts/multiagent_sandbox_allocator.py:416-496`, `scripts/multiagent_sandbox_allocator.py:496-591`

1. **예약 정책 통합.** 카탈로그에서 프리뷰 네 포트를 포함한 고정·보호 포트를 파생하고, 일반 할당의 기본 범위·사용자 지정 범위·명시 포트 모두에 적용한다. `port_registry.json`은 정책의 호환 뷰로 사용한다. 과거의 `NOT_LISTENING` 관측은 할당 허가로 해석하지 않는다. `scripts/port_reload/port_registry.json:34-115`
2. **교차 저장소 검사와 승인 직렬화.** 전환기에는 `agent_port_lease.py`, `multiagent_sandbox_allocator.py`의 모든 포트 승인 쓰기가 같은 호스트 포트 잠금 아래 양쪽 저장소를 읽는다. 고정 예약, 양쪽의 유효한 포트 예약, 만료된 `cleanup_pending`, 실제 OS `LISTEN`을 함께 검사한 뒤 기존 리스 저장소에 승인 결과를 원자적으로 게시한다. 샌드박스 저장소는 새 포트 번호의 리스 ID를 참조하며 워크트리·빌드 호스트 상태는 계속 관리한다. 기존 중복 예약이나 읽기 실패는 해당 포트의 신규 승인만 보류한다. `TIME_WAIT`의 PID 0은 소유자로 해석하지 않는다. `scripts/multiagent_sandbox_allocator.py:154-208`, `scripts/multiagent_sandbox_allocator.py:416-496`, `proc-toolkit/pex/ports/ports.py:107-143`
3. **`MANAGED_PORTS`와 할당 제외 정책은 목적이 다르다.** `safe_service_port_ctl.py`의 `MANAGED_PORTS`는 기존 관리형 Java 검사·중지 경로에 쓰이는 목록이다. 프리뷰·허브·Ollama·Caddy의 예약을 이유로 이 목록이나 종료 권한을 확대하지 않는다. 동적 포트를 중지하려면 공통 리스 조회와 정확한 세대·프로세스 검증을 모두 통과해야 한다. 레거시 분류기가 MAIN의 argfile 실행을 `UNKNOWN`으로 분류하는 경우에도 고정 보호 정책을 먼저 적용한다. `scripts/safe_service_port_ctl.py:31-43`, `scripts/safe_service_port_ctl.py:656-673`, `scripts/safe_service_port_ctl.py:824-938`, `scripts/runtime_launcher_classify.py:39-41`

공통 잠금은 승인·상태 변경에만 사용한다. JVM 기동, 헬스 대기, 스트림 드레인 중에는 서비스별 잠금과 상태 전이를 사용한다. 레거시 쓰기 경로가 공통 승인에 참여하기 전에는 그 경로를 포함한 교차 저장소 경쟁이 해결됐다고 판정할 수 없다.

## 4. Bind-then-register와 교체 방식

Spring 동적 후보는 승인된 루프백 프로필에서 `--server.port=0`으로 실행한다. `WebServerInitializedEvent`에서 실제 바인딩 포트를 읽고, 앱과 management 컨텍스트를 구별해 역할별 포트를 런처 전용 채널에 전달한다. 별도 HUD 리스너가 필요하면 실제 커넥터 포트도 동일한 실행 영수증에 포함한다. `port+1`·`port+2`는 고정 실행 경로의 규칙이다. 소켓 워커는 서비스가 사용할 소켓을 직접 `bind(0)`하고 `getsockname()[1]`을 읽은 뒤 그 소켓으로 계속 서비스한다. 기존 dev 허용 포트나 기본 Spring 설정을 완화할 필요는 없다. `run/g2-runtime/manage.py:750-769`, `run/g2-runtime/manage.py:929-940`, `main/resources/application.yml:25`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100-105`

런처는 자식 실행, 부팅 식별, 프로세스 생성 시각, 실제 리스너 및 빌드 지문을 대조한 뒤 바인딩을 등록한다. 헬스와 기대 빌드가 확인된 세대만 라우팅 대상으로 게시한다. 자식이 실제 소켓을 계속 보유하므로 **프로브 소켓을 닫은 뒤 다른 프로세스가 선점하는 TOCTOU 구간이 제거된다.** 별도로 호스트의 자동 할당 범위가 보호 포트를 침범하지 않는지 확인해야 한다. 이전 저장소의 예약과 충돌해 등록이 거부되면 해당 후보만 정리한다. 레거시 고정 포트의 `probe-then-launch`에는 바인딩 실패 가능성이 남으므로, 실패 시 외부 리스너를 보존하고 충돌을 반환한다.

**F01 — 동시 포트 경쟁, 패킷 `01_concurrent_same_port_race`**

| 방식 | 시행 | 충돌 | 평균 | 중앙값 | p95 | 최악 |
|---|---:|---:|---:|---:|---:|---:|
| Probe-then-launch | 100 | 22 (22.0%) | 4.864 ms | 4.931 ms | 5.295 ms | 5.988 ms |
| Bind-then-register | 100 | 0 (0.0%) | 2.688 ms | 2.645 ms | 3.034 ms | 3.511 ms |

**F04 — 포트 해제 지연과 재바인딩, 패킷 `04_delayed_port_release_and_rebind`**

| 방식 | 시행 | 평균 | 중앙값 | p95 | 최악 |
|---|---:|---:|---:|---:|---:|
| 동일 포트 중지 후 재바인딩 | 10 | 552.523 ms | 543.317 ms | 638.209 ms | 638.209 ms |
| 새 임시 포트 blue/green | 10 | 517.745 ms | 517.31 ms | 526.779 ms | 526.779 ms |

동일 포트 교체는 숫자 포트를 직접 쓰는 클라이언트와 단일 프로세스 자원에 적합하다. 기존 프로세스 종료와 포트 해제가 선행하므로 그 구간에는 기존 접점의 응답이 중단될 수 있다. 임시 포트 blue/green은 후보가 초기화되는 동안 기존 세대를 유지하고, 검증된 후보를 게시한 뒤 기존 세대를 드레인한다. 두 프로세스의 동시 실행 비용과 접점 전환 검증이 필요하다. 후보 기동 실패나 전환 실패 시 기존 세대와 경로를 유지하는 기준은 패킷 F05·F07이다. 실제 Spring 기동 시간, DB 동시 사용, 기존 스트림 드레인 및 운영 전환 무중단 여부는 `NOT_RUN`이다. Dev의 외부 종료는 현재 `graceful=True`를 넘기지 않으므로 Spring의 graceful 설정만으로 드레인을 보장할 수 없다. `run/g2-runtime/manage.py:1100-1102`, `main/resources/application.yml:3-7`

## 5. Generation fencing과 `reap-stale`

**변경 요청.** v2의 `stop`, `release`, 정리 확정과 활성 세대 전환에는 `--expected-generation`을 사용한다. 중지와 정리는 대상 실행 세대를, 전환은 현재 활성 세대와 전환할 후보 세대를 각각 지정한다. 잠금 아래 비교가 실패하면 `stale-generation`을 반환하고 신호 전송·리스 삭제·경로 변경을 수행하지 않는다. 같은 `taskId`와 동일 실행 의도의 중복 요청은 이미 기록한 결과를 반환한다. 다른 세대가 활성화된 뒤 도착한 오래된 요청에는 최신 세대 번호를 채워 재시도하지 않는다. v1 변경 호출은 기존 리스 ID와 소유권 범위에서 호환되며, 포트 번호만으로 v2 변경 경로에 진입할 수 없다. F13은 baseline의 generation 필드 부재를 확인한 결과이며 새 fencing의 실행 검증은 `NOT_RUN`이다.

**종료와 전환.** 종료 직전에 가능한 한 동일한 프로세스 핸들로 PID·FILETIME·실행 파일·명령 지문을 다시 확인한다. 리스 행과 실제 리스너가 다르면 종료를 거부한다. 접점 전환은 검증된 후보를 대상으로 진행하고, 전환 결과가 불명확하면 실제 접점을 재확인할 때까지 기존 세대를 중지하지 않는다. 롤백 시 살아 있는 이전 세대를 다시 가리킬 수 있지만, 발급된 generation 값과 다음 발급 순서는 유지한다. 관련 기존 검증 경계는 `scripts/safe_service_port_ctl.py:824-938`이며, 외부 프로세스·PID 재사용·롤백 이차 실패의 보존 기준은 패킷 F02·F03·F14다.

**부팅 복구.** `reap-stale`은 OS 부팅 후 동적 서비스의 첫 복구 실행 전에 호출한다. 패킷 F11에서는 죽은 PID의 기존 `running` 소유자 행이 조회에 남았다. 이를 처리하려면 부팅 식별과 정확한 프로세스 지문을 확인해 오래된 행의 라우팅·종료 권한을 제거해야 한다. `scripts/post_boot_recover.py:290-302`, `scripts/post_boot_recover.py:1478-1564`, `scripts/agent_port_lease.py:374-385`, `scripts/agent_port_lease.py:1133-1164`

| 복구 시 관측 | 처리 |
|---|---|
| 이전 부팅의 예약 또는 이미 사라진 실행이며 리스너·하위 프로세스 잔존이 없음이 확인됨 | 기록한 세대와 상태를 잠금 아래 다시 비교하고 `released`로 전이한다. 이력과 세대 카운터는 보존한다. |
| 정확한 현재 부팅 프로세스가 살아 있음 | 기존 소유자가 리스너와 헬스를 재확인해 이어받는다. |
| `cleanup_pending`, 외부 리스너, PID 재사용, 검사 실패 또는 모호한 하위 프로세스 | 자동 종료·삭제를 보류한다. `cleanup_pending`은 만료와 재부팅만으로 해제하지 않는다. 정확한 세대의 정리 완료, 리스너 해제 및 잔존 프로세스 부재가 확인될 때만 해제한다. |

`reap-stale`은 동적 리스의 재조정 단계다. MAIN과 시스템 Caddy에는 기존 복구 경로를 사용한다. `spring-dev` 복구 연결을 수정하는 후속 단계에서는 현재 `initialize-dev` 매핑을 점검하고 실제 런타임 복구를 소유한 `ensure-dev`로 위임하는지 확인한다. `scripts/post_boot_recover.py:1494-1498`, `run/g2-runtime/manage.py:1588-1613`, `run/g2-runtime/manage.py:1631`

## 복잡도 증가·성능 저하·현행 유지 우위 반례 (Counterexamples)

| 반례 | 설계 판단 |
|---|---|
| **(a) 현행 구조를 유지하는 것이 더 나은 경우** | MAIN, 시스템 Caddy, 고정 포트를 직접 호출하는 dev·허브·Ollama는 기존 접점의 가치가 크다. MAIN과 dev에는 이미 `manage.py`의 `operation.lock`이 있다. 격리 실험의 F04만으로 이 경로의 프록시·이중 실행 비용을 정당화할 수 없다. `run/g2-runtime/manage.py:107-121`, `run/g2-runtime/manage.py:1691`, `scripts/port_reload/port_registry.json:46-55` |
| **(b) Python 전환으로 오히려 복잡도가 증가하는 경우** | Spring 커넥터 이벤트·프로필 검사·컨텍스트 종료를 Python에서 재현하면 JVM 내부 상태와 외부 추정의 일치 여부까지 관리해야 한다. Java가 바인딩·헬스·드레인을 담당하고 Python은 바인딩 영수증 검증, 리스와 실행 전환을 맡는다. PowerShell 진입점은 기존 호출 계약을 유지한다. `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100-105`, `main/resources/application.yml:3-7`, `scripts/port_reload/PortWait.ps1:60-131` |
| **(c) 중앙 관리자가 새로운 SPOF가 되는 경우** | 서비스 시작마다 새 중앙 데몬의 생존을 요구하면, 관리자의 장애가 이미 정상인 트래픽과 기존 복구 경로까지 끊을 수 있다. 공통 승인 상태는 로컬에 영속화하고 서비스별 기존 소유자는 유지한다. 저장소 장애 시 신규 동적 승인과 변경을 보류하고 기존 리스너와 게시 경로를 유지한다. F08에서 관리자 종료 뒤 워커가 HTTP `200`을 계속 반환했다. 제안한 저장소 장애 복구는 `NOT_RUN`이다. |
| **(d) 분리된 도구가 서로 다른 상태를 관리하는 경우** | 양쪽 할당기의 저장소와 PowerShell의 독자적인 만료 해석이 남으면, 한 도구가 만료로 본 포트를 다른 도구가 `cleanup_pending`으로 보호할 수 있다. 포트 승인과 상태 판정은 공통 계약을 사용하고, 샌드박스와 기존 도구는 리스 ID와 호환 조회를 소비한다. OS `LISTEN`은 점유 증거, 리스는 권한 증거다. `scripts/multiagent_sandbox_allocator.py:416-496`, `scripts/safe_service_port_ctl.py:656-673`, `scripts/port_reload/PortWait.ps1:60-131` |
| **(e) 에이전트 병렬화가 오히려 전체 실행 성능을 떨어뜨리는 경우** | 같은 서비스의 중복 재시작이나 동시 JVM·Gradle·브라우저 실행은 CPU·메모리·디스크와 잠금 대기를 늘릴 수 있다. 동일 서비스·슬롯의 같은 실행 의도는 한 번 수행하고, 서로 독립된 후보만 병렬화한다. F09는 요청 4건에서 실제 재시작 1건, 중복 병합 3건을 관측했다. 전체 작업 처리량, 자원 포화점과 적정 병렬도는 `NOT_RUN`이다. |

## 6. 적용 순서와 수락 기준

1. **포트 충돌 차단.** 프리뷰가 내려가 있어도 `25080–25083`의 일반 할당이 양쪽에서 거부되고, 사용자 지정 범위의 동시 예약에서는 한쪽만 승인되어야 한다.
2. **v1 호환 및 v2 소유권.** `python -B scripts/test_agent_port_lease_owner_lookup.py`가 수정 없이 통과해야 한다. 중복 배달, PID 재사용, 구세대의 중지·해제·전환은 새 세대와 외부 프로세스를 보존해야 한다.
3. **격리 후보의 실제 바인딩.** F01·F04를 동일 조건으로 다시 측정하고, 동적 후보의 HTTP·management 실제 포트가 각각 올바르게 등록되는지 확인한다. 후보 실패, 전환 실패 및 관리자 종료 시 기존 접점 응답을 확인한다.
4. **부팅 복구와 보호 경계.** 재부팅 전후의 stale `running`, 만료 예약, `cleanup_pending`을 구별한다. MAIN `18180`, Caddy `80/443`, 기존 URL·API 계약과 `fixed_core`의 보존을 확인한다. 이 검증을 위한 경쟁·종료 실험은 격리 대상으로 수행한다.

위 수락 검사의 실행 결과는 모두 `NOT_RUN`이다. 아래 집계는 요청된 문서 항목 6개의 포함 여부를 확인한 결과다.

LOOP_CHECKS: 6/6
