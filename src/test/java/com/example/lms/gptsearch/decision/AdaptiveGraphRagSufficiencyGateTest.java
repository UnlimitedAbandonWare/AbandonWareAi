package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.EvidenceCandidate;
import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.GraphSearchMode;
import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.ScopedRetrievalCacheKey;
import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.SufficiencyVerdict;
import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.TurnSearchDeduplicator;
import com.example.lms.gptsearch.decision.AdaptiveGraphRagSufficiencyGate.VersionedScopedCache;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatWorkflow;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AdaptiveGraphRagSufficiencyGateTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void unresolvedConflictVetoesPrematureSufficiencyEvenWhenAllFacetsPresent() {
        var conflictingSamePeriod = List.of(
                new EvidenceCandidate("w1", "WEB", "ModelX", "context_window", "128K tokens", "2026-11-15", 0.92, true),
                new EvidenceCandidate("w2", "WEB", "ModelX", "context_window", "256K tokens", "2026-11-15", 0.88, true)
        );
        SufficiencyVerdict verdict = AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "ModelX 컨텍스트 길이", List.of("context_window"), conflictingSamePeriod, 0.55, false, true);

        assertEquals(1.0, verdict.coverageRatio());
        assertEquals(1, verdict.contradictions().size());
        assertEquals("PRESERVE_BOTH_WITH_SOURCE_AND_DATE_ATTRIBUTION", verdict.contradictions().get(0).resolutionPolicy());
        assertFalse(verdict.sufficient(), "Unresolved conflict must block premature early stop");
        assertEquals(2, verdict.retainedEvidence().size(), "Both sides of conflict must be preserved");

        // SOL 5 F01/F02 counterexamples: 3-candidate temporal+conflict permutations and missing dates must NEVER pass sufficient
        var jun100 = new EvidenceCandidate("w-j", "WEB", "Alpha", "limit", "100", "2026-06", 0.90, true);
        var dec200 = new EvidenceCandidate("w-d1", "WEB", "Alpha", "limit", "200", "2026-12", 0.90, true);
        var dec300 = new EvidenceCandidate("w-d2", "WEB", "Alpha", "limit", "300", "2026-12", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(jun100, dec200, dec300), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dec200, jun100, dec300), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dec300, dec200, jun100), 0.55, false, true).sufficient());

        var undated300 = new EvidenceCandidate("w-u", "WEB", "Alpha", "limit", "300", "", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dec200, undated300), 0.55, false, true).sufficient());

        // SOL 5 F02 counterexamples: invalid syntax, invalid calendar date, and same-point representation variance
        var invalidDate = new EvidenceCandidate("w-inv", "WEB", "Alpha", "limit", "300", "not-a-date", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dec200, invalidDate), 0.55, false, true).sufficient());

        var badCalDate = new EvidenceCandidate("w-feb", "WEB", "Alpha", "limit", "300", "2026-02-31", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dec200, badCalDate), 0.55, false, true).sufficient());

        var dayOnly = new EvidenceCandidate("w-d", "WEB", "Alpha", "limit", "150", "2026-06-01", 0.90, true);
        var utcInstantSameDay = new EvidenceCandidate("w-t1", "WEB", "Alpha", "limit", "200", "2026-06-01T00:00:00Z", 0.90, true);
        var kstInstantSamePoint = new EvidenceCandidate("w-t2", "WEB", "Alpha", "limit", "300", "2026-06-01T09:00:00+09:00", 0.90, true);
        var laterSameDayInstant = new EvidenceCandidate("w-t3", "WEB", "Alpha", "limit", "400", "2026-06-01T12:00:00Z", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(dayOnly, utcInstantSameDay), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(utcInstantSameDay, kstInstantSamePoint), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(jun100, dayOnly), 0.55, false, true).sufficient());
        // SOL 5 B01: Year/Month coarse boundary overlap across UTC vs local timezone offset (both orders)
        var year2026 = new EvidenceCandidate("w-y", "WEB", "Alpha", "limit", "100", "2026", 0.90, true);
        var kstMonthStart = new EvidenceCandidate("w-km", "WEB", "Alpha", "limit", "250", "2026-06-01T00:00:00+09:00", 0.90, true);
        var kstYearStart = new EvidenceCandidate("w-ky", "WEB", "Alpha", "limit", "250", "2026-01-01T00:00:00+09:00", 0.90, true);
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(jun100, kstMonthStart), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(kstMonthStart, jun100), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(year2026, kstYearStart), 0.55, false, true).sufficient());
        assertFalse(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(kstYearStart, year2026), 0.55, false, true).sufficient());
        assertTrue(AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "Alpha limit", List.of("limit"), List.of(utcInstantSameDay, laterSameDayInstant), 0.55, false, true).sufficient());
    }

    @Test
    void temporalChangeHistoryPermitsSufficiencyAndPreservesHistoryPairs() {
        var temporalChange = List.of(
                new EvidenceCandidate("w1", "WEB", "ModelX", "context_window", "128K tokens", "2026-06-01", 0.90, true),
                new EvidenceCandidate("w2", "WEB", "ModelX", "context_window", "256K tokens", "2026-11-15", 0.92, true)
        );
        SufficiencyVerdict verdict = AdaptiveGraphRagSufficiencyGate.evaluateSufficiencyAndConflicts(
                "ModelX 컨텍스트 변화", List.of("context_window"), temporalChange, 0.55, false, true);

        assertEquals(1, verdict.contradictions().size());
        assertEquals("PRESERVE_BOTH_AS_TEMPORAL_CHANGE_HISTORY", verdict.contradictions().get(0).resolutionPolicy());
        assertTrue(verdict.sufficient(), "Temporal history with covered facets resolves cleanly");
    }

    @Test
    void versionedScopedCacheEnforcesBoundAndIsolation() {
        VersionedScopedCache<String> cache = new VersionedScopedCache<>("v10");
        for (int i = 0; i < 600; i++) {
            ScopedRetrievalCacheKey key = new ScopedRetrievalCacheKey(
                    "user-" + i, "sess-" + i, "graph-a", "v10", "web=AUTO", GraphSearchMode.LOCAL_ENTITY_GRAPH, "q-" + i);
            cache.put(key, "val-" + i);
        }
        ScopedRetrievalCacheKey latest = new ScopedRetrievalCacheKey(
                "user-599", "sess-599", "graph-a", "v10", "web=AUTO", GraphSearchMode.LOCAL_ENTITY_GRAPH, "q-599");
        assertEquals("val-599", cache.getIfValid(latest).orElse(null));
        Object store = ReflectionTestUtils.getField(cache, "store");
        assertTrue(((Map<?, ?>) store).size() <= 512, "VersionedScopedCache must remain bounded <= 512 entries");
    }

    @Test
    void chatWorkflowSufficiencyGateVetoesContradictoryStructuredPassagesAndRespectsConstraints() {
        List<Content> conflictingDocs = List.of(
                Content.from(TextSegment.from("Alpha has limit 100", Metadata.from(Map.of(
                        "url", "https://example.org/a",
                        "source", "WEB",
                        "kb_entity", "Alpha",
                        "attributeKey", "limit",
                        "claimValue", "100",
                        "asOfDate", "2026-12-01")))),
                Content.from(TextSegment.from("Alpha has limit 200", Metadata.from(Map.of(
                        "url", "https://example.org/b",
                        "source", "WEB",
                        "kb_entity", "Alpha",
                        "attributeKey", "limit",
                        "claimValue", "200",
                        "asOfDate", "2026-12-01"))))
        );

        Boolean sufficient = ReflectionTestUtils.invokeMethod(
                ChatWorkflow.class, "sufficientDynamicEvidence", "Alpha limit?", conflictingDocs);
        assertNotNull(sufficient);
        assertFalse(sufficient, "Workflow sufficiency gate must reject unresolved conflict");
        assertEquals(Boolean.TRUE, TraceStore.get("rag.sufficiencyGate.invoked"));
        assertEquals(1, TraceStore.get("rag.sufficiencyGate.contradictions"));

        // Counterexample: NO-SEARCH query blocks web searches and never forces unnecessary retrieval
        ConstraintRoutingResolver resolver = new ConstraintRoutingResolver();
        var noSearch = resolver.resolveForPublicChat("검색하지 말고 그냥 대답해 줘", SearchMode.OFF);
        assertEquals(RoutingConstraintDecision.TriConstraint.FORBIDDEN, noSearch.webSearchConstraint());
        assertEquals(GraphSearchMode.NONE, AdaptiveGraphRagSufficiencyGate.selectMode(noSearch, "검색하지 말고 그냥 대답해 줘"));

        SearchDecisionService decisionService = new SearchDecisionService();
        String[] queries = {
                "안녕하세요",
                "Spring Boot 3.4 최신 릴리스 변경사항 웹 검색해 줘",
                "검색하지 말고 이 내용만 한 줄로 요약해 줘",
                "GraphRAG와 Vector 검색 차이점 비교해 줘"
        };
        int searchesTriggered = 0;
        for (String q : queries) {
            SearchMode mode = q.contains("검색하지 말고") ? SearchMode.OFF : SearchMode.AUTO;
            var d = decisionService.decideForPublicChatSurface(q, mode, 5);
            if (d.shouldSearch()) searchesTriggered++;
        }
        assertEquals(2, searchesTriggered, "Simple greeting and OFF constraint must trigger 0 searches while fresh/comparison queries trigger 2");

        TurnSearchDeduplicator dedup = new TurnSearchDeduplicator();
        assertTrue(dedup.tryAcquire("vector", "Alpha limit", "u1|s1|v1"));
        assertFalse(dedup.tryAcquire("vector", " alpha   limit ", "u1|s1|v1"));
    }
}
