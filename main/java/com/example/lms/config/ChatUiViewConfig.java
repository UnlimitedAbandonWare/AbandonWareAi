package com.example.lms.config;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.entity.ModelEntity;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.MediaType;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.util.StreamUtils;
import org.springframework.web.servlet.View;
import org.springframework.web.servlet.ViewResolver;
import org.springframework.web.util.HtmlUtils;

import org.jsoup.Jsoup;
import org.jsoup.nodes.Document;
import org.jsoup.nodes.Element;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;

@Configuration
public class ChatUiViewConfig {
    @org.springframework.beans.factory.annotation.Value("${nova.guest-demo.enabled:false}")
    private boolean guestDemoEnabled;
    private ExecutionMode configuredExecutionMode;

    @Autowired
    void bindChatExecutionMode(Environment environment) {
        configuredExecutionMode = Binder.get(environment).bind("chat.defaults.execution-mode", ExecutionMode.class)
                .orElse(null);
    }

    @Bean
    public ViewResolver chatUiResourceViewResolver() {
        return new ChatUiResourceViewResolver(guestDemoEnabled, configuredExecutionMode);
    }

    private static final class ChatUiResourceViewResolver implements ViewResolver, Ordered {
        private final View CHAT_UI;
        private ChatUiResourceViewResolver(boolean guestDemoEnabled, ExecutionMode configuredExecutionMode) {
            CHAT_UI = new ClasspathHtmlView("templates/chat-ui.html", guestDemoEnabled, configuredExecutionMode);
        }
        private static final Map<String, View> STATIC_VIEWS = Map.ofEntries(
                Map.entry("settings", new ClasspathHtmlView("templates/settings.html")),
                Map.entry("model-settings", new ClasspathHtmlView("templates/model-settings.html")),
                Map.entry("login", new ClasspathHtmlView("templates/login.html")),
                Map.entry("index", new ClasspathHtmlView("templates/index.html")),
                Map.entry("dashboard", new ClasspathHtmlView("templates/dashboard.html")),
                Map.entry("harmony-dashboard", new ClasspathHtmlView("templates/harmony-dashboard.html")),
                Map.entry("debug-events", new ClasspathHtmlView("templates/debug-events.html")),
                Map.entry("trace-snapshots", new ClasspathHtmlView("templates/trace-snapshots.html")),
                Map.entry("pipeline-status", new ClasspathHtmlView("templates/pipeline-status.html")),
                Map.entry("brain-state", new ClasspathHtmlView("templates/brain-state.html")),
                Map.entry("learning-data", new ClasspathHtmlView("templates/learning-data.html")),
                Map.entry("vector-diagnostics", new ClasspathHtmlView("templates/vector-diagnostics.html")),
                Map.entry("langgraph-contamination", new ClasspathHtmlView("templates/langgraph-contamination.html"))
        );

        @Override
        public View resolveViewName(String viewName, Locale locale) {
            if ("chat-ui".equals(viewName)) {
                return CHAT_UI;
            }
            return STATIC_VIEWS.get(viewName);
        }

        @Override
        public int getOrder() {
            return Ordered.HIGHEST_PRECEDENCE;
        }
    }

    private static final class ClasspathHtmlView implements View {
        private final String path;
        private final ClassPathResource resource;
        private final boolean guestDemoEnabled;
        private final ExecutionMode configuredExecutionMode;

        private ClasspathHtmlView(String path) {
            this(path, false, null);
        }

        private ClasspathHtmlView(String path, boolean guestDemoEnabled, ExecutionMode configuredExecutionMode) {
            this.path = path;
            this.resource = new ClassPathResource(path);
            this.guestDemoEnabled = guestDemoEnabled;
            this.configuredExecutionMode = configuredExecutionMode;
        }

        @Override
        public String getContentType() {
            return MediaType.TEXT_HTML_VALUE;
        }

