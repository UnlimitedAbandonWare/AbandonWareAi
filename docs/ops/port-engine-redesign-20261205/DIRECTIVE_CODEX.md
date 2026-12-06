주 스킬: demo1-swe21-sol-orchestrator · 가드: demo1-cross-subsystem-guard

[ANTI-STOP] 이 지시서는 읽고 끝내는 것이 아니라, 아래 작업을 실제로 수행하고 검증하는 실행 지시서입니다.
[CODEX 지시서] 동적 포트 탈착·교체 엔진 재설계 (SOL 6.2 ×5 + Devin ×20) — 2026-12-05 20:25 KST
파일 ID: PASTE_CODEX_PORT_ENGINE_REDESIGN_20261205
Project Root: C:\AbandonWare\demo-1\demo-1\src
금지 (이 작업 전체): MAIN(18180) 재시작·배포 0 · caddy.exe 재시작 0 · commit/push/add -A 0 · 비밀값 출력 0 · 유료 호출 0 · 기존 API 클라이언트·공급자 연결·검증 테스트 삭제/영구 비활성화 0 · Java 핵심(RAG/GraphRAG/라우팅/인증) 재작성 0
COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용
Fleet: plan `data/agent-handoff/devin-fleet/agy-2137ed5bc77022173a66babf.plan.json` → manifest `agy-2137ed5bc77022173a66babf.fleet-progress.json` (executionOwner=codex, handoff_only)

## 0. 목표 (한 문장)
서버·워커·도구의 "논리 서비스 ID ↔ 물리 포트·PID"를 분리하고 재시작 권한을 한 경로로 모으는 구조를, **기존 Python/PowerShell 도구를 재사용한 최소 실험과 측정**으로 후보 A~F 중 채택·기각 판정하고, 우위가 입증된 변경만 DEV/PREVIEW에서 적용·검증한다. "Python 전환" 가설은 측정으로만 채택한다.

## 1. 라이브 사실 (Antigravity 읽기 전용 확인, 2026-12-05 20:21~20:25 KST)
- 탐색 대상 14개 **모두 존재** (아래 §2 해시 표). 호출자 수는 `rg -l` 정적 참조 기준(테스트 제외, 동적 호출 미포함):
  - 핵심 축: `agent_port_lease.py` 22 · `safe_service_port_ctl.py` 11(`chat_patch_verify_cycle.py`, `rag_server_coord.py`, `bench_spring_dev_cycle.py`) · `devin_fleet_rebalancer.py` 11 · `build_freshness_probe.py` 8 · `post_boot_recover.py` 7(`configs/startup.json`, `install_post_boot_task.ps1`) · `PortWait.ps1` 6(lanes: G2Lane, MetaDisplayLane)
  - 약결합: `port_aware_reload.ps1` 3 · `agent_work_pipeline.py` 3 · `python_worker_ctl.py` 2 · `smoke_isolated_jar.py` 2(정적 참조는 도구 선택기뿐) · `port_registry.json` 2(`multiagent_sandbox_allocator.py`, `scoped_browser_smoke.py`; **최종 수정 11-10 → 라이브 포트와 불일치 의심**) · `scoped_reload_router.py` 1 · `stack_evolution_advisor.py` 1
  - **`verify_served_fresh.ps1` 정적 호출자 0** → 고아 후보(삭제 아님, 판정 대상)
