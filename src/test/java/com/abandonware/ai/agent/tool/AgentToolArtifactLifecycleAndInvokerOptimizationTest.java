package com.abandonware.ai.agent.tool;

import com.abandonware.ai.agent.contract.ToolManifestCatalog;
import com.abandonware.ai.agent.contract.ToolManifestEntry;
import com.abandonware.ai.agent.contract.ToolManifestSnapshot;
import com.abandonware.ai.agent.policy.ToolPolicyEnforcer;
import com.abandonware.ai.agent.tool.request.ToolContext;
import com.abandonware.ai.agent.tool.request.ToolRequest;
import com.abandonware.ai.agent.tool.response.ToolResponse;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.TraceContext;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.Mockito;
import org.springframework.beans.factory.ObjectProvider;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static org.assertj.core.api.Assertions.assertThat;

class AgentToolArtifactLifecycleAndInvokerOptimizationTest {

    @AfterEach
    void tearDown() {
        TraceStore.clear();
        TraceContext.cleanupCurrentThread();
        DecisiveChangeRecorder.clearForTests();
    }

    @Test
    void coldRestartHydratesSidecarMetadataEnforcesTtlAndBlocksDotTraversal(@TempDir Path tempRoot) throws Exception {
        AtomicLong epochMs = new AtomicLong(Instant.parse("2026-12-13T08:00:00Z").toEpochMilli());
        Clock testClock = new Clock() {
            @Override public ZoneOffset getZone() { return ZoneOffset.UTC; }
            @Override public Clock withZone(java.time.ZoneId zone) { return this; }
            @Override public Instant instant() { return Instant.ofEpochMilli(epochMs.get()); }
            @Override public long millis() { return epochMs.get(); }
        };

        AgentToolArtifactWriter writer1 = new AgentToolArtifactWriter(
                tempRoot, testClock, Duration.ofMinutes(10), "ed8378a4ab86-test");

        Map<String, Object> written = writer1.writeScoped(
                "42||owner-a",
                "../tool-response/..",
                "..web.search..",
                Map.of("count", 3, "status", "ok"),
                new AgentToolArtifactWriter.ArtifactLifecycleMeta(
                        "web.search", "OK", "req-hash-1", "/api/chat/sessions/42/artifacts/tool-response/", null));

        String artifactId = String.valueOf(written.get("artifactId"));
        String safeFamily = String.valueOf(written.get("family"));
        assertThat(safeFamily).doesNotContain("..");

        // Simulate JVM restart with a brand-new writer instance (empty RAM index)
        AgentToolArtifactWriter writerAfterRestart = new AgentToolArtifactWriter(
                tempRoot, testClock, Duration.ofMinutes(10), "ed8378a4ab86-test");

        var hydrated = writerAfterRestart.findByArtifactId("42||owner-a", safeFamily, artifactId);
        assertThat(hydrated).isPresent();
        assertThat(hydrated.get().get("purpose")).isEqualTo("web.search");
        assertThat(hydrated.get().get("sourceVersion")).isEqualTo("ed8378a4ab86-test");
        assertThat(writerAfterRestart.findByArtifactId("42||owner-b", safeFamily, artifactId)).isEmpty();

        List<Map<String, Object>> listed = writerAfterRestart.searchByFamily("42||owner-a", safeFamily, 10);
        assertThat(listed).hasSize(1);
        assertThat(listed.get(0).get("artifactId")).isEqualTo(artifactId);

        // Advance clock past 10-minute TTL -> expired artifacts must no longer resolve
        epochMs.addAndGet(Duration.ofMinutes(11).toMillis());
        assertThat(writerAfterRestart.findByArtifactId("42||owner-a", safeFamily, artifactId)).isEmpty();
        assertThat(writerAfterRestart.searchByFamily("42||owner-a", safeFamily, 10)).isEmpty();
    }

