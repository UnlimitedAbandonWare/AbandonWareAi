package com.example.lms.service;

import com.example.lms.llm.gateway.CloudModelRouteClassifier;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;
import java.util.List;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

/** POST_RESTART_CHECK models.order 계약: /api/chat/models 목록은
    oauth|luna|terra 계열 -> 기타(Ollama/유료 API) -> gemini -> groq(맨 끝) 순서여야 한다. */
class ChatModelCatalogOrderContractTest {
    private static int fam(ChatModelCatalogService.Choice c) {
        String name = (c.id() + "/" + c.provider()).toLowerCase(java.util.Locale.ROOT);
        if (name.contains("oauth") || name.contains("luna") || name.contains("terra")) return 0;
        if (name.contains("groq")) return 3;
        if (name.contains("gemini")) return 2;
        return 1;
    }
    private static CloudModelRouteClassifier.CloudModelRouteRow row(String route, String provider, String modelId) {
        var r = mock(CloudModelRouteClassifier.CloudModelRouteRow.class);
        when(r.routeKey()).thenReturn(route);
        when(r.provider()).thenReturn(provider);
        when(r.modelId()).thenReturn(modelId);
        when(r.eligible()).thenReturn(true);
        return r;
    }
    private static ChatModelCatalogService catalog(List<CloudModelRouteClassifier.CloudModelRouteRow> rows,
            List<String> oauthSlugs) {
        var cloud = mock(CloudModelRouteClassifier.class);
        when(cloud.classifyDefaultCatalog("chat")).thenReturn(rows);
        var catalog = new ChatModelCatalogService(cloud, null, new RestTemplateBuilder(),
                "https://remote.invalid", false);
        if (oauthSlugs != null) {
            var oauth = mock(com.example.lms.llm.ChatGptOAuthRegistration.class);
            when(oauth.models(anyString())).thenReturn(oauthSlugs);
            org.springframework.test.util.ReflectionTestUtils.setField(catalog, "chatGptOAuth", oauth);
        }
        return catalog;
    }
    @Test void listOrderIsOauthFirstGeminiBeforeGroqLast() {
        var catalog = catalog(List.of(row("api3", "groq", "openai/gpt-oss-120b"),
                row("gemini-pro", "gemini", "gemini-3.8-flash"),
                row("openai-economy", "openai", "fixture-openai")), List.of("gpt-5.6-luna", "gpt-6.1-sol"));
        var fams = catalog.choices("owner").stream().mapToInt(ChatModelCatalogOrderContractTest::fam).toArray();
        assertThat(fams).isNotEmpty();
        assertThat(fams[0]).as("oauth first").isZero();
        assertThat(fams[fams.length - 1]).as("groq last").isEqualTo(3);
        for (int i = 1; i < fams.length; i++)
            assertThat(fams[i]).as("non-decreasing fam at index %d", i).isGreaterThanOrEqualTo(fams[i - 1]);
    }
    @Test void groqStaysLastWhenNoOauthAccount() {
        var catalog = catalog(List.of(row("api3", "groq", "openai/gpt-oss-120b"),
                row("gemini-pro", "gemini", "gemini-3.8-flash"),
                row("openai-economy", "openai", "fixture-openai")), null);
        var fams = catalog.choices("owner").stream().mapToInt(ChatModelCatalogOrderContractTest::fam).toArray();
        assertThat(fams).isNotEmpty();
        assertThat(fams[fams.length - 1]).as("groq last without oauth").isEqualTo(3);
        for (int i = 1; i < fams.length; i++)
            assertThat(fams[i]).as("non-decreasing fam at index %d", i).isGreaterThanOrEqualTo(fams[i - 1]);
    }
}
