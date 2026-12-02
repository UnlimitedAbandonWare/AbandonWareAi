package com.example.lms.search;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.config.NovaModelGuardProperties;
import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import com.example.lms.config.LocalLlmProcessManager;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.gateway.HybridLlmGatewayProbeService;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import com.example.lms.llm.gateway.RoutingEligibility;
import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.prompt.QueryKeywordPromptBuilder;
import com.example.lms.search.terms.SelectedTerms;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.disambiguation.DisambiguationResult;
import com.example.lms.service.disambiguation.QueryDisambiguationService;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.llm.LlmClient;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Focused contract for the W2D auxiliary LLM routing lane used by
 * {@link KeywordSelectionService} and {@link QueryDisambiguationService}:
 *
 * <ul>
 *   <li>ordered candidates resolve OAuth ("chatgpt-oauth:auto" -&gt; the admitted
 *       OAuth model) before eligible cloud API routes - never a sole Groq pin;</li>
 *   <li>when every api candidate is unavailable and the managed local LLM is
 *       disabled or not READY, the services fail fast to the existing heuristic
 *       fallback with 0 blocking local calls instead of a ~5s fastChatModel hang.</li>
 * </ul>
 */
class AuxiliaryModelRoutingFocusedTest {

    private static final String CLOUD_ROUTE = "fixture-cloud";
    private static final String CLOUD_MODEL = "glm-4.7";
    private static final String CLOUD_CREDENTIAL = "AUX_ROUTE_TEST_LOOPBACK_CREDENTIAL";
    private static final String AUX_ROUTE_CSV = "chatgpt-oauth:auto," + CLOUD_ROUTE;

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    // ---- LlmRouterAspect: ordered aux candidates (OAuth -> eligible API) ----

    @Test
    void apiAttemptResolvesOAuthAutoBeforeCloudCandidates() {
        var props = new LlmRouterProperties();
        props.setEnabled(true);
        props.setModels(new LinkedHashMap<>(Map.of(CLOUD_ROUTE, loopbackCloud("http://127.0.0.1:9/v1"))));
        var gateway = mock(HybridLlmGatewayProbeService.class);
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.automaticMainRoute()).thenReturn("chatgpt-oauth:gpt-6.2-sol");
        when(oauth.modelFor(eq("chatgpt-oauth:gpt-6.2-sol"), anyLong()))
                .thenReturn(stubModel("OAUTH_OK"));
        var router = new LlmRouterAspect(new MockEnvironment(), props,
                new LlmRouterBandit(props), disabledModelGuard(), emptyKeys(),
                gateway, null, new LlmGatewayFailureClassifier(),
                new ModelRuntimeHealthTracker(), null);
        ReflectionTestUtils.setField(router, "chatGptOAuth", oauth);

        ChatModel lane = router.apiAttempt(AUX_ROUTE_CSV, 1500, 64);

