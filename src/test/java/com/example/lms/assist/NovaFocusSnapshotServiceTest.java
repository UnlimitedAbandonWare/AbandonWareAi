package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** 듀얼 카메라 계약: 한 트리거 → source 키 최대 2장 → 어댑터 1회 호출, usable 판정 마커 해석. */
class NovaFocusSnapshotServiceTest {
    @Test void optionalCaptureMetricsAreBoundedAndOnlyNewAcceptanceEmitsThem() throws Exception {
        try(var f=new EpochFixture()){
            var sink=mock(com.example.lms.debug.DebugEventStore.class);
            var rows=new CopyOnWriteArrayList<Map<String,Object>>();
            doAnswer(call->{rows.add(new LinkedHashMap<>(call.getArgument(5)));return null;})
                .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
            org.springframework.test.util.ReflectionTestUtils.setField(f.service,"debugEvents",sink);
            enableDual(f);f.ask(1,"question");
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone");
            // Reflection keeps RED executable before the additive optional overload exists.
            var method=NovaFocusService.class.getMethod("snapshotResult",String.class,String.class,long.class,String.class,String.class,
                String.class,String.class,String.class,String.class,Map.class);
            var metrics=new LinkedHashMap<String,Object>();
            metrics.put("cameraReadyMs",12);metrics.put("encodedChars",8);metrics.put("decodedBytes",5);
            metrics.put("encodeMs",-1);metrics.put("resizeMs",Double.NaN);metrics.put("blackCheckMs",1.5);
            metrics.put("cameraHeldMs",30001);metrics.put("privateText","PRIVATE_CAPTURE_TEXT");
            metrics.put("imageBase64","PRIVATE_IMAGE");metrics.put("reencodeMs",null);
            var first=(Map<?,?>)method.invoke(f.service,f.owner,"assist",1L,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone",metrics);
            assertEquals(true,first.get("accepted"));assertEquals(false,first.get("duplicate"));
            var duplicate=(Map<?,?>)method.invoke(f.service,f.owner,"assist",1L,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone",Map.of("encodeMs",99));
            assertEquals(true,duplicate.get("accepted"));assertEquals(true,duplicate.get("duplicate"));
            var stale=(Map<?,?>)method.invoke(f.service,f.owner,"assist",1L,"stale-request","stale-capture","UEhPTkU=","image/jpeg",null,"phone",metrics);
            assertEquals(false,stale.get("accepted"));
            ((ExecutorService)org.springframework.test.util.ReflectionTestUtils.getField(f.service,"diagnosticWriter")).submit(()->{}).get(2,TimeUnit.SECONDS);
            var accepted=rows.stream().filter(row->"focus_snapshot_accepted".equals(row.get("stage"))).toList();
            assertEquals(1,accepted.size());var row=accepted.get(0);
            assertEquals(Map.of("cameraReadyMs",12L,"encodedChars",8L,"decodedBytes",5L),row.get("clientCaptureMetrics"));
            assertEquals("browser_monotonic",row.get("clientCaptureClock"));assertEquals(1L,row.get("epoch"));
            assertTrue(((String)row.get("captureHash")).matches("hash:[0-9a-f]{12}"));
            for(String raw:List.of(cmd.requestId(),cmd.captureId(),"UEhPTkU=","PRIVATE_CAPTURE_TEXT","PRIVATE_IMAGE",f.owner))assertFalse(row.toString().contains(raw),raw);
        }
    }

    @Test void optionalCaptureMetricsBindWithoutChangingLegacyCommandRedaction() throws Exception {
        var mapper=new com.fasterxml.jackson.databind.ObjectMapper();
        var command=mapper.readValue("{\"assistId\":\"assist\",\"epoch\":1,\"imageBase64\":\"PRIVATE_IMAGE\",\"captureMetrics\":{\"encodeMs\":4}}",DisplayConversateController.FocusCommand.class);
        assertEquals(Map.of("encodeMs",4),command.getClass().getMethod("captureMetrics").invoke(command));
        assertEquals("FocusCommand[redacted]",command.toString());
        var old=new DisplayConversateController.FocusCommand("assist",1,"client","fold","request","text");
        assertNull(old.getClass().getMethod("captureMetrics").invoke(old));
    }
    private static NovaFocusSettings dualSettings(){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"DUAL"));
    }
    private static void enableDual(EpochFixture f){
        var custom=dualSettings();
        when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,custom));
        assertEquals(1,f.service.configure(f.owner,"assist",1,0,custom).settingsVersion());
    }
    @Test void dualImagesReachOneAdapterCallKeyedBySourceAndMarkersAreStripped() throws Exception {
        try(var f=new EpochFixture()){
            enableDual(f);
            var captured=new java.util.concurrent.CopyOnWriteArrayList<java.util.List<NovaFocusState.SnapImage>>();
            var questions=new java.util.concurrent.CopyOnWriteArrayList<String>();
            doAnswer(call->{questions.add(call.getArgument(1));captured.add(new java.util.ArrayList<>(call.getArgument(2)));
                return new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nSNAPSHOT_UNUSABLE: 2 | black screen\nfinal answer body",null);})
                .when(f.answer).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
            f.ask(1,"question");
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            assertEquals(List.of("phone","watch"),cmd.sources());
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone").get("granted"));
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"watch").get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone").get("accepted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"V0FUQ0g=","image/jpeg",null,"watch").get("accepted"));
            f.time.now+=300;f.service.maintain();f.awaitAnswer(1);
            // 캡처 성공한 두 장이 어댑터 한 번의 호출에 source 키로 함께 전달된다.
            assertEquals(1,captured.size());assertEquals(2,captured.get(0).size());
            assertEquals("phone",captured.get(0).get(0).source());assertEquals("UEhPTkU=",captured.get(0).get(0).imageBase64());
            assertEquals("watch",captured.get(0).get(1).source());assertEquals("V0FUQ0g=",captured.get(0).get(1).imageBase64());
            // 판정 지시는 장치 라벨을 프롬프트에 넣지 않고 첨부 순서 번호만 쓴다.
            assertTrue(questions.get(0).contains("2"));assertFalse(questions.get(0).contains("watch"));
            // 판정 마커 줄은 공개 답변에서 제거되고 본문만 남는다.
            assertEquals("final answer body",f.service.view(f.owner,"assist",1).answerText());
            var diag=(Map<?,?>)f.service.diagnostics(f.owner,"assist",1).get("answerModel");
            assertEquals(List.of("phone"),diag.get("focus.snapshot.imagesUsed"));
        }
    }
    @Test void allUnusableVerdictPublishesNoAnswerAndMarksSnapshotUnusable() throws Exception {
        try(var f=new EpochFixture()){
            enableDual(f);
            doReturn(new NovaFocusAnswer.Result("SNAPSHOT_UNUSABLE",null))
                .when(f.answer).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
            f.ask(1,"question");
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone");
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"watch");
            f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone");
            f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"V0FUQ0g=","image/jpeg",null,"watch");
            f.time.now+=300;f.service.maintain();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("busy"));
            var view=f.service.view(f.owner,"assist",1);
            assertEquals("snapshot_unusable",view.reason());assertEquals("",view.answerText());
            verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
        }
    }
    @Test void watchOnlyTimeoutStillAnswersWithOneImage() throws Exception {
        try(var f=new EpochFixture()){
            enableDual(f);
            var captured=new java.util.concurrent.CopyOnWriteArrayList<String>();
            var n=new java.util.concurrent.atomic.AtomicInteger();
            // 1장만 남으면 기존 단일 이미지 시그니처로 내려간다. 마커 없는 첫 답은 엄격 재시도를 한 번 유발한다.
            doAnswer(call->{captured.add(call.getArgument(2));
                return new NovaFocusAnswer.Result(n.incrementAndGet()==1?"unmarked":"SNAPSHOT_USABLE: 1 | ok\none image answer",null);})
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"question");
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone");
            f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone");
            // watch는 claim하지 않은 채 claim 창이 지나면 나머지 source는 생략하고 발행한다.
            f.time.now+=NovaFocusState.DUAL_CLAIM_WINDOW_MS+1;f.service.maintain();f.awaitAnswer(1);
            assertEquals(2,captured.size());assertEquals("UEhPTkU=",captured.get(0));
            assertEquals("one image answer",f.service.view(f.owner,"assist",1).answerText());
        }
    }
    @Test void truncatedMarkerFragmentIsStrippedButNotCountedAsVerdict() {
        var images=List.of(new NovaFocusState.SnapImage("phone","QQ==","image/jpeg"),new NovaFocusState.SnapImage("watch","Qg==","image/jpeg"));
        var v=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_US ---\nanswer body",images);
        assertFalse(v.markerSeen());assertFalse(v.allUnusable());assertTrue(v.usable().isEmpty());
        assertEquals("answer body",v.body());
        var multi=NovaFocusService.parseSnapshotVerdict("SNAPSHOT_USABLE: 1, 2 | both clear\nanswer",images);
        assertTrue(multi.markerSeen());assertEquals(List.of("phone","watch"),multi.usable());assertEquals("answer",multi.body());
    }
    @Test void missingMarkersTriggerOneReminderRetry() throws Exception {
        try(var f=new EpochFixture()){
            enableDual(f);
            var calls=new java.util.concurrent.atomic.AtomicInteger();
            var questions=new java.util.concurrent.CopyOnWriteArrayList<String>();
            doAnswer(call->{questions.add(call.getArgument(1));
                return new NovaFocusAnswer.Result(calls.incrementAndGet()==1?"unmarked draft":"SNAPSHOT_UNUSABLE",null);})
                .when(f.answer).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
            f.ask(1,"question");
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone");
            f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"watch");
            f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone");
            f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"V0FUQ0g=","image/jpeg",null,"watch");
            f.time.now+=300;f.service.maintain();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertEquals(2,calls.get());
            assertTrue(questions.get(1).contains("SNAPSHOT_USABLE"));
            var view=f.service.view(f.owner,"assist",1);
            assertEquals("snapshot_unusable",view.reason());assertEquals("",view.answerText());
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"legacy,partial","enabled,partial","legacy,marked","enabled,marked","legacy,unmarked","enabled,unmarked"})
    void cameraRevocationFencesAcceptedImageOutput(String initial,String probe) throws Exception {
        try(var f=new EpochFixture()){
            var settings=cameraSettings(initial.equals("legacy")?null:Boolean.TRUE);
            when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            f.service.configure(f.owner,"assist",1,0,settings);
            var entered=new CountDownLatch(1);var finish=new CountDownLatch(1);
            var current=new java.util.concurrent.atomic.AtomicReference<java.util.function.BooleanSupplier>();
            var partial=new java.util.concurrent.atomic.AtomicReference<java.util.function.Consumer<String>>();
            var calls=new java.util.concurrent.atomic.AtomicInteger();
            doAnswer(call->{
                if(calls.incrementAndGet()>1)return new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nunexpected retry",null);
                assertNotNull(call.getArgument(2));
                java.util.function.BooleanSupplier live=call.getArgument(6);assertTrue(live.getAsBoolean());
                current.set(live);partial.set(call.getArgument(7));entered.countDown();
                if(!finish.await(3,TimeUnit.SECONDS))throw new AssertionError("adapter latch timed out");
                if(probe.equals("partial"))throw new CancellationException("synthetic adapter cancelled");
                return new NovaFocusAnswer.Result(probe.equals("unmarked")?"unmarked":"SNAPSHOT_USABLE: 1 | ok\ncamera answer",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"camera-revoke");
                var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
                f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone");
                f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"UEhPTkU=","image/jpeg",null,"phone");
                f.time.now+=NovaFocusState.DUAL_CLAIM_WINDOW_MS+1;f.service.maintain();
                assertTrue(entered.await(3,TimeUnit.SECONDS));
                var before=f.service.view(f.owner,"assist",1);assertEquals("THINKING",before.phase());
                var off=cameraSettings(false);
                when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(2,off));
                f.service.configure(f.owner,"assist",1,1,off);
                assertFalse(current.get().getAsBoolean(),"accepted image must become stale after camera revoke");
                if(probe.equals("partial")){
                    assertAll(
                        ()->assertThrows(CancellationException.class,()->partial.get().accept("late camera-derived text")),
                        ()->assertEquals(before.answerVersion(),f.service.view(f.owner,"assist",1).answerVersion()),
                        ()->assertEquals(before.answerText(),f.service.view(f.owner,"assist",1).answerText()));
                }else{
                    finish.countDown();f.awaitIdle();
                    assertEquals(1,calls.get(),"revoked image must not start a reminder attempt");
                    verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
                    var after=f.service.view(f.owner,"assist",1);
                    assertNotEquals("ANSWER_READY",after.phase());assertEquals(before.answerVersion(),after.answerVersion());
                    assertEquals(before.answerText(),after.answerText());
                }
            }finally{finish.countDown();}
        }
    }
    @Test void cameraRevocationDoesNotCancelAcceptedTextOutput() throws Exception {
        try(var f=new EpochFixture()){
            var entered=new CountDownLatch(1);var finish=new CountDownLatch(1);
            var current=new java.util.concurrent.atomic.AtomicReference<java.util.function.BooleanSupplier>();
            var partial=new java.util.concurrent.atomic.AtomicReference<java.util.function.Consumer<String>>();
            doAnswer(call->{
                assertNull(call.getArgument(2));current.set(call.getArgument(6));partial.set(call.getArgument(7));entered.countDown();
                if(!finish.await(3,TimeUnit.SECONDS))throw new AssertionError("adapter latch timed out");
                return new NovaFocusAnswer.Result("plain text answer",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"text-only");assertTrue(entered.await(3,TimeUnit.SECONDS));
                var off=cameraSettings(false);
                when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,off));
                f.service.configure(f.owner,"assist",1,0,off);
                assertTrue(current.get().getAsBoolean());partial.get().accept("plain text");
                finish.countDown();f.awaitAnswer(1);
                assertEquals("plain text answer",f.service.view(f.owner,"assist",1).answerText());
                verify(f.answer,times(1)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            }finally{finish.countDown();}
        }
    }
    private static NovaFocusSettings cameraSettings(Boolean allowed){
        var d=dualSettings();
        return new NovaFocusSettings(d.enabled(),d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"DUAL",allowed));
    }
    private static NovaFocusAnswer typedAdapter(){
        var adapter=mock(NovaFocusAnswer.class);
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
        return adapter;
    }
    private static final class Time extends Clock {
        long now;
        @Override public ZoneId getZone(){return ZoneId.of("UTC");}
        @Override public Clock withZone(ZoneId zone){return this;}
        @Override public Instant instant(){return Instant.ofEpochMilli(now);}
        @Override public long millis(){return now;}
    }
    private static final class EpochFixture implements AutoCloseable {
        final String owner="a".repeat(64);
        final Time time=new Time();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final NovaFocusAnswer answer=typedAdapter();
        final NovaFocusService service;
        EpochFixture(){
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
                if("ANSWER_READY".equals(service.view(owner,"assist",epoch).phase())&&!Boolean.TRUE.equals(service.diagnostics(owner,"assist",epoch).get("busy")))return;
                Thread.sleep(5);
            }
            fail("answer did not complete");
        }
        void awaitIdle() throws Exception {
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(service.diagnostics(owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertEquals(false,service.diagnostics(owner,"assist",1).get("busy"));
        }
        @Override public void close(){service.close();}
    }
}
