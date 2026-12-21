package com.example.lms.service.chat;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.codec.ServerSentEvent;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.atomic.AtomicLong;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;

class ChatRunEvidenceLinksTest {
    private static final long SESSION = 101L;
    private static final String OWNER = "a".repeat(64);
    private static final String FIRST = "https://fixture.invalid/first";
    private static final String SECOND = "https://fixture.invalid/second";
    private final AtomicLong clock = new AtomicLong(1_000L);
    private ChatRunRegistry registry;

    @BeforeEach
    void startRegistry() {
        registry = new ChatRunRegistry(mock(ScheduledExecutorService.class), clock::get, false);
        registry.replayCapacity = 16;
        registry.ttlSeconds = 30;
    }

    @AfterEach
    void stopRegistry() {
        registry.shutdown();
    }

    @ParameterizedTest(name = "{0}: {3}")
    @CsvSource({
            "S02, final, none, delivered, true",
            "S03, none, none, delivery_pending, false",
            "S04, recovery, none, recovered, false",
            "S05, final, recovery, delivered, true",
            "S06, recovery, final, delivered, true",
            "S07, final, final, delivered, true",
            "S08, ready, none, delivery_pending, false"
    })
    void priorEvidenceUsesConfirmedFinalDelivery(String scenario, String firstAck, String secondAck,
            String terminalReason, boolean reusable) {
        var evidence = List.of(official(FIRST), official(SECOND));
        var first = persist(evidence, 401L);
        emitFinal(first);
        assertTrue(registry.markDone(first));
        acknowledge(first, firstAck);
        acknowledge(first, secondAck);
        var snapshot = registry.describeExact(SESSION, first.runId()).orElseThrow().outcome();
        assertEquals(1, snapshot.terminalEventCount(), scenario);
        var next = registry.beginOrJoin(SESSION).context();
        assertTrue(next.bindPersistedUserMessage(403L));
        var previous = next.priorWebEvidenceSnapshot(OWNER);
        assertAll(() -> assertEquals(terminalReason, snapshot.terminalReason(), scenario),
                () -> assertEquals(reusable ? 2 : 0, previous.documents().size(), scenario),
                () -> assertEquals(reusable ? 401L : null, previous.originUserMessageId(), scenario));
    }

