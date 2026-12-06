package com.example.lms.service;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import ai.abandonware.nova.orch.compress.DynamicContextCompressor;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.domain.enums.SourceCredibility;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.orchestration.ExecutionPlan;
import com.example.lms.orchestration.ExecutionPlanApplier;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.orchestration.StrategyConflictResolver;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.ner.NamedEntityExtractor;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.FactVerificationStatus;
import com.example.lms.service.verification.NamedEntityValidator;
import com.example.lms.service.verification.SourceAnalyzerService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Executors;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Adversarial & boundary regression suite for the Adaptive Architecture Upgrade (2026-12-06).
 * Covers SOL-01..SOL-05 invariants:
 * 1) ExecutionPlanApplier oscillation elimination, safety breaker preservation, and transient override cleanup
 * 2) ChatRunExecutionContext duplicate SEARCH_STARTED stage suppression + PLANNED != STARTED GraphRAG gate
 * 3) Same-URL GraphRAG REFUTE passage preservation & 4-way exact lineage attribution ([W1], [W2], [W1,W2], [])
 * 4) QueryDomain.STUDY non-HIGH-risk promotion & romanized explicit web coverage
 * 5) FactVerifierService trusted partial subset rescue with explicit conflict disclosure vs single-fact conflict hold
 * 6) ALCE qualitative CitationGate metrics (non-applicable separation, empty-answer 0.0 recall, precision stuffing guard)
 * 7) DynamicContextCompressor REFUTE counterexample slot preservation
 */
class AdaptiveArchitectureUpgradeRegressionTest {

    @AfterEach
    void tearDown() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void executionPlanApplierClearsTransientOverridesOnNormalTransitionAndRespectsSafetyBreakers() {
        var resolver = new StrategyConflictResolver();
        var applier = new ExecutionPlanApplier(resolver);
        var ctx = new GuardContext();
        // Both distinct and same-key caller-explicit overrides must survive plan transitions!
        ctx.putPlanOverride("caller.customTimeoutMs", 4500);
        ctx.putPlanOverride("extremeZ.budgetMs", 1000);

        // Stage 1a: low recall + high risk triggers EXTREMEZ (priority EXTREMEZ > HYPERNOVA > OVERDRIVE).
        TraceStore.put("outCount", 0L);
        ctx.setHighRiskQuery(true);

        ExecutionPlan extreme = applier.apply(ctx, null);
        assertTrue(extreme.extremeZEnabled());
        // Safety circuit-breaker flags must NEVER be forced to false by ExtremeZ.
        assertNull(ctx.getPlanOverride("extremeZ.skipWhenStrikeMode"));
        assertNull(ctx.getPlanOverride("extremeZ.skipWhenWebRateLimited"));
        assertNull(ctx.getPlanOverride("extremeZ.skipWhenAuxDown"));
        assertEquals(8, ctx.planInt("extremeZ.maxSubQueries", 0));
        assertEquals(2200, ctx.planInt("extremeZ.budgetMs", 0));

        // Stage 1b: normal recall + high risk triggers HYPERNOVA (sets gateChain.highRiskTail.strict=true).
        TraceStore.put("outCount", 5L);
        ctx.setHighRiskQuery(true);
        ExecutionPlan hypernova = applier.apply(ctx, null);
        assertEquals(ExecutionPlan.PrimaryMode.HYPERNOVA, hypernova.primaryMode());
        assertTrue(ctx.planBool("gateChain.highRiskTail.strict", false));
        assertNull(ctx.getPlanOverride("extremeZ.maxSubQueries"));
        assertEquals(1000, ctx.planInt("extremeZ.budgetMs", 0), "Same-key caller override must restore when leaving EXTREMEZ");

        // StrategyConflictResolver wrote routing.trigger.highRiskTail=true into TraceStore;
        // Stage 2 with normal signals must NOT self-latch highRiskTail from that trace key.
        ctx.setHighRiskQuery(false);
        ExecutionPlan normal = applier.apply(ctx, null);
        assertEquals(ExecutionPlan.PrimaryMode.NORMAL, normal.primaryMode());
        assertFalse(ctx.planBool("extremeZ.enabled", true));
        // Transient ExtremeZ/Hypernova overrides must be cleaned up or reset to false on NORMAL transition.
        assertNull(ctx.getPlanOverride("extremeZ.maxSubQueries"));
        assertNull(ctx.getPlanOverride("gateChain.highRiskTail.strict"));
        assertFalse(ctx.planBool("cancelShield.breadcrumb", true));
        // Both distinct and same-key caller-supplied overrides remain intact!
        assertEquals(4500, ctx.planInt("caller.customTimeoutMs", 0));
        assertEquals(1000, ctx.planInt("extremeZ.budgetMs", 0));
    }

