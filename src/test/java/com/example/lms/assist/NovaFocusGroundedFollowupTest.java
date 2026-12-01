package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.example.lms.learning.gemini.GeminiGateway;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import java.nio.charset.StandardCharsets;
import java.time.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Real Focus lifecycle with synthetic completed provider results; no model or device calls. */
class NovaFocusGroundedFollowupTest {
    private static final String BODY="1. 메시지 큐는 작업을 보관합니다.\n2. 멱등성 키는 중복 처리를 막습니다.";
    private static final String RAW=BODY+"\nSources:\nhttps://sources.invalid/raw\nTRACE_JSON: {\"reason_code\":\"private_fixture\"}";

    private static NovaFocusAnswer.Result grounded(String text){
        var metadata=new GeminiGateway.GroundingMetadata(List.of("private search fixture"),
            List.of(new GeminiGateway.GroundingChunk(new GeminiGateway.WebSource("https://sources.invalid/raw","Source"))),
            List.of(),new GeminiGateway.SearchEntryPoint("<div>Search attribution</div>"));
        var grounding=new GeminiGateway.GroundedAnswer(text,"fixture-model",metadata,List.of(text),true);
        assertTrue(grounding.publicationReady());
        return new NovaFocusAnswer.Result(text,grounding);
    }

    @Test void secondItemFollowupReceivesSafeGroundedAnswerContext() throws Exception {
        try(var f=new Fixture()){
            f.complete("두 가지 설계 방법을 알려줘",grounded(RAW));
            f.complete("그중 두 번째는?",grounded("멱등성 키를 뜻합니다."));
            var recent=f.contexts.get(1).recent();
            assertEquals(1,recent.size(),"completed grounded answers must remain available for follow-ups");
            assertEquals("두 가지 설계 방법을 알려줘",recent.get(0).question());
            assertEquals(BODY,recent.get(0).answer());
            assertFalse(recent.get(0).answer().contains("https://"));
            assertFalse(recent.get(0).answer().contains("TRACE_JSON"));
            assertFalse(recent.get(0).answer().contains("private search"));
            assertEquals(RAW,f.results.get(0).grounding().originalText(),"canonical grounding remains intact");
            assertEquals(List.of("private search fixture"),f.results.get(0).grounding().metadata().webSearchQueries());
        }
    }

    @Test void newestTwoGroundedTurnsKeepTheExistingUtf8Budget() throws Exception {
        try(var f=new Fixture()){
            for(int i=1;i<=3;i++)f.complete("question-"+i,grounded("답변 "+i+" 가😀".repeat(100)));
            f.complete("그중 두 번째는?",grounded("follow-up"));
            var recent=f.contexts.get(3).recent();
            assertEquals(List.of("question-2","question-3"),recent.stream().map(NovaFocusHistoryService.Pair::question).toList());
            for(var pair:recent){
                assertTrue(pair.answer().getBytes(StandardCharsets.UTF_8).length<=350);
                assertFalse(pair.answer().contains("\uFFFD"));
                assertEquals(pair.answer(),new String(pair.answer().getBytes(StandardCharsets.UTF_8),StandardCharsets.UTF_8));
            }
        }
    }

    @Test void followupOffDoesNotExposeCompletedGroundedContext() throws Exception {
        try(var f=new Fixture()){
            f.configureFollowup(false);
            f.complete("first",grounded(RAW));f.complete("second",grounded("answer"));
            assertTrue(f.contexts.get(1).recent().isEmpty());
        }
    }

    @Test void offThenOnDuringGenerationCannotRepopulateTheClearedEpoch() throws Exception {
        try(var f=new Fixture()){
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{
                f.contexts.add(call.getArgument(4));entered.countDown();
                assertTrue(release.await(3,TimeUnit.SECONDS));return grounded(RAW);
            }).when(f.adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask("in-flight");assertTrue(entered.await(3,TimeUnit.SECONDS));
                f.configureFollowup(false);f.configureFollowup(true);release.countDown();f.awaitAnswer();f.presented();
                f.stub();f.complete("fresh epoch",grounded("fresh"));
                assertTrue(f.contexts.get(1).recent().isEmpty());
            }finally{release.countDown();}
        }
    }

    @Test void explicitCloseClearsGroundedAnswerContext() throws Exception {
        try(var f=new Fixture()){
            f.complete("first",grounded(RAW));
            f.service.close(f.owner,"assist",1,"user_closed");f.service.open(f.owner,"assist",1,"fold");
            f.complete("new activation",grounded("new"));
            assertTrue(f.contexts.get(1).recent().isEmpty());
        }
    }

    static final class Time extends Clock {
        volatile long now;
        public ZoneId getZone(){return ZoneOffset.UTC;}
        public Clock withZone(ZoneId zone){return this;}
        public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    static final class Fixture implements AutoCloseable {
        final String owner="a".repeat(64);final Time clock=new Time();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final NovaFocusAnswer adapter=mock(NovaFocusAnswer.class);
        final List<NovaFocusHistoryService.Context> contexts=new CopyOnWriteArrayList<>();
        final List<NovaFocusAnswer.Result> results=new CopyOnWriteArrayList<>();
        final NovaFocusService service;final AtomicInteger requests=new AtomicInteger();NovaFocusAnswer.Result next;long version;
        Fixture(){
            when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
            when(history.open(anyString(),anyString())).thenReturn(7L);var sequence=new AtomicInteger();
            when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(c->new NovaFocusHistoryService.Accepted("turn-"+sequence.incrementAndGet(),7L,"ACCEPTED",true));
            when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
            when(history.settings(anyString(),anyString(),anyLong(),any())).thenAnswer(c->new NovaFocusHistoryService.Settings(++version,c.getArgument(3)));
            @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
            when(provider.getIfAvailable()).thenReturn(adapter);stub();
            service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),clock);
            service.attach(owner,"synthetic-followup","assist",1);service.open(owner,"assist",1,"fold");
        }
        void stub(){doAnswer(c->{contexts.add(c.getArgument(4));results.add(next);return next;}).when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());}
        void ask(String question){service.input(owner,"assist",1,"request-"+requests.incrementAndGet(),question);clock.now+=1200;service.maintain();}
        void complete(String question,NovaFocusAnswer.Result result)throws Exception{next=result;ask(question);awaitAnswer();presented();}
        void awaitAnswer()throws Exception{
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline){if("ANSWER_READY".equals(service.view(owner,"assist",1).phase())&&!Boolean.TRUE.equals(service.diagnostics(owner,"assist",1).get("busy")))return;Thread.sleep(5);}
            fail("synthetic completed answer missing");
        }
        void presented(){var v=service.view(owner,"assist",1);for(String event:List.of("first_visible","presentation_done"))assertTrue(service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),event)));}
        void configureFollowup(boolean enabled)throws Exception{
            var mapper=new ObjectMapper();var node=(ObjectNode)mapper.valueToTree(service.settings(owner,"assist",1).settings());node.put("followupContextEnabled",enabled);
            service.configure(owner,"assist",1,version,mapper.treeToValue(node,NovaFocusSettings.class));
        }
        public void close(){service.close();}
    }
}
