package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.config.NovaModelGuardProperties;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.HybridLlmGatewayProbeService;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import com.example.lms.llm.gateway.RoutingEligibility;
import com.example.lms.search.TraceStore;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import org.aspectj.lang.JoinPoint;
import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.Signature;
import org.aspectj.lang.reflect.SourceLocation;
import org.aspectj.runtime.internal.AroundClosure;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.mock.env.MockEnvironment;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * api-first provider chain must reach every distinct cloud provider declared in
 * chat_fallback.order before the local tail (user rule: local is the last resort).
 */
class LlmRouterApiFirstProviderChainTest {

    private static final String ERR = "{\"error\":\"boom\"}";

    @Test
    void apiFirstChainReachesThirdConfiguredProviderBeforeLocalTail() throws Throwable {
        try (OpenAiStub openai = stub(500, ERR);
             OpenAiStub groq = stub(500, ERR);
             OpenAiStub cerebras = stub(200, ok("CEREBRAS_OK"));
             OpenAiStub local = stub(200, ok("LOCAL_OK"))) {
            LlmRouterAspect aspect = aspect(chainRoutes(openai, groq, cerebras, local), eligibleGateway());

            ChatModel routed = assertInstanceOf(ChatModel.class, aspect.aroundLcWithTimeout(
                    new FakePjp(null, "llmrouter.auto", null, null, null, null, 32, 2, 0)));

            assertEquals("CEREBRAS_OK",
                    routed.chat(List.of(UserMessage.from("synthetic"))).aiMessage().text());
            assertEquals(1, cerebras.calls());
            assertEquals(0, local.calls());
        }
    }

    @Test
    void apiFirstChainKeepsLocalTailAfterAllConfiguredCloudsFail() throws Throwable {
        try (OpenAiStub openai = stub(500, ERR);
             OpenAiStub groq = stub(500, ERR);
             OpenAiStub cerebras = stub(500, ERR);
             OpenAiStub local = stub(200, ok("LOCAL_OK"))) {
            LlmRouterAspect aspect = aspect(chainRoutes(openai, groq, cerebras, local), eligibleGateway());

            ChatModel routed = assertInstanceOf(ChatModel.class, aspect.aroundLcWithTimeout(
                    new FakePjp(null, "llmrouter.auto", null, null, null, null, 32, 2, 0)));

            assertEquals("LOCAL_OK",
                    routed.chat(List.of(UserMessage.from("synthetic"))).aiMessage().text());
            assertEquals(1, cerebras.calls());
            assertEquals(1, local.calls());
        }
    }

    @AfterEach
    void clearState() {
        TraceStore.clear();
        ai.abandonware.nova.orch.router.LlmRouterContext.clear();
    }

    private static String ok(String text) {
        return "{\"choices\":[{\"message\":{\"role\":\"assistant\",\"content\":\"" + text + "\"}}]}";
    }

    private static LlmRouterProperties chainRoutes(
            OpenAiStub openai, OpenAiStub groq, OpenAiStub cerebras, OpenAiStub local) {
        Map<String, LlmRouterProperties.ModelConfig> models = new LinkedHashMap<>();
        models.put("p1", route("openai", "gpt-fixture", openai.baseUrl()));
        models.put("p2", route("groq", "groq-fixture", groq.baseUrl()));
        models.put("p3", route("cerebras", "cerebras-fixture", cerebras.baseUrl()));
        models.put("l1", route("local", "gemma4:12b", local.baseUrl()));
        LlmRouterProperties properties = new LlmRouterProperties();
        properties.setEnabled(true);
        properties.setModels(models);
        return properties;
    }

    private static LlmRouterProperties.ModelConfig route(String provider, String model, String baseUrl) {
        LlmRouterProperties.ModelConfig route = new LlmRouterProperties.ModelConfig();
        route.setEnabled(true);
        route.setProvider(provider);
        route.setStage("chat");
        route.setName(model);
        route.setBaseUrl(baseUrl);
        route.setWeight(1.0d);
        return route;
    }

