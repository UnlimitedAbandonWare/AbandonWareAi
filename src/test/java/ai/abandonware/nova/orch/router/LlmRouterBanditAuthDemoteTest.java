package ai.abandonware.nova.orch.router;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContextHolder;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * 401/403 (AUTH_MISSING) must demote a chat route across turns for the
 * configured window, so the next chat turn does not spend a full provider
 * attempt on a route that already answered auth/permission failure.
 */
class LlmRouterBanditAuthDemoteTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void secondTurnAfterAuthFailureSkipsDemotedProvider() {
        // Generic cooldown disabled: only the auth-demote window may hide "groq".
        LlmRouterBandit bandit = new LlmRouterBandit(props(0L, "groq", "openai"));

        LlmRouterBandit.Selected first = bandit.pick("llmrouter.auto");
        assertNotNull(first);
        assertEquals("groq", first.key());

        bandit.recordOutcome("groq", false, 30L, LlmFailureClass.AUTH_MISSING);

        LlmRouterBandit.Selected second = bandit.pick("llmrouter.auto");
        assertNotNull(second, "openai must remain pickable after groq is demoted");
        assertEquals("openai", second.key(),
                "turn 2 after a 401/403 must skip the demoted provider, not retry it");

        LlmRouterBandit.Selected third = bandit.pick("llmrouter.auto");
        assertNotNull(third);
        assertEquals("openai", third.key(),
                "the auth demote window must persist across consecutive turns");
    }

    @Test
    void allAuthDemotedProvidersAreNotReAdmittedByCooldownEscape() {
        LlmRouterBandit bandit = new LlmRouterBandit(props(0L, "groq"));

        assertEquals("groq", bandit.pick("llmrouter.auto").key());
        bandit.recordOutcome("groq", false, 30L, LlmFailureClass.AUTH_MISSING);

        assertNull(bandit.pick("llmrouter.auto"),
                "an auth-demoted route must not be re-admitted by the all-cooldown escape");
    }

    @Test
    void nonAuthFailureKeepsExistingCooldownEscape() {
        LlmRouterBandit bandit = new LlmRouterBandit(props(0L, "groq"));

        assertEquals("groq", bandit.pick("llmrouter.auto").key());
        bandit.recordOutcome("groq", false, 30L, LlmFailureClass.PROVIDER_ERROR);

        assertNotNull(bandit.pick("llmrouter.auto"),
                "non-auth failures keep the existing all-cooldown escape behavior");
    }

    private static LlmRouterProperties props(long cooldownMs, String... keys) {
        LlmRouterProperties props = new LlmRouterProperties();
        Map<String, LlmRouterProperties.ModelConfig> models = new LinkedHashMap<>();
        for (String key : keys) {
            LlmRouterProperties.ModelConfig cfg = new LlmRouterProperties.ModelConfig();
            cfg.setEnabled(true);
            cfg.setName(key);
            cfg.setProvider(key);
            cfg.setBaseUrl("https://example.invalid/v1");
            cfg.setWeight(1.0d);
            models.put(key, cfg);
        }
        props.setEnabled(true);
        props.setCooldownMs(cooldownMs);
        props.setModels(models);
        return props;
    }
}
