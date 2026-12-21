package com.example.lms.service;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

class ChatWorkflowHistoryRecallRoutingTest {
    private static final String RECENT_HISTORY =
            "User: 재귀 함수를 존댓말로 설명해 줘.\nAssistant: 재귀 함수는 자기 자신을 호출하고 종료 조건에서 멈춥니다.";

    @ParameterizedTest
    @ValueSource(strings = {
            "아까 설명한 내용에서 핵심만 다시 정리해 줘.",
            "앞서 알려준 내용의 요점만 다시 요약해 주세요."
    })
    void summaryRequestsStayInGeneration(String query) {
        assertNull(ChatWorkflow.composeRecentHistoryFallback(query, RECENT_HISTORY));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "방금 내가 보낸 질문을 그대로 다시 말해줘.",
            "내가 직전 메시지에서 \"요점만 다시 요약해 주세요\"라고 했는지 알려줘."
    })
    void explicitAndQuotedRecallKeepTheHistoryResponse(String query) {
        assertNotNull(ChatWorkflow.composeRecentHistoryFallback(query, RECENT_HISTORY));
    }
}