    @Test
    void warmReaderSeesRenewalAndCannotUndoItWithAnOlderCachedExpiry(@TempDir Path root) {
        Clock start = Clock.fixed(Instant.parse("2026-12-13T08:00:00Z"), ZoneOffset.UTC);
        Clock later = Clock.offset(start, Duration.ofMinutes(2));
        var first = new AgentToolArtifactWriter(root, start, Duration.ofMinutes(1), "first");
        var reader = new AgentToolArtifactWriter(root, later, Duration.ofMinutes(1), "reader");
        var second = new AgentToolArtifactWriter(root, later, Duration.ofHours(1), "second");
        var payload = Map.of("count", 42);
        String id = first.writeScoped("42||a", "tool-response", "search", payload).get("artifactId").toString();
        assertThat(reader.findByArtifactId("42||a", "tool-response", id)).isEmpty();

        var renewed = second.writeScoped("42||a", "tool-response", "search", payload);
        assertThat(renewed.get("reused")).isEqualTo(true);
        assertThat(reader.searchByFamily("42||a", "tool-response", 1))
                .singleElement().satisfies(row -> assertThat(row.get("sourceVersion")).isEqualTo("second"));
        assertThat(reader.findByArtifactId("42||a", "tool-response", id)).isPresent();
        assertThat(first.findByArtifactId("42||a", "tool-response", id).orElseThrow())
                .containsEntry("sourceVersion", "second");
        assertThat(first.writeScoped("42||a", "tool-response", "search", payload))
                .containsEntry("expiresAtMillis", renewed.get("expiresAtMillis"));
        assertThat(reader.findByArtifactId("42||b", "tool-response", id)).isEmpty();
    }

    @Test
    void cachedPayloadNeedsItsPublishedSidecarForBothReadPaths(@TempDir Path root) throws Exception {
        var writer = new AgentToolArtifactWriter(root, Clock.systemUTC(), Duration.ofMinutes(1), "test");
        String id = writer.writeScoped("42||a", "tool-response", "search", Map.of("value", 1))
                .get("artifactId").toString();
        Path file = writer.resolveArtifactPath("42||a", "tool-response", id).orElseThrow();
        Files.move(file.resolveSibling("search-" + id + ".meta.json"), root.resolve("saved-meta"));
        assertThat(writer.findByArtifactId("42||a", "tool-response", id)).isEmpty();
        assertThat(writer.searchByFamily("42||a", "tool-response", 1)).isEmpty();
        assertThat(Files.isRegularFile(file)).isTrue();
    }

    @Test
    void damagedOlderAliasCannotHideRepublishedPayload(@TempDir Path root) throws Exception {
        var writer = new AgentToolArtifactWriter(root, Clock.systemUTC(), Duration.ofMinutes(1), "test");
        var payload = Map.of("value", 1);
        String id = writer.writeScoped("42||a", "tool-response", "old", payload).get("artifactId").toString();
        var warm = new AgentToolArtifactWriter(root, Clock.systemUTC(), Duration.ofMinutes(1), "test");
        assertThat(warm.findByArtifactId("42||a", "tool-response", id)).isPresent();
        Files.writeString(writer.resolveArtifactPath("42||a", "tool-response", id).orElseThrow(), "{}");
        assertThat(writer.writeScoped("42||a", "tool-response", "new", payload)).containsEntry("artifactId", id);
        assertThat(warm.findByArtifactId("42||a", "tool-response", id)).isPresent();
        assertThat(writer.searchByFamily("42||a", "tool-response", 2))
                .extracting(row -> row.get("artifactId")).containsExactly(id);
        assertThat(writer.findByArtifactId("42||a", "tool-response", id)).isPresent();
        var cold = new AgentToolArtifactWriter(root, Clock.systemUTC(), Duration.ofMinutes(1), "test");
        assertThat(cold.findByArtifactId("42||a", "tool-response", id)).isPresent();
        assertThat(cold.searchByFamily("42||a", "tool-response", 2)).hasSize(1);
    }

    @Test
    void expiredAliasInWarmIndexDoesNotMaskLaterPublication(@TempDir Path root) throws Exception {
        Clock start = Clock.fixed(Instant.parse("2026-12-13T08:00:00Z"), ZoneOffset.UTC);
        Clock later = Clock.offset(start, Duration.ofMinutes(2));
        var first = new AgentToolArtifactWriter(root, start, Duration.ofMinutes(1), "first");
        var warm = new AgentToolArtifactWriter(root, later, Duration.ofMinutes(1), "reader");
        var second = new AgentToolArtifactWriter(root, later, Duration.ofHours(1), "second");
        var payload = Map.of("value", 1);
        String id = first.writeScoped("42||a", "tool-response", "old", payload).get("artifactId").toString();
        assertThat(warm.findByArtifactId("42||a", "tool-response", id)).isEmpty();
        Files.writeString(first.resolveArtifactPath("42||a", "tool-response", id).orElseThrow(), "{}");
        assertThat(second.writeScoped("42||a", "tool-response", "new", payload)).containsEntry("artifactId", id);
        assertThat(warm.findByArtifactId("42||a", "tool-response", id)).isPresent();
        assertThat(warm.findByArtifactId("42||b", "tool-response", id)).isEmpty();
    }

