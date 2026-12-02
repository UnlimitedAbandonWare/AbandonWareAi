package com.example.lms.gptsearch.decision;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class SearchVolatilitySameUrlConflictTest {
    @Test
    void recognizesSameDocumentPriceDateVersionAndPolarityDisagreements() {
        assertConflict("U.S. Basic costs USD 15/month.", "U.S. Basic costs USD 19/month.");
        assertConflict("Applications close December 8, 2026.", "Applications close December 15, 2026.");
        assertConflict("The latest stable CLI version is 2.4.0.", "The latest stable CLI version is 2.5.0.");
        assertConflict("Linux CSV export is supported.", "Linux CSV export is not supported.");
    }

    @Test
    void keepsDistinctRegionAndBillingScopesComplementary() {
        assertThat(detect("U.S. Basic costs USD 15/month.", "EU Basic costs USD 19/month.")).isFalse();
        assertThat(detect("Basic costs USD 15 on monthly billing.", "Basic costs USD 150 on annual billing.")).isFalse();
    }

    @Test
    void preservesDistinctPathsOnTheSameHost() {
        assertThat(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "https://www.a.com/1 The service is operating.",
                "https://a.com/2 The service is closed."))).isFalse();
        assertThat(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "Linux CSV export is supported.\nURL: https://docs.example.com/a",
                "Linux CSV export is unsupported.\nURL: https://docs.example.com/b"))).isFalse();
    }

    private static void assertConflict(String baseline, String candidate) {
        assertThat(detect(baseline, candidate)).as("%s / %s", baseline, candidate).isTrue();
    }

    private static boolean detect(String baseline, String candidate) {
        return SearchVolatilityClassifier.detectSnippetConflict(List.of(
                baseline + "\nURL: https://www.docs.example.com/source/?utm_source=legacy",
                candidate + "\nURL: http://docs.example.com/source?gclid=codex#details"));
    }
}
