package com.example.lms.config;

import com.example.lms.entity.ModelEntity;
import org.jsoup.Jsoup;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.web.csrf.DefaultCsrfToken;

import java.util.List;
import java.util.Locale;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatUiViewConfigFocusedTest {

    @Test
    void chatUiViewRendersPreparedModelDataWithoutTemplatePlaceholders() throws Exception {
        ChatUiViewConfig config = new ChatUiViewConfig();
        var view = config.chatUiResourceViewResolver().resolveViewName("chat-ui", Locale.KOREA);

        ModelEntity gemma = model("gemma4:26b");
        ModelEntity qwen = model("qwen3:30b");
        MockHttpServletResponse response = new MockHttpServletResponse();

        view.render(Map.of(
                        "models", List.of(gemma, qwen),
                        "currentModel", "qwen3:30b"
                ),
                new MockHttpServletRequest("GET", "/chat-ui"),
                response);

        String html = response.getContentAsString();
        assertEquals("qwen3:30b", Jsoup.parse(html).selectFirst("[data-current-model]").text());
        assertTrue(html.contains("<option value=\"gemma4:26b\">gemma4:26b</option>"));
        assertTrue(html.contains("<option value=\"qwen3:30b\" selected>qwen3:30b</option>"));
        assertFalse(html.contains(">model</option>"));
        assertFalse(html.contains("th:each"));
        assertFalse(html.contains("th:text"));
    }

    @Test
    void adminModelSettingsRendersTheGlobalCatalogAndCsrfForm() throws Exception {
        var view = new ChatUiViewConfig().chatUiResourceViewResolver()
                .resolveViewName("model-settings", Locale.KOREA);
        assertNotNull(view);
        var request = new MockHttpServletRequest("GET", "/model-settings");
        request.setAttribute("_csrf", new DefaultCsrfToken("X-CSRF-TOKEN", "_csrf", "synthetic-csrf"));
        var response = new MockHttpServletResponse();
        String selected = "chatgpt-oauth:gpt-6.2-sol";
        view.render(Map.of("models", List.of(model("gemma4:26b")),
                "oauthModels", List.of(selected), "currentModel", selected,
                "defaultModel", selected, "llmProvider", "local",
                "allowRemoteModelSelection", false, "successMessage", "Saved <model>"), request, response);

        var page = Jsoup.parse(response.getContentAsString());
        assertEquals("/model-settings/save", page.selectFirst("form").attr("action"));
        assertEquals("synthetic-csrf", page.selectFirst("form input[name=_csrf]").val());
        assertEquals(selected, page.selectFirst("#defaultModel option[selected]").val());
        assertEquals(List.of(selected, "gemma4:26b"), page.select("#defaultModel option").eachAttr("value"));
        assertEquals("Saved <model>", page.selectFirst("[data-model-save-success]").text());
        assertEquals(selected, page.selectFirst("[data-default-model-text]").text());
        assertFalse(response.getContentAsString().contains(" th:"));
    }

    private static ModelEntity model(String id) {
        ModelEntity entity = new ModelEntity();
        entity.setModelId(id);
        entity.setOwner("test");
        return entity;
    }
}
