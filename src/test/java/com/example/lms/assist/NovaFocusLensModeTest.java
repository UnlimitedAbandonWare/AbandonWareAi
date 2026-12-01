package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaFocusLensModeTest {
    private final ObjectMapper mapper=new ObjectMapper();
    private NovaFocusSettings.Snapshot snapshot(String mode) throws Exception {
        return mapper.readValue("{\"enabled\":true,\"source\":\"FOLD_REAR\",\"lensMode\":"+mode+"}",NovaFocusSettings.Snapshot.class);
    }
    @Test void optionalLensModeRoundTripsInExistingSettingsJson() throws Exception {
        var text=snapshot("\"TEXT\"");
        assertEquals("TEXT",mapper.readTree(mapper.writeValueAsString(text)).path("lensMode").asText());
        assertEquals("AUTO",effective(snapshot("null")));
        assertEquals("AUTO",effective(new NovaFocusSettings.Snapshot(true,"FOLD_REAR")));
        assertEquals("AUTO",effective(new NovaFocusSettings.Snapshot(true,"FOLD_REAR",false)));
    }
    private String effective(NovaFocusSettings.Snapshot value) throws Exception {
        return value.getClass().getMethod("lensModeOrDefault").invoke(value).toString();
    }
    private String question(String mode,String question,String image,boolean allowed) throws Exception {
        var type=Class.forName("com.example.lms.assist.NovaFocusLensMode");
        var value=type.getMethod("parse",String.class).invoke(null,mode);
        return (String)type.getMethod("question",String.class,String.class,boolean.class).invoke(value,question,image,allowed);
    }
    @Test void autoSelectsSceneOrAskAndAllModesSupplyInstructions() throws Exception {
        assertTrue(question("AUTO","","QUJD",true).contains("풍경"));
        assertTrue(question("AUTO","무엇인가요?","QUJD",true).contains("질문"));
        for(String mode:List.of("AUTO","SCENE","TEXT","TRANSLATE","OBJECT","ASK")) {
            var prompt=question(mode,"테스트 질문","QUJD",true);
            assertTrue(prompt.length()>"테스트 질문".length(),mode);
            assertTrue(prompt.endsWith("테스트 질문"),mode);
        }
    }
    @Test void noImageOrDeniedCameraPreservesExactQuestionBytes() throws Exception {
        for(String mode:List.of("AUTO","SCENE","TEXT","TRANSLATE","OBJECT","ASK")) {
            String original="  질문\r\n한글 e\u0301 👓  ";
            assertEquals(original,question(mode,original,null,true));
            assertEquals(original,question(mode,original,"",true));
            assertEquals(original,question(mode,original,"QUJD",false));
            assertNull(question(mode,null,null,true));
        }
    }
    @Test void invalidModesAreRejectedWithSettingsReason() {
        for(String raw:List.of("\"INVALID\"","1","{}"))
            assertThrows(com.fasterxml.jackson.core.JsonProcessingException.class,()->snapshot(raw));
    }
    @Test void existingSnapshotPipelineAddsTextInstructionAndKeepsSourceOutOfPrompt() throws Exception {
        var history=mock(NovaFocusHistoryService.class);var answer=mock(NovaFocusAnswer.class);
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        var d=NovaFocusSettings.defaults();
        var settings=new NovaFocusSettings(true,d.wakeWord(),1200,20000,12000,d.presentation(),false,false,snapshot("\"TEXT\""));
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        var entered=new CountDownLatch(1);var captured=new java.util.concurrent.atomic.AtomicReference<String>();
        doAnswer(call->{captured.set(call.getArgument(1));entered.countDown();return new NovaFocusAnswer.Result("read",null);})
            .when(answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)) {
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
            service.input(owner,"assist",1,"r","원래 질문");time.now=1200;service.maintain();
            var command=service.snapshotCommand(owner,"assist",1,time.now);assertNotNull(command);
            service.snapshotClaim(owner,"assist",1,command.requestId(),command.captureId());
            service.snapshotResult(owner,"assist",1,command.requestId(),command.captureId(),"QUJD","image/jpeg",null,"watch");
            assertEquals("watch",service.diagnostics(owner,"assist",1).get("snapshot.sourceHint"));
            service.snapshotResult(owner,"assist",1,command.requestId(),command.captureId(),"QUJD","image/jpeg",null,"phone");
            assertEquals("watch",service.diagnostics(owner,"assist",1).get("snapshot.sourceHint"));
            time.now=1400;service.maintain();assertTrue(entered.await(3,TimeUnit.SECONDS));
            assertTrue(captured.get().contains("글자"));assertTrue(captured.get().endsWith("원래 질문"));
            assertFalse(captured.get().contains("watch"));
            verify(history).accept(owner,"live",command.activationId(),command.requestId(),"원래 질문");
        }
    }
    private static final class Time extends Clock {
        long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId zone){return this;}
        public Instant instant(){return Instant.ofEpochMilli(now);}public long millis(){return now;}
    }
}
