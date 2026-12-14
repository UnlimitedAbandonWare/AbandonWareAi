package com.abandonware.ai.agent.tool;

import com.example.lms.debug.buildinfo.AwxBuildTag;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceContext;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;
import java.util.stream.Stream;

public class AgentToolArtifactWriter {
    public static final String META_SCHEMA = "awx.agent-tool-artifact-meta.v1";
    private static final int MAX_INDEXED_ARTIFACTS = 512;
    private static final Duration DEFAULT_TTL = Duration.ofDays(7);
    private static final Path LEGACY_DEFAULT_ROOT = Path.of("build", "reports", "abandon");

    public record ArtifactLifecycleMeta(
            String purpose,
            String status,
            String requestIdHash,
            String apiRef,
            Long ttlMillis) {
        public static ArtifactLifecycleMeta defaults(String idHint) {
            String rawReq = DecisiveChangeRecorder.activeRequestIdOrEmpty();
            String reqHash = !rawReq.isBlank()
                    ? SafeRedactor.hashValue(rawReq)
                    : "";
            return new ArtifactLifecycleMeta(idHint, "COMPLETED", reqHash == null ? "" : reqHash, "", null);
        }
    }

    private record ArtifactRecord(
            String scopeHash,
            String family,
            String idHint,
            String artifactId,
            String sha256,
            int sizeBytes,
            long createdAtMillis,
            long expiresAtMillis,
            String purpose,
            String status,
            String sourceVersion,
            String requestIdHash,
            String apiRef,
            Path filePath) {}

    private final ObjectMapper objectMapper;
    private final Path rootDirectory;
    private final Clock clock;
    private final long defaultTtlMillis;
    private final String sourceVersion;
    // Writers for one directory must serialize the payload-check/sidecar-publish
    // sequence even when constructed independently. Keep the lock table bounded.
    private static final Object[] DIRECTORY_LOCKS = java.util.stream.IntStream.range(0, 64)
            .mapToObj(i -> new Object()).toArray();
    private final Object indexLock;
    private final Map<String, ArtifactRecord> artifactIndex = Collections.synchronizedMap(
            new LinkedHashMap<>(128, 0.75f, true) {
                @Override
                protected boolean removeEldestEntry(Map.Entry<String, ArtifactRecord> eldest) {
                    return size() > MAX_INDEXED_ARTIFACTS;
                }
            });

    public AgentToolArtifactWriter() {
        this(LEGACY_DEFAULT_ROOT, Clock.systemUTC(), DEFAULT_TTL, AwxBuildTag.tag());
    }

    public AgentToolArtifactWriter(Path rootDirectory, Clock clock, Duration defaultTtl, String sourceVersion) {
        this.rootDirectory = (rootDirectory == null ? LEGACY_DEFAULT_ROOT : rootDirectory).toAbsolutePath().normalize();
        this.indexLock = DIRECTORY_LOCKS[Math.floorMod(this.rootDirectory.hashCode(), DIRECTORY_LOCKS.length)];
        this.clock = clock == null ? Clock.systemUTC() : clock;
        long ttl = defaultTtl == null || defaultTtl.isNegative() || defaultTtl.isZero()
                ? DEFAULT_TTL.toMillis()
                : defaultTtl.toMillis();
        this.defaultTtlMillis = ttl;
        this.sourceVersion = SafeRedactor.safeMessage(
                sourceVersion == null || sourceVersion.isBlank() ? AwxBuildTag.tag() : sourceVersion, 80);
        this.objectMapper = new ObjectMapper()
                .enable(SerializationFeature.INDENT_OUTPUT)
                .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
        try {
            this.objectMapper.findAndRegisterModules();
        } catch (Throwable ignore) {
            traceSuppressed("mapperModules", ignore);
        }
    }

    public Path rootDirectory() {
        return rootDirectory;
    }

    public Map<String, Object> write(String family, String idHint, Object payload) {
        return writeScoped(null, family, idHint, payload, null);
    }

    public Map<String, Object> writeScoped(String scopeOwner, String family, String idHint, Object payload) {
        return writeScoped(scopeOwner, family, idHint, payload, null);
    }

