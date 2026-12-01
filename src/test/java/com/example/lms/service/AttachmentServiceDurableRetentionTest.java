package com.example.lms.service;

import com.example.lms.dto.AttachmentDto;
import com.example.lms.storage.LocalFileStorageService;
import org.junit.jupiter.api.Test;
import org.springframework.web.multipart.MultipartFile;

import java.io.ByteArrayInputStream;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Contract for demoreview-fix-0388786f split (chat-rag:no-live-documents-corpus-empty):
 * the 24h in-memory metadata janitor must not tombstone durable attachment_source
 * rows, and durable rows must not be created with the in-memory TTL as their
 * expiry deadline.  Physical deletion of uploaded bytes on expiry is the
 * test-pinned contract and stays.
 */
class AttachmentServiceDurableRetentionTest {

    private static AttachmentService durableService(
            LocalFileStorageService storage, AttachmentSourceStore durable) throws Exception {
        AttachmentService service = new AttachmentService(
                storage, mock(com.example.lms.file.FileIngestionService.class));
        Field f = AttachmentService.class.getDeclaredField("durableStore");
        f.setAccessible(true);
        f.set(service, durable);
        return service;
    }

    @SuppressWarnings("unchecked")
    private static <T> T fieldOf(AttachmentService service, String name) throws Exception {
        Field f = AttachmentService.class.getDeclaredField(name);
        f.setAccessible(true);
        return (T) f.get(service);
    }

    @Test
    void metadataExpiryDoesNotTombstoneDurableRowButStillDeletesUploadedBytes() throws Exception {
        LocalFileStorageService storage = mock(LocalFileStorageService.class);
        AttachmentSourceStore durable = mock(AttachmentSourceStore.class);
        AttachmentService service = durableService(storage, durable);
        Map<String, AttachmentDto> repo = fieldOf(service, "repo");
        Map<String, Long> retained = fieldOf(service, "retainedAtEpochMsById");
        repo.put("doc-1",
                new AttachmentDto("doc-1", "codename.md", 128L, "text/markdown", "chat/codename.md"));
        retained.put("doc-1", 1_000_000L);
        when(durable.expiredIds(anyLong())).thenReturn(List.of());

        int evicted = service.evictExpired(1_000_000L + AttachmentService.DEFAULT_RETENTION_TTL_MS);

        assertEquals(1, evicted);
        assertFalse(repo.containsKey("doc-1"));
        verify(durable, never()).tombstone(anyString());
        verify(storage).delete("chat/codename.md");
    }

    @Test
    void durableRowIsCreatedWithoutRetentionDeadline() throws Exception {
        LocalFileStorageService storage = mock(LocalFileStorageService.class);
        AttachmentSourceStore durable = mock(AttachmentSourceStore.class);
        AttachmentService service = durableService(storage, durable);
        MultipartFile file = mock(MultipartFile.class);
        when(file.isEmpty()).thenReturn(false);
        when(file.getOriginalFilename()).thenReturn("codename.md");
        when(file.getContentType()).thenReturn("text/markdown");
        when(file.getSize()).thenReturn(5L);
        when(file.getInputStream())
                .thenReturn(new ByteArrayInputStream("hello".getBytes(StandardCharsets.UTF_8)));
        when(storage.save(any(MultipartFile.class), eq("chat"))).thenReturn("chat/codename.md");

        service.saveAll(List.of(file), AttachmentOwnerIdentity.forAnonymous("owner-key-1"));

        verify(durable).create(any(AttachmentDto.class), anyString(), isNull(), anyString(),
                anyLong(), eq(Long.MAX_VALUE));
    }
}
