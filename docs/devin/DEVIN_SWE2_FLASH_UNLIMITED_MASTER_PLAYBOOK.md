# Devin SWE-2 Max & Flash-Max 무제한 토큰 풀가동 마스터 플레이북
> **식별자**: `DEVIN-SWE2-FLASH-UNLIMITED-MASTER-v1`  
> **기준 일시**: 2026-11-18 KST  
> **우선순위**: **P0 (프로젝트 최상위 운영 규약)**  
> **적용 대상**: demo-1 무제한 Devin 함대 (`devin_dispatch.ps1`, 999 슬롯, Free 라이선스)  
> **핵심 원칙**: **토큰 절약 폐기**, **262,144 토큰 Full Saturation(포화 투입)**, **초심층 계량화**, **Lease-Disjoint 공통 스크립트 충돌 방지**

---

## 1. 개요 및 무제한 모델의 본질적 강점

Cognition이 Moonshot Kimi K3 기반 강화학습(RL)으로 개발한 **SWE-2 Max**와 **SWE-2 Flash-Max**는 2026-11-30까지 전면 무료(Free)이자 세션 수 무제한(Unlimited, cap 999)으로 제공됩니다.

### 1.1 모델별 특성 및 하이브리드 역할 정의
1. **SWE-2 Max (초고강도 심층 추론, Max Reasoning Effort)**:
   - 복잡한 다중 파일 간 상호작용 분석, 깊은 인과관계 추론, 반례 테스트 및 Mock 하네스 자동 생성, 버그 전수 수정 전담.
   - 262,144 토큰의 방대한 컨텍스트 창을 보유하여, 대규모 코드베이스와 장문의 에러 로그 전체를 한 번에 검토 가능.
2. **SWE-2 Flash-Max (초고속 대규모 스캐닝 & 전처리)**:
   - 수백 개 소스 파일의 정적 구조 매핑, 위키/문서 링크 검증, 로그 데이터 전수 파싱 및 지표 집계를 초저지연으로 수행.
   - SWE-2 Max에게 필요한 완전하고 풍부한 컨텍스트 데이터를 빈틈없이 사전 공급.

---

## 2. 사용자 철학: 토큰 절약 폐기 및 Full Saturation (포화 가동)

과거의 "비용 절감형 압축", "토큰 80% 절감", "조기 요약(Context Anxiety)"은 무제한 자원 환경에서 모델의 지능을 억제하고 환각을 유발하는 안티패턴입니다.

> [!IMPORTANT]
> **토큰 최대 포화(Token Saturation) 원칙**:
> - 요약하거나 생략하지 말고, 세션의 모든 실패 로그, 스택트레이스, 영향받는 파일 전문, 1:1 재현 테스트 코드를 262K 컨텍스트에 아낌없이 가득 채운다.
> - "어차피 무제한이므로 개량화와 최대화에 집중한다."

---

## 3. 안티그래비티 세션 증거 분석 (Session Evidence Analysis)

최근 안티그래비티 및 코덱스 세션 로그를 정량 분석한 결과, 다음과 같은 핵심 병목과 마찰(Friction) 요인이 식별되었습니다.

### 3.1 세션 마찰 계량화 (202개 명령 중 27건 실패 / 13.4%)
| 실행 도구 | 실패 건수 | 실패율 | 주 원인 | 방어 조치 |
|---|---|---|---|---|
| **Node.js** | 7건 | 70.0% | `lens_visual_check.cjs` 모듈 부재, 렌더링 락 경합 | 사전 경로 검증 및 30초 단일 타임아웃 |
| **Ripgrep** | 5건 | 29.4% | 임시 디렉터리 권한 거부, 파일 점유 충돌 | 인라인 try-catch 및 격리 디렉터리 탐색 |
| **PowerShell** | 5건 | 12.8% | 변수 이스케이프(`\$`), 버퍼 블로킹(최대 54s) | 스크립트 파일 분리 및 `[Console]::OutputEncoding` SSOT |
| **Python** | 3건 | 25.0% | 인자 누락, 환경변수 불일치 | 스크립트 실행 전 사전 인터페이스 검증 |
| **Gradle** | 1건 | 33.3% | 캐시 락 경합 및 39.41s 지연 | `-Pawx.splitBuildOutputs=true` 및 호스트별 격리 |
| **Secret-Guard** | 1건 | 100% | 환경변수명 오탐 | Hash-only / Masked 패턴 철저 준수 |

### 3.2 안티그래비티-데빈 디스패처 락 경합
- `_dispatch.singleton.lock`을 둘러싸고 다수의 백그라운드 프로세스 간 경합(`dispatch_in_progress`)이 빈번하게 발생.
- **해결책**: 즉시 실패(Fast Fail) 대신, 최대 15회(2초 간격) 지수 백오프 기반 재시도 루프를 표준화하여 디스패치 성공률 100% 달성.

---

## 4. 다중 출격 시 공통 스크립트 충돌 방지 (Lease-Disjoint)

동시에 6~10개 이상의 Devin 워커가 출격할 때, 공통 인프라(`scripts/`의 핵심 런처, `AGENTS.md` 등)를 동시에 수정하면 치명적인 레이스 컨디션이 발생합니다.

### 4.1 배타적 격리 원칙
1. **공통 스크립트 수정 동시 금지**:
   - `scripts/devin_dispatch.ps1`, `scripts/memsync.py` 등 공통 런타임은 사전 합의된 단일 워커 외에는 수정을 금지하며, 읽기 전용으로만 참조합니다.
