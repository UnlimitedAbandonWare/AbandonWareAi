package com.abandonware.ai.agent.tool;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;

public class AgentToolArtifactWriter {
    private static final int MAX_INDEXED_ARTIFACTS = 512;

    private record ArtifactRecord(
            String scopeHash,
            String family,
            String idHint,
            String artifactId,
            String sha256,
            int sizeBytes,
            long createdAtMillis,
            Path filePath) {}

    private final ObjectMapper objectMapper;
    private final Object indexLock = new Object();
    private final Map<String, ArtifactRecord> artifactIndex = Collections.synchronizedMap(
            new LinkedHashMap<>(128, 0.75f, true) {
                @Override
                protected boolean removeEldestEntry(Map.Entry<String, ArtifactRecord> eldest) {
                    return size() > MAX_INDEXED_ARTIFACTS;
                }
            });

    public AgentToolArtifactWriter() {
        this.objectMapper = new ObjectMapper()
                .enable(SerializationFeature.INDENT_OUTPUT)
                .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
        try {
            this.objectMapper.findAndRegisterModules();
        } catch (Throwable ignore) {
            traceSuppressed("mapperModules", ignore);
            // best-effort
        }
    }

    public Map<String, Object> write(String family, String idHint, Object payload) {
        return writeScoped(null, family, idHint, payload);
    }

    /**
     * Canonicalizes map key ordering prior to redaction, writes content-addressed artifacts
     * isolated by {@code scopeOwner}, and reuses an identical verified on-disk artifact if present.
     */
    public Map<String, Object> writeScoped(String scopeOwner, String family, String idHint, Object payload) {
        try {
            String safeFamily = safeSegment(family, "tool");
            String safeId = safeSegment(idHint, "artifact");
            String scopeHash = scopeHash(scopeOwner);
            Path dir = scopeDirectory(safeFamily, scopeOwner, scopeHash);
            Files.createDirectories(dir);

            Object canonicalInput = canonicalizeStructure(payload);
            Object sanitized = SafeRedactor.diagnosticValue("artifactPayload", canonicalInput, 4000);
            Object canonicalSanitized = canonicalizeStructure(sanitized);
            byte[] bytes = objectMapper.writeValueAsBytes(canonicalSanitized);
            String hash = sha256(bytes);
            String artifactId = hash.substring(0, 12);

            Path file = dir.resolve(safeId + "-" + artifactId + ".json");
            String indexKey = indexKey(scopeHash, safeFamily, artifactId);
            boolean reused = false;

            synchronized (indexLock) {
                ArtifactRecord existing = artifactIndex.get(indexKey);
                Path candidatePath = existing != null ? existing.filePath() : file;
                if (Files.isRegularFile(candidatePath)) {
                    byte[] diskBytes = Files.readAllBytes(candidatePath);
                    if (hash.equals(sha256(diskBytes))) {
                        file = candidatePath;
                        reused = true;
                    }
                }
                if (!reused) {
                    Files.write(file, bytes);
                }
                artifactIndex.put(indexKey, new ArtifactRecord(
                        scopeHash, safeFamily, safeId, artifactId, hash, bytes.length,
                        System.currentTimeMillis(), file));
            }

            if (reused) {
                TraceStore.inc("agent.toolArtifact.reusedCount");
            } else {
                TraceStore.inc("agent.toolArtifact.writtenCount");
            }

            Map<String, Object> out = new LinkedHashMap<>();
            String absolutePath = file.toAbsolutePath().toString();
            out.put("artifactId", artifactId);
            out.put("artifactPathHash", SafeRedactor.hashValue(absolutePath));
            out.put("artifactPathLength", absolutePath.length());
            out.put("sha256", hash);
            out.put("sizeBytes", bytes.length);
            out.put("family", safeFamily);
            out.put("reused", reused);
            return out;
        } catch (Exception ex) {
            throw ToolInvocationException.failed("artifact_write_failed");
        }
    }

    /**
     * Retrieves a previously written artifact within the caller's exact {@code scopeOwner} and {@code family},
     * re-verifying live on-disk SHA-256 against the expected digest before returning.
     */
    public Optional<Map<String, Object>> findByArtifactId(String scopeOwner, String family, String artifactId) {
        if (artifactId == null || !artifactId.matches("[0-9a-fA-F]{12}")) {
            return Optional.empty();
        }
        String safeFamily = safeSegment(family, "tool");
        String scopeHash = scopeHash(scopeOwner);
        String normId = artifactId.toLowerCase(Locale.ROOT);
        ArtifactRecord record;
        synchronized (indexLock) {
            record = artifactIndex.get(indexKey(scopeHash, safeFamily, normId));
        }
        if (record == null || !scopeHash.equals(record.scopeHash()) || !safeFamily.equals(record.family())) {
            return Optional.empty();
        }
        try {
            if (!Files.isRegularFile(record.filePath())) {
                return Optional.empty();
            }
            byte[] diskBytes = Files.readAllBytes(record.filePath());
            String actualHash = sha256(diskBytes);
            if (!record.sha256().equals(actualHash) || !actualHash.startsWith(normId)) {
                TraceStore.inc("agent.toolArtifact.tamperRejectedCount");
                return Optional.empty();
            }
            Object parsed = objectMapper.readValue(diskBytes, new TypeReference<Map<String, Object>>() {});
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("artifactId", record.artifactId());
            out.put("sha256", actualHash);
            out.put("sizeBytes", diskBytes.length);
            out.put("family", safeFamily);
            out.put("payload", parsed);
            return Optional.of(out);
        } catch (Exception ex) {
            traceSuppressed("findByArtifactId", ex);
            return Optional.empty();
        }
    }

