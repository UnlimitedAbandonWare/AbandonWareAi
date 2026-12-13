# 후보 C 보존 및 최종 후보 E 검증

**로컬 조건부 수락 11/12.** D에서 실제 SOL이 정확한 간선을 인용한 사실과 E에서 검증기 근거 유실을 수정한 사실은 확인했다. E의 동일 실요청에서 그 인용이 최종 근거 문장과 이력까지 유지되는 마지막 기준은 부분 검증이다.

같은 요청에서 D #118은 두 간선과 자재를 V3로 모델에 전달했고, 실제 모델이 중간 등록부와 자재를 쓰며 V3를 인용했다. 검증기 입력에서도 해당 인용이 관측됐지만 검증기 출력에서 관련 문장과 표지가 떨어졌다. E는 검증기에 전달하는 근거를 고쳤고 원래 검증 기준을 유지했다. E #121과 #122는 목표 행을 각각 압축과 검색 단계에서 잃었다. 이 실행의 결과를 합쳐 실모델 최종 성공으로 집계하지 않았다. [D 원본 단계별 독립 판정](../../../var/astra-final-20261208/review/graph-118-independent.json) · [E 독립 판정](../../../var/astra-final-20261208/review/e-runtime-121-122-independent.json)

운영 승격 및 GitHub 반영은 별도 승인 대기다. 기존 B의 Pinecone 호스팅 검증과 어댑터 지문을 보존했다. C·D·E의 브라우저에서 실제 호스팅 인덱스까지 연결되는 요청은 미실행이며, 이번 작업에서 새 원격 리소스는 0개다. [요청·테스트별 판정](verification.json) · [실행자·작업 ID](agents.json) · [재현 묶음](replay.zip)

## 수락 기준 12개

| 번호 | 기준 | 상태 |
|---:|---|---|
| 1 | 기준 소스 및 후보 지문 | PASS |
| 2 | 기존 패치·기능 보존 | PASS_SCOPED |
| 3 | 책임별 아키텍처 및 수정 범위 | PASS |
| 4 | 실모델 그래프 출처·인라인 인용·압축·복원 | PARTIAL |
| 5 | 검색 품질 대조와 사용량 관측 | PASS |
| 6 | 소유권·계정·원격 저장소의 기존 검증 범위 | PASS_SCOPED |
| 7 | 지정 공급자와 사용 정책 | PASS |
| 8 | 회귀 검증 범위와 종료 코드 | PASS_SCOPED |
| 9 | 타 작업자 변경 보존 | PASS |
| 10 | SOL-05 독립 검수 | PASS_SCOPED |
| 11 | Astra의 로컬 수락 판정 | PASS |
| 12 | 재현 가능한 소스·산출물 | PASS_SCOPED |

## 모델이 작성한 인용을 요청별로 검증한 결과

