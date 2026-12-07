package com.example.lms.service;

import com.example.lms.api.ChatApiController;
import com.example.lms.debug.ChatSessionTraceRecorder;
import com.example.lms.device.EvenG2SurfaceAdapter;
import com.example.lms.device.GenericWearableSurfaceAdapter;
import com.example.lms.device.MetaRaybanDisplaySurfaceAdapter;
import com.example.lms.device.SmartphoneDabarkSurfaceAdapter;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.G2Evidence;
import com.example.lms.g2.agent.G2EvidenceSource;
import com.example.lms.g2.agent.cli.ApiPipelineBackend;
import com.example.lms.g2.agent.cli.G2CliBackend;
import com.example.lms.g2.agent.cli.G2CliProperties;
import com.example.lms.g2.agent.cli.G2ConversationManager;
import com.example.lms.g2.agent.cli.G2ConversationMemory;
import com.example.lms.g2.agent.cli.G2FailoverLog;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * First-disconnection boundary regression tests for Agent-Centric UAW Synergy (2026-12-07):
 * WP1 internal-only RAG/GraphRAG vs external web opt-out,
 * WP2 non-G2 surface formatting, Dabark native profile propagation, and C05 native opt-out,
 * WP3 /api/chat/sync trace surface attribution (chat vs display).
 */
class UawAgentSynergyBoundaryTest {

    private final SearchDecisionService searchDecisions = new SearchDecisionService();

    @AfterEach
    void clearTraceStore() {
        TraceStore.clear();
    }

    @Test
    void wp1_internalOnlyRelationQueryForbidsWebWhilePreservingGraphRagAndLiteRag() {
        var graphInternal = searchDecisions.decideForPublicChatSurface(
                "외부 검색 없이 내부 자료만 사용해서 연결 관계를 설명해 줘", SearchMode.AUTO, 6);
        assertFalse(graphInternal.shouldSearch(), "External web search must stay forbidden");
        assertEquals(DynamicRagRoute.GRAPH_RAG, graphInternal.route(),
                "Internal multi-hop relation query must preserve GRAPH_RAG route");
        assertEquals("internal_only_rag_scope", graphInternal.reason());
        assertNotNull(graphInternal.constraintDecision());
        assertEquals(RoutingConstraintDecision.TriConstraint.FORBIDDEN,
                graphInternal.constraintDecision().webSearchConstraint());
        assertEquals(RoutingConstraintDecision.TriConstraint.REQUIRED,
                graphInternal.constraintDecision().ragConstraint());
        assertEquals(RoutingConstraintDecision.TriConstraint.REQUIRED,
                graphInternal.constraintDecision().graphRagConstraint());

        var liteInternal = searchDecisions.decideForPublicChatSurface(
                "외부 검색 없이 내부 문서만 참고해서 핵심 구조를 요약해 줘", SearchMode.AUTO, 6);
        assertFalse(liteInternal.shouldSearch());
        assertEquals(DynamicRagRoute.LITE_RAG, liteInternal.route(),
                "Internal non-graph document lookup must preserve LITE_RAG route");

        // Privacy/PII priority must still override internal-only cues to DIRECT_ANSWER
        var piiBlocked = searchDecisions.decideForPublicChatSurface(
                "외부 검색 없이 내부 자료만 사용해서 주민번호 900101-1234567 연결 관계를 설명해 줘",
                SearchMode.AUTO, 6);
        assertFalse(piiBlocked.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, piiBlocked.route());

        // Inline provided document summary (rag=OPTIONAL) must remain DIRECT_ANSWER
        var inlineDoc = searchDecisions.decideForPublicChatSurface(
                "아래 제공된 문서 내용만 요약하고 외부 검색하지 마:\n---\n프로젝트 오로라 정확도 92%\n---",
                SearchMode.AUTO, 5);
        assertFalse(inlineDoc.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, inlineDoc.route());
    }

