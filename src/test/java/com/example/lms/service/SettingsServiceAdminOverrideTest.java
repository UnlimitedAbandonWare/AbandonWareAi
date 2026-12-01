package com.example.lms.service;

import com.example.lms.domain.ChatSession;
import com.example.lms.domain.ConfigurationSetting;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.repository.ConfigurationSettingRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Method;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class SettingsServiceAdminOverrideTest {

    private static SettingsService service(Map<String, String> rows, String factoryModel) {
        ConfigurationSettingRepository repo = Mockito.mock(ConfigurationSettingRepository.class);
        Mockito.when(repo.findAll()).thenReturn(rows.entrySet().stream()
                .map(e -> new ConfigurationSetting(e.getKey(), e.getValue())).toList());
        SettingsService service = new SettingsService(repo);
        ReflectionTestUtils.setField(service, "defaultModel", factoryModel);
        ReflectionTestUtils.setField(service, "defaultSystemPrompt", "prompt");
        ReflectionTestUtils.setField(service, "defaultTemperature", "0.3");
        ReflectionTestUtils.setField(service, "defaultTopP", "1.0");
        ReflectionTestUtils.setField(service, "defaultFreqPenalty", "0.0");
        ReflectionTestUtils.setField(service, "defaultPresPenalty", "0.0");
        return service;
    }

    @Test
    void adminOverrideNormalizesRetiredSol56ToAdmittedSol62() {
        var overrides = service(Map.of("OPENAI_MODEL", "gpt-5.6-sol"), "gemma4:26b")
                .getChatAdminOverrides();
        assertEquals("gpt-6.2-sol", overrides.get("model"));
    }

    @Test
    void adminOverrideMapsRetiredOauthRouteToConfiguredFactory() {
        var overrides = service(Map.of("OPENAI_MODEL", "chatgpt-oauth:gpt-5.6-luna"), "gemma4:26b")
                .getChatAdminOverrides();
        assertEquals("gemma4:26b", overrides.get("model"));
    }

    @Test
    void adminOverrideNormalizesOpenAiPrefixedRetiredSlug() {
        var overrides = service(Map.of("OPENAI_MODEL", "openai:gpt-5.6-luna"), "gemma4:26b")
                .getChatAdminOverrides();
        assertEquals("openai:gpt-6.2-sol", overrides.get("model"));
    }

    @Test
    void adminOverridePrefersChatDefaultsFactoryWhenBound() {
        SettingsService service = service(Map.of("OPENAI_MODEL", "chatgpt-oauth:gpt-5.6-sol"), "gemma4:26b");
        var props = new com.example.lms.config.ChatDefaultsProperties();
        props.setModel("gemma4:12b");
        ReflectionTestUtils.setField(service, "chatDefaults", props);
        assertEquals("gemma4:12b", service.getChatAdminOverrides().get("model"));
    }

    @Test
    void adminOverridePassesCurrentModelAndDropsInvalidNumeric() {
        var overrides = service(Map.of(
                        "OPENAI_MODEL", "gemma4:12b",
                        "TEMPERATURE", "0.7",
                        "TOP_P", "9.9",
                        "chat.defaults.executionMode", "AUTO"),
                "gemma4:26b")
                .getChatAdminOverrides();
        assertEquals("gemma4:12b", overrides.get("model"));
        assertEquals(0.7, (Double) overrides.get("temperature"), 1e-9);
        assertFalse(overrides.containsKey("topP"));
        assertEquals("AUTO", overrides.get("executionMode"));
    }

    @Test
    void getAllSettingsNormalizesLegacyDbModel() {
        var all = service(Map.of("OPENAI_MODEL", "gpt-5.6-luna"), "gemma4:26b").getAllSettings();
        assertEquals("gpt-6.2-sol", all.get(SettingsService.KEY_OPENAI_MODEL));
        var current = service(Map.of("OPENAI_MODEL", "gpt-5.6-terra"), "gemma4:26b").getAllSettings();
        assertEquals("gpt-5.6-terra", current.get(SettingsService.KEY_OPENAI_MODEL));
    }

    @Test
    void normalizeRetiredDefaultModelContract() {
        assertNull(SettingsService.normalizeRetiredDefaultModel(null, "gemma4:26b"));
        assertEquals("gpt-6.2-sol", SettingsService.normalizeRetiredDefaultModel("gpt-5.6-luna", null));
        assertEquals("gpt-6.2-sol", SettingsService.normalizeRetiredDefaultModel("gpt-5.6-sol", null));
        assertEquals("openai:gpt-6.2-sol", SettingsService.normalizeRetiredDefaultModel("openai:gpt-5.6-sol", null));
        assertEquals("gemma4:26b",
                SettingsService.normalizeRetiredDefaultModel("chatgpt-oauth:gpt-5.6-luna", "gemma4:26b"));
        assertEquals("chatgpt-oauth:gpt-6.2-sol",
                SettingsService.normalizeRetiredDefaultModel("chatgpt-oauth:gpt-5.6-luna", null));
        assertEquals("gpt-5.6-terra", SettingsService.normalizeRetiredDefaultModel("gpt-5.6-terra", null));
        assertEquals("gemma4:26b", SettingsService.normalizeRetiredDefaultModel("gemma4:26b", null));
        assertEquals("gpt-6.2-sol", SettingsService.normalizeRetiredDefaultModel("gpt-6.2-sol", null));
    }

    // ---- session-meta merge path (package-private merger invoked reflectively) ----

    @SuppressWarnings("unchecked")
    private static Map<String, Object> mergeMeta(ChatSession session, ChatRequestDto req) throws Exception {
        Class<?> merger = Class.forName("com.example.lms.api.ChatSessionMetaMerger");
        Method m = merger.getDeclaredMethod("merge", ObjectMapper.class,
                ChatSession.class, ChatRequestDto.class, org.slf4j.Logger.class);
        m.setAccessible(true);
        return (Map<String, Object>) m.invoke(null, new ObjectMapper(), session, req, null);
    }

    private static ChatSession sessionWithMeta(String json) {
        ChatSession session = new ChatSession();
        session.setSessionMeta(json);
        return session;
    }

    @Test
    void sessionMetaRestoresRetiredModelAsAdmittedSolAndSelfHeals() throws Exception {
        ChatRequestDto req = ChatRequestDto.builder().build();
        Map<String, Object> meta = mergeMeta(
                sessionWithMeta("{\"model\":\"gpt-5.6-sol\",\"useWebSearch\":true}"), req);
        assertEquals("gpt-6.2-sol", req.getModel());
        assertEquals(Boolean.TRUE, req.getUseWebSearch());
        assertEquals("gpt-6.2-sol", meta.get("model"));
    }

    @Test
    void sessionMetaDropsContractInvalidModelValue() throws Exception {
        ChatRequestDto req = ChatRequestDto.builder().build();
        Map<String, Object> meta = mergeMeta(sessionWithMeta("{\"model\":\"{bad}\"}"), req);
        assertNull(req.getModel());
        assertFalse(meta.containsKey("model"));
    }

    @Test
    void sessionMetaLeavesNonStringModelUnrestored() throws Exception {
        ChatRequestDto req = ChatRequestDto.builder().build();
        Map<String, Object> meta = mergeMeta(sessionWithMeta("{\"model\":123}"), req);
        assertNull(req.getModel());
        assertEquals(123, meta.get("model"));
    }

    @Test
    void sessionMetaMalformedSearchScalarsDoNotReadAsFalse() throws Exception {
        ChatRequestDto req = ChatRequestDto.builder().build();
        mergeMeta(sessionWithMeta(
                "{\"useRag\":\"yes\",\"useWebSearch\":\"1\",\"precisionSearch\":\"on\","
                        + "\"googleSearchRescueEnabled\":\"true\",\"alwaysSearchNaverBrave\":\"false\","
                        + "\"searchScopes\":[1,2]}"), req);
        assertNull(req.getUseRag());
        assertNull(req.getUseWebSearch());
        assertNull(req.getPrecisionSearch());
        assertEquals(Boolean.TRUE, req.getGoogleSearchRescueEnabled());
        assertEquals(Boolean.FALSE, req.getAlwaysSearchNaverBrave());
        assertTrue(req.getSearchScopes().isEmpty());
    }

    @Test
    void sessionMetaRestoresValidSearchState() throws Exception {
        ChatRequestDto req = ChatRequestDto.builder().build();
        Map<String, Object> meta = mergeMeta(sessionWithMeta(
                "{\"useRag\":false,\"useWebSearch\":true,\"searchMode\":\"OFF\","
                        + "\"searchScopes\":[\"documents\"]}"), req);
        assertEquals(Boolean.FALSE, req.getUseRag());
        assertEquals(Boolean.TRUE, req.getUseWebSearch());
        assertEquals(com.example.lms.gptsearch.dto.SearchMode.OFF, req.getSearchMode());
        assertEquals(List.of("documents"), req.getSearchScopes());
        assertEquals(1, meta.get("schemaVersion"));
    }
}
