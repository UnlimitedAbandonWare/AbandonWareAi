package com.example.lms.service.verification;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/** Strict JSON replies for the existing API judges, with raw labels for legacy delegates. */
public final class VerifierJsonReply {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);

    private VerifierJsonReply() {}

    public static JsonNode object(String raw) {
        if (raw == null) return null;
        try {
            JsonNode node = JSON.readTree(raw);
            return node != null && node.isObject() ? node : null;
        } catch (JsonProcessingException malformed) {
            return null;
        }
    }

    public static JsonNode singleField(JsonNode object, String field) {
        return object != null && object.isObject() && object.size() == 1 ? object.get(field) : null;
    }

    public static String textOrLegacy(String raw, String field) {
        if (raw == null || !raw.stripLeading().startsWith("{")) return raw;
        JsonNode value = singleField(object(raw), field);
        return value != null && value.isTextual() ? value.textValue() : null;
    }
}
