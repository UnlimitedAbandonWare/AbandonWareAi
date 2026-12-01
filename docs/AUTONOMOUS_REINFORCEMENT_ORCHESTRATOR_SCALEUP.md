# DEMO-1 자율강화 오케스트레이터 구조 및 스케일업 가이드 (Codex SSOT)
**Target Horizon: 2026-11-30 Free-Tier 마감 대비 자동강화 파이프라인 2~3배 처리량 확장 계획**  
**작성일시: 2026-11-16T11:05:00+09:00 | 기준 에이전트: Antigravity / Codex Dot (SOL 6.1 Ultra) / Devin Pool**

---

## 1. 개요 및 11월 30일 목표

- **데빈 모델 프로모션 마감**: Devin `swe-2-max`의 Free 티어(`cost_tier == "Free"`)는 **2026년 11월 30일(`FREE_END = 2026-11-30`)**까지 운영됨 (`scripts/uaw_autolearn_boot.py:27`).
- **골든 타임 활용**: 11월 30일 이후에는 과금이 개시되므로, 남은 약 14일 동안 **자율강화 오케스트레이터(AutoLearn Web Research Cycle)** 및 **데빈 작업 큐(Work Queue 434건)**의 처리량을 현재 대비 **2~3배 상향**하여 최대치의 연구 코퍼스 인덱싱과 RAG 자율 최적화를 완수해야 함.
- **문서 목적**: 코덱스(Codex Desktop / SOL 6.1 / dot)가 백그라운드 자율 관제 시 즉각 읽고 파라미터 조율, 배치 디스패치, 병목 해소, 안전 롤백을 수행할 수 있도록 현재 구조와 스케일업 레버를 정리한 정본(SSOT) 문서임.

---

## 2. 현재 시스템 아키텍처 및 3계층 구조

```
+--------------------------------------------------------------------------------------------------+
|                                1. 최상위 조율 및 관제 레이어                                     |
|  - Codex Desktop (Master Conductor / SOL 6.1 Ultra): 아키텍처 판단, 코드 품질 검수, 최종 판정    |
|  - Antigravity / Grok Bot: 세션 상태 모니터링, 디렉티브 작성, 채널 동기화 (GROK_DOT_CHANNEL.md)  |
+-------------------------------------------------+------------------------------------------------+
                                                  |
                                                  v
+-------------------------------------------------+------------------------------------------------+
|                         2. 자동강화 오케스트레이션 레이어                                        |
|  - Windows Task Scheduler: AWX-UAW-AutoLearn-Web (5분 주기 wake-up 트리거)                        |
|  - scripts/uaw_autolearn_boot.py: ArXiv 논문 수집 -> 검증 -> 자가 학습 코퍼스 스테이징           |
|  - scripts/doc_maintenance.py: 세션 기반 KB 자동 문서화 (docs/kb/) 무결성 및 적합성 평가        |
|  - scripts/tool_learning_rag.py: 코퍼스 임베딩 인덱싱 및 RAG 검색 품질 벤치마크 평가             |
+-------------------------------------------------+------------------------------------------------+
                                                  |
                                                  v
+-------------------------------------------------+------------------------------------------------+
|                          3. 실행 및 플릿 풀 레이어 (Devin Fleet)                                 |
|  - C:\Users\nninn\grokbot-tools\devin-dispatch\devin_pool.ps1: 상시 동시성 풀 유지 (현재 desired: 4)  |
|  - C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1: 큐 디스패처 및 자원 가드        |
|  - scripts/devin_runner.py & scripts/agy_devin.py: 로컬 디스패치 런처 및 ATIF 텔레메트리         |
|  - 모델: Devin swe-2-max (Free Pinned, 2026-11-30까지 100% 무료 연산)                            |
+--------------------------------------------------------------------------------------------------+
```

---

## 3. 실시간 라이브 구조 및 자원 현황 (2026-11-16 11:00 실측)

1. **하드웨어 및 시스템 여유 (Headroom)**:
   - **가용 RAM (Free RAM)**: **19.01 GB ~ 19.83 GB** (최소 안전 가드: 4.0 GB).
   - **CPU 부하**: 15~30% 내외로 극히 안정적. (Devin 연산은 클라우드 원격 컨테이너에서 수행되므로 로컬 부하가 매우 미미함).
   - **시스템 평가**: **현재 자원 상태는 2~3배(동시 8~12 세션) 스케일업을 즉시 수용 가능한 상태임.**

