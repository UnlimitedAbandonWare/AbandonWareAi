package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** DEVIN 20261013 W5: search.enabled=false → zero web-search requests at every display boundary. */
class LensDisplayPrefsSearchEnabledTest {

    private static NovaFocusHistoryService.Context memory(Boolean webSearchEnabled) {
        return new NovaFocusHistoryService.Context(List.of(), "", List.of(), List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED, "fixed-fixture"),
                0, 400, false, webSearchEnabled);
    }

    @Test
    void focusAnswerNeverSearchesWhenMasterSwitchIsOff() throws Exception {
        var chat = mock(ChatService.class);
        var runs = new ChatRunRegistry();
        var adapter = new NovaFocusAnswerService(chat, mock(PublicRequestBudgetGuard.class), runs);
        ReflectionTestUtils.setField(adapter, "searchEnabled", false);
        when(chat.continueChat(any(), isNull(), any())).thenAnswer(call -> {
            ChatRequestDto request = call.getArgument(0);
            assertFalse(request.isUseWebSearch(), "search.enabled=false면 web 요청이 생성되면 안 된다");
            return ChatResult.of("answer", "fixed-fixture", false);
        });
        try {
            adapter.answerResult(null, "이 답변 출처가 뭐야", null, null, memory(Boolean.TRUE), null, () -> true, null);
            verify(chat).continueChat(any(), isNull(), any());
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void focusAnswerHonoursUserWebSearchOff() throws Exception {
        var chat = mock(ChatService.class);
        var runs = new ChatRunRegistry();
        var adapter = new NovaFocusAnswerService(chat, mock(PublicRequestBudgetGuard.class), runs);
        when(chat.continueChat(any(), isNull(), any())).thenAnswer(call -> {
            ChatRequestDto request = call.getArgument(0);
            assertFalse(request.isUseWebSearch(), "사용자 webSearchEnabled=false면 web 요청이 없다");
            return ChatResult.of("answer", "fixed-fixture", false);
        });
        try {
            adapter.answerResult(null, "이 답변 출처가 뭐야", null, null, memory(Boolean.FALSE), null, () -> true, null);
            verify(chat).continueChat(any(), isNull(), any());
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void publicDisplayPipelineSendsNoWebRequestWhenDisabled() {
        var chat = mock(ChatService.class);
        var pipeline = new ConversateAnswerPipeline();
        pipeline.sharedRag(chat);
        pipeline.searchEnabled(false);
        when(chat.continueChat(any(), any())).thenAnswer(call -> {
            ChatRequestDto request = call.getArgument(0);
            assertFalse(request.isUseWebSearch(), "패시브 표시 경로도 OFF면 웹 요청이 없다");
            return ChatResult.of("공식 출처 기준 설명입니다.", "fixed-fixture", false);
        });
        var outcome = pipeline.answerPublicDisplay("공식 출처 알려줘", List.of(), System.currentTimeMillis(), "req-search-off");
        assertNotNull(outcome.card(), "검색 없이도 카드는 생성된다");
        verify(chat).continueChat(any(), any());
    }

    @Test
    void publicDisplayPipelineStillAllowsWebWhenEnabled() {
        var chat = mock(ChatService.class);
        var pipeline = new ConversateAnswerPipeline();
        pipeline.sharedRag(chat);
        var captured = new ChatRequestDto[1];
        when(chat.continueChat(any(), any())).thenAnswer(call -> {
            captured[0] = call.getArgument(0);
            return ChatResult.of("공식 출처 기준 설명입니다.", "fixed-fixture", false);
        });
        pipeline.answerPublicDisplay("공식 출처 알려줘", List.of(), System.currentTimeMillis(), "req-search-on");
        assertNotNull(captured[0]);
        assertTrue(captured[0].isUseWebSearch(), "ON이면 기존 출처 요청 판단이 웹을 켠다");
    }
}
