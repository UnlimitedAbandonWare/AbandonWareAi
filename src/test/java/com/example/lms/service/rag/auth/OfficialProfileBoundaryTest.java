package com.example.lms.service.rag.auth;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.util.ReflectionTestUtils.setField;

import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class OfficialProfileBoundaryTest {
    private DomainProfileLoader profiles(String deny) {
        var loader = new DomainProfileLoader(new DomainWhitelist());
        setField(loader, "defaultProfile", "official");
        setField(loader, "officialExtraCsv", "publisher.example");
        setField(loader, "officialDenyCsv", deny);
        loader.load();
        return loader;
    }

    @Test void broadPublisherDoesNotAuthorizeUserPosts() {
        var loader = profiles("");
        assertAll(
                () -> assertFalse(loader.isAllowedByProfile("https://community.publisher.example/t/7", "official")),
                () -> assertFalse(loader.isAllowedByProfile("https://forums.publisher.example/help/7", null)),
                () -> assertFalse(loader.isAllowedByProfile("https://publisher.example/community/posts/7", "official")),
                () -> assertFalse(loader.isAllowedByProfile("publisher.example/forum/42", "official")),
                () -> assertFalse(loader.isAllowedByProfile("https://publisher.example/en-us/community/posts/7", "official")),
                () -> assertFalse(loader.isAllowedByProfile("https://publisher.example/%66orum/42", "official")));
    }

    @Test void publisherDocumentsAndOtherProfilesKeepTheirMeaning() {
        var loader = profiles("");
        assertTrue(loader.isAllowedByProfile("https://docs.publisher.example/guide#topic", "official"));
        assertTrue(loader.isAllowedByProfile("https://publisher.example/docs/forum/settings", "official"));
        assertTrue(loader.isAllowedByProfile("https://publisher.example/community/standards", "official"));
        assertTrue(loader.isAllowedByProfile("https://community.publisher.example/thread", "docs"));
        assertFalse(loader.isAllowedByProfile("https://notpublisher.example/docs", "official"));
    }

    @Test void denyWinsOverParentAndFallbackProfile() {
        var loader = profiles("blocked.publisher.example");
        assertFalse(loader.isAllowedByProfile("https://blocked.publisher.example/doc", "official"));
        assertFalse(loader.isAllowedByProfile("https://sub.blocked.publisher.example/doc", "missing"));
        assertTrue(loader.isAllowedByProfile("https://unblocked.publisher.example/doc", "official"));
    }

    @Test void reloadedFileCannotRestoreExcludedPublisher(@TempDir Path dir) throws Exception {
        var loader = profiles("excluded.example");
        Files.writeString(dir.resolve("official.txt"), "excluded.example\nindependent.example\n");
        setField(loader, "externalDir", dir.toString());
        loader.load();
        assertTrue(loader.isAllowedByProfile("https://independent.example/doc", "official"));
        assertFalse(loader.isAllowedByProfile("https://publisher.example/doc", "official"));
        assertFalse(loader.isAllowedByProfile("https://excluded.example/doc", "official"));
        assertFalse(loader.isAllowedByProfile("https://docs.excluded.example/doc", "official"));
    }
}
