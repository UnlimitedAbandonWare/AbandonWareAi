package com.example.lms.routing.domain;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;
import org.yaml.snakeyaml.LoaderOptions;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * 도메인 프로토타입 yaml → 임베딩 centroid 집합.
 * 부팅 시 1회 계산 후 var/domain-router/centroids.json에 캐시하고,
 * yaml sha256 + 임베딩 fingerprint가 일치할 때만 캐시를 재사용한다.
 * 모든 실패는 Optional.empty()로 fail-soft — 호출부는 general 판정으로 기록한다.
 */
final class DomainCentroidStore {

    private static final Logger log = LoggerFactory.getLogger(DomainCentroidStore.class);
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final String SCHEMA = "awx.domain-router.centroids.v1";

    private final DomainRouterProperties props;

    DomainCentroidStore(DomainRouterProperties props) {
        this.props = props;
    }

    /** yaml에서 읽은 라우팅 설정 덩어리 (없는 키는 null/빈 맵). */
    record YamlSpec(Boolean enabled, String mode, Integer timeoutMs,
                    Double single, Double margin, Double blend,
                    Map<String, List<String>> domains) {
    }

    record Centroids(Map<String, float[]> vectors, String source, String yamlSha256) {
    }

    /** yaml 스펙만 읽는다 (임베딩 호출 없음). 실패 시 빈 스펙. */
    YamlSpec readSpec(Path yamlPath) {
        try {
            byte[] bytes = Files.readAllBytes(yamlPath);
            return parseSpec(bytes);
        } catch (IOException | RuntimeException e) {
            log.debug("[AWX][domain-router] spec read failed type={}", e.getClass().getSimpleName());
            return new YamlSpec(null, null, null, null, null, null, Map.of());
        }
    }

    /**
     * centroid를 확보한다. 캐시 일치 → cache, 아니면 임베딩 재계산 → computed.
     * 어느 단계든 실패하면 Optional.empty().
     */
    Optional<Centroids> load(Path yamlPath, Path cachePath, String fingerprint, EmbeddingModel model) {
        byte[] yamlBytes;
        try {
            yamlBytes = Files.readAllBytes(yamlPath);
        } catch (IOException e) {
            log.debug("[AWX][domain-router] yaml missing path={}", yamlPath);
            return Optional.empty();
        }
        YamlSpec spec;
        String sha;
        try {
            spec = parseSpec(yamlBytes);
            sha = sha256(yamlBytes);
        } catch (RuntimeException e) {
            log.debug("[AWX][domain-router] yaml parse failed type={}", e.getClass().getSimpleName());
            return Optional.empty();
        }
        if (spec.domains().isEmpty()) {
            log.debug("[AWX][domain-router] yaml has no domains");
            return Optional.empty();
        }
        Optional<Centroids> cached = readCache(cachePath, sha, fingerprint, spec.domains().keySet());
        if (cached.isPresent()) {
            return cached;
        }
        if (model == null) {
            return Optional.empty();
        }
        Map<String, float[]> computed = new LinkedHashMap<>();
        for (Map.Entry<String, List<String>> e : spec.domains().entrySet()) {
            List<TextSegment> segments = new ArrayList<>();
            for (String s : e.getValue()) {
                if (s != null && !s.isBlank()) {
                    segments.add(TextSegment.from(s.strip()));
                }
            }
            if (segments.isEmpty()) {
                continue;
            }
            List<Embedding> vectors = model.embedAll(segments).content();
            if (vectors == null || vectors.isEmpty()) {
                log.debug("[AWX][domain-router] empty embedAll domain={}", e.getKey());
                return Optional.empty();
            }
            computed.put(e.getKey(), centroidOf(vectors));
        }
        if (computed.isEmpty()) {
            return Optional.empty();
        }
        writeCache(cachePath, sha, fingerprint, computed);
        return Optional.of(new Centroids(Map.copyOf(computed), "computed", sha));
    }

    private Optional<Centroids> readCache(Path cachePath, String sha, String fingerprint,
                                          java.util.Set<String> domains) {
        try {
            if (!Files.isRegularFile(cachePath)) {
                return Optional.empty();
            }
            JsonNode root = MAPPER.readTree(Files.readAllBytes(cachePath));
            if (!SCHEMA.equals(root.path("schema").asText())
                    || !sha.equals(root.path("yamlSha256").asText())
                    || !fingerprint.equals(root.path("fingerprint").asText())) {
                return Optional.empty();
            }
            JsonNode node = root.path("centroids");
            Map<String, float[]> out = new LinkedHashMap<>();
            for (String d : domains) {
                JsonNode arr = node.path(d);
                if (!arr.isArray() || arr.isEmpty()) {
                    return Optional.empty();
                }
                float[] v = new float[arr.size()];
                for (int i = 0; i < arr.size(); i++) {
                    v[i] = (float) arr.get(i).asDouble();
                }
                out.put(d, v);
            }
            return Optional.of(new Centroids(Map.copyOf(out), "cache", sha));
        } catch (IOException | RuntimeException e) {
            log.debug("[AWX][domain-router] cache read failed type={}", e.getClass().getSimpleName());
            return Optional.empty();
        }
    }

