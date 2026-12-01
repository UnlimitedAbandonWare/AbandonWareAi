---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/learning/gemini/GeminiGateway.java",
      "sha12": "5f0808ca7c70"
    },
    {
      "path": "main/java/com/example/lms/search/provider/HybridWebSearchProvider.java",
      "sha12": "da8337efa2ab"
    },
    {
      "path": "main/java/com/example/lms/service/NaverSearchService.java",
      "sha12": "3c415f212f61"
    },
    {
      "path": "main/java/com/example/lms/service/web/BraveSearchService.java",
      "sha12": "b94d412ce12d"
    },
    {
      "path": "main/java/com/example/lms/service/rag/WebSearchRetriever.java",
      "sha12": "30687973ea43"
    },
    {
      "path": "src/test/java/com/example/lms/service/rag/WebSearchRetrieverSupplementalEvidenceTest.java",
      "sha12": "60b30511ea8e"
    },
    {
      "path": "main/java/com/example/lms/trace/StageBoundaryBreadcrumbs.java",
      "sha12": "1da9d6807871"
    }
  ],
  "verified_at": "2026-10-12T10:31:23+00:00",
  "owner_session": "devin-ctxmax-20261012",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {},
  "supplemental_evidence_verification": {
    "checked_at": "2026-10-25T00:48:46Z",
    "task": "rag-supplemental-evidence-20261025-r2",
    "focused_tests": 135,
    "failures": 0,
    "skipped": 0,
    "runtime": "NOT_RUN",
    "scope": "full current WebSearchRetriever and QueryUtils compiled with real dependencies; supporting application classes from existing build; synthetic provider fixtures only"
  },
  "rag_llm_integration_attempt_20261025": {
    "task": "rag-llm-integrate-20261025-61f0b8",
    "state": "ROLLED_BACK_EXACT_PREIMAGES",
    "sourceFilesRestored": 7,
    "focusedPassed": 76,
    "focusedRequired": 78,
    "failedJointTests": 2,
    "runtime": "UNCHANGED_NOT_DEPLOYED",
    "scope": "Evidence of attempted integration only; no accepted product change"
  },
  "rag_llm_revision2_integration_20261025": {
    "task": "rag-llm-integrate-r2-20261025-61f0b8",
    "revision": 2,
    "sourceFiles": 7,
    "focusedFreshPass": 81,
    "focusedReuse": 0,
    "focusedFail": 0,
    "springFreshJvms": 3,
    "springTests": 5,
    "springAssertions": 83,
    "fixtureUuidWarmup": false,
    "runtime": "NOT_RUN_UNCHANGED",
    "prior78": "UNCHANGED_76P2F"
  },
  "c1_normalize_source_20261027": {
    "checked_at": "2026-10-27T00:09:02.752589+00:00",
    "task": "c15-c1-integrate-1ffd665d",
    "source_sha256": "30687973ea43ef27b515e43942550847440407528c3109b9fe6df18cd260baa2",
    "red_tests": 54,
    "red_failed": 17,
    "canonical_focused_pass": 54,
    "scope": "exact production normalize method; JDK-only empty fixture classpath; no full-class/Spring/provider build",
    "runtime": "NOT_RUN",
    "prior_evidence_preserved": true
  }
}
---
# 웹 검색과 0건/장애 분류

1. 주력 HybridWebSearchProvider는 NaverSearchService, service.web.BraveSearchService, 선택적 GeminiGateway를 조합한다(`main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:69`). provider 선호와 전체 timeout은 `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:82`, `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:92`에 바인딩된다.
2. 최초 결과가 있으면 즉시 반환한다(`main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:389`). 최초 cycle이 TRUE_ZERO이고 남은 예산/요청이 허용할 때만 bounded Gemini 확장으로 진행한다(`main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:395`). timeout/auth/rate-limit을 진짜 0건으로 바꾸지 않는다.
3. TRUE_ZERO 후 whitespace rewrite → Gemini query 확장 → 제약·주어 보존 검사 → 한 번의 Brave-first cycle이다(`main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:402`, `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:453`). gateway 없음·확장 실패·빈 확장·제약 변경은 빈 목록과 각 reason으로 끝난다.
4. Brave 결과는 TRUE_ZERO/AUTH_OR_CONFIG/TIMEOUT_OR_BUDGET/RATE_LIMIT/BREAKER_OR_COOLDOWN/PARSE_ERROR/CLIENT_CANCELLED/PROVIDER_ERROR를 구분한다(`main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:473`). 사용 가능한 설정/키가 없으면 outbound 전 비활성화하며 429는 cooldown이다(`main/java/com/example/lms/service/web/BraveSearchService.java:318`, `main/java/com/example/lms/service/web/BraveSearchService.java:1367`).
5. Naver는 provider-disabled/provider-empty/after-filter-starvation을 구분하고 HTTP/timeout 실패도 별도 분류한다(`main/java/com/example/lms/service/NaverSearchService.java:3783`, `main/java/com/example/lms/service/NaverSearchService.java:3863`). Hybrid merge의 filter starvation은 `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:2615`에 기록된다.
6. Gemini native grounding은 google_search opt-in이며 목적·모델 지원·credential admission을 거친다(`main/java/com/example/lms/learning/gemini/GeminiGateway.java:153`, `main/java/com/example/lms/learning/gemini/GeminiGateway.java:202`, `main/java/com/example/lms/learning/gemini/GeminiGateway.java:256`).

