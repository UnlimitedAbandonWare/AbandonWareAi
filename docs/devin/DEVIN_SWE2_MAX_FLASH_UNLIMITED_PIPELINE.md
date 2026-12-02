# Devin SWE-2 Max & Flash-Max 무제한 토큰 풀가동 아키텍처 및 초심층 계량화 표준

- **문서 식별자**: `DEVIN-PIPE-SWE2MAX-FLASH-v2`
- **적용 대상**: demo-1 무제한 Devin 디스패치 체계 (`devin_dispatch.ps1`, 999 슬롯, Free 라이선스)
- **우선순위**: P0 (최상위 아키텍처 규약)
- **핵심 목표**: **262,144 토큰 컨텍스트 풀가동(Full Saturation)**, **토큰 절감 폐기 및 최대치 소비**, **무제한 슬롯 기반 극한의 계량화**

---

## 1. 아키텍처 비전: 무제한 자원에서의 최대화(Max Saturation)

Cognition의 **SWE-2 Max** 및 **SWE-2 Flash-Max** 모델은 각각 **262,144 토큰(262K)**의 거대한 컨텍스트 창을 무료(Free)로 무제한 제공합니다.
무제한 슬롯(999 cap)과 무제한 토큰 환경에서는 "토큰을 아끼는 것"이 아니라, **"토큰을 최대한 사용하여 시스템의 모든 맹점과 잠재적 버그를 전수 계량화하는 것"**이 유일한 정답입니다.

본 아키텍처는 컨텍스트를 최대한 쏟아부어, Codex 세션 분석에서 발견된 병목들을 극한의 완성도로 해결하는 운영 표준을 정의합니다.

---

## 2. 2단 무제한 최대화 파이프라인 구조

```mermaid
flowchart TD
    UserReq["사용자 대규모 작업 요청 / 세션 로그 전수"] --> FlashFleet["SWE-2 Flash-Max 무제한 함대 (Free, 262K)"]
    FlashFleet --> DeepContext["방대한 코드베이스 & 전체 에러 스택트레이스 전수 매핑 (Full Context 주입)"]
    
    subgraph Swe2MaxFleet["SWE-2 Max 무제한 심층 추론 함대 (Free, 262K, Max Effort)"]
        DeepContext --> Devin1["Devin #1: 파이프라인 정합성 & 런타임 최적화 사양 전문 전개"]
        DeepContext --> Devin2["Devin #2: 세션 27건 마찰 전수 1:1 복구 룰셋 및 하네스 코드 구현"]
        DeepContext --> Devin3["Devin #3: 6~10개 동시성 제어 및 Lease 계약 완전 명세"]
        DeepContext --> Devin4["Devin #4: 262K 토큰 풀가동 및 초심층 계량화 데이터 구축"]
        DeepContext --> Devin5["Devin #5: 지속적 문서 현행화 및 위키 전수 동기화 자동화"]
        DeepContext --> Devin6["Devin #6: 40분 지속 관제 상태 카드 및 타임라인 전수 로깅"]
    end

    Devin1 & Devin2 & Devin3 & Devin4 & Devin5 & Devin6 --> SolJudge["SOL 6.1 최종 검수 및 채널 통합 (최대 2레인)"]
```

---

## 3. 계량화 지표 및 최대화 실행 수칙

### 3.1 세션 마찰 정량 계량화 매트릭스
- 최근 3일간 Codex 세션에서 관측된 **202건 완료 명령 중 27건 실패(13.4%)**의 원인을 단 하나도 생략하지 않고 전수 분류:
  1. **Node.js (7건 실패 / 70% 실패율)**: `lens_visual_check.cjs` 모듈 부재, 비동기 타임아웃, 렌더링 락 경합.
  2. **Ripgrep (5건 실패 / 29.4% 실패율)**: 임시 디렉터리 권한 거부, 타 에이전트 파일 점유 충돌.
  3. **PowerShell (5건 실패 / 12.8% 실패율)**: 버퍼 블로킹(54s 지연), 인코딩 불일치, 프로세스 경합.
  4. **Python (3건 실패 / 25% 실패율)**: 스크립트 옵션 누락, 하네스 예외.
  5. **Gradle (1건 실패 / 33.3% 실패율)**: 캐시 락 경합 및 39.41s 지연.
  6. **Secret-Guard (1건 실패 / 100% 실패율)**: 환경변수명 오탐으로 인한 `agent_preflight.py` 중단.

### 3.2 토큰 풀가동(Full Saturation) 행동 양식
- **262K 컨텍스트를 채우는 압도적 코드 전개**:
  - 생략 없는 완전한 데이터 모델 JSON 스키마 작성.
  - 구체적인 에러 재현 스크립트와 복구 하네스 코드 전문 포함.
  - 가상 터미널 환경에서 모든 검증 명령을 실제 실행하고 exit 0 확인.
- **다중 에이전트 간 배타적 파일 격리(Lease-Disjoint)**:
  - 6개 함대가 동시에 가동되어 수만 라인을 쏟아내더라도 파일 충돌이 발생하지 않도록 슬롯별 전담 파일 철저 격리.

---

