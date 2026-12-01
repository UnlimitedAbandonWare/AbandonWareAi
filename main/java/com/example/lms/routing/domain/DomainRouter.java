package com.example.lms.routing.domain;

import com.example.lms.vector.EmbeddingFingerprint;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.model.embedding.EmbeddingModel;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.annotation.Autowired;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.event.EventListener;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/**
 * 임베딩 centroid 기반 도메인 판정기 (Jev 도메인 라우팅 shadow 모드).
 *
 * 판정은 [AWX][domain-router] 로그와 var/domain-router/shadow.jsonl에만 남긴다.
 * observe()는 호출 경로(프롬프트/검색/답변)에 어떤 값도 돌려주지 않고 예외도
 * 전파하지 않는다 — 하드 라우팅 금지, boost는 작성됐지만 기본 off이며
 * display/focus 표면에서는 절대 boost를 내지 않는다.
 *
 * 값 해석 순서: Spring property(domain.router.*) > domain-router.yaml > 내장 기본값.
 */
@Service
public class DomainRouter {

    private static final Logger log = LoggerFactory.getLogger(DomainRouter.class);
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final String SCHEMA = "awx.domain-router.shadow.v1";

    public enum Decision {
        SINGLE, BLEND, GENERAL
    }

    /**
     * 한 건의 도메인 판정 결과. verdict 필드는 관측 전용 — 답변 경로는 읽지 않는다.
     * hedgeCandidate=true 는 ANSWER_HEDGED 후보 기록용(점수 하한 미달/도메인 불일치).
     */
    public record DomainVerdict(String topDomain, double topScore, String secondDomain,
                                double secondScore, double margin, Decision decision,
                                boolean hedgeCandidate, String reasonCode, long latencyMs) {
        public static DomainVerdict off(long latencyMs) {
            return new DomainVerdict(null, 0.0, null, 0.0, 0.0, Decision.GENERAL, false, "off", latencyMs);
        }

        public static DomainVerdict general(String reasonCode, long latencyMs) {
            // 점수 하한 미달·미판정은 ANSWER_HEDGED 후보로 기록한다
            boolean hedge = !"off".equals(reasonCode) && !"empty_query".equals(reasonCode);
            return new DomainVerdict(null, 0.0, null, 0.0, 0.0, Decision.GENERAL, hedge, reasonCode, latencyMs);
        }
    }

    private final DomainRouterProperties props;
    private final EmbeddingModel embeddingModel;
    private final DomainCentroidStore store;
    private final EmbeddingFingerprint fingerprint;
    private final Environment env;
    private final String testFingerprint;
    private final ExecutorService embedExec;
    private final Object writeLock = new Object();

    private volatile Map<String, float[]> centroids = Map.of();
    private volatile DomainCentroidStore.YamlSpec spec = new DomainCentroidStore.YamlSpec(
            null, null, null, null, null, null, Map.of());

    @Autowired
    public DomainRouter(DomainRouterProperties props,
                        @Lazy EmbeddingModel embeddingModel,
                        EmbeddingFingerprint fingerprint,
                        Environment env) {
        this(props, embeddingModel, new DomainCentroidStore(props), fingerprint, env, null);
    }

    /** 테스트 전용 생성자 — fingerprint를 문자열로 직접 주입한다(env 없음). */
    DomainRouter(DomainRouterProperties props, EmbeddingModel embeddingModel,
                 DomainCentroidStore store, String fingerprint) {
        this(props, embeddingModel, store, null, null, fingerprint);
    }

