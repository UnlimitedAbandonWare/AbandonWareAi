package com.example.lms.service.knowledge;

import com.example.lms.service.VectorMetaKeys;
import com.example.lms.service.VectorStoreService;
import com.example.lms.service.vector.VectorSidService;
import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.file.StandardOpenOption;
import java.util.function.Supplier;
import org.apache.commons.codec.digest.DigestUtils;
import java.nio.charset.StandardCharsets;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.TimeUnit;

/**
 * Incrementally synchronizes approved RAG knowledge documents into the existing vector store.
 *
 * <p>Contract: only documents in {@code <root>/approved} that pass the approval contract are
 * embedded, under the active global SID with public KB metadata. Each section has a stable,
 * heading-addressed ID; unchanged sections are never re-embedded; removed, retracted or
 * no-longer-approved sections are deleted by ID. The manifest advances only for sections with a
 * durable, non-quarantined store receipt (P6 principle 3), and a manifest save failure propagates
 * into the report instead of being swallowed.</p>
 */
@Service
@ConditionalOnProperty(prefix = "agent.kb-doc-ingest", name = "enabled", havingValue = "true")
public class KbDocumentIngestService {

    private static final Logger log = LoggerFactory.getLogger(KbDocumentIngestService.class);
    static final String GLOBAL_SID = "__PRIVATE__";
    static final String SOURCE_TAG = "KB_DOC";

    private final VectorStoreService vectorStore;
    private final ObjectProvider<VectorSidService> sidService;
    private final ObjectProvider<EmbeddingStore<TextSegment>> pineconeStore;
    private final ObjectMapper om = new ObjectMapper().enable(SerializationFeature.INDENT_OUTPUT);

    @Value("${agent.kb-doc-ingest.root:data/rag-kb}")
    String root = "data/rag-kb";
    @Value("${agent.kb-doc-ingest.state-dir:var/rag-kb}")
    String stateDir = "var/rag-kb";
    @Value("${agent.kb-doc-ingest.min-confidence:0.7}")
    double minConfidence = 0.7;
    @Value("${vector.quality.kb.min-confidence:0.55}")
    double qualityMinConfidence = 0.55;
    @Value("${agent.kb-doc-ingest.max-sections-per-cycle:300}")
    int maxSectionsPerCycle = 300;
    @Value("${agent.kb-doc-ingest.store-wait-ms:45000}")
    long storeWaitMs = 45_000L;
    @Value("${agent.kb-doc-ingest.max-attempts-per-version:3}")
    int maxAttemptsPerVersion = 3;

    public KbDocumentIngestService(VectorStoreService vectorStore,
                                   ObjectProvider<VectorSidService> sidService,
                                   @Qualifier("pineconeEmbeddingStore")
                                   ObjectProvider<EmbeddingStore<TextSegment>> pineconeStore) {
        this.vectorStore = vectorStore;
        this.sidService = sidService;
        this.pineconeStore = pineconeStore;
    }

    /** Persistent ingest state. Public fields keep Jackson mapping trivial. */
    public static final class Manifest {
        public int version = 1;
        public String activeSid = "";
        public String inputFingerprint = "";
        public String updatedAt = "";
        public Map<String, DocState> docs = new TreeMap<>();
        public Set<String> pendingDeletes = new LinkedHashSet<>();
        public int deleteFailures;
        /** sectionId -> "sha256|attempts" for sections whose writes failed or were quarantined. */
        public Map<String, String> failedSections = new TreeMap<>();
    }

    public static final class DocState {
        public String bodySha256 = "";
        public String version = "";
        public Map<String, String> sections = new TreeMap<>();
    }

    public record SyncReport(String trigger, String outcome, int approvedDocs, int rejectedDocs,
                             int unchangedSections, int upserted, int upsertFailed, int quarantined,
                             int deferred, int deleted, int deleteFailed, long elapsedMs,
                             Map<String, String> rejectReasons, List<String> errors, String finishedAt) {
    }

