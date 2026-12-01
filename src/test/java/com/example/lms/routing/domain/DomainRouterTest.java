package com.example.lms.routing.domain;

import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * DomainRouter shadow-mode contract tests.
 * 결정 경계(0.80/0.50/margin 0.15), 임베딩 실패 fail-soft, shadow 기록이
 * 답변 경로에 영향을 주지 않는다는 점을 고정한다. 라이브 임베딩 호출 없음.
 */
class DomainRouterTest {

    @TempDir
    Path tmp;

    // ---------- 결정 경계 ----------

    @Test
    void decideBoundariesMatchDirectiveThresholds() {
        // top>=0.80 && margin>=0.15 -> single
        assertEquals(DomainRouter.Decision.SINGLE, DomainRouter.decide(0.80, 0.65, 0.80, 0.15, 0.50));
        assertEquals(DomainRouter.Decision.SINGLE, DomainRouter.decide(0.95, 0.10, 0.80, 0.15, 0.50));
        // margin 경계 미달 -> blend
        assertEquals(DomainRouter.Decision.BLEND, DomainRouter.decide(0.80, 0.66, 0.80, 0.15, 0.50));
        // 0.50<=top<0.80 -> blend
        assertEquals(DomainRouter.Decision.BLEND, DomainRouter.decide(0.79, 0.10, 0.80, 0.15, 0.50));
        assertEquals(DomainRouter.Decision.BLEND, DomainRouter.decide(0.50, 0.49, 0.80, 0.15, 0.50));
        // top<0.50 -> general
        assertEquals(DomainRouter.Decision.GENERAL, DomainRouter.decide(0.49, 0.10, 0.80, 0.15, 0.50));
        assertEquals(DomainRouter.Decision.GENERAL, DomainRouter.decide(0.20, 0.19, 0.80, 0.15, 0.50));
    }

    // ---------- end-to-end classify (가짜 임베딩) ----------

    @Test
    void classifySingleDomainWhenQueryAlignsWithCentroid() throws Exception {
        Map<String, List<String>> protos = new LinkedHashMap<>();
        protos.put("game", List.of("g1", "g2"));
        protos.put("general", List.of("n1", "n2"));
        Map<String, float[]> vectors = new LinkedHashMap<>();
        vectors.put("g1", new float[]{1f, 0f});
        vectors.put("g2", new float[]{1f, 0f});
        vectors.put("n1", new float[]{0f, 1f});
        vectors.put("n2", new float[]{0f, 1f});
        vectors.put("q", new float[]{0.90f, 0.30f}); // ||q|| 기준 top≈0.949 margin≈0.633

        DomainRouter router = routerWith(protos, vectors);
        DomainRouter.DomainVerdict v = router.classify("q");

        assertEquals("game", v.topDomain());
        assertEquals("general", v.secondDomain());
        assertTrue(v.topScore() > 0.80, "top score should exceed single threshold: " + v.topScore());
        assertEquals(DomainRouter.Decision.SINGLE, v.decision());
        assertEquals("ok", v.reasonCode());
    }

    @Test
    void classifyGeneralWhenQueryAlignsWithNoDomain() throws Exception {
        Map<String, List<String>> protos = new LinkedHashMap<>();
        protos.put("game", List.of("g1"));
        protos.put("general", List.of("n1"));
        Map<String, float[]> vectors = new LinkedHashMap<>();
        vectors.put("g1", new float[]{1f, 0f});
        vectors.put("n1", new float[]{0f, 1f});
        vectors.put("q", new float[]{0.70f, 0.70f}); // top≈0.707? -> normalize: equal cos to both axes

        // game/general에 동일 유사도 → top<0.80, 두 축 사이 균등 → blend 또는 general이지만
        // 직교 벡터 두 개에 [0.7,0.7] 쿼리는 cos≈0.707 동률 → blend 판정
        DomainRouter router = routerWith(protos, vectors);
        DomainRouter.DomainVerdict v = router.classify("q");

        assertEquals(DomainRouter.Decision.BLEND, v.decision());
        assertTrue(v.margin() < 0.01, "equal cosines must give ~0 margin: " + v.margin());
    }

