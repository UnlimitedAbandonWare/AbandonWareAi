package com.example.lms.rulebreaker;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;
import org.springframework.web.util.HtmlUtils;
import org.springframework.web.util.WebUtils;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

@Controller
@RequestMapping("/admin/rule-breaker")
@ConditionalOnProperty(name = "awx.rule-breaker.console.enabled", havingValue = "true")
class RuleBreakerConsoleController {
    private static final String RUNS = RuleBreakerConsoleController.class.getName() + ".runs";
    private static final String CHAT_SCOPE = RuleBreakerConsoleController.class.getName() + ".chat";
    private static final String RUN_ID = "rb-[a-z0-9]+-[a-z0-9]{6}";
    private static final ClassPathResource PAGE = new ClassPathResource("templates/rule-breaker.html");
    private static final List<String> PROXY_HEADERS = List.of("Forwarded", "X-Forwarded-For", "X-Forwarded-Host",
            "X-Forwarded-Proto", "X-Forwarded-Port", "X-Forwarded-Prefix", "X-Real-IP");
    private final RuleBreakerClient client;
    private final String owner;
    private final boolean loopbackBinding;
    private final String workspace;
    private final String testCommand;

    RuleBreakerConsoleController(RuleBreakerClient client,
                                 @Value("${awx.rule-breaker.console.owner:}") String owner,
                                 @Value("${server.address:}") String bindAddress,
                                 @Value("${server.forward-headers-strategy:}") String forwardHeaders,
                                 @Value("${awx.rule-breaker.console.workspace:}") String workspace,
                                 @Value("${awx.rule-breaker.console.test-command:}") String testCommand) {
        this.client = client;
        this.owner = owner;
        this.loopbackBinding = "127.0.0.1".equals(bindAddress) && "none".equalsIgnoreCase(forwardHeaders);
        this.workspace = workspace;
        this.testCommand = testCommand;
    }

    @GetMapping(produces = MediaType.TEXT_HTML_VALUE)
    ResponseEntity<String> page(HttpServletRequest request, @RequestAttribute("_csrf") CsrfToken csrf) throws IOException {
        var session = requireOwner(request);
        String chatScope;
        synchronized (WebUtils.getSessionMutex(session)) {
            if (session.getAttribute(CHAT_SCOPE) == null) {
                session.setAttribute(CHAT_SCOPE, UUID.randomUUID().toString());
            }
            chatScope = session.getAttribute(CHAT_SCOPE).toString();
        }
        String html = PAGE.getContentAsString(StandardCharsets.UTF_8)
                .replace("__RB_CSRF_TOKEN__", HtmlUtils.htmlEscape(csrf.getToken()))
                .replace("__RB_CSRF_HEADER__", HtmlUtils.htmlEscape(csrf.getHeaderName()))
                .replace("__RB_CHAT_SCOPE__", chatScope)
                .replace("__RB_CONTEXT_PATH__", HtmlUtils.htmlEscape(request.getContextPath()));
        return ResponseEntity.ok().contentType(new MediaType("text", "html", StandardCharsets.UTF_8))
                .header("Cache-Control", "no-store").body(html);
    }

    @GetMapping("/api/status")
    @ResponseBody
    Map<String, Object> status(HttpServletRequest request) {
        requireOwner(request);
        var status = new LinkedHashMap<String, Object>();
        status.put("ready", false);
        status.put("live", liveAvailable());
        try {
            var health = client.engine("/health");
            status.put("ready", health.path("ready").asBoolean());
            status.put("positiveReady", health.path("positiveReady").asBoolean());
            status.put("neutralReady", health.path("neutralReady").asBoolean());
            for (String key : List.of("negativeReady", "counterexampleReady", "reverseReady", "causalReady",
                    "alternativeReady", "crossVerifyReady", "synthesisReady")) {
                if (health.has(key)) status.put(key, health.path(key).asBoolean());
            }
            var agents = client.engine("/config").path("agents");
            var branches = new LinkedHashMap<String, Object>();
            for (String role : List.of("positive", "neutral", "negative", "counterexample", "reverse", "causal",
                    "alternative", "cross_verify", "synthesis")) {
                String model = agents.path(role).path("model").asText();
                if (!model.isBlank() || Set.of("positive", "neutral", "negative").contains(role)) {
                    branches.put(role, model);
                }
            }
            status.put("branches", branches);
        } catch (IOException e) {
            status.put("engineProblem", reason(e));
        }
        try {
            status.put("models", client.models());
        } catch (IOException e) {
            status.put("models", List.of());
            status.put("modelProblem", reason(e));
        }
        return status;
    }

