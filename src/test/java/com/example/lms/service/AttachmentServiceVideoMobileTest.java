package com.example.lms.service;

import com.example.lms.dto.AttachmentDto;
import com.example.lms.ensemble.PreparedContextPacket;
import com.example.lms.file.FileIngestionService;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.storage.LocalFileStorageService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class AttachmentServiceVideoMobileTest {
    @Test
    void canKeepAnExactMiddleExcerptWhenManyAttachmentsShareTheBudget() {
        var leading = "Background detail without the requested identifier.\n".repeat(400);
        var fact = "CinderCheckpoint is 381 meters.\n";
        String report = leading + fact + leading;
        var files = new java.util.ArrayList<MultipartFile>();
        files.add(new MockMultipartFile("files", "report.txt", "text/plain",
                report.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        for (int index = 0; index < 9; index++) {
            files.add(new MockMultipartFile("files", "support-" + index + ".txt", "text/plain", new byte[]{'X'}));
        }
        String sessionId = "attachment-budget-session";
        var saved = service.saveAll(files, sessionId, owner);
        assertEquals(10, saved.size());
        var results = service.asDocumentsForSession(saved.stream().map(AttachmentDto::id).toList(),
                sessionId, owner, "What is CinderCheckpoint?");
        var matching = results.stream().filter(document -> document.text().contains(fact)).findFirst().orElseThrow();
        var metadata = matching.metadata().toMap();
        assertEquals(matching.text(), report.substring((int) metadata.get("startOffset"), (int) metadata.get("endOffset")));
        assertTrue(matching.text().length() <= 1_600);
        assertTrue(results.stream().mapToInt(document -> document.text().length()).sum() <= 16_000);
    }

    @Test
    void retrievesMiddlePassagesWithoutChangingDurableSourceWhenQuestionChanges() throws IOException {
        var leading = "Unrelated section of the synthetic report.\n".repeat(550);
        var first = "QuorzaFallback is 73 seconds.\n";
        var second = "CinderCheckpoint is 381 meters.\n";
        String report = leading + first + "Unrelated schedule.\n".repeat(120) + second + leading;
        byte[] bytes = report.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        var file = new MockMultipartFile("files", "report.txt", "text/plain", bytes);
        String sessionId = "middle-evidence-session";
        var dto = service.saveAll(List.of(file), sessionId, owner).get(0);
        var supportFiles = new java.util.ArrayList<MultipartFile>();
        for (int index = 0; index < 9; index++) {
            supportFiles.add(new MockMultipartFile("files", "support-" + index + ".txt", "text/plain", new byte[]{'X'}));
        }
        var support = service.saveAll(supportFiles, sessionId, owner);
        var store = mock(AttachmentSourceStore.class);
        String digest = org.apache.commons.codec.digest.DigestUtils.sha256Hex(bytes);
        var source = new java.util.concurrent.atomic.AtomicReference<>(new AttachmentSourceStore.Snapshot(dto,
                owner.hash(), sessionId, digest, 1, null, 1, Long.MAX_VALUE, 0,
                null, "PENDING", "NOT_INDEXED", "NOT_INDEXED", ""));
        when(store.find(dto.id())).thenAnswer(call -> Optional.ofNullable(source.get()));
        for (var extra : support) {
            when(store.find(extra.id())).thenReturn(Optional.of(new AttachmentSourceStore.Snapshot(extra,
                    owner.hash(), sessionId, org.apache.commons.codec.digest.DigestUtils.sha256Hex(new byte[]{'X'}),
                    1, null, 1, Long.MAX_VALUE, 0, null, "PENDING", "NOT_INDEXED", "NOT_INDEXED", "")));
        }
        when(store.recordText(eq(dto.id()), anyLong(), eq(digest), eq(FileIngestionService.PARSER_VERSION),
                anyString(), anyString())).thenAnswer(call -> {
            String units = call.getArgument(4);
            var current = source.get();
            if (!units.equals(current.unitsJson())) {
                source.set(new AttachmentSourceStore.Snapshot(dto, owner.hash(), sessionId, digest,
                        current.sourceRevision() + 1, FileIngestionService.PARSER_VERSION, 1, Long.MAX_VALUE, 0,
                        units, call.getArgument(5), "NOT_INDEXED", "NOT_INDEXED", ""));
            }
            return Optional.of(source.get());
        });
        org.springframework.test.util.ReflectionTestUtils.setField(service, "durableStore", store);

        var results = service.asDocumentsForSession(List.of(dto.id()), sessionId, owner, "What is QuorzaFallback?");
        assertTrue(results.get(0).text().contains(first));
        assertTrue(results.stream().mapToInt(document -> document.text().length()).sum() <= 16_000);
        var matching = results.get(0);
        var metadata = matching.metadata().toMap();
        assertEquals(matching.text(), report.substring((int) metadata.get("startOffset"), (int) metadata.get("endOffset")));
        var afterFirst = source.get();
        assertFalse(afterFirst.unitsJson().contains(first.strip()));
        source.set(new AttachmentSourceStore.Snapshot(dto, owner.hash(), sessionId, digest,
                afterFirst.sourceRevision(), afterFirst.parserVersion(), 1, Long.MAX_VALUE, 23,
                afterFirst.unitsJson(), afterFirst.textState(), "INDEXED", "INDEXED", ""));

        var selected = new java.util.ArrayList<String>();
        selected.add(dto.id());
        selected.addAll(support.stream().map(AttachmentDto::id).toList());
        var next = service.asDocumentsForSession(selected, sessionId, owner, "What is CinderCheckpoint?");
        assertTrue(next.get(0).text().contains(second));
        assertTrue(next.get(0).text().length() <= 1_600);
        assertEquals(afterFirst.sourceRevision(), source.get().sourceRevision());
        assertEquals(23, source.get().consentEpoch());
        assertEquals("INDEXED", source.get().graphState());
        verify(store, times(1)).recordText(eq(dto.id()), anyLong(), eq(digest),
                eq(FileIngestionService.PARSER_VERSION), anyString(), anyString());
        assertTrue(service.asDocumentsForSession(List.of(dto.id()), sessionId, stranger, "What is QuorzaFallback?").isEmpty());
        var packet = PreparedContextPacket.originals(PromptContext.builder()
                .userQuery("What is QuorzaFallback?").localDocs(List.of(matching)).build(), "test-request");
        assertTrue(service.contextSourcesCurrent(packet, owner, sessionId));
        assertFalse(service.contextSourcesCurrent(packet, stranger, sessionId));
        assertFalse(service.contextSourcesCurrent(packet, owner, "other-session"));
        var clippedPacket = PreparedContextPacket.originals(PromptContext.builder()
                .userQuery("What is CinderCheckpoint?").localDocs(List.of(next.get(0))).build(), "test-request-2");
        assertTrue(service.contextSourcesCurrent(clippedPacket, owner, sessionId));
        var modified = new java.util.HashMap<>(metadata);
        modified.put("locator", "L1-1:13-26");
        var wrongLocator = dev.langchain4j.data.document.Document.from(matching.text(),
                dev.langchain4j.data.document.Metadata.from(modified));
        var mismatchedPacket = PreparedContextPacket.originals(PromptContext.builder()
                .userQuery("What is QuorzaFallback?").localDocs(List.of(wrongLocator)).build(), "test-request");
        assertFalse(service.contextSourcesCurrent(mismatchedPacket, owner, sessionId));
        bytes[0] = (byte) 'X';
        Files.write(new TempStorage(uploadRoot).resolveStoredPath(dto.url()).orElseThrow(), bytes);
        assertFalse(service.contextSourcesCurrent(packet, owner, sessionId));
    }


    @TempDir
    Path uploadRoot;

    private AttachmentService service;
    private AttachmentOwnerIdentity owner;
    private AttachmentOwnerIdentity stranger;

    @BeforeEach
    void setUp() {
        TraceStore.clear();
        service = new AttachmentService(new TempStorage(uploadRoot), new FileIngestionService());
        owner = AttachmentOwnerIdentity.forAnonymous("mobile-device-owner");
        stranger = AttachmentOwnerIdentity.forAnonymous("mobile-device-stranger");
    }

    /**
     * Deterministic storage double used by service-layer tests to inspect
     * temporary files directly under {@link #uploadRoot}.
     */
    private static final class TempStorage extends LocalFileStorageService {
        private final Path root;

        private TempStorage(Path root) {
            this.root = root;
        }

        @Override
        public String save(MultipartFile file, String subPath) {
            try {
                String original = String.valueOf(file.getOriginalFilename());
                String ext = original.contains(".")
                        ? original.substring(original.lastIndexOf('.'))
                        : "";
                String relative = (subPath == null || subPath.isBlank() ? "" : subPath + "/")
                        + UUID.randomUUID() + ext;
                Path target = root.resolve(relative).normalize();
                Files.createDirectories(target.getParent());
                Files.write(target, file.getBytes());
                return "/uploads/" + relative;
            } catch (IOException e) {
                throw new RuntimeException(e);
            }
        }

        @Override
        public Optional<Path> resolveStoredPath(String storedPath) {
            if (storedPath == null || !storedPath.startsWith("/uploads/")) {
                return Optional.empty();
            }
            Path target = root.resolve(storedPath.substring("/uploads/".length())).normalize();
            return target.startsWith(root) && Files.isRegularFile(target)
                    ? Optional.of(target)
                    : Optional.empty();
        }

        @Override
        public boolean delete(String storedPath) {
            var path = resolveStoredPath(storedPath);
            if (path.isEmpty()) {
                return false;
            }
            try {
                return Files.deleteIfExists(path.get());
            } catch (IOException e) {
                return false;
            }
        }
    }

    private static byte[] fakeVideoBytes() {
        // ftyp/isom MP4-style header prefix; contents are never decoded as text.
        return new byte[]{0x00, 0x00, 0x00, 0x18, 'f', 't', 'y', 'p', 'i', 's', 'o', 'm',
                0x00, 0x00, 0x02, 0x00, 'i', 's', 'o', 'm', 'a', 'v', 'c', '1', 0x7f, 0x10};
    }

    @Test
    void mobileVideoUploadKeepsMetadataAndOwnerBinding() {
        MockMultipartFile video = new MockMultipartFile("files", "clip.mp4", "video/mp4", fakeVideoBytes());
        List<AttachmentDto> saved = service.saveAll(List.of(video), "sess-mobile-1", owner);

        assertEquals(1, saved.size());
        AttachmentDto dto = saved.get(0);
        assertNotNull(dto.id());
        assertEquals("clip.mp4", dto.name());
        assertEquals("video/mp4", dto.contentType());
        assertEquals(video.getSize(), dto.size());
        assertNotNull(dto.url());

        assertTrue(service.find(dto.id(), owner).isPresent());
        assertTrue(service.find(dto.id(), stranger).isEmpty());

        var bySession = service.findBySession("sess-mobile-1", owner);
        assertEquals(1, bySession.size());
        assertEquals(dto.id(), bySession.get(0).id());
        assertTrue(service.findBySession("sess-mobile-1", stranger).isEmpty());
        assertEquals(List.of(dto.id()), service.findIdsBySession("sess-mobile-1", 10, owner));
    }

    @Test
    void rawVideoBytesAreSkippedWithExplicitBinaryMediaReason() {
        MockMultipartFile video = new MockMultipartFile(
                "files", "clip.mov", "video/quicktime", fakeVideoBytes());
        var saved = service.saveAll(List.of(video), "sess-mobile-2", owner);

        var docs = service.asDocumentsForSession(List.of(saved.get(0).id()), "sess-mobile-2", owner);

        assertTrue(docs.isEmpty());
        assertEquals("binary_media", TraceStore.get("attachment.extraction.skippedReason"));
        assertEquals("video", TraceStore.get("attachment.extraction.binaryMediaKind"));
        assertEquals(1L, TraceStore.getLong("attachment.extraction.skippedCount"));
        assertEquals(0, TraceStore.get("attachment.localDocs.count"));
    }

    @Test
    void realVideoFramesStayWithTheUploadedFileOwnerAndSession() throws Exception {
        Path clip = uploadRoot.resolve("frames.mp4");
        Process encoder;
        try {
            encoder = new ProcessBuilder("ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi",
                    "-i", "color=c=blue:s=160x96:r=10:d=2", "-c:v", "mpeg4",
                    "-threads", "1", clip.toString()).redirectErrorStream(true).start();
        } catch (IOException unavailable) {
            org.junit.jupiter.api.Assumptions.assumeTrue(false, "native FFmpeg executable unavailable");
            return;
        }
        try {
            assertTrue(encoder.waitFor(10, java.util.concurrent.TimeUnit.SECONDS));
            assertEquals(0, encoder.exitValue());
        } finally {
            if (encoder.isAlive()) encoder.destroyForcibly();
        }
        var upload = new MockMultipartFile("files", "frames.mp4", "video/mp4", Files.readAllBytes(clip));
        var owned = service.saveAll(List.of(upload), "frame-session", owner).get(0);
        var ids = List.of(owned.id());

        assertTrue(service.visualInputsForSession(ids, "frame-session", stranger).isEmpty());
        assertTrue(service.visualInputsForSession(ids, "other-session", owner).isEmpty());
        assertTrue(service.visualInputsForSession(ids, null, owner).isEmpty());
        var frames = service.visualInputsForSession(ids, "frame-session", owner);
        assertEquals(3, frames.size());
        assertTrue(frames.get(0).requestedOffsetSeconds() < frames.get(2).requestedOffsetSeconds());
        for (var frame : frames) {
            assertEquals("image/jpeg", frame.image().image().mimeType());
            var bytes = java.util.Base64.getDecoder().decode(frame.image().image().base64Data());
            assertEquals(0xff, bytes[0] & 0xff);
            assertEquals(0xd8, bytes[1] & 0xff);
            assertTrue(bytes.length < 1_048_576);
        }
        var question = dev.langchain4j.data.message.UserMessage.from("What does the clip show?");
        var multimodal = ChatWorkflow.withAttachmentVisuals(question, frames);
        assertEquals(question.contents().get(0), multimodal.contents().get(0));
        assertEquals(3, multimodal.contents().stream()
                .filter(dev.langchain4j.data.message.ImageContent.class::isInstance).count());
        assertTrue(multimodal.contents().stream()
                .filter(dev.langchain4j.data.message.TextContent.class::isInstance)
                .map(dev.langchain4j.data.message.TextContent.class::cast)
                .anyMatch(part -> part.text().contains("Video frame sampled near")));
    }

    @Test
    void octetStreamMobileMediaIsStillBinaryNotUtf8Garbage() {
        // Mobile uploads frequently arrive with a generic content type.
        MockMultipartFile video = new MockMultipartFile(
                "files", "recording.webm", "application/octet-stream", fakeVideoBytes());
        MockMultipartFile image = new MockMultipartFile(
                "files", "photo.heic", "application/octet-stream", fakeVideoBytes());
        var saved = service.saveAll(List.of(video, image), "sess-mobile-3", owner);
        var ids = saved.stream().map(AttachmentDto::id).toList();

        var docs = service.asDocumentsForSession(ids, "sess-mobile-3", owner);

        assertTrue(docs.isEmpty(), "binary bytes must never be decoded as UTF-8 text");
        assertEquals("binary_media", TraceStore.get("attachment.extraction.skippedReason"));
        assertEquals(2L, TraceStore.getLong("attachment.extraction.skippedCount"));
    }

    @Test
    void cachedTranscriptStillProducesVideoDocumentMetadata() {
        MockMultipartFile video = new MockMultipartFile("files", "clip.mp4", "video/mp4", fakeVideoBytes());
        var saved = service.saveAll(List.of(video), "sess-mobile-4", owner);
        String id = saved.get(0).id();
        service.cacheExtractedText(id, "mobile transcript text");

        var docs = service.asDocumentsForSession(List.of(id), "sess-mobile-4", owner);

        assertEquals(1, docs.size());
        assertEquals("mobile transcript text", docs.get(0).text());
        var meta = docs.get(0).metadata().toMap();
        assertEquals("video", meta.get("attachmentType"));
        assertEquals("video/mp4", meta.get("contentType"));
        assertEquals("clip.mp4", meta.get("name"));
        assertEquals(id, meta.get("attachmentId"));
    }

    @Test
    void cachedTranscriptStillProducesImageDocumentMetadata() {
        MockMultipartFile image = new MockMultipartFile("files", "photo.png", "image/png", fakeVideoBytes());
        var saved = service.saveAll(List.of(image), "sess-mobile-5", owner);
        String id = saved.get(0).id();
        service.cacheExtractedText(id, "image caption");

        var docs = service.asDocumentsForSession(List.of(id), "sess-mobile-5", owner);

        assertEquals(1, docs.size());
        assertEquals("image", docs.get(0).metadata().toMap().get("attachmentType"));
    }

    @Test
    void missingAttachmentIdRecordsMetadataMissingReason() {
        var docs = service.asDocuments(List.of("ghost-id"));

        assertTrue(docs.isEmpty());
        assertEquals("metadata_missing", TraceStore.get("attachment.extraction.skippedReason"));
        assertEquals(1L, TraceStore.getLong("attachment.extraction.skippedCount"));
    }

    @Test
    void deletedStoredBytesRecordStoredBytesMissingReason() throws IOException {
        MockMultipartFile video = new MockMultipartFile("files", "clip.mp4", "video/mp4", fakeVideoBytes());
        var saved = service.saveAll(List.of(video), "sess-mobile-6", owner);
        AttachmentDto dto = saved.get(0);
        Files.delete(uploadRoot.resolve(dto.url().substring("/uploads/".length())));

        var docs = service.asDocumentsForSession(List.of(dto.id()), "sess-mobile-6", owner);

        assertTrue(docs.isEmpty());
        assertEquals("stored_bytes_missing", TraceStore.get("attachment.extraction.skippedReason"));
    }

    @Test
    void textAttachmentStillProducesDocument() {
        MockMultipartFile note = new MockMultipartFile(
                "files", "note.txt", "text/plain",
                "hello mobile world".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var saved = service.saveAll(List.of(note), "sess-mobile-7", owner);

        var docs = service.asDocumentsForSession(List.of(saved.get(0).id()), "sess-mobile-7", owner);

        assertEquals(1, docs.size());
        assertTrue(docs.get(0).text().contains("hello mobile world"));
        assertEquals("text", docs.get(0).metadata().toMap().get("attachmentType"));
        assertNull(TraceStore.get("attachment.extraction.skippedReason"));
    }

    @Test
    void realLocalStorageAcceptsMobileVideoAndHeicUploads() {
        LocalFileStorageService realStorage = new LocalFileStorageService();
        org.springframework.test.util.ReflectionTestUtils.setField(realStorage, "rootDir", uploadRoot.toString());
        org.springframework.test.util.ReflectionTestUtils.setField(realStorage, "uploadPublicPrefix", "/uploads/");
        org.springframework.test.util.ReflectionTestUtils.setField(realStorage, "maxBytes", 10_485_760L);
        AttachmentService realService = new AttachmentService(realStorage, new FileIngestionService());

        MockMultipartFile mp4 = new MockMultipartFile("files", "mobile-clip.mp4", "video/mp4", fakeVideoBytes());
        MockMultipartFile mov = new MockMultipartFile("files", "ios-clip.mov", "video/quicktime", fakeVideoBytes());
        MockMultipartFile heic = new MockMultipartFile("files", "iphone-photo.heic", "image/heic", fakeVideoBytes());
        var saved = realService.saveAll(List.of(mp4, mov, heic), "sess-mobile-real", owner);

        assertEquals(3, saved.size());
        for (AttachmentDto dto : saved) {
            assertTrue(realStorage.resolveStoredPath(dto.url()).isPresent());
        }
    }
}
