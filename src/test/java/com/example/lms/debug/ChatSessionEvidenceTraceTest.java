package com.example.lms.debug;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class ChatSessionEvidenceTraceTest {
    @TempDir Path traceDir;

    @Test
    void joinsPromotionByRequestAndIdentityWithoutStoringRawEvidence() throws Exception {
        String url = "https://publisher.example/official/article";
        String body = "The raw paragraph must never be written to the trace.";
        String contentHash = SafeRedactor.hash12(body);
        String requestHash = "hash:12345678abcd";
        var current = Map.of("kind", "WEB", "marker", "W1", "source", url, "snippetHash", contentHash,
                "snippet", body, "title", "raw title");
        var missing = Map.of("kind", "WEB", "marker", "W2", "snippetHash", "123456abcdef");
        var different = Map.of("kind", "WEB", "marker", "W2", "source", url);
        var unpromoted = Map.of("kind", "WEB", "marker", "W3", "source", url);
        var unjoinable = Map.of("kind", "WEB", "marker", "W4", "source", url);
        var unjoinablePromotion = Map.of("kind", "WEB", "marker", "W4", "filePath", "private.txt");
        var attachment = Map.of("kind", "VECTOR", "marker", "V1", "source", "private.txt");
        var meta = Map.<String, Object>of("requestId", requestHash,
                "rag.evidence.candidates", List.of(current, missing, unpromoted, unjoinable, attachment),
                "rag.evidence.public", List.of(current, different, unjoinablePromotion));
        new ChatSessionTraceRecorder(traceDir, true, null)
                .recordTerminal("chat", 1L, "unit-run-a", "model", "model", true, "ok", meta);

        String raw = onlyTrace();
        var record = new ObjectMapper().readTree(raw);
        var links = record.path("webEvidenceAttribution");
        assertEquals(requestHash, record.path("requestIdHash").asText());
        assertEquals(4, links.size());
        assertEquals(SafeRedactor.hash12(url), links.get(0).path("sourceHash").asText());
        assertEquals(contentHash, links.get(0).path("snippetHash").asText());
        assertTrue(links.get(0).path("promoted").asBoolean());
        assertFalse(links.get(1).has("sourceHash"));
        assertFalse(links.get(1).has("promoted"));
        assertTrue(links.get(2).has("promoted"));
        assertFalse(links.get(2).path("promoted").asBoolean());
        assertFalse(links.get(3).has("promoted"));
        assertFalse(raw.contains(url) || raw.contains(body) || raw.contains("raw title") || raw.contains("private.txt"));
    }

    @Test
    void boundsEvidenceRowsAndDistinguishesUnknownPromotion() throws Exception {
        var candidates = IntStream.rangeClosed(1, 40)
                .mapToObj(i -> Map.of("kind", "WEB", "marker", "W" + i)).toList();
        new ChatSessionTraceRecorder(traceDir, true, null).recordTerminal("chat", 2L, "unit-run-b", "model",
                null, true, "error", Map.of("rag.evidence.candidates", candidates));

        var record = new ObjectMapper().readTree(onlyTrace());
        var links = record.path("webEvidenceAttribution");
        assertEquals(20, links.size());
        assertTrue(record.path("webEvidenceAttributionTruncated").asBoolean());
        assertFalse(links.get(0).has("promoted"));
        assertFalse(record.has("requestIdHash"));
    }

    @Test
    void recordsOnlyAllowedFingerprintFieldsAndBoundsEachRankingSnapshot() throws Exception {
        Map<String, Object> row = Map.of("rank", 1, "snippetHash", "112233aabbcc",
                "sourceHash", "aabbcc112233", "locatorState", "explicit_admitted",
                "url", "https://publisher.example/private-path", "text", "raw body");
        var rows = IntStream.rangeClosed(1, 21).mapToObj(rank -> {
            var copy = new java.util.LinkedHashMap<>(row);
            copy.put("rank", rank);
            return copy;
        }).toList();
        var reranked = List.of(Map.of("rank", 2, "snippetHash", "112233aabbcc",
                "sourceHash", "raw-source", "locatorState", "explicit_rejected"));
        new ChatSessionTraceRecorder(traceDir, true, null).recordTerminal("chat", 3L, "unit-run-c", "model",
                "model", true, "ok", Map.of("requestId", "hash:12345678abcd",
                        "rag.evidence.webLineage.retrieval", rows, "rag.evidence.webLineage.rerank", reranked,
                        "rag.evidence.webLineage.invalid", rows));

        String raw = onlyTrace();
        var record = new ObjectMapper().readTree(raw);
        var stages = record.path("webEvidenceLineage");
        assertEquals(20, stages.path("retrieval").size());
        assertEquals(1, stages.path("retrieval").get(0).path("rank").asInt());
        assertEquals("aabbcc112233", stages.path("retrieval").get(0).path("sourceHash").asText());
        assertEquals("explicit_rejected", stages.path("rerank").get(0).path("locatorState").asText());
        assertFalse(stages.path("rerank").get(0).has("sourceHash"));
        assertFalse(stages.has("invalid"));
        assertFalse(raw.contains("private-path") || raw.contains("raw body") || raw.contains("raw-source"));
    }

    private String onlyTrace() throws Exception {
        try (var files = Files.walk(traceDir)) {
            return Files.readString(files.filter(Files::isRegularFile).findFirst().orElseThrow());
        }
    }
}
