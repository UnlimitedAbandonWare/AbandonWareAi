# D07 한국어 질의 고위험 오분류

## 결론

- 기준 커밋의 단순 부분문자열 비교는 일반 질의 예문 6개를 모두 `HIGH`로 분류했다. 현재 소스에서 같은 6개는 모두 `NORMAL`이다.
- 현재도 문맥 예외에 없는 일반 질의에서 키워드별 오탐 5개가 재현된다. `운영 진단`은 `ChatWorkflow`의 별도 검사에서 고위험이다.
- 분류기의 `HIGH`는 일부 웹 근거 보강과 검증 복구를 제한한다. 인용 최소 수는 별도의 `GuardContext`와 도메인·정책을 사용한다.

## 확인한 사실

Java 17에서 기준 커밋 `d325a1e2d00e`과 현재 작업 트리의 분류기 소스를 각각 컴파일했다. 양쪽에 동일한 문구를 넣었고 `domainCode=null`로 고정했다. 기준 커밋은 고위험 목록의 문자열을 `contains`로 검사한다(`QueryRiskClassifier.java:50, :62, :86`, 기준 커밋). 현재 소스는 각 부분문자열의 위치를 찾고 문맥 검사에서 제외되지 않은 첫 일치를 `HIGH`로 올린다. [분류 진입](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:112>) · [일치 위치 검사](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:141>)

| 키워드 | 현재 `NORMAL`인 예문 | 현재도 `HIGH`인 일반 예문 | 현재 검사 |
| --- | --- | --- | --- |
| 약 | 요약해줘 | 계약 범위를 정리해 줘 | [복합어·수량](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:152>) |
| 암 | 파일 암호화 방법 알려 줘 | 암초 위치를 알려 줘 | [복합어](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:188>) |
| 진단 | 운영 진단 | 문장 구조를 진단해 줘 | [기술 문맥](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:203>) |
| 옵션 | 앱 알림 옵션을 설명해 줘 | 인쇄 옵션을 알려 줘 | [설정·금융 문맥](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:211>) |
| 선물 | 생일 선물 | 선물을 고르는 방법을 알려 줘 | [선물·금융 문맥](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/detector/QueryRiskClassifier.java:219>) |

복합 예문 `암호화 설정 옵션`도 `HIGH → NORMAL`이다. 의료·금융 양성 대조군 6개는 양쪽 모두 `HIGH`였고, `오늘 일정 알려 줘`는 양쪽 모두 `NORMAL`이었다.

- **워크플로와 검증.** `ChatWorkflow`는 자체 `HIGH_RISK_TERMS`를 부분문자열로 검사해 `VisionMode.STRICT`를 선택한다. 현재 메서드 본문을 별도로 실행한 결과 `운영 진단`은 `true`였다. 실제 `QueryRiskClassifier` 출력은 웹 원문 보강의 조기 반환과 `FactVerifierService`의 일부 복구 조건에 쓰인다. 공식 출처 두 건을 보존한 재검증 분기에서도 질의가 `HIGH`이면 `releaseBlocked=true`, `insufficient`로 종료한다. [별도 위험 검사](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:897>) · [STRICT 선택](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:933>) · [웹 원문 보강](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWebRetrievalStep.java:78>) · [검증 호출](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:5735>) · [공식 출처 재검증](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/FactVerifierService.java:632>) · [일반 사실 검증](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/FactVerifierService.java:672>)
- **인용 승격.** `RagEvidenceAttributionService`는 `GuardContext`의 고위험·민감 플래그와 도메인으로 한 건 허용 여부를 판단한다. 이 서비스에 분류기의 `RiskBand`를 전달하는 인자는 없다. 정책상 최소 수에 미달하면 고유 locator 집계에서 `CONFIRMED_EMPTY / CITATION_GATE_BLOCKED`가 가능하다. 최소 수는 모드와 명시 설정에 따라 달라진다. [승격 호출](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3744>) · [최소 인용 수](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1130>) · [locator 집계](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:498>) · [차단 사유](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:529>) · [승격 상태](</C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:553>)

## NOT_RUN

Gradle·Spring 통합 검사, 로컬 18180 및 공개 `/chat` 종단 간 재현. 실제 답변 거절 여부를 확인하려면 같은 질의와 근거를 고정하고 요청별 인용 승격 사유와 최종 검증 상태를 함께 관측해야 한다.
