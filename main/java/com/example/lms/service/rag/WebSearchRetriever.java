package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.domain.enums.RerankSourceCredibility;
import com.example.lms.domain.enums.SourceCredibility;
import com.example.lms.service.rag.auth.DomainProfileLoader;
import com.example.lms.service.verification.SourceAnalyzerService;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.search.provider.ReleaseFeaturePassage;
import com.example.lms.search.provider.SameUrlEvidenceReconciler;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HtmlTextUtil;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.rag.query.Query;
import lombok.RequiredArgsConstructor;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import com.example.lms.service.rag.filter.GenericDocClassifier;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.rag.filter.EducationDocClassifier;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;

import java.util.regex.Pattern; /* 🔴 NEW */

@org.springframework.stereotype.Component
public class WebSearchRetriever implements ContentRetriever {

    private static final Logger log = LoggerFactory.getLogger(WebSearchRetriever.class);
    private final WebSearchProvider webSearchProvider;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private SourceAnalyzerService comparisonSourceAnalyzer;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private DomainProfileLoader comparisonSourceProfiles;
    /**
     * Aggregate web search across multiple providers. This component fans
     * out to the configured {@link com.acme.aicore.domain.ports.WebSearchProvider}
     * implementations (Bing/Naver/Brave) in priority order and merges the
     * results. When present it allows the web retrieval stage to fall
     * back to additional providers when the primary Naver results are
     * insufficient. It is optional and may be null when no providers
     * are configured.
     */
    private final com.acme.aicore.adapters.search.CachedWebSearch multiSearch;
    // 스프링 프로퍼티로 주입(생성자 주입의 int 빈 문제 회피)
    @org.springframework.beans.factory.annotation.Value("${rag.search.top-k:5}")
    private int topK;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private QueryContextPreprocessor preprocessor;

    @org.springframework.beans.factory.annotation.Value("${privacy.boundary.block-web-search:false}")
    private boolean blockWebSearch;

    @org.springframework.beans.factory.annotation.Value("${privacy.boundary.block-web-search-on-sensitive:false}")
    private boolean blockWebSearchOnSensitive;

    private final com.example.lms.service.rag.extract.PageContentScraper pageScraper;
    // 최소 3개 이상의 스니펫을 유지해 LLM 컨텍스트를 풍부하게 한다.
    private static final int MIN_SNIPPETS = 3;
    // 도메인 신뢰도 점수로 정렬 가중
    private final com.example.lms.service.rag.auth.AuthorityScorer authorityScorer;
    // 범용 판정기는 주입받아 도메인별로 동작하도록 한다.
    private final GenericDocClassifier genericClassifier;
    // 질의 도메인 추정기
    private final com.example.lms.service.rag.detector.GameDomainDetector domainDetector;
    // 교육 토픽 분류기: 교육 도메인일 때 스니펫 필터링에 사용된다.
    private final com.example.lms.service.rag.filter.EducationDocClassifier educationClassifier;
    /* 🔵 봇/캡차 페이지 힌트 */
    /* 등에서 반환되는 캡차/봇 차단 힌트 제거용 */
    private static final Pattern CAPTCHA_HINT = Pattern.compile(
            "(?i)(captcha|are you (a )?robot|unusual\\s*traffic|verify you are human|\\.com/captcha|bots\\s*use\\s*)");

    // Extract site: filters from a query (e.g., "site:wikipedia.org").
    // We reuse these for "cheap retry" where we want to filter already-prefetched
    // SERP
    // results instead of doing additional external calls.
    private static final Pattern SITE_FILTER = Pattern.compile("(?i)\\bsite:([^\\s\\)]+)");

    private static final String SERP_CACHE_TRACE_KEY = "webSearch.serpCache";
    private static final int SERP_CACHE_MAX = 32;

    public WebSearchRetriever(
            WebSearchProvider webSearchProvider,
            com.acme.aicore.adapters.search.CachedWebSearch multiSearch,
            com.example.lms.service.rag.extract.PageContentScraper pageScraper,
            com.example.lms.service.rag.auth.AuthorityScorer authorityScorer,
            GenericDocClassifier genericClassifier,
            com.example.lms.service.rag.detector.GameDomainDetector domainDetector,
            com.example.lms.service.rag.filter.EducationDocClassifier educationClassifier) {
        this.webSearchProvider = webSearchProvider;
        this.multiSearch = multiSearch;
        this.pageScraper = pageScraper;
        this.authorityScorer = authorityScorer;
        this.genericClassifier = genericClassifier;
        this.domainDetector = domainDetector;
        this.educationClassifier = educationClassifier;
    }

    public boolean comparisonSourcesUncertain(List<Content> passages) {
        if (comparisonSourceAnalyzer == null || comparisonSourceProfiles == null
                || !(webSearchProvider instanceof HybridWebSearchProvider)) return false;
        var context = new java.util.StringJoiner("\n\n");
        for (Content passage : passages) {
            String url = RagEvidenceAttributionService.publicContentSourceUrl(passage);
            context.add((url == null ? "" : url + "\n") + passage.textSegment().text());
        }
        return comparisonSourceAnalyzer.analyze("", context.toString()) == SourceCredibility.FAN_MADE_SPECULATION;
    }

    public boolean isCleanOfficialComparisonSource(Content passage) {
        String url = RagEvidenceAttributionService.publicContentSourceUrl(passage);
        if (url == null || comparisonSourceAnalyzer == null || comparisonSourceProfiles == null) return false;
        return comparisonSourceProfiles.isAllowedByProfile(url, "official")
                && comparisonSourceAnalyzer.analyze("", url) == SourceCredibility.OFFICIAL
                && comparisonSourceAnalyzer.analyze("", url + "\n" + passage.textSegment().text())
                    == SourceCredibility.OFFICIAL;
    }

    /** One provider cycle for an already-authorized comparison expansion. */
    public List<Content> retrieveComparisonAuthority(Query query) {
        if (!(webSearchProvider instanceof HybridWebSearchProvider provider)
                || privacySearchBlocked() || hasTerminalProviderReceipt()) return List.of();
        int limit = Math.max(1, Math.min(8, metaInt(toMetaMap(query), "webTopK", topK)));
        var sources = provider.searchComparisonAuthority(query.text(), limit);
        return sources.snippets().stream().filter(snippet -> !CAPTCHA_HINT.matcher(snippet).find())
                .map(snippet -> toWebContent(snippet, extractUrl(snippet), sources.provider(),
                        HtmlTextUtil.extractSearchSourceTitle(snippet)))
                .toList();
    }

    private static String normalize(String raw) { /* 🔴 NEW */
        if (raw == null)
            return "";

        // Bracketed terms and clock times may be query constraints, not metadata.
        return raw.replace("\n", " ").trim();
    }

    /**
     * Extract a version token from the query string. A version is defined
     * as two numeric components separated by a dot or middot character. If
     * no such token is present, {@code null} is returned.
     *
     * @param q the query text
     * @return the extracted version (e.g. "5.8") or null
     */
    private static String extractVersion(String q) {
        if (q == null)
            return null;
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("(\\d+)[\\.·](\\d+)").matcher(q);
        return m.find() ? (m.group(1) + "." + m.group(2)) : null;
    }

    /**
     * Build a regex that matches the exact version token in text. Dots in
     * the version are replaced with a character class that matches dot or
     * middot to handle variations in punctuation. Anchors ensure that
     * longer numbers containing the version as a substring are not falsely
     * matched.
     *
     * @param v the version string (e.g. "5.8")
     * @return a compiled regex pattern matching the exact token
     */
    private static java.util.regex.Pattern versionRegex(String v) {
        String core = v.replace(".", "[\\.·\\s]");
        return java.util.regex.Pattern.compile("(?<!\\d)" + core + "(?!\\d)");
    }

    /* ✅ 선호 도메인: 제거가 아닌 '우선 정렬'만 수행 */
    private static final List<String> PREFERRED = List.of(
            // 공식/권위
            "genshin.hoyoverse.com", "hoyoverse.com", "hoyolab.com",
            "wikipedia.org", "eulji.ac.kr", "ac.kr", "go.kr",
            // 한국 커뮤니티·블로그(삭제 X, 단지 후순위)
            "namu.wiki", "blog.naver.com");

    private static boolean containsPreferred(String s) {
        return PREFERRED.stream().anyMatch(s::contains);
    }

    @Override
    public List<Content> retrieve(Query query) {
        return TraceStore.withSearchContext("retrievalExecutionId", () -> retrieveSafely(query));
    }