    /**
     * Canonicalizes map key ordering prior to redaction, writes content-addressed artifacts
     * isolated by {@code scopeOwner} with a durable {@code .meta.json} sidecar, and reuses
     * an identical verified on-disk artifact across restarts or LRU evictions.
     */
    public Map<String, Object> writeScoped(
            String scopeOwner,
            String family,
            String idHint,
            Object payload,
            ArtifactLifecycleMeta lifecycleMeta) {
        try {
            String safeFamily = safeSegment(family, "tool");
            String safeId = safeSegment(idHint, "artifact");
            String scopeHash = scopeHash(scopeOwner);
            Path dir = ensureContained(scopeDirectory(safeFamily, scopeOwner, scopeHash));
            Files.createDirectories(dir);

            byte[] bytes = serializeSanitizedPayload(payload);
            String hash = sha256(bytes);
            String artifactId = hash.substring(0, 12);
            ArtifactLifecycleMeta effectiveMeta = lifecycleMeta == null
                    ? ArtifactLifecycleMeta.defaults(safeId)
                    : lifecycleMeta;

            ArtifactWriteOutcome outcome = publishOrReuse(
                    dir, scopeHash, safeFamily, safeId, artifactId, hash, bytes, effectiveMeta);

            if (outcome.reused()) {
                TraceStore.inc("agent.toolArtifact.reusedCount");
            } else {
                TraceStore.inc("agent.toolArtifact.writtenCount");
                DecisiveChangeRecorder.record(
                        DecisiveChangeRecorder.EventType.ARTIFACT_PUBLISHED,
                        "AgentToolArtifactWriter",
                        scopeHash + ":" + safeFamily + ":" + artifactId,
                        "absent",
                        outcome.record().status(),
                        "content_addressed_publish",
                        "family=" + safeFamily + ",id=" + artifactId);
            }
            return buildWriteResponse(outcome.record(), outcome.reused());
        } catch (ToolInvocationException ex) {
            throw ex;
        } catch (Exception ex) {
            throw ToolInvocationException.failed("artifact_write_failed");
        }
    }

    private ArtifactWriteOutcome publishOrReuse(
            Path dir,
            String scopeHash,
            String safeFamily,
            String safeId,
            String artifactId,
            String hash,
            byte[] bytes,
            ArtifactLifecycleMeta meta) throws Exception {
        long nowMs = clock.millis();
        long ttlMs = meta.ttlMillis() != null && meta.ttlMillis() > 0 ? meta.ttlMillis() : defaultTtlMillis;
        String indexKey = indexKey(scopeHash, safeFamily, artifactId);
        Path defaultFile = ensureContained(dir.resolve(safeId + "-" + artifactId + ".json"));

        synchronized (indexLock) {
            ArtifactRecord existing = refreshIndexedRecord(indexKey, scopeHash, safeFamily, artifactId);
            if (existing != null && !hash.equals(existing.sha256())) {
                existing = null;
            }
            if (existing == null) {
                existing = hydrateRecordFromDisk(dir, scopeHash, safeFamily, artifactId, hash);
            }
            Path candidatePath = existing != null ? existing.filePath() : defaultFile;
            if (isRegularContainedFile(candidatePath)) {
                byte[] diskBytes = Files.readAllBytes(candidatePath);
                if (hash.equals(sha256(diskBytes))) {
                    ArtifactRecord reusedRec = buildRecord(
                            scopeHash, safeFamily, existing != null ? existing.idHint() : safeId,
                            artifactId, hash, bytes.length,
                            existing != null ? existing.createdAtMillis() : nowMs,
                            existing != null && existing.expiresAtMillis() > nowMs ? existing.expiresAtMillis() : nowMs + ttlMs,
                            meta, candidatePath);
                    writeSidecar(sidecarPathFor(candidatePath), reusedRec);
                    artifactIndex.put(indexKey, reusedRec);
                    return new ArtifactWriteOutcome(reusedRec, true);
                }
            }
            publishFile(defaultFile, bytes);
            ArtifactRecord createdRec = buildRecord(
                    scopeHash, safeFamily, safeId, artifactId, hash, bytes.length,
                    nowMs, nowMs + ttlMs, meta, defaultFile);
            writeSidecar(sidecarPathFor(defaultFile), createdRec);
            artifactIndex.put(indexKey, createdRec);
            return new ArtifactWriteOutcome(createdRec, false);
        }
    }

    private record ArtifactWriteOutcome(ArtifactRecord record, boolean reused) {}