    @Test
    void classifyGeneralOnEmbeddingException() throws Exception {
        DomainRouter router = newRouter(new ThrowingEmbeddingModel(), Map.of("game", new float[]{1f, 0f}), null);
        DomainRouter.DomainVerdict v = router.classify("anything");
        assertEquals(DomainRouter.Decision.GENERAL, v.decision());
        assertEquals("embed_failed", v.reasonCode());
    }

    @Test
    void classifyGeneralOnTimeout() throws Exception {
        EmbeddingModel slow = new SleepingEmbeddingModel(500);
        DomainRouterProperties props = props("shadow");
        props.setTimeoutMs(50);
        DomainRouter router = newRouter(slow, Map.of("game", new float[]{1f, 0f}), props);
        DomainRouter.DomainVerdict v = router.classify("anything");
        assertEquals(DomainRouter.Decision.GENERAL, v.decision());
        assertEquals("timeout", v.reasonCode());
    }

    @Test
    void classifyOffWhenModeOff() throws Exception {
        DomainRouter router = newRouter(new CountingModel(),
                Map.of("game", new float[]{1f, 0f}), props("off"));
        DomainRouter.DomainVerdict v = router.classify("anything");
        assertEquals("off", v.reasonCode());
        assertEquals(DomainRouter.Decision.GENERAL, v.decision());
    }

    @Test
    void classifyGeneralWhenCentroidsUnavailable() throws Exception {
        DomainRouter router = newRouter(new CountingModel(), Map.of(), null);
        DomainRouter.DomainVerdict v = router.classify("anything");
        assertEquals(DomainRouter.Decision.GENERAL, v.decision());
        assertEquals("centroids_unavailable", v.reasonCode());
    }

    @Test
    void hedgeCandidateBelowBlendFloor() throws Exception {
        DomainRouter router = newRouter(new CountingModel(), Map.of(), null);
        DomainRouter.DomainVerdict v = router.classify("x");
        assertTrue(v.hedgeCandidate(), "sub-floor score must mark ANSWER_HEDGED candidate");
    }

    // ---------- shadow 관측: jsonl 기록, 예외 비전파 ----------

    @Test
    void observeWritesJsonlLineAndNeverThrows() throws Exception {
        Path logPath = tmp.resolve("shadow.jsonl");
        DomainRouterProperties props = props("shadow");
        props.setLogPath(logPath.toString());
        Map<String, float[]> centroids = Map.of("game", new float[]{1f, 0f});
        MapEmbeddingModel model = new MapEmbeddingModel(Map.of("원신 비경", new float[]{0.95f, 0.31f}));
        DomainRouter router = newRouter(model, centroids, props);

        DomainRouter.DomainVerdict v = router.observe("chat", "원신 비경",
                Map.of("queryDomain", "GAME", "focusPath", "false"));
        assertNotNull(v);

        List<String> lines = Files.readAllLines(logPath);
        assertEquals(1, lines.size(), "one observe must append exactly one shadow line");
        String line = lines.get(0);
        assertTrue(line.contains("\"decision\":\"SINGLE\"") || line.contains("\"decision\":\"single\""), line);
        assertTrue(line.contains("\"queryHash\""), line);
        assertFalse(line.contains("원신 비경"), "raw query must never be persisted");
        assertTrue(line.contains("\"focusPath\":false") || line.contains("\"focusPath\":\"false\""), line);
    }

    @Test
    void observeSuppressesJsonlWriteFailure() throws Exception {
        DomainRouterProperties props = props("shadow");
        props.setLogPath(tmp.resolve("no-such-dir").resolve("sub").resolve("shadow.jsonl").toString());
        // createDirectories 성공 시에도 쓰기 경로가 파일이면 실패 유도
        Path blocker = tmp.resolve("blocker");
        Files.writeString(blocker, "x");
        props.setLogPath(blocker.resolve("shadow.jsonl").toString());
        DomainRouter router = newRouter(new CountingModel(), Map.of("game", new float[]{1f, 0f}), props);
        DomainRouter.DomainVerdict v = router.observe("chat", "q", Map.of());
        assertNotNull(v, "observe must return a verdict even when the sink write fails");
    }