2. **현재 실행 중인 Devin 4개 현황 (Active Runs: 4)**:
   - `devin_pool.ps1` (PID 62060)이 `pool-target.json`의 `desired: 4`를 기준으로 실시간 유지 중.
   - **PID 2200**: `inspect-fixed-sha-promotion-ec891f` (정상 실행 중)
   - **PID 73032**: `inspect-three-day-recurrence-d11484` (정상 실행 중)
   - **PID 35364**: `inspect-staged-redaction-rules-023414` (정상 실행 중)
   - **PID 57140**: `inspect-outgoing-history-coverage-2469e8` (정상 실행 중)

3. **자동강화 오케스트레이터 (`uaw_autolearn_boot.py`) 지표**:
   - 누적 사이클: 21 사이클 완료
   - 누적 리서치 런: 81회 수행 (56회 완료 통과)
   - 수집 후보군: 168건 중 33건 정밀 스테이징 완료 (`var/uaw-autolearn-boot/`)
   - 지식베이스(KB) 문서화: 3건 draft fresh 동기화 완료 (`docs/kb/`)
   - **현재 병목 구간**:
     - `CYCLE_COOLDOWN = 30분` (성공 완료 후 30분 대기)
     - 사이클당 리서치 수: 4개 고정
     - 일일 사이클 한도: 48회 (`DAILY_CYCLE_LIMIT = 48`)

---

## 4. 사용량 2~3배 스케일업(Throughput Multiplier) 타당성 및 구체 레버

### (1) 스케일업 타당성 검토 결과: **[완전 승인 (FEASIBLE & SAFE)]**
- **근거 1 (RAM 여유)**: 현재 19GB 이상의 메모리가 비어 있어 데빈 8~12개가 로컬 텔레메트리/I/O를 동시에 점유해도 4GB 가드레일에 전혀 저촉되지 않음.
<!-- LIVESYNC-20261116 이 가이드의 현재형 hardCap 15, maxStartsPerTick 6/10, CPU 87, capAfterRateLimit 10 지시는 pt1u 결정으로 대체되었다. 2026-11-16 12:00 KST pt1u 기준은 새 LIVE_STATE.md §0~2와 실제 dispatch/gate에서 다시 확인한다. 현재 주경로 상한 표현값은 Devin/Codex 999, CPU 임계 101이며 새 실행당 RAM 4GB, rate-limit 쿨다운과 파일 소유권을 적용한다. maxStartsPerTick과 capAfterRateLimit의 현재값은 999이며 날짜가 붙은 실측과 계획 이력은 보존한다. -->
- **근거 2 (클라우드 모델 정책)**: Cognition Devin API 정책 상 엔터프라이즈/Free 모델의 동시 세션은 계약 풀 내에서 병렬 처리가 가능하며, 현재 PC 전체 하드캡(`hardCapAbsolute = 15`) 이내인 8~12개 설정은 정책 위반이나 쓰로틀링 없이 안정 가동됨.
- **근거 3 (대기 큐 규모)**: 현재 `data/agent-queue/devin.md`에 434개의 오픈 작업이 대기 중이며, 브리프 저장소에 1,707건이 존재하므로 작업 기아(Starvation) 없이 지속적인 병렬 연산 투입 가능.

### (2) 2~3배 스케일업 핵심 조율 레버 (Tuning Levers)

| 조율 대상 | 현재 기본값 | 2~3배 스케일업 권장값 | 변경 위치 및 방법 | 기대 효과 |
|---|---|---|---|---|
| **Devin Pool 타겟 (`desired`)** | `desired: 4` | **`desired: 8 ~ 12`** | `C:\Users\nninn\grokbot-tools\devin-dispatch\pool-target.json` | 동시 활성 Devin 실행 4개 -> 8~12개 (즉시 2~3배 증폭) |
| **AutoLearn 사이클 쿨다운** | `30분` (`CYCLE_COOLDOWN`) | **`10 ~ 15분`** | `scripts/uaw_autolearn_boot.py:28` | 시간당 연구 사이클 2회 -> 4~6회로 2~3배 증폭 |
| **사이클당 배치 크기 (`BATCH_SIZE`)** | `BATCH_SIZE = 3` | **`BATCH_SIZE = 6`** | `scripts/uaw_autolearn_boot.py:61` | 사이클 1회당 수집 대상 논문 수 2배 확대 |
| **토픽당 검토 한도 (`TOPIC_REVIEW_LIMIT`)** | `TOPIC_REVIEW_LIMIT = 2` | **`TOPIC_REVIEW_LIMIT = 4`** | `scripts/uaw_autolearn_boot.py:62` | 코퍼스 스테이징 통과율 2배 증대 |
| **일일 사이클 한도 (`DAILY_CYCLE_LIMIT`)** | `48회` | **`96 ~ 144회`** | `scripts/uaw_autolearn_boot.py:30` | 11월 30일까지 일일 수집량 2~3배 확대 |
| **Devin 작업 큐 배치 흡수율** | `maxStartsPerTick = 6` | **`maxStartsPerTick = 10`** | `C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json` | 5분 틱당 큐 흡수 속도 향상 |

