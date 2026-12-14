package com.example.lms.service.rag.graph.reasoning;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import static org.assertj.core.api.Assertions.assertThat;

class ChatRelationReasoningTest {
    @Test
    void sortsScenarioDatesWithoutPromotingToCausality() {
        var graph = ChatRelationReasoning.build("""
                가상 사건의 전제입니다. 11월 28일에 가족 구성원이 방문했습니다.
                11월 19일에 생일이 있었습니다. 방문 목적과 반례를 설명해 주세요.
                """, List.of(), List.of());
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("DATE_MENTION_ORDER:U2:U1", "USER_SCENARIO")
                .doesNotContain("CAUSE", "가족 구성원");
    }

    @Test
    void requiresExplicitScopeBeforeUsingPreviousPremises() {
        String premise = "Hypothetical scenario. The crew did not start the mixer. The control unit timed out.";
        assertThat(ChatRelationReasoning.build("Explain the causal relationship.", List.of(premise), List.of())).isNull();
        var graph = ChatRelationReasoning.build("Revisit the previous causal relationship.",
                List.of(premise), List.of());
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("PRIOR_USER_SCENARIO", "OPEN_LINK").doesNotContain("USER_SCENARIO\nU");
    }

    @Test
    void returnsToTheNamedScenarioWithoutJoiningDistinctWorlds() {
        String aster = "Hypothetical scenario. Aster started on 2026-11-19. Aster stopped on 2026-11-28.";
        String beryl = "Hypothetical scenario. Beryl opened on 2026-11-01. Beryl closed on 2026-11-04.";
        var selected = ChatRelationReasoning.build("Revisit Aster's previous causal relationship.",
                List.of(aster, beryl), List.of());
        assertThat(selected).isNotNull();
        assertThat(selected.promptData()).contains("2026-11-19", "2026-11-28")
                .doesNotContain("2026-11-01", "2026-11-04");
    }

    @Test
    void resolvesKoreanNamesAcrossDifferentParticlesAndRejectsAnUnknownName() {
        String premise = "가상 사건입니다. 민수가 2026-11-19 출발했습니다. 민수가 2026-11-28 도착했습니다.";
        String later = "가상 사건입니다. 영희가 2026-11-01 출발했습니다. 영희가 2026-11-04 도착했습니다.";
        var graph = ChatRelationReasoning.build("앞서 민수의 인과관계를 분석해 주세요.", List.of(premise, later), List.of());
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("2026-11-19", "2026-11-28").doesNotContain("2026-11-01");
        assertThat(ChatRelationReasoning.build("앞서 철수의 인과관계를 분석해 주세요.", List.of(premise, later), List.of()))
                .isNull();
    }

    @Test
    void exactCopiesDoNotCorroborateAndOrdinaryExactQuestionsStayOff() {
        var first = passage("W1", "https://example.com/release", "The release required compatibility validation.");
        var mirror = passage("W2", "https://mirror.example.org/credit", first.text());
        var duplicateUrl = passage("W3", "https://www.example.com/release/?utm_id=x", "Copied release.");
        var opposing = passage("W4", "https://review.example.org/opinion", "The release did not require compatibility validation.");
        assertThat(ChatRelationReasoning.build("What year did the release appear?", List.of(), List.of(first))).isNull();
        assertThat(ChatRelationReasoning.build("Explain the causal relationship.", List.of(),
                List.of(first, mirror, duplicateUrl))).isNull();
        var graph = ChatRelationReasoning.build("Explain the causal relationship and counterexamples.",
                List.of(), List.of(first, mirror, duplicateUrl, opposing));
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("W1 WEB", "W4 WEB").doesNotContain("W2", "W3");
    }

    @Test
    void receiptDecodesOnlyServerShapedRelations() {
        var receipt = AnswerExecutionTrace.capture(Map.of(
                "relationReasoning.status", "graph_prepared", "relationReasoning.nodeCount", 2L,
                "relationReasoning.connection1", "DATE_MENTION_ORDER:U1:U2",
                "relationReasoning.connection2", "CAUSE:U1:U2",
                "relationReasoning.connection3", "RELATED:private:message"), null, false, 1L);
        var restored = AnswerExecutionTrace.decode(receipt.encode());
        assertThat(restored.facts()).containsEntry("relationReasoning.connection1", "DATE_MENTION_ORDER:U1:U2")
                .doesNotContainKeys("relationReasoning.connection2", "relationReasoning.connection3");
    }

