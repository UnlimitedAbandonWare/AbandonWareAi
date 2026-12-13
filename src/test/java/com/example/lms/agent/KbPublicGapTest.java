package com.example.lms.agent;

import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.assertj.core.api.Assertions.assertThat;

class KbPublicGapTest {
    @TempDir Path root;
    private static final String EMPTY = "evidence_required_empty";

    private KnowledgeGapLogger start() throws Exception {
        Files.createDirectories(root.resolve("approved"));
        var logger = new KnowledgeGapLogger();
        logger.kbRoot = root.toString();
        logger.pauseFile = root.resolve("PAUSE").toString();
        return logger;
    }

    @Test void durableTopicOnlyQueueDistinguishesRetrievalFromResearch() throws Exception {
        var logger = start();
        assertThat(logger.recordPublicGap("HNSW public marker", EMPTY)).isTrue();
        Path file = root.resolve("queue/kb-hnsw-recall-latency.json");
        assertThat(Files.readString(file)).contains("research").doesNotContain("marker", "query", "user");
        Files.createFile(root.resolve("approved/kb-hnsw-recall-latency.md"));
        var restarted = start();
        assertThat(restarted.recordPublicGap("HNSW", EMPTY)).isTrue();
        assertThat(Files.readString(file)).contains("review_approved", "\"count\":2");
        try (var files = Files.list(file.getParent())) {
            assertThat(files.count()).isOne();
        }
        assertThat(restarted.snapshot()).isEmpty();
    }

    @Test void ignoreRestrictedAmbiguousUnknownAndPausedRequests() throws Exception {
        var logger = start();
        assertThat(logger.recordPublicGap("rrf", "timeout")).isFalse();
        assertThat(logger.recordPublicGap("rrf internal-only", EMPTY)).isFalse();
        assertThat(logger.recordPublicGap("rrf bm25", EMPTY)).isFalse();
        assertThat(logger.recordPublicGap("unknown", EMPTY)).isFalse();
        Files.createFile(root.resolve("PAUSE"));
        assertThat(logger.recordPublicGap("rrf", EMPTY)).isFalse();
        assertThat(root.resolve("queue")).doesNotExist();
    }
}
