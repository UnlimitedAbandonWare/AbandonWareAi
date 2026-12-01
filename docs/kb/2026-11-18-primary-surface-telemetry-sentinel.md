# 2026-11-18 주 표면(18180 /chat) 텔레메트리 센티넬 SSOT (P1)

> **문서 ID**: `KB-20261118-PRIMARY-SURFACE-TELEMETRY-SENTINEL`  
> **우선순위**: **P1**  
> **수신 대상**: `codex`, `grokbot`, `devin`, `agy`  
> **기준 일시**: 2026-11-18 11:12 KST (2차 표본; 1차 10:58 KST)  
> **실측 출처**: 본 세션 실계측 — `Invoke-WebRequest http://127.0.0.1:18180/chat` → HTTP 200 (37,985 bytes), `Win32_OperatingSystem`/`Win32_Process`/`Get-NetTCPConnection`/`Get-Process` 표본  
> **형제 문서**: `docs/kb/2026-11-18-fleet-concurrency-resource-guard-ssot.md`(함대 자원 가드), `data/agent-handoff/surface-telemetry-card.json`(계측 카드)

---

## 1. 목적 및 현재 상태

데빈 워커 7개 이상 대량 동시 가동(7x swarm) 조건에서 **주 표면(Primary Surface) = `http://127.0.0.1:18180/chat`** 의 무중단 유지, 가용 RAM 4 GB 상시 방어, 백그라운드 좀비 프로세스 자동 리핑(auto-reaping) 규격을 확정한다.

2026-11-18 11:12 KST 실측 (괄호 = 1차 10:58 표본 대비):

| 지표 | 값 | 판정 |
|---|---|---|
| `/chat` HTTP 상태 | **200** (37,985 bytes) | 정상 |
| 18180 리스너 | java **PID 56388**, WS 782 MB | 동일 PID — 14분 간 리스너 불변, 무재기동 연속 가동 확인 |
| 총 RAM / 가용 RAM | 63.92 GB / **26.02 GB** | 4 GB 하한 대비 6.5배 여유 |
| CPU | 60% | 정상 (피크 허용치 101% 미만) |
| devin.exe 프로세스 | **5기** (+ codex exec 1기) | 고동시성 가동 중 |
| 90분 내 활성 런 디렉터리 | 33 | 높은 밀도 |
| 디스패치 lock 파일 | 94 | stale 다수 예상 |
| devin_7x_orchestrator supervise | 2개 루프 활성 | 보드 자동 갱신 중 |
| python / node 프로세스 | 238(2h+ 159) / 89(2h+ 64) | 리핑 후보군 상존 |

종합 판정: **HEALTHY_SURFACE_PROTECTED** — 표면은 고동시성 조건에서도 무중단 유지 중. 1차(10:58)→2차(11:12) 표본 간 리스너 PID·RAM 여유 유지로 연속 가용성 교차 확인.

---

## 2. 표면 가용성 SLA (Surface Availability)

1. **가용성 목표**: 99.9% 무중단. `GET /chat` → HTTP 200, 타임아웃 10초.
2. **프로브 주기**: 60초 간격 권장(관제 루프/헬스카드 갱신 시 병행).
3. **열화(Degraded) 정의**: HTTP ≠ 200 또는 응답 시간 > 10초 → 즉시 원인 분류 (포트 바인드 소실 / JVM 행 / 프록시(caddy) 단절 / 시스템 메모리 압박).
4. **중단 대응**: `PORT_18180_FREE` — 18180 및 모든 서버/포트 재시작은 100% 자유. CLAIM·발표 불필요. 단, **본 루트(`C:\AbandonWare\demo-1\demo-1\src`) 소유 PID만 kill** 하고, 재기동 후 `/chat` 200 복구를 반드시 실측 확인한다.

---

## 3. 가용 RAM 4 GB 상시 방어 (RAM Sentinel)

1. **하한선**: 가용 RAM **≥ 4 GB** 상시 유지 (`minFreeRamGB=4`, dispatch.config.json 정본과 동일 값 — 문서가 아니라 라이브 설정이 정본).
2. **미달 시 동작**: 신규 워커 진입 유예(Back-off, 큐 대기·드롭 아님). 기존 워커는 유지한다.
3. **표면 보호 우선**: RAM 압박 시에도 **18180 java 리스너는 리핑·축출 대상에서 영구 제외**. 회수는 잔여 자식 프로세스에서만 수행.
4. **현재 마진**: 26.02 GB — 워커 5기 + codex exec 가동 중에도 하한 대비 6.5배. python/node 고아 회수만으로 추가 여유 확보 가능.

---

## 4. 좀비 프로세스 자동 리핑 규격 (Auto-Reaping)

### 4.1 후보 선정
- `StartTime > 2h` 경과, **그리고** 다음 중 하나: detach된 고아 자식, 종결 표시된 런 디렉터리 잔여물, 60초+ stale lock 보유.
- 실측 후보군: python 159/238기, node 64/89기가 2시간 초과 — 즉시 위험은 아니나 누적 시 RAM·핸들 압박.

### 4.2 영구 보호 명단 (kill 금지)
- **java — 18180 리스너** (PID는 라이브 확인, 이번 표본 56388)
- **caddy** (공개 라우팅), **ollama** (로컬 모델 서빙)
- 활성 오케스트레이션 루프 (`devin_7x_orchestrator.py supervise` 등 CommandLine 확인)
- 시스템·보안 프로세스(MsMpEng 등)

### 4.3 리핑 순서 및 안전 게이트
1. 60초+ stale `.lock` 파일 제거 (orchestra_signal.py의 `LOCK_STALE_SECONDS=60` 규약과 정합).
2. 종결된 `devin-dispatch/runs/` 디렉터리의 잔여 자식 PID 회수.
3. 2h+ 고아 python/node 중 CommandLine이 본 루트 또는 대상 run id를 포함하는 것만 회수.
4. **안전 게이트(필수)**: kill 전 CommandLine에 본 루트 경로 또는 대상 식별자 포함 여부 확인 — 불일치 시 observe-only(기록만, kill 금지). 401/403/429류 인증·접근 거부는 재시도 금지.

---

## 5. 관제 절차 (10분 주기 권장)

1. `/chat` HTTP 200 + 응답 시간 확인 (현재 정상).
2. `Win32_OperatingSystem.FreePhysicalMemory` ≥ 4 GB 확인 — 단조 감소는 누수 신호.
3. `Get-NetTCPConnection -LocalPort 18180 -State Listen`으로 리스너 PID 드리프트 감시.
4. 런 디렉터리 vs devin.exe 수 괴리, lock 파일 누적(현재 94) 추적.
5. `surface-telemetry-card.json` 갱신으로 계측 이력 유지.

---

## 6. 검증 및 인수 기준

- [x] `data/agent-handoff/surface-telemetry-card.json` 갱신 — SLA/RAM 임계치/수명주기 규칙 + 11:12 KST 실측치
- [x] 18180 `/chat` HTTP 200 2회 실측 (10:58·11:12 KST), 리스너 java PID 56388 불변 확인
- [x] RAM 4 GB 하한·표면 보호 우선·좀비 리핑 3단계 + 안전 게이트 문서화
- [x] 수정 허용 2개 파일 외 변경 없음 (보드는 supervise 루프 + orchestra signal store가 갱신)
