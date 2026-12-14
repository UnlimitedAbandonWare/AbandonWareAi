package com.example.lms.search.provider;

import com.example.lms.service.guard.PIISanitizer;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HtmlTextUtil;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonToken;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.net.URI;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Reads the CLI's native tool events. The model's final text is never web evidence. */
final class CodexWebSearchEvents {
    private static final ObjectMapper WIRE = new ObjectMapper()
            .enable(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final ObjectMapper JSON = WIRE.copy().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION);
    private static final Set<String> NON_SEARCH_ITEMS = Set.of("command_execution", "file_change",
            "mcp_tool_call", "dynamic_tool_call", "collab_tool_call", "image_generation");

    private CodexWebSearchEvents() {}

    static Result parse(String output, int limit) {
        var sources = new LinkedHashMap<String, String>();
        var completed = new HashSet<String>();
        var lookupHashes = new HashSet<String>();
        String executedQuery = "";
        String summary = "";
        JsonNode usage = null;
        boolean started = false;
        try {
            for (String line : output.split("\\R")) {
                if (line.isBlank()) continue;
                JsonNode event = readEvent(line);
                if (!event.isObject() || usage != null) return Result.empty("invalid_events");
                String type = event.path("type").asText();
                JsonNode item = event.path("item");
                String itemType = item.path("type").asText();
                if (NON_SEARCH_ITEMS.contains(itemType)) return Result.empty("unexpected_tool");
                if ("turn.failed".equals(type) || "error".equals(type)) return Result.empty("provider_error");
                if ("turn.started".equals(type)) {
                    if (started) return Result.empty("invalid_events");
                    started = true;
                } else if (started && "turn.completed".equals(type)) {
                    usage = event.path("usage");
                } else if (started && "item.completed".equals(type)) {
                    if ("agent_message".equals(itemType)) summary = clean(item.path("text").asText(), 1_000);
                    if ("web_search".equals(itemType) && item.path("id").isTextual()
                            && !item.path("id").asText().isBlank() && completed.add(item.path("id").asText())) {
                        String lookup = item.path("query").textValue();
                        if (lookup != null && !lookup.isBlank()) {
                            if (executedQuery.isBlank()) executedQuery = lookup;
                            lookupHashes.add(SelfAskSearchBudget.queryHash(lookup));
                        }
                        addSources(item.path("results"), sources, limit);
                    }
                }
            }
        } catch (IOException invalid) {
            return Result.empty("invalid_events");
        }
        if (usage == null) return Result.empty("incomplete_turn");
        String outcome = completed.isEmpty() ? "no_search_event" : sources.isEmpty() ? "no_evidence" : "ok";
        return new Result(List.copyOf(sources.values()), completed.size(), outcome, summary,
                executedQuery.isBlank() ? null : SafeRedactor.hashValue(executedQuery), executedQuery.length(),
                tokenCount(usage.path("input_tokens")), tokenCount(usage.path("output_tokens")),
                tokenCount(usage.path("cached_input_tokens")), Set.copyOf(lookupHashes));
    }

    private static JsonNode readEvent(String line) throws IOException {
        try {
            return JSON.readTree(line);
        } catch (com.fasterxml.jackson.core.JsonParseException invalid) {
            // Codex CLI 0.163 flattens the runtime web tool ID beside the exec item ID.
            if (!"Duplicate field 'id'".equals(invalid.getOriginalMessage()) || !onlyNativeIdIsRepeated(line))
                throw invalid;
            JsonNode event = WIRE.readTree(line);
            if (!"web_search".equals(event.path("item").path("type").asText())) throw invalid;
            return event;
        }
    }

    private static boolean onlyNativeIdIsRepeated(String line) throws IOException {
        var objects = new ArrayDeque<Set<String>>();
        boolean duplicateId = false;
        try (JsonParser parser = WIRE.createParser(line)) {
            for (JsonToken token; (token = parser.nextToken()) != null;) {
                if (token == JsonToken.START_OBJECT) objects.push(new HashSet<>());
                else if (token == JsonToken.END_OBJECT) objects.pop();
                else if (token == JsonToken.FIELD_NAME && !objects.peek().add(parser.currentName())) {
                    if (duplicateId || !"/item/id".equals(parser.getParsingContext().pathAsPointer().toString())
                            || parser.nextToken() != JsonToken.VALUE_STRING || parser.getText().isBlank()) return false;
                    duplicateId = true;
                }
            }
        }
        return duplicateId;
    }