    private record Pending(String docId, String sectionId, String sha, VectorStoreService.VectorRecordReceipt receipt) {
    }

    /** Cheap change detector: true when approved/retracted inputs, SID, or pending work changed. */
    public boolean hasWork() {
        try {
            Manifest m = loadManifest();
            return (!m.pendingDeletes.isEmpty() && m.deleteFailures < Math.max(1, maxAttemptsPerVersion))
                    || !inputFingerprint(activeSid()).equals(m.inputFingerprint);
        } catch (Exception e) {
            return true;
        }
    }

    public SyncReport syncOnce(String trigger) {
        return syncOnce(trigger, () -> "");
    }

    synchronized SyncReport syncOnce(String trigger, Supplier<String> yieldReason) {
        long now = System.currentTimeMillis();
        try {
            Path state = Files.createDirectories(Path.of(stateDir));
            try (var channel = FileChannel.open(state.resolve("ingest.lock"), StandardOpenOption.CREATE,
                    StandardOpenOption.WRITE); var lock = channel.tryLock()) {
                if (lock == null) return stopped(trigger, now, "sync_busy");
                return runLocked(trigger, yieldReason);
            }
        } catch (java.nio.channels.OverlappingFileLockException e) {
            return stopped(trigger, now, "sync_busy");
        } catch (IOException | java.io.UncheckedIOException e) {
            return stopped(trigger, now, "storage_unavailable");
        }
    }

    private SyncReport stopped(String trigger, long now, String reason) {
        log.warn("[KB-DOC] skip reason={}", reason);
        return new SyncReport(trigger, reason, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                System.currentTimeMillis() - now, Map.of(), List.of(reason), Instant.now().toString());
    }

    private String verifyReceipt(KbDocumentParser.KbDocument doc, String raw) throws IOException {
        String id = doc.docId();
        Path path = dir("verification").resolve(id + ".json");
        if (!Files.isRegularFile(path, java.nio.file.LinkOption.NOFOLLOW_LINKS)) return "receipt_missing";
        var r = om.readTree(Files.readAllBytes(path));
        if (!id.equals(r.path("doc_id").asText()) || !"pass".equals(r.path("verdict").asText())
                || !doc.author().equals(r.path("author").asText()) || !doc.verifier().equals(r.path("verifier").asText())
                || !r.path("unsupported_claims").isArray() || !r.path("unsupported_claims").isEmpty()
                || r.path("checked_claims").asInt() < 3 || !r.path("source_checks").isArray()
                || r.path("source_checks").isEmpty()
                || !DigestUtils.sha256Hex(raw).equals(r.path("approved_sha256").asText())) return "receipt_invalid";
        Set<String> checked = new LinkedHashSet<>();
        for (var row : r.path("source_checks")) {
            if (row.path("supports").asText("").isBlank()) return "receipt_invalid";
            checked.add(row.path("url").asText(""));
        }
        if (!checked.equals(new LinkedHashSet<>(doc.sourceUrls()))) return "receipt_invalid";
        return "";
    }

