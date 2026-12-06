# Group B-4 — protected surface / compatibility boundary audit

## 결론 (3 lines)
1. `/chat` 중심 surface registry, G2/Dabark native credential 격리, OAuth admission, provider fail-soft, Java 17/Spring Boot 3.3.4/LangChain4j 1.0.1 pin은 대부분 **KEEP**로 확인됐다.
2. 최대 회귀 위험은 MRBD registry endpoint drift(`api/display` 가정 vs 실제 `api/assist/display`), surface formatter 이중 소유, Dabark header case 불일치다.
3. active runtime에서 DuckDuckGo 참조 0, 실행형 Groq 등록 0이지만 stale Groq 주석과 미사용 direct-dispatch facade는 정리 후보다.

## 범위와 방법
- 분석 전용이다. 제품/스크립트 수정, Gradle, 서버 재시작, 유료 API 호출, `.env`/secret 접근, git write를 하지 않았다.
- active boundary만 사용했다: `main/java`, `main/resources`, `src/test/java` (`build.gradle.kts:910`-`930`, `AGENTS.md:95`).
- offline probe: `python -B scripts/legacy_refinement/rag_synergy_probe.py --json` -> exit 0. 결과는 `var/adaptive-arch-20261206/workers/d08-protect-surface-and-compat-audit/rag_synergy_probe.json:324`-`372`다.
- 기계 판독용 상세는 `var/adaptive-arch-20261206/workers/d08-protect-surface-and-compat-audit/summary.json`에 있다.

## 1. DeviceSurfaceRegistry / surface 보호 경계

| 메커니즘 | 분류 | 검증된 사실과 판정 |
|---|---|---|
| Registry composition/resolution | **KEEP** | 5개 adapter를 bundled default로 만들고(`DeviceSurfaceRegistry.java:20`-`25`), priority/ID deterministic sort와 fallback을 둔다(`31`-`48`). explicit header/parameter → adapter match → web-chat fallback 순서다(`68`-`82`). 순서·alias·path·native/dabark·unknown fallback 테스트가 있다(`DeviceSurfaceRegistryAndAdapterTest.java:31`-`168`). |
| Public surface profile/catalog | **KEEP** | profile은 credentialless immutable descriptor라고 명시되고(`DeviceSurfaceProfile.java:9`-`12`), public map은 unmodifiable redacted projection이다(`39`-`58`). 공개 catalog는 schema/count/surface만 담는다(`DeviceSurfaceGatewayService.java:45`-`57`). token/secret/key 미포함 테스트가 있다(`DeviceSurfaceRegistryAndAdapterTest.java:286`-`298`). |
| Adapter inbound defaults | **KEEP** | auth/owner/web settings snapshot을 건드리지 않고 mutable copy의 `useRag`와 `responseLength`만 채운다(`DeviceSurfaceAdapter.java:21`-`38`). caller-supplied 값 보존 테스트가 있다(`DeviceSurfaceRegistryAndAdapterTest.java:203`-`221`). |
| 출력 formatter 소유 | **CONSOLIDATE** | `DeviceSurfaceSupport`는 no-url compact surface를 `G2CitationFormatter`로 보내고(`DeviceSurfaceSupport.java:44`-`61`), `G2AgentAnswerPipeline`도 별도 surface formatting을 한다(`G2AgentAnswerPipeline.java:234`-`243`, `257`-`268`). 테스트는 280/8, 250/10, 400/12와 URL 제거를 고정하지만(`DeviceSurfaceRegistryAndAdapterTest.java:225`-`260`) 업그레이드 시 단일 surface-neutral formatter가 필요하다. |
| MRBD adapter | **REFINE** | profile은 600x600 HUD, 280자/8줄, zero-url로 올바르다(`MetaRaybanDisplaySurfaceAdapter.java:13`-`28`). 그러나 endpoint는 `/api/display/conversate`, matching은 `/api/display`/`/api/meta`다(`41`-`48`). 실제 conversate traffic은 `/api/assist/display/bootstrap`, `/input`, `/poll`이고(`DisplayConversateController.java:601`-`643`) browser도 `/api/assist/display/`를 호출한다(`display-conversate.js:74`-`76`, `receiver.js:61`-`63`). registry가 live MRBD traffic을 놓치지 않도록 canonical endpoint map이 필요하다. |
| Native G2 isolation | **KEEP** | credential이 없으면 legacy만 fallback하고 dabark라도 403이며, pipeline unavailable은 503이다(`NativeSyncChatRepresentation.java:208`-`226`). 생성 요청은 message와 polish=false만 재구성해 web settings snapshot을 배제하고 24초 budget을 쓴다(`227`-`257`). controller는 verified credential이 없을 때만 web settings를 capture한다(`ChatApiController.java:2703`-`2706`). focused test가 fallthrough 금지와 snapshot exclusion을 고정한다(`NativeSurfaceIsolationFocusedTest.java:25`-`88`). |
| G2 owner-token ingress | **KEEP** | POST `/api/chat/sync` 한정 scope, 단일 Authorization, transport/provenance/owner 검증, exact-once admission, synthetic owner cookie 은폐가 구현돼 있다(`G2OwnerTokenIngress.java:60`-`111`, `121`-`196`). 토큰 bytes와 fingerprint는 zeroize된다(`198`-`225`, `275`-`331`). controller 응답은 allowlist라 token/owner/binding 객체를 직렬화하지 않는다(`G2LocalOwnerTokenController.java:158`-`164`, `337`-`344`). |
| Dabark surface | **REFINE** | credential bypass가 없고 G2와 phone memory namespace가 분리된다(`NativeSurfaceIsolationFocusedTest.java:57`-`66`, `91`-`108`). profile은 rich text/URL 허용 1600자/32줄이다(`SmartphoneDabarkSurfaceAdapter.java:13`-`28`). 그러나 adapter는 header를 case-insensitive로 보고(`41`-`47`) native 판정은 case-sensitive `equals`다(`NativeSyncChatRepresentation.java:200`-`216`). client는 lowercase를 보내지만(`assets/dabark/app.js:111`-`113`) 계약 normalization이 필요하다. |
| `dispatchViaCoreChat` facade | **RETIRE_CANDIDATE** | core ChatService를 직접 재사용하는 의도는 있지만(`DeviceSurfaceGatewayService.java:82`-`104`) active `main/java`에서 정의 외 호출자가 없다. 현재 호출 증거는 focused test뿐이다(`DeviceSurfaceRegistryFocusedTest.java:91`-`103`). 연결 owner를 만들거나 퇴역해야 drift를 숨기지 않는다. |

