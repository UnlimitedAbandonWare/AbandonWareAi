package com.example.lms.service;

import com.example.lms.agent.nova.NovaCoreAgent;
import com.example.lms.agent.roster.ProductAgent;
import com.example.lms.agent.roster.ProductAgentRegistry;
import com.example.lms.agent.roster.ProductAgentsProperties;
import com.example.lms.service.verification.ClaimVerifierService;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.ensemble.DiverseSamplingOrchestrator;
import com.example.lms.ensemble.PreparedContextPacket;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.prompt.PromptContext;
import com.example.lms.service.chat.ChatRunRegistry;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.concurrent.CancellationException;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.springframework.test.util.ReflectionTestUtils;
import ai.abandonware.nova.orch.adapters.NovaAnalyzeWebSearchRetriever;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import org.apache.lucene.analysis.Analyzer;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry.PriorWebEvidence;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowDynamicRagRoutingTest {
    @Test
    void exactRunAdoptsOnlyItsRegisteredPreparationVersionOnce() {
        var runs = testRunRegistry();
        try {
            var first = runs.beginOrJoin(101L).context();
            var joined = runs.beginOrJoin(101L).context();
            var second = runs.beginOrJoin(102L).context();
            assertFalse(joined.claimContextPreparation("joined", "v1"));
            assertTrue(first.claimContextPreparation("first", "v1"));
            assertFalse(first.claimContextPreparation("duplicate", "v1"));
            assertTrue(second.claimContextPreparation("second", "v2"));
            assertFalse(second.adoptContextPreparation("first", "v1"));
            assertFalse(first.adoptContextPreparation("first", "v2"));
            assertTrue(runs.cancelExact(101L, runs.currentRunToken(101L).orElseThrow()));
            assertFalse(first.adoptContextPreparation("first", "v1"));
            assertTrue(second.adoptContextPreparation("second", "v2"));
            assertFalse(second.adoptContextPreparation("second", "v2"));
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void heldPreparationLeavesParentFreeAndLateResultCannotCrossTheRunBoundary() throws Exception {
        var factory = mock(DynamicChatModelFactory.class);
        var ledger = mock(ModelRuntimeHealthTracker.class);
        var model = mock(ChatModel.class);
        var orchestrator = new DiverseSamplingOrchestrator(factory, null, null, null);
        ReflectionTestUtils.setField(orchestrator, "contextAttemptLedger", ledger);
        when(ledger.contextPreparationAvailable("test-timeline")).thenReturn(true);
        when(ledger.withContextPreparationAdmission(any(), any())).thenAnswer(
                invocation -> invocation.<java.util.function.Supplier<?>>getArgument(1).get());
        when(factory.contextPreparationReady(anyString())).thenReturn(true);
        when(factory.lcForContextPreparation(anyString(), anyInt())).thenReturn(model);

        var input = PromptContext.builder().userQuery("QuartzRelay limits").evidence(List.of(source()))
                .web(List.of(Content.from(TextSegment.from("QuartzRelay threshold is 14 units",
                        Metadata.from(Map.of("url", "https://example.org/spec")))))).build();
        var originals = PreparedContextPacket.originals(input, "synthetic-request:owner-1:version-1");
        var workerIsolated = new CompletableFuture<Boolean>();
        var release = new CountDownLatch(1);
        String response = """
                {"selectedSpanIds":["%s"],"claims":[],"conflicts":[],"missingEvidence":[]}
                """.formatted(originals.spans().get(0).spanId());
        when(model.chat(anyList())).thenAnswer(invocation -> {
            workerIsolated.complete(ChatRunExecutionContext.current() == null
                    && TraceStore.get("fixture.parentOnly") == null);
            waitIgnoringInterruption(release);
            return ChatResponse.builder().aiMessage(AiMessage.from(response)).build();
        });

        var runs = testRunRegistry();
        var owner = runs.beginOrJoin(201L).context();
        var otherOwner = runs.beginOrJoin(202L).context();
        try (var binding = ChatRunExecutionContext.bind(owner)) {
            TimeBudgetContext.set(new TimeBudget(20_000L));
            TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, "test-timeline");
            TraceStore.put("fixture.parentOnly", true);
            try (var task = orchestrator.startContextPreparation(originals, () -> {})) {
                assertNotNull(task);
                assertEquals("ACCEPTED", TraceStore.get("contextPrepare.lifecycle"));
                assertTrue(workerIsolated.get(4, TimeUnit.SECONDS));
                assertSame(originals, task.takeReady());
                assertFalse(task.workerExited());
                try (var otherBinding = ChatRunExecutionContext.bind(otherOwner)) {
                    assertThrows(IllegalStateException.class, task::takeReady);
                    assertThrows(IllegalStateException.class, task::close);
                }
                assertTrue(runs.cancelExact(201L, runs.currentRunToken(201L).orElseThrow()));
                assertFalse(task.workerExited());
                release.countDown();
                long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4);
                while (!task.workerExited() && System.nanoTime() < deadline) Thread.sleep(5);
                assertTrue(task.workerExited());
                assertSame(originals, task.takeReady());
                verify(model, times(1)).chat(anyList());
            }
            assertEquals(Boolean.TRUE, TraceStore.get("contextPrepare.cancellationRequested"));
        } finally {
            release.countDown();
            TimeBudgetContext.clear();
            TraceStore.clear();
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    private static void waitIgnoringInterruption(CountDownLatch release) {
        boolean interrupted = false;
        try {
            while (true) {
                try {
                    release.await();
                    return;
                } catch (InterruptedException ignored) {
                    interrupted = true;
                }
            }
        } finally {
            if (interrupted) Thread.currentThread().interrupt();
        }
    }

    private static ChatRunRegistry testRunRegistry() {
        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 32);
        return runs;
    }

    @Test
    void detachedClientAttemptChecksAuthorityAtCommitAfterTheCallerScopeCloses() {
        var ledger = new ModelRuntimeHealthTracker();
        var allowed = new java.util.concurrent.atomic.AtomicBoolean(true);
        try (var attempt = ledger.withContextPreparationAdmission(() -> {
            if (!allowed.get()) throw new java.util.concurrent.CancellationException("lease lost");
        }, () -> ledger.beginClientAttempt("context_prepare"))) {
            allowed.set(false);
            assertThrows(java.util.concurrent.CancellationException.class,
                    () -> attempt.started("spring_client_request_commit"));
        }
        try (var primary = ledger.beginClientAttempt("primary")) {
            assertDoesNotThrow(() -> primary.started("spring_client_request_commit"));
        }
    }


    @Test
    void detachedPreparationRechecksSourceAuthorityAtClientCommit() throws Exception {
        var factory = mock(DynamicChatModelFactory.class);
        var ledger = new ModelRuntimeHealthTracker();
        var model = mock(ChatModel.class);
        var orchestrator = new DiverseSamplingOrchestrator(factory, null, null, null);
        ReflectionTestUtils.setField(orchestrator, "contextAttemptLedger", ledger);
        when(factory.contextPreparationReady(anyString())).thenReturn(true);
        when(factory.lcForContextPreparation(anyString(), anyInt())).thenReturn(model);

        var input = PromptContext.builder().userQuery("QuartzRelay limits").evidence(List.of(source()))
                .web(List.of(Content.from(TextSegment.from("QuartzRelay threshold is 14 units",
                        Metadata.from(Map.of("url", "https://example.org/spec")))))).build();
        var originals = PreparedContextPacket.originals(input, "synthetic-request:owner-1:version-1");
        var sourceCurrent = new AtomicBoolean(true);
        var clientCommitted = new CompletableFuture<Boolean>();
        when(model.chat(anyList())).thenAnswer(invocation -> {
            try (var attempt = ledger.beginClientAttempt("context_prepare")) {
                sourceCurrent.set(false);
                attempt.started("spring_client_request_commit");
                clientCommitted.complete(true);
            } catch (CancellationException revoked) {
                clientCommitted.complete(false);
                throw revoked;
            }
            return null;
        });

        var runs = testRunRegistry();
        var owner = runs.beginOrJoin(203L).context();
        try (var binding = ChatRunExecutionContext.bind(owner)) {
            TimeBudgetContext.set(new TimeBudget(20_000L));
            TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY,
                    ledger.beginRequestTimeline("authority-at-commit", "203"));
            try (var task = orchestrator.startContextPreparation(originals, () -> {
                if (!sourceCurrent.get()) throw new CancellationException("context_prepare_source_invalidated");
            })) {
                assertNotNull(task);
                assertFalse(clientCommitted.get(4, TimeUnit.SECONDS), "revoked source reached client commit");
                assertSame(originals, task.takeReady());
            }
        } finally {
            TimeBudgetContext.clear();
            TraceStore.clear();
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void selfAskRequiresRelevantCitationsToStopExpansion() {
        String query = "What is the relationship between QuartzRelay and CopperBeacon?";
        var rainfall = citedPassage("Rainfall is the main observation.", "rain");
        var museum = citedPassage("This is the museum schedule.", "museum");
        var protocol = citedPassage("QuartzRelay provides timing to CopperBeacon.", "protocol");
        var reference = citedPassage("CopperBeacon receives QuartzRelay timing under the protocol.", "reference");

        assertTrue(SelfAskSearchBudget.needsExpansion(query, List.of()));
        assertTrue(SelfAskSearchBudget.needsExpansion(query, List.of(rainfall, museum)));
        assertTrue(SelfAskSearchBudget.needsExpansion(query, List.of(protocol, museum)));
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(protocol, reference)));
        var sender = citedPassage("QuartzRelay provides the timing stream.", "sender");
        var receiver = citedPassage("CopperBeacon receives the timing stream.", "receiver");
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(sender, receiver)));
        assertTrue(SelfAskSearchBudget.needsExpansion(query,
                List.of(sender, citedPassage("QuartzRelay provides timing signals.", "sender-alternate"))));
        assertFalse(SelfAskSearchBudget.needsExpansion("Hello", List.of()));
    }

    private static Content citedPassage(String text, String path) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of(
                "url", "https://synthetic-evidence.go.kr/" + path))));
    }

    @Test
    void reusesOnlyMatchingPreparedPrefetchAndPreservesTheLocator() {
        String query = "synthetic sensor comparison";
        var metadata = Map.<String, Object>of(
                "prefetch.web.query", query, "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query),
                "prefetch.web.snippets", List.of("<a href=\"https://example.org/spec\">Sensor specifications</a>"));
        var docs = ChatWebRetrievalStep.matchingPrefetchedWebContents(metadata, query, 3);
        assertEquals(1, docs.size());
        assertEquals("https://example.org/spec", RagEvidenceAttributionService.publicContentSourceUrl(docs.get(0)));
        assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(metadata, query + " site:example.net", 3).isEmpty());
    }

    @Test
    void novaDoesNotReplanAnExactPreparedBranch() {
        String first = "sensor operating limits";
        String second = "sensor calibration limits";
        var planner = mock(RoutingPlanService.class);
        var preprocessor = mock(QueryContextPreprocessor.class);
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), mock(WebSearchProvider.class),
                    preprocessor, planner, new SearchPolicyEngine(), executor, null);
            retriever.retrieve(QueryUtils.buildQuery(second, Map.of(
                    "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(first),
                    "web.chatWorkflowPreparedQueryHashes", List.of(HashUtil.sha256(first), HashUtil.sha256(second)))));
            assertEquals(Boolean.TRUE, TraceStore.get("chat.search.queryPlanReused"));
            verifyNoInteractions(planner, preprocessor);
        } finally {
            executor.shutdownNow();
            TraceStore.clear();
        }
    }

    @Test
    void singleAttributedPriorPassageRequiresRelevantAttributeAndExactRun() {
        var request = attributeRequest("아까 검색한 모델의 배터리 용량은?");
        var stale = attributeRequest("아까 검색한 모델의 배터리 용량, 지금도 맞아?");
        var passage = Content.from(TextSegment.from("Battery capacity: 4400 mAh",
                Metadata.from(Map.of("url", "https://example.org/spec"))));
        var unrelated = Content.from(TextSegment.from("Available in blue",
                Metadata.from(Map.of("url", "https://example.org/spec"))));
        var retained = List.of(passage);
        var captured = ChatWorkflow.priorWebEvidenceSupplier(retained);
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(retained, request));
        assertTrue(ChatWorkflow.useDynamicDirectAnswer(DynamicRagRoute.DIRECT_ANSWER, true, false, request));
        assertFalse(ChatWorkflow.useDynamicDirectAnswer(DynamicRagRoute.DIRECT_ANSWER, true, true, request));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(unrelated), request));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(retained, stale));
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, null, captured));

        var owner = AttachmentOwnerIdentity.forActor("dynamic-routing-fixture", null);
        request.bindVerifiedRequestOwner(owner);
        var run = mock(ChatRunExecutionContext.class);
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        when(run.belongsToSession(37L)).thenReturn(true);
        var owned = new PriorWebEvidence(retained, 19L);
        when(run.priorWebEvidenceSnapshot(owner.hash())).thenReturn(owned, PriorWebEvidence.EMPTY);
        assertEquals(owned, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
    }

    @Test
    void releasesGroundedDraftWithCitationsAndWithoutKnowledgeWrites() {
        var citation = source();
        var evidence = List.of(citation);
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, evidence, 1, 1, 0, 0, 0, 0);
        var attribution = new RagEvidenceAttributionService(null, null, null);
        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision("Scope guidance", "UNVERIFIED",
                "verification_insufficient_guidance", true, false, false);
        var hold = new ChatWorkflow.FinalVerificationReleaseDecision("Claim binding unresolved", "HOLD",
                "claim_source_binding_unresolved", false, false, false);
        String draft = "The sensor measures humidity using a capacitive element that changes with moisture [W1].";
        String question = "How does the sensor work?";
        try {
            for (var base : List.of(insufficient, hold)) {
                var release = ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.GENERAL, question, promotion, evidence, attribution);
                assertEquals("grounded_web_unverified_release", release.reasonCode());
                assertEquals("UNVERIFIED", release.releaseStatus());
                assertTrue(release.releaseAllowed());
                assertFalse(release.knowledgeWriteAllowed());
                assertTrue(release.content().startsWith(draft));
                assertTrue(release.content().contains(citation.source()));
                assertEquals(evidence, release.releasedEvidence());
                for (String mode : List.of("FACT", "STRICT")) {
                    assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, mode,
                            QueryDomain.GENERAL, question, promotion, evidence, attribution));
                }
                assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.SENSITIVE, question, promotion, evidence, attribution));
                assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.GENERAL, question, promotion, List.of(), attribution));
            }
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void codexRescueKeepsLegacyFailureVisibleAlongsideTheReleasedAnswer() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        var citation = source();
        var web = Content.from(TextSegment.from("Sensor manual",
                Metadata.from(Map.of("url", citation.source(), "provider", "codex_auth"))));
        try {
            TraceStore.put("web.codex.runs", List.of(Map.of("outcome", "ok", "nativeMode", "live",
                    "nativeSearchCompleted", true, "resultCount", 1, "contributionCount", 1)));
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTION_FAILED");
            TraceStore.put("web.codex.rescuedLegacyFailure", true);
            TraceStore.put("rag.dynamic.kgActivated", true);
            ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(web),
                    true, List.of(citation), release, false, false, true);
            assertEquals("VERIFIED_OK", TraceStore.get("chat.subsystem.codexWebState"));
            assertEquals("EXECUTION_FAILED", TraceStore.get("chat.subsystem.legacyWebState"));
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.vectorRagState"));
            assertEquals("EXECUTED_NO_EVIDENCE", TraceStore.get("chat.subsystem.graphRagState"));
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.agentOrchState"));
            assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", TraceStore.get("chat.subsystem.overallState"));
            assertEquals("CODEX_WEB", TraceStore.get("rag.attribution.contributingLanes"));
            assertEquals(true, TraceStore.get("web.codex.searchCallObserved"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void currentLegacyWireEvidenceCorrectsAnEmptyRetrievalSummary() {
        try {
            TraceStore.put("requestId", "hash:111111111111");
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTED_NO_EVIDENCE");
            TraceStore.put("web.naver.filter.runs", List.of(legacyWireReceipt("naver",
                    "hash:111111111111", 200, 2, "NONE")));

            recordLegacyProviderState(List.of());

            assertEquals("VERIFIED_OK", TraceStore.get("chat.subsystem.legacyWebState"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void currentLegacyWireEvidenceKeepsResidualProviderFailureVisible() {
        try {
            TraceStore.put("requestId", "hash:111111111111");
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTED_NO_EVIDENCE");
            TraceStore.put("web.naver.filter.runs", List.of(legacyWireReceipt("naver",
                    "hash:111111111111", 200, 2, "NONE")));
            TraceStore.put("web.brave.attempt.runs", List.of(legacyWireReceipt("brave",
                    "hash:111111111111", 429, 0, "HTTP_429")));

            recordLegacyProviderState(List.of());

            assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", TraceStore.get("chat.subsystem.legacyWebState"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void currentLegacyWireFailuresRemainVisibleWithoutPromptEvidence() {
        try {
            TraceStore.put("requestId", "hash:111111111111");
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTED_NO_EVIDENCE");
            TraceStore.put("web.naver.filter.runs", List.of(legacyWireReceipt("naver",
                    "hash:111111111111", 503, 0, "PROVIDER_ERROR")));

            recordLegacyProviderState(List.of());

            assertEquals("EXECUTION_FAILED", TraceStore.get("chat.subsystem.legacyWebState"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void foreignAndFilteredLegacyReceiptsCannotTurnCombinedDocsIntoProviderSuccess() {
        var combined = Content.from(TextSegment.from("Combined web result",
                Metadata.from(Map.of("url", "https://example.org/about"))));
        try {
            TraceStore.put("requestId", "hash:111111111111");
            TraceStore.put("webSearch.resultState", "ok");
            TraceStore.put("web.naver.filter.runs", List.of(
                    legacyWireReceipt("naver", "hash:222222222222", 200, 2, "NONE"),
                    legacyWireReceipt("naver", "hash:111111111111", 200, 0, "FILTER_ZERO")));
            TraceStore.put("web.brave.attempt.runs", List.of(
                    legacyWireReceipt("codex", "hash:111111111111", 200, 2, "OK")));

            recordLegacyProviderState(List.of(combined));

            assertEquals("EXECUTED_NO_EVIDENCE", TraceStore.get("chat.subsystem.legacyWebState"));
        } finally {
            TraceStore.clear();
        }
    }

    private static Map<String, Object> legacyWireReceipt(String provider, String requestId,
            int httpStatus, int afterFilterCount, String failureClass) {
        return Map.of("provider", provider, "requestId", requestId, "searchExecutionId", "hash:333333333333",
                "providerAttemptId", "hash:444444444444", "clientAttemptObserved", true, "providerReceiptObserved", true,
                "httpStatus", httpStatus, "afterFilterCount", afterFilterCount, "failureClass", failureClass);
    }

    private static void recordLegacyProviderState(List<Content> docs) {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), docs, true,
                List.of(), release, false, false, true);
    }

    @Test
    void initialSearchTerminalReportsResidualFailureWithReturnedEvidence() {
        var runs = testRunRegistry();
        var owner = runs.beginOrJoin(204L).context();
        var stages = new java.util.ArrayList<String>();
        owner.observeRagStages(signal -> stages.add(signal.code()));
        var web = Content.from(TextSegment.from("Industrial sensors",
                Metadata.from(Map.of("url", "https://example.org/about"))));
        try (var binding = ChatRunExecutionContext.bind(owner)) {
            TraceStore.put("chat.subsystem.legacyWebState", "BUDGET_EXHAUSTED");
            TraceStore.put("chat.subsystem.codexWebState", "VERIFIED_OK");
            TraceStore.put("web.codex.sourcesCount", 1);
            ChatWorkflow.reportInitialSearchTerminal(true, false, List.of(web), List.of());
            TraceStore.put("chat.subsystem.codexWebState", "SKIPPED_BY_POLICY");
            ChatWorkflow.reportInitialSearchTerminal(true, false, List.of(), List.of());
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTED_NO_EVIDENCE");
            ChatWorkflow.reportInitialSearchTerminal(true, false, List.of(), List.of());
            assertEquals(List.of("source_search_partial", "source_search_failed", "source_search_completed"), stages);
        } finally {
            TraceStore.clear();
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void escapedInitialRetrievalFailureClosesOnlyAnObservedSearchAndPreservesTheCause() {
        var runs = testRunRegistry();
        var owner = runs.beginOrJoin(205L).context();
        var stages = new java.util.ArrayList<String>();
        var failure = new IllegalStateException("fixture retrieval failure");
        owner.observeRagStages(signal -> stages.add(signal.code()));
        var signals = new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "fixture", false, 0.0, List.of());
        var vector = new ChatVectorRetrievalStep.Request("fixtures", true, false, false,
                List.of(), false, () -> true, false, () -> null, "software", () -> "software", signals, null);
        try (var binding = ChatRunExecutionContext.bind(owner)) {
            assertSame(failure, assertThrows(IllegalStateException.class,
                    () -> ChatWorkflow.runInitialRetrieval(() -> { throw failure; })));
            assertTrue(stages.isEmpty());
            assertSame(failure, assertThrows(IllegalStateException.class,
                    () -> ChatWorkflow.runInitialRetrieval(() -> ChatVectorRetrievalStep.run(
                            vector, () -> query -> { throw failure; }))));
            assertEquals(List.of("source_search_started", "source_search_failed"), stages);
        } finally {
            TraceStore.clear();
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void cancelledInitialRetrievalLeavesSearchClosureWithTheRun() {
        var runs = testRunRegistry();
        var owner = runs.beginOrJoin(206L).context();
        var stages = new java.util.ArrayList<String>();
        var cancellation = new CancellationException("fixture retrieval cancelled");
        var failure = new IllegalStateException("fixture retrieval stopped after revocation");
        owner.observeRagStages(signal -> stages.add(signal.code()));
        try (var binding = ChatRunExecutionContext.bind(owner)) {
            ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
            assertSame(cancellation, assertThrows(CancellationException.class,
                    () -> ChatWorkflow.runInitialRetrieval(() -> { throw cancellation; })));
            assertTrue(runs.cancelExact(206L, owner.clientToken()));
            assertSame(failure, assertThrows(IllegalStateException.class,
                    () -> ChatWorkflow.runInitialRetrieval(() -> { throw failure; })));
            assertEquals(List.of("source_search_started"), stages);
        } finally {
            TraceStore.clear();
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void orchestrationModeAndAnswerApprovalDoNotImplyAgentExecution() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "APPROVE",
                "verification_passed", true, false, true);
        try {
            TraceStore.put("orch.mode", "NORMAL");
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, false, true);
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.agentOrchState"));

            TraceStore.put("rag.dynamic.agentCalls", 1);
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, false, true);
            assertEquals("EXECUTED_NO_EVIDENCE", TraceStore.get("chat.subsystem.agentOrchState"));

            TraceStore.put("chat.agentOrch.verifyVerdict", "PASS");
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, false, true);
            assertEquals("VERIFIED_OK", TraceStore.get("chat.subsystem.agentOrchState"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void novaTimeoutFallbackAndTerminalAuthFailureRemainDistinct() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "APPROVE",
                "verification_passed", true, false, true);
        try {
            TraceStore.put("chat.subsystem.legacyWebState", "VERIFIED_OK");
            TraceStore.put("chat.subsystem.novaAnalyzeTimedOut", true);
            ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(),
                    true, List.of(), release, false, true, true);
            assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", TraceStore.get("chat.subsystem.overallState"));

            TraceStore.clear();
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, true, false);
            assertEquals("RECOVERED_BY_FALLBACK", TraceStore.get("chat.subsystem.overallState"));

            TraceStore.clear();
            TraceStore.put("tool.invoke.receipts", List.of(Map.of("status", "FAIL", "reason", "rate_limit")));
            var blocked = new ChatWorkflow.FinalVerificationReleaseDecision("Unavailable", "HOLD",
                    "claim_source_binding_unresolved", false, false, false);
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), blocked, true, false, false);
            assertEquals("AUTH_OR_QUOTA_LIMITED", TraceStore.get("chat.subsystem.agentOrchState"));
            assertEquals("AUTH_OR_QUOTA_LIMITED", TraceStore.get("chat.subsystem.overallState"));
            assertNull(TraceStore.get("rag.attribution.contributingLanes"));
        } finally {
            TraceStore.clear();
        }
    }

    private static RagEvidenceMetadata source() {
        return new RagEvidenceMetadata("W1", "WEB", "Sensor manual",
                "https://example.org/spec", null, null, null, 1, null, null);
    }

    @Test
    void hybridRunsNovaVerifyOnlyAgainstSuppliedPassages() {
        // The internal path needs no planner, model factory, or verifier provider.
        var nova = spy(new NovaCoreAgent(null, null, null, null, null, null));
        doReturn(true).when(nova).available();
        var registry = internalRegistry(nova, "bean");
        try {
            verifyDraft(registry, DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchMode.AUTO, null,
                    "The sensor reports 22 degrees. [W1](https://example.org/spec)");
            assertEquals(1, TraceStore.get("rag.dynamic.agentCalls"));
            assertEquals("nova-core", TraceStore.get("chat.agentOrch.executedAgents"));
            assertEquals("defense_verify", TraceStore.get("chat.agentOrch.stage"));
            assertEquals("PASS", TraceStore.get("chat.agentOrch.verifyVerdict"));
            assertEquals(true, TraceStore.get("chat.agentOrch.synergyApplied"));
            verify(nova).runInternal(any());
            verify(nova, never()).run(any());

            for (String unsupported : List.of("The sensor reports 24 degrees. [W1]",
                    "The sensor reports 22 degrees. [W1]",
                    "The sensor reports 22 degrees. [W1](https://example.org/other)",
                    "The sensor reports 22 degrees.",
                    "가".repeat(4000) + " [W1](https://example.org/spec)")) {
                verifyDraft(registry, DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchMode.AUTO, null, unsupported);
                assertEquals("PARTIAL", TraceStore.get("chat.agentOrch.verifyVerdict"), unsupported);
            }
            var empty = nova.runInternal(new ProductAgent.InternalAgentRequest(
                    "What does it report?", "Draft", List.of(), List.of(), true));
            assertEquals("FAILED", empty.status());
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void policyAndPromptReentrySkipTheInternalAgent() {
        var nova = mock(ProductAgent.class);
        when(nova.id()).thenReturn("nova-core");
        when(nova.available()).thenReturn(true);
        var registry = internalRegistry(nova, "bean");
        try {
            for (var route : List.of(DynamicRagRoute.DIRECT_ANSWER, DynamicRagRoute.LITE_RAG)) {
                verifyDraft(registry, route, SearchMode.AUTO, null, "Draft");
                assertEquals(0, TraceStore.get("rag.dynamic.agentCalls"));
            }
            verifyDraft(registry, DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchMode.OFF, null, "Draft");
            assertEquals(0, TraceStore.get("rag.dynamic.agentCalls"));
            verifyDraft(registry, DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchMode.AUTO, "roster prompt", "Draft");
            assertEquals(0, TraceStore.get("rag.dynamic.agentCalls"));
            assertEquals("SKIPPED", TraceStore.get("chat.agentOrch.verifyVerdict"));
            assertEquals("prompt_agent_reentry", TraceStore.get("chat.agentOrch.roleSwapReason"));
            assertFalse(registry.isInternalChatEligible("prompt-helper"));
            assertFalse(internalRegistry(nova, "prompt").isInternalChatEligible("nova-core"));
            verifyDraft(internalRegistry(nova, "prompt"), DynamicRagRoute.HYBRID_AGENTIC_RAG,
                    SearchMode.AUTO, null, "Draft");
            assertEquals(0, TraceStore.get("rag.dynamic.agentCalls"));
            assertEquals("agent_ineligible", TraceStore.get("chat.agentOrch.roleSwapReason"));
            verify(nova, never()).runInternal(any());
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void terminalVerificationHttpFailuresAreRecordedWithoutRetry() {
        try {
            for (int status : List.of(401, 403, 429)) {
                var nova = mock(ProductAgent.class);
                when(nova.id()).thenReturn("nova-core");
                when(nova.available()).thenReturn(true);
                if (status == 429) {
                    when(nova.runInternal(any())).thenThrow(new dev.langchain4j.exception.HttpException(status, "limited"));
                } else {
                    when(nova.runInternal(any())).thenReturn(ProductAgent.AgentResult.failed(
                            "nova-core", "provider_http_" + status, 0));
                }
                verifyDraft(internalRegistry(nova, "bean"), DynamicRagRoute.HYBRID_AGENTIC_RAG,
                        SearchMode.AUTO, null, "Draft");
                assertEquals(1, TraceStore.get("rag.dynamic.agentCalls"));
                assertEquals("FAILED", TraceStore.get("chat.agentOrch.verifyVerdict"));
                assertEquals("http_" + status, TraceStore.get("chat.agentOrch.roleSwapReason"));
                assertEquals(true, TraceStore.get("chat.agentOrch.cooldownNonRetryable"));
                assertEquals(false, TraceStore.get("chat.agentOrch.synergyApplied"));
                verify(nova).runInternal(any());
                verify(nova, never()).run(any());
            }
            var wrappedNova = mock(ProductAgent.class);
            when(wrappedNova.id()).thenReturn("nova-core");
            when(wrappedNova.available()).thenReturn(true);
            when(wrappedNova.runInternal(any())).thenThrow(new RuntimeException("wrapper",
                    org.springframework.web.client.HttpClientErrorException.create(
                            org.springframework.http.HttpStatus.FORBIDDEN, "Forbidden",
                            org.springframework.http.HttpHeaders.EMPTY, new byte[0], null)));
            verifyDraft(internalRegistry(wrappedNova, "bean"), DynamicRagRoute.HYBRID_AGENTIC_RAG,
                    SearchMode.AUTO, null, "Draft");
            assertEquals(1, TraceStore.get("rag.dynamic.agentCalls"));
            assertEquals("http_403", TraceStore.get("chat.agentOrch.roleSwapReason"));
            assertEquals(true, TraceStore.get("chat.agentOrch.cooldownNonRetryable"));
            verify(wrappedNova).runInternal(any());
            verify(wrappedNova, never()).run(any());
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void orchestrationNeedsAnObservedExecutionAndPass() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        try {
            TraceStore.put("orch.mode", "agentic");
            TraceStore.put("chat.agentOrch.verifyVerdict", "PASS");
            assertAgentState("SKIPPED_BY_POLICY", release);
            TraceStore.put("rag.dynamic.agentCalls", 1);
            assertAgentState("VERIFIED_OK", release);
            TraceStore.put("chat.agentOrch.verifyVerdict", "PARTIAL");
            assertAgentState("EXECUTED_NO_EVIDENCE", release);
            TraceStore.put("tool.invoke.receipts", List.of(Map.of()));
            assertAgentState("EXECUTED_NO_EVIDENCE", release);
        } finally {
            TraceStore.clear();
        }
    }

    private static void assertAgentState(String expected, ChatWorkflow.FinalVerificationReleaseDecision release) {
        ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                false, List.of(), release, false, false, true);
        assertEquals(expected, TraceStore.get("chat.subsystem.agentOrchState"));
    }

    private static ProductAgentRegistry internalRegistry(ProductAgent nova, String kind) {
        var entries = List.of(new ProductAgentsProperties.Entry("nova-core", "Nova Core", "verify", kind,
                        List.of("chat"), List.of("test"), true, "free", "nova prompt"),
                new ProductAgentsProperties.Entry("prompt-helper", "Prompt Helper", "helper", "prompt",
                        List.of("chat"), List.of("test"), true, "free", "roster prompt"));
        return new ProductAgentRegistry(new ProductAgentsProperties("awx.product-agents.v1", true, entries),
                List.of(nova), () -> null);
    }

    private static void verifyDraft(ProductAgentRegistry registry, DynamicRagRoute route, SearchMode mode,
                                    String prompt, String draft) {
        var beans = new StaticListableBeanFactory(Map.of("productAgentRegistry", registry));
        ChatWorkflow.verifyInternalDraft(beans.getBeanProvider(ProductAgentRegistry.class), true, mode, route,
                prompt, "What does the sensor report?", draft, Map.of("W1",
                        new ClaimVerifierService.WebPassage("https://example.org/spec", "The sensor reports 22 degrees.")));
    }

    private static ChatRequestDto attributeRequest(String query) {
        return ChatRequestDto.builder().message(query).sessionId(37L).searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO).useWebSearch(true).build();
    }
}
