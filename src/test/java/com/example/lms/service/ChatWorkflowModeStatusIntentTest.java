package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import com.example.lms.dto.ChatRequestDto;

import org.junit.jupiter.api.Test;

class ChatWorkflowModeStatusIntentTest {
    @Test
    void interviewQuestionAsksForDecisionEvidenceWithoutReadingUiState() {
        String question = """
                LLM·RAG 서비스의 운영 면접 가상 사례입니다. 신규 모델은 호출 단가가 30% 낮지만
                상위 백분위 응답시간이 늘었고, 인용을 뒷받침하는 답변 비율은 아직 모릅니다.
                전환 규모를 어떻게 정하겠습니까? 같은 질문과 문서로 유효 답변당 비용, p95 지연,
                근거 일치율을 어떻게 비교할지 설명하세요. 검색과 모델 호출 실패를 구분하고
                중단 또는 복귀할 기준과 아직 필요한 증거를 제시하세요. 30%는 사례의 가정입니다.
                """;

        assertFalse(ChatWorkflow.isCurrentModeStatusRequest(question));
    }

    @Test
    void asksForEnglishSearchEvidenceWithoutReadingUiState() {
        assertFalse(ChatWorkflow.isCurrentModeStatusRequest(
                "Which search and RAG evidence would support a rollout decision?"));
    }

    @Test
    void readsCurrentSearchAndRagState() {
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("현재 검색과 RAG가 켜져 있나요?"));
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("What is the current search and RAG status?"));
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("Is GraphRAG on in the UI?"));
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("Is LogicRAG on in the UI?"));
    }

    @Test
    void ordinarySearchWithAnEmbeddedRagSubstringKeepsItsSearchIntent() {
        assertFalse(ChatWorkflow.isCurrentModeStatusRequest("Search for garage storage on sale"));
    }

    @Test
    void readsEvidenceForNamedUiMode() {
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("Search and RAG mode evidence"));
        assertTrue(ChatWorkflow.isCurrentModeStatusRequest("검색·RAG UI 모드 증거"));
    }

    @Test
    void namedRagModeStatusDoesNotTreatRetrievalToggleAsExecutionEvidence() throws Exception {
        var method = ChatWorkflow.class.getDeclaredMethod("composeCurrentModeStatusFallback",
                String.class, ChatRequestDto.class);
        method.setAccessible(true);
        var request = ChatRequestDto.builder().useRag(true).build();
        for (String question : java.util.List.of("Is GraphRAG on in the UI?", "Is LogicRAG on in the UI?")) {
            String reply = (String) method.invoke(null, question, request);
            assertTrue(reply.contains("RAG: ON"));
            assertTrue(reply.contains("GraphRAG/LogicRAG execution: unverified"));
        }
    }
}
