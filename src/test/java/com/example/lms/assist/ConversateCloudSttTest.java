package com.example.lms.assist;

import com.example.lms.service.stt.DeepgramSttService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.ValueSource;
import org.junit.jupiter.api.io.TempDir;
import reactor.core.publisher.Flux;
import java.nio.file.Path;
import java.time.*;
import java.util.List;
import java.util.concurrent.atomic.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class ConversateCloudSttTest {
    @TempDir Path dir;final ObjectMapper json=new ObjectMapper();final AtomicLong nanos=new AtomicLong();
    ConversateSttBudget budget(String cap){return new ConversateSttBudget(json,true,dir.resolve("usage.jsonl").toString(),"verification",cap,"5",Clock.systemUTC());}
    DeepgramSttService service(){var service=mock(DeepgramSttService.class);when(service.isConfigured()).thenReturn(true);return service;}
    ConversateCloudStt cloud(DeepgramSttService service,ConversateSttBudget budget){return new ConversateCloudStt(service,budget,json,nanos::get,Duration.ofMillis(80),Duration.ofSeconds(60));}
    DeepgramSttService.Transcript word(double start){return new DeepgramSttService.Transcript("다시",true,true,start,1);}
    @Test void budgetDeniesBothExplicitAndFallbackPathsBeforeAnySubscription(){
        var service=service();var cloud=cloud(service,budget("0.0001"));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());assertThrows(Exception.class,()->cloud.openStream(event->{},reason->{}));
        verify(service,never()).transcribePcm16Mono(any(),anyInt(),anyString());
        verify(service,never()).transcribePcm16Mono(any(),anyInt(),anyString(),any());
    }
    @Test void repeated429And5xxOpenCircuitThenExactlyOneProbeRecovers()throws Exception{
        var service=service();var b=budget("1");var cloud=cloud(service,b);
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenReturn(Flux.error(new RuntimeException("deepgram:http_429")),Flux.error(new RuntimeException("deepgram:http_503")),Flux.just(word(0),word(0),word(1)));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());
        assertEquals("OPEN",cloud.diagnostics().get("state"));assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());
        verify(service,times(2)).transcribePcm16Mono(any(),eq(16000),eq("ko"));
        nanos.addAndGet(Duration.ofSeconds(61).toNanos());assertEquals("다시 다시",cloud.transcribe(new byte[64000]).block());
        assertEquals("CLOSED",cloud.diagnostics().get("state"));assertEquals(3,b.view().reserved().requests());
    }
    @Test void timeoutDiscardsPartialCancelsSocketAndDoesNotRefundUnknownCharge()throws Exception{
        var service=service();var b=budget("1");var cloud=cloud(service,b);var cancelled=new AtomicBoolean();
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenReturn(Flux.concat(Flux.just(new DeepgramSttService.Transcript("부분",false,false,0,1)),Flux.never()).doOnCancel(()->cancelled.set(true)));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());assertTrue(cancelled.get());
        assertEquals(1,b.view().reserved().requests());assertTrue(b.view().reserved().verificationMicros()>0);
        assertEquals("timeout",cloud.diagnostics().get("reason"));
    }
    @Test void activeCaptureAllowsOneCallAndCancellationReleasesIt(){
        var service=service();var cloud=cloud(service,budget("1"));var cancelled=new AtomicInteger();
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenReturn(Flux.never().cast(DeepgramSttService.Transcript.class).doOnCancel(cancelled::incrementAndGet));
        var active=cloud.transcribe(new byte[640]).subscribe();assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());
        active.dispose();assertEquals(1,cancelled.get());assertEquals("CLOSED",cloud.diagnostics().get("state"));
    }
    @Test void halfOpenCooldownAllowsOneProbeOnly(){
        var service=service();var cloud=cloud(service,budget("1"));
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenReturn(Flux.error(new RuntimeException("deepgram:http_503")),Flux.error(new RuntimeException("deepgram:http_429")),Flux.never());
        assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());
        nanos.addAndGet(Duration.ofSeconds(61).toNanos());assertEquals("HALF_OPEN",cloud.diagnostics().get("state"));
        var probe=cloud.transcribe(new byte[640]).subscribe();assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());
        verify(service,times(3)).transcribePcm16Mono(any(),eq(16000),eq("ko"));probe.dispose();
    }
    @Test void deepgramTimeoutRetriesOnceThenReportsTheRealReason() throws Exception{
        var service=service();var cloud=cloud(service,budget("1"));
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"),any()))
            .thenReturn(Flux.error(new RuntimeException("deepgram:timeout")),Flux.error(new RuntimeException("deepgram:timeout")));
        var errors=new java.util.concurrent.CopyOnWriteArrayList<String>();
        var transport=cloud.openStream(event->{},errors::add);
        try{await(()->!errors.isEmpty());
            assertEquals(List.of("ASR_TIMEOUT"),errors);
            verify(service,times(2)).transcribePcm16Mono(any(),eq(16000),eq("ko"),any());
        }finally{transport.close().get(2,java.util.concurrent.TimeUnit.SECONDS);}
    }
    @Test void deepgramTimeoutRetriesThenFallsBackToConfiguredAlternate() throws Exception{
        var service=service();
        var soniox=mock(com.example.lms.service.stt.SonioxSttService.class);when(soniox.isConfigured()).thenReturn(true);
        when(soniox.transcribePcm16Mono(any(),any(),eq("ko"))).thenAnswer(call->{((Runnable)call.getArgument(1)).run();return Flux.never();});
        var cloud=new ConversateCloudStt(service,soniox,"auto",budget("1"),json,nanos::get,Duration.ofMillis(80),Duration.ofSeconds(60));
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"),any()))
            .thenReturn(Flux.error(new RuntimeException("deepgram:timeout")),Flux.error(new RuntimeException("deepgram:timeout")));
        var events=new java.util.concurrent.CopyOnWriteArrayList<com.fasterxml.jackson.databind.JsonNode>();var errors=new java.util.concurrent.CopyOnWriteArrayList<String>();
        var policy=new ConversateCloudStt.StreamPolicy("deepgram",true,List.of("soniox"),"ko");
        var transport=cloud.openStream(events::add,errors::add,policy);
        try{await(()->events.stream().anyMatch(e->"ready".equals(e.path("type").asText())));
            verify(service,times(2)).transcribePcm16Mono(any(),eq(16000),eq("ko"),any());
            verify(soniox,times(1)).transcribePcm16Mono(any(),any(),eq("ko"));
            assertTrue(errors.isEmpty());assertTrue(transport.alive());
            var ready=events.stream().filter(e->"ready".equals(e.path("type").asText())).findFirst().orElseThrow();
            assertEquals("soniox",ready.path("runtime").path("provider").asText());
        }finally{transport.close().get(2,java.util.concurrent.TimeUnit.SECONDS);}
    }
    static void await(java.util.function.BooleanSupplier condition)throws Exception{long end=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(5);while(!condition.getAsBoolean()&&System.nanoTime()<end)Thread.sleep(5);assertTrue(condition.getAsBoolean());}
    static java.util.stream.Stream<Arguments> terminalCases(){
        return java.util.stream.Stream.of("http_401","http_403","http_429","auth_failed","rate_limited")
            .flatMap(reason->java.util.stream.Stream.of(false,true).flatMap(fallback->java.util.stream.Stream.of("deepgram","soniox")
                .map(provider->Arguments.of(provider,fallback,reason))));
    }
    @ParameterizedTest @MethodSource("terminalCases")
    void terminalStreamFailureNeverRetriesOrFallsBack(String provider,boolean fallback,String reason)throws Exception{
        var dg=service();var sx=mock(com.example.lms.service.stt.SonioxSttService.class);when(sx.isConfigured()).thenReturn(true);
        var attempts=new AtomicInteger();
        when(dg.transcribePcm16Mono(any(),eq(16000),eq("ko"),any())).thenAnswer(call->{attempts.incrementAndGet();return Flux.error(new RuntimeException("deepgram:"+reason));});
        when(sx.transcribePcm16Mono(any(),any(),eq("ko"))).thenAnswer(call->{attempts.incrementAndGet();return Flux.error(new RuntimeException("soniox:"+reason));});
        var b=budget("1");var cloud=new ConversateCloudStt(dg,sx,"auto",b,json,nanos::get,Duration.ofMillis(80),Duration.ofSeconds(60));
        var errors=new java.util.concurrent.CopyOnWriteArrayList<String>();
        var policy=new ConversateCloudStt.StreamPolicy(provider,fallback,fallback?List.of(provider.equals("soniox")?"deepgram":"soniox"):List.of(),"ko");
        var stream=cloud.openStream(event->{},errors::add,policy);
        try{await(()->!errors.isEmpty());assertEquals(1,attempts.get(),"terminal failure must not reopen any provider");
            assertEquals(1,errors.size());assertEquals(1,b.view().reserved().requests());
            var usage=(java.util.Map<?,?>)((java.util.Map<?,?>)cloud.diagnostics().get("providers")).get(provider);
            String expected=provider.equals("deepgram")?(reason.equals("http_401")||reason.equals("http_403")?"auth_failed":reason.equals("http_429")?"rate_limited":reason):reason;
            assertEquals(expected,usage.get("reason"),"terminal diagnostics must retain the bounded provider reason");
            if(provider.equals("soniox"))verify(dg,never()).transcribePcm16Mono(any(),anyInt(),anyString(),any());
            else verify(sx,never()).transcribePcm16Mono(any(),any(),anyString());
            assertFalse(stream.alive());
        }finally{stream.close().get(2,java.util.concurrent.TimeUnit.SECONDS);}
        // A terminal failure releases busy ownership before a new user capture.
        var next=cloud.openStream(event->{},ignored->{},policy);next.close().get(2,java.util.concurrent.TimeUnit.SECONDS);
    }
    @ParameterizedTest @ValueSource(strings={"http_401","http_403","http_429","auth_failed","rate_limited"})
    void terminalCompleteFailureNeverFallsBack(String reason)throws Exception{
        var dg=service();var sx=mock(com.example.lms.service.stt.SonioxSttService.class);when(sx.isConfigured()).thenReturn(true);
        var calls=new AtomicInteger();
        when(dg.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenAnswer(call->{calls.incrementAndGet();return Flux.error(new RuntimeException("deepgram:"+reason));});
        when(sx.transcribePcm16Mono(any(),any())).thenAnswer(call->{calls.incrementAndGet();return Flux.error(new RuntimeException("soniox:"+reason));});
        var b=budget("1");var cloud=new ConversateCloudStt(dg,sx,"auto",b,json,nanos::get,Duration.ofMillis(80),Duration.ofSeconds(60));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[640]).block());assertEquals(1,calls.get());assertEquals(1,b.view().reserved().requests());
    }
    @Test void invalidAudioAndConflictingSegmentsCannotProduceText(){
        var service=service();var cloud=cloud(service,budget("1"));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[320640]).block());verify(service,never()).transcribePcm16Mono(any(),anyInt(),anyString());
        when(service.transcribePcm16Mono(any(),eq(16000),eq("ko"))).thenReturn(Flux.just(word(0),new DeepgramSttService.Transcript("변경",true,true,0,1)));
        assertThrows(Exception.class,()->cloud.transcribe(new byte[64000]).block());
    }
}