    private ArtifactRecord buildRecord(
            String scopeHash, String safeFamily, String safeId, String artifactId,
            String hash, int sizeBytes, long createdAtMs, long expiresAtMs,
            ArtifactLifecycleMeta meta, Path filePath) {
        String purpose = SafeRedactor.traceLabelOrFallback(meta.purpose(), safeId);
        String status = SafeRedactor.traceLabelOrFallback(meta.status(), "COMPLETED");
        String reqHash = SafeRedactor.safeMessage(meta.requestIdHash() == null ? "" : meta.requestIdHash(), 80);
        String apiRef = SafeRedactor.safeMessage(meta.apiRef() == null ? "" : meta.apiRef(), 180);
        if (apiRef.matches("/api/chat/sessions/[1-9][0-9]{0,18}/artifacts/tool-response/")
                && "tool-response".equals(safeFamily)) {
            apiRef += artifactId;
        }
        return new ArtifactRecord(
                scopeHash, safeFamily, safeId, artifactId, hash, sizeBytes,
                createdAtMs, expiresAtMs, purpose, status, sourceVersion, reqHash, apiRef, filePath);
    }

    /**
     * Retrieves a previously written artifact within the caller's exact {@code scopeOwner} and {@code family},
     * hydrating from disk if evicted/restarted and re-verifying live on-disk SHA-256 before returning.
     */
    public Optional<Map<String, Object>> findByArtifactId(String scopeOwner, String family, String artifactId) {
        if (artifactId == null || !artifactId.matches("[0-9a-fA-F]{12}")) {
            return Optional.empty();
        }
        String safeFamily = safeSegment(family, "tool");
        String scopeHash = scopeHash(scopeOwner);
        String normId = artifactId.toLowerCase(Locale.ROOT);
        ArtifactRecord record = lookupOrHydrate(scopeOwner, scopeHash, safeFamily, normId);
        if (record == null || isExpired(record)) {
            return Optional.empty();
        }
        try {
            if (!isRegularContainedFile(record.filePath())) {
                return Optional.empty();
            }
            byte[] diskBytes = Files.readAllBytes(record.filePath());
            String actualHash = sha256(diskBytes);
            if (!record.sha256().equals(actualHash) || !actualHash.startsWith(normId)) {
                TraceStore.inc("agent.toolArtifact.tamperRejectedCount");
                DecisiveChangeRecorder.record(
                        DecisiveChangeRecorder.EventType.ARTIFACT_TAMPER_REJECTED,
                        "AgentToolArtifactWriter",
                        scopeHash + ":" + safeFamily + ":" + normId,
                        "VALID",
                        "TAMPER_REJECTED",
                        "sha256_mismatch",
                        "family=" + safeFamily + ",id=" + normId);
                // A different writer may have republished the same digest under a new hint.
                ArtifactRecord replacement = hydrateRecordFromDisk(
                        record.filePath().getParent(), scopeHash, safeFamily, normId, record.sha256());
                if (replacement == null || isExpired(replacement)
                        || replacement.filePath().equals(record.filePath())) return Optional.empty();
                diskBytes = Files.readAllBytes(replacement.filePath());
                if (!record.sha256().equals(sha256(diskBytes))) return Optional.empty();
                record = replacement;
                artifactIndex.put(indexKey(scopeHash, safeFamily, normId), record);
            }
            Object parsed = objectMapper.readValue(diskBytes, new TypeReference<Map<String, Object>>() {});
            Map<String, Object> out = toSummaryRow(record);
            out.put("payload", parsed);
            return Optional.of(out);
        } catch (Exception ex) {
            traceSuppressed("findByArtifactId", ex);
            return Optional.empty();
        }
    }

    /**
     * Lists verified, non-expired artifact metadata entries owned by {@code scopeOwner} in {@code family},
     * newest-first by creation timestamp, hydrating durable sidecars across restarts.
     */
    public List<Map<String, Object>> searchByFamily(String scopeOwner, String family, int limit) {
        if (limit <= 0) {
            return List.of();
        }
        String safeFamily = safeSegment(family, "tool");
        return listScopedArtifacts(scopeOwner, List.of(safeFamily), limit);
    }

