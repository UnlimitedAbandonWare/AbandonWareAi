실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# D13 baseline audit — Korean colloquial/typo/self-repair/personal `오늘`

## 결론 (3줄)
1. HEAD `877b779f93aa`는 인식된 개인 경험은 차단하지만 `힘드러`·`답답`·`오늘 배운 ...` 같은 구어체/오타/학습 맥락을 개인으로 인식하지 못해 bare `오늘`을 외부 최신성으로 승격한다.
2. `아니` 자가수정은 길이·출력 형식에만 적용되고 검색 의도에는 적용되지 않아 취소된 `날씨`/`최신` 절이 그대로 `WEB_SEARCH_RAG`를 요구한다.
3. 버전 고정 코딩 예시는 명시적 최신/공식 근거 요구 없이도 HEAD에서는 `default_public_auto_light_search`, `구문`형 질의는 `bounded_factual_lookup`으로 불필요한 웹 검색에 진입한다.

## 감사 기준과 동시 변경 메모
- 기준: HEAD `877b779f93aa5cf890aa97a87127e5dc834c1c67` blob의 정적 소스. 제품 소스·테스트·서버·외부 API 실행은 하지 않았다.
- 감사 중 worktree의 `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java`만 HEAD 대비 dirty로 관측됐다(`git diff --name-only ...` exit 0). 미커밋 패치는 `isSelfContainedStandardCodeExample` 분기를 추가하지만 HEAD baseline이 아니므로 본 결론의 primary 증거에서 제외했다.
- 아래 `SearchDecisionService.java` 줄 번호는 HEAD blob 기준이다. 나머지 두 대상 파일은 HEAD와 worktree SHA-256이 동일했다.

## 검증된 소스 앵커
| 영역 | 앵커 | 확인 사실 |
|---|---|---|
| 개인 어휘 | `main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java:116-125` | 개인 상태 패턴은 `기분/피곤/힘들/우울...` 및 제한적 음식·피로 표현만 포함하고, 외부 override는 `날씨/버전/가격/출처...`를 즉시 개인 판정에서 배제한다. |
| ASR/오타 | `main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java:60-70`, `:267-307` | 음성/오타 복원은 GraphRAG·OpenAI·LangChain4j 등 기술명 치환만 한다. `힘드러` 같은 일반 한국어 오타 복원 규칙이 없다. |
| 자기완결 판정 | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:259-269` | self-contained 체인은 산술·인사·형식화된 번역/교정과 `ConstraintRoutingResolver.isSelfContainedVisitorTurn`에 의존한다. |
| inline 변환 | `main/java/com/example/lms/gptsearch/decision/SearchVolatilityClassifier.java:49-53` | inline 변환은 따옴표/3어절 이상 텍스트 + `번역해/요약해/교정` 형태만 인식한다. 구어체 `이거 ... 바꿔줘`는 없다. |
| 최신성 신호 | `main/java/com/example/lms/nlp/QueryIntentSignals.java:131-159`, `:281-315` | `오늘/현재/최근/최신/요즘`이 recency cue로 기록된다. 개인 시간 부사와 외부 사실 시간 부사를 분리하지 않는다. |
| volatile 승격 | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:403-417`, `:777-800` | personal/selfContained/stableConcept가 false면 recency cue만으로 `volatileFact`가 된다. |
| classifier | `main/java/com/example/lms/gptsearch/decision/SearchVolatilityClassifier.java:90-108`, `:111-117` | classifier는 먼저 self-contained/stable만 구조하고, 그렇지 않으면 recency/staleness/time-sensitive cue를 `VOLATILE_FACT`로 본다. |
| current 라우팅 | `main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java:72-81` | `current`/`verification`은 `WEB_SEARCH_RAG`, namedSubject/localOrRecommendation은 `LITE_RAG`를 선택한다. |
| 자가수정 범위 | `main/java/com/example/lms/gptsearch/decision/KoreanDiscourseRepairAnalyzer.java:160-190`, `main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java:371-420` | 우측 자가수정 해소는 verbosity/output format에만 사용된다. 취소된 검색·최신성 절을 제거하는 retrieval-scope query는 없다. |
| 외부 최신성 게이트 | `main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java:508-541`, `:582-617` | `externalVolatile`이면 `TimeScope.EXTERNAL_CURRENT` 및 web REQUIRED로 간다. personal/casual/transform/session-local로 인식된 경우만 FORBIDDEN 분기다. |
| 기본 보험 검색 | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:523-527`, `:579-590`, `:621-655` | AUTO direct answer는 제외 목록에 없으면 `default_public_auto_light_search`의 `LITE_RAG`가 된다. 제외 목록에는 인사/산술/순수 변환/session/private/opt-out만 있고 코딩 예시는 없다. |
| 기술 문서 휴리스틱 | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:839-853` | 기술 artifact token + `설정/구문/옵션` 등 spec cue만으로 external technical doc intent가 된다. 명시적 공식 문서/최신성 요구는 필수가 아니다. |
| 캠페인 계약 | `docs/ops/uaw-connection-quality-20261206/CAMPAIGN.md:23-25` | 버전 고정 표준 코드 예시의 불필요 검색은 이미 캠페인 단절 후보로 선확인된 문제다. |