        @Override
        public void render(Map<String, ?> model,
                           HttpServletRequest request,
                           HttpServletResponse response) throws Exception {
            if (!resource.exists()) {
                response.sendError(HttpServletResponse.SC_NOT_FOUND);
                return;
            }
            response.setCharacterEncoding(StandardCharsets.UTF_8.name());
            response.setContentType(MediaType.TEXT_HTML_VALUE);
            response.setHeader("Cache-Control", "no-cache, no-store, max-age=0, must-revalidate");
            response.setHeader("Pragma", "no-cache");
            response.setDateHeader("Expires", 0);
            String html = StreamUtils.copyToString(resource.getInputStream(), StandardCharsets.UTF_8);
            if ("templates/chat-ui.html".equals(path)) {
                html = renderChatUiHtml(html, model, request, guestDemoEnabled, configuredExecutionMode);
            } else if ("templates/login.html".equals(path)) {
                html = renderLoginHtml(html, model, request);
            } else if ("templates/model-settings.html".equals(path)) {
                html = renderModelSettingsHtml(html, model, request);
            } else if ("templates/index.html".equals(path) || "templates/dashboard.html".equals(path)) {
                html = html.replace("        <!-- CSRF_INPUT -->", csrfHiddenInput(model, request));
                if ("templates/index.html".equals(path)
                        && !Boolean.TRUE.equals(model.get("learningOpsDiagnosticsReadAllowed"))) {
                    var document = Jsoup.parse(html);
                    document.outputSettings().prettyPrint(false);
                    document.select("[data-learning-ops-admin]").remove();
                    html = document.outerHtml();
                }
            } else if ("templates/settings.html".equals(path)) {
                var document = Jsoup.parse(html);
                document.outputSettings().prettyPrint(false);
                var controls = document.select("[data-admin-codex-auth]");
                if (Boolean.TRUE.equals(model.get("adminCodexAuth"))) {
                    controls.removeAttr("data-admin-codex-auth");
                } else {
                    controls.remove();
                }
                html = renderCsrfMeta(document.outerHtml(), model, request);
            } else if ("templates/debug-events.html".equals(path)
                    || "templates/langgraph-contamination.html".equals(path)) {
                html = renderCsrfMeta(html, model, request);
            }
            response.getWriter().write(html);
        }

        private static String renderChatUiHtml(
                String html,
                Map<String, ?> model,
                HttpServletRequest request,
                boolean guestDemoEnabled,
                ExecutionMode configuredExecutionMode) {
            // This application deliberately uses classpath views (no Thymeleaf runtime).
            // Project the few server-owned values through an HTML parser, not regex conditions.
            var document = Jsoup.parse(html);
            document.outputSettings().prettyPrint(false);
            if (!guestDemoEnabled) document.select("#nova-guest-banner, script[src='/demo/nova/banner.js']").remove();
            Object requestBudget = model.get("chatRequestBudgetMs");
            if (requestBudget instanceof Number budget && budget.longValue() > 0) {
                document.select("meta[name=chat-request-budget-ms]")
                        .attr("content", Long.toString(budget.longValue()));
            }
            String surface = "compact".equals(model.get("chatSurface")) ? "compact" : "web";
            document.body().attr("data-chat-surface", surface);
            ExecutionMode executionMode = "compact".equals(surface) ? ExecutionMode.AUTO : configuredExecutionMode;
            if (executionMode != null) {
                document.select("#executionModeSelect option").forEach(option ->
                        option.attr("selected", executionMode.name().equals(option.val())));
            }
            if (!Boolean.TRUE.equals(model.get("chatDiagnosticsEnabled"))) {
                document.select("[data-admin-diagnostics]").remove();
            }
            if (Boolean.FALSE.equals(model.get("chatTraceDockShell"))) {
                document.select("[data-trace-dock]").remove();
            } else {
                document.select("[data-trace-dock]").attr("data-diagnostics-read",
                        Boolean.TRUE.equals(model.get("chatDiagnosticsReadAllowed")) ? "true" : "false");
            }
            if ("compact".equals(surface)) document.select(".conversation-sidebar").remove();
            String selected = currentModel(model);
            String selectedLabel = "chatgpt-oauth:gpt-6.2-sol".equals(selected)
                    ? "GPT-6.2 Sol · OAuth" : selected;
            document.select("[data-current-model], #modelStatus")
                    .forEach(element -> element.attr("data-model-id", selected).text(selectedLabel));
            renderModelSelect(document, model, selected);
            // No inert template expressions may survive the explicit projection.
            for (Element element : document.getAllElements()) {
                for (var attribute : new ArrayList<>(element.attributes().asList())) {
                    if (attribute.getKey().startsWith("th:") || attribute.getKey().equals("xmlns:th")) {
                        element.removeAttr(attribute.getKey());
                    }
                }
            }
            return renderCsrfMeta(document.outerHtml(), model, request);
        }

        private static void renderModelSelect(Document document, Map<String, ?> model, String selected) {
            Element select = document.getElementById("modelSelect");
            if (select != null) {
                select.empty();
                List<String> ids = modelIds(model.get("models"));
                if (ids.isEmpty()) ids.add(selected);
                for (String id : ids) {
                    Element option = select.appendElement("option").attr("value", id).text(id);
                    if (id.equals(selected)) option.attr("selected", "");
                }
            }
        }