    private SyncReport runLocked(String trigger, Supplier<String> yieldReason) {
        long started = System.currentTimeMillis();
        List<String> errors = new ArrayList<>();
        Map<String, String> rejects = new TreeMap<>();
        Manifest manifest;
        try {
            manifest = loadManifest();
        } catch (IOException e) {
            return finish(trigger, "manifest_unreadable", 0, 0, 0, 0, 0, 0, 0, 0, 0, started, rejects,
                    List.of("manifest_unreadable:" + e.getClass().getSimpleName()));
        }
        String activeSid = activeSid();
        String fingerprint = inputFingerprint(activeSid);
        boolean sidChanged = !activeSid.equals(manifest.activeSid);
        if (sidChanged) manifest.docs.values().forEach(st -> st.sections.replaceAll((id, hash) -> ""));

        Set<String> retracted = docIdsIn(dir("retracted"));
        Map<String, KbDocumentParser.KbDocument> approved = new TreeMap<>();
        for (Path file : markdownFiles(dir("approved"))) {
            String expected = file.getFileName().toString().replaceFirst("\\.md$", "");
            try {
                String raw = Files.readString(file, StandardCharsets.UTF_8);
                KbDocumentParser.KbDocument doc = KbDocumentParser.parse(raw);
                String blocker = retracted.contains(doc.docId()) ? "retracted"
                        : doc.approvalBlocker(expected, Math.max(minConfidence, qualityMinConfidence));
                if (blocker.isEmpty()) blocker = verifyReceipt(doc, raw);
                if (blocker.isEmpty()) approved.put(doc.docId(), doc);
                else rejects.put(expected, blocker);
            } catch (IOException e) {
                return stopped(trigger, started, "storage_unavailable");
            } catch (RuntimeException e) {
                rejects.put(expected, "parse_error:" + e.getClass().getSimpleName());
            }
        }

        // Deletions: sections no longer desired (edited/removed/retracted/unapproved documents).
        Set<String> toDelete = new LinkedHashSet<>();
        for (Map.Entry<String, DocState> e : manifest.docs.entrySet()) {
            KbDocumentParser.KbDocument doc = approved.get(e.getKey());
            Set<String> keep = new LinkedHashSet<>();
            if (doc != null) doc.sections().forEach(s -> keep.add(s.id()));
            for (String id : e.getValue().sections.keySet()) if (!keep.contains(id)) toDelete.add(id);
        }

        // Upserts: new or changed sections, or everything after an active-SID rotation.
        List<Pending> pending = new ArrayList<>();
        int unchanged = 0;
        int deferred = 0;
        String yielded = "";
        for (KbDocumentParser.KbDocument doc : approved.values()) {
            DocState prev = manifest.docs.get(doc.docId());
            for (KbDocumentParser.KbSection s : doc.sections()) {
                String payload = KbDocumentParser.renderPayload(doc, s);
                String digest = DigestUtils.sha256Hex(payload + "\n" + doc.sourceUrls());
                // A failed delete may already be visible. Require a durable upsert after restoration.
                if (prev != null && manifest.pendingDeletes.contains(s.id())) prev.sections.replace(s.id(), "");
                boolean same = prev != null && digest.equals(prev.sections.get(s.id()));
                if (same) {
                    unchanged++;
                    continue;
                }
                if (attempts(manifest, s.id(), digest) >= Math.max(1, maxAttemptsPerVersion)) {
                    rejects.put(s.id(), "attempts_exhausted_until_edit");
                    continue;
                }
                if (yielded.isEmpty()) yielded = yieldReason.get();
                if (!yielded.isEmpty() || pending.size() >= Math.max(1, maxSectionsPerCycle)) {
                    deferred++;
                    continue;
                }
                var receipt = vectorStore.enqueueWithReceipt(s.id(), activeSid,
                        payload, sectionMeta(doc, s));
                pending.add(new Pending(doc.docId(), s.id(), digest, receipt));
            }
        }
        int[] counts = commitUpserts(pending, manifest, approved, errors);
        int deleted = 0;
        int deleteFailed = 0;
        if (!manifest.pendingDeletes.equals(toDelete)) manifest.deleteFailures = 0;
        manifest.pendingDeletes.retainAll(toDelete);
        if (!toDelete.isEmpty()) {
            if (yielded.isEmpty()) yielded = yieldReason.get();
            if (!yielded.isEmpty()) {
                deferred += toDelete.size();
                manifest.pendingDeletes.addAll(toDelete);
            } else if (manifest.deleteFailures >= Math.max(1, maxAttemptsPerVersion)) {
                deleteFailed = toDelete.size();
                errors.add("delete_attempts_exhausted");
            } else if (deleteIds(toDelete, errors)) {
                manifest.deleteFailures = 0;
                deleted = toDelete.size();
                manifest.pendingDeletes.clear();
            } else {
                deleteFailed = toDelete.size();
                manifest.deleteFailures = errors.contains("delete_provider_stop")
                        ? Math.max(1, maxAttemptsPerVersion) : manifest.deleteFailures + 1;
                manifest.pendingDeletes = new LinkedHashSet<>(toDelete);
            }
        }
        if (!yielded.isEmpty()) errors.add(yielded);
        pruneManifest(manifest, approved, toDelete, deleted == toDelete.size());
        boolean complete = counts[1] == 0 && counts[2] == 0 && deferred == 0 && deleteFailed == 0
                && rejects.isEmpty();
        manifest.activeSid = activeSid;
        manifest.inputFingerprint = counts[1] == 0 && counts[2] == 0 && deferred == 0 ? fingerprint : "";
        manifest.updatedAt = Instant.now().toString();
        String outcome = !complete ? "partial" : pending.isEmpty() && toDelete.isEmpty() ? "noop" : "synced";
        try {
            saveManifest(manifest);
        } catch (IOException e) {
            outcome = "manifest_save_failed";
            errors.add("manifest_save_failed:" + e.getClass().getSimpleName());
        }
        return finish(trigger, outcome, approved.size(), rejects.size(), unchanged, counts[0], counts[1],
                counts[2], deferred, deleted, deleteFailed, started, rejects, errors);
    }

