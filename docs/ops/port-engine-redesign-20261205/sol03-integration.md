# SOL-03 — Spring, Python, Caddy, MCP 및 서비스 의존성 통합

**판정 — 기존 실행 소유자를 유지하고 `scripts/port_reload/port_registry.json`에 `dependencyEdges`를 추가한다.** 레지스트리는 서비스 간 관계와 전환 조건을 선언한다. Spring, preview, Python worker, MCP는 기존 소유자가 실행하고, Caddy는 승인된 경로의 새 요청을 검증된 upstream으로 보낸다. 전환 검증은 격리된 loopback에서 설계한다. MAIN `18180`, 시스템 Caddy `80/443`, `fixed_core`, Java RAG·GraphRAG·LangChain4j 1.0.1, 기존 API 클라이언트와 테스트는 보호 대상이다. 이 문서는 읽기 전용 설계이며 파일 변경과 서비스 조작은 수행하지 않았다. 근거 기준은 2026-12-05 KST 공유 패킷, `codex/owned-runtime-browser-restart@10c49d72`다. `docs/ops/port-engine-redesign-20261205/DIRECTIVE_CODEX.md:7`, `configs/orchestration-zones.yaml:14-38`

## 1. D12 판정과 최소 의존성 계약

**D12의 `GAP` 판정을 채택한다.** `startup.json`의 32개 서비스 중 비어 있지 않은 `dependsOn`은 `memhub-waverunner → memhub` 한 건이다. 기동 단계와 순서는 서비스 준비 상태를 표현하지 못한다. 포트 레지스트리는 서비스 9개를 담고 있고, 활성 startup 서비스 26개와 ID가 정확히 일치하는 항목은 `memhub`, `rationale-hub` 두 개다. `shared_vision_domains.json`의 `impactsEdges`는 소스 변경의 영향 범위를, `orchestration-zones.yaml`은 변경 권한과 보호 파일을 표현한다. 두 파일의 관계를 기동 순서에 사용하면 소스 변경이나 보호 분류만으로 서비스 복구가 연쇄 실행될 수 있다. `docs/ops/port-engine-redesign-20261205/workers/d12-service-dep-graph.md:23-32`, `configs/startup.json:1135-1185`, `configs/shared_vision_domains.json:197-226`, `configs/orchestration-zones.yaml:6-38`

새로운 관계의 정본은 포트 레지스트리의 단일 `dependencyEdges` 배열에 둔다. 노드 해석에는 기존 startup 및 drop-in ID를 재사용한다. `spring-main`에 `meta-display-spring`, `rag-backend-18180`을, `caddy-gateway`에 `caddy-https`를 대응시켜 기존 호출자의 ID를 보존한다. 기존 `dependsOn`은 호환 입력으로 읽어 같은 메모리 표현으로 정규화한다. 첫 적용 범위는 기존 post-boot 및 scoped reload의 **대상별 판단 지점**이다. 일반 drop-in의 `ServiceSpec`과 `_dropin_spec`은 현재 `dependsOn`을 소비하지 않으므로, JSON 추가만으로 판단이 적용됐다고 볼 수 없다. 허브는 이미 자체 준비 상태 검사와 정렬을 수행한다. `scripts/port_reload/port_registry.json:7-8`, `scripts/port_reload/port_registry.json:46-48`, `scripts/post_boot_recover.py:73-91`, `scripts/post_boot_recover.py:210-237`, `scripts/post_boot_recover.py:290-302`, `scripts/post_boot_hubs_ctl.ps1:340-366`, `scripts/post_boot_hubs_ctl.ps1:1190-1203`

```json
{
  "dependencyEdges": [
    {
      "from": "caddy-gateway",
      "to": "spring-main",
      "kind": "upstream",
      "requiresHealthy": true,
      "effect": "gate-route"
    }
  ]
}
```

