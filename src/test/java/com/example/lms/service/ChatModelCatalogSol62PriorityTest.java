package com.example.lms.service;

import com.example.lms.entity.CurrentModel;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.repository.CurrentModelRepository;
import com.example.lms.repository.ModelEntityRepository;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.ExpectedCount;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.RETURNS_SELF;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class ChatModelCatalogSol62PriorityTest {
    private static final String SOL62 = "gpt-6.2-sol";
    private static final String SOL61 = "gpt-6.1-sol";
    private static final String SOL56 = "gpt-5.6-sol";
    private static final String LUNA56 = "gpt-5.6-luna";
    private static final String OWNER = "a".repeat(64);

    private final RestTemplate http = new RestTemplate();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(http).build();

    // ---- admitted Sol ladder: 6.2 first, 6.1 fallback, 5.6 family never a default ----
    @Test
    void preferredSolModelRanks62AboveEvery61And56Candidate() {
        assertThat(ChatGptOAuthRegistration.preferredSolModel(
                List.of(SOL56, LUNA56, SOL61, SOL62))).isEqualTo(SOL62);
        assertThat(ChatGptOAuthRegistration.preferredSolModel(
                List.of(LUNA56, SOL56, SOL61))).isEqualTo(SOL61);
    }

    @Test
    void preferredSolModelReturnsNullWhenOnly56FamilyOrNothingIsAdmitted() {
        assertThat(ChatGptOAuthRegistration.preferredSolModel(List.of(SOL56, LUNA56))).isNull();
        assertThat(ChatGptOAuthRegistration.preferredSolModel(List.of())).isNull();
    }

    private ChatModelCatalogService catalog(ChatGptOAuthRegistration oauth) {
        var builder = mock(RestTemplateBuilder.class, RETURNS_SELF);
        when(builder.build()).thenReturn(http);
        var service = new ChatModelCatalogService(null, null, builder,
                "http://localhost:11434/v1", false);
        ReflectionTestUtils.setField(service, "chatGptOAuth", oauth);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", true);
        return service;
    }

    private void emptyTags(int times) {
        server.expect(ExpectedCount.times(times), requestTo("http://localhost:11434/api/tags"))
                .andRespond(withSuccess("{\"models\":[]}", MediaType.APPLICATION_JSON));
    }

    // ---- first-session default proposal ----
    @Test
    void firstSessionDefaultsProposesSol62OverTheRetired56Family() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(OWNER)).thenReturn(List.of(SOL56, LUNA56, SOL62));
        var factory = Map.<String, Object>of("model", "factory:fallback", "modelSelectionMode", "preferred");
        assertThat(catalog(oauth).firstSessionDefaults(factory, OWNER))
                .containsEntry("model", "chatgpt-oauth:" + SOL62)
                .containsEntry("modelSelectionMode", "preferred");
        assertThat(factory.get("model")).isEqualTo("factory:fallback");
    }

    @Test
    void firstSessionDefaultsFallsBackToSol61ThenToFactoryWhenNoSolIsAdmitted() {
        var factory = Map.<String, Object>of("model", "factory:fallback", "modelSelectionMode", "preferred");
        var only61 = mock(ChatGptOAuthRegistration.class);
        when(only61.models(OWNER)).thenReturn(List.of(SOL56, SOL61));
        assertThat(catalog(only61).firstSessionDefaults(factory, OWNER))
                .containsEntry("model", "chatgpt-oauth:" + SOL61);
        var only56 = mock(ChatGptOAuthRegistration.class);
        when(only56.models(OWNER)).thenReturn(List.of(SOL56, LUNA56));
        assertThat(catalog(only56).firstSessionDefaults(factory, OWNER)).isSameAs(factory);
        var none = mock(ChatGptOAuthRegistration.class);
        when(none.models(OWNER)).thenReturn(List.of());
        assertThat(catalog(none).firstSessionDefaults(factory, OWNER)).isSameAs(factory);
    }

    @Test
    void firstSessionDefaultsStaysFactoryUnlessPreferredMode() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(OWNER)).thenReturn(List.of(SOL62));
        var service = catalog(oauth);
        var strictFactory = Map.<String, Object>of("model", "factory:fallback", "modelSelectionMode", "strict");
        assertThat(service.firstSessionDefaults(strictFactory, OWNER)).isSameAs(strictFactory);
    }

    // ---- picker projection: default flag follows the admitted Sol ladder ----
    @Test
    void catalogMarksOnlyTheAdmittedSol62RowAsDefault() {
        emptyTags(1);
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(OWNER)).thenReturn(List.of(SOL56, SOL62));
        var rows = catalog(oauth).choices(OWNER);
        assertThat(rows).filteredOn(ChatModelCatalogService.Choice::defaultChoice)
                .singleElement().satisfies(row -> {
                    assertThat(row.id()).isEqualTo("chatgpt-oauth:" + SOL62);
                    assertThat(row.selectable()).isTrue();
                });
        assertThat(rows).filteredOn(row -> row.id().equals("chatgpt-oauth:" + SOL56))
                .singleElement().satisfies(row -> {
                    assertThat(row.selectable()).isTrue();
                    assertThat(row.defaultChoice()).isFalse();
                });
        assertThat(rows).extracting(ChatModelCatalogService.Choice::id)
                .doesNotContain("chatgpt-oauth:" + SOL61, "chatgpt-oauth:" + LUNA56);
        server.verify();
    }

    @Test
    void catalogNeverMarksA56OnlyOrMissingCatalogAsDefault() {
        emptyTags(2);
        var only56 = mock(ChatGptOAuthRegistration.class);
        when(only56.models(OWNER)).thenReturn(List.of(SOL56, LUNA56));
        assertThat(catalog(only56).choices(OWNER))
                .filteredOn(ChatModelCatalogService.Choice::defaultChoice).isEmpty();
        var none = mock(ChatGptOAuthRegistration.class);
        when(none.models(OWNER)).thenReturn(List.of());
        assertThat(catalog(none).choices(OWNER))
                .filteredOn(ChatModelCatalogService.Choice::defaultChoice).isEmpty();
        server.verify();
    }

    // ---- global settings save gate: strict admission plus Sol fallback ----
    private ModelSettingsService settings(ChatGptOAuthRegistration oauth,
            CurrentModelRepository currentRepo, SettingsService settingsService) {
        return new ModelSettingsService(mock(ModelEntityRepository.class), currentRepo,
                settingsService, oauth);
    }

    private CurrentModelRepository emptyCurrentRepo() {
        var currentRepo = mock(CurrentModelRepository.class);
        when(currentRepo.findById(1L)).thenReturn(Optional.empty());
        return currentRepo;
    }

    private String savedModel(CurrentModelRepository currentRepo) {
        var captor = ArgumentCaptor.forClass(CurrentModel.class);
        verify(currentRepo).save(captor.capture());
        return captor.getValue().getModelId();
    }

    @Test
    void globalOAuthListExcludesRetiredLunaButKeepsAdmittedSol() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(LUNA56, SOL56, SOL61, SOL62));
        var service = settings(oauth, emptyCurrentRepo(), mock(SettingsService.class));
        assertThat(service.globalOAuthModels()).containsExactly(
                "chatgpt-oauth:" + SOL56, "chatgpt-oauth:" + SOL61, "chatgpt-oauth:" + SOL62);
    }

    @Test
    void retiredLunaSelectionRemapsToSol62WhenAdmitted() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(SOL56, SOL61, SOL62));
        var currentRepo = emptyCurrentRepo();
        var settingsService = mock(SettingsService.class);
        settings(oauth, currentRepo, settingsService).changeCurrentModel("chatgpt-oauth:" + LUNA56);
        assertThat(savedModel(currentRepo)).isEqualTo("chatgpt-oauth:" + SOL62);
        verify(settingsService).saveAllSettings(
                Map.of(SettingsService.KEY_OPENAI_MODEL, "chatgpt-oauth:" + SOL62));
    }

    @Test
    void retiredLunaSelectionFallsBackToSol61When62IsNotAdmitted() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(SOL56, LUNA56, SOL61));
        var currentRepo = emptyCurrentRepo();
        settings(oauth, currentRepo, mock(SettingsService.class))
                .changeCurrentModel("chatgpt-oauth:" + LUNA56);
        assertThat(savedModel(currentRepo)).isEqualTo("chatgpt-oauth:" + SOL61);
    }

    @Test
    void retiredLunaSelectionIsRejectedWhenNoSolIsAdmitted() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(SOL56));
        var currentRepo = emptyCurrentRepo();
        assertThatThrownBy(() -> settings(oauth, currentRepo, mock(SettingsService.class))
                .changeCurrentModel("chatgpt-oauth:" + LUNA56))
                .isInstanceOf(IllegalArgumentException.class);
        verify(currentRepo, never()).save(any());
    }

    @Test
    void unadmittedOAuthRouteIsRejectedStrictly() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(SOL61));
        var currentRepo = emptyCurrentRepo();
        assertThatThrownBy(() -> settings(oauth, currentRepo, mock(SettingsService.class))
                .changeCurrentModel("chatgpt-oauth:" + SOL62))
                .isInstanceOf(IllegalArgumentException.class);
        verify(currentRepo, never()).save(any());
    }

    @Test
    void admittedNonDefaultOAuthRouteStillPersistsVerbatim() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(null)).thenReturn(List.of(SOL56, SOL61));
        var currentRepo = emptyCurrentRepo();
        settings(oauth, currentRepo, mock(SettingsService.class))
                .changeCurrentModel("chatgpt-oauth:" + SOL56);
        assertThat(savedModel(currentRepo)).isEqualTo("chatgpt-oauth:" + SOL56);
    }

    @Test
    void registeredSol62OAuthGreetingRetainsStrictSelectionInsteadOfLocalSocialBypass() {
        emptyTags(1);
        var ownerIdentity = AttachmentOwnerIdentity.forAnonymous("sol62-greeting-owner");
        String ownerHash = ownerIdentity.hash();
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.models(ownerHash)).thenReturn(List.of(SOL62));
        var catalogService = catalog(oauth);
        var workflow = mock(ChatWorkflow.class, org.mockito.Mockito.CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "chatModelCatalogService", catalogService);
        ReflectionTestUtils.setField(workflow, "queryDomainClassifier",
                new com.example.lms.nlp.QueryDomainClassifier());

        var registeredGreeting = com.example.lms.dto.ChatRequestDto.builder()
                .message("안녕")
                .model("chatgpt-oauth:" + SOL62)
                .modelSelectionMode("preferred")
                .strictModelSelection(false)
                .build();
        registeredGreeting.bindVerifiedRequestOwner(ownerIdentity);
        try {
            workflow.continueChat(registeredGreeting, ignored -> List.of());
        } catch (RuntimeException expectedDownstreamStubBoundary) {
            // Downstream generation runs past the local:social gate once strict selection is enforced.
        }
        assertThat(registeredGreeting.isStrictModelSelection()).isTrue();
        assertThat(NoEvidenceChatFallback.isLocalSocialReplyRequest(registeredGreeting)).isFalse();

        var unconfiguredOauth = mock(ChatGptOAuthRegistration.class);
        when(unconfiguredOauth.models(ownerHash)).thenReturn(List.of());
        ReflectionTestUtils.setField(workflow, "chatModelCatalogService", catalog(unconfiguredOauth));
        var defaultedGreeting = com.example.lms.dto.ChatRequestDto.builder()
                .message("안녕")
                .model("chatgpt-oauth:" + SOL62)
                .modelSelectionMode("preferred")
                .strictModelSelection(false)
                .build();
        defaultedGreeting.bindVerifiedRequestOwner(ownerIdentity);
        defaultedGreeting.bindChatSettingsSnapshot(new com.example.lms.dto.ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(), Map.of("model", "chatgpt-oauth:" + SOL62)));
        ChatResult fallback = workflow.continueChat(defaultedGreeting, ignored -> List.of());
        assertThat(defaultedGreeting.getModel()).isNull();
        assertThat(fallback.modelUsed()).isEqualTo("local:social");
        assertThat(fallback.content()).isEqualTo("안녕하세요! 무엇을 도와드릴까요?");
    }
}