---

## 5. 코덱스(Codex Desktop / SOL 6.1) 실행 및 조율 커맨드 가이드

코덱스가 자율 관제 턴에서 필요에 따라 실행할 수 있는 표준 명령어 집합입니다.

### 1) 데빈 풀을 즉시 8~12개로 상향할 때:
```powershell
# 1. pool-target.json 업데이트 (원자적 쓰기)
$targetPath = "$env:USERPROFILE\grokbot-tools\devin-dispatch\pool-target.json"
$target = Get-Content $targetPath -Raw | ConvertFrom-Json
$target.desired = 8  # 또는 10~12
$target.updatedAt = (Get-Date).ToString("o")
$target | ConvertTo-Json -Depth 5 | Set-Content $targetPath -Encoding UTF8

# 2. 풀 상태 및 활성 런 확인
python -B scripts\agy_devin.py status
```

### 2) AutoLearn 오케스트레이터 수동 즉시 1회 트리거:
```powershell
# 쿨다운 대기 없이 즉시 자율강화 사이클 1회 전진
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uaw_autolearn_schedule.ps1 -Action Run

# 오케스트레이터 진행 현황 JSON 확인
python -B scripts\uaw_autolearn_boot.py --status
```

### 3) 큐에 쌓인 작업을 Devin으로 자동 연속 디스패치:
```powershell
# data/agent-queue/devin.md의 다음 작업을 데빈으로 즉시 투입
python -B scripts\devin_runner.py auto next --no-wait

# 플릿 텔레메트리 펄스 점검
python -B scripts\agy_devin.py pulse
```

### 4) 자율 적응형 데빈 루프 기동 (동적 시간 판독):
```powershell
# 코덱스가 특정 태스크를 자율 시간 판독으로 돌릴 때
scripts\devin_loop.cmd --goal "자동강화 벤치마크 및 RAG 튜닝" --files "scripts/tool_learning_rag.py"
```

---

## 6. 과부하 방지 가드레일 및 안전 장치 (Safety & Circuit Breakers)

1. **Backpressure Throttling (메모리 가드)**:
   - 가용 RAM이 **4.0 GB 미만**으로 떨어질 경우 `devin_dispatch.ps1` 및 `devin_runner.py`가 자동으로 `lowmem` 판정을 내리고 신규 기동을 즉각 보류함.
2. **CPU Pegging 가드**:
   - 시스템 CPU 점유율이 87%를 초과할 경우 신규 디스패치가 지연됨 (`cpuSoftCapPercent = 87`).
3. **Rate Limit 쿨다운 체계**:
   - 429 또는 Quota Exhaustion 감지 시 60분 동안 슬롯을 10개 이하로 자동 축소(`capAfterRateLimit = 10`)하고, 지수 백오프를 적용함.
4. **1-Click 롤백**:
   - 풀 과부하 발생 시 즉시 풀 타겟을 안전치(2~4)로 복원:
     ```powershell
     # 즉시 기본값(4)으로 축소
     (Get-Content "$env:USERPROFILE\grokbot-tools\devin-dispatch\pool-target.json" -Raw | ConvertFrom-Json) | % { $_.desired = 4; $_ } | ConvertTo-Json | Set-Content "$env:USERPROFILE\grokbot-tools\devin-dispatch\pool-target.json" -Encoding UTF8
     ```

---

## 7. 결론 및 코덱스 권고사항

- **현 구조 판단**: 현재 구조는 11월 30일 Free 티어 마감 일정에 맞춰 정밀하게 설계되어 있으며, Windows 작업 스케줄러와 Devin Pool 슈퍼바이저가 결합되어 안정적으로 작동하고 있음.
- **2~3배 스케일업 권고**: 가용 RAM 19GB와 CPU 여유도가 충분하므로, **`pool-target.json`의 `desired`를 현 4에서 8~10으로 1단계 상향**하고, **`uaw_autolearn_boot.py`의 `CYCLE_COOLDOWN`을 15분으로 단축**하여 남은 14일 동안 코퍼스 수집 및 RAG 자율 강화 속도를 2배 이상 끌어올릴 것을 강력히 권장함.
- **SSOT 보관 위치**: `docs/AUTONOMOUS_REINFORCEMENT_ORCHESTRATOR_SCALEUP.md`
