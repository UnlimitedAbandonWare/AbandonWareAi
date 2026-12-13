package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.WebSearchRetriever;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatHallucinatedCitationAndProviderDegradeTest {

    @AfterEach
    void tearDown() {
        TraceStore.clear();
    }

    @Test
    void stripsHallucinatedUrlsAndMarkersAcrossUncitedFallbackPaths() {
        String hallucinatedDraft = "LangChain4j 1.0.1은 ContentRetriever를 제공하며 arr[1]과 dict[0] 접근도 지원합니다. "
                + "[W1](https://fabricated.invalid/doc) [1] <HTTPS://fabricated.invalid/report> "
                + "www.fabricated.invalid/report [fabricated study](https://fabricated.invalid/study) [W2]";
        String sanitized = PracticalAnswerReleaseResolver.sanitizeUncitedSubstantiveBody(
                "LangChain4j 1.0.1 설명", hallucinatedDraft);
        assertNotNull(sanitized);
        assertFalse(sanitized.contains("fabricated.invalid"));
        assertFalse(sanitized.contains("www."));
        assertFalse(sanitized.toLowerCase().contains("https://"));
        assertFalse(sanitized.contains("]("));
        assertFalse(sanitized.contains("[W1]"));
        assertFalse(sanitized.contains("[W2]"));
        assertFalse(sanitized.matches("(?s).*\\s\\[1].*"));
        assertTrue(sanitized.contains("fabricated study"));
        assertTrue(sanitized.contains("arr[1]"));
        assertTrue(sanitized.contains("dict[0]"));
        assertTrue(sanitized.contains("ContentRetriever"));
        assertFalse(PracticalAnswerReleaseResolver.containsForbiddenUncitedLinkOrMarker(sanitized));
    }

    @Test
    void partialProviderFailureDegradesCleanlyWithoutReintroducingUnboundLinks() {
        RagEvidenceMetadata surviving = new RagEvidenceMetadata(
                "W1", "WEB", "Official Guide",
                "https://docs.spring.io/spring-boot/index.html",
                null, null, null, null, null, null);
        String body = "Brave 검색은 정상적으로 동작하여 후보를 반환했으나 Exa는 한도 초과로 건너뛰어 가용 경로로 설명합니다. "
                + "[W1](https://docs.spring.io/spring-boot/index.html) [W9](https://hallucinated.example/fake)";

        String withSurviving = PracticalAnswerReleaseResolver.formatProviderDegradedFallback(
                "Spring Boot 설정 확인", body, "exa_rate_limit", List.of(surviving));
        assertNotNull(withSurviving);
        assertTrue(withSurviving.contains("공급자 일부 장애"));
        assertTrue(withSurviving.contains("[W1](https://docs.spring.io/spring-boot/index.html)"));
        assertFalse(withSurviving.contains("hallucinated.example"));

        String uncitedOutage = PracticalAnswerReleaseResolver.formatProviderDegradedFallback(
                "Spring Boot 설정 확인", body, "all_web_down", List.of());
        assertNotNull(uncitedOutage);
        assertTrue(uncitedOutage.contains("공급자 일부 장애"));
        assertFalse(uncitedOutage.contains("https://"));
        assertFalse(uncitedOutage.contains("[W1]"));
    }

    @Test
    void traceFactAllowlistAcceptsOnlyClosedSixOutputPaths() {
        for (var path : PracticalAnswerReleaseResolver.AnswerOutputPath.values()) {
            AnswerExecutionTrace trace = AnswerExecutionTrace.capture(
                    Map.of("finalAnswer.outputPath", path.name(),
                           "finalAnswer.practicalReleaseBound", true),
                    "gpt-6.2-sol", true, 120L);
            assertEquals(path.name(), trace.facts().get("finalAnswer.outputPath"));
            assertEquals(true, trace.facts().get("finalAnswer.practicalReleaseBound"));
        }

        AnswerExecutionTrace invalid = AnswerExecutionTrace.capture(
                Map.of("finalAnswer.outputPath", "ARBITRARY_BYPASS_VALUE"),
                "gpt-6.2-sol", true, 120L);
        assertNull(invalid.facts().get("finalAnswer.outputPath"));
    }

    @Test
    void classifiesRetrievalExecutionForEmptyRerankAndZeroHits() {
        var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false);
        var promoEmpty = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR,
                List.of(), 0, 0, 0, 0, 0, 0);
        assertEquals(ChatWorkflow.RetrievalExecution.EXECUTED_EMPTY,
                ChatWorkflow.classifyRetrievalExecution(promoEmpty, contract));

        var promoGate = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
        assertEquals(ChatWorkflow.RetrievalExecution.GATE_REJECTED,
                ChatWorkflow.classifyRetrievalExecution(promoGate, contract));
        assertFalse(WebSearchRetriever.hasTerminalProviderReceipt());
    }
}