질문 답: 웹 검색 0건은 가짜 근거 생성으로 보완하지 않는다. 정확히 TRUE_ZERO로 분류된 경우만 bounded 확장을 시도한다. 장애·비활성·starvation은 별도 reason이다.

테스트: HybridWebSearchProviderBoundedFallbackTest, HybridWebSearchProviderFailureClassContractTest, NaverSearchServiceFailureClassContractTest, BraveSearchServiceResponseShapeTest, GeminiSearchRescueCapabilityTest. 현재 provider key/가용성/live 검색 성공은 NOT_OBSERVED.


2026-10-24 native search output budget (focus-gemini-grounding-live-20261024): native Google Search on a reasoning-supported selected Gemini model now reserves at least4096 total output tokens when the caller supplied a smaller cap (`main/java/com/example/lms/learning/gemini/GeminiGateway.java:1341`). Google counts thinking/tool work against this cap; the display character contract remains in PromptBuilder. Larger limits, ordinary non-search calls, selected model and thinkingConfig are preserved. Allowlisted native diagnostics record HTTP/finish/token counts and searchObserved without text/queries/URLs (`main/java/com/example/lms/learning/gemini/GeminiGateway.java:1263`). Same focused contract suite RED41PASS/1FAIL -> GREEN42PASS, offline compile exit0. Pre-fix live evidence was HTTP200/MAX_TOKENS with thought tokens148-152, public tokens0/8/7 and no observed search. Post-fix Gemini grounding is NOT_RUN: internal nested retries caused5 actual calls against the requested maximum4, so further Gemini calls stopped. This addendum refreshes only the Gateway evidence, not unrelated provider claims. [Report](../../data/agent-handoff/focus-gemini-grounding-live-20261024/REPORT.md).


2026-10-25 supplemental source identity (R2): SearchBundle.Doc URL is retained when mapping supplemental results to snippets, so citation metadata, distinct source identity and the existing page augmentation path survive (`main/java/com/example/lms/service/rag/WebSearchRetriever.java:461`). The existing URL/source metadata boundary remains at `main/java/com/example/lms/service/rag/WebSearchRetriever.java:1229`. Synthetic RED was 1 PASS / 3 FAIL; identical GREEN was 4 PASS; focused deadline, trace and relation regressions plus the new fixtures were 135 PASS / 0 FAIL / 0 SKIP. Full current WebSearchRetriever and QueryUtils were compiled with actual cached dependencies and existing supporting application class artifacts; no dependency stubs, external API calls, server restart or live18180 verification. The pre-existing wiki source hash drift is retained, including Naver/Brave entries; this addendum refreshes only its two declared sources. [Report](../../data/agent-handoff/codex-autonomy/rag-supplemental-evidence-20261025-r2/REPORT.md).


2026-10-25 search citation alias boundary: uncached WebSearchRetriever dispatch admits the requested logical query before registering its preprocessed representation (`main/java/com/example/lms/service/rag/WebSearchRetriever.java:383`). Same-leg normalization no longer consumes a second logical query, and an independent input cannot use a colliding normalized alias. When a new site search is denied, existing matching cached evidence remains available; supplemental fanout is suppressed (`main/java/com/example/lms/service/rag/WebSearchRetriever.java:446`). Official/source filters, model selection, and the existing query/HTTP limits are unchanged. Initial five-test oracle: RED 1 PASS/4 FAIL -> GREEN 5 PASS. Independent review found cached-seed loss and added a sixth boundary test; final six-test oracle is GREEN, including no supplemental dispatch even when allowWhenPrefetched=true. This is full-source offline compilation against real dependencies with synthetic provider fixtures. Session832 historical evidence remains Brave8 -> safe fallback4 -> prompt1/minimum2; the exact mapping of its denied query hashes is not observable, so this fix is not proof of the entire live failure. Live18180/model/browser/device validation is NOT_RUN. [Evidence](../../data/agent-handoff/codex-autonomy/search-citation-alias-20261025-92e14b2d/REPORT.md).


