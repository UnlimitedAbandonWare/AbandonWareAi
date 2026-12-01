package com.example.lms.service.postprocess;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;

import static com.example.lms.service.postprocess.FinalAnswerPostProcessorCitationIntegrityTest.*;
import static org.junit.jupiter.api.Assertions.*;

class DirectiveCitationContractT01T03T06Test {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void t01t03LateAdmittedSourceKeepsBothExactOccurrencesWithoutAnOrphan() {
        String answer = "The video shows the observation [W1]. The schedule confirms it [W1]. [W9]";
        assertFalse(finish(answer, List.of(), true).content().contains("[W1]"));
        String late = finish(answer, List.of(SOURCE), true).content();
        assertEquals(2, late.split("\\[W1\\]", -1).length - 1);
        assertFalse(late.contains("[W9]"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"pass", "insufficient", "rejected", "unavailable", "skipped"})
    void t06ClaimOutcomesNeverAuthorizeAnUnboundCitation(String outcome) {
        boolean accepted = "pass".equals(outcome);
        boolean known = accepted || "insufficient".equals(outcome) || "rejected".equals(outcome);
        TraceStore.put("finalAnswer.verificationStatus", outcome);
        if ("unavailable".equals(outcome)) TraceStore.put("factVerifier.judgeUnavailable", true);
        var request = new FinalAnswerPostProcessor.Request("Observation [W1]. Unbound [W8].", "Memory [W8].",
                known, accepted, true, !accepted, false, false, false, null, List.of(SOURCE));
        var result = PROCESSOR.process(request);
        assertTrue(result.content().contains("[W1]"));
        assertFalse(result.content().contains("[W8]"));
        assertEquals(outcome, TraceStore.get("finalAnswer.verificationStatus"));
        assertEquals(accepted, result.memorySaveAllowed());
        assertEquals("unavailable".equals(outcome), result.content().startsWith("인용을 자동 검증하지 못했습니다."));
    }

    @Test
    void t06t13OwnedAttachmentLiteralRequestAndMemoryPolicyRemainSeparate() {
        var attachment = new RagEvidenceMetadata("D1", "LOCAL_DOC", "Observation notes", null,
                "observation-notes", 1, 2, null, null, null);
        String text = "Literal [W8]. Notes [D1]. Distinct unsupported claim [W8] [W9].";
        var request = new FinalAnswerPostProcessor.Request(text, text, true, true, true,
                true, false, false, false, "Show literal syntax [W8].", List.of(attachment));
        var result = PROCESSOR.process(request);
        assertTrue(result.content().contains("Literal [W8]"));
        assertEquals(2, result.content().split("\\[W8\\]", -1).length);
        assertTrue(result.content().contains("[D1]"));
        assertFalse(result.content().contains("[W9]"));
        assertNull(result.memoryContent());
        assertEquals("memory_policy_denied", result.memoryDenyReason());
    }
}