## 4. SWE-2 Max ↔ Flash-Max 동적 라우팅 스키마

전체 머신정독 가능 스키마 정본: `data/agent-handoff/devin-orchestrator/pipeline_arch_spec.json` (`awx.pipeline-arch-spec.v1`).

### 4.1 라우팅 결정 객체(RoutingDecision)
| 필드 | 값 | 근거 |
|---|---|---|
| `classification` | `deep-reasoning` / `bulk-traverse` / `mixed` / `verify-judge` | 작업 성격 분류 |
| `estimatedContextTokens` | 0..262,144 | 두 모델 공통 262K 창 |
| `writeScope` | `none` / `docs-only` / `pinned-files` / `source` | 쓰기 권한이 모델 선택을 지배 |
| `modelOrder` | 후보 모델 순서 리스트 | 첫 도달 가능 모델이 실행 |
| `verdict` | DONE/PARTIAL/BLOCKED/FAILED | DONE = exit 0 + 신선한 JUnit XML |

### 4.2 라우트 규칙(실 배치 설정과 1:1 대응)
- **deep-reasoning·쓰기 작업** → `swe-2-max → swe-2-flash-max → gpt-6.1-sol(high)` — `dispatch.config.json` `tfFallback.chains.devin`과 동일 순서.
- **bulk-traverse·읽기/매핑 작업** → `swe-2-flash-max → swe-2-max → gpt-6.1-sol(high)` — Flash 함대가 262K 전체 컨텍스트를 전수 매핑·전처리, Max가 최종 쓰기.
- **verify-judge** → `gpt-6.1-sol(ultra) → gpt-6.1-sol(high) → swe-2-max` — SOL 6.1 검수 레인(최대 2) 최종 판정 전용.
- **skipQuotaOn = [ratelimit, auth]**: 401/403/429 시 같은 쿼터 그룹 전체를 건너뛰고 동일 모델 재시도 금지.
- **스톨 감지**: Devin 300s 무로그 + CPU 증분 <3%/3s → fallback 체인 다음 후보로 이관(`tfFallback`, maxAttempts 3).

## 5. 999 슬롯·RAM 4GB 격리 빌드 파라미터 검증 표준

### 5.1 실제 작동 계약(코드 앵커)
- 디스패처는 모든 Gradle 호출을 `-Pawx.splitBuildOutputs=true -Pawx.buildHostId=<runDir명> --project-cache-dir <runDir>\gradle-project-cache`로 발행(`devin_dispatch.ps1:542-552`); `AWX_BUILD_HOST_ID` 환경변수도 동일 값으로 미러(`:1163,1209`), `gradle-user-home`도 runDir 격리.
- `build.gradle.kts:25-39` `toAwxBuildHostId()`가 호스트 id를 `[A-Za-z0-9._-]`로 정규화 → 슬롯 간 경로 충돌 원천 차단.
- `build.gradle.kts:59-61,144-147` 루트·서브프로젝트 모두 `build/<hostId>`(`awx.buildRootDir` 지정 시 `<root>/<hostId>/<프로젝트경로>`)로 리디렉트.
- `build.gradle.kts:1020-1024` 모든 Test 태스크 `reports.junitXml.required=true` → 판정 XML은 `build/<hostId>/test-results/test`에서만 인정.

### 5.2 입장(admission) 게이트(실측 상수)
- `dispatch.config.json`: maxConcurrent/hardCap/softCap/perOwnerMax = **999**, `minFreeRamGB=4`, `startStaggerSec=10`, `cpuPegPercent=101`(해제).
- `devin_dispatch.ps1:1060`: 신규 런당 가용 RAM < 4GB면 `reason='lowmem'`으로 거절 — live=0이어도 적용. 실제 상한은 고정 슬롯 수가 아니라 **RAM 4GB/런 + rate-limit 쿨다운 + 파일 비겹침** 3종뿐.

### 5.3 관측 증거(2026-11-18)
- `build/dispatch-20261116~18_*`, `build/devin-isoauth-*` 등 호스트 스코프 출력 디렉터리가 실존 — 과거 디스패치 런이 분리 출력으로 기록됨.
- `app/build/` 아래도 `<hostId>` 스코프 디렉터리 다수 — 서브프로젝트 출력 동일 격리 확인.
- `scripts/gradle_split_build_outputs_contract_tests.ps1` 실행 결과 `PASS`(exit 0) — 런 원장 `data/agent-handoff/devin-6x-unlimited-d1-20261118-1110/green.log` 참조.

### 5.4 런타임 검증 절차
1. 정적: 계약 테스트 스크립트 exit 0.
2. 런타임: 디스패치가 발행한 정본 인수 그대로 Gradle 호출 → 해석된 `buildDirectory`가 `build/<정규화 hostId>`(루트)·`app/build/<hostId>`(서브)와 일치해야 함.
3. 빌드 후: 신선한 `TEST-*.xml`이 `build/<hostId>/test-results/test`에 존재 — 구버전/부재 XML로 GREEN 주장 금지.
4. 중복 방지: `scripts/codex_lane_quota.py`가 live 런의 `buildHostId` 재사용을 `exit 7`로 거절 — 슬롯당 hostId 유일 유지.
