package com.example.lms.assist;

import com.example.lms.service.correction.AsrEntityCorrector;
import com.example.lms.service.stt.DeepgramSttService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import reactor.core.Disposable;
import reactor.core.Disposables;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import java.io.IOException;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

/** Adapts the existing service. ACK means bounded local PCM acceptance, not provider receipt. */
final class DeepgramAsrTransport implements ConversateAsrBridge.Transport {
    static final long MAX_AUDIO_BYTES=600L*16_000*2;
    private final ObjectMapper json;
    private final Consumer<JsonNode> events;
    private final Consumer<String> failure;
    private final Sinks.Many<byte[]> audio=Sinks.many().unicast().onBackpressureBuffer(new ArrayBlockingQueue<>(8));
    private final Disposable.Swap wire=Disposables.swap(), deadline=Disposables.swap();
    private final AtomicBoolean closed=new AtomicBoolean();
    private final CompletableFuture<Void> finished=new CompletableFuture<>();
    private boolean finishing;
    private final LinkedHashMap<String,String> segments=new LinkedHashMap<>();
    private final LinkedHashMap<String,List<DeepgramSttService.Word>> segmentWords=new LinkedHashMap<>();
    private double confirmedThrough=-1,confirmedWordThrough=-1,utteranceEndThrough=-1,openSegmentStart=-1;
    private final long byteLimit;
    private volatile boolean ready;
    private long acceptedBytes,pendingBytes,utterance,revision;
    private double closedThrough=-1;
    private String lastUntimedFinal="";
    private List<DeepgramSttService.Alternative> lastAlternatives=List.of();

    /** N-best relay for the session corrector. ConversateAsrBridge/Utterance stay untouched (other lanes), so the
     * emitted final event's (utteranceId,text) key carries the hypotheses. Bounded; same id+text collisions are benign
     * because equal text receives equivalent supporting evidence. */
    private static final int NBEST_LIMIT=256;
    private static final Map<String,List<AsrEntityCorrector.Hypothesis>> NBEST=new LinkedHashMap<>();
    private static void recordNbest(String utteranceId,String text,List<DeepgramSttService.Alternative> alternatives){
        if(utteranceId==null||alternatives==null||alternatives.isEmpty())return;
        var hyps=new ArrayList<AsrEntityCorrector.Hypothesis>();
        for(var a:alternatives){if(hyps.size()>=10)break;
            if(a!=null&&a.transcript()!=null&&!a.transcript().isBlank())
                hyps.add(new AsrEntityCorrector.Hypothesis(a.transcript(),a.confidence()==null?0:a.confidence()));}
        if(hyps.isEmpty())return;
        synchronized(NBEST){NBEST.put(utteranceId+"\n"+Objects.toString(text,""),List.copyOf(hyps));
            while(NBEST.size()>NBEST_LIMIT)NBEST.remove(NBEST.keySet().iterator().next());}
    }
    static List<AsrEntityCorrector.Hypothesis> nbest(String utteranceId,String text){
        if(utteranceId==null||text==null)return List.of();
        synchronized(NBEST){var hit=NBEST.get(utteranceId+"\n"+text);return hit==null?List.of():hit;}
    }

