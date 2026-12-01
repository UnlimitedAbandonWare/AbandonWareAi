package com.example.lms.llm;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mockStatic;

import ai.abandonware.nova.config.LlmRouterProperties;
import com.example.lms.routing.AgentApiSpendGuard;
import com.example.lms.routing.ApiRoutingPolicySnapshot;
import dev.langchain4j.model.chat.ChatModel;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

class DynamicChatModelFactorySpendGuardTest {
    private static final String MISTRAL_ROUTE = "llmrouter.mistral-fixture";
    private static final String MISTRAL_MODEL = "fixture-mistral-large";

    @Test
    void spendGuardReceivesResolvedNonOpenAiProvider() {
        MockEnvironment env = agentEnv()
                .withProperty("llm.mistral.api-key", "fixture-mistral-credential-9f8e7d");
        DynamicChatModelFactory factory = factoryWithMistralRoute(env);
        AtomicReference<String> providerSeen = new AtomicReference<>();

        try (var spendGuard = mockStatic(AgentApiSpendGuard.class)) {
            spendGuard.when(() -> AgentApiSpendGuard.beforeCall(
                    any(ApiRoutingPolicySnapshot.class), anyString(), anyString(), anyString(),
                    anyString(), anyString(), anyBoolean()))
                    .thenAnswer(invocation -> {
                        providerSeen.set(invocation.getArgument(2));
                        return new AgentApiSpendGuard.Decision(true, "fixture_allow", "miss");
                    });

            ChatModel model = factory.lcWithTimeout(MISTRAL_ROUTE, 0.1, null, null, null, 32, 3, 0);

            assertThat(model).isNotNull();
        }
        assertThat(providerSeen.get()).isEqualTo("mistral");
    }

    @Test
    void oauthRouteStillBranchesBeforeSpendGuard() {
        DynamicChatModelFactory factory = new DynamicChatModelFactory(agentEnv(), null) {
            @Override
            public ChatModel oauthForChat(String modelName, long timeoutMs, String responseLength) {
                return new ChatModel() {};
            }
        };

        try (var spendGuard = mockStatic(AgentApiSpendGuard.class)) {
            ChatModel model = factory.lcWithTimeout("chatgpt-oauth:fixture-model",
                    null, null, null, null, null, 3, 0);

            assertThat(model).isNotNull();
            spendGuard.verifyNoInteractions();
        }
    }

    @Test
    void retiredGroqStillRejectedBeforeSpendGuard() {
        DynamicChatModelFactory factory = new DynamicChatModelFactory(agentEnv(), null);

        try (var spendGuard = mockStatic(AgentApiSpendGuard.class)) {
            assertThatThrownBy(() -> factory.lcWithTimeout("groq:legacy-model",
                    null, null, null, null, null, 3, 0))
                    .isInstanceOf(IllegalArgumentException.class)
                    .hasMessage("provider_retired");
            spendGuard.verifyNoInteractions();
        }
    }

    private static MockEnvironment agentEnv() {
        return new MockEnvironment().withProperty("awx.agent.spend-guard", "true");
    }

    private static DynamicChatModelFactory factoryWithMistralRoute(MockEnvironment env) {
        LlmRouterProperties router = new LlmRouterProperties();
        LlmRouterProperties.ModelConfig route = new LlmRouterProperties.ModelConfig();
        route.setName(MISTRAL_MODEL);
        route.setProvider("mistral");
        route.setBaseUrl("https://api.mistral.ai/v1");
        router.setModels(Map.of("mistral-fixture", route));
        DynamicChatModelFactory factory = new DynamicChatModelFactory(env, null);
        ReflectionTestUtils.setField(factory, "llmRouterProperties", router);
        return factory;
    }
}
