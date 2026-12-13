package com.example.lms.service.rag.graph.reasoning;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatRelationEvidenceStepTest {
    private static final String HOST = "supabase.com";
    private static final String URL = "https://supabase.com/docs/guides/auth";

    @AfterEach
    void clearTrace() { TraceStore.clear(); }

    @Test
    void outgoingPlanUsesKnownOfficialTopicsWithoutSendingPathParametersOrCitationText() {
        var privateSource = citation("W1", "https://supabase.com.private.example/docs/auth");
        var publicSource = citation("W2", URL + "/private-identifier?key=private-value");
        var queries = ChatRelationEvidenceStep.queries(List.of(privateSource, publicSource), List.of(HOST));
        assertThat(queries.host()).isEqualTo(HOST);
        assertThat(queries.support()).isEqualTo("site:supabase.com auth design rationale requirements");
        assertThat(queries.refute()).isEqualTo("site:supabase.com auth limitations exceptions known issues");
        assertThat(ChatRelationEvidenceStep.queries(List.of(privateSource), List.of(HOST))).isNull();
    }

    @Test
    void alignedSourceIdentityRejectsRedirectLookalikesAndRemovesRepeatedResults() {
        String text = "A representative passage with enough text to be checked as an evidence candidate.";
        Content first = ChatRelationEvidenceStep.asContent(text + "\nURL: " + URL + "/", HOST);
        Content duplicate = ChatRelationEvidenceStep.asContent(text + " version B\nURL: " + URL, HOST);
        assertThat(first).isNotNull();
        assertThat(first.textSegment().metadata().getString("url")).isEqualTo(URL + "/");
        assertThat(ChatRelationEvidenceStep.asContent(text + "\nURL: https://supabase.com@other.example/auth", HOST)).isNull();
        assertThat(ChatRelationEvidenceStep.asContent(text + "\nURL: https://supabase.com.other.example/auth", HOST)).isNull();
        assertThat(ChatRelationEvidenceStep.asContent(text + "\nURL: " + URL + "?version=2025", HOST)).isNull();
        assertThat(ChatRelationEvidenceStep.asContent(text + "\nURL: " + URL + "#exact-claim", HOST)).isNull();
        assertThat(ChatRelationEvidenceStep.merge(List.of(first), List.of(duplicate))).containsExactly(first);
    }

    @Test
    void mergeRetainsOpposingInterpretationsWithoutDuplicatingEachLane() {
        String text = "The same specimen provides evidence for a limitation.";
        var support = Content.from(dev.langchain4j.data.segment.TextSegment.from(text,
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", URL, "relation_direction", "SUPPORT"))));
        var refute = Content.from(dev.langchain4j.data.segment.TextSegment.from(text,
                dev.langchain4j.data.document.Metadata.from(java.util.Map.of("url", URL, "relation_direction", "REFUTE"))));
        assertThat(ChatRelationEvidenceStep.merge(List.of(support), List.of(support, refute, refute)))
                .containsExactly(support, refute);
        assertThat(ChatRelationEvidenceStep.merge(List.of(refute), List.of(support, refute)))
                .containsExactly(refute, support);
    }

    @Test
    void sharedEnvelopeAdmitsOnlyOneDistinctPairAndHonorsStrike() {
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertThat(budget.tryQuery("original")).isTrue();
        assertThat(budget.tryRelationPair("original", "negation")).isFalse();
        assertThat(budget.tryRelationPair("positive", "negative")).isTrue();
        assertThat(budget.tryRelationPair("other", "another")).isFalse();
        assertThat(budget.tryQuery("fourth")).isFalse();
        var strike = SelfAskSearchBudget.beginRequest(ExecutionMode.STRIKE);
        assertThat(strike.tryRelationPair("positive", "negative")).isFalse();
    }

    @Test
    void executesTwoDirectionsConcurrentlyWhileKeepingInitialRetrievalTrace() {
        var exec = new ContextAwareExecutorService(Executors.newFixedThreadPool(2));
        try {
            String question = "Explain the causal relationship documented by Supabase.";
            var brave = mock(BraveSearchService.class);
            var attribution = mock(RagEvidenceAttributionService.class);
            var originals = List.of(Content.from("Original passage"), Content.from("Second original passage"));
            var citations = List.of(citation("W1", URL), citation("W2", URL + "/passwords"));
            when(attribution.priorTurnCitableEvidence(question, originals)).thenReturn(citations);
            when(attribution.relationPassages(citations, originals, List.of(), List.of())).thenReturn(List.of(
                    new RelationPassage(citations.get(0), "One client maintains authorization cookies."),
                    new RelationPassage(citations.get(1), "Independent database policies select permitted rows.")));
            var bothDispatched = new CountDownLatch(2);
            when(brave.isEnabled()).thenReturn(true);
            when(brave.searchWithMeta(anyString(), anyInt())).thenAnswer(call -> {
                String query = call.getArgument(0);
                assertThat(TraceStore.get("web.boundedRoute")).isEqualTo(true);
                assertThat(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), query)).isTrue();
                TraceStore.put("webSearch.resultState", "worker-only");
                bothDispatched.countDown();
                assertThat(bothDispatched.await(1, TimeUnit.SECONDS)).isTrue();
                String direction = query.contains("exceptions") ? "refutation" : "support";
                return BraveSearchResult.ok(List.of("A documented candidate for the " + direction
                        + " search that still requires independent citation verification.\nURL: " + URL + "/" + direction), 1);
            });
            var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            assertThat(budget.tryQuery(question)).isTrue();
            TraceStore.put("webSearch.resultState", "initial-search");
            var springDecorated = new ai.abandonware.nova.boot.exec.CancelShieldExecutorService(exec, "searchIoExecutor");
            var step = new ChatRelationEvidenceStep(brave, springDecorated, false);
            assertThat(step.expand(question, question, originals, List.of(HOST), attribution, 2_000)).hasSize(4);
            assertThat(TraceStore.get("webSearch.resultState")).isEqualTo("initial-search");
            assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(2);
            assertThat(TraceStore.get("relationReasoning.supportSearch")).isEqualTo("FOUND");
            assertThat(TraceStore.get("relationReasoning.refuteSearch")).isEqualTo("FOUND");
            var receipt = AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L);
            assertThat(AnswerExecutionTrace.decode(receipt.encode()).facts())
                    .containsEntry("relationReasoning.supportSearch", "FOUND")
                    .containsEntry("relationReasoning.refuteSearch", "FOUND")
                    .doesNotContainValue(question);
        } finally {
            exec.shutdownNow();
        }
    }

    private static RagEvidenceMetadata citation(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", "private citation title", url, null, null, null, null, null, null);
    }

    @Test
    void corroboratedExperienceHintPrefersMultiLocatorOfficialAnchorOverLoneFirstUrl() {
        var loneFirst = citation("W1", "https://supabase.com/docs/guides/storage");
        var corroboratedA = citation("W2", "https://supabase.com/docs/guides/auth/passwords");
        var corroboratedB = citation("W3", "https://supabase.com/docs/guides/auth/sessions");

        var baseline = ChatRelationEvidenceStep.queries(
                List.of(loneFirst, corroboratedA, corroboratedB), List.of(HOST));
        assertThat(baseline.support()).isEqualTo("site:supabase.com storage design rationale requirements");

        var guided = ChatRelationEvidenceStep.queries(
                List.of(loneFirst, corroboratedA, corroboratedB),
                List.of(HOST),
                 java.util.Optional.of(com.example.lms.uaw.experience.ExecutionExperienceEvaluator.StrategyHint.PREFER_CORROBORATED_RELATION_ANCHOR));
        assertThat(guided.support()).isEqualTo("site:supabase.com auth design rationale requirements");
        assertThat(TraceStore.get("uaw.experience.applied")).isEqualTo(true);
    }
}
