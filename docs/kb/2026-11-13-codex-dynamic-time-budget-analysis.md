# 코덱스 시간 제약 분석 및 에이전트 자율 동적 시간 예산(Dynamic Time Budget) 아키텍처

> **문서 코드**: `2026-11-13-codex-dynamic-time-budget-analysis`  
> **SSOT 레벨**: T1 기술 분석 및 에이전트 운영 정본 (Knowledge Base)  
> **적용 에이전트**: Antigravity (오케스트레이터), Codex SOL 6.1 (아키텍트/검수), Devin SWE-2 (실무 구현)

---

## 1. 배경 및 문제 의식

기존 에이전트 오케스트레이션 및 코덱스 실행 체계는 작업의 난이도나 복잡도와 무관하게 **정적인 타임아웃(Static Timeout)** 및 **고정된 세션 예산(Hardcoded Budget)**을 주로 사용했습니다.

* **현상의 문제점**:
  1. **단순 작업의 불필요한 대기/스톨 지연**: 1~2개 파일의 경량 버그 픽스나 단순 읽기 분석임에도 1500초(25분) 타임아웃이나 120분 예산이 할당되어 장애 감지가 지연됨.
  2. **복합 작업의 조기 강제 종료 (Premature Cut-off)**: Gradle 풀 빌드, 18180 라이브 서버 검증, 브라우저 시각 렌더링이 필요한 무거운 작업에서 획일적인 타임아웃으로 인해 작업이 미완성된 채 중단됨.
  3. **사용자 수동 개입의 피로도**: 과거 사용자가 설계했던 `deadline_scope_guard.py`처럼 상황에 맞는 버퍼가 필요하지만, 사람이 일일이 `--est-seconds`나 `--budget-min`을 지정해야 했음.

---

## 2. 기존 코덱스/데빈 시스템의 시간 제약 심층 분석

| 소스 코드 / 도구 | 기존 시간 제약 로직 | 특징 및 한계점 |
| :--- | :--- | :--- |
| **`codex_dispatch.ps1`** | `## Dispatch ECONOMY session budget`<br>• `120 minutes or compaction 3`<br>• `$boundDeadlineUtc` 체크 | • 모든 코덱스 세션에 획일적으로 120분 푸터를 강제 주입함.<br>• 작업 경중에 따른 차등 예산 없음. |
| **`auto_route.py`** | `wait(rid, timeout=1500, poll=20)`<br>`dispatcherTimeoutSec = 120`<br>`devinHungGraceSec = 120` | • 상위 관제 대기 시간이 1500초(25분)로 고정됨.<br>• 경량 쿼리는 너무 길고, 대형 컴파일 턴은 빠듯함. |
| **`codex_loop.py`** | `budgetMin`: 기본 0 (CLI 180)<br>`stallMin`: 30분<br>`gapSec`: 20초 | • CLI에서 수동으로 `--budget-min 180`을 넘기지 않으면 0(무제한/단일턴). |
| **`devin_3h_max_loop.py`** | `DEFAULT_DURATION_MIN = 60`<br>`MIN_SPRINT_REMAINING_SEC = 900` (15분)<br>`--duration-min auto` | • 사용자가 설계했던 다이나믹 배분:<br>잔여 시간이 15분 미만이면 새 스프린트를 기동하지 않고 종료하는 실용적 판단 로직 보유. |
| **`deadline_scope_guard.py`** | `PLAN_FACTOR = 2.0`<br>`BROWSER_BUFFER_S = 120`<br>`planned_budget = est_seconds * 2.0 + browser_buffer` | • 사용자가 설계했던 상황 판단 로직:<br>브라우저 검증 시 120초 버퍼 가산, 위험 키워드(auth/security) 시 범위 축소 권고. |

---

## 3. 에이전트 자율 판단: `dynamic_time_budget_advisor.py` 구축

에이전트가 사람에게 묻지 않고, 요청 문맥과 대상 파일, 검증 스택, 시스템 부하를 자율 분석하여 **동적 타임아웃 & 예산**을 산출하는 정량 엔진을 구축 완료했습니다.

### 3.1 5대 다차원 복잡도 벡터 (Complexity Vectors)

1. **Task Type Classification (작업 본질 추론)**:
   - `read_only`: 180초 타임아웃, 10분 예산, 2턴
   - `quick_fix`: 420초 타임아웃, 20분 예산, 4턴
   - `standard_feature`: 720초 타임아웃, 35분 예산, 6턴
   - `deep_refactor`: 1200초 타임아웃, 60분 예산, 10턴
   - `max_saturation_loop`: 1800초 타임아웃, 180분 예산, 25턴
2. **Target Files & Extensions (파일 확장자별 가중치)**:
   - `.java`: +60초 타임아웃, +4분 예산 (Javac 컴파일/어노테이션 프로세싱)
   - `.ts/.tsx`: +30~35초 타임아웃, +2분 예산 (TSC/번들링)
   - `.py/.ps1`: +15초 타임아웃, +1분 예산
   - 파일 개수 비례 선형 가산
3. **Verification Rigor (검증 하네스 심도)**:
   - Gradle 풀 빌드/통합 테스트 (`--has-gradle`): +240초 타임아웃, +15분 예산, +2턴
   - 라이브 서버 18180 런타임 (`--has-server`): +180초 타임아웃, +10분 예산, +1턴
   - 브라우저 시각 렌더링 (`--has-browser`): +150초 타임아웃, +10분 예산, +1턴
   - 단위 테스트 전용 (`--has-test`): +90초 타임아웃, +5분 예산
4. **Reconvergence Resilience (과거 실패 회복력 보정)**:
   - 이전 턴에서 실패/재시도 발생 시: `1.0 + min(failures * 0.25, 0.75)` 배수 적용
5. **System Telemetry Pressure (시스템 부하 완충)**:
   - CPU > 75% 또는 잔여 메모리 < 6GB 감지 시 1.25~1.5x 안전 여유 버퍼 자동 가산.

---

## 4. OpenAI Dots 시그널 규격 연동 (`DEMO1-OPENAI-DOTS-SIGNAL-SPEC`)

산출된 결과는 `DEMO1-OPENAI-DOTS-SIGNAL-SPEC`의 `runtime_guards` 블록으로 즉시 변환되어 에이전트 간 핸드오프에 사용됩니다:

```json
{
  "sandbox_tier": "workspace-write",
  "auto_approve": true,
  "max_budget_minutes": 121,
  "timeout_seconds": 2212,
  "max_turns": 14,
  "complexity_tier": "TIER_4_MAX_LOOP"
}
```

---

## 5. 단위 테스트 검증 결과

* 테스트 스위트: `scripts/test_dynamic_time_budget_advisor.py`
* 결과: **5 Passed in 0.65s (100% PASS)**
  - 작업 유형 자동 분류 검증 PASS
  - Read-only 최소 예산 산정 검증 PASS
  - Gradle 및 다중 Java 파일 가중치 검증 PASS
  - 브라우저 검증 및 Reconvergence 백오프 검증 PASS
  - CLI 및 JSON 출력 호환성 검증 PASS
