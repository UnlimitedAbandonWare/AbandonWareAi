# 저장한 답변의 인용을 확인하는 방법

[로컬 채팅 화면 녹화 GIF](citation-history-walkthrough.gif)에서 사용자는 이전 답변의 `[W1]`을 선택해 그 문장의 출처를 열고, 그래프와 이력을 거쳐 같은 답변을 다시 연다. 다른 문서로 연결된 표식과 연결할 출처가 없는 표식은 인용 행을 만들지 않는다.

영상에는 공개 가능한 합성 질문과 답변을 사용했다. 제품의 대화 저장 서비스와 트레이스 포인터 저장기를 통해 임시 H2에 메시지 두 건과 근거 네 건을 저장했다. 실제 로그인과 세션 상세 API를 사용했으며 브라우저 응답 교체는 0건이다. 소유자 조회는 HTTP 200, 다른 일반 계정의 동일 세션 조회는 HTTP 403, 브라우저의 두 번의 이력 열기는 각각 HTTP 200이었다. 모델 생성 요청은 0건이었다. 촬영한 개발 후보 JAR의 SHA-256 앞 12자리는 `b2d92947a88f`다.

## 소스에서 따라가기

| 확인할 질문 | 구현과 검사 |
| --- | --- |
| 대화를 다시 열 때 어떤 출처를 보여 주는가? | [대화 저장 계약](../../main/java/com/example/lms/service/ChatHistoryService.java), [요청별 포인터 저장](../../main/java/com/example/lms/api/ChatTraceSnapshotPointerPersister.java), [이력 복원](../../main/java/com/example/lms/api/ChatTraceMetaMessageRestorer.java) |
| 한 문장의 표식이 같은 문서의 출처를 가리키는가? | [답변 렌더러](../../main/resources/static/js/chat-answer-renderer.js), [그래프 표시](../../main/resources/static/js/chat-evidence-graph.js), [일반·충돌·복원 사례](../../src/test/js/chat-evidence-graph-ux.test.cjs) |
| 글자 그대로 보여 준 HTML 예제 안의 표식을 인용으로 셌는가? | 저장소 루트에서 `node --test src/test/js/chat-answer-renderer-stream-perf.test.cjs`를 실행한다. [렌더러 검사](../../src/test/js/chat-answer-renderer-stream-perf.test.cjs) |
| 실제 모델이 두 관계를 사용했는가? | 해당 요청에서 검색된 두 물리 간선의 방향과 출처 리비전, 프롬프트와 검증 후 문장 옆의 표식을 대조해야 한다. 영상은 화면 표시와 이력 복원까지 보여 준다. [관계 조회](../../main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java), [근거 승인](../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java) |

## 기술경력 개발서 연결 후보

| 기존 GIF 지문 (SHA-256 앞 12자리) | 화면의 의미 | 권장 연결 |
| --- | --- | --- |
| `07e2db7b52e4` | 검색 경로가 바뀌는 개념 도식 | 검색 경로 선택의 설계 설명에 유지 |
| `7fb7649cacee` | 중앙 RAG 노드를 강조하는 개념 도식 | 검색과 근거 통합을 소개하는 페이지에 유지 |
| `2b1a67c6f40f` | 그래프 노드와 연결 강조 | 설계 도식은 보존하고, 인용 조작을 설명하는 자리에는 위 GIF 사용 |
| `09b6020d523a` | 여러 지표를 훑는 측정 화면 | 측정 대상·조건·결과 기록이 확인될 때 성능 설명에 연결 |
| `a06d005d08b2` | 차트와 비율을 강조하는 화면 | 실제 수치를 뒷받침하는 측정 기록을 확보할 때까지 정량 성과 설명 보류 |

새 영상의 파일명은 `citation-history-walkthrough.gif`다. 1170×828, 5프레임, 10.7초이며 SHA-256은 `09fab8d1bb8d7995254fb3689b026e8c1c4ad55c6ce59f8e8283ed61ce9b3dd2`다. 다섯 원본은 보존했다. 별도 기술경력 개발서에서 각 원본을 직접 참조하는 위치는 미확인이다.
