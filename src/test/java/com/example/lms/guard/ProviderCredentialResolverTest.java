package com.example.lms.guard;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.mock.env.MockEnvironment;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ProviderCredentialResolverTest {

    @Test
    void logsEqualDuplicateAliasesOncePerDistinctConfiguration() {
        Logger logger = (Logger) LoggerFactory.getLogger(ProviderCredentialResolver.class);
        ListAppender<ILoggingEvent> appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
        try {
            MockEnvironment env = new MockEnvironment()
                    .withProperty("OPENAI_API_KEY", "fixture-duplicate-alias-value")
                    .withProperty("openai.api.key", "fixture-duplicate-alias-value");
            ProviderCredentialResolver resolver = new ProviderCredentialResolver(env);

            for (int i = 0; i < 5; i++) {
                ProviderCredentialResolver.Resolution res =
                        resolver.resolve(ProviderCredentialResolver.Provider.OPENAI);
                assertTrue(res.enabled());
                assertTrue(res.duplicateAlias());
                assertEquals(2, res.configuredAliasCount());
            }

            long warnCount = appender.list.stream()
                    .filter(ev -> ev.getFormattedMessage().contains("equal duplicate aliases"))
                    .count();
            assertEquals(1L, warnCount, "equal duplicate alias warning must log once per resolver key");
        } finally {
            logger.detachAppender(appender);
        }
    }

    @Test
    void failsSoftWithoutOutboundSideEffectsWhenCredentialMissing() {
        MockEnvironment env = new MockEnvironment();
        ProviderCredentialResolver resolver = new ProviderCredentialResolver(env);

        ProviderCredentialResolver.Resolution res =
                resolver.resolve(ProviderCredentialResolver.Provider.GEMINI);

        assertFalse(res.enabled());
        assertFalse(res.credentialPresent());
        assertEquals(0, res.configuredAliasCount());
    }
}
