package com.example.lms.service.chat;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.web.embedded.tomcat.TomcatServletWebServerFactory;
import org.springframework.boot.web.servlet.ServletRegistrationBean;
import org.springframework.boot.web.servlet.context.AnnotationConfigServletWebServerApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.servlet.DispatcherServlet;
import org.springframework.web.servlet.config.annotation.EnableWebMvc;
import reactor.core.Disposable;
import reactor.core.publisher.Flux;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatRunDetachedGuardTest {
    private final List<Runnable> timers = new ArrayList<>();
    private final ScheduledExecutorService scheduler = mock(ScheduledExecutorService.class);
    private final ChatRunRegistry registry = new ChatRunRegistry(scheduler);
    private final AtomicBoolean upstreamDisposed = new AtomicBoolean();

    ChatRunDetachedGuardTest() {
        registry.replayCapacity = 16;
        when(scheduler.schedule(any(Runnable.class), eq(10_000L), eq(TimeUnit.MILLISECONDS)))
                .thenAnswer(call -> {
                    timers.add(call.getArgument(0));
                    return mock(ScheduledFuture.class);
                });
    }

    @Test
    void publicChatOAuthPolicyAndTransportReceiptsStayWithTheExactRun() throws Exception {
        var chat = registry.beginOrJoin(3001L).context();
        var other = registry.beginOrJoin(3002L).context();
        String owner = "a".repeat(64);
        String requested = "chatgpt-oauth:fixture";
        chat.requireChatOAuth(owner, requested);
        try (var ignored = ChatRunExecutionContext.bind(chat);
             var stage = ChatRunExecutionContext.bindProviderTextStage("claim_judgment")) {
            assertEquals(owner, com.example.lms.llm.RequestedModelSelection.ownerHash());
            com.example.lms.llm.RequestedModelSelection.begin(requested, "b".repeat(64));
            com.example.lms.llm.RequestedModelSelection.allowOAuthApiFallback(true);
            assertEquals(owner, com.example.lms.llm.RequestedModelSelection.ownerHash());
            assertFalse(com.example.lms.llm.RequestedModelSelection.oauthApiOnly(requested));
            var transport = ChatRunExecutionContext.observeOAuthTransport();
            assertEquals(1, transport.started());
            transport.responseReceived();
            try (var expansionStage = ChatRunExecutionContext.bindProviderTextStage("answer_expansion")) {
                var expansion = ChatRunExecutionContext.observeOAuthTransport();
                assertEquals("expansion", expansion.purpose());
                assertEquals(2, expansion.started());
                expansion.responseReceived();
                assertEquals(3, expansion.started());
            }
            assertEquals("verification", ChatRunExecutionContext.observeOAuthTransport().purpose());
            org.junit.jupiter.api.Assertions.assertThrows(
                    com.example.lms.llm.gateway.LlmResponseTerminalException.class,
                    ChatRunExecutionContext::rejectNonOAuthInference);
            try (var otherRun = ChatRunExecutionContext.bind(other)) {
                assertFalse(ChatRunExecutionContext.requiresChatOAuth());
                ChatRunExecutionContext.rejectNonOAuthInference();
            }
        } finally {
            com.example.lms.search.TraceStore.clear();
        }
        var facts = chat.chatOAuthTrace();
        assertEquals(true, facts.get("chat.llm.authOnly"));
        assertEquals(3, facts.get("chat.llm.oauthTransports"));
        assertEquals(2, facts.get("chat.llm.oauthResponses"));
        assertEquals(1, facts.get("chat.llm.oauth.verification"));
        assertEquals(2, facts.get("chat.llm.oauth.expansion"));
        assertEquals(1, facts.get("chat.llm.rejectedTransports"));
        assertTrue(other.chatOAuthTrace().isEmpty());
    }

    @Test
    void keepsOnlyTheFirstStartedDraftPromptEvidenceCount() throws Exception {
        var chat = registry.beginOrJoin(3003L).context();
        chat.requireChatOAuth("a".repeat(64), "chatgpt-oauth:fixture");
        var key = "prompt.searchEvidenceRenderedCount";
        var receipt = "prompt.answer.searchEvidenceRenderedCount";
        try (var ignored = ChatRunExecutionContext.bind(chat)) {
            try (var draft = ChatRunExecutionContext.bindProviderTextStage("chat_draft")) {
                com.example.lms.search.TraceStore.put(key, 9);
                ChatRunExecutionContext.observeOAuthTransport();
                assertNull(chat.chatOAuthTrace().get(receipt));
                com.example.lms.search.TraceStore.put(key, 3);
                var first = ChatRunExecutionContext.observeOAuthTransport();
                com.example.lms.search.TraceStore.put(key, 1);
                first.started();
                ChatRunExecutionContext.observeOAuthTransport().started();
            }
            try (var verifier = ChatRunExecutionContext.bindProviderTextStage("claim_judgment")) {
                com.example.lms.search.TraceStore.put(key, 0);
                ChatRunExecutionContext.observeOAuthTransport().started();
            }
            assertEquals(3, chat.chatOAuthTrace().get(receipt));
        } finally {
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void ownedWebEvidenceSurvivesFiveDeliveredTurnsButKeepsItsOriginalExpiry() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        var fresh = Content.from(TextSegment.from("A public passage.",
                Metadata.from(Map.of("url", "https://example.org/facts", "kind", "WEB"))));

        var first = runs.beginOrJoin(101L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        assertTrue(first.bindPersistedUserMessage(101L));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(fresh), false));
        completeEvidenceRun(runs, first, 101L, true);

        for (int turn = 2; turn <= 5; turn++) {
            clock.addAndGet(5_000L);
            var next = runs.beginOrJoin(101L).context();
            assertTrue(next.bindPersistedUserMessage(100L + turn));
            var verified = next.priorWebEvidenceSnapshot(owner);
            var passages = verified.documents();
            assertEquals(1, passages.size(), "turn " + turn);
            assertEquals(101L, verified.originUserMessageId(), "turn " + turn);
            assertEquals(fresh.textSegment(), passages.get(0).textSegment());
            assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, next.priorWebEvidenceSnapshot("b".repeat(64)));
            var altered = Content.from(TextSegment.from("Altered passage.", fresh.textSegment().metadata()));
            assertTrue(runs.stageWebEvidence(next, owner, List.of(passages.get(0), altered), true));
            completeEvidenceRun(runs, next, 101L, true);
        }
        assertTrue(runs.priorWebEvidence(runs.beginOrJoin(102L).context(), owner).isEmpty());

        clock.set(30_999L);
        var justBeforeExpiry = runs.beginOrJoin(101L).context();
        var prior = runs.priorWebEvidence(justBeforeExpiry, owner);
        assertEquals(1, prior.size());
        clock.set(31_000L);
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, justBeforeExpiry.priorWebEvidenceSnapshot(owner));
        assertTrue(runs.stageWebEvidence(justBeforeExpiry, owner, prior, true));
        completeEvidenceRun(runs, justBeforeExpiry, 101L, true);
        assertTrue(runs.priorWebEvidence(runs.beginOrJoin(101L).context(), owner).isEmpty());
    }

    @Test
    void retainsProducedRelationOnlyInTheOwnedDeliveredSnapshot() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        String url = "https://example.org/relation";
        Content retrieved = org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                ChatRelationEvidenceStep.class, "asContent",
                "The relation search passage contains a verified public document excerpt.\nURL: " + url,
                "example.org", "SUPPORT");
        var sanitized = TextSegment.from(retrieved.textSegment().text(), Metadata.from(Map.of("url", url, "kind", "WEB")));
        var graph = ChatRelationEvidenceStep.citableRelationCopy(retrieved, sanitized);
        var other = Content.from(TextSegment.from("Independent evidence.",
                Metadata.from(Map.of("url", "https://example.org/other", "kind", "WEB"))));

        var first = runs.beginOrJoin(101L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        assertTrue(first.bindPersistedUserMessage(301L));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(graph, other), false));
        completeEvidenceRun(runs, first, 101L, true);

        var next = runs.beginOrJoin(101L).context();
        var exact = runs.priorWebEvidence(next, owner);
        assertEquals(2, exact.size());
        assertTrue(ChatRelationEvidenceStep.isRetainedRelationPassage(exact.get(0)));
        assertFalse(ChatRelationEvidenceStep.isRetainedRelationPassage(exact.get(1)));
        assertNull(exact.get(0).textSegment().metadata().getString("graphPath"));
        assertTrue(next.priorWebEvidenceSnapshot("b".repeat(64)).documents().isEmpty());

        var distinctSession = runs.beginOrJoin(102L).context();
        assertTrue(runs.priorWebEvidence(distinctSession, owner).isEmpty());
        assertTrue(runs.stageWebEvidence(distinctSession, owner, List.of(exact.get(0)), false));
        completeEvidenceRun(runs, distinctSession, 102L, true);
        assertTrue(runs.priorWebEvidence(runs.beginOrJoin(102L).context(), owner).isEmpty());

        clock.set(30_999L);
        assertTrue(runs.stageWebEvidence(next, owner, exact, true));
        completeEvidenceRun(runs, next, 101L, true);
        clock.set(31_000L);
        assertTrue(runs.priorWebEvidence(runs.beginOrJoin(101L).context(), owner).isEmpty());
    }

    @Test
    void aFreshPublishedSourceSurvivesExpiryBetweenPlanningAndWorkflow() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        Content old = Content.from(TextSegment.from("Previously promoted evidence.",
                Metadata.from(Map.of("url", "https://example.org/old", "kind", "WEB"))));
        Content fresh = Content.from(TextSegment.from("Newly promoted evidence.",
                Metadata.from(Map.of("url", "https://example.org/fresh", "kind", "WEB"))));
        var first = runs.beginOrJoin(101L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        assertTrue(first.bindPersistedUserMessage(201L));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(old), false));
        completeEvidenceRun(runs, first, 101L, true);

        clock.set(30_999L);
        var next = runs.beginOrJoin(101L).context();
        assertTrue(next.bindPersistedUserMessage(202L));
        assertEquals(List.of(old.textSegment()), runs.priorWebEvidence(next, owner).stream()
                .map(Content::textSegment).toList());
        clock.set(31_000L);
        assertTrue(runs.priorWebEvidence(next, owner).isEmpty());
        var actualFreshResult = new com.example.lms.service.ChatResult("ok", "test", false,
                java.util.Set.of(), List.of(), null, null, List.of(fresh));
        assertTrue(runs.stageWebEvidence(next, owner, actualFreshResult.retainedWebEvidence(),
                actualFreshResult.reusedPriorWebEvidence()));
        completeEvidenceRun(runs, next, 101L, true);

        var following = runs.beginOrJoin(101L).context();
        var published = following.priorWebEvidenceSnapshot(owner);
        assertEquals(202L, published.originUserMessageId());
        assertEquals(List.of(fresh.textSegment()), published.documents().stream()
                .map(Content::textSegment).toList());
    }

    @Test
    void aSeparatelyVerifiedIdenticalSourceUsesTheNewQuestionAsOrigin() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        Content passage = Content.from(TextSegment.from("Same standard text.",
                Metadata.from(Map.of("url", "https://example.org/standard", "kind", "WEB",
                        "verifiedNormative", "true"))));
        var first = runs.beginOrJoin(101L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        assertTrue(first.bindPersistedUserMessage(301L));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(passage), false, true));
        completeEvidenceRun(runs, first, 101L, true);

        clock.set(10_000L);
        var next = runs.beginOrJoin(101L).context();
        assertTrue(next.bindPersistedUserMessage(302L));
        assertEquals(301L, next.priorWebEvidenceSnapshot(owner).originUserMessageId());
        assertTrue(runs.stageWebEvidence(next, owner, List.of(passage), false, true));
        completeEvidenceRun(runs, next, 101L, true);

        var following = runs.beginOrJoin(101L).context();
        assertEquals(302L, following.priorWebEvidenceSnapshot(owner).originUserMessageId());
        clock.set(31_000L);
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, following.priorWebEvidenceSnapshot(owner));
    }

    @Test
    void stagedWebEvidenceDoesNotCrossAnUndeliveredFinal() {
        var runs = new ChatRunRegistry(scheduler, () -> 1_000L, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        var first = runs.beginOrJoin(101L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        var passage = Content.from(TextSegment.from("A public passage.",
                Metadata.from(Map.of("url", "https://example.org/facts", "kind", "WEB"))));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(passage), false));
        completeEvidenceRun(runs, first, 101L, false);
        assertTrue(runs.priorWebEvidence(runs.beginOrJoin(101L).context(), owner).isEmpty());
    }

    @Test
    void sparseSupplementKeepsTheOldPassageWithoutRenewingItsDeadline() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        Content old = Content.from(TextSegment.from("Previously promoted evidence.",
                Metadata.from(Map.of("url", "https://example.org/first", "kind", "WEB"))));
        Content fresh = Content.from(TextSegment.from("Independently promoted supplemental evidence.",
                Metadata.from(Map.of("url", "https://example.org/second", "kind", "WEB"))));

        var first = runs.beginOrJoin(102L).context();
        runs.priorWebEvidence(first, owner);
        assertTrue(runs.stageWebEvidence(first, owner, List.of(old), false));
        completeEvidenceRun(runs, first, 102L, true);

        clock.addAndGet(10_000);
        var second = runs.beginOrJoin(102L).context();
        assertEquals(1, runs.priorWebEvidence(second, owner).size());
        assertTrue(runs.stageWebEvidence(second, owner, List.of(old, fresh), false));
        completeEvidenceRun(runs, second, 102L, true);

        var third = runs.beginOrJoin(102L).context();
        assertEquals(2, runs.priorWebEvidence(third, owner).size());
        clock.addAndGet(20_001);
        assertTrue(runs.priorWebEvidence(third, owner).isEmpty());
    }

    private static void completeEvidenceRun(ChatRunRegistry runs, ChatRunExecutionContext context,
            Long sessionId, boolean acknowledgeDelivery) {
        assertTrue(context.markGenerationSucceeded());
        assertTrue(runs.tryBeginTranscriptCommit(context));
        assertTrue(context.markPersisted());
        assertTrue(context.recordFinalEmit("ok", false));
        if (acknowledgeDelivery) {
            assertTrue(runs.acknowledgeFinalDeliveryExact(sessionId, context.runId()));
        }
        assertTrue(runs.markDone(context));
    }

    @Test
    void anExactVerifiedOfficialPairKeepsItsOriginThroughReuse() {
        var clock = new AtomicLong(1_000L);
        var runs = new ChatRunRegistry(scheduler, clock::get, false);
        runs.replayCapacity = 16;
        runs.ttlSeconds = 30;
        String owner = "a".repeat(64);
        var firstSource = officialPassage("first");
        var secondSource = officialPassage("second");
        var first = runs.beginOrJoin(103L).context();
        assertTrue(runs.priorWebEvidence(first, owner).isEmpty());
        assertTrue(first.bindPersistedUserMessage(401L));
        assertTrue(runs.stageWebEvidence(first, owner, List.of(firstSource, secondSource), false));
        completeEvidenceRun(runs, first, 103L, true);

        clock.set(10_000L);
        var recap = runs.beginOrJoin(103L).context();
        assertTrue(recap.bindPersistedUserMessage(402L));
        var retained = recap.priorWebEvidenceSnapshot(owner);
        assertEquals(2, retained.documents().size());
        assertEquals(401L, retained.originUserMessageId());
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, recap.priorWebEvidenceSnapshot("b".repeat(64)));
        assertTrue(runs.stageWebEvidence(recap, owner, List.of(secondSource, firstSource), true));
        completeEvidenceRun(runs, recap, 103L, true);

        var compare = runs.beginOrJoin(103L).context();
        assertEquals(401L, compare.priorWebEvidenceSnapshot(owner).originUserMessageId());
        clock.set(31_000L);
        assertEquals(ChatRunRegistry.PriorWebEvidence.EMPTY, compare.priorWebEvidenceSnapshot(owner));
    }

    private static Content officialPassage(String path) {
        return Content.from(TextSegment.from("Official excerpt for " + path,
                Metadata.from(Map.of("url", "https://example.org/" + path, "kind", "WEB", "verifiedOfficial", "true"))));
    }

    @Test
    void appliesTenSecondGraceAfterLastDisconnect() {
        var run = begin();
        var first = attach(run);
        var last = attach(run);
        first.disconnect();
        assertTrue(timers.isEmpty());
        last.disconnect();
        assertEquals(1, timers.size());
        assertFalse(upstreamDisposed.get());
        timers.get(0).run();
        assertTrue(upstreamDisposed.get());
    }

    @Test
    void reconnectFencesOldTimerEvenAfterSecondDisconnect() {
        var run = begin();
        attach(run).disconnect();
        var reconnected = attach(run);
        assertEquals(1, timers.size());
        timers.get(0).run();
        assertFalse(upstreamDisposed.get());

        reconnected.disconnect();
        assertEquals(2, timers.size());
        timers.get(0).run();
        assertFalse(upstreamDisposed.get());
        timers.get(1).run();
        assertTrue(upstreamDisposed.get());
    }

    @Test
    void finalAlreadyEmittedRemainsAvailableForReplay() {
        var run = begin();
        attach(run).disconnect();
        assertEquals(1, timers.size());
        assertTrue(registry.recordFinalEmit(run, "ok", true));
        timers.get(0).run();
        assertFalse(upstreamDisposed.get());
    }

    @Test
    void detachedGuardYieldsWhileClaimedFinalEventIsBeingEmitted() {
        var run = begin();
        attach(run).disconnect();
        assertTrue(registry.claimTerminalEvent(run, "delivery_pending"));

        timers.get(0).run();

        assertFalse(upstreamDisposed.get());
        assertTrue(registry.recordFinalEmit(run, "ok", true));
    }

    @Test
    void disconnectBeforeAsyncBindStillArmsGuard() {
        var run = begin();
        var client = registry.interactiveClient();
        client.disconnect();
        client.bind(run);
        assertEquals(1, timers.size());
        timers.get(0).run();
        assertTrue(upstreamDisposed.get());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void detachAndExplicitStopCancelAnActiveProviderHttpConnection(boolean explicitStop) throws Exception {
        assertProviderConnectionCancelled(explicitStop, false);
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void detachAndExplicitStopCancelBeforeProviderResponseHeaders(boolean explicitStop) throws Exception {
        assertProviderConnectionCancelled(explicitStop, true);
    }

    private static void assertProviderConnectionCancelled(boolean explicitStop, boolean holdResponseHeaders) throws Exception {
        var requestObserved = new java.util.concurrent.CountDownLatch(1);
        var peerClosed = new java.util.concurrent.CountDownLatch(1);
        var requests = new java.util.concurrent.atomic.AtomicInteger();
        var provider = reactor.netty.http.server.HttpServer.create().host("127.0.0.1").port(0)
                .route(routes -> routes.post("/v1/responses", (request, response) -> {
                    requests.incrementAndGet();
                    request.withConnection(connection ->
                            connection.channel().closeFuture().addListener(done -> peerClosed.countDown()));
                    return request.receive().then(reactor.core.publisher.Mono.defer(() -> {
                        requestObserved.countDown();
                        if (holdResponseHeaders) return reactor.core.publisher.Mono.<Void>never();
                        return response.header("Content-Type", "text/event-stream")
                                .sendString(reactor.core.publisher.Flux.interval(java.time.Duration.ofMillis(100))
                                        .map(tick -> ": fixture heartbeat\n\n")).then();
                    }));
                })).bindNow();
        var guardExecutor = java.util.concurrent.Executors.newSingleThreadScheduledExecutor();
        var caller = java.util.concurrent.Executors.newSingleThreadExecutor();
        try {
            var liveRegistry = new ChatRunRegistry(guardExecutor);
            liveRegistry.replayCapacity = 16;
            liveRegistry.detachedGuardMillis = 50;
            var run = liveRegistry.beginOrJoin(88L).context();
            var client = liveRegistry.interactiveClient();
            client.bind(run);
            var model = new ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel(
                    "http://127.0.0.1:" + provider.port() + "/v1", "fixture-model",
                    30_000, () -> "loopback-fixture-bearer-only");
            var worker = caller.submit(() -> {
                try (var ignored = ChatRunExecutionContext.bind(run)) {
                    model.chat(List.of(dev.langchain4j.data.message.UserMessage.from("loopback fixture")));
                    return false;
                } catch (RuntimeException interrupted) {
                    return run.isCancellationRequested();
                }
            });
            assertTrue(requestObserved.await(8, TimeUnit.SECONDS), "provider received no request");
            if (explicitStop) {
                assertTrue(liveRegistry.cancelExact(88L, run.clientToken()));
                var stopped = liveRegistry.describeExact(88L, run.clientToken()).orElseThrow();
                assertEquals(ChatRunRegistry.Status.CANCELLED, stopped.status());
                assertEquals(0, stopped.outcome().persistenceCount());
                assertEquals(1, stopped.outcome().terminalEventCount());
            } else {
                client.disconnect();
            }
            assertTrue(worker.get(5, TimeUnit.SECONDS), "worker did not exit through run cancellation");
            assertTrue(peerClosed.await(5, TimeUnit.SECONDS), "provider-side TCP connection stayed open");
            assertEquals(1, requests.get());
        } finally {
            caller.shutdownNow();
            guardExecutor.shutdownNow();
            provider.disposeNow();
        }
    }

    @Test
    void heartbeatDetectsIdleBrowserSocketClosingOnTomcat() throws Exception {
        var disposal = new CountDownLatch(1);
        var executor = Executors.newSingleThreadScheduledExecutor();
        try (var app = new AnnotationConfigServletWebServerApplicationContext()) {
            var liveRegistry = new ChatRunRegistry(executor);
            liveRegistry.replayCapacity = 16;
            liveRegistry.detachedGuardMillis = 50;
            var run = liveRegistry.beginOrJoin(77L).context();
            assertTrue(liveRegistry.registerCancellationHandle(run, disposal::countDown));
            app.register(ServletFixtureConfiguration.class);
            app.registerBean(ServletFixture.class, () -> new ServletFixture(liveRegistry, run));
            app.refresh();

            try (var browser = new Socket(InetAddress.getLoopbackAddress(), app.getWebServer().getPort())) {
                browser.setSoTimeout(5_000);
                browser.setSoLinger(true, 0);
                browser.getOutputStream().write(("GET /sse HTTP/1.1\r\nHost: localhost\r\n"
                        + "Accept: text/event-stream\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
                var receiver = new BufferedReader(new InputStreamReader(browser.getInputStream(), StandardCharsets.US_ASCII));
                String line;
                do {
                    line = receiver.readLine();
                } while (line != null && !line.contains("keepalive"));
                assertTrue(line != null, "Tomcat did not flush the idle SSE keepalive");
            }
            assertTrue(disposal.await(5, TimeUnit.SECONDS), "socket reset never reached the run cancellation handle");
        } finally {
            executor.shutdownNow();
        }
    }

    @Configuration(proxyBeanMethods = false)
    @EnableWebMvc
    static class ServletFixtureConfiguration {
        @Bean
        TomcatServletWebServerFactory servletServerFactory() {
            var factory = new TomcatServletWebServerFactory(0);
            factory.setAddress(InetAddress.getLoopbackAddress());
            return factory;
        }

        @Bean
        ServletRegistrationBean<DispatcherServlet> dispatcher(WebApplicationContext context) {
            var dispatcher = new ServletRegistrationBean<>(new DispatcherServlet(context), "/");
            dispatcher.setAsyncSupported(true);
            return dispatcher;
        }
    }

    @RestController
    record ServletFixture(ChatRunRegistry registry, ChatRunExecutionContext run) {
        @GetMapping(path = "/sse", produces = "text/event-stream")
        public Flux<ServerSentEvent<ChatStreamEvent>> stream() {
            return registry.attachInteractiveExact(77L, run.clientToken()).orElseThrow();
        }
    }

    private ChatRunExecutionContext begin() {
        var run = registry.beginOrJoin(42L).context();
        Disposable transport = () -> upstreamDisposed.set(true);
        assertTrue(registry.registerCancellationHandle(run, transport));
        return run;
    }

    private ChatRunRegistry.InteractiveClient attach(ChatRunExecutionContext run) {
        var client = registry.interactiveClient();
        client.bind(run);
        return client;
    }
}