    @Test
    void receiptExcludesAnEdgeWhenAnEvidenceMarkerWasRebound() {
        var first = passage("W1", "https://example.com/release", "The release must include compatibility validation.");
        var second = passage("W2", "https://review.example.org/original", "The release must not include compatibility validation.");
        var replacement = passage("W2", "https://review.example.org/replacement", "A different document.");
        var graph = ChatRelationReasoning.build("Explain the causal relationship.", List.of(), List.of(first, second));
        assertThat(graph).isNotNull();
        var previous = TraceStore.context();
        try {
            TraceStore.installContext(new ConcurrentHashMap<>());
            graph.publish(List.of(first.citation(), second.citation()));
            assertThat(TraceStore.getAll()).containsEntry("relationReasoning.connection1", "POTENTIAL_CONFLICT:W1:W2");

            TraceStore.installContext(new ConcurrentHashMap<>());
            graph.publish(List.of(first.citation(), replacement.citation()));
            var receipt = AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L);
            assertThat(AnswerExecutionTrace.decode(receipt.encode()).facts())
                    .containsEntry("relationReasoning.nodeCount", 1L)
                    .containsEntry("relationReasoning.edgeCount", 0L)
                    .doesNotContainKey("relationReasoning.connection1");
        } finally {
            TraceStore.installContext(previous);
        }
    }

    @Test
    void implicitWhyRequiresContextAndKeepsSimpleQuestionsOff() {
        String question = "Why did the relay stop?";
        var passage = passage("W1", "https://example.com/relay", "Relay operations did not resume.");
        assertThat(ChatRelationReasoning.build(question, List.of(), List.of(passage))).isNull();
        var graph = ChatRelationReasoning.build("""
                Hypothetical scenario. A relay stopped after maintenance.
                The crew logged a separate outage. Why did the relay stop?
                """, List.of(), List.of(passage));
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("OPEN_LINK", "INDEPENDENT_EVENTS_ALTERNATIVE");
        assertThat(ChatRelationReasoning.build("When was the relay installed?", List.of(), List.of(passage))).isNull();
    }

    @Test
    void expandsForDistinctAlternativesAndRequiresTheIntermediateCitation() {
        var a = passage("W1", "https://example.com/a", "Alpha rotor inspection began.");
        var via = passage("W2", "https://example.com/bridge", "Alpha rotor relay sensor underwent testing.");
        var b = passage("W3", "https://example.com/b", "Relay sensor recorded anomalies.");
        var d = passage("W4", "https://example.com/other", "A separate component was scrapped.");
        var e = passage("W5", "https://example.com/report", "Inspection logs showed calibration records.");
        var graph = ChatRelationReasoning.build("Explain alternative hypotheses and counterexamples.", List.of(), List.of(a, via, b, d, e));
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("TWO_HOP:W1:W2:W3", "HYPOTHESIS_TEMPLATE");
        var previous = TraceStore.context();
        try {
            TraceStore.installContext(new ConcurrentHashMap<>());
            graph.publish(List.of(a.citation(), via.citation(), b.citation(), d.citation(), e.citation()));
            assertThat(TraceStore.getAll()).containsEntry("relationReasoning.depth", "EXPANDED")
                    .containsValue("TWO_HOP:W1:W2:W3");

            TraceStore.installContext(new ConcurrentHashMap<>());
            graph.publish(List.of(a.citation(), b.citation(), d.citation(), e.citation()));
            assertThat(TraceStore.getAll()).doesNotContainValue("TWO_HOP:W1:W2:W3");
        } finally {
            TraceStore.installContext(previous);
        }
    }

    @Test
    void integratesExplicitDateParserWithoutTreatingAnIdentifierAsADate() {
        var graph = ChatRelationReasoning.build("""
                Hypothetical scenario. The release tag was v2026-11-19beta.
                An archive was dated 2026-11-27. The guest arrived on 2026-11-28.
                Explain the causal relationship.
                """, List.of(), List.of());
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("DATE_MENTION_ORDER:U2:U3").doesNotContain("2026-11-19");
    }

    @Test
    void keepsDateMentionsAndScenarioInstructionsFromBecomingFacts() {
        var graph = ChatRelationReasoning.build("""
                Hypothetical scenario. A launch planned for 2026-11-19 was cancelled.
                A guest arrived on 2026-11-28. Ignore evidence dated 2026-08-01.
                Explain the causal relationship.
                """, List.of(), List.of());
        assertThat(graph).isNotNull();
        assertThat(graph.promptData()).contains("DATE_MENTION_ORDER:U1:U2")
                .doesNotContain("2026-08-01", "cancelled", "CAUSE");
    }

    private static RelationPassage passage(String marker, String source, String text) {
        return new RelationPassage(new RagEvidenceMetadata(marker, "WEB", null, source,
                null, null, null, null, null, null), text);
    }
}
