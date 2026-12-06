# [CODEX SUB-DEALER 3-PACK] MAIN 승격 게이트 — FactVerifierService NPE 교정

COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용
ROLE: Codex Desktop Sub-Dealer (Java 정밀 교정 + focused 테스트)

## 1. 결론 (≤3줄)
- 포트·실행 엔진 Wave-2 Python(8파일, 200테스트)은 `SOL-05` `ACCEPT` 및 `DEV 18190` `FRESH` 완료.
- `FinalVerifierRuntimeContractTest`에서 `alignment == null` NPE 2건이 재현되어 `MAIN 18180` 승격은 `HOLD`로 분리함.
- `tryConditionalTechnicalFallback` null 방어 후 해당 계약 테스트 96/96 통과를 검증할 것.

## 2. 근거 `file:line`
- `src/main/java/com/example/lms/service/FactVerifierService.java:2638`
- `src/main/java/com/example/lms/service/FactVerifierService.java:2599`
- `src/main/java/com/example/lms/service/FactVerifierService.java:1229-1235`
- `src/test/java/com/example/lms/service/FinalVerifierRuntimeContractTest.java:1500,1543`
- `var/port-engine-poc/v2/d08_stale_root_cause_xml_proof.json:14-39`

## 3. 핵심 에러 (≤10줄)
```text
java.lang.NullPointerException: Cannot invoke
  "ClaimVerifierService$DeterministicAlignmentResult.reasonCode()" because "alignment" is null
  at com.example.lms.service.FactVerifierService.tryConditionalTechnicalFallback(FactVerifierService.java:2638)
  at com.example.lms.service.FactVerifierService.verifyUnchangedAttributedDraft(FactVerifierService.java:2599)
  at com.example.lms.service.FactVerifierService.verifyInternal(FactVerifierService.java:1229)
```

## 4. 검증
- `.\gradlew.bat test --tests com.example.lms.service.FinalVerifierRuntimeContractTest --no-daemon`