    @PostMapping(value = "/api/runs", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseBody
    ResponseEntity<Start> submit(HttpServletRequest request, @RequestBody RunInput input) {
        var session = requireOwner(request);
        var task = task(input);
        try {
            if (!client.engine("/health").path("ready").asBoolean()) {
                throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "engine_not_ready");
            }
            var result = client.submit(task);
            String id = result.path("runId").asText();
            if (!id.matches(RUN_ID)) {
                throw new IOException("Rule Breaker did not acknowledge a run ID");
            }
            synchronized (WebUtils.getSessionMutex(session)) {
                var runs = new ArrayList<>(history(session));
                runs.add(0, id);
                session.setAttribute(RUNS, List.copyOf(runs.subList(0, Math.min(runs.size(), 30))));
            }
            return ResponseEntity.accepted().body(new Start(id, result.path("status").asText()));
        } catch (IOException e) {
            throw upstream(e);
        }
    }

    @GetMapping("/api/runs")
    @ResponseBody
    List<String> history(HttpServletRequest request) {
        return history(requireOwner(request));
    }

    @GetMapping("/api/runs/{id}")
    @ResponseBody
    RuleBreakerRunView run(HttpServletRequest request, @PathVariable("id") String id) {
        requireRun(request, id);
        try {
            return readRun(id);
        } catch (IOException e) {
            throw upstream(e);
        }
    }

    @GetMapping(value = "/api/runs/{id}/events", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    ResponseEntity<StreamingResponseBody> runEvents(HttpServletRequest request, @PathVariable("id") String id) {
        requireRun(request, id);
        return stream(output -> streamRun(id, output));
    }

    @PostMapping(value = "/api/chat", consumes = MediaType.APPLICATION_JSON_VALUE,
            produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    ResponseEntity<StreamingResponseBody> chat(HttpServletRequest request, @RequestBody ChatInput input) {
        requireOwner(request);
        validateChat(input);
        try {
            if (!client.models().contains(input.model())) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "model_unavailable");
            }
        } catch (IOException e) {
            throw upstream(e);
        }
        return stream(output -> client.streamChat(input.model(), input.messages(), output));
    }

