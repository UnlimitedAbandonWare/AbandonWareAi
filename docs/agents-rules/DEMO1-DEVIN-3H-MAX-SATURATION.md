# DEMO1-DEVIN-DYNAMIC-ADAPTIVE: 동적 적응형 멀티 에이전트 자율 연산 엔진 SSOT
(2026-11-13 사용자 지시: 인위적 시간 제약 해제, 에이전트 자율 실행시간 판독 및 과부하 방지 체계)

## 1. 핵심 철학 (Dynamic Adaptive Compute Allocation)
1. **고정 시간(1시간, 3시간) 강제 폐지**:
   - 인위적으로 1시간이나 3시간을 억지로 채우는 것은 단순 작업에서 토큰 낭비가 되고, 복잡한 작업이나 과부하 상황에서 PC 정체의 원인이 됨.
   - **에이전트가 작업의 목표(Goal), 대상 파일 수, 난이도, 시스템 부하(CPU/RAM)를 분석하여 최적 실행 시간과 스프린트 횟수를 동적으로 자율 판독(Adaptive Estimation)**.
2. **조기 완료(Early Exit on Verified Success)**:
   - 데빈의 작업 결과가 수용 조건(Acceptance)을 만족하고 코덱스 SOL 6.1 Ultra가 검수 PASS를 내리면, **즉시 조기 완료하여 시스템 리소스와 토큰을 보존**.
3. **시스템 과부하 방지 가드 (Backpressure Throttling)**:
   - 가용 RAM 3GB 미만 또는 CPU 과부하 감지 시, 데빈 기동을 지능적으로 지연시켜 블루스크린/크래시 방지.
4. **안전 스냅샷 & 1초 즉시 롤백 (Pre-edit Snapshot & 1-Click Rollback)**:
   - 데빈이 파일을 건드리기 전 `var/checkpoints/<loop_id>/`에 원본 백업.
   - `devin_loop.cmd rollback` 한 줄로 0.1초 만에 원상복구.

## 2. 동적 자율 판독 프로필 기준

| 작업 분류 | 조건 예시 | 자동 판독 예산 & 스프린트 | 동작 특성 |
|---|---|---|---|
| **LIGHTWEIGHT** | 단순, 오타, 핫픽스, 파일 1~2개 | **~15-20분 (단일 1 스프린트)** | 최소 부하, 완료 시 즉시 조기 종료 |
| **BALANCED** | 일반 기능 추가/수정, 파일 2~4개 | **~25-35분 (1~2 스프린트)** | 균형 잡힌 원자적 수정 및 자가 검증 |
| **HEAVYWEIGHT** | 대규모 리팩토링, 아키텍처 개편, 파일 5개+ | **~45-60분 (최대 3 스프린트)** | 조절된 페이스로 점진적 분할 구현 |

## 3. 코덱스 데스크탑 중심 제어 명령

```powershell
# 1. 에이전트 자율 판독으로 즉시 실행 (가장 추천 ⭐)
scripts\devin_loop.cmd --goal "작업 내용 설명" [--files "대상파일들"]

# 2. 전역 도구 경로에서 바로 실행
C:\Users\nninn\grokbot-tools\devin-adaptive\devin_adaptive.cmd --goal "작업 내용"

# 3. 마음이 바뀌거나 이상할 때 1초 롤백 (완벽한 안전장치)
scripts\devin_loop.cmd rollback

# 4. 실시간 진행 상태 조회
scripts\devin_loop.cmd status
```
