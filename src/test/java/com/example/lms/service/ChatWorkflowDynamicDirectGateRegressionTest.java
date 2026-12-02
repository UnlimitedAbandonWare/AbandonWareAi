package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry.PriorWebEvidence;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowDynamicDirectGateRegressionTest {

    @Test
    void publicAutoConceptQueryWithUiUseWebSearchTrueStillPermitsDirectAnswer() {
        var uiResolved = ChatRequestDto.builder()
                .message("이진 탐색 트리와 해시 테이블의 시간 복잡도 차이를 간단히 설명해줘")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build();

        assertTrue(NoEvidenceChatFallback.permitsDynamicDirectAnswer(uiResolved));
    }

    @Test
    void factStrictAndExplicitVerificationBlockDynamicDirectAnswer() {
        var base = ChatRequestDto.builder()
                .message("태양계에서 지구의 자연 위성 이름을 한 단어로 답해주세요.")
                .searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO);

        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(base.mode("FACT").build()));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(base.mode("STRICT").build()));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(
                base.mode(null).useVerification(true).build()));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(
                base.mode(null).useVerification(null).message("/strict 지구 위성").build()));
    }

    @Test
    void priorWebEvidenceReuseRemainsEligibleEvenWhenUiRequestHadWebSearch() {
        var retained = List.of(Content.from(TextSegment.from(
                "Battery capacity: 4400 mAh",
                Metadata.from(Map.of("url", "https://example.org/spec", "source", "https://example.org/spec")))));
        var supplier = ChatWorkflow.priorWebEvidenceSupplier(retained);
        var owner = AttachmentOwnerIdentity.forActor("gate-regression", null);
        var req = ChatRequestDto.builder()
                .message("아까 검색한 모델의 배터리 용량은?")
                .sessionId(88L)
                .searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO)
                .useWebSearch(true)
                .build();
        req.bindVerifiedRequestOwner(owner);
        var run = mock(ChatRunExecutionContext.class);
        when(run.belongsToSession(88L)).thenReturn(true);
        var expected = new PriorWebEvidence(retained, 21L);
        when(run.priorWebEvidenceSnapshot(owner.hash())).thenReturn(expected);

        var resolved = ChatWorkflow.resolvePriorWebEvidence(req, run, supplier);
        assertEquals(expected, resolved);
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(resolved.documents(), req));
    }
}
