package com.abandonware.ai.agent.tool;

import com.abandonware.ai.agent.contract.ToolManifestCatalog;
import com.abandonware.ai.agent.contract.ToolManifestEntry;
import com.abandonware.ai.agent.contract.ToolManifestSnapshot;
import com.abandonware.ai.agent.policy.ToolPolicyEnforcer;
import com.abandonware.ai.agent.tool.request.ToolContext;
import com.abandonware.ai.agent.tool.request.ToolRequest;
import com.abandonware.ai.agent.tool.response.ToolResponse;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.TraceContext;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class AgentToolArtifactReuseAndDeterminismTest {

    @Test
    void failedMetadataPublicationCannotReportSuccessOrClobberAnotherWriter(@TempDir Path root) throws Exception {
        var payload = Map.of("value", "artifact");
        var seed = new AgentToolArtifactWriter(root.resolve("seed"), null, null, "test");
        String id = (String) seed.write("probe", "sample", payload).get("artifactId");
        Path folder = Files.createDirectory(root.resolve("probe"));
        Path sidecar = folder.resolve("sample-" + id + ".meta.json");
        Files.createDirectory(sidecar);
        Files.writeString(sidecar.resolve("occupied"), "preserve");
        Path otherTemp = Files.writeString(folder.resolve("sample-" + id + ".json.tmp"), "another writer");
        var writer = new AgentToolArtifactWriter(root, null, null, "test");
        assertThatThrownBy(() -> writer.write("probe", "sample", payload))
                .isInstanceOf(ToolInvocationException.class);
        assertThat(writer.findByArtifactId(null, "probe", id)).isEmpty();
        assertThat(Files.readString(otherTemp)).isEqualTo("another writer");
        assertThat(Files.readString(sidecar.resolve("occupied"))).isEqualTo("preserve");
        try (var files = Files.list(folder)) {
            assertThat(files.filter(p -> p.toString().endsWith(".tmp")).toList()).containsExactly(otherTemp);
        }
        Files.delete(sidecar.resolve("occupied"));
        Files.delete(sidecar);
        assertThat(writer.write("probe", "sample", payload).get("artifactId")).isEqualTo(id);
        var restarted = new AgentToolArtifactWriter(root, null, null, "test");
        assertThat(restarted.findByArtifactId(null, "probe", id)).isPresent();
    }

    @Test
    void independentWritersPublishCompletePayloadAndSidecar(@TempDir Path root) throws Exception {
        var pool = java.util.concurrent.Executors.newFixedThreadPool(4);
        var start = new java.util.concurrent.CyclicBarrier(4);
        try {
            var tasks = new java.util.ArrayList<java.util.concurrent.Future<Map<String, Object>>>();
            for (int i = 0; i < 4; i++) {
                tasks.add(pool.submit(() -> {
                    var writer = new AgentToolArtifactWriter(root, null, null, "test");
                    start.await(10, java.util.concurrent.TimeUnit.SECONDS);
                    return writer.writeScoped("owner", "parallel", "sample", Map.of("value", "one"));
                }));
            }
            var ids = new java.util.HashSet<String>();
            for (var task : tasks) {
                ids.add((String) task.get(20, java.util.concurrent.TimeUnit.SECONDS).get("artifactId"));
            }
            assertThat(ids).hasSize(1);
            var restarted = new AgentToolArtifactWriter(root, null, null, "test");
            assertThat(restarted.findByArtifactId("owner", "parallel", ids.iterator().next())).isPresent();
            assertThat(restarted.findByArtifactId("other", "parallel", ids.iterator().next())).isEmpty();
            try (var files = Files.walk(root)) {
                assertThat(files.filter(Files::isRegularFile).count()).isEqualTo(2);
            }
        } finally {
            pool.shutdownNow();
        }
    }

    @AfterEach
    void tearDown() {
        TraceStore.clear();
        TraceContext.cleanupCurrentThread();
    }

    @Test
    void deterministicArtifactCanonicalizationReusesDiskFileAndIsolatesScopeSearch() throws Exception {
        AgentToolArtifactWriter writer = new AgentToolArtifactWriter();

        Map<String, Object> orderA = new LinkedHashMap<>();
        orderA.put("z_key", "value-z");
        orderA.put("a_key", "value-a");
        Map<String, Object> nestedA = new LinkedHashMap<>();
        nestedA.put("beta", 2);
        nestedA.put("alpha", 1);
        orderA.put("nested", nestedA);

        Map<String, Object> orderB = new LinkedHashMap<>();
        Map<String, Object> nestedB = new LinkedHashMap<>();
        nestedB.put("alpha", 1);
        nestedB.put("beta", 2);
        orderB.put("nested", nestedB);
        orderB.put("a_key", "value-a");
        orderB.put("z_key", "value-z");

        String scopeOwner = "owner-alpha-3817";
        String family = "test-determinism";

        Map<String, Object> first = writer.writeScoped(scopeOwner, family, "sample", orderA);
        long reusedBeforeSecond = TraceStore.getLong("agent.toolArtifact.reusedCount");
        Map<String, Object> second = writer.writeScoped(scopeOwner, family, "sample", orderB);

        assertThat(first.get("sha256")).isEqualTo(second.get("sha256"));
        assertThat(first.get("artifactId")).isEqualTo(second.get("artifactId"));
        assertThat(second.get("reused")).isEqualTo(Boolean.TRUE);
        assertThat(TraceStore.getLong("agent.toolArtifact.reusedCount")).isEqualTo(reusedBeforeSecond + 1L);

        Optional<Map<String, Object>> foundOwn = writer.findByArtifactId(
                scopeOwner, family, String.valueOf(first.get("artifactId")));
        Optional<Map<String, Object>> foundOtherOwner = writer.findByArtifactId(
                "owner-beta-other", family, String.valueOf(first.get("artifactId")));

        assertThat(foundOwn).isPresent();
        assertThat(foundOwn.get().get("artifactId")).isEqualTo(first.get("artifactId"));
        assertThat(foundOtherOwner).isEmpty();

        List<Map<String, Object>> searched = writer.searchByFamily(scopeOwner, family, 5);
        assertThat(searched).isNotEmpty();
        assertThat(searched.get(0).get("artifactId")).isEqualTo(first.get("artifactId"));

        // Tamper detection on disk must reject corrupted artifact on read
        String artifactId = String.valueOf(first.get("artifactId"));
        Path written = writer.resolveArtifactPath(scopeOwner, family, artifactId).orElseThrow();
        byte[] original = Files.readAllBytes(written);
        try {
            Files.writeString(written, "{\"tampered\":true}");
            assertThat(writer.findByArtifactId(scopeOwner, family, artifactId)).isEmpty();
        } finally {
            Files.write(written, original);
        }
    }

    @Test
    void withinTurnReadOnlyDeduplicationAvoidsRepeatedToolExecutionWhileEnforcingExclusions() {
        AtomicInteger readOnlyExecs = new AtomicInteger();
        AtomicInteger webExecs = new AtomicInteger();
        AtomicInteger writeExecs = new AtomicInteger();

        ToolRegistry registry = new ToolRegistry();
        registry.register(new AgentTool() {
            @Override public String id() { return "kb.lookup"; }
            @Override public String description() { return "Read-only KB lookup"; }
            @Override public ToolResponse execute(ToolRequest request) {
                readOnlyExecs.incrementAndGet();
                return ToolResponse.ok().put("answer", "deterministic-kb-hit").put("query", request.input().get("q"));
            }
        });
        registry.register(new AgentTool() {
            @Override public String id() { return "web.search"; }
            @Override public String description() { return "Volatile web search"; }
            @Override public ToolResponse execute(ToolRequest request) {
                webExecs.incrementAndGet();
                return ToolResponse.ok().put("results", List.of());
            }
        });
        registry.register(new AgentTool() {
            @Override public String id() { return "workspace.write"; }
            @Override public String description() { return "Mutating tool"; }
            @Override public ToolResponse execute(ToolRequest request) {
                writeExecs.incrementAndGet();
                return ToolResponse.ok().put("written", true);
            }
        });

        ToolManifestCatalog catalog = new ToolManifestCatalog() {
            @Override
            public ToolManifestSnapshot load() {
                return new ToolManifestSnapshot(
                        "synthetic",
                        Map.of(
                                "kb.lookup", new ToolManifestEntry("kb.lookup", true, "kb", "low",
                                        List.of(), true, false, 16384, false, "/internal/tools", null, Map.of()),
                                "web.search", new ToolManifestEntry("web.search", true, "web", "low",
                                        List.of(), true, false, 16384, false, "/internal/tools", null, Map.of()),
                                "workspace.write", new ToolManifestEntry("workspace.write", true, "write", "medium",
                                        List.of(), false, false, 16384, false, "/internal/tools", null, Map.of())
                        ),
                        List.of(),
                        List.of());
            }
        };

        AgentToolInvoker invoker = new AgentToolInvoker(
                registry, catalog, new ToolPolicyEnforcer(),
                nullProvider(), nullProvider(), new AgentToolArtifactWriter());

        try (TraceContext ignored = TraceContext.attach("3817", "trace-turn-1")) {
            ToolContext ownerA = new ToolContext("actor-A", null, Map.of());
            ToolContext ownerB = new ToolContext("actor-B", null, Map.of());

            Map<String, Object> first = invoker.invoke("kb.lookup", Map.of("q", "uaw"), ownerA, true);
            Map<String, Object> second = invoker.invoke("kb.lookup", Map.of("q", "uaw"), ownerA, true);
            Map<String, Object> otherActor = invoker.invoke("kb.lookup", Map.of("q", "uaw"), ownerB, true);

            assertThat(readOnlyExecs.get()).isEqualTo(2);
            assertThat(first.get("reusedInTurn")).isNotEqualTo(Boolean.TRUE);
            assertThat(second.get("reusedInTurn")).isEqualTo(Boolean.TRUE);
            assertThat(otherActor.get("reusedInTurn")).isNotEqualTo(Boolean.TRUE);
            assertThat(TraceStore.get("tool.invoke.dedupReusedCount")).isEqualTo(1L);
            assertThat(TraceStore.getAll().keySet()).noneMatch(k -> k.contains("turnCache"));

            // Excluded volatile tool (web.search) and mutating tool (workspace.write) must never deduplicate
            invoker.invoke("web.search", Map.of("q", "live"), ownerA, true);
            invoker.invoke("web.search", Map.of("q", "live"), ownerA, true);
            assertThat(webExecs.get()).isEqualTo(2);

            invoker.invoke("workspace.write", Map.of("k", "v"), ownerA, true);
            invoker.invoke("workspace.write", Map.of("k", "v"), ownerA, true);
            assertThat(writeExecs.get()).isEqualTo(2);
        }
    }

    @SuppressWarnings("unchecked")
    private static <T> org.springframework.beans.factory.ObjectProvider<T> nullProvider() {
        return org.mockito.Mockito.mock(org.springframework.beans.factory.ObjectProvider.class);
    }
}
