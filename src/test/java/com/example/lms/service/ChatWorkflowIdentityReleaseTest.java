package com.example.lms.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatWorkflowIdentityReleaseTest {

    @Test
    void replacesUnverifiedHomonymDraftWithClarificationAndDeniesDurableMemory() {
        var unverified = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Hebi(へび, 蛇)는 일본어로 '뱀'이라는 뜻이야. 나루토에서 사스케 팀 이름이기도 해.",
                "UNVERIFIED",
                "evidence_unverified_release",
                true,
                false,
                false);

        var decision = ChatWorkflow.applyUnresolvedIdentityRelease(unverified, "Hebi", false);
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
    void preservesExistingClarifyingDraftOrEvidencedResponses() {
        var clarifying = new ChatWorkflow.FinalVerificationReleaseDecision(
                "지금은 검색으로 대상을 확인하지 못했어요. 어느 맥락에서 보셨는지 알려주시면 설명해 드릴게요.",
                "UNVERIFIED",
                "evidence_unverified_release",
                true,
                false,
                false);
        var preserved = ChatWorkflow.applyUnresolvedIdentityRelease(clarifying, "Hebi", false);
        assertEquals("unresolved_identity_clarification_required", preserved.reasonCode());
        assertEquals(clarifying.content(), preserved.content());
        assertFalse(preserved.knowledgeWriteAllowed());

        assertSame(clarifying, ChatWorkflow.applyUnresolvedIdentityRelease(clarifying, "Hebi", true));

        var hold = new ChatWorkflow.FinalVerificationReleaseDecision(
                "evidence_needed", "HOLD", "evidence_required_empty", false, true, false);
        assertSame(hold, ChatWorkflow.applyUnresolvedIdentityRelease(hold, "Hebi", false));

        var subset = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Verified subset", "UNVERIFIED", "verification_supported_subset", true, false, false);
        assertSame(subset, ChatWorkflow.applyUnresolvedIdentityRelease(subset, "Hebi", false));
    }
}
