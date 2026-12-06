# D06 — General knowledge, learning & technical concept routing

Run: `devin-sub/20261206-121126-devin-06-general-knowledge-learn-4229d5`  
Machine artifacts: `var/constraint-routing-eval/d06-knowledge-tech-explanation/observations.json`, `summary.json`, `RoutingProbe.java`

## 1. Evidence collected

I compiled the current routing classes with JDK 17 (`javac -encoding UTF-8 -proc:none ...`, exit 0), then ran the local probe (`java ... RoutingProbe .../observations.json`, exit 0). The probe executed 12 inputs through `decideForPublicChat`, `decideWithConstraints`, `decideForPublicChatSurface`, `QueryIntentSignals.analyze`, and `SearchVolatilityClassifier.classify`, clearing `TraceStore` between decisions. No HTTP, provider, browser, Gradle/JUnit, secret, or git-write operation was run. The D01 lifecycle artifact was reviewed; only its evidence-hygiene/redaction style was applicable, because its session-cadence measurements do not explain routing policy.

## 2. Observed decisions

| Query | base / constraint-only route | public AUTO route | constraint signal |
|---|---|---|---|
| `블랙홀은 왜 생기는 거야?` | `DIRECT_ANSWER/no_external_evidence_needed` both | `LITE_RAG/default_public_auto_light_search`, `topK=4` | `GENERAL_CONCEPT`, `HISTORICAL_STABLE`, web OPTIONAL |
| `양자컴퓨터 쉽게 설명` | `DIRECT_ANSWER/no_external_evidence_needed` both | `LITE_RAG/default_public_auto_light_search`, `topK=4` | same |
| `양자컴퓨터를 쉽게 설명해 줘.` | `DIRECT_ANSWER/no_external_evidence_needed` both | `LITE_RAG/default_public_auto_light_search`, `topK=4` | same |
| `주식이랑 채권이 뭐가 달라?` | `DIRECT_ANSWER/no_external_evidence_needed` both | `LITE_RAG/default_public_auto_light_search`, `topK=4` | `GENERAL_CONCEPT`, comparison not detected |
| `주식이랑 채권 차이` | `WEB_SEARCH_RAG/external_comparison` both | same, DEEP | `TECHNICAL_COMPARISON`, HIGH, web OPTIONAL, verification=true |
| `Java가 뭐야?` | base `LITE_RAG/bounded_factual_lookup`; constraint-only `DIRECT_ANSWER` | `LITE_RAG/default_public_auto_light_search`, `topK=4` | `TECHNICAL_EXPLANATION`, MEDIUM, web OPTIONAL |
| `GraphRAG가 뭐야?` | base `LITE_RAG/bounded_factual_lookup`; constraint-only `DIRECT_ANSWER` | `LITE_RAG/default_public_auto_light_search`, `topK=4` | graphRag FORBIDDEN; reason `CONCEPTUAL_GRAPHRAG_BLOCKS_UNNECESSARY_INTERNAL_GRAPH` |
| `Java랑 Python 차이가 뭐야?` | `WEB_SEARCH_RAG/external_comparison` both | same, DEEP | HIGH, verification=true, volatility STABLE |
| `GraphRAG와 일반 RAG 차이가 뭐야?` | `WEB_SEARCH_RAG/external_comparison` both | same, DEEP | HIGH, graphRag FORBIDDEN, volatility STABLE |
| `요즘 GraphRAG 성능이 어때?` | `WEB_SEARCH_RAG/current_or_verified_fact` both | same, LIGHT | web REQUIRED, `EXTERNAL_CURRENT`, evidenceRequired=true |
| `GraphRAG와 일반 RAG를 자세히 비교해 줘. 최근 연구도 찾아서 알려줘.` | `WEB_SEARCH_RAG/time_sensitive_comparison` both | same, DEEP | web REQUIRED, HIGH, multi-intent |
| `최신 Java 버전하고 Java 21 성능 차이를 비교해 줘` | `WEB_SEARCH_RAG/time_sensitive_comparison` both | same, DEEP | web REQUIRED, HIGH |

