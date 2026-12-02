---
name: demo1-evidence-debugging
description: "Use when debugging starts from logs or a reproducible symptom · 근거 디버깅"
# Use when debugging starts from logs or a reproducible symptom.
---

# Demo1 Evidence Debugging

증상과 원래 의도를 현재 소스의 최소 수정·검증까지 연결한다. `systematic-debugging`의 원인 조사, `demo1-invisible-eye`의 조건·반증 분석, `demo1-debugging-with-two-tools`의 집중 주기를 하나의 사건 기록으로 결합한다.

## 진입과 역할

이 스킬은 **사건 기록과 단계 연결**을 소유한다. 세 원본 스킬 전체를 차례로 실행하거나 새 심사·lease·실행기를 만들지 않는다. 이미 적용 중인 스킬의 증거와 현재 소스 세션을 재사용한다. `AGENTS.md`와 더 가까운 규칙, 사용자 범위·승인·기한이 우선한다.

흩어진 서버 추적의 첫 집계는 `Debug-RAG.bat -Action digest` → `var/agent-trace/latest.md`다 — raw 로그 전에 이 다이제스트부터 읽는다.

## 사건에서 검증까지

1. **의도를 고정한다.** 원래 증상, 같은 입력의 기대 동작, 재현 조건, 허용 범위, 보존할 계약, 완료 조건과 예산을 `DebugCasePacket`에 담는다. 로그 원문 대신 위치·허용된 요약·식별값을 사용한다.
2. **현재 경계를 확인한다.** 활성 sourceSet과 owner/call path, 소스·빌드 식별(`python -B scripts/build_freshness_probe.py --json --check-live-info --warn-only`로 `STALE_JAR`/`STALE_JVM`/`STALE_BUILD_ID` 구분)을 확인한다. 소스 존재 → 빌드 포함 → 호출·활성 조건 → 실행 → 인과를 구분하며, 로그 실패 원인은 `python -B scripts/build_error_mitigator.py --diagnose --json`으로 분류해 선택적으로 복구한다.
3. **후보와 실험을 분리한다.** 원인이 불명확하면 2–4개 후보에 지지·충돌 증거, 예측, 반증 조건을 붙인다. 활성 실험은 하나이며 결과는 모든 후보 행을 갱신한다.
4. **구별 검사 하나를 실행한다.** 가장 이른 미확인 경계에서 고정 조건·변경 변수·관찰 단위·제한 시간을 정한다. 기존 증거를 먼저 재사용한다.
5. **기존 수정 경계에 넘긴다.** 의미적 RED 또는 확인된 재현과 원인 증거를 묶는다. 애플리케이션 수정 직전에는 owner·대상 lease·preimage·검증·복원 절차를 따른다. [기존 세 역할 심사](../demo1-source-edit-three-way-preflight/SKILL.md)는 `AGENTS.md`에 따른 선택적 검토이다. 하나의 원인에 필요한 최소 변경을 한다.
6. **같은 증상을 검증한다.** 원래 입력·기대 의미의 집중 검증 후 영향받은 회귀와 인수 조건을 확인한다. 챗 첫 두 턴 맥락·근거 조립 사건은 [diagnostic-surfaces.md](references/diagnostic-surfaces.md) 양식을 따른다.

## 진단과 인수 검증의 구별

| 종류 | 역할과 종료 조건 |
|---|---|
| 진단 | 한 주기에 관찰 슬롯 하나와 집중 검증 슬롯 하나를 정해 가설을 구별한다. 판단을 바꾸지 않는 반복 검색은 멈춘다. |
| 인수 검증 | 명시된 완료 조건·영향 경계의 테스트, runtime, UI 또는 필요한 외부 증거를 수행한다. |

단위 테스트 통과 후 UI 취소 검증이 남았다면 `acceptance=pending`이다. 도구 두 개 제한을 전체 작업의 검증 상한으로 쓰지 않는다.

## 예외·복구·중단 및 결과 보고

- 막힘은 실제 의존 작업에 한정하고 동일 blocker를 조건 변경 없이 재호출하지 않는다. 3회 수정 실패 시 추측성 수정을 멈추고 현재 증거·대안·다음 검사를 제시한다.
- 상세 예외 복구·런타임 도구(`Debug-RAG.bat` / `Debug-Meta-Display.bat` / `devin_task_orchestrate.py capture`): [references/diagnostic-surfaces.md](references/diagnostic-surfaces.md) 및 [case-contract.md](references/case-contract.md).
- 보고 순서: `확인된 원인과 범위 → 변경한 경계 → 실제 검증 → 남은 증거와 다음 조치 → 복원 정보`. 필수 증거가 없으면 `evidence_needed`와 다음 행동 하나를 남긴다.
- 선정·충돌 조정은 [selection-and-cross-review.md](references/selection-and-cross-review.md), 평가는 [evaluation-cases.md](references/evaluation-cases.md) 참고.
