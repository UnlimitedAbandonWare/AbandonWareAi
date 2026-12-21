package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.search.TraceStore;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic citations; exercises the actual release gate and immutable ChatResult metadata. */
class ChatWorkflowEvidence1219TestRelease {
    final RagEvidenceMetadata w1 = new RagEvidenceMetadata("W1", "WEB", "Humidity sensor guide",
            "https://example.org/sensor", null, null, null, 1, 0.9, "test");
    final RagEvidenceMetadata w2 = new RagEvidenceMetadata("W2", "WEB", "Telemetry guide",
            "https://example.org/telemetry", null, null, null, 2, 0.8, "test");
    final List<RagEvidenceMetadata> evidence = List.of(w1, w2);
    final RagEvidenceAttributionService.PromotionResult promotion = new RagEvidenceAttributionService.PromotionResult(
            RagEvidenceAttributionService.PromotionStatus.PROMOTED,
            RagEvidenceAttributionService.PromotionReason.PROMOTED, evidence, 2, 2, 0, 0, 0, 0);
    final RagEvidenceAttributionService attribution = new RagEvidenceAttributionService(null, new CitationGate(false), null);

    @AfterEach void clearTrace() { TraceStore.clear(); }

    private ChatWorkflow.FinalVerificationReleaseDecision base(String reason) {
        return new ChatWorkflow.FinalVerificationReleaseDecision("Binding unresolved", "HOLD", reason, false, false, false);
    }
    private ChatWorkflow.FinalVerificationReleaseDecision release(String draft, String reason) {
        return ChatWorkflow.applyGroundedWebUnverifiedRelease(base(reason), draft, "ALL_ROUNDER", QueryDomain.GENERAL,
                "How does the sensor work?", promotion, evidence, attribution);
    }
    private void onlyW1(String draft) {
        for (String reason : List.of("claim_source_binding_unresolved", "verification_insufficient_guidance")) {
            var result = release(draft, reason);
            assertEquals("grounded_web_unverified_release", result.reasonCode());
            assertEquals(List.of(w1), result.releasedEvidence());
            assertFalse(result.knowledgeWriteAllowed());
            assertEquals("UNVERIFIED", result.releaseStatus());
            var chat = new ChatResult(result.content(), "synthetic-test", true, Set.of(), result.releasedEvidence());
            assertEquals(List.of(w1), chat.evidenceMetadata());
            assertEquals(Set.of("W1"), FinalAnswerPostProcessor.citedWebMarkers(chat.content(), "How does the sensor work?", chat.evidenceMetadata()));
        }
    }
    @Test void fencedW2DoesNotLeakIntoReleasedEvidence() {
        onlyW1("The sensor measures humidity [W1].\n\n```text\n[W2]\n```\n");
    }
    @Test void tildeFenceDoesNotLeak() {
        onlyW1("The sensor measures humidity [W1].\n\n~~~text\n[W2]\n~~~\n");
    }
    @Test void inlineAndHtmlCodeDoNotLeak() {
        onlyW1("The sensor measures humidity [W1]. Use `[W2]` or <code>[W2]</code> as markup.");
    }
    @Test void displayAndInlineMathDoNotLeak() {
        onlyW1("The sensor measures humidity [W1].\n\n$$\nx = [W2]\n$$\n\nAlso $x=[W2]$.");
    }
    @Test void appendixOnlyW2DoesNotLeak() {
        onlyW1("The sensor measures humidity [W1].\n\n### Sources\n- [W1] Humidity sensor guide - https://example.org/sensor\n- [W2] Telemetry guide - https://example.org/telemetry");
    }
    @Test void wrongUrlCannotBindAnApprovedMarker() {
        onlyW1("The sensor measures humidity [W1]. Telemetry [W2](https://example.org/sensor).");
    }
    @Test void realW2BodyCitationSurvives() {
        var result = release("The sensor measures humidity [W1]. Telemetry describes readings [W2].", "claim_source_binding_unresolved");
        assertEquals(evidence, result.releasedEvidence());
        assertEquals(Set.of("W1", "W2"), FinalAnswerPostProcessor.citedWebMarkers(result.content(), "Explain sensor", evidence));
    }
    @Test void codeOnlyCannotPromote() {
        for (String reason : List.of("claim_source_binding_unresolved", "verification_insufficient_guidance")) {
            var base = base(reason);
            var result = ChatWorkflow.applyGroundedWebUnverifiedRelease(base,
                    "The following code demonstrates citations.\n```text\n[W1] [W2]\n```", "ALL_ROUNDER", QueryDomain.GENERAL,
                    "How does the sensor work?", promotion, evidence, attribution);
            assertSame(base, result);
        }
    }
    @Test void strictAndFactStillHold() {
        for (String mode : List.of("FACT", "STRICT")) {
            var base = base("claim_source_binding_unresolved");
            assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base,
                    "The sensor measures humidity [W1].", mode, QueryDomain.GENERAL,
                    "How does the sensor work?", promotion, evidence, attribution));
        }
    }
    @Test void mixedVectorEvidenceRetainsExistingExplicitCitationPolicy() {
        var vector = new RagEvidenceMetadata("V1", "VECTOR", "Internal humidity notes", "vector:1",
                null, null, null, 1, 0.7, "test");
        var mixed = List.of(w1, w2, vector);
        var promoted = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, mixed, 2, 2, 1, 1, 0, 0);
        var result = ChatWorkflow.applyGroundedWebUnverifiedRelease(base("claim_source_binding_unresolved"),
                "The sensor measures humidity [W1]. Internal notes add context [V1].\n```text\n[W2]\n```",
                "ALL_ROUNDER", QueryDomain.GENERAL, "How does the sensor work?", promoted, mixed, attribution);
        assertEquals(List.of(w1, vector), result.releasedEvidence());
    }
    @Test void verifiedSubsetStillRequiresExactRenderedBodyAndBoundUrl() {
        String verified = "The sensor measures humidity [W1](https://example.org/sensor).";
        assertEquals(List.of(w1), ChatWorkflow.retainVerifiedSubsetCitations(verified, verified, evidence));
        assertEquals(List.of(), ChatWorkflow.retainVerifiedSubsetCitations(verified,
                "The sensor measures humidity [W1](https://example.org/telemetry).", evidence));
        assertEquals(List.of(), ChatWorkflow.retainVerifiedSubsetCitations(verified,
                verified + " A second claim [W2](https://example.org/telemetry).", evidence));
    }
}
