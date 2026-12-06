# D07 한국어 음성 입력·자기수정·복합 요청 라우팅 설계

세 예문을 작업 트리의 Java 소스에서 실행했다. GraphRAG 음차와 `길게 → 짧게`는 기존 라우터가 처리했다. 첫 예문은 명시 주제가 있는데도 세션 후속 발화로 분류됐고, 둘째 예문의 `다 넣어 줘`는 필수 내용 완결성으로 추출되지 않았다. 셋째 예문의 비교 대상 두 개, 표, 짧은 길이는 모두 추출됐다.

## 실행 관찰

HEAD는 기준 커밋 `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`과 일치했다. JDK 17.0.13으로 작업 트리의 Java 파일 15개를 컴파일했다. 나머지 클래스와 의존성을 기존 `build/libs/src111_merge15.jar`의 바이트코드와 라이브러리에서 가져왔다. 최초 컴파일에서 패키지의 `SearchDecision` 생성자 시그니처가 맞지 않아 해당 클래스를 작업 트리 소스에서 함께 컴파일했다. 최종 컴파일과 JVM 실행은 모두 코드 0으로 종료했다. 16개 입력에 정규화, 원문 및 ASR 보정문 의도 분석, 공개 제약 해석, 공개 AUTO 검색 결정을 각각 호출했다. 입력은 모두 합성 텍스트다. 브라우저, HTTP, 제공자, 실제 음성 인식 및 Gradle/JUnit 실행은 이 관찰 범위 밖이다. [관찰값·컴파일 입력 SHA-256](../../../../var/constraint-routing-eval/d07-korean-asr-typo-multi-intent/observations.json)

| 입력 | 두 NLP 클래스에서 관찰 | 공개 라우터에서 관찰 |
| --- | --- | --- |
| 그 뭐냐 그래프 그 레그인가 설명해 봐 | 정규화기는 종결점만 붙였다. 직접 의도 분석에서 `hasCoreference=false`, `compound=false`. | ASR 결과는 `그 뭐냐 GraphRAG인가 설명해 봐`. `SESSION_FOLLOWUP`, `contextRequired=true`, GraphRAG 제약 `FORBIDDEN`. 공개 AUTO의 결정은 `LITE_RAG`, `shouldSearch=true`. |
| 길게 아니 짧게 근데 중요한 건 다 넣어 줘 | 정규화기가 수정 전후 어구를 모두 보존했다. `compound=false`, `hasNegationOrException=false`. | `BRIEF`·`PROSE`·`KEY_POINTS_ONLY`, 추론 노력 `LOW`. `다 포함해 줘`로만 바꾼 대조 입력은 `ALL_REQUESTED_ESSENTIALS`, 추론 노력 `MEDIUM`. |
| Java랑 Python 비교하고 표로 짧게 정리해 줘 | `comparisonDetected=true`, 대상은 순서대로 `Java`, `Python`. `comparisonOnly=false`, `compound=false`. `비교해 줘`로 끝나는 대조 입력은 `comparisonOnly=true`. | `TECHNICAL_COMPARISON`·`BRIEF`·`TABLE`·`KEY_POINTS_ONLY`, `multiIntent=false`, 추론 노력 `HIGH`. 공개 AUTO의 결정은 `WEB_SEARCH_RAG`, 웹 제약은 `OPTIONAL`. |

## 현재 코드의 경계

