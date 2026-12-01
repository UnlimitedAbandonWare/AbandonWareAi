package com.example.lms.vector;

import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class InMemoryVectorSnapshotsTest {
    private static final Embedding VECTOR = Embedding.from(new float[]{1, 0});
    private static final EmbeddingSearchRequest QUERY =
            EmbeddingSearchRequest.builder().queryEmbedding(VECTOR).maxResults(2).minScore(0.9).build();

    @TempDir Path directory;

    @Test
    void gracefulRestartRestoresPreviouslyIndexedVectorAndItsId() {
        String id;
        try (var first = snapshots("model-a")) {
            id = first.open("routed", new InMemoryEmbeddingStore<>()).add(VECTOR, TextSegment.from("fixture"));
        }
        try (var second = snapshots("model-a")) {
            var matches = second.open("routed", new InMemoryEmbeddingStore<>()).search(QUERY).matches();
            assertEquals(1, matches.size());
            assertEquals(id, matches.get(0).embeddingId());
            assertEquals("fixture", matches.get(0).embedded().text());
        }
    }

    @Test
    void secondOwnerCannotReplaceFirstSnapshot() {
        try (var first = snapshots("model-a"); var second = snapshots("model-a")) {
            first.open("routed", new InMemoryEmbeddingStore<>()).add(VECTOR, TextSegment.from("first"));
            second.open("routed", new InMemoryEmbeddingStore<>()).add(VECTOR, TextSegment.from("second"));
        }
        try (var reader = snapshots("model-a")) {
            var matches = reader.open("routed", new InMemoryEmbeddingStore<>()).search(QUERY).matches();
            assertEquals(1, matches.size());
            assertEquals("first", matches.get(0).embedded().text());
        }
    }

    @Test
    void differentModelAndStoreScopesDoNotLoadExistingVectors() {
        try (var first = snapshots("model-a")) {
            first.open("routed", new InMemoryEmbeddingStore<>()).add(VECTOR, TextSegment.from("fixture"));
        }
        try (var different = snapshots("model-b"); var same = snapshots("model-a")) {
            assertTrue(different.open("routed", new InMemoryEmbeddingStore<>()).search(QUERY).matches().isEmpty());
            assertTrue(same.open("standalone", new InMemoryEmbeddingStore<>()).search(QUERY).matches().isEmpty());
        }
    }

    @Test
    void corruptedSnapshotDegradesToEmptyStore() throws Exception {
        try (var first = snapshots("model-a")) {
            first.open("routed", new InMemoryEmbeddingStore<>()).add(VECTOR, TextSegment.from("fixture"));
        }
        try (var files = Files.list(directory)) {
            var snapshot = files.filter(path -> path.getFileName().toString().endsWith(".snapshot"))
                    .findFirst().orElseThrow();
            Files.writeString(snapshot, "corrupt");
        }
        try (var reader = snapshots("model-a")) {
            assertTrue(reader.open("routed", new InMemoryEmbeddingStore<>()).search(QUERY).matches().isEmpty());
        }
    }

    private InMemoryVectorSnapshots snapshots(String model) {
        return new InMemoryVectorSnapshots(directory.toString(),
                EmbeddingFingerprint.laneView("fixture", model, 2, null));
    }
}
