package com.example.lms.settings;

import com.example.lms.config.ChatDefaultsProperties;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.mock.env.MockEnvironment;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import static org.junit.jupiter.api.Assertions.*;

class ChatDefaultsBindingTest {
    @Test void actualFactoryYamlBindsTypedValuesAndOffRemainsString() throws Exception {
        var env = new MockEnvironment();
        for (var source : new YamlPropertySourceLoader().load("factory", new ClassPathResource("application-llm.yaml")))
            env.getPropertySources().addLast(source);
        var defaults = Binder.get(env).bind("chat.defaults", ChatDefaultsProperties.class).get();
        assertEquals("AUTO", defaults.getSearchMode());
        assertTrue(defaults.getUseWebSearch());
        assertTrue(defaults.getUseRag());
        assertTrue(defaults.getAlwaysSearchNaverBrave());
        assertTrue(defaults.isFinite());
        assertEquals(2048, defaults.getMaxTokens());
        assertEquals(Set.of("model", "modelSelectionMode", "executionMode", "temperature", "topP",
                "frequencyPenalty", "presencePenalty", "maxTokens", "useRag", "useWebSearch", "searchMode",
                "googleSearchRescueEnabled", "alwaysSearchNaverBrave", "ragAnswerPolicy", "customInstructions",
                "responseTone", "responseLength", "responseLanguage", "memoryMode"), defaults.values().keySet());

        var offOverride = new ByteArrayResource("""
                chat:
                  defaults:
                    search-mode: 'OFF'
                    use-web-search: false
                """.getBytes(StandardCharsets.UTF_8));
        env.getPropertySources().addFirst(new YamlPropertySourceLoader().load("explicit-off", offOverride).get(0));
        var overridden = Binder.get(env).bind("chat.defaults", ChatDefaultsProperties.class).get();
        assertEquals("OFF", overridden.getSearchMode());
        assertFalse(overridden.getUseWebSearch());
    }
}
