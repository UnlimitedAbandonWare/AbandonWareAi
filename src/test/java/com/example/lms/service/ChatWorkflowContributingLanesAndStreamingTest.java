package com.example.lms.service;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.SameUrlEvidenceReconciler;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.ref.WeakReference;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;

class ChatWorkflowContributingLanesAndStreamingTest {
    private static final String URL = "https://docs.example.com/pricing";
    private static final String LEGACY = "Basic costs USD 15/month.";
    private static final String CODEX = "Basic costs USD 19/month.";
    private static final String OPENAI = "Basic costs USD 21/month.";
    private static final Map<String, Object> OPENAI_ORIGIN = Map.of("provider", "openai", "openaiAdopted", "true");
    private static final String CANONICAL = UrlCanonicalKey.of(URL);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void creditsOnlyCodexWhenTheUpdatedVersionSurvives() {
        sharedUrlReceipts();
        String version = SameUrlEvidenceReconciler.contentVersionHash(CODEX);
        TraceStore.putInternal("web.codex.adoptedContentKeys", Set.of(CANONICAL + "#" + version));
        TraceStore.putInternal("web.legacy.adoptedContentKeys", Set.of(key(LEGACY)));

        assertThat(lanes(web(CODEX + " Extracted page context.", Map.of(
                "provider", "brave", "contentVersion", version, "sourceRevision", "stale"))))
                .isEqualTo("CODEX_WEB");
    }

    @Test
    void creditsOnlyLegacyWhenTheCodexVersionDoesNotSurvive() {
        sharedUrlReceipts();
        String version = SameUrlEvidenceReconciler.contentVersionHash(LEGACY);
        TraceStore.putInternal("web.legacy.adoptedContentKeys", Set.of(CANONICAL + "#" + version));
        TraceStore.putInternal("web.reconcile.conflictContentKeys", Set.of(key(CODEX), key(LEGACY)));

        assertThat(lanes(web(LEGACY + " Extracted page context.", Map.of(
                "provider", "codex_auth", "sourceRevision", version)))).isEqualTo("LEGACY_WEB");
    }

    @Test
    void creditsOnlyTheCitedVersionWhenTwoWebLanesShareAUrl() {
        sharedUrlReceipts();
        TraceStore.putInternal("web.legacy.adoptedContentKeys", Set.of(key(LEGACY)));
        TraceStore.putInternal("web.codex.adoptedContentKeys", Set.of(key(CODEX)));
        var legacy = web(LEGACY, Map.of("provider", "exa"));
        var codex = web(CODEX, Map.of("provider", "codex_auth"));

        assertThat(lanesFor(List.of(webCitation(1)), legacy, codex)).isEqualTo("LEGACY_WEB");
        assertThat(lanesFor(List.of(webCitation(2)), legacy, codex)).isEqualTo("CODEX_WEB");
        assertThat(lanes(legacy, codex)).isEqualTo("LEGACY_WEB,CODEX_WEB");
    }

    @Test
    void creditsBothLanesWhenBothConflictingVersionsSurvive() {
        sharedUrlReceipts();
        TraceStore.putInternal("web.legacy.adoptedContentKeys", Set.of(key(LEGACY)));
        TraceStore.putInternal("web.reconcile.conflictContentKeys", Set.of(key(CODEX), key(LEGACY)));

        assertThat(lanes(web(LEGACY, Map.of()), web(CODEX, Map.of()))).isEqualTo("LEGACY_WEB,CODEX_WEB");
    }

    @Test
    void preservesUrlAndProviderMatchingWithoutVersionReceipts() {
        sharedUrlReceipts();
        assertThat(lanes(web(LEGACY, Map.of()))).isEqualTo("CODEX_WEB,LEGACY_WEB");

        TraceStore.putInternal("web.codex.sourceUrls", Set.of());
        TraceStore.putInternal("web.legacy.sourceUrls", Set.of());
        assertThat(lanes(web(LEGACY, Map.of("provider", "brave")))).isEqualTo("LEGACY_WEB");
        assertThat(lanes(web(CODEX, Map.of("provider", "codex_auth")))).isEqualTo("CODEX_WEB");
    }

