package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.rag.EvidenceAnswerComposer;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatComparisonEvidenceVerificationTest {
    private static final String QUERY = "원신에서 스커크가 세냐, 베스나가 세냐?";
    private static final String LEFT_URL = "https://example.org/skirk";
    private static final String RIGHT_URL = "https://example.org/vesna";
    private static final String LEFT = "스커크는 원신의 근거리 공격을 사용하는 캐릭터다.";
    private static final String RIGHT = "베스나는 원신의 원거리 공격을 사용하는 캐릭터다.";
    private static final List<RagEvidenceMetadata> EVIDENCE =
            List.of(evidence("W1", LEFT_URL), evidence("W2", RIGHT_URL));

    @Test
    void exactComparisonDescriptionsProduceAPartialExcerptWithoutRanking() {
        List<Content> rawWeb = List.of(webDoc(LEFT_URL, LEFT), webDoc(RIGHT_URL, RIGHT));
        var excerpt = EvidenceAnswerComposer.supportedDescriptionExcerpt(QUERY, rawWeb, EVIDENCE).orElseThrow();

        assertAll(
                () -> assertTrue(excerpt.content().contains(LEFT)),
                () -> assertTrue(excerpt.content().contains(RIGHT)),
                () -> assertTrue(excerpt.content().contains("우열은 확인되지 않았습니다")),
                () -> assertEquals(EVIDENCE, excerpt.evidence()));
        var release = ChatWorkflow.applyInsufficientVerificationRelease(
                insufficient(), QUERY, rawWeb, EVIDENCE, false, false);
        assertEquals(excerpt.content(), release.content());
        assertPipeline(release, "fallback", "release_partial", "verification_insufficient_excerpt");
    }

    @Test
    void unconfirmedEntityDoesNotBorrowEvidenceFromANearSpelling() {
        String otherEntity = "베스니는 원신의 원거리 공격을 사용하는 캐릭터다.";
        List<Content> rawWeb = List.of(webDoc(LEFT_URL, LEFT), webDoc(RIGHT_URL, otherEntity));
        var excerpt = EvidenceAnswerComposer.supportedDescriptionExcerpt(QUERY, rawWeb, EVIDENCE).orElseThrow();
        assertAll(
                () -> assertTrue(excerpt.content().contains(LEFT)),
                () -> assertTrue(excerpt.content().contains("베스나: 같은 대상의 설명 근거를 찾지 못했습니다.")),
                () -> assertFalse(excerpt.content().contains("베스니")),
                () -> assertEquals(List.of(EVIDENCE.get(0)), excerpt.evidence()));
    }

    @Test
    void comparisonWithNoSupportReleasesUnverifiedGuidance() {
        String unrelated = "베스니는 원신의 원거리 공격을 사용하는 캐릭터다.";
        List<Content> rawWeb = List.of(webDoc(RIGHT_URL, unrelated));
        List<RagEvidenceMetadata> evidence = List.of(EVIDENCE.get(1));
        assertTrue(EvidenceAnswerComposer.supportedDescriptionExcerpt(QUERY, rawWeb, evidence).isEmpty());
        var release = ChatWorkflow.applyInsufficientVerificationRelease(
                insufficient(), QUERY, rawWeb, evidence, false, false);
        assertEquals("UNVERIFIED", release.releaseStatus());
        assertTrue(release.releasedEvidence().isEmpty());
        assertFalse(release.content().contains("베스니"));
        assertPipeline(release, "fallback", "release_unverified", "verification_insufficient_guidance");
    }

    @Test
    void verifierApprovalPromotesTheFinalAnswer() {
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                LEFT, "APPROVE", "verification_approved", true, false, true);

        assertPipeline(approved, "ok", "promote", "final_answer");
    }

    @Test
    void sseFinalEventSerializesExecutionTraceFactsForUnverifiedEmptyEvidence() {
        Map<String, Object> observedTrace = new LinkedHashMap<>();
        observedTrace.put("prompt.webCount", 5);
        observedTrace.put("finalAnswer.publicEvidenceCount", 0);
        observedTrace.put("finalAnswer.releaseStatus", "UNVERIFIED");
        observedTrace.put("finalAnswer.releaseReason", "verification_insufficient_guidance");
        observedTrace.put("finalAnswer.verificationStatus", "insufficient");
        observedTrace.put("finalAnswer.presentationHeld", false);
        observedTrace.put("factVerifier.terminalStage", "meta_check");
        observedTrace.put("factVerifier.terminalReason", "insufficient");
        observedTrace.put("factVerifier.meta.status", "INSUFFICIENT");
        observedTrace.put("web.brave.attempt.runs", List.of(Map.of(
                "provider", "brave",
                "outcome", "OK",
                "returnedCount", 8,
                "afterFilterCount", 8)));
        observedTrace.put("authorization", "private-sentinel");

        var trace = AnswerExecutionTrace.capture(observedTrace, "gpt-6.2-sol", true, 42L);
        Map<String, Object> persistenceTraceMeta = new LinkedHashMap<>();
        persistenceTraceMeta.put(AnswerExecutionTrace.KEY, trace);

        var event = ChatStreamEvent.doneWithAnswer(
                        "안내 문구", "gpt-6.2-sol", true, 1L, "RAG", 10L, null, List.of(), null)
                .withObservation(persistenceTraceMeta);
        var json = new ObjectMapper().valueToTree(event);
        var facts = json.path("executionTrace").path("facts");
        var firstSearch = json.path("executionTrace").path("searches").get(0);

        assertAll(
                () -> assertEquals("final", json.path("type").asText()),
                () -> assertEquals(5L, facts.path("prompt.webCount").asLong(-1L)),
                () -> assertEquals(0L, facts.path("finalAnswer.publicEvidenceCount").asLong(-1L)),
                () -> assertEquals("UNVERIFIED", facts.path("finalAnswer.releaseStatus").asText()),
                () -> assertEquals("verification_insufficient_guidance",
                        facts.path("finalAnswer.releaseReason").asText()),
                () -> assertEquals("insufficient", facts.path("finalAnswer.verificationStatus").asText()),
                () -> assertFalse(facts.path("finalAnswer.presentationHeld").asBoolean(true)),
                () -> assertEquals("meta_check", facts.path("factVerifier.terminalStage").asText()),
                () -> assertEquals("insufficient", facts.path("factVerifier.terminalReason").asText()),
                () -> assertEquals("INSUFFICIENT", facts.path("factVerifier.meta.status").asText()),
                () -> assertEquals("brave", firstSearch.path("provider").asText()),
                () -> assertEquals("OK", firstSearch.path("outcome").asText()),
                () -> assertEquals(8L, firstSearch.path("returnedCount").asLong(-1L)),
                () -> assertEquals(8L, firstSearch.path("afterFilterCount").asLong(-1L)),
                () -> assertFalse(json.toString().contains("private-sentinel")));
    }

    private static ChatWorkflow.FinalVerificationReleaseDecision insufficient() {
        return new ChatWorkflow.FinalVerificationReleaseDecision(
                "", "INSUFFICIENT", "verification_insufficient", false, false, false);
    }

    private static void assertPipeline(ChatWorkflow.FinalVerificationReleaseDecision release,
            String status, String action, String reason) {
        assertAll(
                () -> assertEquals(status, ChatWorkflow.finalAnswerPipelineStatus(false, release)),
                () -> assertEquals(action, ChatWorkflow.finalAnswerPipelineAction(false, release)),
                () -> assertEquals(reason, ChatWorkflow.finalAnswerPipelineReason(false, release)));
    }

    private static Content webDoc(String url, String body) {
        return Content.from(TextSegment.from(body, Metadata.from(Map.of("url", url, "kind", "WEB"))));
    }

    private static RagEvidenceMetadata evidence(String marker, String source) {
        return new RagEvidenceMetadata(marker, "WEB", "title", source, null,
                null, null, 1, null, "unavailable");
    }
}