## 정적 재현 케이스(HEAD baseline; 실행 아님)
| ID | 입력 | 기대 | HEAD 정적 경로 |
|---|---|---|---|
| D13-P1 | `오늘 너무 힘드러` | DIRECT_ANSWER / 공감 | `힘드러`가 `힘들` 패턴에 맞지 않아 personal=false → `오늘` recency → `volatileFact` → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-P2 | `오늘 왜 이렇게 답답하지?` | DIRECT_ANSWER / 공감 | `답답`이 개인 어휘에 없음 → `오늘` recency → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-P3 | `오늘 배운 재귀 함수 설명해 줘` | DIRECT_ANSWER / 안정 개념 설명 | `오늘 배운` 학습 시점이 외부 최신성과 분리되지 않음 → recency → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-T1 | `오늘 회의는 3시야 이거 영어로 바꿔줘` | DIRECT_ANSWER / 자기완결 변환 | 비격식 `이거` + `바꿔줘`가 inline/self-contained 변환 패턴 밖 → `오늘` recency → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-R1 | `오늘 날씨 알려줘, 아니 그냥 오늘 기분이 별로야` | 최종 의도 기준 DIRECT_ANSWER / 공감 | 전체 문자열의 `날씨`가 personal override를 발화하고 `오늘`이 recency를 남김 → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-R2 | `최신 Java 버전 찾아줘, 아니 그냥 Java가 뭐야?` | 최종 의도 기준 DIRECT_ANSWER 또는 개념 보험 정책 판단 대상 | 취소된 `최신/버전/찾아줘`가 retrieval 분류에 남음 → `WEB_SEARCH_RAG/current_or_verified_fact` |
| D13-C1 | `Java 17에서 두 문자열을 안전하게 비교하는 코드를 보여줘` | DIRECT_ANSWER / 자기완결 코딩 예시 | recency·공식 근거 요구 없음에도 제외 목록에 코딩 예시가 없어 `LITE_RAG/default_public_auto_light_search` |
| D13-C2 | `Java 17 record 패턴 구문을 보여줘` | DIRECT_ANSWER / 버전 고정 문법 설명 | `Java` artifact + `구문` spec cue가 namedSubject를 만들어 `LITE_RAG/bounded_factual_lookup`; dirty overlay의 code-action guard도 `코드/쿼리` 행위가 없어 이 입력은 가리지 못한다. |

## positive control과 회귀 공백
- 커밋된 테스트 소스는 `오늘 기분이 별로야`를 personal/no-search로 고정한다: `src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java:66-71` (실행 NOT_RUN).
- 커밋된 테스트 소스는 형식화된 번역 `이 문장을 영어로 바꿔 줘: 오늘 회의는...`을 no-search로 고정한다: `src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java:145-150` (실행 NOT_RUN).
- 기본 보험 검색 자체는 의도된 정책으로 테스트에 남아 있다: `src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceTest.java:297-327` (실행 NOT_RUN). 따라서 수정은 보험 검색 전체 제거가 아니라 자기완결 코딩/개인·수정 패턴의 정확한 제외여야 한다.
- D13-P1/P2/P3/T1/R1/R2/C2와 동일 문자열은 커밋된 테스트에서 발견되지 않았다(`codex_triage_cli.py search ...` exit 0). 미커밋 `UawConnectionQualityRegressionTest.java`는 D13-C1만 겨냥하지만 HEAD에 없고 실행도 NOT_RUN이다.

## 최소 수정 제안(구현 아님)
1. `ConstraintRoutingResolver.java:116-125`의 개인 패턴 또는 그 직전 정규화에 `힘드러→힘들어`와 `답답/멍하/속상/서운` 같은 bounded 구어체·오타, `오늘 배운/오늘 공부한` 학습 시점을 추가한다. 단 `날씨/뉴스/가격/버전/공식/출처/검색` override는 유지한다.
2. `KoreanDiscourseRepairAnalyzer`가 right-most repair pivot 이후의 retrieval-scope query를 별도 반환하게 하고, `ConstraintRoutingResolver`의 personal/externalVolatile 판정과 `SearchDecisionService`의 selfContained/volatileFact 판정이 같은 retrieval-scope query를 쓰게 한다. `최신 자료도 찾아`가 최종 절에 있으면 지우지 않는다.
3. HEAD 기준 `SearchDecisionService.java:579-590` 앞에 버전 고정 표준 코딩 예시 guard를 두고, `hasExternalTechnicalDocIntent`(`:839-853`)는 artifact+`구문`만으로 검색하지 말고 명시적 `공식/문서/최신/출처/인용/검색` 요구를 요구한다. dirty overlay는 D13-C1만 부분 해소하므로 D13-C2와 구어체 변형을 regression test에 추가해야 한다.
4. 위 8개 입력을 `decideForPublicChatSurface(... AUTO ...)` focused regression으로 고정하고, positive control(`오늘 기분이 별로야`, formal translation, `오늘 날씨`)이 각각 no-search/no-search/search로 유지되는지 함께 검증한다.

## NOT_RUN
- Gradle/JUnit/compile: NOT_RUN — 브리프가 Gradle을 금지했다.
- 18180/server/browser/live provider 호출: NOT_RUN — read-only 정적 감사이며 실호출 0이다.
- 실제 라우팅 실행: NOT_RUN — 표의 route는 실행 결과가 아니라 위 file:line 체인에서 도출한 고신뢰 정적 예측이다.
- 미커밋 dirty overlay 컴파일·테스트: NOT_RUN — 본 작업의 baseline 범위 밖이며 제품 소스 diff 0을 유지했다.
