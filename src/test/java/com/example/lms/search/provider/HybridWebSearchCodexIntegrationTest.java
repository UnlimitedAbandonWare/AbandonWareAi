package com.example.lms.search.provider;

import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class HybridWebSearchCodexIntegrationTest {
    private static final String QUERY = "Atlas Telescope";
    private static final String LEGACY_SOURCE = "Atlas Telescope overview\nURL: https://example.org/overview";
    private static final String NATIVE_SOURCE = "Atlas Telescope specifications\nURL: https://example.net/specs";
    private static final String LIMITS_URL = "url:example.org/limits";
    private static final String LIMITS_FOOTER = "\nURL: https://example.org/limits";
    private static final String OLD_LIMIT =
            "As of 2026-10-01, Atlas Telescope allows 100 requests/day." + LIMITS_FOOTER;
    private static final String NEW_LIMIT =
            "As of 2026-11-01, Atlas Telescope allows 200 requests/day." + LIMITS_FOOTER;

    private final NaverSearchService naver = mock(NaverSearchService.class);
    private final BraveSearchService brave = mock(BraveSearchService.class);
    private final ExaWebSearchService exa = mock(ExaWebSearchService.class);
    private final CodexWebSearchService codex = mock(CodexWebSearchService.class);
    private final HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);

    @BeforeEach
    void configureProvider() {
        ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);
        ReflectionTestUtils.setField(provider, "codexWebSearchService", codex);
        TraceStore.putInternal("web.publicLight", true);
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
    }

    @AfterEach
    void clearRequest() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void offRunsLegacyAndSkipsCodexEvenWhenDeepSearchWasRequested() {
        TraceStore.putInternal("web.codex.control", " OFF ");
        TraceStore.putInternal("web.codex.deepRequested", true);
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(List.of(LEGACY_SOURCE), 0));

        assertThat(provider.searchWithTrace(QUERY, 3).snippets()).containsExactly(LEGACY_SOURCE);

        verify(brave).searchWithMeta(QUERY, 3);
        verifyNoInteractions(codex);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(false);
        assertThat(TraceStore.get("web.codex.mode")).isEqualTo("off");
    }

    @Test
    void onlyRunsCodexWithAnEmptyBaselineOutsidePublicLight() {
        TraceStore.putInternal("web.publicLight", false);
        TraceStore.putInternal("web.codex.control", " Only ");
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.searchWithTrace(QUERY, 3).snippets()).containsExactly(NATIVE_SOURCE);

        verify(codex).search(QUERY, List.of(), 3, deadline, true);
        verifyNoInteractions(naver, brave, exa);
        assertThat(TraceStore.get("web.codex.control")).isEqualTo("only");
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isNotEqualTo(true);
    }

    @Test
    void livePreservesLegacyFailureAndUsesTheOriginalKoreanDefinitionQuestion() {
        TraceStore.putInternal("web.codex.control", "live");
        String original = "헤비가 뭐야?";
        String rewritten = "헤비 소개";
        String snippet = "헤비의 앨범과 활동 기록\nURL: https://example.net/heavy";
        var guard = GuardContext.defaultContext();
        guard.setUserQuery(original);
        GuardContextHolder.set(guard);
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(eq(rewritten), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), naverTrace));
        when(brave.searchWithMeta(rewritten, 3)).thenReturn(
                new BraveSearchResult(List.of(), BraveSearchResult.Status.HTTP_503, 503, 0, null, 0));
        when(exa.search(eq(rewritten), eq(3), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));
        long deadline = allowNativeSearch();
        when(codex.search(original, List.of(), 3, deadline, true)).thenAnswer(call -> {
            assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("EXECUTION_FAILED");
            return nativeResult(snippet);
        });

        assertThat(provider.search(rewritten, 3)).containsExactly(snippet);

        verify(naver).searchWithTraceSync(eq(rewritten), eq(3), any(Duration.class));
        verify(brave).searchWithMeta(rewritten, 3);
        verify(codex).search(original, List.of(), 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("EXECUTION_FAILED");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isEqualTo(true);
    }

    @Test
    void autoSupplementsOneCitableSourceWithoutADeepRequest() {
        TraceStore.putInternal("web.codex.control", "auto");
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(List.of(LEGACY_SOURCE), 0));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(LEGACY_SOURCE), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(TraceStore.get("web.codex.deepRequested")).isNull();
        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE, NATIVE_SOURCE);

        verify(codex).search(QUERY, List.of(LEGACY_SOURCE), 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
    }

    @Test
    void autoChecksAnUndersourcedFullBaselineAndRetainsTheMergeCap() {
        List<String> baseline = List.of(LEGACY_SOURCE, "Atlas Telescope history", "Atlas Telescope construction");
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(baseline, 0));
        long deadline = allowNativeSearch();
        when(codex.search(eq(QUERY), any(), eq(3), eq(deadline), eq(true))).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactlyElementsOf(baseline);

        verify(codex).search(QUERY, baseline, 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.search.freshnessStateBefore")).isEqualTo("UNVERIFIED_RECENCY");
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("UNVERIFIED_RECENCY");
        assertThat(TraceStore.get("web.codex.sourceUrls")).isEqualTo(Set.of());
        assertThat(TraceStore.get("web.codex.afterFilterCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(0L);
        assertThat(TraceStore.get("web.codex.runs")).asList().singleElement().satisfies(row -> {
            var receipt = (Map<?, ?>) row;
            assertThat(receipt.get("afterFilterCount")).isEqualTo(1);
            assertThat(receipt.get("contributionCount")).isEqualTo(0);
        });
    }

    @Test
    void liveDatedUpdateReplacesTheLegacySlotAtTheFullMergeCap() {
        stubComparison(OLD_LIMIT, 1, nativeResult(NEW_LIMIT));

        assertThat(provider.search(QUERY, 1)).containsExactly(NEW_LIMIT);
        assertThat(TraceStore.get("web.reconcile.updatedSlotCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(1L);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("FRESH_VERIFIED");
        assertThat(TraceStore.get("web.codex.sourceUrls")).isEqualTo(Set.of(LIMITS_URL));
        assertThat(TraceStore.get("web.legacy.sourceUrls")).isEqualTo(Set.of());
    }

    @Test
    void unresolvedSameUrlConflictIsRecordedEvenAtTheFullMergeCap() {
        stubComparison(OLD_LIMIT, 1, nativeResult("Atlas Telescope allows 300 requests/day." + LIMITS_FOOTER));

        assertThat(provider.search(QUERY, 1)).containsExactly(OLD_LIMIT);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("CONFLICT_DETECTED");
        assertThat(TraceStore.get("web.reconcile.conflictCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(0L);
    }

    @Test
    void rejectedOlderVersionDoesNotCreateAConflictOrVerifyFreshness() {
        stubComparison(NEW_LIMIT, 1, nativeResult(OLD_LIMIT));

        assertThat(provider.search(QUERY, 1)).containsExactly(NEW_LIMIT);
        assertThat(TraceStore.get("web.reconcile.olderRejectedCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.reconcile.conflictCount")).isEqualTo(0L);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("UNVERIFIED_RECENCY");
    }

    @ParameterizedTest
    @EnumSource(value = CodexWebSearchService.Mode.class, names = {"CACHED", "INDEXED"})
    void cachedOrIndexedEvidenceUsesTheCachedStateOnlyWhenAdopted(CodexWebSearchService.Mode mode) {
        stubComparison(LEGACY_SOURCE, 3, nativeResult(mode, 1, NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE, NATIVE_SOURCE);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("CACHED_REUSED");
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(1L);
    }

    @ParameterizedTest
    @EnumSource(value = CodexWebSearchService.Mode.class, names = {"CACHED", "INDEXED"})
    void cachedOrIndexedDuplicateDoesNotPromoteFreshness(CodexWebSearchService.Mode mode) {
        stubComparison(LEGACY_SOURCE, 3, nativeResult(mode, 1, LEGACY_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("UNVERIFIED_RECENCY");
        assertThat(TraceStore.get("web.reconcile.exactDedupedCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.reconcile.corroboratedCount")).isEqualTo(0L);
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(0L);
    }

    @Test
    void liveResultWithNoCompletedSearchDoesNotPromoteFreshness() {
        stubComparison(LEGACY_SOURCE, 3, nativeResult(CodexWebSearchService.Mode.LIVE, 0, NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("UNVERIFIED_RECENCY");
        assertThat(TraceStore.get("web.codex.afterFilterCount")).isEqualTo(0L);
    }

    @Test
    void completedLiveSearchWithoutRelevantEvidenceDoesNotPromoteFreshness() {
        stubComparison(LEGACY_SOURCE, 3, nativeResult("Garden soil composition\nURL: https://example.net/garden"));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE);
        assertThat(TraceStore.get("chat.search.freshnessState")).isEqualTo("UNVERIFIED_RECENCY");
        assertThat(TraceStore.get("web.codex.afterFilterCount")).isEqualTo(0L);
    }

    @Test
    void disabledLegacyProvidersDoNotTurnNativeResultsIntoAnAuthFailure() {
        when(naver.isEnabled()).thenReturn(false);
        when(brave.isEnabled()).thenReturn(false);
        when(exa.search(eq(QUERY), anyInt(), eq(false), anyLong()))
                .thenReturn(ExaWebSearchService.SearchResult.skipped("AUTH_OR_CONFIG"));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(NATIVE_SOURCE);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isNotEqualTo(true);
    }

    @Test
    void aSkippedLegacyProviderCannotTaintAnotherProvidersResults() {
        TraceStore.putInternal("web.codex.control", "off");
        when(naver.isEnabled()).thenReturn(false);
        when(brave.searchWithMeta(eq(QUERY), anyInt())).thenReturn(BraveSearchResult.ok(List.of(LEGACY_SOURCE), 0));
        when(exa.search(eq(QUERY), anyInt(), eq(false), anyLong()))
                .thenReturn(ExaWebSearchService.SearchResult.skipped("AUTH_OR_CONFIG"));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
    }

    @Test
    void anAttemptedAuthFailureIsNotADisabledProvider() {
        TraceStore.putInternal("web.codex.control", "off");
        when(naver.isEnabled()).thenReturn(false);
        when(brave.isEnabled()).thenReturn(false);
        when(exa.search(eq(QUERY), anyInt(), eq(false), anyLong()))
                .thenReturn(ExaWebSearchService.SearchResult.failed("AUTH_OR_CONFIG", 403));

        assertThat(provider.search(QUERY, 3)).isEmpty();
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("AUTH_OR_QUOTA_LIMITED");
        verify(exa).search(eq(QUERY), anyInt(), eq(false), anyLong());
    }

    @ParameterizedTest
    @ValueSource(ints = {401, 403, 429})
    void currentQuotaOrAuthReceiptTakesPrecedenceOverUsableLegacyEvidence(int status) {
        TraceStore.putInternal("web.codex.control", "off");
        when(brave.searchWithMeta(anyString(), anyInt())).thenAnswer(call -> {
            TraceStore.append("web.brave.attempt.runs", Map.of("httpStatus", status));
            return BraveSearchResult.ok(List.of(LEGACY_SOURCE), 0);
        });

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_SOURCE);

        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("AUTH_OR_QUOTA_LIMITED");
    }

    private long allowNativeSearch() {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        when(codex.deadline(anyString())).thenReturn(deadline);
        return deadline;
    }

    private void stubComparison(String legacy, int topK, CodexWebSearchService.Attempt attempt) {
        when(brave.searchWithMeta(eq(QUERY), anyInt())).thenReturn(BraveSearchResult.ok(List.of(legacy), 0));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(legacy), topK, deadline, true)).thenReturn(attempt);
    }

    private static CodexWebSearchService.Attempt nativeResult(String snippet) {
        return nativeResult(CodexWebSearchService.Mode.LIVE, 1, snippet);
    }

    private static CodexWebSearchService.Attempt nativeResult(
            CodexWebSearchService.Mode mode, int completedCount, String snippet) {
        var result = new CodexWebSearchEvents.Result(
                List.of(snippet), completedCount, "ok", "", null, 0, null, null, null);
        return new CodexWebSearchService.Attempt(mode, result, 0,
                System.currentTimeMillis(), null, null);
    }
}
