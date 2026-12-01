package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

class ConversateCueLifecycleTest {
    static class MutableClock extends Clock {long now=100000;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId z){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}public long millis(){return now;}}
    static class Pipeline extends ConversateAnswerPipeline {
        final List<List<String>> contexts=new CopyOnWriteArrayList<>();final AtomicInteger calls=new AtomicInteger();volatile boolean noCue,topicChanged;
        @Override public Outcome answerLive(String q,List<String> context,List<PreparedMaterialReader.Material> docs,long now,String path,String id,boolean forceHint,int hintTargetChars){
            return answerLive(q,context,docs,now,path,id,forceHint);
        }
        @Override boolean usesApiCues(){return true;}
        @Override public Outcome answerLive(String q,List<String> context,List<PreparedMaterialReader.Material> docs,long now,String path,String id,boolean forceHint){
            contexts.add(context);calls.incrementAndGet();var card=noCue?null:new ConversateSessionService.Card("SHOW","CUE","조건을 확인하세요.",List.of(),now+15000);
            return new Outcome(noCue?"NO_CUE":"API_CUE",card).observed(new Stages(null,0,null,null,null,0L,null,null,Map.of("topicChanged",topicChanged,"cueDecision",noCue?"NO_CUE":"CUE")));
        }
    }
    static ConversateQuestionPolicy.Utterance utterance(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,1,true,text);}
    static void settle(ConversateSessionService service,ConversateSessionService.Snapshot s)throws Exception{for(int i=0;i<100;i++){if(service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).metrics().inFlight()==0)return;Thread.sleep(10);}fail("worker did not settle");}
    @Test void displayedTranscriptAndHintExpireTogetherButContextSurvivesForFollowUp()throws Exception{
        var clock=new MutableClock();var pipeline=new Pipeline();try(var service=new ConversateSessionService(clock,pipeline)){
            var s=service.start("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd");var output=service.output("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch()).subscribe();try{
                service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("u1","첫 질문"),"phone_voice","r1");settle(service,s);
                var shown=service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId());assertNotNull(shown.card());assertEquals(clock.now+15000,shown.card().expiresAt());assertEquals(shown.card().expiresAt(),shown.caption().expiresAt());
                clock.now+=15001;service.maintain();var expired=service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId());assertNull(expired.card());assertNull(expired.caption());assertEquals(2,expired.metrics().contextTurns());
                service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("u2","그러면요?"),"phone_voice","r2");settle(service,s);
                assertTrue(pipeline.contexts.get(1).stream().anyMatch(t->t.contains("첫 질문")));assertTrue(pipeline.contexts.get(1).stream().anyMatch(t->t.contains("조건을 확인")));
                clock.now+=120001;service.maintain();assertEquals(0,service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).metrics().contextTurns());
            }finally{output.dispose();}
        }
    }
    @Test void noCueStillUpdatesContextDuplicatesDoNotCallAgainAndWindowIsBounded()throws Exception{
        var clock=new MutableClock();var pipeline=new Pipeline();pipeline.noCue=true;try(var service=new ConversateSessionService(clock,pipeline)){
            var s=service.start("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd");var output=service.output("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch()).subscribe();try{
                for(int i=0;i<14;i++){service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("u"+i,"정보 "+i),"phone_voice","r"+i);settle(service,s);}
                assertEquals(14,pipeline.calls.get());assertEquals(12,service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).metrics().contextTurns());assertNull(service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).card());
                service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("u7","정보 7"),"phone_voice","r7");settle(service,s);assertEquals(14,pipeline.calls.get());
                assertTrue(pipeline.contexts.get(13).contains("정보 12"));assertTrue(pipeline.contexts.get(13).contains("정보 1"));assertFalse(pipeline.contexts.get(13).contains("정보 0"));
            }finally{output.dispose();}
        }
    }
    @Test void topicResetAndHintsOffKeepOnlyAppropriateVolatileContext()throws Exception{
        var clock=new MutableClock();var pipeline=new Pipeline();pipeline.topicChanged=true;try(var service=new ConversateSessionService(clock,pipeline)){
            var s=service.start("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd");var output=service.output("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch()).subscribe();try{
                service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("a","첫 주제"),"phone_voice","a");settle(service,s);
                service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("b","새 주제"),"phone_voice","b");settle(service,s);assertEquals(2,service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).metrics().contextTurns());
                service.control("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),"hints_off");service.submit("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId(),s.epoch(),utterance("c","추가 맥락"),"phone_voice","c");
                assertEquals(2,pipeline.calls.get());assertEquals(3,service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).metrics().contextTurns());assertNull(service.status("dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",s.assistId()).card());
            }finally{output.dispose();}
        }
    }
    @Test void repeatedTextWithDifferentUtteranceIdentityIsContextuallyReevaluated(){
        var p=new ConversateQuestionPolicy();assertEquals("CUE_PENDING",p.acceptForCue(utterance("a","그럼요?")).kind());
        assertEquals("CUE_PENDING",p.acceptForCue(utterance("b","그럼요?")).kind());assertEquals("DUPLICATE",p.acceptForCue(utterance("b","그럼요?")).kind());
    }
    @Test void apiTranscriptionStartsWithGatedHintsAndDoesNotDependOnLocalModelReadiness(){
        var clock=new MutableClock();try(var service=new ConversateSessionService(clock,new Pipeline())){
            var owners=org.mockito.Mockito.mock(com.example.lms.web.ClientOwnerKeyResolver.class);
            org.mockito.Mockito.when(owners.ownerKey()).thenReturn("synthetic-owner");
            var address=org.mockito.Mockito.mock(InterviewDemoPublicAddress.class);
            var controller=new DisplayConversateController(service,owners,address,clock);
            var local=org.mockito.Mockito.mock(com.example.lms.config.LocalLlmProcessManager.class);
            org.springframework.test.util.ReflectionTestUtils.setField(controller,"localLlm",local);
            var http=new org.springframework.mock.web.MockHttpServletRequest();http.setScheme("http");http.setServerName("localhost");http.setServerPort(80);
            http.addHeader("Origin","http://localhost");http.addHeader("X-Display-Client","1");
            var connection=new DisplayConversateController.Connection(null,0,"a".repeat(32));
            var view=controller.transcription(connection,http).getBody();assertTrue(view.hintsEnabled());assertTrue(view.ready());
            assertTrue(controller.bootstrap(connection,http).getBody().ready());org.mockito.Mockito.verifyNoInteractions(local);
            controller.hints(new DisplayConversateController.HintControl(view.assistId(),view.epoch(),"a".repeat(32),false),http);
            assertFalse(controller.transcription(connection,http).getBody().hintsEnabled());
        }
    }

    @Test void shortHintCannotShortenConfiguredTranscriptSilenceHold()throws Exception{
        independentTranscriptHold(1000L);
    }
    @Test void longHintCannotExtendConfiguredTranscriptSilenceHold()throws Exception{
        independentTranscriptHold(30000L);
    }
    private void independentTranscriptHold(long hintTtl)throws Exception{
        String owner="d".repeat(64);var clock=new MutableClock();var pipeline=new Pipeline();
        var mapper=new com.fasterxml.jackson.databind.ObjectMapper();
        var prefs=LensDisplayPrefs.defaults(800).patch(mapper.readValue("{\"transcriptTtlMs\":7000,\"hintTtlMs\":"+hintTtl+"}",LensDisplayPrefs.Patch.class));
        try(var service=new ConversateSessionService(clock,pipeline)){
            service.displayPrefs(ignored->prefs);
            var focus=org.mockito.Mockito.mock(NovaFocusService.class);
            org.springframework.test.util.ReflectionTestUtils.setField(service,"novaFocus",focus);
            var s=service.start(owner);var output=service.output(owner,s.assistId(),s.epoch()).subscribe();
            var closes=new AtomicInteger();service.registerCapture(owner,s.assistId(),s.epoch(),closes::incrementAndGet);
            try{
                service.submit(owner,s.assistId(),s.epoch(),utterance("initial","synthetic first question"),"phone_voice","initial");settle(service,s);
                var shown=service.status(owner,s.assistId());
                assertNotNull(shown.caption());assertNotNull(shown.card());
                assertEquals(100000+hintTtl,shown.card().expiresAt());
                assertEquals(107000,shown.caption().expiresAt(),"hint completion must preserve the selected transcript deadline");
                org.mockito.Mockito.clearInvocations(focus);
                clock.now=106999;service.maintain();assertNotNull(service.status(owner,s.assistId()).caption());
                clock.now=107000;service.maintain();var hidden=service.status(owner,s.assistId());
                assertNull(hidden.caption());assertEquals("RUNNING",hidden.state());assertEquals(s.epoch(),hidden.epoch());
                assertEquals(0,closes.get(),"screen expiry must not close capture");
                assertEquals(2,hidden.metrics().contextTurns(),"screen expiry keeps user and cue context");
                org.mockito.Mockito.verify(focus,org.mockito.Mockito.atLeastOnce()).active(s.assistId());
                org.mockito.Mockito.verify(focus,org.mockito.Mockito.atLeastOnce()).view(owner,s.assistId(),s.epoch());
                org.mockito.Mockito.verifyNoMoreInteractions(focus);
                service.submit(owner,s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("next","next",1,false,"next partial"),"phone_voice","next");
                assertEquals("next partial",service.status(owner,s.assistId()).caption().text());
                assertEquals(114000,service.status(owner,s.assistId()).caption().expiresAt());
                service.submit(owner,s.assistId(),s.epoch(),utterance("followup","synthetic follow up"),"phone_voice","followup");settle(service,s);
                assertTrue(pipeline.contexts.get(1).stream().anyMatch(t->t.contains("synthetic first question")),"follow-up still receives prior context");
            }finally{output.dispose();}
        }
    }

    @Test void continuedPartialRefreshesSilenceDeadlineButStatusPollsNeverExtendIt()throws Exception{
        String owner="d".repeat(64);var clock=new MutableClock();
        var prefs=LensDisplayPrefs.defaults(800).patch(new com.fasterxml.jackson.databind.ObjectMapper().readValue("{\"transcriptTtlMs\":7000,\"hintTtlMs\":1000}",LensDisplayPrefs.Patch.class));
        try(var service=new ConversateSessionService(clock,new Pipeline())){
            service.displayPrefs(ignored->prefs);var s=service.start(owner);var output=service.output(owner,s.assistId(),s.epoch()).subscribe();
            var closes=new AtomicInteger();service.registerCapture(owner,s.assistId(),s.epoch(),closes::incrementAndGet);
            try{
                service.submit(owner,s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("speech","speech",1,false,"first partial"),"phone_voice","speech");
                assertEquals(107000,service.status(owner,s.assistId()).caption().expiresAt());
                clock.now=106000;service.submit(owner,s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("speech","speech",2,false,"continued partial"),"phone_voice","speech");
                assertEquals(113000,service.status(owner,s.assistId()).caption().expiresAt());
                clock.now=107000;service.maintain();assertEquals("continued partial",service.status(owner,s.assistId()).caption().text());
                clock.now=112999;for(int i=0;i<5;i++)assertEquals(113000,service.status(owner,s.assistId()).caption().expiresAt());
                clock.now=113000;service.maintain();var hidden=service.status(owner,s.assistId());
                assertNull(hidden.caption());assertEquals("RUNNING",hidden.state());assertEquals(s.epoch(),hidden.epoch());assertEquals(0,closes.get());
            }finally{output.dispose();}
        }
    }
}