    @Test
    void listingBackfillsPastCorruptNewestAndRetainsUnexpiredDataBeyondCache(@TempDir Path root) throws Exception {
        Clock clock = Clock.fixed(Instant.parse("2026-12-13T08:00:00Z"), ZoneOffset.UTC);
        var writer = new AgentToolArtifactWriter(root, clock, Duration.ofMinutes(1), "test");
        List<String> ids = new ArrayList<>();
        for (int i = 0; i < 513; i++) {
            ids.add(writer.writeScoped("42||a", "tool-response", "search", Map.of("index", i))
                    .get("artifactId").toString());
        }
        ids.sort(String::compareTo);
        assertThat(ids).doesNotHaveDuplicates();
        Files.writeString(writer.resolveArtifactPath("42||a", "tool-response", ids.get(0)).orElseThrow(), "{}");
        var cold = new AgentToolArtifactWriter(root, clock, Duration.ofMinutes(1), "test");
        assertThat(cold.searchByFamily("42||a", "tool-response", 3))
                .extracting(row -> row.get("artifactId")).containsExactlyElementsOf(ids.subList(1, 4));
        var expired = new AgentToolArtifactWriter(root, Clock.offset(clock, Duration.ofMinutes(2)),
                Duration.ofMinutes(1), "test");
        assertThat(expired.searchByFamily("42||a", "tool-response", 3)).isEmpty();
        try (var files = Files.walk(root)) {
            assertThat(files.filter(Files::isRegularFile).count()).isEqualTo(2L * ids.size());
        }
    }

    @Test
    void quarantineLegacyUnscopedDuplicatesConsolidatesIdenticalOrphans(@TempDir Path tempRoot) throws Exception {
        Path legacyDir = tempRoot.resolve("tool-response");
        Files.createDirectories(legacyDir);
        for (int i = 0; i < 4; i++) {
            Files.writeString(legacyDir.resolve("1795080" + i + "-web.search-51769beef9fc.json"), "{\n  \"results\" : [ ]\n}");
        }

        AgentToolArtifactWriter writer = new AgentToolArtifactWriter(
                tempRoot, Clock.systemUTC(), Duration.ofDays(7), "ed8378a4ab86-test");

        Map<String, Object> dry = writer.quarantineLegacyUnscopedDuplicates("tool-response", true);
        assertThat(dry.get("scanned")).isEqualTo(4);
        assertThat(dry.get("quarantined")).isEqualTo(3);

        Map<String, Object> applied = writer.quarantineLegacyUnscopedDuplicates("tool-response", false);
        assertThat(applied.get("quarantined")).isEqualTo(3);
        long remainingJson = Files.list(legacyDir)
                .filter(Files::isRegularFile)
                .filter(p -> p.getFileName().toString().endsWith(".json"))
                .count();
        assertThat(remainingJson).isEqualTo(1L);
    }