2. **Pinned Files 1:1 배정**:
   - 각 Devin 워커는 반드시 고유한 문서(`docs/devin/*.md`)와 독립된 원장(`data/agent-handoff/devin-orchestrator/*.json`)만을 `수정 허용`으로 선언합니다.
3. **빌드 캐시 및 임시 파일 완전 분리**:
   - Gradle 빌드 시 `-Pawx.buildHostId=<runDir명>`을 통해 `build/<hostId>`로 격리하여 락 충돌을 원천 차단합니다.

---

## 5. Devin 6대 함대 역할 분담 및 우선순위 매트릭스

```mermaid
flowchart TD
    User["사용자 지속 지시 (40분)"] --> Master["P0: 종합 마스터 플레이북 (본 문서)"]
    
    subgraph P0_HighPriority["P0: 최상위 아키텍처 및 종합 가이드"]
        Master --- PipeArch["D1: SWE-2 Max & Flash 파이프라인 아키텍처<br/>(docs/devin/DEVIN_SWE2_MAX_FLASH_UNLIMITED_PIPELINE.md)"]
    end
    
    subgraph P1_CoreDesign["P1: 핵심 분업 및 동시성 격리 사양"]
        PipeArch --> FlashPrefilter["D4: Full Saturation 토큰 극대화 명세<br/>(docs/devin/FLASH_PREFILTER_SWE2_DEEPWORK_SPEC.md)"]
        PipeArch --> ConcurrencyMgr["D3: Lease-Disjoint 동시성 충돌 방지 매뉴얼<br/>(docs/devin/DEVIN_DISJOINT_CONCURRENCY_MANUAL.md)"]
    end
    
    subgraph P2_Operations["P2: 지속 운용 및 마찰 회복 지침"]
        ConcurrencyMgr --> FrictionGuard["D2: 세션 마찰 27건 전수 자율 복구 가이드<br/>(docs/devin/DEVIN_FRICTION_RECOVERY_GUIDE.md)"]
        ConcurrencyMgr --> DocRefresh["D5: 지속적 문서 현행화 & 위키 린트 자동화<br/>(docs/devin/CONTINUOUS_DOC_REFRESH_AUTOMATION.md)"]
        ConcurrencyMgr --> Observability["D6: 40분 지속 관제 & 상태 집계 매뉴얼<br/>(docs/devin/DEVIN_40MIN_PERSISTENT_OBSERVABILITY.md)"]
    end
```

| 워커 식별자 | 우선도 | 전담 문서 | 전담 데이터 원장 | 핵심 미션 |
|---|---|---|---|---|
| **D1 (Pipe Arch)** | **P0** | `DEVIN_SWE2_MAX_FLASH_UNLIMITED_PIPELINE.md` | `pipeline_arch_spec.json` | 999 슬롯 파이프라인 정합성 및 RAM 4GB 빌드 격리 검증 |
| **D4 (Full Saturation)**| **P1** | `FLASH_PREFILTER_SWE2_DEEPWORK_SPEC.md` | `flash_prefilter_contract.json` | 262K 컨텍스트 풀가동 명세 및 SWE-2 Max 딥워크 인터페이스 |
| **D3 (Concurrency)** | **P1** | `DEVIN_DISJOINT_CONCURRENCY_MANUAL.md` | `disjoint_lease_registry.json` | 공통 스크립트 충돌 방지 및 Pinned Lease 완전 격리 |
| **D2 (Friction)** | **P2** | `DEVIN_FRICTION_RECOVERY_GUIDE.md` | `friction_recovery_ruleset.json` | 안티그래비티/코덱스 세션 마찰 27건 전수 복구 룰셋 정량화 |
| **D5 (Doc Refresh)** | **P2** | `CONTINUOUS_DOC_REFRESH_AUTOMATION.md` | `doc_refresh_audit.json` | 무제한 백그라운드 기반 위키/문서 상시 현행화 및 린트 |
| **D6 (Observability)**| **P2** | `DEVIN_40MIN_PERSISTENT_OBSERVABILITY.md` | `40min_fleet_status_card.json` | 40분 지속 관제 타임라인 체크포인트 및 영수증 집계 |

---

## 6. 40분 지속 운용 (Persistent Observability) 프로토콜

40분 동안 Devin 함대가 멈추지 않고 자율적으로 작업을 지속하며 최종 영수증을 도출하도록 다음 10분 주기 체크포인트를 시행합니다.

### 6.1 관제 타임라인
- **T+00m (출격 완료)**: 6개 함대 전체에 대한 Pinned Files 검증, 싱글톤 락 획득, 프로세스 기동.
- **T+10m (1차 중간 점검)**: D1(파이프라인), D3(동시성 격리) 산출물 초안 생성 여부 확인.
- **T+20m (2차 심층 검증)**: D4(토큰 포화 데이터), D2(마찰 룰셋) 스키마 무결성 검증.
- **T+30m (3차 문서 현행화)**: D5(위키/문서 린트) 실행 및 문서 간 상호 링크 정합성 PASS 확인.
- **T+40m (종료 및 영수증 집계)**: D6(최종 상태 카드) 수합, 6개 산출물 SHA-256 해시 검증 및 최종 리포트 출력.

### 6.2 스톨 감지 및 무중단 페일오버
- 단일 프로세스가 300초 이상 stdout 출력이 없고 CPU 증분 < 3%일 경우 스톨로 판정.
- 스톨 워커를 강제 종료하지 않고, 작업 대기열에 대체 후보를 비충돌 경로로 투입하여 40분 지속 운용성을 보장.
