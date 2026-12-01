package com.example.lms.service;

import com.example.lms.dto.AttachmentDto;
import com.example.lms.file.FileIngestionService;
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
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AttachmentServiceVideoMobileTest {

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
