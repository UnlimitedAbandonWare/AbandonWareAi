package com.example.lms.search;

import com.example.lms.nlp.KoreanQueryNormalizer;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class QueryHygieneNormalizationTest {

    @Test
    void hygieneNormalizesCommaNewlineFullwidthPunctuationAndWhitespaceUniformly() {
        String raw = "원신에서   스커크가 쎄냐，\n베스나가 쎄냐";

        List<String> sanitized = QueryHygieneFilter.sanitize(List.of(raw), 4, 0.80d);

        assertEquals(List.of("원신에서 스커크가 세냐? 베스나가 세냐?"), sanitized);
    }

    @Test
    void hygieneTreatsSeparatorVariantsAsDuplicates() {
        List<String> sanitized = QueryHygieneFilter.sanitize(List.of(
                "원신에서 스커크가 쎄냐? 베스나가 쎄냐?",
                "원신에서 스커크가 쎄냐，\n베스나가 쎄냐",
                "원신에서   스커크가 쎄냐\n베스나가 쎄냐"
        ), 4, 0.80d);

        assertEquals(1, sanitized.size());
        assertEquals("원신에서 스커크가 세냐? 베스나가 세냐?", sanitized.get(0));
    }

    @Test
    void hygienePreservesUrlsVersionsDecimalsUnitsFilenamesAndNegations() {
        String raw = "ChatWorkflow.java의 v1.0.1과 1.0.1, 5.7 변경은 "
                + "https://example.com/a?x=1.0.1 에서 3.14ms 600x600 안 말고 못 제외 아니라 not without 확인";

        List<String> sanitized = QueryHygieneFilter.sanitize(List.of(raw), 4, 0.80d);

        assertEquals(1, sanitized.size());
        String query = sanitized.get(0);
        assertAll(
                () -> assertTrue(query.contains("ChatWorkflow.java")),
                () -> assertTrue(query.contains("v1.0.1")),
                () -> assertTrue(query.contains("1.0.1")),
                () -> assertTrue(query.contains("5.7")),
                () -> assertTrue(query.contains("https://example.com/a?x=1.0.1")),
                () -> assertTrue(query.contains("3.14ms")),
                () -> assertTrue(query.contains("600x600")),
                () -> assertTrue(query.contains(" 안 ")),
                () -> assertTrue(query.contains(" 말고 ")),
                () -> assertTrue(query.contains(" 못 ")),
                () -> assertTrue(query.contains(" 제외 ")),
                () -> assertTrue(query.contains(" 아니라 ")),
                () -> assertTrue(query.contains(" not ")),
                () -> assertTrue(query.contains(" without ")),
                () -> assertFalse(query.contains("__KQN_PROTECTED_")),
                () -> assertFalse(query.contains("kqnp"))
        );
    }

    @Test
    void hygienePreservesMultilineQuotesAndCodeSnippetsVerbatim() {
        String quote = "\"안，  말고?\n그대로\"";
        String fence = "```java\nString s = \"a，  b\";\n```";
        String raw = "인용 " + quote + " 그리고 " + fence + " 유지";

        List<String> sanitized = QueryHygieneFilter.sanitize(List.of(raw), 4, 0.80d);

        assertEquals(1, sanitized.size());
        assertAll(
                () -> assertTrue(sanitized.get(0).contains(quote)),
                () -> assertTrue(sanitized.get(0).contains(fence)),
                () -> assertFalse(sanitized.get(0).contains("__KQN_PROTECTED_"))
        );
    }

    @Test
    void noiseClipperNormalizesLeadingLabelWhitespaceCommaNewlineAndFullwidthPunctuation() {
        String raw = "검색어:   원신에서 스커크가 쎄냐，\n베스나가 쎄냐";

        String clipped = new NoiseClipper().clip(raw);

        assertEquals("원신에서 스커크가 세냐? 베스나가 세냐?", clipped);
    }

    @Test
    void noiseClipperPreservesMultilineQuotesAndCodeSnippetsVerbatim() {
        String quote = "\"안，  말고?\n그대로\"";
        String fence = "```java\nString s = \"a，  b\";\n```";
        String raw = "질문: " + quote + " 그리고 " + fence + " 설명해줘";

        String clipped = new NoiseClipper().clip(raw);

        assertAll(
                () -> assertEquals(quote + " 그리고 " + fence, clipped),
                () -> assertTrue(clipped.contains(quote)),
                () -> assertTrue(clipped.contains(fence)),
                () -> assertFalse(clipped.contains("__KQN_PROTECTED_")),
                () -> assertFalse(clipped.contains("kqnp"))
        );
    }

    @Test
    void noiseClipperPreservesUrlsVersionsDecimalsFilenamesParticlesAndNegations() {
        String raw = "질문: 스커크는 베스나가 아니라 말고 "
                + "https://example.com/v1.0.1 v1.0.1 1.0.1 5.7 3.14ms ChatWorkflow.java 설명해줘";

        String clipped = new NoiseClipper().clip(raw);

        assertAll(
                () -> assertTrue(clipped.contains("스커크는")),
                () -> assertTrue(clipped.contains("베스나가")),
                () -> assertTrue(clipped.contains(" 아니라 ")),
                () -> assertTrue(clipped.contains(" 말고 ")),
                () -> assertTrue(clipped.contains("https://example.com/v1.0.1")),
                () -> assertTrue(clipped.contains("v1.0.1")),
                () -> assertTrue(clipped.contains("1.0.1")),
                () -> assertTrue(clipped.contains("5.7")),
                () -> assertTrue(clipped.contains("3.14ms")),
                () -> assertTrue(clipped.contains("ChatWorkflow.java")),
                () -> assertFalse(clipped.contains("설명해줘")),
                () -> assertFalse(clipped.contains("__KQN_PROTECTED_"))
        );
    }

    @Test
    void entityClippingPreservesNounEndingsAndRemovesActualSubjectParticles() {
        NoiseClipper clipper = new NoiseClipper();
        assertAll(
                () -> assertEquals("국가", clipper.clip("국가 뭐야?")),
                () -> assertEquals("화가", clipper.clip("화가 뭐야?")),
                () -> assertEquals("화가", clipper.clip("화가가 뭐야?")),
                () -> assertEquals("서울 여행가", clipper.clip("서울 여행가 뭐야?")),
                () -> assertEquals("사과", clipper.clip("사과가 뭐야?")),
                () -> assertEquals("별", clipper.clip("별이 뭐야?")),
                () -> assertEquals("대한민국", clipper.clip("대한민국이 뭐야?")),
                () -> assertEquals("Hebi", clipper.clip("Hebi가 누구야?"))
        );
    }

    @Test
    void publicEntryPointsPreserveTerminalUrlsAndGroupedDecimals() {
        String url = "https://example.com/path";
        String decimal = "value 1,234.56";
        NoiseClipper clipper = new NoiseClipper();

        assertAll(
                () -> assertEquals(List.of(url), QueryHygieneFilter.sanitize(List.of(url), 4, 0.80d)),
                () -> assertEquals(url, clipper.clip(url)),
                () -> assertEquals(List.of(decimal), QueryHygieneFilter.sanitize(List.of(decimal), 4, 0.80d)),
                () -> assertEquals(decimal, clipper.clip(decimal))
        );
    }

    @Test
    void standaloneNegationIsProtectedAfterAWordWithTheSamePrefix() {
        String raw = "안녕 안 가";
        String expected = raw + ".";
        var normalized = KoreanQueryNormalizer.normalize(raw);
        var masked = QueryHygieneFilter.maskProtectedSpans(
                normalized.normalized(), normalized.protectedSpans());

        assertAll(
                () -> assertEquals(List.of(expected), QueryHygieneFilter.sanitize(List.of(raw), 4, 0.80d)),
                () -> assertEquals(expected, new NoiseClipper().clip(raw)),
                () -> assertTrue(masked.text().startsWith("안녕 ")),
                () -> assertFalse(masked.text().contains(" 안 ")),
                () -> assertEquals(expected, QueryHygieneFilter.restoreProtectedSpans(
                        masked.text(), masked.tokensByPlaceholder()))
        );
    }

    @Test
    void publicEntryPointsKeepNullAndBlankCompatibility() {
        assertAll(
                () -> assertEquals("", new NoiseClipper().clip(null)),
                () -> assertEquals("", new NoiseClipper().clip(" \r\n\t")),
                () -> assertEquals(List.of(), QueryHygieneFilter.sanitize(null, 4, 0.80d)),
                () -> assertEquals(List.of(), QueryHygieneFilter.sanitize(List.of(" \r\n\t"), 4, 0.80d))
        );
    }
}