| 요청 | 압축 및 모델 입력 | 모델 답변과 복원 |
|---|---|---|
| C #19 | 정확한 SOL 모델이 답했으며 해당 요청의 압축은 생략됐다. | 답변이 인용한 것은 일반 첨부였다. 구조화 그래프 행은 이력에 남았다. |
| D #112 | 실제 요청에서 기본 정책으로 16개·7,109자에서 5개·2,451자로 압축했다. 당시 적재 JVM에 전체 텍스트 인덱스가 없어 목표 간선은 검색되지 않았다. | 목표 간선을 인용하는지 판정할 수 없었다. |
| D #113, 그래프가 필요 없는 질문 | 일반 첨부의 담당 역할을 묻는 실요청이다. 그래프 근거 0건. 8회 전송 중 7회 HTTP 200 종료. 보조 호출 한 번은 헤더 수신 전 2,595ms에 시간 초과했다. | 올바른 답변이 승인됐고 일반 문서 행과 정규화 본문이 복원됐다. 확인한 모델 초안의 해당 주장에는 `[D1]`이 없었다. 검증 후 최종 답변과 이력에 `[D1]`이 있었다. [독립 확인](../../../var/astra-final-20261208/review/control-113-independent.json) |
| D #116, 외부 호출 없는 진단 | 목표 경로를 찾고 14개·7,171자에서 5개·2,411자로 압축했다. 간선·원본 지문이 일치했고 다음 모델 호출의 인수에 `V5`가 있었다. | 외부 모델 전송 0회. |
| D #118, 그래프가 필요한 실제 SOL 질문 | 요청 `67d10b8dbc24…`. 서버가 승인한 2홉의 저장 간선과 원본·리비전·청크를 결합했다. 기본 압축 14개·6,779자 → 5개·2,212자. 압축 전후 간선 및 근거 지문이 일치했다. 실제 모델 전송 본문에서 두 간선과 자재를 함께 담은 근거는 `V3/KG` 하나였다. 질문은 시작점과 끝점만 밝혔고, 일반 첨부에는 중간점과 자재가 없었다. | 모델 원본과 검증기 입력에 중간 등록부와 자재가 모두 있었고 관련 주장 옆에 `[V3]`가 있었다. 검증기 출력부터 중간 등록부와 해당 주장 옆의 인용을 잃었다. 승인된 최종 답변과 재개한 이력은 정규화 본문·공개 근거·정확한 간선 행이 같았다. `[V3]`는 다른 위치에 남았다. [동일 요청 원자료](../../../var/astra-final-20261208/runtime/graph-candidate-runtime-118.json) · [독립 판정](../../../var/astra-final-20261208/review/graph-118-independent.json) |

#118의 원래 본문과 검증기 입력의 정규화 해시는 서로 다르다. 실제 응답 식별자, 동일 서버 요청, 단계별 주장·표지 계측으로 두 단계 모두에서 그래프 인용을 확인했다. 검증기 출력과 최종 답변·재개 이력의 해시는 일치했다. 총 7회 전송 중 6회가 HTTP 200으로 종료됐고, 한 보조 호출은 HTTP 200 헤더·SSE 수신 이후 5,139ms에 읽기가 멈췄다. 6개 완료 호출에서 공급자가 보고한 사용량은 10,922토큰이다. 청구 금액은 관측하지 않았다. [요청별 검증기 분석](../../../var/astra-final-20261208/runtime/graph-candidate-verifier-118.json)

동일한 질문·자료에서 실제 로컬 Qwen 임베딩을 사용한 #206과 #207은 그래프 검색 효과를 분리했다. 그래프를 켠 요청은 두 관계와 자재를 로컬 생성 서버에 전달했고, 끈 요청은 시작 문서만 전달했다. 이 쌍의 생성 서버는 격리 테스트 서버였고, 압축은 임계값 미만이었으며 두 답변 모두 최종 검증에서 거절됐다. [같은 입력으로 실행한 ON/OFF 영수증](../../../var/astra-final-20261208/runtime-pressure/embedding-fallback/pilot-206-207.json)

E #120은 검증 런처가 이전 후보의 소스 지문을 참조해 서비스 시작 전에 중단됐다. E의 봉인 지문을 사용하도록 연결한 뒤 실행한 #121에서는 실제 조회가 두 개의 해당 경로를 반환했고, 압축 전 citable 끝점 행은 하나였다. 기본 압축 12개·6,171자 → 5개·2,491자 뒤에 그 행은 없었다. 이 요청의 개별 후보 점수와 탈락 이유는 기록되지 않았다. 실제 보조 호출 하나가 HTTP 200으로 종료됐고, 관측기 이벤트 디코더 오류와 브라우저 대기 만료가 이어져 모델 답변 및 재개 결과를 확인하지 못했다. 이후 디코더를 고쳐 관측 오류가 다음 이벤트의 수신을 막지 않도록 했다. 그래프 후보를 우선 선발하는 예외나 압축 임계값 변경은 도입하지 않았다. [E #121 원자료](../../../var/astra-final-20261208/runtime/graph-candidate-runtime-121.json) · [같은 요청의 비교](../../../var/astra-final-20261208/runtime/graph-candidate-joined-121.json)