    public List<Map<String, Object>> listScopedArtifacts(String scopeOwner, Collection<String> families, int limit) {
        if (limit <= 0 || families == null || families.isEmpty()) {
            return List.of();
        }
        String scopeHash = scopeHash(scopeOwner);
        List<ArtifactRecord> candidates = new ArrayList<>();
        for (String rawFamily : families) {
            String safeFamily = safeSegment(rawFamily, "tool");
            collectRecordsForScopeAndFamily(scopeOwner, scopeHash, safeFamily, candidates);
        }
        candidates.sort(Comparator.comparingLong(ArtifactRecord::createdAtMillis).reversed()
                .thenComparing(ArtifactRecord::artifactId));
        // Deduplicate only verified rows. A damaged alias must not hide a valid copy or consume a slot.
        Map<String, Map<String, Object>> rows = new LinkedHashMap<>();
        for (ArtifactRecord rec : candidates) {
            String key = indexKey(scopeHash, rec.family(), rec.artifactId());
            if (rows.containsKey(key) || isExpired(rec) || !isRegularContainedFile(rec.filePath())
                    || !matchesDiskSha256Quietly(rec)) continue;
            artifactIndex.put(key, rec);
            rows.put(key, toSummaryRow(rec));
            if (rows.size() == limit) break;
        }
        return List.copyOf(rows.values());
    }

    Optional<Path> resolveArtifactPath(String scopeOwner, String family, String artifactId) {
        if (artifactId == null || !artifactId.matches("[0-9a-fA-F]{12}")) {
            return Optional.empty();
        }
        String safeFamily = safeSegment(family, "tool");
        String scopeHash = scopeHash(scopeOwner);
        ArtifactRecord record = lookupOrHydrate(
                scopeOwner, scopeHash, safeFamily, artifactId.toLowerCase(Locale.ROOT));
        return record == null || isExpired(record) ? Optional.empty() : Optional.of(record.filePath());
    }

    /**
     * Bounded maintenance pass for unscoped legacy duplicate artifacts (such as repeated identical
     * {@code *-51769beef9fc.json} files lacking sidecars). Moves duplicates into {@code _quarantine}
     * while preserving one verified canonical copy per SHA-256.
     */
    public Map<String, Object> quarantineLegacyUnscopedDuplicates(String family, boolean dryRun) {
        String safeFamily = safeSegment(family, "tool-response");
        Path dir = ensureContained(rootDirectory.resolve(safeFamily));
        if (!Files.isDirectory(dir)) {
            return Map.of("family", safeFamily, "dryRun", dryRun, "scanned", 0, "quarantined", 0);
        }
        int scanned = 0;
        int quarantined = 0;
        Map<String, Path> canonicalByHash = new LinkedHashMap<>();
        synchronized (indexLock) {
            try (Stream<Path> stream = Files.list(dir)) {
                List<Path> candidates = stream
                        .filter(Files::isRegularFile)
                        .filter(p -> p.getFileName().toString().endsWith(".json"))
                        .filter(p -> !p.getFileName().toString().endsWith(".meta.json"))
                        .sorted(Comparator.comparing(p -> p.getFileName().toString()))
                        .toList();
                Path quarantineDir = ensureContained(dir.resolve("_quarantine"));
                for (Path file : candidates) {
                    scanned++;
                    if (Files.isRegularFile(sidecarPathFor(file))) {
                        continue;
                    }
                    String digest = sha256(Files.readAllBytes(file));
                    if (canonicalByHash.putIfAbsent(digest, file) != null) {
                        quarantined++;
                        if (!dryRun) {
                            Files.createDirectories(quarantineDir);
                            Files.move(file, quarantineDir.resolve(file.getFileName()),
                                    StandardCopyOption.REPLACE_EXISTING);
                        }
                    }
                }
            } catch (Exception ex) {
                traceSuppressed("quarantineLegacyDuplicates", ex);
            }
        }
        if (!dryRun && quarantined > 0) {
            DecisiveChangeRecorder.record(
                    DecisiveChangeRecorder.EventType.ARTIFACT_EXPIRED_OR_QUARANTINED,
                    "AgentToolArtifactWriter",
                    safeFamily,
                    "UNSCOPED_DUPLICATES",
                    "QUARANTINED",
                    "legacy_duplicate_consolidation",
                    "family=" + safeFamily + ",count=" + quarantined);
        }
        return Map.of(
                "family", safeFamily,
                "dryRun", dryRun,
                "scanned", scanned,
                "uniqueHashes", canonicalByHash.size(),
                "quarantined", quarantined);
    }

