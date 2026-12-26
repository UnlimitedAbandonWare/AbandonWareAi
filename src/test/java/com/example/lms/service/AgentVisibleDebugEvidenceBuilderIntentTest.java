package com.example.lms.service;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AgentVisibleDebugEvidenceBuilderIntentTest {

    @ParameterizedTest
    @ValueSource(strings = {
            "브라우저 캐시의 동작 원리를 설명해 주고, 크롬 최신 버전도 알려 줘.",
            "크롬 최신 버전을 알려 주고, 브라우저 캐시의 동작 원리도 설명해 줘.",
            "브라우저 캐시가 왜 빨라지는지랑 크롬 최신 버전도 알려 줘.",
            "브라우저 캐시의 동작 원리를 설명해 주고, 크롬 최신 버전과 캐시를 지울 때 주의할 점도 알려 줘.",
            "Why do trace minerals matter?",
            "How do I check my browser history?",
            "‘현재 디버그 상태를 알려 줘’를 영어로 번역해 줘.",
            "Translate ‘Show current browser status’ into Korean."
    })
    void ordinaryRequestsStayOnTheAnswerPath(String question) {
        assertFalse(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertFalse(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "현재 디버그 상태를 알려 주세요.",
            "현재 브라우저 스모크 상태를 알려 주세요.",
            "Show current browser status.",
            "Check the current heartbeat.",
            "Show the current provider health."
    })
    void currentDiagnosticsRemainAvailable(String question) {
        assertTrue(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertTrue(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }
}
