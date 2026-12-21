package com.example.lms.service.postprocess;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class FinalAnswerPostProcessorCitationLinks1219Test {
    private static final String IMAGE = "![센서 [W2]](https://example.org/manual)";
    private static final String BODY = "센서 설치 방법은 매뉴얼에서 확인할 수 있습니다.";
    private static final String NOTICE = "인용을 자동 검증하지 못했습니다.";
    private static final List<RagEvidenceMetadata> SOURCES = List.of(
            new RagEvidenceMetadata("W1", "WEB", "Guide", "https://example.org/guide",
                    null, 10, 12, 1, null, null),
            new RagEvidenceMetadata("W2", "WEB", "Manual", "https://example.org/manual",
                    null, 80, 84, 2, null, null));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void imageAltMarkerAloneDoesNotTriggerCitationVerificationNotice() {
        String content = BODY + "\n\n" + IMAGE;
        var result = finish(content);
        assertEquals(content, result.content());
        assertFalse(result.memorySaveAllowed());
    }

    @Test
    void realCitationAdjacentToImageStillTriggersNoticeAndPreservesImage() {
        String content = BODY + " [W1]\n\n" + IMAGE;
        var result = finish(content);
        assertTrue(result.content().startsWith(NOTICE));
        assertTrue(result.content().endsWith(content));
        assertFalse(result.memorySaveAllowed());
    }

    private static FinalAnswerPostProcessor.Result finish(String content) {
        TraceStore.put("factVerifier.judgeUnavailable", true);
        return new FinalAnswerPostProcessor(new OutputSanitizer()).process(
                new FinalAnswerPostProcessor.Request(content, content, false, false,
                        true, true, false, false, false, null, SOURCES));
    }
}
