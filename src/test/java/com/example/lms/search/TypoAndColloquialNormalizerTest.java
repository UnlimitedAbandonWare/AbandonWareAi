package com.example.lms.search;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.service.correction.DefaultQueryCorrectionService;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.text.Normalizer;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TypoAndColloquialNormalizerTest {

    private final TypoNormalizer normalizer = new TypoNormalizer(new MockEnvironment());

    @Test
    void compressedColloquialChoiceFrameUsesKoreanQueryNormalizerAndPreservesRaw() {
        String raw = "자작나무랑 단풍나무중머가더조음";
        String expected = "자작나무랑 단풍나무 중 뭐가 더 좋은가?";

        var analysis = KoreanQueryNormalizer.normalize(raw);

        assertAll(
                () -> assertEquals(raw, analysis.raw()),
                () -> assertEquals(expected, normalizer.normalize(raw))
        );
    }

    @Test
    void repeatedCharactersAndPoliteTypoEndingsNormalizeBeforeFinalKoreanPass() {
        assertAll(
                () -> assertEquals("스커크가 좋은가?", normalizer.normalize("스커크가 좋아아아")),
                () -> assertEquals("스커크가 세요.", normalizer.normalize("스커크가 쎄요")),
                () -> assertEquals("스커크가 강해요?", normalizer.normalize("스커크가 강해요?")),
                () -> assertEquals("스커크가 좋아요?", normalizer.normalize("스커크가 좋아요?")),
                () -> assertTrue(normalizer.normalize("cooool mode").contains("cool mode"))
        );
    }

    @Test
    void contractionsSpacingAndLoanwordVariantsNormalizeAsTokens() {
        String raw = "데이타 베이스 프로그램밍 머신 러닝 뭐임";

        assertEquals("데이터베이스 프로그래밍 머신러닝 무엇인가?", normalizer.normalize(raw));
    }

    @Test
    void decomposedJamoComposeBeforeCompressedChoiceNormalization() {
        String composed = "자작나무랑 단풍나무중머가더조음";
        String decomposed = Normalizer.normalize(composed, Normalizer.Form.NFD);

        assertAll(
                () -> assertNotEquals(composed, decomposed),
                () -> assertEquals("자작나무랑 단풍나무 중 뭐가 더 좋은가?", normalizer.normalize(decomposed)),
                () -> assertEquals("스커크가 좋은가?", normalizer.normalize("스커크가 ㅈㅗㅎ ㅇㅡㅁ"))
        );
    }

    @Test
    void configuredReplacementsCannotCorruptProperNounsOrProtectedSpans() {
        MockEnvironment env = new MockEnvironment();
        env.setProperty("query-hygiene.typo-map",
                "{\"안\":\"BROKEN\",\"강해\":\"BROKEN\",\"v1.0.1\":\"BROKEN\",\"https://example.com\":\"BROKEN\",\"검색엔진\":\"검색 엔진\"}");
        TypoNormalizer protecting = new TypoNormalizer(env);
        String quote = "\"안，  말고?\n뭐임\"";
        String repeatHashQuote = "\"z24\"";
        String fence = "```java\nString s = \"안\";\n// v1.0.1 https://example.com\n```";
        String url = "https://example.com/a?x=1.0.1";
        String raw = "배우 이강해 그리고 배우 강해 " + quote + " " + repeatHashQuote + " " + fence + " v1.0.1 " + url + " 안 말고 not without 검색엔진";

        String normalized = protecting.normalize(raw);

        assertAll(
                () -> assertTrue(normalized.contains("배우 이강해")),
                () -> assertTrue(normalized.contains("배우 강해")),
                () -> assertTrue(normalized.contains("검색 엔진")),
                () -> assertTrue(normalized.contains(quote)),
                () -> assertTrue(normalized.contains(repeatHashQuote)),
                () -> assertTrue(normalized.contains(fence)),
                () -> assertTrue(normalized.contains("v1.0.1")),
                () -> assertTrue(normalized.contains(url)),
                () -> assertTrue(normalized.contains(" 안 ")),
                () -> assertTrue(normalized.contains(" 말고 ")),
                () -> assertTrue(normalized.contains(" not ")),
                () -> assertTrue(normalized.contains(" without")),
                () -> assertFalse(normalized.contains("BROKEN")),
                () -> assertFalse(normalized.contains("__KQN_PROTECTED_")),
                () -> assertFalse(normalized.contains("kqnp"))
        );
    }

    @Test
    void configuredMapPreservesStandaloneNegationsBeforeAndAfterJamoComposition() {
        MockEnvironment env = new MockEnvironment();
        env.setProperty("query-hygiene.typo-map", "안:SUBSTITUTED");
        TypoNormalizer protecting = new TypoNormalizer(env);

        assertAll(
                () -> assertEquals("안 가.", protecting.normalize("안 가")),
                () -> assertEquals("안녕 안 가.", protecting.normalize("안녕 안 가")),
                () -> assertEquals("안 가.", protecting.normalize("ㅇㅏㄴ 가"))
        );
    }

    @Test
    void correctionServiceKeepsMultilineQuotesAndCodeWhileNormalizingContractions() {
        DefaultQueryCorrectionService service = new DefaultQueryCorrectionService();
        String quote = "\"안，  말고?\n그대로\"";
        String fence = "```java\nString s = \"a，  b\";\n```";
        String raw = "인용 " + quote + " 그리고 " + fence + " 뭐임";

        String corrected = service.correct(raw);

        assertAll(
                () -> assertTrue(corrected.contains(quote)),
                () -> assertTrue(corrected.contains(fence)),
                () -> assertTrue(corrected.endsWith("무엇인가?")),
                () -> assertFalse(corrected.contains("__KQN_PROTECTED_")),
                () -> assertEquals("", service.correct(null))
        );
    }
}
