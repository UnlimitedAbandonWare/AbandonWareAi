# 채용 리뷰 가이드

초기 제품팀의 풀스택·AI 제품 엔지니어 면접에서 검토할 사례 세 가지다. 각 사례는 설계 선택과 그 대가, 실행한 검증의 범위를 보여 준다. 근거는 2026-11-13 **로컬 작업 트리**다. 이 가이드와 연결된 [Engineering notes](ENGINEERING.md)는 Git에 추적되지 않는 로컬 문서이며, 소스와 테스트 링크도 로컬 기준이다. GitHub에 게시하지 않았고 README에는 이 가이드 링크가 없다.

## 5분 검토 경로

| 시간 | 볼 곳 | 확인할 질문 |
| --- | --- | --- |
| 0:00–1:30 | 사례 1의 [BFF 중계](../frontend/src/lib/bff.js#L126)와 [SSE 회귀 테스트](../frontend/test/bff.test.mjs#L205) | 헤더 대기 시간이 지나도 늦게 도착한 SSE 이벤트를 읽을 수 있는가? |
| 1:30–2:45 | 사례 2의 [첫 검색 종료 조건](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L398)과 [검색 실패 테스트](../src/test/java/com/example/lms/search/provider/HybridWebSearchProviderBoundedFallbackTest.java#L98) | 검색 결과가 비었을 때와 검색 자체가 실패했을 때 어떤 차이가 생기는가? |
| 2:45–4:00 | 사례 3의 [답변 공개 분기](../main/java/com/example/lms/service/ChatWorkflow.java#L8832)와 [검증을 통과해도 쓰기를 막는 테스트](../src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java#L824) | 답변을 공개하는 조건과 재사용할 지식으로 남기는 조건은 어떻게 다른가? |
| 4:00–5:00 | 아래의 실행 증거와 면접 질문 | 재현된 동작과 추가 확인이 필요한 경계는 어디인가? |

## 사례 1. 채팅 SSE의 응답 헤더와 본문 수명

- **선택과 대가.** Next.js의 채팅 스트림과 RAG 조회 라우트는 백엔드 경로를 지정하고 공통 BFF에 전송을 맡긴다. BFF는 헤더 대기 타이머를 `finally`에서 해제하고 상류 응답 본문을 스트림으로 넘긴다. 이 방식은 늦게 생성되는 정상 본문을 보존하지만, 헤더를 보낸 뒤 상류가 멈춘 상황에는 별도 종료 조건이 필요하다. 공통 전송 코드를 수정하면 두 라우트에 함께 영향을 준다. [채팅 스트림 라우트](../frontend/src/app/api/chat/stream/route.js#L7) · [RAG 조회 라우트](../frontend/src/app/api/rag/query/route.js#L7) · [타이머 정리](../frontend/src/lib/bff.js#L172)
- **의존성 경계와 증거.** Next.js가 라우트 진입점을 제공하고 Fetch의 `Response`와 스트림 API가 본문을 전달한다. 헤더까지만 제한 시간을 적용하고 대기 중 요청 취소와 타이머 만료를 구분하는 것은 이 프로젝트의 정책이다. `finally`는 요청 취소 리스너도 제거한다. 주입한 전송 함수로 헤더 대기 중 취소와 늦게 도착한 SSE 이벤트를 확인했으며, 헤더 이후 브라우저 취소가 상류 생성까지 전달되는지는 확인하지 않았다. [취소 테스트](../frontend/test/bff.test.mjs#L190) · [지연 본문 테스트](../frontend/test/bff.test.mjs#L205)

## 사례 2. 검색 실패와 실제 결과 없음의 구분

- **선택과 대가.** 일반 제한 폴백 분기는 첫 검색 사이클에서 결과가 나오면 종료한다. 결과가 없더라도 사이클의 종료 사유가 `TRUE_ZERO`이고 시도 예산이 남을 때만 쿼리 확장으로 넘어간다. 확장이 성공하고 원래 검색어의 제약을 보존하며 예산도 남으면 검색을 한 사이클 더 수행한다. 공급자 실패가 확장과 재검색으로 이어지는 경우를 줄이는 대신, 첫 사이클이 실패하면 답변 근거를 확보하지 못할 수 있다. [실제 결과 없음 조건](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L398) · [확장 전 예산 확인](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L419) · [재검색 조건](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L440)
- **의존성 경계와 증거.** Brave와 Naver는 검색 결과와 실패 신호를 제공하고, Gemini는 조건을 충족한 요청의 검색어를 확장한다. 어느 상태에서 확장을 허용하고 원래 제약을 어떻게 지킬지는 프로젝트 코드가 정한다. [Brave 우선 사이클](../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L618)은 상황에 따라 두 공급자를 모두 시도할 수 있다. 따라서 사이클 수로 공급자 API 호출 수나 비용을 계산할 수 없다. Java 테스트는 공급자 실패 시 확장하지 않는 경우와 실제 결과 없음 뒤 한 사이클만 더 검색하는 경우를 명세한다. 소스와 단언만 확인했다. [실패 시 확장 금지 테스트](../src/test/java/com/example/lms/search/provider/HybridWebSearchProviderBoundedFallbackTest.java#L98) · [추가 검색 사이클 테스트](../src/test/java/com/example/lms/search/provider/HybridWebSearchProviderBoundedFallbackTest.java#L198)

## 사례 3. RAG 답변 공개와 메모리 반영 판단

- **선택과 대가.** 채팅 워크플로는 `PromptContext`를 구성하고 `PromptBuilder`에 문맥과 지침 생성을 맡긴다. 최종 검증이 필요한 경로에서 검증 결과가 불명확하면, 공개가 허용된 일반 요청은 `UNVERIFIED` 상태로 답변 초안을 반환할 수 있다. 이 분기는 지식 기록을 허용하지 않는다. 명시적 근거나 지정된 출처 범위를 요구하는 요청에는 더 엄격한 공개 조건이 적용된다. 일반 요청의 응답성을 유지하는 대가로 미검증 초안이 사용자에게 전달될 수 있고, 보류 정책이 적용되는 요청은 사용할 수 있는 근거가 있어도 검증 결과에 따라 답을 받지 못할 수 있다. [문맥 구성](../main/java/com/example/lms/service/ChatWorkflow.java#L3284) · [프롬프트 생성](../main/java/com/example/lms/service/ChatWorkflow.java#L3642) · [최종 공개 판단 호출](../main/java/com/example/lms/service/ChatWorkflow.java#L4834)
- **의존성 경계와 증거.** [검증 서비스](../main/java/com/example/lms/service/ChatWorkflow.java#L4805)는 후보 답변에 대한 판정을 돌려준다. 공개 상태와 지식 기록 자격은 프로젝트의 [공개 및 근거 정책](../main/java/com/example/lms/service/ChatWorkflow.java#L4884)과 [후처리](../main/java/com/example/lms/service/ChatWorkflow.java#L4916)가 판단한다. 워크플로의 이 경로는 `memorySaveAllowed()`일 때만 [지연 쓰기를 준비](../main/java/com/example/lms/service/ChatWorkflow.java#L5006)한다. Java 테스트는 미검증 초안을 공개해도 기록은 막는 분기와, 모의 검증이 답변을 받아들여도 출처 귀속 정보가 부족하면 공개를 보류하고 메모리·학습 쓰기를 호출하지 않는 경우를 명세한다. 소스와 단언을 확인했으며, DB 저장 결과와 화면에 표시된 상태는 관측하지 않았다. [일반 요청 테스트](../src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java#L270) · [근거 요구 요청 테스트](../src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java#L307) · [검증 통과 후 쓰기 차단 테스트](../src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java#L824)

## 실행 증거

| 확인 항목 | 상태 | 범위 |
| --- | --- | --- |
| `node --test frontend/test/bff.test.mjs` | PASS | 2026-11-13, Node.js v24.13.0, 종료 코드 0. 13개 통과, 실패·취소·건너뜀 0개. 요청 헤더, 리다이렉트, 전송 실패, 취소, SSE 본문과 응답 읽기 계약을 로컬에서 검사했다. |
| Java 검색 폴백·답변 공개 테스트와 Gradle 빌드 | NOT_RUN | 연결된 소스와 테스트의 분기 및 단언만 읽었다. 현재 작업 트리에 `FactVerifierService`, `NoEvidenceChatFallback`, `FinalAnswerPostProcessor`, `HybridRetriever`, `LangChainRAGService`, `UnderstandingCommitService` 소스가 없고 `build.gradle.kts`는 보호된 하드링크다. 필요한 소스와 빌드 입력이 갖춰진 정상 작업 트리에서 두 테스트를 실행해야 한다. |
| 실제 `/chat`, 브라우저·프록시, 인증, DB·메모리 저장, 검색·모델 공급자, 운영 부하 | NOT_RUN | 요청부터 화면과 저장 결과까지의 연결, 모델 품질, 운영 성능을 평가하려면 각 경계에서 실행 증거가 필요하다. |

Java 입력이 갖춰지면 저장소 루트에서 `./gradlew.bat test --tests com.example.lms.search.provider.HybridWebSearchProviderBoundedFallbackTest --tests com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest`로 두 계약을 확인할 수 있다.

## 초기 제품팀 역할과 면접 답변

**초기 제품팀에서 맡기 좋은 일.** 풀스택·AI 제품 엔지니어로서 응답이 중간에 끊기거나 근거가 부족한 문제를 브라우저, 전송, 검색, 답변 정책으로 나눠 진단하는 역할에 잘 맞는다. 헤더와 본문의 수명을 분리해 재현하고, 공급자 장애와 실제 검색 결과 없음을 구분하며, 답변 공개와 재사용 자격을 따로 설명할 수 있다는 점이 강점이다.

**검토할 리스크.** 공통 BFF의 변경은 여러 라우트에 영향을 준다. 검색 상태를 잘못 분류하면 필요한 재검색을 막거나 불필요한 호출을 유발할 수 있다. 미검증 초안을 공개하는 경로는 사용자가 화면에서 그 상태를 알아볼 수 있는지도 확인해야 한다. 운영까지 단독으로 맡길 수 있는지는 실제 장애 대응과 배포 검증으로, 개인별 기여 범위는 변경·리뷰 기록으로 따로 판단해야 한다.

| 면접 질문 | 답변 예시 |
| --- | --- |
| 스트림 타이머를 왜 헤더에서 해제하나요? | 답변 토큰은 헤더 이후에도 도착합니다. 같은 타이머를 본문까지 유지하면 진행 중인 답변이 중단될 수 있습니다. 지연된 SSE 본문은 로컬 테스트에서 읽었고, 헤더 이후 멈춘 스트림의 종료는 실제 서버와 브라우저에서 확인할 문제입니다. |
| 첫 검색이 비었을 때 바로 다른 서비스를 부르면 어떤 문제가 생기나요? | 결과가 실제로 없는 경우와 공급자 실패가 같은 빈 목록처럼 보일 수 있습니다. 실패를 결과 없음으로 처리하면 장애 중에도 확장과 재검색이 이어집니다. 이 분기는 검색 상태와 시도 예산을 먼저 확인합니다. |
| 검증 서비스가 응답하지 않으면 사용자에게 무엇을 보여 주나요? | 일반 요청은 공개 정책이 허용할 때 미검증 초안을 반환할 수 있고, 해당 분기는 지식 기록을 허용하지 않습니다. 근거가 필수인 요청은 공개를 보류할 수 있습니다. Java 테스트가 이 결정을 명세하며, 실제 화면 표시와 저장 결과는 별도로 확인해야 합니다. |
| 이 사례에서 직접 입증할 수 있는 결과는 무엇인가요? | 현재 코드에서 설계 분기를 추적했고, BFF 전송 테스트 13개를 로컬에서 실행해 모두 통과했습니다. 개인 기여는 담당 변경과 리뷰 기록으로 설명하고, 운영 성과는 실제 운영 관측 자료로 입증하겠습니다. |

### 60초 면접 답변

“이 프로젝트에서 보여 드리고 싶은 건 AI 답변이 늦거나 근거가 부족할 때 어디서 어떤 결정을 내리는지입니다. 채팅은 헤더가 온 뒤에도 답변이 이어져서, 헤더 대기 타이머가 늦게 도착한 SSE 이벤트를 끊지 않는지 확인했습니다. 관련 BFF 테스트 13개는 로컬에서 통과했습니다. 일반 검색 폴백에서는 첫 검색이 실제 빈 결과이고 예산이 남을 때만 Gemini로 검색어를 확장하고, 답변에서는 화면에 내보낼 수 있는지와 지식으로 남길 수 있는지를 따로 판단합니다. 검증이 답변을 받아들여도 출처 정보가 부족하면 기록을 막는 경로가 있습니다. 두 Java 사례는 소스와 테스트 단언을 확인한 단계입니다. 다음에는 실제 요청 한 건을 따라가면서 화면의 검증 표시와 쓰기 결과를 확인하겠습니다.”
