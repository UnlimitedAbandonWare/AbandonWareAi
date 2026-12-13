package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.strategy.RetrievalOrderService;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.*;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class DynamicRagEndToEndMatrixTest {
    private final SearchDecisionService routing = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    static Stream<Arguments> scenarioMatrix() {
        return Stream.of(
                Arguments.of("fold_concept", "폴더블 폰의 접히는 힌지 원리를 설명해줘.", DIRECT_ANSWER, false),
                Arguments.of("trifold_recency", "삼성 트라이폴드 2가 오늘 공식 출시됐나요?", WEB_SEARCH_RAG, false),
                Arguments.of("fold_trifold_compare", "Compare Galaxy Z Fold7 and Galaxy Z TriFold 2 battery specifications.", WEB_SEARCH_RAG, false),
                Arguments.of("trifold_followup_battery", "아까 검색한 모델의 배터리 용량은?", LITE_RAG, false),
                Arguments.of("trifold_followup_staleness", "아까 검색한 모델의 배터리 용량, 지금도 맞아?", WEB_SEARCH_RAG, false),
                Arguments.of("trifold_graph_relation", "트라이폴드 2 생산 공급망의 의존 관계를 설명해줘.", GRAPH_RAG, true),
                Arguments.of("ctrl_concept", "Explain how a siphon works.", DIRECT_ANSWER, false),
                Arguments.of("ctrl_recency", "What is the latest release date for PostgreSQL 19?", WEB_SEARCH_RAG, false),
                Arguments.of("ctrl_comparison", "Compare ESP32 and RP2040 specifications.", WEB_SEARCH_RAG, false),
                Arguments.of("ctrl_followup_reuse", "What about its weight?", LITE_RAG, false),
                Arguments.of("ctrl_followup_staleness", "Its battery capacity: is that still correct?", WEB_SEARCH_RAG, false),
                Arguments.of("ctrl_graph_relation", "Explain the supply chain dependencies of a heat pump.", GRAPH_RAG, true));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("scenarioMatrix")
    void publicDecisionAndWorkflowAgreeOnTierAndGraphAdmission(String id, String query,
            DynamicRagRoute expected, boolean graph) {
        var controller = routing.decideForPublicChat(query, 30);
        var workflow = routing.decide(query, SearchMode.AUTO, null, 30);
        assertThat(controller.route()).as(id).isEqualTo(expected);
        assertThat(workflow.route()).isEqualTo(expected);
        assertThat(controller.shouldSearch()).isEqualTo(expected != DIRECT_ANSWER);
        var hints = new HashMap<String, Object>();
        ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "putDynamicRetrievalHints", hints, workflow.route());
        assertThat(RetrievalOrderService.graphEnabled(hints)).isEqualTo(graph);
        assertThat(hints.get("retrieval.earlyStop.enabled")).isEqualTo(expected == LITE_RAG);
    }

    @Test
    void litePrefetchAndDifferentQueriesUseTheCorrectSeam() {
        String query = "sensor battery capacity";
        var hints = Map.<String, Object>of(
                "rag.dynamic.route", LITE_RAG, "prefetch.web.query", query,
                "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query), "prefetch.web.snippets",
                List.of("Sensor battery capacity is 1200 mAh.\nURL: https://example.org/spec"));
        var hybrid = mock(ChatWebRetrievalStep.HybridLookup.class);
        var web = mock(WebSearchRetriever.class);
        var allowWeb = OrchestrationHints.builder().allowWeb(true).build();
        var same = new ChatWebRetrievalStep.Request(query, List.of(query), 4, 21L, hints,
                allowWeb, false, null, false, false);
        var docs = ChatWebRetrievalStep.run(same, hybrid, null, web, () -> false);
        assertThat(docs).extracting(RagEvidenceAttributionService::publicContentSourceUrl)
                .containsExactly("https://example.org/spec");
        verifyNoInteractions(hybrid, web);
        assertThat(TraceStore.get("rag.dynamic.searchCalls")).isNull();

        String changed = query + " dimensions";
        var fresh = content("Sensor dimensions are 10 mm by 20 mm.", "https://example.org/dimensions");
        when(hybrid.retrieve(eq(List.of(changed)), eq(4), eq(21L), anyMap())).thenReturn(List.of(fresh));
        var different = new ChatWebRetrievalStep.Request(changed, List.of(changed), 4, 21L, hints,
                allowWeb, false, null, false, false);
        assertThat(ChatWebRetrievalStep.run(different, hybrid, null, web, () -> false)).containsExactly(fresh);
        verify(web).hydratePublisherPassage(eq(changed), eq(List.of(fresh)), anyLong(), eq(hints));
        assertThat(TraceStore.getLong("rag.dynamic.searchCalls")).isEqualTo(1L);
    }

    @Test
    void liteEscalatesThroughWebToHybridOnlyWhenTheEvidenceGapRemains() {
        String query = "circuit board cooling";
        assertThat(routing.decideForPublicChat("Search the web and cross-check " + query, 8).route())
                .isEqualTo(HYBRID_AGENTIC_RAG);
        var workflow = mock(ChatWorkflow.class);
        var web = mock(WebSearchRetriever.class);
        var hybrid = mock(HybridRetriever.class);
        ReflectionTestUtils.setField(workflow, "webSearchRetriever", web);
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        when(web.retrieve(any())).thenAnswer(ignored -> {
            assertThat(TraceStore.get("rag.dynamic.route")).isEqualTo("WEB_SEARCH_RAG");
            return List.of();
        });
        var evidence = content("Circuit board cooling uses a passive copper heat sink.", "https://example.org/cooling");
        when(hybrid.retrieveAll(eq(List.of(query)), eq(8), eq(21L), anyMap())).thenAnswer(invocation -> {
            Map<String, Object> metadata = invocation.getArgument(3);
            assertThat(RetrievalOrderService.graphEnabled(metadata)).isTrue();
            assertThat(TraceStore.get("rag.dynamic.route")).isEqualTo("HYBRID_AGENTIC_RAG");
            return List.of(evidence);
        });
        var req = ChatRequestDto.builder().message(query).sessionId(21L).searchMode(SearchMode.AUTO).build();
        var run = mock(ChatRunExecutionContext.class);
        try (var ignored = ChatRunExecutionContext.bind(run)) {
            ChatWorkflow.LiteEvidence escalated = ReflectionTestUtils.invokeMethod(workflow, "escalateLiteEvidence",
                    req, query, List.of(), Map.of(), true, 21L);
            assertThat(escalated.web()).containsExactly(evidence);
            assertThat(escalated.graph()).isEmpty();
        }
        var ordered = inOrder(web, hybrid);
        ordered.verify(web).retrieve(any());
        ordered.verify(hybrid).retrieveAll(eq(List.of(query)), eq(8), eq(21L), anyMap());
        var facts = AnswerExecutionTrace.capture(TraceStore.context(), null, true, 5).facts();
        assertThat(facts).containsEntry("rag.dynamic.escalated", true)
                .containsEntry("rag.dynamic.route", "HYBRID_AGENTIC_RAG")
                .containsEntry("rag.dynamic.escalationReason", "web_evidence_insufficient")
                .containsEntry("rag.dynamic.searchCalls", 2L);
    }

    @ParameterizedTest
    @ValueSource(strings = {"authorized", "without-consent", "other-session", "other-scope"})
    void liteHybridSeparatesPrivateGraphFromPublicEvidence(String scopeCase) {
        String query = "circuit board cooling";
        var request = ChatRequestDto.builder().message(query).sessionId(21L).searchMode(SearchMode.AUTO).build();
        var scope = mock(GeneralGraphScope.class);
        when(scope.memoryEnabled()).thenReturn(!scopeCase.equals("without-consent"));
        when(scope.matchesSession(21L)).thenReturn(!scopeCase.equals("other-session"));
        request.bindGeneralGraphScope(scope);
        var metadataScope = scopeCase.equals("other-scope") ? mock(GeneralGraphScope.class) : scope;
        var workflow = mock(ChatWorkflow.class);
        var web = mock(WebSearchRetriever.class);
        var hybrid = mock(HybridRetriever.class);
        ReflectionTestUtils.setField(workflow, "webSearchRetriever", web);
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        when(web.retrieve(any())).thenReturn(List.of());
        var publicDoc = content("Circuit board cooling uses a passive copper heat sink.", "https://example.org/cooling");
        var graph = Content.from(TextSegment.from("Quoted session evidence: prototype uses copper. https://example.org/note",
                Metadata.from(Map.of("retrieval_source", "kg", "source", "general_graph_evidence",
                        "sourceId", "chat-message:42", "sourceRevision", 1))));
        var untrusted = Content.from(TextSegment.from("Unverified graph candidate https://example.org/unknown",
                Metadata.from(Map.of("graphPath", "fixture path", "source", "knowledge_graph"))));
        var vectorQuote = Content.from(TextSegment.from("Private vector quote https://example.org/vector",
                Metadata.from(Map.of("source", "general_graph_evidence",
                        "sourceId", "chat-message:43", "sourceRevision", 2))));
        when(hybrid.retrieveAll(eq(List.of(query)), eq(8), eq(21L), anyMap()))
                .thenReturn(List.of(publicDoc, graph, untrusted, vectorQuote, graph));

        try (var ignored = ChatRunExecutionContext.bind(mock(ChatRunExecutionContext.class))) {
            ChatWorkflow.LiteEvidence result = ReflectionTestUtils.invokeMethod(workflow, "escalateLiteEvidence",
                    request, query, List.of(), Map.of(GeneralGraphScope.METADATA_KEY, metadataScope), true, 21L);
            assertThat(result.web()).containsExactly(publicDoc);
            boolean authorized = scopeCase.equals("authorized");
            assertThat(result.graph()).containsExactlyElementsOf(authorized ? List.of(graph) : List.of());
            var context = PromptContext.builder().userQuery(query)
                    .web(result.web()).rag(result.graph()).evidence(List.of()).build();
            String prompt = new StandardPromptBuilder().build(List.of(context), query);
            assertThat(prompt).doesNotContain("Unverified graph candidate", "Private vector quote");
            if (authorized) {
                assertThat(prompt).contains("[KG BACKGROUND - do not cite]", "prototype uses copper");
            } else {
                assertThat(prompt).doesNotContain("prototype uses copper");
            }
        }
        verify(web).retrieve(any());
        verify(hybrid).retrieveAll(eq(List.of(query)), eq(8), eq(21L), anyMap());
        assertThat(TraceStore.getLong("rag.dynamic.searchCalls")).isEqualTo(2L);
    }

    private static Content content(String text, String url) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url, "kind", "WEB"))));
    }

    static Stream<Arguments> terminalReceiptMatrix() {
        return Stream.of(false, true).flatMap(duringGap -> Stream.of(
                Arguments.of(duringGap, "web.brave.httpStatus", 429),
                Arguments.of(duringGap, "web.openai.attempt.runs", List.of(Map.of("httpStatus", 401))),
                Arguments.of(duringGap, "web.exa.runs", List.of(Map.of("httpStatus", 403)))));
    }

    @ParameterizedTest
    @MethodSource("terminalReceiptMatrix")
    void liteEscalationPreservesEvidenceAndStopsAtTerminalProviderReceipt(
            boolean duringGap, String receiptKey, Object receipt) {
        String query = "What is the relationship between circuit boards and passive cooling?";
        var retained = content("The museum is open on Sunday.", "https://example.org/museum");
        var fresh = content("See the archive floor plan.", "https://example.org/archive");
        var workflow = mock(ChatWorkflow.class);
        var web = mock(WebSearchRetriever.class);
        var hybrid = mock(HybridRetriever.class);
        ReflectionTestUtils.setField(workflow, "webSearchRetriever", web);
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        if (duringGap) {
            when(web.retrieve(any())).thenAnswer(ignored -> {
                TraceStore.put(receiptKey, receipt);
                return List.of(fresh);
            });
        } else {
            TraceStore.put(receiptKey, receipt);
        }
        var req = ChatRequestDto.builder().message(query).sessionId(21L).searchMode(SearchMode.AUTO).build();
        var run = mock(ChatRunExecutionContext.class);
        try (var ignored = ChatRunExecutionContext.bind(run)) {
            ChatWorkflow.LiteEvidence result = ReflectionTestUtils.invokeMethod(workflow, "escalateLiteEvidence",
                    req, query, List.of(retained), Map.of(), true, 21L);
            assertThat(result.web()).containsExactlyElementsOf(duringGap ? List.of(retained, fresh) : List.of(retained));
            assertThat(result.graph()).isEmpty();
        }
        verify(web, times(duringGap ? 1 : 0)).retrieve(any());
        verifyNoInteractions(hybrid);
        assertThat(TraceStore.getLong("rag.dynamic.searchCalls")).isEqualTo(duringGap ? 1L : 0L);
        assertThat(TraceStore.get("rag.dynamic.escalationReason"))
                .isEqualTo(duringGap ? "lite_evidence_insufficient" : null);
    }
}
