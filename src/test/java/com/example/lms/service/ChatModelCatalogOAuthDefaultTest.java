package com.example.lms.service;

import com.example.lms.llm.gateway.CloudModelRouteClassifier;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;
import java.util.List;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

class ChatModelCatalogOAuthDefaultTest {
    private static CloudModelRouteClassifier.CloudModelRouteRow row(
            String routeKey, String provider, String modelId) {
        return new CloudModelRouteClassifier.CloudModelRouteRow(routeKey, provider, modelId,
                "chat", null, null, List.of(), null, null, 0, true, false, List.of(), null,
                java.util.Map.of());
    }

    private static ChatModelCatalogService catalog(List<CloudModelRouteClassifier.CloudModelRouteRow> rows) {
        var cloud = mock(CloudModelRouteClassifier.class);
        when(cloud.classifyDefaultCatalog("chat")).thenReturn(rows);
        var catalog = new ChatModelCatalogService(cloud, null, new RestTemplateBuilder(),
                "https://remote.invalid", true);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog, "apiFirstEnabled", true);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog,
                "apiFirstRouteOrder", "api3,gemini-pro,openai-balanced,openai-premium");
        return catalog;
    }

    @Test void oauthAccountRowWinsDefaultChoiceOverApiRoutes() {
        var catalog = catalog(List.of(
                row("api3", "groq", "openai/gpt-oss-120b"),
                row("openai-balanced", "openai", "gpt-5.6-terra")));
        var oauth = mock(com.example.lms.llm.ChatGptOAuthRegistration.class);
        when(oauth.models("owner")).thenReturn(List.of("gpt-5.6-luna", "gpt-5.6-terra"));
        org.springframework.test.util.ReflectionTestUtils.setField(catalog, "chatGptOAuth", oauth);
        var defaults = catalog.choices("owner").stream()
                .filter(ChatModelCatalogService.Choice::defaultChoice).map(ChatModelCatalogService.Choice::id).toList();
        assertThat(defaults).containsExactly("chatgpt-oauth:gpt-5.6-luna");
    }

    @Test void withoutOAuthPaidApiBeatsGeminiAndGroqLast() {
        var catalog = catalog(List.of(
                row("api3", "groq", "openai/gpt-oss-120b"),
                row("gemini-pro", "gemini", "gemini-3.8-flash"),
                row("openai-balanced", "openai", "gpt-5.6-terra")));
        var defaults = catalog.choices("owner").stream()
                .filter(ChatModelCatalogService.Choice::defaultChoice).map(ChatModelCatalogService.Choice::id).toList();
        assertThat(defaults).containsExactly("llmrouter.openai-balanced");
    }
}
