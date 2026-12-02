package com.example.lms.config;

import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.mock.env.MockEnvironment;
import java.nio.charset.StandardCharsets;
import static org.junit.jupiter.api.Assertions.*;

class ChatDefaultsPropertiesTest {
    private static MockEnvironment envWithFactoryYaml() throws Exception {
        var env = new MockEnvironment();
        for (var source : new YamlPropertySourceLoader().load("factory", new ClassPathResource("application-llm.yaml")))
            env.getPropertySources().addLast(source);
        return env;
    }

    @Test void factoryYamlBindsSearchFlagsTrueAndDefaultsVersion2() throws Exception {
        var defaults = Binder.get(envWithFactoryYaml()).bind("chat.defaults", ChatDefaultsProperties.class).get();
        assertTrue(defaults.getGoogleSearchRescueEnabled());
        assertTrue(defaults.getAlwaysSearchNaverBrave());
        assertEquals("2", defaults.getDefaultsVersion());
        assertEquals("AUTO", defaults.getSearchMode());
        assertEquals(Boolean.TRUE, defaults.values().get("googleSearchRescueEnabled"));
        assertEquals(Boolean.TRUE, defaults.values().get("alwaysSearchNaverBrave"));
    }

    @Test void explicitFalseOverridesStillBind() throws Exception {
        var env = envWithFactoryYaml();
        var override = new ByteArrayResource("""
                chat:
                  defaults:
                    google-search-rescue-enabled: false
                    always-search-naver-brave: false
                """.getBytes(StandardCharsets.UTF_8));
        env.getPropertySources().addFirst(new YamlPropertySourceLoader().load("explicit-off", override).get(0));
        var defaults = Binder.get(env).bind("chat.defaults", ChatDefaultsProperties.class).get();
        assertFalse(defaults.getGoogleSearchRescueEnabled());
        assertFalse(defaults.getAlwaysSearchNaverBrave());
        assertEquals("AUTO", defaults.getSearchMode());
    }
}
