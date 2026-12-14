package com.example.lms.learning.ops;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.time.Instant;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Admin-bounded reader for SOL 6.2 x 5 / Devin x 20 dual fixed/adaptive quantitative evaluation snapshots.
 * Validates schema, allowlists top-level response fields, and never fabricates metrics when unavailable.
 */
@Service
public class OrchestrationEvaluationReadService {

    private static final String REPORT_PATH_PROP = "awx.orch.eval.report-path";
    private static final String DEFAULT_REPORT_PATH = "var/orch-eval/latest-adaptive-eval.json";
    private static final String EXPECTED_SCHEMA = "awx.orch.adaptive-quant-eval.v1";
    private static final List<String> ALLOWED_TOP_LEVEL_KEYS = List.of(
            "available",
            "schema",
            "generatedAtUtc",
            "evidenceMode",
            "cohortSummary",
            "observedCohortEvidence",
            "activeFormula",
            "comboScorecards",
            "comboComparisonTable",
            "orchestrationFlow",
            "trendSeries",
            "receiptLinks",
            "otelAttributesTemplate",
            "knowledgeCatalogStaging"
    );
    private static final long MAX_REPORT_BYTES = 2L * 1024L * 1024L;
    private static final long CACHE_TTL_MS = 5_000L;
    private static final Pattern SECRET_GUARD = Pattern.compile(
            "(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{16,}|gh[pousr]_[A-Za-z0-9]{12,}|Bearer\\s+[A-Za-z0-9._~+/=-]{10,})"
    );

    private final Environment env;
    private final ObjectMapper objectMapper;
    private volatile CachedSnapshot cached;

    public OrchestrationEvaluationReadService(Path fixedPath, ObjectMapper objectMapper) {
        this.env = null;
        this.objectMapper = objectMapper == null ? new ObjectMapper() : objectMapper;
        this.fixedOverridePath = fixedPath;
    }

    private Path fixedOverridePath;

    @Autowired
    public OrchestrationEvaluationReadService(Environment env, ObjectMapper objectMapper) {
        this.env = env;
        this.objectMapper = objectMapper == null ? new ObjectMapper() : objectMapper;
    }

    public Map<String, Object> readLatestEvaluation() {
        Path reportPath = resolveReportPath();
        if (reportPath == null || !Files.isRegularFile(reportPath) || Files.isSymbolicLink(reportPath)) {
            return unavailable("evaluation_snapshot_not_found");
        }
        try {
            long size = Files.size(reportPath);
            if (size <= 0L || size > MAX_REPORT_BYTES) {
                return unavailable(size <= 0L ? "evaluation_snapshot_empty" : "evaluation_snapshot_too_large");
            }
            long mtimeMs = Files.getLastModifiedTime(reportPath).toMillis();
            long nowMs = System.currentTimeMillis();
            CachedSnapshot snap = this.cached;
            if (snap != null && snap.mtimeMs() == mtimeMs && (nowMs - snap.loadedAtMs()) <= CACHE_TTL_MS) {
                return snap.payload();
            }
            String raw = Files.readString(reportPath, StandardCharsets.UTF_8);
            if (SECRET_GUARD.matcher(raw).find()) {
                return unavailable("redaction_guard_blocked");
            }
            Map<String, Object> parsed = objectMapper.readValue(raw, new TypeReference<LinkedHashMap<String, Object>>() {});
            if (parsed == null || !Boolean.TRUE.equals(parsed.get("available"))) {
                return unavailable("evaluation_snapshot_marked_unavailable");
            }
            if (!EXPECTED_SCHEMA.equals(parsed.get("schema"))) {
                return unavailable("evaluation_snapshot_invalid_schema");
            }
            Map<String, Object> allowlisted = new LinkedHashMap<>();
            for (String key : ALLOWED_TOP_LEVEL_KEYS) {
                if (parsed.containsKey(key)) {
                    allowlisted.put(key, parsed.get(key));
                }
            }
            Map<String, Object> safeCopy = Collections.unmodifiableMap(allowlisted);
            this.cached = new CachedSnapshot(mtimeMs, nowMs, safeCopy);
            return safeCopy;
        } catch (IOException | RuntimeException ex) {
            return unavailable("evaluation_snapshot_parse_failed");
        }
    }

    private Path resolveReportPath() {
        if (fixedOverridePath != null) {
            return fixedOverridePath;
        }
        String configured = env == null ? DEFAULT_REPORT_PATH : env.getProperty(REPORT_PATH_PROP, DEFAULT_REPORT_PATH);
        String trimmed = configured == null || configured.isBlank() ? DEFAULT_REPORT_PATH : configured.trim();
        try {
            return Path.of(trimmed).normalize();
        } catch (InvalidPathException ex) {
            return null;
        }
    }

    private static Map<String, Object> unavailable(String reason) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("available", false);
        out.put("reason", reason);
        out.put("checkedAt", Instant.now().toString());
        return Collections.unmodifiableMap(out);
    }

    private record CachedSnapshot(long mtimeMs, long loadedAtMs, Map<String, Object> payload) {
    }
}
