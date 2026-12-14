package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.AbstractList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BiFunction;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatRerankStepTest {
    private final List<Content> documents = List.of(
            Content.from("first"), Content.from("second"), Content.from("third"),
            Content.from("fourth"), Content.from("fifth"));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void comparisonRecoversDirectOperandPassageBeyondEncoderCapWithoutGrowingBudget() {
        var first = Content.from("ArrayDeque stores elements in a resizable array.");
        var noise = Content.from("A queue can hold pending jobs.");
        var other = Content.from("A list is a sequence.");
        var second = Content.from("LinkedList links neighbouring nodes in both directions.");
        var fused = List.of(first, noise, other, second);
        var result = ChatRerankStep.run("ArrayDeque vs LinkedList", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of("rerank.ce.topK", 3)), signals(false), null, Map.of(),
                (backend, onnx) -> (query, candidates, keep) -> {
                    assertEquals(fused.subList(0, 3), candidates);
                    assertEquals(2, keep);
                    return List.of(first, noise);
                });
        assertEquals(List.of(first, second), result.topDocs());
        assertEquals(1, TraceStore.get("rerank.comparisonAnchorRescued"));
    }

    @Test
    void preservesSingleRelevantLocatorAtPrefuseBoundary() {
        String question = "What torque is specified for the calibration rotor clamp?";
        String locator = "https://docs.example.org/service/rotor-clamp";
        var direct = titledWebDoc("Rotor clamp service instructions", locator,
                "The calibration rotor clamp must be tightened to 18 newton metres.");
        var first = Content.from("The service inventory arrived yesterday.");
        var second = Content.from("The archive contains older equipment photographs.");
        var third = Content.from("The operations team publishes a weekly newsletter.");
        var withinCap = List.of(first, second, direct, third);
        var belowCap = List.of(first, second, third, direct);
        var knobs = RerankKnobResolver.resolve(Map.of("rerank.topK", 2, "rerank.ce.topK", 3));
        var calls = new AtomicInteger();
        BiFunction<String, Boolean, CrossEncoderReranker> encoder = (backend, onnx) -> (query, candidates, keep) -> {
            calls.incrementAndGet();
            assertEquals(3, candidates.size(), "encoder candidate budget");
            assertEquals(2, keep, "encoder output budget");
            return candidates.contains(direct) ? List.of(direct, candidates.get(0)) : candidates.subList(0, keep);
        };

        var control = ChatRerankStep.run(question, withinCap, true, false, 2, knobs, signals(false), null,
                Map.of(), encoder);
        assertEquals(1, calls.get(), "control encoder calls");
        assertEquals(direct, control.topDocs().get(0));

        var result = ChatRerankStep.run(question, belowCap, true, false, 2, knobs, signals(false), null,
                Map.of(), encoder);
        assertEquals(2, calls.get(), "one more encoder call for the same candidates");
        assertEquals(control.keepN(), result.keepN());
        assertEquals(2, result.topDocs().size());
        assertEquals(List.of(locator), result.topDocs().stream().filter(direct::equals)
                .map(doc -> doc.textSegment().metadata().getString("url")).toList(),
                "the only direct locator was present at prefuse ingress and must reach the reranked top K");
    }

    @Test
    void locatorAliasesReserveOnlyOneCandidateSlot() {
        String query = "calibration rotor clamp";
        var first = Content.from("The service inventory arrived yesterday.");
        var second = Content.from("The archive holds older equipment photographs.");
        var third = Content.from("The operations team publishes a weekly newsletter.");
        var direct = titledWebDoc("Rotor clamp torque", "https://docs.example.org/service/rotor-clamp",
                "The calibration rotor clamp requires 18 newton metres.");
        var alias = titledWebDoc("Rotor clamp tightening", "http://www.docs.example.org/service/rotor-clamp/?ref=archive#torque",
                "Lubricate the calibration rotor clamp before tightening.");
        var chunk = titledWebDoc("Rotor clamp tools", "https://docs.example.org/service/rotor-clamp#tools",
                "The calibration rotor clamp is removed with a socket wrench.");

        assertEncoderCandidates(query, List.of(first, second, third, direct, alias, chunk),
                List.of(first, second, direct));
        assertEncoderCandidates(query, List.of(first, direct, second, alias, chunk),
                List.of(first, direct, second));
    }

    @Test
    void anExtraRelevantLocatorDoesNotEvictTheProtectedCandidates() {
        String query = "aurora burst damage";
        var first = titledWebDoc("aurora burst damage", "https://example.org/aurora/spec-a", query);
        var second = titledWebDoc("aurora burst damage", "https://example.org/aurora/spec-b", query);
        var third = titledWebDoc("aurora burst damage", "https://example.org/aurora/spec-c", query);
        var extra = titledWebDoc("aurora burst damage", "https://example.org/aurora/spec-d", query);
        var expected = List.of(first, second, third);

        assertEncoderCandidates(query, List.of(documents.get(0), documents.get(1), documents.get(2),
                first, second, third), expected);
        assertEncoderCandidates(query, List.of(documents.get(0), documents.get(1), documents.get(2),
                first, second, third, extra), expected);
    }

    @Test
    void genericBigramDoesNotPromoteAnUnrelatedEntity() {
        var first = Content.from("The retailer sells several audio devices.");
        var second = Content.from("The store inventory includes wireless adapters.");
        var aurora = titledWebDoc("Aurora wireless audio runtime specification",
                "https://example.org/aurora/runtime", "Aurora plays for up to 28 hours on a full charge.");
        var vega = titledWebDoc("Vega headset battery manual", "https://example.org/vega/headset-battery",
                "The Vega headset battery holds 600 mAh.");
        var vegaCapacity = titledWebDoc("Vega headset battery capacity manual",
                "https://example.org/vega/headset-battery-capacity",
                "The Vega headset battery capacity holds 600 mAh.");
        var fused = List.of(first, second, aurora, vega);
        var fusedCapacity = List.of(first, second, aurora, vegaCapacity);

        assertEncoderCandidates("Aurora headset battery capacity", fused, fused.subList(0, 3));
        assertEncoderCandidates("aurora headset battery", fused, fused.subList(0, 3));
        assertEncoderCandidates("aurora headset battery capacity", fusedCapacity, fusedCapacity.subList(0, 3));
        assertEncoderCandidates("what is the capacity of aurora headset battery?",
                fusedCapacity, fusedCapacity.subList(0, 3));
    }

    @Test
    void namedAnchorCanUseTitleOrUrlAndNonAdjacentTopicWords() {
        var direct = titledWebDoc("Aurora runtime specification", "https://example.org/aurora/runtime",
                "The battery in this wireless headset has a 600 mAh rating.");
        var fused = List.of(documents.get(0), documents.get(1), documents.get(2), direct);

        assertEncoderCandidates("Aurora headset battery capacity", fused, List.of(fused.get(0), fused.get(1), direct));
    }

    @Test
    void expiredBudgetKeepsTheOriginalCandidatePrefix() {
        var direct = titledWebDoc("Rotor clamp torque", "https://example.org/rotor-clamp",
                "The calibration rotor clamp requires 18 newton metres.");
        var fused = List.of(documents.get(0), documents.get(1), documents.get(2), direct);
        TimeBudgetContext.set(TimeBudget.exhausted());
        try {
            assertEncoderCandidates("calibration rotor clamp", fused, fused.subList(0, 3));
        } finally {
            TimeBudgetContext.clear();
        }
    }

    @Test
    void expiryDuringLocatorScanDiscardsTentativePromotions() {
        var direct = titledWebDoc("Rotor clamp torque", "https://example.org/rotor-clamp",
                "The calibration rotor clamp requires 18 newton metres.");
        var ranked = List.of(documents.get(0), documents.get(1), documents.get(2), direct, documents.get(4));
        var fused = new AbstractList<Content>() {
            @Override
            public Content get(int index) {
                if (index == 4) {
                    TimeBudgetContext.set(TimeBudget.exhausted());
                }
                return ranked.get(index);
            }

            @Override
            public int size() {
                return ranked.size();
            }
        };

        try {
            assertEncoderCandidates("calibration rotor clamp", fused, ranked.subList(0, 3));
        } finally {
            TimeBudgetContext.clear();
        }
    }

    @Test
    void interruptedScanKeepsThePrefixAndInterruptFlag() {
        var direct = titledWebDoc("Rotor clamp torque", "https://example.org/rotor-clamp",
                "The calibration rotor clamp requires 18 newton metres.");
        var fused = List.of(documents.get(0), documents.get(1), documents.get(2), direct);
        Thread.currentThread().interrupt();
        try {
            assertEncoderCandidates("calibration rotor clamp", fused, fused.subList(0, 3));
            assertTrue(Thread.currentThread().isInterrupted());
        } finally {
            Thread.interrupted();
        }
    }

    private static void assertEncoderCandidates(String query, List<Content> fused, List<Content> expected) {
        var calls = new AtomicInteger();
        var knobs = RerankKnobResolver.resolve(Map.of("rerank.topK", 2, "rerank.ce.topK", 3));
        ChatRerankStep.run(query, fused, true, false, 2, knobs, signals(false), null, Map.of(),
                (backend, onnx) -> (question, candidates, keep) -> {
                    calls.incrementAndGet();
                    assertEquals(expected, candidates);
                    return candidates.subList(0, keep);
                }, false);
        assertEquals(1, calls.get());
    }

    @Test
    void plannedLimitIsClampedInCompressionAndCandidateLimitKeepsEnoughDocuments() {
        var result = ChatRerankStep.run("query", documents, true, false, 4,
                RerankKnobResolver.resolve(Map.of("rerank.topK", 5, "rerank.ce.topK", 1, "rerank.backend", "noop")),
                signals(true), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    assertEquals("noop", backend);
                    assertEquals(3, keep);
                    assertEquals(documents.subList(0, 3), candidates);
                    return List.of(candidates.get(2));
                });

        assertEquals(3, result.keepN());
        assertEquals(List.of(documents.get(2)), result.topDocs());
    }

    @Test
    void reusedWebEvidenceKeepsInputOrderAndSkipsReranker() {
        var result = ChatRerankStep.run("query", documents, true, true, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> fail("Prior web evidence must bypass the reranker"));

        assertEquals(documents.subList(0, 2), result.topDocs());
        assertEquals("skipped_by_plate", TraceStore.get("rerank"));
    }

    @Test
    void explicitPlanDisableOverridesAnEnabledStageHint() {
        var hints = OrchestrationHints.builder().enableCrossEncoder(true).build();
        var knobs = RerankKnobResolver.resolve(Map.of("rerank.crossEncoder.enabled", false));
        var result = ChatRerankStep.run("query", documents, true, false, 2,
                knobs, signals(false), hints, Map.of(),
                (backend, onnx) -> fail("explicit disable must bypass the reranker"));

        assertEquals(documents.subList(0, 2), result.topDocs());
        assertEquals("skipped_by_plan", TraceStore.get("rerank"));
    }

    @Test
    void emptyAndFailedRerankBothRetainOriginalCandidatesInOrder() {
        var knobs = RerankKnobResolver.resolve(Map.of());
        var empty = ChatRerankStep.run("query", documents, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> List.of());
        assertEquals(documents.subList(0, 2), empty.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));

        TraceStore.clear();
        var failed = ChatRerankStep.run("query", documents, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    throw new IllegalStateException("synthetic");
                });
        assertEquals(documents.subList(0, 2), failed.topDocs());
        assertEquals("exception", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void unqualifiedNameQueryPreservesTitledWebIdentityThroughEmptyAndFailedRerank() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);
        var knobs = RerankKnobResolver.resolve(Map.of());

        var empty = ChatRerankStep.run("Rovexa 뭐야", fused, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> List.of());
        assertEquals(List.of(noiseA, rovexa), empty.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));

        TraceStore.clear();
        var failed = ChatRerankStep.run("Rovexa 뭐야", fused, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    throw new IllegalStateException("synthetic");
                });
        assertEquals(List.of(noiseA, rovexa), failed.topDocs());
        assertEquals("exception", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void scopedMultiwordQueryKeepsOriginalOrderWithoutIdentityPromotion() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);

        var result = ChatRerankStep.run("포럼에서 Rovexa 뭐야", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> (query, candidates, keep) -> List.of());

        assertEquals(List.of(noiseA, noiseB), result.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void reusedWebEvidenceKeepsOriginalOrderWithoutIdentityPromotion() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);

        var result = ChatRerankStep.run("Rovexa 뭐야", fused, true, true, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> fail("Prior web evidence must bypass the reranker"));

        assertEquals(List.of(noiseA, noiseB), result.topDocs());
        assertEquals("skipped_by_plate", TraceStore.get("rerank"));
    }

    private static Content titledWebDoc(String title, String url, String body) {
        return Content.from(TextSegment.from(body, new Metadata(Map.of("title", title, "url", url))));
    }

    private static OrchestrationSignals signals(boolean compression) {
        return new OrchestrationSignals(false, false, false, false, compression, false, false,
                false, "test", false, 0.0, List.of());
    }
}