    private static void addSources(JsonNode rows, LinkedHashMap<String, String> sources, int limit) {
        if (!rows.isArray()) return;
        for (JsonNode row : rows) {
            if (!"text_result".equals(row.path("type").asText())) continue;
            String url = RagEvidenceAttributionService.sanitizePublicUrl(row.path("url").asText(""));
            String snippet = clean(row.path("snippet").asText(""), 560);
            if (snippet.isBlank() || !isPublicLocator(url)) continue;
            String key = UrlCanonicalKey.of(url);
            if (!key.startsWith("url:")) continue;
            String title = clean(row.path("title").asText(""), 160);
            String prefix = title.isBlank() ? "" : "Title: " + title + "\n";
            String incoming = prefix + snippet + "\nURL: " + url;
            if (sources.containsKey(key)) {
                reconcileSource(sources, key, incoming, limit);
            } else if (sources.size() < limit) {
                sources.put(key, incoming);
            }
        }
    }

    private static void reconcileSource(LinkedHashMap<String, String> sources, String key, String incoming, int limit) {
        var decision = SameUrlEvidenceReconciler.compareSameUrl(sources.get(key), incoming, true, false, "");
        switch (decision.relation()) {
            case EXACT_DUPLICATE, PARAPHRASE_DUPLICATE, VERIFIED_UPDATE -> sources.put(key, decision.winnerSnippet());
            case COMPLEMENTARY, CONFLICT_UNRESOLVED -> {
                if (sources.size() < limit) {
                    String category = decision.conflictDetected() ? "#conflict:" : "#complementary:";
                    sources.putIfAbsent(key + category + SameUrlEvidenceReconciler.contentVersionHash(incoming), incoming);
                }
            }
            case OLDER_REJECTED -> {
            }
        }
    }

    private static boolean isPublicLocator(String value) {
        if (value == null || PIISanitizer.containsPrivateData(value)) return false;
        try {
            URI uri = URI.create(value);
            String scheme = uri.getScheme();
            if ((!"https".equalsIgnoreCase(scheme) && !"http".equalsIgnoreCase(scheme))
                    || uri.getRawUserInfo() != null || uri.getHost() == null) return false;
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            int port = uri.getPort();
            return (port == -1 || ("https".equalsIgnoreCase(scheme) ? port == 443 : port == 80))
                    && host.matches("[a-z0-9.-]+\\.[a-z][a-z0-9-]+")
                    && !host.matches(".*\\.(?:localhost|local|internal|lan|test|invalid|example)")
                    && !PIISanitizer.containsPrivateData(uri.getPath());
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    private static Integer tokenCount(JsonNode value) {
        return value.isIntegralNumber() && value.canConvertToInt() && value.intValue() >= 0
                ? value.intValue() : null;
    }

    private static String clean(String value, int limit) {
        String cleaned = HtmlTextUtil.stripAndCollapse(value).replaceAll("[\\p{Cntrl}\\s]+", " ").strip();
        return cleaned.substring(0, Math.min(limit, cleaned.length()));
    }

    record Result(List<String> snippets, int completedCount, String outcome, String summary, String queryHash,
            int queryLength, Integer inputTokens, Integer outputTokens, Integer cachedInputTokens,
            Set<String> lookupHashes) {
        Result(List<String> snippets, int completedCount, String outcome, String summary, String queryHash,
                int queryLength, Integer inputTokens, Integer outputTokens, Integer cachedInputTokens) {
            this(snippets, completedCount, outcome, summary, queryHash, queryLength, inputTokens, outputTokens,
                    cachedInputTokens, Set.of());
        }

        static Result empty(String outcome) {
            return new Result(List.of(), 0, outcome, "", null, 0, null, null, null);
        }

        @Override public String toString() {
            return "CodexWebSearchResult[" + outcome + ", completed=" + completedCount + "]";
        }
    }
}
