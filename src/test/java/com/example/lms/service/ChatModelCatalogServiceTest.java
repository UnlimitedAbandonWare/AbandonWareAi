package com.example.lms.service;

import com.example.lms.llm.gateway.CloudModelRouteClassifier;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.web.client.RestTemplate;
import org.springframework.test.web.client.MockRestServiceServer;
import java.util.List;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.*;

class ChatModelCatalogServiceTest {
    @Test void geminiCueSelectableUnderMetaDisplayDefaultRoutesWithoutOpeningGlobalSelection() throws Exception {
        var properties=new org.springframework.boot.env.YamlPropertySourceLoader().load("meta-display",new org.springframework.core.io.ClassPathResource("application-meta-display.yml"));
        String configured=properties.stream().map(p->p.getProperty("app.ai.remote-model-selection-routes")).filter(java.util.Objects::nonNull).findFirst().orElseThrow().toString();
        var env=new org.springframework.mock.env.MockEnvironment();String routes=env.resolveRequiredPlaceholders(configured);
        assertThat(env.withProperty("CHAT_REMOTE_MODEL_SELECTION_ROUTES","api3").resolveRequiredPlaceholders(configured)).isEqualTo("api3");
        var row=mock(CloudModelRouteClassifier.CloudModelRouteRow.class);when(row.routeKey()).thenReturn("gemini-cue");when(row.provider()).thenReturn("gemini");when(row.modelId()).thenReturn("gemini-3.5-flash-lite");when(row.eligible()).thenReturn(true);
        var cloud=mock(CloudModelRouteClassifier.class);when(cloud.classifyDefaultCatalog("chat")).thenReturn(List.of(row));
        var catalog=new ChatModelCatalogService(cloud,null,new RestTemplateBuilder(),"https://remote.invalid",false);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog,"remoteSelectionRoutes",routes);
        var cue=catalog.resolve("llmrouter.gemini-cue").orElseThrow();assertThat(cue.selectable()).isTrue();assertThat(cue.reasons()).doesNotContain("remote_selection_disabled");
        when(row.eligible()).thenReturn(false);when(row.disabledReason()).thenReturn("missing_api_key");
        var unavailable=new ChatModelCatalogService(cloud,null,new RestTemplateBuilder(),"https://remote.invalid",false);
        org.springframework.test.util.ReflectionTestUtils.setField(unavailable,"remoteSelectionRoutes",routes);
        assertThat(unavailable.resolve("llmrouter.gemini-cue").orElseThrow().selectable()).isFalse();
    }
    @Test void googleSearchCapabilityUsesConfiguredNativeReadinessWithoutGenerationProbe() {
        for (String scenario : List.of("supported", "unknown-model", "disabled-search")) {
            String model = scenario.equals("unknown-model") ? "gemini-unverified" : "gemini-3.8-flash";
            var row = mock(CloudModelRouteClassifier.CloudModelRouteRow.class);
            when(row.routeKey()).thenReturn("gemini-pro"); when(row.provider()).thenReturn("gemini");
            when(row.modelId()).thenReturn(model); when(row.eligible()).thenReturn(true);
            var cloud = mock(CloudModelRouteClassifier.class);
            when(cloud.classifyDefaultCatalog("chat")).thenReturn(List.of(row));
            var env = new org.springframework.mock.env.MockEnvironment()
                .withProperty("GEMINI_API_KEY", "synthetic-focus-key")
                .withProperty("gemini.gateway.enabled", "true")
                .withProperty("gemini.gateway.purpose.router.enabled", "true")
                .withProperty("gemini.gateway.grounding.enabled", String.valueOf(!scenario.equals("disabled-search")));
            var exchanges = new java.util.concurrent.atomic.AtomicInteger();
            var gateway = new com.example.lms.learning.gemini.GeminiGateway(
                org.springframework.web.reactive.function.client.WebClient.builder().exchangeFunction(request -> {
                    exchanges.incrementAndGet(); return reactor.core.publisher.Mono.error(new AssertionError("no generation probe"));
                }), new com.example.lms.guard.ProviderCredentialResolver(env), env);
            var config = new ai.abandonware.nova.config.LlmRouterProperties.ModelConfig();
            config.setProvider("gemini"); config.setName(model);
            config.setBaseUrl("https://generativelanguage.googleapis.com/v1beta/openai");
            var props = new ai.abandonware.nova.config.LlmRouterProperties(); props.getModels().put("gemini-pro", config);
            var catalog = new ChatModelCatalogService(cloud, null, new RestTemplateBuilder(), "https://remote.invalid", true);
            org.springframework.test.util.ReflectionTestUtils.setField(catalog, "routerConfig", props);
            org.springframework.test.util.ReflectionTestUtils.setField(catalog, "geminiGateway", gateway);
            var choice = catalog.resolve("llmrouter.gemini-pro").orElseThrow();
            assertThat(choice.metadata().get("googleSearchSupported")).isEqualTo(scenario.equals("supported"));
            assertThat(choice.metadata().get("googleSearchReason")).isEqualTo(scenario.equals("supported") ? "supported"
                : scenario.equals("unknown-model") ? "focus_search_capability_unknown" : "focus_search_disabled");
            assertThat(exchanges.get()).isZero();
        }
    }
    @Test void preservesPolicyAndRouteReasonsInJsonWithLegacyPrimaryReason() {
        var row = remoteCatalog("", false, "route_disabled").resolve("llmrouter.api3").orElseThrow();
        var json = new ObjectMapper().valueToTree(row);
        assertThat(row.reason()).isEqualTo("remote_selection_disabled");
        assertThat(json.path("reasons").toString())
                .isEqualTo("[\"remote_selection_disabled\",\"route_disabled\"]");
    }

    @Test void apiFirstCatalogueDesignatesEligibleCloudDefaultWithoutOpeningRejectedRoutes() {
        var catalog=remoteCatalog("",true,"");
        org.springframework.test.util.ReflectionTestUtils.setField(catalog,"apiFirstEnabled",true);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog,"apiFirstRouteOrder","api3,openai-economy");
        var rows=catalog.choices();
        var json=new ObjectMapper().valueToTree(rows);
        assertThat(rows.stream().filter(c->json.get(rows.indexOf(c)).path("defaultChoice").asBoolean())
            .map(ChatModelCatalogService.Choice::id)).containsExactly("llmrouter.openai-economy");
        assertThat(json.get(0).has("capabilities")).isTrue();
    }
    @Test void exactRouteOptInDoesNotOpenOtherEligibleCloudModels() {
        var catalog = remoteCatalog("api3", true, "");
        assertThat(catalog.resolve("llmrouter.api3").orElseThrow().selectable()).isTrue();
        var other = catalog.resolve("llmrouter.openai-economy").orElseThrow();
        assertThat(other.selectable()).isFalse();
        assertThat(other.reason()).isEqualTo("remote_selection_disabled");
    }

    @Test void routeOptInCannotOverrideManifestOrGatewayRejection() {
        for (String reason : List.of("cloud_manifest_disabled", "groq_free_account_evidence_needed",
                "missing_api_key", "stage_not_allowed")) {
            var row = remoteCatalog("api3", false, reason).resolve("llmrouter.api3").orElseThrow();
            assertThat(row.selectable()).isFalse();
            assertThat(row.reason()).isEqualTo(reason);
        }
    }

    @Test void routeOptInUsesExactKeysAndIsClosedByDefault() {
        for (String routes : List.of("", "*", "api", "api30", "llmrouter.api3", "API3")) {
            var row = remoteCatalog(routes, true, "").resolve("llmrouter.api3").orElseThrow();
            assertThat(row.selectable()).isFalse();
            assertThat(row.reason()).isEqualTo("remote_selection_disabled");
        }
        assertThat(remoteCatalog(" api3 ", true, "")
                .resolve("llmrouter.api3").orElseThrow().selectable()).isTrue();
    }

    private static ChatModelCatalogService remoteCatalog(String routes, boolean eligible, String reason) {
        var cloud = mock(CloudModelRouteClassifier.class);
        var api3 = mock(CloudModelRouteClassifier.CloudModelRouteRow.class);
        when(api3.routeKey()).thenReturn("api3");
        when(api3.provider()).thenReturn("groq");
        when(api3.modelId()).thenReturn("openai/gpt-oss-120b");
        when(api3.eligible()).thenReturn(eligible);
        when(api3.disabledReason()).thenReturn(reason);
        var other = mock(CloudModelRouteClassifier.CloudModelRouteRow.class);
        when(other.routeKey()).thenReturn("openai-economy");
        when(other.provider()).thenReturn("openai");
        when(other.modelId()).thenReturn("fixture-openai");
        when(other.eligible()).thenReturn(true);
        when(cloud.classifyDefaultCatalog("chat")).thenReturn(List.of(api3, other));
        var catalog = new ChatModelCatalogService(cloud, null, new RestTemplateBuilder(),
                "https://remote.invalid", false);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog, "remoteSelectionRoutes", routes);
        return catalog;
    }

    @Test void explicitPublicDiscoveryIsCredentialFreeCachedAndNeverSelectable() {
        RestTemplate http = new RestTemplate();
        var server = MockRestServiceServer.bindTo(http).build();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var catalog = new ChatModelCatalogService(null, null, builder, "https://remote.invalid", true);
        assertThat(catalog.choices(false)).isEmpty();
        server.expect(requestTo("https://openrouter.ai/api/v1/models?limit=1000&output_modalities=text"))
                .andExpect(headerDoesNotExist("Authorization"))
                .andRespond(withSuccess("{\"data\":[{\"id\":\"vendor/exact-preview\",\"architecture\":{\"output_modalities\":[\"text\"]}},"
                        + "{\"id\":\"vendor/embedding\",\"architecture\":{\"output_modalities\":[\"embeddings\"]}}]}", MediaType.APPLICATION_JSON));
        var rows = catalog.choices(true);
        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).modelId()).isEqualTo("vendor/exact-preview");
        assertThat(rows.get(0).provider()).isEqualTo("openrouter");
        assertThat(rows.get(0).selectable()).isFalse();
        assertThat(rows.get(0).release()).isEqualTo("preview");
        assertThat(rows.get(0).evidence()).isEqualTo("public_catalog_only");
        assertThat(catalog.choices(true)).isEqualTo(rows);
        server.verify();
    }
    @Test void installedChatDiscoveryIsBoundedCachedAndDoesNotEnableCloud() throws Exception {
        RestTemplate http = new RestTemplate();
        var server = MockRestServiceServer.bindTo(http).build();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var cloud = mock(CloudModelRouteClassifier.class);
        when(cloud.classifyDefaultCatalog("chat")).thenReturn(List.of());
        server.expect(requestTo("http://localhost:11434/api/tags")).andRespond(withSuccess(
                "{\"models\":[{\"name\":\"fixture:chat\"},{\"name\":\"fixture:embed\"}]}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://localhost:11434/api/show"))
                .andExpect(content().json("{\"model\":\"fixture:chat\"}"))
                .andRespond(withSuccess("{\"capabilities\":[\"completion\"]}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://localhost:11434/api/show"))
                .andExpect(content().json("{\"model\":\"fixture:embed\"}"))
                .andRespond(withSuccess("{\"capabilities\":[\"embedding\"]}", MediaType.APPLICATION_JSON));
        var catalog = new ChatModelCatalogService(cloud, null, builder, "http://localhost:11434/v1", false);
        var rows = catalog.choices();
        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).modelId()).isEqualTo("fixture:chat");
        assertThat(rows.get(0).selectable()).isTrue();
        assertThat(rows.get(0).evidence()).isEqualTo("installed_chat_capability");
        assertThat(catalog.choices()).isSameAs(rows);
        assertThat(new ObjectMapper().writeValueAsString(rows)).doesNotContain("localhost", "credential", "apiKey");
        server.verify();
    }

    @Test void discoveryDoesNotContactRemoteOrCredentialBearingUrls() {
        assertThat(ChatModelCatalogService.loopback("http://localhost:11434")).isTrue();
        for (String url : List.of("http://192.168.1.1:11434", "https://example.com",
                "http://user:fixture@localhost:11434", "http://localhost:11434?secret=fixture"))
            assertThat(ChatModelCatalogService.loopback(url)).isFalse();
        assertThat(ChatModelCatalogService.validId("vendor/model:tag")).isTrue();
        assertThat(ChatModelCatalogService.validId("<script>")).isFalse();
    }

    @Test void failedDiscoveryIsNotReportedAsGenerationSuccess() {
        RestTemplate http = new RestTemplate();
        var server = MockRestServiceServer.bindTo(http).build();
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        server.expect(anything()).andRespond(withServerError());
        assertThat(new ChatModelCatalogService(null, null, builder, "http://localhost:11434", false).choices()).isEmpty();
        server.verify();
    }

    @Test void exactGemini38ManifestBindsToTheConfiguredLogicalRouteWithoutOpeningDisabledRoutes() throws Exception {
        String yaml = new org.springframework.core.io.ClassPathResource("application-llm.yaml")
            .getContentAsString(java.nio.charset.StandardCharsets.UTF_8);
        var configured = java.util.regex.Pattern.compile("(?m)^\\s*name:.*LLMROUTER_GEMINI_PRO_NAME:([^}]+)\\}").matcher(yaml);
        assertThat(configured.find()).isTrue();
        String actualModelId = configured.group(1);
        assertThat(actualModelId).isEqualTo("gemini-3.8-flash");
        assertThat(yaml).contains("enabled: " + "$" + "{LLMROUTER_GEMINI_PRO_ENABLED:false}");
        String manifest = new org.springframework.core.io.ClassPathResource("configs/cloud-models.manifest.yaml")
            .getContentAsString(java.nio.charset.StandardCharsets.UTF_8);
        java.util.Map<?,?> parsedManifest = new org.yaml.snakeyaml.Yaml().load(manifest);
        assertThat((java.util.Collection<?>) parsedManifest.get("models"))
            .anyMatch(row -> row instanceof java.util.Map<?,?> model && "gemini-3.8-flash".equals(model.get("id")));

        var config = new ai.abandonware.nova.config.LlmRouterProperties.ModelConfig();
        config.setEnabled(true); config.setProvider("gemini"); config.setName(actualModelId);
        config.setBaseUrl("https://generativelanguage.googleapis.com/v1beta/openai");
        var props = new ai.abandonware.nova.config.LlmRouterProperties(); props.getModels().put("gemini-pro", config);
        var loader = mock(com.example.lms.llm.spec.CloudModelCatalogLoader.class);
        when(loader.loadDefaultCatalog()).thenReturn(List.of(com.example.lms.llm.spec.ModelSpecSnapshot.of(
            "gemini", "gemini-3.8-flash", "generativelanguage.googleapis.com", 1048576, null,
            List.of("chat", "reasoning"), java.util.Map.of("catalogTrust", "official_documentation", "enabled", true))));
        var gate = mock(com.example.lms.llm.gateway.HybridLlmGatewayProbeService.class);
        when(gate.evaluate(eq("gemini-pro"), same(config), eq("chat"))).thenAnswer(invocation -> config.isEnabled()
            ? com.example.lms.llm.gateway.RoutingEligibility.eligible("gemini-pro", "gemini", config.getName(), "chat", 100, false, java.util.Map.of())
            : com.example.lms.llm.gateway.RoutingEligibility.blocked("gemini-pro", "gemini", config.getName(), "chat", 0, false,
                List.of(com.example.lms.llm.gateway.LlmFailureClass.DISABLED), java.util.Map.of("disabledReason", "route_disabled")));
        var classifier = new CloudModelRouteClassifier(loader, props, gate);
        var catalog = new ChatModelCatalogService(classifier, null, new RestTemplateBuilder(), "https://remote.invalid", false);
        org.springframework.test.util.ReflectionTestUtils.setField(catalog, "remoteSelectionRoutes", "gemini-pro");
        var selected = catalog.resolve("llmrouter.gemini-pro").orElseThrow();
        assertThat(selected.selectable()).isTrue(); assertThat(selected.modelId()).isEqualTo("gemini-3.8-flash");
        assertThat(selected.id()).isEqualTo("llmrouter.gemini-pro");
        assertThat(new ObjectMapper().valueToTree(selected).path("modelId").asText()).isEqualTo("gemini-3.8-flash");
        assertThat(catalog.resolve("gemini-3.8-flash")).isEmpty();

        config.setEnabled(false);
        var disabled = new ChatModelCatalogService(classifier, null, new RestTemplateBuilder(), "https://remote.invalid", false);
        org.springframework.test.util.ReflectionTestUtils.setField(disabled, "remoteSelectionRoutes", "gemini-pro");
        assertThat(disabled.resolve("llmrouter.gemini-pro").orElseThrow().selectable()).isFalse();
        verify(gate, atLeastOnce()).evaluate(eq("gemini-pro"), same(config), eq("chat"));
    }
}