## 2. Java/Spring/LangChain compatibility 보호

| 메커니즘 | 분류 | 검증된 사실과 판정 |
|---|---|---|
| Java 17 / Spring Boot 3.3.4 / LangChain4j 1.0.1 | **KEEP** | Java 17 source compatibility(`build.gradle.kts:117`-`119`), Spring Boot 3.3.4 BOM(`161`-`172`), LangChain4j 1.0.1 pin(`205`-`210`)이 있다. purity task는 `dev.langchain4j`가 1.0.1 또는 embeddings의 `1.0.1-*`인지 검사하고(`275`-`288`), resolutionStrategy도 같은 버전으로 강제한다(`901`-`907`). lock 검증은 Boot/LangChain drift를 문제로 기록한다(`gradle/spring-reliability.gradle.kts:68`-`74`). |
| Active sourceSet | **KEEP** | main/product/test 경로가 Gradle sourceSets에 명시돼 있다(`build.gradle.kts:910`-`930`). `app/src/main/java_clean`와 `project/src/main/java`는 inactive reference라는 repo 규칙과 일치한다(`AGENTS.md:95`). |

## 3. OAuth / provider fail-soft 계약

| 메커니즘 | 분류 | 검증된 사실과 판정 |
|---|---|---|
| OAuth recovery card surfaces | **KEEP** | G2/Meta controller는 service Snapshot만 재사용하고 OAuth token/verifier/authorize URL을 다루지 않는다고 명시한다(`G2AuthQrController.java:28`-`35`, `MetaAuthCardController.java:28`-`35`). QR은 configured public base/surface만 사용하고(`G2AuthQrController.java:84`-`97`, `140`-`150`), caller 인증·owner·CSRF·same-origin·loopback 판정이 있다(`99`-`137`). recovery operation은 owner-bound lifecycle만 갖고 credential을 읽거나 process를 직접 다루지 않는다(`ChatGptOAuthRecoveryOperations.java:8`-`21`, `53`-`83`). |
| OAuth model admission / refresh | **KEEP** | route는 owner/catalog/scope/benefit 확인 후에만 생성된다(`ChatGptOAuthRegistration.java:289`-`326`, `335`-`399`). credential parse 실패는 empty object로 fail-soft하고 path/parser/token diagnostic을 남기지 않는다(`401`-`453`). OAuth-only run의 non-OAuth transport는 명시 거부된다(`ChatRunExecutionContext.java:33`-`39`, `93`-`97`). |
| Credential resolver + canonical disabledReason | **KEEP** | provider alias를 중앙 해석하고 missing/conflict를 값 없이 반환한다(`ProviderCredentialResolver.java:41`-`63`, `98`-`123`, `188`-`214`). 공용 trace bucket은 blank/dummy, missing-key, provider-disabled, rate-limit을 canonicalize한다(`WebProviderTraceReasons.java:7`-`50`). |
| Search provider fail-soft | **KEEP** | Brave는 key missing 시 disable 후 outbound 전 return한다(`BraveSearchService.java:393`-`399`, `1195`-`1204`). Tavily/SerpApi도 missing key에서 empty/disabled trace다(`TavilyWebSearchRetriever.java:72`-`89`; `SerpApiProvider.java:84`-`140`). Naver는 credential이 없으면 AUTH_OR_CONFIG로 빈 결과다(`NaverSearchService.java:1815`-`1822`, `2596`-`2631`). Exa는 credential disabled면 `AUTH_OR_CONFIG` skip이고 401/403/402/429를 terminal/cooldown 분류한다(`ExaWebSearchService.java:130`-`139`, `251`-`263`). |
| Tavily duplicate implementations | **CONSOLIDATE** | active runtime에 `com.example.lms.service.rag.TavilyWebSearchRetriever`와 `com.abandonware.ai.agent.integrations.TavilyWebSearchRetriever`가 공존한다(`TavilyWebSearchRetriever.java:40`-`61`; integrations `TavilyWebSearchRetriever.java:21`-`30`). 둘 다 fail-soft지만 timeout/admission/trace가 다르므로 canonical adapter 하나로 통합해야 한다. |

