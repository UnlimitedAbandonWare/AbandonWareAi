package com.example.lms.service.correction;

import com.example.lms.assist.NovaFocusSettings;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.service.ChatModelCatalogService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.core.env.Environment;
import org.springframework.mock.env.MockEnvironment;
import reactor.core.publisher.Mono;
import java.util.List;
import java.util.Set;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Final-utterance transcript correction: fail-soft, guards, no retries, pause. */
class TranscriptCorrectionServiceTest {
    private static NovaFocusSettings.TranscriptCorrection on(){
        return new NovaFocusSettings.TranscriptCorrection(true,"gemini-3.8-flash",2000,NovaFocusSettings.TranscriptCorrection.Mode.NORMAL);
    }
    private static NovaFocusSettings.TranscriptCorrection off(){
        return new NovaFocusSettings.TranscriptCorrection(false,"gemini-3.8-flash",2000,null);
    }
    private static TranscriptCorrectionService.Request req(){return req(true,true);}
    private static TranscriptCorrectionService.Request req(boolean isFinal,boolean bound){
        return new TranscriptCorrectionService.Request(isFinal,bound,List.of("노바","데빈","루나","클린"));
    }
    private static GeminiGateway.ProviderStatus status(boolean en,Integer code,int attempts,String fb,String ec){
        return new GeminiGateway.ProviderStatus("gemini","transcript-correction","gemini-3.8-flash",en,true,attempts,code,80,false,"allowed",fb,ec);
    }
    private static GeminiGateway.GenerationResult ok(String text){
        return new GeminiGateway.GenerationResult(text,status(true,200,1,"",""));
    }
    private static GeminiGateway.GenerationResult http(int code){
        return new GeminiGateway.GenerationResult("",status(true,code,1,"http-status","http_"+code));
    }
    private static GeminiGateway.GenerationResult timeout(){
        return new GeminiGateway.GenerationResult("",status(true,null,1,"provider-error","TimeoutException"));
    }
    private static GeminiGateway.GenerationResult credentialDisabled(String reason){
        return new GeminiGateway.GenerationResult("",status(false,null,0,reason,""));
    }
    @SuppressWarnings("unchecked")
    private static ObjectProvider<GeminiGateway> gw(GeminiGateway g){
        ObjectProvider<GeminiGateway> p=mock(ObjectProvider.class);when(p.getIfAvailable()).thenReturn(g);return p;
    }
    @SuppressWarnings("unchecked")
    private static ObjectProvider<DomainTermDictionary> dict(Set<String> terms){
        var d=mock(DomainTermDictionary.class);when(d.findKnownTerms(anyString())).thenReturn(terms);
        ObjectProvider<DomainTermDictionary> p=mock(ObjectProvider.class);when(p.getIfAvailable()).thenReturn(d);return p;
    }
    @SuppressWarnings("unchecked")
    private static ObjectProvider<ChatModelCatalogService> catalog(String... modelIds){
        var c=mock(ChatModelCatalogService.class);
        var rows=new java.util.ArrayList<ChatModelCatalogService.Choice>();
        for(String id:modelIds)rows.add(new ChatModelCatalogService.Choice("llmrouter."+id,"gemini","gemini-pro",id,"configured",true,"","x","server_catalog"));
        when(c.observedServerChoices()).thenReturn(rows);
        ObjectProvider<ChatModelCatalogService> p=mock(ObjectProvider.class);when(p.getIfAvailable()).thenReturn(c);return p;
    }
    @SuppressWarnings("unchecked")
    private static ObjectProvider<ChatModelCatalogService> noCatalog(){
        ObjectProvider<ChatModelCatalogService> p=mock(ObjectProvider.class);when(p.getIfAvailable()).thenReturn(null);return p;
    }
    private static Environment env(){
        return new MockEnvironment().withProperty("gemini.gateway.models.transcript-correction","gemini-3.8-flash");
    }
    private static TranscriptCorrectionService svc(GeminiGateway g){
        return new TranscriptCorrectionService(gw(g),dict(Set.of()),noCatalog(),env());
    }

