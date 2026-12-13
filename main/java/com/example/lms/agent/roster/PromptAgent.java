package com.example.lms.agent.roster;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.client.HttpStatusCodeException;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/** Runs configured prompts through ChatService and its existing prompt builder and provider guards. */
final class PromptAgent implements ProductAgent {
    private static final Logger log = LoggerFactory.getLogger(PromptAgent.class);
    private final ProductAgentsProperties.Entry definition;
    private final Supplier<ChatService> chatService;

    PromptAgent(ProductAgentsProperties.Entry definition, Supplier<ChatService> chatService) {
        this.definition = definition;
        this.chatService = chatService;
    }

    @Override public String id() { return definition.id(); }
    @Override public boolean available() { return chatService.get() != null; }

    @Override public AgentResult run(AgentRequest request) {
        long started = System.nanoTime();
        long deadline = started + request.budget().toNanos();
        var service = chatService.get();
        if (service == null) return AgentResult.failed(id(), "chat_service_unavailable", 0);
        for (String model : definition.modelChain()) {
            if (Thread.currentThread().isInterrupted() || System.nanoTime() >= deadline) {
                return AgentResult.failed(id(), "agent_timeout", elapsed(started));
            }
            try {
                log.info("[AWX][api-spend] agent={} requestedModel={} attempt=1", id(), model);
                var dto = ChatRequestDto.builder().message(request.message()).systemPrompt(definition.systemPrompt())
                        .history(request.history().stream().map(h -> new ChatRequestDto.Message(
                                h.getOrDefault("role", "user"), h.getOrDefault("content", ""))).toList())
                        .model(model).strictModelSelection(true).memoryMode("ephemeral")
                        .useWebSearch(false).useRag(false).maxTokens(1024).build();
                if (request.ownerHash() != null) {
                    dto.bindVerifiedRequestOwner(new AttachmentOwnerIdentity(request.ownerHash()));
                }
                var result = service.continueChat(dto);
                if (result == null || result.content() == null || result.content().isBlank()) continue;
                var citations = result.evidence().stream().filter(PromptAgent::isHttpUrl)
                        .sorted().map(url -> new Citation(url, url, id())).toList();
                return new AgentResult(id(), "OK", result.content(), citations, provider(result.modelUsed()),
                        result.modelUsed(), elapsed(started), null, Map.of("requestedModel", model));
            } catch (RuntimeException failure) {
                String reason = failureReason(failure);
                log.warn("[AWX][agents] id={} status=FAILED reasonCode={}", id(), reason);
                // Provider authorization and rate limits terminate this chain without another attempt.
                if (reason.startsWith("provider_http_")) return AgentResult.failed(id(), reason, elapsed(started));
            }
        }
        return AgentResult.failed(id(), "model_chain_exhausted", elapsed(started));
    }

    static String failureReason(Throwable failure) {
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 12; depth++, current = current.getCause()) {
            if (current instanceof HttpStatusCodeException http) {
                int status = http.getStatusCode().value();
                if (status == 401 || status == 403 || status == 429) return "provider_http_" + status;
            }
            String message = current.getMessage();
            if (message != null) {
                var match = java.util.regex.Pattern.compile("(?<![0-9])(401|403|429)(?![0-9])").matcher(message);
                if (match.find()) return "provider_http_" + match.group(1);
            }
            if (current.getCause() == current) break;
        }
        return "provider_error";
    }

    static String provider(String model) {
        if (model == null) return null;
        int delimiter = model.indexOf(':');
        if (delimiter < 0) delimiter = model.indexOf('/');
        return delimiter > 0 ? model.substring(0, delimiter) : null;
    }

    static boolean isHttpUrl(String value) {
        return value != null && (value.startsWith("https://") || value.startsWith("http://"));
    }

    private static long elapsed(long started) {
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started);
    }
}