    @Test
    void chatRunExecutionContextSuppressesDuplicateSearchStartedPerLaneWhilePreservingDistinctLanes() {
        var registry = new ChatRunRegistry();
        var begin = registry.beginOrJoin(901L);
        var run = begin.context();
        List<ChatStreamEvent.StatusSignal> observed = new ArrayList<>();
        run.observeRagStages(observed::add);

        try (var ignored = ChatRunExecutionContext.bind(run)) {
            ChatRunExecutionContext.reportRagStage("source_search_started", "web", "Web search 1");
            ChatRunExecutionContext.reportRagStage("source_search_started", "web", "Duplicate web search 2");
            // Legitimate vector lane search in the same run MUST still emit!
            ChatRunExecutionContext.reportRagStage("source_search_started", "vector", "Vector search 1");
            ChatRunExecutionContext.reportRagStage("source_search_started", "vector", "Duplicate vector search 2");
            ChatRunExecutionContext.reportRagStage("search_expansion_started", "lite_escalation");
            ChatRunExecutionContext.reportRagStage("search_expansion_started", "lite_escalation");
            ChatRunExecutionContext.reportRagStage("evidence_ranked", "Rerank completed");
        }

        assertEquals(4, observed.size());
        assertEquals(
                List.of("source_search_started", "source_search_started", "search_expansion_started", "evidence_ranked"),
                observed.stream().map(ChatStreamEvent.StatusSignal::code).toList());
        assertEquals(Boolean.TRUE, TraceStore.get("rag.dynamic.duplicateSearchSuppressed"));
    }

    @Test
    void relationEvidenceStepDoesNotEmitSearchStartedWhenSkippedAndPreservesSameUrlRefutePassage() {
        var exec = new ContextAwareExecutorService(Executors.newFixedThreadPool(2));
        var registry = new ChatRunRegistry();
        try {
            var brave = mock(BraveSearchService.class);
            var attribution = mock(RagEvidenceAttributionService.class);
            var step = new ChatRelationEvidenceStep(brave, exec, false);

            // Case 1: Brave disabled -> skipped before dispatch -> ZERO SEARCH_STARTED execution events!
            when(brave.isEnabled()).thenReturn(false);
            var beginSkip = registry.beginOrJoin(902L);
            List<ChatStreamEvent.ExecutionEventSignal> skipEvents = new ArrayList<>();
            beginSkip.context().observeExecutionEvents(skipEvents::add);
            String url = "https://supabase.com/docs/guides/auth";
            Content base1 = Content.from(TextSegment.from(
                    "Supabase Auth issues signed JWT access tokens for client sessions.",
                    Metadata.from(Map.of("url", url, "source", url))));
            Content base2 = Content.from(TextSegment.from(
                    "Row level security policies evaluate auth.uid() independently in Postgres.",
                    Metadata.from(Map.of("url", url + "/rls", "source", url + "/rls"))));

            try (var ignored = ChatRunExecutionContext.bind(beginSkip.context())) {
                SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
                var untouched = step.expand("Explain Supabase Auth limitations.", "Supabase Auth",
                        List.of(base1, base2), List.of("supabase.com"), attribution, 1_200L);
                assertSame(untouched.get(0), base1);
            }
            assertTrue(skipEvents.isEmpty(), "Skipped relation step must never emit SEARCH_STARTED");
            assertEquals("brave_unavailable", TraceStore.get("relationReasoning.expandSkipReason"));

            // Case 2: Brave enabled + same URL returns both duplicate SUPPORT and distinct REFUTE counterexample.
            TraceStore.clear();
            when(brave.isEnabled()).thenReturn(true);
            var citations = List.of(
                    new RagEvidenceMetadata("W1", "WEB", "Auth", url, null, null, null, 1, 0.9, "brave"),
                    new RagEvidenceMetadata("W2", "WEB", "RLS", url + "/rls", null, null, null, 2, 0.9, "brave"));
            when(attribution.priorTurnCitableEvidence(anyString(), anyList())).thenReturn(citations);
            when(attribution.relationPassages(eq(citations), anyList(), anyList(), anyList())).thenReturn(List.of(
                    new RelationPassage(citations.get(0), "One client maintains authorization cookies."),
                    new RelationPassage(citations.get(1), "Independent database policies select permitted rows.")));
            when(brave.searchWithMeta(anyString(), anyInt())).thenAnswer(inv -> {
                String q = inv.getArgument(0);
                if (q.contains("limitations")) {
                    // Same exact URL as base1, but REFUTE direction with distinct limitation passage!
                    return BraveSearchResult.ok(List.of(
                            "Known limitation: server-side rendering cookies require explicit refresh middleware to avoid stale JWTs.\nURL: " + url), 12L);
                }
                // Same exact URL in SUPPORT direction -> must still collapse against base1!
                return BraveSearchResult.ok(List.of(
                        "Additional support text on the same base page that collapses under base slot.\nURL: " + url), 12L);
            });

            var beginRun = registry.beginOrJoin(903L);
            List<ChatStreamEvent.ExecutionEventSignal> runEvents = new ArrayList<>();
            beginRun.context().observeExecutionEvents(runEvents::add);
            List<Content> expanded;
            try (var ignored = ChatRunExecutionContext.bind(beginRun.context())) {
                SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
                expanded = step.expand("Explain the causal relationship documented by Supabase.", "Supabase Auth",
                        List.of(base1, base2), List.of("supabase.com"), attribution, 1_200L);
            }
            assertEquals(1, runEvents.size());
            assertEquals("SEARCH_STARTED", runEvents.get(0).eventType());
            assertEquals("none", TraceStore.get("relationReasoning.expandSkipReason"));
            // base1 + base2 + 1 REFUTE passage on same URL (duplicate SUPPORT on same URL collapsed!)
            assertEquals(3, expanded.size());
            assertEquals("REFUTE", expanded.get(2).textSegment().metadata().toMap().get("relation_direction"));
        } finally {
            exec.shutdownNow();
        }
    }