`from → to`는 소비자에서 대상 서비스로 향한다. `requiresHealthy`는 `effect`가 적용되는 작업의 선행 조건이다. 예를 들어 `gate-route`는 경로 게시에만 적용한다. 미지 ID, 충돌하는 별칭, 잘못된 `kind`·`effect` 조합, 필수 준비 상태 관계의 순환은 해당 작업을 보류한다. 관찰이나 포트 충돌 관계는 기동 순서에 들어가지 않는다. `conflicts-with`는 포트 점유 변경을 차단하며, 정지 권한은 기존 실행 소유자에게 있다. `docs/ops/port-engine-redesign-20261205/workers/d12-service-dep-graph.md:78-116`

| 관계 | 적용 판단과 근거 |
|---|---|
| `caddy-gateway → spring-main` | `upstream / true / gate-route`. 현재 레지스트리에 기재된 `127.0.0.1:18180` upstream을 명시한다. Spring 상태가 나빠지면 경로를 저하 상태로 기록하고 새 전환을 보류한다. Caddy 자체의 기동과 기존 경로는 해당 health 판단에서 독립적으로 취급한다. `configs/startup.json:108-120`, `configs/startup.json:172-183`, `scripts/port_reload/port_registry.json:46-48` |
| `caddy-gateway → spring-dev`, `caddy-gateway → private-preview` | 동일한 `gate-route`를 **격리 프록시에서 명시적으로 선택한 비공개 경로**에만 적용한다. 시스템 Caddy에 두 upstream이 배선됐다는 증거는 `NOT_RUN`이다. DEV는 `manage.py`가, preview는 `preview_runtime.py`와 `preview.lock`이 소유한다. preview 기동에는 검증된 DEV 빌드 증거를 사용하며, 이를 DEV 프로세스 상시 가동이나 MAIN으로의 대체 경로로 확대하지 않는다. `run/g2-runtime/manage.py:750-789`, `scripts/preview_runtime.py:21-26`, `scripts/preview_runtime.py:205-235`, `scripts/preview_runtime.py:377-394`, `docs/ops/port-engine-redesign-20261205/workers/d01-java-lifecycle.md:18-20` |
| `awx-mcp-http → caddy-gateway` 및 MCP 소비 관계 | HTTP MCP에는 `conflicts-with / false / block-port-claim`로 Caddy의 포트 80 보호를 표현한다. `agy_fleet`, `devin_sub`, `awx-shared`의 가용성은 해당 기능을 호출할 때 평가한다. 소비자 배선이 확인되지 않은 서비스에는 필수 준비 상태 관계를 추가하지 않는다. `configs/startup.json:969-995`, `configs/post-boot.d/awx-mcp.json:81-91`, `docs/ops/port-engine-redesign-20261205/workers/d12-service-dep-graph.md:80-85` |
| Spring·LLM lane → Ollama | 확인된 LLM lane의 Ollama 조회는 `observes / false / observe-only`다. `ollama-embed-11435` 등 각 endpoint의 영향을 실제로 사용하는 기능에 귀속한다. Spring 역할별 Ollama 필수 의존성은 `NOT_RUN`이다. 따라서 Ollama 장애만으로 Spring 또는 다른 endpoint를 재시작하지 않는다. `configs/startup.json:234-241`, `configs/startup.json:865-872`, `configs/startup.json:917-924`, `scripts/port_reload/lanes/LlmRagLane.ps1:3-6`, `scripts/port_reload/lanes/LlmRagLane.ps1:160-174` |

정적 레지스트리는 서비스, 보호 포트, 예상 소유자, 검사 위치를 제공한다. 현재 점유는 OS `LISTEN`과 PID 생성 시각, 관리 런타임 영수증, lease를 대조해 확정한다. D04에서 `18182`, `11435`, `18310`, `18290`은 리스닝 관측이 있었고 `18190`, `19950`, `25080`은 해당 스냅샷에 없었다. F11은 죽은 PID가 raw lease에 `running`으로 남는 경우도 보였다. 특히 `agent_port_lease.py`의 기본 범위 `25000–25999`는 preview의 `25080–25083`과 겹친다. 레지스트리 확장과 함께 **두 allocator의 예약 경계와 활성 lease 판정**을 맞춰야 하며, preview 보호는 해당 포트에 리스너가 없어도 적용한다. 기존 owner·probe·lock을 조합하면 이 결정을 수행할 수 있으므로 별도 상주 관리자나 새 상태 저장소가 필요하지 않다. `scripts/agent_port_lease.py:39-40`, `scripts/multiagent_sandbox_allocator.py:36-62`, `scripts/preview_runtime.py:21-26`, `docs/ops/port-engine-redesign-20261205/workers/d04-legacy-port-dup.md:49-58`, 공유 하네스 F11

