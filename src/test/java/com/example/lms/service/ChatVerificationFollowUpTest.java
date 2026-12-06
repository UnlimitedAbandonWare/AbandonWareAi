package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.debug.ai.ChatUsageLedger;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.learning.gemini.LearningWriteInterceptor;
import com.example.lms.nlp.QueryDomainClassifier;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.answer.AnswerExpanderService;
import com.example.lms.service.answer.LengthVerifierService;
import com.example.lms.service.chat.interceptor.UnderstandAndMemorizeInterceptor;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.detector.UniversalDomainDetector;
import com.example.lms.service.rag.handler.MemoryHandler;
import com.example.lms.service.rag.handler.MemoryWriteInterceptor;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.ModelRouter;
import com.example.lms.service.strategy.DomainStrategyFactory;
import com.example.lms.service.subject.SubjectAnalysis;
import com.example.lms.service.subject.SubjectCategory;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.service.verbosity.SectionSpecGenerator;
import com.example.lms.service.verbosity.VerbosityDetector;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.mockito.Answers.CALLS_REAL_METHODS;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatVerificationFollowUpTest {
    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void storedMemoryDoesNotCreateAPriorTurn(boolean hasPriorAnswer) {
        String question = "Spring Boot 3.3.x 오픈소스 지원을 마무리한 릴리스 버전과 그 발표에서 권장한 업그레이드 라인을 알려 주세요.";
        String memoryText = "저장된 답변 선호도: 한국어로 답변.";
        long session = 42L;
        var owner = AttachmentOwnerIdentity.forAnonymous("verification-follow-up-owner");
        var history = mock(ChatHistoryService.class);
        var currentUser = new ChatHistoryService.RecentHistoryTurn(102L, "user", question, 1);
        var previousAssistant = new ChatHistoryService.RecentHistoryTurn(101L, "assistant",
                "Spring Boot 3.3의 릴리스 발표를 확인했습니다.", 0);
        when(history.getRecentHistoryWindow(eq(session), anyInt())).thenReturn(Optional.of(hasPriorAnswer
                ? List.of(previousAssistant, currentUser) : List.of(currentUser)));
        when(history.getLastAssistantMessage(session)).thenReturn(hasPriorAnswer
                ? Optional.of(previousAssistant.content()) : Optional.empty());
        var memory = mock(MemoryHandler.class);
        when(memory.loadForSession(session)).thenReturn(memoryText);
        var verifier = mock(FactVerifierService.class);
        when(verifier.verifyDetailed(anyString(), nullable(String.class), eq(memoryText), anyString(),
                anyString(), anyBoolean())).thenReturn(new FactVerifierService.DetailedVerificationResult(
                        "verified draft", "pass", true, true));
        var attachments = mock(AttachmentService.class);
        when(attachments.asDocumentsForSession(anyList(), nullable(String.class), eq(owner), anyString()))
                .thenReturn(List.of(Document.from("The official Spring Boot announcement names 3.3.13.")));
        var attribution = mock(RagEvidenceAttributionService.class);
        when(attribution.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(RagEvidenceAttributionService.PromotionResult.unavailable());
        var workflow = workflow();
        ReflectionTestUtils.setField(workflow, "chatHistoryService", history);
        ReflectionTestUtils.setField(workflow, "memoryHandler", memory);
        ReflectionTestUtils.setField(workflow, "attachmentService", attachments);
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        ReflectionTestUtils.setField(workflow, "verifier", verifier);
        var request = ChatRequestDto.builder().message(question).sessionId(session)
                .model("follow-up-recording-fake").maxTokens(256).mode("FACT").memoryMode("SESSION")
                .searchMode(SearchMode.AUTO).useWebSearch(false).useRag(false).useVerification(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, true))
                .attachmentIds(List.of("verification-follow-up-doc")).build();
        request.bindAttachmentOwnerIdentity(owner);

        try {
            workflow.continueChat(request, ignored -> List.of());

            verify(verifier).verifyDetailed(anyString(), nullable(String.class), eq(memoryText), anyString(),
                    anyString(), eq(hasPriorAnswer));
        } finally {
            GuardContextHolder.clear();
            TimeBudgetContext.clear();
            TraceStore.clear();
        }
    }

    private static ChatWorkflow workflow() {
        var model = mock(ChatModel.class);
        when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("Spring Boot 3.3.13.")).build());
        var router = mock(ModelRouter.class);
        when(router.route(anyString(), nullable(String.class), anyString(), anyInt(), anyString())).thenReturn(model);
        when(router.routeMain(anyString(), nullable(String.class), nullable(String.class), anyInt(),
                nullable(String.class), anyString(), anyBoolean())).thenReturn(model);
        when(router.resolveModelName(model)).thenReturn("follow-up-recording-fake");
        var subject = mock(SubjectResolver.class);
        when(subject.analyze(anyString(), anyList(), any())).thenReturn(
                SubjectAnalysis.builder().category(SubjectCategory.GENERAL).build());
        var detector = mock(UniversalDomainDetector.class);
        when(detector.detect(anyString(), any())).thenReturn("GENERAL");
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.getInteractionRules(anyString())).thenReturn(Map.of());

        var workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "cancelFlags", new ConcurrentHashMap<>());
        ReflectionTestUtils.setField(workflow, "modelRouter", router);
        ReflectionTestUtils.setField(workflow, "subjectResolver", subject);
        ReflectionTestUtils.setField(workflow, "domainDetector", detector);
        ReflectionTestUtils.setField(workflow, "qcPreprocessor", preprocessor);
        ReflectionTestUtils.setField(workflow, "interactionPolicyMode", "off");
        ReflectionTestUtils.setField(workflow, "queryDomainClassifier", new QueryDomainClassifier());
        ReflectionTestUtils.setField(workflow, "guardProfileProps", new GuardProfileProps());
        ReflectionTestUtils.setField(workflow, "domainStrategyFactory", new DomainStrategyFactory());
        ReflectionTestUtils.setField(workflow, "verbosityDetector", new VerbosityDetector());
        ReflectionTestUtils.setField(workflow, "sectionSpecGenerator", new SectionSpecGenerator());
        ReflectionTestUtils.setField(workflow, "evidenceAwareGuard", mock(EvidenceAwareGuard.class));
        ReflectionTestUtils.setField(workflow, "promptBuilder", new StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "lengthVerifier", mock(LengthVerifierService.class));
        ReflectionTestUtils.setField(workflow, "answerExpander", mock(AnswerExpanderService.class));
        ReflectionTestUtils.setField(workflow, "learningWriteInterceptor", mock(LearningWriteInterceptor.class));
        ReflectionTestUtils.setField(workflow, "memoryWriteInterceptor", mock(MemoryWriteInterceptor.class));
        ReflectionTestUtils.setField(workflow, "understandAndMemorizeInterceptor", mock(UnderstandAndMemorizeInterceptor.class));
        ReflectionTestUtils.setField(workflow, "finalAnswerPostProcessor", new FinalAnswerPostProcessor(new OutputSanitizer()));
        ReflectionTestUtils.setField(workflow, "chatUsageLedger", new ChatUsageLedger());
        ReflectionTestUtils.setField(workflow, "llmProvider", "local");
        ReflectionTestUtils.setField(workflow, "defaultModel", "follow-up-recording-fake");
        ReflectionTestUtils.setField(workflow, "llmTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "requestedModelTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "llmRetryMaxTotalMs", 5_000L);
        return workflow;
    }
}
