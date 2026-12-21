package com.example.lms.service;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic inputs only: no model, search, persistence or runtime dependencies. */
class ChatWorkflowMessages1219Test {
    @Test void noInformationUsesReadableExactMarkerAndPreservesLegacyCompatibility() {
        assertEquals("정보 없음", ChatWorkflowMessages.NO_INFORMATION);
        assertTrue(ChatWorkflowMessages.isNoInformationMarker(" 정보 없음 "));
        assertTrue(ChatWorkflowMessages.isNoInformationMarker("\u003f\ubea3\ub0ab\u0020\u003f\ub181\uc4ec"));
        assertFalse(ChatWorkflowMessages.isNoInformationMarker(null));
        assertFalse(ChatWorkflowMessages.isNoInformationMarker(""));
        assertFalse(ChatWorkflowMessages.isNoInformationMarker("문서에서 '정보 없음'이라는 표식을 설명합니다."));
        assertFalse(ChatWorkflowMessages.isNoInformationMarker("정보 없음: 이유를 설명합니다."));
    }

    @Test void compositionErrorsDoNotClaimSearchReturnedNothing() {
        assertEquals("검색 결과가 있지만 답변을 만들지 못했습니다. 다시 시도해 주세요.",
                ChatWorkflowMessages.RESCUE_FAILED);
        assertEquals("답변을 구성하는 중 오류가 발생했습니다.", ChatWorkflowMessages.COMPOSE_FAILED);
        assertTrue(ChatWorkflowMessages.COMPOSER_UNAVAILABLE.contains("사용할 수 없어"));
        assertFalse(ChatWorkflowMessages.COMPOSE_FAILED.contains("검색 결과가 없"));
    }

    @Test void evidencePromptsKeepInputOrderCitationAndEditingConstraints() {
        for (String prompt : new String[]{ChatWorkflowMessages.EVIDENCE_USER, ChatWorkflowMessages.EDIT_USER}) {
            String rendered = prompt.formatted("QUESTION_1219", "DRAFT_1219", "EVIDENCE_1219");
            assertTrue(rendered.indexOf("QUESTION_1219") < rendered.indexOf("DRAFT_1219"));
            assertTrue(rendered.indexOf("DRAFT_1219") < rendered.indexOf("EVIDENCE_1219"));
            assertFalse(rendered.contains("%s"));
        }
        for (String prompt : new String[]{ChatWorkflowMessages.EVIDENCE_SYSTEM, ChatWorkflowMessages.EDIT_SYSTEM}) {
            assertTrue(prompt.contains("새로운 사실·수치·날짜를 추가하지 마세요"));
            assertTrue(prompt.contains("[n]"));
            assertTrue(prompt.contains("근거 부족"));
        }
        assertTrue(ChatWorkflowMessages.EDIT_SYSTEM.contains("문단·목록 구조"));
        assertEquals(" | ", ChatWorkflowMessages.EVIDENCE_ID_SEPARATOR);
    }

    @Test void titleAndProjectionInstructionsRemainReadableAndBounded() {
        assertEquals("(제목 없음)", ChatWorkflowMessages.UNTITLED);
        assertTrue(ChatWorkflowMessages.IDEA_SYSTEM.contains("고위험"));
        assertTrue(ChatWorkflowMessages.IDEA_SYSTEM.contains("전문 조언을 대체하지 않는다고"));
        assertTrue(ChatWorkflowMessages.IDEA_SYSTEM.contains("기존 답변과 모순되지 않는"));
        assertTrue(ChatWorkflowMessages.IDEA_SYSTEM.contains("한국어"));
        String rendered = ChatWorkflowMessages.FINAL_USER.formatted("QUESTION_1219", "MERGED_1219");
        assertTrue(rendered.indexOf("QUESTION_1219") < rendered.indexOf("MERGED_1219"));
        assertTrue(rendered.contains("[MERGED ANSWER]"));
        assertTrue(rendered.contains("중복을 제거"));
        assertTrue(rendered.contains("가정·추정은 명확히 구분"));
    }

    @Test void nullDocumentUsesReadableTitleInWorkflow() throws Exception {
        var method = ChatWorkflow.class.getDeclaredMethod("safeTitle", dev.langchain4j.rag.content.Content.class);
        method.setAccessible(true);
        assertEquals("(제목 없음)", method.invoke(null, new Object[]{null}));
    }

    @Test void labelsAndLogArgumentsRetainTheirShape() {
        assertEquals("\n- 시도 내역: ", ChatWorkflowMessages.ATTEMPT_LABEL);
        assertEquals("\n- 관리자 확인용 식별자: ", ChatWorkflowMessages.ADMIN_LABEL);
        String rescue = ChatWorkflowMessages.RESCUE_EVIDENCE_LOG + ChatWorkflowMessages.RESCUE_COMPOSER_LOG;
        assertEquals(7, rescue.split("\\{\\}", -1).length - 1);
        assertTrue(rescue.startsWith("[Rescue]#{}, visionMode={}"));
        assertTrue(rescue.contains("(queryHash={})"));
        assertTrue(ChatWorkflowMessages.MEMORY_FAILED_LOG.endsWith(": {}"));
    }
}