    @Test
    void creditsOpenAiOnlyForTheCitedPassageVersion() {
        TraceStore.putInternal("web.openai.adoptedContentKeys", Set.of(key(OPENAI)));
        TraceStore.putInternal("web.openai.sourceUrls", Set.of(CANONICAL));
        var openAi = web(OPENAI, OPENAI_ORIGIN);
        var legacy = web(LEGACY, Map.of("provider", "brave"));

        assertThat(lanesFor(List.of(webCitation(1)), openAi, legacy)).isEqualTo("OPENAI_WEB");
        assertThat(lanesFor(List.of(webCitation(2)), openAi, legacy)).isEqualTo("LEGACY_WEB");
        assertThat(lanesFor(List.of(), openAi, legacy)).isNull();
        assertThat(lanesFor(List.of(webCitation(1), webCitation(2)), openAi, legacy))
                .isEqualTo("OPENAI_WEB,LEGACY_WEB");
    }

    @Test
    void keepsBraveOriginWhenUnusedOpenAiPrefetchHasIdenticalUrlAndBody() {
        TraceStore.putInternal("web.openai.adoptedContentKeys", Set.of(key(OPENAI)));
        assertThat(lanesFor(List.of(webCitation(1)), web(OPENAI, Map.of("provider", "brave"))))
                .isEqualTo("LEGACY_WEB");
    }

