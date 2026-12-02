# 고동시성 플릿 운영 중 18180 /chat 표면 무중단·보호 지침

> **기준 일시**: 2026-11-18 KST  
> **SSOT 근거**: `data/agent-handoff/fleet-surface-health-card.json`, `dispatch.config.json`, `LIVE_STATE.md` §0~1, `docs/kb/DEVIN-FLEET-CAPACITY-SPECS.md`  
> **상태**: ACTIVE

---

## 1. 목적

Devin 작업자(worker) 6개 이상이 동시에 가동되는 대량 동시성 상황에서도
주 표면 `http://127.0.0.1:18180/chat` (공개 `https://abandonwareai.kro.kr/chat`) 이
무중단으로 응답하고, RAG JVM의 힙/인덱스 메모리가 보존되며, 시스템 여유 RAM 4GB 이상이
항상 방어되도록 하는 운영 기준을 정의한다.

## 2. 표면 가용성 판정 기준

- **프로브**: `Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 http://127.0.0.1:18180/chat` 를 3회 이상 표본 측정.
- **PASS**: 모든 표본 HTTP 200 이고 중앙값 지연 ≤ 2000 ms.
- **DEGRADED**: HTTP 200 이지만 중앙값 지연 2001~10000 ms, 또는 표본 중 1회라도 타임아웃/비2xx.
- **DOWN**: 연결 거부, 또는 전 표본 비2xx.
- **주의**: `/actuator/health` 는 404 이므로 프로브로 사용 금지. interview 페이지(`static/assets/interview/*`)는 로컬 디버그 전용이며 주 표면 판정 근거가 아님.

## 3. RAM 방어 3단계

| 단계 | 조건 | 조치 |
|---|---|---|
| 정상 | 여유 RAM ≥ 8GB | 평시 운영. 작업자 추가 허용(단, 인스턴스당 여유 4GB 필요 = `minFreeRamGB`). |
| 주의 | 4GB ≤ 여유 RAM < 8GB | 신규 작업자는 큐 대기. 유휴 셸/노드 프로세스부터 정리. |
| 방어 | 여유 RAM < 4GB | 신규 투입 중지. 작업자/자식 프로세스 정리. **18180 JVM은 마지막까지 건드리지 않음.** |

- 시작 간격 `startStaggerSec` ≥ 10초 유지(WMI/프로세스 폭주 방지).
- 수치는 문서 암기가 아니라 실제 `dispatch.config.json`과 라이브 측정값에서 읽는다.

## 4. 프로세스별 RAM 임계값

| 대상 | 정상 범위 | 경고 | 조치 |
|---|---|---|---|
| 18180 표면 JVM | WS ≤ 2.0GB | > 4.0GB | 힙/RAG 캐시 압력 의심. 재시작은 FREE이나 **이 루트 소유 PID만** 종료 후 재프로브. |
| Devin 작업자 인스턴스 | ≤ 1.5GB/개 | - | 신규 인스턴스는 여유 RAM ≥ 4GB일 때만 투입. |
| node/node_repl 집계 | - | > 10GB | 플릿 측 최대 소비자. 유휴 셸·작업자부터 트림. |
| 시스템 여유 | ≥ 4GB | < 4GB | §3 방어 단계 진입. |

## 5. RAG 메모리 보존 규칙

- 18180을 소유한 java 프로세스는 채팅+RAG 인덱스를 힙에 상주시키는 **보호 대상 1순위**다.
- RAM 압력 시 정리 순서: 유휴 셸 → 완료된 작업자 잔여 프로세스 → node 집계 → (최후) 표면 JVM.
- 표면 JVM을 재시작할 경우 반드시 이 루트의 포트를 실제로 Listen 중인 PID만 확인·종료하고, 기동 후 `/chat` 3회 표본 HTTP 200 확인 전까지 GREEN 보고 금지.

## 6. Fail-soft 운영 규칙

- 인증 401/403/429 응답은 재시도 금지(중지 신호). 표면을 향한 재시도 폭풍을 예방한다.
- 외부 유료 API 실호출 금지. 표면 확인은 로컬 `127.0.0.1:18180` 프로브로만.
- 표면 프로브가 DEGRADED면 P1, DOWN이면 P0 `devin-signal`을 `scripts/orchestra_signal.py new`로 grokbot에 발행하고 보고는 PARTIAL 처리.
- 측정하지 않은 항목은 반드시 `NOT_RUN` + 사유로 기록. 추정 PASS 금지.

## 7. 실측 스냅샷

### 12:26 KST (1차, run `...-1212` 선행 런)
- RAM: 총 63.92GB / 여유 24.04GB — 4GB 게이트 대비 6배 여유.
- CPU: 49%.
- 표면: java PID 89324, WS 0.93GB, 12:20:24 기동 이래 `/chat` 5/5 HTTP 200, 지연 44–72ms(중앙값 48ms).
- 플릿 부하: devin.exe 14, java 17, node 90, node_repl 67 동시 상주 하에 표면 정상.

### 12:37 KST (2차 재검증, run `unlimited-6x-d5-fleet-surface-sentinel-20261118-1212` `_27cefaa7`)
- RAM: 총 63.92GB / 여유 23.27GB — 게이트 4GB 대비 ~5.8배 여유.
- CPU: 87% (플릿 고부하 구간).
- 표면: 동일 java PID 89324, WS 0.97GB(드리프트 +0.04GB), `/chat` 5/5 HTTP 200, 지연 57–155ms(중앙값 71ms).
- 판정: **HEALTHY** — CPU 87%·devin.exe 14 상주의 고부하에서도 표면 무중단 및 RAM 방어 조건 충족 재확인. JVM 재기동 없이 동일 PID 연속 서빙 = RAG 힙/인덱스 보존 확인.

### 12:40 KST (3차 재검증, run `unlimited-6x-d5-fleet-surface-sentinel-20261118-1218` `_0cf90b66`)
- RAM: 총 63.92GB / 여유 24.04GB — 게이트 4GB 대비 ~6배 여유.
- CPU: 80% (플릿 고부하 지속).
- 표면: 동일 java PID 89324, WS 0.97GB(드리프트 0), `/chat` 5/5 HTTP 200, 지연 48–217ms(중앙값 53ms, 첫 샘플 웜업 217ms).
- 플릿 부하: devin.exe 10, java 19, node 95(집계 WS 3.22GB), node_repl 2, devin 집계 WS 0.67GB.
- 판정: **HEALTHY** — 3틱 연속 동일 PID 89324 무재기동 서빙 = RAG 힙/인덱스 보존. node_repl 67→2 감소는 선행 런 카운트 방식(집계 추정)과의 차이로, 이번 틱은 CommandLine 기준 실측.

## 8. 운영 체크리스트 (sentinel tick)

1. 여유 RAM / CPU 측정 → §3 단계 판정.
2. `/chat` 3~5회 표본 프로브 → §2 판정.
3. 임계 초과 시 카드(`fleet-surface-health-card.json`)의 fail-soft 규칙 실행.
4. DEGRADED/DOWN → grokbot P1/P0 신호 + 채널 1줄 보고.
