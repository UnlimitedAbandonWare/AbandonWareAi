package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ExecutionObservation;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ForbiddenAction;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatInputPolicyStepTest {
    @ParameterizedTest
    @ValueSource(strings = {
            "Do not search the web.", "Never use the internet.", "No need to look it up.",
            "Skip the external lookup.", "You can omit web browsing.",
            "웹 검색은 하지 않아도 돼요.", "외부 조회는 생략해 주세요.", "검색할 필요는 없어요.",
            "자료 조회는 건너뛰어 줘.", "웹 검색은 안 해도 돼요.", "외부 자료 검색을 생략해 줘."
    })
    void textVetoWinsAcrossInputPolicyAndDecisionEntryPoints(String veto) {
        var service = new SearchDecisionService();
        String currentQuestion = "What is the current temperature in Seoul?";
        String query = currentQuestion + " " + veto;
        var request = ChatRequestDto.builder().message(query).useWebSearch(true)
                .searchMode(SearchMode.FORCE_LIGHT).build();

        assertTrue(service.decideForPublicChatSurface(currentQuestion, SearchMode.AUTO, 5).shouldSearch());
        var publicDecision = service.decideForPublicChatSurface(query, SearchMode.AUTO, 5);
        var adaptiveDecision = service.decideWithConstraints(query, SearchMode.FORCE_LIGHT, 5);
        var plainDecision = service.decide(query, SearchMode.FORCE_LIGHT, null, 5);
        var publicConstraint = publicDecision.constraintDecision();

        assertAll(
                () -> assertTrue(ChatInputPolicyStep.evaluate(request).explicitNoAdditionalSearch()),
                () -> assertFalse(publicDecision.shouldSearch()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, publicDecision.route()),
                () -> assertEquals("explicit_no_search_opt_out", publicDecision.reason()),
                () -> assertEquals(TriConstraint.FORBIDDEN, publicConstraint.webSearchConstraint()),
                () -> assertTrue(publicConstraint.forbiddenActions().contains(ForbiddenAction.WEB_SEARCH)),
                () -> assertTrue(publicConstraint.uncertaintyDisclosureRequired()),
                () -> assertTrue(publicConstraint.verifyExecutionSatisfaction(
                        new ExecutionObservation(true, false, false, false, false, true, false, false))
                        .violations().contains("FORBIDDEN_WEB_SEARCH_EXECUTED")),
                () -> assertFalse(adaptiveDecision.shouldSearch()),
                () -> assertFalse(plainDecision.shouldSearch()),
                () -> assertEquals("explicit_no_search_opt_out", plainDecision.reason()));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "Look up the current temperature in Seoul. The brief says \"no need to search the web\".",
            "Look up the current temperature in Seoul. If you do not need to search, explain why.",
            "오늘 서울 기온을 웹에서 찾아줘. 검색이 필요 없다는 주장도 검토해 줘.",
            "현재 기온을 조회해 줘. 외부 자료 검색을 건너뛰지 마.",
            "오늘 기온을 검색해 줘. ‘자료 조회는 건너뛰어 줘’라는 문장도 번역해 줘."
    })
    void quotedConditionalAndDescriptiveTextDoNotVetoAnExplicitLookup(String query) {
        var request = ChatRequestDto.builder().message(query).useWebSearch(true).build();
        assertFalse(ChatInputPolicyStep.evaluate(request).explicitNoAdditionalSearch());
        assertTrue(new SearchDecisionService().decideForPublicChatSurface(query, SearchMode.AUTO, 5).shouldSearch());
    }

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
