# D08 다중 턴 문맥·정정·주제 전환 감사

- Fallback ID `fc-4d822e005f367586-d08-multiturn-context-topic-shift`
- 원 Devin 실행 `20261206-121452-devin-08-multi-turn-context-carr-3e2bf4`, 종료 사유 `rate_limit_no_replay`
- 작업 트리 기준 HEAD `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- 관측 범위는 현재 Java 소스에서 컴파일한 로컬 합성 프로브와 `ChatWorkflow` 호출 경로 정적 추적이다. [프로브 JSON](../../../../var/constraint-routing-eval/d08-multiturn-context-topic-shift/sol62-probe-results.json)

## 네 발화의 관측 결과

검색 결과 열은 공개 채팅 AUTO 정책 함수의 결정이다. `looksLikeSessionContextQuestion`은 아래 네 발화에서 모두 `false`였다. 양성 대조문 ‘방금 내가 뭐라고 말했어?’에서는 `true`였다.

| 현재 발화 | 주제 인계와 제약 | 공개 AUTO 결정 |
| --- | --- | --- |
| 그거 왜 그런 건데? | 후속 발화, 합성 이력에서 `JVM` 인계, `contextRequired=true`, 웹 `OPTIONAL` | `LITE_RAG` · `default_public_auto_light_search` |
| 두 번째 방법은? | 후속 발화, `캐시` 인계, 이전 턴 참조 감지, `contextRequired=true`, 웹 `FORBIDDEN` | `DIRECT_ANSWER` · `session_context` |
| 아니 내가 말한 건 그게 아니야 | 후속 발화, 이름을 지정한 정정 없음, 기존 `알드린` 인계, `contextRequired=true`, 웹 `FORBIDDEN` | `DIRECT_ANSWER` · `session_context` |
| 됐고 다른 이야기 하자 | 명시적 주제 전환, 기존 인계 해제, `contextRequired=false`, 웹 `FORBIDDEN` | `DIRECT_ANSWER` · `session_context` |

1. **지시어와 검색 정책.** `isFollowUpQuery`는 지시어를 받아들여 기존 주제를 인계한다. 검색 쪽의 문맥 술어는 대화 메타 참조와 후속·회상 표지를 함께 요구하므로 ‘그거’만으로는 검색 억제가 걸리지 않는다. 제약 해석기는 문맥 필요와 웹 허용 여부를 따로 계산한다. 이 조합에서 공개 AUTO 경량 검색이 선택됐다. 문맥에만 있는 대상을 외부 검색으로 해석할 가능성이 있다. 검색 결정만 관측했다. [인계 판정](../../../../main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java#L317) · [문맥 술어](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L809) · [제약 계산](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L500) · [공개 AUTO 조건](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L613)
2. **순서 참조.** ‘두 번째 방법은?’은 별도 세션 후속 매처로 웹 검색이 억제된다. 프로브에서 `targetNarrowedToOrdinal=false`였고 인계된 값은 목록의 상위 주제 `캐시`였다. 두 번째 항목인 TTL 조정을 실제로 답하는지는 프롬프트 이력과 모델 실행으로 확인해야 한다. 변형 ‘그중에서 두 번째 걸로 해줘.’는 문맥이 필요하면서도 세션 후속 매처에서 빠져 `LITE_RAG`로 갔다. [세션 후속 매처](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L321) · [프롬프트 이력 전달](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3646)
3. **정정과 대상 변경.** ‘아니 내가 말한 건 그게 아니야’는 검색을 억제하지만, 대상명이 없는 정정이라 명시적 대상 교체가 발생하지 않는다. 합성 이력에서 기존 주제가 여전히 반환됐고 인계 함수는 `알드린 아니 내가 말한 건 그게 아니야`를 만들 수 있었다. `ChatWorkflow`는 기존 검색 연속 쿼리와 확정 주제, 신뢰도 높은 재작성 등을 먼저 평가하며 해당 인계 앵커는 후순위다. 모델이 정정을 받아들였는지나 실제로 어느 쿼리가 프롬프트에 들어갔는지는 관측하지 않았다. 대조문 ‘아니, 알드린 말고 네리아야’는 `네리아`를 새 대상으로 내놓고 `알드린`을 제외 대상으로 기록했다. [정정 분석](../../../../main/java/com/example/lms/util/QueryTypeHeuristics.java#L273) · [주제 인계 우선순위](../../../../main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java#L663) · [워크플로 대상 잠금](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L2189) · [최종 쿼리 선택](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L2297)
4. **전환 경계.** `ActiveConversationTopic` 실행 프로브에서 일반 세션 경로는 `resetNow=true`, `scopesMemory=true`, 메모리 `null`, 현재 이력 0건이었다. 다음 턴 합성 이력은 전환 메시지 ID 3을 경계로 ID 3·4만 남겼다. `ChatWorkflow`는 이 결과를 검색용 이력과 프롬프트용 이력·메모리에 적용한다. 명시적으로 공급된 대화 컨텍스트 경로에서는 같은 프로브의 `resetNow=false`였고, 소스상 공급된 이력·메모리를 사용한다. 제약 상태 프로브에서도 전환 턴의 `priorTopicCleared=true`, `contextRequired=false`였다. 새 요청을 덧붙인 대조문 ‘됐고, 다른 이야기 하자. 오늘 저녁 메뉴 추천해 줘.’는 기존 주제를 비우면서 자체 문구로 웹 `REQUIRED`를 얻었다. [경계 판정과 이력 절단](../../../../main/java/com/example/lms/service/ActiveConversationTopic.java#L50) · [검색용 이력](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L2025) · [프롬프트용 이력과 메모리](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3344)

## 검증 범위

- `javac`, 기존 `MultiTurnAuditHarness`, 추가 주제 경계 프로브 모두 종료 코드 0. 현재 감사 대상과 직접 관련 소스를 먼저 컴파일하고 기존 로컬 Spring Boot JAR의 클래스와 의존성을 클래스 경로에 제공했다. 실행 전후 소스 SHA-256이 일치했다.
- 추가 프로브에서 현재 전환 턴의 메모리 범위와 후속 턴의 이력 절단을 확인했다. 실제 `ChatWorkflow` 실행, 모델 응답, 외부 검색, DB 쓰기 및 브라우저 확인은 수행 범위 밖이다. 따라서 위 검색 결정으로 외부 요청 수나 답변 품질을 판정할 수 없다.
- 해당 발화를 실제 회귀 검사로 검증할 때는 한 합성 세션에서 순서 참조가 직전 목록의 두 번째 항목을 선택하는지, 대상 없는 정정에서 기존 해석을 재단정하지 않는지, 전환 뒤 프롬프트에서 이전 주제가 제외되는지를 확인한다.