    @Test
    void sameUrlGraphAndOrdinaryCandidatesPreserveExactFourWayMarkerLineage() {
        String sharedUrl = "https://docs.spring.io/spring-boot/reference/web/servlet.html";
        Content ordinaryW1 = Content.from(TextSegment.from(
                "Spring MVC configures DispatcherServlet automatically when spring-boot-starter-web is present.",
                Metadata.from(Map.of("url", sharedUrl, "source", sharedUrl, "title", "Spring Boot Web"))));
        Content graphW2 = Content.from(TextSegment.from(
                "Limitation: custom WebMvcConfigurationSupport disables Spring Boot default MVC auto-configuration.",
                Metadata.from(Map.of(
                        "url", sharedUrl,
                        "source", sharedUrl,
                        "title", "Spring Boot Web Limitations",
                        "relation_graph", "true",
                        "relation_direction", "REFUTE",
                        "graphPath", "relation_graph:refute",
                        "retrieval_source", "relation_graph"))));
        List<Content> promptWebDocs = List.of(ordinaryW1, graphW2);

        var gate = configuredEvidenceGate();
        var citationGate = new CitationGate(true);
        var attribution = new RagEvidenceAttributionService(gate, citationGate, null);
        var promoted = attribution.promoteForPromptDetailed(
                "Spring Boot DispatcherServlet WebMvcConfigurationSupport 한계 설명",
                promptWebDocs, List.of(), List.of(), QueryDomain.STUDY, false);

        assertEquals(2, promoted.evidence().size());
        assertEquals("W1", promoted.evidence().get(0).marker());
        assertEquals("W2", promoted.evidence().get(1).marker());

        // Compute exact graph promoted markers via the production ChatWorkflow.computeGraphPromotedMarkers helper!
        Set<String> exactGraphMarkers = Set.copyOf(
                ChatWorkflow.computeGraphPromotedMarkers(promptWebDocs, promoted.evidence()));
        assertEquals(Set.of("W2"), exactGraphMarkers);
        assertEquals(0, countGraphDelivered(List.of(promoted.evidence().get(0)), exactGraphMarkers), "[W1] only -> 0");
        assertEquals(1, countGraphDelivered(List.of(promoted.evidence().get(1)), exactGraphMarkers), "[W2] only -> 1");
        assertEquals(1, countGraphDelivered(promoted.evidence(), exactGraphMarkers), "[W1, W2] -> 1");
        assertEquals(0, countGraphDelivered(List.of(), exactGraphMarkers), "[] -> 0");
    }

    private static int countGraphDelivered(List<RagEvidenceMetadata> finalEvidence, Set<String> graphPromotedMarkers) {
        return (int) finalEvidence.stream()
                .filter(ev -> ev.marker() != null && graphPromotedMarkers.contains(ev.marker()))
                .count();
    }

