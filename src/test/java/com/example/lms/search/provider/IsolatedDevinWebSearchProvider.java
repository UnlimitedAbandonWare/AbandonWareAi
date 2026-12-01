package com.example.lms.search.provider;

import com.example.lms.service.NaverSearchService.SearchResult;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.util.HtmlTextUtil;
import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.net.URI;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/** Test-source-only adapter for one completed, operator-owned Devin CLI export. */
final class IsolatedDevinWebSearchProvider implements WebSearchProvider {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final String SEARCH_HEADER = "# Web Search Results for ";
    private static final String FETCH_HEADER = "# Web Content from ";
    private static final int MAX_RESULTS = 8;

    private final ChatRunExecutionContext owner;
    private final String query;
    private final Evidence evidence;

    IsolatedDevinWebSearchProvider(ChatRunExecutionContext owner, String query, Evidence evidence) {
        this.owner = owner;
        this.query = query;
        this.evidence = evidence;
    }

    @Override public List<String> search(String input, int topK) {
        return searchWithTrace(input, topK).snippets();
    }

    @Override public SearchResult searchWithTrace(String input, int topK) {
        List<String> snippets = isEnabled() && query.equals(input) && topK > 0
                ? evidence.snippets.stream().limit(topK).toList() : List.of();
        return new SearchResult(snippets, null);
    }

    @Override public boolean isEnabled() {
        return owner != null && ChatRunExecutionContext.current() == owner && !evidence.snippets.isEmpty();
    }

    @Override public String getName() {
        return "devin-isolated";
    }

    static Evidence parse(byte[] export, String sessionId, String prompt, Set<String> allowedHosts) throws IOException {
        if (export.length > 512_000 || sessionId.isBlank() || prompt.isBlank()) throw invalid();
        JsonNode root = JSON.readTree(export);
        if (root == null || !root.isObject()) throw invalid();
        JsonNode steps = root.path("steps");
        if (!"ATIF-v1.7".equals(root.path("schema_version").asText())
                || !sessionId.equals(root.path("session_id").asText()) || !steps.isArray() || steps.isEmpty()
                || root.path("final_metrics").path("total_steps").asInt(-1) != steps.size()) throw invalid();

        Map<String, String> snippets = new LinkedHashMap<>();
        Set<String> fetched = new HashSet<>();
        Set<String> seenCalls = new HashSet<>();
        int searches = 0;
        boolean userSeen = false;
        for (int index = 0; index < steps.size(); index++) {
            JsonNode step = steps.get(index);
            String source = step.path("source").asText();
            JsonNode calls = step.path("tool_calls");
            JsonNode results = step.path("observation").path("results");
            if (step.path("step_id").asInt(-1) != index + 1 || calls.size() != results.size()
                    || (!calls.isMissingNode() && !calls.isArray())
                    || (!results.isMissingNode() && !results.isArray())) throw invalid();
            if ("user".equals(source)) {
                if (userSeen || !prompt.equals(step.path("message").asText())) throw invalid();
                userSeen = true;
            }
            if (!calls.isEmpty() && (!userSeen || !"agent".equals(source))) throw invalid();
            for (JsonNode call : calls) {
                String id = call.path("tool_call_id").asText();
                if (id.isBlank() || !seenCalls.add(id)) throw invalid();
                String content = observation(results, id);
                switch (call.path("function_name").asText()) {
                    case "web_search" -> {
                        JsonNode query = call.path("arguments").path("query");
                        if (!query.isTextual() || query.textValue().isBlank()) throw invalid();
                        if (content.startsWith(SEARCH_HEADER)) {
                            searches++;
                            addSearchResults(snippets, content, allowedHosts);
                        }
                    }
                    case "webfetch" -> {
                        String url = safeUrl(call.path("arguments").path("url").asText(), allowedHosts);
                        var lines = content.lines().toList();
                        if (url != null && snippets.containsKey(url) && lines.size() > 1
                                && lines.get(0).equals(FETCH_HEADER + url)
                                && lines.stream().skip(1).anyMatch(line -> !line.isBlank())) fetched.add(url);
                    }
                    default -> throw invalid();
                }
            }
        }
        JsonNode last = steps.get(steps.size() - 1);
        if (!userSeen || !"agent".equals(last.path("source").asText()) || !last.path("tool_calls").isEmpty()
                || last.path("message").asText().isBlank()) throw invalid();
        return new Evidence(List.copyOf(snippets.values()), Set.copyOf(fetched), searches);
    }

    private static String observation(JsonNode results, String id) throws IOException {
        String content = null;
        for (JsonNode row : results) {
            if (!id.equals(row.path("source_call_id").asText())) continue;
            if (content != null || !row.path("content").isTextual()) throw invalid();
            content = row.path("content").textValue();
        }
        if (content == null) throw invalid();
        return content;
    }

    private static void addSearchResults(Map<String, String> snippets, String content, Set<String> allowedHosts) {
        var lines = content.lines().toList();
        for (int i = 1; i + 2 < lines.size() && snippets.size() < MAX_RESULTS; i++) {
            if (!lines.get(i).startsWith("## ") || !lines.get(i + 1).startsWith("URL: ")) continue;
            String url = safeUrl(lines.get(i + 1).substring(5).strip(), allowedHosts);
            if (url == null) continue;
            int next = i + 2;
            while (next < lines.size() && lines.get(next).isBlank()) next++;
            if (next >= lines.size() || lines.get(next).startsWith("#") || lines.get(next).startsWith("URL:")) continue;
            String title = clean(lines.get(i).substring(3), 160);
            String detail = clean(lines.get(next), 320);
            if (!title.isBlank() && !detail.isBlank() && !title.contains("://") && !detail.contains("://")) {
                snippets.putIfAbsent(url, "Title: " + title + "\n" + detail + "\nURL: " + url);
            }
        }
    }

    private static String safeUrl(String value, Set<String> allowedHosts) {
        if (value.isEmpty() || !value.equals(RagEvidenceAttributionService.sanitizePublicUrl(value))) return null;
        URI uri = URI.create(value);
        return "https".equals(uri.getScheme()) && uri.getHost() != null
                && allowedHosts.contains(uri.getHost().toLowerCase(Locale.ROOT)) && uri.getPort() == -1
                && uri.getRawQuery() == null && uri.getRawFragment() == null ? value : null;
    }

    private static String clean(String text, int max) {
        String clean = HtmlTextUtil.stripAndCollapse(text).strip();
        return clean.substring(0, Math.min(max, clean.length()));
    }

    private static IOException invalid() {
        return new IOException("Invalid or mismatched isolated Devin tool export");
    }

    record Evidence(List<String> snippets, Set<String> fetchedLocators, int searchObservations) {}
}