- 재시작/복구 행위자 후보(Windows 예약 작업, Ready/Running): `AWX-G2-Dev-Recovery`, `AWX-G2-Main-Recovery`, `AWX-PostBootRecovery`, `AWX-Preview-Refresh`(Running), `AWX-HubsEnsure`, `AWX-HermesEnsure`, `AWX-RuleBreakerEnsure`, `GrokBot-ZombieWatch-Watchdog`, `MemHubWatchdog`, `GrokTelegramBridge-Recovery`. `AgyAutoTriggerTick`은 Disabled. → 레거시 재시작 경쟁의 1순위 조사 대상.
- 18180: HTTP 200 (listen PID 30908, LIVE_STATE 20:06). Free RAM 30 GB, CPU 40~55 %. Devin 신규 입장 16, 활성 Devin 7.
- **동시 진행 중인 겹치는 함대(재출격 금지, 결과 인용)**:
  - `agy-5f92dfe3` d11 mcp-scripts-automation-inv · d12 mcp-script-consolidation-map · d13 server-port-runtime-audit · d14 runtime-lifecycle-hygiene · d17 deadcode-deps-dup-audit (supervisor RUNNING, PASS 11/FAIL 2)
  - `agy-e310ed71` d05 duplicate-inactive-tools-audit · d09 ownership-conflict-fence-audit · d18 concurrency-contention-recovery · d19 before-after-perf-cost-metrics
  - `agy-8e4160d3` d06 lease-contention-verify · d09 supervisor-restart-path-audit · d26 multiagent-cascade-verify
- 웹 근거: Caddy reload 시 WebSocket/SSE 같은 장시간 스트림은 기본 즉시 종료되며 `reverse_proxy { stream_close_delay }`로 유예만 가능 → "Caddy 대상만 바꾸면 기존 연결이 이전된다"는 가정은 **WRONG**. Spring Boot는 `server.port=0` + `WebServerInitializedEvent`로 실제 바인딩 포트 확인, `server.shutdown=graceful` + `spring.lifecycle.timeout-per-shutdown-phase`로 진행 중 요청만 유예.

