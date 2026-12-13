package com.example.lms.assist;

import com.example.lms.service.ChatService;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;
import java.time.*;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ConversatePollingFocusedTest {
    private static final class MutableClock extends Clock {
        long now=10000;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId zone){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    @Test void pollingOutputCanAcknowledgeWithoutSseAndExpiresWhenItStops() {
        var clock=new MutableClock();try(var service=new ConversateSessionService(clock)){
            var start=service.start("demo");String client="a".repeat(32);
            var connected=service.pollOutput("demo",start.assistId(),start.epoch(),client);assertEquals(1,connected.outputConnections());
            assertTrue(service.publish("demo",start.assistId(),start.epoch(),new ConversateSessionService.Card("SHOW","HINT","근거를 확인하세요.",List.of(),clock.now+60000)));
            var card=service.status("demo",start.assistId());var ack=service.acknowledge("demo",start.assistId(),start.epoch(),card.version());assertEquals(1,ack.metrics().outputAcks());
            clock.now+=5001;service.maintain();assertEquals(0,service.status("demo",start.assistId()).outputConnections());
            clock.now+=5001;service.maintain();assertEquals("PAUSED",service.status("demo",start.assistId()).state());
            assertThrows(ResponseStatusException.class,()->service.pollOutput("demo",start.assistId(),start.epoch(),client));
        }
    }
    @Test void pollingClientsAreBoundedAndRepeatedHeartbeatDoesNotInflateCount() {
        try(var service=new ConversateSessionService()){
            var start=service.start("demo");
            for(int i=1;i<=4;i++)service.pollOutput("demo",start.assistId(),start.epoch(),Integer.toString(i).repeat(32));
            assertEquals(4,service.pollOutput("demo",start.assistId(),start.epoch(),"1".repeat(32)).outputConnections());
            assertEquals(429,assertThrows(ResponseStatusException.class,()->service.pollOutput("demo",start.assistId(),start.epoch(),"5".repeat(32))).getStatusCode().value());
            assertEquals(400,assertThrows(ResponseStatusException.class,()->service.pollOutput("demo",start.assistId(),start.epoch(),"bad")).getStatusCode().value());
        }
    }

    @ParameterizedTest
    @CsvSource({"true,false", "false,false", "true,true"})
    void displayInputSeparatesPendingFromCompletionAndFailure(boolean apiCue, boolean failure) throws Exception {
        var clock = new MutableClock();
        var pipeline = mock(ConversateAnswerPipeline.class);
        when(pipeline.usesApiCues()).thenReturn(apiCue);
        String id = UUID.randomUUID().toString();
        var allowCompletion = new CountDownLatch(1);
        when(pipeline.answerPublicDisplay(anyString(), anyList(), anyLong(), eq(id))).thenAnswer(call -> {
            if (!allowCompletion.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("fixture timed out");
            if (failure) throw new IllegalStateException("fixture generation failed");
            var card = new ConversateSessionService.Card("SHOW", "CUE", "fixture answer", List.of(), clock.now + 20_000);
            return new ConversateAnswerPipeline.Outcome("API_CUE", card);
        });
        try (var service = new ConversateSessionService(clock, pipeline)) {
            var owners = mock(ClientOwnerKeyResolver.class);
            when(owners.ownerKey()).thenReturn("fixture-display-owner");
            var controller = new DisplayConversateController(service, owners, mock(InterviewDemoPublicAddress.class), clock);
            if (!apiCue) ReflectionTestUtils.setField(controller, "sharedRag", mock(ChatService.class));
            var request = new MockHttpServletRequest();
            request.setServerName("localhost");
            request.setServerPort(8080);
            request.addHeader("Origin", "http://localhost:8080");
            request.addHeader("X-Display-Client", "1");
            String client = "a".repeat(32);
            var start = controller.bootstrap(new DisplayConversateController.Connection(null, 0, client), request).getBody();
            assertNotNull(start);
            var submitted = controller.input(new DisplayConversateController.Input(start.assistId(), start.epoch(),
                    client, id, "Why is Mars red?", List.of("submit"), null), request);
            var pending = submitted.getBody();
            assertEquals(200, submitted.getStatusCode().value());
            assertNotNull(pending);
            assertEquals(id, pending.requestId());
            assertTrue(pending.processing());
            assertNull(pending.card());
            assertEquals("RUNNING", pending.reason());

            allowCompletion.countDown();
            var complete = awaitOutcome(controller, request,
                    new DisplayConversateController.Connection(start.assistId(), start.epoch(), client));
            if (failure) {
                assertEquals("PROCESSING_FAILED", complete.reason());
                assertNull(complete.card(), "internal ASK/STATUS is not a public display card");
            } else {
                assertNotNull(complete.card());
                assertEquals(id, complete.card().requestId());
                assertEquals("CONTENT_READY", complete.reason());
                assertEquals("CUE", complete.card().kind());
                var ack = controller.acknowledge(new DisplayConversateController.Ack(start.assistId(),
                        start.epoch(), client, complete.version(), "received"), request);
                assertEquals(200, ack.getStatusCode().value());
                assertEquals(complete.version(), ack.getBody().version());
                assertEquals(id, ack.getBody().card().requestId());
            }
        } finally {
            allowCompletion.countDown();
        }
    }

    @Test void skippedRollingInputDoesNotReportAnotherRequestsWorkAsPending() throws Exception {
        var clock = new MutableClock();
        var pipeline = mock(ConversateAnswerPipeline.class);
        when(pipeline.usesApiCues()).thenReturn(true);
        String first = UUID.randomUUID().toString();
        String skipped = UUID.randomUUID().toString();
        var running = new CountDownLatch(1);
        var finish = new CountDownLatch(1);
        when(pipeline.answerPublicDisplay(anyString(), anyList(), anyLong(), eq(first))).thenAnswer(call -> {
            running.countDown();
            if (!finish.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("fixture timed out");
            return new ConversateAnswerPipeline.Outcome("NO_CUE", null);
        });
        try (var service = new ConversateSessionService(clock, pipeline)) {
            ReflectionTestUtils.setField(service, "rollingEnabled", true);
            var owners = mock(ClientOwnerKeyResolver.class);
            when(owners.ownerKey()).thenReturn("fixture-display-owner");
            var controller = new DisplayConversateController(service, owners, mock(InterviewDemoPublicAddress.class), clock);
            var request = new MockHttpServletRequest();
            request.setServerName("localhost");
            request.setServerPort(8080);
            request.addHeader("Origin", "http://localhost:8080");
            request.addHeader("X-Display-Client", "1");
            String client = "a".repeat(32);
            var start = controller.bootstrap(new DisplayConversateController.Connection(null, 0, client), request).getBody();
            assertNotNull(start);
            String owner = org.apache.commons.codec.digest.DigestUtils.sha256Hex("public-display:fixture-display-owner");
            var initialVoice = new ConversateQuestionPolicy.Utterance(first, first, 1, true,
                    "Why does the surface of Mars appear red from far away? Please explain how the mineral composition of its soil and dust interacts with the reflected light from the Sun.");
            service.submit(owner, start.assistId(), start.epoch(), initialVoice, "phone_voice", first);
            assertTrue(running.await(3, TimeUnit.SECONDS));
            var connection = new DisplayConversateController.Connection(start.assistId(), start.epoch(), client);
            var genuine = controller.poll(connection, request).getBody();
            assertNotNull(genuine);
            assertEquals(first, genuine.voiceRequestId());
            assertTrue(genuine.processing());
            assertEquals("RUNNING", genuine.reason());
            var voice = new ConversateQuestionPolicy.Utterance(skipped, skipped, 1, true,
                    "Will a distinct rolling utterance wait while the previous answer is still generating?");
            var next = service.submit(owner, start.assistId(), start.epoch(), voice, "phone_voice", skipped);
            assertEquals("CUE_PENDING", next.reason());
            assertEquals(skipped, next.diagnostics().requestId());
            assertEquals(0, next.metrics().queueLength());
            assertEquals(1, next.metrics().inFlight());
            assertTrue(next.metrics().suppressed() > 0);
            var shown = controller.poll(connection, request).getBody();
            assertNotNull(shown);
            assertEquals(skipped, shown.requestId());
            assertEquals(skipped, shown.voiceRequestId());
            assertFalse(shown.processing(), "the rolling UI must not load against another request's running work");
            assertEquals("NO_CUE", shown.reason(), "normal suppression must not become a generation failure");
        } finally {
            finish.countDown();
        }
    }

    private static DisplayConversateController.View awaitOutcome(DisplayConversateController controller,
            MockHttpServletRequest request, DisplayConversateController.Connection connection) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3);
        while (System.nanoTime() < deadline) {
            var view = controller.poll(connection, request).getBody();
            if (view != null && !view.processing()) return view;
            Thread.sleep(50);
        }
        return fail("fixture did not complete");
    }
}
