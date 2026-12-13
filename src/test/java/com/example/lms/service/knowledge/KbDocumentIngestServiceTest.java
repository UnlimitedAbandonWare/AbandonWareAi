package com.example.lms.service.knowledge;

import com.example.lms.service.VectorStoreService;
import com.example.lms.service.vector.VectorSidService;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.ObjectProvider;

import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class KbDocumentIngestServiceTest {

    @TempDir
    Path tmp;

    private VectorStoreService vectorStore;
    private EmbeddingStore<TextSegment> pinecone;
    private KbDocumentIngestService service;
    private final List<String> enqueuedIds = new ArrayList<>();
    private final AtomicReference<String> receiptMode = new AtomicReference<>("stored");

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() throws Exception {
        vectorStore = mock(VectorStoreService.class);
        pinecone = mock(EmbeddingStore.class);
        VectorSidService sid = mock(VectorSidService.class);
        when(sid.resolveActiveSid("__PRIVATE__")).thenReturn("__PRIVATE__");
        ObjectProvider<VectorSidService> sidProvider = mock(ObjectProvider.class);
        when(sidProvider.getIfAvailable()).thenReturn(sid);
        ObjectProvider<EmbeddingStore<TextSegment>> storeProvider = mock(ObjectProvider.class);
        when(storeProvider.getIfAvailable()).thenReturn(pinecone);
        when(vectorStore.enqueueWithReceipt(anyString(), anyString(), anyString(), anyMap())).thenAnswer(inv -> {
            String id = inv.getArgument(0);
            enqueuedIds.add(id);
            return receipt(id, receiptMode.get());
        });
        service = new KbDocumentIngestService(vectorStore, sidProvider, storeProvider);
        service.root = tmp.resolve("rag-kb").toString();
        service.stateDir = tmp.resolve("state").toString();
        service.storeWaitMs = 1000L;
        Files.createDirectories(tmp.resolve("rag-kb/approved"));
        Files.createDirectories(tmp.resolve("rag-kb/retracted"));
    }

    @Test
    void deleteQuotaStopDoesNotReplayOnNextTickOrRestart() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Original"));
        service.syncOnce("first");
        Files.delete(tmp.resolve("rag-kb/approved/kb-alpha-topic.md"));
        doThrow(new IllegalStateException("pinecone_http_429")).when(pinecone).removeAll(any(Collection.class));
        var stopped = service.syncOnce("withdraw");
        assertThat(stopped.errors()).contains("delete_provider_stop");
        assertThat(service.hasWork()).isFalse();
        assertThat(service.syncOnce("check").errors()).contains("delete_attempts_exhausted");
        verify(pinecone, times(1)).removeAll(any(Collection.class));
        setUp();
        assertThat(service.hasWork()).isFalse();
        assertThat(service.loadManifest().pendingDeletes).hasSize(2);
    }

    @Test
    void shadowTargetIsNotACommittedPublicDocument() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Original"));
        receiptMode.set("shadow");
        assertThat(service.syncOnce("shadow").upsertFailed()).isEqualTo(2);
        assertThat(service.loadManifest().docs).isEmpty();
    }

    @Test
    void changedOrMissingReceiptStopsUnverifiedIngest() throws Exception {
        String md = doc("kb-alpha-topic", "verified", 0.9, "Original");
        write("approved", md);
        Files.writeString(tmp.resolve("rag-kb/approved/kb-alpha-topic.md"), md.replace("Original", "Altered!"));
        assertThat(service.syncOnce("altered").rejectReasons()).containsValue("receipt_invalid");
        Files.delete(tmp.resolve("rag-kb/verification/kb-alpha-topic.json"));
        assertThat(service.syncOnce("missing").rejectReasons()).containsValue("receipt_missing");
        assertThat(enqueuedIds).isEmpty();
    }

    @Test
    void yieldAndPauseStopAdmissionBetweenSections() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Original"));
        var r = service.syncOnce("test", () -> enqueuedIds.isEmpty() ? "" : "uaw_user_present");
        assertThat(r.upserted()).isOne();
        assertThat(r.deferred()).isOne();
        assertThat(r.errors()).containsOnly("uaw_user_present");
        var scheduler = new KbDocumentIngestScheduler(service);
        scheduler.requireIdle = false;
        scheduler.pauseFile = Files.createFile(tmp.resolve("PAUSE")).toString();
        assertThat(scheduler.skipReason()).isEqualTo("operator_pause");
        scheduler.tick();
        assertThat(enqueuedIds).hasSize(1);
        Files.delete(Path.of(scheduler.pauseFile));
        scheduler.tick();
        assertThat(enqueuedIds).hasSize(2).doesNotHaveDuplicates();
        assertThat(scheduler.skipReason()).isEqualTo("no_change");
    }

    @Test
    void deferredWorkSurvivesRestartWithoutRepeatingFirstBatch() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        service.maxSectionsPerCycle = 1;
        assertThat(service.syncOnce("first").deferred()).isOne();
        setUp();
        service.maxSectionsPerCycle = 1;
        assertThat(service.syncOnce("resume").unchangedSections()).isOne();
        assertThat(enqueuedIds).hasSize(2).doesNotHaveDuplicates();
        assertThat(service.hasWork()).isFalse();
    }

    @Test
    void restoredDocumentCancelsPendingDeletion() throws Exception {
        String content = doc("kb-alpha-topic", "verified", 0.9, "Original");
        write("approved", content);
        service.syncOnce("first");
        Files.delete(tmp.resolve("rag-kb/approved/kb-alpha-topic.md"));
        doThrow(new RuntimeException("down")).when(pinecone).removeAll(any(Collection.class));
        assertThat(service.syncOnce("retract").deleteFailed()).isEqualTo(2);
        org.mockito.Mockito.reset(pinecone);
        write("approved", content);
        assertThat(service.syncOnce("restore").deleted()).isZero();
        verify(pinecone, never()).removeAll(any(Collection.class));
        assertThat(service.loadManifest().pendingDeletes).isEmpty();
    }

    @Test
    void absentCorpusMustNotTriggerMassDeletion() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Original"));
        service.syncOnce("first");
        Files.move(tmp.resolve("rag-kb/approved"), tmp.resolve("offline"));
        assertThat(service.syncOnce("offline").deleted()).isZero();
        verify(pinecone, never()).removeAll(any(Collection.class));
        assertThat(service.loadManifest().docs).hasSize(1);
    }

    @Test
    void duplicateHeadingDoesNotOverwriteStableId() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Original") + "\n## 검증 결과\nDifferent\n");
        assertThat(service.syncOnce("collision").upserted()).isZero();
    }

    @Test
    void firstSyncUpsertsAllSectionsThenUnchangedInputIsNoop() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        write("approved", doc("kb-beta-topic", "verified", 0.8, "Beta body one."));

        var first = service.syncOnce("test");
        assertThat(first.outcome()).isEqualTo("synced");
        assertThat(first.upserted()).isEqualTo(4);
        assertThat(first.approvedDocs()).isEqualTo(2);
        assertThat(enqueuedIds).allMatch(id -> id.startsWith("kbdoc:kb-"));
        assertThat(service.hasWork()).isFalse();

        enqueuedIds.clear();
        var second = service.syncOnce("test");
        assertThat(second.outcome()).isEqualTo("noop");
        assertThat(second.unchangedSections()).isEqualTo(4);
        assertThat(enqueuedIds).isEmpty();
        verify(pinecone, never()).removeAll(any(Collection.class));
    }

    @Test
    void editingOneSectionReembedsOnlyThatSectionAndRenamedHeadingIsDeleted() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        service.syncOnce("test");
        List<String> firstIds = List.copyOf(enqueuedIds);
        enqueuedIds.clear();

        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body CHANGED."));
        var edited = service.syncOnce("test");
        assertThat(edited.upserted()).isEqualTo(1);
        assertThat(edited.unchangedSections()).isEqualTo(1);
        assertThat(enqueuedIds).hasSize(1).first().isIn(firstIds);

        enqueuedIds.clear();
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body CHANGED.")
                .replace("## 검증 결과", "## 검증 결과(갱신)"));
        var renamed = service.syncOnce("test");
        assertThat(renamed.upserted()).isEqualTo(1);
        assertThat(renamed.deleted()).isEqualTo(1);
        ArgumentCaptor<Collection<String>> deleted = idsCaptor();
        verify(pinecone).removeAll(deleted.capture());
        assertThat(deleted.getValue()).hasSize(1).allMatch(firstIds::contains);
    }

    @Test
    void retractedOrUnverifiedDocumentsAreRemovedAndNeverEmbedded() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        service.syncOnce("test");
        List<String> alphaIds = List.copyOf(enqueuedIds);
        enqueuedIds.clear();

        Files.move(tmp.resolve("rag-kb/approved/kb-alpha-topic.md"), tmp.resolve("rag-kb/retracted/kb-alpha-topic.md"));
        write("approved", doc("kb-gamma-topic", "candidate", 0.0, "Gamma unverified."));
        var report = service.syncOnce("test");

        assertThat(report.deleted()).isEqualTo(2);
        assertThat(report.rejectReasons()).containsEntry("kb-gamma-topic", "not_verified");
        assertThat(enqueuedIds).isEmpty();
        ArgumentCaptor<Collection<String>> deleted = idsCaptor();
        verify(pinecone).removeAll(deleted.capture());
        assertThat(Set.copyOf(deleted.getValue())).isEqualTo(Set.copyOf(alphaIds));
        assertThat(service.loadManifest().docs).isEmpty();
    }

    @Test
    void quarantinedWritesDoNotAdvanceManifestAndStopAfterBoundedAttempts() throws Exception {
        receiptMode.set("quarantine");
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        for (int i = 0; i < 3; i++) {
            var r = service.syncOnce("test");
            assertThat(r.quarantined()).isEqualTo(2);
            assertThat(r.outcome()).isEqualTo("partial");
        }
        assertThat(service.loadManifest().docs).isEmpty();
        enqueuedIds.clear();
        var exhausted = service.syncOnce("test");
        assertThat(enqueuedIds).isEmpty();
        assertThat(exhausted.rejectReasons()).containsValue("attempts_exhausted_until_edit");
    }

    @Test
    void failedDeleteIsKeptPendingAndRetried() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        service.syncOnce("test");
        Files.delete(tmp.resolve("rag-kb/approved/kb-alpha-topic.md"));
        doThrow(new RuntimeException("down")).when(pinecone).removeAll(any(Collection.class));
        var failed = service.syncOnce("test");
        assertThat(failed.deleteFailed()).isEqualTo(2);
        assertThat(service.loadManifest().pendingDeletes).hasSize(2);
        assertThat(service.hasWork()).isTrue();

        org.mockito.Mockito.reset(pinecone);
        var retried = service.syncOnce("test");
        assertThat(retried.deleted()).isEqualTo(2);
        assertThat(service.loadManifest().pendingDeletes).isEmpty();
        verify(pinecone, times(1)).removeAll(any(Collection.class));
    }

    @Test
    void sectionMetadataTargetsPublicGlobalKbPool() throws Exception {
        write("approved", doc("kb-alpha-topic", "verified", 0.9, "Alpha body one."));
        service.syncOnce("test");
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> meta = ArgumentCaptor.forClass(Map.class);
        verify(vectorStore, times(2)).enqueueWithReceipt(anyString(), eq("__PRIVATE__"), anyString(), meta.capture());
        Map<String, Object> m = meta.getAllValues().get(0);
        assertThat(m).containsEntry("doc_type", "KB").containsEntry("verified", "true")
                .containsEntry("verification_needed", "false").containsEntry("sid_logical", "__PRIVATE__")
                .containsEntry("source_tag", "KB_DOC").containsEntry("doc_id", "kb-alpha-topic")
                .containsEntry("scope_anchor_key", "kb-alpha-topic").containsEntry("chunked", "true")
                .containsEntry("url", "https://example.org/a");
        assertThat(((Number) m.get("citation_count")).intValue()).isEqualTo(1);
        assertThat(m).containsEntry("kb_doc_confidence", 0.9);
        assertThat(com.example.lms.service.rag.graph.GeneralGraphVectorGate.requiresGate(m)).isFalse();
        service.qualityMinConfidence = 0.95;
        assertThat(service.syncOnce("threshold").rejectReasons()).containsValue("low_confidence");
    }

    @SuppressWarnings({"unchecked", "rawtypes"})
    private static ArgumentCaptor<Collection<String>> idsCaptor() {
        return (ArgumentCaptor) ArgumentCaptor.forClass(Collection.class);
    }

    private void write(String sub, String content) throws Exception {
        String id = content.substring(content.indexOf("doc_id: ") + 8, content.indexOf('\n', content.indexOf("doc_id: "))).trim();
        Files.writeString(tmp.resolve("rag-kb").resolve(sub).resolve(id + ".md"), content, StandardCharsets.UTF_8);
        Path receipts = Files.createDirectories(tmp.resolve("rag-kb/verification"));
        new com.fasterxml.jackson.databind.ObjectMapper().writeValue(receipts.resolve(id + ".json").toFile(),
                Map.of("doc_id", id, "verdict", "pass", "verifier", "verifier", "author", "writer",
                        "checked_claims", 3, "unsupported_claims", List.of(),
                        "source_checks", List.of(Map.of("url", "https://example.org/a", "supports", "test fixture")),
                        "approved_sha256", org.apache.commons.codec.digest.DigestUtils.sha256Hex(content)));
    }

    static String doc(String id, String status, double conf, String body1) {
        return "---\n"
                + "doc_id: " + id + "\n"
                + "title: \"Title " + id + "\"\n"
                + "topic: retrieval/rag\n"
                + "doc_kind: technical\n"
                + "language: ko\n"
                + "created: 2026-12-12\n"
                + "last_verified: 2026-12-12\n"
                + "version: 1\n"
                + "sources:\n  - url: \"https://example.org/a\"\n    title: A\n"
                + "license_scope: public-docs-summary\n"
                + "sharing: public\n"
                + "verification_status: " + status + "\n"
                + "confidence: " + conf + "\n"
                + "query_hints:\n  - \"q one\"\n  - \"q two\"\n"
                + "author: writer\n"
                + "verified_by: verifier\n"
                + "---\n\n"
                + "## 문제와 배경\n" + body1 + "\n\n"
                + "## 검증 결과\nVerified against the source.\n";
    }

    private static VectorStoreService.VectorRecordReceipt receipt(String id, String mode) throws Exception {
        var r = new VectorStoreService.VectorRecordReceipt();
        Field targets = VectorStoreService.VectorRecordReceipt.class.getDeclaredField("targets");
        targets.setAccessible(true);
        @SuppressWarnings("unchecked")
        Map<Object, String> map = (Map<Object, String>) targets.get(r);
        String route = "stored".equals(mode) ? "primary" : mode;
        map.put(new VectorStoreService.ReceiptTarget(id, "ns", "__PRIVATE__", route), "stored");
        Field closed = VectorStoreService.VectorRecordReceipt.class.getDeclaredField("closed");
        closed.setAccessible(true);
        closed.set(r, true);
        return r;
    }
}