    private Map<String, Object> task(RunInput input) {
        if (input == null || input.goal() == null || input.goal().isBlank() || input.goal().length() > 8_000
                || (input.context() != null && input.context().length() > 8_000)
                || input.iterations() < 1 || input.iterations() > 6
                || !Set.of("dry", "live").contains(input.mode() == null ? "" : input.mode())
                || !Set.of("local", "auto").contains(input.verification() == null ? "" : input.verification())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "invalid_run");
        }
        var body = new LinkedHashMap<String, Object>();
        body.put("goal", input.goal().strip());
        body.put("context", input.context() == null ? "" : input.context().strip());
        body.put("mode", input.mode());
        body.put("maxIterations", input.iterations());
        body.put("negativeProvider", input.verification());
        body.put("source", "api");
        if ("live".equals(input.mode())) {
            if (!liveAvailable()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "live_workspace_unconfigured");
            }
            body.put("workdir", workspace);
            body.put("testCommand", testCommand);
        }
        return body;
    }

    private boolean liveAvailable() {
        if (workspace.isBlank() || testCommand.isBlank()) return false;
        var path = Path.of(workspace);
        return path.isAbsolute() && Files.isDirectory(path);
    }

    private void streamRun(String id, OutputStream output) throws IOException {
        long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(12);
        RuleBreakerRunView previous = null;
        while (System.nanoTime() < until) {
            RuleBreakerRunView current;
            try {
                current = readRun(id);
            } catch (IOException e) {
                client.event(output, "problem", reason(e));
                return;
            }
            if (!current.equals(previous)) {
                client.event(output, "run", current);
                previous = current;
            } else {
                output.write(new byte[] {':', '\n', '\n'});
                output.flush();
            }
            if (current.finished()) return;
            try {
                Thread.sleep(1_500);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    private RuleBreakerRunView readRun(String id) throws IOException {
        var raw = client.engine("/runs/" + id);
        if (raw == null || !raw.isObject() || !raw.path("runId").isTextual() || !id.equals(raw.path("runId").textValue())) {
            throw new IOException("Mismatched Rule Breaker run ID");
        }
        return RuleBreakerRunView.from(raw);
    }

    private static void validateChat(ChatInput input) {
        if (input == null || input.model() == null || !input.model().matches(RuleBreakerClient.MODEL_NAME)
                || input.messages() == null || input.messages().isEmpty() || input.messages().size() > 12) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "invalid_chat");
        }
        int size = 0;
        for (int i = 0; i < input.messages().size(); i++) {
            var message = input.messages().get(i);
            String expected = i % 2 == 0 ? "user" : "assistant";
            if (message == null || !expected.equals(message.role()) || message.content() == null
                    || message.content().isBlank() || message.content().length() > 8_000) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "invalid_chat_message");
            }
            size += message.content().length();
        }
        if (size > 16_000 || input.messages().size() % 2 == 0) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "invalid_chat_history");
        }
    }

    private HttpSession requireOwner(HttpServletRequest request) {
        return requireOwner(request, owner, loopbackBinding);
    }

    static HttpSession requireOwner(HttpServletRequest request, String owner, boolean loopbackBinding) {
        String host = "127.0.0.1:" + request.getLocalPort();
        if (!loopbackBinding || owner.isBlank() || !"127.0.0.1".equals(request.getRemoteAddr())
                || !host.equals(request.getHeader("Host"))
                || PROXY_HEADERS.stream().anyMatch(name -> request.getHeader(name) != null)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
        if ("POST".equals(request.getMethod()) && !("http://" + host).equals(request.getHeader("Origin"))) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "origin_denied");
        }
        var session = request.getSession(false);
        if (session != null && session.getAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY)
                instanceof SecurityContext context) {
            var auth = context.getAuthentication();
            if (auth != null && auth.isAuthenticated() && auth.getPrincipal() instanceof UserDetails
                    && owner.equals(auth.getName()) && !Set.of("admin-token", "proto-open").contains(auth.getName())
                    && auth.getAuthorities().stream().anyMatch(role -> "ROLE_ADMIN".equals(role.getAuthority()))) {
                return session;
            }
        }
        throw new ResponseStatusException(HttpStatus.FORBIDDEN, "owner_login_required");
    }

    private void requireRun(HttpServletRequest request, String id) {
        var session = requireOwner(request);
        if (!id.matches(RUN_ID) || !history(session).contains(id)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
    }

    private static List<String> history(HttpSession session) {
        if (session.getAttribute(RUNS) instanceof List<?> entries) {
            return entries.stream().filter(String.class::isInstance).map(String.class::cast).toList();
        }
        return List.of();
    }

    private static ResponseEntity<StreamingResponseBody> stream(StreamingResponseBody body) {
        return ResponseEntity.ok().contentType(MediaType.TEXT_EVENT_STREAM).header("X-Accel-Buffering", "no")
                .header("Cache-Control", "no-store").body(body);
    }

    private static ResponseStatusException upstream(IOException e) {
        HttpStatus status = HttpStatus.BAD_GATEWAY;
        if (e instanceof RuleBreakerClient.UpstreamFailure failure) {
            status = switch (failure.status()) {
                case 401 -> HttpStatus.UNAUTHORIZED;
                case 403 -> HttpStatus.FORBIDDEN;
                case 404 -> HttpStatus.NOT_FOUND;
                case 429 -> HttpStatus.TOO_MANY_REQUESTS;
                default -> HttpStatus.BAD_GATEWAY;
            };
        }
        return new ResponseStatusException(status, reason(e));
    }

    private static String reason(IOException e) {
        return e instanceof RuleBreakerClient.UpstreamFailure failure ? failure.reason() : "upstream_unavailable";
    }

    record RunInput(String goal, String context, String mode, int iterations, String verification) {}
    record Start(String runId, String status) {}
    record ChatInput(String model, List<Message> messages) {}
    record Message(String role, String content) {}
}