Exact machine rows are in `var/constraint-routing-eval/d06-knowledge-tech-explanation/observations.json:3-25`; aggregate counts are in `var/constraint-routing-eval/d06-knowledge-tech-explanation/summary.json`.

## 3. Routing mechanism

1. The route policy is genuinely least-cost at its own abstraction boundary: `STABLE_KNOWLEDGE` returns `DIRECT_ANSWER` before every retrieval branch (`main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java:52-58`), session context can remain direct (`:60-62`), current/verified facts use `WEB_SEARCH_RAG` (`:72-75`), external comparisons use deep `WEB_SEARCH_RAG` (`:79`), named or factual subjects use `LITE_RAG` (`:80-82`), and the fallback is direct (`:83`).
2. `SearchDecisionService` computes personal/self-contained/stable/volatile state before selecting a route (`main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:407-419`) and maps only `VOLATILE_FACT` or a general-concept definition into the policy freshness enum (`:484-489`). Volatile evidence intent is driven by volatile attributes, staleness rechecks, time-sensitive facts, or recency (`:769-774`).
3. The public `/chat` AUTO surface deliberately overrides that least-cost base result. Its contract comment says it adds one-query light insurance for non-trivial concepts (`SearchDecisionService.java:521-525`); when the base decision is direct and no exclusion applies, it returns `LITE_RAG`, caps `topK` at 4, and records `default_public_auto_light_search` (`:571-582`). The exclusion list covers greetings, self-contained tasks, explicit no-search instructions, session memory/context, privacy, and explicit general-concept-only phrasing (`:625-645`) — not ordinary timeless concepts.
4. `QueryIntentSignals` recognizes timeless definitions primarily through “what is/define/meaning/principle/개념/정의/뜻/원리/뭐야” patterns (`main/java/com/example/lms/nlp/QueryIntentSignals.java:203-207`) and then suppresses that cue when recency, time-sensitive, multi-hop, or prior-entity signals exist (`:1043-1047`). Thus `Java가 뭐야?` and `GraphRAG가 뭐야?` were `timelessDefinition=true`, but black-hole why-causation and quantum-computer simple-explanation phrasing were false even though they are conceptually timeless.
5. Comparisons are external when factual, public-domain, concrete-named, or recommendation-shaped (`QueryIntentSignals.java:1059-1084`). Foundational CS/math operands are exempted only when all operands belong to the foundational token set (`:1072-1074`, `:1003-1018`). Concrete Hangul operands count as named operands (`:918-949`), so `주식/채권` becomes an external comparison; Java/Python and GraphRAG/RAG are likewise not in the foundational exemption.
6. The constraint resolver correctly separates conceptual GraphRAG from internal graph execution: a general mention of GraphRAG forbids internal graph search (`main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java:597-603`). Volatile/current requests become `EXTERNAL_CURRENT` and mandatory web search (`:514-523`, `:564-573`). Existing tests assert both the conceptual GraphRAG block and the current/research web requirements (`src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java:73-104`).
7. Complexity and model quality are preserved independently of retrieval: comparisons become HIGH/HIGH-effort/STRONG in the resolver (`ConstraintRoutingResolver.java:615-643`), `QueryComplexityGate` sends comparison hints to COMPLEX (`main/java/com/example/lms/service/rag/QueryComplexityGate.java:74-80`, `82-101`), the model-based classifier mirrors that behavior (`main/java/com/example/lms/service/rag/ModelBasedQueryComplexityClassifier.java:84-111`), and `PolicyBasedModelRouter` raises its complexity floor from the recorded constraint (`main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java:518-527`).

## 4. Findings