    @Test
    void smallReferenceFlaggedPayloadsStayInlineWhileLargePayloadsOffloadAndTurnCacheDeepCopies(@TempDir Path tempRoot) {
        AtomicInteger repoScanCalls = new AtomicInteger();
        ToolRegistry registry = new ToolRegistry();
        registry.register(new AgentTool() {
            @Override public String id() { return "web.search"; }
            @Override public String description() { return "Web search"; }
            @Override public ToolResponse execute(ToolRequest request) {
                if (Boolean.TRUE.equals(request.input().get("large"))) {
                    Map<String, Object> big = new LinkedHashMap<>();
                    for (int i = 0; i < 140; i++) {
                        big.put("item_" + i, "payload-" + i);
                    }
                    return ToolResponse.ok().put("results", big);
                }
                return ToolResponse.ok().put("results", List.of());
            }
        });
        registry.register(new AgentTool() {
            @Override public String id() { return "repo.scan"; }
            @Override public String description() { return "Repo scan"; }
            @Override public ToolResponse execute(ToolRequest request) {
                repoScanCalls.incrementAndGet();
                return ToolResponse.ok().put("fileCount", 2208);
            }
        });
        registry.register(new AgentTool() {
            @Override public String id() { return "kg.query"; }
            @Override public String description() { return "KG query"; }
            @Override public ToolResponse execute(ToolRequest request) {
                return ToolResponse.ok().put("rows", List.of(
                        Map.of("sourceId", "kg:doc-1", "text", "Graph relation witness A->B")));
            }
        });

        ToolManifestCatalog catalog = new ToolManifestCatalog() {
            @Override
            public ToolManifestSnapshot load() {
                return new ToolManifestSnapshot(
                        "synthetic",
                        Map.of(
                                "web.search", new ToolManifestEntry("web.search", true, "web", "external_call",
                                        List.of(), false, false, 65536, true, "", "", Map.of()),
                                "repo.scan", new ToolManifestEntry("repo.scan", true, "scan", "read_only",
                                        List.of(), true, false, 65536, true, "", "", Map.of()),
                                "kg.query", new ToolManifestEntry("kg.query", true, "kg", "read_only",
                                        List.of(), true, false, 65536, true, "", "", Map.of())),
                        List.of(),
                        List.of());
            }
        };

        AgentToolArtifactWriter writer = new AgentToolArtifactWriter(
                tempRoot, Clock.systemUTC(), Duration.ofDays(1), "ed8378a4ab86-test");
        AgentToolInvoker invoker = new AgentToolInvoker(
                registry, catalog, new ToolPolicyEnforcer(), nullProvider(), nullProvider(), writer);

        try (TraceContext ignored = TraceContext.attach("77", "trace-opt-1")) {
            ToolContext ctx = new ToolContext("77", null, Map.of("allowWeb", true));

            // 1) Empty web.search result stays inline (no 23-byte artifact file written, truncated=false)
            Map<String, Object> emptyWeb = invoker.invoke("web.search", Map.of("q", "empty"), ctx, true);
            assertThat(emptyWeb.get("truncated")).isEqualTo(Boolean.FALSE);
            assertThat(emptyWeb).doesNotContainKey("artifact");

            // 2) Large >4KB payload offloads to durable scoped artifact with lifecycle metadata
            Map<String, Object> largeWeb = invoker.invoke("web.search", Map.of("q", "big", "large", true), ctx, true);
            assertThat(largeWeb.get("truncated")).isEqualTo(Boolean.TRUE);
            assertThat(largeWeb).containsKey("artifact");
            assertThat(writer.searchByFamily("77||", "tool-response", 5)).hasSize(1);

            // 3) repo.scan deduplicates within the same turn and resists caller map mutation
            Map<String, Object> scan1 = invoker.invoke("repo.scan", Map.of(), ctx, true);
            @SuppressWarnings("unchecked")
            Map<String, Object> data1 = (Map<String, Object>) scan1.get("data");
            data1.put("mutatedByCaller", true);

            Map<String, Object> scan2 = invoker.invoke("repo.scan", Map.of(), ctx, true);
            assertThat(repoScanCalls.get()).isEqualTo(1);
            assertThat(scan2.get("reusedInTurn")).isEqualTo(Boolean.TRUE);
            @SuppressWarnings("unchecked")
            Map<String, Object> data2 = (Map<String, Object>) scan2.get("data");
            assertThat(data2).doesNotContainKey("mutatedByCaller");

            // 4) invokeForPrompt supports kg.query with retrieval_lane=kg.query provenance
            List<Content> kgDelivered = new ArrayList<>();
            invoker.invokeForPrompt("kg.query", Map.of("q", "relation"), ctx, true, kgDelivered::addAll);
            assertThat(kgDelivered).hasSize(1);
            assertThat(kgDelivered.get(0).textSegment().metadata().getString("retrieval_lane")).isEqualTo("kg.query");
        }

        assertThat(DecisiveChangeRecorder.recentSnapshot(10)).isNotEmpty();
    }

    @SuppressWarnings("unchecked")
    private static <T> ObjectProvider<T> nullProvider() {
        return Mockito.mock(ObjectProvider.class);
    }
}
