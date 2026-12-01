package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import java.time.*;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Actual Service + actual History terminal validation; fake provider, transaction manager and entities only. */
class CameraEmptyVerdictBodyTest {
    @Test void markerOnlyFirstResponseRetriesOnceAndPublishesSecondBody() throws Exception {
        try(var f=new Fixture("SNAPSHOT_USABLE: 1 | clear", "SNAPSHOT_USABLE: 1 | clear\n합성 사진의 파란 도형과 표시입니다.")) {
            f.askPhoto();
            assertEquals(2,f.calls.get(),"A marker without a public body is not a completed answer");
            assertTrue(f.failures.isEmpty(),"The actual History terminal must not receive an empty completed answer");
            var v=f.service.view(f.owner,"assist",1);
            assertEquals("ANSWER_READY",v.phase());
            assertEquals("합성 사진의 파란 도형과 표시입니다.",v.answerText());
            assertEquals(1,v.answerVersion());
        }
    }
    @Test void repeatedMarkerOnlyResponseStopsWithEmptyAnswerReasonWithoutThrowingHistoryGuard() throws Exception {
        try(var f=new Fixture("SNAPSHOT_USABLE: 1 | clear", "SNAPSHOT_USABLE: 1 | clear")) {
            f.askPhoto();
            assertTrue(f.failures.isEmpty(),"No empty COMPLETED write may reach the actual terminal validation");
            assertEquals(2,f.calls.get(),"The protocol repair retry is bounded to one");
            var v=f.service.view(f.owner,"assist",1);
            assertEquals("WAITING",v.phase());assertEquals("focus_empty_answer",v.reason());
            assertEquals("",v.answerText());assertEquals(0,v.answerVersion());
        }
    }
    @Test void completeFirstPhotoBodyIsUnchangedAndDoesNotRetry() throws Exception {
        try(var f=new Fixture("SNAPSHOT_USABLE: 1 | clear\n원래 합성 답변입니다.")) {
            f.askPhoto();assertEquals(1,f.calls.get());assertTrue(f.failures.isEmpty());
            assertEquals("원래 합성 답변입니다.",f.service.view(f.owner,"assist",1).answerText());
        }
    }
    @Test void existingMissingMarkerRetryRemainsWorking() throws Exception {
        try(var f=new Fixture("마커 없는 합성 답변", "SNAPSHOT_USABLE: 1 | clear\n재시도 합성 답변입니다.")) {
            f.askPhoto();assertEquals(2,f.calls.get());assertTrue(f.failures.isEmpty());
            assertEquals("재시도 합성 답변입니다.",f.service.view(f.owner,"assist",1).answerText());
        }
    }
    static final class Time extends Clock {
        volatile long now;
        @Override public ZoneId getZone(){return ZoneOffset.UTC;}
        @Override public Clock withZone(ZoneId zone){return this;}
        @Override public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    static final class Fixture implements AutoCloseable {
        final String owner="3333333333333333333333333333333333333333333333333333333333333333",channel="test-empty-body-r3";
        final Time time=new Time();final AtomicInteger calls=new AtomicInteger();
        final List<RuntimeException> failures=new CopyOnWriteArrayList<>();
        final NovaFocusService service;
        @SuppressWarnings("unchecked") Fixture(String... replies) throws Exception {
            var tx=mock(PlatformTransactionManager.class);when(tx.getTransaction(any())).thenReturn(mock(TransactionStatus.class));
            var history=spy(new NovaFocusHistoryService(tx,new ObjectMapper(),null));
            var em=mock(EntityManager.class);ReflectionTestUtils.setField(history,"em",em);
            var profile=new NovaFocusProfile();profile.setId(NovaFocusHistoryService.scope(owner,channel));
            var acceptance=new NovaFocusAcceptance();acceptance.setId("turn-r3");acceptance.setProfile(profile);acceptance.setState("GENERATING");
            when(em.find(eq(NovaFocusProfile.class),anyString(),eq(LockModeType.PESSIMISTIC_WRITE))).thenReturn(profile);
            when(em.find(eq(NovaFocusAcceptance.class),eq("turn-r3"),eq(LockModeType.PESSIMISTIC_WRITE))).thenReturn(acceptance);
            var d=NovaFocusSettings.defaults();
            var cfg=new NovaFocusSettings(true,d.wakeWord(),4000,d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
            doReturn(new NovaFocusHistoryService.Settings(0,cfg)).when(history).settings(anyString(),anyString());
            doReturn(7L).when(history).open(anyString(),anyString());
            doNothing().when(history).recover(anyString(),anyString());
            doReturn(false).when(history).knownRequest(anyString(),anyString(),anyString(),anyString());
            doReturn(new NovaFocusHistoryService.Accepted("turn-r3",7L,"GENERATING",true)).when(history).accept(anyString(),anyString(),anyString(),anyString(),anyString());
            doAnswer(call->{try{return call.callRealMethod();}catch(RuntimeException e){failures.add(e);System.err.println("ACTUAL_HISTORY_GUARD_STACK");e.printStackTrace(System.err);throw e;}})
                    .when(history).terminal(anyString(),anyString(),anyString(),anyString(),nullable(String.class));
            var adapter=mock(NovaFocusAnswer.class);
            doAnswer(call->{int n=calls.getAndIncrement();return new NovaFocusAnswer.Result(replies[Math.min(n,replies.length-1)],null);})
                    .when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            var provider=mock(ObjectProvider.class);when(provider.getIfAvailable()).thenReturn(adapter);
            service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time);
            service.attach(owner,channel,"assist",1);service.open(owner,"assist",1,"fold");
        }
        void askPhoto() throws Exception {
            service.input(owner,"assist",1,"synthetic-request","현재 사진의 표시와 도형을 설명해 주세요.");
            time.now=4000;service.maintain();var cmd=service.snapshotCommand(owner,"assist",1,time.now);assertNotNull(cmd,"snapshot setup");
            assertEquals(true,service.snapshotClaim(owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone").get("granted"));
            var image=new java.awt.image.BufferedImage(320,240,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<240;y++)for(int x=0;x<320;x++)image.setRGB(x,y,((x/32+y/24)%2==0)?0xffffff:0x1658c5);
            var out=new java.io.ByteArrayOutputStream();javax.imageio.ImageIO.write(image,"png",out);
            var accepted=service.snapshotResult(owner,"assist",1,cmd.requestId(),cmd.captureId(),Base64.getEncoder().encodeToString(out.toByteArray()),"image/png",null,"phone");
            assertEquals(true,accepted.get("accepted"));time.now=8000;service.maintain();
            long deadline=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(5);
            while(Boolean.TRUE.equals(service.diagnostics(owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertEquals(false,service.diagnostics(owner,"assist",1).get("busy"));
            var v=service.view(owner,"assist",1);System.out.println("FIXTURE_PHASE "+v.phase()+" reason="+v.reason()+" calls="+calls.get());
        }
        @Override public void close(){service.close();}
    }
}