    /**
     * Zero-result safety net. Any unexpected failure inside the observed
     * pipeline must surface as an honest empty result with a failure
     * classification, never as an unclassified exception and never as
     * fabricated contents. Upstream stages (guard/ops ledger) rely on
     * {@code webSearch.failureClass}/{@code webSearch.resultState} to decide
     * whether the model has real web evidence.
     */
    private List<Content> retrieveSafely(Query query) {
        try {
            List<Content> out = retrieveObserved(query);
            return out == null ? java.util.Collections.emptyList() : out;
        } catch (Throwable failure) {
            if (failure instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            try {
                TraceStore.put("webSearch.unexpectedError",
                        SafeRedactor.traceLabelOrFallback(failure.getClass().getSimpleName(), "unknown"));
                TraceStore.put("webSearch.failureClass", "internal_error");
                TraceStore.put("webSearch.resultState", "error");
                TraceStore.put("webSearch.zeroResults", true);
                TraceStore.put("rag.zeroResults", true);
                TraceStore.put("rag.resultState", "error");
                if (TraceStore.get("webSearch.providerFailureClass") == null) {
                    TraceStore.put("webSearch.providerFailureClass", "provider_error");
                }
            } catch (Throwable ignore) {
                // fail-soft telemetry only
            }
            log.warn("[WebSearchRetriever] unexpected failure; returning empty result. errorType={}",
                    SafeRedactor.traceLabelOrFallback(failure.getClass().getSimpleName(), "unknown"));
            return java.util.Collections.emptyList();
        }
    }

    private List<Content> retrieveObserved(Query query) {
        String normalized = normalize(query != null ? query.text() : "");
        final String requestedIdentityQuery = normalized;

        java.util.Map<String, Object> meta = new java.util.HashMap<>(toMetaMap(query));
        meta.putIfAbsent("purpose", "WEB_SEARCH");
        Object purpose = meta.get("purpose");
        String purposeText = purpose == null ? null : String.valueOf(purpose);
        log.debug("[WebSearch][meta] purposeHash12={} purposeLength={} keyCount={}",
                SafeRedactor.hash12(purposeText), purposeText == null ? 0 : purposeText.length(), meta.size());

        if (privacySearchBlocked()) {
            TraceStore.put("privacy.web.blocked", true);
            traceWebSearchCounts(normalized, 0, 0, 0, "privacy_blocked");
            return java.util.Collections.emptyList();
        }

        if (preprocessor != null) {
            try {
                String enriched = preprocessor.enrich(normalized, meta);
                if (enriched == null || enriched.isBlank()
                        || com.example.lms.search.SearchQueryConstraints.preserves(requestedIdentityQuery, enriched)) {
                    normalized = enriched;
                }
            } catch (Exception e) {
                log.debug("[AWX][rag][web] preprocessor failed failureReason={} errorType={} queryHash12={} queryLength={}", "web-preprocessor-error", SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"), SafeRedactor.hash12(normalized), normalized == null ? 0 : normalized.length());
            }
        }

        // If the caller appended "site:" filters (e.g., detour/cheap-retry or
        // user-specified),
        // try to reuse the base SERP snippets we already have (prefetch/trace cache)
        // instead of triggering a new
        // external search call. This helps prevent "web=0" starvation loops when a base
        // SERP was already fetched.
        final java.util.List<String> requestedSites = extractSiteFilters(requestedIdentityQuery);
        final boolean hasSiteFilters = requestedSites != null && !requestedSites.isEmpty();
        final String baseQueryKey = canonicalBaseQuery(requestedIdentityQuery);
        // 쿼리 도메인 추정: null 가능성을 고려하여 GENERAL 기본값 사용
        String domain = domainDetector != null ? domainDetector.detect(normalized) : "GENERAL";
        boolean isGeneral = "GENERAL".equalsIgnoreCase(domain);

        int reqTopK = metaInt(meta, "webTopK", this.topK);
        long webBudgetMs = metaLong(meta, "webBudgetMs", -1L);
        long webStartedMs = System.currentTimeMillis();
        TraceStore.put("webSearch.providerAttempts", 0);
        boolean allowWeb = metaBool(meta, "allowWeb", true);
        if (!allowWeb) {
            com.example.lms.search.RequestTrace.emit("web.search", "skip", "reason=allowWeb_false");
            traceWebSearchCounts(normalized, reqTopK, 0, 0, "allowWeb_false");
            return java.util.Collections.emptyList();
        }

        // Request-scoped deadline: when the caller's TimeBudget is present it
        // caps webBudgetMs; once exhausted, no new provider call is started.
        final com.abandonware.ai.addons.budget.TimeBudget requestBudget =
                com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        if (requestBudget != null) {
            long requestRemaining = requestBudget.remainingMillis();
            if (requestRemaining <= 0L) {
                com.example.lms.search.DeadlineProbe.skip("web.search", "request_budget_exhausted");
                traceWebSearchCounts(normalized, reqTopK, 0, 0, "request_budget_exhausted");
                return java.util.Collections.emptyList();
            }
            webBudgetMs = webBudgetMs > 0 ? Math.min(webBudgetMs, requestRemaining) : requestRemaining;
        }
        com.example.lms.search.DeadlineProbe.enter("web.search");

        int k = Math.max(reqTopK, MIN_SNIPPETS);
        int maxAttempts = (webBudgetMs > 0 ? (webBudgetMs <= 1500 ? 1 : (webBudgetMs <= 3000 ? 2 : 3)) : 3);
        com.example.lms.search.RequestTrace.emit("web.search", "enter",
                "k=" + k + ";webBudgetMs=" + webBudgetMs + ";maxAttempts=" + maxAttempts);

        // Extract a version token from the query. When present, enforce that
        // each snippet contains the exact version. This helps prevent
        // contamination from neighbouring versions (e.g. 5.7 or 5.9) when the
        // user asks about a specific patch.
        String ver = extractVersion(normalized);
        java.util.regex.Pattern must = (ver != null) ? versionRegex(ver) : null;
        // 1) 1차 수집: (prefetch가 있으면 재사용) → 없으면 topK*2 → 중복/정렬 후 topK
        //
        // Additionally: when the caller added site: filters, try to reuse the same base
        // SERP snippets
        // (prefetch or request-scoped cache) by filtering them by the requested sites.
        boolean usedPrefetched = false;
        boolean reusedBaseSerp = false;
        String reusedBaseSerpSource = null;
        List<String> first = null;

        Object pq = meta.get("prefetch.web.query");
        Object pqh = meta.get("prefetch.web.queryHash");
        Object ps = meta.get("prefetch.web.snippets");
        java.util.List<String> prefetchSnips = java.util.Collections.emptyList();
        String prefetchKeyNorm = null;
        boolean prefetchIdentityMatch = false;
        String prefetchMismatchReason = "identity_missing";
        TraceStore.put("webSearch.prefetch.present", false);
        TraceStore.put("webSearch.prefetch.identityPresent", false);
        TraceStore.put("webSearch.prefetch.identityMatch", false);

        if (ps instanceof java.util.List<?> raw) {
            java.util.List<String> out = new java.util.ArrayList<>();
            for (Object o : raw) {
                if (o == null)
                    continue;
                String s = String.valueOf(o).trim();
                if (!s.isBlank())
                    out.add(s);
            }
            prefetchSnips = out;

            if (!out.isEmpty()) {
                prefetchKeyNorm = pq == null ? null : normalize(String.valueOf(pq));
                String suppliedHash = pqh == null ? null : String.valueOf(pqh);
                String expectedHash = pq == null ? null : SafeRedactor.hashValue(String.valueOf(pq));
                String prefetchBaseIdentity = canonicalQueryIdentity(prefetchKeyNorm);
                String currentBaseIdentity = canonicalQueryIdentity(requestedIdentityQuery);
                java.util.List<String> prefetchSites = canonicalScopeValues(extractSiteFilters(prefetchKeyNorm));
                java.util.List<String> currentSites = canonicalScopeValues(requestedSites);
                java.util.List<String> prefetchProviders = canonicalScopeValues(meta.get("prefetch.web.providerScope"));
                java.util.List<String> currentProviders = canonicalScopeValues(meta.get("webProviders"));

                boolean identityPresent = !prefetchBaseIdentity.isBlank()
                        && suppliedHash != null
                        && suppliedHash.equals(expectedHash);
                boolean sameBaseIdentity = prefetchBaseIdentity.equals(currentBaseIdentity);
                boolean plannedBranchMatch = !sameBaseIdentity && isPreparedWorkflowBranch(meta, requestedIdentityQuery);
                boolean siteScopeMatches = prefetchSites.equals(currentSites)
                        || (!currentSites.isEmpty() && prefetchSites.isEmpty() && sameBaseIdentity);
                boolean providerScopeMatches = prefetchProviders.equals(currentProviders);
                boolean searchModeMatches = optionalScopeMatches(
                        meta.get("prefetch.web.searchMode"), meta.get("searchMode"));
                boolean filterScopeMatches = optionalScopeMatches(
                        meta.get("prefetch.web.filterScope"), meta.get("webFilterScope"));

                if (!identityPresent) {
                    prefetchMismatchReason = suppliedHash == null || prefetchBaseIdentity.isBlank()
                            ? "identity_missing"
                            : "identity_invalid";
                } else if (!siteScopeMatches) {
                    prefetchMismatchReason = "site_scope_mismatch";
                } else if (!providerScopeMatches) {
                    prefetchMismatchReason = "provider_scope_mismatch";
                } else if (!searchModeMatches) {
                    prefetchMismatchReason = "search_mode_mismatch";
                } else if (!filterScopeMatches) {
                    prefetchMismatchReason = "filter_scope_mismatch";
                } else if (!sameBaseIdentity && !plannedBranchMatch) {
                    prefetchMismatchReason = "query_mismatch";
                } else {
                    prefetchIdentityMatch = true;
                    prefetchMismatchReason = "none";
                    if (plannedBranchMatch) TraceStore.put("webSearch.prefetch.plannedBranchMatch", true);
                }

                TraceStore.put("webSearch.prefetch.present", true);
                TraceStore.put("webSearch.prefetch.identityPresent", identityPresent);
                TraceStore.put("webSearch.prefetch.identityMatch", prefetchIdentityMatch);
                TraceStore.put("webSearch.prefetch.mismatchReason", prefetchMismatchReason);
                String identityFingerprint = SafeRedactor.hash12(String.join("|",
                        prefetchBaseIdentity,
                        String.join(",", prefetchSites),
                        String.join(",", prefetchProviders)));
                if (identityFingerprint != null) {
                    TraceStore.put("webSearch.prefetch.queryFingerprint12", identityFingerprint);
                }

                if (prefetchIdentityMatch && !hasSiteFilters) {
                    usedPrefetched = true;
                    first = out;
                    reusedBaseSerpSource = "prefetch.canonical";
                }
            }
        }

        // Base-key prefetch/cache reuse for "site:" filters:
        // - Filter the already-fetched base SERP (prefetch or request-scoped cache)
        // - If the filtered set is large enough, skip a new external call
        // - Otherwise, keep it as a seed and fall back to a real site-filtered search
        java.util.List<String> siteReuseSeed = null;
        final int minSiteFilteredDocsToSkipSearch = computeSiteFilterMinDocsToSkipSearch(meta, k);
        com.example.lms.search.TraceStore.put("webSearch.siteFilterMinDocsToSkipSearch",
                minSiteFilteredDocsToSkipSearch);

        // Base-key prefetch reuse for site: filters
        if (first == null && prefetchIdentityMatch && hasSiteFilters
                && prefetchKeyNorm != null && !prefetchKeyNorm.isBlank()
                && !prefetchSnips.isEmpty()) {
            String prefetchBaseKey = canonicalBaseQuery(prefetchKeyNorm);
            if (!prefetchBaseKey.isBlank() && prefetchBaseKey.equalsIgnoreCase(baseQueryKey)) {
                java.util.List<String> filtered = filterSnippetsBySites(prefetchSnips, requestedSites, k * 2);
                if (!filtered.isEmpty()) {
                    reusedBaseSerp = true;
                    if (filtered.size() >= minSiteFilteredDocsToSkipSearch) {
                        usedPrefetched = true;
                        reusedBaseSerpSource = "prefetch.base+siteFilter:skip";
                        com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseMode", "skip");
                        first = filtered;
                    } else {
                        reusedBaseSerpSource = "prefetch.base+siteFilter:seed";
                        com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseMode", "seed");
                        siteReuseSeed = filtered;
                    }
                }
            }
        }

        // Request-scoped SERP cache reuse for site: filters
        if (first == null && hasSiteFilters && !baseQueryKey.isBlank()) {
            java.util.List<String> cachedBase = serpCacheGet(baseQueryKey);
            if (cachedBase != null && !cachedBase.isEmpty()) {
                java.util.List<String> filtered = filterSnippetsBySites(cachedBase, requestedSites, k * 2);
                if (!filtered.isEmpty()) {
                    reusedBaseSerp = true;
                    if (filtered.size() >= minSiteFilteredDocsToSkipSearch) {
                        usedPrefetched = true;
                        reusedBaseSerpSource = "trace.base+siteFilter:skip";
                        com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseMode", "skip");
                        first = filtered;
                    } else {
                        reusedBaseSerpSource = "trace.base+siteFilter:seed";
                        com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseMode", "seed");
                        if (siteReuseSeed == null || siteReuseSeed.isEmpty()) {
                            siteReuseSeed = filtered;
                        } else {
                            java.util.LinkedHashSet<String> merged = new java.util.LinkedHashSet<>(siteReuseSeed);
                            merged.addAll(filtered);
                            siteReuseSeed = merged.stream().limit(k * 2L).toList();
                        }
                    }
                }
            }
        }

        // Admit the original leg before mapping its preprocessed representation.
        // A denied new search may still use already-fetched, site-matching evidence.
        boolean providerStopped = !usedPrefetched && hasTerminalProviderReceipt();
        boolean queryAliasAllowed = usedPrefetched
                || (!providerStopped && SelfAskSearchBudget.tryQueryAlias(requestedIdentityQuery, normalized));
        if (!queryAliasAllowed) {
            if (!providerStopped) {
                TraceStore.put("webSearch.queryAliasDenied", true);
                TraceStore.put("webSearch.providerFailureClass", "timeout_or_budget");
            }
            if (siteReuseSeed == null || siteReuseSeed.isEmpty()) {
                traceWebSearchCounts(normalized, k, 0, 0, null);
                return java.util.Collections.emptyList();
            }
            first = siteReuseSeed;
            usedPrefetched = true;
            TraceStore.put("webSearch.siteFilterReuseSeedCount", siteReuseSeed.size());
        }
        if (!usedPrefetched) {
            if (!prefetchSnips.isEmpty()) {
                TraceStore.put("webSearch.prefetch.decision", "fresh_search");
            }
            java.util.List<String> searched = searchWithAggressiveRetry(
                    normalized,
                    k * 2,
                    must,
                    maxAttempts,
                    webBudgetMs);

            if (siteReuseSeed != null && !siteReuseSeed.isEmpty()) {
                com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseSeedCount", siteReuseSeed.size());
                if (searched == null || searched.isEmpty()) {
                    first = siteReuseSeed;
                } else {
                    java.util.LinkedHashSet<String> merged = new java.util.LinkedHashSet<>();
                    merged.addAll(siteReuseSeed);
                    merged.addAll(searched);
                    first = new java.util.ArrayList<>(merged);
                    com.example.lms.search.TraceStore.put("webSearch.siteFilterReuseMerged", true);
                }
            } else {
                first = searched;
            }
        }
        if (usedPrefetched && !prefetchSnips.isEmpty()) {
            TraceStore.put("webSearch.prefetch.decision", "reuse");
        }

        // Persist the base SERP snippets for later site-filter reuse within the same
        // request.
        // Never cache "site:"-filtered queries to avoid polluting the base cache.
        if (!hasSiteFilters && first != null && !first.isEmpty() && !baseQueryKey.isBlank()) {
            serpCachePut(baseQueryKey, first);
        }

        com.example.lms.search.TraceStore.put("webSearch.reusedBaseSerp", reusedBaseSerp);
        com.example.lms.search.TraceStore.put("webSearch.reusedBaseSerpSource", reusedBaseSerpSource);

        // 🚀 Fan-out to additional providers via CachedWebSearch. When the
        // primary Naver results are fewer than the desired count, fetch
        // supplementary snippets from other providers (e.g. Bing/Brave). The
        // CachedWebSearch component merges provider responses according to
        // provider priorities and caches the result. Failures are
        // intentionally swallowed to avoid impacting the main retrieval.
        List<String> supplemental = java.util.Collections.emptyList();
        // Only fan-out when the primary provider returned fewer than the desired count.
        if (queryAliasAllowed && multiSearch != null && (first == null || first.size() < k)
                && !hasTerminalProviderReceipt()
                && (!usedPrefetched
                        || (hasSiteFilters && reusedBaseSerpSource != null
                                && reusedBaseSerpSource.contains("siteFilter:skip"))
                        || metaBool(meta, "web.multiSearch.allowWhenPrefetched", false))) {
            try {
                var q = new com.acme.aicore.domain.model.WebSearchQuery(normalized);
                // [Patch] Limit fanout to two providers (Naver, Brave) and
                // allow up to 5 seconds to account for network variability.
                // Preserve the caller's answer reserve for optional fan-out.
                long multiBudgetMs = webBudgetMs > 0 ? Math.min(5000L, Math.max(600L, webBudgetMs)) : 5000L;
                multiBudgetMs = com.abandonware.ai.addons.budget.TimeBudgetContext
                        .capOptionalWaitMillis(multiBudgetMs, 5_000L);
                if (multiBudgetMs <= 0L) {
                    TraceStore.put("webSearch.multiSearch.budgetExhausted", true);
                    com.example.lms.search.DeadlineProbe.skip("web.multiSearch", "budget_exhausted");
                } else {
                // Provider-internal caching is not visible at this boundary:
                // a returned bundle may be a cache hit — record it honestly.
                com.example.lms.search.RequestTrace.emit("web.multi", "call",
                        "bounded_ms=" + multiBudgetMs + ";cache_obs=not_observed");
                var bundle = multiSearch.searchMulti(q, 2)
                        .block(java.time.Duration.ofMillis(multiBudgetMs));
                com.example.lms.search.RequestTrace.emit("web.multi", "result",
                        "docs=" + (bundle != null && bundle.docs() != null ? bundle.docs().size() : 0));
                if (bundle != null && bundle.docs() != null) {
                    supplemental = bundle.docs().stream()
                            .map(d -> {
                                String core = (d.title() + " - " + d.snippet()).trim();
                                 // Preserve source identity for citations, dedupe and page augmentation.
                                 return d.url() == null || d.url().isBlank() ? core : d.url() + " - " + core;
                            })
                            .filter(s -> s != null && !s.isBlank())
                            .toList();
                }
                }
            } catch (Exception e) {
                // ignore errors; supplemental remains empty
                log.debug("[WebSearchRetriever] fail-soft stage={}", "multiSearch.supplemental");
            }
        }

        // Prepend the supplemental results to the primary list, ensuring
        // duplicates are removed while preserving order. This prioritises
        // provider results before applying ranking heuristics below. Only
        // the first (topK*2) snippets are considered to limit memory usage.
        if (supplemental != null && !supplemental.isEmpty()) {
            java.util.LinkedHashSet<String> combined = new java.util.LinkedHashSet<>();
            combined.addAll(supplemental);
            combined.addAll(first);
            first = combined.stream().limit(k * 2).toList();
        }

        // Refresh the request-scoped SERP cache with the widest (supplemental+first)
        // list.
        // This gives the "cheap retry" site-filter path more chances to find host
        // matches
        // without triggering a new search.
        if (!hasSiteFilters && first != null && !first.isEmpty() && !baseQueryKey.isBlank()) {
            serpCachePut(baseQueryKey, first);
        }
        int webSearchReturnedCount = first == null ? 0 : first.size();
        if (first == null) {
            // Defensive: ranking/scrape stages below assume a non-null list; an
            // absent provider result is an honest empty set, never null.
            first = java.util.Collections.emptyList();
        }
        if (log.isDebugEnabled()) {
            log.debug("[WebSearchRetriever] first raw={} queryHash12={} queryLength={}",
                    first.size(), SafeRedactor.hash12(normalized), normalized == null ? 0 : normalized.length());
        }
        // 선호+ 도메인 Authority 가중 정렬(삭제 아님). 범용 페널티는 GENERAL/EDUCATION 도메인에서는 제거
        List<String> ranked = first.stream()
                .distinct()
                .sorted((a, b) -> {
                    double aw = authorityScorer.weightFor(extractUrl(a))
                            - (isGeneral ? 0.0 : genericClassifier.penalty(a, domain));
                    double bw = authorityScorer.weightFor(extractUrl(b))
                            - (isGeneral ? 0.0 : genericClassifier.penalty(b, domain));
                    int cmp = Double.compare(bw, aw); // high first (penalty 반영)
                    if (cmp != 0)
                        return cmp;
                    // 동률이면 선호 도메인 우선
                    return Boolean.compare(containsPreferred(b), containsPreferred(a));
                })
                .limit(k)
                .toList();
        // 범용 스니펫 컷: 도메인 특화(예: GENSHIN/EDU)에서만 적용
        // - 단, 필터 이후 결과가 0개가 되면("starved") 결선이 끊길 수 있으므로 FAIL-SOFT로 복구
        if (!isGeneral && genericClassifier != null) {
            List<String> beforeGenericCut = ranked;
            List<String> afterGenericCut = ranked.stream()
                    .filter(s -> !genericClassifier.isGenericSnippet(s, domain))
                    .limit(k)
                    .toList();
            if (afterGenericCut.isEmpty() && !beforeGenericCut.isEmpty()) {
                TraceStore.put("webSearch.genericCut.starved", true);
                ranked = beforeGenericCut;
            } else {
                ranked = afterGenericCut;
            }
        }

        // 2) 폴백: 지나친 공손어/호칭 정리
        // Only recognized honorific tokens share a query; lexical and quoted forms stay intact.
        String courtesyQuery = normalized.matches("(?s).*[\"'`<>＜＞\\p{Pi}\\p{Pf}\\p{Ps}\\p{Pe}].*")
                ? normalized
                : normalized.replaceAll(
                        "(?<![\\p{L}\\p{N}_])교수님(?=(?:께서|께|의|은|이|을|과|도|만)?(?:$|[^\\p{L}\\p{N}_]))",
                        "교수");
        Object attemptsValue = TraceStore.get("webSearch.providerAttempts");
        int attemptsUsed = attemptsValue instanceof Number n ? n.intValue() : 0;
        String failureClass = canonicalWebFailureClass(first == null ? 0 : first.size(), ranked.size(), null);
        List<String> fallback = List.of();
        if (!usedPrefetched && ranked.size() < MIN_SNIPPETS && !courtesyQuery.equals(normalized)
                && attemptsUsed < maxAttempts && !hasTerminalProviderReceipt()
                && com.abandonware.ai.addons.budget.TimeBudgetContext.capOptionalWaitMillis(1L, 5_000L) > 0L
                && (webBudgetMs <= 0 || System.currentTimeMillis() - webStartedMs < webBudgetMs)
                && ("none".equals(failureClass) || "provider_empty".equals(failureClass)
                    || "after_filter_starvation".equals(failureClass))
                && SelfAskSearchBudget.tryQueryAlias(requestedIdentityQuery, courtesyQuery)) {
            try {
                TraceStore.put("webSearch.providerAttempts", attemptsUsed + 1);
                com.example.lms.search.RequestTrace.emit("web.fallback", "call",
                        "attempt=" + (attemptsUsed + 1) + ";reason=courtesy");
                List<String> alternate = webSearchProvider.search(courtesyQuery, k);
                fallback = alternate == null ? List.of() : alternate;
            } catch (Exception failure) {
                TraceStore.put("webSearch.providerFailureClass", webExceptionFailureClass(failure));
                log.debug("[WebSearchRetriever] courtesy fallback failed; preserving prior results. errorType={}",
                        SafeRedactor.traceLabelOrFallback(failure.getClass().getSimpleName(), "unknown"));
            }
        }

        List<String> finalSnippets = java.util.stream.Stream.of(ranked, fallback)
                .flatMap(java.util.Collection::stream)
                .distinct()
                .limit(k)
                .toList();

        // If the detected domain is EDUCATION, apply an education topic filter
        // to remove snippets that are unrelated to education/academy topics. This
        // leverages the EducationDocClassifier to detect whether a snippet is
        // genuinely about education. Without this filter generic or noise
        // snippets from pet or automotive sites may contaminate the retrieval.
        if ("EDUCATION".equalsIgnoreCase(domain) && educationClassifier != null) {
            List<String> beforeEduCut = finalSnippets;
            List<String> afterEduCut = finalSnippets.stream()
                    .filter(s -> {
                        try {
                            return educationClassifier.isEducation(s);
                        } catch (Exception e) {
                            log.debug("[WebSearchRetriever] fail-soft stage={}", "educationClassifier.filter");
                            return true;
                        }
                    })
                    .limit(k)
                    .toList();

            // Fail-soft: if the classifier ends up filtering out everything,
            // keep the original list to avoid "fused=0" starvation.
            if (afterEduCut.isEmpty() && !beforeEduCut.isEmpty()) {
                TraceStore.put("webSearch.eduCut.starved", true);
                finalSnippets = beforeEduCut;
            } else {
                finalSnippets = afterEduCut;
            }
        }

        if (log.isDebugEnabled()) {
            log.debug("[WebSearchRetriever] selected={} (topK={})", finalSnippets.size(), topK);
        }
        // 3) 각 결과의 URL 본문을 읽어 ‘질문-유사도’로 핵심 문단 추출
        String providerName = null;
        try {
            providerName = (webSearchProvider != null) ? webSearchProvider.getName() : null;
        } catch (Throwable ignore) {
            // ignore
            log.debug("[WebSearchRetriever] fail-soft stage={}", "providerName");
        }
        if (providerName == null || providerName.isBlank()) {
            providerName = "web";
        }

        java.util.List<Content> out = new java.util.ArrayList<>();
        var javaSource = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(query.text());
        if (javaSource != null
                && finalSnippets.stream().noneMatch(snippet -> javaSource.matches(extractUrl(snippet)))) {
            Content chapter = fetchNamedJavaChapter(javaSource,
                    com.example.lms.util.QueryTypeHeuristics.compactRecordConstructorQuestion(query.text()),
                    2_500, List.of());
            if (chapter != null) return List.of(chapter);
        }
        if (finalSnippets.isEmpty()) {
            long remainingWebMs = webBudgetMs <= 0L ? Long.MAX_VALUE
                    : webBudgetMs - (System.currentTimeMillis() - webStartedMs);
            Content requestedDocument = fetchRequestedOfficialDocument(requestedIdentityQuery, remainingWebMs, meta);
            if (requestedDocument != null) out.add(requestedDocument);
        }
        String referenceSubject = PageContentScraper.referenceSubject(query.text());
        boolean releaseNotes = ReleaseFeaturePassage.requestsReleaseNotes(query.text());
        for (String s : finalSnippets) {
            String url = extractUrl(s); // ⬅️ 없던 util 메서드 추가(아래)
            String title = HtmlTextUtil.extractSearchSourceTitle(s);
            var publishedAt = HybridWebSearchProvider.exaPublicationTime(s, url);
            Content snippet = toWebContent(s, url, providerName, title, publishedAt);
            var snippetMetadata = snippet.textSegment().metadata();
            // Keep the claim text bound to the version reconciled by the provider.
            if ("true".equals(snippetMetadata.getString("codexAdopted"))
                    || "true".equals(snippetMetadata.getString("openaiAdopted"))
                    || "true".equals(snippetMetadata.getString("sameUrlConflict"))
                    || "true".equals(snippetMetadata.getString("corroborated"))) {
                out.add(snippet);
                continue;
            }
            if (javaSource != null && javaSource.matches(url)) {
                // The explicit verifier binds any additional fetch to this exact HTTPS document.
                out.add(snippet);
                continue;
            }
            if (releaseNotes && ReleaseFeaturePassage.isReleaseDocument(url)
                    && !ReleaseFeaturePassage.select(s, null).isEmpty()) {
                out.add(snippet);
                continue;
            }
            if (url == null || CAPTCHA_HINT.matcher(s).find()) { // 🔒 의심 라인 스킵
                out.add(snippet); // URL 없음 → 기존 스니펫 사용
                continue;
            }
            // Per-page scraping consumes the shared request budget: when it is
            // exhausted, no new wire call is started and the snippet fallback
            // is used for the remaining pages.
            long scrapeBudgetMs = requestBudget != null
                    ? requestBudget.remainingMillis()
                    : Long.MAX_VALUE;
            if (scrapeBudgetMs <= 0L) {
                TraceStore.put("webSearch.scrape.budgetExhausted", true);
                com.example.lms.search.DeadlineProbe.skip("web.scrape", "budget_exhausted");
                out.add(snippet);
                continue;
            }
            try {
                com.example.lms.search.RequestTrace.emit("web.scrape", "page",
                        "timeout_ms=" + (int) Math.min(6000L, scrapeBudgetMs));
                int timeoutMs = (int) Math.min(6000L, scrapeBudgetMs);
                var referencePage = referenceSubject != null && url.startsWith("https://")
                        ? pageScraper.fetchReferencePage(url, timeoutMs, query.text(), referenceSubject) : null;
                if (referencePage != null && referencePage.referencePassages().isPresent()) {
                    String passage = supportedReferencePassage(query.text(), s,
                            referencePage.referencePassages().orElseThrow());
                    out.add(toWebContent(passage == null ? s : s + "\n\n" + passage + "\n\n[출처] " + url,
                            url, providerName, title, publishedAt));
                    continue;
                }
                String body = referencePage == null ? pageScraper.fetchText(url, timeoutMs) : referencePage.text();
                // SnippetPruner는 (String, String) 시그니처만 존재 → 단일 결과로 처리
                // 🔵 우리 쪽 간단 딥 스니펫 추출(임베딩 없이 키워드/길이 기반)
                String picked = pickByHeuristic(query.text(), body, 480);
                if (!preservesQuerySupport(query.text(), picked, s)) {
                    out.add(snippet);
                } else {
                    String evidence = picked;
                    String[] terms = queryTerms(query.text());
                    if (publishedAt != null || queryMatchCount(terms, picked) == queryMatchCount(terms, s)) {
                        // Preserve the dated excerpt and add only a whole passage within the existing cap.
                        if (s.length() + 2 + picked.length() > 480) {
                            out.add(snippet);
                            continue;
                        }
                        evidence = s + "\n\n" + picked;
                    }
                    out.add(toWebContent(evidence + "\n\n[출처] " + url, url, providerName, title, publishedAt));
                }
            } catch (Exception e) {
                log.debug("[WebSearchRetriever] scrape fail urlPresent={} urlHash12={} urlLength={} → fallback snippet",
                        url != null && !url.isBlank(),
                        SafeRedactor.hash12(url),
                        url == null ? 0 : url.length());
                out.add(snippet);
            }
        }

        // Optional authorityMin filter (used by needle/probe stage). This is
        // fail-soft unless strict=true.
        // meta already defined at line 144, reuse the existing variable
        double authorityMin = metaDouble(meta, "web.authorityMin", -1.0);
        boolean strict = metaBool(meta, "web.authorityMin.strict", false);
        if (authorityMin > 0.0d) {
            int before = out.size();
            java.util.List<Content> filtered = out.stream()
                    .filter(c -> {
                        try {
                            String u = extractUrl(c.textSegment().text());
                            if (u == null || u.isBlank())
                                return false;
                            return authorityScorer.weightFor(u) >= authorityMin;
                        } catch (Exception e) {
                            log.debug("[WebSearchRetriever] fail-soft stage={}", "authorityMin.filter");
                            return false;
                        }
                    })
                    .toList();

            // If strict OR we still have a meaningful number of snippets, keep the filtered
            // set.
            if (strict || filtered.size() >= Math.min(MIN_SNIPPETS, before)) {
                out = new java.util.ArrayList<>(filtered);
                TraceStore.put("webSearch.authorityMin", authorityMin);
                TraceStore.put("webSearch.authorityMin.strict", strict);
                TraceStore.put("webSearch.authorityMin.before", before);
                TraceStore.put("webSearch.authorityMin.after", out.size());
            } else {
                TraceStore.put("webSearch.authorityMin.skipped", Boolean.TRUE);
            }
        }
        java.util.List<Content> limited = out.stream().limit(k).toList();
        traceWebSearchCounts(normalized, k, webSearchReturnedCount, limited.size(), null);
        com.example.lms.search.DeadlineProbe.finish("web.search");
        com.example.lms.search.RequestTrace.emit("web.search", "finish", "out=" + limited.size());
        return limited;
    }

    private static final Pattern REQUEST_DOCUMENT_URL = Pattern.compile("(?i)https?://[^\\s<>\"']+");

    private static final Pattern REQUEST_DOCUMENT_PREFIX = Pattern.compile(
            "(?iu)\\h*(?:site:[\\p{L}\\p{N}.-]+\\h+(?:OR\\h+)?){0,4}"
                    + "(?:please\\h+)?(?:use|read|open|cite|공식\\h+(?:자료|원문|문서))\\h+");
    private static final Pattern REQUEST_DOCUMENT_NEGATED = Pattern.compile(
            "(?iu)\\b(?:do not|don['’]t|never|without)\\h+(?:open|read|use|cite|fetch|visit)\\b"
                    + "|(?:열지|읽지|사용하지|인용하지|방문하지)\\h*(?:마|말)");

    public static boolean requestsOfficialDocument(String query) {
        if (query == null) return false;
        var urls = REQUEST_DOCUMENT_URL.matcher(query);
        return urls.find() && REQUEST_DOCUMENT_PREFIX.matcher(query.substring(0, urls.start())).matches()
                && !urls.find() && !REQUEST_DOCUMENT_NEGATED.matcher(query).find();
    }

    public Content fetchUserSelectedDocument(java.net.URI source, long remainingMs, Map<String, Object> metadata) {
        return fetchUserSelectedDocument(source, remainingMs, metadata, null);
    }

    public Content fetchUserSelectedDocument(java.net.URI source, long remainingMs, Map<String, Object> metadata,
            String question) {
        if (pageScraper == null || privacySearchBlocked() || hasPinnedDocumentFetchScope(metadata)) return null;
        var guard = GuardContextHolder.get();
        if (comparisonSourceProfiles != null
                && (!documentMatchesProfile(source.toString(), guard == null ? null : guard.getDomainProfile())
                    || !documentMatchesProfile(source.toString(), metadata == null ? null : metadata.get("domainProfile")))) {
            TraceStore.put("web.origin.fetchOutcome", "POLICY_BLOCKED");
            return null;
        }
        if (remainingMs < 500L) {
            TraceStore.put("web.origin.fetchOutcome", "BUDGET_EXHAUSTED");
            return null;
        }
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (Thread.currentThread().isInterrupted()
                || TraceStore.putIfAbsent("web.origin.started", true) != null) return null;
        int timeout = (int) Math.min(remainingMs, 2_500L);
        String member = com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(source, question);
        var page = member == null ? pageScraper.fetchRequestedPage(source, timeout)
                : pageScraper.fetchRequestedPage(source, timeout, member);
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        TraceStore.put("web.origin.fetchAttempts", page.attempts());
        TraceStore.put("web.origin.fetchOutcome", page.outcome());
        if (page.passage() == null) return null;
        TraceStore.putInternal("web.origin.boundLocator", com.example.lms.util.HashUtil.sha256(page.locator()));
        // Select a contiguous origin range before the shared prompt/verifier excerpt limit.
        String passage = page.passage();
        if (question != null && passage.length() > 1_200) {
            String terms = REQUEST_DOCUMENT_URL.matcher(question).replaceAll(" ")
                    .replaceAll("(?<=[a-zA-Z0-9])(?=[가-힣])", " ");
            String selected = selectRequestedDocumentPassage(terms, passage, 1_200);
            if (!selected.isBlank()) passage = selected;
        }
        return toWebContent(passage, page.locator(), "requested_document", page.title());
    }

    private static final Pattern NEWS_PUBLICATION_REQUEST = Pattern.compile(
            "(?iu)뉴스|신문\\s*기사|기사\\s*(?:발행|게시)|\\b(?:news|headlines?|article publication)\\b");

    /** Read already indexed publisher documents without another search provider call. */
    public List<Content> hydratePublisherPassage(String question, List<Content> results, long remainingWebMs,
            Map<String, Object> metadata) {
        var guard = GuardContextHolder.get();
        if (question == null || results == null || results.isEmpty() || pageScraper == null || privacySearchBlocked()
                || hasPinnedDocumentFetchScope(metadata) || hasTerminalProviderReceipt()
                || (guard != null && (guard.isSensitiveTopic() || guard.isHighRiskQuery()))
                || com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(question) != null) return results;
        if (NEWS_PUBLICATION_REQUEST.matcher(question).find()
                && com.example.lms.gptsearch.decision.SearchDecisionService.hasRecencyIntent(question)) {
            return bindNewsPublicationTimes(results, remainingWebMs, metadata);
        }
        long timeout = Math.min(remainingWebMs, TimeBudgetContext.capOptionalWaitMillis(1_600L, 4_000L));
        if (timeout < 500L) return results;

        String[] anchors = java.util.Arrays.stream(queryTerms(question)).filter(term -> term.length() >= 3)
                .distinct().toArray(String[]::new);
        for (int i = 0; i < Math.min(3, results.size()); i++) {
            Content hit = results.get(i);
            if (hit == null || !isCleanOfficialComparisonSource(hit)) continue;
            var hitMeta = hit.textSegment().metadata();
            if (List.of("requested_document", "official_document").contains(
                    java.util.Objects.toString(hitMeta.getString("provider"), ""))
                    || java.util.stream.Stream.of("codexAdopted", "openaiAdopted", "sameUrlConflict", "corroborated",
                            "publisherOriginExcerpt").anyMatch(key -> "true".equals(hitMeta.getString(key)))) continue;
            String url = RagEvidenceAttributionService.publicContentSourceUrl(hit);
            var locator = url == null ? null : java.net.URI.create(url);
            if (locator == null || !PageContentScraper.sameEvidenceDocument(locator, locator)
                    || !documentMatchesProfile(url, guard == null ? null : guard.getDomainProfile())
                    || !documentMatchesProfile(url, metadata == null ? null : metadata.get("domainProfile"))
                    || queryMatchCount(anchors, hit.textSegment().text() + " "
                            + java.util.Objects.toString(hitMeta.getString("title"), "")) < 2) continue;

            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            if (Thread.currentThread().isInterrupted()
                    || TraceStore.putIfAbsent("web.origin.publisherAttempted", true) != null) return results;
            var page = pageScraper.fetchRequestedPage(locator, (int) timeout);
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            if (page == null || !"FETCHED".equals(page.outcome()) || !url.equals(page.locator())
                    || page.passage() == null) return results;
            String passage = selectRequestedDocumentPassage(question, page.passage(), 1_200);
            if (passage.isEmpty()) return results;

            var original = toWebContent(passage, url, hitMeta.getString("provider"), page.title());
            original.textSegment().metadata().put("publisherOriginExcerpt", "true");
            var enriched = new java.util.ArrayList<>(results);
            enriched.set(i, original);
            TraceStore.put("web.origin.publisherHydrated", true);
            return java.util.Collections.unmodifiableList(enriched);
        }
        return results;
    }

    private List<Content> bindNewsPublicationTimes(List<Content> results, long remainingWebMs,
            Map<String, Object> metadata) {
        long limit = Math.min(remainingWebMs, TimeBudgetContext.capOptionalWaitMillis(2_500L, 4_000L));
        if (limit < 1_000L || TraceStore.putIfAbsent("web.origin.newsDateAttempted", true) != null) return results;
        var budget = new TimeBudget(limit);
        var visited = new java.util.HashSet<String>();
        var enriched = new java.util.ArrayList<>(results);
        var guard = GuardContextHolder.get();
        for (int i = 0; i < Math.min(3, results.size()); i++) {
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            long remaining = TimeBudgetContext.capOptionalWaitMillis(budget.remainingMillis(), 4_000L);
            if (remaining < 1_000L || Thread.currentThread().isInterrupted()) break;
            Content hit = results.get(i);
            if (hit == null || hit.textSegment() == null) continue;
            var hitMetadata = hit.textSegment().metadata();
            String url = RagEvidenceAttributionService.publicContentSourceUrl(hit);
            if (url == null || !url.startsWith("https://") || hitMetadata.getString("publishedAt") != null
                    || java.util.stream.Stream.of("codexAdopted", "openaiAdopted", "sameUrlConflict", "corroborated")
                            .anyMatch(key -> "true".equals(hitMetadata.getString(key)))
                    || !documentMatchesProfile(url, guard == null ? null : guard.getDomainProfile())
                    || !documentMatchesProfile(url, metadata == null ? null : metadata.get("domainProfile"))
                    || !visited.add(url)) continue;

            var page = pageScraper.fetchEvidencePage(url, (int) remaining, false);
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            if (page == null || page.publishedAt() == null) continue;
            var datedMetadata = new java.util.LinkedHashMap<>(hitMetadata.toMap());
            datedMetadata.put("publishedAt", page.publishedAt());
            var dated = TextSegment.from("Article publication time (publisher): " + page.publishedAt() + "\n"
                    + hit.textSegment().text(), Metadata.from(datedMetadata));
            enriched.set(i, Content.from(dated, hit.metadata()));
        }
        return java.util.Collections.unmodifiableList(enriched);
    }

    public Content fetchRequestedOfficialDocument(String query, long remainingWebMs, Map<String, Object> metadata) {
        if (!Boolean.TRUE.equals(TraceStore.get("web.publicAdaptive")) || privacySearchBlocked()
                || pageScraper == null || comparisonSourceProfiles == null || query == null
                || hasTerminalProviderReceipt() || hasPinnedDocumentFetchScope(metadata)) return null;
        String failure = canonicalWebFailureClass(0, 0, null);
        if (Set.of("auth_or_config", "rate_limit", "breaker_or_cooldown", "cancelled").contains(failure)) return null;
        var urls = REQUEST_DOCUMENT_URL.matcher(query);
        if (!urls.find() || !REQUEST_DOCUMENT_PREFIX.matcher(query.substring(0, urls.start())).matches()
                || REQUEST_DOCUMENT_NEGATED.matcher(query).find()) return null;
        String url = sanitizeUrl(urls.group());
        if (urls.find() || url == null || !url.startsWith("https://")
                || !url.equals(RagEvidenceAttributionService.sanitizePublicUrl(url))) return null;
        var guard = GuardContextHolder.get();
        var originalSites = extractSiteFilters(guard == null ? null : guard.getUserQuery());
        var retrievalSites = extractSiteFilters(query);
        if ((!originalSites.isEmpty() && !urlMatchesAnySite(url, originalSites))
                || (!retrievalSites.isEmpty() && !urlMatchesAnySite(url, retrievalSites))) return null;
        var locator = java.net.URI.create(url);
        if (locator.getRawQuery() != null || locator.getRawFragment() != null
                || locator.getRawPath() == null || locator.getRawPath().length() <= 1
                || !comparisonSourceProfiles.isAllowedByProfile(url, "official")
                || !documentMatchesProfile(url, guard == null ? null : guard.getDomainProfile())
                || !documentMatchesProfile(url, metadata == null ? null : metadata.get("domainProfile"))) return null;
        long timeout = Math.min(remainingWebMs,
                com.abandonware.ai.addons.budget.TimeBudgetContext.capOptionalWaitMillis(2_500L, 4_000L));
        if (timeout < 1_000L) return null;

        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (Thread.currentThread().isInterrupted()
                || TraceStore.putIfAbsent("webSearch.explicitOfficialDocumentAttempted", true) != null) return null;
        com.example.lms.search.RequestTrace.emit("web.scrape", "exact_official_document_attempted", "document=explicit");
        String question = REQUEST_DOCUMENT_URL.matcher(query).replaceAll(" ")
                .replaceAll("(?i)\\bsite:\\S+", " ");
        // Reuse the existing expanded read when the exact source must supply rates from a price table.
        var page = pageScraper.fetchEvidencePage(url, (int) timeout, REQUEST_DOCUMENT_PRICE.matcher(question).find());
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (page == null || page.stopAfterAccessFailure() || page.text() == null) {
            log.debug("[RequestedOfficialDocument] outcome={}",
                    page != null && page.stopAfterAccessFailure() ? "access_stopped" : "body_unavailable");
            return null;
        }

        String passage = selectRequestedDocumentPassage(question, page.text(), 480);
        if (passage.isEmpty()) {
            log.debug("[RequestedOfficialDocument] outcome=passage_unmatched");
            return null;
        }
        log.debug("[RequestedOfficialDocument] outcome=passage_bound");
        traceWebSearchCounts(query, 1, 1, 1, null);
        com.example.lms.search.RequestTrace.emit("web.scrape", "exact_official_document", "passage=bound");
        return toWebContent(passage + "\n\n[출처] " + url, url, "official_document", page.documentTitle());
    }

    private static final Pattern REQUEST_DOCUMENT_PRICE = Pattern.compile(
            "(?iu)\\b(?:price[sd]?|pricing|fees?|costs?|rates?)\\b|가격|비용|요금|수수료|단가");
    private static final Pattern DOCUMENT_CURRENCY_AMOUNT = Pattern.compile("\\p{Sc}\\h*\\d[\\d.,]*");

    private static String selectRequestedDocumentPassage(String question, String body, int windowChars) {
        // Preserve qualified identifiers so a common class name cannot outscore its method.
        var terms = Pattern.compile("[\\p{L}\\p{N}]+(?:\\.[\\p{L}\\p{N}]+)*")
                .matcher(question.toLowerCase(java.util.Locale.ROOT)).results()
                .map(java.util.regex.MatchResult::group).filter(term -> term.length() >= 3)
                .distinct().map(Pattern::quote).toList();
        if (terms.size() < 2) return "";
        // Rank contiguous original text by whole query words. Prefix matches can choose a passage
        // that the prompt coverage gate cannot use, while line breaks may separate a table's rows.
        var anchors = Pattern.compile("(?iu)(?<![\\p{L}\\p{N}])(?:" + String.join("|", terms)
                + ")(?![\\p{L}\\p{N}])");
        boolean comparesCosts = REQUEST_DOCUMENT_PRICE.matcher(question).find();
        var cursor = anchors.matcher(body);
        long bestScore = 1L;
        long bestRates = 0L;
        boolean qualifiedAnchor = false;
        String best = "";
        while (cursor.find()) {
            int start = Math.max(0, cursor.start() - 96);
            while (start > 0 && start < cursor.start() && !Character.isWhitespace(body.charAt(start - 1))) start++;
            int nextLineBreak = body.indexOf('\n', start);
            if (start > 0 && body.charAt(start - 1) != '\n'
                    && nextLineBreak >= 0 && nextLineBreak < cursor.start()) start = nextLineBreak + 1;
            int end = Math.min(body.length(), start + (comparesCosts ? Math.max(720, windowChars) : windowChars));
            while (end < body.length() && end > cursor.end() && !Character.isWhitespace(body.charAt(end))) end--;
            int lastLineBreak = body.lastIndexOf('\n', end - 1);
            if (end < body.length() && body.charAt(end) != '\n' && lastLineBreak >= cursor.end()) end = lastLineBreak;
            if (end < cursor.end()) continue;
            String window = body.substring(start, end).strip();
            long score = anchors.matcher(window).results().map(match -> match.group().toLowerCase(java.util.Locale.ROOT))
                    .distinct().count();
            if (score < 2L) continue;
            long rates = comparesCosts ? DOCUMENT_CURRENCY_AMOUNT.matcher(window).results()
                    .map(java.util.regex.MatchResult::group).distinct().limit(2).count() : 0L;
            boolean qualified = cursor.group().contains(".");
            if (rates > bestRates || (rates == bestRates && (score > bestScore
                    || (score == bestScore && qualified && !qualifiedAnchor)))) {
                qualifiedAnchor = qualified;
                bestRates = rates;
                best = window;
                bestScore = score;
            }
        }
        return best;
    }

    private boolean documentMatchesProfile(String url, Object profile) {
        if (profile == null) return true;
        return profile instanceof String name && !comparisonSourceProfiles.getProfileEntries(name).isEmpty()
                && comparisonSourceProfiles.isAllowedByProfile(url, name);
    }

    private static boolean hasPinnedDocumentFetchScope(Map<String, Object> metadata) {
        var control = Objects.toString(TraceStore.get("web.codex.control"), "");
        if ("only".equalsIgnoreCase(control) || "live".equalsIgnoreCase(control)) return true;
        if (metadata == null) return false;
        return "OFF".equalsIgnoreCase(Objects.toString(metadata.get("searchMode"), ""))
                || Boolean.FALSE.equals(metadata.get("allowWeb"))
                || !canonicalScopeValues(metadata.get("webProviders")).isEmpty()
                || !canonicalScopeValues(metadata.get("webFilterScope")).isEmpty()
                || !canonicalScopeValues(metadata.get("webFreshness")).isEmpty();
    }

    public static boolean hasTerminalProviderReceipt() {
        return terminalProviderFailure() != null;
    }

    /** A restored prefetch attempt can stop the web step before retrieve() records its outcome. */
    public static void recordTerminalStopIfMissing() {
        if (TraceStore.get("webSearch.resultState") != null) return;
        String failure = terminalProviderFailure();
        if (failure == null) return;
        TraceStore.put("webSearch.failureClass", failure);
        TraceStore.put("webSearch.resultState", "error");
    }

    private static String terminalProviderFailure() {
        for (String key : List.of("web.naver.filter.runs", "web.brave.attempt.runs", "web.openai.attempt.runs", "web.exa.runs")) {
            if (!(TraceStore.get(key) instanceof List<?> rows)) continue;
            for (Object row : rows) {
                if (!(row instanceof Map<?, ?> attempt)) continue;
                String status = Objects.toString(attempt.get("httpStatus"), "");
                if ("401".equals(status) || "403".equals(status)) return "auth_or_config";
                if ("429".equals(status)) return "rate_limit";
            }
        }
        return null;
    }

    private static void traceWebSearchCounts(String query,
                                             int requestedCount,
                                             int returnedCount,
                                             int afterFilterCount,
                                             String disabledReason) {
        try {
            int requested = Math.max(0, requestedCount);
            int returned = Math.max(0, returnedCount);
            int after = Math.max(0, afterFilterCount);
            TraceStore.put("webSearch.requestedCount", requested);
            TraceStore.put("webSearch.timeoutMs", 0);
            TraceStore.put("webSearch.returnedCount", returned);
            TraceStore.put("webSearch.afterFilterCount", after);
            ai.abandonware.nova.orch.trace.OrchEventEmitter.ragEvent(
                    "rag.pipeline", "retrieve", "web_retrieval", "complete", "WebSearchRetriever",
                    after > 0 ? "ok" : "empty",
                    java.util.Map.of("queryHash", SafeRedactor.hashValue(query), "requestedTopK", requested,
                            "mode", "all_selected_provider_and_cache_results"),
                    java.util.Map.of("returnedCount", returned, "afterFilterCount", after, "selectedCount", after),
                    java.util.Map.of(), java.util.Map.of());
            TraceStore.put("webSearch.zeroResults", returned == 0);
            TraceStore.put("webSearch.afterFilterStarved", returned > 0 && after == 0);
            TraceStore.put("webSearch.providerDisabled", disabledReason != null && !disabledReason.isBlank());
            TraceStore.put("webSearch.failureClass", canonicalWebFailureClass(returned, after, disabledReason));
            // Canonical result state: a single enum answering "did web retrieval
            // yield usable evidence?". empty/starved keep their root cause in
            // webSearch.failureClass (timeout_or_budget, rate_limit,
            // auth_or_config, provider_empty, ...).
            String resultState = after > 0 ? "ok"
                    : (disabledReason != null && !disabledReason.isBlank()) ? "disabled"
                    : returned > 0 ? "starved"
                    : "empty";
            TraceStore.put("webSearch.resultState", resultState);
            TraceStore.put("webSearch.queryHash", query == null ? "" : org.apache.commons.codec.digest.DigestUtils.sha256Hex(query));
            TraceStore.put("webSearch.queryLength", query == null ? 0 : query.length());
            TraceStore.put("webSearch.queryTokenBucket", queryTokenBucket(query));
            TraceStore.put("rag.returnedCount", returned);
            TraceStore.put("rag.afterFilterCount", after);
            TraceStore.put("rag.zeroResults", returned == 0);
            TraceStore.put("rag.afterFilterStarved", returned > 0 && after == 0);
            TraceStore.put("rag.resultState", resultState);
            if (disabledReason != null && !disabledReason.isBlank()) {
                TraceStore.put("webSearch.providerDisabled", true);
                TraceStore.put("webSearch.disabledReason", SafeRedactor.traceLabelOrFallback(disabledReason, "unknown"));
            }
        } catch (Throwable ignore) {
            // fail-soft telemetry only
            log.debug("[WebSearchRetriever] fail-soft stage={}", "traceWebSearchCounts");
        }
    }

    private static String canonicalWebFailureClass(int returned, int after, String disabledReason) {
        if (after > 0) return "none";
        if (returned > 0) return "after_filter_starvation";
        if (disabledReason != null && !disabledReason.isBlank()) return "provider_disabled";
        String terminal = terminalProviderFailure();
        if (terminal != null) return terminal;
        String statusCategory = webHttpFailureCategory(TraceStore.get("web.brave.httpStatus"));
        if (statusCategory != null && !"provider_error".equals(statusCategory)) return statusCategory;
        for (String key : List.of("web.failureClass", "web.naver.failureClass",
                "web.brave.failureReason", "webSearch.providerFailureClass")) {
            String category = webFailureCategory(TraceStore.get(key));
            if (category != null) return category;
        }
        if (statusCategory != null) return statusCategory;
        Object last = TraceStore.get("web.await.last");
        if (last instanceof java.util.Map<?, ?> event) {
            statusCategory = webHttpFailureCategory(event.get("httpStatus"));
            if (statusCategory != null) return statusCategory;
            for (String key : List.of("cause", "errorType", "timeoutCategory")) {
                String category = webFailureCategory(event.get(key));
                if (category != null) return category;
            }
        }
        return "provider_empty";
    }

    private static String webFailureCategory(Object value) {
        if (!(value instanceof String text)) return null;
        return switch (text.toLowerCase(java.util.Locale.ROOT)) {
            case "auth", "auth_or_config", "http-401", "http-403" -> "auth_or_config";
            case "rate_limit", "rate-limit", "http-429" -> "rate_limit";
            case "timeout", "timeout_or_budget", "soft_timeout", "hard_timeout",
                    "budget-exhausted", "budget_exhausted" -> "timeout_or_budget";
            case "parse_error", "parse-error", "jsonparseexception", "jsonmappingexception",
                    "jsonprocessingexception", "decodingexception" -> "parse_error";
            case "breaker_or_cooldown", "cooldown", "breaker-open" -> "breaker_or_cooldown";
            case "cancelled", "canceled" -> "cancelled";
            case "provider_error", "provider-exception", "exception", "http-error" -> "provider_error";
            default -> null;
        };
    }

    private static String webHttpFailureCategory(Object value) {
        if (!(value instanceof Number number)) return null;
        int status = number.intValue();
        if (status == 401 || status == 403) return "auth_or_config";
        if (status == 429) return "rate_limit";
        if (status == 408 || status == 504) return "timeout_or_budget";
        return status >= 400 ? "provider_error" : null;
    }

    private static String webExceptionFailureClass(Throwable failure) {
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 20; depth++) {
            if (current instanceof com.fasterxml.jackson.core.JsonProcessingException) return "parse_error";
            if (current instanceof java.util.concurrent.TimeoutException
                    || current instanceof java.net.SocketTimeoutException) return "timeout_or_budget";
            if (current instanceof java.util.concurrent.CancellationException
                    || current instanceof InterruptedException) return "cancelled";
            String status = null;
            if (current instanceof org.springframework.web.reactive.function.client.WebClientResponseException http) {
                status = webHttpFailureCategory(http.getStatusCode().value());
            } else if (current instanceof dev.langchain4j.exception.HttpException http) {
                status = webHttpFailureCategory(http.statusCode());
            }
            if (status != null) return status;
            Throwable next = current.getCause();
            if (next == current) break;
            current = next;
        }
        return "provider_error";
    }

    private static String queryTokenBucket(String query) {
        if (query == null || query.isBlank()) {
            return "0";
        }
        int tokens = query.trim().split("\\s+").length;
        if (tokens <= 4) {
            return "1-4";
        }
        if (tokens <= 12) {
            return "5-12";
        }
        if (tokens <= 32) {
            return "13-32";
        }
        return "33+";
    }

    @SuppressWarnings("unchecked")
    private static java.util.Map<String, Object> toMetaMap(Query query) {
        if (query == null)
            return java.util.Collections.emptyMap();
        return QueryUtils.metadata(query);
    }

    /**
     * Computes the minimum number of docs required to skip an actual
     * (site-filtered) search when
     * we can instead reuse a cached/base SERP and filter it by host.
     *
     * Policy goal:
     * - Avoid the "0-doc / low-doc" loops when site filters are present by only
     * skipping when
     * we already have enough documents to satisfy both citation needs and rerank
     * needs.
     * - Still allow callers (e.g. guard detour cheap-retry) to override the
     * threshold via
     * {@code siteFilter.minDocsToSkipSearch}.
     */
    private static int computeSiteFilterMinDocsToSkipSearch(java.util.Map<String, Object> meta, int k) {
        int explicit = metaInt(meta, "siteFilter.minDocsToSkipSearch", -1);
        if (explicit > 0) {
            return Math.min(k, Math.max(1, explicit));
        }

        // The guard layer may pass the required citation count through metadata.
        int minCitations = metaInt(meta, "minCitations",
                metaInt(meta, "citationMin", metaInt(meta, "gate.citation.min", 0)));

        // Rerankers typically want a reasonably-sized candidate pool; use rerankTopK
        // when available.
        int rerankTopK = metaInt(meta, "rerank.topK",
                metaInt(meta, "rerankTopK", metaInt(meta, "rerank_top_k", 0)));
        // Default policy: only skip if we can still return a reasonably sized pool.
        // Start from k (requested docs), then relax to rerankTopK when present (we only
        // need as many as
        // downstream rerank keeps), and finally ensure citations / minimum snippet
        // floor are satisfied.
        int desired = k;
        if (rerankTopK > 0)
            desired = Math.min(desired, rerankTopK);

        desired = Math.max(desired, MIN_SNIPPETS);
        if (minCitations > 0)
            desired = Math.max(desired, minCitations);

        // Never demand more than k for a skip decision.
        desired = Math.min(k, desired);
        return Math.max(1, desired);
    }

    private static int metaInt(java.util.Map<String, Object> meta, String key, int def) {
        if (meta == null)
            return def;
        Object v = meta.get(key);
        if (v instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                WebSearchRetrieverTraceSuppressions.trace("metaInt.parse",
                        new NumberFormatException("non-finite"));
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaInt.parse", "invalid_number");
                return def;
            }
            return n.intValue();
        }
        if (v instanceof String s) {
            try {
                return Integer.parseInt(s.trim());
            } catch (NumberFormatException ignore) {
                WebSearchRetrieverTraceSuppressions.trace("metaInt.parse", ignore);
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaInt.parse", "invalid_number");
            }
        }
        return def;
    }

