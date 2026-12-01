package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.example.lms.service.correction.TranscriptCorrectionService;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Correction lane inside NovaFocusService.audio: deferred corrected re-entry only for bound finals. */
class NovaFocusCorrectionWiringTest {
    static class Time extends Clock {
        volatile long now=1_000_000L;
        @Override public long millis(){return now;}
        @Override public ZoneId getZone(){return ZoneOffset.UTC;}
        @Override public Clock withZone(ZoneId zone){return this;}
        @Override public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    private static NovaFocusSettings settings(boolean correctionOn) throws Exception {
        var mapper=new ObjectMapper();
        var tree=(ObjectNode)mapper.valueToTree(NovaFocusSettings.defaults());
        tree.put("enabled",true);
        tree.putObject("transcriptCorrection").put("enabled",correctionOn).put("model","gemini-3.8-flash").put("timeoutMs",2000).put("mode","FAST");
        return mapper.treeToValue(tree,NovaFocusSettings.class);
    }
    private static NovaFocusHistoryService history(NovaFocusSettings settings,java.util.List<String> accepted){
        var history=mock(NovaFocusHistoryService.class);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(c->{
            accepted.add(c.getArgument(4));
            return new NovaFocusHistoryService.Accepted("t1",7L,"ACCEPTED",true);
        });
        when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        return history;
    }
    @SuppressWarnings("unchecked") private static ObjectProvider<NovaFocusAnswer> answers(NovaFocusAnswer answer){
        ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);return provider;
    }
    private static NovaFocusAnswer adapter(){
        var adapter=mock(NovaFocusAnswer.class);
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        doReturn(new NovaFocusAnswer.Result("answer",null)).when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        return adapter;
    }
    private static TranscriptCorrectionService.Result applied(String text){
        return new TranscriptCorrectionService.Result(text,"applied","none","gemini-3.8-flash",40,
            "aaaaaaaaaaaaaaaa","bbbbbbbbbbbbbbbb",true,0,false,false);
    }
    interface Check {boolean ok();}
    private static void await(Check c) throws InterruptedException {
        long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(4);
        while(!c.ok()){if(System.nanoTime()>deadline)return;Thread.sleep(10);}
    }

    @Test void correctedFinalFeedsDraftAndAcceptedQuestion() throws Exception {
        var accepted=new CopyOnWriteArrayList<String>();
        var correction=mock(TranscriptCorrectionService.class);
        when(correction.evaluate(anyString(),anyString(),any(),any())).thenReturn(null);
        when(correction.correct(anyString(),eq("노바 오늘 날씨어때"),any(),any())).thenReturn(applied("노바 오늘 날씨 어때"));
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history(settings(true),accepted),answers(adapter()),new PublicChatAdmissionGuard(),time)){
            ReflectionTestUtils.setField(service,"transcriptCorrection",correction);
            service.attach(owner,"live","assist",1);
            assertTrue(service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u1","u1",1,true,"노바 오늘 날씨어때")));
            await(()->service.view(owner,"assist",1)!=null&&"오늘 날씨 어때".equals(service.view(owner,"assist",1).draftText()));
            assertEquals("오늘 날씨 어때",service.view(owner,"assist",1).draftText());
            time.now+=1200;service.maintain();
            await(()->!accepted.isEmpty());
            assertEquals(List.of("오늘 날씨 어때"),accepted);
        }
    }
    @Test void disabledCorrectionNeverConsultsService() throws Exception {
        var accepted=new CopyOnWriteArrayList<String>();
        var correction=mock(TranscriptCorrectionService.class);
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history(settings(false),accepted),answers(adapter()),new PublicChatAdmissionGuard(),time)){
            ReflectionTestUtils.setField(service,"transcriptCorrection",correction);
            service.attach(owner,"live","assist",1);
            assertTrue(service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u1","u1",1,true,"노바 오늘 날씨어때")));
            await(()->service.view(owner,"assist",1)!=null&&"오늘 날씨어때".equals(service.view(owner,"assist",1).draftText()));
            assertEquals("오늘 날씨어때",service.view(owner,"assist",1).draftText());
            time.now+=1200;service.maintain();
            await(()->!accepted.isEmpty());
            assertEquals(List.of("오늘 날씨어때"),accepted);
            verify(correction,never()).evaluate(anyString(),anyString(),any(),any());
            verify(correction,never()).correct(anyString(),anyString(),any(),any());
        }
    }
    @Test void skippedOutcomeFeedsOriginalText() throws Exception {
        var accepted=new CopyOnWriteArrayList<String>();
        var correction=mock(TranscriptCorrectionService.class);
        when(correction.evaluate(anyString(),anyString(),any(),any()))
            .thenReturn(new TranscriptCorrectionService.Result("노바 오늘 날씨어때","skipped_paused","none","gemini-3.8-flash",0,"aaaaaaaaaaaaaaaa",null,false,3,true,false));
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history(settings(true),accepted),answers(adapter()),new PublicChatAdmissionGuard(),time)){
            ReflectionTestUtils.setField(service,"transcriptCorrection",correction);
            service.attach(owner,"live","assist",1);
            assertTrue(service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u1","u1",1,true,"노바 오늘 날씨어때")));
            await(()->service.view(owner,"assist",1)!=null&&"오늘 날씨어때".equals(service.view(owner,"assist",1).draftText()));
            assertEquals("오늘 날씨어때",service.view(owner,"assist",1).draftText());
            verify(correction,never()).correct(anyString(),anyString(),any(),any());
        }
    }
    @Test void queueBoundCapsDeferredJobsAndOriginalPasses() throws Exception {
        var accepted=new CopyOnWriteArrayList<String>();
        var correction=mock(TranscriptCorrectionService.class);
        var gate=new CountDownLatch(1);var calls=new AtomicInteger();
        when(correction.evaluate(anyString(),anyString(),any(),any())).thenReturn(null);
        when(correction.correct(anyString(),anyString(),any(),any())).thenAnswer(c->{calls.incrementAndGet();gate.await(2,TimeUnit.SECONDS);return applied("노바 둘째");});
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history(settings(true),accepted),answers(adapter()),new PublicChatAdmissionGuard(),time)){
            ReflectionTestUtils.setField(service,"transcriptCorrection",correction);
            service.attach(owner,"live","assist",1);
            service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u1","u1",1,true,"노바 오늘 날씨어때"));
            service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u2","u2",2,true,"노바 둘째 문장"));
            await(()->calls.get()>=1);
            service.audio(owner,"assist",1,new ConversateQuestionPolicy.Utterance("u3","u3",3,true,"노바 셋째"));
            verify(correction,after(400).times(2)).evaluate(anyString(),anyString(),any(),any());
            verify(correction,never()).evaluate(anyString(),eq("노바 셋째"),any(),any());
            gate.countDown();
        }
    }
}