    @Test
    void studyDomainPromotesSingleAuthoritativeExplicitWebSourceWhenNonHighRisk() {
        var attribution = new RagEvidenceAttributionService(
                configuredEvidenceGate(), new CitationGate(true), null);
        String oracleUrl = "https://docs.oracle.com/en/java/javase/17/language/records.html";
        Content doc = Content.from(TextSegment.from(
                "Java record classes declare immutable data carriers with canonical constructors.",
                Metadata.from(Map.of("url", oracleUrl, "source", oracleUrl, "title", "Record Classes"))));

        var result = attribution.promoteForPromptDetailed(
                "Java 17 record canonical constructor 동작 원리 알려줘",
                List.of(doc), List.of(), List.of(), QueryDomain.STUDY, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, result.status());
        assertEquals(1, result.evidence().size());
        assertEquals("W1", result.evidence().get(0).marker());

        // High-risk query on STUDY domain must STILL enforce strict multi-source floor (3 citations in SAFE mode).
        var highRiskCtx = new GuardContext();
        highRiskCtx.setHighRiskQuery(true);
        GuardContextHolder.set(highRiskCtx);
        var blockedHighRisk = attribution.promoteForPromptDetailed(
                "Java 17 record canonical constructor 동작 원리 알려줘",
                List.of(doc), List.of(), List.of(), QueryDomain.STUDY, false);
        assertNotEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, blockedHighRisk.status());
    }

    @Test
    void factVerifierRescuesTrustedPartialSubsetWhenUncitedRumorCausesCredibilityConflictAndHoldsDirectConflict() {
        String question = "Spring Boot 가상 스레드 활성화 설정 방법을 알려줘";
        String officialUrl = "https://docs.spring.io/spring-boot/reference/features/spring-application.html";
        String officialFact = "spring.threads.virtual.enabled=true 설정으로 가상 스레드를 활성화합니다.";
        String rumorUrl = "https://community.example.com/rumor";
        String rumorText = "루머에 따르면 다음 버전에서 해당 설정이 삭제될 것이라는 추측이 있습니다.";
        String draft = officialFact + " [W1](" + officialUrl + ")";
        var passages = Map.of(
                "W1", new ClaimVerifierService.WebPassage(officialUrl, officialFact),
                "W2", new ClaimVerifierService.WebPassage(rumorUrl, rumorText));

        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from("{\"verdict\":\"CONSISTENT\"}")).build());
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyOrdinaryAttributedSubset(eq(question), anyString(), eq("answer-model"), anyMap()))
                .thenReturn(new ClaimVerifierService.VerificationResult(draft, List.of(), true, false, false, true));

        SourceAnalyzerService analyzer = mock(SourceAnalyzerService.class);
        when(analyzer.analyze(anyString(), anyString())).thenAnswer(inv -> {
            String qArg = inv.getArgument(0);
            String cArg = inv.getArgument(1);
            if (question.equals(qArg)) {
                return SourceCredibility.CONFLICTING;
            }
            if (cArg != null && cArg.contains("community.example.com")) {
                return SourceCredibility.FAN_MADE_SPECULATION;
            }
            return SourceCredibility.OFFICIAL;
        });

        var promptBuilder = mock(com.example.lms.prompt.PromptBuilder.class);
        when(promptBuilder.build(any())).thenReturn("FACT_META_CHECK prompt");
        FactVerifierService service = new FactVerifierService(
                judge, classifier, analyzer, claims, configuredEvidenceGate(), promptBuilder);
        ReflectionTestUtils.setField(service, "entityExtractor", (NamedEntityExtractor) ignored -> List.of());
        ReflectionTestUtils.setField(service, "authorityScorer",
                new AuthorityScorer("", "", "", "", "", "docs.spring.io", "", "", "", 1.0, 0.85, 0.80, 0.70, 0.55, 0.25));

        var rescued = service.verifyOrdinaryWebSubset(
                question, "[W1] " + officialFact + "\n[W2] " + rumorText, "", draft, "answer-model", false, passages);

        assertEquals("partial", rescued.status());
        assertFalse(rescued.acceptedForMemory());
        assertFalse(rescued.releaseBlocked());
        assertTrue(rescued.answer().contains(officialFact));
        assertTrue(rescued.answer().contains("※ 주의:"), "Conflict/speculation disclosure must be appended");
        assertEquals(Boolean.TRUE, TraceStore.get("factVerifier.partialConflictDisclosed"));

        // Counterexample guard 1 (SOL-05 §2.3): draft cites ONLY official [W1] while uncited official [W2] contradicts it -> MUST hold on BOTH SourceCredibility.CONFLICTING and MetaVerdict.CONFLICTING!
        TraceStore.clear();
        String secondOfficialUrl = "https://docs.spring.io/spring-boot/reference/features/other.html";
        var twoOfficialConflict = Map.of(
                "W1", new ClaimVerifierService.WebPassage(officialUrl, "Default port is 8080."),
                "W2", new ClaimVerifierService.WebPassage(secondOfficialUrl, "Default port is 9090."));
        var earlyHeld = service.verifyOrdinaryWebSubset(
                question, "[W1] Default port is 8080.\n[W2] Default port is 9090.",
                "", "Default port is 8080. [W1](" + officialUrl + ")", "answer-model", false, twoOfficialConflict);
        assertEquals("rejected", earlyHeld.status(), "Cherry-picked [W1] with uncited official [W2] must hold on early SourceCredibility.CONFLICTING");

        TraceStore.clear();
        when( judge.chat(anyList()) ).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from("{\"verdict\":\"CONFLICTING\"}")).build());
        var heldConflict = service.verifyOrdinaryWebSubset(
                "기본 포트가 뭐야?", "[W1] Default port is 8080.\n[W2] Default port is 9090.",
                "", "Default port is 8080. [W1](" + officialUrl + ")", "answer-model", false, twoOfficialConflict);
        assertEquals("rejected", heldConflict.status());

        // Counterexample guard 2: HIGH-risk financial derivatives query must NEVER use partial conflict rescue!
        TraceStore.clear();
        String highRiskQuestion = "투자 선물 옵션 증거금 기준을 알려줘";
        var highRiskAnalyzer = mock(SourceAnalyzerService.class);
        when(highRiskAnalyzer.analyze(anyString(), anyString())).thenReturn(SourceCredibility.CONFLICTING);
        FactVerifierService highRiskService = new FactVerifierService(
                judge, classifier, highRiskAnalyzer, claims, configuredEvidenceGate(),
                mock(com.example.lms.prompt.PromptBuilder.class));
        var heldHighRisk = highRiskService.verifyOrdinaryWebSubset(
                highRiskQuestion, "[W1] " + officialFact + "\n[W2] " + rumorText, "", draft, "answer-model", false, passages);
        assertEquals("rejected", heldHighRisk.status());
    }

    private static EvidenceGate configuredEvidenceGate() {
        var gate = new EvidenceGate(0.05d, 0.02d, 0.6d, 0.8d, false);
        var props = new com.example.lms.guard.GuardProfileProps();
        props.setProfile("PROFILE_MEMORY");
        ReflectionTestUtils.setField(gate, "guardProfileProps", props);
        return gate;
    }

    @Test
    void citationGateQualitativeAssessmentSeparatesNonApplicableEmptyAndLowPrecisionStuffing() {
        var gate = new CitationGate(true);

        // 1) Pure calculation / translation -> NOT_APPLICABLE (never vacuously 1.0)
        var nonApplicable = gate.evaluateQualitative("계산해 125 * 48", "6000입니다.", false, Map.of());
        assertFalse(nonApplicable.citationApplicable());
        assertEquals("NOT_APPLICABLE", nonApplicable.status());
        assertEquals(0.0d, nonApplicable.citationRecall());

        // 2) Evidence-expected question with empty / evasive answer -> EMPTY_OR_UNGROUNDED (0.0 recall, anti-Goodhart!)
        var emptyAns = gate.evaluateQualitative("Spring Boot 3.4 변경점 알려줘", "", true, Map.of());
        assertTrue(emptyAns.citationApplicable());
        assertEquals("EMPTY_OR_UNGROUNDED", emptyAns.status());
        assertEquals(0.0d, emptyAns.citationRecall());

        // 3) Citation stuffing ([W1][W2][W3] where W2 & W3 are unrelated) -> LOW_PRECISION (< 0.5)
        var passages = Map.of(
                "W1", new CitationGate.CitedPassageInfo("W1", "https://docs.spring.io/boot",
                        "Spring Boot 3.4 supports structured logging out of the box.", 0.95d),
                "W2", new CitationGate.CitedPassageInfo("W2", "https://example.com/unrelated-cooking",
                        "Bake the sourdough bread for thirty minutes at high heat.", 0.40d),
                "W3", new CitationGate.CitedPassageInfo("W3", "https://example.org/unrelated-weather",
                        "Tomorrow will bring heavy rainfall across coastal regions.", 0.40d));
        var stuffed = gate.evaluateQualitative(
                "Spring Boot 3.4 structured logging 지원 여부 알려줘",
                "Spring Boot 3.4는 structured logging 기능을 기본 지원합니다 [W1][W2][W3].",
                true,
                passages);
        assertEquals("LOW_PRECISION", stuffed.status());
        assertEquals(1.0d, stuffed.citationRecall(), 1e-6);
        assertEquals(1.0d / 3.0d, stuffed.citationPrecision(), 1e-6);

        // 4) Numeric distortion (claim says 100ms while excerpt says 10ms) -> numeric guard rejects false support!
        var numericMismatch = gate.evaluateQualitative(
                "Spring Boot 기본 타임아웃 알려줘",
                "Spring Boot 기본 타임아웃은 100ms 입니다 [W1].",
                true,
                Map.of("W1", new CitationGate.CitedPassageInfo(
                        "W1", "https://docs.spring.io/boot", "Spring Boot default timeout is 10ms.", 0.95d)));
        assertEquals("EMPTY_OR_UNGROUNDED", numericMismatch.status());
        assertEquals(0.0d, numericMismatch.citationRecall(), 1e-6);
    }

    @Test
    void dynamicContextCompressorPreservesRefuteCounterexampleCandidateUnderTightBudget() {
        var props = new NovaOrchestrationProperties();
        props.getRagCompressor().setEnabled(true);
        props.getRagCompressor().setAblationGuidedEnabled(true);
        props.getRagCompressor().setMinDocs(2);
        props.getRagCompressor().setMaxDocs(2);
        props.getRagCompressor().setMaxContents(2);
        props.getRagCompressor().setAblationPressureThreshold(0.10d);
        var compressor = new DynamicContextCompressor(props);

        TraceStore.put("rag.compress.applied", true);
        Content support1 = Content.from(TextSegment.from(
                "Feature alpha improves throughput under batch workloads in benchmark A.",
                Metadata.from(Map.of("url", "https://docs.example.org/a", "source", "https://docs.example.org/a"))));
        Content support2 = Content.from(TextSegment.from(
                "Feature alpha throughput guide and configuration defaults in benchmark B.",
                Metadata.from(Map.of("url", "https://docs.example.org/b", "source", "https://docs.example.org/b"))));
        Content refute3 = Content.from(TextSegment.from(
                "Known issue: under transactional serializable isolation, feature alpha causes lock contention.",
                Metadata.from(Map.of(
                        "url", "https://docs.example.org/c",
                        "source", "https://docs.example.org/c",
                        "relation_direction", "REFUTE",
                        "graphPath", "relation_graph:refute"))));

        var comp = compressor.composeForPrompt("feature alpha throughput", List.of(support1, support2, refute3), List.of());
        assertNotNull(comp);
        assertTrue(comp.web().size() >= 2);
        assertTrue(comp.web().stream().anyMatch(c ->
                "REFUTE".equalsIgnoreCase(String.valueOf(c.textSegment().metadata().toMap().get("relation_direction")))),
                "REFUTE counterexample candidate must survive baseline compression");

        // Spread / AnchorProbe 6-doc pool counterexample (caught by Devin worker d12): REFUTE must still survive!
        Content support4 = Content.from(TextSegment.from(
                "Feature alpha throughput tuning guide on host D.",
                Metadata.from(Map.of("url", "https://docs.example.net/d", "source", "https://docs.example.net/d"))));
        Content support5 = Content.from(TextSegment.from(
                "Feature alpha throughput production notes on host E.",
                Metadata.from(Map.of("url", "https://docs.example.com/e", "source", "https://docs.example.com/e"))));
        Content support6 = Content.from(TextSegment.from(
                "Feature alpha throughput architecture overview on host F.",
                Metadata.from(Map.of("url", "https://guide.example.io/f", "source", "https://guide.example.io/f"))));
        var spreadComp = compressor.composeForPrompt(
                "feature alpha throughput",
                List.of(support1, support2, support4, support5, support6, refute3),
                List.of());
        assertNotNull(spreadComp);
        assertTrue(spreadComp.web().stream().anyMatch(c ->
                "REFUTE".equalsIgnoreCase(String.valueOf(c.textSegment().metadata().toMap().get("relation_direction")))),
                "REFUTE counterexample candidate must survive AnchorProbe/Spread reselection");
    }
}
