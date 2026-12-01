package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/**
 * Synthetic control group for the stage-ms receipt tool
 * (scripts/nova_focus_timeline_receipt.py): collected diagnostic rows must
 * satisfy the receipt input schema (required keys, one requestHash/epoch per
 * request) and a second turn on a different epoch must never mix in.
 */
class NovaFocusE2eReceiptTest {
    private static java.util.List<java.util.Map<String,Object>> observe(NovaFocusService service,
            com.example.lms.debug.DebugEventStore sink) {
        var rows=new java.util.concurrent.CopyOnWriteArrayList<java.util.Map<String,Object>>();
        doAnswer(call->{rows.add(new java.util.LinkedHashMap<>(call.getArgument(5)));return null;})
            .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
        if(org.springframework.util.ReflectionUtils.findField(NovaFocusService.class,"debugEvents")!=null)
            org.springframework.test.util.ReflectionTestUtils.setField(service,"debugEvents",sink);
        return rows;
    }
    private static void awaitRows(List<Map<String,Object>> rows,String stage) throws Exception {
        long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
        while(System.nanoTime()<until){if(rows.stream().anyMatch(r->stage.equals(r.get("stage"))))return;Thread.sleep(5);}
        fail("diagnostic stage missing: "+stage);
    }
    private static NovaFocusAnswer typedAdapter(){
        var adapter=mock(NovaFocusAnswer.class);
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
        return adapter;
    }
    private static void drainDiagnostics(NovaFocusService service) throws Exception {
        ((ExecutorService)org.springframework.test.util.ReflectionTestUtils.getField(service,"diagnosticWriter"))
            .submit(()->{}).get(2,TimeUnit.SECONDS);
    }
    private static Map<Object,List<Map<String,Object>>> groupByRequest(List<Map<String,Object>> rows){
        var groups=new LinkedHashMap<Object,List<Map<String,Object>>>();
        for(var row:rows){var key=List.of(String.valueOf(row.get("requestHash")),row.get("epoch"));
            groups.computeIfAbsent(key,k->new ArrayList<>()).add(row);}
        return groups;
    }