## 2. 블루·그린 8단계 전환과 장시간 스트림

격리된 Caddy와 기존·후보 upstream을 대상으로 한다. 직접 포트에 접속하는 클라이언트의 전환은 프록시 경로 전환과 별도로 판정한다.

1. **대상과 세대를 고정한다.** 기존 route, 빌드 지문, upstream, PID와 생성 시각을 확인한다. 기존 소유자의 작업 잠금과 예상 세대를 이용해 같은 대상에 대한 중복 변경을 막는다.
2. **후보를 별도 loopback 포트에 기동한다.** 보호·예약 범위와 소유권을 확인하고 데이터, 작업 디렉터리, 로그를 격리한다. 후보가 bind를 마친 뒤 실제 포트를 등록한다. 기존 인스턴스는 서비스를 계속한다.
3. **후보를 직접 검증한다.** listener와 PID, 빌드 지문, actuator `UP`, 대표 HTTP·스트림 응답, 비공개 접근 제약을 확인한다. 실패하면 소유권이 확인된 후보만 정리한다. 공유 하네스 F05–F06.
4. **전환과 롤백 구성을 준비한다.** 격리 Caddy의 route 변경분을 검증하고 직전 구성과 대상 세대를 보존한다. 장시간 스트림 설정을 시험할 때는 전환 시 내려가는 기존 handler에 어떤 설정이 활성화돼 있었는지도 확인한다.
5. **upstream을 전환한다.** 예상 세대가 일치할 때 격리 Caddy에 reload를 적용한다. 거부되면 Caddy readback과 이전 경로의 응답을 확인한다. 공유 하네스 F07.
6. **프록시를 경유해 확인한다.** 새 요청이 후보의 빌드 또는 태그를 반환하는지 확인한다. HTTP 요청 실패율, 기존 스트림 종료 여부, `attach=true` 재접속, 인증·세션 경계를 각각 검증한다. 공유 하네스 F10.
7. **기존 세대를 드레인한다.** 경로 확인이 끝날 때까지 기존 세대를 롤백 가능 상태로 둔다. 검증 실패 시 기존 세대의 health와 예상 route 세대를 확인한 뒤 복원한다. 전환이 성공하면 관측된 진행 중 요청의 완료 또는 정해진 드레인 기한에 따라 소유자가 graceful stop을 수행한다. 소유권이 달라지거나 복원 확인에 실패하면 추가 종료를 보류한다. 공유 하네스 F14.
8. **실제 상태를 확정한다.** 활성 route와 빌드, 기존 PID 종료, listener 해제, lease 반납을 확인해 영수증을 남긴다. 기존 프로세스 종료 이후의 복구에는 검증된 이전 빌드의 재기동이 필요하며, 해당 프로세스의 연결은 복구 대상에 포함되지 않는다.

### F07·F10 측정값

**F07**에서 잘못된 reload는 HTTP **400**을 반환했고 이전 경로 태그는 **`upstream-ok`**였다. 이 시나리오는 거부된 구성에서 이전 경로가 유지됐음을 확인한다. 공유 하네스 F07 `route_switch_failure_keeps_previous_route`.

| F10 지표 | `stream_close_delay` 미설정 | `stream_close_delay 0.8s` |
|---|---:|---:|
| Reload 지연 | 1.720 ms | 1.986 ms |
| HTTP 요청 성공 / 전체 | 198 / 200 | 200 / 200 |
| HTTP 요청 실패율 | 2 / 200, **1.0%** | 0 / 200, **0.0%** |
| 관측된 SSE 이벤트 | 18 | 18 |
| SSE 종료 시각과 원인 | `NOT_RUN` — 두 필드 `null` | `NOT_RUN` — 두 필드 `null` |
| 전환 후 태그 | `green-B` | `green-B` |
| `/api/chat/stream?attach=true` 재접속 첫 줄 | `data: {"tag": "green-B", "seq": 0}` | `data: {"tag": "green-B", "seq": 0}` |

