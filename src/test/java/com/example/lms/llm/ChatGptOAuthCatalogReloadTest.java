package com.example.lms.llm;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.example.lms.search.TraceStore;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.FileTime;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;

class ChatGptOAuthCatalogReloadTest {
    private static final long FIXED_EPOCH = 1_700_000_000L;

    @TempDir
    Path tempDir;

    @Test
    void refreshUsesOnlyTheCanonicalStoreOfTheConfiguredCheckout() throws IOException {
        Path checkout = tempDir.toAbsolutePath().normalize();
        Path harness = checkout.resolve("scripts/chatgpt_oauth_flow.py");
        Files.createDirectories(harness.getParent());
        Files.createFile(harness);
        String catalog = checkout.resolve("catalog.json").toString();
        Path supportedStore = checkout.resolve(".secrets/chatgpt_oauth_credentials.json");
        var canonical = new ChatGptOAuthRegistration(true, supportedStore.toString(), catalog, 300, checkout.toString());
        var custom = new ChatGptOAuthRegistration(true, checkout.resolve("custom.json").toString(), catalog, 300, checkout.toString());

        assertThat(canonical.refreshHarness()).isEqualTo(harness);
        assertThat(custom.refreshHarness()).isNull();
    }

    @Test
    void atomicallyReplacedCatalogIsVisibleOnNextResolveInSameJvm() throws Exception {
        Path credentials = tempDir.resolve("credentials.json");
        Path catalog = tempDir.resolve("models.json");
        Files.writeString(credentials, credentialsJson(), StandardCharsets.UTF_8);
        publishCatalog(catalog, FileTime.fromMillis(FIXED_EPOCH * 1000), "reload-probe-alpha");

        var registration = new ChatGptOAuthRegistration(true, credentials, catalog, 0,
                Clock.fixed(Instant.ofEpochSecond(FIXED_EPOCH), ZoneOffset.UTC), timeout -> false);
        assertThat(registration.models()).containsExactly("reload-probe-alpha");

        publishCatalog(catalog, FileTime.fromMillis((FIXED_EPOCH + 2) * 1000),
                "reload-probe-alpha", "reload-probe-beta");

        assertThat(registration.models()).containsExactly("reload-probe-alpha", "reload-probe-beta");
    }

    @Test
    void solRoutingPreferenceKeeps62PrimaryAnd61Fallback() {
        assertThat(ChatGptOAuthRegistration.preferredSolModel(List.of(
                ChatGptOAuthRegistration.SECONDARY_SOL_MODEL,
                ChatGptOAuthRegistration.DEFAULT_MAIN_MODEL)))
                .isEqualTo(ChatGptOAuthRegistration.DEFAULT_MAIN_MODEL);
        assertThat(ChatGptOAuthRegistration.preferredSolModel(List.of(
                ChatGptOAuthRegistration.SECONDARY_SOL_MODEL)))
                .isEqualTo(ChatGptOAuthRegistration.SECONDARY_SOL_MODEL);
        assertThat(ChatGptOAuthRegistration.preferredSolModel(List.of("gpt-5.6-sol"))).isNull();
    }

    @Test
    void requiredOauthRouteDoesNotReplaceAnExactSelectionWithTheAutomaticModel() throws Exception {
        String exact = ChatGptOAuthRegistration.route("fixture-exact");
        String automatic = ChatGptOAuthRegistration.DEFAULT_MAIN_MODEL;
        Path credentials = tempDir.resolve("credentials.json");
        Path catalog = tempDir.resolve("models.json");
        Files.writeString(credentials, credentialsJson(), StandardCharsets.UTF_8);
        publishCatalog(catalog, FileTime.fromMillis(FIXED_EPOCH * 1000), automatic);
        var registration = new ChatGptOAuthRegistration(true, credentials, catalog, 0,
                Clock.fixed(Instant.ofEpochSecond(FIXED_EPOCH), ZoneOffset.UTC), timeout -> false);
        var factory = new DynamicChatModelFactory(null, null);
        ReflectionTestUtils.setField(factory, "chatGptOAuth", registration);
        try {
            RequestedModelSelection.begin(exact);
            assertThatThrownBy(() -> factory.requiredChatOAuthRoute(exact))
                    .isInstanceOf(ModelSelectionException.class).hasMessage("model_unavailable");

            publishCatalog(catalog, FileTime.fromMillis((FIXED_EPOCH + 2) * 1000), automatic, "fixture-exact");
            assertThat(factory.requiredChatOAuthRoute(exact)).isEqualTo(exact);

            RequestedModelSelection.begin(null);
            assertThat(factory.requiredChatOAuthRoute(null)).isEqualTo(ChatGptOAuthRegistration.route(automatic));
        } finally {
            TraceStore.clear();
        }
    }

    private static String credentialsJson() {
        return """
                {
                  "schemaVersion": "awx.chatgpt-oauth.v1",
                  "token_type": "Bearer",
                  "scope": "chatgpt.tokens.use.direct",
                  "access_token": "fixture-access-token",
                  "expires_at": 1700003600
                }
                """;
    }

    private static void publishCatalog(Path catalog, FileTime modified, String... models) throws IOException {
        StringBuilder rows = new StringBuilder();
        for (String model : models) {
            if (rows.length() > 0) rows.append(',');
            rows.append('"').append(model).append('"');
        }
        String json = "{\"schemaVersion\":\"awx.chatgpt-oauth-models.v1\","
                + "\"status\":\"synced\",\"models\":[" + rows + "]}";
        Path staged = catalog.resolveSibling(catalog.getFileName() + ".staged");
        Files.writeString(staged, json, StandardCharsets.UTF_8);
        Files.setLastModifiedTime(staged, modified);
        Files.move(staged, catalog, StandardCopyOption.REPLACE_EXISTING);
        Files.setLastModifiedTime(catalog, modified);
    }
}