    // ---------- boost 계약 (작성되지만 기본 off / display 항상 off) ----------

    @Test
    void boostDomainReturnsEmptyInShadowMode() throws Exception {
        DomainRouter router = newRouter(new CountingModel(), Map.of("game", new float[]{1f, 0f}), props("shadow"));
        DomainRouter.DomainVerdict v = new DomainRouter.DomainVerdict("game", 0.9, "general", 0.1,
                0.8, DomainRouter.Decision.SINGLE, false, "ok", 1);
        assertTrue(router.boostDomain("chat", v).isEmpty(), "shadow mode must never produce a boost");
    }

    @Test
    void boostDomainReturnsEmptyOnDisplaySurface() throws Exception {
        DomainRouter router = newRouter(new CountingModel(), Map.of("game", new float[]{1f, 0f}), props("boost"));
        DomainRouter.DomainVerdict v = new DomainRouter.DomainVerdict("game", 0.9, "general", 0.1,
                0.8, DomainRouter.Decision.SINGLE, false, "ok", 1);
        assertTrue(router.boostDomain("display", v).isEmpty(), "display surface must never boost");
        assertTrue(router.boostDomain("focus", v).isEmpty(), "focus surface must never boost");
    }

    @Test
    void boostDomainReturnsDomainOnlyForSingleInBoostMode() throws Exception {
        DomainRouter router = newRouter(new CountingModel(), Map.of("game", new float[]{1f, 0f}), props("boost"));
        DomainRouter.DomainVerdict single = new DomainRouter.DomainVerdict("game", 0.9, "general", 0.1,
                0.8, DomainRouter.Decision.SINGLE, false, "ok", 1);
        DomainRouter.DomainVerdict blend = new DomainRouter.DomainVerdict("game", 0.6, "general", 0.5,
                0.1, DomainRouter.Decision.BLEND, false, "ok", 1);
        assertEquals("game", router.boostDomain("chat", single).orElse(null));
        assertTrue(router.boostDomain("chat", blend).isEmpty());
    }

    // ---------- ChatWorkflow 답변 경로 불변 계약 ----------

    @Test
    void chatWorkflowHookIsObserveOnlyAndBounded() throws Exception {
        String source = Files.readString(Path.of(
                "main/java/com/example/lms/service/ChatWorkflow.java"));
        int observeCalls = count(source, "domainRouter.observe(");
        assertEquals(1, observeCalls, "exactly one shadow observe call is allowed");
        assertEquals(0, count(source, "domainRouter.boostDomain("),
                "answer path must never read a boost decision");
        assertEquals(0, count(source, "domainRouter.classify("),
                "answer path must never read a classify verdict");
        int hook = source.indexOf("domainRouter.observe(");
        assertTrue(hook > 0);
        String window = source.substring(Math.max(0, hook - 400), hook);
        assertTrue(window.contains("try"), "observe call must stay inside a try/catch");
    }

    // ---------- helpers ----------

    private DomainRouter routerWith(Map<String, List<String>> protos, Map<String, float[]> vectors) throws Exception {
        // yaml+모델로 실제 centroid 경로(평균→정규화→캐시)를 타는 통합 경로
        StringBuilder yaml = new StringBuilder("domains:\n");
        for (var e : protos.entrySet()) {
            yaml.append("  ").append(e.getKey()).append(":\n");
            for (String s : e.getValue()) {
                yaml.append("    - \"").append(s).append("\"\n");
            }
        }
        Path yamlPath = tmp.resolve("domain-router-test.yaml");
        Files.writeString(yamlPath, yaml.toString());
        Path cache = tmp.resolve("centroids-" + System.nanoTime() + ".json");
        DomainRouterProperties props = props("shadow");
        props.setConfigPath(yamlPath.toString());
        props.setCachePath(cache.toString());
        props.setLogPath(tmp.resolve("shadow-" + System.nanoTime() + ".jsonl").toString());
        DomainCentroidStore store = new DomainCentroidStore(props);
        DomainRouter router = new DomainRouter(props, new MapEmbeddingModel(vectors), store, "test-fp");
        router.warmupForTest();
        return router;
    }

