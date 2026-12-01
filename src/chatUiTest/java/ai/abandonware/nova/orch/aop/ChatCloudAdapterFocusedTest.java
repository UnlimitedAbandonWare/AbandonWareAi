package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.config.NovaModelGuardProperties;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.*;
import com.example.lms.search.TraceStore;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.message.*;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.mock.env.MockEnvironment;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatCloudAdapterFocusedTest {
    private static final String CLOUD_ROUTE = "fixture-cloud";
    private static final String CLOUD_MODEL = "glm-4.7";

    @ParameterizedTest
    @EnumSource(value = LlmFailureClass.class, names = {"MODEL_MISSING", "TIMEOUT_SOFT"})
    void nativeFailureReachesVerifiedCloudOnlyWhenEligible(LlmFailureClass failureClass) throws Exception {
        var wireCalls = new AtomicInteger();
        var body = new AtomicReference<String>();
        String credential = UUID.randomUUID().toString();
        var fixtureAuthenticated = new AtomicBoolean();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            wireCalls.incrementAndGet();
            fixtureAuthenticated.set(("Bearer " + credential).equals(exchange.getRequestHeaders().getFirst("Authorization")));
            body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            byte[] response = ("{\"id\":\"synthetic\",\"model\":\"" + CLOUD_MODEL + "\","
                    + "\"choices\":[{\"index\":0,\"message\":{\"role\":\"assistant\",\"content\":\"READY\"},\"finish_reason\":\"stop\"}]}")
                    .getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, response.length);
            exchange.getResponseBody().write(response);
            exchange.close();
        });
        server.start();
        try {
            var cloud = new LlmRouterProperties.ModelConfig();
            cloud.setEnabled(true); cloud.setProvider("zai"); cloud.setStage("chat");
            cloud.setName(CLOUD_MODEL);
            cloud.setBaseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1");
            cloud.setFallbackOnly(true); cloud.setResponseModelVerificationRequired(true);
            cloud.setCredentialEnv("CHAT_CLOUD_ADAPTER_LOOPBACK_CREDENTIAL");
            var props = new LlmRouterProperties(); props.setEnabled(true);
            props.setModels(new LinkedHashMap<>(Map.of(CLOUD_ROUTE, cloud)));
            var gateway = mock(HybridLlmGatewayProbeService.class);
            when(gateway.cloudFallbackEnabled()).thenReturn(true);
            when(gateway.localFailoverEnabled()).thenReturn(true);
            when(gateway.guardLocalModel(any(), anyString(), anyString(), any())).thenAnswer(inv -> inv.getArgument(0));
            when(gateway.cloudRouteKey()).thenReturn(CLOUD_ROUTE);
            when(gateway.isEnforce()).thenReturn(true);
            when(gateway.evaluate(anyString(), any(), anyString())).thenAnswer(inv -> {
                LlmRouterProperties.ModelConfig cfg = inv.getArgument(1);
                return RoutingEligibility.eligible(inv.getArgument(0), cfg.getProvider(),
                        cfg.getName(), inv.getArgument(2), 100, cfg.isFallbackOnly(), Map.of());
            });
            var environment = new MockEnvironment().withProperty("llm.api-key", "ollama")
                    .withProperty("CHAT_CLOUD_ADAPTER_LOOPBACK_CREDENTIAL", credential)
                    .withProperty("llm.ollama-native.think-false.enabled", "false");
            @SuppressWarnings("unchecked")
            ObjectProvider<KeyResolver> keys = mock(ObjectProvider.class);
            var guard = new NovaModelGuardProperties(); guard.setEnabled(false);
            var router = new LlmRouterAspect(environment, props, new LlmRouterBandit(props),
                    guard, keys, gateway, null, new LlmGatewayFailureClassifier(),
                    new ModelRuntimeHealthTracker(), null);
            var localCalls = new AtomicInteger();
            ChatModel local = new ChatModel() {
                @Override public ChatResponse doChat(ChatRequest request) {
                    localCalls.incrementAndGet();
                    throw new LlmGatewayException("synthetic primary failure", failureClass,
                            failureClass == LlmFailureClass.MODEL_MISSING ? "model_missing" : "synthetic_timeout");
                }
            };
            var routed = router.routeLocalInference(local, "http://127.0.0.1:19177/v1",
                    "smtek/Qwen3.8-27B:Q3_K_XL", 10000, 0.8, 0.85, 0.0, 0.0, 512, "ollama_native");
            List<ChatMessage> messages = List.of(SystemMessage.from("Synthetic system"),
                    SystemMessage.from("Synthetic context"), UserMessage.from("Synthetic test"));
            if (failureClass == LlmFailureClass.TIMEOUT_SOFT) {
                var failure = assertThrows(LlmGatewayException.class, () -> routed.chat(messages));
                assertEquals("provider_execution_uncertain", failure.reasonCode());
                assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(failure));
                assertEquals(1, localCalls.get());
                assertEquals(0, wireCalls.get());
                return;
            }
            ChatResponse response = routed.chat(messages);
            assertEquals("READY", response.aiMessage().text());
            assertEquals(CLOUD_MODEL, response.modelName());
            assertEquals(1, localCalls.get()); assertEquals(1, wireCalls.get());
            assertTrue(fixtureAuthenticated.get(), "SDK must use the loopback fixture credential");
            assertEquals(CLOUD_MODEL, new com.fasterxml.jackson.databind.ObjectMapper().readTree(body.get()).path("model").asText());
        } finally { server.stop(0); TraceStore.clear(); }
    }
}
