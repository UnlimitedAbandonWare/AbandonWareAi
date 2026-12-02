package com.example.lms.nlp;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class KoreanQueryNormalizerTest {

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "자작나무랑 단풍나무중머가더조음|자작나무랑 단풍나무 중 뭐가 더 좋은가?",
            "Mistral과 Falcon중뭐가더좋음|Mistral과 Falcon 중 뭐가 더 좋은가?",
            "Quartz와 Jasper 중누가더셈？|Quartz와 Jasper 중 누가 더 셈?",
            "적동이랑 청동중뭐가더나음|적동이랑 청동 중 뭐가 더 나은가?",
            "매화랑 목련 가운데누가더쎔|매화랑 목련 가운데 누가 더 셈?"
    })
    void normalizesCompressedChoiceFrames(String raw, String expected) {
        var result = KoreanQueryNormalizer.normalize(raw);
        assertEquals(raw, result.raw());
        assertEquals(expected, result.normalized());
        assertEquals(List.of(expected), result.clauses());
    }

    @Test
    void leavesTyposInsideQuotesAndOutsideChoiceFramesVerbatim() {
        String quote = "“오늘 B중머가더조음？\r\n다음 v3.1.4”";
        String raw = quote + " 조음";
        var result = KoreanQueryNormalizer.normalize(raw);
        assertEquals(raw + ".", result.normalized());
        assertEquals(List.of(quote), List.copyOf(result.protectedSpans().values()));
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "성우 박은강해|성우 박은강해.",
            "번역가 김은강해?|번역가 김은강해?",
            "연구원 송가강해|연구원 송가강해.",
            "박은강해|박은강해.",
            "한은강해?|한은강해?",
            "곰은 더 강해|곰은 더 강한가?",
            "말은 강해?|말은 강한가?",
            "나침반은강해|나침반은강한가?",
            "오리온보다 강해|오리온보다 강한가?",
            "성우가 더 강해?|성우가 더 강한가?"
    })
    void distinguishesOccupationalNamePhrasesFromComparativeSyntax(String raw, String expected) {
        var result = KoreanQueryNormalizer.normalize(raw);

        assertEquals(raw, result.raw());
        assertEquals(expected, result.normalized());
    }

    @Test
    void preservesRawAndNormalizesPunctuationWhitespaceAndColloquialEndings() {
        String raw = "원신에서   스커크가 쎄냐，\n베스나가 쎄냐";

        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(raw, result.raw()),
                () -> assertEquals("원신에서 스커크가 세냐? 베스나가 세냐?", result.normalized()),
                () -> assertEquals(List.of("원신에서 스커크가 세냐?", "베스나가 세냐?"), result.clauses()),
                () -> assertEquals(1, result.punctuationProfile().fullwidthPunctuationCount()),
                () -> assertEquals(1, result.punctuationProfile().commaCount()),
                () -> assertEquals(1, result.punctuationProfile().newlineCount()),
                () -> assertEquals(1, result.punctuationProfile().repeatedWhitespaceRunCount()),
                () -> assertTrue(result.punctuationProfile().missingTerminalPunctuation()),
                () -> assertTrue(result.punctuationProfile().terminalPunctuationAdded())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "원신에서 스커크가 쎄냐? 베스나가 쎄냐?",
            "원신에서 스커크가 쎄냐，베스나가 쎄냐?",
            "원신에서 스커크가 쎄냐,\n베스나가 쎄냐?",
            "원신에서   스커크가 쎄냐\n베스나가 쎄냐"
    })
    void comparisonSeparatorVariantsHaveOneMetamorphicAnalysisView(String raw) {
        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(raw, result.raw()),
                () -> assertEquals("원신에서 스커크가 세냐? 베스나가 세냐?", result.normalized()),
                () -> assertEquals(List.of("원신에서 스커크가 세냐?", "베스나가 세냐?"), result.clauses())
        );
    }

    @ParameterizedTest
    @CsvSource({
            "스커크가 쎄냐,스커크가 세냐?",
            "스커크가 쌤,스커크가 셈?",
            "스커크가 강하냐,스커크가 강한가?",
            "스커크가 강해,스커크가 강한가?",
            "스커크가 좋냐,스커크가 좋은가?",
            "스커크가 낫냐,스커크가 나은가?",
            "스커크가 우세하냐,스커크가 우세한가?",
            "스커크가 유리하냐,스커크가 유리한가?"
    })
    void casualComparativeEndingsNormalizeDeterministically(String raw, String expected) {
        assertEquals(expected, KoreanQueryNormalizer.normalize(raw).normalized());
    }

    @Test
    void particleAttachedCasualEndingsNormalizeWithoutChangingTheParticle() {
        assertAll(
                () -> assertEquals("스커크가세냐?", KoreanQueryNormalizer.normalize("스커크가쎄냐").normalized()),
                () -> assertEquals("스커크는강한가?", KoreanQueryNormalizer.normalize("스커크는강해").normalized())
        );
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "배우 윤이강해|배우 윤이강해.",
            "배우 이강해|배우 이강해.",
            "배우 윤이강해?|배우 윤이강해?",
            "작가 최은강해|작가 최은강해.",
            "원신에서 스커크는강해|원신에서 스커크는강한가?"
    })
    void distinguishesNamesFromParticleAttachedPredicates(String raw, String expected) {
        var result = KoreanQueryNormalizer.normalize(raw);
        assertEquals(raw, result.raw());
        assertEquals(expected, result.normalized());
    }

    @Test
    void protectsUrlsFilesVersionsDecimalsUnitsAndNegationMarkers() {
        String raw = "ChatWorkflow.java의 1.0.1과 5.7 변경은 "
                + "https://example.com/a?x=1.0.1 에서 3.14ms 600x600 안 말고 못 제외 아니라 not without";

        var result = KoreanQueryNormalizer.normalize(raw);
        List<String> protectedValues = List.copyOf(result.protectedSpans().values());

        assertAll(
                () -> assertTrue(result.normalized().contains("ChatWorkflow.java")),
                () -> assertTrue(result.normalized().contains("1.0.1")),
                () -> assertTrue(result.normalized().contains("5.7")),
                () -> assertTrue(result.normalized().contains("https://example.com/a?x=1.0.1")),
                () -> assertTrue(result.normalized().contains("3.14ms")),
                () -> assertTrue(result.normalized().contains("600x600")),
                () -> assertTrue(protectedValues.contains("ChatWorkflow.java")),
                () -> assertTrue(protectedValues.contains("1.0.1")),
                () -> assertTrue(protectedValues.contains("5.7")),
                () -> assertTrue(protectedValues.contains("https://example.com/a?x=1.0.1")),
                () -> assertTrue(protectedValues.contains("3.14ms")),
                () -> assertTrue(protectedValues.contains("600x600")),
                () -> assertTrue(protectedValues.contains("안")),
                () -> assertTrue(protectedValues.contains("말고")),
                () -> assertTrue(protectedValues.contains("못")),
                () -> assertTrue(protectedValues.contains("제외")),
                () -> assertTrue(protectedValues.contains("아니라")),
                () -> assertTrue(protectedValues.contains("not")),
                () -> assertTrue(protectedValues.contains("without"))
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {"v1.0.1", "V2.3.4", "1.0.1", "5.7", "v1.0.1-rc.2+build.5"})
    void versionIsProtectedAsOneVerbatimSpan(String version) {
        String raw = "버전 " + version + " 확인";
        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(raw, result.raw()),
                () -> assertEquals(raw + ".", result.normalized()),
                () -> assertEquals(List.of(version), List.copyOf(result.protectedSpans().values()))
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "https://example.com/path", "https://docs.invalid/resource?q=a,b",
            "/var/log/application.txt", "C:\\work\\settings.yaml", "settings.json",
            "v2.1.3-rc.2", "3.14", "16ms", "1280x720",
            "`map.put(\"x\", 1)`", "```java\nint x = 1;\n```", "~~~text\nline\n~~~"
    })
    void terminalProtectedLiteralsDoNotGainPunctuation(String literal) {
        String text = "확인 " + literal;
        var result = KoreanQueryNormalizer.normalize(text + "\n ");

        assertAll(
                () -> assertEquals(text, result.normalized()),
                () -> assertEquals(List.of(text), result.clauses()),
                () -> assertEquals(List.of(literal), List.copyOf(result.protectedSpans().values())),
                () -> assertTrue(result.punctuationProfile().missingTerminalPunctuation()),
                () -> assertFalse(result.punctuationProfile().terminalPunctuationAdded()),
                () -> assertEquals(literal, KoreanQueryNormalizer.normalize(literal).normalized()),
                () -> assertEquals(text + "?", KoreanQueryNormalizer.normalize(text + "?").normalized())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {"1,234.56", "10,000", "1,234,567.89", "-2,500.75", "+10,000"})
    void groupedNumbersAreProtectedBeforeCommaSpacing(String number) {
        String terminal = "value " + number;
        var result = KoreanQueryNormalizer.normalize("read " + number + ",then compare");

        assertAll(
                () -> assertEquals(terminal, KoreanQueryNormalizer.normalize(terminal).normalized()),
                () -> assertEquals("read " + number + ", then compare.", result.normalized()),
                () -> assertEquals(List.of(number), List.copyOf(result.protectedSpans().values()))
        );
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "count 42|count 42",
            "count -42|count -42",
            "model M42|model M42.",
            "value 12,34 then check|value 12, 34 then check.",
            "확인 문장|확인 문장.",
            "기록 \"인용\"|기록 \"인용\"."
    })
    void distinguishesStandaloneIntegersFromProse(String raw, String expected) {
        assertEquals(expected, KoreanQueryNormalizer.normalize(raw).normalized());
    }

    @ParameterizedTest
    @ValueSource(strings = {"\"쎄냐，\n좋냐？\"", "“쎄냐，\r\n좋냐？”", "'쎄냐，\r좋냐？'",
            "‘쎄냐，\n좋냐？’", "`쎄냐，\n좋냐？`", "\"쎄냐，\n\\\"좋냐？\\\" 유지\""})
    void multilineDelimitersProtectTextVerbatim(String quote) {
        String raw = "인용 " + quote + " 유지";
        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(raw, result.raw()),
                () -> assertEquals(raw + ".", result.normalized()),
                () -> assertEquals(List.of(quote), List.copyOf(result.protectedSpans().values()))
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {"배우 이강해", "이강해", "배우 강해", "강해", "작가 이좋아"})
    void namesWithoutInterrogativeMarkersStayVerbatim(String name) {
        var result = KoreanQueryNormalizer.normalize(name);

        assertEquals(name + ".", result.normalized());
        assertEquals(name, result.raw());
    }

    @Test
    void absoluteAndWindowsFilePathsAreProtected() {
        String unixPath = "/src/main/java/ChatWorkflow.java";
        String windowsPath = "C:\\repo\\ChatWorkflow.java";

        var result = KoreanQueryNormalizer.normalize("경로 " + unixPath + " 와 " + windowsPath + " 확인");

        assertAll(
                () -> assertTrue(result.normalized().contains(unixPath)),
                () -> assertTrue(result.normalized().contains(windowsPath)),
                () -> assertTrue(result.protectedSpans().values().contains(unixPath)),
                () -> assertTrue(result.protectedSpans().values().contains(windowsPath))
        );
    }

    @Test
    void fencedInlineCodeAndQuotedSpansRemainVerbatim() {
        String fence = "```java\nString s = \"a，  b\";\n```";
        String inline = "`map.put(\"x\",  1)`";
        String quoted = "'안   말고'";
        String raw = fence + " 그리고 " + inline + " 그리고 " + quoted;

        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertTrue(result.normalized().contains(fence)),
                () -> assertTrue(result.normalized().contains(inline)),
                () -> assertTrue(result.normalized().contains(quoted)),
                () -> assertTrue(result.protectedSpans().values().contains(fence)),
                () -> assertTrue(result.protectedSpans().values().contains(inline)),
                () -> assertTrue(result.protectedSpans().values().contains(quoted)),
                () -> assertEquals(1, result.clauses().size())
        );
    }

    @Test
    void punctuationInsideQuotedSpansIsNotNormalized() {
        String quoted = "\"안，  말고?\"";

        var result = KoreanQueryNormalizer.normalize("질문 " + quoted + " 유지");

        assertAll(
                () -> assertTrue(result.normalized().contains(quoted)),
                () -> assertTrue(result.protectedSpans().values().contains(quoted)),
                () -> assertEquals("질문 " + quoted + " 유지.", result.normalized())
        );
    }

    @Test
    void entityNamesContainingCasualEndingsAreNotRewritten() {
        String raw = "쎄냐공주와 북강해, 쌤쌤엔터는 유리하냐";

        var result = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertTrue(result.normalized().contains("쎄냐공주")),
                () -> assertTrue(result.normalized().contains("북강해")),
                () -> assertTrue(result.normalized().contains("쌤쌤엔터")),
                () -> assertTrue(result.normalized().endsWith("유리한가?"))
        );
    }

    @Test
    void nullAndBlankInputsAreSafeBoundaryValues() {
        var nullResult = KoreanQueryNormalizer.normalize(null);
        String blankRaw = "   \n\t";
        var blankResult = KoreanQueryNormalizer.normalize(blankRaw);

        assertAll(
                () -> assertNull(nullResult.raw()),
                () -> assertEquals("", nullResult.normalized()),
                () -> assertTrue(nullResult.clauses().isEmpty()),
                () -> assertEquals(blankRaw, blankResult.raw()),
                () -> assertEquals("", blankResult.normalized()),
                () -> assertTrue(blankResult.clauses().isEmpty()),
                () -> assertFalse(blankResult.punctuationProfile().terminalPunctuationAdded())
        );
    }

    @Test
    void normalizationIsDeterministicAndResultCollectionsAreImmutable() {
        String raw = "원신에서 스커크가 쎄냐， 베스나가 쎄냐";
        var first = KoreanQueryNormalizer.normalize(raw);
        var second = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(first, second),
                () -> assertThrows(UnsupportedOperationException.class, () -> first.clauses().add("x")),
                () -> assertThrows(UnsupportedOperationException.class, () -> first.protectedSpans().put("k", "v"))
        );
    }
}
