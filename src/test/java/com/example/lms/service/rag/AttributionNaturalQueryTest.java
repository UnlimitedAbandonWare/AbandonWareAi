package com.example.lms.service.rag;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Method;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AttributionNaturalQueryTest {
    private RagEvidenceAttributionService service;

    @BeforeEach
    void setUp() {
        service = serviceWithThreshold(0.30);
    }

    @AfterEach
    void clearGuard() {
        GuardContextHolder.clear();
    }

    private static RagEvidenceAttributionService serviceWithThreshold(double threshold) {
        return new RagEvidenceAttributionService(gateWithThreshold(threshold), new CitationGate(false), null);
    }

    private static EvidenceGate gateWithThreshold(double threshold) {
        var gate = new EvidenceGate(threshold, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        return gate;
    }

    @Test
    void naturalComparativeNoiseDoesNotDropMixedLaneEvidence() {
        String question = "베스나랑 스커크 중에서 누가 더 쌤인지 진짜 궁금한데 알려주라";
        Content web = contentWithMetadata("https://example.org/lore/compare",
                "베스나는 스커크와 함께 쓸 때 더 강하다.", Map.of("url", "https://example.org/lore/compare"));
        Content vector = contentWithMetadata("vector-anchor",
                "스커크는 베스나와 견줄 만한 픽이다.", Map.of("filePath", "lore/vector-compare.md"));
        Document local = Document.from("원신 픽업에서는 베스나와 스커크가 함께 언급된다.",
                Metadata.from(Map.of("filePath", "lore/local-compare.md")));

        var result = service.promoteForPromptDetailed(question, List.of(web), List.of(vector), List.of(local),
                QueryDomain.GENERAL, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, result.status());
        assertTrue(result.evidence().stream().anyMatch(item -> "WEB".equals(item.kind())));
        assertTrue(result.evidence().stream().anyMatch(item -> "VECTOR".equals(item.kind())));
        assertTrue(result.evidence().stream().anyMatch(item -> "LOCAL_DOC".equals(item.kind())));
    }

    @Test
    void priorTurnNasaMissionSurvivesParticlesAndKeepsOnlyMatchingOfficialSource() {
        String question = "NASA의 아르테미스 I 임무, 목적이 뭐야? NASA 공식 출처 알려줘.";
        String support = "NASA used Artemis I to test the Orion spacecraft before crewed flights.";
        Content correct = webDoc("https://www.nasa.gov/mission/artemis-i/", support);
        Content wrongMission = webDoc("https://www.nasa.gov/mission/artemis-ii/",
                "NASA used Artemis II for a crewed lunar flight.");
        Content spoofed = webDoc("https://nasa.gov.example.org/mission/artemis-i/", support);

        var evidence = service.priorTurnCitableEvidence(question, List.of(wrongMission, spoofed, correct));

        assertEquals(List.of("https://www.nasa.gov/mission/artemis-i/"),
                evidence.stream().map(RagEvidenceMetadata::source).toList());
    }

    @Test
    void colloquialVersionedCitationRequestKeepsTheExactOfficialPassageOnly() {
        String question = "Spring Boot 3.3 마지막 오픈소스 패치 버전이 뭐야? 공식 원문 링크 좀 알려줘.";
        String official = "https://spring.io/blog/2025/06/19/spring-boot-3-3-13-available-now/";
        String passage = "Spring Boot 3.3.13 marks the end of open source support for Spring Boot 3.3.x.";
        Content correct = webDoc(official, passage);
        Content wrongVersion = webDoc("https://spring.io/blog/boot-4-0", "Spring Boot 4.0.1 is available now.");
        Content samePassageOnUnsafeHost = webDoc("https://chat.internal/blog/spring-boot", passage);

        var result = serviceWithThreshold(0.20).promoteForPromptDetailed(question,
                List.of(wrongVersion, samePassageOnUnsafeHost, correct), List.of(), List.of(),
                QueryDomain.GENERAL, false);

        assertEquals(List.of(official), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
    }

    @Test
    void versionedCitationRequestAbstainsWhenOnlyWrongVersionIsAvailable() {
        String question = "Spring Boot 3.3 뭐임 진짜 궁금한데？ 원문도 좀 알려주라.";
        Content wrongVersion = webDoc("https://spring.io/blog/boot-4-0", "Spring Boot 4.0.1 is available now.");

        var result = serviceWithThreshold(0.30).promoteForPromptDetailed(question,
                List.of(wrongVersion), List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY, result.status());
        assertEquals(List.of(), result.evidence());
    }

    @Test
    void explicitKoreanLatinPairsCoverDistinctGroupsAndKeepExactMarkers() {
        requireTwoSources();
        for (var lookup : Map.of("젯슨(Jetson) 오린(Orin)", "Jetson Orin",
                "앤스로픽(Anthropic) 클로드(Claude)", "Anthropic Claude").entrySet()) {
            String primary = "https://example.org/spec";
            String second = "https://example.net/independent";
            var result = serviceWithThreshold(0.55).promoteForPromptDetailed(lookup.getKey(), List.of(
                    webDoc("https://example.org/unrelated", "An unrelated topic"),
                    webDoc(primary, lookup.getValue() + " product definition."),
                    webDoc(second, lookup.getValue() + " independent description.")),
                    List.of(), List.of(), QueryDomain.GENERAL, false);

            assertEquals(List.of("W2", "W3"), result.evidence().stream().map(RagEvidenceMetadata::marker).toList());
            assertEquals(List.of(primary, second), result.evidence().stream().map(RagEvidenceMetadata::source).toList());
        }
    }

    @Test
    void repeatsAcrossFormsOrLinesCannotSubstituteForIndependentGroupsOrSources() {
        requireTwoSources();
        var gate = serviceWithThreshold(0.55);
        String question = "젯슨(Jetson) 오린(Orin)";
        String url = "https://example.org/spec";
        for (String text : List.of("젯슨 Jetson and other details.", "Jetson details.\nOrin specifications.",
                "Jetsonic Orin", "Jetson Xavier")) {
            var result = gate.promoteForPromptDetailed(question,
                    List.of(webDoc(url, text), webDoc("https://example.net/other", text)),
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertEquals(List.of(), result.evidence(), text);
        }

        var duplicates = gate.promoteForPromptDetailed(question,
                List.of(webDoc(url, "Jetson Orin overview."), webDoc(url + "#details", "Jetson Orin details.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, duplicates.reason());
    }

    @Test
    void ambiguousOrAbsentAssociationAndNonWebOrSensitiveInputsKeepBaseline() {
        requireTwoSources();
        var gate = serviceWithThreshold(0.55);
        String question = "젯슨(Jetson) 오린(Orin)";
        var english = List.of(webDoc("https://example.org/spec", "Jetson Orin documentation."),
                webDoc("https://example.net/related", "Jetson Orin reference."));
        for (String invalid : List.of("젯슨 오린", "젯슨(Jetson) 오린(Jetson)", "젯슨(Jetson) 젯슨(Orin) 오린")) {
            assertEquals(List.of(), gate.promoteForPromptDetailed(invalid, english, List.of(), List.of(),
                    QueryDomain.GENERAL, false).evidence());
        }
        assertEquals(List.of(), gate.promoteForPromptDetailed(question, List.of(), english, List.of(),
                QueryDomain.GENERAL, false).evidence());
        GuardContextHolder.get().setHighRiskQuery(true);
        assertEquals(List.of(), gate.promoteForPromptDetailed(question, english, List.of(), List.of(),
                QueryDomain.GENERAL, false).evidence());
    }

    @Test
    void koreanCoverageFromAnUnboundPassageCannotPromoteUnrelatedLocators() {
        requireTwoSources();
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("젯슨(Jetson) 오린(Orin)", List.of(
                Content.from("젯슨 오린"), webDoc("https://example.org/one", "A different subject."),
                webDoc("https://example.net/two", "An unrelated source.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
    }

    @Test
    void punctuationCannotReuseOneOccurrenceAcrossTwoAnchorGroups() {
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("젯슨(Jetson) Jetson.Jetson",
                List.of(webDoc("https://example.org/spec", "Jetson is described in the specification.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
        for (String anchors : List.of("젯슨 jetson.jetson", "젯슨 jetsonic")) {
            assertFalse(gateWithThreshold(0.55).hasSufficientExplicitWebCoverage(
                    anchors, List.of("Jetson specification."),
                    Map.of("젯슨", java.util.regex.Pattern.compile("(?i)\\bJetson\\b"))));
        }
    }

    @Test
    void unicodeCaseFoldingCannotReuseOneWordAsAnAsciiAliasAndStandaloneAnchor() {
        var result = serviceWithThreshold(0.55).promoteForPromptDetailed("스팀(Steam) Team",
                List.of(webDoc("https://example.org/spec", "\u017fteam specification.")),
                List.of(), List.of(), QueryDomain.GENERAL, false);

        assertEquals(List.of(), result.evidence());
    }

    @Test
    void javaOfficialDocumentPreservesExplicitCitationMinimum() {
        String question = "OpenJDK JEP 444 Virtual Threads";
        String url = "https://openjdk.org/jeps/444";
        var web = List.of(webDoc(url, "OpenJDK JEP 444 Virtual Threads describes virtual threads."));

        var allowed = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(List.of(url), allowed.evidence().stream().map(RagEvidenceMetadata::source).toList());

        requireTwoSources();
        var held = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, held.reason());
        assertEquals(List.of(), held.evidence());
    }

    @Test
    void ownedSingleAttachmentPreservesExplicitCitationMinimum() {
        String question = "Experimental calibration procedure";
        String sourceId = "attachment:00000000-0000-0000-0000-000000000001";
        var local = List.of(Document.from("Experimental calibration procedure calls for a reference sample.",
                Metadata.from(Map.of("source", "attachment", "sourceId", sourceId,
                        "sourceRevision", 1L, "displayName", "calibration.txt",
                        "documentRole", "reference", "locator", "line 1"))));

        var allowed = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(1, allowed.evidence().size());
        assertEquals(sourceId, allowed.evidence().get(0).attachment().sourceId());

        requireTwoSources();
        var held = service.promoteForPromptDetailed(question, List.of(), List.of(), local,
                QueryDomain.STUDY, false, true);
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, held.reason());
        assertEquals(List.of(), held.evidence());
    }

    private static void requireTwoSources() {
        var guard = GuardContext.defaultContext();
        guard.setMinCitations(2);
        GuardContextHolder.set(guard);
    }

    @Test
    void rerankPreservesBothNaturalComparisonOperandsWhenEncoderReturnsNoise() throws Exception {
        String query = "원신에서 스커크가 쎄냐，\n베스나가 강하냐?";
        Content noiseA = Content.from("unrelated seasonal gardening noise");
        Content noiseB = Content.from("unrelated changelog noise");
        Content noiseC = Content.from("unrelated cooking noise");
        Content skirk = Content.from("스커크는 원신의 캐릭터다.");
        Content besna = Content.from("베스나는 원신에서 비교되는 캐릭터다.");
        List<Content> fused = List.of(noiseA, noiseB, noiseC, skirk, besna);
        List<Content> encoderNoise = List.of(noiseA, noiseB, noiseC);

        var result = runChatRerankStep(query, fused, 3, (backend, onnx) ->
                (CrossEncoderReranker) (q, candidates, topN) -> encoderNoise);
        List<Content> topDocs = topDocs(result);

        assertTrue(topDocs.contains(skirk), "스커크 evidence must survive colloquial comparison rerank");
        assertTrue(topDocs.contains(besna), "베스나 evidence must survive colloquial comparison rerank");
    }

    private static Object runChatRerankStep(String query, List<Content> fused, int keepN,
            BiFunction<String, Boolean, CrossEncoderReranker> selector) throws Exception {
        Class<?> step = Class.forName("com.example.lms.service.ChatRerankStep");
        Method run = Arrays.stream(step.getDeclaredMethods())
                .filter(method -> method.getName().equals("run") && method.getParameterCount() == 11)
                .findFirst()
                .orElseThrow();
        run.setAccessible(true);
        return run.invoke(null, query, fused, true, false, keepN,
                RerankKnobResolver.resolve(Map.of()), signals(), null, Map.of(), selector, true);
    }

    @SuppressWarnings("unchecked")
    private static List<Content> topDocs(Object result) throws Exception {
        Method accessor = result.getClass().getDeclaredMethod("topDocs");
        accessor.setAccessible(true);
        return (List<Content>) accessor.invoke(result);
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }

    private static Content webDoc(String url, String text) {
        return contentWithMetadata(url, text, Map.of("url", url));
    }

    private static Content contentWithMetadata(String ignoredTitle, String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, new Metadata(metadata)));
    }
}
