package com.example.lms.service.rag.fusion;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.net.URI;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import org.springframework.stereotype.Component;

@Component
public class ReciprocalRankFuser {
    private static final List<String> URL_KEYS = List.of(
            "url", "URL", "uri", "sourceUrl", "source_url", "link", "href", "canonical", "permalink", "source");
    private final int k;

    public record DocumentKey(String sourceUrl, String text) {}

    public ReciprocalRankFuser() {
        this(60);
    }

    public ReciprocalRankFuser(int k) {
        this.k = Math.max(1, k);
    }

    public List<Content> fuse(List<List<Content>> sourceLists, int topK) {
        return fuse(sourceLists, topK, false, null);
    }

    /** Preserve separate web attribution in retrieval paths that keep it downstream. */
    public List<Content> fuseWithSourceProvenance(List<List<Content>> sourceLists, int topK) {
        return fuse(sourceLists, topK, true, null);
    }

    public List<Content> fuseWithSourceProvenance(List<List<Content>> sourceLists, int topK,
                                                Consumer<RrfScoreBreakdown> onScoreBreakdown) {
        return fuse(sourceLists, topK, true, onScoreBreakdown);
    }

    private List<Content> fuse(
            List<List<Content>> sourceLists, int topK, boolean preserveSourceProvenance,
            Consumer<RrfScoreBreakdown> onScoreBreakdown) {
        if (sourceLists == null || sourceLists.isEmpty()) {
            return List.of();
        }
        // Preserve first-seen order when the stable score sort encounters ties.
        Map<DocumentKey, Double> scores = new LinkedHashMap<>();
        Map<DocumentKey, Content> firstSeen = new LinkedHashMap<>();
        RrfScoreBreakdown.Capture<DocumentKey> capture =
                onScoreBreakdown != null && sourceLists.size() <= RrfScoreBreakdown.MAX_INPUT_LISTS
                        ? new RrfScoreBreakdown.Capture<>() : null;
        int inputList = 0;
        for (List<Content> source : sourceLists) {
            inputList++;
            if (source == null) {
                continue;
            }
            int rank = 0;
            Set<DocumentKey> seenInSource = new HashSet<>();
            for (Content content : source) {
                if (content == null) {
                    continue;
                }
                rank++;
                DocumentKey key = keyOf(content, preserveSourceProvenance);
                // Preserve original ranks, with one vote per document per source.
                if (!seenInSource.add(key)) continue;
                firstSeen.putIfAbsent(key, content);
                double term = 1.0d / ((double) k + rank);
                scores.merge(key, term, Double::sum);
                if (capture != null) capture.add(key, inputList, rank, term);
            }
        }
        if (scores.isEmpty()) {
            return List.of();
        }
        int limit = topK <= 0 ? scores.size() : Math.min(topK, scores.size());
        List<Map.Entry<DocumentKey, Double>> ranked = new ArrayList<>(scores.entrySet());
        ranked.sort(Map.Entry.comparingByValue(Comparator.reverseOrder()));
        List<Content> out = new ArrayList<>(limit);
        var selected = ranked.subList(0, limit);
        for (Map.Entry<DocumentKey, Double> entry : selected) {
            Content content = firstSeen.get(entry.getKey());
            if (content != null) {
                out.add(content);
            }
        }
        if (capture != null) onScoreBreakdown.accept(capture.finish(scores, selected));
        return out;
    }

    /** Use the same source and passage identity for provenance-aware fusion. */
    public static DocumentKey sourcePassageKey(Content content) {
        return keyOf(content, true);
    }

    private static DocumentKey keyOf(Content content, boolean preserveSourceProvenance) {
        TextSegment segment = content.textSegment();
        String text = segment == null ? null : segment.text();
        if (text == null) {
            text = content.toString();
        }
        String normalized = text == null ? "" : text.replaceAll("\\s+", " ").trim();
        // Keep the passage boundary even when several passages cite the same page.
        return new DocumentKey(preserveSourceProvenance ? sourceUrl(segment) : "", normalized);
    }

    private static String sourceUrl(TextSegment segment) {
        if (segment == null || segment.metadata() == null) {
            return "";
        }
        Map<String, Object> metadata = segment.metadata().toMap();
        for (String key : URL_KEYS) {
            if (metadata.get(key) instanceof String value && !value.isBlank()) {
                try {
                    URI uri = URI.create(value.trim());
                    if (uri.getHost() != null && ("http".equalsIgnoreCase(uri.getScheme())
                            || "https".equalsIgnoreCase(uri.getScheme()))) {
                        return RerankCanonicalizer.canonicalKey(value);
                    }
                } catch (IllegalArgumentException ignored) {
                    // Malformed metadata can coexist with a valid later alias.
                }
            }
        }
        return "";
    }
}