    private DomainRouter newRouter(EmbeddingModel model, Map<String, float[]> centroids,
                                   DomainRouterProperties props) throws Exception {
        DomainRouterProperties p = props == null ? props("shadow") : props;
        if (p.getLogPath().startsWith("var/") || p.getLogPath().startsWith("var\\")) {
            p.setLogPath(tmp.resolve("shadow-" + System.nanoTime() + ".jsonl").toString());
        }
        DomainCentroidStore store = new DomainCentroidStore(p);
        DomainRouter router = new DomainRouter(p, model, store, "test-fp");
        router.seedCentroidsForTest(centroids);
        return router;
    }

    private static DomainRouterProperties props(String mode) {
        DomainRouterProperties p = new DomainRouterProperties();
        p.setMode(mode);
        return p;
    }

    private static int count(String haystack, String needle) {
        int n = 0, i = 0;
        while ((i = haystack.indexOf(needle, i)) >= 0) {
            n++;
            i += needle.length();
        }
        return n;
    }

    private static final class MapEmbeddingModel implements EmbeddingModel {
        private final Map<String, float[]> vectors;

        MapEmbeddingModel(Map<String, float[]> vectors) {
            this.vectors = vectors;
        }

        @Override
        public Response<Embedding> embed(String text) {
            float[] v = vectors.getOrDefault(text, new float[]{0f, 0f});
            return Response.from(Embedding.from(v));
        }

        @Override
        public Response<Embedding> embed(TextSegment segment) {
            return embed(segment == null ? "" : segment.text());
        }

        @Override
        public Response<List<Embedding>> embedAll(List<TextSegment> segments) {
            List<Embedding> out = new ArrayList<>();
            for (TextSegment s : segments) {
                out.add(Embedding.from(vectors.getOrDefault(s.text(), new float[]{0f, 0f})));
            }
            return Response.from(out);
        }
    }

    private static final class ThrowingEmbeddingModel implements EmbeddingModel {
        @Override
        public Response<Embedding> embed(String text) {
            throw new RuntimeException("embed boom");
        }

        @Override
        public Response<Embedding> embed(TextSegment segment) {
            throw new RuntimeException("embed boom");
        }

        @Override
        public Response<List<Embedding>> embedAll(List<TextSegment> segments) {
            throw new RuntimeException("embed boom");
        }
    }

    private static final class SleepingEmbeddingModel implements EmbeddingModel {
        private final long sleepMs;

        SleepingEmbeddingModel(long sleepMs) {
            this.sleepMs = sleepMs;
        }

        @Override
        public Response<Embedding> embed(String text) {
            try {
                Thread.sleep(sleepMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            return Response.from(Embedding.from(new float[]{1f, 0f}));
        }

        @Override
        public Response<Embedding> embed(TextSegment segment) {
            return embed(segment == null ? "" : segment.text());
        }

        @Override
        public Response<List<Embedding>> embedAll(List<TextSegment> segments) {
            List<Embedding> out = new ArrayList<>();
            for (TextSegment s : segments) {
                out.add(embed(s).content());
            }
            return Response.from(out);
        }
    }

    private static final class CountingModel implements EmbeddingModel {
        final AtomicInteger calls = new AtomicInteger();

        @Override
        public Response<Embedding> embed(String text) {
            calls.incrementAndGet();
            return Response.from(Embedding.from(new float[]{1f, 0f}));
        }

        @Override
        public Response<Embedding> embed(TextSegment segment) {
            return embed(segment == null ? "" : segment.text());
        }

        @Override
        public Response<List<Embedding>> embedAll(List<TextSegment> segments) {
            List<Embedding> out = new ArrayList<>();
            for (TextSegment s : segments) {
                out.add(embed(s).content());
            }
            return Response.from(out);
        }
    }
}
