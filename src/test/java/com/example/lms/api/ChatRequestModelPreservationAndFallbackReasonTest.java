package com.example.lms.api;

import com.example.lms.config.ChatDefaultsProperties;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.llm.RequestedModelSelection;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import com.example.lms.search.TraceStore;
import com.example.lms.service.routing.PolicyBasedModelRouter;
import com.example.lms.service.routing.RouterPolicy;
import dev.langchain4j.model.chat.ChatModel;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.slf4j.LoggerFactory;

import java.util.List;
import java.util.Map;
import java.util.concurrent.RejectedExecutionException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatRequestModelPreservationAndFallbackReasonTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static ChatDefaultsProperties factoryProps() {
        var props = new ChatDefaultsProperties();
        props.setModel("gemma4:26b");
        props.setModelSelectionMode("preferred");
        props.setTemperature(0.3);
        props.setTopP(1.0);
        props.setFrequencyPenalty(0.0);
        props.setPresencePenalty(0.0);
        props.setMaxTokens(2048);
        props.setUseRag(true);
        props.setUseWebSearch(false);
        props.setGoogleSearchRescueEnabled(true);
        props.setAlwaysSearchNaverBrave(true);
        props.setSearchMode("AUTO");
        props.setRagAnswerPolicy("adaptive");
        props.setDefaultsVersion("test-defaults");
        return props;
    }

    @ParameterizedTest
    @CsvSource({
            "chatgpt-oauth:gpt-5.6-sol,preferred",
            "gpt-5.6-sol,preferred",
            "openai:gpt-5.6-sol,preferred",
            "chatgpt-oauth:gpt-5.6-sol,oauth_api",
            "chatgpt-oauth:gpt-5.6-luna,preferred"
    })
    void explicitRequestModelIsPreservedWithoutSilentRewrite(String requestedModel, String mode) {
        TraceStore.clear();
        var props = factoryProps();
        var dto = ChatRequestDto.builder()
                .message("실제 요청 모델 고정 검증")
                .model(requestedModel)
                .modelSelectionMode(mode)
                .build();

        var resolved = ChatRequestSettingsMerger.resolve(
                dto, Map.of("model", "chatgpt-oauth:gpt-6.2-sol"), Map.of(), props,
                LoggerFactory.getLogger(ChatRequestModelPreservationAndFallbackReasonTest.class));

        assertEquals(requestedModel, resolved.effective().get("model"));
        assertEquals(requestedModel, resolved.request().getModel());
        assertEquals("REQUEST", resolved.sources().get("model"));
        assertEquals(requestedModel, TraceStore.get("llm.model.requestedExplicit"));
        assertNull(TraceStore.get("llm.model.retirementRewritten"));
        assertNull(TraceStore.get("fallbackReason"));
    }

    @Test
    void inheritedStoredTierLegacyModelNormalizesAndRecordsExplicitReason() {
        TraceStore.clear();
        var props = factoryProps();
        var user = Map.<String, Object>of("model", "chatgpt-oauth:gpt-5.6-sol", "modelSelectionMode", "preferred");
        var dto = ChatRequestDto.builder().message("저장 티어 정규화 검증").build();

        var resolved = ChatRequestSettingsMerger.resolve(
                dto, user, Map.of(), props,
                LoggerFactory.getLogger(ChatRequestModelPreservationAndFallbackReasonTest.class));

        assertEquals("chatgpt-oauth:gpt-6.2-sol", resolved.effective().get("model"));
        assertEquals("USER", resolved.sources().get("model"));
        assertEquals(Boolean.TRUE, TraceStore.get("llm.model.retirementRewritten"));
        assertEquals("chatgpt-oauth:gpt-5.6-sol", TraceStore.get("llm.model.storedBeforeRewrite"));
        assertEquals("stored_tier_retired_slug_normalized", TraceStore.get("fallbackReason"));
    }

    @Test
    void autoSelectionRemainsDynamicRouterAuto() {
        TraceStore.clear();
        var props = factoryProps();
        var dto = ChatRequestDto.builder().message("자동 라우팅").model("auto").build();

        var resolved = ChatRequestSettingsMerger.resolve(
                dto, Map.of(), Map.of(), props,
                LoggerFactory.getLogger(ChatRequestModelPreservationAndFallbackReasonTest.class));

        assertEquals("llmrouter.auto", resolved.effective().get("model"));
        assertEquals("auto", resolved.effective().get("modelSelectionMode"));
        assertFalse(resolved.request().isStrictModelSelection());
    }

    @Test
    void routerPreservesExplicitPreferredServableModelAndRecordsFallbackWhenUnavailable() {
        ChatModel defaultBean = mock(ChatModel.class);
        ChatModel sol56Client = mock(ChatModel.class);
        ChatModel sol62Client = mock(ChatModel.class);
        RouterPolicy policy = mock(RouterPolicy.class);
        when(policy.complexMainRequest(any(), any())).thenReturn(true);
        DynamicChatModelFactory factory = mock(DynamicChatModelFactory.class);
        when(factory.automaticMainRoute()).thenReturn("chatgpt-oauth:gpt-6.2-sol");
        when(factory.canServeQuietly("chatgpt-oauth:gpt-5.6-sol")).thenReturn(true);
        when(factory.canServe("chatgpt-oauth:gpt-5.6-sol")).thenReturn(true);
        when(factory.canServeQuietly("chatgpt-oauth:gpt-6.2-sol")).thenReturn(true);
        when(factory.canServe("chatgpt-oauth:gpt-6.2-sol")).thenReturn(true);
        when(factory.lcWithTimeout(eq("chatgpt-oauth:gpt-5.6-sol"), anyDouble(), any(), any(), any(), anyInt(), anyInt(), anyInt()))
                .thenReturn(sol56Client);
        when(factory.lcWithTimeout(eq("chatgpt-oauth:gpt-6.2-sol"), anyDouble(), any(), any(), any(), anyInt(), anyInt(), anyInt()))
                .thenReturn(sol62Client);

        var router = new PolicyBasedModelRouter(defaultBean, null, null, policy, factory);

        // 1) Explicit preferred servable gpt-5.6-sol stays pinned (NOT overridden by automaticMainRoute gpt-6.2-sol)
        TraceStore.clear();
        RequestedModelSelection.begin(null, "a".repeat(64));
        RequestedModelSelection.markExplicitRequest("chatgpt-oauth:gpt-5.6-sol");
        ChatModel chosen = router.routeMain("FACT", "LOW", "NORMAL", 1024,
                "chatgpt-oauth:gpt-5.6-sol", "질문", false);
        assertSame(sol56Client, chosen);
        assertEquals("chatgpt-oauth:gpt-5.6-sol", TraceStore.get("selectedModel"));
        assertNull(TraceStore.get("fallbackReason"));

        // 2) Preferred request for unservable model falls back with explicit reason & 4-field trace separation
        TraceStore.clear();
        when(factory.canServeQuietly("chatgpt-oauth:gpt-unlisted")).thenReturn(false);
        when(factory.canServe("chatgpt-oauth:gpt-unlisted")).thenReturn(false);
        RequestedModelSelection.begin(null, "a".repeat(64));
        RequestedModelSelection.markExplicitRequest("chatgpt-oauth:gpt-unlisted");
        ChatModel fallbackChosen = router.routeMain("FACT", "LOW", "NORMAL", 1024,
                "chatgpt-oauth:gpt-unlisted", "복잡한 질문", false);
        assertSame(sol62Client, fallbackChosen);
        assertEquals("chatgpt-oauth:gpt-6.2-sol", TraceStore.get("selectedModel"));
        assertEquals("model_unavailable", TraceStore.get("fallbackReason"));
        assertEquals(1, TraceStore.get("fallbackCount"));
        assertEquals("MODEL_UNSUPPORTED", TraceStore.get("modelFailureCategory"));

        TraceStore.put("llm.model.requestedExplicit", "chatgpt-oauth:gpt-unlisted");
        TraceStore.put("observedModel", "gpt-6.2-sol-2026-11");
        AnswerExecutionTrace receipt = AnswerExecutionTrace.capture(
                TraceStore.getAll(), "chatgpt-oauth:gpt-6.2-sol", false, 42L);
        assertEquals("chatgpt-oauth:gpt-unlisted", receipt.facts().get("requestedModel"));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", receipt.facts().get("selectedModel"));
        assertEquals("gpt-6.2-sol-2026-11", receipt.facts().get("observedModel"));
        assertEquals("model_unavailable", receipt.facts().get("fallbackReason"));
        assertEquals("MODEL_UNSUPPORTED", receipt.facts().get("modelFailureCategory"));

        // 3) Router family aliases (e.g. llmrouter.gemma) never bypass role/router delegation
        TraceStore.clear();
        RequestedModelSelection.begin(null, "a".repeat(64));
        RequestedModelSelection.markExplicitRequest("llmrouter.gemma");
        ChatModel routerAliasChosen = router.routeMain("FACT", "LOW", "NORMAL", 1024,
                "llmrouter.gemma", "합성 검증 문서 normal", false);
        assertSame(sol62Client, routerAliasChosen);
        assertNull(TraceStore.get("fallbackReason"));
    }

    @Test
    void bareOAuthSlugResolvesToMatchingAdmittedOAuthRouteBeforeDefaultFallback() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.requiredChatRoute("gpt-5.6-sol")).thenCallRealMethod();
        when(oauth.available("gpt-5.6-sol")).thenCallRealMethod();
        when(oauth.available("chatgpt-oauth:gpt-5.6-sol")).thenReturn(true);
        when(oauth.models(any())).thenReturn(List.of("gpt-5.6-sol", "gpt-6.2-sol"));
        org.springframework.test.util.ReflectionTestUtils.setField(oauth, "ownAccountOnly", false);

        assertEquals("chatgpt-oauth:gpt-5.6-sol", oauth.requiredChatRoute("gpt-5.6-sol"));
    }

    @Test
    void controllerIngressDoesNotHijackExplicitNonOAuthRequestIntoChatOAuth() {
        ChatApiController controller = mock(ChatApiController.class, org.mockito.Mockito.CALLS_REAL_METHODS);
        assertTrue(controller.shouldRequireChatOAuth(
                ChatRequestDto.builder().model("chatgpt-oauth:gpt-5.6-sol").build(),
                ChatRequestDto.builder().model("chatgpt-oauth:gpt-5.6-sol").build(),
                true));
        assertTrue(controller.shouldRequireChatOAuth(
                ChatRequestDto.builder().model("gpt-5.6-sol").build(),
                ChatRequestDto.builder().model("gpt-5.6-sol").build(),
                true));
        assertFalse(controller.shouldRequireChatOAuth(
                ChatRequestDto.builder().model("openai:gpt-5.6-sol").build(),
                ChatRequestDto.builder().model("openai:gpt-5.6-sol").build(),
                true));
        assertFalse(controller.shouldRequireChatOAuth(
                ChatRequestDto.builder().model("llmrouter.gemma").build(),
                ChatRequestDto.builder().model("llmrouter.gemma").build(),
                true));
        assertTrue(controller.shouldRequireChatOAuth(
                ChatRequestDto.builder().model("auto").build(),
                ChatRequestDto.builder().model("llmrouter.auto").build(),
                true));
    }

    @Test
    void modelSelectionExceptionDistinguishesFourCanonicalFailureCategories() {
        assertEquals("AUTH_ERROR",
                ModelSelectionException.failure(new LlmGatewayException("401", LlmFailureClass.AUTH_MISSING, "http_401"))
                        .failureCategory());
        assertEquals("PROVIDER_RATE_LIMIT",
                ModelSelectionException.failure(new LlmGatewayException("429", LlmFailureClass.RATE_LIMIT_COOLDOWN, "http_429"))
                        .failureCategory());
        assertEquals("MODEL_UNSUPPORTED",
                ModelSelectionException.failure(new LlmGatewayException("404", LlmFailureClass.MODEL_MISSING, "model_not_found"))
                        .failureCategory());
        assertEquals("AUTH_ERROR",
                ModelSelectionException.failure(ChatGptOAuthRegistration.unavailable("chatgpt_oauth_not_configured"))
                        .failureCategory());
        assertEquals("chatgpt_oauth_not_configured",
                ModelSelectionException.streamFailureCode(ChatGptOAuthRegistration.unavailable("chatgpt_oauth_not_configured")));
        var localSat = ModelSelectionException.failure(new RejectedExecutionException("executor queue full"));
        assertEquals("local_capacity_exceeded", localSat.code());
        assertEquals("LOCAL_EXECUTION_ERROR", localSat.failureCategory());
        assertTrue(List.of("AUTH_ERROR", "PROVIDER_RATE_LIMIT", "MODEL_UNSUPPORTED", "LOCAL_EXECUTION_ERROR")
                .contains(localSat.failureCategory()));
    }
}
