package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.search.terms.SelectedTerms;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.WebSearchRetriever;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.HashMap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.nullable;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ChatWorkflowCitableAliasSearchTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void lightRetrievalReceivesTheAdmittedCitationFloorInItsActualMetadata() {
        String query = "What is the release policy?";
        for (int minimum : List.of(2, 3)) {
            var metadata = new HashMap<String, Object>(Map.of("webTopK", 1));
            var hints = OrchestrationHints.builder().allowWeb(true).webTopK(1).build();
            ChatWorkflow.applyWebCitationFloor(hints, metadata, minimum);
            var request = new ChatWebRetrievalStep.Request(query, List.of(query), 8, 1L, metadata, hints,
                    false, null, false, true);

            var result = ChatWebRetrievalStep.run(request, (queries, limit, sessionId, effective) -> {
                assertEquals(List.of(query), queries);
                assertEquals(minimum, effective.get("minCitations"));
                int cap = (Integer) effective.get("webTopK");
                return java.util.stream.IntStream.range(0, cap)
                        .mapToObj(i -> doc("https://example.org/policy/" + i, "Release policy."))
                        .toList();
            }, null, null, () -> false);

            assertEquals(minimum, hints.getWebTopK());
            assertEquals(minimum, result.stream()
                    .map(RagEvidenceAttributionService::publicContentSourceUrl).distinct().count());
            assertEquals(1, TraceStore.get("retrieval.web.citationFloor.before"));
            assertEquals(minimum, TraceStore.get("retrieval.web.citationFloor.effective"));
        }
    }

    @Test
    void floorPreservesHigherCapAndDoesNotReopenTheWebLane() {
        var metadata = new HashMap<String, Object>(Map.of("webTopK", 1));
        var hints = OrchestrationHints.builder().allowWeb(false).webTopK(1).build();
        ChatWorkflow.applyWebCitationFloor(hints, metadata, 3);
        assertFalse(hints.isAllowWeb());
        assertEquals(1, metadata.get("webTopK"));

        hints.setAllowWeb(true);
        hints.setWebTopK(6);
        ChatWorkflow.applyWebCitationFloor(hints, metadata, 3);
        assertEquals(6, metadata.get("webTopK"));
        assertEquals(Boolean.FALSE, TraceStore.get("retrieval.web.citationFloorApplied"));
    }

    @Test
    void admittedAliasIsQueryBoundAndConstraintPreserving() {
        String query = "원신에서 다니카가 뭐냐?";
        var terms = terms("다니카", "Danika");
        var selected = ChatWorkflow.selectCitableAliasQuery(query, terms, QueryDomain.GAME);
        assertNotNull(selected);
        assertEquals("다니카 Danika", selected.query());
        assertFalse(selected.aliasHash().contains("Danika"));

        assertNull(ChatWorkflow.selectCitableAliasQuery(query, null, QueryDomain.GAME));
        assertNull(ChatWorkflow.selectCitableAliasQuery(query,
                SelectedTerms.builder().exact(List.of("다니카")).must(List.of("다니카")).build(), QueryDomain.GAME));
        assertNull(ChatWorkflow.selectCitableAliasQuery("site:example.org 다니카", terms, QueryDomain.GAME));
    }

    @Test
    void citableGapUsesPromotionReasonAndDistinctLocatorAuthority() {
        assertTrue(ChatWorkflow.isCitablePromotionGap(citationGap()));
        assertFalse(ChatWorkflow.isCitablePromotionGap(
                RagEvidenceAttributionService.PromotionResult.unavailable()));
        assertFalse(ChatWorkflow.isCitablePromotionGap(new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 0, 0, 0, 0, 0)));
        assertFalse(ChatWorkflow.isCitablePromotionGap(promotedResult()));
    }

    @Test
    void citableGapPerformsOneDistinctLegAndOneUnchangedRepromotion() {
        var webRetriever = mock(WebSearchRetriever.class);
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        String originalUrl = "https://example.org/original-danica";
        String aliasUrl = "https://example.org/danika-profile";
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of(doc(aliasUrl, "Danika is a game character.")));
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(promotedResult(originalUrl, aliasUrl));
        installAliasTerms();

        Object result = invokeAliasLeg(workflow, citationGap(), "원신에서 다니카가 뭐냐?",
                List.of(doc(originalUrl, "Original narrow mention.")), false, false, 0);

        assertNotNull(result);
        verify(webRetriever).retrieve(any(Query.class));
        verify(attribution).promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean());
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.attempted"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.reserved"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.terminal"));
        assertEquals("committed", TraceStore.get("chat.citableAlias.lastOutcome"));
        assertEquals(1, TraceStore.get("chat.citableAlias.repromotions"));
    }

    @Test
    void skipGatesCauseZeroNewWireAttempts() {
        for (String mode : List.of("adequate", "unknown_alias", "fallback", "budget", "opt_out", "constraints",
                "401", "403", "429")) {
            TraceStore.clear();
            var webRetriever = mock(WebSearchRetriever.class);
            var attribution = mock(RagEvidenceAttributionService.class);
            var workflow = workflow(webRetriever, attribution);
            if (!"unknown_alias".equals(mode) && !"constraints".equals(mode)) installAliasTerms();
            if ("constraints".equals(mode)) installAliasTerms();
            if ("budget".equals(mode)) {
                var budget = SelfAskSearchBudget.current();
                budget.tryDistinctExpansion("seed", "seed-a");
                budget.tryDistinctExpansion("seed", "seed-b");
                budget.tryDistinctExpansion("seed", "seed-c");
            }
            boolean optOut = "opt_out".equals(mode);
            String query = "constraints".equals(mode) ? "site:example.org 다니카" : "원신에서 다니카가 뭐냐?";
            if (mode.matches("4[0-9]{2}")) TraceStore.put("web.brave.httpStatus", Integer.parseInt(mode));
            if ("fallback".equals(mode)) TraceStore.put("selectedTerms.fallback", true);
            var promotion = "adequate".equals(mode) ? promotedResult() : citationGap();

            Object result = invokeAliasLeg(workflow, promotion, query, List.of(), optOut, false, 0);

            assertNull(result, mode);
            verify(webRetriever, never()).retrieve(any(Query.class));
            assertEquals(Boolean.FALSE, TraceStore.get("chat.citableAlias.attempted"), mode);
            assertEquals(Boolean.FALSE, TraceStore.get("chat.citableAlias.reserved"), mode);
            assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.skipped"), mode);
        }
    }

    @Test
    void stillInsufficientAliasResultPublishesNothingAndDoesNotReplay() {
        var webRetriever = mock(WebSearchRetriever.class);
        var attribution = mock(RagEvidenceAttributionService.class);
        var workflow = workflow(webRetriever, attribution);
        when(webRetriever.retrieve(any(Query.class))).thenReturn(List.of(doc("https://example.org/danika-profile", "Danika")));
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(citationGap());
        installAliasTerms();

        Object result = invokeAliasLeg(workflow, citationGap(), "원신에서 다니카가 뭐냐?", List.of(), false, false, 0);

        assertNull(result);
        verify(webRetriever).retrieve(any(Query.class));
        assertEquals("still_insufficient", TraceStore.get("chat.citableAlias.lastOutcome"));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.citableAlias.terminal"));
        assertEquals(1, TraceStore.get("chat.citableAlias.repromotions"));
    }

    private static ChatWorkflow workflow(WebSearchRetriever webRetriever,
            RagEvidenceAttributionService attribution) {
        ChatWorkflow workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "webSearchRetriever", webRetriever);
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        return workflow;
    }

    private static Object invokeAliasLeg(ChatWorkflow workflow,
            RagEvidenceAttributionService.PromotionResult promotion,
            String query, List<Content> originalDocs, boolean optOut, boolean scopeBound, int attachments) {
        return ReflectionTestUtils.invokeMethod(workflow, "maybeSearchCitableAlias",
                promotion, query, query, originalDocs, List.of(), List.of(), QueryDomain.GAME,
                false, true, optOut, scopeBound, attachments, false, "LOW",
                ChatRequestDto.builder().message(query).useWebSearch(true).useRag(true).build(), Map.of());
    }

    private static void installAliasTerms() {
        TraceStore.putInternal("selectedTerms", terms("다니카", "Danika"));
        SelfAskSearchBudget.restore(SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO));
    }

    private static SelectedTerms terms(String anchor, String alias) {
        return SelectedTerms.builder()
                .exact(List.of(anchor))
                .must(List.of(anchor))
                .aliases(List.of(alias))
                .domainProfile("GAME")
                .build();
    }

    private static RagEvidenceAttributionService.PromotionResult citationGap() {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(), 1, 1, 0, 0, 0, 0);
    }

    private static RagEvidenceAttributionService.PromotionResult promotedResult(String... urls) {
        List<RagEvidenceMetadata> evidence = java.util.stream.IntStream.range(0, Math.max(1, urls.length))
                .mapToObj(i -> new RagEvidenceMetadata("W" + (i + 1), "WEB", "Release",
                        urls.length == 0 ? "https://example.org/original-danica" : urls[i],
                        null, null, null, 1, null, null))
                .toList();
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                evidence, evidence.size(), evidence.size(), 0, 0, 0, 0);
    }

    private static Content doc(String url, String text) {
        return Content.from(TextSegment.from(text, Metadata.from("url", url)));
    }
}
