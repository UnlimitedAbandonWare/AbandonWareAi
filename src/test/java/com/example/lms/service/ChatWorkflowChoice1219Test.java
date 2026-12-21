package com.example.lms.service;

import com.example.lms.domain.enums.MemoryMode;
import com.example.lms.domain.enums.VisionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.guard.GuardProfile;
import com.example.lms.guard.InteractionEvidencePolicy;
import com.example.lms.rag.model.QueryDomain;
import dev.langchain4j.model.chat.ChatModel;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowChoice1219Test {
    @AfterEach void cleanup() {
        ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "clearWorkflowState");
    }

    @Test void sessionSafetyTakesPrecedence() {
        var free = ChatRequestDto.builder().message("/free").build();
        var both = ChatRequestDto.builder().message("/free /strict").build();
        var study = ChatRequestDto.builder().message("/free 국민취업지원 신청").build();
        assertEquals(VisionMode.STRICT, ChatWorkflow.resolveVisionMode(QueryDomain.GAME,"HIGH",free,null,true));
        assertEquals(VisionMode.STRICT, ChatWorkflow.resolveVisionMode(QueryDomain.SENSITIVE,"LOW",free,null,true));
        assertEquals(VisionMode.STRICT, ChatWorkflow.resolveVisionMode(QueryDomain.STUDY,"LOW",study,null,true));
        assertEquals(VisionMode.FREE, ChatWorkflow.resolveVisionMode(QueryDomain.STUDY,"LOW",free,null,true));
        assertEquals(VisionMode.STRICT, ChatWorkflow.resolveVisionMode(QueryDomain.GAME,"LOW",both,null,true));
        assertTrue(ChatWorkflow.isExplicitStrictVisionRequest(QueryDomain.GAME,"LOW",free,"strict"));
        var auto = ChatWorkflow.resolveVisionMode(QueryDomain.GAME,"LOW",null,"safe",true);
        assertEquals(VisionMode.FREE, auto);
        assertEquals(VisionMode.STRICT, ChatWorkflow.resolveVisionMode(QueryDomain.GAME,"LOW",null,"safe",false));
        assertEquals(VisionMode.FREE, InteractionEvidencePolicy.offDecision().enforceVision(auto));
        var facts = InteractionEvidencePolicy.InteractionObservation.withFacts(mock(InteractionEvidencePolicy.ManipulationFact.class));
        assertEquals(VisionMode.STRICT, InteractionEvidencePolicy.evaluate(facts,
                InteractionEvidencePolicy.FeatureMode.ENFORCE).enforceVision(auto));
    }

    @Test void emptyRequestReturnsReadableMarkerWithoutGeneration() {
        Object fixture = ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "memoryHoldFixture");
        ChatWorkflow workflow = ReflectionTestUtils.invokeMethod(fixture, "workflow");
        var model = mock(ChatModel.class);
        ReflectionTestUtils.setField(workflow, "chatModel", model);
        var request = ChatRequestDto.builder().message(" ").useWebSearch(false).useRag(false).build();
        var result = workflow.continueChat(request, ignored -> List.of());
        assertEquals("정보 없음", result.content());
        verifyNoInteractions(model);
    }

    @Test void exactModernAndLegacyMarkersCannotReinforce() {
        var workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow,"enableAssistantReinforcement",true);
        assertNull(write(workflow," \u003f\ubea3\ub0ab\u0020\u003f\ub181\uc4ec "));
        assertNotNull(write(workflow,"'정보 없음'은 데이터가 비어 있다는 표시입니다."));
        assertNull(write(workflow," 정보 없음 "));
    }

    private Object write(ChatWorkflow workflow, String answer) {
        return ReflectionTestUtils.invokeMethod(workflow, "prepareFinalizedAssistantWrite",
                "chat-5", "예제", answer, 0.5, null, VisionMode.STRICT, GuardProfile.STRICT, MemoryMode.FULL);
    }
}
