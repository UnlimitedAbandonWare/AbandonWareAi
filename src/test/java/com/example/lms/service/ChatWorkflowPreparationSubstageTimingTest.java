package com.example.lms.service;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.debug.ai.ChatUsageLedger;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.learning.gemini.LearningWriteInterceptor;
import com.example.lms.nlp.QueryDomainClassifier;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.detector.UniversalDomainDetector;
import com.example.lms.service.rag.handler.MemoryHandler;
import com.example.lms.service.rag.handler.MemoryWriteInterceptor;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.chat.interceptor.UnderstandAndMemorizeInterceptor;
import com.example.lms.service.routing.ModelRouter;
import com.example.lms.service.strategy.DomainStrategyFactory;
import com.example.lms.service.subject.SubjectAnalysis;
import com.example.lms.service.subject.SubjectCategory;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.service.verbosity.SectionSpecGenerator;
import com.example.lms.service.verbosity.VerbosityDetector;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Answers.CALLS_REAL_METHODS;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.nullable;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * Observability contract for DEMO1 per-substage preparation timing.
 * One preparation run must emit all four substage keys with elapsedMs >= 0,
 * in the console "[rag-pipeline] stage=<key> elapsedMs=<n>" format that the
 * chat latency map parses, plus TraceStore keys
 * "rag.pipeline.preparation.<key>.latencyMs".
 */
class ChatWorkflowPreparationSubstageTimingTest {

    private static final List<String> SUBSTAGES = List.of(
            "history_load", "query_rewrite", "memory_context_compress", "prompt_build");

