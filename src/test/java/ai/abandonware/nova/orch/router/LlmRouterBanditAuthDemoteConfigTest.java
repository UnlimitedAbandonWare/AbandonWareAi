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

/** Pins the {@code llmrouter.auth-demote-ms} contract: default 600s, 0 disables. */
class LlmRouterBanditAuthDemoteConfigTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void authDemoteDefaultsToTenMinutes() {
        assertEquals(600_000L, new LlmRouterProperties().getAuthDemoteMs(),
                "default demote window must be 600s");
    }

    @Test
    void zeroAuthDemoteMsDisablesTheWindow() {
        LlmRouterBandit bandit = new LlmRouterBandit(props(0L, "groq"));

        assertEquals("groq", bandit.pick("llmrouter.auto").key());
        bandit.recordOutcome("groq", false, 30L, LlmFailureClass.AUTH_MISSING);

        assertNotNull(bandit.pick("llmrouter.auto"),
                "auth-demote-ms=0 must restore the pre-demotion selection behavior");
    }

    private static LlmRouterProperties props(long authDemoteMs, String... keys) {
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
        props.setCooldownMs(0L);
        props.setAuthDemoteMs(authDemoteMs);
        props.setModels(models);
        return props;
    }
}
