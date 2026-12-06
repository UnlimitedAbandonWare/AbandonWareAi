package com.example.lms.service.postprocess;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class FinalAnswerPostProcessorTest {

    private static final FinalAnswerPostProcessor PROCESSOR = new FinalAnswerPostProcessor(new OutputSanitizer());

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void stripsSourcesAppendixRowsWhenBodyHasNoVerifiedWebCitationsAndKeepsCitedOnly() {
        var w1 = new RagEvidenceMetadata("W1", "WEB", "First", "https://example.org/first", null, null, null, 1, null, null);
        var w2 = new RagEvidenceMetadata("W2", "WEB", "Second", "https://example.org/second", null, null, null, 2, null, null);

        String uncitedBodyWithAppendix = """
                This draft mentions no citations at all.

                ---
                ### Sources
                - [W1] First - https://example.org/first
                """;
        var uncitedResult = PROCESSOR.process(new FinalAnswerPostProcessor.Request(
                uncitedBodyWithAppendix, uncitedBodyWithAppendix, true, true, true, false,
                false, false, false, "question", List.of(w1)));
        assertFalse(uncitedResult.content().contains("### Sources"));
        assertFalse(uncitedResult.content().contains("https://example.org/first"));

        String citedSingleWithTwoAppendixRows = """
                Confirmed answer [W1](https://example.org/first).

                ---
                ### Sources
                - [W1] First - https://example.org/first
                - [W2] Second - https://example.org/second
                """;
        var citedResult = PROCESSOR.process(new FinalAnswerPostProcessor.Request(
                citedSingleWithTwoAppendixRows, citedSingleWithTwoAppendixRows, true, true, true, false,
                false, false, false, "question", List.of(w1, w2)));
        assertTrue(citedResult.content().contains("### Sources"));
        assertTrue(citedResult.content().contains("https://example.org/first"));
        assertFalse(citedResult.content().contains("https://example.org/second"));
    }
}