    public byte[] toJsonBytes(Object value) {
        try {
            return objectMapper.writeValueAsBytes(canonicalizeStructure(value));
        } catch (Exception ex) {
            traceSuppressed("toJsonBytes", ex);
            return String.valueOf(value).getBytes(StandardCharsets.UTF_8);
        }
    }

    private byte[] serializeSanitizedPayload(Object payload) throws Exception {
        Object canonicalInput = canonicalizeStructure(payload);
        Object sanitized = SafeRedactor.diagnosticValue("artifactPayload", canonicalInput, 4000);
        Object canonicalSanitized = canonicalizeStructure(sanitized);
        return objectMapper.writeValueAsBytes(canonicalSanitized);
    }

    // The index caches a location only. Another writer may have renewed or withdrawn the publication.
    private ArtifactRecord refreshIndexedRecord(String key, String scopeHash, String family, String id) {
        ArtifactRecord cached = artifactIndex.get(key);
        if (cached == null) return null;
        ArtifactRecord current = readSidecar(sidecarPathFor(cached.filePath()), scopeHash, family);
        if (current == null || !id.equals(current.artifactId()) || !cached.sha256().equals(current.sha256())) {
            artifactIndex.remove(key);
            return null;
        }
        return current;
    }

    private ArtifactRecord lookupOrHydrate(String scopeOwner, String scopeHash, String safeFamily, String normId) {
        String key = indexKey(scopeHash, safeFamily, normId);
        synchronized (indexLock) {
            ArtifactRecord cached = refreshIndexedRecord(key, scopeHash, safeFamily, normId);
            if (cached != null && !isExpired(cached)) {
                return cached;
            }
            Path dir = ensureContained(scopeDirectory(safeFamily, scopeOwner, scopeHash));
            ArtifactRecord hydrated = hydrateRecordFromDisk(dir, scopeHash, safeFamily, normId, null);
            if (hydrated != null) {
                artifactIndex.put(key, hydrated);
                TraceStore.inc("agent.toolArtifact.hydratedCount");
                DecisiveChangeRecorder.record(
                        DecisiveChangeRecorder.EventType.ARTIFACT_HYDRATED_FROM_DISK,
                        "AgentToolArtifactWriter",
                        scopeHash + ":" + safeFamily + ":" + normId,
                        "CACHE_MISS",
                        hydrated.status(),
                        "sidecar_verified_hydration",
                        "family=" + safeFamily + ",id=" + normId);
            }
            return hydrated;
        }
    }

    private void collectRecordsForScopeAndFamily(
            String scopeOwner, String scopeHash, String safeFamily, List<ArtifactRecord> sink) {
        synchronized (indexLock) {
            Path dir = ensureContained(scopeDirectory(safeFamily, scopeOwner, scopeHash));
            if (!Files.isDirectory(dir)) {
                return;
            }
            try (Stream<Path> stream = Files.list(dir)) {
                for (Path metaFile : stream.filter(p -> p.getFileName().toString().endsWith(".meta.json")).toList()) {
                    ArtifactRecord rec = readSidecar(metaFile, scopeHash, safeFamily);
                    if (rec != null && !isExpired(rec)) {
                        sink.add(rec);
                    }
                }
            } catch (Exception ex) {
                traceSuppressed("collectRecords", ex);
            }
        }
    }

    // Republishing damaged content under a different hint leaves two sidecars for one ID.
    // Only duplicate paths need resolution before normal point-read verification.
    private ArtifactRecord preferPublishedAlias(ArtifactRecord first, ArtifactRecord second) {
        if (first.filePath().equals(second.filePath())) return second;
        if (isExpired(first) != isExpired(second)) return isExpired(first) ? second : first;
        boolean newer = second.createdAtMillis() > first.createdAtMillis();
        ArtifactRecord preferred = newer ? second : first;
        return matchesDiskSha256Quietly(preferred) ? preferred : (newer ? first : second);
    }

