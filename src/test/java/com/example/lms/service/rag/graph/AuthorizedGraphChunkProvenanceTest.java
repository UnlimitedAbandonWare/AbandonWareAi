package com.example.lms.service.rag.graph;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import ai.abandonware.nova.orch.compress.DynamicContextCompressor;
import com.example.lms.search.TraceStore;
import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.MemoryProfile;
import com.example.lms.dto.AttachmentDto;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.example.lms.service.AttachmentSourceStore;
import com.example.lms.storage.LocalFileStorageService;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Function;
import org.apache.commons.codec.digest.DigestUtils;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class AuthorizedGraphChunkProvenanceTest {
    @TempDir Path temp;

    @Test
    void restoresTwoAuthorizedPositionsWithIdenticalTextOnTheSamePageWithoutWeakeningAuthority() throws Exception {
        verifyDistinctPositions(false);
    }

    @Test
    void defaultSpreadKeepsDistinctAuthorizedPositionsAndDeduplicatesTheSamePosition() throws Exception {
        verifyDistinctPositions(true);
    }

    private void verifyDistinctPositions(boolean defaultAnchor) throws Exception {
        var mapper = new ObjectMapper();
        String attachment = "00000000-0000-4000-8000-000000000007";
        String sourceId = "attachment:" + attachment;
        long revision = 3;
        var ownedSession = new ChatSession("synthetic session", "synthetic-owner-one", "ANON");
        ownedSession.setId(7L);
        ownedSession.setMemoryProfile(MemoryProfile.LIGHT);
        ownedSession.setSessionMeta("{\"generalGraphConsentEpoch\":2}");
        var scope = GeneralGraphScope.authorize(ownedSession, null, "synthetic-owner-one").orElseThrow().withPolicy(2, true);
        var otherSession = new ChatSession("other synthetic session", "synthetic-owner-two", "ANON");
        otherSession.setId(8L);
        var foreign = GeneralGraphScope.authorize(otherSession, null, "synthetic-owner-two").orElseThrow().withPolicy(2, true);

        var settings = new BrainStateProperties();
        int stride = settings.getChunking().getMaxChunkSize() - settings.getChunking().getOverlap();
        String sentence = "The AX120 pump connects the glycol inlet to the chamber. ";
        String repeated = (sentence + " ".repeat(stride - sentence.length())).repeat(3);
        var chunks = GraphRagChunkingService.splitToBrainSize(repeated, settings);
        assertEquals(chunks.get(0), chunks.get(1));
        String otherPage = "The second page gives a contrasting source location.";
        String thirdPage = "The maintenance page gives a separate glycol inlet reference.";
        var stored = Files.writeString(temp.resolve("original.txt"), repeated + otherPage + thirdPage);
        var dto = new AttachmentDto(attachment, "fixture.md", Files.size(stored), "text/plain", "/fixtures/original.txt");
        var snapshot = new AttachmentSourceStore.Snapshot(dto, scope.ownerNamespace(), "7",
                DigestUtils.sha256Hex(Files.readAllBytes(stored)), revision, "synthetic", 1L,
                Long.MAX_VALUE, 2, mapper.writeValueAsString(List.of(unit(repeated, "page 4"), unit(otherPage, "page 5"),
                        unit(thirdPage, "page 6"))),
                "TEXT_READY", "INDEXED", "INDEXED", null);
        var authority = sourceAuthority(mapper, ownedSession, scope, snapshot, stored);
        var current = authority.source(scope, new KgChunk.SourceRef(sourceId, revision)).orElseThrow();
        var first = indexedReference(scope, current, chunks.get(0), 0);
        var second = indexedReference(scope, current, chunks.get(1), 1);
        var contrast = indexedReference(scope, current, otherPage, chunks.size());
        var extra = indexedReference(scope, current, thirdPage, chunks.size() + 1);
        assertNotEquals(first.attachmentChunkId(), second.attachmentChunkId());

        assertTrue(authority.source(foreign, first).isEmpty());
        assertTrue(authority.source(scope, new KgChunk.SourceRef(sourceId, revision - 1, first.attachmentChunkId())).isEmpty());
        assertTrue(authority.attachmentContents(current, foreign, first).isEmpty());
        assertTrue(authority.attachmentContents(current, scope.withPolicy(3, true), first).isEmpty());
        assertTrue(authority.attachmentContents(current, scope,
                new KgChunk.SourceRef(sourceId, revision, "uncertified-chunk")).isEmpty());

        var firstRow = authority.attachmentContents(current, scope, first).get(0);
        var secondRow = authority.attachmentContents(current, scope, second).get(0);
        var contrastingRow = authority.attachmentContents(current, scope, contrast).get(0);
        var firstContent = firstRow.textSegment();
        var secondContent = secondRow.textSegment();
        var contrasting = contrastingRow.textSegment();
        assertEquals(firstContent.text(), secondContent.text());
        assertEquals(firstContent.metadata().getString("locator"), secondContent.metadata().getString("locator"));
        assertNotEquals(firstContent.metadata().getString("locator"), contrasting.metadata().getString("locator"));
        assertEquals(first.attachmentChunkId(), firstContent.metadata().getString("chunkId"));
        assertEquals(second.attachmentChunkId(), secondContent.metadata().getString("chunkId"));
        assertEquals(contrast.attachmentChunkId(), contrasting.metadata().getString("chunkId"));
        for (var restored : List.of(firstContent, secondContent, contrasting)) {
            var meta = restored.metadata();
            assertEquals(sourceId, meta.getString("sourceId"));
            assertEquals(revision, meta.getLong("sourceRevision"));
            assertEquals(scope.ownerNamespace(), meta.getString("general_graph_owner_namespace"));
            assertEquals(scope.sessionId(), meta.getLong("general_graph_session_id"));
            assertEquals(scope.consentEpoch(), meta.getLong("general_graph_consent_epoch"));
        }
        var policy = new NovaOrchestrationProperties();
        if (!defaultAnchor) policy.getRagCompressor().setAnchorProbeEnabled(false);
        TraceStore.clear();
        try {
            TraceStore.put("overdrive.score", 0.8);
            var input = defaultAnchor ? List.of(firstRow, secondRow, contrastingRow,
                    authority.attachmentContents(current, scope, extra).get(0), firstRow)
                    : List.of(firstRow, secondRow, contrastingRow, firstRow);
            var selected = new DynamicContextCompressor(policy).composeForPrompt("AX120 glycol inlet", List.of(), input);
            assertTrue(selected.decision().activated());
            if (defaultAnchor) {
                assertEquals(Boolean.TRUE, TraceStore.get("prompt.context.composer.anchorProbe.applied"));
                assertEquals(Boolean.FALSE, TraceStore.get("prompt.context.composer.anchorProbe.failSoft"));
                assertEquals(5, TraceStore.get("prompt.context.composer.anchorProbe.finalCap"));
            }
            var chunkIds = selected.rag().stream().map(item -> item.textSegment().metadata().getString("chunkId")).toList();
            var expectedChunkIds = defaultAnchor
                    ? java.util.Set.of(first.attachmentChunkId(), second.attachmentChunkId(), contrast.attachmentChunkId(),
                            extra.attachmentChunkId())
                    : java.util.Set.of(first.attachmentChunkId(), second.attachmentChunkId(), contrast.attachmentChunkId());
            assertEquals(expectedChunkIds, java.util.Set.copyOf(chunkIds));
            assertEquals(expectedChunkIds.size(), chunkIds.size(), "remove only the repeated original position");
        } finally {
            TraceStore.clear();
        }
    }

    private static Map<String,String> unit(String text, String locator) {
        return Map.of("text", text, "displayName", "fixture.md", "documentRole", "REFERENCE", "locator", locator);
    }

    private static GeneralGraphSourceAuthority sourceAuthority(ObjectMapper mapper, ChatSession session,
            GeneralGraphScope scope, AttachmentSourceStore.Snapshot snapshot, Path stored) {
        var sessions = mock(ChatSessionRepository.class);
        when(sessions.findByIdForUpdate(scope.sessionId())).thenReturn(Optional.of(session));
        var store = mock(AttachmentSourceStore.class);
        when(store.withCurrent(eq(scope), eq(snapshot.dto().id()), eq(snapshot.sourceRevision()), any()))
                .thenAnswer(invocation -> {
                    Function<AttachmentSourceStore.Snapshot, ?> read = invocation.getArgument(3);
                    return Optional.ofNullable(read.apply(snapshot));
                });
        var storage = mock(LocalFileStorageService.class);
        when(storage.resolveStoredPath(snapshot.dto().url())).thenReturn(Optional.of(stored));
        var authority = new GeneralGraphSourceAuthority(sessions, mock(ChatMessageRepository.class), mapper);
        ReflectionTestUtils.setField(authority, "attachmentSources", store);
        ReflectionTestUtils.setField(authority, "attachmentStorage", storage);
        return authority;
    }

    private static KgChunk.SourceRef indexedReference(GeneralGraphScope scope, com.example.lms.assist.MemoryEvidence evidence,
            String piece, int index) {
        String inner = GraphRagChunkingService.attachmentChunkId(Long.toString(scope.sessionId()), piece, evidence.sourceId(), index);
        return new KgChunk.SourceRef(evidence.sourceId(), evidence.sourceRevision(), KgChunk.scopedChunkId(scope, evidence, inner));
    }
}
