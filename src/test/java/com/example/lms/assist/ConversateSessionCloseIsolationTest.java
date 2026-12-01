package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;
import java.time.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import static org.junit.jupiter.api.Assertions.*;

/** External capture cleanup may wait for a callback that needs the Session monitor. */
class ConversateSessionCloseIsolationTest {
    @Test void detachedFailedCaptureCannotOverwriteReplacementCaptionAtSameEpoch() throws Exception {
        var json=new com.fasterxml.jackson.databind.ObjectMapper();
        var entered=new CountDownLatch(1);var resume=new CountDownLatch(1);
        var transports=new java.util.concurrent.CopyOnWriteArrayList<TestTransport>();
        var failures=new java.util.concurrent.CopyOnWriteArrayList<java.util.function.Consumer<String>>();
        var worker=Executors.newSingleThreadExecutor();
        try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
            var s=seed(service);
            var bridge=new ConversateAsrBridge(service,json,(events,failure)->{
                var transport=new TestTransport(events);transports.add(transport);failures.add(failure);
                events.accept(json.createObjectNode().put("type","ready"));return transport;
            });
            try{
                bridge.start("owner",s.assistId(),s.epoch());
                var stale=org.mockito.Mockito.spy(json.createObjectNode().put("type","transcript")
                    .put("utteranceId","dg-2").put("revision",1).put("final",true).put("text","OLD_CAPTURE"));
                org.mockito.Mockito.doAnswer(call->{
                    entered.countDown();assertTrue(resume.await(2,TimeUnit.SECONDS));
                    return json.getNodeFactory().textNode("OLD_CAPTURE");
                }).when(stale).path("text");
                var pending=worker.submit(()->transports.get(0).events.accept(stale));
                assertTrue(entered.await(2,TimeUnit.SECONDS),"old transcript passed the capture closed check");
                failures.get(0).accept("ASR_STREAM_ENDED");
                assertEquals(0,bridge.activeCount());
                var waiting=service.status("owner",s.assistId());
                assertEquals(s.epoch(),waiting.epoch());assertEquals("RUNNING",waiting.state());
                bridge.start("owner",s.assistId(),s.epoch());
                transports.get(1).events.accept(json.createObjectNode().put("type","transcript")
                    .put("utteranceId","dg-1").put("revision",1).put("final",true).put("text","CURRENT_CAPTURE"));
                var expected=service.status("owner",s.assistId());
                assertEquals("CURRENT_CAPTURE",expected.caption().text());
                resume.countDown();pending.get(2,TimeUnit.SECONDS);
                var actual=service.status("owner",s.assistId());
                assertEquals(expected.caption(),actual.caption(),"detached callback must not replace the current caption");
                assertEquals(expected.audio(),actual.audio(),"detached callback must not publish old capture metrics");
                assertEquals(1,bridge.activeCount(),"late old callback must not close the replacement");
            }finally{resume.countDown();bridge.close();}
        }finally{resume.countDown();worker.shutdownNow();assertTrue(worker.awaitTermination(2,TimeUnit.SECONDS));}
    }
    private static final class TestTransport implements ConversateAsrBridge.Transport {
        final java.util.function.Consumer<com.fasterxml.jackson.databind.JsonNode> events;boolean alive=true;
        TestTransport(java.util.function.Consumer<com.fasterxml.jackson.databind.JsonNode> events){this.events=events;}
        public void send(String line){}
        public CompletableFuture<Void> close(){alive=false;return CompletableFuture.completedFuture(null);}
        public boolean alive(){return alive;}
    }

    @Test void captureFailureCleanupDoesNotHoldSessionMonitor() throws Exception {
        try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
            var s=seed(service);var expected=service.status("owner",s.assistId()).caption();var capture=new CallbackCapture();
            service.registerCapture("owner",s.assistId(),s.epoch(),capture);
            race(capture,()->{service.captureFailed("owner",s.assistId(),s.epoch(),"ASR_STREAM_ENDED");return null;},()->{
                var status=service.status("owner",s.assistId());assertEquals("RUNNING",status.state());
                assertEquals("WAITING",status.audio().state());assertEquals("ASR_STREAM_ENDED",status.reason());assertEquals(expected,status.caption());
            });
            assertEquals(expected,service.status("owner",s.assistId()).caption());
            var replacement=new AtomicInteger();service.registerCapture("owner",s.assistId(),s.epoch(),replacement::incrementAndGet);
            service.captureFinished("owner",s.assistId(),s.epoch(),capture);
            assertThrows(ResponseStatusException.class,()->service.registerCapture("owner",s.assistId(),s.epoch(),()->{}));
            assertEquals(0,replacement.get(),"late old finish must not clear the replacement capture");
        }
    }

    @Test void producerReclaimedCleanupLetsPendingTranscriptComplete() throws Exception {
        try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
            var s=seed(service);var expected=service.status("owner",s.assistId()).caption();var capture=new CallbackCapture();
            service.registerCapture("owner",s.assistId(),s.epoch(),capture);
            var result=race(capture,()->service.control("owner",s.assistId(),s.epoch(),"producer_reclaimed"),()->{
                assertStale(409,()->lateFinal(service,s));
                var status=service.status("owner",s.assistId());assertEquals("RUNNING",status.state());assertEquals("WAITING",status.audio().state());assertEquals(expected,status.caption());
            });
            assertTrue(result.epoch()>s.epoch());assertEquals("RUNNING",result.state());assertEquals("WAITING",result.audio().state());assertEquals(expected,result.caption());
            assertStale(409,()->service.control("owner",s.assistId(),s.epoch(),"stop"));
            var replacement=new AtomicInteger();service.registerCapture("owner",s.assistId(),result.epoch(),replacement::incrementAndGet);
            service.captureFailed("owner",s.assistId(),s.epoch(),"ASR_STREAM_ENDED");
            assertEquals(0,replacement.get());assertEquals(result.epoch(),service.status("owner",s.assistId()).epoch());
        }
    }

    @Test void stopCleanupDoesNotDeadlockLateTranscript() throws Exception {
        try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
            var s=seed(service);var capture=new CallbackCapture();service.registerCapture("owner",s.assistId(),s.epoch(),capture);
            var result=race(capture,()->service.control("owner",s.assistId(),s.epoch(),"stop"),()->{
                assertStale(404,()->lateFinal(service,s));assertStale(404,()->service.status("owner",s.assistId()));
            });
            assertEquals("STOPPED",result.state());assertTrue(result.epoch()>s.epoch());assertEquals(0,service.sessionCount());
            service.captureFailed("owner",s.assistId(),s.epoch(),"ASR_STREAM_ENDED");assertEquals(0,service.sessionCount());
        }
    }

    @Test void prepareDisarmAndSettingsChangeReleaseSessionBeforeCaptureCleanup() throws Exception {
        for(String action:List.of("prepare","disarm","settings")){
            try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
                var s=seed(service);var capture=new CallbackCapture();service.registerCapture("owner",s.assistId(),s.epoch(),capture);
                race(capture,()->{
                    switch(action){
                        case "prepare" -> service.prepare("owner",s.assistId(),s.epoch(),List.of());
                        case "disarm" -> service.disarmAutoVoice("owner",s.assistId(),s.epoch());
                        case "settings" -> service.autoVoiceSettingsChanged("owner",s.assistId(),s.epoch(),LensDisplayPrefs.AutoVoiceTrigger.defaults(),
                            new LensDisplayPrefs.AutoVoiceTrigger(false,true,List.of(),"en",3,200,"general"));
                    }return null;
                },()->{assertStale(409,()->lateFinal(service,s));assertEquals("STOPPED",service.status("owner",s.assistId()).audio().state());});
            }
        }
    }

    @Test void lifecycleExpiryAndShutdownReleaseSessionBeforeCaptureCleanup() throws Exception {
        var clock=new MutableClock();try(var service=new ConversateSessionService(clock)){
            var s=service.start("owner");var capture=new CallbackCapture();service.registerCapture("owner",s.assistId(),s.epoch(),capture);clock.now=6000;
            race(capture,()->{service.maintain();return null;},()->{var status=service.status("owner",s.assistId());assertEquals("PAUSED",status.state());assertTrue(status.epoch()>s.epoch());});
        }
        try(var service=new ConversateSessionService(Clock.fixed(Instant.EPOCH,ZoneOffset.UTC))){
            var s=seed(service);var capture=new CallbackCapture();service.registerCapture("owner",s.assistId(),s.epoch(),capture);
            race(capture,()->{service.close();return null;},()->{assertEquals("STOPPED",service.status("owner",s.assistId()).state());assertStale(409,()->lateFinal(service,s));});
            assertEquals(0,service.sessionCount());
        }
    }

    @Test void autoVoiceExpiryDoesNotRetainOuterLifecycleSessionMonitor() throws Exception {
        var clock=new MutableClock();try(var service=new ConversateSessionService(clock)){
            var s=seed(service);var d=LensDisplayPrefs.defaults(26);
            var auto=new LensDisplayPrefs.AutoVoiceTrigger(true,true,List.of(new LensDisplayPrefs.Phrase("wake","ko","노바")),"ko",3,200,"general");
            service.displayPrefs(owner->new LensDisplayPrefs(d.transcriptFontPx(),d.hintFontPx(),d.transcriptMaxLines(),d.hintPageLines(),
                d.transcriptTtlMs(),d.hintTtlMs(),d.autoPageMs(),d.hintTargetChars(),d.historyEnabled(),d.historyWindowMs(),d.historyMaxChars(),d.historyMaxTokens(),
                d.topicResetEnabled(),d.triggerQuietMs(),d.cueCooldownMs(),d.forceAfterMs(),auto,null));
            service.armAutoVoice("owner",s.assistId(),s.epoch(),false,true);
            var capture=new CallbackCapture();service.registerCapture("owner",s.assistId(),s.epoch(),capture);clock.now=6000;
            race(capture,()->{service.maintain();return null;},()->{
                assertEquals("DISARMED",service.autoVoiceState("owner",s.assistId()).get("state"));assertStale(409,()->lateFinal(service,s));
            });
            assertTrue(service.status("owner",s.assistId()).epoch()>s.epoch());
        }
    }

    private static ConversateSessionService.Snapshot seed(ConversateSessionService service){
        var s=service.startPublicDisplay("owner");service.control("owner",s.assistId(),s.epoch(),"hints_off");
        service.submit("owner",s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("seed","seed",1,true,"A previous complete statement."),"phone_voice",null);
        assertNotNull(service.status("owner",s.assistId()).caption());return s;
    }
    private static void lateFinal(ConversateSessionService service,ConversateSessionService.Snapshot s){
        service.submit("owner",s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("late","late",1,true,"A stale statement."),"phone_voice",null);
    }
    private static void assertStale(int status,org.junit.jupiter.api.function.Executable action){
        assertEquals(status,assertThrows(ResponseStatusException.class,action).getStatusCode().value());
    }
    private static <T> T race(CallbackCapture capture,Callable<T> cleanup,Runnable callback) throws Exception {
        var workers=Executors.newFixedThreadPool(2,r->{var t=new Thread(r,"capture-cleanup-test");t.setDaemon(true);return t;});
        try{
            var pending=workers.submit(()->{assertTrue(capture.closeEntered.await(2,TimeUnit.SECONDS));try{callback.run();}finally{capture.callbackDone.countDown();}return null;});
            var closing=workers.submit(cleanup);var result=closing.get(3,TimeUnit.SECONDS);pending.get(3,TimeUnit.SECONDS);
            assertEquals(1,capture.closed.get());assertTrue(capture.callbackCompletedInsideClose.get(),"capture close must not hold the Session monitor needed by its callback");return result;
        }finally{capture.callbackDone.countDown();workers.shutdownNow();assertTrue(workers.awaitTermination(2,TimeUnit.SECONDS));}
    }
    private static final class CallbackCapture implements AutoCloseable {
        final CountDownLatch closeEntered=new CountDownLatch(1),callbackDone=new CountDownLatch(1);
        final AtomicInteger closed=new AtomicInteger();final AtomicBoolean callbackCompletedInsideClose=new AtomicBoolean();
        public void close(){closed.incrementAndGet();closeEntered.countDown();try{callbackCompletedInsideClose.set(callbackDone.await(750,TimeUnit.MILLISECONDS));}catch(InterruptedException interrupted){Thread.currentThread().interrupt();}}
    }
    private static final class MutableClock extends Clock {
        long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId zone){return this;}
        public Instant instant(){return Instant.ofEpochMilli(now);}public long millis(){return now;}
    }
}