    private DomainRouter(DomainRouterProperties props, EmbeddingModel embeddingModel,
                         DomainCentroidStore store, EmbeddingFingerprint fingerprint,
                         Environment env, String testFingerprint) {
        this.props = props;
        this.embeddingModel = embeddingModel;
        this.store = store;
        this.fingerprint = fingerprint;
        this.env = env;
        this.testFingerprint = testFingerprint;
        this.embedExec = Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "domain-router-embed");
            t.setDaemon(true);
            return t;
        });
    }

    @EventListener(ApplicationReadyEvent.class)
    void warmup() {
        try {
            spec = store.readSpec(configPath());
            embedExec.submit(this::loadCentroidsQuietly);
        } catch (RuntimeException e) {
            log.debug("[AWX][domain-router] warmup suppressed type={}", e.getClass().getSimpleName());
        }
    }

    /** 테스트 전용 동기 경로 — 스펙 로드 + centroid 확보를 즉시 완료한다. */
    void warmupForTest() {
        spec = store.readSpec(configPath());
        loadCentroidsQuietly();
    }

    /** 테스트 전용 — centroid를 직접 주입한다. */
    void seedCentroidsForTest(Map<String, float[]> seeds) {
        centroids = Map.copyOf(seeds);
    }

    private void loadCentroidsQuietly() {
        try {
            centroids = store.load(configPath(), cachePath(), fingerprint(), embeddingModel)
                    .map(DomainCentroidStore.Centroids::vectors)
                    .orElse(Map.of());
            log.info("[AWX][domain-router] centroids ready domains={} empty={}",
                    centroids.size(), centroids.isEmpty());
        } catch (RuntimeException e) {
            log.debug("[AWX][domain-router] centroid load failed type={}", e.getClass().getSimpleName());
        }
    }

    // ---------- 값 해석: property > yaml > 기본값 ----------

    private String prop(String key) {
        return env != null ? env.getProperty("domain.router." + key) : null;
    }

    public String mode() {
        String resolved = prop("mode") != null ? prop("mode")
                : (env == null && props.getMode() != null ? props.getMode()
                : (spec.mode() != null ? spec.mode() : "shadow"));
        String m = resolved.trim().toLowerCase(java.util.Locale.ROOT);
        return ("off".equals(m) || "boost".equals(m)) ? m : "shadow";
    }

    private boolean enabled() {
        String raw = prop("enabled");
        if (raw != null) {
            return Boolean.parseBoolean(raw.trim());
        }
        if (env == null) {
            return props.isEnabled();
        }
        return spec.enabled() == null || spec.enabled();
    }

    private int timeoutMs() {
        String raw = prop("timeout-ms");
        if (raw != null) {
            try {
                return clamp(Integer.parseInt(raw.trim()), 50, 2000);
            } catch (NumberFormatException ignore) {
                // 잘못된 숫자는 yaml/기본값으로
            System.getLogger(DomainRouter.class.getName()).log(System.Logger.Level.DEBUG,"domain router timeout-ms override unparsable",ignore);}
        }
        int v = env == null ? props.getTimeoutMs()
                : (spec.timeoutMs() != null ? spec.timeoutMs() : props.getTimeoutMs());
        return clamp(v, 50, 2000);
    }

    private double singleThreshold() {
        return numProp("single-threshold", spec.single(), props.getSingleThreshold(), 0.80);
    }

    private double marginMin() {
        return numProp("margin-min", spec.margin(), props.getMarginMin(), 0.15);
    }

    private double blendMin() {
        return numProp("blend-min", spec.blend(), props.getBlendMin(), 0.50);
    }

    private double numProp(String key, Double yamlVal, double propsVal, double def) {
        String raw = prop(key);
        if (raw != null) {
            try {
                return Double.parseDouble(raw.trim());
            } catch (NumberFormatException ignore) {
                // yaml/기본값으로
            System.getLogger(DomainRouter.class.getName()).log(System.Logger.Level.DEBUG,"domain router numeric override unparsable",ignore);}
        }
        if (env == null) {
            return propsVal;
        }
        return yamlVal != null ? yamlVal : def;
    }

    private static int clamp(int v, int lo, int hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    // ---------- 판정 ----------

    /**
     * 임계값 규칙: top>=single && margin>=marginMin -> SINGLE,
     * top>=blendMin -> BLEND, 그 외 GENERAL.
     */
    static Decision decide(double top, double second, double singleThreshold,
                           double marginMin, double blendMin) {
        double margin = top - second;
        if (top >= singleThreshold && margin >= marginMin) {
            return Decision.SINGLE;
        }
        if (top >= blendMin) {
            return Decision.BLEND;
        }
        return Decision.GENERAL;
    }

    /**
     * 질의의 도메인 판정만 계산한다. 절대 예외를 던지지 않는다.
     */
    public DomainVerdict classify(String query) {
        long start = System.nanoTime();
        if (!enabled() || "off".equals(mode())) {
            return DomainVerdict.off(elapsedMs(start));
        }
        Map<String, float[]> vectors = centroids;
        if (vectors.isEmpty()) {
            return DomainVerdict.general("centroids_unavailable", elapsedMs(start));
        }
        if (query == null || query.isBlank()) {
            return DomainVerdict.general("empty_query", elapsedMs(start));
        }
        float[] qv;
        try {
            qv = embedBounded(query, timeoutMs());
        } catch (RuntimeException e) {
            return DomainVerdict.general("embed_failed", elapsedMs(start));
        }
        if (qv == null) {
            return DomainVerdict.general("timeout", elapsedMs(start));
        }
        if (qv.length == 0) {
            return DomainVerdict.general("empty_vector", elapsedMs(start));
        }
        String top = null, second = null;
        double topScore = -1, secondScore = -1;
        for (Map.Entry<String, float[]> e : vectors.entrySet()) {
            double s = cosine(qv, e.getValue());
            if (s > topScore) {
                second = top;
                secondScore = topScore;
                top = e.getKey();
                topScore = s;
            } else if (s > secondScore) {
                second = e.getKey();
                secondScore = s;
            }
        }
        double margin = topScore - Math.max(secondScore, 0.0);
        Decision d = decide(topScore, secondScore < 0 ? 0.0 : secondScore,
                singleThreshold(), marginMin(), blendMin());
        boolean hedge = topScore < blendMin();
        return new DomainVerdict(top, topScore, second, Math.max(secondScore, 0.0),
                margin, d, hedge, "ok", elapsedMs(start));
    }

    /**
     * 임베딩을 timeoutMs로 바운드 호출. timeout/실패 시 null.
     * 호출 스레드를 300ms 이상 막지 않는 것이 계약 — provider 자체 타임아웃(30s)과 무관.
     */
    private float[] embedBounded(String query, int timeoutMs) {
        try {
            Future<float[]> f = embedExec.submit(() -> {
                var resp = embeddingModel.embed(query);
                return resp == null || resp.content() == null ? null : resp.content().vector();
            });
            float[] v = f.get(Math.max(50, timeoutMs), TimeUnit.MILLISECONDS);
            if (v == null) {
                throw new IllegalStateException("embed_null");
            }
            return v;
        } catch (java.util.concurrent.TimeoutException te) {
            return null; // timeout
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("embed_interrupted", ie);
        } catch (java.util.concurrent.ExecutionException ee) {
            throw new IllegalStateException("embed_failed", ee);
        }
    }

    // ---------- 관측 (기록 전용) ----------

    /**
     * 판정을 로그와 JSONL에만 남긴다. 호출부가 예외를 받지 않도록 모든 실패를 흡수한다.
     * 반환값은 테스트·디버그 관측용 — 답변 경로는 읽지 않는다.
     */
    public DomainVerdict observe(String surface, String query, Map<String, String> meta) {
        DomainVerdict verdict;
        try {
            verdict = classify(query);
        } catch (RuntimeException e) {
            verdict = DomainVerdict.general("classify_error", 0);
        }
        try {
            writeShadowLine(surface, query, verdict, meta == null ? Map.of() : meta);
        } catch (RuntimeException e) {
            log.debug("[AWX][domain-router] sink write suppressed type={}", e.getClass().getSimpleName());
        }
        try {
            log.info("[AWX][domain-router] surface={} mode={} top={} score={} margin={} decision={} hedge={} latencyMs={} reason={}",
                    surface, mode(), verdict.topDomain(), fmt(verdict.topScore()),
                    fmt(verdict.margin()), verdict.decision(), verdict.hedgeCandidate(),
                    verdict.latencyMs(), verdict.reasonCode());
        } catch (RuntimeException e) {
            log.debug("[AWX][domain-router] log suppressed type={}", e.getClass().getSimpleName());
        }
        return verdict;
    }

    private void writeShadowLine(String surface, String query, DomainVerdict v, Map<String, String> meta) {
        try {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("schema", SCHEMA);
            row.put("ts", Instant.now().toString());
            row.put("id", UUID.randomUUID().toString().substring(0, 8));
            row.put("surface", surface);
            row.put("mode", mode());
            row.put("top", v.topDomain());
            row.put("score", v.topScore());
            row.put("second", v.secondDomain());
            row.put("secondScore", v.secondScore());
            row.put("margin", v.margin());
            row.put("decision", v.decision().name());
            row.put("hedgeCandidate", v.hedgeCandidate());
            row.put("reason", v.reasonCode());
            row.put("latencyMs", v.latencyMs());
            row.put("queryHash", queryHash(query));
            row.put("queryLen", query == null ? 0 : query.length());
            String heuristic = meta.get("queryDomain");
            if (heuristic != null) {
                row.put("queryDomain", heuristic);
                row.put("heuristicAgree", heuristicAgree(v.topDomain(), heuristic));
            }
            row.put("focusPath", "true".equalsIgnoreCase(meta.get("focusPath")));
            if (fingerprint != null) {
                row.put("provider", fingerprint.provider());
                row.put("model", fingerprint.model());
                row.put("dim", fingerprint.dimensions());
            }
            synchronized (writeLock) {
                Path path = logPath();
                Files.createDirectories(path.getParent());
                Files.writeString(path, MAPPER.writeValueAsString(row) + "\n",
                        StandardCharsets.UTF_8,
                        java.nio.file.StandardOpenOption.CREATE,
                        java.nio.file.StandardOpenOption.APPEND);
            }
        } catch (IOException | RuntimeException e) {
            log.debug("[AWX][domain-router] shadow line write failed type={}", e.getClass().getSimpleName());
        }
    }

    /** 라우터 도메인 → 휴리스틱 QueryDomain 대응 (근사치, 기록 전용). */
    static Boolean heuristicAgree(String routerDomain, String queryDomain) {
        if (routerDomain == null || queryDomain == null) {
            return null;
        }
        String mapped = switch (routerDomain) {
            case "game" -> "GAME";
            case "subculture" -> "SUBCULTURE";
            case "study" -> "STUDY";
            case "tech" -> "STUDY"; // QueryDomain에 tech 없음 — 지식/학습에 근사 대응
            case "sensitive" -> "SENSITIVE";
            default -> "GENERAL";
        };
        return mapped.equalsIgnoreCase(queryDomain);
    }

    // ---------- boost (작성됨, 기본 off / display 항상 off) ----------

    /**
     * soft boost 후보 도메인. mode=boost && decision==SINGLE && 비 display/focus 표면일 때만 값을 낸다.
     * 현재 어떤 호출부도 이 값을 읽지 않는다 — 승격 평가 전까지 기록 전용.
     */
    public Optional<String> boostDomain(String surface, DomainVerdict verdict) {
        if (!"boost".equals(mode()) || verdict == null || verdict.decision() != Decision.SINGLE) {
            return Optional.empty();
        }
        String s = surface == null ? "" : surface.toLowerCase(java.util.Locale.ROOT);
        if ("display".equals(s) || "focus".equals(s) || "cue".equals(s) || "conversate".equals(s)) {
            return Optional.empty();
        }
        return Optional.ofNullable(verdict.topDomain());
    }

    // ---------- 경로·식별자 ----------

    private Path configPath() {
        return DomainCentroidStore.resolvePath(props.getConfigPath());
    }

    private Path cachePath() {
        return Path.of(props.getCachePath());
    }

    private Path logPath() {
        return Path.of(props.getLogPath());
    }

    private String fingerprint() {
        return fingerprint != null ? fingerprint.fingerprint()
                : (testFingerprint != null ? testFingerprint : "unknown");
    }

    private static String queryHash(String query) {
        if (query == null) {
            return "";
        }
        String sha = DomainCentroidStore.sha256(query.getBytes(StandardCharsets.UTF_8));
        return sha.length() > 16 ? sha.substring(0, 16) : sha;
    }

    private static double cosine(float[] a, float[] b) {
        if (a == null || b == null || a.length == 0 || b.length == 0 || a.length != b.length) {
            return 0.0;
        }
        double dot = 0, na = 0, nb = 0;
        for (int i = 0; i < a.length; i++) {
            dot += (double) a[i] * b[i];
            na += (double) a[i] * a[i];
            nb += (double) b[i] * b[i];
        }
        double denom = Math.sqrt(na) * Math.sqrt(nb);
        return denom > 0 ? dot / denom : 0.0;
    }

    private static long elapsedMs(long startNano) {
        return (System.nanoTime() - startNano) / 1_000_000L;
    }

    private static String fmt(double v) {
        return String.format(java.util.Locale.ROOT, "%.4f", v);
    }

    @PreDestroy
    void close() {
        embedExec.shutdownNow();
    }
}