        private static String renderModelSettingsHtml(String html, Map<String, ?> model, HttpServletRequest request) {
            Document document = Jsoup.parse(html);
            document.outputSettings().prettyPrint(false);
            String selected = stringValue(model.get("currentModel"));
            var choices = new LinkedHashSet<>(modelIds(model.get("oauthModels")));
            choices.addAll(modelIds(model.get("models")));
            Element select = document.getElementById("defaultModel");
            if (choices.isEmpty()) {
                select.appendElement("option").attr("disabled", "").text("No models available");
                document.select("button[type=submit]").attr("disabled", "");
            }
            for (String id : choices) {
                Element option = select.appendElement("option").attr("value", id).text(id);
                if (id.equals(selected)) option.attr("selected", "");
            }
            document.selectFirst("[data-active-model-text]").text(selected);
            document.selectFirst("[data-default-model-text]").text(stringValue(model.get("defaultModel")));
            document.selectFirst("[data-llm-provider-text]").text(stringValue(model.get("llmProvider")));
            document.selectFirst("[data-remote-model-selection-text]").text(
                    Boolean.TRUE.equals(model.get("allowRemoteModelSelection")) ? "enabled" : "disabled");
            String success = stringValue(model.get("successMessage"));
            String error = stringValue(model.get("errorMessage"));
            if (!success.isEmpty()) document.selectFirst(".alert-success").removeAttr("hidden").text(success);
            if (!error.isEmpty()) document.selectFirst(".alert-danger").removeAttr("hidden").text(error);
            return document.outerHtml().replace("<!-- CSRF_INPUT -->", csrfHiddenInput(model, request));
        }

        private static String renderLoginHtml(String html,
                                              Map<String, ?> model,
                                              HttpServletRequest request) {
            html = html.replace("    <!-- LOGIN_STATUS -->", loginStatusNotice(model));
            return html.replace("        <!-- CSRF_INPUT -->", csrfHiddenInput(model, request));
        }

        private static String loginStatusNotice(Map<String, ?> model) {
            String status = stringValue(model.get("loginStatus"));
            String message = switch (status) {
                case "invalid_credentials" -> "Sign-in failed.";
                case "signed_out" -> "Signed out.";
                default -> "Sign in to access operator surfaces.";
            };
            return "    <p class=\"notice\">" + message + "</p>";
        }

        private static String csrfHiddenInput(Map<String, ?> model, HttpServletRequest request) {
            CsrfToken csrf = csrfToken(model, request);
            if (csrf == null || stringValue(csrf.getParameterName()).isBlank() || stringValue(csrf.getToken()).isBlank()) {
                return "";
            }
            return "<input type=\"hidden\" name=\""
                    + HtmlUtils.htmlEscape(csrf.getParameterName())
                    + "\" value=\""
                    + HtmlUtils.htmlEscape(csrf.getToken())
                    + "\">";
        }

        private static CsrfToken csrfToken(Map<String, ?> model, HttpServletRequest request) {
            Object fromModel = model.get("_csrf");
            if (fromModel instanceof CsrfToken csrfToken) {
                return csrfToken;
            }
            Object fromRequest = request.getAttribute(CsrfToken.class.getName());
            if (fromRequest instanceof CsrfToken csrfToken) {
                return csrfToken;
            }
            Object fromRequestName = request.getAttribute("_csrf");
            return fromRequestName instanceof CsrfToken csrfToken ? csrfToken : null;
        }

        private static String renderCsrfMeta(
                String html,
                Map<String, ?> model,
                HttpServletRequest request) {
            CsrfToken csrf = csrfToken(model, request);
            String token = csrf == null ? "" : stringValue(csrf.getToken());
            String header = csrf == null ? "" : stringValue(csrf.getHeaderName());
            if (token.isBlank() || header.isBlank()) {
                html = html.replaceFirst("(?m)^\\s*<meta name=\"_csrf\"[^>]*>\\R?", "");
                return html.replaceFirst("(?m)^\\s*<meta name=\"_csrf_header\"[^>]*>\\R?", "");
            }
            html = html.replaceFirst("<meta name=\"_csrf\"[^>]*>",
                    Matcher.quoteReplacement("<meta name=\"_csrf\" content=\"" + HtmlUtils.htmlEscape(token) + "\">"));
            return html.replaceFirst("<meta name=\"_csrf_header\"[^>]*>",
                    Matcher.quoteReplacement("<meta name=\"_csrf_header\" content=\"" + HtmlUtils.htmlEscape(header) + "\">"));
        }

        private static String currentModel(Map<String, ?> model) {
            String currentModel = stringValue(model.get("currentModel"));
            return currentModel.isBlank() ? "gemma4:26b" : currentModel;
        }

        private static List<String> modelIds(Object source) {
            LinkedHashSet<String> out = new LinkedHashSet<>();
            if (source instanceof Iterable<?> iterable) {
                for (Object item : iterable) {
                    String modelId = modelId(item);
                    if (!modelId.isBlank()) {
                        out.add(modelId);
                    }
                }
            }
            return new ArrayList<>(out);
        }

        private static String modelId(Object item) {
            if (item instanceof ModelEntity model) {
                return stringValue(model.getModelId());
            }
            if (item instanceof CharSequence text) {
                return stringValue(text);
            }
            return "";
        }

        private static String stringValue(Object value) {
            return value == null ? "" : String.valueOf(value).trim();
        }
    }
}
