package com.example.lms.search.provider;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

class HybridSearchResultPolicyTest {
    @Test
    void keepsFirstProviderAndFillsTopKWithDistinctSources() {
        String brave = "Shared result\nBrave summary\nURL: https://example.test/shared";
        String naver = "- <a href=\"https://example.test/shared\">Shared result</a>: Naver summary";
        String otherBrave = "Independent result\nURL: https://example.test/other";
        String otherNaver = "- <a href=\"https://example.test/third\">Third result</a>: Summary";

        assertEquals(List.of(brave, otherBrave, otherNaver), HybridSearchResultPolicy.mergeProviders(
                List.of(brave, otherBrave), List.of(naver, otherNaver), 3, false, false));
        assertEquals(List.of(naver, otherNaver, otherBrave), HybridSearchResultPolicy.mergeProviders(
                List.of(naver, otherNaver), List.of(brave, otherBrave), 3, false, false));
    }

    @Test
    void keepsDifferentOpaqueSummariesThatMentionTheSameUrl() {
        String first = "Summary one mentions https://example.test/shared";
        String second = "Summary two mentions https://example.test/shared";

        assertEquals(List.of(first, second), HybridSearchResultPolicy.mergeProviders(
                List.of(first, " "), List.of(first, second), 3, false, false));
    }

    @Test
    void preservesOfficialOnlyFiltering() {
        String brave = "Low trust result\nURL: https://blog.naver.com/shared";
        String naver = "- <a href=\"https://blog.naver.com/shared\">Low trust result</a>: Summary";

        assertEquals(List.of(), HybridSearchResultPolicy.mergeProviders(
                List.of(brave), List.of(naver), 3, true, true));
    }

    @Test
    void keepsEligibleRepresentationWhenFirstSnippetFailsTrustFiltering() {
        String brave = "Official page discussing youtube.com\nURL: https://example.test/shared";
        String naver = "- <a href=\"https://example.test/shared\">Official page</a>: Eligible summary";

        assertEquals(List.of(naver), HybridSearchResultPolicy.mergeProviders(
                List.of(brave), List.of(naver), 3, true, true));
        assertEquals(List.of(naver), HybridSearchResultPolicy.mergeProviders(
                List.of(brave), List.of(naver), 3, true, false));
    }
}
