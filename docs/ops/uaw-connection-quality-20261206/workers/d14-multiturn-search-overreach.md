# D14 — multi-turn correction·search overreach 정적 추적

## 결론 (3줄)
1. 주제 정정은 단순 형태에서 새 주체로 잠기지만, facet 없는 정정은 `subject`만 남는 검색어로 축소되고 형식 정정은 가짜 주제 또는 topic shift로 오인될 수 있다.
2. prior-web 재사용 판정은 주제 정정 해석보다 먼저 실행되어, 정정된 새 주제 검색에 이전 주제 근거가 섞일 수 있다.
3. 자가완결 코딩/고정 버전 API 예제는 self-contained 목록에 없어 base `DIRECT_ANSWER`여도 `default_public_auto_light_search`가 켜지고 `useWebSearch=true`가 된다.

## 1. Multi-turn subject correction 경계

### 확인된 정상 계약
- `explicitSubjectCorrection`은 `(제외 대상) + 아니라/아니고/말고/빼고 + (새 주제)` 형태만 파싱하고, `표·목록·코드·형식·포맷` 등은 주제로 승격하지 않는다: `main/java/com/example/lms/util/QueryTypeHeuristics.java:164-183`, `277-287`.
- 테스트는 `정정: Java 11이 아니라 Java 17 설정 알려줘`가 `subject=Java 17`, `excluded=Java 11`로 파싱됨을 고정한다: `src/test/java/com/example/lms/service/FollowUpTopicCarryoverHelperTest.java:309-313`.
- `ChatWorkflow`는 explicit correction을 `lockedSubject`로 승격하고, rewritten query를 `explicitCorrection.searchTerms()`로 둔다: `main/java/com/example/lms/service/ChatWorkflow.java:2191-2203`, `2232-2238`.
- provider 검색어도 같은 `correction.searchTerms()`로 재작성된다: `main/java/com/example/lms/api/ChatApiController.java:645-653`.

### 경계 gap S1 — facet 없는 정정은 원래 작업 형태를 잃는다
- `SubjectCorrection.searchTerms()`는 `facet == null`이면 `subject`만 반환한다: `main/java/com/example/lms/util/QueryTypeHeuristics.java:266-269`.
- 정적 반례: Turn1 `Java 11에서 두 문자열을 비교하는 코드를 보여줘` -> Turn2 `정정: Java 11이 아니라 Java 17이야`.
  - 정정 turn에는 facet가 없으므로 retrieval/provider query가 `Java 17` 하나로 축소된다. 근거: `QueryTypeHeuristics.java:266-269` + `ChatWorkflow.java:2232-2238` + `ChatApiController.java:651-652`.
  - 결과적으로 “코드 예제”라는 원래 작업 형식이 검색 계획에서 사라진다.

