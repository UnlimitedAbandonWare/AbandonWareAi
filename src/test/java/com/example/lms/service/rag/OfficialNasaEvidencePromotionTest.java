package com.example.lms.service.rag;

import com.example.lms.guard.GuardProfileProps;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class OfficialNasaEvidencePromotionTest {
    private static final String QUESTION =
            "NASA 아르테미스 I 임무의 목적을 알려줘. NASA 공식 웹 출처 한 개를 본문에 인용해서 한 문단으로 답해줘.";
    private static final String OFFICIAL = "https://www.nasa.gov/mission/artemis-i/";
    private static final String SUPPORT =
            "NASA used Artemis I to test the Orion spacecraft and the Space Launch System before crewed flights.";

    private RagEvidenceAttributionService service;

    @BeforeEach
    void configureCoverage() {
        var gate = new EvidenceGate(0.20, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        service = new RagEvidenceAttributionService(gate, new CitationGate(false), null);
    }

    @Test
    void namedMissionPromotesOnlyTheMatchingHttpsSource() {
        var official = doc(OFFICIAL, SUPPORT);
        var spoofed = doc("https://nasa.gov.example.org/mission/artemis-i/", SUPPORT);
        var wrongNumber = doc("https://www.nasa.gov/mission/artemis-ii/",
                "NASA used Artemis II for a crewed lunar flight.");
        var quoted = Content.from(TextSegment.from(SUPPORT + " See " + OFFICIAL));
        var insecure = doc("http://www.nasa.gov/mission/artemis-i/", SUPPORT);
        var differentName = doc("https://www.nasa.gov/archive/artomis-i/",
                "NASA listed Artomis I in an exhibit.");
        var linkOnly = doc("https://www.nasa.gov/archive/example/",
                "NASA links to https://www.nasa.gov/mission/Artemis%20I.");
        assertEquals(List.of(OFFICIAL), sources(QUESTION,
                List.of(official, spoofed, wrongNumber, quoted, insecure, differentName, linkOnly),
                QueryDomain.GENERAL));
        assertEquals(List.of(OFFICIAL), sources(QUESTION, List.of(doc(OFFICIAL,
                "NASA 아르테미스 I 시험비행은 오리온 우주선의 운영과 회수를 검증했다.")), QueryDomain.GENERAL));
    }

    @Test
    void aMissionNameOrAnIssuerSubstringAloneCannotEstablishCoverage() {
        String second = QUESTION.replace("아르테미스 I 임무", "아르테미스 II 임무");
        assertTrue(sources(second, List.of(doc("https://www.nasa.gov/mission/artemis-ii/", "Artemis II")),
                QueryDomain.GENERAL).isEmpty());
        assertTrue(sources(QUESTION, List.of(doc(OFFICIAL, "Nasal samples from Artemis I were archived.")),
                QueryDomain.GENERAL).isEmpty());
    }

    @Test
    void preservesStricterCitationMinimumAndUnavailableScopes() {
        var official = List.of(doc(OFFICIAL, SUPPORT));
        var prior = GuardContextHolder.get();
        var strict = new GuardContext();
        strict.setMinCitations(2);
        GuardContextHolder.set(strict);
        try {
            assertTrue(sources(QUESTION, official, QueryDomain.GENERAL).isEmpty());
        } finally {
            if (prior == null) GuardContextHolder.clear();
            else GuardContextHolder.set(prior);
        }
        assertTrue(sources(QUESTION, official, QueryDomain.SENSITIVE).isEmpty());
        String comparative = QUESTION.replace("임무의 목적을 알려줘", "임무와 Apollo IX 임무를 비교해줘");
        assertTrue(sources(comparative, official, QueryDomain.GENERAL).isEmpty());
        assertTrue(sources(QUESTION.replace("NASA 공식", "NASA 비공식"), official, QueryDomain.GENERAL).isEmpty());
    }

    private List<String> sources(String question, List<Content> passages, QueryDomain domain) {
        return service.promoteForPromptDetailed(question, passages, List.of(), List.of(), domain, false)
                .evidence().stream().map(item -> item.source()).toList();
    }

    private static Content doc(String url, String text) {
        return Content.from(TextSegment.from(text, new Metadata().put("url", url)));
    }
}