    /**
     * Lists verified artifact metadata entries owned by {@code scopeOwner} in {@code family}, newest-first.
     */
    public List<Map<String, Object>> searchByFamily(String scopeOwner, String family, int limit) {
        if (limit <= 0) {
            return List.of();
        }
        String safeFamily = safeSegment(family, "tool");
        String scopeHash = scopeHash(scopeOwner);
        List<ArtifactRecord> snapshot;
        synchronized (indexLock) {
            snapshot = new ArrayList<>(artifactIndex.values());
        }
        Collections.reverse(snapshot);
        List<Map<String, Object>> matches = new ArrayList<>();
        for (ArtifactRecord record : snapshot) {
            if (matches.size() >= limit) {
                break;
            }
            if (!scopeHash.equals(record.scopeHash()) || !safeFamily.equals(record.family())) {
                continue;
            }
            if (!Files.isRegularFile(record.filePath())) {
                continue;
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("artifactId", record.artifactId());
            row.put("idHint", record.idHint());
            row.put("family", record.family());
            row.put("sha256", record.sha256());
            row.put("sizeBytes", record.sizeBytes());
            row.put("createdAtMillis", record.createdAtMillis());
            matches.add(row);
        }
        return List.copyOf(matches);
    }

    Optional<Path> resolveArtifactPath(String scopeOwner, String family, String artifactId) {
        if (artifactId == null || !artifactId.matches("[0-9a-fA-F]{12}")) {
            return Optional.empty();
        }
        String safeFamily = safeSegment(family, "tool");
        String scopeHash = scopeHash(scopeOwner);
        synchronized (indexLock) {
            ArtifactRecord record = artifactIndex.get(indexKey(scopeHash, safeFamily, artifactId.toLowerCase(Locale.ROOT)));
            return record == null ? Optional.empty() : Optional.of(record.filePath());
        }
    }

    public byte[] toJsonBytes(Object value) {
        try {
            return objectMapper.writeValueAsBytes(canonicalizeStructure(value));
        } catch (Exception ex) {
            traceSuppressed("toJsonBytes", ex);
            return String.valueOf(value).getBytes(StandardCharsets.UTF_8);
        }
    }

    private static Object canonicalizeStructure(Object value) {
        return canonicalizeStructure(value, 0);
    }

    private static Object canonicalizeStructure(Object value, int depth) {
        if (value == null || depth > 24) {
            return value;
        }
        if (value instanceof Map<?, ?> map) {
            TreeMap<String, Object> sorted = new TreeMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (entry == null || entry.getKey() == null) {
                    continue;
                }
                sorted.put(String.valueOf(entry.getKey()), canonicalizeStructure(entry.getValue(), depth + 1));
            }
            return sorted;
        }
        if (value instanceof Collection<?> collection) {
            List<Object> list = new ArrayList<>(collection.size());
            for (Object item : collection) {
                list.add(canonicalizeStructure(item, depth + 1));
            }
            return list;
        }
        return value;
    }

    private static Path scopeDirectory(String safeFamily, String scopeOwner, String scopeHash) {
        Path familyDir = Path.of("build", "reports", "abandon", safeFamily);
        if (scopeOwner == null || scopeOwner.isBlank()) {
            return familyDir;
        }
        return familyDir.resolve("scoped-" + scopeHash.substring(0, 16));
    }

    private static String scopeHash(String scopeOwner) {
        if (scopeOwner == null || scopeOwner.isBlank()) {
            return "global";
        }
        try {
            return sha256(("artifact-scope:" + scopeOwner.trim()).getBytes(StandardCharsets.UTF_8));
        } catch (Exception ex) {
            return Integer.toHexString(scopeOwner.trim().hashCode());
        }
    }

    private static String indexKey(String scopeHash, String safeFamily, String artifactId) {
        return scopeHash + "|" + safeFamily + "|" + artifactId;
    }

    private static String safeSegment(String value, String fallback) {
        String raw = value == null ? "" : value.trim().toLowerCase(Locale.ROOT);
        String safe = raw.replaceAll("[^a-z0-9._-]+", "-");
        while (safe.contains("--")) {
            safe = safe.replace("--", "-");
        }
        safe = safe.replaceAll("^-|-$", "");
        return safe.isBlank() ? fallback : safe;
    }

    private static String sha256(byte[] bytes) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] hash = digest.digest(bytes == null ? new byte[0] : bytes);
        StringBuilder out = new StringBuilder(hash.length * 2);
        for (byte b : hash) {
            out.append(String.format(Locale.ROOT, "%02x", b));
        }
        return out.toString();
    }

    private static void traceSuppressed(String stage, Throwable error) {
        TraceStore.put("agent.toolArtifact.json.suppressed", true);
        TraceStore.put("agent.toolArtifact.json.suppressed.stage",
                SafeRedactor.traceLabelOrFallback(stage, "unknown"));
        TraceStore.put("agent.toolArtifact.json.suppressed.errorType",
                error == null ? "unknown" : error.getClass().getSimpleName());
    }
}
