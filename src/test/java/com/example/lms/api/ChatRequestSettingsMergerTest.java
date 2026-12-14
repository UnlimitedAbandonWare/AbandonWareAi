package com.example.lms.api;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.example.lms.config.ChatDefaultsProperties;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatPreferenceService;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatRequestSettingsMergerTest {

    @Test void legacySessionAliasRestoresTheSameModeAsTheBrowser() throws Exception {
        var mapper = new ObjectMapper();
        var session = new com.example.lms.domain.ChatSession("legacy");
        session.setSessionMeta("{\"execution_mode\":\"SELF_ASK\",\"other\":17}");
        var omitted = ChatRequestDto.builder().message("hello").build();
        var migrated = ChatSessionMetaMerger.merge(mapper, session, omitted, log());
        assertEquals(com.example.lms.domain.enums.ExecutionMode.AUTO, omitted.getExecutionMode());
        assertEquals("AUTO", migrated.get("execution_mode"));
        assertEquals(17, migrated.get("other"));

        session.setSessionMeta("{\"execution_mode\":\"SELF_ASK\",\"executionModePolicy\":true}");
        var manual = ChatRequestDto.builder().message("again").build();
        ChatSessionMetaMerger.merge(mapper, session, manual, log());
        assertEquals(com.example.lms.domain.enums.ExecutionMode.SELF_ASK, manual.getExecutionMode());

        session.setSessionMeta("{\"executionMode\":\"STRIKE\",\"execution_mode\":\"SELF_ASK\"}");
        var canonical = ChatRequestDto.builder().message("again").build();
        ChatSessionMetaMerger.merge(mapper, session, canonical, log());
        assertEquals(com.example.lms.domain.enums.ExecutionMode.STRIKE, canonical.getExecutionMode());

        for (String empty : java.util.List.of("null", "\"  \"")) {
            session.setSessionMeta("{\"executionMode\":" + empty + ",\"execution_mode\":\"SELF_ASK\",\"executionModePolicy\":true}");
            var restored = ChatRequestDto.builder().message("again").build();
            ChatSessionMetaMerger.merge(mapper, session, restored, log());
            assertEquals(com.example.lms.domain.enums.ExecutionMode.SELF_ASK, restored.getExecutionMode());
        }
    }

    @Test void legacySessionStopsRequestingAdditionalSearchButNewExplicitChoiceSurvives() throws Exception {
        var mapper = new ObjectMapper();
        var session = new com.example.lms.domain.ChatSession("cutover");
        session.setSessionMeta("{\"executionMode\":\"SELF_ASK\",\"temperature\":0.35}");
        var omitted = ChatRequestDto.builder().message("hello").build();
        var migrated = ChatSessionMetaMerger.merge(mapper, session, omitted, log());
        assertEquals("AUTO", omitted.getExecutionMode().name());
        assertEquals("AUTO", migrated.get("executionMode"));
        assertEquals(0.35, migrated.get("temperature"));
        var explicit = ChatRequestDto.builder().message("more")
                .executionMode(com.example.lms.domain.enums.ExecutionMode.SELF_ASK).build();
        var chosen = ChatSessionMetaMerger.merge(mapper, session, explicit, log());
        session.setSessionMeta(mapper.writeValueAsString(chosen));
        var restored = ChatRequestDto.builder().message("again").build();
        ChatSessionMetaMerger.merge(mapper, session, restored, log());
        assertEquals(explicit.getExecutionMode(), restored.getExecutionMode());
    }

    @Test
    void scopedEntityKeepsFactoryLengthAndExplicitBrief() {
        var request = ChatRequestDto.builder().message("원신에 느비예트가 뭐냐").build();
        var resolved = ChatRequestSettingsMerger.resolve(request, Map.of(), Map.of(), factoryProps(), log());
        var merged = resolved.request();
        try {
            TraceStore.put("chat.settings.sources", resolved.sources());
            var standard = ChatApiController.scopedEntityAnswerRequest(merged, true);
            assertEquals("FACT", standard.getMode());
            assertEquals("standard", standard.getResponseLength());
            assertEquals(merged.getPolish(), standard.getPolish());
        } finally {
            TraceStore.clear();
        }

        var brief = ChatApiController.scopedEntityAnswerRequest(
                merged.toBuilder().responseLength("brief").polish(null).build(), true);
        assertEquals("brief", brief.getResponseLength());
        assertEquals(Boolean.FALSE, brief.getPolish());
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

    private static org.slf4j.Logger log() {
        return LoggerFactory.getLogger(ChatRequestSettingsMergerTest.class);
    }

    @Test
    void sessionRagSettingDoesNotCreateExplicitRetrievalIntent() {
        var factory = factoryProps();
        var inherited = ChatRequestDto.builder().useRag(true).build();
        inherited.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(), factory.values()));
        var resolved = ChatRequestSettingsMerger.resolve(inherited, Map.of(), Map.of(), factory, log());

        assertEquals(Boolean.TRUE, resolved.request().getUseRag());
        assertEquals("SESSION", resolved.sources().get("useRag"));
        assertNull(resolved.request().getRetrievalRequestIntent().rag());
        for (boolean enabled : List.of(true, false)) {
            var explicit = ChatRequestDto.builder().useRag(enabled).build();
            explicit.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                    Map.of(), Map.of(), Map.of("useRag", enabled), factory.values()));
            var explicitResolved = ChatRequestSettingsMerger.resolve(explicit, Map.of(), Map.of(), factory, log());
            assertEquals(enabled, explicitResolved.request().getRetrievalRequestIntent().rag());
        }
    }

    @Test
    void alwaysSearchNaverBravePreservesOmissionNullAndExplicitBoolean() throws Exception {
        var mapper = new ObjectMapper();
        for (String json : List.of("{}", "{\"alwaysSearchNaverBrave\":null}")) {
            var dto = mapper.readValue(json, ChatRequestDto.class);
            assertFalse(ChatRequestSettingsMerger.requestValues(dto).containsKey("alwaysSearchNaverBrave"));
            assertFalse(dto.isAlwaysSearchNaverBrave());
        }
        for (boolean enabled : List.of(true, false)) {
            var dto = mapper.readValue("{\"alwaysSearchNaverBrave\":" + enabled + "}", ChatRequestDto.class);
            assertEquals(enabled, ChatRequestSettingsMerger.requestValues(dto).get("alwaysSearchNaverBrave"));
            assertEquals(enabled, dto.isAlwaysSearchNaverBrave());
            assertEquals(enabled, dto.toBuilder().build().isAlwaysSearchNaverBrave());
            assertEquals(enabled, mapper.readTree(mapper.writeValueAsString(dto)).get("alwaysSearchNaverBrave").booleanValue());
            assertEquals(Map.of("alwaysSearchNaverBrave", enabled),
                    ChatPreferenceService.validate(Map.of("alwaysSearchNaverBrave", enabled)));
        }
    }

    @Test
    void googleSearchRescuePreservesOmissionNullAndExplicitBoolean() throws Exception {
        var mapper = new ObjectMapper();
        for (String json : List.of("{}", "{\"googleSearchRescueEnabled\":null}")) {
            var dto = mapper.readValue(json, ChatRequestDto.class);
            assertFalse(ChatRequestSettingsMerger.requestValues(dto).containsKey("googleSearchRescueEnabled"));
            assertFalse(dto.isGoogleSearchRescueEnabled());
        }
        for (boolean enabled : List.of(true, false)) {
            var dto = mapper.readValue("{\"googleSearchRescueEnabled\":" + enabled + "}", ChatRequestDto.class);
            assertEquals(enabled, ChatRequestSettingsMerger.requestValues(dto).get("googleSearchRescueEnabled"));
            assertEquals(enabled, dto.isGoogleSearchRescueEnabled());
            assertEquals(enabled, dto.toBuilder().build().isGoogleSearchRescueEnabled());
            assertEquals(Map.of("googleSearchRescueEnabled", enabled),
                    ChatPreferenceService.validate(Map.of("googleSearchRescueEnabled", enabled)));
        }
    }

    @Test
    void alwaysSearchNaverBraveSurvivesTheLegacySettingsMerge() {
        for (boolean enabled : List.of(true, false)) {
            var merged = ChatRequestSettingsMerger.merge(
                    ChatRequestDto.builder().message("synthetic fixture").alwaysSearchNaverBrave(enabled).build(),
                    Map.of(), true, log());
            assertEquals(enabled, merged.getAlwaysSearchNaverBrave());
            assertEquals(enabled, merged.isAlwaysSearchNaverBrave());
            assertEquals(enabled, ChatRequestSettingsMerger.requestValues(merged).get("alwaysSearchNaverBrave"));
        }
    }

    @Test
    void resolveAppliesFactoryAdminUserRequestPrecedenceAndSources() {
        var props = factoryProps(); // factory alwaysSearchNaverBrave=true, topP=1.0, responseTone=neutral
        var admin = Map.<String, Object>of("alwaysSearchNaverBrave", false, "maxTokens", 1024, "topP", 0.5);
        var user = Map.<String, Object>of("topP", 0.7);
        var dto = ChatRequestDto.builder().message("synthetic fixture").alwaysSearchNaverBrave(true).build();

        var resolved = ChatRequestSettingsMerger.resolve(dto, user, admin, props, log());

        assertEquals(Boolean.TRUE, resolved.effective().get("alwaysSearchNaverBrave"));
        assertEquals("REQUEST", resolved.sources().get("alwaysSearchNaverBrave"));
        assertEquals(1024, resolved.effective().get("maxTokens"));
        assertEquals("ADMIN_DB", resolved.sources().get("maxTokens"));
        assertEquals(0.7, (Double) resolved.effective().get("topP"), 1e-9);
        assertEquals("USER", resolved.sources().get("topP"));
        assertEquals("neutral", resolved.effective().get("responseTone"));
        assertEquals("FACTORY", resolved.sources().get("responseTone"));
    }

    @Test
    void userTierOverridesAdminTierForSharedKeys() {
        var props = factoryProps();
        var admin = Map.<String, Object>of("alwaysSearchNaverBrave", false);
        var user = Map.<String, Object>of("alwaysSearchNaverBrave", true);
        var dto = ChatRequestDto.builder().message("synthetic fixture").build();

        var resolved = ChatRequestSettingsMerger.resolve(dto, user, admin, props, log());

        assertEquals(Boolean.TRUE, resolved.effective().get("alwaysSearchNaverBrave"));
        assertEquals("USER", resolved.sources().get("alwaysSearchNaverBrave"));
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({
            "chatgpt-oauth:gpt-5.6-luna,oauth_api,chatgpt-oauth:gpt-6.2-sol",
            "chatgpt-oauth:gpt-5.6-sol,oauth_api,chatgpt-oauth:gpt-6.2-sol",
            "gpt-5.6-luna,preferred,gpt-6.2-sol",
            "gpt-5.6-sol,preferred,gpt-6.2-sol",
            "openai:gpt-5.6-luna,preferred,openai:gpt-6.2-sol",
            "openai:gpt-5.6-sol,preferred,openai:gpt-6.2-sol",
            "chatgpt-oauth:gpt-5.6-luna,preferred,chatgpt-oauth:gpt-6.2-sol",
            "chatgpt-oauth:gpt-6.1-terra,preferred,chatgpt-oauth:gpt-6.1-terra"})
    void retiredSolSlugsNormalizeUnderNonStrictModes(String model, String mode, String expected) {
        var props = factoryProps(); // factory model=gemma4:26b
        var user = Map.<String, Object>of("model", model, "modelSelectionMode", mode);
        var dto = ChatRequestDto.builder().message("synthetic fixture").build();

        var resolved = ChatRequestSettingsMerger.resolve(dto, user, Map.of(), props, log());

        assertEquals(expected, resolved.effective().get("model"));
        assertEquals(mode, resolved.effective().get("modelSelectionMode"));
        assertEquals("USER", resolved.sources().get("model"));
    }

    @Test
    void strictSelectionKeepsThePinnedLegacyModelUntouched() {
        var props = factoryProps();
        var user = Map.<String, Object>of("model", "gpt-5.6-luna", "modelSelectionMode", "strict");
        var dto = ChatRequestDto.builder().message("synthetic fixture").build();

        var resolved = ChatRequestSettingsMerger.resolve(dto, user, Map.of(), props, log());

        assertEquals("gpt-5.6-luna", resolved.effective().get("model"));
        assertEquals("strict", resolved.effective().get("modelSelectionMode"));
        assertTrue(resolved.request().isStrictModelSelection());
    }

    @Test
    void sessionInheritedLegacyModelNormalizesWithSessionAttribution() {
        var props = factoryProps();
        var dto = ChatRequestDto.builder().message("synthetic fixture").model("gpt-5.6-luna").build();
        dto.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(), props.values()));

        var resolved = ChatRequestSettingsMerger.resolve(dto, Map.of(), Map.of(), props, log());

        assertEquals("gpt-6.2-sol", resolved.effective().get("model"));
        assertEquals("SESSION", resolved.sources().get("model"));
        assertEquals("SESSION", resolved.sources().get("modelSelectionMode"));
    }

    @Test
    void oauthApiRequiresAnOAuthRoute() {
        var props = factoryProps();
        var user = Map.<String, Object>of("model", "gemma4:26b", "modelSelectionMode", "oauth_api");
        var dto = ChatRequestDto.builder().message("synthetic fixture").build();

        assertThrows(IllegalArgumentException.class,
                () -> ChatRequestSettingsMerger.resolve(dto, user, Map.of(), props, log()));
    }

    @Test
    void preferencesPatchRequiresOwnerScopeProofForMutations() throws Exception {
        String source = Files.readString(
                Path.of("main/java/com/example/lms/api/ChatPreferencesController.java"),
                StandardCharsets.UTF_8);

        assertTrue(source.contains("expected_owner_scope_required"));
        assertTrue(source.contains("set.containsKey(\"chatTraceEnabled\") || unset.contains(\"chatTraceEnabled\")"));
        assertTrue(source.contains("!scope.equals(text)"));
    }
}
