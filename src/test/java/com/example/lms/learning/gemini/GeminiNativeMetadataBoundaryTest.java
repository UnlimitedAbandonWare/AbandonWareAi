package com.example.lms.learning.gemini;

import dev.langchain4j.model.output.FinishReason;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;

class GeminiNativeMetadataBoundaryTest {
    private GeminiGateway.GroundedChatMetadata metadata(GeminiGateway.CompletionMetadata completion) throws Exception {
        var result = new GeminiGateway.GenerationResult("Synthetic public text.", null, null, true,
                List.of("Synthetic public text."), "gemini-fixture", completion);
        var constructor = GeminiGateway.GroundedChatMetadata.class.getDeclaredConstructor(GeminiGateway.GenerationResult.class);
        constructor.setAccessible(true);
        return constructor.newInstance(result);
    }

    @ParameterizedTest
    @ValueSource(strings = {"STOP", "MAX_TOKENS", "SAFETY"})
    void completionAndExactUsageSurviveNativeAdapter(String reason) throws Exception {
        var usage = new GeminiGateway.UsageMetadata(12, 8, 30, 10, null);
        var observed = metadata(new GeminiGateway.CompletionMetadata(reason, null, false, usage));
        var expected = reason.equals("STOP") ? FinishReason.STOP
                : reason.equals("MAX_TOKENS") ? FinishReason.LENGTH : FinishReason.CONTENT_FILTER;
        assertEquals(expected, observed.finishReason());
        assertNotNull(observed.tokenUsage());
        assertEquals(12, observed.tokenUsage().inputTokenCount());
        assertEquals(8, observed.tokenUsage().outputTokenCount());
        assertEquals(30, observed.tokenUsage().totalTokenCount());
        assertEquals("gemini-fixture", observed.modelName());
        assertEquals("Synthetic public text.", observed.grounding().originalText());
    }

    @Test void missingMetadataRemainsUnknownWithoutInventedStopOrUsage() throws Exception {
        assertNull(metadata(null).finishReason());
        assertNull(metadata(null).tokenUsage());
        var unknown = metadata(new GeminiGateway.CompletionMetadata(null, null, false, null));
        assertNull(unknown.finishReason());
        assertNull(unknown.tokenUsage());
        assertNull(metadata(new GeminiGateway.CompletionMetadata("FINISH_REASON_UNSPECIFIED", null, false, null)).finishReason());
    }

    @Test void safetySignalsOverrideAnOtherwiseSuccessfulFinish() throws Exception {
        assertEquals(FinishReason.CONTENT_FILTER, metadata(new GeminiGateway.CompletionMetadata("STOP", null, true, null)).finishReason());
        assertEquals(FinishReason.CONTENT_FILTER, metadata(new GeminiGateway.CompletionMetadata("STOP", "SAFETY", false, null)).finishReason());
        assertEquals(FinishReason.STOP, metadata(new GeminiGateway.CompletionMetadata("STOP", "BLOCK_REASON_UNSPECIFIED", false, null)).finishReason());
        for (String reason : List.of("RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"))
            assertEquals(FinishReason.CONTENT_FILTER, metadata(new GeminiGateway.CompletionMetadata(reason, null, false, null)).finishReason());
    }
}
