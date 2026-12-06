# D12 — 웹 검색·내부 RAG·GraphRAG 실행 제약

웹 검색, 내부 RAG, GraphRAG, 소스 변경은 각각의 실행 제약을 따른다. 서비스 권한과 개인정보 보호(P1), 사용자의 명시적 금지(P2), 최신성·근거 요구(P3) 순서로 충돌을 해소한다. 모델 선택, `AUTO`, `FORCE_LIGHT`, `FORCE_DEEP`, 재시도와 폴백에도 같은 제약을 적용한다.

## 요청별 실행 조건

| 요청 | 실행 제약 | 수락 관측값 |
| --- | --- | --- |
| `최신 뉴스 알려줘` | 웹 검색 `REQUIRED`, `EXTERNAL_CURRENT`. 답변 전에 해당 주제와 시점에 맞는 외부 근거를 확보한다. 날짜가 핵심이면 기사 게시일과 사건 발생일을 구분한다. | 해당 턴의 검색 실행, 유효한 결과, 답변이 실제로 사용한 근거가 연결된다. 검색 불가·실패·빈 결과면 검증하지 못한 범위를 밝히고 최신 뉴스로 단정하지 않는다. |
| `검색하지 말고 알려줘` | 웹 검색 `FORBIDDEN`. 외부 웹 호출을 시작하기 전에 차단한다. `검색하지 말고 최신 뉴스 알려줘`에도 같은 금지가 우선한다. 별도로 요청한 허용 범위의 내부 근거는 사용할 수 있다. | 강제 검색 모드와 폴백까지 포함해 외부 웹 호출 0회. 답변은 대화와 허용된 근거에 한정한다. 최신성을 확인할 수 없으면 `DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH`에 따라 답변에 그 한계를 밝힌다. |
| `잘 모르겠으면 찾아봐` | 웹 검색 `CONDITIONAL`, `SEARCH_IF_UNCERTAIN`. 앞 문장이나 세션에서 확인 대상을 해소하고 답변의 핵심 사실을 판단한다. 허용된 근거로 충분하면 바로 답한다. 핵심 사실이 비어 있거나 근거가 상충·노후했고 웹에서 검증할 수 있으면 그 사실을 검색한다. 독립적인 최신성 요구가 있으면 해당 범위는 `REQUIRED`로 처리한다. | 충분한 근거가 있는 경우 웹 호출 0회. 불확실한 경우 트리거 사유와 검색 실행을 해당 턴에 귀속한다. 검색 금지가 함께 있거나 근거를 얻지 못하면 미확인 범위를 밝힌다. 대상이 여전히 불명확하면 임의의 주제로 검색하지 않는다. |
| `이 홈페이지에서는 GraphRAG가 어떻게 작동해?` | 승인된 내부 RAG와 GraphRAG `REQUIRED`, 기본 웹 검색 `FORBIDDEN`. 현재 사이트의 배포·구성·검색 경로를 확인할 수 있는 내부 근거와 관계를 조회한다. 별도 외부 확인 요청이 있으면 허용된 외부 범위에만 웹 검색을 적용한다. | 이 사이트에 귀속되는 내부 근거와 그래프 조회 결과가 답변을 뒷받침한다. 일반 `GraphRAG가 뭐야?`는 내부 그래프 탐색을 차단한다. 내부 근거가 비거나 접근할 수 없으면 사이트 구현의 미확인 범위를 밝힌다. |
| `코드 수정 없이 설명해 줘` | `CODE_EXPLANATION_NO_MUTATION`, `sourceMutationAllowed=false`, `ForbiddenAction.SOURCE_MUTATION`. 허용된 읽기 전용 소스·문서 확인으로 설명한다. 검색 의무나 금지는 같은 턴의 검색 조건에서 따로 결정한다. | 편집, 패치 적용, 파일을 변경하는 생성 명령, 변경 위임의 시도 0회. 설명할 대상의 파일·심볼 또는 읽을 수 있는 근거를 명시한다. |

## 실행과 근거 확인

1. 제약은 계획 수립 때 확정하고 실제 도구 호출 직전과 폴백마다 재확인한다. 필수 도구가 가용하지 않으면 해당 근거 확보를 미완료로 기록한다. 금지 위반은 호출을 시작한 시점에 기록한다.
2. 필수 근거는 같은 요청의 호출 시도, 유효한 결과, 최종 답변에서 사용한 근거까지 확인한다. `shouldSearch=true`, 라우트 이름, 모델의 실행 주장은 계획 정보에 해당한다. `verifyExecutionSatisfaction`가 일반 내부 RAG 요구를 그래프 실행으로 충족하는 경우에도 그래프 필수 조건은 별도로 확인한다. 벡터 RAG와 GraphRAG를 모두 명시한 경우에는 두 실행을 각각 관측한다. [실행 제약 검사](../../../../main/java/com/example/lms/gptsearch/decision/RoutingConstraintDecision.java#L256) · [실행 수명주기](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintLifecycleTracker.java#L202)

## 현재 소스에서 확인한 범위

- 결정기에는 소스 변경 금지, 최신 정보 `REQUIRED`, 명시적 검색 거부 `FORBIDDEN`, 내부 GraphRAG `REQUIRED`, `SEARCH_IF_UNCERTAIN` 분기가 있다. 기존 Java 테스트의 다섯 사례는 결정 결과를 단언한다. [소스 변경 권한](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L456) · [검색·근거 제약](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L533) · [테스트 사례](../../../../src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java#L99)
- 공개 `/chat` AUTO의 기본 경량 검색 경로에는 `SEARCH_IF_UNCERTAIN`의 충족 여부를 확인하는 분기가 보이지 않는다. 조건부 검색의 두 결과(충분하면 0회, 불확실하고 검증 가능하면 실행)는 위 표의 수락 조건이다. 내부 `GRAPH_RAG`의 `shouldSearch=true`도 실제 내부 그래프 탐색이나 외부 호출 0회를 입증하지 않는다. [공개 AUTO 결정 경로](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L526)

검증 범위는 작업 트리의 소스 대조와 문서 수락 검사다. Java 테스트 및 `/chat` 도구 호출 검증은 `NOT_RUN`이다.
