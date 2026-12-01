package com.example.lms.service;
import com.example.lms.llm.ChatGptOAuthRegistration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.ExpectedCount;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.*;

class ChatCatalogRecoveryFocusedTest {
    private final RestTemplate http = new RestTemplate();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(http).build();
    private ChatModelCatalogService catalog() {
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        return new ChatModelCatalogService(null, null, builder, "http://localhost:11434/v1", false);
    }
    private void tags(String body) {
        server.expect(requestTo("http://localhost:11434/api/tags"))
                .andRespond(withSuccess(body, MediaType.APPLICATION_JSON));
    }
    private void chat() {
        server.expect(requestTo("http://localhost:11434/api/show"))
                .andRespond(withSuccess("{\"capabilities\":[\"completion\"]}", MediaType.APPLICATION_JSON));
    }
    private ChatModelCatalogService catalogWithAccount(ChatGptOAuthRegistration oauth) {
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var service = new ChatModelCatalogService(null, null, builder, "http://localhost:11434/v1", false);
        ReflectionTestUtils.setField(service, "chatGptOAuth", oauth);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", true);
        return service;
    }
    @Test void selectedModelGetsOneTargetedCapabilityRetry() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        server.expect(requestTo("http://localhost:11434/api/show")).andRespond(withServerError());
        chat();
        var catalog = catalog();
        assertThat(catalog.choices().get(0).selectable()).isFalse();
        assertThat(catalog.resolve("fixture:chat").orElseThrow().selectable()).isTrue();
        server.verify();
    }
    @Test void transientInventoryFailureRetainsUnselectableObservationInsteadOfClaimingDeletion() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}"); chat();
        server.expect(requestTo("http://localhost:11434/api/tags")).andRespond(withServerError());
        var catalog = catalog();
        assertThat(catalog.choices().get(0).selectable()).isTrue();
        ReflectionTestUtils.setField(catalog, "expiresAt", 0L);
        var rows = catalog.choices();
        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).reason()).isEqualTo("catalog_unavailable");
        assertThat(rows.get(0).selectable()).isFalse();
        server.verify();
    }
    @Test void successfulEmptyInventoryRemovesPreviouslyInstalledChoice() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}"); chat(); tags("{\"models\":[]}");
        var catalog = catalog(); catalog.choices();
        ReflectionTestUtils.setField(catalog, "expiresAt", 0L);
        assertThat(catalog.resolve("fixture:chat")).isEmpty();
        server.verify();
    }
    @Test void resolveConsumesOneDetailProbePerInventoryGeneration() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        server.expect(ExpectedCount.times(2), requestTo("http://localhost:11434/api/show"))
                .andRespond(withServerError());
        var catalog = catalog();
        assertThat(catalog.choices().get(0).reason()).isEqualTo("capability_not_observed");
        for (int i = 0; i < 20; i++) {
            var row = catalog.resolve("fixture:chat");
            assertThat(row).isPresent();
            assertThat(row.get().selectable()).isFalse();
        }
        server.verify();
    }
    @Test void malformedInventoryBodyRetainsPriorRowsInsteadOfReportingAbsence() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}"); chat();
        tags("{}");
        var catalog = catalog();
        assertThat(catalog.choices().get(0).selectable()).isTrue();
        ReflectionTestUtils.setField(catalog, "expiresAt", 0L);
        var rows = catalog.choices();
        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).reason()).isEqualTo("catalog_unavailable");
        assertThat(rows.get(0).selectable()).isFalse();
        assertThat(catalog.failureCode(null)).isEqualTo("backend_unavailable");
        server.verify();
    }
    @Test void observedEmptyInventoryIsAuthoritativeAbsence() {
        tags("{\"models\":[]}");
        var catalog = catalog();
        catalog.choices();
        assertThat(catalog.resolve("fixture:chat")).isEmpty();
        assertThat(catalog.failureCode(null)).isEqualTo("model_unavailable");
        server.verify();
    }
    @Test void successfulRefreshGrantsANewBoundedProbeOpportunity() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        server.expect(requestTo("http://localhost:11434/api/show")).andRespond(withServerError());
        server.expect(requestTo("http://localhost:11434/api/show")).andRespond(withServerError());
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        chat();
        var catalog = catalog();
        catalog.choices();
        assertThat(catalog.resolve("fixture:chat").orElseThrow().selectable()).isFalse();
        ReflectionTestUtils.setField(catalog, "expiresAt", 0L);
        assertThat(catalog.resolve("fixture:chat").orElseThrow().selectable()).isTrue();
        server.verify();
    }
    @Test void unauthorizedInventoryIsReportedSeparatelyFromAbsence() {
        server.expect(requestTo("http://localhost:11434/api/tags"))
                .andRespond(withStatus(HttpStatus.UNAUTHORIZED));
        var catalog = catalog();
        catalog.choices();
        assertThat(catalog.failureCode(null)).isEqualTo("provider_unauthorized");
        server.verify();
    }
    @Test void recheckRefreshesOnceWithinCooldownThenServesCachedState() {
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        server.expect(requestTo("http://localhost:11434/api/show")).andRespond(withServerError());
        tags("{\"models\":[{\"name\":\"fixture:chat\"}]}");
        chat();
        var catalog = catalog();
        assertThat(catalog.choices().get(0).selectable()).isFalse();
        assertThat(catalog.recheck("fixture:chat").orElseThrow().selectable()).isTrue();
        assertThat(catalog.recheck("fixture:chat").orElseThrow().selectable()).isTrue();
        server.verify();
    }
    @Test void recheckAcceptsOnlyServerValidatedIds() {
        tags("{\"models\":[]}");
        tags("{\"models\":[]}");
        var catalog = catalog();
        catalog.choices();
        assertThat(catalog.recheck("<script>alert(1)</script>")).isEmpty();
        assertThat(catalog.recheck("never:seen")).isEmpty();
        server.verify();
    }
    @Test void slowDetailsDoNotEraseUnprobedInstalledModels() {
        tags("{\"models\":[{\"name\":\"fixture:first\"},{\"name\":\"fixture:second\"}]}");
        server.expect(requestTo("http://localhost:11434/api/show")).andRespond(request -> {
            try { Thread.sleep(3050); } catch (InterruptedException ex) { Thread.currentThread().interrupt(); }
            return withSuccess("{\"capabilities\":[\"completion\"]}", MediaType.APPLICATION_JSON).createResponse(request);
        });
        var rows = catalog().choices();
        assertThat(rows).extracting(ChatModelCatalogService.Choice::id)
                .containsExactly("fixture:first", "fixture:second");
        assertThat(rows.get(1).reason()).isEqualTo("capability_not_observed");
        server.verify();
    }
    @Test void firstSessionDefaultsAndCatalogDefaultFollowRegisteredAccountCatalog() {
        String owner = "a".repeat(64);
        String stranger = "b".repeat(64);
        Map<String, Object> factory = Map.of("model", "factory:fallback", "modelSelectionMode", "preferred");
        server.expect(ExpectedCount.times(4), requestTo("http://localhost:11434/api/tags"))
                .andRespond(withSuccess("{\"models\":[]}", MediaType.APPLICATION_JSON));

        var both = mock(ChatGptOAuthRegistration.class);
        when(both.isRegisteredOwner(owner)).thenReturn(true);
        when(both.models(owner)).thenReturn(List.of("gpt-6.1-sol", "gpt-6.2-sol"));
        when(both.models(stranger)).thenReturn(List.of("gpt-6.2-sol"));
        var withBoth = catalogWithAccount(both);
        assertThat(withBoth.firstSessionDefaults(factory, owner))
                .containsEntry("model", "chatgpt-oauth:gpt-6.2-sol")
                .containsEntry("modelSelectionMode", "preferred");
        assertThat(factory.get("model")).isEqualTo("factory:fallback");
        assertThat(withBoth.firstSessionDefaults(factory, stranger))
                .containsEntry("model", "chatgpt-oauth:gpt-6.2-sol");
        assertThat(withBoth.choices(owner))
                .filteredOn(ChatModelCatalogService.Choice::defaultChoice)
                .singleElement()
                .satisfies(row -> {
                    assertThat(row.id()).isEqualTo("chatgpt-oauth:gpt-6.2-sol");
                    assertThat(row.status()).isEqualTo("configured");
                    assertThat(row.configured()).isTrue();
                    assertThat(row.selectable()).isTrue();
                    assertThat(row.evidence()).isEqualTo("chatgpt_account_catalog");
                });

        var only61 = mock(ChatGptOAuthRegistration.class);
        when(only61.isRegisteredOwner(owner)).thenReturn(true);
        when(only61.models(owner)).thenReturn(List.of("gpt-6.1-sol"));
        var with61 = catalogWithAccount(only61);
        assertThat(with61.firstSessionDefaults(factory, owner).get("model"))
                .isEqualTo("chatgpt-oauth:gpt-6.1-sol");
        assertThat(with61.choices(owner))
                .filteredOn(ChatModelCatalogService.Choice::defaultChoice)
                .singleElement()
                .extracting(ChatModelCatalogService.Choice::id)
                .isEqualTo("chatgpt-oauth:gpt-6.1-sol");

        var neither = mock(ChatGptOAuthRegistration.class);
        when(neither.isRegisteredOwner(owner)).thenReturn(true);
        when(neither.models(owner)).thenReturn(List.of("gpt-5.6-luna"));
        var withNeither = catalogWithAccount(neither);
        assertThat(withNeither.firstSessionDefaults(factory, owner)).isSameAs(factory);
        var neitherRows = withNeither.choices(owner);
        assertThat(neitherRows).extracting(ChatModelCatalogService.Choice::id)
                .containsExactly("chatgpt-oauth:gpt-5.6-luna");
        assertThat(neitherRows).filteredOn(ChatModelCatalogService.Choice::defaultChoice).isEmpty();

        var foreign = mock(ChatGptOAuthRegistration.class);
        when(foreign.isRegisteredOwner(stranger)).thenReturn(false);
        when(foreign.models(stranger)).thenReturn(List.of());
        var withForeign = catalogWithAccount(foreign);
        assertThat(withForeign.firstSessionDefaults(factory, stranger)).isSameAs(factory);
        assertThat(withForeign.choices(stranger)).isEmpty();
        server.verify();
    }
}