    private ArtifactRecord hydrateRecordFromDisk(
            Path dir, String scopeHash, String safeFamily, String normId, String expectedFullSha256) {
        if (!Files.isDirectory(dir)) {
            return null;
        }
        String metaSuffix = "-" + normId + ".meta.json";
        ArtifactRecord selected = null;
        try (Stream<Path> stream = Files.list(dir)) {
            for (Path candidate : stream.filter(p -> p.getFileName().toString().endsWith(metaSuffix)).toList()) {
                ArtifactRecord rec = readSidecar(candidate, scopeHash, safeFamily);
                if (rec != null && normId.equals(rec.artifactId())
                        && (expectedFullSha256 == null || expectedFullSha256.equals(rec.sha256()))) {
                    selected = selected == null ? rec : preferPublishedAlias(selected, rec);
                }
            }
            return selected;
        } catch (Exception ex) {
            traceSuppressed("hydrateSidecar", ex);
        }
        return null;
    }

    private ArtifactRecord readSidecar(Path metaFile, String expectedScopeHash, String expectedFamily) {
        try {
            if (!isRegularContainedFile(metaFile)) {
                return null;
            }
            Map<String, Object> raw = objectMapper.readValue(
                    Files.readAllBytes(metaFile), new TypeReference<Map<String, Object>>() {});
            String scopeHash = String.valueOf(raw.getOrDefault("scopeHash", ""));
            String family = String.valueOf(raw.getOrDefault("family", ""));
            String artifactId = String.valueOf(raw.getOrDefault("artifactId", "")).toLowerCase(Locale.ROOT);
            String sha256 = String.valueOf(raw.getOrDefault("sha256", "")).toLowerCase(Locale.ROOT);
            if (!expectedScopeHash.equals(scopeHash) || !expectedFamily.equals(family)
                    || !artifactId.matches("[0-9a-f]{12}") || !sha256.startsWith(artifactId)) {
                return null;
            }
            String fileName = metaFile.getFileName().toString();
            Path payloadPath = ensureContained(metaFile.resolveSibling(
                    fileName.substring(0, fileName.length() - ".meta.json".length()) + ".json"));
            if (!isRegularContainedFile(payloadPath)) {
                return null;
            }
            return new ArtifactRecord(
                    scopeHash,
                    family,
                    safeSegment(String.valueOf(raw.getOrDefault("idHint", "artifact")), "artifact"),
                    artifactId,
                    sha256,
                    ((Number) raw.getOrDefault("sizeBytes", 0)).intValue(),
                    ((Number) raw.getOrDefault("createdAtMillis", 0L)).longValue(),
                    ((Number) raw.getOrDefault("expiresAtMillis", Long.MAX_VALUE)).longValue(),
                    String.valueOf(raw.getOrDefault("purpose", "")),
                    String.valueOf(raw.getOrDefault("status", "COMPLETED")),
                    String.valueOf(raw.getOrDefault("sourceVersion", "unknown")),
                    String.valueOf(raw.getOrDefault("requestIdHash", "")),
                    String.valueOf(raw.getOrDefault("apiRef", "")),
                    payloadPath);
        } catch (Exception ex) {
            traceSuppressed("readSidecar", ex);
            return null;
        }
    }

