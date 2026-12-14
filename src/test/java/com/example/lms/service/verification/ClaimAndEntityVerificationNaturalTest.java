package com.example.lms.service.verification;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ClaimAndEntityVerificationNaturalTest {
    private static final String SOURCE = "https://example.org/spec";
    private static final String CITATION = " [W1](" + SOURCE + ")";
    private static final Map<String, ClaimVerifierService.WebPassage> PASSAGES = Map.of(
            "W1", new ClaimVerifierService.WebPassage(SOURCE, "한빛은 600x600을 지원한다."));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {".", "。", "！"})
    void punctuationVariantsStillRejectTheUnsupportedSpan(String terminal) {
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true,false]}");
        String supported = "한빛은 600x600을 지원한다" + terminal + CITATION;
        String unsupported = "Aurora는 v2.5에서 자동으로 작동한다" + terminal + CITATION;
        var result = verifier.verifyAttributedSubset("한빛과 Aurora의 기능은？",
                supported + " " + unsupported, "offline", PASSAGES);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertEquals(supported, result.verifiedAnswer());
        assertEquals(1, result.unsupportedClaims().size());
        assertFalse(result.acceptedForMemory());
    }

    @ParameterizedTest
    @ValueSource(strings = {" ", ""})
    void fullwidthBoundaryCannotBorrowAnAdjacentCitation(String separator) {
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true]}");
        String draft = "한빛은 600x600을 지원한다。" + CITATION + separator + "Aurora는 v2.5에서 자동으로 작동한다。";
        var result = verifier.verifyCompleteDraft("각 기능을 알려줘", draft, "offline", PASSAGES);

        assertEquals(0, calls.get());
        assertFalse(result.outcomeKnown());
        assertTrue(result.releaseBlocked());
        assertFalse(result.acceptedForMemory());
    }

    @ParameterizedTest
    @ValueSource(strings = {"Snapdragon 888은 빠르다。", "Snapdragon   888은 빠르다！", "Snapdragon888은 빠르다"})
    void modelSpacingAndParticlesMatchTheSameIdentifier(String answer) {
        var validator = new NamedEntityValidator();
        assertFalse(validator.validateAnswerEntities(answer, List.of("Snapdragon 888을 검증했다.")).isEntityMismatch());
        assertTrue(validator.validateAnswerEntities(answer, List.of("Snapdragon 8888을 검증했다.")).isEntityMismatch());
    }

    @Test
    void texSymbolsWithMathOperandsAreNotProperNamesButNamedClaimsStillNeedEvidence() {
        var validator = new NamedEntityValidator();
        var text = List.of("Δx Δp ≥ ħ/2");
        for (String formula : List.of("Δx Δp ≥ ħ/2", "\\(\\Delta x\\,\\Delta p \\ge \\hbar/2\\)",
                "$\\Delta x\\Delta p \\geq \\hbar/2$", "$\\Delta{x}\\,\\Delta{p} \\ge \\hbar/2$")) {
            assertEquals(List.of(), validator.validateAnswerEntities(formula + " [W1]", text).getMissingEntities());
            assertTrue(validator.findUnsupportedEntities(formula + " — Delta Airlines", text)
                    .contains("Delta Airlines"));
        }
        assertTrue(validator.findUnsupportedEntities("Delta x = 3", text).contains("Delta"));
        assertTrue(validator.findUnsupportedEntities("\\Delta Airlines", text).contains("Delta Airlines"));
        assertTrue(validator.findUnsupportedEntities("\\(\\Delta x = Aurora\\)", text).contains("Aurora"));
        assertTrue(validator.findUnsupportedEntities("$\\Delta{Aurora}$", text).contains("Aurora"));
    }

    @Test
    void citationSyntaxAndVersionLabelsDoNotCreateUnsupportedEntities() {
        var validator = new NamedEntityValidator();
        String passage = "Spring Boot 3.3.13 is the final open source release of Spring Boot 3.3.x.";
        String release = "https://spring.io/blog/2025/06/19/spring-boot-3-3-13-available-now/";
        String answer = "최신 패치는 **Spring Boot 3.3.13** [W1](" + release + ")";
        assertEquals(List.of(), validator.findUnsupportedEntities(answer, List.of(passage)));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "3.3.x 계열의 최신 패치는 Spring Boot 3.3.13입니다. [W1]", List.of(passage)));
        assertTrue(validator.findUnsupportedEntities(answer + "\nAurora Studio는 공개됐다.", List.of(passage))
                .stream().anyMatch(name -> name.startsWith("Aurora")));
        assertTrue(validator.findUnsupportedEntities("Aurora Studio [W1](" + release + ")", List.of(passage))
                .contains("Aurora Studio"));
        assertTrue(validator.findUnsupportedEntities("최신 패치는 Spring Boot 3.3.14 [W1]", List.of(passage))
                .contains("3.3.14"));
    }

    @Test
    void tableCitationMarkerDoesNotBecomeAnUnsupportedName() {
        var validator = new NamedEntityValidator();
        String evidence = "OpenAI Responses API web search costs exactly ten dollars per one thousand calls.";
        String claim = "| OpenAI Responses API web search costs exactly ten dollars per one thousand calls";

        assertEquals(List.of(), validator.findUnsupportedEntities(claim + " [W1] |", List.of(evidence)));
        assertEquals(List.of("QZ9"), validator.findUnsupportedEntities(claim + " [W1] | QZ9 |", List.of(evidence)));
        assertTrue(validator.findUnsupportedEntities("| W1 |", List.of(evidence)).contains("W1"));
    }

    @Test
    void localCitationMarkersArePresentationMetadataForEntityChecks() {
        var validator = new NamedEntityValidator();
        String sentence = "Orchid relay uses 37 watts.";
        var rawExcerpt = List.of(sentence);
        assertEquals(List.of(), validator.findUnsupportedEntities(sentence, rawExcerpt));
        assertEquals(List.of(), validator.findUnsupportedEntities(sentence + " [D1]", List.of("[D1]\n" + sentence)));
        assertEquals(List.of(), validator.findUnsupportedEntities(sentence + " [D1][V2]", rawExcerpt));
        assertEquals(List.of("Orchid"), validator.extractEntities(sentence + " [W1] [D1] [V2]"));
        assertTrue(validator.findUnsupportedEntities("Cedar relay uses 37 watts. [D1]", rawExcerpt).contains("Cedar"));
        assertTrue(validator.findUnsupportedEntities("D1 relay uses 37 watts.", rawExcerpt).contains("D1"));
        assertTrue(validator.findUnsupportedEntities(sentence + " \\[D1]", rawExcerpt).contains("D1"));
    }

    @Test
    void releaseAttributionAndCopulaKeepTheExactVersionUnderReview() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Spring Boot 3.3.13 is the current patch release.");
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.13 (공식 발표). [W1]", evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot v3.3.13입니다. [W1]", evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.13입니다.", evidence));
        assertTrue(validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.14입니다. [W1]", evidence).contains("3.3.14"));
        assertTrue(validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.13 (Aurora Studio).", evidence).contains("Aurora Studio"));
        assertTrue(validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.13입니다.", List.of("Spring Boot 3.3.130 is available."))
                .contains("3.3.13"));
        assertTrue(validator.findUnsupportedEntities(
                "최신 패치는 Spring Boot 3.3.13입니다.", List.of("Spring Boot 3.3.13-SNAPSHOT is available."))
                .contains("3.3.13"));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "최신 릴리스는 Spring Boot v3.3입니다.", List.of("Spring Boot 3.3 is available.")));
        assertTrue(validator.findUnsupportedEntities(
                "최신 릴리스는 Spring Boot 3.3입니다.", List.of("Spring Boot 3.3.14 is available."))
                .contains("3.3"));
    }

    @Test
    void priceLabelsAreNotProductNames() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Aurora Lookup costs $10 per thousand calls.");
        assertEquals(List.of(), validator.findUnsupportedEntities("Aurora Lookup 요금은 $10입니다.", evidence));
        assertEquals(List.of("Boreal Index"), validator.findUnsupportedEntities("Boreal Index 요금은 $10입니다.", evidence));
    }

    @Test
    void keepsNamesWhileIgnoringCommonKoreanInflectionsAndDirectionalParticles() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("한빛이 공개됐다.");
        assertEquals(List.of(), validator.findUnsupportedEntities("한빛은 해당 방법으로 확인하는 편이다.", evidence));
        assertEquals(List.of("새빛"), validator.findUnsupportedEntities("새빛으로 진행할 수 있다.", evidence));
    }

    @Test
    void translatedMeasurementAndQuotationLabelsDoNotBecomeUnverifiedNames() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Atlas has a test sensor with a 47-millisecond sampling period.",
                "Cedar has a test panel with a height of 26 centimeters.");
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "Atlas 센서의 샘플링 간격은 47밀리초입니다. 인용하는 문장은 다음과 같습니다. [D1]", evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "Cedar 장치의 높이는 26센티미터입니다. 원문을 인용합니다. [D2]", evidence));
        assertEquals(List.of("Boreal"), validator.findUnsupportedEntities(
                "Boreal 센서의 샘플링 주기는 47밀리초입니다. [D1]", evidence));
        assertEquals(List.of("새빛"), validator.findUnsupportedEntities(
                "새빛은 같은 간격으로 측정합니다. [D1]", evidence));
    }

    @ParameterizedTest
    @ValueSource(strings = {"Spring Boot 3.3 라인의 최신 패치 버전은 3.3.13입니다.",
            "공식 릴리스는 Spring Boot 3.3.13입니다.", "패치는 3.3.13입니다.",
            "최신 패치는 **Spring Boot 3.3.13**입니다.", "최신 패치는 `Spring Boot 3.3.13`입니다.",
            "패치는 Spring Boot **3.3.13**입니다.", "패치는 Spring Boot `3.3.13`입니다."})
    void koreanVersionLabelsDoNotObscureTheCitedRelease(String answer) {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Spring Boot 3.3.13 available now. It is the final open source release of Spring Boot 3.3.x.");
        assertEquals(List.of(), validator.findUnsupportedEntities(answer, evidence));
        assertTrue(validator.findUnsupportedEntities("라인은 개인 채팅을 지원합니다.", evidence).contains("라인"));
        assertTrue(validator.findUnsupportedEntities("라인은 8.1.0을 지원합니다.", evidence).contains("라인"));
        assertTrue(validator.findUnsupportedEntities("릴리스가 등장합니다.", evidence).contains("릴리스"));
        assertTrue(validator.findUnsupportedEntities("릴리스는 4.2.7 버전에서 등장합니다.", evidence).contains("릴리스"));
        assertTrue(validator.findUnsupportedEntities("공식 릴리스는 Aurora Studio 3.3.13입니다.", evidence)
                .contains("Aurora Studio"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"최신 패치는 **Spring Boot 3.3.13`입니다.",
            "최신 패치는 `Spring Boot 3.3.13**입니다.",
            "최신 패치는 \\**Spring Boot 3.3.13**입니다.",
            "최신 패치는 Spring Boot **3.3.13입니다.",
            "패치는 3.3.13 버전에서 등장합니다."})
    void malformedVersionFormattingDoesNotHideAnUnverifiedName(String answer) {
        var evidence = List.of("Spring Boot 3.3.13 available now.");
        assertTrue(new NamedEntityValidator().findUnsupportedEntities(answer, evidence).contains("패치"));
    }

    @Test
    void translatedReleaseAdviceChecksBranchesInsteadOfOrdinaryKoreanNouns() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Spring Boot 3.3.13 is the final open source release of Spring Boot 3.3.x. "
                + "Users should upgrade to Spring Boot 3.4.x or 3.5.x.");
        String answer = "Spring Boot 3.3.x의 오픈소스 지원을 마무리한 릴리스는 Spring Boot 3.3.13입니다. "
                + "권장 업그레이드 라인은 3.4.x 또는 3.5.x입니다. [W1]";

        assertEquals(List.of(), validator.findUnsupportedEntities(answer, evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities(
                "공식 발표는 Spring Boot 3.4.x 또는 3.5.x로 업그레이드를 권장합니다. [W1]", evidence));
        assertTrue(validator.findUnsupportedEntities(answer.replace("3.5.x입니다", "3.9.x입니다"), evidence)
                .contains("3.9.x"));
        assertTrue(validator.findUnsupportedEntities(answer, List.of(evidence.get(0).replace("3.5.x", "3.5.x-preview")))
                .contains("3.5.x"));
        assertTrue(validator.findUnsupportedEntities(answer.replace("Spring Boot 3.3.13", "Aurora Studio 3.3.13"), evidence)
                .contains("Aurora Studio"));
    }

    @Test
    void koreanReleaseAnnouncementKeepsTheConcreteVersionAndSubjectUnderReview() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Spring Boot 3.3.13 was released.");
        String question = "공식 버전을 알려주세요.";
        assertEquals(List.of(), validator.findUnsupportedEntities(question,
                "Spring Boot 릴리스는 3.3.13으로 발표되었습니다.", evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities(question,
                "공식 패치는 Spring Boot `3.3.13`으로 공개되었습니다.", evidence));
        assertTrue(validator.findUnsupportedEntities(question,
                "Spring Boot 릴리스는 9.9.9로 발표되었습니다.", evidence).contains("9.9.9"));
        assertTrue(validator.findUnsupportedEntities(question,
                "Aurora Studio 릴리스는 3.3.13으로 발표되었습니다.", evidence).contains("Aurora Studio"));
        assertTrue(validator.findUnsupportedEntities(question,
                "릴리스는 3.3.13으로 이동했습니다.", evidence).contains("릴리스"));
    }

    @Test
    void explicitVersionNounKeepsTheVersionAndProductUnderReview() {
        var validator = new NamedEntityValidator();
        var evidence = List.of("Spring Boot 3.3.13 available now.");
        assertEquals(List.of(), validator.findUnsupportedEntities("최신 패치는 3.3.13 버전입니다.", evidence));
        assertEquals(List.of(), validator.findUnsupportedEntities("공식 릴리스는 **Spring Boot 3.3.13** 버전이에요.", evidence));
        assertEquals(List.of("3.3.14"), validator.findUnsupportedEntities("최신 패치는 3.3.14 버전입니다.", evidence));
        assertEquals(List.of("Aurora Studio"), validator.findUnsupportedEntities(
                "공식 릴리스는 Aurora Studio 3.3.13 버전입니다.", evidence));
    }


    @Test
    void wholeComparisonOperandsMustOccurWithinIndividualExcerpts() {
        var validator = new NamedEntityValidator();
        String answer = "Aurora  Studio，한빛 중 뭐가 더 셈";
        assertFalse(validator.validateAnswerEntities(answer,
                List.of("Aurora Studio는 공개됐다。", "한빛이 더 강력하다.")).isEntityMismatch());
        assertEquals(List.of("Aurora Studio"), validator.findUnsupportedEntities(answer,
                List.of("Aurora", "Studio는 공개됐다.", "한빛이 더 강력하다.")));
        assertEquals(List.of("한빛"), validator.findUnsupportedEntities(answer,
                List.of("Aurora Studio는 공개됐다.", "새한빛이 더 강력하다.")));
    }

    @Test
    void ordinaryComparisonKeepsOnlyTheBoundSpanWhenTheJudgeApprovesAnUncitedClaim() {
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true,true]}");
        String supported = "한빛은 600x600을 지원한다." + CITATION;
        String unsupported = "새빛은 800x800을 지원한다.";
        var result = verifier.verifyOrdinaryAttributedSubset("한빛과 새빛의 해상도를 비교해 줘.",
                supported + "\n\n" + unsupported, "offline", PASSAGES);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertTrue(result.retainedSupportedSubset());
        assertFalse(result.acceptedForMemory());
        assertEquals(supported, result.verifiedAnswer());
        assertEquals(List.of(unsupported), result.unsupportedClaims());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void ordinaryClaimsUseTheirBoundPassageAndRespectExplicitSourceRestrictions(boolean sourceSpecified) {
        var prompts = new java.util.ArrayList<String>();
        ChatModel judge = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                prompts.add(((UserMessage) messages.get(0)).singleText());
                return ChatResponse.builder().aiMessage(AiMessage.from("{\"verdicts\":[true,false]}")).build();
            }
        };
        String question = sourceSpecified ? "What resolution and refresh rate does " + SOURCE + " specify?"
                : "What are Hanbit's display resolution and refresh rate?";
        String supported = "한빛의 지원 해상도는 600x600이다." + CITATION;
        String unsupported = "한빛의 화면은 120Hz를 지원한다." + CITATION;
        var result = new ClaimVerifierService(judge, null).verifyOrdinaryAttributedSubset(
                question, supported + "\n\n" + unsupported, "offline", PASSAGES);

        assertEquals(1, prompts.size());
        String prompt = prompts.get(0);
        assertTrue(prompt.contains("If the question explicitly requires a document"));
        assertTrue(prompt.contains("Otherwise, use the exact passage bound to the claim"));
        assertTrue(prompt.contains("A paraphrase must preserve every fact and qualification"));
        assertTrue(prompt.contains(question));
        assertEquals(supported, result.verifiedAnswer());
        assertEquals(List.of(unsupported), result.unsupportedClaims());
    }

    @Test
    void retainedSubjectSpacingStillRequiresAnExactCitedExcerptAndIndependentVerdict() {
        String excerpt = "Aurora  Studio는 공개되었다。";
        String lead = excerpt + CITATION;
        String unsupported = "한빛에게도 같은 기능이 있다。";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(SOURCE, excerpt, true));
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true,false],\"standaloneLead\":true}");
        var result = verifier.verifyRetainedElaboration("더 알려줘", lead + "\n\n" + unsupported,
                "offline", passages, "Aurora Studio");
        assertTrue(result.outcomeKnown());
        assertEquals(lead, result.verifiedAnswer());
        assertEquals("approved", TraceStore.get("claimVerifier.standaloneLeadStatus"));
        assertFalse(result.acceptedForMemory());
    }

    private static ClaimVerifierService verifier(AtomicInteger calls, String response) {
        ChatModel judge = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from(response)).build();
            }
        };
        return new ClaimVerifierService(judge, null);
    }
}