    private static long metaLong(java.util.Map<String, Object> meta, String key, long def) {
        if (meta == null)
            return def;
        Object v = meta.get(key);
        if (v instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                WebSearchRetrieverTraceSuppressions.trace("metaLong.parse",
                        new NumberFormatException("non-finite"));
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaLong.parse", "invalid_number");
                return def;
            }
            return n.longValue();
        }
        if (v instanceof String s) {
            try {
                return Long.parseLong(s.trim());
            } catch (NumberFormatException ignore) {
                WebSearchRetrieverTraceSuppressions.trace("metaLong.parse", ignore);
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaLong.parse", "invalid_number");
            }
        }
        return def;
    }

    private static double metaDouble(java.util.Map<String, Object> meta, String key, double def) {
        if (meta == null)
            return def;
        Object v = meta.get(key);
        if (v instanceof Number n) {
            double parsed = n.doubleValue();
            if (!Double.isFinite(parsed)) {
                WebSearchRetrieverTraceSuppressions.trace("metaDouble.parse",
                        new NumberFormatException("non-finite"));
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaDouble.parse", "invalid_number");
                return def;
            }
            return parsed;
        }
        if (v instanceof String s) {
            try {
                double parsed = Double.parseDouble(s.trim());
                if (!Double.isFinite(parsed)) {
                    WebSearchRetrieverTraceSuppressions.trace("metaDouble.parse",
                            new NumberFormatException("non-finite"));
                    log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                            "metaDouble.parse", "invalid_number");
                    return def;
                }
                return parsed;
            } catch (NumberFormatException ignore) {
                WebSearchRetrieverTraceSuppressions.trace("metaDouble.parse", ignore);
                log.debug("[WebSearchRetriever] fail-soft stage={} errorType={}",
                        "metaDouble.parse", "invalid_number");
            }
        }
        return def;
    }

    private static boolean metaBool(java.util.Map<String, Object> meta, String key, boolean def) {
        if (meta == null)
            return def;
        Object v = meta.get(key);
        if (v instanceof Boolean b)
            return b;
        if (v instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                return def;
            }
            return n.intValue() != 0;
        }
        if (v instanceof String s) {
            String t = s.trim().toLowerCase();
            if (t.equals("true") || t.equals("1") || t.equals("yes"))
                return true;
            if (t.equals("false") || t.equals("0") || t.equals("no"))
                return false;
        }
        return def;
    }

    /**
     * TraceStore에서 boolean 값을 읽어오는 도우미 메서드.
     * 기존 metaBool 로직을 재사용하여 타입 변환 및 기본값을 처리합니다.
     */
    private static boolean traceBool(String key, boolean def) {
        return metaBool(com.example.lms.search.TraceStore.context(), key, def);
    }

    /**
     * True when a request-scoped {@link com.abandonware.ai.addons.budget.TimeBudget}
     * exists and is exhausted or cancelled. Downstream stages consult this so a
     * finished request cannot start new provider calls.
     */
    private static boolean requestBudgetExhausted() {
        com.abandonware.ai.addons.budget.TimeBudget budget =
                com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        return budget != null && budget.expired();
    }

    /**
     * [ECO-FIX v3.0] Aggressive Persistence Loop
     * 네이버/외부 검색이 타임아웃(3초) 또는 일시적 장애로 0건을 줄 때,
     * 포기하지 않고 최대 3회까지 재시도하여 결과를 확보하는 루프입니다.
     * 캡차/버전/태그 필터를 미리 적용해 "실질 유효 결과" 기준으로 성공을 판정합니다.
     */
    private List<String> searchWithAggressiveRetry(String query, int k, java.util.regex.Pattern mustVersion,
            int maxAttempts, long budgetMs) {
        // Provider absent → classify as disabled instead of burning attempts on
        // a guaranteed failure. The multi-provider fan-out downstream may still
        // supplement, so this returns an honest empty set rather than throwing.
        if (webSearchProvider == null) {
            TraceStore.put("webSearch.providerDisabled", true);
            TraceStore.put("webSearch.disabledReason", "provider_absent");
            TraceStore.put("webSearch.providerFailureClass", "provider_disabled");
            com.example.lms.search.RequestTrace.emit("web.provider", "skip", "reason=provider_absent");
            return java.util.Collections.emptyList();
        }
        int attempts = Math.max(1, maxAttempts);

        // Backoff policy: short exponential backoff (bounded by overall budget).
        final long baseBackoffMs = 250L;
        final long maxBackoffMs = 1500L;

        final long deadlineMs = (budgetMs > 0 ? System.currentTimeMillis() + budgetMs : Long.MAX_VALUE);

        for (int attempt = 1; attempt <= attempts; attempt++) {
            if (System.currentTimeMillis() > deadlineMs || requestBudgetExhausted()) {
                com.example.lms.search.DeadlineProbe.skip("web.retry", "budget_exhausted");
                log.warn("⚠️ [WebSearch] budget exhausted ({}ms). Stop retrying. queryHash12={} queryLength={}",
                        budgetMs, SafeRedactor.hash12(query), query == null ? 0 : query.length());
                break;
            }

            // Another lane can publish a terminal receipt during retry selection or backoff.
            if (hasTerminalProviderReceipt()) {
                break;
            }
            long start = System.currentTimeMillis();
            boolean hadRaw = false;

            try {
                TraceStore.put("webSearch.providerAttempts", attempt);
                com.example.lms.search.RequestTrace.emit("web.provider", "call", "attempt=" + attempt);
                List<String> rawResults = webSearchProvider.search(query, k);
                com.example.lms.search.RequestTrace.emit("web.provider", "result",
                        "attempt=" + attempt + ";raw=" + (rawResults == null ? 0 : rawResults.size()));

                if (rawResults != null && !rawResults.isEmpty()) {
                    hadRaw = true;

                    List<String> valid = rawResults.stream()
                            .filter(s -> !CAPTCHA_HINT.matcher(s).find())
                            .filter(s -> mustVersion == null || mustVersion.matcher(s).find())
                            .filter(s -> {
                                String url = extractUrl(s);
                                if (url == null)
                                    return true;
                                String lower = url.toLowerCase();
                                return !(lower.contains("/tag/") || lower.contains("?tag="));
                            })
                            .toList();

                    if (!valid.isEmpty()) {
                        if (attempt > 1) {
                            log.info("✅ [WebSearch] Retry success on attempt {}/{} ({}ms). Found {} valid items.",
                                    attempt, attempts, System.currentTimeMillis() - start, valid.size());
                        }
                        return valid;
                    }

                    log.warn(
                            "⚠️ [WebSearch] Attempt {}/{} had results but all filtered out (Captcha/Version/Tag).",
                            attempt, attempts);
                } else {
                    log.warn("⚠️ [WebSearch] Attempt {}/{} returned 0 results.", attempt, attempts);
                }
            } catch (Exception e) {
                TraceStore.put("webSearch.providerFailureClass", webExceptionFailureClass(e));
                log.warn("[AWX][search][web] attempt failed failureReason={} errorType={} attempt={}/{} queryHash12={} queryLength={}",
                        "provider-exception",
                        SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"),
                        attempt, attempts, SafeRedactor.hash12(query), query == null ? 0 : query.length());
            }

            // Decide whether a retry is worthwhile.
            if (attempt >= attempts || hasTerminalProviderReceipt()) {
                break;
            }

            // If web is effectively down (both providers down / hybrid down), retries are
            // wasted.
            boolean effectiveDown = traceBool("orch.webRateLimited.effective", false)
                    || traceBool("orch.webRateLimited", false)
                    || traceBool("orch.webRateLimited.allDown", false)
                    || traceBool("orch.webRateLimited.hybridDown", false);

            long skippedCount = 0L;
            try {
                skippedCount = TraceStore.getLong("web.await.skipped.count");
            } catch (Exception ignore) {
                WebSearchRetrieverTraceSuppressions.trace("retry.skippedCount", ignore);
                log.debug("[WebSearchRetriever] fail-soft stage={}", "retry.skippedCount");
            }

            if (effectiveDown || skippedCount >= 2L) {
                log.warn(
                        "⛔ [WebSearch] Stop retrying: web effectively down (effectiveDown={}, skippedCount={}). queryHash12={} queryLength={}",
                        effectiveDown, skippedCount, SafeRedactor.hash12(query), query == null ? 0 : query.length());
                break;
            }

            // Retry only when we saw transient signals (timeouts/nonOk) or partial-down.
            long timeoutCount = 0L;
            long timeoutHardCount = 0L;
            long nonOkCount = 0L;
            try {
                timeoutCount = TraceStore.getLong("web.await.events.timeout.count");
                timeoutHardCount = TraceStore.getLong("web.await.events.timeoutHard.count");
                nonOkCount = TraceStore.getLong("web.await.events.nonOk.count");
            } catch (Exception ignore) {
                WebSearchRetrieverTraceSuppressions.trace("retry.awaitCounters", ignore);
                log.debug("[WebSearchRetriever] fail-soft stage={}", "retry.awaitCounters");
            }

            boolean transientSignal = timeoutCount > 0 || timeoutHardCount > 0 || nonOkCount > 0;
            boolean partialDown = traceBool("orch.webPartialDown", false)
                    || traceBool("orch.webRateLimited.anyDown", false);

            if (!transientSignal && !partialDown && hadRaw) {
                // All filtered out but no transient signals → additional retries rarely help.
                log.warn("⛔ [WebSearch] Stop retrying: filtered-out without transient signals. queryHash12={} queryLength={}",
                        SafeRedactor.hash12(query), query == null ? 0 : query.length());
                break;
            }
            if (!transientSignal && !partialDown && !hadRaw) {
                // Pure empty without transient signals → treat as "no results" and stop.
                log.warn("⛔ [WebSearch] Stop retrying: empty without transient signals. queryHash12={} queryLength={}",
                        SafeRedactor.hash12(query), query == null ? 0 : query.length());
                break;
            }

            long backoffMs = baseBackoffMs * (1L << Math.min(4, attempt - 1));
            backoffMs = Math.min(maxBackoffMs, backoffMs);

            long remain = deadlineMs - System.currentTimeMillis();
            if (remain <= 0) {
                break;
            }
            // 최소 유효 호출 시간: backoff 뒤 남는 예산이 이보다 적으면 sleep 없이 종료한다.
            final long minUsefulAttemptMs = 300L;
            if (remain - backoffMs < minUsefulAttemptMs) {
                log.debug("[WebSearchRetriever] fail-soft stage={} remainMs={} backoffMs={}",
                        "retry.skipNoBudget", remain, backoffMs);
                break;
            }
            backoffMs = Math.min(backoffMs, remain);

            try {
                Thread.sleep(backoffMs);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                log.debug("[WebSearchRetriever] fail-soft stage={}", "retry.sleepInterrupted");
                break;
            }
        }

        log.error("❌ [WebSearch] All {} attempts failed or produced no valid results for queryHash12={} queryLength={}. Returning empty.",
                attempts, SafeRedactor.hash12(query), query == null ? 0 : query.length());
        return java.util.Collections.emptyList();
    }

    // ── URL/source 메타 보존을 위한 URL 파서(Null-safe + 정규화)
    /** A bounded, first-party fact lookup for ordinary scoped entity questions. */
    public java.util.Optional<EvidenceAnswerComposer.SupportedExcerpt> scopedPublisherCharacterFacts(
            String query, List<com.example.lms.dto.RagEvidenceMetadata> candidates) {
        var entity = com.example.lms.util.QueryTypeHeuristics.scopedEntityQuestion(query);
        if (entity == null || !"원신".equals(entity.scope()) || pageScraper == null || privacySearchBlocked())
            return java.util.Optional.empty();
        var urls = new java.util.LinkedHashSet<String>();
        for (var candidate : candidates) {
            if (candidate == null || !"WEB".equals(candidate.kind()) || candidate.attachment() != null) continue;
            String url = PageContentScraper.canonicalGenshinNewsUrl(candidate.source());
            if (url != null) urls.add(url);
        }
        var budget = TimeBudgetContext.get();
        long wait = TimeBudgetContext.capOptionalWaitMillis(3_500, 5_000);
        if (wait < 100) return java.util.Optional.empty();
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(wait);
        var checked = new java.util.HashSet<String>();
        var passage = firstPublisherCharacterFacts(entity.name(), urls, candidates, checked, deadline, 2);
        if (passage.isPresent() || webSearchProvider == null || hasTerminalProviderReceipt()
                || publisherLookupMillis(budget, deadline) < 500) return passage;
        TimeBudget prior = TimeBudgetContext.scopedBudget();
        Object priorReserve = TraceStore.get("web.answerReserveMs");
        try {
            String searchQuery = entity.searchTerms() + " 신규 캐릭터 무기 site:genshin.hoyoverse.com/ko/news/detail";
            long remaining = publisherLookupMillis(budget, deadline);
            TimeBudgetContext.set(budget == null ? new TimeBudget(remaining) : budget.cappedTo(remaining));
            // The lookup deadline already excludes the answer reserve.
            TraceStore.putInternal("web.answerReserveMs", 0L);
            var results = webSearchProvider.search(searchQuery, 4);
            urls.clear();
            if (results != null) for (String result : results) {
                String url = PageContentScraper.canonicalGenshinNewsUrl(extractUrl(result));
                if (url != null) urls.add(url);
            }
            return firstPublisherCharacterFacts(entity.name(), urls, candidates, checked, deadline, 4);
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            TraceStore.put("web.publisherCharacter.outcome", "search_unavailable");
            return java.util.Optional.empty();
        } finally {
            TraceStore.putInternal("web.answerReserveMs", priorReserve);
            if (prior == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(prior);
        }
    }

    private java.util.Optional<EvidenceAnswerComposer.SupportedExcerpt> firstPublisherCharacterFacts(
            String name, java.util.Set<String> urls, List<com.example.lms.dto.RagEvidenceMetadata> candidates,
            java.util.Set<String> checked, long deadline, int limit) {
        var budget = TimeBudgetContext.get();
        for (String url : urls) {
            long remaining = publisherLookupMillis(budget, deadline);
            if (remaining < 100 || checked.size() >= limit) break;
            if (!checked.add(url)) continue;
            String facts = pageScraper.fetchGenshinCharacterFacts(url, name, (int) Math.min(remaining, 1_200));
            if (facts == null) continue;
            var citation = candidates.stream()
                    .filter(item -> item != null && "WEB".equals(item.kind()) && item.attachment() == null
                            && url.equals(item.source()) && item.marker() != null && item.marker().matches("W[1-9][0-9]{0,3}"))
                    .findFirst().orElseGet(() -> new com.example.lms.dto.RagEvidenceMetadata(
                            "W1", "WEB", "원신 공식 업데이트", url, null, null, null, 1, null, null));
            String excerpt = facts + "\n\n[" + citation.marker() + "](" + citation.source() + ")";
            return java.util.Optional.of(new EvidenceAnswerComposer.SupportedExcerpt(excerpt, List.of(citation), excerpt));
        }
        return java.util.Optional.empty();
    }

    private static long publisherLookupMillis(TimeBudget budget, long deadline) {
        long local = java.util.concurrent.TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
        return budget == null ? local : budget.cancelled() ? 0 : Math.min(local, budget.remainingMillis());
    }

    private boolean privacySearchBlocked() {
        var guard = GuardContextHolder.get();
        return blockWebSearch || (guard != null && (guard.planBool("privacy.boundary.block-web-search", false)
                || (guard.isSensitiveTopic() && (blockWebSearchOnSensitive
                || guard.planBool("privacy.boundary.block-web-search-on-sensitive", false)))));
    }

    private static String extractUrl(String text) {
        if (text == null)
            return null;
        String declaredSource = HtmlTextUtil.extractSearchSourceUrl(text);
        if (declaredSource != null) {
            return declaredSource;
        }
        try {
            int a = text.indexOf("href=\"");
            if (a >= 0) {
                int s = a + 6, e = text.indexOf('"', s);
                if (e > s) {
                    return HtmlTextUtil.normalizeUrl(text.substring(s, e));
                }
            }
        } catch (Exception ignore) {
            WebSearchRetrieverTraceSuppressions.trace("extractUrl.href", ignore);
            log.debug("[WebSearchRetriever] fail-soft stage={}", "extractUrl.href");
        }
        try {
            int http = text.indexOf("http");
            if (http >= 0) {
                int sp = text.indexOf(' ', http);
                String raw = sp > http ? text.substring(http, sp) : text.substring(http);
                return sanitizeUrl(raw);
            }
        } catch (Exception ignore) {
            WebSearchRetrieverTraceSuppressions.trace("extractUrl.http", ignore);
            log.debug("[WebSearchRetriever] fail-soft stage={}", "extractUrl.http");
        }
        return null;
    }

    /** Trim common trailing punctuation and normalize scheme/quotes. */
    private static String sanitizeUrl(String raw) {
        if (raw == null) {
            return null;
        }
        String u = raw.trim();
        if (u.isEmpty()) {
            return u;
        }
        // Strip common trailing punctuation/brackets that often leak from snippets/log formatting
        while (!u.isEmpty()) {
            char last = u.charAt(u.length() - 1);
            if (last == ')' || last == ']' || last == ',' || last == '.' || last == ';' || last == '"' || last == '\'') {
                u = u.substring(0, u.length() - 1).trim();
                continue;
            }
            break;
        }
        return HtmlTextUtil.normalizeUrl(u);
    }

    private static final Pattern JAVA_RECORD_CHAPTER = Pattern.compile("/javase/specs/jls/se([0-9]{1,3})/html/jls-8\\.html");

    /** Reads the named Java Language Specification rule at its publisher. */
    public Content fetchNamedJavaChapter(com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource source,
            boolean compactConstructor, int timeoutMs, List<Content> observedDocuments) {
        if (source == null || !"docs.oracle.com".equals(source.host()) || source.sections() || !compactConstructor
                || pageScraper == null || timeoutMs < 1_000) return null;
        var edition = JAVA_RECORD_CHAPTER.matcher(source.path());
        if (!edition.matches()) return null;
        if (privacySearchBlocked()) {
            TraceStore.put("webSearch.namedOfficialChapterFetch", "privacy_blocked");
            return null;
        }
        Content indexed = observedDocuments == null ? null : observedDocuments.stream()
                .filter(java.util.Objects::nonNull)
                .filter(doc -> source.matches(RagEvidenceAttributionService.publicContentSourceUrl(doc)))
                .findFirst().orElse(null);
        if (indexed != null && "official_document".equals(indexed.textSegment().metadata().getString("provider"))
                && !PageContentScraper.compactConstructorAssignmentRestriction(indexed.textSegment().text()).isBlank()) {
            return null;
        }
        // One bounded read per answer, whether retrieval reaches this via prefetch or the regular retriever.
        if (TraceStore.putIfAbsent("webSearch.namedOfficialChapterFetch", "attempted") != null) return null;
        String url = "https://" + source.host() + source.path();
        String body = pageScraper.fetchEvidenceSectionText(url, timeoutMs);
        String passage = PageContentScraper.compactConstructorAssignmentRestriction(body);
        TraceStore.put("webSearch.namedOfficialChapterFetch", body == null ? "page_unavailable"
                : passage.isBlank() ? "section_missing" : "section_bound");
        if (passage.isBlank()) return null;
        String title = "Chapter 8. Classes";
        String excerpt = "Title: Java SE " + edition.group(1) + " Language Specification - " + title + "\n" + passage;
        return toWebContent(excerpt, url, "official_document", title);
    }

    private static final Pattern JEP_VALIDATION_REQUEST = Pattern.compile("(?iu)validat|normali[sz]|검증|정규화");
    private static final Pattern JEP_PARAMETER_VALIDATION = Pattern.compile(
            "(?i)\\bThe compact form helps developers focus on validating and normalizing parameters[^.\\n]{0,120}\\.");
    private static final Pattern JEP_ASSIGNMENT_TIMING = Pattern.compile(
            "(?i)\\bIn such a compact canonical constructor[^\\n]{0,260}?\\bare automatically assigned\\b"
                    + "[^\\n]{0,150}?\\bat the end of the constructor\\.");

    private static final Pattern VERSIONED_ANNOUNCEMENT = Pattern.compile(
            "(?i)^(.+?)[-_](\\d{1,5})[._-](\\d{1,5})(?:[._-](\\d{1,5}))?[-_]is[-_]now[-_]available/?$");
    public static final String RELEASE_FEATURE_ORIGIN_OUTCOME = "chat.citableAlias.releaseFeatureOriginOutcome";

    private record ReleaseFeatureOrigin(Content document, String url, String body, String trailer, String title) { }

    public Content supplementAdmittedReleaseNotes(String question, List<Content> documents, List<Content> indexedCandidates,
            Set<String> admittedUrls, long timeoutMs) {
        TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "no_eligible_release");
        if (privacySearchBlocked() || admittedUrls.isEmpty()) return null;
        ReleaseFeatureOrigin selected = null;
        for (Content document : documents) {
            String url = RagEvidenceAttributionService.publicContentSourceUrl(document);
            if (url == null || !url.startsWith("https://") || !admittedUrls.contains(url)) continue;
            var segment = document.textSegment();
            var metadata = segment.metadata();
            String title = java.util.Objects.toString(metadata.getString("title"), "");
            if (title.isBlank()) {
                String firstLine = segment.text().stripLeading().lines().findFirst().orElse("");
                title = firstLine.startsWith("Title: ") ? HtmlTextUtil.stripAndCollapse(firstLine.substring(7))
                        : java.util.Objects.toString(HtmlTextUtil.extractSearchSourceTitle(segment.text()), "");
            }
            if (!ReleaseFeaturePassage.isReleaseDocument(title) && !ReleaseFeaturePassage.isReleaseDocument(url)) continue;
            if (title.isBlank()) {
                String path = java.net.URI.create(url).getPath().replaceFirst("/$", "");
                String slug = path.substring(path.lastIndexOf('/') + 1);
                if (ReleaseFeaturePassage.isReleaseDocument(slug) && slug.matches(".*\\d[._-]\\d.*")) {
                    title = slug.replace('-', ' ');
                }
            }
            if (List.of("codexAdopted", "openaiAdopted", "sameUrlConflict", "corroborated").stream()
                    .anyMatch(key -> "true".equals(metadata.getString(key)))) {
                TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "reconciled_source_preserved");
                continue;
            }
            var sourceProfile = authorityScorer == null ? null : authorityScorer.knownSourceCredibility(url).orElse(null);
            if (sourceProfile == RerankSourceCredibility.UNVERIFIED || sourceProfile == RerankSourceCredibility.COMMUNITY) {
                TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "source_profile_rejected");
                continue;
            }
            if (comparisonSourceAnalyzer != null) {
                var credibility = comparisonSourceAnalyzer.analyze("", segment.text() + "\n" + url);
                boolean community = credibility == SourceCredibility.COMMUNITY
                        && (authorityScorer == null || sourceProfile != null);
                if (community || credibility == SourceCredibility.FAN_MADE_SPECULATION
                        || credibility == SourceCredibility.CONFLICTING) {
                    TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "source_profile_rejected");
                    continue;
                }
            }
            String trailer = "\n\n[출처] " + url;
            String original = segment.text().strip();
            if (original.endsWith(trailer)) original = original.substring(0, original.length() - trailer.length());
            // Both consumers retain the complete appended sentence in their existing tail clips.
            if (original.length() > 8_000 || trailer.length() > 350 || title.isBlank()) continue;
            if (!ReleaseFeaturePassage.select(original, null).isEmpty()) {
                TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "existing_feature_passage");
                continue;
            }
            if (selected == null || newerAnnouncementInSameSeries(url, selected.url())) {
                selected = new ReleaseFeatureOrigin(document, url, original, trailer, title);
            }
        }
        if (selected == null) return null;
        Content indexed = retainIndexedReleasePassage(selected, indexedCandidates);
        if (indexed != null) return indexed;
        if (timeoutMs < 1_000) return releaseFeatureOriginSkip("deadline_reserve");
        var scope = webSearchProvider == null ? null : focusedReleaseIndexScope(selected.url());
        if (scope != null) return lookupReleaseIndex(question, selected, scope, timeoutMs);
        if (pageScraper == null) return null;
        if ("HttpStatusException".equals(TraceStore.get("web.pageScraper.fetchText.errorType"))
                && SafeRedactor.hash12(selected.url()).equals(TraceStore.get("web.pageScraper.fetchText.urlHash12"))) {
            return releaseFeatureOriginSkip("access_stopped");
        }
        return readReleaseFeature(selected, selected.body(), false, Math.min(2_500L, timeoutMs));
    }

    private record ReleaseIndexScope(String query, String documentationSlug, String documentationTitle) { }

    private static ReleaseIndexScope focusedReleaseIndexScope(String url) {
        var locator = java.net.URI.create(url);
        var release = VERSIONED_ANNOUNCEMENT.matcher(locator.getPath());
        if (!release.matches() || locator.getHost() == null) return null;
        String pathPrefix = release.group(1);
        String product = pathPrefix.substring(pathPrefix.lastIndexOf('/') + 1);
        if (product.length() > 72 || !product.matches("[\\p{L}\\p{N}]+(?:[-_][\\p{L}\\p{N}]+)*")) return null;
        String version = release.group(2) + "." + release.group(3);
        if (release.group(4) != null) version += "." + release.group(4);
        String documentationHost = DomainProfileLoader.reviewedReleaseDocumentationHost(locator);
        String site = documentationHost.isEmpty() ? "" : "site:" + documentationHost + " ";
        String versionedProduct = product.replace('-', ' ').replace('_', ' ') + " " + version;
        String query = site + "\"" + versionedProduct + "\" official release notes new features";
        String slug = product.replace('_', '-').toLowerCase(java.util.Locale.ROOT) + "-"
                + version.replace('.', '-') + "-release-notes";
        return new ReleaseIndexScope(query, slug, versionedProduct + " release notes");
    }

    private Content lookupReleaseIndex(String question, ReleaseFeatureOrigin origin, ReleaseIndexScope scope, long timeoutMs) {
        if (hasTerminalProviderReceipt()) return releaseFeatureOriginSkip("terminal_provider_receipt");
        var budget = SelfAskSearchBudget.current();
        if (budget == null || !budget.tryDistinctExpansion(question, scope.query())) {
            return releaseFeatureOriginSkip("indexed_lookup_budget");
        }
        var previous = TimeBudgetContext.scopedBudget();
        var current = TimeBudgetContext.get();
        var lookupBudget = current == null ? new TimeBudget(timeoutMs) : current.cappedTo(timeoutMs);
        Object answerReserve = TraceStore.get("web.answerReserveMs");
        try {
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            com.example.lms.service.chat.ChatRunExecutionContext.reportRagStage(
                    "search_expansion_started", "checking indexed release feature details");
            TimeBudgetContext.set(lookupBudget);
            TraceStore.putInternal("web.answerReserveMs", 0L);
            var hits = webSearchProvider.search(scope.query(), 5);
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            boolean hasHits = hits != null && !hits.isEmpty();
            boolean matchedLocator = false;
            ReleaseFeatureOrigin documentToRead = null;
            for (String hit : hasHits ? hits : List.<String>of()) {
                String locator = declaredSearchResultUrl(hit);
                boolean sameSource = origin.url().equals(locator);
                if (!sameSource && !separateReleaseDocument(origin.url(), locator, scope.documentationSlug())) continue;
                matchedLocator = true;
                String excerpt = HtmlTextUtil.afterAnchor(hit);
                String sentence = ReleaseFeaturePassage.select(HtmlTextUtil.stripAndCollapse(excerpt), origin.body());
                if (!sameSource) {
                    String title = HtmlTextUtil.extractSearchSourceTitle(hit);
                    if (title == null || title.isBlank()) continue;
                    title = title.split("\\s+[|–]\\s+", 2)[0];
                    if (!sentence.isEmpty()) {
                        TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "indexed_lookup_document");
                        return toWebContent("Title: " + title + "\n\n" + sentence + "\n\n[출처] " + locator,
                                locator, webSearchProvider.getName(), title);
                    }
                    if (documentToRead == null && pageScraper != null) {
                        documentToRead = indexedReleaseOrigin(locator, title, excerpt);
                    }
                    continue;
                }
                if (sentence.isEmpty() || origin.body().contains(sentence)) continue;
                Content result = extendReleasePassage(origin, sentence, origin.document().textSegment().metadata().getString("provider"));
                if (result != null) {
                    TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "indexed_lookup_bound");
                    return result;
                }
            }
            if (documentToRead != null) {
                long remaining = Math.min(2_500L, lookupBudget.remainingMillis());
                if (remaining < 1_000L) return releaseFeatureOriginSkip("indexed_document_read_deadline");
                Content confirmed = readReleaseFeature(documentToRead, origin.body(), true, remaining);
                if (confirmed != null) TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "indexed_document_read_bound");
                return confirmed;
            }
            String canonical = DomainProfileLoader.reviewedReleaseDocumentationLocator(
                    java.net.URI.create(origin.url()), scope.documentationSlug());
            if (pageScraper != null && separateReleaseDocument(origin.url(), canonical, scope.documentationSlug())) {
                long remaining = Math.min(8_000L, lookupBudget.remainingMillis());
                if (remaining < 1_000L) return releaseFeatureOriginSkip("publisher_document_read_deadline");
                String title = scope.documentationTitle();
                String trailer = "\n\n[출처] " + canonical;
                var target = new ReleaseFeatureOrigin(toWebContent("Title: " + title + trailer,
                        canonical, "official_document", title), canonical, "", trailer, title);
                Content confirmed = readReleaseFeature(target, origin.body(), true, remaining);
                if (confirmed != null) TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "publisher_document_read_bound");
                return confirmed;
            }
            return releaseFeatureOriginSkip(!hasHits ? "indexed_lookup_no_results"
                    : matchedLocator ? "indexed_lookup_no_passage" : "indexed_lookup_no_locator");
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            return releaseFeatureOriginSkip("indexed_lookup_unavailable");
        } finally {
            TraceStore.putInternal("web.answerReserveMs", answerReserve);
            if (previous == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previous);
        }
    }

    private ReleaseFeatureOrigin indexedReleaseOrigin(String locator, String title, String excerpt) {
        var indexedText = RagEvidenceAttributionService.stripEvidenceDirectives(excerpt).lines()
                .map(HtmlTextUtil::stripAndCollapse)
                .filter(line -> !line.isBlank() && !line.equalsIgnoreCase(title) && !line.matches("(?iu)^(title|url):.*"))
                .collect(java.util.stream.Collectors.joining(" "));
        if (indexedText.isBlank() || indexedText.length() > 8_000) return null;
        String body = "Title: " + title + "\n" + indexedText;
        String trailer = "\n\n[출처] " + locator;
        return new ReleaseFeatureOrigin(toWebContent(body + trailer, locator, webSearchProvider.getName(), title),
                locator, body, trailer, title);
    }

    private boolean separateReleaseDocument(String origin, String locator, String documentationSlug) {
        if (locator == null || !locator.startsWith("https://")) return false;
        var uri = java.net.URI.create(locator);
        if (uri.getHost() == null || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                || (uri.getPort() != -1 && uri.getPort() != 443)) return false;
        String rawPath = uri.getRawPath();
        if (!rawPath.matches("[A-Za-z0-9/._-]+") || !rawPath.equals(uri.normalize().getRawPath())) return false;
        String path = rawPath.toLowerCase(java.util.Locale.ROOT).replaceFirst("/$", "")
                .replace('.', '-').replace('_', '-');
        if (!path.endsWith("/" + documentationSlug)
                || !path.matches(".*/(?:docs|documentation|manual|reference)/.*")) return false;
        var announcement = java.net.URI.create(origin);
        if (!uri.getHost().equalsIgnoreCase(announcement.getHost())
                && !DomainProfileLoader.isReviewedReleaseDocumentation(announcement, uri)) return false;
        var profile = authorityScorer == null ? null : authorityScorer.knownSourceCredibility(locator).orElse(null);
        return profile != RerankSourceCredibility.UNVERIFIED && profile != RerankSourceCredibility.COMMUNITY;
    }

    private Content retainIndexedReleasePassage(ReleaseFeatureOrigin origin, List<Content> indexedCandidates) {
        for (var candidate : indexedCandidates) {
            if (!origin.url().equals(RagEvidenceAttributionService.publicContentSourceUrl(candidate))) continue;
            var segment = candidate.textSegment();
            if ("true".equals(segment.metadata().getString("sameUrlConflict"))) continue;
            String sentence = ReleaseFeaturePassage.select(segment.text(), origin.body());
            if (sentence.isEmpty() || origin.body().contains(sentence)) continue;
            Content result = extendReleasePassage(origin, sentence, segment.metadata().getString("provider"));
            if (result != null) {
                TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, "indexed_passage");
                return result;
            }
        }
        return null;
    }

    private static boolean newerAnnouncementInSameSeries(String candidate, String selected) {
        var candidateUri = java.net.URI.create(candidate);
        var selectedUri = java.net.URI.create(selected);
        if (!java.util.Objects.equals(candidateUri.getAuthority(), selectedUri.getAuthority())) return false;
        var candidateRelease = VERSIONED_ANNOUNCEMENT.matcher(candidateUri.getPath());
        var selectedRelease = VERSIONED_ANNOUNCEMENT.matcher(selectedUri.getPath());
        if (!candidateRelease.matches() || !selectedRelease.matches()
                || !candidateRelease.group(1).equals(selectedRelease.group(1))) return false;
        for (int part = 2; part <= 4; part++) {
            int left = Integer.parseInt(java.util.Objects.toString(candidateRelease.group(part), "0"));
            int right = Integer.parseInt(java.util.Objects.toString(selectedRelease.group(part), "0"));
            if (left != right) return left > right;
        }
        return false;
    }

    private Content readReleaseFeature(ReleaseFeatureOrigin source, String topicContext, boolean documentation,
            long timeoutMs) {
        var previous = TimeBudgetContext.scopedBudget();
        var current = TimeBudgetContext.get();
        TimeBudgetContext.set(current == null ? new TimeBudget(timeoutMs) : current.cappedTo(timeoutMs));
        try {
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            var page = pageScraper.fetchEvidencePage(source.url(), (int) timeoutMs, documentation);
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            if (page == null) return releaseFeatureOriginSkip("origin_unavailable");
            if (page.stopAfterAccessFailure()) return releaseFeatureOriginSkip("access_stopped");
            if (page.text() == null || page.text().isBlank()) return releaseFeatureOriginSkip("origin_unavailable");
            String heading = java.util.Arrays.stream(source.title().split("\\s+[|–-]\\s+", 2)[0]
                    .split("[^\\p{L}\\p{N}]+"))
                    .filter(word -> !word.isBlank()).map(Pattern::quote)
                    .collect(java.util.stream.Collectors.joining("[^\\p{L}\\p{N}]+"));
            if (heading.isEmpty()) return releaseFeatureOriginSkip("heading_mismatch");
            var headingPattern = Pattern.compile(heading, Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
            var headingMatch = headingPattern.matcher(page.text());
            int passageStart = 0;
            if (headingMatch.find() && headingMatch.start() <= 3_200) {
                passageStart = headingMatch.start();
            } else {
                // The verified document heading can be outside the extracted semantic body.
                if (!documentation || page.documentTitle() == null) return releaseFeatureOriginSkip("heading_mismatch");
                headingMatch = headingPattern.matcher(page.documentTitle());
                if (!headingMatch.lookingAt()) return releaseFeatureOriginSkip("heading_mismatch");
            }
            String sentence = ReleaseFeaturePassage.select(page.text().substring(passageStart), topicContext);
            if (sentence.isEmpty() || source.body().contains(sentence)) return releaseFeatureOriginSkip("no_feature_passage");
            if (source.body().isEmpty()) {
                return toWebContent("Title: " + headingMatch.group() + "\n\n" + sentence + source.trailer(),
                        source.url(), "official_document", headingMatch.group());
            }
            return extendReleasePassage(new ReleaseFeatureOrigin(source.document(), source.url(), source.body(),
                    source.trailer(), headingMatch.group()), sentence, source.document().textSegment().metadata().getString("provider"));
        } finally {
            if (previous == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previous);
        }
    }

    private static Content releaseFeatureOriginSkip(String reason) {
        TraceStore.put(RELEASE_FEATURE_ORIGIN_OUTCOME, reason);
        return null;
    }

    private Content extendReleasePassage(ReleaseFeatureOrigin origin, String sentence, String provider) {
        String extended = origin.body() + "\n\n" + sentence;
        var proof = SameUrlEvidenceReconciler.EvidenceProof.none();
        if (!SameUrlEvidenceReconciler.extendsSameUrlBody(
                new SameUrlEvidenceReconciler.EvidenceEntry(origin.body(), origin.url(), proof),
                new SameUrlEvidenceReconciler.EvidenceEntry(extended, origin.url(), proof))) {
            return releaseFeatureOriginSkip("original_passage_preserved");
        }
        return toWebContent(extended + origin.trailer(), origin.url(), provider, origin.title());
    }

    /**
     * Fill a gap in the indexed JEP excerpt using a second passage from the same admitted document.
     * Keep the complete clauses together for both the generation prompt and the claim verifier.
     */
    public Content supplementNamedJepPassage(String question, List<Content> documents, long timeoutMs) {
        var source = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(question);
        if (source == null || !"openjdk.org".equals(source.host()) || !"/jeps/395".equals(source.path())
                || !com.example.lms.util.QueryTypeHeuristics.compactRecordConstructorQuestion(question)
                || !JEP_VALIDATION_REQUEST.matcher(question).find()
                || documents == null || documents.isEmpty() || webSearchProvider == null || timeoutMs < 1_000
                || privacySearchBlocked() || hasTerminalProviderReceipt()) return null;
        Content primary = documents.stream().filter(java.util.Objects::nonNull)
                .filter(doc -> source.matches(RagEvidenceAttributionService.publicContentSourceUrl(doc)))
                .findFirst().orElse(null);
        if (primary == null) return null;

        String url = RagEvidenceAttributionService.publicContentSourceUrl(primary);
        if (!url.equals(declaredSearchResultUrl(primary.textSegment().text()))) return null;
        String original = HtmlTextUtil.stripAndCollapse(primary.textSegment().text());
        String validation = foundPassage(original, JEP_PARAMETER_VALIDATION);
        String timing = foundPassage(original, JEP_ASSIGNMENT_TIMING);
        if (validation.isBlank() == timing.isBlank()) return null;

        if (TraceStore.putIfAbsent("webSearch.namedOfficialPassageSupplement", "considered") != null) return null;
        String facet = validation.isBlank()
                ? "\"the compact form helps developers focus\" \"validating and normalizing parameters\""
                : "\"the private fields corresponding to record components\" \"at the end of the constructor\"";
        String lookup = "site:openjdk.org/jeps/395 " + facet;
        SelfAskSearchBudget searchBudget = SelfAskSearchBudget.current();
        if (searchBudget != null && (!searchBudget.allowExpansion("evidence-gap") || !searchBudget.tryQuery(lookup))) {
            TraceStore.put("webSearch.namedOfficialPassageSupplement", "budget_blocked");
            return null;
        }

        TimeBudget previous = TimeBudgetContext.scopedBudget();
        TimeBudget current = TimeBudgetContext.get();
        Object answerReserve = TraceStore.get("web.answerReserveMs");
        Pattern missing = validation.isBlank() ? JEP_PARAMETER_VALIDATION : JEP_ASSIGNMENT_TIMING;
        try {
            TimeBudgetContext.set(current == null ? new TimeBudget(timeoutMs) : current.cappedTo(timeoutMs));
            TraceStore.putInternal("web.answerReserveMs", 0L);
            var hits = webSearchProvider.search(lookup, 4);
            String complement = hits == null ? "" : hits.stream().filter(hit -> url.equals(declaredSearchResultUrl(hit)))
                    .map(hit -> foundPassage(HtmlTextUtil.stripAndCollapse(hit), missing))
                    .filter(passage -> !passage.isBlank()).findFirst().orElse("");
            TraceStore.put("webSearch.namedOfficialPassageSupplement", complement.isBlank() ? "passage_missing" : "bound");
            if (complement.isBlank()) return null;
            String body = validation.isBlank() ? complement + "\n" + timing : validation + "\n" + complement;
            var metadata = primary.textSegment().metadata();
            String title = metadata.getString("title");
            if (title == null || title.isBlank()) title = HtmlTextUtil.extractSearchSourceTitle(primary.textSegment().text());
            // The coverage gate reads passage text. Preserve the declared title across excerpt assembly.
            if (title != null && !title.isBlank()) body = "Title: " + HtmlTextUtil.stripAndCollapse(title) + "\n" + body;
            return toWebContent(body + "\n\n[출처] " + url, url, metadata.getString("provider"), title);
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            TraceStore.put("webSearch.namedOfficialPassageSupplement", "search_unavailable");
            return null;
        } finally {
            TraceStore.putInternal("web.answerReserveMs", answerReserve);
            if (previous == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previous);
        }
    }

    private static String foundPassage(String text, Pattern pattern) {
        var match = pattern.matcher(text);
        while (match.find()) {
            String passage = match.group();
            if (!passage.contains("...") && !passage.contains("…")) return passage;
        }
        return "";
    }

    private static String declaredSearchResultUrl(String hit) {
        if (hit != null && hit.stripLeading().startsWith("- <a href=\"")) {
            return HtmlTextUtil.normalizeUrl(HtmlTextUtil.extractFirstHref(hit.stripLeading()));
        }
        return HtmlTextUtil.extractSearchSourceUrl(hit);
    }

    /** Builds source-preserving content for provider and publisher passages. */
    private Content toWebContent(String text, String url, String providerName, String title) {
        return toWebContent(text, url, providerName, title, HybridWebSearchProvider.exaPublicationTime(text, url));
    }

    private Content toWebContent(String text, String url, String providerName, String title,
                                 java.time.Instant publishedAt) {
        String t = (text == null) ? "" : text;
        String u = HtmlTextUtil.normalizeUrl(url);
        if (u == null || u.isBlank()) {
            // fail-soft: recover from the text itself (e.g., "URL: https://..." or "[출처] https://...")
            u = extractUrl(t);
        }

        java.util.Map<String, Object> meta = new java.util.LinkedHashMap<>();
        if (u != null && !u.isBlank()) {
            meta.put("url", u);
            // keep legacy key used by parts of the pipeline as "url alternative"
            meta.put("source", u);
        }
        if (providerName != null && !providerName.isBlank()) {
            meta.put("provider", providerName);
        }
        if (title != null && !title.isBlank()) {
            meta.put("title", com.example.lms.prompt.StandardPromptBuilder.truncate(title, 160));
        }

        if (meta.isEmpty()) {
            return Content.from(t);
        }
        String contentVersion = SameUrlEvidenceReconciler.contentVersionHash(t);
        meta.put("contentVersion", contentVersion);
        meta.put("sourceRevision", contentVersion);
        String canonUrl = UrlCanonicalKey.of(u);
        if (canonUrl.startsWith("url:")) {
            annotateReconciliation(meta, canonUrl, contentVersion, providerName);
        }
        if (HybridWebSearchProvider.isAdoptedOpenAiSnippet(t, u)) {
            meta.put("openaiAdopted", "true");
            meta.put("provider", "openai");
        }
        if (publishedAt != null) {
            meta.put("publishedAt", publishedAt.toString());
            meta.put("provider", "exa");
            t = "Article publication time (Exa, UTC): " + publishedAt + "\n" + t;
        }
        return Content.from(TextSegment.from(t, Metadata.from(meta)));
    }

    private static void annotateReconciliation(java.util.Map<String, Object> meta, String canonUrl,
                                               String contentVersion, String providerName) {
        String prefix = canonUrl + "#";
        String contentKey = prefix + contentVersion;
        Set<?> adopted = reconciliationKeys("web.codex.adoptedContentKeys");
        if (adopted.contains(contentKey)) {
            meta.put("codexAdopted", "true");
            if (providerName == null || providerName.isBlank() || "web".equalsIgnoreCase(providerName)
                    || providerName.toLowerCase(java.util.Locale.ROOT).startsWith("hybrid")) {
                meta.put("provider", "codex_auth");
            }
            Object count = TraceStore.get("web.reconcile.updatedSlotCount");
            Set<?> legacy = reconciliationKeys("web.legacy.adoptedContentKeys");
            if (count instanceof Number updated && updated.longValue() > 0
                    && (updated.longValue() == adopted.size()
                            || legacy.stream().anyMatch(key -> key instanceof String value
                                    && value.startsWith(prefix) && !value.equals(contentKey)))) {
                meta.put("sameUrlUpdated", "true");
            }
        }
        if (reconciliationKeys("web.codex.corroboratedContentKeys").contains(contentKey)) {
            meta.put("corroborated", "true");
        }
        Set<?> conflicts = reconciliationKeys("web.reconcile.conflictContentKeys");
        if (conflicts.contains(contentKey)
                || conflicts.stream().anyMatch(key -> key instanceof String value && value.startsWith(prefix))) {
            meta.put("sameUrlConflict", "true");
        }
    }

    private static Set<?> reconciliationKeys(String key) {
        return TraceStore.get(key) instanceof Set<?> values ? values : Set.of();
    }

    private static java.util.List<String> extractSiteFilters(String query) {
        if (query == null || query.isBlank()) {
            return java.util.Collections.emptyList();
        }
        java.util.regex.Matcher m = SITE_FILTER.matcher(query);
        java.util.LinkedHashSet<String> out = new java.util.LinkedHashSet<>();
        while (m.find()) {
            String raw = m.group(1);
            String norm = normalizeSiteToken(raw);
            if (norm != null && !norm.isBlank()) {
                out.add(norm);
            }
        }
        return new java.util.ArrayList<>(out);
    }

    /**
     * Canonicalizes a query into a "base" form by stripping site: filters and the
     * OR tokens that
     * only exist to join those site filters. This allows us to match:
     *
     * <ul>
     * <li>{@code "foo"}</li>
     * <li>{@code "foo site:example.com"}</li>
     * <li>{@code "foo (site:example.com OR site:example.org)"}</li>
     * </ul>
     */
    private static String canonicalBaseQuery(String query) {
        if (query == null) {
            return "";
        }
        String q = query.trim();
        if (q.isEmpty()) {
            return "";
        }

        // Token-based approach: remove site:* tokens and remove OR tokens only when
        // they are
        // directly adjacent to site tokens (so we don't accidentally drop legitimate
        // query terms).
        String[] parts = q.split("\\s+");
        boolean[] isSite = new boolean[parts.length];
        String[] core = new String[parts.length];

        for (int i = 0; i < parts.length; i++) {
            String t = parts[i];
            if (t == null) {
                core[i] = "";
                isSite[i] = false;
                continue;
            }
            String c = t;
            // strip leading/trailing parentheses to normalize tokens like "(site:..." /
            // "... )"
            while (c.startsWith("("))
                c = c.substring(1);
            while (c.endsWith(")"))
                c = c.substring(0, c.length() - 1);
            core[i] = c;
            isSite[i] = c.toLowerCase(java.util.Locale.ROOT).startsWith("site:");
        }

        java.util.ArrayList<String> keep = new java.util.ArrayList<>();
        for (int i = 0; i < core.length; i++) {
            String tok = core[i];
            if (tok == null || tok.isBlank())
                continue;
            if (isSite[i])
                continue;
            if (tok.equalsIgnoreCase("OR")
                    && ((i > 0 && isSite[i - 1]) || (i + 1 < isSite.length && isSite[i + 1]))) {
                continue;
            }
            keep.add(tok);
        }

        return String.join(" ", keep).trim();
    }

    private static String canonicalQueryIdentity(String query) {
        return canonicalBaseQuery(normalize(query))
                .replaceAll("\\s+", " ")
                .trim()
                .toLowerCase(java.util.Locale.ROOT);
    }

    private static boolean isPreparedWorkflowBranch(java.util.Map<String, Object> meta, String requestedQuery) {
        if (meta == null || requestedQuery == null || requestedQuery.isBlank()) return false;
        String currentHash = com.example.lms.util.HashUtil.sha256(requestedQuery.trim());
        if (currentHash == null || currentHash.isBlank()) return false;
        Object singular = meta.get("web.chatWorkflowPreparedQueryHash");
        if (currentHash.equals(String.valueOf(singular))) return true;
        Object plural = meta.get("web.chatWorkflowPreparedQueryHashes");
        if (plural instanceof Iterable<?> iterable) {
            for (Object item : iterable) if (currentHash.equals(String.valueOf(item))) return true;
        }
        return false;
    }

    public static boolean matchesPrefetchQueryIdentity(String prefetchedQuery, String requestedQuery) {
        String prefetchedBase = canonicalQueryIdentity(prefetchedQuery);
        String requestedBase = canonicalQueryIdentity(requestedQuery);
        return !prefetchedBase.isBlank()
                && prefetchedBase.equals(requestedBase)
                && canonicalScopeValues(extractSiteFilters(prefetchedQuery))
                        .equals(canonicalScopeValues(extractSiteFilters(requestedQuery)));
    }

    public static String prefetchQueryFingerprint12(String query) {
        String base = canonicalQueryIdentity(query);
        if (base.isBlank()) {
            return null;
        }
        return SafeRedactor.hash12(String.join("|",
                base,
                String.join(",", canonicalScopeValues(extractSiteFilters(query)))));
    }

    private static java.util.List<String> canonicalScopeValues(Object raw) {
        if (raw == null) {
            return java.util.Collections.emptyList();
        }
        java.util.ArrayList<String> values = new java.util.ArrayList<>();
        if (raw instanceof java.util.Collection<?> collection) {
            for (Object value : collection) {
                if (value != null) {
                    values.add(String.valueOf(value));
                }
            }
        } else {
            values.addAll(java.util.Arrays.asList(String.valueOf(raw).split("[,;]")));
        }
        return values.stream()
                .map(String::trim)
                .filter(value -> !value.isBlank())
                .map(value -> value.toLowerCase(java.util.Locale.ROOT))
                .distinct()
                .sorted()
                .toList();
    }

    private static boolean optionalScopeMatches(Object prefetchedScope, Object currentScope) {
        if (prefetchedScope == null) {
            return true;
        }
        return canonicalScopeValues(prefetchedScope).equals(canonicalScopeValues(currentScope));
    }

    @SuppressWarnings("unchecked")
    private static java.util.List<String> serpCacheGet(String baseKey) {
        if (baseKey == null || baseKey.isBlank()) {
            return null;
        }
        String cacheKey = com.example.lms.util.HashUtil.sha256(canonicalQueryIdentity(baseKey));
        if (cacheKey == null) {
            return null;
        }
        Object o = com.example.lms.search.TraceStore.get(SERP_CACHE_TRACE_KEY);
        if (o instanceof java.util.Map<?, ?> m) {
            try {
                return ((java.util.Map<String, java.util.List<String>>) m).get(cacheKey);
            } catch (ClassCastException ignore) {
                log.debug("[WebSearchRetriever] fail-soft stage={}", "serpCache.getCast");
                return null;
            }
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    private static void serpCachePut(String baseKey, java.util.List<String> snippets) {
        if (baseKey == null || baseKey.isBlank()) {
            return;
        }
        if (snippets == null || snippets.isEmpty()) {
            return;
        }
        String cacheKey = com.example.lms.util.HashUtil.sha256(canonicalQueryIdentity(baseKey));
        if (cacheKey == null) {
            return;
        }

        java.util.Map<String, java.util.List<String>> cache;
        Object o = com.example.lms.search.TraceStore.get(SERP_CACHE_TRACE_KEY);
        if (o instanceof java.util.Map<?, ?> m) {
            try {
                cache = (java.util.Map<String, java.util.List<String>>) m;
            } catch (ClassCastException e) {
                cache = new java.util.concurrent.ConcurrentHashMap<>();
            }
        } else {
            cache = new java.util.concurrent.ConcurrentHashMap<>();
        }
        com.example.lms.search.TraceStore.putInternal(SERP_CACHE_TRACE_KEY, cache);

        java.util.List<String> trimmed = snippets.stream().distinct().limit(SERP_CACHE_MAX).toList();
        cache.put(cacheKey, trimmed);
    }

    private static java.util.List<String> filterSnippetsBySites(
            java.util.List<String> snippets,
            java.util.List<String> sites,
            int limit) {
        if (snippets == null || snippets.isEmpty() || sites == null || sites.isEmpty()) {
            return java.util.Collections.emptyList();
        }
        java.util.List<String> normSites = sites.stream()
                .filter(s -> s != null && !s.isBlank())
                .map(String::trim)
                .map(WebSearchRetriever::normalizeSiteToken)
                .filter(s -> s != null && !s.isBlank())
                .distinct()
                .toList();
        if (normSites.isEmpty()) {
            return java.util.Collections.emptyList();
        }

        java.util.LinkedHashSet<String> out = new java.util.LinkedHashSet<>();
        int hardLimit = Math.max(1, limit);

        for (String snip : snippets) {
            if (snip == null || snip.isBlank())
                continue;
            String url = extractUrl(snip);
            if (url == null || url.isBlank())
                continue;
            if (urlMatchesAnySite(url, normSites)) {
                out.add(snip);
                if (out.size() >= hardLimit)
                    break;
            }
        }

        return new java.util.ArrayList<>(out);
    }

    private static boolean urlMatchesAnySite(String url, java.util.List<String> sites) {
        String host = null;
        try {
            host = java.net.URI.create(url).getHost();
        } catch (Exception ignore) {
            // fall through
            log.debug("[WebSearchRetriever] fail-soft stage={}", "urlMatchesAnySite.uri");
        }
        if (host == null || host.isBlank()) {
            try {
                String s = url;
                s = s.replaceFirst("^https?://", "");
                int cut = s.indexOf('/');
                if (cut >= 0)
                    s = s.substring(0, cut);
                cut = s.indexOf('?');
                if (cut >= 0)
                    s = s.substring(0, cut);
                cut = s.indexOf('#');
                if (cut >= 0)
                    s = s.substring(0, cut);
                host = s;
            } catch (Exception ignore2) {
                host = null;
                log.debug("[WebSearchRetriever] fail-soft stage={}", "urlMatchesAnySite.fallback");
            }
        }
        if (host == null || host.isBlank()) {
            return false;
        }
        String h = host.toLowerCase(java.util.Locale.ROOT);
        for (String site : sites) {
            if (site == null || site.isBlank())
                continue;
            String s = site.toLowerCase(java.util.Locale.ROOT);
            if (h.equals(s) || h.endsWith("." + s) || h.endsWith(s)) {
                return true;
            }
        }
        return false;
    }

    private static String normalizeSiteToken(String raw) {
        if (raw == null) {
            return null;
        }
        String s = raw.trim();
        if (s.isEmpty()) {
            return null;
        }
        s = s.replaceFirst("^https?://", "");
        // trim path
        int slash = s.indexOf('/');
        if (slash >= 0) {
            s = s.substring(0, slash);
        }
        // strip leading www.
        s = s.replaceFirst("^www\\.", "");
        return s.trim();
    }

    // ── NEW: SnippetPruner 없이도 동작하는 경량 딥 스니펫 추출기
    private static String pickByHeuristic(String q, String body, int maxLen) {
        if (body == null || body.isBlank() || maxLen <= 0)
            return "";
        String[] toks = queryTerms(q);
        String[] sents = body.split("(?<=[\\.\\?\\!。！？])\\s+|[\\r\\n]+");
        String best = "";
        int bestMatches = -1;
        for (String s : sents) {
            for (int start = 0; start < s.length(); start++) {
                if (start > 0 && !Character.isWhitespace(s.charAt(start - 1))
                        && !isPassageBoundary(s.charAt(start - 1)))
                    continue;
                int end = Math.min(s.length(), start + maxLen);
                // End at an original clause boundary, never inside a potentially
                // oversized relation value. A flat body's tail is also a boundary.
                while (end < s.length() && end > start && !isPassageBoundary(s.charAt(end - 1)))
                    end--;
                if (end <= start)
                    continue;
                String candidate = s.substring(start, end).trim();
                int matches = queryMatchCount(toks, candidate);
                if (matches > bestMatches || (matches == bestMatches && candidate.length() > best.length())) {
                    bestMatches = matches;
                    best = candidate;
                }
            }
        }
        return best;
    }

    private static boolean isPassageBoundary(char c) {
        return ".?!。！？,，;；\n\r".indexOf(c) >= 0;
    }

    private static String[] queryTerms(String query) {
        return (query == null ? "" : query).toLowerCase(java.util.Locale.ROOT).split("[^\\p{L}\\p{N}]+");
    }

    private static int queryTermMatchLength(String lowerText, String term) {
        if (term.isBlank())
            return 0;
        if (lowerText.contains(term))
            return term.length();
        // Generic suffix tolerance for inflected words; no subject/answer dictionary.
        for (int length = term.length() - 1; length >= 2; length--) {
            if (lowerText.contains(term.substring(0, length)))
                return length;
        }
        return 0;
    }

    private static int queryMatchCount(String[] terms, String text) {
        String lowerText = text.toLowerCase(java.util.Locale.ROOT);
        int count = 0;
        for (String term : terms) {
            if (queryTermMatchLength(lowerText, term) > 0)
                count++;
        }
        return count;
    }

    private static String supportedReferencePassage(String query, String serp, List<String> passages) {
        for (String passage : passages) {
            if (serp.length() + 2 + passage.length() <= 480 && preservesQuerySupport(query, passage, serp)) {
                return passage;
            }
        }
        return null;
    }

    private static boolean preservesQuerySupport(String query, String picked, String serp) {
        if (picked == null || picked.isBlank())
            return false;
        String[] terms = queryTerms(query);
        if (queryMatchCount(terms, picked) == 0 || queryMatchCount(terms, picked) < queryMatchCount(terms, serp))
            return false;
        String lowerPicked = picked.toLowerCase(java.util.Locale.ROOT);
        String lowerSerp = serp.toLowerCase(java.util.Locale.ROOT);
        for (String term : terms) {
            // A short shared prefix must not replace a stronger subject match.
            if (queryTermMatchLength(lowerSerp, term) > queryTermMatchLength(lowerPicked, term))
                return false;
        }
        return true;
    }
}
