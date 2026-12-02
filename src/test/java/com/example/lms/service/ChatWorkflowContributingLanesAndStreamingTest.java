package com.example.lms.service;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.SameUrlEvidenceReconciler;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;

class ChatWorkflowContributingLanesAndStreamingTest {
    private static final String URL = "https://docs.example.com/pricing";
    private static final String LEGACY = "Basic costs USD 15/month.";
    private static final String CODEX = "Basic costs USD 19/month.";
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
    void freshnessAndVolatilityRespectExistingStreamingGates() {
        assertThat(streams(AnswerMode.BALANCED, "STABLE", "CONFLICT_DETECTED")).isFalse();
        assertThat(streams(AnswerMode.BALANCED, "VOLATILE_FACT", "FRESH_VERIFIED")).isFalse();
        for (String freshness : List.of("FRESH_VERIFIED", "BASELINE_GROUNDED")) {
            assertThat(streams(AnswerMode.BALANCED, "STABLE", freshness)).isTrue();
            assertThat(streams(AnswerMode.FACT, "STABLE", freshness)).isFalse();
        }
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

    @SuppressWarnings({"rawtypes", "unchecked"})
    private static String lanes(Content... documents) {
        Class<? extends Enum> stateType = (Class<? extends Enum>) java.util.Arrays.stream(
                ChatWorkflow.class.getDeclaredClasses())
                .filter(type -> type.getSimpleName().equals("SubsystemState")).findFirst().orElseThrow();
        Enum<?> verified = Enum.valueOf(stateType, "VERIFIED_OK");
        var citation = new RagEvidenceMetadata("V1", "WEB", "Pricing", URL, null, null, null, 1, null, null);
        return ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "contributingLanes", List.of(citation),
                List.of(documents), true, verified, verified);
    }
}
