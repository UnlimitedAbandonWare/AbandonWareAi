# D05 Korean casual query routing audit

The four requested utterances all returned `DIRECT_ANSWER` with `shouldSearch=false` under public-chat AUTO. Two adjacent phrasings reproduced the reported failure modes. Adding `오늘` to `뭐 먹을까?` sent it to `WEB_SEARCH_RAG`. The phrasing without `오늘` also requested search after the public surface promoted a direct answer to `LITE_RAG`.

## Observed decisions

JDK 17.0.13 compiled 14 files from the live working tree, including both audited classes, the constraint resolver, route policy, and the conversational fallback. The local `build/libs/src111_merge15.jar` supplied supporting classes and libraries. The working tree had pre-existing changes in the routing path. HEAD matched the task base `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`. The probe cleared `TraceStore` between decisions and called `QueryIntentSignals.analyze`, `decideForPublicChatSurface(query, mode, 5)`, and `decideWithConstraints(query, mode, 5)`. The route and signal checks matched the audited baseline for all 11 inputs. The JVM exited 0. HTTP, browser, Gradle/JUnit, and provider execution were not run.

| Input | Mode | Recency cue | Should search | Route | Reason | Web constraint |
| --- | --- | --- | --- | --- | --- | --- |
| 안녕 | AUTO | false | false | DIRECT_ANSWER | self_contained_task | FORBIDDEN |
| 오늘 기분이 별로야 | AUTO | true | false | DIRECT_ANSWER | self_contained_task | FORBIDDEN |
| 요즘 너무 피곤한데 어떻게 하면 좋을까? | AUTO | true | false | DIRECT_ANSWER | self_contained_task | FORBIDDEN |
| 오늘 뭘 먹으면 좋을까? | AUTO | true | false | DIRECT_ANSWER | self_contained_task | FORBIDDEN |
| 오늘 뭐 먹을까? | AUTO | true | true | WEB_SEARCH_RAG | current_or_verified_fact | REQUIRED |
| 뭐 먹을까? | AUTO | false | true | LITE_RAG | default_public_auto_light_search | OPTIONAL |
| 오늘 서울 날씨 알려줘 | AUTO | true | true | WEB_SEARCH_RAG | current_or_verified_fact | REQUIRED |
| 오늘 기분이 별로야. 오늘 서울 날씨 알려줘. | AUTO | true | true | WEB_SEARCH_RAG | current_or_verified_fact | REQUIRED |
| 재귀 함수가 뭐야? | AUTO | false | true | LITE_RAG | default_public_auto_light_search | OPTIONAL |
| 오늘 기분이 별로야 | FORCE_LIGHT | true | true | LITE_RAG | Forced light search | REQUIRED |
| 오늘 서울 날씨 알려줘 | OFF | true | false | DIRECT_ANSWER | Search disabled by user | FORBIDDEN |

The greeting was `CASUAL_SOCIAL` with freshness scope `NONE`. The other three requested inputs were `EMPATHY_SUPPORT` with freshness scope `PERSONAL_EXPERIENTIAL`. All four recorded `chat.search.freshnessState=NOT_APPLICABLE` with the volatile and default-light trace flags unset.

## Routing causes

1. `QueryIntentSignals` exposes `오늘` and `요즘` as lexical recency cues. The three requested inputs containing those words had `hasRecencyCue=true` and `hasTimeSensitiveFactCue=false`. The resolver's personal-experience pattern recognizes `기분`, `피곤`, and `뭘 먹으면 좋을까`. The service's self-contained gate suppresses volatile routing and default-light admission for those matches. The greeting has its own self-contained checks. [Recency pattern](../../../../main/java/com/example/lms/nlp/QueryIntentSignals.java#L131), [personal-experience recognition](../../../../main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java#L102), [self-contained gate](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L259), [admission guard](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L595)
2. `오늘 뭐 먹을까?` falls outside that personal-experience pattern. Its recency cue is sufficient for the base decision to mark `search.freshness.volatile=true`. The policy selects `WEB_SEARCH_RAG` with `current_or_verified_fact`. The default-light trace is unset because the public method returns the base search decision early. The same route is observed in the constraint-only entry point. [Volatility calculation](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L395), [recency fallback](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L736), [route selection](../../../../main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java#L72), [public base return](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L534)
3. `뭐 먹을까?` reaches `DIRECT_ANSWER` with `no_external_evidence_needed` in the constraint-only entry. The public admission helper finds none of its exclusions, so the public entry returns `LITE_RAG`, caps `topK` at 4, and records `chat.search.defaultLightAdmitted=true` and `chat.search.freshnessState=LIGHT_INSURANCE`. The recursion question reaches the same promotion, which the existing public-surface test explicitly expects. [Base direct fallback](../../../../main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java#L83), [public promotion](../../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java#L539), [existing concept contract](../../../../src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceTest.java#L297)

The controller evaluates this policy with the effective routing query and separately considers strict/FACT mode and evidence requirements. The workflow can also use a continued query. The table describes the decision method for the literal inputs. [Controller](../../../../main/java/com/example/lms/api/ChatApiController.java#L7419), [workflow](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L1706)

## Suggested regression cases

Use the existing personal-experience classification to cover the meal-choice variants so the same self-contained gate handles both entry paths. Preserve the external-fact override for mixed requests and the raw lexical recency cue for current-information questions. At the public AUTO entry, require `DIRECT_ANSWER`, `shouldSearch=false` and no default-light trace for both meal variants and the four requested inputs. Keep the weather, mixed mood/weather, concept-insurance, FORCE_LIGHT, and OFF controls from the table. The first two canonical cases already appear in the constraint-routing test. [Canonical cases](../../../../src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java#L58)

## Evidence identity

| Input to the probe | SHA-256 |
| --- | --- |
| SearchDecisionService.java | b57c7544727b8815445d5da90224abf97690b8ded7b38b22774f26954a1ee45c |
| QueryIntentSignals.java | c7bfa2f89f6d9e0e6dc6c539a7349578f98a485f0d387079001aa0164e2b7743 |
| ConstraintRoutingResolver.java | e32a35df3ced67343cace431d3bb3e8bdeed602e2d5564728345681a3f63a3dc |
| Dependency JAR | ce738be9be8ba71eb00662410ce613e6773eb3ab14deab76dba6ce905da4024f |