    /** Flushes, waits for receipts and advances the manifest only for durable primary writes. */
    private int[] commitUpserts(List<Pending> pending, Manifest manifest,
                                Map<String, KbDocumentParser.KbDocument> approved, List<String> errors) {
        if (pending.isEmpty()) return new int[]{0, 0, 0};
        try {
            vectorStore.flush();
        } catch (Exception e) {
            errors.add("flush_error:" + e.getClass().getSimpleName());
        }
        long deadline = System.currentTimeMillis() + Math.max(1000L, storeWaitMs);
        int ok = 0, failed = 0, quarantined = 0;
        for (Pending p : pending) {
            var r = p.receipt();
            if (!r.durable() && "receipt_pending".equals(r.reasonCode())) {
                try {
                    r.whenStored().get(Math.max(1L, deadline - System.currentTimeMillis()), TimeUnit.MILLISECONDS);
                } catch (Exception waitFailure) {
                    // classified below from the receipt state
                }
            }
            if (r.policyExcluded()) {
                quarantined++;
                errors.add("quarantined:" + p.docId());
                recordFailure(manifest, p);
            } else if (r.durable() && r.targets().keySet().stream()
                    .allMatch(t -> "primary".equals(t.route()) && p.sectionId().equals(t.id()))) {
                ok++;
                manifest.failedSections.remove(p.sectionId());
                DocState st = manifest.docs.computeIfAbsent(p.docId(), k -> new DocState());
                st.sections.put(p.sectionId(), p.sha());
                KbDocumentParser.KbDocument doc = approved.get(p.docId());
                if (doc != null) {
                    st.bodySha256 = doc.bodySha256();
                    st.version = doc.version();
                }
            } else {
                failed++;
                errors.add("store_" + SafeRedactor.traceLabelOrFallback(r.reasonCode(), "unknown") + ":" + p.docId());
                recordFailure(manifest, p);
            }
        }
        return new int[]{ok, failed, quarantined};
    }