    @Test void collectedRowsSatisfyReceiptInputSchemaForOneRequest() throws Exception {
        try(var f=new Fixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            var d=NovaFocusSettings.defaults();
            var settings=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),
                d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
            when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            assertEquals(1,f.service.configure(f.owner,"assist",1,0,settings).settingsVersion());
            var pixels=new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++)pixels.setRGB(x,y,((x/4+y/4)%2==0)?0xffe0a0:0x203080);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=Base64.getEncoder().encodeToString(encoded.toByteArray());
            doReturn(new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nreceipt-answer",null))
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"receipt-question");
            var command=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(command);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,command.requestId(),command.captureId(),"phone").get("granted"));
            var metrics=new LinkedHashMap<String,Object>();
            metrics.put("cameraReadyMs",10);metrics.put("encodeMs",20);
            metrics.put("encodedChars",1000);metrics.put("decodedBytes",750);
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,command.requestId(),command.captureId(),
                image,"image/png",null,"phone",metrics).get("accepted"));
            f.time.now+=300;f.service.maintain();f.awaitAnswer(1);
            var view=f.service.view(f.owner,"assist",1);
            f.presented(1);
            drainDiagnostics(f.service);
            awaitRows(rows,"focus_presentation_done");
            var stages=List.of("focus_snapshot_accepted","focus_question_confirmed","focus_generation_started",
                "focus_model_attempt","focus_terminal","focus_first_visible","focus_presentation_done");
            var joined=rows.stream().filter(row->stages.contains(row.get("stage"))).toList();
            for(String stage:stages)assertEquals(1,joined.stream().filter(row->stage.equals(row.get("stage"))).count(),stage);
            // Receipt schema: every request-scoped row carries the join keys; the
            // snapshot row is a different shape (clientCaptureClock, no clockDomain).
            for(String key:List.of("stage","outcome","reasonCode","requestHash","epoch"))
                for(var row:joined)assertTrue(row.containsKey(key),row.get("stage")+":"+key);
            for(String key:List.of("clockDomain","evidenceBoundary","latencyMs"))
                for(var row:joined)if(!"focus_snapshot_accepted".equals(row.get("stage")))
                    assertTrue(row.containsKey(key),row.get("stage")+":"+key);
            for(String key:List.of("requestHash","epoch"))
                assertEquals(1,joined.stream().map(row->row.get(key)).distinct().count(),key);
            assertTrue(((String)joined.get(0).get("requestHash")).matches("hash:[0-9a-f]{12}"));
            var snapshot=joined.stream().filter(r->"focus_snapshot_accepted".equals(r.get("stage"))).findFirst().orElseThrow();
            var reported=(Map<?,?>)snapshot.get("clientCaptureMetrics");
            assertEquals(10L,reported.get("cameraReadyMs"));assertEquals(750L,reported.get("decodedBytes"));
            assertEquals("browser_monotonic",snapshot.get("clientCaptureClock"));
            assertFalse(snapshot.containsKey("latencyMs"),"snapshot row never carries server latencyMs");
            var terminal=joined.stream().filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow();
            assertEquals("success",terminal.get("outcome"));
            assertTrue(((Number)terminal.get("latencyMs")).longValue()>=0);
            assertNotNull(terminal.get("answerModel"));
            var done=joined.stream().filter(r->"focus_presentation_done".equals(r.get("stage"))).findFirst().orElseThrow();
            assertTrue(((Number)done.get("renderLatencyMs")).longValue()>=0);
            // Schema must survive JSON round-trip: the receipt tool consumes these rows as JSON.
            byte[] json=NovaFocusModelSelectionTest.JSON.writeValueAsBytes(joined);
            var back=NovaFocusModelSelectionTest.JSON.readValue(json,List.class);
            assertEquals(joined.size(),back.size());
            for(String raw:List.of(image,"receipt-question","receipt-answer",view.renderReceiptTicket(),f.owner))
                assertFalse(joined.toString().contains(raw));
        }
    }

    @Test void secondEpochTurnDoesNotMixIntoFirstReceipt() throws Exception {
        try(var f=new Fixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doReturn(new NovaFocusAnswer.Result("receipt-answer",null))
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"first");f.awaitAnswer(1);f.presented(1);
            f.service.attach(f.owner,"live","assist",2);
            f.ask(2,"second");f.awaitAnswer(2);f.presented(2);
            drainDiagnostics(f.service);
            awaitRows(rows,"focus_presentation_done");
            var groups=groupByRequest(rows.stream().filter(r->r.get("requestHash")!=null).toList());
            var epochs=groups.values().stream().map(g->g.get(0).get("epoch")).distinct().sorted().toList();
            assertEquals(List.of(1L,2L),epochs);
            var byEpoch=groups.values().stream().collect(java.util.stream.Collectors.groupingBy(g->g.get(0).get("epoch")));
            assertEquals(1,byEpoch.get(1L).size());assertEquals(1,byEpoch.get(2L).size());
            var first=byEpoch.get(1L).get(0);var second=byEpoch.get(2L).get(0);
            assertNotEquals(first.get(0).get("requestHash"),second.get(0).get("requestHash"));
            for(var row:first)assertEquals(1L,row.get("epoch"));
            for(var row:second)assertEquals(2L,row.get("epoch"));
            for(var row:first)if(row.get("turnHash")!=null)
                assertTrue(second.stream().noneMatch(o->Objects.equals(o.get("turnHash"),row.get("turnHash"))));
            assertTrue(second.stream().allMatch(row->row.get("currentEpoch")==null||row.get("currentEpoch").equals(2L)));
        }
    }

    static class Time extends Clock {
        volatile long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId z){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    private static final class Fixture implements AutoCloseable {
        final String owner="a".repeat(64);
        final Time time=new Time();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final NovaFocusAnswer answer;
        final NovaFocusService service;
        Fixture(){
            this.answer=typedAdapter();
            @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
            when(provider.getIfAvailable()).thenReturn(answer);
            when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
            when(history.open(anyString(),anyString())).thenReturn(7L);
            var sequence=new java.util.concurrent.atomic.AtomicInteger();
            when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(call->
                new NovaFocusHistoryService.Accepted("turn-"+sequence.incrementAndGet(),7L,"ACCEPTED",true));
            when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
            service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time);
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
        }
        void ask(long epoch,String question){service.input(owner,"assist",epoch,question,question);time.now+=1200;service.maintain();}
        void awaitAnswer(long epoch) throws Exception {
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline){
                var view=service.view(owner,"assist",epoch);
                if(view!=null&&"ANSWER_READY".equals(view.phase())&&!Boolean.TRUE.equals(service.diagnostics(owner,"assist",epoch).get("busy")))return;
                Thread.sleep(5);
            }
            fail("answer did not complete");
        }
        void presented(long epoch){
            var v=service.view(owner,"assist",epoch);
            for(String event:List.of("first_visible","presentation_done"))assertTrue(service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),event)));
        }
        public void close(){service.close();}
    }
}
