package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatWorkflowIdentityReleaseTest {
    @Test
    void replacesGenericInsufficientGuidanceWithAnIdentityStatus() {
        var generic = new ChatWorkflow.FinalVerificationReleaseDecision(
                "검증을 마치지 못했습니다.", "UNVERIFIED", "verification_insufficient_guidance",
                true, false, false);

        var decision = ChatWorkflow.applyUnresolvedIdentityRelease(generic, "Vexori", true, false);

        assertEquals("unresolved_identity_clarification_required", decision.reasonCode());
        assertTrue(decision.content().contains("Vexori"));
        assertTrue(decision.content().contains("정확한 대상을 확인하지 못했어요"));
        assertFalse(decision.content().contains("?"));
        assertFalse(decision.knowledgeWriteAllowed());
        assertSame(generic, ChatWorkflow.applyUnresolvedIdentityRelease(generic, "Vexori", true, true));
    }

    @Test
    void requiresTheExactIdentityInAnAdmittedPassage() {
        var citation = new RagEvidenceMetadata(
                "W1", "WEB", "Fictional glossary", "https://example.org/entry", null,
                null, null, 1, null, null);
        var unrelated = new RelationPassage(citation, "Vexoria describes a different fictional subject.");
        var locatorOnly = new RelationPassage(citation, "See https://example.org/Vexori for an index.");
        var exact = new RelationPassage(citation, "Vexori는 이 자료에서 다루는 가상의 인물이다.");

        assertFalse(ChatWorkflow.admittedIdentityMention("Vexori", List.of()));
        assertFalse(ChatWorkflow.admittedIdentityMention("Vexori", List.of(unrelated, locatorOnly)));
        assertTrue(ChatWorkflow.admittedIdentityMention("Vexori", List.of(unrelated, exact)));
    }

    @Test
    void anIncidentalExactMentionDoesNotResolveTheIdentity() {
        var citation = new RagEvidenceMetadata(
                "W1", "WEB", "Discussion", "https://example.org/discussion", null,
                null, null, 1, null, null);
        var incidental = new RelationPassage(citation, "Vexori was suggested as an unrelated example.");
        var unverified = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Vexori는 특정 제품의 이름입니다.", "UNVERIFIED", "evidence_unverified_release",
                true, false, false);

        boolean hasEvidence = ChatWorkflow.admittedIdentityMention("Vexori", List.of(incidental));
        var decision = ChatWorkflow.applyUnresolvedIdentityRelease(unverified, "Vexori", false, hasEvidence);

        assertEquals("unresolved_identity_clarification_required", decision.reasonCode());
        assertTrue(decision.content().contains("정확한 대상을 확인하지 못했어요"));
        assertFalse(decision.content().contains("특정 제품의 이름입니다"));
        assertFalse(decision.knowledgeWriteAllowed());
    }


    @Test
    void replacesUnverifiedHomonymDraftWithClarificationAndDeniesDurableMemory() {
        var unverified = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Hebi(へび, 蛇)는 일본어로 '뱀'이라는 뜻이야. 나루토에서 사스케 팀 이름이기도 해.",
                "UNVERIFIED",
                "evidence_unverified_release",
                true,
                false,
                false);

        var decision = ChatWorkflow.applyUnresolvedIdentityRelease(unverified, "Hebi", false, false);
        assertEquals("UNVERIFIED", decision.releaseStatus());
        assertEquals("unresolved_identity_clarification_required", decision.reasonCode());
        assertTrue(decision.releaseAllowed());
        assertTrue(decision.evidencePolicyApplied());
        assertFalse(decision.knowledgeWriteAllowed());
        assertTrue(decision.content().contains("Hebi"));
        assertTrue(decision.content().contains("확인하지 못했어요"));
        assertFalse(decision.content().contains("나루토"));
    }

    @Test
    void replacesDraftClarificationAndPreservesEvidencedResponses() {
        var clarifying = new ChatWorkflow.FinalVerificationReleaseDecision(
                "지금은 검색으로 대상을 확인하지 못했어요. 어느 맥락에서 보셨는지 알려주시면 설명해 드릴게요.",
                "UNVERIFIED",
                "evidence_unverified_release",
                true,
                false,
                false);
        var preserved = ChatWorkflow.applyUnresolvedIdentityRelease(clarifying, "Hebi", false, false);
        assertEquals("unresolved_identity_clarification_required", preserved.reasonCode());
        assertTrue(preserved.content().contains("Hebi"));
        assertTrue(preserved.content().contains("정확한 대상을 확인하지 못했어요"));
        assertFalse(preserved.content().contains("알려주시면"));
        assertFalse(preserved.content().contains("검색으로"));
        assertFalse(preserved.knowledgeWriteAllowed());

        assertSame(clarifying, ChatWorkflow.applyUnresolvedIdentityRelease(clarifying, "Hebi", true, true));

        var hold = new ChatWorkflow.FinalVerificationReleaseDecision(
                "evidence_needed", "HOLD", "evidence_required_empty", false, true, false);
        assertSame(hold, ChatWorkflow.applyUnresolvedIdentityRelease(hold, "Hebi", false, false));

        var subset = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Verified subset", "UNVERIFIED", "verification_supported_subset", true, false, false);
        assertSame(subset, ChatWorkflow.applyUnresolvedIdentityRelease(subset, "Hebi", false, false));

        var citation = new RagEvidenceMetadata(
                "W1", "WEB", "Official notice", "https://example.org/update", null, null, null, 1, null, null);
        var citedExcerpt = new ChatWorkflow.FinalVerificationReleaseDecision(
                "The publisher announced the next update. [W1]", "UNVERIFIED",
                "verification_insufficient_guidance", true, false, false, List.of(citation));
        assertSame(citedExcerpt, ChatWorkflow.applyUnresolvedIdentityRelease(citedExcerpt, "Hebi", false, false));
    }
}