## 2. 기준 해시 표
| 경로 | sha12 | git | 권한 |
|---|---|---|---|
| scripts/safe_service_port_ctl.py | 47e6733dd098 | - | 읽기 (수정은 S5 승인 후) |
| scripts/agent_port_lease.py | ae3593983754 | - | 읽기 (수정은 S5 승인 후) |
| scripts/port_reload/PortWait.ps1 | 28016a42dfaa | - | 읽기 |
| scripts/port_aware_reload.ps1 | 3c12e32fb07a | - | 읽기 |
| scripts/scoped_reload_router.py | 6aa2af95f739 | - | 읽기 |
| scripts/python_worker_ctl.py | de6cf5b6721f | - | 읽기 |
| scripts/build_freshness_probe.py | cdb9f0c40f8d | - | 읽기 |
| scripts/smoke_isolated_jar.py | 09338ce62369 | - | 읽기·실행(격리 포트) |
| scripts/verify_served_fresh.ps1 | 6e2a8538704d | - | 읽기 |
| scripts/post_boot_recover.py | 8edb1854c7d8 | - | 읽기 |
| scripts/stack_evolution_advisor.py | 3d0c8a1faa68 | - | 읽기 |
| scripts/agent_work_pipeline.py | d2be05e63b71 | - | 읽기 |
| scripts/devin_fleet_rebalancer.py | c5f7b686a479 | - | 읽기 |
| scripts/port_reload/port_registry.json | fe577f093360 | - | 읽기 |
| docs/ops/port-engine-redesign-20261205/workers/*.md | 신규 | - | 생성 (워커별 1파일) |
| src/main/java/**, frontend, Caddyfile | - | - | 금지 (S5 별도 승인) |

## 3. 입력 판정표 (사용자 초안의 가설)
| 주장 | 판정 | 근거 |
|---|---|---|
| 과거 도구 14종이 실제로 존재한다 | RIGHT | §2 해시 표 (Test-Path 20:24) |
| 포트 관리가 주로 Java에 있다 | UNVERIFIED (반대 정황) | 포트·리스·재시작 도구 대부분이 이미 Python/PS (`scripts/*`). Java 쪽 포트 의존은 D01이 확인 |
| Python 전환이 유연성을 높인다 | UNVERIFIED | 측정 전. 실행 제어부는 이미 Python이므로 "전환"보다 "통합" 문제일 가능성 → SOL-01/05가 판정 |
| watchdog과 중앙 관리자가 경쟁했다 | UNVERIFIED (정황 강함) | 복구/Ensure 예약 작업 10개 공존 (§1) |
| Caddy 대상 변경으로 기존 연결이 이전된다 | WRONG | Caddy 공식 문서 stream_close_delay |
| port_registry.json이 현재 SSOT다 | STALE 의심 | 11-10 이후 미수정, 참조 2곳 |

## 4. SOL 6.2 배치 (codex_dispatch.ps1, gpt-6.2-sol)
| SOL | 역할 | 입력 | 산출 (docs/ops/port-engine-redesign-20261205/) |
|---|---|---|---|
| SOL-01 | 아키텍처·Java/Python 역할 재정의, 후보 A~F 비교표 | D01·D02·D03·D12 | `sol01-architecture.md` |
| SOL-02 | 논리 ID↔물리 포트 분리, 리스 스키마(서비스ID·PID·생성시각·exe·포트·환경·소유·빌드해시·세대·상태) | D04·D05·D06·D08·D15 | `sol02-port-lease.md` |
| SOL-03 | Spring·Caddy·Python·MCP 통합, 기존 그래프/레지스트리로 충분한지 | D09·D11·D12 | `sol03-integration.md` |
| SOL-04 | 성능·장애 복구·간섭, 상태기계 11상태와 단일 재시작 권한 | D07·D10·D13·D14·D16·D17 | `sol04-recovery-perf.md` |
| SOL-05 | 독립 반례·기각·최종 수락 (다른 SOL/Devin 결론을 그대로 채택하지 않음) | 전 산출 + 측정 원자료 | `sol05-verdict.md` |
- SOL-01~04는 각 개선안마다 **"복잡도 증가·성능 저하 가능성"** 절을 필수로 쓴다. SOL-05는 측정 원자료가 없는 개선 주장은 REJECT.
- 동시 SOL은 2부터 시작해 호스트 여유에 따라 늘린다. SOL-05는 S4에서만 착수(독립성 유지).

## 5. 단계(WP)와 Devin 배치 — 상세는 plan.json의 `after` 의존성
- WP1 [Devin A파: D01 D02 D03 D04 D12 D13 D16, 읽기 전용 + D16 격리 측정] 기존 구조·메모리·중복 인벤토리 → SOL-01/02 입력
  - 겹치는 함대 산출을 먼저 읽고 인용, 같은 분석 반복 금지.
  - 완료 조건: 워커별 표에 file:line 앵커, 호출 그래프, 활성/고아/중복 판정.
- WP2 [SOL-01~04] 후보 A~F 비교 설계 + 반례. 완료 조건: 후보별 변경 파일·위험·측정 계획 표.
- WP3 [Devin B파: D05 D06 D07 D08 D09 D10 D11 D14 D15 D17 D18] 격리 개념 검증(임시 포트·var/port-engine-poc/<worker>/ 증거, MAIN·caddy 무접촉)
  - 장애 12종(사용자 초안 §10)을 D17이 격리 환경에서 실행. 각 시나리오 PASS/FAIL/NOT_RUN + 원자료.
- WP4 [SOL-05] 측정 원자료로 채택/기각. 평균 외 중앙값·p95·최악 사례 필수. 지표 12종(초안 §9)에서 측정 안 한 항목은 NOT_RUN.
- WP5 [Codex + Devin C파: D19 D20] SOL-05가 ACCEPT한 변경만 별도 file-disjoint 스펙(`replaces=` 아님, 신규)으로 적용 → D19 회귀, D20 DEV/PREVIEW 종단(웹·인증·RAG·GraphRAG·MCP·빌드 갱신). HTTP 200·프로세스 존재만으로 PASS 금지 — 빌드 지문(build_freshness_probe) + 기능 응답 내용 확인.
- 공개 MAIN 재시작·배포는 이 지시서 범위 밖(사용자 별도 승인).

## 5-1. Acceptance (완료 기준)
- PASS: 기존 정상 서비스 기능 유지 · 포트 소유권(PID+생성시각+exe) 검증 · 신규 서버 실제 기능 응답 확인 · 기존 요청/SSE 처리 정책 보존 · 실패 시 이전 구조 복귀 시연 · 간섭/중복 재시작 감소가 측정으로 확인 · 전환 비용을 상쇄하는 이점이 중앙값·p95로 확인.
- NOT_RUN: 실행하지 않은 시나리오·지표 (PASS로 바꾸지 않음). HTTP 200·프로세스 존재·워커 자기 보고만으로는 PASS 아님(`common_verifier.py` 재확인).
- REJECT: 측정 원자료 없는 성능/절감 주장, MAIN·caddy 접촉, 기존 클라이언트·테스트 삭제.
- WP별: WP1 = 7개 워커 보고서 file:line 앵커 완비 · WP2 = 후보 A~F 표에 위험·반례·측정계획 · WP3 = 장애 12종 각 PASS/FAIL/NOT_RUN + 원자료 · WP4 = sol05-verdict에 후보별 ACCEPT/REJECT와 근거 지표 · WP5 = D19 회귀 0 + D20 DEV/PREVIEW 기능 내용 확인 + 18180 PID 불변.

## 6. 검증 명령 블록
cd C:\AbandonWare\demo-1\demo-1\src
python -B scripts/brief_lint.py --file docs/ops/port-engine-redesign-20261205/DIRECTIVE_CODEX.md; "exit=$LASTEXITCODE"
python -B scripts/devin_fleet_orchestrate.py advance --manifest data/agent-handoff/devin-fleet/agy-2137ed5bc77022173a66babf.fleet-progress.json; "exit=$LASTEXITCODE"
python -B scripts/common_verifier.py --help; "exit=$LASTEXITCODE"   # 워커 PASS는 claim, 공통 검증기로 재확인

## 7. lease · journal
- 이 계획의 Devin 쓰기는 `docs/ops/port-engine-redesign-20261205/workers/<worker>.md`와 `var/port-engine-poc/<worker>/`뿐(파일 분리). scripts/·main/java 수정은 WP5 신규 스펙에서 `agent_scope_lease.py claim` 후에만.
- 겹치는 함대가 같은 파일을 쥐면 BLOCKED_LEASE, 우회 금지.

## 8. 루프 · 이관
- 원인당 자가 수정 ≤3회. 401/403/429 재시도 0. DELIVERY_UNKNOWN은 기존 run ID로 회수 후 판단.
- 이미 PASS한 겹치는 함대 산출은 재검증하지 않고 인용.

## 9. 종료 상태 (하나만)
DONE_OFFLINE(WP1~4 + 판정) | DONE_LIVE(WP5 DEV/PREVIEW 통과) | BLOCKED_LEASE | NOT_RUN_ENV | APPROVAL_REQUIRED

## 10. 보고 표 (Orchestra 반환)
| 항목 | 결과 | 증거 경로 |
| 후보 A~F 판정 (채택/조합/기각) | | sol05-verdict.md |
| Python 전환 가설 | 채택/부분/기각 + 근거 지표 | |
| 통합·고아 정리 목록(삭제 아닌 제안) | | D18 |
| 단일 재시작 권한 경로 | | sol04 |
| 장애 12종 결과 | | D17 |
| 지표 12종 (중앙값/p95/최악) | | D16·D17 |

## 11. 사용자 결정 (최대 6개, 권장값 먼저)
- U-1 WP5 적용 범위 — (a) 권장: scripts/ 도구 통합만, Java는 포트 외부화 설정까지 (b) Java 생명주기 코드 포함 (c) 판정까지만
- U-2 고아/중복 도구 처리 — (a) 권장: 비활성 표시+보관(삭제 0) (b) 판정 문서만
- U-3 복구 예약 작업 통합 — (a) 권장: 단일 재시작 권한으로 위임하고 기존 작업은 Disabled 전환 제안까지 (b) 현행 유지

근거 SSOT: AGENTS.md, GEMINI.md(공개 /chat 작업 지휘·데이터 및 운영 보호), data/agent-handoff/LIVE_STATE.md, docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md
