package com.example.lms.search.provider;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.SearchVolatilityClassifier;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.EvidenceEntry;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.EvidenceProof;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.ReconciliationResult;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.RelevanceScoringService;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.function.BiFunction;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class SameUrlEndToEndRegressionTest {
    private static final String ROOT = "https://docs.example.com";
    private static final String QUERY = "Atlas Telescope";
    private static final String OLD_LIMIT = snippet("/limits",
            "As of 2026-10-01, Atlas Telescope allows 100 requests/day.");
    private static final String NEW_LIMIT = snippet("/limits",
            "As of 2026-11-01, Atlas Telescope allows 200 requests/day.");
    private static final String CONFLICT_LIMIT = snippet("/limits", "Atlas Telescope allows 300 requests/day.");
    private static final String OVERVIEW = snippet("/overview", "Atlas Telescope overview and optical design.");
    private static final String FRESHNESS = "chat.search.freshnessState";
    private static final String BEFORE = "chat.search.freshnessStateBefore";
    private static final String CONFLICT_KEYS = "web.reconcile.conflictContentKeys";
    private static final String CODEX_KEYS = "web.codex.adoptedContentKeys";
    private static final EvidenceProof OLDER = new EvidenceProof(LocalDate.parse("2026-10-01"), false, false, true);
    private static final EvidenceProof NEWER = new EvidenceProof(LocalDate.parse("2026-11-15"), true, false, true);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
        MDC.remove("x-request-id");
        MDC.remove("traceId");
    }

    @Test
    void identicalBodiesDeduplicateWithoutUpdateOrConflict() {
        var result = reconcile(List.of(OVERVIEW), OVERVIEW, 2);
        assertThat(result.mergedSnippets()).containsExactly(OVERVIEW);
        assertThat(result.exactDeduped()).isOne();
        assertThat(result.updatedSlots()).isZero();
        assertThat(result.hasUnresolvedConflict()).isFalse();
    }

    @Test
    void paraphraseKeepsTheHigherQualitySnippet() {
        var baseline = entry("/pricing", "Basic costs USD 15.00 per month.", EvidenceProof.none());
        var better = entry("/pricing", "Basic's monthly charge is 15 US dollars.", NEWER);
        var result = reconcile(baseline, better, 1);
        assertThat(result.mergedSnippets()).containsExactly(better.snippet());
        assertThat(result.paraphraseDeduped()).isOne();
        assertThat(result.hasUnresolvedConflict()).isFalse();
    }

    @Test
    void criticalChangesReplaceTheOnlySlotWithNewerPublisherEvidence() {
        for (FactChange fact : criticalFacts()) {
            var older = entry("/reference", fact.before(), OLDER);
            var newer = entry("/reference", fact.after(), NEWER);
            var result = reconcile(older, newer, 1);
            assertThat(result.updatedSlots()).as(fact.after()).isOne();
            assertThat(result.mergedSnippets()).containsExactly(newer.snippet());
        }
        assertThat(search(QUERY, List.of(OLD_LIMIT), NEW_LIMIT, 1, live(), 1)).containsExactly(NEW_LIMIT);
        assertThat(TraceStore.get("web.reconcile.updatedSlotCount")).isEqualTo(1L);
    }

    @Test
    void droppedNewUrlAtCapacityDoesNotUpgradeBaselineFreshness() {
        String query = "how does a reflecting telescope form an image";
        List<String> baseline = List.of(
                snippet("/reflector", "A reflecting telescope forms an image with a curved mirror."),
                "A reflecting telescope forms an image at the focal plane.\nURL: https://example.net/optics");
        String extra = snippet("/image", "How a reflecting telescope forms an image by focusing light.");
        assertThat(search(query, baseline, extra, 2, live(), 1)).containsExactlyElementsOf(baseline);
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(0L);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("BASELINE_GROUNDED");
    }

    @Test
    void nativeTurnReplacesAtCapacityAndRetainsConflictsOnlyWithinTheLimit() {
        var updated = nativeTurn(2,
                source("/pricing", "Basic costs USD 15/month as of 2026-10-01."),
                source("/guide", "Public reference guide."),
                source("/overflow", "Another public reference."),
                source("/pricing?utm_source=new", "Basic costs USD 19/month as of 2026-11-15."));
        assertThat(updated.completedCount()).isOne();
        assertThat(updated.snippets()).containsExactly(
                snippet("/pricing", "Basic costs USD 19/month as of 2026-11-15."),
                snippet("/guide", "Public reference guide."));

        String first = source("/support", "Linux CSV export is supported.");
        String second = source("/support?fbclid=test", "Linux CSV export is unsupported.");
        assertThat(nativeTurn(2, first, second, second).snippets()).containsExactly(
                snippet("/support", "Linux CSV export is supported."),
                snippet("/support", "Linux CSV export is unsupported."));
        assertThat(nativeTurn(1, first, second).snippets()).containsExactly(
                snippet("/support", "Linux CSV export is supported."));
    }

    @Test
    void providerDeliversBothSameUrlConflictsAndBlocksLiveStreaming() {
        assertThat(search(QUERY, List.of(OLD_LIMIT), CONFLICT_LIMIT, 2, live(), 1))
                .containsExactly(OLD_LIMIT, CONFLICT_LIMIT);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("CONFLICT_DETECTED");
        Boolean permits = ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "permitsPublicChatLiveStreaming",
                new ChatRequestDto(), AnswerMode.BALANCED, "LOW", false, false, false, false, false,
                "STABLE_KNOWLEDGE", TraceStore.get(FRESHNESS));
        assertThat(permits).isFalse();
    }

    @Test
    void classifierDetectsComparableFactsOnlyWithinTheSameScope() {
        assertThat(conflicts("U.S. Basic costs USD 15/month.", "U.S. Basic costs USD 19/month.")).isTrue();
        assertThat(conflicts("Applications close December 8, 2026.", "Applications close December 15, 2026."))
                .isTrue();
        assertThat(conflicts("Linux CSV export is supported.", "Linux CSV export is unsupported.")).isTrue();
        assertThat(conflicts("U.S. Basic costs USD 15/month.", "EU Basic costs USD 19/month.")).isFalse();
        assertThat(conflicts("Basic costs USD 15 on monthly billing.", "Basic costs USD 150 on annual billing."))
                .isFalse();
        assertThat(conflicts("Basic allows 100 requests/day through December 31, 2026.",
                "Basic allows 250 requests/day starting January 1, 2027.")).isFalse();
    }

    @Test
    void cachedAttemptWithAdoptedEvidenceDoesNotVerifyFreshness() {
        String nativeSnippet = snippet("/specs", "Atlas Telescope specifications.");
        assertThat(search(QUERY, List.of(OVERVIEW), nativeSnippet, 3, CodexWebSearchService.Mode.CACHED, 1))
                .containsExactly(OVERVIEW, nativeSnippet);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("CACHED_REUSED");
    }

    @Test
    void completedLiveAttemptCanVerifyAdoptedAndCorroboratedEvidence() {
        assertThat(search(QUERY, List.of(OLD_LIMIT), NEW_LIMIT, 1, live(), 1)).containsExactly(NEW_LIMIT);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("FRESH_VERIFIED");
        assertThat(TraceStore.get("web.codex.contributedCount")).isEqualTo(1L);

        TraceStore.clear();
        assertThat(search(QUERY, List.of(OVERVIEW), OVERVIEW, 2, live(), 1)).containsExactly(OVERVIEW);
        assertThat(TraceStore.get("web.reconcile.corroboratedCount")).isEqualTo(1L);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("FRESH_VERIFIED");
    }

    @Test
    void rejectsOlderOrUndatedEvidenceAgainstADatedBaseline() {
        assertThat(search(QUERY, List.of(NEW_LIMIT), OLD_LIMIT, 1, live(), 1)).containsExactly(NEW_LIMIT);
        assertThat(TraceStore.get("web.reconcile.olderRejectedCount")).isEqualTo(1L);
        assertThat(TraceStore.get(FRESHNESS)).isNotEqualTo("FRESH_VERIFIED");

        var older = reconcile(List.of(NEW_LIMIT), OLD_LIMIT, 1);
        assertThat(older.olderRejected()).isOne();
        assertThat(older.eligibleForLiveFreshness()).isFalse();

        var archived = reconcile(List.of(NEW_LIMIT),
                snippet("/limits", "Archived: Atlas Telescope was limited to 200 requests/day."), 1);
        assertThat(archived.olderRejected()).isOne();
        assertThat(archived.eligibleForLiveFreshness()).isFalse();

        var result = reconcile(List.of(NEW_LIMIT), snippet("/limits", "Atlas Telescope allows 100 requests/day."), 1);
        assertThat(result.mergedSnippets()).containsExactly(NEW_LIMIT);
        assertThat(result.updatedSlots()).isZero();
        assertThat(result.eligibleForLiveFreshness()).isFalse();
        assertThat(result.unresolvedConflicts()).isOne();

        var undatedCopy = reconcile(List.of(NEW_LIMIT), snippet("/limits", "Atlas Telescope allows 200 requests/day."), 1);
        assertThat(undatedCopy.corroboratedLive()).isZero();
        assertThat(undatedCopy.eligibleForLiveFreshness()).isFalse();
    }

    @Test
    void swappedFeatureSupportConflictsUntilNewerLiveEvidenceUpdatesIt() {
        String query = "Linux CSV export support";
        String baseline = "Linux CSV export is supported. macOS PDF export is unsupported.";
        String candidate = "Linux CSV export is unsupported. macOS PDF export is supported.";
        search(query, List.of(snippet("/support", baseline)), snippet("/support", candidate), 1, live(), 1);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("CONFLICT_DETECTED");

        TraceStore.clear();
        String datedBaseline = snippet("/support", "As of 2026-10-01, " + baseline);
        String datedCandidate = snippet("/support", "As of 2026-11-01, " + candidate);
        assertThat(search(query, List.of(datedBaseline), datedCandidate, 1, live(), 1))
                .containsExactly(datedCandidate);
        assertThat(TraceStore.get("web.reconcile.updatedSlotCount")).isEqualTo(1L);
        assertThat(TraceStore.get(FRESHNESS)).isEqualTo("FRESH_VERIFIED");
    }

    @Test
    void updateAndConflictVersionsSurviveConversionMergeUrlFinalizationAndRerank() throws Exception {
        var update = search(QUERY, List.of(OLD_LIMIT), NEW_LIMIT, 1, live(), 1);
        Content previous = webContent(OLD_LIMIT);
        Content current = webContent(update.get(0));
        assertThat(current.textSegment().metadata().getString("sameUrlUpdated")).isEqualTo("true");
        assertThat(downstream(List.of(previous), List.of(current), 1)).containsExactly(current);
        assertThat(lanes(List.of(current))).isEqualTo(Set.of("CODEX_WEB"));

        TraceStore.clear();
        var conflict = search(QUERY, List.of(OLD_LIMIT), CONFLICT_LIMIT, 2, live(), 1);
        assertThat(conflict).hasSize(2);
        List<Content> versions = conflict.stream().map(SameUrlEndToEndRegressionTest::webContent).toList();
        assertThat(versions).allSatisfy(content ->
                assertThat(content.textSegment().metadata().getString("sameUrlConflict")).isEqualTo("true"));
        var survivors = downstream(List.of(versions.get(0)), List.of(versions.get(1)), 2);
        assertThat(survivors).containsExactlyInAnyOrderElementsOf(versions);
        assertThat(lanes(survivors)).isEqualTo(Set.of("CODEX_WEB", "LEGACY_WEB"));
    }

    @Test
    void restoresFreshnessAndReconciliationOnlyForMatchingRequestTraceOwnerAndSession() throws Exception {
        Class<?> envelope = Class.forName("com.example.lms.service.ChatWorkflowRequestTraceEnvelope");
        var registry = new ChatRunRegistry();
        var owner = AttachmentOwnerIdentity.forAdministrator("fixture-owner");
        var request = request(73L, owner);
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(73L).context();
        try (var scope = ChatRunExecutionContext.bind(run)) {
            MDC.put("x-request-id", "same-url-fixture-request");
            MDC.put("traceId", "same-url-fixture-trace");
            TraceStore.put("trace.id", SafeRedactor.hashValue("same-url-fixture-trace"));
            var facts = traceFacts();
            facts.forEach(TraceStore::put);
            Set<String> conflictKeys = Set.of("url:docs.example.com/limits#ver:" + "a".repeat(64));
            TraceStore.putInternal(CONFLICT_KEYS, conflictKeys);
            ReflectionTestUtils.invokeMethod(envelope, "captureControllerPrefetch", request,
                    System.currentTimeMillis() - 5, "hash:aaaaaaaaaaaa");
            Object captured = ReflectionTestUtils.invokeMethod(envelope, "takeControllerPrefetch", request);
            assertThat(captured).isNotNull();

            facts.keySet().forEach(key -> TraceStore.put(key, null));
            TraceStore.putInternal(CONFLICT_KEYS, null);
            assertNoRestore(envelope, request(73L, AttachmentOwnerIdentity.forAdministrator("other-owner")), captured);
            assertNoRestore(envelope, request(74L, owner), captured);
            MDC.put("x-request-id", "other-request");
            assertNoRestore(envelope, request, captured);
            MDC.put("x-request-id", "same-url-fixture-request");
            MDC.put("traceId", "other-trace");
            assertNoRestore(envelope, request, captured);
            MDC.put("traceId", "same-url-fixture-trace");

            ReflectionTestUtils.invokeMethod(envelope, "restoreControllerPrefetch", request, captured);
            facts.forEach((key, value) -> assertThat(TraceStore.get(key)).as(key).isEqualTo(value));
            assertThat(TraceStore.get(CONFLICT_KEYS)).isEqualTo(conflictKeys);
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void publicTraceRoundTripsBothFreshnessStatesAndNineMetricsWithoutPrivatePayload() {
        var facts = traceFacts();
        Map<String, Object> raw = new LinkedHashMap<>(facts);
        raw.put("web.codex.snippets", "synthetic-private-snippet");
        raw.put("authorization", "synthetic-private-credential");
        raw.put(CODEX_KEYS, Set.of("synthetic-private-content-key"));
        String encoded = AnswerExecutionTrace.capture(raw, null, true, 50).encode();
        assertThat(encoded).isNotNull();
        assertThat(Base64.getUrlDecoder().decode(encoded)).hasSizeLessThanOrEqualTo(8_192);
        assertThat(encoded.length()).isLessThanOrEqualTo(10_923);
        assertThat(new String(Base64.getUrlDecoder().decode(encoded), StandardCharsets.UTF_8))
                .doesNotContain("synthetic-private-");
        var decoded = AnswerExecutionTrace.decode(encoded);
        assertThat(decoded).isNotNull();
        assertThat(decoded.facts()).containsAllEntriesOf(facts);
    }

    @Test
    void versionPathsLanguageParametersAndEndpointUrlsRemainIndependent() {
        for (List<String> pair : List.of(List.of("/v1", "/v2"), List.of("/docs?docid=en", "/docs?docid=ko"),
                List.of("/docs?page=1", "/docs?page=2"), List.of("/limits", "/quota"))) {
            String first = snippet(pair.get(0), "Basic allows 100 requests/day.");
            String second = snippet(pair.get(1), "Basic allows 250 requests/day.");
            var result = reconcile(List.of(first), second, 2);
            assertThat(result.mergedSnippets()).containsExactly(first, second);
            assertThat(result.addedNewUrls()).isOne();
            assertThat(result.hasUnresolvedConflict()).isFalse();
            assertThat(SearchVolatilityClassifier.detectSnippetConflict(result.mergedSnippets())).isFalse();
        }
    }

    @Test
    void benchmarksFourBucketsWithNoDroppedCriticalFacts() {
        int correct = 0;
        int criticalDrops = 0;
        long elapsedNanos = 0;
        var facts = criticalFacts();
        for (Bucket bucket : Bucket.values()) {
            int bucketCorrect = 0;
            long bucketNanos = 0;
            for (int i = 0; i < facts.size(); i++) {
                var fixture = benchmarkCase(bucket, facts.get(i), i);
                long started = System.nanoTime();
                var result = reconcile(fixture.baseline(), fixture.candidate(), fixture.cap());
                bucketNanos += System.nanoTime() - started;
                if (fixture.matches(result)) bucketCorrect++;
                if (bucket != Bucket.GENERAL && !fixture.preservesCriticalFacts(result)) criticalDrops++;
            }
            System.out.printf("BENCHMARK_BUCKET bucket=%s total=%d correct=%d elapsedUs=%d%n",
                    bucket.label, facts.size(), bucketCorrect, TimeUnit.NANOSECONDS.toMicros(bucketNanos));
            correct += bucketCorrect;
            elapsedNanos += bucketNanos;
        }
        System.out.printf("BENCHMARK_TOTAL total=32 correct=%d elapsedUs=%d%n",
                correct, TimeUnit.NANOSECONDS.toMicros(elapsedNanos));
        assertThat(facts).hasSize(8);
        assertThat(correct).isGreaterThanOrEqualTo(29);
        assertThat(criticalDrops).isZero();
    }

    private static List<String> search(String query, List<String> baseline, String candidate,
            int cap, CodexWebSearchService.Mode mode, int completed) {
        var naver = mock(NaverSearchService.class);
        var brave = mock(BraveSearchService.class);
        var codex = mock(CodexWebSearchService.class);
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "exaWebSearchService", mock(ExaWebSearchService.class));
        ReflectionTestUtils.setField(provider, "codexWebSearchService", codex);
        TraceStore.putInternal("web.publicLight", true);
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.searchWithMeta(eq(query), anyInt())).thenReturn(BraveSearchResult.ok(baseline, 0));
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        when(codex.deadline(anyString())).thenReturn(deadline);
        var result = new CodexWebSearchEvents.Result(List.of(candidate), completed, "ok", "", null, 0,
                null, null, null);
        when(codex.search(eq(query), any(), anyInt(), eq(deadline), anyBoolean())).thenReturn(
                new CodexWebSearchService.Attempt(mode, result, 0, System.currentTimeMillis(), null, null));
        return provider.search(query, cap);
    }

    private static CodexWebSearchService.Mode live() {
        return CodexWebSearchService.Mode.LIVE;
    }

    private static CodexWebSearchEvents.Result nativeTurn(int cap, String... rows) {
        return CodexWebSearchEvents.parse("""
                {"type":"turn.started"}
                {"type":"item.completed","item":{"id":"same_url","type":"web_search","results":[%s]}}
                {"type":"turn.completed","usage":{"input_tokens":9,"output_tokens":3,"cached_input_tokens":2}}
                """.formatted(String.join(",", rows)), cap);
    }

    private static String source(String path, String text) {
        return "{\"type\":\"text_result\",\"url\":\"" + ROOT + path + "\",\"snippet\":\"" + text + "\"}";
    }

    private static String snippet(String path, String text) {
        return text + "\nURL: " + ROOT + path;
    }

    private static boolean conflicts(String first, String second) {
        return SearchVolatilityClassifier.detectSnippetConflict(List.of(
                snippet("/scope", first), snippet("/scope?utm_source=native", second)));
    }

    private static ReconciliationResult reconcile(List<String> baseline, String candidate, int cap) {
        return SameUrlEvidenceReconciler.reconcile(baseline, List.of(candidate), cap, true, false, "");
    }

    private static ReconciliationResult reconcile(EvidenceEntry baseline, EvidenceEntry candidate, int cap) {
        return SameUrlEvidenceReconciler.reconcileEntries(List.of(baseline), List.of(candidate), cap, true, false, "");
    }

    private static EvidenceEntry entry(String path, String text, EvidenceProof proof) {
        return new EvidenceEntry(snippet(path, text), null, proof);
    }

    private static Content webContent(String snippet) {
        var retriever = new WebSearchRetriever(null, null, null, null, null, null, null);
        String url = snippet.substring(snippet.lastIndexOf("\nURL: ") + "\nURL: ".length());
        return ReflectionTestUtils.invokeMethod(retriever, "toWebContent", snippet, url, "hybrid", "Atlas Telescope");
    }

    private static List<Content> downstream(List<Content> baseline, List<Content> incoming, int keepN)
            throws Exception {
        var slots = new ArrayList<>(baseline);
        ReflectionTestUtils.invokeMethod(HybridRetriever.class, "mergeVersionAware", slots, incoming, keepN);
        assertThat(slots).hasSize(keepN);
        var hybrid = new HybridRetriever(null, null, null, null, null, null, null,
                mock(RelevanceScoringService.class), mock(HyperparameterService.class),
                null, null, null, null, null, null, null, null, null, null, null, null, null);
        ReflectionTestUtils.setField(hybrid, "topK", 5);
        ReflectionTestUtils.setField(hybrid, "minRelatedness", 0.0);
        List<Content> finalized = ReflectionTestUtils.invokeMethod(hybrid, "finalizeResults", slots, "url",
                List.of(), QUERY, Map.of("enableCrossEncoder", false));
        assertThat(finalized).containsExactlyInAnyOrderElementsOf(slots);

        List<Content> distractors = new ArrayList<>();
        for (int i = 0; i < keepN; i++) distractors.add(Content.from("Unrelated distraction " + i));
        List<Content> fused = new ArrayList<>(distractors);
        fused.addAll(finalized);
        var signals = new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
        BiFunction<String, Boolean, CrossEncoderReranker> reranker = (backend, onnx) ->
                (query, candidates, keep) -> distractors;
        Class<?> step = Class.forName("com.example.lms.service.ChatRerankStep");
        Object result = ReflectionTestUtils.invokeMethod(step, "run", "latest release and price details",
                fused, true, false, keepN, RerankKnobResolver.resolve(Map.of("rerank.ce.topK", keepN)),
                signals, null, Map.of(), reranker);
        Integer actualKeep = ReflectionTestUtils.invokeMethod(result, "keepN");
        assertThat(actualKeep).isEqualTo(keepN);
        return ReflectionTestUtils.invokeMethod(result, "topDocs");
    }

    @SuppressWarnings({"rawtypes", "unchecked"})
    private static Set<String> lanes(List<Content> documents) {
        var state = (Class<? extends Enum>) Arrays.stream(ChatWorkflow.class.getDeclaredClasses())
                .filter(type -> type.getSimpleName().equals("SubsystemState")).findFirst().orElseThrow();
        Enum<?> verified = Enum.valueOf(state, "VERIFIED_OK");
        var citation = new RagEvidenceMetadata("V1", "WEB", "Limits", ROOT + "/limits",
                null, null, null, 1, null, null);
        String lanes = ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "contributingLanes", List.of(citation),
                documents, true, verified, verified, List.of());
        assertThat(lanes).isNotNull();
        return Set.of(lanes.split(","));
    }

    private static ChatRequestDto request(long sessionId, AttachmentOwnerIdentity owner) {
        var request = new ChatRequestDto();
        request.setSessionId(sessionId);
        request.bindVerifiedRequestOwner(owner);
        return request;
    }

    private static void assertNoRestore(Class<?> envelope, ChatRequestDto request, Object captured) {
        Object found = ReflectionTestUtils.invokeMethod(envelope, "takeControllerPrefetch", request);
        assertThat(found).isNull();
        ReflectionTestUtils.invokeMethod(envelope, "restoreControllerPrefetch", request, captured);
        traceFacts().keySet().forEach(key -> assertThat(TraceStore.get(key)).as(key).isNull());
        assertThat(TraceStore.get(CONFLICT_KEYS)).isNull();
    }

    private static Map<String, Object> traceFacts() {
        var facts = new LinkedHashMap<String, Object>();
        facts.put(FRESHNESS, "CONFLICT_DETECTED");
        facts.put(BEFORE, "BASELINE_GROUNDED");
        var metrics = List.of("sameUrlGroups", "exactDedupedCount", "paraphraseDedupedCount", "updatedSlotCount",
                "complementaryCount", "conflictCount", "olderRejectedCount", "corroboratedCount", "elapsedMs");
        for (int i = 0; i < metrics.size(); i++) facts.put("web.reconcile." + metrics.get(i), (long) i + 1);
        return facts;
    }

    private static List<FactChange> criticalFacts() {
        return List.of(
                new FactChange("U.S. Basic costs USD 15/month.", "U.S. Basic costs USD 19/month."),
                new FactChange("Basic allows 100 requests/day.", "Basic allows 250 requests/day."),
                new FactChange("Workspace invitations require admin approval.",
                        "Workspace invitations no longer require admin approval."),
                new FactChange("The application deadline is December 8, 2026.",
                        "The application deadline is December 15, 2026."),
                new FactChange("The latest stable CLI version is 2.4.0.", "The latest stable CLI version is 2.5.0."),
                new FactChange("Linux CSV export is unsupported.", "Linux CSV export is supported."),
                new FactChange("Atlas GA is scheduled for December 12, 2026.",
                        "Atlas GA is scheduled for December 18, 2026."),
                new FactChange("Atlas v1 reaches end of support on December 31, 2026.",
                        "Atlas v1 reaches end of support on February 28, 2027."));
    }

    private static BenchmarkCase benchmarkCase(Bucket bucket, FactChange fact, int index) {
        String path = "/case-" + index;
        var undatedOld = entry(path, fact.before(), EvidenceProof.none());
        var undatedNew = entry(path, fact.after(), EvidenceProof.none());
        var datedOld = entry(path, fact.before(), OLDER);
        var datedNew = entry(path, fact.after(), NEWER);
        return switch (bucket) {
            case GENERAL -> new BenchmarkCase(bucket, undatedOld,
                    entry(path + "?utm_source=test", fact.before(), EvidenceProof.none()), 1,
                    List.of(undatedOld.snippet()));
            case RECENCY -> new BenchmarkCase(bucket, datedNew, datedOld, 1, List.of(datedNew.snippet()));
            case UPDATE -> new BenchmarkCase(bucket, datedOld, datedNew, 1, List.of(datedNew.snippet()));
            case CONFLICT -> new BenchmarkCase(bucket, undatedOld, undatedNew, 2,
                    List.of(undatedOld.snippet(), undatedNew.snippet()));
        };
    }

    private enum Bucket {
        GENERAL("general"), RECENCY("recency"), UPDATE("same-url-update"), CONFLICT("conflict");

        private final String label;

        Bucket(String label) {
            this.label = label;
        }
    }

    private record FactChange(String before, String after) {}

    private record BenchmarkCase(Bucket bucket, EvidenceEntry baseline, EvidenceEntry candidate,
            int cap, List<String> expected) {
        boolean matches(ReconciliationResult result) {
            return preservesCriticalFacts(result) && switch (bucket) {
                case GENERAL -> result.exactDeduped() == 1 && result.updatedSlots() == 0
                        && !result.hasUnresolvedConflict();
                case RECENCY -> !result.eligibleForLiveFreshness() && !result.hasUnresolvedConflict();
                case UPDATE -> result.eligibleForLiveFreshness() && !result.hasUnresolvedConflict();
                case CONFLICT -> !result.eligibleForLiveFreshness();
            };
        }

        boolean preservesCriticalFacts(ReconciliationResult result) {
            return result.mergedSnippets().equals(expected) && switch (bucket) {
                case GENERAL -> true;
                case RECENCY -> result.olderRejected() == 1;
                case UPDATE -> result.updatedSlots() == 1;
                case CONFLICT -> result.unresolvedConflicts() == 1 && !result.conflictContentKeys().isEmpty();
            };
        }
    }
}
