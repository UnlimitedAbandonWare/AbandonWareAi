package com.example.lms.util;

import com.acme.aicore.domain.ports.LightweightNlpPort;
import com.example.lms.config.alias.NineTileAliasCorrector;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;

import java.lang.reflect.Field;
import java.util.Locale;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;

class EntityAliasMultilingualTest {

    @Test
    void productAliasesNormalizeAcrossKoreanParticles() {
        assertAll(
                () -> assertEquals("Windows 11은 무엇인가?", ProductAliasNormalizer.normalize("win11은 무엇인가?")),
                () -> assertEquals("Core i9를 쓰는 미니PC", ProductAliasNormalizer.normalize("i9를 쓰는 미니PC")),
                () -> assertEquals("갤럭시 Z 폴드7은 언제 나와?", ProductAliasNormalizer.normalize("폴드7은 언제 나와?")),
                () -> assertEquals("Galaxy S25가 궁금해", ProductAliasNormalizer.normalize("s25가 궁금해"))
        );
    }

    @Test
    void versionedAndEmbeddedIdentifiersAreNotPartiallyRewritten() {
        assertAll(
                () -> assertEquals("i9-12900K는 별도 모델이다", ProductAliasNormalizer.normalize("i9-12900K는 별도 모델이다")),
                () -> assertEquals("GPT-6.2와 GPT-6.3은 다르다", ProductAliasNormalizer.normalize("GPT-6.2와 GPT-6.3은 다르다")),
                () -> assertEquals("LangChain4j 1.0.1과 LangChain4j 1.2는 다르다", ProductAliasNormalizer.normalize("LangChain4j 1.0.1과 LangChain4j 1.2는 다르다")),
                () -> assertEquals("배우 이강해는 스커크가 아니다", ProductAliasNormalizer.normalize("배우 이강해는 스커크가 아니다"))
        );
    }

    @Test
    void lowerCaseVersionedProductAliasesCanonicalizeWithoutDroppingParticlesOrVersions() {
        assertAll(
                () -> assertEquals("GPT-6.2는 LangChain4j 1.0.1을 사용한다", ProductAliasNormalizer.normalize("gpt-6.2는 langchain4j 1.0.1을 사용한다")),
                () -> assertEquals("GPT-6.2를 쓴다", ProductAliasNormalizer.normalize("gpt 6.2를 쓴다")),
                () -> assertEquals("LangChain4j 1.0.1은 고정이다", ProductAliasNormalizer.normalize("langchain 4j 1.0.1은 고정이다")),
                () -> assertEquals("gpt-6.3은 그대로 둔다", ProductAliasNormalizer.normalize("gpt-6.3은 그대로 둔다")),
                () -> assertEquals("langchain4j 1.2는 그대로 둔다", ProductAliasNormalizer.normalize("langchain4j 1.2는 그대로 둔다"))
        );
    }

    @Test
    void nineTileCorrectsGameAliasOccurrenceWithoutRewritingAnimalEntity() {
        NineTileAliasCorrector corrector = new NineTileAliasCorrector();
        Map<String, Object> gameContext = Map.of("intent.domain", "GAME");

        assertAll(
                () -> assertEquals("원신 스커크 스킬", corrector.correct("원신 스컹크 스킬", Locale.KOREAN, gameContext)),
                () -> assertEquals("동물 스컹크 냄새", corrector.correct("동물 스컹크 냄새", Locale.KOREAN, gameContext)),
                () -> assertEquals("동물 스컹크와 원신 스커크 비교", corrector.correct("동물 스컹크와 원신 스컹크 비교", Locale.KOREAN, gameContext))
        );
    }

    @Test
    void miniLlmRewriteCannotMergeDistinctEntitiesOrCorruptProperNouns() throws Exception {
        String input = "배우 이강해가 스커크와 마비카는 GPT-6.2와 LangChain4j 1.0.1을 비교한다";
        String merged = "배우 이강하는 스커크가 GPT-6.2를 설명한다";

        NineTileAliasCorrector corrector = correctorReturning(merged);

        assertEquals(input, corrector.correct(input, Locale.KOREAN, Map.of()));
    }

    @Test
    void miniLlmRewriteCannotCorruptVersionedIdentifiers() throws Exception {
        String input = "GPT-6.2는 LangChain4j 1.0.1을 쓰는지 확인해줘";
        String corrupted = "GPT 6.2는 LangChain4j 1.2를 쓰는지 확인해줘";

        NineTileAliasCorrector corrector = correctorReturning(corrupted);

        assertEquals(input, corrector.correct(input, Locale.KOREAN, Map.of()));
    }

    @Test
    void miniLlmCannotDropEnglishGameNameWhenParticleIsAttached() throws Exception {
        String input = "Skirk는 GPT-6.2를 쓴다";
        String translated = "스커크는 GPT-6.2를 쓴다";

        NineTileAliasCorrector corrector = correctorReturning(translated);

        assertEquals(input, corrector.correct(input, Locale.KOREAN, Map.of()));
    }

    @Test
    void miniLlmBenignWhitespaceRewriteStillApplies() throws Exception {
        NineTileAliasCorrector corrector = correctorReturning("스커크가 강해요");

        assertEquals("스커크가 강해요", corrector.correct("스커크가  강해요", Locale.KOREAN, Map.of()));
    }

    private static NineTileAliasCorrector correctorReturning(String rewrite) throws Exception {
        NineTileAliasCorrector corrector = new NineTileAliasCorrector();
        setField(corrector, "thumbnailEnabled", true);
        setField(corrector, "lightweightNlp", (LightweightNlpPort) prompt -> Mono.just(rewrite));
        return corrector;
    }

    private static void setField(Object target, String name, Object value) throws Exception {
        Field field = NineTileAliasCorrector.class.getDeclaredField(name);
        field.setAccessible(true);
        field.set(target, value);
    }
}
