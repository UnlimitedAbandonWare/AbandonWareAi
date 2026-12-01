package ai.abandonware.nova.orch.aop;

import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * api-first local-eligibility must recognize every provider alias that
 * ChatFallbackPolicy.normalizeProvider maps to the canonical local provider
 * "ollama_3090". A local route declared with the canonical name (or a case /
 * punctuation variant) must not be counted as a distinct cloud provider in
 * nextEligibleSelection: it would otherwise consume an
 * apiFirstCloudProviderCap slot and let a configured paid route stay untried.
 */
class LlmRouterApiFirstLocalEligibilityTest {

    @Test
    void localEligibilityRecognizesNormalizedLocalProviderNames() throws Throwable {
        Method method = LlmRouterAspect.class
                .getDeclaredMethod("isLocalEligibilityProvider", String.class);
        method.setAccessible(true);
        for (String provider : new String[]{
                "ollama_3090", "ollama_local", "ollama-local",
                "Ollama_3090", "local", "LOCAL", "ollama", "Ollama", "", "   "}) {
            assertTrue((Boolean) method.invoke(null, provider),
                    "provider '" + provider + "' must be local-eligible");
        }
        assertTrue((Boolean) method.invoke(null, new Object[]{null}),
                "null provider must stay local-eligible (blank config default)");
    }

    @Test
    void cloudProvidersStayNonLocal() throws Throwable {
        Method method = LlmRouterAspect.class
                .getDeclaredMethod("isLocalEligibilityProvider", String.class);
        method.setAccessible(true);
        for (String provider : new String[]{
                "openai", "OpenAI", "gemini", "groq", "anthropic", "chatgpt_oauth"}) {
            assertFalse((Boolean) method.invoke(null, provider),
                    "provider '" + provider + "' must stay cloud-eligible");
        }
    }
}