공유 하네스 F10 `caddy_sse_and_http_blue_green`. `WinError 10054`에 의한 즉시 reset과 지연 종료의 비교는 제공된 원자료에서 **`NOT_RUN`**이다. F07에는 reload 거부와 이전 route 태그가 기록됐고, F10에는 두 조건 모두 `sseDroppedAfterReloadMs`와 `sseDropReason`이 `null`이다. HTTP 실패 두 건의 원인과 `0.8s` 설정의 인과 효과도 판정할 수 없다.

**Caddy가 보존할 수 있는 범위**는 유효한 다음 구성이 적용될 때까지의 기존 경로, 그리고 기존 handler와 upstream이 살아 있는 동안의 연결이다. `stream_close_delay`는 적용 대상 스트림의 구성 교체 시 종료를 유예하는 옵션이다. 설정값을 SSE 보존 시간이나 운영 권장값으로 채택하려면 실제 응답 종료를 별도로 검증해야 한다. 새 요청은 전환 후 후보로 라우팅할 수 있다. **Caddy가 보존할 수 없는 범위**는 기존 TCP/SSE 연결의 새 JVM 이전, JVM 메모리에만 있는 생성 작업의 이전, 유실 이벤트 replay, 그리고 이미 닫힌 연결의 복원이다. F10의 `green-B`, `seq: 0`은 후보에 대한 새 접속 증거다. 기존 API 클라이언트의 `attach=true` 경로는 유지하고, 같은 생성에 대한 재연결 성공은 동일한 세션·생성 ID와 이벤트 연속성을 확인한 경우에만 인정한다. 실제 Spring `/chat`의 동일 생성 재연결과 이벤트 연속성은 `NOT_RUN`이다. `docs/ops/port-engine-redesign-20261205/DIRECTIVE_CODEX.md:25`, 공유 하네스 F10

## 3. Spring Boot 3.3.4와 Windows listener 판별

