package com.example.lms.llm.gateway;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * gemini-3.8-flash intermittently returns choices[0].message.content=null;
 * langchain4j 1.0.1 turns that into IllegalArgumentException("text cannot be null").
 * The failure is a provider-side malformed response, not an UNKNOWN breaker event.
 */
class LlmGatewayNullContentClassificationTest {

    private final LlmGatewayFailureClassifier classifier = new LlmGatewayFailureClassifier();

    @Test
    void langchain4jNullTextGuardMapsToProviderErrorNotUnknown() {
        assertEquals(LlmFailureClass.PROVIDER_ERROR,
                classifier.classify(new IllegalArgumentException("text cannot be null")));
    }

    @Test
    void wrappedNullContentGuardStillMapsToProviderError() {
        assertEquals(LlmFailureClass.PROVIDER_ERROR,
                classifier.classify(new RuntimeException("gemini call failed",
                        new IllegalArgumentException("text cannot be null"))));
    }

    @Test
    void nullContentSignatureInsideGenericMessageMapsToProviderError() {
        assertEquals(LlmFailureClass.PROVIDER_ERROR,
                classifier.classify(new RuntimeException("upstream adapter: text cannot be null")));
    }

    @Test
    void clientSideConfigNullGuardsStayUnclassified() {
        assertEquals(LlmFailureClass.UNKNOWN,
                classifier.classify(new IllegalArgumentException("apiKey cannot be null")));
        assertEquals(LlmFailureClass.UNKNOWN,
                classifier.classify(new IllegalArgumentException("baseUrl cannot be null")));
        assertEquals(LlmFailureClass.UNKNOWN,
                classifier.classify(new RuntimeException("temperature cannot be null")));
    }

    @Test
    void errorClassifierMarksNullContentAsRetryableProviderMalformed() {
        com.example.lms.llm.LlmErrorClassifier.Result result =
                com.example.lms.llm.LlmErrorClassifier.classify(new RuntimeException("outer",
                        new IllegalArgumentException("text cannot be null")));

        assertEquals("PROVIDER_MALFORMED", result.code());
        assertTrue(result.retryable());
    }
}