- **F1 — Public AUTO currently does not prevent ordinary timeless-concept search.** Four of five exact timeless examples were direct before the surface override, yet all five exact examples searched publicly. The light-insurance contract is intentional and even has a regression test expecting `재귀 함수가 뭐야?` to become `LITE_RAG` (`src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceTest.java:297-315`), so this is a product-policy conflict rather than an accidental one-line bug.
- **F2 — Timeless tech comparisons are over-routed.** `주식이랑 채권 차이`, `Java랑 Python 차이가 뭐야?`, and `GraphRAG와 일반 RAG 차이가 뭐야?` all became DEEP `WEB_SEARCH_RAG` without a recency, price, version, release, official-source, or verification cue. This is costlier than needed and treats stable conceptual comparison as external fact comparison.
- **F3 — Phrasing changes cause inconsistent stock/bond handling.** `주식이랑 채권 차이` detects an external comparison and deep-searches, while `주식이랑 채권이 뭐가 달라?` detects no comparison, goes direct internally, then light-searches through surface insurance. Both miss the eval dataset's desired direct conceptual-comparison behavior, but for different reasons.
- **F4 — Volatile technology comparisons are routed correctly.** Recency/research/current-version cases consistently produced `WEB_SEARCH_RAG`, `EXTERNAL_CURRENT`, web REQUIRED, evidenceRequired=true, and `time_sensitive_comparison` or `current_or_verified_fact`. This path should be preserved.
- **F5 — Conceptual GraphRAG is protected from internal GraphRAG but not from web/lite retrieval.** The internal graph prohibition works; public light insurance still runs.
- **F6 — The workflow's concept direct mode is too narrow to rescue the exact examples.** It requires a definitional query matching a final `차이|개념|정의|원리 ... 설명해` pattern (`main/java/com/example/lms/service/ChatWorkflow.java:1754-1770`). The probe's `conceptDirectStaticEstimate` was false for every exact example. If the mode does match, retrieval can be suppressed through the direct/no-evidence path (`ChatWorkflow.java:1792-1806`, `2412-2425`), and dynamic direct answers require an actual `DIRECT_ANSWER` route (`ChatWorkflow.java:11584-11588`).
- **F7 — Accuracy preservation is already separated from search suppression.** HIGH analytical complexity survives brief wording and feeds stronger model routing. A narrower search gate therefore need not mean a weaker explanation model.

## 5. Recommended routing direction

1. Keep `WEB_SEARCH_RAG REQUIRED` for recency, release/version/status/price/policy, explicit search, citations, verification, and staleness rechecks.
2. Split `STABLE_CONCEPT_COMPARISON` from external comparison. For timeless conceptual comparisons with no volatile/evidence cue, prefer `DIRECT_ANSWER` plus HIGH reasoning, or at most conditional/local explanatory support rather than automatic deep web search.
3. Reconsider or narrow `default_public_auto_light_search` for deterministic stable concepts. If insurance remains for unfamiliar named entities, exempt established concept/explanation shapes and keep the existing explicit no-search/session/privacy exclusions.
4. Expand timeless-concept recognition beyond definition nouns: causal/mechanism explanations such as `왜 생기는`, `어떻게 작동하는`, and simple-explanation requests should be stable unless they carry current/evidence/high-risk cues.
5. Normalize comparison extraction so `차이`, `뭐가 달라`, and `설명해` variants share one stable/volatile decision path.
6. Add regression rows for the five exact examples, both stock/bond phrasings, stable Java/Python and GraphRAG/RAG comparisons, and the three volatile controls. Preserve the existing public-insurance test only if the product decision is to keep insurance; otherwise update it as the contract change.

## 6. Verification and identity

- Probe compile: exit 0. Probe execution: exit 0, 12 cases.
- Acceptance target is this file: `docs/ops/constraint-routing-20261206/workers/d06-knowledge-tech-explanation.md`.
- Source/input SHA-256 values are recorded in `var/constraint-routing-eval/d06-knowledge-tech-explanation/summary.json`.