    DeepgramAsrTransport(ObjectMapper json,DeepgramSttService service,Consumer<JsonNode> events,Consumer<String> failure)throws IOException {
        this(json,service,events,failure,Duration.ofSeconds(600),MAX_AUDIO_BYTES);
    }
    DeepgramAsrTransport(ObjectMapper json,DeepgramSttService service,Consumer<JsonNode> events,Consumer<String> failure,Duration wallLimit,long byteLimit)throws IOException {
        if(service==null||!service.isConfigured())throw new IOException("asr_unavailable");
        if(wallLimit.isNegative()||wallLimit.isZero()||wallLimit.compareTo(Duration.ofSeconds(600))>0||byteLimit<1||byteLimit>MAX_AUDIO_BYTES)throw new IllegalArgumentException("asr_limit");
        this.json=json;this.events=events;this.failure=failure;this.byteLimit=byteLimit;
        deadline.update(Mono.delay(wallLimit).subscribe(ignored->fail("ASR_CAPTURE_LIMIT")));
        wire.update(service.transcribePcm16Mono(audio.asFlux(),16000,"ko",this::connected)
                .subscribe(this::transcript,error->fail(failureReason(error)),this::completed));
    }
    private static String failureReason(Throwable error){
        String message=error.getMessage();
        if(message==null)return "ASR_STREAM_FAILED";
        return switch(message){
            case "deepgram:http_401","deepgram:http_403" -> "ASR_AUTH_FAILED";
            case "deepgram:http_402" -> "ASR_QUOTA_EXCEEDED";
            case "deepgram:http_429" -> "ASR_RATE_LIMITED";
            case "deepgram:http_400" -> "ASR_AUDIO_FORMAT_INVALID";
            case "deepgram:provider_error" -> "ASR_PROVIDER_FAILED";
            default -> message.matches("deepgram:http_[1-5][0-9]{2}")?"ASR_HTTP_"+message.substring(14)
                    :message.matches("deepgram:[a-z_]{1,36}")
                    ?"ASR_"+message.substring(9).toUpperCase(Locale.ROOT):"ASR_STREAM_FAILED";
        };
    }
    private void connected(){
        synchronized(this){if(closed.get()||finishing)return;ready=true;}
        var event=json.createObjectNode().put("type","ready");
        event.putObject("runtime").put("provider","deepgram").put("transport","java_ws").put("device","remote").put("reason","primary");
        if(!closed.get())events.accept(event);
    }
    @Override public void send(String line)throws IOException {
        synchronized(this){if(closed.get()||finishing||!ready)throw new IOException("asr_not_ready");}
        try {
            if(line==null||line.length()>12000)throw new IOException("asr_audio_limit");
            var frame=json.readTree(line);
            if(frame==null||!frame.path("seq").isIntegralNumber()||frame.path("seq").asLong()<0||!frame.path("pcm").isTextual())throw new IOException("asr_audio_invalid");
            byte[] bytes=Base64.getDecoder().decode(frame.path("pcm").asText());
            synchronized(this){
                if(closed.get()||finishing||!ready)throw new IOException("asr_not_ready");
                if(bytes.length==0||bytes.length>7680||bytes.length%640!=0||bytes.length>byteLimit-acceptedBytes-pendingBytes)throw new IOException("asr_audio_limit");
                pendingBytes+=bytes.length;
            }
            // Sink emission can synchronously deliver a transcript. Never hold this monitor across it.
            Sinks.EmitResult accepted=null;
            try{accepted=audio.tryEmitNext(bytes);}
            finally{synchronized(this){pendingBytes-=bytes.length;if(accepted==Sinks.EmitResult.OK)acceptedBytes+=bytes.length;}}
            if(accepted!=Sinks.EmitResult.OK)throw new IOException("asr_queue_unavailable");
            if(!closed.get())events.accept(json.createObjectNode().put("type","ack").put("seq",frame.path("seq").asLong()).put("scope","local_pcm_accepted"));
        } catch(Exception invalid) {fail("ASR_INPUT_UNAVAILABLE");throw new IOException("asr_input_unavailable");}
    }
    private void transcript(DeepgramSttService.Transcript result) {
        final JsonNode event;
        try{synchronized(this){event=transcriptEvent(result);}}
        catch(IllegalArgumentException invalid){fail("ASR_TRANSCRIPT_LIMIT");return;}
        if(event!=null&&!closed.get())events.accept(event);
    }
    /** Provider results remain in their serialized stream order; only state mutation is locked. */
    private JsonNode transcriptEvent(DeepgramSttService.Transcript result) {
        if(closed.get())return null;
        if("Results".equals(result.eventType())&&!result.alternatives().isEmpty())lastAlternatives=result.alternatives();
        if("SpeechStarted".equals(result.eventType()))return null;
        if("UtteranceEnd".equals(result.eventType())){
            boolean fresh=result.start()>utteranceEndThrough;if(fresh)utteranceEndThrough=result.start();
            if(fresh&&!segments.isEmpty()&&result.start()>=openSegmentStart&&result.start()>=confirmedWordThrough&&confirmedThrough>closedThrough){
                var words=segmentWords.values().stream().flatMap(List::stream).toList();
                var event=transcriptNode(String.join(" ",segments.values()),true,null,words,lastAlternatives);utterance++;
                closedThrough=Math.max(closedThrough,confirmedThrough);segments.clear();segmentWords.clear();openSegmentStart=-1;lastAlternatives=List.of();return event;
            }
            return null;
        }
        String text=result.transcript();
        if(text==null||text.length()>8192)throw new IllegalArgumentException("asr_transcript_limit");
        boolean timed=Double.isFinite(result.start())&&Double.isFinite(result.duration())&&result.start()>=0&&result.duration()>=0;
        double end=result.start()+result.duration();
        if(timed&&end<=closedThrough)return null;
        boolean confirmed=result.isFinal()||result.speechFinal();
        String identity=timed?result.start()+":"+result.duration():"untimed:"+text;
        if(confirmed&&!text.isBlank()){
            segments.putIfAbsent(identity,text);segmentWords.putIfAbsent(identity,result.words());
            if(timed){openSegmentStart=Math.max(openSegmentStart,result.start());confirmedThrough=Math.max(confirmedThrough,end);result.words().stream().mapToDouble(DeepgramSttService.Word::end).max().ifPresent(w->confirmedWordThrough=Math.max(confirmedWordThrough,w));}
        }
        if(segments.size()>128)throw new IllegalArgumentException("asr_transcript_limit");
        String assembled=String.join(" ",segments.values());
        if(!confirmed&&!text.isBlank())assembled=assembled.isBlank()?text:assembled+" "+text;
        if(assembled.length()>8192)throw new IllegalArgumentException("asr_transcript_limit");
        var words=new ArrayList<DeepgramSttService.Word>();segmentWords.values().forEach(words::addAll);
        if(!confirmed)words.addAll(result.words());
        if(words.size()>1024)throw new IllegalArgumentException("asr_transcript_limit");
        Double confidence=assembled.equals(text)?result.confidence():null;
        JsonNode event=null;
        if(result.speechFinal()){
            if(!assembled.isBlank()&&(timed||!assembled.equals(lastUntimedFinal))){event=transcriptNode(assembled,true,confidence,words,lastAlternatives);utterance++;lastUntimedFinal=assembled;}
            segments.clear();segmentWords.clear();openSegmentStart=-1;lastAlternatives=List.of();if(timed)closedThrough=Math.max(closedThrough,end);
        }else if(!assembled.isBlank()){if(!confirmed)lastUntimedFinal="";event=transcriptNode(assembled,false,confidence,words);}
        return event;
    }
    private JsonNode transcriptNode(String text,boolean complete,Double confidence,List<DeepgramSttService.Word> words){
        return transcriptNode(text,complete,confidence,words,List.of());
    }
    private JsonNode transcriptNode(String text,boolean complete,Double confidence,List<DeepgramSttService.Word> words,List<DeepgramSttService.Alternative> alternatives){
        String utteranceId="dg-"+utterance;
        var event=json.createObjectNode().put("type","transcript").put("utteranceId",utteranceId).put("revision",++revision).put("final",complete).put("text",text);
        if(confidence!=null)event.put("confidence",confidence);
        if(complete&&alternatives!=null&&!alternatives.isEmpty()){event.set("alternatives",json.valueToTree(alternatives));recordNbest(utteranceId,text,alternatives);}
        event.set("words",json.valueToTree(words));return event;
    }
    @Override public CompletableFuture<Void> finish(){
        boolean unavailable;
        synchronized(this){if(finishing||closed.get())return finished;unavailable=!ready;if(!unavailable)finishing=true;}
        if(unavailable){fail("ASR_FINISH_UNCONFIRMED");return finished;}
        deadline.update(Mono.delay(Duration.ofSeconds(3)).subscribe(ignored->fail("ASR_FINISH_TIMEOUT")));
        // Completing input invokes the existing service's CloseStream and terminal drain.
        if(audio.tryEmitComplete()!=Sinks.EmitResult.OK)fail("ASR_FINISH_UNCONFIRMED");
        return finished;
    }
    private void completed(){
        JsonNode event=null;boolean unexpected;
        synchronized(this){
            if(closed.get())return;
            unexpected=!finishing;
            if(!unexpected){
                // A drained final segment need not carry speech_final. Never promote an interim.
                if(!segments.isEmpty()){event=transcriptNode(String.join(" ",segments.values()),true,null,segmentWords.values().stream().flatMap(List::stream).toList(),lastAlternatives);utterance++;}
                if(!closed.compareAndSet(false,true))return;
            }
        }
        if(unexpected){fail("ASR_STREAM_ENDED");return;}
        dispose();
        try{if(event!=null)events.accept(event);}finally{finished.complete(null);}
    }
    private void fail(String reason){if(closed.compareAndSet(false,true)){dispose();finished.completeExceptionally(new IOException(reason));failure.accept(reason);}}
    private void dispose(){
        synchronized(this){segments.clear();segmentWords.clear();}
        deadline.dispose();wire.dispose();audio.tryEmitComplete();
    }
    @Override public CompletableFuture<Void> close(){if(closed.compareAndSet(false,true)){dispose();finished.completeExceptionally(new IOException("ASR_CANCELLED"));}return CompletableFuture.completedFuture(null);}
    @Override public boolean alive(){return !closed.get();}
    synchronized long acceptedBytes(){return acceptedBytes;}
}