    @Test void offReturnsOriginalWithoutProviderCall(){
        var g=mock(GeminiGateway.class);var s=svc(g);
        var r=s.correct("s1","노바 오늘 날씨어때",off(),req());
        assertEquals("노바 오늘 날씨어때",r.text());assertEquals("disabled",r.outcome());assertFalse(r.attempted());
        verifyNoInteractions(g);
    }
    @Test void onAppliesValidCorrection(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),eq("노바 오늘 날씨어때"),eq("gemini-3.8-flash"),eq(2000L),eq("medium")))
            .thenReturn(Mono.just(ok("노바 오늘 날씨 어때")));
        var r=svc(g).correct("s1","노바 오늘 날씨어때",on(),req());
        assertEquals("노바 오늘 날씨 어때",r.text());assertEquals("applied",r.outcome());assertTrue(r.attempted());
        assertEquals("gemini-3.8-flash",r.model());
    }
    @Test void partialNeverCallsProvider(){
        var g=mock(GeminiGateway.class);
        var r=svc(g).correct("s1","노바 오늘 날씨",on(),req(false,true));
        assertEquals("skipped_partial",r.outcome());assertFalse(r.attempted());verifyNoInteractions(g);
    }
    @Test void wakeWordOnlyUtteranceNeverCallsProvider(){
        var g=mock(GeminiGateway.class);
        for(String wake:List.of("노바","데빈","루나","클린","노바.")){
            var r=svc(g).correct("s1",wake,on(),req());
            assertEquals("skipped_command",r.outcome(),wake);
            assertEquals(wake,r.text());
        }
        verifyNoInteractions(g);
    }
    @Test void shortAndUnboundInputsSkip(){
        var g=mock(GeminiGateway.class);
        assertEquals("skipped_short",svc(g).correct("s1","응",on(),req()).outcome());
        assertEquals("skipped_not_focus",svc(g).correct("s1","그냥 지나가는 말이야",on(),req(true,false)).outcome());
        verifyNoInteractions(g);
    }
    @Test void timeoutReturnsOriginal(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any())).thenReturn(Mono.just(timeout()));
        var r=svc(g).correct("s1","노바 오늘 날씨어때",on(),req());
        assertEquals("노바 오늘 날씨어때",r.text());assertEquals("timeout",r.outcome());assertTrue(r.attempted());
    }
    @Test void http401And429ReturnOriginalWithSingleAttempt(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(http(401))).thenReturn(Mono.just(http(429)));
        var s=svc(g);
        assertEquals("http_401",s.correct("s1","노바 오늘 날씨어때",on(),req()).reason());
        assertEquals("http_429",s.correct("s1","노바 오늘 날씨어때",on(),req()).reason());
        verify(g,times(2)).correctTranscript(anyString(),anyString(),anyString(),anyLong(),any());
    }
    @Test void lengthGuardRejectsExpansion(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("노바 오늘 날씨가 어떤지 정말 아주 자세하고 길게 설명해 주시겠어요 알려주세요")));
        var r=svc(g).correct("s1","노바 날씨어때",on(),req());
        assertEquals("guard_rejected",r.outcome());assertEquals("length",r.reason());assertEquals("노바 날씨어때",r.text());
    }
    @Test void similarityGuardRejectsRewrites(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("zzz qqq xxx")));
        var r=svc(g).correct("s1","노바 오늘 날씨어때",on(),req());
        assertEquals("guard_rejected",r.outcome());assertEquals("similarity",r.reason());assertEquals("노바 오늘 날씨어때",r.text());
    }
    @Test void commandIntroducedByCorrectionIsRejected(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("노바 날씨어때")));
        var r=svc(g).correct("s1","오늘 날씨어때",on(),req());
        assertEquals("guard_rejected",r.outcome());assertEquals("command_introduced",r.reason());assertEquals("오늘 날씨어때",r.text());
    }
    @Test void protectedTermDroppedIsRejected(){
        var g=mock(GeminiGateway.class);var s=new TranscriptCorrectionService(gw(g),dict(Set.of("소닉스")),noCatalog(),env());
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("노바 소니스로 바꿔줘")));
        var r=s.correct("s1","노바 소닉스로 바꿔줘",on(),req());
        assertEquals("guard_rejected",r.outcome());assertEquals("protected_term",r.reason());
    }
    @Test void vanishedModelFallsBackToDefault(){
        var g=mock(GeminiGateway.class);
        var s=new TranscriptCorrectionService(gw(g),dict(Set.of()),catalog("gemini-3.8-flash","gemini-3.5-flash-lite"),env());
        var cfg=new NovaFocusSettings.TranscriptCorrection(true,"gemini-9-vanished",2000,null);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any())).thenReturn(Mono.just(ok("노바 오늘 날씨 어때")));
        var r=s.correct("s1","노바 오늘 날씨어때",cfg,req());
        assertEquals("gemini-3.8-flash",r.model());
        verify(g).correctTranscript(anyString(),anyString(),eq("gemini-3.8-flash"),anyLong(),any());
    }
    @Test void threeConsecutiveFailuresPauseSession(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any())).thenReturn(Mono.just(http(500)));
        var s=svc(g);
        assertFalse(s.correct("s9","노바 오늘 날씨어때",on(),req()).paused());
        assertFalse(s.correct("s9","노바 오늘 날씨어때",on(),req()).paused());
        var third=s.correct("s9","노바 오늘 날씨어때",on(),req());
        assertTrue(third.paused());assertTrue(third.pauseTriggered());
        var paused=s.correct("s9","노바 오늘 날씨어때",on(),req());
        assertEquals("skipped_paused",paused.outcome());assertTrue(paused.paused());
        verify(g,times(3)).correctTranscript(anyString(),anyString(),anyString(),anyLong(),any());
        s.reset("s9");
        s.correct("s9","노바 오늘 날씨어때",on(),req());
        verify(g,times(4)).correctTranscript(anyString(),anyString(),anyString(),anyLong(),any());
    }
    @Test void missingCredentialNeverAttemptsAndDoesNotPause(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any())).thenReturn(Mono.just(credentialDisabled("missing-credential")));
        var s=svc(g);
        for(int i=0;i<4;i++){
            var r=s.correct("s5","노바 오늘 날씨어때",on(),req());
            assertEquals("노바 오늘 날씨어때",r.text());assertEquals("error",r.outcome());
            assertEquals("missing-credential",r.reason());assertFalse(r.attempted());assertFalse(r.paused());
        }
    }
    @Test void emptyAndUnchangedResponses(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("  "))).thenReturn(Mono.just(ok("노바 오늘 날씨어때")));
        var s=svc(g);
        assertEquals("empty_response",s.correct("s1","노바 오늘 날씨어때",on(),req()).reason());
        var same=s.correct("s1","노바 오늘 날씨어때",on(),req());
        assertEquals("unchanged",same.outcome());assertEquals("노바 오늘 날씨어때",same.text());
    }
    @Test void traceFieldsExistAndStayRedacted(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any())).thenReturn(Mono.just(ok("노바 오늘 날씨 어때")));
        var r=svc(g).correct("s1","노바 오늘 날씨어때",on(),req());
        var t=r.trace();
        for(String key:List.of("enabled","model","latencyMs","outcome","reason","originalHash","correctedHash","attempted","consecutiveFailures","paused"))
            assertTrue(t.containsKey(key),key);
        assertTrue(String.valueOf(t.get("originalHash")).matches("[a-f0-9]{16,64}"));
        assertTrue(String.valueOf(t.get("correctedHash")).matches("[a-f0-9]{16,64}"));
        for(var e:t.entrySet())assertFalse(String.valueOf(e.getValue()).contains("날씨어때"),e.getKey());
        for(var e:t.entrySet())assertFalse(String.valueOf(e.getValue()).contains("날씨 어때"),e.getKey());
    }
    @Test void multiLineOutputIsRejected(){
        var g=mock(GeminiGateway.class);
        when(g.correctTranscript(anyString(),anyString(),anyString(),anyLong(),any()))
            .thenReturn(Mono.just(ok("노바 오늘 날씨 어때\n설명: 띄어쓰기를 고쳤습니다")));
        var r=svc(g).correct("s1","노바 오늘 날씨어때",on(),req());
        assertEquals("guard_rejected",r.outcome());assertEquals("multi_line",r.reason());
    }
}