2026-10-25 RAG/LLM integration attempt: the seven independently reviewed candidates were applied under exact source leases/preimages, and five changed Java files compiled once with real existing dependencies and verified class origins. The fixed focused gate produced 76 PASS /2 FAIL. Both failed cases are unchanged fresh-store OTel joint fixtures: retrieval did not enter within their3-second bound while first UUID entropy initialization was waiting; cleanup then interrupted the seed generator. An identical retry and the original N3 standalone classpath control both retained the failures. No assertion, fixture, provider or security setting was changed. Because required78 did not all pass, the guarded checkpoint restored all seven exact original source hashes. Candidate bytes, compilation, passing76 and failing2 receipts remain in the task evidence. The original META_TAG failure and actual final SSE identity gap remain open. Existing85PASS deployment, runtime classes/assets and server were unchanged. This is PARTIAL/ROLLED_BACK, not integrated or deployed. Only the listed current source hash is refreshed here; earlier receipts and unrelated stale entries keep their original scope. [Attempt evidence](../../data/agent-handoff/codex-autonomy/rag-llm-integrate-20261025-61f0b8/REPORT.md).


2026-10-25 revision2 courtesy/diagnostic integration: only recognized honorific tokens share an admitted query alias; lexical and quoted forms stay intact (`main/java/com/example/lms/service/rag/WebSearchRetriever.java:547`, `main/java/com/example/lms/service/rag/WebSearchRetriever.java:562`). The fixed courtesy group passed26/26 against newly integrated source. Diagnostics retain timeout_or_budget ahead of generic zero_result (`main/java/com/example/lms/trace/StageBoundaryBreadcrumbs.java:160`);18/18 diagnostic cases pass without changing provider results, evidence counts or selection policy. All seven-file integration acceptance groups pass81/81 in new focused executions. Existing META_TAG square-bracket normalization remains a separate known failure; no actual search/model call or live verification occurred. Prior failed78 history and official85 runtime are preserved. Only this delta's source hashes are refreshed; unrelated provider hash drift stays explicit. [Revision2 integration evidence](../../data/agent-handoff/codex-autonomy/rag-llm-integrate-r2-20261025-61f0b8/REPORT.md).


2026-10-27 C1 semantic query normalization: the current helper preserves bracketed terms and clock constraints while retaining null-to-empty, actual LF replacement, Java trim and internal-whitespace behavior (`main/java/com/example/lms/service/rag/WebSearchRetriever.java:94`). Only the two unproven broad stripping patterns and their replacement calls were removed. Exact current-source method extraction with unchanged54 assertions reproduced RED17fail, then canonical GREEN54pass/0fail/0skip after native checkpoint apply. Independent source review also passed an expanded98 suite before integration; those98 overlap the original54 and are not added together. Full-class compilation, Spring/provider transmission and live18180 remain NOT_RUN. Earlier A/R/B source/runtime/failure records keep their original dates and scope. [C1 integration evidence](../../data/agent-handoff/codex-autonomy/c15-repairs-20261026/C15/install-C1-01/REPORT.md).


## C15 scoped source integration — 2026-10-27

C1 semantic query normalization remains installed at the recorded hash, with canonical extracted-method54 checks passing. C4 R2 separately adds request-safe recent provider receipts with fair bounded selection and conservative empty/error classification; combined provider37 passes on the current DTO/builder. Those checks do not prove live provider/authentication or full Java/SSE behavior. Earlier failure logs and A/R/B evidence remain historical.

- Current scoped source: [main/java/com/example/lms/service/rag/WebSearchRetriever.java:94](../../main/java/com/example/lms/service/rag/WebSearchRetriever.java); SHA256 `30687973ea43ef27b515e43942550847440407528c3109b9fe6df18cd260baa2`. Frontmatter: already current.

Only this addendum and explicitly matched owned preimage hashes are refreshed. Earlier page-wide verification dates, unrelated stale metadata and original failure records are retained. [Integration/recovery evidence](../../data/agent-handoff/codex-autonomy/c15-repairs-20261026/C15/final/REPORT.md).
