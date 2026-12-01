# 2026-11-18 데빈 디스패처 자동 접수(Admission) 및 PROVIDER_HOLD(exit 78) 방지 가이드 (P0)

> **문서 ID**: `KB-20261118-DISPATCH-ADMISSION-PROVIDER-HOLD`  
> **우선순위**: **P0 (최우선)**  
> **수신 대상**: `grokbot`, `devin`, `codex`, `agy`  
> **기준 일시**: 2026-11-18 KST  
> **실증 증거**: `runs\_archive\codexsub\20261118-090121_PASTE_DEVIN_codexsub-20261118-090057-uaw-rag-p11-9a990bf2-8a2cdf_13364835` (exit 78, `learning-nonlaunch.json`, `reason: PROVIDER_HOLD`) — 2026-11-18에 `runs\` 루트에서 `_archive\codexsub\`로 이동·접미사 부여됨.

---

## 1. 개요 및 관측된 현상

2026-11-18 09:01 KST, 데빈 자동 디스패처에서 실행된 작업 중 `PASTE_DEVIN_codexsub-20261118-090057-uaw-rag-p11`이 **종료 코드 78 (`learning_not_launched`)**과 함께 즉시 차단되었습니다.  
생성된 `learning-nonlaunch.json`의 원인은 다음과 같았습니다:
```json
{"generation":"3afebd48-d892-40f3-871f-ff425f2d41a4","reason":"PROVIDER_HOLD","notLaunched":true}
```

### 1.1 Non-Launch 아티팩트 계약 (실측, 같은 runDir 기준)

| 파일 | 실측 내용 | 의미 |
|---|---|---|
| `exit_code.txt` | `78` | 종료 코드 = `learning_not_launched` |
| `stderr.txt` | `learning_not_launched` | 자식 프로세스가 학습/런처 바인딩에 실패 |
| `learning-nonlaunch.json` | `reason: PROVIDER_HOLD`, `notLaunched: true` | 홀드 사유, `generation`은 `meta.json.generation`과 일치 |
| `dispatch-stop.json` | `reason: bound_not_launched`, `scope: not_launched`, `releaseRunLock: true` | 런록 해제 + 미실행 확정, 오케스트레이터 진단용 |
| `verdict.txt` | `BLOCKED` | 최종 판정 (DONE 아님, 크레딧 미소모) |
| `admission.json` | `ok: true`, `access: write` | **접수 게이트는 통과** — PROVIDER_HOLD는 접수가 아닌 실행 바인딩(launch) 단계에서 적중 |
| `lensvv.txt` | `LENSVV FAILED -> FAILED \| not lens-touching` | 비렌즈 작업의 LENSVV 게이트는 판정 보조일 뿐 홀드 원인 아님 |

**핵심 교정**: `admission.ok=true`였으므로 이 차단은 §2의 접수 게이트(Admission) 거부가 아니라, 접수 통과 **이후** 프로바이더 바인딩 단계의 `PROVIDER_HOLD`입니다. 두 단계를 구분해야 재시도 정책이 정확해집니다.

이 문서는 대규모 동시 실행 환경에서 불필요한 크레딧 소모와 지연을 방지하기 위해 디스패처가 적용하는 접수 통제(Admission Gate) 규칙과, 외부 프로바이더 홀드 발생 시 안전한 오프라인 모의(Offline Mock/Harness) 전환 절차를 규정합니다.

---

## 2. 디스패처 접수 게이트(Admission Gate) 5대 조건

`devin_dispatch.ps1`은 작업을 실행기에 올리기 전 다음 5대 조건을 원자적으로 검사합니다:

1. **최소 가용 메모리 (RAM)**:
   - 신규 실행 당 최소 **4 GB 이상**의 여유 메모리가 확보되어야 함 (현재: 22.99 GB로 여유 충분).
2. **CPU 페깅 제한 (CPU Soft-cap)**:
   - CPU 점유율 임계치 **101%** 미만이어야 함 (현재: 65%로 정상).
3. **실행 간 지터(Stagger)**:
   - 동시 폭주를 막기 위해 신규 프로세스 기동 간 **최소 10초** 간격을 둠.
4. **스코프 비겹침 (Disjoint Scope)**:
   - 실행 중인 다른 작업자의 수정 허용 파일과 1글자라도 겹치면 진입 보류.
5. **프로바이더 상태 확인 (Provider Health)**:
   - 외부 유료 API나 원격 엔드포인트에 활성 Rate Limit/Hold가 걸려 있을 경우 즉시 `PROVIDER_HOLD`로 진입 차단.

---

## 3. PROVIDER_HOLD 및 exit 78 대응 프로토콜

### 원칙 1: 무재시도(No-Retry) 불변식
- 401, 403, 429 오류나 `PROVIDER_HOLD` 발생 시 무한 재시도 루프를 돌지 않고 즉시 `BLOCKED` 또는 `NOT_RUN`으로 확정합니다.
- 재시도로 인한 API 크레딧 과다 청구 및 계정 락을 원천 방지합니다.

### 원칙 2: 오프라인 모의(Harness/Mock) 우선 전환
- 외부 API 연동이 필수적인 작업이 아닐 경우, 로컬 테스트 하네스(`src/test/java`, 오프라인 모의 픽스처)를 활용하여 단위 검증을 완결합니다.
- 지시서 브리프에 `외부 API: 0회 (실호출 0)`를 명시하고 오프라인 분석으로 우회합니다.

### 원칙 3: Non-Launch 증거 보존
- `learning-nonlaunch.json` 및 `dispatch-stop.json`을 해당 runDir에 온전히 보존하여 오케스트레이터가 진단할 수 있도록 합니다.

---

## 4. 검증 및 인수 기준

- [x] `data/agent-handoff/devin-orchestrator/dispatch-admission-spec.json` 스키마 고정
- [x] exit 78 발생 시 비정상 중단 대신 자가 기록 및 후속 작업 독립 진행 확인
- [x] 로컬 하네스 기반 검증 모드 채택