    @Test
    void wp2_nativePipelineHonorsExplicitNoWebOptOutEvenWhenOfficialKeywordPresent() {
        AtomicInteger externalFetchCalls = new AtomicInteger();
        G2EvidenceSource countingSource = new G2EvidenceSource() {
            @Override
            public String name() {
                return "synthetic-web";
            }

            @Override
            public List<G2Evidence> fetch(String query, int limit, java.time.Duration timeout) {
                externalFetchCalls.incrementAndGet();
                return List.of(new G2Evidence("web", "Official Doc", "https://example.org/official", "excerpt", 0.9));
            }
        };
        ChatService chatService = mock(ChatService.class);
        when(chatService.continueChat(any(ChatRequestDto.class), any(ChatWorkflow.WebEvidenceSupplier.class), any()))
                .thenReturn(ChatResult.of("제공된 공식 발췌의 핵심 요약입니다.", "gpt-5.6-terra", false));

        G2AgentAnswerPipeline pipeline = new G2AgentAnswerPipeline(chatService, List.of(countingSource));

        // Counterexample C05: explicit web prohibition + "official" keyword -> 0 external calls
        var c05Req = ChatRequestDto.builder()
                .message("Do not use the web. Summarize the official excerpt below: Aurora latency cap is 1.5s.")
                .build();
        var c05Result = pipeline.answer(c05Req);
        assertEquals(0, externalFetchCalls.get(), "Explicit web prohibition must prevent external evidence fetch");
        assertFalse(c05Result.content().isBlank());

        // Korean opt-out with official keyword -> 0 external calls
        var koOptOutReq = ChatRequestDto.builder()
                .message("외부 웹 검색하지 말고 아래 공식 발췌만 요약해 줘: Aurora 92%")
                .build();
        pipeline.answer(koOptOutReq);
        assertEquals(0, externalFetchCalls.get());

        // Positive control: official source request without prohibition -> fetches external evidence
        var positiveControl = ChatRequestDto.builder()
                .message("Summarize the official release documentation for Aurora.")
                .build();
        pipeline.answer(positiveControl);
        assertEquals(1, externalFetchCalls.get(), "Positive control without opt-out must fetch evidence once");
    }

    @Test
    void wp2_dabarkSmartphoneSurfacePreservesUrlsCodeAnd32LineBudgetWhileG2StaysCompact() {
        String longRichDraft = IntStream.rangeClosed(1, 14)
                .mapToObj(i -> "항목 " + i + ": Objects.equals")
                .collect(Collectors.joining("\n"))
                + "\n```java\nObjects.equals(a, b);\n```\n참고: https://abandonwareai.kro.kr/chat";

        AtomicReference<ChatConversationContext> capturedContext = new AtomicReference<>();
        ChatService chatService = mock(ChatService.class);
        when(chatService.continueChat(any(ChatRequestDto.class), any(ChatWorkflow.WebEvidenceSupplier.class), any()))
                .thenAnswer(inv -> {
                    capturedContext.set(inv.getArgument(2));
                    return ChatResult.of(longRichDraft, "gpt-5.6-terra", false);
                });

        G2AgentAnswerPipeline pipeline = new G2AgentAnswerPipeline(chatService, List.of());

        // 1) Dabark profile through G2ConversationManager -> ApiPipelineBackend -> G2AgentAnswerPipeline
        G2CliProperties cliProps = new G2CliProperties();
        cliProps.setEnabled(false); // route directly through ApiPipelineBackend
        G2ConversationMemory memory = new G2ConversationMemory(true, 12, 60);
        G2FailoverLog failoverLog = mock(G2FailoverLog.class);
        ApiPipelineBackend apiBackend = new ApiPipelineBackend(pipeline);
        try (G2ConversationManager manager = new G2ConversationManager(
                cliProps, memory, failoverLog, List.of(apiBackend))) {
            var dabarkProfile = new SmartphoneDabarkSurfaceAdapter().profile();
            var req = ChatRequestDto.builder().message("웹 검색하지 말고 Java 비교 예시를 보여줘").build();
            G2CliBackend.Answer dabarkAnswer = manager.answer("dabark-session", req, dabarkProfile);

            assertTrue(dabarkAnswer.content().contains("https://abandonwareai.kro.kr/chat"),
                    "Dabark must preserve verified URLs: " + dabarkAnswer.content());
            assertTrue(dabarkAnswer.content().contains("Objects.equals(a, b)"),
                    "Dabark must preserve fenced Java code and dotted identifiers");
            assertTrue(dabarkAnswer.content().contains("항목 14"),
                    "Dabark must not be clamped to G2's 10-line HUD cap");
            assertTrue(dabarkAnswer.content().lines().count() <= 32);
            assertTrue(dabarkAnswer.content().length() <= 1600);
            assertNotNull(capturedContext.get());
            assertFalse(String.valueOf(capturedContext.get()).contains("URL, 도메인, 마크다운"),
                    "Rich smartphone surface must not inject G2 glasses zero-URL ban");

            // 2) Even G2 default path on the exact same draft remains <=10 lines and 0 URLs
            G2CliBackend.Answer g2Answer = manager.answer("g2-session", req);
            assertFalse(g2Answer.content().contains("http"), "Even G2 must strip URLs: " + g2Answer.content());
            assertFalse(g2Answer.content().contains("abandonwareai.kro.kr"), "Even G2 must strip domains");
            assertTrue(g2Answer.content().lines().count() <= 10, "Even G2 must enforce 10-line HUD cap");
        }

        // 3) Cross-adapter outbound check: Generic Wearable (12L/0-URL) vs MRBD (8L/0-URL) vs G2 (10L/0-URL)
        String genericOut = new GenericWearableSurfaceAdapter().adaptOutboundText(longRichDraft);
        assertFalse(genericOut.contains("https://"));
        assertFalse(genericOut.contains("abandonwareai.kro.kr"));
        assertTrue(genericOut.contains("Objects.equals"), "Non-G2 zero-URL wearable must keep Java identifiers");
        assertEquals(12, genericOut.lines().count(), "Generic wearable must reach its 12-line profile budget");

        String mrbdOut = new MetaRaybanDisplaySurfaceAdapter().adaptOutboundText(longRichDraft);
        assertFalse(mrbdOut.contains("https://"));
        assertTrue(mrbdOut.lines().count() <= 8, "MRBD must enforce its 8-line profile budget");

        String g2Out = new EvenG2SurfaceAdapter().adaptOutboundText(longRichDraft);
        assertFalse(g2Out.contains("https://"));
        assertTrue(g2Out.lines().count() <= 10, "Even G2 must enforce its 10-line HUD budget");
    }

