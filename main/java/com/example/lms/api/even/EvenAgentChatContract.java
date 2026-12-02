package com.example.lms.api.even;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Pure, deliberately partial text-only request/response projection.
 *
 * <p>This class is not an HTTP endpoint, authenticator, session mapper, JSON parser,
 * provider selector, or streaming implementation. Callers must independently preserve
 * those boundaries and certify semantic completion before projecting a response.
 * Limits count UTF-16 code units (String.length), not bytes or model tokens.</p>
 */
public final class EvenAgentChatContract {
    private static final int MAX_MESSAGES = 32;
    private static final int MAX_MESSAGE_CHARS = 8_000;
    private static final int MAX_TOTAL_CHARS = 24_000;
    private static final int MAX_RESPONSE_CHARS = 24_000;
    private static final Set<String> REQUEST_FIELDS = Set.of("model", "messages", "stream");
    private static final Set<String> MESSAGE_FIELDS = Set.of("role", "content");
    private static final Pattern AGENT_LABEL = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}");

    private EvenAgentChatContract() {}

    public enum CompletionState { COMPLETED, FAILED, PARTIAL, CANCELLED, OUTCOME_UNKNOWN }

    public enum Reason {
        INVALID_REQUEST, UNSUPPORTED_FIELD, INVALID_MODEL_LABEL, INVALID_MESSAGES,
        UNSUPPORTED_STREAM, UNSUPPORTED_ROLE, UNSUPPORTED_CONTENT, FINAL_USER_REQUIRED,
        MESSAGE_LIMIT_EXCEEDED, MESSAGE_TOO_LARGE, TOTAL_TEXT_TOO_LARGE,
        RESULT_NOT_COMPLETED, INVALID_RESPONSE_CONTENT, INVALID_USAGE, RESPONSE_TOO_LARGE, INVALID_RESPONSE_METADATA
    }

    /** Safe reason only: no submitted field name, content, label, or credential is echoed. */
    public static final class ContractException extends IllegalArgumentException {
        private static final long serialVersionUID = 1L;
        private final Reason reason;
        private ContractException(Reason reason) { super(reason.name()); this.reason=reason; }
        public Reason reason() { return reason; }
    }

    /** agentLabel is metadata only; dtoFields never includes model or authority fields. */
    public record RequestProjection(String agentLabel, String message, List<Map<String,String>> history) {
        public RequestProjection {
            history = history.stream().map(Map::copyOf).toList();
        }
        public Map<String,Object> dtoFields() { return Map.of("message", message, "history", history); }
    }

    /** Optional usage supplied by the caller, never estimated from characters or fabricated. */
    public record Usage(long promptTokens, long completionTokens, long totalTokens) {}
    /** Actual metadata supplied by the caller, not derived from the incoming agent label or a local clock. */
    public record ResponseMetadata(String id, long createdEpochSeconds, String modelUsed) {}

    public static RequestProjection toRequest(Map<String,?> request) {
        if (request == null) throw failure(Reason.INVALID_REQUEST);
        requireAllowedFields(request, REQUEST_FIELDS);
        String agentLabel = null;
        if (request.containsKey("model")) {
            Object value = request.get("model");
            if (!(value instanceof String label) || label.length() > 64 || !AGENT_LABEL.matcher(label).matches()) {
                throw failure(Reason.INVALID_MODEL_LABEL);
            }
            agentLabel = label;
        }
        if (request.containsKey("stream") && !Boolean.FALSE.equals(request.get("stream"))) {
            throw failure(Reason.UNSUPPORTED_STREAM);
        }
        if (!(request.get("messages") instanceof List<?> messages) || messages.isEmpty()) {
            throw failure(Reason.INVALID_MESSAGES);
        }
        if (messages.size() > MAX_MESSAGES) throw failure(Reason.MESSAGE_LIMIT_EXCEEDED);

        var history = new ArrayList<Map<String,String>>(messages.size()-1);
        String message = null;
        int totalChars = 0;
        for (int index=0; index<messages.size(); index++) {
            if (!(messages.get(index) instanceof Map<?,?> item)) throw failure(Reason.INVALID_MESSAGES);
            requireAllowedFields(item, MESSAGE_FIELDS);
            if (!item.containsKey("role") || !item.containsKey("content")) throw failure(Reason.INVALID_MESSAGES);
            if (!(item.get("role") instanceof String role) || !(role.equals("user") || role.equals("assistant"))) {
                throw failure(Reason.UNSUPPORTED_ROLE);
            }
            if (!(item.get("content") instanceof String content)) throw failure(Reason.UNSUPPORTED_CONTENT);
            if (content.length() > MAX_MESSAGE_CHARS) throw failure(Reason.MESSAGE_TOO_LARGE);
            totalChars += content.length();
            if (totalChars > MAX_TOTAL_CHARS) throw failure(Reason.TOTAL_TEXT_TOO_LARGE);
            if (content.isBlank()) throw failure(Reason.INVALID_MESSAGES);

            if (index == messages.size()-1) {
                if (!role.equals("user")) throw failure(Reason.FINAL_USER_REQUIRED);
                message = content;
            } else {
                history.add(Map.of("role", role, "content", content));
            }
        }
        return new RequestProjection(agentLabel, message, history);
    }

    /**
     * Only a caller-certified completed, nonblank answer is a stop success.
     * Required id, timestamp and actual model come only from the caller.
     * No metadata, usage, or partial-success claim is invented.
     */
    public static Map<String,Object> toResponse(CompletionState state, String content, Usage usage, ResponseMetadata metadata) {
        if (state != CompletionState.COMPLETED) throw failure(Reason.RESULT_NOT_COMPLETED);
        if (content == null) throw failure(Reason.INVALID_RESPONSE_CONTENT);
        if (content.length() > MAX_RESPONSE_CHARS) throw failure(Reason.RESPONSE_TOO_LARGE);
        if (content.isBlank()) throw failure(Reason.INVALID_RESPONSE_CONTENT);
        if (metadata == null || metadata.createdEpochSeconds() < 0
                || !validMetadataText(metadata.id()) || !validMetadataText(metadata.modelUsed())) {
            throw failure(Reason.INVALID_RESPONSE_METADATA);
        }

        var result = new LinkedHashMap<String,Object>();
        result.put("id", metadata.id());
        result.put("object", "chat.completion");
        result.put("created", metadata.createdEpochSeconds());
        result.put("model", metadata.modelUsed());
        result.put("choices", List.of(Map.of("index", 0, "message",
                Map.of("role", "assistant", "content", content), "finish_reason", "stop")));
        if (usage != null) {
            if (usage.promptTokens() < 0 || usage.completionTokens() < 0 || usage.totalTokens() < 0) {
                throw failure(Reason.INVALID_USAGE);
            }
            try {
                if (Math.addExact(usage.promptTokens(), usage.completionTokens()) != usage.totalTokens()) {
                    throw failure(Reason.INVALID_USAGE);
                }
            } catch (ArithmeticException overflow) {
                throw failure(Reason.INVALID_USAGE);
            }
            result.put("usage", Map.of("prompt_tokens", usage.promptTokens(),
                    "completion_tokens", usage.completionTokens(), "total_tokens", usage.totalTokens()));
        }
        return Map.copyOf(result);
    }

    private static void requireAllowedFields(Map<?,?> input, Set<String> allowed) {
        if (input.size() > allowed.size()) throw failure(Reason.UNSUPPORTED_FIELD);
        for (Object key : input.keySet()) {
            if (!(key instanceof String field) || !allowed.contains(field)) throw failure(Reason.UNSUPPORTED_FIELD);
        }
    }

    private static boolean validMetadataText(String value) {
        return value != null && value.length() <= 128 && !value.isBlank()
                && value.codePoints().noneMatch(Character::isISOControl);
    }

    private static ContractException failure(Reason reason) { return new ContractException(reason); }
}