    @Test
    void stagePreservesThreeLocationsAcrossTwoAddressesAndKeepsTheOriginalExpiry() {
        var evidence = List.of(passage(FIRST, 10, 12), passage(FIRST, 80, 84), passage(SECOND, 5, 7));
        deliver(persist(evidence, 401L));
        clock.set(10_000L);
        var second = registry.beginOrJoin(SESSION).context();
        var previous = second.priorWebEvidenceSnapshot(OWNER).documents();
        assertAll(() -> assertEquals(evidence.stream().map(Content::textSegment).toList(),
                        previous.stream().map(Content::textSegment).toList()),
                () -> assertEquals(2L, previous.stream().map(RagEvidenceAttributionService::publicWebLocatorKey)
                        .distinct().count()));
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, second.priorWebEvidenceSnapshot("b".repeat(64)));
        assertTrue(second.bindPersistedUserMessage(403L));
        assertTrue(registry.stageWebEvidence(second, OWNER, previous, true));
        persistCurrent(second);
        deliver(second);
        clock.set(30_999L);
        var third = registry.beginOrJoin(SESSION).context();
        assertEquals(3, third.priorWebEvidenceSnapshot(OWNER).documents().size());
        clock.set(31_000L);
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, third.priorWebEvidenceSnapshot(OWNER));
    }

    @Test
    void failedFinalEmitAndMismatchedSessionCannotConfirmDelivery() {
        var run = persist(List.of(official(FIRST), official(SECOND)), 401L);
        assertTrue(run.claimTerminalEvent("delivery_pending"));
        assertTrue(run.recordFinalEmit("fail_non_serialized", false));
        assertTrue(registry.markDone(run));
        assertFalse(registry.acknowledgeFinalDeliveryExact(SESSION + 1, run.runId()));
        assertFalse(registry.acknowledgeFinalDeliveryExact(SESSION, run.runId()));
        assertTrue(registry.acknowledgeRecoveredDeliveryExact(SESSION, run.runId()));
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY,
                registry.beginOrJoin(SESSION).context().priorWebEvidenceSnapshot(OWNER));
    }

    @ParameterizedTest
    @CsvSource({"true, 401", "false, null"})
    void officialComparisonOriginCountsDistinctPagesIndependentlyOfRetainedPassages(
            boolean twoPages, String expectedOrigin) {
        var documents = List.of(passage(FIRST, 10, 12), passage(FIRST, 80, 84),
                passage(twoPages ? SECOND : FIRST, 100, 103));
        documents.forEach(doc -> doc.textSegment().metadata().put("verifiedOfficial", "true"));
        deliver(persist(documents, 401L));
        var previous = registry.beginOrJoin(SESSION).context().priorWebEvidenceSnapshot(OWNER);
        assertEquals(3, previous.documents().size());
        assertEquals("null".equals(expectedOrigin) ? null : Long.valueOf(expectedOrigin),
                previous.originUserMessageId());
    }

    @Test
    void synchronousHandoffRequiresCompletionAndDoesNotCreateAnSseReceipt() {
        var run = persist(List.of(official(FIRST), official(SECOND)), 401L);
        assertFalse(registry.recordSyncResponseHandoff(run));
        assertTrue(run.recordTerminalWithoutFinal("completed"));
        assertTrue(registry.recordSyncResponseHandoff(run));
        assertTrue(registry.markDone(run));
        var outcome = registry.describeExact(SESSION, run.runId()).orElseThrow().outcome();
        assertFalse(outcome.finalDeliveryAccepted());
        assertEquals(0, outcome.terminalEventCount());
        assertEquals("not_attempted", outcome.finalEmitResult());
        assertFalse(registry.acknowledgeRecoveredDeliveryExact(SESSION, run.runId()));
        assertFalse(registry.recordSyncResponseHandoff(run));
        assertEquals(401L, registry.beginOrJoin(SESSION).context().priorWebEvidenceSnapshot(OWNER)
                .originUserMessageId());
    }

    @Test
    void stagingEnforcesPassageCountAndCharacterCaps() {
        var tooLong = Content.from(TextSegment.from("x".repeat(8_001), official(FIRST).textSegment().metadata()));
        var eightThousand = Content.from(TextSegment.from("x".repeat(8_000), official(SECOND).textSegment().metadata()));
        var capped = java.util.stream.Stream.concat(java.util.stream.Stream.of(tooLong),
                IntStream.range(0, 8).mapToObj(i -> eightThousand)).toList();
        deliver(persist(capped, 401L));
        var second = registry.beginOrJoin(SESSION).context();
        assertEquals(6, second.priorWebEvidenceSnapshot(OWNER).documents().size());
        var manyLocations = IntStream.rangeClosed(1, 10).mapToObj(i -> passage(FIRST, i, i)).toList();
        assertTrue(registry.stageWebEvidence(second, OWNER, manyLocations, false));
        persistCurrent(second);
        deliver(second);
        assertEquals(8, registry.beginOrJoin(SESSION).context().priorWebEvidenceSnapshot(OWNER).documents().size());
    }

    private ChatRunExecutionContext persist(List<Content> evidence, long origin) {
        var run = registry.beginOrJoin(SESSION).context();
        assertTrue(run.priorWebEvidenceSnapshot(OWNER).documents().isEmpty());
        assertTrue(run.bindPersistedUserMessage(origin));
        assertTrue(registry.stageWebEvidence(run, OWNER, evidence, false));
        persistCurrent(run);
        return run;
    }

    private void persistCurrent(ChatRunExecutionContext run) {
        assertTrue(run.markGenerationSucceeded());
        assertTrue(run.tryBeginTranscriptCommit());
        assertTrue(run.markPersisted(402L, List.of()));
    }

    private void emitFinal(ChatRunExecutionContext run) {
        assertTrue(run.claimTerminalEvent("delivery_pending"));
        assertTrue(registry.emit(run, ServerSentEvent.builder(ChatStreamEvent.done("fixture", false, SESSION))
                .event("final").build()));
        assertTrue(run.recordFinalEmit("ok", false));
    }

    private void deliver(ChatRunExecutionContext run) {
        emitFinal(run);
        assertTrue(registry.markDone(run));
        assertTrue(registry.acknowledgeFinalDeliveryExact(SESSION, run.runId()));
    }

    private void acknowledge(ChatRunExecutionContext run, String phase) {
        boolean accepted = switch (phase) {
            case "final" -> registry.acknowledgeFinalDeliveryExact(SESSION, run.runId());
            case "recovery" -> registry.acknowledgeRecoveredDeliveryExact(SESSION, run.runId());
            case "ready" -> registry.acknowledgeExact(SESSION, run.runId());
            default -> true;
        };
        assertEquals(!"ready".equals(phase), accepted);
    }

    private static Content official(String url) {
        return Content.from(TextSegment.from("Verified fixture excerpt for " + url,
                Metadata.from(Map.of("kind", "WEB", "url", url, "verifiedOfficial", "true"))));
    }

    private static Content passage(String url, int start, int end) {
        return Content.from(TextSegment.from("Fixture excerpt at line " + start,
                Metadata.from(Map.of("kind", "WEB", "url", url, "lineStart", start, "lineEnd", end))));
    }
}