    private static HybridLlmGatewayProbeService eligibleGateway() {
        HybridLlmGatewayProbeService gateway = mock(HybridLlmGatewayProbeService.class);
        when(gateway.isEnforce()).thenReturn(true);
        when(gateway.cloudFallbackEnabled()).thenReturn(true);
        when(gateway.cloudRouteKey()).thenReturn("p2");
        when(gateway.contextPreparationReady(anyString(), anyString())).thenReturn(true);
        when(gateway.evaluate(anyString(), any(), anyString())).thenAnswer(invocation -> {
            String key = invocation.getArgument(0);
            LlmRouterProperties.ModelConfig route = invocation.getArgument(1);
            String stage = invocation.getArgument(2);
            return RoutingEligibility.eligible(
                    key, route.getProvider(), route.getName(), stage, 100, route.isFallbackOnly(), Map.of());
        });
        when(gateway.guardLocalModel(any(), anyString(), anyString()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        when(gateway.guardLocalModel(any(), anyString(), anyString(), any()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        return gateway;
    }

    @SuppressWarnings("unchecked")
    private static LlmRouterAspect aspect(
            LlmRouterProperties properties,
            HybridLlmGatewayProbeService gateway) {
        MockEnvironment environment = new MockEnvironment()
                .withProperty("llm.api-key", "ollama")
                .withProperty("llm.owner-token-header", "X-Owner-Token")
                .withProperty("llm.ollama-native.think-false.enabled", "false")
                .withProperty("llmrouter.api-first.enabled", "true")
                .withProperty("llmrouter.api-first.route-order", "p1,p2,p3,l1");
        ObjectProvider<KeyResolver> keyResolverProvider = mock(ObjectProvider.class);
        KeyResolver resolver = mock(KeyResolver.class);
        when(resolver.resolveLocalLlmCredential()).thenReturn(new com.example.lms.guard.ProviderCredentialResolver.Resolution(
                "local_llm", "ollama", true, true, "synthetic", 1, false, ""));
        when(resolver.resolveOpenAiCredential()).thenReturn(new com.example.lms.guard.ProviderCredentialResolver.Resolution(
                "openai", java.util.UUID.randomUUID().toString(), true, true, "synthetic", 1, false, ""));
        when(resolver.resolveGroqApiKeyStrict()).thenReturn("synthetic-groq");
        when(resolver.resolveCerebrasApiKeyStrict()).thenReturn("synthetic-cerebras");
        when(keyResolverProvider.getIfAvailable()).thenReturn(resolver);
        NovaModelGuardProperties guard = new NovaModelGuardProperties();
        guard.setEnabled(false);
        return new LlmRouterAspect(
                environment,
                properties,
                new LlmRouterBandit(properties),
                guard,
                keyResolverProvider,
                gateway,
                null,
                new LlmGatewayFailureClassifier(),
                new ModelRuntimeHealthTracker(),
                null);
    }

    private static OpenAiStub stub(int status, String body) throws IOException {
        AtomicInteger calls = new AtomicInteger();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            exchange.getRequestBody().readAllBytes();
            calls.incrementAndGet();
            byte[] response = body.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, response.length);
            exchange.getResponseBody().write(response);
            exchange.close();
        });
        server.start();
        return new OpenAiStub(server, calls);
    }

    private record OpenAiStub(HttpServer server, AtomicInteger callCount) implements AutoCloseable {
        String baseUrl() {
            return "http://127.0.0.1:" + server.getAddress().getPort() + "/v1";
        }

        int calls() {
            return callCount.get();
        }

        @Override
        public void close() {
            server.stop(0);
        }
    }

    private static final class FakePjp implements ProceedingJoinPoint {
        private final Object result;
        private final Object[] args;

        private FakePjp(Object result, Object... args) {
            this.result = result;
            this.args = args;
        }

        @Override public Object proceed() { return result; }
        @Override public Object proceed(Object[] arguments) { return result; }
        @Override public void set$AroundClosure(AroundClosure arc) { }
        @Override public Object getThis() { return this; }
        @Override public Object getTarget() { return this; }
        @Override public Object[] getArgs() { return args; }
        @Override public Signature getSignature() { return null; }
        @Override public SourceLocation getSourceLocation() { return null; }
        @Override public String getKind() { return "method-execution"; }
        @Override public JoinPoint.StaticPart getStaticPart() { return null; }
        @Override public String toShortString() { return "FakePjp"; }
        @Override public String toLongString() { return "FakePjp"; }
    }
}
