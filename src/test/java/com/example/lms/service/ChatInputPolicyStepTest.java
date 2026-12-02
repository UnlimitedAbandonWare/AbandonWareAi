package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatInputPolicyStepTest {
    @Test
    void missingQueryAndModelKeepExistingEmptyDefaults() {
        var result = ChatInputPolicyStep.evaluate(new ChatRequestDto());

        assertEquals("", result.userQuery());
        assertEquals("", result.requestedModel());
        assertEquals(0, result.attachmentScopeCount());
        assertFalse(result.evidenceScopeBound());
    }

    @Test
    void searchDirectiveAndRequestedModeAreReportedIndependently() {
        var request = new ChatRequestDto();
        request.setMessage("\uCD94\uAC00 \uAC80\uC0C9 \uC5C6\uC774 answer from the conversation.");
        request.setSearchMode(SearchMode.FORCE_LIGHT);
        request.setModel("fixture-model");

        var result = ChatInputPolicyStep.evaluate(request);

        assertTrue(result.explicitNoAdditionalSearch());
        assertTrue(result.forceLightSearchMode());
        assertEquals("fixture-model", result.requestedModel());
        assertEquals(request.getMessage(), result.userQuery());
    }

    @Test
    void attachmentScopeIsEvaluatedOnlyWithAnAttachment() {
        var request = new ChatRequestDto();
        request.setMessage("\uc774 \ubb38\uc11c\ub97c \uc694\uc57d\ud574\uc918");

        assertFalse(ChatInputPolicyStep.evaluate(request).evidenceScopeBound());
        request.setAttachmentIds(List.of("fixture-attachment"));
        var result = ChatInputPolicyStep.evaluate(request);

        assertTrue(result.evidenceScopeBound());
        assertEquals(1, result.attachmentScopeCount());
    }

    @Test
    void explicitMissingEvidenceContractRetainsPrecedenceOverEvidenceOnlyMode() {
        var request = new ChatRequestDto();
        request.setRagAnswerPolicy(" EVIDENCE_ONLY ");
        request.setMessage("What is the fixture value?");

        assertTrue(ChatInputPolicyStep.evaluate(request).evidenceScopeBound());
        request.setMessage("If evidence is missing, answer evidence_needed. What is the fixture value?");
        var result = ChatInputPolicyStep.evaluate(request);

        assertTrue(result.ragEvidenceOnly());
        assertTrue(result.evidenceReleaseRequired());
        assertFalse(result.evidenceScopeBound());
    }
}
