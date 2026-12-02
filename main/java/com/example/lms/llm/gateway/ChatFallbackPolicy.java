package com.example.lms.llm.gateway;

import dev.langchain4j.exception.HttpException;
import org.springframework.web.reactive.function.client.WebClientResponseException;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * P1 chat provider-failover policy for the {@code chat_fallback} block in
 * configs/api-routing.yaml (order openai -> gemini -> ollama_3090).
 * Pure decisions only: the executor stays {@link FallbackAwareChatModel}.
 */
public final class ChatFallbackPolicy {

    /** Kill switch env/property: unset or any non-false value => enabled. */
    public static final String ENABLED_ENV = "AWX_CHAT_FALLBACK_ENABLED";
    public static final String ENABLED_PROP = "awx.chat-fallback.enabled";
    /** 429 same-route retry honors Retry-After but never waits past this cap. */
    public static final long RATE_LIMIT_BACKOFF_CAP_MS = 5_000L;
    /** Used when the provider omits Retry-After. */
    public static final long RATE_LIMIT_BACKOFF_DEFAULT_MS = 250L;
    private static final int MAX_CAUSE_DEPTH = 20;

    private ChatFallbackPolicy() {
    }

    /** Kill switch parse: blank/unset means on; explicit 0/false/off/no turns it off. */
    public static boolean enabled(String raw) {
        if (raw == null || raw.isBlank()) {
            return true;
        }
        return !Set.of("0", "false", "no", "off").contains(raw.trim().toLowerCase(Locale.ROOT));
    }

    /** Per-class same-route retry budget: 401/403 and 404 never retry the same route. */
    public static int sameRouteRetries(LlmFailureClass failureClass) {
        return failureClass == LlmFailureClass.RATE_LIMIT_COOLDOWN ? 1 : 0;
    }

    /** Failure classes that must block the route instead of failing over. */
    public static boolean routeBlockingForFallback(LlmFailureClass failureClass) {
        return failureClass == LlmFailureClass.EMBEDDING_DIM_MISMATCH
                || failureClass == LlmFailureClass.DISABLED
                || failureClass == LlmFailureClass.CONTEXT_TOO_SMALL
                || failureClass == LlmFailureClass.BAD_REQUEST;
    }

    /** Normalize local aliases to the configured ollama_3090 tail. */
    public static String normalizeProvider(String provider) {
        if (provider == null) {
            return "";
        }
        String p = provider.trim().toLowerCase(Locale.ROOT);
        if (Set.of("local", "ollama", "ollama-local", "ollama_3090", "ollama_local", "").contains(p)) {
            return "ollama_3090";
        }
        return p;
    }

    static int providerRank(String provider, List<String> order) {
        if (order == null || order.isEmpty()) {
            return 0;
        }
        String normalized = normalizeProvider(provider);
        for (int i = 0; i < order.size(); i++) {
            if (normalizeProvider(order.get(i)).equals(normalized)) {
                return i;
            }
        }
        return Integer.MAX_VALUE;
    }

    /** A transition is allowed only strictly forward along the configured order. */
    public static boolean transitionAllowed(String fromProvider, String toProvider, List<String> order) {
        if (com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(null, toProvider, null)) return false;
        if (order == null || order.isEmpty()) {
            return true;
        }
        return providerRank(toProvider, order) > providerRank(fromProvider, order);
    }

    /** Deepest HTTP status in the cause chain; -1 when absent. */
    public static int httpStatusOf(Throwable failure) {
        Throwable current = failure;
        int depth = 0;
        while (current != null && depth++ < MAX_CAUSE_DEPTH) {
            if (current instanceof HttpException http) {
                return http.statusCode();
            }
            if (current instanceof WebClientResponseException web) {
                return web.getStatusCode().value();
            }
            Throwable next = current.getCause();
            if (next == current) {
                break;
            }
            current = next;
        }
        return -1;
    }

    /** Retry-After header honored up to capMs; default when absent. */
    public static long retryAfterDelayMs(Throwable failure, long capMs) {
        long cap = capMs > 0 ? capMs : RATE_LIMIT_BACKOFF_CAP_MS;
        long delay = RATE_LIMIT_BACKOFF_DEFAULT_MS;
        Throwable current = failure;
        int depth = 0;
        while (current != null && depth++ < MAX_CAUSE_DEPTH) {
            if (current instanceof LlmGatewayException gateway && gateway.retryAfterMs() >= 0) {
                return Math.min(gateway.retryAfterMs(), cap);
            }
            if (current instanceof WebClientResponseException web && web.getHeaders() != null) {
                String header = web.getHeaders().getFirst("Retry-After");
                var parsed = RetryAfterParser.parse(header);
                if (parsed.isPresent()) {
                    var cooldown = parsed.get();
                    delay = cooldown.compareTo(java.time.Duration.ofMillis(Long.MAX_VALUE)) > 0
                            ? Long.MAX_VALUE : Math.max(0L, cooldown.toMillis());
                    break;
                }
            }
            Throwable next = current.getCause();
            if (next == current) {
                break;
            }
            current = next;
        }
        return Math.min(delay, cap);
    }

    /** Order list from the parsed chat_fallback map; empty when absent. */
    public static List<String> orderFrom(Map<String, Object> chatFallback) {
        if (chatFallback == null) {
            return List.of();
        }
        Object order = chatFallback.get("order");
        if (order instanceof List<?> list) {
            return list.stream().map(String::valueOf).toList();
        }
        return List.of();
    }
}
