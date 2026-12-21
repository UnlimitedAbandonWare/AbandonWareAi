package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.routing.ModelRouter;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowBoundary1219Test {
    private static final String FIXTURE_ID = "733e4ea2-4fb1-45d2-92a0-054ee9d3eb4b";
    @AfterEach void clear() {
        ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "clearWorkflowState");
    }

    @Test void normalizesOnlyValidNumericIdsAndGeneratesDistinctKeys() {
        for (Object id : List.of(42L, "chat-42", "42")) assertEquals("chat-42", key(id));
        for (Object id : new Object[]{"", "abc", null, "chat-abc"}) {
            assertNotEquals(UUID.fromString(key(id)), UUID.fromString(key(id)));
        }
    }

    private String key(Object value) {
        ChatRequestDto dto = ChatRequestDto.builder().build();
        dto.setSessionId(value);
        return ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "extractSessionKey", dto);
    }

    @ParameterizedTest
    @ValueSource(strings={"JSON만 출력해 주세요", "코드만 작성해 주세요", "숫자만", "한 줄", "두 문장", "100자 이내로 요약해 주세요"})
    void omitConflictingLengthAtModel(String format) {
        assertEquals(0, countPolicies("다음 가상 카탈로그를 설명해 주세요. " + format));
    }

    @Test void retainPolicyForOrdinaryExplanation() {
        assertEquals(1, countPolicies("가상 카탈로그의 속성과 내용을 자세히 설명해 주세요."));
    }

    @Test void quotedExampleIsNotADirective() {
        assertEquals(1, countPolicies("예시 문장 ‘JSON만 출력해 주세요’의 뜻을 상세히 설명해 주세요."));
    }

    @Test void subjectCharacterCountKeepsLengthAtModel() {
        assertEquals(1, countPolicies("20자 비밀번호 정책의 보안상 이점을 자세히 설명해줘"));
    }

    @Test void chosenQuotedFormatSuppressesLengthAtModel() {
        assertEquals(0, countPolicies("Reply in the format \"JSON only\" with no explanation."));
    }

    @Test void originalProviderTextNeverGetsAnOptionalAppendix() {
        var flow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        var attribution = mock(RagEvidenceAttributionService.class);
        try (var scope = mockStatic(ChatRunExecutionContext.class, CALLS_REAL_METHODS)) {
            scope.when(ChatRunExecutionContext::isProviderOriginalTextRequired).thenReturn(true);
            String result = ReflectionTestUtils.invokeMethod(flow, "appendFinalEvidenceOnce",
                    "original", List.of(), List.of(), "Explain in detail.", attribution,
                    List.of(mock(RagEvidenceMetadata.class)));
            assertEquals("original", result);
            verifyNoInteractions(attribution);
        }
    }

    @Test void promotedSingleAttachmentHasNoExtraLengthPolicy() {
        assertEquals(0, countPolicies("Based only on the attached document, summarize its value.", true));
    }

    private int countPolicies(String query) {
        return countPolicies(query, false);
    }

    private int countPolicies(String query, boolean attachment) {
        clear();
        TraceStore.putInternal("web.publicAdaptive", true);
        Object fixture = ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "memoryHoldFixture");
        ChatWorkflow flow = ReflectionTestUtils.invokeMethod(fixture, "workflow");
        if (attachment) bindAttachment(flow);
        // The lightweight gate fixture bypasses Spring's @Value injection.
        Object detector = ReflectionTestUtils.getField(flow, "verbosityDetector");
        java.util.Map.of("minBrief",120, "minStd",250, "minDeep",600, "minUltra",1000,
                "tokBrief",800, "tokStd",1000, "tokDeep",1500, "tokUltra",2200)
                .forEach((key,value) -> ReflectionTestUtils.setField(detector, key, value));
        ModelRouter router = ReflectionTestUtils.invokeMethod(fixture, "modelRouter");
        ChatModel model = ReflectionTestUtils.invokeMethod(fixture, "model");
        var captured = new CopyOnWriteArrayList<List<ChatMessage>>();
        when(model.chat(anyList())).thenAnswer(call -> {
            captured.add(List.copyOf(call.<List<ChatMessage>>getArgument(0)));
            return ChatResponse.builder().aiMessage(AiMessage.from("{\"count\":7}")).build();
        });
        when(router.resolveModelName(model)).thenReturn("gpt-5");
        var request = ChatRequestDto.builder().message(query).model("gpt-5").maxTokens(1024)
                .mode("FACT").memoryMode("FULL").responseLength("deep").searchMode(SearchMode.AUTO)
                .useWebSearch(false).useRag(false).useVerification(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null,null))
                .attachmentIds(List.of(attachment ? FIXTURE_ID : "release-gate-local")).build();
        request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
        flow.continueChat(request, ignored -> List.of());
        if (attachment) assertEquals(Boolean.TRUE, TraceStore.get("prompt.attachment.compactAnswer"));
        assertEquals(1, captured.size(), "fake main model calls");
        assertTrue(captured.get(0).stream().anyMatch(m -> m instanceof SystemMessage));
        return (int)captured.get(0).stream()
                .filter(m -> m instanceof SystemMessage s && s.text().contains("### OUTPUT LENGTH POLICY"))
                .count();
    }

    private static void bindAttachment(ChatWorkflow flow) {
        String id = "attachment:" + FIXTURE_ID;
        var document = dev.langchain4j.data.document.Document.from("The fixture value is 42.",
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                        "source", "attachment", "sourceId", id, "sourceRevision", 1L,
                        "displayName", "fixture.txt", "documentRole", "reference", "locator", "line 1")));
        var attachments = (AttachmentService) ReflectionTestUtils.getField(flow, "attachmentService");
        when(attachments.asDocumentsForSession(anyList(), nullable(String.class),
                eq(AttachmentOwnerIdentity.forAnonymous("release-gate-owner")), anyString()))
                .thenReturn(List.of(document));
        var origin = new RagEvidenceMetadata.AttachmentProvenance(id, 1L, "fixture.txt", "reference", "line 1");
        var citation = new RagEvidenceMetadata("D1", "LOCAL_DOC", "fixture.txt",
                id, null, null, null, 1, 1.0, "test", origin);
        var promoted = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, List.of(citation), 0, 0, 0, 0, 1, 1);
        var service = (RagEvidenceAttributionService) ReflectionTestUtils.getField(flow, "ragEvidenceAttributionService");
        when(service.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean())).thenReturn(promoted);
        when(service.promoteForPromptDetailed(anyString(), nullable(List.class), nullable(List.class),
                anyList(), any(), anyBoolean(), anyBoolean())).thenReturn(promoted);
    }
}
