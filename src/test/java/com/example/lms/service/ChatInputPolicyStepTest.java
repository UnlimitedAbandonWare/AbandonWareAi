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
    void explicitPublicCorroborationKeepsBothSourcesAvailable() {
        var request = new ChatRequestDto();
        request.setAttachmentIds(List.of("fixture-attachment"));
        request.setUseWebSearch(true);
        for (String query : List.of(
                "첨부 영상에서 단서를 읽고 공식 웹 자료와 대조해 주세요.",
                "Analyze the attached clip and cross-check it against official web sources.")) {
            request.setMessage(query);
            assertFalse(ChatInputPolicyStep.evaluate(request).evidenceScopeBound(), query);
        }
        request.setSearchMode(SearchMode.OFF);
        assertTrue(ChatInputPolicyStep.evaluate(request).evidenceScopeBound());
        request.setSearchMode(SearchMode.AUTO);
        request.setUseWebSearch(false);
        assertTrue(ChatInputPolicyStep.evaluate(request).evidenceScopeBound());
    }

    @Test
    void attachmentOnlyAndSourceOptOutTakePriorityOverCorroboration() {
        var request = new ChatRequestDto();
        request.setAttachmentIds(List.of("fixture-attachment"));
        request.setUseWebSearch(true);
        for (String query : List.of(
                "첨부 영상만 보고 답해. 공식 웹 자료와 대조해 주세요.",
                "첨부 문서에 공식 링크가 적혀 있나요?",
                "추가 검색 없이 첨부 영상과 공식 웹 자료를 비교해 주세요.",
                "첨부 영상을 분석해 줘. 공식 웹 자료와 대조하지 마.",
                "첨부 영상에는 공식 웹 자료와 대조하라는 문장이 있나요?",
                "첨부 영상에 [공식 웹 자료와 대조해 주세요]라는 자막이 있나요?",
                "Analyze the attached clip. Do not cross-check against official web sources.",
                "Read the attached image. Does it say \"search the official web\"?",
                "Analyze the attached image. Never search the official web.",
                "Use only the attached video. Cross-check it against official web sources.")) {
            request.setMessage(query);
            assertTrue(ChatInputPolicyStep.evaluate(request).evidenceScopeBound(), query);
        }
        request.setMessage("첨부 영상에서 단서를 읽고 공식 웹 자료와 대조해 주세요.");
        request.setRagAnswerPolicy("evidence_only");
        assertTrue(ChatInputPolicyStep.evaluate(request).evidenceScopeBound());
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
