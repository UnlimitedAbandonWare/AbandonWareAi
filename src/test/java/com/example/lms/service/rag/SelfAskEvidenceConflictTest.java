package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.energy.ContradictionScorer;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class SelfAskEvidenceConflictTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void definitionSearchNeedsAnAttributableSubjectMatchRatherThanJustAnExplanationCue() {
        String question = "광합성의 원리를 쉽게 설명해줘";
        var unrelated = passage("wrong", "증기기관의 원리를 쉽게 설명해줘. 수증기가 피스톤을 밀어낸다.");
        var relevant = passage("biology", "광합성은 빛 에너지를 화학 에너지로 바꾸는 과정이다.");
        assertTrue(SelfAskSearchBudget.needsExpansion(question, List.of()));
        assertTrue(SelfAskSearchBudget.needsExpansion(question, List.of(unrelated)));
        assertTrue(SelfAskSearchBudget.needsExpansion(question, List.of(Content.from("광합성은 빛을 이용한다."))));
        assertFalse(SelfAskSearchBudget.needsExpansion(question, List.of(unrelated, relevant)));
        assertTrue(SelfAskSearchBudget.needsExpansion("What is memoization?", List.of(
                passage("other", "What is a cache?"))));
        assertFalse(SelfAskSearchBudget.needsExpansion("What is memoization?", List.of(
                passage("cs", "Memoization caches previous function results."))));
        assertFalse(SelfAskSearchBudget.needsExpansion("안녕하세요", List.of()));
    }

    @Test
    void explanationBoilerplateAloneCannotSatisfyDefinitionCoverage() {
        var unrelated = passage("unrelated", "How does a pump work? The mechanism of a pump. 펌프의 작동 원리.");
        for (String question : List.of("Explain the mechanism of memoization",
                "How does memoization work?", "광합성의 작동 원리")) {
            assertTrue(SelfAskSearchBudget.needsExpansion(question, List.of(unrelated)), question);
        }
        assertFalse(SelfAskSearchBudget.needsExpansion("외부 검색 없이 광합성의 원리를 알려줘", List.of()));
    }

    @Test
    void comparableCitationsWithAConflictingValueKeepTheExistingSearchGapOpen() {
        String query = "What is the official QuartzRelay threshold?";
        var manual = passage("manual", "QuartzRelay threshold is 14 units.");
        var updated = passage("notice", "QuartzRelay threshold is 27 units.");
        var confirmed = passage("confirmation", "QuartzRelay threshold is 14 units.");
        var scorer = new ContradictionScorer();

        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, updated)));
        assertTrue(SelfAskSearchBudget.needsExpansion(query, List.of(manual, confirmed, updated), scorer::scoreLocalOnly));
        assertEquals(Boolean.TRUE, TraceStore.get("selfAsk.conflict.possible"));
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, confirmed), scorer::scoreLocalOnly));
        assertEquals(Boolean.FALSE, TraceStore.get("selfAsk.conflict.possible"));
    }

    @Test
    void unrelatedAndSameCitationPassagesDoNotTriggerAdditionalComparisons() {
        String query = "What is the official QuartzRelay threshold?";
        var manual = passage("manual", "QuartzRelay threshold is 14 units.");
        var duplicateOrigin = passage("manual", "QuartzRelay threshold is 27 units.");
        var unrelated = passage("news", "CopperBeacon restart occurred last Monday.");
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, duplicateOrigin, unrelated),
                (left, right) -> fail("No independent comparable evidence was available")));
        assertEquals(0, TraceStore.get("selfAsk.conflict.comparedPairs"));
        assertFalse(SelfAskSearchBudget.needsExpansion("Hello", List.of(), (left, right) -> fail()));
    }

    private static Content passage(String path, String text) {
        return Content.from(TextSegment.from(text,
                Metadata.from(Map.of("url", "https://synthetic-evidence.go.kr/" + path))));
    }
}
