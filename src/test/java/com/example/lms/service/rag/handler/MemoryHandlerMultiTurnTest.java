package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.postprocess.OutputSanitizer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Field;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class MemoryHandlerMultiTurnTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void isolatesSessionsAndSkipsModelMetadataAndFailureSentinels() throws Exception {
        ChatHistoryService history = mock(ChatHistoryService.class);
        when(history.getConversationMemorySnapshot(eq(101L)))
                .thenReturn(ChatHistoryService.ConversationMemorySnapshot.empty());
        when(history.getConversationMemorySnapshot(eq(202L)))
                .thenReturn(ChatHistoryService.ConversationMemorySnapshot.empty());
        when(history.getFormattedRecentHistory(eq(101L), anyInt())).thenReturn(List.of(
                "User: 원신에서 베스나는 누구냐?",
                "Assistant: 베스나는 5성 바람 원소 한손검 캐릭터입니다.",
                "System: ?MODEL?chatgpt-oauth:gpt-6.2-sol",
                "User: 조화가 좋은 캐릭터는 누구냐?",
                "Assistant: " + OutputSanitizer.MISSING_BODY_NOTICE));
        when(history.getFormattedRecentHistory(eq(202L), anyInt())).thenReturn(List.of(
                "User: 국민취업지원제도 신청 자격이 어떻게 돼?",
                "Assistant: 소득·연령 기준에 따라 I유형과 II유형으로 나뉩니다."));

        MemoryHandler handler = new MemoryHandler(history);
        Field maxTurns = MemoryHandler.class.getDeclaredField("maxTurns");
        maxTurns.setAccessible(true);
        maxTurns.setInt(handler, 8);

        String mem101 = handler.loadForSession(101L);
        assertNotNull(mem101);
        assertTrue(mem101.contains("베스나"));
        assertFalse(mem101.contains("국민취업지원제도"));
        assertFalse(mem101.contains("?MODEL?"));
        assertFalse(mem101.contains(OutputSanitizer.MISSING_BODY_NOTICE));
        assertEquals("loaded", TraceStore.get("memory.load.status"));

        String mem202 = handler.loadForSession(202L);
        assertNotNull(mem202);
        assertTrue(mem202.contains("국민취업지원제도"));
        assertFalse(mem202.contains("베스나"));
    }

    @Test
    void recordsDistinctTraceSignalsForEmptyMemoryVsLoadFailureWhileReturningNull() throws Exception {
        ChatHistoryService history = mock(ChatHistoryService.class);
        when(history.getConversationMemorySnapshot(eq(303L)))
                .thenReturn(ChatHistoryService.ConversationMemorySnapshot.empty());
        when(history.getFormattedRecentHistory(eq(303L), anyInt())).thenReturn(List.of());
        when(history.getConversationMemorySnapshot(eq(404L)))
                .thenThrow(new IllegalStateException("db connection down"));

        MemoryHandler handler = new MemoryHandler(history);
        Field maxTurns = MemoryHandler.class.getDeclaredField("maxTurns");
        maxTurns.setAccessible(true);
        maxTurns.setInt(handler, 8);

        TraceStore.clear();
        assertNull(handler.loadForSession(303L));
        assertEquals("empty", TraceStore.get("memory.load.status"));
        assertEquals("empty_memory", TraceStore.get("memory.load.reason"));
        assertEquals("empty_memory", TraceStore.get("memory.rehydrate.reason"));

        TraceStore.clear();
        assertNull(handler.loadForSession(404L));
        assertEquals("error", TraceStore.get("memory.load.status"));
        assertEquals("load_error", TraceStore.get("memory.load.reason"));
        assertEquals("IllegalStateException", TraceStore.get("memory.load.errorType"));
        assertEquals("load_error", TraceStore.get("memory.rehydrate.reason"));
    }
}
