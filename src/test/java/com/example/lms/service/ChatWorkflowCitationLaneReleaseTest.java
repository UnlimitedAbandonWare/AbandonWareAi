package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatWorkflowCitationLaneReleaseTest {

    @Test
    void adaptiveMixedTurnAllowsVerifiedWebBesidePositivelyEmptyOptionalRag() {
        var contract = mixedContract();
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                List.of(webEvidence("W1", "https://example.org/danika")),
                1, 1, 0, 0, 0, 0);
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);

        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT,
                ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), false, contract, receipts));
    }

    @Test
    void automaticWebKeepsApprovedCitationsWhenDefaultRagIsConfirmedEmpty() {
        var contract = ChatWorkflow.buildRetrievalReleaseContract(new ChatRequestDto(),
                new ChatRequestDto.RetrievalRequestIntent(null, true), true, true, false);
        var promotion = promotedWebOnly();
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.NOT_REQUESTED,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "draft [W1]", "APPROVE", "verification_accepted", true, false, true, promotion.evidence());

        var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), false, contract, receipts);
        var decision = ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, false, promotion, contract, receipts);

        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT, state);
        assertEquals("APPROVE", decision.releaseStatus());
        assertTrue(decision.releaseAllowed());
        assertEquals(promotion.evidence(), decision.releasedEvidence());

        var missingReceipt = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.NOT_REQUESTED,
                ChatWorkflow.LaneOutcome.MISSING,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var missingState = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, promotion.evidence(), false, contract, missingReceipt);
        var adaptive = ChatWorkflow.applyEvidenceReleasePolicy(
                approved, missingState, false, false, false, promotion, contract, missingReceipt);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, missingState);
        assertEquals("UNVERIFIED", adaptive.releaseStatus());
        assertTrue(adaptive.releaseAllowed());
    }

    @Test
    void keepsVerifiedWebSubsetWhenOptionalRagWasNotAttempted() {
        var optional = new ChatWorkflow.RetrievalReleaseContract(true, true, true, true, true, false, true, false);
        var promotion = promotedWebOnly();
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "The schedule was published [W1].", "APPROVE", "verification_accepted",
                true, false, true, promotion.evidence());
        var webOnly = new ChatWorkflow.RetrievalLaneReceipts(ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED, ChatWorkflow.LaneOutcome.NOT_REQUESTED);

        var strict = ChatWorkflow.buildRetrievalReleaseContract(new ChatRequestDto(),
                new ChatRequestDto.RetrievalRequestIntent(true, true), true, true, true);
        var strictState = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, promotion.evidence(), false, strict, webOnly, false, true);
        var held = ChatWorkflow.applyEvidenceReleasePolicy(approved, strictState, true, false, false,
                promotion, strict, webOnly);
        assertEquals("HOLD", held.releaseStatus());
        assertFalse(held.releaseAllowed());
        assertEquals(List.of(), held.releasedEvidence());

        var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), false, optional, webOnly);
        var released = ChatWorkflow.applyEvidenceReleasePolicy(approved, state, false, false, false,
                promotion, optional, webOnly);
        assertTrue(released.releaseAllowed());
        assertTrue(released.content().contains(approved.content()));
        assertEquals(promotion.evidence(), released.releasedEvidence(),
                "An explicit optional-lane skip must preserve the already verified Web citation");
    }

    @Test
    void automaticWebHoldsWhenScopedOrRequiredRagIsConfirmedEmpty() {
        var contract = ChatWorkflow.buildRetrievalReleaseContract(new ChatRequestDto(),
                new ChatRequestDto.RetrievalRequestIntent(null, true), true, true, false);
        var promotion = promotedWebOnly();
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.NOT_REQUESTED,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "draft [W1]", "APPROVE", "verification_accepted", true, false, true, promotion.evidence());

        for (boolean evidenceRequired : List.of(false, true)) {
            boolean scopeBound = !evidenceRequired;
            var state = ChatWorkflow.deriveEvidenceReleaseState(
                    promotion, promotion.evidence(), false, contract, receipts, scopeBound, evidenceRequired);
            var decision = ChatWorkflow.applyEvidenceReleasePolicy(
                    approved, state, evidenceRequired, false, scopeBound, promotion, contract, receipts);

            assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, state);
            assertEquals("HOLD", decision.releaseStatus());
            assertFalse(decision.releaseAllowed());
        }
    }

    @Test
    void explicitWebAndRagHoldsWhenOnlyWebHasEvidence() {
        var contract = new ChatWorkflow.RetrievalReleaseContract(
                true, true, true, true, true, false, true, true);
        var promotion = promotedWebOnly();
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "draft", "APPROVE", "verification_accepted", true, false, true);

        var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), false, contract, receipts);
        var decision = ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, false, promotion, contract, receipts);

        assertEquals("HOLD", decision.releaseStatus());
        assertFalse(decision.releaseAllowed());
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, state);

        var missingRagReceipt = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.MISSING,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var missingState = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, promotion.evidence(), false, contract, missingRagReceipt);
        var adaptive = ChatWorkflow.applyEvidenceReleasePolicy(
                approved, missingState, false, false, false, promotion, contract, missingRagReceipt);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, missingState);
        assertEquals("evidence_unverified_release", adaptive.reasonCode());
        assertTrue(adaptive.releaseAllowed());
    }

    @Test
    void missingFailedExhaustedRejectedOrLateLaneDataFailsClosed() {
        var contract = mixedContract();
        var promotion = promotedWebOnly();
        for (var vectorOutcome : List.of(
                ChatWorkflow.LaneOutcome.MISSING,
                ChatWorkflow.LaneOutcome.FAILED,
                ChatWorkflow.LaneOutcome.EXHAUSTED,
                ChatWorkflow.LaneOutcome.REJECTED,
                ChatWorkflow.LaneOutcome.UNKNOWN)) {
            var receipts = new ChatWorkflow.RetrievalLaneReceipts(
                    ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE, vectorOutcome,
                    ChatWorkflow.LaneOutcome.NOT_REQUESTED);
            assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                    ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), false, contract, receipts),
                    vectorOutcome.name());
        }
        var emptyReceipt = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(promotion, promotion.evidence(), true, contract, emptyReceipt));
    }

    @Test
    void ragOnlyAcceptsTheExactPromotedGraphAttachmentButNotAnotherRevisionOrMissingWeb() {
        var ragOnly = new ChatWorkflow.RetrievalReleaseContract(
                true, false, true, false, true, false, false, true);
        var attachment = new RagEvidenceMetadata.AttachmentProvenance(
                "attachment:aa2f3f20-09a2-41af-a154-097704ee2950", 1L, "relations.txt", "DATA_ONLY", "chunk:1");
        var graph = new RagEvidenceMetadata("V1", "KG", "relations.txt", null, null,
                null, null, 1, null, null, attachment);
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                List.of(graph), 0, 0, 1, 1, 0, 0);
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(ChatWorkflow.LaneOutcome.MISSING,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED, ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE);
        var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, List.of(graph), false, ragOnly, receipts);
        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT, state);
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "A connects to B. [V1]", "APPROVE", "verification_accepted", true, false, true, List.of(graph));
        assertEquals(approved, ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, false, promotion, ragOnly, receipts));

        var otherRevision = new RagEvidenceMetadata.AttachmentProvenance(
                attachment.sourceId(), 2L, attachment.filename(), attachment.role(), attachment.locator());
        var replaced = new RagEvidenceMetadata("V1", "KG", "relations.txt", null, null,
                null, null, 1, null, null, otherRevision);
        var untyped = new RagEvidenceMetadata("V1", "KG", "relations.txt", null, null,
                null, null, 1, null, null);
        for (var item : List.of(replaced, untyped)) {
            assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                    ChatWorkflow.deriveEvidenceReleaseState(promotion, List.of(item), false, ragOnly, receipts));
        }
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(promotion, List.of(graph), false, mixedContract(), receipts));
    }

    @Test
    void ragOnlyStrictOwnerScopedAndEvidenceOnlyHoldsArePreserved() {
        var ragOnly = new ChatWorkflow.RetrievalReleaseContract(
                true, false, true, false, true, false, false, true);
        var empty = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR,
                List.of(), 0, 0, 0, 0, 0, 0);
        var emptyRag = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.NOT_REQUESTED,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        assertEquals(ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                ChatWorkflow.deriveEvidenceReleaseState(empty, List.of(), false, ragOnly, emptyRag));

        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                "draft", "APPROVE", "verification_accepted", true, false, true);
        var requiredHold = ChatWorkflow.applyEvidenceReleasePolicy(approved,
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, true, false);
        assertFalse(requiredHold.releaseAllowed());
        assertEquals("evidence_release_metadata_incomplete", requiredHold.reasonCode());

        var scopedHold = ChatWorkflow.applyEvidenceReleasePolicy(approved,
                ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY, false, false, true, empty, ragOnly);
        assertFalse(scopedHold.releaseAllowed());
        assertTrue(scopedHold.reasonCode().startsWith("evidence_scope_"));
    }

    @Test
    void emptyMixedResultRequiresTerminalReceiptsRatherThanMissingMetadata() {
        var contract = mixedContract();
        var empty = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
        var rejected = new ChatWorkflow.RetrievalLaneReceipts(
                ChatWorkflow.LaneOutcome.REJECTED,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY,
                ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(empty, List.of(), false, contract, rejected));
    }

    @Test
    void combinedSourceOnlySubsetPublishesZeroCitationsAndDeniesDurableMemory() {
        var guidance = new ChatWorkflow.FinalVerificationReleaseDecision(
                "guidance", "UNVERIFIED", "verification_insufficient_guidance", true, false, false, List.of());
        assertEquals("fallback", ChatWorkflow.finalAnswerPipelineStatus(false, guidance));
        assertEquals("release_unverified", ChatWorkflow.finalAnswerPipelineAction(false, guidance));
        assertEquals("verification_insufficient_guidance", ChatWorkflow.finalAnswerPipelineReason(false, guidance));
        assertTrue(guidance.releasedEvidence().isEmpty());
        assertFalse(guidance.knowledgeWriteAllowed());
    }

    private static ChatWorkflow.RetrievalReleaseContract mixedContract() {
        return new ChatWorkflow.RetrievalReleaseContract(
                true, true, true, true, true, false, false, false);
    }

    private static RagEvidenceAttributionService.PromotionResult promotedWebOnly() {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                List.of(webEvidence("W1", "https://example.org/danika")),
                1, 1, 0, 0, 0, 0);
    }

    private static RagEvidenceMetadata webEvidence(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", "Release", url, null, null, null, 1, null, null);
    }
}