    @Test
    void preparationRunEmitsAllSubstageElapsedKeys() {
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("The fixture value is 42. [D1]")).build());
        ModelRouter modelRouter = mock(ModelRouter.class);
        when(modelRouter.route(
                anyString(), nullable(String.class), anyString(), anyInt(), anyString()))
                .thenReturn(model);
        when(modelRouter.routeMain(
                anyString(), nullable(String.class), nullable(String.class), anyInt(),
                nullable(String.class), anyString(), anyBoolean()))
                .thenReturn(model);
        when(modelRouter.resolveModelName(model)).thenReturn("prep-substage-fake");
        SubjectResolver subjectResolver = mock(SubjectResolver.class);
        when(subjectResolver.analyze(anyString(), anyList(), any())).thenReturn(
                SubjectAnalysis.builder().category(SubjectCategory.GENERAL).build());
        UniversalDomainDetector domainDetector = mock(UniversalDomainDetector.class);
        when(domainDetector.detect(anyString(), any())).thenReturn("GENERAL");
        QueryContextPreprocessor preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.getInteractionRules(anyString())).thenReturn(Map.of());
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");

        String sourceId = "733e4ea2-4fb1-45d2-92a0-054ee9d3eb4b";
        AttachmentService attachmentService = mock(AttachmentService.class);
        var metadata = dev.langchain4j.data.document.Metadata.from(Map.of(
                "source", "attachment", "sourceId", "attachment:" + sourceId, "sourceRevision", 1L,
                "displayName", "fixture.txt", "documentRole", "reference", "locator", "line 1"));
        when(attachmentService.asDocumentsForSession(anyList(), nullable(String.class),
                eq(AttachmentOwnerIdentity.forAnonymous("release-gate-owner")), anyString()))
                .thenReturn(List.of(Document.from("The fixture value is 42.", metadata)));

        RagEvidenceAttributionService attribution = mock(RagEvidenceAttributionService.class);
        var provenance = new RagEvidenceMetadata.AttachmentProvenance(
                "attachment:" + sourceId, 1L, "fixture.txt", "reference", "line 1");
        var citation = new RagEvidenceMetadata("D1", "LOCAL_DOC", "fixture.txt",
                "attachment:" + sourceId, null, null, null, 1, 1.0, "test", provenance);
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(List.of(citation), 0, 0, 0, 0, 1, 1));
        when(attribution.appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));

        FactVerifierService verifier = mock(FactVerifierService.class);
        when(verifier.verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(
                        "The fixture value is 42. [D1]", "unknown", false, false));

        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of(
                dev.langchain4j.rag.content.Content.from(
                        dev.langchain4j.data.segment.TextSegment.from("unrelated vector context"))));
        var hybrid = mock(com.example.lms.service.rag.HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), any())).thenReturn(List.of());

        ChatWorkflow workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "interactionPolicyMode", "off");
        ReflectionTestUtils.setField(workflow, "promptContextRefinerEnabled", false);
        ReflectionTestUtils.setField(workflow, "queryDomainClassifier", new QueryDomainClassifier());
        ReflectionTestUtils.setField(workflow, "guardProfileProps", new GuardProfileProps());
        ReflectionTestUtils.setField(workflow, "subjectResolver", subjectResolver);
        ReflectionTestUtils.setField(workflow, "domainDetector", domainDetector);
        ReflectionTestUtils.setField(workflow, "domainStrategyFactory", new DomainStrategyFactory());
        ReflectionTestUtils.setField(workflow, "verbosityDetector", new VerbosityDetector());
        ReflectionTestUtils.setField(workflow, "sectionSpecGenerator", new SectionSpecGenerator());
        ReflectionTestUtils.setField(workflow, "qcPreprocessor", preprocessor);
        ReflectionTestUtils.setField(workflow, "evidenceAwareGuard", mock(EvidenceAwareGuard.class));
        ReflectionTestUtils.setField(workflow, "promptBuilder", new StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "modelRouter", modelRouter);
        ReflectionTestUtils.setField(workflow, "lengthVerifier",
                mock(com.example.lms.service.answer.LengthVerifierService.class));
        ReflectionTestUtils.setField(workflow, "answerExpander",
                mock(com.example.lms.service.answer.AnswerExpanderService.class));
        ReflectionTestUtils.setField(workflow, "verifier", verifier);
        ReflectionTestUtils.setField(workflow, "attachmentService", attachmentService);
        ReflectionTestUtils.setField(workflow, "memoryHandler", mock(MemoryHandler.class));
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        ReflectionTestUtils.setField(workflow, "learningWriteInterceptor",
                mock(LearningWriteInterceptor.class));
        ReflectionTestUtils.setField(workflow, "memoryWriteInterceptor",
                mock(MemoryWriteInterceptor.class));
        ReflectionTestUtils.setField(workflow, "understandAndMemorizeInterceptor",
                mock(UnderstandAndMemorizeInterceptor.class));
        ReflectionTestUtils.setField(workflow, "finalAnswerPostProcessor",
                new FinalAnswerPostProcessor(new OutputSanitizer()));
        ReflectionTestUtils.setField(workflow, "chatUsageLedger", new ChatUsageLedger());
        ReflectionTestUtils.setField(workflow, "llmProvider", "local");
        ReflectionTestUtils.setField(workflow, "defaultModel", "prep-substage-fake");
        ReflectionTestUtils.setField(workflow, "llmTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "requestedModelTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "llmMaxAttempts", 0);
        ReflectionTestUtils.setField(workflow, "llmBackoffMs", 0L);
        ReflectionTestUtils.setField(workflow, "llmRetryMaxTotalMs", 5_000L);
        ReflectionTestUtils.setField(workflow, "llmFastBailoutMinTimeoutHitsWithEvidence", 10);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToCompletions", false);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToResponses", false);
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        ReflectionTestUtils.setField(workflow, "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(workflow, field, 2);
        ReflectionTestUtils.setField(workflow, "rescueCount",
                new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "ragSvc", rag);
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.vecTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);

        Logger ragLogger = (Logger) org.slf4j.LoggerFactory.getLogger("rag.pipeline");
        Level previousLevel = ragLogger.getLevel();
        ragLogger.setLevel(Level.DEBUG);
        ListAppender<ILoggingEvent> appender = new ListAppender<>();
        appender.start();
        ragLogger.addAppender(appender);
        GuardContextHolder.clear();
        TimeBudgetContext.clear();
        TraceStore.clear();
        try {
            var request = ChatRequestDto.builder()
                    .message("Based only on the attached document, what is the fixture value?")
                    .model("prep-substage-fake").maxTokens(256).mode("FACT")
                    .memoryMode("FULL").searchMode(SearchMode.AUTO).polish(false)
                    .useWebSearch(false).useRag(true).useVerification(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                    .attachmentIds(List.of(sourceId)).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
            workflow.continueChat(request, ignored -> List.of());

            for (String substage : SUBSTAGES) {
                Object value = TraceStore.get("rag.pipeline.preparation." + substage + ".latencyMs");
                assertTrue(value instanceof Number && ((Number) value).longValue() >= 0L,
                        "missing TraceStore key for substage " + substage);
            }
            List<String> lines = appender.list.stream()
                    .map(ILoggingEvent::getFormattedMessage).toList();
            for (String substage : SUBSTAGES) {
                assertTrue(lines.stream().anyMatch(line -> line.contains(
                        "[rag-pipeline] stage=" + substage + " elapsedMs=")),
                        "missing console timing line for substage " + substage);
            }
        } finally {
            ragLogger.detachAppender(appender);
            ragLogger.setLevel(previousLevel);
            GuardContextHolder.clear();
            TimeBudgetContext.clear();
            TraceStore.clear();
        }
    }

    private static RagEvidenceAttributionService.PromotionResult promoted(
            List<RagEvidenceMetadata> evidence,
            int webCandidates, int webLocators,
            int vectorCandidates, int vectorLocators,
            int localCandidates, int localLocators) {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                evidence, webCandidates, webLocators, vectorCandidates, vectorLocators,
                localCandidates, localLocators);
    }
}