### 경계 gap S2 — format-only correction이 가짜 주제 또는 topic shift로 오인된다
- 주석 계약은 `표 말고 줄글로 바꿔 줘` 같은 대체/형식 표현이 topic을 끝내지 않는다고 명시한다: `main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java:103-105`.
- 그러나 correction vocabulary가 불일치한다. `QueryTypeHeuristics`는 `표·목록·리스트·불릿·마크다운·코드·형식·포맷`만 제외하고 `테이블·줄글`은 없다: `main/java/com/example/lms/util/QueryTypeHeuristics.java:164-166`, `284-286`.
- 정적 반례 S2a: `테이블 말고 줄글로 설명해줘`는 correction regex의 `excluded=테이블`, `subject=줄글`, suffix `로`, facet `설명해줘` 형태에 맞고, `테이블·줄글`이 correction 제외 집합에 없으므로 가짜 subject correction이 된다: `QueryTypeHeuristics.java:178-183`, `266-287`. 이 경우 carry 해석은 즉시 `줄글`을 반환한다: `main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java:671-674`.
- 정적 반례 S2b: correction regex에 걸리지 않는 `표 말고 목록으로 바꿔 줘`는 negation 주변 임의 토큰 검사로 넘어간다: `FollowUpTopicCarryoverHelper.java:1118-1135`. 이 검사는 길이 2 이상이고 non-topic/coreference가 아닌 첫 토큰을 entity로 인정하는데, helper의 non-topic 집합에는 `코드·형식`은 있지만 `표·목록·줄글`은 없다: `FollowUpTopicCarryoverHelper.java:180-254`, `1154-1179`. `목록`이 entity처럼 인정되면 `hasExplicitTopicShift`가 true가 되고 `resolveEffectiveCarrySubject`는 후보를 버린다: `FollowUpTopicCarryoverHelper.java:694-695`.
- 기존 테스트는 `표 말고 목록으로`/`요약 말고 원문`이 subject correction이 아님만 확인하고 carry 유지 여부와 `테이블/줄글` 오인은 검증하지 않는다: `src/test/java/com/example/lms/service/FollowUpTopicCarryoverHelperTest.java:315-317`.
- 별도 multi-turn format 상태기계(`resolveMultiTurn`)는 있지만 production call site가 검색되지 않았다: `main/java/com/example/lms/gptsearch/decision/KoreanDiscourseRepairAnalyzer.java:201-274`; `python -B scripts/codex_triage_cli.py search --pattern "resolveMultiTurn|ConversationConstraintState|priorTurnFormatInherited|priorTurnNoSearchDropped" --path main/java --max-lines 80 -> exit 0`은 자기 정의만 반환.

## 2. Prior evidence와 subject correction의 순서 gap

- prior evidence는 workflow 앞부분에서 결정된다: `resolvePriorWebEvidence` 및 `hasReusablePriorWebEvidence`가 `ChatWorkflow.java:1705-1707`에서 실행된다.
- explicit correction은 훨씬 뒤인 `ChatWorkflow.java:2191-2203`에서 해석되므로, reuse 판정은 정정된 새 주제를 알지 못한다.
- prior-attribute follow-up eligible 조건은 AUTO + prior cue이고, `NAMED_PRIOR_ATTRIBUTE` subject 제약이 없는 문형에서는 attribute 단어가 이전 passage에 있으면 reuse된다: `ChatWorkflow.java:13292-13303`, `13430-13438`; `main/java/com/example/lms/nlp/QueryIntentSignals.java:1051-1053`, `1094-1113`.
- 파이프라인은 `reusePriorEvidence=true`면 priorEvidence를 admitted로 두고, web 결과가 있으면 뒤에 concat한다: `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:46-60`.
- reuse일 때 reranker는 사실상 skip되고 상위 N개가 그대로 통과한다: `main/java/com/example/lms/service/ChatRerankStep.java:75-88`.
- 정적 반례: `그럼 Redis 말고 PostgreSQL 성능은?`
  - `그럼`은 prior cue를 만들고 `성능`은 attribute cue를 만들며, leading connective 제거 후 correction은 `PostgreSQL`을 새 주제로, `성능은`을 facet로 파싱할 수 있다: `QueryTypeHeuristics.java:25-26`, `178-183`.
  - reuse 판정은 correction 해석보다 먼저라서, 이전 Redis passage에 `성능`만 있으면 reuse 후보가 된다. 이후 PostgreSQL 검색 계획에 Redis 근거가 concat될 수 있다.
  - 반대로 `reuse=false`이면 stale prior가 빠지는 것은 테스트로 고정돼 있다: `src/test/java/com/example/lms/service/FollowUpTopicCarryoverHelperTest.java:321-345`.

## 3. 자가완결 coding/API example의 search overreach

