package com.example.lms.service.rag;

import com.example.lms.guard.GuardProfileProps;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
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
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class VersionedWebEvidencePromotionTest {
    private static final String QUESTION =
            "Spring Boot 3.3 라인의 마지막 오픈소스 패치 버전은? 공식 원문 링크를 알려 줘.";
    private static final String OFFICIAL = "https://spring.io/blog/2025/06/19/spring-boot-3-3-13-available-now/";
    private static final String PASSAGE = "Spring Boot 3.3.13 marks the end of open source support for Spring Boot 3.3.x.";

    private RagEvidenceAttributionService service;

    @BeforeEach
    void setUp() {
        var gate = new EvidenceGate(0.20, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        service = new RagEvidenceAttributionService(gate, new CitationGate(false), null);
    }

    @Test
    void outputFormatDoesNotDisqualifyARelevantPassageInAnotherLanguage() {
        var real = doc(OFFICIAL, PASSAGE);
        var old = doc("https://spring.io/blog/boot-4-0", "Spring Boot 4.0.1 is available now.");
        var locatorOnly = doc("https://spring.io/blog/example", "Spring Boot article at " + OFFICIAL);
        var unrelated = doc("https://spring.io/blog/data", "Spring Data 3.3.13 release notes.");
        var mixed = doc("https://spring.io/blog/sample",
                "Spring Boot 4.0.0 is the current release. Our example uses Gradle 3.3.13 for testing.");
        assertEquals(List.of(OFFICIAL),
                sources(QUESTION, List.of(old, locatorOnly, unrelated, mixed, real), QueryDomain.GENERAL));
    }

    @Test
    void additionalFactualInstructionsAndSensitiveRequestsKeepExistingCoverage() {
        var real = List.of(doc(OFFICIAL, PASSAGE));
        assertTrue(sources(QUESTION.replace("공식 원문 링크를 알려 줘", "2025년 상용 지원 조건도 설명해 줘"),
                real, QueryDomain.GENERAL).isEmpty());
        assertTrue(sources(QUESTION, real, QueryDomain.SENSITIVE).isEmpty());
    }

    @Test
    void recordsWhyExplicitLocatorsWereRejectedAndReplacesAnEmptySnapshot() {
        String key = "rag.evidence.webLineage.promotionInput";
        Map<String, Object> original = TraceStore.context();
        TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        try {
            TraceStore.put("requestId", "hash:12345678abcd");
            RagEvidenceAttributionService.traceWebLineage("promotionInput", List.of(
                    doc("https://spring.io/blog/sample?unknown=one", PASSAGE),
                    doc("https://spring.io/#/blog/sample", PASSAGE),
                    doc("https://chat.internal/blog/sample", PASSAGE),
                    doc("https://spring.io/has space", PASSAGE),
                    doc(OFFICIAL, PASSAGE)));
            var rows = (List<?>) TraceStore.get(key);
            assertEquals(List.of("unsupported_query", "routed_fragment", "unsupported_host", "invalid_uri", "none"),
                    rows.stream().map(item -> ((Map<?, ?>) item).containsKey("locatorRejection")
                            ? ((Map<?, ?>) item).get("locatorRejection") : "none").toList());
            RagEvidenceAttributionService.traceWebLineage("promotionInput", List.of());
            assertEquals(List.of(), TraceStore.get(key));
        } finally {
            TraceStore.installContext(original);
        }
    }

    @Test
    void saraminCompanyLocatorKeepsTheDocumentIdAndDeduplicatesItsTwoForms() {
        String root = "https://www.saramin.co.kr/zf_user/company-info/view";
        String id = "0123456789AbCdEfGhIjKlMnOpQrStUv";
        String canonical = root + "/csn/" + id;
        String aliasKey = RagEvidenceAttributionService.publicWebLocatorKey(doc(root + "?csn=" + id, PASSAGE));

        assertEquals(canonical, RagEvidenceAttributionService.sanitizePublicUrl(root + "?csn=" + id));
        assertEquals(canonical, RagEvidenceAttributionService.sanitizePublicUrl(canonical));
        assertEquals(RagEvidenceAttributionService.publicWebLocatorKey(doc(canonical, PASSAGE)), aliasKey);
        assertNotEquals(aliasKey, RagEvidenceAttributionService.publicWebLocatorKey(
                doc(root + "?csn=x" + id.substring(1), PASSAGE)));
    }

    @Test
    void numericPageLocatorsAreCitableAndKeepDistinctPageIdentity() {
        String page = OFFICIAL + "?page=3";
        assertEquals(List.of(page), sources(QUESTION, List.of(doc(page, PASSAGE)), QueryDomain.GENERAL));
        assertNotEquals(RagEvidenceAttributionService.publicWebLocatorKey(doc(page, PASSAGE)),
                RagEvidenceAttributionService.publicWebLocatorKey(doc(OFFICIAL + "?page=4", PASSAGE)));
        assertNotEquals(RagEvidenceAttributionService.publicWebLocatorKey(doc(page, PASSAGE)),
                RagEvidenceAttributionService.publicWebLocatorKey(doc(OFFICIAL, PASSAGE)));
        for (String query : List.of("page=next", "page=%33", "page=3&page=4", "page=3&unknown=one")) {
            assertNull(RagEvidenceAttributionService.sanitizePublicUrl(OFFICIAL + "?" + query), query);
        }
    }

    @Test
    void saraminAliasesCountAsOneSourceAtCitationGate() {
        String root = "https://www.saramin.co.kr/zf_user/company-info/view";
        String id = "0123456789AbCdEfGhIjKlMnOpQrStUv";
        String canonical = root + "/csn/" + id;
        String question = "What does Northbay Labs manufacture and where are its testing and assembly facilities?";
        var queryLocator = doc(root + "?csn=" + id, "Northbay Labs manufactures battery testing equipment in Busan.");
        var pathLocator = doc(canonical, "Northbay Labs moved its assembly facilities and testing department into a new factory.");
        var other = doc("https://example.org/industry/northbay", "Northbay Labs operates battery testing and assembly facilities in Busan.");
        var independent = doc("https://example.net/catalog/northbay", "Northbay Labs manufactures equipment for battery testing and assembly facilities.");
        var oldGuard = GuardContextHolder.get();
        var guard = new GuardContext();
        guard.setMinCitations(3);
        Map<String, Object> oldTrace = TraceStore.context();
        GuardContextHolder.set(guard);
        TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        try {
            var duplicate = service.promoteForPromptDetailed(question, List.of(queryLocator, pathLocator, other),
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, duplicate.reason());
            assertTrue(duplicate.evidence().isEmpty(), "aliases cannot release evidence at the three-source gate");
            assertEquals(2L, TraceStore.get("rag.evidence.promotion.distinctCitableLocatorCount"));
            var distinct = service.promoteForPromptDetailed(question, List.of(queryLocator, other, independent),
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, distinct.status());
            assertEquals(3L, TraceStore.get("rag.evidence.promotion.distinctCitableLocatorCount"));
            assertEquals(1L, distinct.evidence().stream().filter(item -> canonical.equals(item.source())).count());
        } finally {
            TraceStore.installContext(oldTrace);
            if (oldGuard == null) GuardContextHolder.clear();
            else GuardContextHolder.set(oldGuard);
        }
    }

    @Test
    void saraminCompanyLocatorLeavesUnknownQueryShapesRejected() {
        String root = "https://www.saramin.co.kr/zf_user/company-info/view";
        String query = "?csn=0123456789AbCdEfGhIjKlMnOpQrStUv";

        List.of(root + query + "&id=2", root + query + "&csn=duplicate",
                root + query + "#part", root + "/" + query, root.replace("/view", "/%76iew") + query,
                root + "?csn=%2F123456789AbCdEfGhIjKlMnOpQrStUv",
                root + "?csn=short", root.replace("https:", "http:") + query,
                root.replace(".kr/", ".kr:443/") + query, root.replace(".kr/", ".kr:/") + query,
                root.replace("www.saramin.co.kr", "www.example.com") + query)
                .forEach(locator -> assertNull(RagEvidenceAttributionService.sanitizePublicUrl(locator), locator));
    }

    private List<String> sources(String question, List<Content> web, QueryDomain domain) {
        return service.promoteForPromptDetailed(question, web, List.of(), List.of(), domain, false)
                .evidence().stream().map(row -> row.source()).toList();
    }

    private static Content doc(String url, String text) {
        return Content.from(TextSegment.from(text, new Metadata().put("url", url)));
    }
}