    @Test
    void sharedPrefetchAdmitsOnlyTheRetainedOpenAiResultInstance() {
        String query = "basic pricing";
        String openAiResult = "Title: Pricing\n" + OPENAI + "\nURL: " + URL;
        String sameTextFromAnotherSearch = new String(openAiResult);
        TraceStore.putInternal("web.openai.adoptedContentKeys", Set.of(key(openAiResult)));
        TraceStore.putInternal("web.openai.adoptedSnippetReferences", List.of(new WeakReference<>(openAiResult)));
        var meta = Map.<String, Object>of("prefetch.web.query", query,
                "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query),
                "prefetch.web.snippets", List.copyOf(List.of(openAiResult, sameTextFromAnotherSearch)));

        var documents = ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 2);
        assertThat(documents).hasSize(2);
        assertThat(documents.get(0).textSegment().metadata().getString("provider")).isEqualTo("openai");
        assertThat(documents.get(1).textSegment().metadata().getString("openaiAdopted")).isNull();
        assertThat(TraceStore.getAll()).doesNotContainKeys("web.openai.adoptedSnippetReferences", "web.openai.adoptedContentKeys");
    }

    @Test
    void neverCreditsOpenAiForAChangedBodyEvenWithCopiedProviderMetadata() {
        TraceStore.putInternal("web.openai.adoptedContentKeys", Set.of(key(OPENAI)));
        TraceStore.putInternal("web.openai.sourceUrls", Set.of(CANONICAL));
        var changed = web(LEGACY, Map.of("provider", "openai", "openaiAdopted", "true",
                "contentVersion", SameUrlEvidenceReconciler.contentVersionHash(OPENAI)));

        assertThat(lanesFor(List.of(webCitation(1)), changed)).isNull();
    }

    @Test
    void creditsAnOpenAiExcerptOnlyWhenItsOriginalBodyCanBeVerified() {
        TraceStore.putInternal("web.openai.adoptedContentKeys", Set.of(key(OPENAI)));
        String originalHash = org.apache.commons.codec.digest.DigestUtils.sha256Hex(OPENAI).substring(0, 16);
        var excerpt = web("Basic costs USD 21.", Map.of("provider", "openai", "openaiAdopted", "true",
                "_nova.compressed", "true", "_nova.origHash", originalHash));
        var citations = List.of(webCitation(1));

        assertThat(lanesForOriginals(citations, List.of(web(OPENAI, OPENAI_ORIGIN)), excerpt)).isEqualTo("OPENAI_WEB");
        assertThat(lanesForOriginals(citations, List.of(web(OPENAI, Map.of())), excerpt)).isNull();
        assertThat(lanesForOriginals(citations, List.of(web(LEGACY, OPENAI_ORIGIN)), excerpt)).isNull();
    }

    @Test
    void reportsObtainedAndFilteredOpenAiEvidenceOnlyForTheMatchingRequest() {
        String requestHash = SafeRedactor.hashValue("lineage-current-request");
        TraceStore.put("prompt.webCount", 0);
        TraceStore.put("prompt.ragCount", 0);
        recordNoDeliveredEvidence("OK", 1, SafeRedactor.hashValue("lineage-other-request"), requestHash);
        assertThat(TraceStore.get("chat.evidence.deliveryState")).isEqualTo("NOT_OBSERVED");
        recordNoDeliveredEvidence("NO_CITATIONS", 0, requestHash, requestHash);
        assertThat(TraceStore.get("chat.evidence.deliveryState")).isEqualTo("NOT_OBSERVED");
        recordNoDeliveredEvidence("OK", 1, requestHash, requestHash);
        assertThat(TraceStore.get("chat.evidence.deliveryState")).isEqualTo("FILTERED_BEFORE_PROMPT");
        assertThat(TraceStore.get("rag.attribution.contributingLanes")).isNull();
    }

    @Test
    void identifiesObservedPromptContextThatDidNotProduceAPublicCitation() {
        String requestHash = SafeRedactor.hashValue("lineage-prompt-context");
        for (String countKey : List.of("prompt.webCount", "prompt.ragCount")) {
            TraceStore.clear();
            TraceStore.put(countKey, 1);
            recordNoDeliveredEvidence("OK", 1, requestHash, requestHash);
            Object delivery = TraceStore.get("chat.evidence.deliveryState");
            assertThat(delivery).isEqualTo("PROMPT_CONTEXT_WITHOUT_PROMOTION");
            var trace = AnswerExecutionTrace.capture(Map.of("chat.evidence.deliveryState", delivery), null, true, 10L);
            assertThat(AnswerExecutionTrace.decode(trace.encode()).facts())
                    .containsEntry("chat.evidence.deliveryState", "PROMPT_CONTEXT_WITHOUT_PROMOTION");
        }
    }

    @Test
    void distinguishesMissingPromptCountsAndBoundLegacyReceipts() {
        String requestHash = SafeRedactor.hashValue("lineage-legacy-request");
        TraceStore.put("prompt.citableEvidenceCount", 1);
        recordNoDeliveredEvidence("OK", 1, requestHash, requestHash);
        assertThat(TraceStore.get("chat.evidence.deliveryState")).isEqualTo("NOT_OBSERVED");

        assertThat(legacyDeliveryState(requestHash, "brave", List.of(Map.of("outcome", "OK",
                "failureReason", "true_zero", "returnedCount", 0)))).isEqualTo("NO_RAW_RESULTS");
        assertThat(legacyDeliveryState(requestHash, "brave", List.of(Map.of("outcome", "OK",
                "failureReason", "none", "returnedCount", 4)))).isEqualTo("FILTERED_BEFORE_PROMPT");
        assertThat(legacyDeliveryState(requestHash, "naver", List.of(Map.of("failureClass", "TRUE_ZERO",
                "rawCount", 0)))).isEqualTo("NO_RAW_RESULTS");
        assertThat(legacyDeliveryState(requestHash, "naver", List.of(Map.of("failureClass", "FILTER_ZERO",
                "rawCount", 4)))).isEqualTo("FILTERED_BEFORE_PROMPT");
    }

    @Test
    void providerFailuresAndCachePlaceholdersDoNotEstablishZeroRawResults() {
        String requestHash = SafeRedactor.hashValue("lineage-exa-parsed-counts");
        var empty = Map.of("outcome", "TRUE_ZERO", "returnedCount", 0);
        var parseFailure = Map.of("outcome", "FAIL_SOFT", "returnedCount", 0);
        var cache = Map.of("outcome", "CACHE_HIT", "cacheHit", true, "httpStatus", 0,
                "returnedCount", 0, "afterFilterCount", 3);
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(parseFailure))).isEqualTo("NOT_OBSERVED");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(cache))).isEqualTo("NOT_OBSERVED");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(empty, parseFailure))).isEqualTo("NOT_OBSERVED");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(empty, cache))).isEqualTo("NOT_OBSERVED");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(empty))).isEqualTo("NO_RAW_RESULTS");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(parseFailure,
                Map.of("outcome", "FILTER_ZERO", "returnedCount", 4)))).isEqualTo("FILTERED_BEFORE_PROMPT");
        assertThat(legacyDeliveryState(requestHash, "exa", List.of(empty,
                Map.of("requestId", SafeRedactor.hashValue("lineage-other"), "outcome", "FAIL_SOFT"))))
                .isEqualTo("NO_RAW_RESULTS");
        assertThat(legacyDeliveryState(requestHash, "brave", List.of(Map.of("outcome", "OK",
                "failureReason", "no-web-section", "returnedCount", 0)))).isEqualTo("NOT_OBSERVED");
    }

    @Test
    void roundTripsOpenAiEvidenceLaneThroughThePublicReceipt() {
        var trace = AnswerExecutionTrace.capture(Map.of("rag.attribution.contributingLanes", "OPENAI_WEB,LEGACY_WEB"),
                null, true, 10L);

        assertThat(AnswerExecutionTrace.decode(trace.encode()).facts())
                .containsEntry("rag.attribution.contributingLanes", "OPENAI_WEB,LEGACY_WEB");
    }

    @Test
    void freshnessAndVolatilityRespectExistingStreamingGates() {
        assertThat(streams(AnswerMode.BALANCED, "STABLE", "CONFLICT_DETECTED")).isFalse();
        assertThat(streams(AnswerMode.BALANCED, "VOLATILE_FACT", "FRESH_VERIFIED")).isFalse();
        for (String freshness : List.of("FRESH_VERIFIED", "BASELINE_GROUNDED")) {
            assertThat(streams(AnswerMode.BALANCED, "STABLE", freshness)).isTrue();
            assertThat(streams(AnswerMode.FACT, "STABLE", freshness)).isFalse();
        }
    }

    private static void recordNoDeliveredEvidence(String outcome, int results, String receiptHash, String requestHash) {
        TraceStore.put("requestId", requestHash);
        TraceStore.put("web.openai.attempt.runs", List.of(Map.of("provider", "openai", "receiptKind", "responses_web_search",
                "outcome", outcome, "requestId", receiptHash, "httpStatus", 200, "nativeSearchCompleted", true,
                "resultCount", results)));
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "APPROVE",
                "verification_passed", true, false, true);
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(),
                true, List.of(), release, false, false, false);
    }

    private static Object legacyDeliveryState(String requestHash, String provider, List<Map<String, ?>> receipts) {
        TraceStore.clear();
        TraceStore.put("requestId", requestHash);
        TraceStore.put("prompt.webCount", 0);
        TraceStore.put("prompt.ragCount", 0);
        String key = "web." + provider + ("naver".equals(provider) ? ".filter.runs" : ".attempt.runs");
        TraceStore.put(key, receipts.stream().map(facts -> {
            var receipt = new HashMap<String, Object>(Map.of("provider", provider, "requestId", requestHash,
                    "clientAttemptObserved", true, "providerReceiptObserved", true, "httpStatus", 200));
            receipt.putAll(facts);
            return receipt;
        }).toList());
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "APPROVE",
                "verification_passed", true, false, true);
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(), true,
                List.of(), release, false, false, false);
        return TraceStore.get("chat.evidence.deliveryState");
    }

    private static boolean streams(AnswerMode mode, String volatility, String freshness) {
        return ChatWorkflow.permitsPublicChatLiveStreaming(new ChatRequestDto(), mode, "LOW",
                false, false, false, false, false, volatility, freshness);
    }

    private static void sharedUrlReceipts() {
        TraceStore.putInternal("web.codex.sourceUrls", Set.of(CANONICAL));
        TraceStore.putInternal("web.legacy.sourceUrls", Set.of(CANONICAL));
    }

    private static String key(String text) {
        return SameUrlEvidenceReconciler.evidenceContentKey(CANONICAL, text);
    }

    private static Content web(String text, Map<String, Object> attributes) {
        var metadata = new HashMap<>(attributes);
        metadata.put("url", URL);
        return Content.from(TextSegment.from(text, Metadata.from(metadata)));
    }

    private static String lanes(Content... documents) {
        var citations = java.util.stream.IntStream.rangeClosed(1, documents.length)
                .mapToObj(ChatWorkflowContributingLanesAndStreamingTest::webCitation).toList();
        return lanesFor(citations, documents);
    }

    private static RagEvidenceMetadata webCitation(int rank) {
        return new RagEvidenceMetadata("W" + rank, "WEB", "Pricing", URL, null, null, null, rank, null, null);
    }

    private static String lanesFor(List<RagEvidenceMetadata> citations, Content... documents) {
        return lanesForOriginals(citations, List.of(), documents);
    }

    @SuppressWarnings({"rawtypes", "unchecked"})
    private static String lanesForOriginals(List<RagEvidenceMetadata> citations, List<Content> originals,
            Content... documents) {
        Class<? extends Enum> stateType = (Class<? extends Enum>) java.util.Arrays.stream(
                ChatWorkflow.class.getDeclaredClasses())
                .filter(type -> type.getSimpleName().equals("SubsystemState")).findFirst().orElseThrow();
        Enum<?> verified = Enum.valueOf(stateType, "VERIFIED_OK");
        return ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "contributingLanes", citations,
                List.of(documents), true, verified, verified, originals);
    }
}