| 변경 설계 | 적용 경계와 수락 조건 |
|---|---|
| **Graceful shutdown** | 기본 `server.shutdown=graceful`과 `spring.lifecycle.timeout-per-shutdown-phase=20s`를 사용한다. `20s`는 Spring의 종료 단계별 예산이다. 관리 MAIN은 기존 private-console 종료 경로를 보유한다. DEV의 `stop_dev()`는 현재 기본 `stop()`을 호출하므로, 관리 DEV에서 기존 graceful 경로를 사용하도록 제안한다. 종료 전 소유권, JVM 종료 신호 도달, 진행 중 요청 완료, PID 및 포트 해제를 격리 환경에서 확인한다. 실제 DEV 드레인은 `NOT_RUN`이다. `main/resources/application.yml:3-7`, `main/resources/application.yml:24-29`, `run/g2-runtime/manage.py:566-590`, `run/g2-runtime/manage.py:1100-1102`, `run/g2-runtime/manage.py:1198-1260` |
| **Meta Display 프로필의 포트 외부화** | `server.port`는 `${SERVER_PORT:18180}`, `management.server.port`는 `${MANAGEMENT_SERVER_PORT:18181}`, `netty.port`는 `${NETTY_PORT:18182}`를 제안한다. 관리 실행의 명시적 CLI와 management loopback bind를 보존한다. 비공개 개발 채팅은 loopback 주소와 역할별 허용 포트를 함께 요구하며 기본 허용 포트는 `18190`이다. 격리 후보에서 새 포트를 쓰는 경우에도 해당 프로세스에만 필요한 허용값을 제공하고 외부 요청 거부를 확인한다. 구성·접근 회귀 실행은 `NOT_RUN`이다. `main/resources/application-meta-display.yml:10-28`, `run/g2-runtime/manage.py:750-769`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:73`, `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java:100-105` |
| **`runtime_launcher_classify.py`의 `@argfile` 인식** | 관리 MAIN을 `UNKNOWN`/exit `2`로 판정한 경로를 교정한다. 실제 리스너 PID의 Java 인수를 토큰 단위로 해석하고, `@run/g2-runtime/runs/.../java.args`의 상대·절대 경로를 검증된 작업 디렉터리 기준으로 해석한다. 관리 루트 및 실행 영수증과 대조하고 `--awx.runtime.role=main`, 실행 ID, 대상 포트가 일치할 때 MAIN으로 판정한다. 경로 문자열이나 포트 번호만으로 소유권을 부여하지 않는다. 기존 Gradle 경로와 판정 코드 계약을 보존한다. 관리 MAIN·DEV·verify·외부/누락 argfile 회귀 실행은 `NOT_RUN`이다. `scripts/runtime_launcher_classify.py:36-46`, `scripts/runtime_launcher_classify.py:143-154`, `run/g2-runtime/manage.py:678-683`, `run/g2-runtime/manage.py:769-783` |
| **`proc-toolkit`의 `--listen`과 `TIME_WAIT PID 0`** | `--listen`을 `--who-owns`에도 전달하고 LISTEN 행으로 상태와 owner 목록을 계산한다. 일반 소켓 조회는 기존 출력 계약을 유지한다. `TIME_WAIT`의 PID 0은 소켓 상태 진단에 남길 수 있으며, LISTEN owner 또는 종료 후보로 사용하지 않는다. LISTEN의 PID가 미확인인 경우에는 점유 미확인으로 보류한다. 같은 포트에 LISTEN과 TIME_WAIT이 공존하는 경우, TIME_WAIT만 있는 경우, 미확인 LISTEN을 픽스처로 확인한다. 회귀 실행은 `NOT_RUN`이다. `proc-toolkit/pex/ports/ports.py:83-96`, `proc-toolkit/pex/ports/ports.py:107-160`, `proc-toolkit/pex/ports/ports.py:205-212`, `proc-toolkit/pex/ports/ports.py:236-245` |

## 4. Python worker 격리와 MCP 경계

`scoped_reload_router.py`는 변경 경로를 판별하고 기존 소유자에게 작업을 위임한다. `python_worker_ctl.py`는 해당 worker의 기동·상태·정지와 소유권 검증을 맡는다. D13이 확인한 단일 실행 잠금 공백은 **논리 worker ID 단위**로 메운다. 잠금 안에서 예상 세대와 현재 PID·생성 시각을 재검증하고, 후보가 별도 포트에서 준비된 뒤 소비 측 endpoint를 게시한다. 늦게 도착한 요청은 교체를 반복하지 않고 세대 불일치로 종료한다. sibling worker의 endpoint, PID, 작업 디렉터리에는 손대지 않는다. 소비자가 숫자 포트에 고정된 경우에는 검증된 기존 재시작 계약을 적용한다. `scripts/scoped_reload_router.py:357-370`, `scripts/python_worker_ctl.py:286-340`, `scripts/python_worker_ctl.py:667-689`, `scripts/python_worker_ctl.py:704-749`, `docs/ops/port-engine-redesign-20261205/workers/d13-restart-actor-census.md:41-56`

F12는 격리 hot-swap **1719.2 ms**, sibling PID 유지, sibling HTTP 정상 응답을 기록했다. F09는 요청 **4건**, 실제 재시작 **1건**, 중복 병합 **3건**을 기록했다. F08에서는 관리자가 종료된 뒤에도 worker가 HTTP **200**을 반환했다. 이 결과들은 각각 격리, 중복 병합, 관리자 장애 전파 방지의 수락 기준에 해당한다. 위 변경을 실제 worker controller 및 MCP 경로에 적용한 검증은 `NOT_RUN`이다. 공유 하네스 F08·F09·F12·F13.

| 인터페이스 | 통합 경계 |
|---|---|
| `agy_fleet` | 기존 fleet 조회·실행·리밸런스 인터페이스를 사용한다. 동일한 fleet/작업 ID와 영수증에 귀속하고, 포트 전환기는 fleet 상태의 별도 작성자가 되지 않는다. `scripts/agy_fleet_mcp.py:31-35`, `scripts/agy_fleet_mcp.py:518-542`, `configs/orchestration-zones.yaml:21-28` |
| `devin_sub` | 외부 관리 큐가 제출·ticker·결과·수락을 소유한다. 기존 exact-ID 상태·결과 조회로 복구하고, 종속 작업만 가용성에 따라 보류한다. `scripts/devin_offload_cli.py:32`, `scripts/post_boot_recover.py:1530-1539`, `data/agent-handoff/devin-sub/20261205-160042-read-only-inventory-mcp-bridges-e3dda7/result.md:112` |
| `awx-shared` | 기존 AWX 운영 MCP 경계를 사용한다. stdio 등록과 `awx-mcp-http`의 listener/포트 충돌 관계를 구분한다. MCP 상태로 Spring이나 Caddy의 재시작 권한을 추론하지 않는다. `configs/post-boot.d/awx-mcp.json:81-91`, `data/agent-handoff/devin-sub/20261205-160042-read-only-inventory-mcp-bridges-e3dda7/result.md:113` |

복구 진입점을 정리할 때 `spring-dev`의 `initialize-dev` 매핑은 실제 JVM 복구를 맡는 `manage.py ensure-dev`로 위임하는 방향을 검증한다. MAIN·DEV의 관리 경로는 `operation.lock`에 수렴하지만, `Demo1-ElevatedReload`는 해당 잠금 밖에서 Spring·DevWatch를 정지한다. TwinOllama `11435`, 두 OAuth keepalive, Hermes CMD/Ensure, MemHub watchdog도 기존 소유권과 별도로 감사해야 하는 중복 진입점이다. 통합 단계에서 이들을 새 manager에 흡수하거나 스케줄을 일괄 수정할 근거는 없다. `orphan_port_releaser.py --apply`와 legacy `start_rag_stack.ps1` reap은 전환이나 롤백의 실행 경로에서 제외한다. `run/g2-runtime/manage.py:107-121`, `run/g2-runtime/manage.py:1691`, `scripts/post_boot_recover.py:1494-1498`, `docs/ops/port-engine-redesign-20261205/workers/d03-ps-bat-schedtask-deps.md:56-82`, `docs/ops/port-engine-redesign-20261205/workers/d13-restart-actor-census.md:39-55`

## 5. 14개 도구와 50개 BAT 분류

**Merge는 내부 실행 권한이나 판정 로직의 수렴을 뜻한다. Archive는 파일·경로와 현재 호출 동작을 보존하는 보관 분류다. Orphan은 조사 범위에서 실운영 호출 체인과 실행 영수증을 찾지 못했다는 판정이다.** 제안 삭제 수는 **0개**다.

### 14개 도구

| 분류 | 도구 | 처리 및 근거 |
|---|---|---|
| **Keep · ACTIVE (5)** | `agent_port_lease.py`, `build_freshness_probe.py`, `smoke_isolated_jar.py`, `post_boot_recover.py`, `devin_fleet_rebalancer.py` | lease, 빌드 지문, 격리 smoke, 복구, fleet의 기존 책임을 유지한다. rebalancer는 `fixed_core`다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:19`, `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:24-25`, `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:27-30` |
| **Merge · WEAK (6)** | `safe_service_port_ctl.py`, `PortWait.ps1`, `port_aware_reload.ps1`, `scoped_reload_router.py`, `python_worker_ctl.py`, `port_registry.json` | 기존 명령과 호출 형태를 보존한다. listener·lease 판정의 의미를 맞추고 reload는 대상 owner에 위임한다. router는 결정, worker controller는 실행, registry는 선언을 맡는다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:18-23`, `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:31` |
| **Orphan · Archive/보존 (3)** | `verify_served_fresh.ps1`, `stack_evolution_advisor.py`, `agent_work_pipeline.py` | freshness 도구의 테스트 진입점, advisor의 pipeline 내부 import, pipeline의 CLI·카탈로그 등록을 보존한다. advisor는 pipeline에서 호출되지만, 그 체인의 실운영 진입점은 조사 범위에서 관측되지 않았다. `docs/ops/port-engine-redesign-20261205/workers/d02-python-tools-inventory.md:26-35`, `scripts/test_verify_served_fresh.ps1:3`, `scripts/agent_work_pipeline.py:48-49`, `scripts/agent_work_pipeline.py:107` |

### 루트 BAT 50개

D03이 인용한 원 감사의 50개 행을 전부 분류했다. 아래 표의 행 번호는 원 감사 파일의 줄 번호다. `docs/ops/port-engine-redesign-20261205/workers/d03-ps-bat-schedtask-deps.md:7-9`, `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:48-99`

| 분류 | 파일 | 원 감사 행 |
|---|---|---|
| **Keep · 관리 진입점과 메뉴 (4)** | `Start-RAG.bat`, `ForceRestart-RAG.bat`, `Start-Vibe.bat`, `Vibe.bat` | 63, 86–87, 97 |
| **Keep · 별도 Display 역할 (5)** | `Close-G2-Display.bat`, `Close-Meta-Display.bat`, `Start-G2-Display.bat`, `Start-G2-Owner-Token.bat`, `Start-Meta-Display.bat` | 54–55, 81–82, 85 |
| **Keep · 검증 및 진단 (11)** | `Debug-G2-Display.bat`, `Debug-Meta-Display.bat`, `Debug-RAG.bat`, `Debug-Session.bat`, `Read-RAG-Debug.bat`, `Status-RAG.bat`, `Verify-Chat-Fast.bat`, `Verify-Codex-Hotspots.bat`, `Verify-G2-Display.bat`, `Verify-Meta-Display.bat`, `Verify-RAG.bat` | 57–60, 72, 88, 90–94 |
| **Keep · 빌드 및 Git 유틸리티 (5)** | `gradlew.bat`, `Git-Guard-Fast.bat`, `Git-Ship-Easy.bat`, `Git-Ship-Main.bat`, `Git-Ship.bat` | 64–68 |
| **Keep · 운영 및 에이전트 유틸리티 (19)** | `Agent-Port.bat`, `Agent-Scope.bat`, `Bombard-Agents.bat`, `Doctor-Agents.bat`, `Doctor-Scripts.bat`, `Ops-Surface-Thin.bat`, `Pack-GPTPro.bat`, `Reclaim-Lease.bat`, `Run-Dot-Session-Manager.bat`, `Safe-Cleanup.bat`, `Signal-Digest.bat`, `Start-Codex-CLI.bat`, `Start-Grok-CLI.bat`, `Start-GrokBot-Memory.bat`, `Sub-Tool.bat`, `Vibe-Check.bat`, `Vibe-Max-Agency.bat`, `Watch-Agents.bat`, `Watch-Rtx3090.bat` | 50–51, 53, 61–62, 69–70, 73–76, 80, 83–84, 89, 95–96, 98–99 |
| **Merge · 호환 진입점 (2)** | `Close-RAG.bat`, `Port-Aware-Reload.bat` | 56, 71 |
| **Archive · 비활성 스텁 보존 (4)** | `Agy-Auth.bat`, `Start-Agy-CLI-Yolo.bat`, `Start-Agy-CLI.bat`, `Start-Agy-GrokBot.bat` | 52, 77–79 |
| **Orphan (0 지정)** | BAT 감사표는 역할과 호출 경로를 분류했다. 실운영 호출이 없다는 판정을 50개 전체에 추가로 적용하는 검사는 `NOT_RUN`이다. | 31–46 |

`Close-RAG.bat`은 DEV 정지 의미를 유지하고 관리 DEV 소유권이 확인된 호출에만 병합을 적용한다. `Port-Aware-Reload.bat`은 진단·검증 동작과 기존 인자를 유지하면서 변경 작업을 직렬화된 경로에 위임한다. `ForceRestart-RAG.bat`은 기존 managed bridge 진입점으로 보존한다. 이 분류는 진입점 재배선이나 기존 fallback 활성화를 수행한 결과가 아니다. `Close-RAG.bat:43`, `scripts/stop_rag_stack.ps1:171-172`, `Port-Aware-Reload.bat:40-42`, `scripts/port_aware_reload.ps1:222-230`, `ForceRestart-RAG.bat:45-55`

## 복잡도 증가·성능 저하·현행 유지 우위 반례 (Counterexamples)

1. **현행 구조를 유지하는 것이 더 나은 경우.** 직접 `18180`에 연결하는 기존 클라이언트, 하나의 JVM만 열 수 있는 데이터 자원, 검증된 단일 owner 복구에는 현재 관리 경로가 적합하다. F04의 같은 포트 재바인딩 p95는 **638.209 ms**, 새 임시 포트 블루·그린 p95는 **526.779 ms**로 각각 **10회** 측정됐다. 실제 Spring 이중 기동, DB 동시 접근, 직접 접속 클라이언트의 비용은 `NOT_RUN`이다. 이 표본만으로 MAIN 전환 방식을 바꿀 근거는 부족하다. `run/g2-runtime/manage.py:750-789`, 공유 하네스 F04.
2. **Python 전환으로 오히려 복잡도가 증가하는 경우.** JVM shutdown, 프로필 admission, 커넥터 관리까지 Python이 재현하면 Spring과 외부 controller가 같은 수명주기를 중복 관리한다. Windows 작업 스케줄러, mutex, 실행 환경을 사용하는 PowerShell 진입점도 전면 이식 시 재검증 범위가 넓어진다. 외부 프로세스 조율은 기존 Python에, 인프로세스 종료는 Spring에, Windows 실행 호환은 기존 진입점에 둔다. 전면 이식 비용은 `NOT_RUN`이다. `docs/ops/port-engine-redesign-20261205/workers/d01-java-lifecycle.md:57-74`, `scripts/post_boot_hubs_ctl.ps1:1231-1317`
3. **중앙 관리자가 새로운 SPOF가 되는 경우.** 모든 HTTP 요청과 worker 생존을 중앙 manager의 heartbeat에 묶으면 관리 장애가 데이터 경로 장애로 전파된다. F08에서는 manager가 종료된 뒤 worker가 HTTP **200**을 반환했다. 이 특성을 유지하려면 manager 부재가 새 전환을 멈추는 데 그쳐야 한다. 복구 시에는 실제 listener, owner 영수증과 Caddy route를 확인해 기존 상태를 인수한다. 전체 통합의 crash recovery는 `NOT_RUN`이다. 공유 하네스 F08·F11.
4. **분리된 도구가 서로 다른 상태를 관리하는 경우.** D04의 정적 레지스트리, 두 allocator의 별도 예약 목록, F11의 stale `running` lease를 각각 현재 상태로 해석하면 같은 포트에 상충하는 결정을 내린다. 관계 선언은 레지스트리, 실제 점유와 정지 권한은 listener·프로세스·owner 영수증, 게시된 경로는 Caddy readback으로 판단한다. 값이 어긋나면 해당 대상의 변경을 보류한다. 두 allocator를 함께 검증하는 통합 회귀는 `NOT_RUN`이다. `docs/ops/port-engine-redesign-20261205/workers/d04-legacy-port-dup.md:49-58`, `scripts/agent_port_lease.py:39-40`, `scripts/multiagent_sandbox_allocator.py:36-62`, 공유 하네스 F11.
5. **에이전트 병렬화가 오히려 전체 실행 성능을 떨어뜨리는 경우.** 같은 Gradle 빌드, 포트, 파일·상태 저장소, provider 슬롯을 겨냥하는 동시 작업은 경합과 재시도를 늘릴 수 있다. F01의 probe-then-launch는 **100회 중 22회** 충돌했고 bind-then-register는 **100회 중 0회** 충돌했다. F09에서는 같은 대상 요청 **4건** 중 **3건**이 병합됐다. 동일 대상의 변경은 직렬화하고 독립 검증만 병렬화한다. 전체 에이전트 처리량과 운영 자원 손익은 `NOT_RUN`이다. `run/g2-runtime/manage.py:107-121`, 공유 하네스 F01·F09.

문서 요구사항 여섯 항목을 대조했다. 별도 근거 확인 한 건인 `WinError 10054` 즉시 reset 대 지연 종료 비교는 기록 누락으로 `NOT_RUN`이다. 이 비교의 수락에는 동일 격리 조건에서 기존 스트림의 종료 시각과 예외 원인을 기록한 원자료가 필요하다.

LOOP_CHECKS: 6/7