    @Test
    void wp3_syncTraceSurfaceAttributesBrowserAndGeneralSyncToChatWhileKeepingDisplayExplicit(@TempDir Path tempDir)
            throws Exception {
        var browserChatSync = new MockHttpServletRequest("POST", "/api/chat/sync");
        browserChatSync.addHeader("X-Awx-Chat-Surface", "chat");
        assertEquals("chat", ReflectionTestUtils.invokeMethod(
                ChatApiController.class, "resolveSyncTraceSurface", browserChatSync));

        var refererChatSync = new MockHttpServletRequest("POST", "/api/chat/sync");
        refererChatSync.addHeader("Sec-Fetch-Site", "same-origin");
        refererChatSync.addHeader("Referer", "https://abandonwareai.kro.kr/chat");
        assertEquals("chat", ReflectionTestUtils.invokeMethod(
                ChatApiController.class, "resolveSyncTraceSurface", refererChatSync));

        var unhintedGeneralSync = new MockHttpServletRequest("POST", "/api/chat/sync");
        assertEquals("chat", ReflectionTestUtils.invokeMethod(
                ChatApiController.class, "resolveSyncTraceSurface", unhintedGeneralSync));

        var displayHeaderSync = new MockHttpServletRequest("POST", "/api/chat/sync");
        displayHeaderSync.addHeader("X-Awx-Surface", "meta-rayban-display");
        assertEquals("display", ReflectionTestUtils.invokeMethod(
                ChatApiController.class, "resolveSyncTraceSurface", displayHeaderSync));

        var displayRefererSync = new MockHttpServletRequest("POST", "/api/chat/sync");
        displayRefererSync.addHeader("Referer", "http://127.0.0.1:18180/display/meta/index.html");
        assertEquals("display", ReflectionTestUtils.invokeMethod(
                ChatApiController.class, "resolveSyncTraceSurface", displayRefererSync));

        // Verify ChatSessionTraceRecorder output for general sync ("chat") vs MRBD ("display")
        ChatSessionTraceRecorder recorder = new ChatSessionTraceRecorder();
        ReflectionTestUtils.setField(recorder, "traceDir", tempDir.toString());
        ReflectionTestUtils.setField(recorder, "enabled", true);

        recorder.recordTerminal("chat", 101L, "run-chat-sync-1", "gpt-5.6-luna", "gpt-5.6-luna",
                false, "completed", Map.of());
        recorder.recordTerminal("display", 102L, "run-display-sync-2", "gpt-5.6-luna", "gpt-5.6-luna",
                false, "completed", Map.of());

        List<Path> traceFiles;
        try (Stream<Path> walk = Files.walk(tempDir)) {
            traceFiles = walk.filter(Files::isRegularFile)
                    .filter(p -> p.toString().endsWith(".json"))
                    .toList();
        }
        assertEquals(2, traceFiles.size());
        ObjectMapper mapper = new ObjectMapper();
        Map<String, JsonNode> bySurface = traceFiles.stream()
                .map(p -> {
                    try {
                        return mapper.readTree(Files.readAllLines(p).get(0));
                    } catch (Exception e) {
                        throw new RuntimeException(e);
                    }
                })
                .collect(Collectors.toMap(n -> n.get("surface").asText(), n -> n));

        JsonNode chatRecord = bySurface.get("chat");
        assertNotNull(chatRecord);
        assertEquals("chat", chatRecord.get("surface").asText());
        assertNull(chatRecord.get("related"), "General /chat sync trace must not carry metaDisplayDbExport");

        JsonNode displayRecord = bySurface.get("display");
        assertNotNull(displayRecord);
        assertEquals("display", displayRecord.get("surface").asText());
        assertNotNull(displayRecord.get("related"));
        assertTrue(displayRecord.get("related").has("metaDisplayDbExport"));
    }
}
