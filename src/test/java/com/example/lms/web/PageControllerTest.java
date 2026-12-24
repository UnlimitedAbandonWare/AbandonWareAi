package com.example.lms.web;

import com.example.lms.config.ChatUiViewConfig;
import com.example.lms.config.WebMvcConfig;
import com.example.lms.entity.CurrentModel;
import com.example.lms.entity.ModelEntity;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.repository.CurrentModelRepository;
import com.example.lms.repository.ModelEntityRepository;
import com.example.lms.service.ModelSettingsService;
import org.jsoup.Jsoup;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.mock.web.MockServletContext;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.ui.ExtendedModelMap;
import org.springframework.ui.Model;
import org.springframework.web.context.support.StaticWebApplicationContext;
import org.springframework.web.servlet.View;
import org.springframework.web.servlet.ViewResolver;
import org.springframework.web.servlet.config.annotation.ResourceHandlerRegistry;
import org.springframework.web.servlet.handler.SimpleUrlHandlerMapping;
import org.springframework.web.servlet.resource.ResourceHttpRequestHandler;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class PageControllerTest {

    @Test
    void homepageStrategyPreservesAnExplicitServerDefault() throws Exception {
        ChatUiViewConfig config = new ChatUiViewConfig();
        assertEquals("AUTO", renderedExecutionMode(config, "web"));
        assertEquals("AUTO", renderedExecutionMode(config, "compact"));
        for (String configured : List.of("AUTO", "STRIKE", "SELF_ASK")) {
            ReflectionTestUtils.invokeMethod(config, "bindChatExecutionMode",
                    new MockEnvironment().withProperty("chat.defaults.execution-mode", configured));
            assertEquals(configured, renderedExecutionMode(config, "web"));
        }
    }

    private String renderedExecutionMode(ChatUiViewConfig config, String surface) throws Exception {
        View view = config.chatUiResourceViewResolver().resolveViewName("chat-ui", Locale.ROOT);
        MockHttpServletResponse response = new MockHttpServletResponse();
        view.render(Map.of("chatSurface", surface), new MockHttpServletRequest(), response);
        var selected = Jsoup.parse(response.getContentAsString()).select("#executionModeSelect option[selected]");
        assertEquals(1, selected.size());
        return selected.first().val();
    }

    private static PageController controller(
            ModelEntityRepository modelRepo,
            CurrentModelRepository currentRepo,
            ModelSettingsService modelSettingsService,
            DynamicChatModelFactory warmupFactory) {
        PageController controller = new PageController(modelRepo, currentRepo, modelSettingsService);
        ReflectionTestUtils.setField(controller, "llmProvider", "ollama");
        ReflectionTestUtils.setField(controller, "uiDefaultModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "backendDefaultModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "localChatModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "localChatModels", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "allowRemoteModelSelection", false);
        ReflectionTestUtils.setField(controller, "dynamicChatModelFactory", warmupFactory);
        return controller;
    }

    @Test
    void chatUiAndModelSettingsPreserveSelectedGlobalOAuthModelUnderLocalDefaultProvider() {
        ModelEntityRepository modelRepo = mock(ModelEntityRepository.class);
        CurrentModelRepository currentRepo = mock(CurrentModelRepository.class);
        ModelSettingsService settingsService = mock(ModelSettingsService.class);
        DynamicChatModelFactory warmupFactory = mock(DynamicChatModelFactory.class);

        ModelEntity local = new ModelEntity();
        local.setModelId("gemma4:26b");
        local.setOwner("ollama");
        when(modelRepo.findAll()).thenReturn(List.of(local));

        CurrentModel current = new CurrentModel();
        current.setModelId("chatgpt-oauth:gpt-6.2-sol");
        when(currentRepo.findById(1L)).thenReturn(Optional.of(current));
        when(settingsService.globalOAuthModels()).thenReturn(List.of("chatgpt-oauth:gpt-6.2-sol"));

        PageController controller = controller(modelRepo, currentRepo, settingsService, warmupFactory);

        Model chatModel = new ExtendedModelMap();
        assertEquals("chat-ui", controller.chatUi(chatModel, null));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", chatModel.getAttribute("currentModel"));
        @SuppressWarnings("unchecked")
        List<ModelEntity> chatModels = (List<ModelEntity>) chatModel.getAttribute("models");
        assertTrue(chatModels.stream().anyMatch(m -> "chatgpt-oauth:gpt-6.2-sol".equals(m.getModelId())));
        verify(warmupFactory).requestModelWarmup("chatgpt-oauth:gpt-6.2-sol");

        Model settingsModel = new ExtendedModelMap();
        assertEquals("model-settings", controller.showModelSettings(settingsModel));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", settingsModel.getAttribute("currentModel"));
    }

    @Test
    void nonOAuthRemoteModelRemainsRejectedWhenRemoteSelectionIsDisabled() {
        ModelEntityRepository modelRepo = mock(ModelEntityRepository.class);
        CurrentModelRepository currentRepo = mock(CurrentModelRepository.class);
        ModelSettingsService settingsService = mock(ModelSettingsService.class);
        DynamicChatModelFactory warmupFactory = mock(DynamicChatModelFactory.class);

        ModelEntity local = new ModelEntity();
        local.setModelId("gemma4:26b");
        local.setOwner("ollama");
        when(modelRepo.findAll()).thenReturn(List.of(local));

        CurrentModel current = new CurrentModel();
        current.setModelId("gpt-4o");
        when(currentRepo.findById(1L)).thenReturn(Optional.of(current));
        when(settingsService.globalOAuthModels()).thenReturn(List.of("chatgpt-oauth:gpt-6.2-sol"));

        PageController controller = controller(modelRepo, currentRepo, settingsService, warmupFactory);

        Model chatModel = new ExtendedModelMap();
        assertEquals("chat-ui", controller.chatUi(chatModel, null));
        assertEquals("gemma4:26b", chatModel.getAttribute("currentModel"));
        verify(warmupFactory).requestModelWarmup("gemma4:26b");
    }

    @Test
    void developerAdminViewsResolveWithExplicitNoStoreHeadersAndOpsGatewayLinks() throws Exception {
        ViewResolver resolver = new ChatUiViewConfig().chatUiResourceViewResolver();
        for (String viewName : List.of(
                "index", "dashboard", "debug-events",
                "brain-state", "learning-data", "vector-diagnostics", "langgraph-contamination")) {
            View view = resolver.resolveViewName(viewName, Locale.ROOT);
            assertNotNull(view, "Missing view mapping for " + viewName);
            MockHttpServletRequest request = new MockHttpServletRequest("GET", "/" + viewName);
            MockHttpServletResponse response = new MockHttpServletResponse();
            view.render(Map.of(), request, response);
            assertEquals("no-cache, no-store, max-age=0, must-revalidate", response.getHeader("Cache-Control"));
            assertEquals("no-cache", response.getHeader("Pragma"));
            String body = response.getContentAsString();
            assertFalse(body.isBlank(), "Empty rendered HTML for " + viewName);
            if ("index".equals(viewName)) {
                assertTrue(body.contains("href=\"/index\">Ops Gateway</a>"));
                assertFalse(body.contains("href=\"/\">Ops Gateway</a>"));
            } else if ("dashboard".equals(viewName) || "debug-events".equals(viewName)) {
                assertTrue(body.contains("href=\"/index\""));
            }
        }
    }

    @Test
    void rootRedirectsToChatWhileIndexServesOpsGateway() {
        ModelEntityRepository modelRepo = mock(ModelEntityRepository.class);
        CurrentModelRepository currentRepo = mock(CurrentModelRepository.class);
        ModelSettingsService settingsService = mock(ModelSettingsService.class);
        DynamicChatModelFactory warmupFactory = mock(DynamicChatModelFactory.class);
        PageController controller = controller(modelRepo, currentRepo, settingsService, warmupFactory);
        assertEquals("redirect:/chat", controller.home());
        assertEquals("index", controller.dashboard(new ExtendedModelMap(), null));
        assertEquals("dashboard", controller.showAdminDashboard());
    }

    @Test
    void indexRendersLearningDiagnosticsOnlyForAdministrators() throws Exception {
        var controller = new PageController(mock(ModelEntityRepository.class), mock(CurrentModelRepository.class),
                mock(ModelSettingsService.class));
        var resolver = new ChatUiViewConfig().chatUiResourceViewResolver();
        for (String role : List.of("", "ROLE_USER", "ROLE_ADMIN")) {
            var auth = role.isEmpty() ? null : UsernamePasswordAuthenticationToken.authenticated(
                    "fixture-user", null, List.of(new SimpleGrantedAuthority(role)));
            var model = new ExtendedModelMap();
            View view = resolver.resolveViewName(controller.dashboard(model, auth), Locale.ROOT);
            assertNotNull(view);
            var response = new MockHttpServletResponse();
            view.render(model.asMap(), new MockHttpServletRequest("GET", "/index"), response);
            String body = response.getContentAsString();
            var document = Jsoup.parse(body);
            boolean allowed = "ROLE_ADMIN".equals(role);

            assertEquals(allowed, body.contains("/api/diagnostics/rag/learning-ops/overview"), role);
            assertEquals(allowed, document.selectFirst("#refreshBtn") != null, role);
            assertEquals(allowed, document.selectFirst("#sampleRows") != null, role);
            assertEquals(allowed, document.selectFirst("a[href^='/admin/']") != null, role);
            assertNotNull(document.selectFirst("a[href='/chat']"));
        }
    }

    @Test
    void staticUiResourceHandlersEnforceNoCacheRevalidation() {
        StaticWebApplicationContext appContext = new StaticWebApplicationContext();
        MockServletContext servletContext = new MockServletContext();
        appContext.setServletContext(servletContext);
        appContext.refresh();
        ResourceHandlerRegistry registry = new ResourceHandlerRegistry(appContext, servletContext);
        WebMvcConfig config = new WebMvcConfig(null);
        ReflectionTestUtils.setField(config, "uploadDir", "uploads");
        ReflectionTestUtils.setField(config, "uploadPublicPrefix", "/uploads/");
        config.addResourceHandlers(registry);

        SimpleUrlHandlerMapping mapping = (SimpleUrlHandlerMapping) ReflectionTestUtils.invokeMethod(registry, "getHandlerMapping");
        assertNotNull(mapping);
        Map<String, ?> handlers = mapping.getUrlMap();
        for (String pattern : List.of("/js/**", "/css/**", "/images/**", "/assets/**")) {
            ResourceHttpRequestHandler handler = (ResourceHttpRequestHandler) handlers.get(pattern);
            assertNotNull(handler, "Missing handler for " + pattern);
            assertNotNull(handler.getCacheControl(), "Missing cacheControl for " + pattern);
            assertTrue(handler.getCacheControl().getHeaderValue().contains("no-cache"));
            assertTrue(handler.getCacheControl().getHeaderValue().contains("must-revalidate"));
        }
    }
}