- `KoreanQueryNormalizer`는 보호 구간을 가려 문장부호·공백과 일부 구어 비교 표현을 정리한 뒤 보호 구간을 복원한다. `NormalizedQuery`에 원문을 보존한다. 음차 치환의 실제 소유자는 `ConstraintRoutingResolver.normalizePhoneticAsr`다. 보호 구간에서 선택한 문자열을 다시 전체 입력에서 치환하며 마스킹 조건은 인용·코드와 소문자 URL 접두사 위주다. 실제로 쌍을 이룬 인용·비인용 예문에서는 인용 안쪽을 보존했지만, Windows 경로와 대문자 `HTTPS://` URL 안쪽은 바뀌었다. 끝 경계가 없는 GraphRAG 패턴은 `그래프그레그림`을 `GraphRAG림`으로 바꿨다. [정규화기](../../../../main/java/com/example/lms/nlp/KoreanQueryNormalizer.java#L97) · [ASR 패턴](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L60) · [ASR 마스킹](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L245)
- `QueryIntentSignals`는 보호 구간을 고려해 비교 대상, 명시적 비교 취소, 참조 및 복합 요청 신호를 만든다. `compound`는 비교 서술의 병렬 주어 또는 제한된 구분자로 나뉜 요청에 의존한다. `비교해 줘. 그리고 오늘 서울 날씨 알려줘.`는 복합 요청으로 잡혔다. `비교하고 오늘 서울 날씨도 알려줘`는 같은 두 요청인데 `compound=false`였다. 두 입력 모두 날씨 조회 요건은 유지됐다. 첫 예문의 세션 후속 분류는 이 클래스의 참조 신호와 별도로 라우터가 적용하는 `FollowUpTopicCarryoverHelper`의 결과를 포함한다. 이 헬퍼는 참조·연결어와 함께 자체 주제가 검출되지 않은 짧은 발화도 후속 발화 후보로 본다. [의도 신호](../../../../main/java/com/example/lms/nlp/QueryIntentSignals.java#L281) · [복합 판정](../../../../main/java/com/example/lms/nlp/QueryIntentSignals.java#L758) · [후속 발화](../../../../main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java#L317) · [라우터의 세션 판정](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L453)
- 제약 해석기는 길이에서 수정 구간과 마지막 일치 위치를 본다. 형식은 전체 입력에서 가장 오른쪽에 일치한 토큰을 선택한다. 완결성 정규식은 `다 포함`을 인식하고 `다 넣어`를 빠뜨린다. `“표로 짧게”라는 표현을 설명해 줘`에서 인용된 표·길이가 실제 제약이 됐고, `표로 작성하지 말고 핵심을 정리해 줘`에서도 `TABLE`이 나왔다. 비교 취소 입력은 의도 신호에서 비교가 해제됐으나 라우터의 `contains("비교")` 보완 조건으로 다시 비교가 됐다. [형식·길이·완결성 패턴](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L169) · [길이·형식 선택](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L327) · [비교·완결성 선택](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L435)

## 적용 규칙

1. **보호 구간을 먼저 확정한다.** 기존 정규화기의 구간 탐지를 재사용해 원문상의 위치로 보호 여부를 판단한다. 인용, 코드, URL, 경로, 버전과 단위는 음차 보정과 제약 추출에서 건너뛴다. 부정·제외 표현은 제약 해석에 전달한다. 같은 문자열의 인용 안팎을 각 출현 위치별로 처리한다. 원문은 해당 요청 범위에서 보존하고, 진단에는 적용된 규칙과 건수만 남긴다.
2. **음차와 머뭇거림은 분석용 문자열에서 처리한다.** 승인된 음차는 독립 토큰 또는 허용된 한국어 조사·어미 경계에서만 보정한다. `그래프 그 레그인가`는 `GraphRAG인가`, `그래프그레그림`은 원문 유지가 기대 동작이다. 문두의 `그 뭐냐`는 뒤에 명시 주제와 요청 동사가 함께 있을 때만 머뭇거림으로 분류한다. 첫 예문은 GraphRAG 개념 설명으로 처리하며 이전 세션 문맥을 요구하지 않는다. `그거 짧게 설명해 줘`처럼 지시 대상만 있는 입력은 참조를 유지한다. 새 주제로 해석돼도 외부 검색 의무는 최신성·검증 요청에서 별도로 결정하며, 개념명 단독 언급에는 내부 그래프를 사용하지 않는다. 후보가 여러 개면 원문을 보존하고 검색어·주제 확정에는 신뢰할 수 있는 단서만 사용한다.
3. **같은 제약의 자기수정만 덮어쓴다.** `X 아니 Y`, `X 말고 Y`, `아니 다시 Y`에서 X와 Y가 같은 구간 또는 이어진 구간의 동일 차원(길이·형식·대상)에 속하면 취소된 X를 제거한다. `아니라`나 인용된 `아니`의 부분 일치로는 수정 구간을 만들지 않는다. 능동 요청에 적용된 금지와 비교 취소는 별도로 유지한다. `중요한 건 다 넣어 줘`, `중요한 항목은 모두 포함해`, `핵심 근거를 빠뜨리지 마`를 완결성 요구로 해석한다. 둘째 예문의 결과는 `BRIEF + ALL_REQUESTED_ESSENTIALS`다. 주제가 없는 형태 제약은 현재 작업에 연결할 수 있을 때 적용한다. 추론 노력은 복잡도와 완결성으로 평가한다.
4. **담화 연결 뒤의 요청이 앞 결과를 가리키는지 판단한다.** `-하고`, `그리고`, `또` 뒤에서 요청 서술어와 대상을 검사한다. `표로 짧게 정리해`가 직전 비교 결과를 가리키면 표·길이를 그 비교에 붙인다. 셋째 예문은 순서가 보존된 두 비교 대상과 `TABLE + BRIEF`를 가진 단일 비교다. `오늘 서울 날씨도 알려줘`처럼 별도 대상과 요청 동사가 있으면 독립 요청을 보존한다. `comparisonOnly=false` 한 값으로 복합 여부를 결정하지 않는다. 명시 형식·길이와 각 요청에 적용되는 최신성·도구 요건을 함께 전달한다.

## 회귀 계약

| 재사용할 관찰 케이스 | 변경 후 확인할 값 |
| --- | --- |
| `spoken`, `coreference` | 명시 주제는 GraphRAG 개념 설명, `contextRequired=false`, 내부 그래프 `FORBIDDEN`. 실제 지시어는 참조 및 `contextRequired=true` 유지. |
| `quotedAsr`, `windowsPath`, `uppercaseUrl`, `prefixCollision` | 인용·URL·경로의 원문 유지. 비인용 음차만 치환. 더 긴 어절 유지. 동일 분석 단계를 재적용해도 문자열과 제약 동일. |
| `selfRepair`, `knownCoverage`, `quotedOnlyConstraints`, `formatProhibition`, `explicitNoSearch` | 두 완결성 표현 모두 `BRIEF + ALL_REQUESTED_ESSENTIALS`. 인용 속 형식은 기본값 유지, 명시적으로 금지한 표는 선택 금지, 검색 금지는 `FORBIDDEN` 유지. |
| `comparisonFormat`, `knownComparison`, `independentWeather`, `unpunctuatedIndependent`, `cancelledComparison` | 비교＋표＋요약은 한 요청이며 `[Java, Python]`, `TABLE + BRIEF` 유지. 별도 날씨 요청은 구두점 유무와 관계없이 `multiIntent=true`, 외부 최신 사실 조건 유지. 취소한 비교는 라우터에서도 해제. |

위 표는 설계의 구현 후 확인 조건이다. 기존 JUnit에는 쉼표가 있는 ASR 예문, `빼먹지 마` 완결성 및 형식 자기수정 사례가 있다. [기존 회귀 사례](../../../../src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java#L153)
