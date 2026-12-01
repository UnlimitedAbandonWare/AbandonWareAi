package com.example.lms.api;

import com.example.lms.config.ChatDefaultsProperties;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.SettingsService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

class ChatSettingsOmissionRegressionTest {
    private final ObjectMapper mapper = new ObjectMapper();

    @Test void retiredPreferredOAuthModelUsesOwnersRegisteredSolDefault() {
        var profile = Map.<String, Object>of("model", "chatgpt-oauth:gpt-5.6-luna",
                "modelSelectionMode", "preferred");
        var resolved = resolveModel(ChatRequestDto.builder().build(), profile);
        assertEquals("chatgpt-oauth:gpt-6.1-sol", resolved.effective().get("model"));
        assertEquals("preferred", resolved.effective().get("modelSelectionMode"));
        assertEquals("USER", resolved.sources().get("model"));
        assertEquals("chatgpt-oauth:gpt-5.6-luna", profile.get("model"));
    }

    @Test void registeredSolDefaultDoesNotReplaceExplicitStrictModel() {
        var request = ChatRequestDto.builder().model("chatgpt-oauth:gpt-6.2-sol")
                .modelSelectionMode("strict").build();
        var resolved = resolveModel(request, Map.of());
        assertEquals("chatgpt-oauth:gpt-6.2-sol", resolved.effective().get("model"));
        assertEquals("strict", resolved.effective().get("modelSelectionMode"));
        assertEquals("REQUEST", resolved.sources().get("model"));
    }

    @Test void retiredExplicitOAuthRouteIsNotSubstitutedInPinnedModes() {
        for (String mode : java.util.List.of("strict", "oauth_api")) {
            var request = ChatRequestDto.builder().model("chatgpt-oauth:gpt-5.6-luna")
                    .modelSelectionMode(mode).build();
            var resolved = resolveModel(request, Map.of());
            assertEquals("chatgpt-oauth:gpt-5.6-luna", resolved.effective().get("model"));
            assertEquals(mode, resolved.effective().get("modelSelectionMode"));
        }
    }

    @Test void persistedDualSearchOptOutReachesTheEffectiveRequest() {
        var profile = Map.<String, Object>of("alwaysSearchNaverBrave", false);
        var inherited = resolveModel(ChatRequestDto.builder().build(), profile);
        assertEquals(false, inherited.request().getAlwaysSearchNaverBrave());
        assertEquals("USER", inherited.sources().get("alwaysSearchNaverBrave"));

        var explicit = resolveModel(ChatRequestDto.builder().alwaysSearchNaverBrave(true).build(), profile);
        assertEquals(true, explicit.request().getAlwaysSearchNaverBrave());
        assertEquals("REQUEST", explicit.sources().get("alwaysSearchNaverBrave"));
    }

    @Test void continuedConversationRestoresPinnedOAuthMode() {
        var session = ChatSession.builder().id(1L).sessionMeta(
                "{\"model\":\"chatgpt-oauth:gpt-6.2-sol\",\"modelSelectionMode\":\"oauth_api\"}").build();
        var request = ChatRequestDto.builder().build();
        ChatSessionMetaMerger.merge(mapper, session, request, LoggerFactory.getLogger(getClass()));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", request.getModel());
        assertEquals("oauth_api", request.getModelSelectionMode());
        assertTrue(request.isStrictModelSelection());
    }

    private ResolvedChatSettings resolveModel(ChatRequestDto request, Map<String, Object> profile) {
        var factory = new ChatDefaultsProperties();
        factory.setModel("fixture-fallback");
        factory.setModelSelectionMode("preferred");
        factory.setTemperature(0.2);
        factory.setTopP(1.0);
        factory.setFrequencyPenalty(0.0);
        factory.setPresencePenalty(0.0);
        factory.setMaxTokens(2048);
        factory.setUseRag(true);
        factory.setUseWebSearch(true);
        factory.setSearchMode("AUTO");
        factory.setRagAnswerPolicy("adaptive");
        var ownerDefaults = new java.util.LinkedHashMap<>(factory.values());
        ownerDefaults.put("model", "chatgpt-oauth:gpt-6.1-sol");
        request.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                profile, Map.of(), ChatRequestSettingsMerger.requestValues(request), ownerDefaults));
        return ChatRequestSettingsMerger.resolve(request, profile, Map.of(), factory, LoggerFactory.getLogger(getClass()));
    }

    @Test void omittedJsonSamplingInheritsServerValues() throws Exception {
        assertSampling(mapper.readValue("{\"message\":\"synthetic\"}", ChatRequestDto.class));
    }
    @Test void omittedBuilderSamplingInheritsServerValues() {
        assertSampling(ChatRequestDto.builder().message("synthetic").build());
    }
    private void assertSampling(ChatRequestDto request) {
        var merged = ChatRequestSettingsMerger.merge(request, Map.of(
                SettingsService.KEY_OPENAI_MODEL, "fixture-model",
                SettingsService.KEY_TOP_P, "0.42",
                SettingsService.KEY_FREQUENCY_PENALTY, "0.25",
                SettingsService.KEY_PRESENCE_PENALTY, "-0.25"), false,
                LoggerFactory.getLogger(getClass()));
        assertEquals(0.42, merged.getTopP());
        assertEquals(0.25, merged.getFrequencyPenalty());
        assertEquals(-0.25, merged.getPresencePenalty());
        assertEquals(2048, merged.getMaxTokens());
    }
    @Test void explicitZeroRemainsARequestOverride() {
        var request = ChatRequestDto.builder().topP(0.0).frequencyPenalty(0.0)
                .presencePenalty(0.0).temperature(0.0).maxTokens(100).build();
        var merged = ChatRequestSettingsMerger.merge(request,
                Map.of(SettingsService.KEY_TOP_P, "0.42"), false, LoggerFactory.getLogger(getClass()));
        assertEquals(0.0, merged.getTopP());
        assertEquals(0.0, merged.getFrequencyPenalty());
        assertEquals(100, merged.getMaxTokens());
    }
    @Test void rawMissingMaxTokensSurvivesJsonAndBuilder() throws Exception {
        assertNull(mapper.readValue("{}", ChatRequestDto.class).getMaxTokens());
        assertNull(ChatRequestDto.builder().build().getMaxTokens());
    }
    @Test void continuedConversationRestoresSamplingAndKeepsExplicitZero() {
        var session = ChatSession.builder().id(1L).sessionMeta(
                "{\"topP\":0.65,\"temperature\":0.4,\"frequencyPenalty\":0.3,"
                        + "\"presencePenalty\":-0.2,\"maxTokens\":1024,\"ragAnswerPolicy\":\"evidence_only\"}").build();
        var request = ChatRequestDto.builder().temperature(0.0).build();
        var meta = ChatSessionMetaMerger.merge(mapper, session, request, LoggerFactory.getLogger(getClass()));
        assertEquals(0.65, request.getTopP());
        assertEquals(0.0, request.getTemperature());
        assertEquals(0.3, request.getFrequencyPenalty());
        assertEquals(-0.2, request.getPresencePenalty());
        assertEquals(1024, request.getMaxTokens());
        assertEquals("evidence_only", request.getRagAnswerPolicy());
        assertEquals(0.0, meta.get("temperature"));
    }
}