E #122는 같은 질문·자료로 오류 없이 끝까지 관측했다. 실제 조회 출발 후보 5개 중 정답 원본의 현행 리비전은 0개였다. 두 차례 12개 그래프 행을 반환했지만 목표 간선 쌍은 없었다. 재랭킹 단계의 입력과 출력은 각각 16개였고 별도 재랭커 모드는 기록되지 않았다. 압축은 7,012자에서 2,035자·5개로 줄였다. 두 단계 모두 목표 경로를 입력받지 못했다. 모델이 필요한 자재를 받지 못해 답변에도 해당 근거가 없었다. `APPROVE`된 응답의 이력 복원은 정상 동작했다. 이 요청의 승인은 요구한 그래프 질문의 정답 판정에 쓸 수 없다. 전송 6회 중 5회 HTTP 200 종료, 보조 호출 1회 헤더 수신 후 읽기 중단, 완료 호출 사용량 10,632토큰이었다. [#122 동일 요청 근거](../../../var/astra-final-20261208/runtime/graph-candidate-joined-122.json)

마지막 로컬 #209는 같은 질문, 실제 Qwen 임베딩, 독립적인 정비 기록과 네 가지 경로 자료를 사용했다. 원본 리비전이 맞는 시드가 하나 있었고 압축도 12개·6,920자 → 5개·2,897자로 동작했다. 조회 결과에는 목표 방향·원본의 두 홉이 없었고 별도 직접 벡터 조회에서도 끝점 자료가 나왔다. 이 자료에서는 그래프 인용이 필요한 경우를 실모델에 보내도 판별할 수 없어 #123의 공급자 전송은 0회였다. 정확한 대상이 조회·압축 뒤 동일 V행으로 남는 조건을 재현하고, 그 정상 요청에서 모델의 인용과 공개 근거 문장·이력이 일치해야 4번 기준을 닫을 수 있다. #113은 그래프가 필요 없는 질문에 대한 실제 SOL 대조이며, 동일 질문의 SOL 그래프 ON/OFF 두 번 호출은 미실행이다. [#209 영수증](../../../var/astra-final-20261208/normal-e/graph-diagnostic-joined-209.json) · [SOL-05 최종 독립 판정](../../../var/astra-final-20261208/review/REVIEW.ko.md)

## 검증기가 보던 근거의 수정

D의 실제 클래스에 서명된 2홉 행을 넣어 재현했다. 검증기는 정확한 V 표지를 인정했지만, 첨부 인용 봉투에서 원문을 복원하는 과정에서 그래프 경로를 제거했다. 끝점의 자재만 같은 표지에 남았다. 실제 #118에서도 두 방향 간선이 생성 전송 본문에 있었고 후속 교정·검증 전송 본문에서는 이를 관측하지 못했다. 최초 교정을 촉발한 개별 분기 사유는 #118이 기록하지 않았다. [구성요소 RED](../../../var/astra-final-20261208/edges/verify-118/red.json) · [기존 원문 디코더](../../../main/java/com/example/lms/ensemble/PreparedContextPacket.java#L135)