    private void publishFile(Path target, byte[] bytes) throws java.io.IOException {
        // Different writer instances can publish the same content address concurrently.
        Path tmp = Files.createTempFile(ensureContained(target).getParent(), ".artifact-", ".tmp");
        try {
            Files.write(tmp, bytes);
            try {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (java.nio.file.AtomicMoveNotSupportedException unsupported) {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } finally {
            Files.deleteIfExists(tmp);
        }
    }

    private void writeSidecar(Path sidecarPath, ArtifactRecord rec) {
        try {
            Path safeSidecar = ensureContained(sidecarPath);
            Map<String, Object> meta = new LinkedHashMap<>();
            meta.put("schemaVersion", META_SCHEMA);
            meta.put("artifactId", rec.artifactId());
            meta.put("sha256", rec.sha256());
            meta.put("sizeBytes", rec.sizeBytes());
            meta.put("family", rec.family());
            meta.put("idHint", rec.idHint());
            meta.put("scopeHash", rec.scopeHash());
            meta.put("purpose", rec.purpose());
            meta.put("status", rec.status());
            meta.put("sourceVersion", rec.sourceVersion());
            meta.put("requestIdHash", rec.requestIdHash());
            meta.put("apiRef", rec.apiRef());
            meta.put("createdAtMillis", rec.createdAtMillis());
            meta.put("expiresAtMillis", rec.expiresAtMillis());
            meta.put("retentionPolicy", "ttl_ms:" + defaultTtlMillis);
            publishFile(safeSidecar, objectMapper.writeValueAsBytes(meta));
        } catch (Exception ex) {
            traceSuppressed("writeSidecar", ex);
            throw ToolInvocationException.failed("artifact_write_failed");
        }
    }

    private static Path sidecarPathFor(Path payloadFile) {
        String name = payloadFile.getFileName().toString();
        String base = name.endsWith(".json") ? name.substring(0, name.length() - 5) : name;
        return payloadFile.resolveSibling(base + ".meta.json");
    }

    private boolean isExpired(ArtifactRecord record) {
        return record.expiresAtMillis() > 0 && clock.millis() > record.expiresAtMillis();
    }

    private boolean matchesDiskSha256Quietly(ArtifactRecord record) {
        try {
            byte[] diskBytes = Files.readAllBytes(record.filePath());
            return record.sha256().equals(sha256(diskBytes));
        } catch (Exception ex) {
            return false;
        }
    }

    private static Map<String, Object> buildWriteResponse(ArtifactRecord rec, boolean reused) {
        Map<String, Object> out = new LinkedHashMap<>();
        String absolutePath = rec.filePath().toAbsolutePath().toString();
        out.put("artifactId", rec.artifactId());
        out.put("artifactPathHash", SafeRedactor.hashValue(absolutePath));
        out.put("artifactPathLength", absolutePath.length());
        out.put("sha256", rec.sha256());
        out.put("sizeBytes", rec.sizeBytes());
        out.put("family", rec.family());
        out.put("reused", reused);
        out.put("purpose", rec.purpose());
        out.put("status", rec.status());
        out.put("sourceVersion", rec.sourceVersion());
        out.put("expiresAtMillis", rec.expiresAtMillis());
        return out;
    }

    private static Map<String, Object> toSummaryRow(ArtifactRecord record) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("artifactId", record.artifactId());
        row.put("idHint", record.idHint());
        row.put("family", record.family());
        row.put("sha256", record.sha256());
        row.put("sizeBytes", record.sizeBytes());
        row.put("createdAtMillis", record.createdAtMillis());
        row.put("expiresAtMillis", record.expiresAtMillis());
        row.put("purpose", record.purpose());
        row.put("status", record.status());
        row.put("sourceVersion", record.sourceVersion());
        row.put("requestIdHash", record.requestIdHash());
        row.put("apiRef", record.apiRef());
        return row;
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
                if (entry != null && entry.getKey() != null) {
                    sorted.put(String.valueOf(entry.getKey()), canonicalizeStructure(entry.getValue(), depth + 1));
                }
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

    private Path scopeDirectory(String safeFamily, String scopeOwner, String scopeHash) {
        Path familyDir = rootDirectory.resolve(safeFamily);
        if (scopeOwner == null || scopeOwner.isBlank()) {
            return familyDir;
        }
        return familyDir.resolve("scoped-" + scopeHash.substring(0, 16));
    }

    private Path ensureContained(Path candidate) {
        Path norm = candidate.toAbsolutePath().normalize();
        if (!norm.startsWith(rootDirectory) || norm.equals(rootDirectory)) {
            throw ToolInvocationException.badRequest("artifact_path_traversal_rejected");
        }
        return norm;
    }

    private boolean isRegularContainedFile(Path candidate) {
        try {
            Path norm = ensureContained(candidate);
            return !Files.isSymbolicLink(norm) && Files.isRegularFile(norm);
        } catch (RuntimeException ex) {
            return false;
        }
    }

    public static String scopeHash(String scopeOwner) {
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

    static String safeSegment(String value, String fallback) {
        String raw = value == null ? "" : value.trim().toLowerCase(Locale.ROOT);
        String safe = raw.replaceAll("[^a-z0-9._-]+", "-");
        while (safe.contains("..")) {
            safe = safe.replace("..", "-");
        }
        while (safe.contains("--")) {
            safe = safe.replace("--", "-");
        }
        safe = safe.replaceAll("^[.-]+|[.-]+$", "");
        if (safe.isBlank() || ".".equals(safe) || "..".equals(safe)) {
            return fallback;
        }
        return safe;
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
