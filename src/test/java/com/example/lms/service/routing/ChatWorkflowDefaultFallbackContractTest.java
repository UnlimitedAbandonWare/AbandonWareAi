package com.example.lms.service.routing;

import com.example.lms.service.ChatWorkflow;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.lang.reflect.Method;
import java.util.List;
import java.util.function.Predicate;

import org.junit.jupiter.api.Test;

/**
 * sync503 fix-candidate contract test.
 *
 * A /api/chat/sync request with no explicit model resolves its model from the
 * merged/default chain (gemma4:26b). When that resolved default cannot be
 * served the request must fall back to the first servable route in the
 * llmrouter api-first policy order instead of flowing to the call path and
 * surfacing model_unavailable (503).
 *
 * On the base tree the seam does not exist: the reflection helper falls back
 * to returning the resolved id unchanged and the fallback assertion fails
 * (RED). The candidate adds {@code ChatWorkflow.resolveDefaultFallbackCandidate}
 * (GREEN).
 */
class ChatWorkflowDefaultFallbackContractTest {

    @Test
    void unservableResolvedDefaultPicksFirstServableApiFirstRoute() {
        String picked = invokeDefaultFallback("gemma4:26b", false,
                id -> "llmrouter.api3".equals(id), List.of("api3", "openai-balanced"));
        assertEquals("llmrouter.api3", picked,
                "unservable resolved default must fall back to the first servable api-first route");
    }

    @Test
    void unservableResolvedDefaultSkipsUnservablePolicyRoutesInOrder() {
        String picked = invokeDefaultFallback("gemma4:26b", false,
                id -> "llmrouter.openai-balanced".equals(id), List.of("api3", "openai-balanced"));
        assertEquals("llmrouter.openai-balanced", picked,
                "policy order must be respected; first servable route wins");
    }

    @Test
    void servableResolvedDefaultStaysUnchanged() {
        String picked = invokeDefaultFallback("gemma4:26b", false, id -> true,
                List.of("api3", "openai-balanced"));
        assertEquals("gemma4:26b", picked);
    }

    @Test
    void explicitRequestBypassesFallback() {
        String picked = invokeDefaultFallback("gemma4:26b", true,
                id -> "llmrouter.api3".equals(id), List.of("api3"));
        assertEquals("gemma4:26b", picked,
                "explicit model requests must not be rewritten by the default fallback");
    }

    @Test
    void unservableDefaultWithoutServableApiRouteKeepsLocalLastResort() {
        String picked = invokeDefaultFallback("gemma4:26b", false, id -> false,
                List.of("api3", "openai-balanced"));
        assertEquals("gemma4:26b", picked,
                "with no servable api-first route the local default remains the last resort");
    }

    private static String invokeDefaultFallback(String resolved, boolean explicitRequest,
            Predicate<String> servableCheck, List<String> apiFirstOrder) {
        try {
            Method m = ChatWorkflow.class.getDeclaredMethod("resolveDefaultFallbackCandidate",
                    String.class, boolean.class, Predicate.class, List.class);
            m.setAccessible(true);
            return (String) m.invoke(null, resolved, explicitRequest, servableCheck, apiFirstOrder);
        } catch (NoSuchMethodException baseContractMissing) {
            return resolved;
        } catch (ReflectiveOperationException e) {
            throw new AssertionError("candidate seam invocation failed", e);
        }
    }
}
