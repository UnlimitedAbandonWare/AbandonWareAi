package com.example.lms.api;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.rag.graph.BrainStateChatWorkflowAspect;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.example.lms.service.rag.graph.KgChunk;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

class ChatApiConsentedAttachmentCaptureTest {
    private static final String ATTACHMENT_ID = "145fe7f9-78ac-4f16-9e03-a8c4c2498484";
    private static final KgChunk.SourceRef ATTACHMENT =
            new KgChunk.SourceRef("attachment:" + ATTACHMENT_ID, 2L, "source-chunk");
    private final ChatApiController controller = mock(ChatApiController.class);
    private final GeneralGraphScope scope = mock(GeneralGraphScope.class);
    private final GeneralGraphSourceAuthority authority = mock(GeneralGraphSourceAuthority.class);
    private final BrainStateChatWorkflowAspect capture = mock(BrainStateChatWorkflowAspect.class);

    ChatApiConsentedAttachmentCaptureTest() {
        ReflectionTestUtils.setField(controller, "generalGraphSourceAuthority", authority);
        ReflectionTestUtils.setField(controller, "generalGraphCapture", capture);
    }

    @Test
    void partialHoldCapturesOnlyTheConsentedPostedOriginalWithoutTranscriptMemory() {
        ChatRequestDto request = request(true);
        request.bindUsedAttachmentSources(List.of(ATTACHMENT, new KgChunk.SourceRef(
                "attachment:405f57ed-9d5a-4805-b742-f98a314a4740", 2L, "unposted-chunk")));

        capture(request, true, true, true);

        verify(authority).rememberAttachmentSelection(scope, List.of(ATTACHMENT), true);
        verify(capture).captureFinalized(scope, 2L, 3L, List.of(ATTACHMENT), false);
    }

    @Test
    void otherHoldsAndUnconsentedOriginalsStayOutOfCapture() {
        capture(request(true), true, false, true);
        capture(request(false), true, true, true);

        verifyNoInteractions(authority, capture);
    }

    @Test
    void releasedAnswerPreservesIndependentMemoryDecision() {
        capture(request(true), false, false, true);

        verify(capture).captureFinalized(scope, 2L, 3L, List.of(ATTACHMENT), true);
    }

    private void capture(ChatRequestDto request, boolean held, boolean partialHold, boolean memoryApproved) {
        ReflectionTestUtils.invokeMethod(controller, "captureFinalizedGraph", request, scope, 2L, 3L,
                held, partialHold, memoryApproved);
    }

    private static ChatRequestDto request(boolean consent) {
        ChatRequestDto request = new ChatRequestDto();
        request.setMessage("Explain the relationship in the attachment");
        request.setAttachmentIds(List.of(ATTACHMENT_ID));
        request.setAttachmentGraphConsent(consent);
        request.bindUsedAttachmentSources(List.of(ATTACHMENT));
        return request;
    }
}