E는 정확한 V 표지에 결합되고 범위·출처·리비전·청크·경로 서명이 맞는 근거에서, 생성 단계에 이미 보낸 관계 설명을 검증기에도 데이터로 전달한다. 원래 웹·벡터·첨부 행의 공간을 먼저 확보한다. 행 1,200자와 전체 8,000자 예산에서 온전한 관계 설명이 들어갈 때만 같은 행에 덧붙인다. 첫 수정안은 앞선 그래프 행이 뒤의 일반 자료 공간을 차지할 수 있어 독립 검수에서 반려됐다. 누적 패치는 이를 바로잡은 버전이다. 기존 검증·교정·인용 발급·답변 릴리스 정책은 그대로 적용한다. [검증 근거 조립](../../../main/java/com/example/lms/service/ChatWorkflow.java#L8465) · [E 누적 패치](candidate-e.patch) · [12개 파일 정방향·역방향 재현](source-receipts-e.json)

최종 E JAR SHA-256은 `c6934759a2912b4e00eb7972b1109763e3e10c9def012b3a7a1f923d26fe4e31`이다. 동시 작업으로 README와 컨트롤러 소스가 이전 지문과 달라졌고 Gradle 산출물에는 컨트롤러와 정적 JS 등도 달라져 있었다. 해당 작업 트리는 보존했다. E는 D 패키지를 기반으로 방금 컴파일된 `ChatWorkflow` 소유 클래스만 반영했다. 디렉터리 포함 5,565개 ZIP 항목에서 22개 소유 클래스가 달랐고 그 밖의 모든 페이로드는 D와 일치했다. 내장 의존 JAR 169개의 저장 방식도 확인했다. E 소스에서 `ChatWorkflow` 변경을 거꾸로 적용하면 이전 수락 해시로 돌아간다. [E 패키지 및 필터링한 항목](../../../var/astra-final-20261208/verifier-e/release/seal.json) · [E JAR](../../../var/astra-final-20261208/verifier-e/release/src111_merge15.jar)

| E 검증 범위 | 관측한 결과 |
|---|---|
| 서명된 관계의 검증기 전달 | 봉인된 D 종료 3 → 봉인된 E 종료 0. 검증기와 주장 판정기 23개 클래스가 동일하다. 위조·미승격·중복 표식, 소유·세션·동의 epoch 불일치, 훼손된 경로, 행 및 전체 크기 한계, 일반 이력 호환성 검사를 통과했다. [패키지 재현](../../../var/astra-final-20261208/edges/verify-118/packaged-e.json) · [독립 재현](../../../var/astra-final-20261208/review/e-component-independent.json) |
| 일반 사용자 및 서비스 동작 | 봉인된 E에서 두 일반 사용자 7/7 및 HTTP 5/5. 각자의 자료·리비전·이력이 복원됐고 다른 계정 표식은 0건이었다. D와 같이 두 합성 답변의 별도 판정기는 `UNVERIFIED`, 별도 상세 트레이스는 404였다. [계정·HTTP 결과](../../../var/astra-final-20261208/accounts-e/REPORT.md) |
| 현재 공유 소스의 Gradle 지정 검사 | 첫 검증 과업 등록 오류로 종료 1. 검증 런처의 등록 시점을 고친 뒤 45개 클래스 748/748, 종료 0. 이 실행에는 공유 소스의 컨트롤러가 포함됐다. [Gradle 영수증](../../../var/astra-final-20261208/verifier-e/astra1208e2/test-receipt.json) |
| 실제 봉인 E에 현재 45개 클래스 적용 | 747/748, 종료 1. 현재 추가된 `graphDeliveryCountsOnlyRowsWhosePromotedSourceStillMatches`에서 집계 값이 기대 1, 실제 2였다. 출처 불일치 판정은 작동했다. 동일한 테스트 클래스 바이트로 실행해 봉인 D와 E가 똑같이 실패했다. 기존 D 테스트에는 해당 메서드가 없었다. 그래프 수락에는 이 집계 숫자 대신 요청에 귀속된 실제 저장 간선·원본·본문을 사용했다. [봉인 E 45개 클래스](../../../var/astra-final-20261208/verifier-e/release/exact-all-45-receipt.json) · [D/E 대조](../../../var/astra-final-20261208/verifier-e/release/controller-d-e-comparison.json) |
| D에서 수락한 기존 계약을 E에 적용 | D의 원래 컴파일된 테스트 44개 클래스로 E를 재실행해 650/650, 종료 0이었다. [동일 테스트 바이트로 재현](../../../var/astra-final-20261208/verifier-e/release/inherited-d-44-on-sealed-e-receipt.json) |
| E 검증기·관계 재생 집중 검사 | 103/103, 종료 0. [JUnit XML](../../../var/astra-final-20261208/verifier-e/release/exact-focused.xml) |

## C에서 끊긴 근거와 D의 수정

C의 Neo4j에서 방향, 관계 종류, 원본과 리비전이 같은 간선 두 개를 만들었다. 저장소의 실제 ID는 서로 달랐다. C는 조회 결과에 관계 설명과 리비전만 남겼고, 복원한 청크는 도착점 자료의 청크였다. 두 원본 청크 중 어느 것이 선택된 관계를 뒷받침했는지 구분할 수 없었다. [C 재현 영수증](../../../var/astra-final-20261208/edges/run-w71aytxr/receipt.json)

D는 기존 MERGE 키를 유지하며 새 개인 첨부 관계에 기여한 원본 청크를 기록한다. 기존 1·2홉 조회에서 실제 선택한 관계의 저장 방향, 양 끝점, 종류 및 기여한 원본·리비전·청크를 반환한다. 조회한 도착점 자료와 각 관계를 뒷받침하는 원본은 구별한다. 출처를 알 수 없는 기존 관계, 부분 재색인, 원본 청크 상한 초과, 잘린 경로는 검색 결과를 유지하며 정확한 간선 증빙을 생략한다. [관계 기록](../../../main/java/com/example/lms/service/rag/graph/Neo4jKgChunkWriter.java#L325) · [1·2홉 조회](../../../main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java#L140)

기존 권한 확인을 통과하고 정확한 원본 청크를 복원할 수 있을 때만 범위별 해시를 발급한다. 내부 관계 ID·원문·소유자 키는 공개 인용에 넣지 않는다. JVM 내 인증값은 검색 메타데이터가 공개 자료형으로 승격될 때까지만 사용한다. 공개 자료형을 저장한 이력은 프로세스 키 없이 읽는다. 기존 일반 인용의 4,096바이트 상한을 보존했고, 형식 검증을 통과한 관계 증빙의 길이만 별도 계산한다. 같은 도착점에 새 인용을 만들거나 본문에 표식을 삽입하는 코드는 추가하지 않았다. [권한 경계](../../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L152) · [메타데이터 확인](../../../main/java/com/example/lms/service/rag/handler/SeededGraphWitness.java#L29) · [인용 자료형](../../../main/java/com/example/lms/dto/RagEvidenceMetadata.java#L47) · [이력 크기 검사](../../../main/java/com/example/lms/api/ChatTraceMetaMessageRestorer.java#L64)

## 회귀 검사와 적용 범위

별도로 짧은 답변 정책에서 인용 지시 충돌을 재현했다. 실제 D 클래스가 서명한 그래프 행 `V1/KG`와 문서 행 `D1/LOCAL_DOC`를 함께 제시하면, 둘 다 첨부 출처를 가졌다는 이유로 출력 지시가 `[D]` 형식을 요구했다. 문서 전용 출력 지시를 모든 근거가 실제 문서인 경우로 제한하는 한 조건 수정안을 별도 패치로 만들었다. 격리 검사에서 문서 전용 답변, 깊은 혼합 답변, 짧은 혼합 답변과 검증기의 V 표지 승인이 모두 통과했다. 이 패치는 위 SHA의 D JAR에 들어 있지 않다. [제품 분기](../../../main/java/com/example/lms/prompt/StandardPromptBuilder.java#L828) · [D 재현](../../../var/astra-final-20261208/runtime/prompt-citation-review/exact.log) · [수정안 검증](../../../var/astra-final-20261208/runtime/prompt-citation-review/guard.log) · [별도 패치](../../../var/astra-final-20261208/runtime/prompt-citation-review/d-relative-mixed-citation-guard.patch)

| 검사 | 관측한 결과 |
|---|---|
| Gradle의 d7 단독 기준선 | 원본 8/9, 종료 1. C에서도 같은 단언이 실패했다. |
| D에서 원래 34개 클래스 | 304/304. 공개 웹 차단과 내부 그래프 필수 조건을 함께 보존했다. |
| D에서 확장한 첫 41개 클래스 | 354/355, 종료 1. 후보 A와 C에서도 단일 후보인데 재랭커 호출을 기대한 동일 단언이 실패했다. |
| 최종 D의 지정 Gradle 검사 | 41개 클래스 356/356, 추가 3개 클래스 294/294. 같은 지문의 최종 소스에서 각 종료 0, 합계 44개 클래스 650/650, 실패·오류·건너뜀 0. |
| 저장소 전체 Gradle | 선택되지 않은 클래스와 부가 테스트 과업을 포괄하는 전체 실행은 미실행이다. |
| 빌드 및 구조 | bootJar, LangChain4j 버전 순수성, 소스 집합 위생, Spring 의존성 잠금 검사 종료 0. |
| 독립 확인 | 오프라인 평가기 37/37, 격리 D JAR HTTP 시나리오 5/5. 별도 검증에서 기존 v4 포인터로 일반 및 그래프 인용 16개를 저장·복원했다. |

d7의 서비스 계약은 외부 웹이 금지된 내부 아키텍처 질문에 대해 내부 RAG와 그래프를 필수로 지정한다. 실행 검사에서 그래프가 한 번 근거를 반환했고 웹·Self-Ask 웹·분석 웹 호출은 각각 0회였다. 같은 체인에서 웹을 허용한 대조는 웹을 한 번 호출했다. 재랭커 테스트는 단일 후보를 그대로 전달하는 경우와 두 후보를 입력받아 두 번째 후보를 선택하는 경우를 모두 확인한다. [d7 계약](../../../src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java#L99) · [실제 체인의 그래프·웹 검사](../../../src/test/java/com/example/lms/service/ChatRagOnlyRetrievalStepTest.java#L75) · [재랭킹 검사](../../../src/test/java/com/example/lms/service/ChatInitialEvidencePipelineTest.java#L47) · [최종 Gradle 범위](../../../var/astra-final-20261208/gradle-D-verifier/final-selected.json)

## 일반 사용자와 원격 저장소

| 범위 | 판정 |
|---|---|
| D의 정식 일반 사용자 2명 | 각자 자기 첨부의 원본 ID와 리비전 2를 SSE와 재열기에서 확인했다. 상대방의 합성 표식은 0건이었다. 각자 에이전트 병합·취소에 성공했고 토큰 없는 취소는 거절됐다. 두 계정 전용 검사 7/7이다. |
| D의 계정 검사 한계 | 합성 응답의 별도 판정기는 `judge_call_failed`로 두 답변 모두 `UNVERIFIED`였다. 별도 상세 트레이스 엔드포인트는 404였다. 총 2계정의 합성 트래픽이 단일 시나리오 도구의 8회 상한을 넘겨 범용 검사기는 `incomplete`를 기록했다. |
| 실제 Pinecone | B의 임시 인덱스로 벡터 2개·네임스페이스 2개를 검증하고 정리한 영수증을 보존했다. B/C와 C/D의 어댑터 바이트가 일치한다. 이 후속 작업의 호스팅 호출·새 원격 리소스는 0건이다. C 또는 D 브라우저가 호스팅 Pinecone을 사용한 종단 간 경로는 미검증이다. |

[D 계정 수락](../../../var/astra-final-20261208/accounts-d/acceptance.json) · [D 소유권과 벡터 범위](../../../var/astra-final-20261208/accounts-d/offline-fixtures.json) · [C/D 어댑터 지문](../../../var/astra-final-20261208/accounts-d/vector-class-compare.json) · [B 호스팅 영수증](../../../var/astra-followup-20261208/remote/hosted-final.json)

## 보존 및 재현

기준 커밋은 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`이다. C JAR의 SHA-256은 `6e4080a65db63bd22f4a3a37b2cb7e4ad89d21a9764d93c4abf69bc40c8d23b6`, D는 `d930998002a71fc7cb4b17731afd7e4f4e07751721edf542f59741f3b1ac04d1`이다. 후보 C에서 출발한 D 패치는 제품 8개 파일과 테스트 3개 파일이다. 11개 파일 모두 원래 작업 트리 바이트에서 패치를 적용한 뒤 정확한 사후 지문이 재현됐고 역방향 확인도 통과했다. [변경 전체와 전후 해시](source-receipts.json) · [적용 패치](candidate-d.patch)

후보 D를 봉인할 때 기존 16개 패치 파일·README와 B/C 후속 파일 8개를 다시 읽었다. 당시 서로 다른 25개 모두 이전 수락 시 SHA-256과 일치했다. D의 변경 파일은 이 25개와 겹치지 않는다. 이후 E의 추가 변경과 공유 작업 트리에서 관측한 차이는 E 영수증에 따로 기록했다. [D 보존 영수증](../../../var/astra-final-20261208/preservation.json) · [E 및 현재 소스](source-receipts-e.json)

두 JAR의 5,010개 항목 중 4,973개는 동일했다. 37개 차이를 독립 검수해 모두 변경 대상 제품 클래스·중첩 클래스와 빌드 시각·식별 정보·중첩 ZIP 시각으로 확인했다. Java 17, LangChain4j 1.0.1, 모델과 공급자 구성, 정적 UI와 디버깅 기능을 유지했다. 기존 비교에서 후보 수를 1,007개에서 356개로 줄였을 때 Recall@10은 72.62%에서 65.48%로 하락했다. 동적 검색 깊이와 앵커 필터를 기본값으로 채택하지 않았다. [패키지 독립 비교](../../../var/astra-final-20261208/review/candidate-d-independent.json) · [이전 검색 실험](../astra-architecture-20261208/REPORT.ko.md)

## 실행자 및 재실행 방법

Astra와 SOL-01~05는 이전과 같은 6개 세션을 사용했다. SOL-01은 실제 모델과 브라우저, SOL-02는 Neo4j 간선 및 사용자 소유권, SOL-03은 검색·압축·임베딩, SOL-04는 공급자·테스트 계약, SOL-05는 독립 수락을 담당했다. 기존 Devin D01~D20의 정확한 작업 ID·관리 큐 ID·네이티브 세션·역할·판정 근거는 실행자 명세에 기록했다. 20개 모두 이전에 실제 무료 SWE-2.1 Max에서 완료됐고, 독립 검수에서 6개가 수락, 14개가 명시된 범위에서 수락됐다. 이번에는 Gradle 실행 범위를 조사하는 무료 작업 한 개를 별도로 배정했다. 작업 ID는 `20261208-124256-gradle-suite-safe-discovery-174580`, 세션은 `synonymous-cornucopia`다. 366개 테스트 소스에서 선언 2,457개를 찾았고 이 숫자는 실행된 테스트 수에 포함하지 않았다. [전체 실행자 명세](agents.json) · [보충 Devin 검수](../../../var/astra-final-20261208/review/supplemental-discovery-verdict.json)

다음은 이 작업 공간의 프로젝트 루트에서 실행하는 로컬 재현 명령이다. 후보 JAR, Java 17, 현재 저장소와 검증에 사용한 로컬 Neo4j 설치가 필요하다. 압축·저장 검사와 Neo4j 검사는 모델 호출 없이 실행한다. 실제 모델 요청의 재검토에는 보관한 브라우저·서버 영수증을 쓴다. [후보 D JAR](../../../var/astra-final-20261208/build/astra1208d/root/libs/src111_merge15.jar) · [검증 자료 ZIP](replay.zip)

```powershell
python -X utf8 -B var/astra-final-20261208/review/replay_d_patch.py
python -X utf8 -B var/astra-final-20261208/compression/run-packaged-d.py pressure
python -X utf8 -B var/astra-final-20261208/compression/run-packaged-d.py downstream
python -X utf8 -B var/astra-final-20261208/edges/run.py --packaged-d d930998002a71fc7cb4b17731afd7e4f4e07751721edf542f59741f3b1ac04d1
python -X utf8 -B var/astra-final-20261208/review/primary_request.py 113
python -X utf8 -B var/astra-final-20261208/review/primary_request.py 118
python -X utf8 -B var/astra-final-20261208/verify_e_patch.py
python -X utf8 -B var/astra-final-20261208/edges/verify-118/run.py --packaged-e var/astra-final-20261208/verifier-e/release/src111_merge15.jar c6934759a2912b4e00eb7972b1109763e3e10c9def012b3a7a1f923d26fe4e31
```

압축 검사와 실제 요청을 비교할 때 각 파일의 요청 해시를 사용한다. 저장소 전체 Gradle 실행과 모델 비용 총액은 이 묶음에서 산출하지 않았다. 기존 Git staging과 운영 서버는 검증 대상 산출물에서 제외했다. 운영 승격과 GitHub 반영은 별도 승인 대기다.

로컬 임베딩 실험을 정리하면서 SOL-03이 관련 없는 합성 모듈 이름으로 PowerShell 패키지 조회 명령을 한 번 시작했다가 취소했다. 등록된 갤러리에 이름 조회가 전달됐는지는 확인되지 않았으며 설치는 없었다.