- 캠페인 브리프는 `Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘` 같은 버전 고정 표준 코드 예시가 `default_public_auto_light_search`를 발화한다고 선확인했다: `docs/ops/uaw-connection-quality-20261206/CAMPAIGN.md:23-25`.
- `isSelfContainedPublicTask`는 산술/원화 계산/인사/inline text transform/personal·casual·translation만 포함한다: `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:255-270`; `ConstraintRoutingResolver.java:318-330`.
- public AUTO surface는 위 exclusion에 걸리지 않으면 마지막에 무조건 `true`를 반환한다: `SearchDecisionService.java:622-654`.
- base route가 `DIRECT_ANSWER`면 이 gate가 `LITE_RAG`, `default_public_auto_light_search`, topK<=4로 승격한다: `SearchDecisionService.java:579-590`; 기본 정책의 최종 direct fallback은 `main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java:80-83`.
- 기술 문서 의도는 artifact token + config/spec cue가 동시에 있을 때만이다. cue에는 `설정/옵션/파라미터/구문/config/cli/sdk` 등이 있고 `코드/예제/API`는 없다: `SearchDecisionService.java:195-199`, `839-853`.
- `applyAutomaticSearch`는 `decision.route()==DIRECT_ANSWER`일 때만 direct로 끄고, `LITE_RAG`에서는 `useWebSearch=true`를 유지한다: `main/java/com/example/lms/api/ChatApiController.java:7494-7522`.
- 기존 테스트는 “개념 질문에는 default light search”를 의도된 동작으로 고정하고, skip 목록에 coding/API example은 없다: `src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceTest.java:296-327`.

### 정적 반례
1. `Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘`
   - 고정 버전 + 표준 언어 작업이며 최신/공식/출처/가격/호환성 요구가 없다.
   - `코드`는 technical doc cue가 아니므로 namedSubject 기술문서 경로가 아니고, base direct 후 surface light insurance가 켜진다: `SearchDecisionService.java:839-853`, `579-590`.
2. `Python 3.12 sqlite3 컨텍스트 매니저 최소 예제를 보여줘`
   - 고정 버전 standard-library API 예제지만 동일하게 exclusion이 없다.
   - `applyAutomaticSearch` 단계에서 direct가 아니므로 `useWebSearch=true`가 된다: `ChatApiController.java:7514-7522`.

## 4. 최소 수정 제안
1. Correction facet 보존: `facet==null`이면 이전 user turn의 action/facet을 계승하는 `effectiveSearchTerms`를 `ChatWorkflow`/`providerSearchQuery`가 공유하게 한다. 최소 테스트: 위 S1 반례의 rewritten/provider query에 `Java 17` + 코드/비교 facet이 함께 남는다.
2. Format repair 보호: format/local correction vocabulary(`표`, `테이블`, `목록`, `리스트`, `불릿`, `줄글`, `형식`, `포맷`, `코드`)를 subject-correction 제외 집합과 helper negation entity 판정에서 일치시키거나, format-only repair를 명시적으로 topic shift가 아닌 follow-up으로 분류한다. 최소 테스트: `테이블 말고 줄글로 설명해줘`는 가짜 주제가 되지 않고, `표 말고 목록으로 바꿔 줘`에서는 이전 주제 carry 유지.
3. Subject correction 시 prior reuse 차단: `explicitSubjectCorrection != null`인 turn은 기본적으로 prior-web reuse를 false로 두고, corrected subject가 이전 evidence에 실제로 언급된 경우에만 예외 허용한다.
4. Self-contained coding/stable API gate: 고정 언어/버전 + 표준 라이브러리/언어 API + 구현/예제 요청이면서 recency·official/citation·가격·release·deprecation·보안 취약점·실제 오류 로그·URL이 없는 경우 `isSelfContainedPublicTask` 또는 `shouldAdmitDefaultPublicAutoLightWebSearch` exclusion에 추가한다. 반대로 현재성/공식 문서/호환성/오류 진단 요청은 검색을 유지한다.

## 실행 검증 상태
- NOT_RUN: 본 브리프는 제품 소스 read-only·Gradle/서버/유료 API 금지이므로 정적 추적만 수행했다.
- NOT_RUN: live `/chat` 재현 없음. 위 반례는 코드 경로 기반 counterexample이다.
