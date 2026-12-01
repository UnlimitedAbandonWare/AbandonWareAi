package com.example.lms.service.rag.auth;

import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

class DomainProfileLoaderOfficialContractTest {
    private static final List<String> DOCUMENTATION_HOSTS = List.of(
            "docs.python.org", "docs.aws.amazon.com", "docs.github.com");

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "docs.python.org", "docs.aws.amazon.com", "docs.github.com"
    })
    void verifiedDocumentationHostsAreOfficialAndInheritedByDocs(String host) {
        DomainProfileLoader loader = new DomainProfileLoader(null);
        loader.load();
        assertTrue(loader.isAllowedByProfile("https://" + host + "/reference/", "official"));
        assertTrue(loader.isAllowedByProfile("https://" + host + "/reference/", "docs"));
        assertTrue(loader.isAllowedByProfile("HTTPS://" + host.toUpperCase(java.util.Locale.ROOT) + "/", "official"));
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "platform.openai.com", "docs.python.org", "docs.aws.amazon.com", "docs.github.com"
    })
    void knownOfficialHostsRetainExistingBareHostAndPortFallback(String host) {
        DomainProfileLoader loader = new DomainProfileLoader(null);
        loader.load();
        for (String locator : List.of(host, host + "/reference", host + ":443/reference")) {
            assertTrue(loader.isAllowedByProfile(locator, "official"), locator);
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "docs.python.org", "docs.aws.amazon.com", "docs.github.com"
    })
    void verifiedDocumentationHostEntriesDoNotTrustChildrenOrSpoofedUrls(String host) {
        DomainProfileLoader loader = new DomainProfileLoader(null);
        loader.load();
        for (String url : List.of("https://evil." + host + "/", "https://www." + host + "/",
                "https://" + host + ".evil.example/", "https://not" + host + "/",
                "https://" + host + "@evil.example/", "https://evil@" + host + "/",
                "evil@" + host, "https://evil.example/path/" + host,
                "https://evil.example/?source=https://" + host, "file://" + host + "/",
                "//" + host + "/")) {
            assertFalse(loader.isAllowedByProfile(url, "official"), url);
            assertFalse(loader.isAllowedByProfile(url, "docs"), url);
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "docs.python.org", "docs.aws.amazon.com", "docs.github.com"
    })
    void officialDocumentPriorityIsInvariantToNeutralAndUncertainCommunityMentions(String host) {
        var context = new com.example.lms.service.guard.GuardContext();
        context.setUserQuery("Summarize the official documentation.");
        context.setOfficialOnly(true);
        context.setMinCitations(2);
        com.example.lms.service.guard.GuardContextHolder.set(context);
        try {
            for (String suffix : List.of("", " This page links to the community.", " This page links to the forum.",
                    " This behavior is uncertain and has not been verified by the community.")) {
                com.example.lms.search.TraceStore.clear();
                var docs = List.of(
                        new com.example.lms.service.guard.EvidenceAwareGuard.EvidenceDoc(
                                "https://" + host + "/reference-a", "Language reference A", "Reference material." + suffix),
                        new com.example.lms.service.guard.EvidenceAwareGuard.EvidenceDoc(
                                "https://" + host + "/reference-b", "Language reference B", "Reference material." + suffix));
                String output = new com.example.lms.service.guard.EvidenceAwareGuard().degradeToEvidenceList(docs, false);
                assertEquals(2, com.example.lms.search.TraceStore.get("guard.degradedToEvidence.priorityEvidenceCount"), output);
                assertFalse(output.startsWith("evidence_needed:"), output);
                assertEquals(2, context.getMinCitations());
                if (suffix.contains("uncertain")) assertTrue(output.contains("uncertain and has not been verified"), output);
            }
        } finally {
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "docs.python.org", "docs.aws.amazon.com", "docs.github.com"
    })
    void explicitProfileDenialsStillRemoveRestoredDocumentationHost(String host) {
        DomainProfileLoader loader = new DomainProfileLoader(null);
        org.springframework.test.util.ReflectionTestUtils.setField(loader, "officialDenyCsv", host);
        org.springframework.test.util.ReflectionTestUtils.setField(loader, "docsDenyCsv", host);
        loader.load();
        assertFalse(loader.isAllowedByProfile("https://" + host + "/", "official"));
        assertFalse(loader.isAllowedByProfile("https://" + host + "/", "docs"));
    }

    @Test
    void externalProfilesStillReplaceBuiltinDocumentationEntries(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory)
            throws Exception {
        java.nio.file.Files.writeString(directory.resolve("official.txt"), "openai.com\n");
        java.nio.file.Files.writeString(directory.resolve("docs.txt"), "openai.com\n");
        DomainProfileLoader loader = new DomainProfileLoader(null);
        org.springframework.test.util.ReflectionTestUtils.setField(loader, "externalDir", directory.toString());
        loader.load();
        for (String host : DOCUMENTATION_HOSTS) {
            assertFalse(loader.isAllowedByProfile("https://" + host + "/", "official"));
            assertFalse(loader.isAllowedByProfile("https://" + host + "/", "docs"));
        }
        assertTrue(loader.isAllowedByProfile("https://platform.openai.com/docs/", "official"));
    }

    @Test
    void restoringDocumentationDoesNotPromotePublicHostingOrWholeVendorFamilies() {
        DomainProfileLoader loader = new DomainProfileLoader(null);
        loader.load();
        for (String host : List.of("python.org", "discuss.python.org", "wiki.python.org", "forum.python.org",
                "aws.amazon.com", "example.s3.amazonaws.com", "github.com", "example.github.io",
                "readthedocs.io", "example.readthedocs.io", "javadoc.io", "docs.rs")) {
            assertFalse(loader.isAllowedByProfile("https://" + host + "/", "official"), host);
        }
        for (String host : List.of("platform.openai.com", "developers.openai.com", "learn.microsoft.com",
                "developer.apple.com", "cloud.google.com", "docs.oracle.com", "docs.spring.io")) {
            assertTrue(loader.isAllowedByProfile("https://" + host + "/", "official"), host);
        }
    }

    @Test
    void builtInOfficialSeparatesVendorHostsFromCommunityAndSuffixImpostors() {
        DomainProfileLoader loader = new DomainProfileLoader(new DomainWhitelist());
        loader.load();
        assertTrue(loader.isAllowedByProfile("https://openai.com/docs", "official"));
        assertTrue(loader.isAllowedByProfile("https://platform.openai.com/docs", "official"));
        for (String host : List.of("namu.wiki", "blog.naver.com", "example.tistory.com",
                "medium.com", "notopenai.com", "openai.com.example.test")) {
            assertFalse(loader.isAllowedByProfile("https://" + host + "/synthetic", "official"), host);
        }
        assertFalse(loader.isAllowedByProfile("", "official"));
        assertFalse(loader.isAllowedByProfile("http://[invalid", "official"));
    }

    @Test
    void unknownProfileFallsBackToRestrictedOfficialInsteadOfPermissiveWhitelist() {
        DomainWhitelist whitelist = new DomainWhitelist();
        assertTrue(whitelist.isOfficial("https://blog.naver.com/synthetic"));
        DomainProfileLoader loader = new DomainProfileLoader(whitelist);
        loader.load();
        assertTrue(loader.isAllowedByProfile("https://openai.com/docs", "missing-profile"));
        assertFalse(loader.isAllowedByProfile("https://blog.naver.com/synthetic", "missing-profile"));
    }

    @Test
    void genericAllowlistDoesNotPromoteListedCommunityRootsIntoOfficialProfile() {
        DomainWhitelist whitelist = new DomainWhitelist();
        whitelist.setEnableDomainFilter(true);
        whitelist.setDomainAllowlist(List.of("blog.naver.com", "tistory.com", "medium.com"));
        assertTrue(whitelist.isOfficial("https://blog.naver.com/synthetic"));
        DomainProfileLoader loader = new DomainProfileLoader(whitelist);
        loader.load();
        for (String host : whitelist.getDomainAllowlist()) {
            assertFalse(loader.isAllowedByProfile("https://" + host + "/synthetic", "official"), host);
        }
        assertTrue(loader.isAllowedByProfile("https://openai.com/docs", "official"));
    }
}