## 4. Retired Groq / DuckDuckGo 보호

| 메커니즘 | 분류 | 검증된 사실과 판정 |
|---|---|---|
| Groq retirement guard | **KEEP** | `OpenAiCompatBaseUrl.isRetiredGroq`는 provider, route alias, host를 차단하고 sanitize가 `provider_retired`를 던진다(`OpenAiCompatBaseUrl.java:17`-`35`, `40`-`70`). model factory/catalog/router/health/fallback/WebClient filter가 같은 guard를 쓴다(`DynamicChatModelFactory.java:380`-`385`, `561`-`566`; `ChatModelCatalogService.java:212`-`216`; `WebClientConfig.java:261`-`267`; `ChatFallbackPolicy.java:76`-`80`). offline probe는 실행형 Groq violation 0을 PASS로 기록했다(`rag_synergy_probe.json:332`-`343`). |
| DuckDuckGo exclusion | **KEEP** | probe scan은 DuckDuckGo adapter/selector/fallback/metasearch 참조 0이다(`rag_synergy_probe.json:324`-`348`). repo 규칙도 reviewed structured API만 쓰고 DuckDuckGo를 퇴역으로 고정한다(`AGENTS.md:110`-`112`, `docs/kb/api/providers/search-handoff.md:11`-`13`). |
| stale Groq comments | **RETIRE_CANDIDATE** | probe는 stale comment 참조를 `OpenAiClient.java:36`, `LangChainConfig.java:95`, `WebClientConfig.java:51`로 남겼다(`rag_synergy_probe.json:351`-`368`). 실행 영향은 없지만 잘못된 복원 단서가 될 수 있다. |

## 5. 설계 비교

| 축 | 현재 설계 | 목표 설계 |
|---|---|---|
| Surface registry | deterministic registry는 강하지만 MRBD endpoint map이 실제 `/api/assist/display`와 어긋난다. | surface별 canonical endpoint owner를 registry profile과 controller mapping 양쪽에서 검증한다. |
| 출력 보호 | zero-url/line/char budget은 테스트됐지만 G2 formatter와 adapter formatter가 나뉘어 있다. | surface-neutral formatter 하나가 budget, URL policy, rich-text exception을 소유하고 pipeline은 호출만 한다. |
| Dabark | credential bypass는 없고 memory namespace는 분리됐다. header normalization만 surface/native가 다르다. | `X-OpenClaw-Agent-Id` normalization을 단일 helper로 통일하고 case matrix 테스트를 둔다. |
| OAuth | credential material은 service boundary 밖에 있고 owner/catalog/scope/benefit 검증이 강하다. | surface card는 현재처럼 Snapshot만 재사용하고, recovery operation 상태를 공통 schema로 유지한다. |
| Provider | missing/dummy key, conflict, rate-limit은 fail-soft/canonical reason이 있다. Tavily만 이중 구현이다. | provider admission/terminal taxonomy는 유지하되 transport implementation은 canonical adapter로 통합한다. |
| retired provider | Groq 차단 guard와 DuckDuckGo 부재는 강하다. stale comment와 미사용 facade만 남는다. | guard는 유지하고 stale comment/미사용 abstraction은 제거하거나 명시적 owner를 둔다. |

## 6. NOT_RUN
- Gradle compile/test: NOT_RUN — 브리프의 `NO Gradle` 제한.
- 서버 재시작 및 live `/chat`, `/api/chat/sync`, 실제 안경/폰 측정: NOT_RUN — 분석/증거 모드.
- 유료 API 또는 provider live 호출: NOT_RUN — 브리프 범위 밖.
- git write/secret read: NOT_RUN — 금지.
- MRBD/lens visual gate: NOT_RUN — UI 파일이나 lens budget을 변경하지 않았다.
- 실제 runtime regression 재현: NOT_RUN — 정적 소스와 offline probe만 사용.

## 7. 6-way 분류 요약
- **KEEP**: registry resolution, public profile/catalog, adapter inbound defaults, native G2 isolation, G2 owner-token ingress, Java/Spring/LangChain pins, active sourceSets, OAuth recovery/admission, provider credential/taxonomy/fail-soft, Groq guard, DuckDuckGo exclusion.
- **REFINE**: MRBD endpoint mapping, Dabark header normalization.
- **CONSOLIDATE**: surface output formatter ownership, duplicate Tavily implementations.
- **DECOUPLE**: 없음.
- **REPLACE**: 없음.
- **RETIRE_CANDIDATE**: `dispatchViaCoreChat` facade, stale Groq comments.