    private static int attempts(Manifest m, String id, String digest) {
        String v = m.failedSections.get(id);
        if (v == null || !v.startsWith(digest + "|")) return 0;
        try {
            return Integer.parseInt(v.substring(v.indexOf('|') + 1));
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static void recordFailure(Manifest m, Pending p) {
        String v = m.failedSections.get(p.sectionId());
        int n = (v != null && v.startsWith(p.sha() + "|")) ? safeInt(v.substring(v.indexOf('|') + 1)) + 1 : 1;
        m.failedSections.put(p.sectionId(), p.sha() + "|" + n);
    }

    private static int safeInt(String s) {
        try {
            return Integer.parseInt(s);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private boolean deleteIds(Set<String> ids, List<String> errors) {
        EmbeddingStore<TextSegment> store = pineconeStore.getIfAvailable();
        if (store == null) {
            errors.add("delete_unavailable:no_primary_store");
            return false;
        }
        try {
            store.removeAll(List.copyOf(ids));
            return true;
        } catch (Exception e) {
            String reason = String.valueOf(e.getMessage());
            errors.add(reason.matches("pinecone_http_(401|403|429)") ? "delete_provider_stop"
                    : "delete_failed:" + e.getClass().getSimpleName());
            return false;
        }
    }

    private static void pruneManifest(Manifest m, Map<String, KbDocumentParser.KbDocument> approved,
                                      Set<String> deletedIds, boolean deletesCommitted) {
        if (!deletesCommitted) return;
        m.docs.values().forEach(st -> st.sections.keySet().removeAll(deletedIds));
        m.docs.entrySet().removeIf(e -> !approved.containsKey(e.getKey()) && e.getValue().sections.isEmpty());
    }

    Map<String, Object> sectionMeta(KbDocumentParser.KbDocument doc, KbDocumentParser.KbSection s) {
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put(VectorMetaKeys.META_DOC_TYPE, "KB");
        meta.put(VectorMetaKeys.META_SID_LOGICAL, GLOBAL_SID);
        meta.put(VectorMetaKeys.META_SOURCE_TAG, SOURCE_TAG);
        meta.put(VectorMetaKeys.META_ORIGIN, SOURCE_TAG);
        meta.put(VectorMetaKeys.META_VERIFIED, "true");
        meta.put(VectorMetaKeys.META_VERIFICATION_NEEDED, "false");
        meta.put(VectorMetaKeys.META_CITATION_COUNT, doc.sourceUrls().size() + doc.repoEvidenceCount());
        meta.put(VectorMetaKeys.META_CITATION_URL_COUNT, doc.sourceUrls().size());
        meta.put(VectorMetaKeys.META_DOC_ID, doc.docId());
        meta.put(VectorMetaKeys.META_PARENT_DOC_ID, doc.docId());
        meta.put(VectorMetaKeys.META_CHUNK_ID, s.id());
        meta.put(VectorMetaKeys.META_CHUNK_INDEX, s.index());
        meta.put(VectorMetaKeys.META_CHUNK_COUNT, doc.sections().size());
        meta.put("chunked", "true");
        meta.put(VectorMetaKeys.META_SCOPE_ANCHOR_KEY, doc.docId());
        meta.put(VectorMetaKeys.META_SCOPE_KIND, "WHOLE");
        meta.put(VectorMetaKeys.META_KB_DOMAIN, doc.topic());
        meta.put("kb_entity", doc.title());
        // kb_confidence belongs to graph-derived knowledge guarded by session source authority.
        meta.put("kb_doc_confidence", doc.confidence());
        meta.put("kb_doc_version", doc.version());
        meta.put("kb_doc_kind", doc.docKind());
        meta.put("kb_body_sha256", doc.bodySha256());
        meta.put("kb_section_sha256", s.sha256());
        meta.put("kb_last_verified", doc.lastVerified());
        meta.put("title", doc.title() + " - " + s.heading());
        if (!doc.sourceUrls().isEmpty()) meta.put(VectorMetaKeys.META_SOURCE_URL, doc.sourceUrls().get(0));
        return meta;
    }

    String activeSid() {
        VectorSidService svc = sidService.getIfAvailable();
        try {
            String sid = svc == null ? null : svc.resolveActiveSid(GLOBAL_SID);
            return sid == null || sid.isBlank() ? GLOBAL_SID : sid;
        } catch (Exception e) {
            return GLOBAL_SID;
        }
    }

    String inputFingerprint(String activeSid) {
        StringBuilder sb = new StringBuilder(activeSid).append('|').append(minConfidence).append('|')
                .append(qualityMinConfidence).append('|');
        for (String sub : List.of("approved", "retracted")) {
            for (Path f : markdownFiles(dir(sub))) {
                try {
                    sb.append(sub).append('/').append(f.getFileName()).append(':')
                            .append(DigestUtils.sha256Hex(Files.readAllBytes(f))).append(';');
                    if (sub.equals("approved")) {
                        Path r = dir("verification").resolve(f.getFileName().toString().replaceFirst("\\.md$", ".json"));
                        if (Files.isRegularFile(r)) sb.append(DigestUtils.sha256Hex(Files.readAllBytes(r)));
                    }
                } catch (IOException e) {
                    sb.append(f.getFileName()).append(":err;");
                }
            }
        }
        return org.apache.commons.codec.digest.DigestUtils.sha256Hex(sb.toString());
    }

    private Path dir(String sub) {
        return Path.of(root).resolve(sub);
    }

    private static List<Path> markdownFiles(Path dir) {
        List<Path> out = new ArrayList<>();
        try (DirectoryStream<Path> ds = Files.newDirectoryStream(dir, "kb-*.md")) {
            for (Path p : ds) {
                if (!Files.isRegularFile(p, java.nio.file.LinkOption.NOFOLLOW_LINKS)) throw new IOException();
                out.add(p);
            }
        } catch (IOException e) {
            throw new java.io.UncheckedIOException(e);
        }
        out.sort(null);
        return out;
    }

    private static Set<String> docIdsIn(Path dir) {
        Set<String> ids = new LinkedHashSet<>();
        for (Path f : markdownFiles(dir)) ids.add(f.getFileName().toString().replaceFirst("\\.md$", ""));
        return ids;
    }

    Manifest loadManifest() throws IOException {
        Path p = Path.of(stateDir, "ingest-manifest.json");
        if (!Files.exists(p)) return new Manifest();
        return om.readValue(p.toFile(), Manifest.class);
    }

    void saveManifest(Manifest m) throws IOException {
        Path dir = Path.of(stateDir);
        Files.createDirectories(dir);
        Path tmp = dir.resolve("ingest-manifest.json.tmp");
        om.writeValue(tmp.toFile(), m);
        Files.move(tmp, dir.resolve("ingest-manifest.json"),
                StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
    }

    private SyncReport finish(String trigger, String outcome, int approved, int rejected, int unchanged,
                              int upserted, int failed, int quarantined, int deferred, int deleted,
                              int deleteFailed, long started, Map<String, String> rejects, List<String> errors) {
        SyncReport report = new SyncReport(trigger, outcome, approved, rejected, unchanged, upserted, failed,
                quarantined, deferred, deleted, deleteFailed, System.currentTimeMillis() - started,
                Map.copyOf(rejects), List.copyOf(errors), Instant.now().toString());
        log.info("[KB-DOC] sync trigger={} outcome={} approved={} rejected={} unchanged={} upserted={} failed={} quarantined={} deferred={} deleted={} deleteFailed={} elapsedMs={}",
                trigger, outcome, approved, rejected, unchanged, upserted, failed, quarantined, deferred, deleted,
                deleteFailed, report.elapsedMs());
        try {
            Path dir = Path.of(stateDir, "ingest-receipts");
            Files.createDirectories(dir);
            String json = om.writeValueAsString(report);
            Files.writeString(dir.resolve("latest.json"), json, StandardCharsets.UTF_8);
            if (!"noop".equals(outcome)) {
                Files.writeString(dir.resolve("history.jsonl"),
                        om.copy().disable(SerializationFeature.INDENT_OUTPUT).writeValueAsString(report) + "\n",
                        StandardCharsets.UTF_8, java.nio.file.StandardOpenOption.CREATE,
                        java.nio.file.StandardOpenOption.APPEND);
            }
        } catch (IOException e) {
            log.warn("[KB-DOC] receipt write failed type={}", e.getClass().getSimpleName());
        }
        return report;
    }
}