    private void writeCache(Path cachePath, String sha, String fingerprint, Map<String, float[]> centroids) {
        try {
            Files.createDirectories(cachePath.getParent());
            ObjectNode root = MAPPER.createObjectNode();
            root.put("schema", SCHEMA);
            root.put("yamlSha256", sha);
            root.put("fingerprint", fingerprint);
            root.put("builtAt", java.time.Instant.now().toString());
            ObjectNode map = root.putObject("centroids");
            for (Map.Entry<String, float[]> e : centroids.entrySet()) {
                var arr = map.putArray(e.getKey());
                for (float f : e.getValue()) {
                    arr.add(f);
                }
            }
            Files.write(cachePath, MAPPER.writerWithDefaultPrettyPrinter().writeValueAsBytes(root));
        } catch (IOException | RuntimeException e) {
            log.debug("[AWX][domain-router] cache write failed type={}", e.getClass().getSimpleName());
        }
    }

    /** 각 문장 벡터를 정규화 후 평균 내고 다시 정규화 — 코사인은 단위벡터 내적. */
    static float[] centroidOf(List<Embedding> embeddings) {
        int dim = -1;
        double[] acc = null;
        int used = 0;
        for (Embedding e : embeddings) {
            if (e == null || e.vector() == null || e.vector().length == 0) {
                continue;
            }
            float[] v = e.vector();
            if (dim < 0) {
                dim = v.length;
                acc = new double[dim];
            }
            if (v.length != dim) {
                continue; // 차원 불일치 문장은 섞지 않는다
            }
            double n = norm(v);
            if (n <= 0) {
                continue;
            }
            for (int i = 0; i < dim; i++) {
                acc[i] += v[i] / n;
            }
            used++;
        }
        if (acc == null || used == 0) {
            return new float[0];
        }
        float[] out = new float[dim];
        double n = 0;
        for (double a : acc) {
            n += a * a;
        }
        n = Math.sqrt(n);
        for (int i = 0; i < dim; i++) {
            out[i] = n > 0 ? (float) (acc[i] / n) : 0f;
        }
        return out;
    }

    static double norm(float[] v) {
        double n = 0;
        for (float f : v) {
            n += f * f;
        }
        return Math.sqrt(n);
    }

    private static YamlSpec parseSpec(byte[] yamlBytes) {
        Object loaded = new Yaml(new SafeConstructor(new LoaderOptions()))
                .load(new String(yamlBytes, StandardCharsets.UTF_8));
        if (!(loaded instanceof Map)) {
            return new YamlSpec(null, null, null, null, null, null, Map.of());
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> root = (Map<String, Object>) loaded;
        Boolean enabled = root.get("enabled") instanceof Boolean b ? b : null;
        String mode = root.get("mode") instanceof String m ? m : null;
        Integer timeout = num(root.get("timeoutMs"));
        Double single = null, margin = null, blend = null;
        if (root.get("thresholds") instanceof Map<?, ?> t) {
            single = dbl(t.get("single"));
            margin = dbl(t.get("margin"));
            blend = dbl(t.get("blend"));
        }
        Map<String, List<String>> domains = new LinkedHashMap<>();
        if (root.get("domains") instanceof Map<?, ?> dmap) {
            for (Map.Entry<?, ?> e : dmap.entrySet()) {
                if (!(e.getKey() instanceof String name) || !(e.getValue() instanceof List<?> raw)) {
                    continue;
                }
                List<String> sentences = new ArrayList<>();
                for (Object o : raw) {
                    if (o instanceof String s && !s.isBlank()) {
                        sentences.add(s);
                    }
                }
                domains.put(name.trim().toLowerCase(java.util.Locale.ROOT), List.copyOf(sentences));
            }
        }
        return new YamlSpec(enabled, mode, timeout, single, margin, blend, domains);
    }

    private static Integer num(Object o) {
        return o instanceof Number n ? n.intValue() : null;
    }

    private static Double dbl(Object o) {
        return o instanceof Number n ? n.doubleValue() : null;
    }

    static String sha256(byte[] bytes) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(bytes);
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) {
                sb.append(Character.forDigit((b >> 4) & 0xF, 16)).append(Character.forDigit(b & 0xF, 16));
            }
            return sb.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException("sha256_missing", e);
        }
    }

    static Path resolvePath(String configured) {
        return Paths.get(configured == null || configured.isBlank() ? "configs/domain-router.yaml" : configured);
    }
}