        assertNotNull(lane);
        assertEquals("OAUTH_OK", lane.chat(List.of(UserMessage.from("ping"))).aiMessage().text());
        verify(oauth).automaticMainRoute();
        verify(oauth).modelFor("chatgpt-oauth:gpt-6.2-sol", 1500L);
        // The OAuth lane resolved first, so the cloud candidate was never probed.
        verify(gateway, never()).evaluate(anyString(), any(), anyString());
    }

    @Test
    void apiAttemptFallsBackToEligibleApiRouteWhenOAuthUnavailable() throws Exception {
        var wireCalls = new AtomicInteger();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            wireCalls.incrementAndGet();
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
            var cloud = loopbackCloud("http://127.0.0.1:" + server.getAddress().getPort() + "/v1");
            var props = new LlmRouterProperties();
            props.setEnabled(true);
            props.setModels(new LinkedHashMap<>(Map.of(CLOUD_ROUTE, cloud)));
            var gateway = mock(HybridLlmGatewayProbeService.class);
            when(gateway.evaluate(anyString(), any(), anyString())).thenAnswer(inv -> {
                LlmRouterProperties.ModelConfig cfg = inv.getArgument(1);
                return RoutingEligibility.eligible(inv.getArgument(0), cfg.getProvider(),
                        cfg.getName(), inv.getArgument(2), 100, cfg.isFallbackOnly(), Map.of());
            });
            var env = new MockEnvironment()
                    .withProperty("llm.api-key", "ollama")
                    .withProperty(CLOUD_CREDENTIAL, UUID.randomUUID().toString())
                    .withProperty("llm.ollama-native.think-false.enabled", "false");
            var oauth = mock(ChatGptOAuthRegistration.class); // no admitted OAuth model
            var router = new LlmRouterAspect(env, props, new LlmRouterBandit(props),
                    disabledModelGuard(), emptyKeys(), gateway, null,
                    new LlmGatewayFailureClassifier(), new ModelRuntimeHealthTracker(), null);
            ReflectionTestUtils.setField(router, "chatGptOAuth", oauth);

            ChatModel lane = router.apiAttempt(AUX_ROUTE_CSV, 5000, 64);

            assertNotNull(lane);
            assertEquals("READY", lane.chat(List.of(UserMessage.from("ping"))).aiMessage().text());
            verify(oauth).automaticMainRoute();
            assertEquals(1, wireCalls.get());
        } finally {
            server.stop(0);
        }
    }

    // ---- KeywordSelectionService: api lane wins; local lane gated ----

    @Test
    void keywordSelectionPrefersApiLaneWithZeroLocalCalls() {
        ChatModel fastLane = mock(ChatModel.class);
        var svc = new KeywordSelectionService(fastLane, new QueryKeywordPromptBuilder());
        var aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(AUX_ROUTE_CSV, 2500, 512))
                .thenReturn(stubModel("{\"must\":[\"스프링\",\"트랜잭션\"],\"should\":[\"aop\"]}"));
        ReflectionTestUtils.setField(svc, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(svc, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(svc, "apiFirstRoute", AUX_ROUTE_CSV);
        ReflectionTestUtils.setField(svc, "apiFirstTimeoutMs", 2500);
        ReflectionTestUtils.setField(svc, "apiFirstMaxTokens", 512);
        ReflectionTestUtils.setField(svc, "localLlmEnabled", false);

        Optional<SelectedTerms> out = svc.select(
                "User: 스프링 트랜잭션 전파 속성은 어떻게 설정해?", "dev", 3);

        assertTrue(out.isPresent());
        assertTrue(out.get().getMust().contains("스프링"));
        verify(aspect).apiAttempt(AUX_ROUTE_CSV, 2500, 512);
        verifyNoInteractions(fastLane);
    }

    @Test
    void keywordSelectionFailsFastToHeuristicWithZeroLocalCallsWhenLocalDisabled() {
        ChatModel fastLane = mock(ChatModel.class);
        var svc = new KeywordSelectionService(fastLane, new QueryKeywordPromptBuilder());
        var aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(anyString(), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));
        ReflectionTestUtils.setField(svc, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(svc, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(svc, "apiFirstRoute", AUX_ROUTE_CSV);
        ReflectionTestUtils.setField(svc, "apiFirstTimeoutMs", 2500);
        ReflectionTestUtils.setField(svc, "apiFirstMaxTokens", 512);
        ReflectionTestUtils.setField(svc, "localLlmEnabled", false);

        Optional<SelectedTerms> out = svc.select(
                "User: 스프링 시큐리티 필터 체인 구조와 AuthenticationManager 설정 방법 알려줘", "dev", 3);

        assertTrue(out.isPresent());
        assertFalse(out.get().getMust() == null || out.get().getMust().isEmpty(),
                "heuristic fallback must still seed keywords without any LLM call");
        verifyNoInteractions(fastLane);
    }

    @Test
    void keywordSelectionFailsFastWhenManagedLocalUnavailable() {
        ChatModel fastLane = mock(ChatModel.class);
        var svc = new KeywordSelectionService(fastLane, new QueryKeywordPromptBuilder());
        var aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(anyString(), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));
        var manager = mock(LocalLlmProcessManager.class);
        when(manager.isAvailable(anyString())).thenReturn(false);
        ReflectionTestUtils.setField(svc, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(svc, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(svc, "apiFirstRoute", AUX_ROUTE_CSV);
        ReflectionTestUtils.setField(svc, "apiFirstTimeoutMs", 2500);
        ReflectionTestUtils.setField(svc, "apiFirstMaxTokens", 512);
        ReflectionTestUtils.setField(svc, "localLlmEnabled", true);
        ReflectionTestUtils.setField(svc, "localLlmProcessManager", manager);
        ReflectionTestUtils.setField(svc, "auxLocalFastBaseUrl", "http://127.0.0.1:11434/v1");

        Optional<SelectedTerms> out = svc.select(
                "User: 스프링 시큐리티 필터 체인 구조와 AuthenticationManager 설정 방법 알려줘", "dev", 3);

        assertTrue(out.isPresent());
        verify(manager).isAvailable("http://127.0.0.1:11434/v1");
        verifyNoInteractions(fastLane);
    }

    // ---- QueryDisambiguationService: local lane gated ----

    @Test
    void disambiguationFailsFastToHeuristicWithZeroLocalCallsWhenLocalDisabled() {
        LlmClient llm = mock(LlmClient.class);
        DomainTermDictionary dict = mock(DomainTermDictionary.class);
        when(dict.findKnownTerms(anyString())).thenReturn(Set.of());
        var svc = new QueryDisambiguationService(llm, new ObjectMapper(), dict,
                new DisambiguationPromptBuilder(), new NoiseClipper());
        var aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(anyString(), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));
        ReflectionTestUtils.setField(svc, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(svc, "disambigApiFirstEnabled", true);
        ReflectionTestUtils.setField(svc, "disambigApiRoute", AUX_ROUTE_CSV);
        ReflectionTestUtils.setField(svc, "disambigApiTimeoutMs", 2500);
        ReflectionTestUtils.setField(svc, "disambigApiMaxTokens", 256);
        ReflectionTestUtils.setField(svc, "localLlmEnabled", false);

        DisambiguationResult res = svc.clarify("그 캐릭터와 잘 어울리는 무기는?",
                List.of("User: 원신에서 베스나는 누구냐?", "Assistant: 5성 바람 한손검 캐릭터입니다."));

        assertNotNull(res);
        assertEquals("GAME", res.getDetectedCategory());
        assertTrue(res.getRewrittenQuery().contains("원신"));
        verify(aspect).apiAttempt(AUX_ROUTE_CSV, 2500, 256);
        verifyNoInteractions(llm);
    }

    @Test
    void disambiguationFailsFastWhenManagedLocalUnavailable() {
        LlmClient llm = mock(LlmClient.class);
        DomainTermDictionary dict = mock(DomainTermDictionary.class);
        when(dict.findKnownTerms(anyString())).thenReturn(Set.of());
        var svc = new QueryDisambiguationService(llm, new ObjectMapper(), dict,
                new DisambiguationPromptBuilder(), new NoiseClipper());
        var aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(anyString(), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));
        var manager = mock(LocalLlmProcessManager.class);
        when(manager.isAvailable(anyString())).thenReturn(false);
        ReflectionTestUtils.setField(svc, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(svc, "disambigApiFirstEnabled", true);
        ReflectionTestUtils.setField(svc, "disambigApiRoute", AUX_ROUTE_CSV);
        ReflectionTestUtils.setField(svc, "disambigApiTimeoutMs", 2500);
        ReflectionTestUtils.setField(svc, "disambigApiMaxTokens", 256);
        ReflectionTestUtils.setField(svc, "localLlmEnabled", true);
        ReflectionTestUtils.setField(svc, "localLlmProcessManager", manager);
        ReflectionTestUtils.setField(svc, "auxLocalFastBaseUrl", "http://127.0.0.1:11434/v1");

        DisambiguationResult res = svc.clarify("그 캐릭터와 잘 어울리는 무기는?",
                List.of("User: 원신에서 베스나는 누구냐?", "Assistant: 5성 바람 한손검 캐릭터입니다."));

        assertNotNull(res);
        assertEquals("GAME", res.getDetectedCategory());
        verify(manager).isAvailable("http://127.0.0.1:11434/v1");
        verifyNoInteractions(llm);
    }

    // ---- helpers ----

    private static ChatModel stubModel(String text) {
        return new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
            }
        };
    }

    private static LlmRouterProperties.ModelConfig loopbackCloud(String baseUrl) {
        var cfg = new LlmRouterProperties.ModelConfig();
        cfg.setEnabled(true);
        cfg.setProvider("zai");
        cfg.setStage("chat");
        cfg.setName(CLOUD_MODEL);
        cfg.setBaseUrl(baseUrl);
        cfg.setFallbackOnly(true);
        cfg.setResponseModelVerificationRequired(true);
        cfg.setCredentialEnv(CLOUD_CREDENTIAL);
        return cfg;
    }

    private static NovaModelGuardProperties disabledModelGuard() {
        var guard = new NovaModelGuardProperties();
        guard.setEnabled(false);
        return guard;
    }

    @SuppressWarnings("unchecked")
    private static ObjectProvider<KeyResolver> emptyKeys() {
        return mock(ObjectProvider.class);
    }
}
