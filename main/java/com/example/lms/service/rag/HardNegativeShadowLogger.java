package com.example.lms.service.rag;

import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Shadow collector for hard-negative mining (eval only).
 *
 * Observes the Jev candidate-rerank boundary inside {@link HybridRetriever} and
 * appends one JSON line per candidate that was inside the fused top-k but was
 * demoted out of it (or removed). Lines carry only hashes plus ranks
 * ({@code queryHash}/{@code docHash}); raw query text and raw content are never
 * written.
 *
 * Disabled by default via {@code hard_negative.shadow.enabled=false}; when
 * disabled every entry point returns before touching the candidate lists, so
 * the answer path is byte-identical. All I/O is fail-soft.
 */
@Component
public class HardNegativeShadowLogger {

    private static final Logger log = LoggerFactory.getLogger(HardNegativeShadowLogger.class);

    private final boolean enabled;
    private final Path outputPath;
    private final int topK;
    private final int minDrop;

    @Autowired
    public HardNegativeShadowLogger(Environment env) {
        this(boolProp(env, "hard_negative.shadow.enabled", false),
                Paths.get(env.getProperty("hard_negative.shadow.path",
                        "data/eval/hard-negative/mined_shadow.jsonl")),
                intProp(env, "hard_negative.shadow.top-k", 10),
                intProp(env, "hard_negative.shadow.min-drop", 1));
    }

    public HardNegativeShadowLogger(boolean enabled, Path outputPath, int topK, int minDrop) {
        this.enabled = enabled;
        this.outputPath = outputPath;
        this.topK = Math.max(1, topK);
        this.minDrop = Math.max(1, minDrop);
    }

    public boolean enabled() {
        return enabled;
    }

    /**
     * Append demotion observations. Pure observation: {@code before} and
     * {@code after} are read, never mutated; the returned list of the caller is
     * whatever Jev produced.
     */
    public void logDemotions(String query, List<Content> before, List<Content> after) {
        if (!enabled || before == null || before.isEmpty()) {
            return;
        }
        try {
            Map<String, Integer> afterRank = indexById(after);
            String qHash = SafeRedactor.hashValue(query == null ? "" : query);
            String ts = Instant.now().toString();
            List<String> lines = new ArrayList<>();
            int limit = Math.min(topK, before.size());
            for (int i = 0; i < limit; i++) {
                String id = contentId(before.get(i));
                Integer ar = afterRank.get(id);
                boolean evicted = (ar == null);
                int drop = evicted ? Integer.MAX_VALUE : (ar - i);
                if (evicted || drop >= minDrop) {
                    lines.add("{\"queryHash\":\"" + qHash + "\""
                            + ",\"docHash\":\"" + id + "\""
                            + ",\"beforeRank\":" + i
                            + ",\"afterRank\":" + (evicted ? -1 : ar)
                            + ",\"ts\":\"" + ts + "\"}");
                }
            }
            if (lines.isEmpty()) {
                return;
            }
            Path parent = outputPath.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Files.write(outputPath, lines, StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (Exception e) {
            log.debug("[HardNegativeShadow] fail-soft errorHash={}",
                    SafeRedactor.hashValue(String.valueOf(e)));
        }
    }

    private static Map<String, Integer> indexById(List<Content> xs) {
        Map<String, Integer> out = new LinkedHashMap<>();
        if (xs == null) {
            return out;
        }
        for (int i = 0; i < xs.size(); i++) {
            out.putIfAbsent(contentId(xs.get(i)), i);
        }
        return out;
    }

    /** Stable doc identity: metadata doc id if present, else hash of the text. */
    static String contentId(Content c) {
        try {
            if (c != null) {
                Map<String, Object> cm = contentMetadata(c);
                for (String k : new String[]{"docId", "doc_id", "id", "documentId", "sourceId"}) {
                    Object v = cm.get(k);
                    if (v != null && !String.valueOf(v).isBlank()) {
                        return SafeRedactor.hashValue("doc:" + v);
                    }
                }
                if (c.textSegment() != null) {
                    Map<String, Object> sm = new LinkedHashMap<>();
                    c.textSegment().metadata().toMap().forEach(sm::put);
                    for (String k : new String[]{"docId", "doc_id", "id", "documentId", "source"}) {
                        Object v = sm.get(k);
                        if (v != null && !String.valueOf(v).isBlank()) {
                            return SafeRedactor.hashValue("seg:" + k + ":" + v);
                        }
                    }
                    String t = c.textSegment().text();
                    if (t != null) {
                        return SafeRedactor.hashValue("text:" + t);
                    }
                }
            }
        } catch (Exception ignore) {
            // fall through to identity hash
        System.getLogger(HardNegativeShadowLogger.class.getName()).log(System.Logger.Level.DEBUG,"segment hash derivation failed; identity-hash fallback used",ignore);}
        return SafeRedactor.hashValue("content:" + System.identityHashCode(c));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> contentMetadata(Content c) {
        Map<String, Object> out = new LinkedHashMap<>();
        try {
            Object md = c.metadata();
            if (md instanceof Map) {
                ((Map<String, Object>) md).forEach(out::put);
            }
        } catch (Exception ignore) {
            // metadata is optional
        System.getLogger(HardNegativeShadowLogger.class.getName()).log(System.Logger.Level.DEBUG,"content metadata read failed; empty metadata used",ignore);}
        return out;
    }

    private static boolean boolProp(Environment env, String key, boolean def) {
        return Boolean.parseBoolean(env.getProperty(key, String.valueOf(def)));
    }

    private static int intProp(Environment env, String key, int def) {
        try {
            return Integer.parseInt(env.getProperty(key, String.valueOf(def)).trim());
        } catch (Exception e) {
            return def;
        }
    }
}
