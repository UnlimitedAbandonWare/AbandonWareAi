package com.example.lms.assist;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.example.lms.api.PublicChatAdmissionGuard;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import java.time.Clock;
import java.security.SecureRandom;
import java.util.*;
import java.util.concurrent.*;

/** Focus owns its workers and deadlines; normal hint cancellation never reaches them. */
@Service
@ConditionalOnProperty(name="conversate.enabled",havingValue="true")
public class NovaFocusService implements AutoCloseable {
    private static final long MIN_ANSWER_TIMEOUT_MS = 3_000L;
    private static final long MAX_ANSWER_TIMEOUT_MS = 30_000L;

    static TimeBudget answerDeadline(TimeBudget inherited, long configuredTimeoutMs) {
        return inherited != null ? inherited
                : new TimeBudget(Math.min(MAX_ANSWER_TIMEOUT_MS, Math.max(MIN_ANSWER_TIMEOUT_MS, configuredTimeoutMs)));
    }

    private final String server=UUID.randomUUID().toString();
    private final NovaFocusHistoryService history;
    private final ObjectProvider<NovaFocusAnswer> answers;
    private final PublicChatAdmissionGuard admission;
    private final Clock clock;
    @org.springframework.beans.factory.annotation.Value("${conversate.focus.timeout-ms:8000}") private long focusTimeoutMs=8000;
    @Autowired(required=false) private FocusMemoryService memories;
    @Autowired(required=false) private com.example.lms.service.correction.TranscriptCorrectionService transcriptCorrection;
    @Autowired(required=false) private com.example.lms.service.correction.AsrEntityCorrectionService asrEntity;
    @Autowired(required=false) private JevDecisionAdvisor jevAdvisor;
    @Autowired(required=false) private com.example.lms.debug.DebugEventStore debugEvents;
    private final SecureRandom random=new SecureRandom();
    private final Map<String,Slot> scopes=new ConcurrentHashMap<>(),sessions=new ConcurrentHashMap<>();
    private final ThreadPoolExecutor workers=new ThreadPoolExecutor(2,2,0,TimeUnit.MILLISECONDS,new ArrayBlockingQueue<>(16),r->{var t=new Thread(r,"nova-focus-answer");t.setDaemon(true);return t;},new ThreadPoolExecutor.AbortPolicy());
    private final ScheduledExecutorService timer=Executors.newSingleThreadScheduledExecutor(r->{var t=new Thread(r,"nova-focus-clock");t.setDaemon(true);return t;});
    private final ExecutorService diagnosticWriter=new ThreadPoolExecutor(1,1,0,TimeUnit.MILLISECONDS,new ArrayBlockingQueue<>(64),r->{var t=new Thread(r,"nova-focus-diagnostics");t.setDaemon(true);return t;},new ThreadPoolExecutor.AbortPolicy());
    /** 확정 발화 교정 단발 레인 — 세션당 최대 2건(실행+대기)만 보류하고 나머지는 즉시 원문 경로로 되돌린다. */
    private final ExecutorService correctionLane=new ThreadPoolExecutor(1,1,0,TimeUnit.MILLISECONDS,new ArrayBlockingQueue<>(8),r->{var t=new Thread(r,"nova-focus-correction");t.setDaemon(true);return t;},new ThreadPoolExecutor.AbortPolicy());
    private final java.util.concurrent.atomic.AtomicLong diagnosticDropped=new java.util.concurrent.atomic.AtomicLong(),diagnosticFailed=new java.util.concurrent.atomic.AtomicLong();
    private static final class Slot {
        final String owner,channel;
        final boolean guest;
        long guestExpiresAt;
        final NovaFocusState state;
        String assistId;
        long epoch,lastSeen,settingsVersion;
        boolean busy;
        boolean suspended;
        Long room;
        String pendingTurn;
        String preparedRequestId;
        NovaFocusState.Request deadlineRequest;
        com.abandonware.ai.addons.budget.TimeBudget requestDeadline;
        boolean sharedAttemptBudget;
        String snapshotSourceHint="unknown";
        NovaFocusHistoryService.Context preparedContext;
        com.example.lms.service.AttachmentOwnerIdentity requestOwner;
        Map<String,Object> answerDiagnostics=Map.of();
        int correctionPending;
        long correctionEpoch;
        long inputSequence,acceptedInputOrder;
        final LinkedHashMap<String,Long> inputOrder=new LinkedHashMap<>();
        Map<String,Object> lastCorrection=Map.of();
        Observation observation;
        final ArrayDeque<NovaFocusHistoryService.Pair> recent=new ArrayDeque<>();
        // [WHY 2026-10-25] 두 턴 grounded 후속 컨텍스트의 세대 카운터 — followupContextEnabled 토글·stale in-flight 취소를 epoch 비교로 판정해 이전 컨텍스트가 새지 않게 한다.
        long followupContextEpoch;
        final LinkedHashMap<String,com.example.lms.service.ChatConversationContext.Transcript> finalized=new LinkedHashMap<>();
        long contextEpoch;
        Slot(String owner,String channel,String server,NovaFocusSettings settings){this.owner=owner;this.channel=channel;this.guest=GuestDemoIdentity.isGuest(owner);state=new NovaFocusState(server,settings);}
    }
    /** Server-bound opaque identity; never an authorization credential or a transcript hash. */
    private static final class Observation {
        final String ownerHash,sessionHash,serverInstanceHash,activationHash,requestHash;
        final long epoch,confirmedAt,startedNano=System.nanoTime();
        String turnHash;
        long answerNano;
        Map<String,Object> modelDiagnostic=Map.of();
        String failureExceptionClass,failureRootClass;
        boolean terminalRecorded;
        boolean closedRecorded;
        Observation(Slot s,String server,NovaFocusState.Request request,long now){
            ownerHash=hash(s.owner);sessionHash=hash(s.assistId);serverInstanceHash=hash(server);
            activationHash=hash(request.activationId());requestHash=hash(request.requestId());epoch=s.epoch;confirmedAt=now;
        }
    }
    private static String hash(String id){return id==null||id.isBlank()?null:com.example.lms.trace.SafeRedactor.hashValue(id);}
    private Map<String,Object> diagnostic(Slot s,Observation o,String stage,String outcome,String reason){
        if(o==null)return null;
        var row=new LinkedHashMap<String,Object>();
        row.put("stage",stage);row.put("outcome",outcome);
        row.put("reasonCode",reason!=null&&reason.matches("[a-z][a-z0-9_]{0,63}")?reason:"unknown");
        row.put("failurePhase",failurePhase(outcome,reason,o.modelDiagnostic));
        row.put("observedAtMs",stage.equals("focus_question_confirmed")?o.confirmedAt:clock.millis());
        row.put("ownerHash",o.ownerHash);row.put("sessionHash",o.sessionHash);row.put("serverInstanceHash",o.serverInstanceHash);
        row.put("activationHash",o.activationHash);row.put("requestHash",o.requestHash);row.put("turnHash",o.turnHash);
        row.put("epoch",o.epoch);row.put("currentEpoch",Objects.equals(o.sessionHash,hash(s.assistId))?s.epoch:null);
        row.put("answerVersion",s.state.view(clock.millis()).answerVersion());
        row.put("deviceHash",null);row.put("captureRun",null);row.put("connectionGeneration",null);
        row.put("latencyMs",stage.equals("focus_question_confirmed")?null:TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-o.startedNano));
        row.put("renderLatencyMs",stage.startsWith("focus_first_")||stage.equals("focus_presentation_done")?
            o.answerNano==0?null:TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-o.answerNano):null);
        row.put("clockDomain","server_monotonic");row.put("hardwareRenderedObserved",false);
        row.put("evidenceBoundary",stage.equals("focus_first_visible")||stage.equals("focus_presentation_done")?"dom_callback_only":"server_boundary");
        if(stage.equals("focus_terminal"))row.put("answerModel",o.modelDiagnostic);
        return Collections.unmodifiableMap(row);
    }
    /** Only explicit failure evidence classifies a phase; missing signals never imply a timeout. */
    static String failurePhase(String outcome,String reason,Map<String,Object> metadata){
        if(!Set.of("timeout","error","failed","rejected").contains(Objects.toString(outcome,"")))return "unknown";
        String known=switch(Objects.toString(reason,"")){
            case "queue_expired","focus_queue_expired"->"queue_expiry";
            case "search_budget","focus_search_budget","focus_search_budget_exhausted"->"search_budget";
            case "before_headers_timeout","chatgpt_oauth_before_headers_timeout"->"first_response_wait";
            case "read_stall","chatgpt_oauth_read_stall"->"read_stall";
            case "awaiting_terminal_timeout","chatgpt_oauth_awaiting_terminal_timeout"->"final_wait";
            case "poll_error","focus_poll_error"->"poll_error";
            default->"unknown";
        };
        if(!"unknown".equals(known))return known;
        if(Set.of("focus_grounding_publication_held","focus_search_attribution_unavailable").contains(Objects.toString(reason,""))
                &&metadata!=null&&Boolean.TRUE.equals(metadata.get("focus.search.budgetDenied"))
                &&"budget_denied_required_grounding".equals(metadata.get("focus.search.failureStage")))return "search_budget";
        // Only generic model-failure contracts permit transport metadata to refine the current reason.
        if(!Set.of("backend_timeout","llm_timeout","llm_non_replayable","llm_failed_unknown")
                .contains(Objects.toString(reason,"")))return "unknown";
        Object phase=metadata==null?null:metadata.get("focus.transport.phase");
        return switch(phase instanceof String value?value:""){
            case "before_headers_timeout"->"first_response_wait";
            case "read_stall"->"read_stall";
            case "awaiting_terminal_timeout"->"final_wait";
            default->"unknown";
        };
    }
    private Map<String,Object> terminalDiagnostic(Slot s,Observation o,String outcome,String reason){
        if(o==null||o.terminalRecorded)return null;
        o.terminalRecorded=true;return diagnostic(s,o,"focus_terminal",outcome,reason);
    }
    private Map<String,Object> closedDiagnostic(Slot s,String reason){
        var o=s.observation;if(o==null||o.closedRecorded)return null;
        o.closedRecorded=true;return diagnostic(s,o,"focus_lifecycle_closed",reason.endsWith("timeout")?"timeout":"closed",reason);
    }
    private void emitDiagnostic(Map<String,Object> row,String where){
        if(row==null||debugEvents==null)return;
        try{
            diagnosticWriter.execute(()->{
                try{
                    var packet=new LinkedHashMap<String,Object>(row);
                    packet.put("diagnosticDropped",diagnosticDropped.get());packet.put("diagnosticFailed",diagnosticFailed.get());
                    String fingerprint=String.valueOf(row.get("serverInstanceHash"))+row.get("ownerHash")+row.get("sessionHash")+
                        row.get("requestHash")+row.get("stage")+row.get("outcome");
                    debugEvents.emit(com.example.lms.debug.DebugProbeType.ORCHESTRATION,com.example.lms.debug.DebugEventLevel.INFO,
                        fingerprint,"[AWX][nova-focus] "+row.get("stage"),where,packet,null);
                }catch(RuntimeException unavailable){diagnosticFailed.incrementAndGet();}
            });
        }catch(RejectedExecutionException full){diagnosticDropped.incrementAndGet();}
    }
    @Autowired public NovaFocusService(NovaFocusHistoryService history,ObjectProvider<NovaFocusAnswer> answers,PublicChatAdmissionGuard admission){
        this(history,answers,admission,monotonicClock());
    }
    private static Clock monotonicClock(){
        final long origin=System.nanoTime();final java.time.Instant started=java.time.Instant.now();
        return new Clock(){
            public java.time.ZoneId getZone(){return java.time.ZoneOffset.UTC;}
            public Clock withZone(java.time.ZoneId zone){return this;}
            public java.time.Instant instant(){return started.plusNanos(System.nanoTime()-origin);}
        };
    }
    NovaFocusService(NovaFocusHistoryService history,ObjectProvider<NovaFocusAnswer> answers,PublicChatAdmissionGuard admission,Clock clock){
        this.history=history;this.answers=answers;this.admission=admission;this.clock=clock;
    }
    @PostConstruct void start(){timer.scheduleWithFixedDelay(()->{try{maintain();}catch(RuntimeException unavailable){/* A failed DB surface must not kill future ticks. */System.getLogger(NovaFocusService.class.getName()).log(System.Logger.Level.DEBUG,"focus maintain tick failed",unavailable);}},250,250,TimeUnit.MILLISECONDS);}
    /** A restarted provider may reuse utterance IDs without advancing the assist epoch. */
    void captureStarted(String owner,String assistId,long epoch,long captureRun){
        var s=sessions.get(assistId);if(s==null)return;
        synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch)return;
            s.correctionEpoch++;
            s.state.sourceNamespace(assistId+":"+epoch+":"+captureRun);
        }
    }
    /** Called at the existing producer binding, never from token-based lens reads. */
    public synchronized void attach(String owner,String channel,String assistId,long epoch) {
        String scope=NovaFocusHistoryService.scope(owner,channel);Slot s=scopes.get(scope);
        if(s==null){
            if(scopes.size()>=256)throw new IllegalStateException("focus_capacity");
            var settings=GuestDemoIdentity.isGuest(owner)?new NovaFocusHistoryService.Settings(0,GuestDemoIdentity.settings(400)):history.settings(owner,channel);
            if(!GuestDemoIdentity.isGuest(owner))history.recover(owner,channel);
            s=new Slot(owner,channel,server,settings.settings());s.settingsVersion=settings.settingsVersion();if(s.guest)s.guestExpiresAt=clock.millis()+GuestDemoIdentity.TTL_MS;scopes.put(scope,s);
        }
        synchronized(s){
            if(Objects.equals(s.assistId,assistId)&&epoch<s.epoch)return;
            if(!Objects.equals(s.assistId,assistId)||s.epoch!=epoch){
                // The assist binding owns conversation lifetime; an audio segment only fences ASR.
                if(!Objects.equals(s.assistId,assistId)){
                    if(s.assistId!=null)sessions.remove(s.assistId,s);
                    if(!s.suspended)cancel(s,"session_changed");
                    clearTranscript(s);
                }
                s.assistId=assistId;s.epoch=epoch;s.state.sourceNamespace(assistId+":"+epoch);sessions.put(assistId,s);
                if(transcriptCorrection!=null)transcriptCorrection.reset(scope);
            }
            if(s.suspended){s.suspended=false;byte[] ticket=new byte[32];random.nextBytes(ticket);s.state.resume(HexFormat.of().formatHex(ticket),clock.millis());}
            s.lastSeen=clock.millis();
        }
    }
    /** Called only with a server-derived model principal, separately from the Display ownership key. */
    public synchronized void attach(String owner,String channel,String assistId,long epoch,com.example.lms.service.AttachmentOwnerIdentity requestOwner){
        attach(owner,channel,assistId,epoch);
        var s=owned(owner,assistId,epoch);
        synchronized(s){s.requestOwner=requestOwner;}
    }
    synchronized void attachGuest(GuestDemoIdentity.Session registered){
        if(registered.expiresAt<=clock.millis())throw new IllegalArgumentException("focus_session_stale");
        attach(registered.owner(),"guest-demo",registered.assistId,1);
        var slot=sessions.get(registered.assistId);synchronized(slot){slot.guestExpiresAt=registered.expiresAt;}
    }
    private Slot owned(String owner,String assistId,long epoch){
        var s=sessions.get(assistId);if(s==null||!s.owner.equals(owner)||s.epoch!=epoch||(s.guest&&clock.millis()>=s.guestExpiresAt))throw new IllegalArgumentException("focus_session_stale");return s;
    }
    public void defaultTarget(String owner,String assistId,long epoch,String target){
        var s=owned(owner,assistId,epoch);synchronized(s){s.state.defaultTarget(target);}
    }
    public NovaFocusHistoryService.Settings settings(String owner,String assistId,long epoch){
        var s=owned(owner,assistId,epoch);return s.guest?new NovaFocusHistoryService.Settings(s.settingsVersion,s.state.settings):history.settings(owner,s.channel);
    }
    /** jev reports the server-owned decision-signal mode; clients display it, never set it. */
    public record LocalStore(String cacheScope,long settingsVersion,NovaFocusSettings settings,Map<String,Object> jev){
        public LocalStore(String cacheScope,long settingsVersion,NovaFocusSettings settings){this(cacheScope,settingsVersion,settings,Map.of());}
    }
    public LocalStore localStore(String owner,String assistId,long epoch){
        var s=owned(owner,assistId,epoch);var value=settings(owner,assistId,epoch);
        var jev=jevAdvisor==null?Map.<String,Object>of("mode","off","configured",false,"reason","jev_unavailable","callsAllowed",false):jevAdvisor.status();
        return new LocalStore(NovaFocusHistoryService.digest("local-cache:"+NovaFocusHistoryService.scope(owner,s.channel)),value.settingsVersion(),value.settings(),jev);
    }
    public boolean inputAccepted(String owner,String assistId,long epoch,String request,String text){
        var s=owned(owner,assistId,epoch);NovaFocusState.validateManualInput(request,text);
        return !s.guest&&history.knownRequest(owner,s.channel,NovaFocusState.typedRequestId(request),text.strip());
    }
    public NovaFocusHistoryService.Settings configure(String owner,String assistId,long epoch,long expected,NovaFocusSettings value){
        var s=owned(owner,assistId,epoch);
        synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch||(s.guest&&clock.millis()>=s.guestExpiresAt))throw new IllegalArgumentException("focus_session_stale");
            if(s.guest){if(expected!=s.settingsVersion)throw new IllegalArgumentException("focus_settings_conflict");return applyStoredSettings(s,new NovaFocusHistoryService.Settings(s.settingsVersion+1,GuestDemoIdentity.settings(value.answerLengthChars()==null?400:value.answerLengthChars())));}
            return applyStoredSettings(s,history.settings(owner,s.channel,expected,value));}
    }
    public NovaFocusHistoryService.Settings configurePatch(String owner,String assistId,long epoch,long expected,com.fasterxml.jackson.databind.JsonNode patch){
        var s=owned(owner,assistId,epoch);
        synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch||(s.guest&&clock.millis()>=s.guestExpiresAt))throw new IllegalArgumentException("focus_session_stale");
            if(s.guest){if(patch==null||!patch.isObject()||patch.size()!=1||!patch.path("answerLengthChars").isIntegralNumber()||!patch.path("answerLengthChars").canConvertToInt())throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");return configure(owner,assistId,epoch,expected,GuestDemoIdentity.settings(patch.path("answerLengthChars").intValue()));}
            return applyStoredSettings(s,history.settingsPatch(owner,s.channel,expected,patch));}
    }
    private NovaFocusHistoryService.Settings applyStoredSettings(Slot s,NovaFocusHistoryService.Settings stored){
        boolean disabled=s.state.settings.enabled()&&!stored.settings().enabled();
        boolean consentChanged=s.state.settings.effectiveRecallEnabled()!=stored.settings().effectiveRecallEnabled()
            ||s.state.settings.effectiveRememberFactsEnabled()!=stored.settings().effectiveRememberFactsEnabled();
        boolean recentDisabled=s.state.settings.recentContextOrDefault().enabled()&&!stored.settings().recentContextOrDefault().enabled();
        // [WHY 2026-10-25] followupContextEnabled 토글 즉시 epoch 증가+recent 초기화 — 꺼지는 순간 이전 턴의 주제·grounding 컨텍스트를 단절하고, 진행 중 턴은 epoch 불일치로 기록이 억제된다.
        boolean followupChanged=s.state.settings.followupContextEnabledOrDefault()!=stored.settings().followupContextEnabledOrDefault();
        if(followupChanged){s.followupContextEpoch++;s.recent.clear();}
        s.state.configure(stored.settings(),clock.millis());s.settingsVersion=stored.settingsVersion();
        if(transcriptCorrection!=null)transcriptCorrection.reset(NovaFocusHistoryService.scope(s.owner,s.channel));
        if(disabled||consentChanged){cancel(s,disabled?"focus_disabled":"memory_consent_changed");clearTranscript(s);}
        else if(recentDisabled)clearTranscript(s); // Already accepted questions keep their immutable input.
        pruneTranscript(s,clock.millis());
        return stored;
    }

    public NovaFocusHistoryService.Page history(String owner,String assistId,long epoch,Long before,int limit){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");return history.page(owner,s.channel,before,limit);
    }
    public List<FocusMemoryService.Fact> memoryList(String owner,String assistId,long epoch){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");if(memories==null)throw new IllegalStateException("focus_memory_unavailable");
        return memories.list(owner,s.channel);
    }
    /** Owner-bound retrieval proof without raw evidence or a chat-generation call. */
    public record MemorySearch(String status,String retrievalMode,int vectorHits,int graphHits,int evidenceCount,String degradationReason,int pinnedHits){
        public MemorySearch(String status,String mode,int vectors,int graphs,int count,String reason){this(status,mode,vectors,graphs,count,reason,0);}
    }
    public MemorySearch memorySearch(String owner,String assistId,long epoch,String question){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");if(memories==null)throw new IllegalStateException("focus_memory_unavailable");
        if(question==null||question.isBlank()||question.getBytes(java.nio.charset.StandardCharsets.UTF_8).length>1200)
            throw new IllegalArgumentException("invalid_memory_query");
        var scope=memories.scope(owner,s.channel);
        var r=memories.retrieve(scope,question,()->{synchronized(s){return sessions.get(assistId)==s&&s.epoch==epoch;}});
        return new MemorySearch(r.status().name(),r.retrievalMode(),r.vectorHits(),r.graphHits(),r.evidence().size(),r.degradationReason(),r.pinnedHits());
    }
    public FocusMemoryService.Fact memorySave(String owner,String assistId,long epoch,FocusMemoryService.Edit edit){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");if(memories==null)throw new IllegalStateException("focus_memory_unavailable");
        synchronized(s){var result=memories.save(owner,s.channel,edit);cancel(s,"memory_changed");return result;}
    }
    public void memoryDelete(String owner,String assistId,long epoch,String source,long revision,long consent){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");if(memories==null)throw new IllegalStateException("focus_memory_unavailable");
        synchronized(s){memories.delete(owner,s.channel,source,revision,consent);cancel(s,"memory_changed");}
    }
    /** Request identity is not known at open; the session-level start row carries only boundary hashes. */
    private Map<String,Object> startDiagnostic(Slot s){
        var row=new LinkedHashMap<String,Object>();
        row.put("stage","focus_started");row.put("outcome","open");row.put("reasonCode","none");
        row.put("observedAtMs",clock.millis());
        row.put("ownerHash",hash(s.owner));row.put("sessionHash",hash(s.assistId));row.put("serverInstanceHash",hash(server));
        row.put("epoch",s.epoch);row.put("currentEpoch",s.epoch);
        row.put("clockDomain","server_monotonic");row.put("hardwareRenderedObserved",false);
        row.put("evidenceBoundary","server_boundary");
        return Collections.unmodifiableMap(row);
    }
    public NovaFocusState.View open(String owner,String assistId,long epoch,String target) {
        return open(owner,assistId,epoch,target,null);
    }
    public NovaFocusState.View open(String owner,String assistId,long epoch,String target,String kind) {return open(owner,assistId,epoch,target,kind,null);}
    public NovaFocusState.View open(String owner,String assistId,long epoch,String target,String kind,String gestureRequestId) {
        var s=owned(owner,assistId,epoch);
        if(s.guest&&"CAMERA".equals(kind))throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");
        if(kind!=null&&!"NOVA".equals(kind)&&!"CAMERA".equals(kind))throw new IllegalArgumentException("invalid_focus_request");
        if(answers.getIfAvailable()==null)throw new IllegalStateException("focus_answer_unavailable");
        long openingCorrectionEpoch;String openingActivation;boolean openingActive;
        synchronized(s){validateGestureRequest(s,owner,assistId,epoch,"CAMERA".equals(kind)?"devin":"nova",gestureRequestId);openingCorrectionEpoch=s.correctionEpoch;openingActivation=s.state.activation();openingActive=s.state.active();}
        Long room=s.guest?null:history.open(owner,s.channel);
        Map<String,Object> started;NovaFocusState.View view;
        synchronized(s){validateGestureRequest(s,owner,assistId,epoch,"CAMERA".equals(kind)?"devin":"nova",gestureRequestId);if(s.correctionEpoch!=openingCorrectionEpoch||!Objects.equals(s.state.activation(),openingActivation)||s.state.active()!=openingActive)throw new IllegalArgumentException("focus_session_stale");if(gestureRequestId!=null)s.state.clearGesture();s.room=room;boolean wasActive=s.state.active(),wasInFlight=s.state.inFlight();s.state.open(clock.millis(),target,kind);cancelReplacedRequest(s,wasInFlight);if(!wasActive)s.correctionEpoch++;s.lastSeen=clock.millis();started=startDiagnostic(s);view=s.state.view(clock.millis());}
        emitDiagnostic(started,"NovaFocusService.open");
        return view;
    }
    private void validateGestureRequest(Slot s,String owner,String assistId,long epoch,String expectedPick,String requestId){
        if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch||(s.suspended&&(requestId!=null||!"close".equals(expectedPick))))throw new IllegalArgumentException("focus_session_stale");
        if(requestId==null)return;
        if(!requestId.matches("gesture-[0-9]{1,18}"))throw new IllegalArgumentException("invalid_focus_request");
        var gesture=s.state.view(clock.millis()).gesture();
        if(!gesture.enabled())throw new IllegalArgumentException("focus_request_stale");
        if(gesture.seq()!=Long.parseLong(requestId.substring(8))||!Objects.equals(gesture.pick(),expectedPick))throw new IllegalArgumentException("focus_request_stale");
    }
    /** 안경 손짓 선택을 바인딩된 생산자 폴링에 실어 보낸다. 개발자 설정이 꺼져 있으면 무시하고, 세션 없으면 거절한다. */
    public Map<String,Object> gesture(String owner,String assistId,long epoch,String pick){
        var s=sessions.get(assistId);
        if(s==null||!s.owner.equals(owner)||s.epoch!=epoch)return Map.of("accepted",false,"reason","focus_unavailable");
        synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch)return Map.of("accepted",false,"reason","focus_unavailable");
            if(pick==null||(!Set.of("nova","devin","close","luna").contains(pick)&&!pick.startsWith("luna-script-")))return Map.of("accepted",false,"reason","gesture_pick_invalid");
            if(!s.state.settings.gestureTriggerEnabledOrDefault())return Map.of("accepted",false,"reason","gesture_trigger_disabled");
            // 텔레프롬프터와 Focus는 명시적 모드 전환에서 기존 취소 경로로 상호 배제한다.
            if("luna".equals(pick)){
                if(!s.state.settings.lunaEnabledOrDefault())return Map.of("accepted",false,"reason","luna_disabled");
                if(s.state.active()){cancel(s,"luna_switched");clearTranscript(s);}
                s.state.lunaOpen(clock.millis());s.lastSeen=clock.millis();
                return Map.of("accepted",true,"pick",pick);
            }
            if(pick!=null&&pick.startsWith("luna-script-")){
                if(!s.state.settings.lunaEnabledOrDefault())return Map.of("accepted",false,"reason","luna_disabled");
                int idx;try{idx=Integer.parseInt(pick.substring("luna-script-".length()));}catch(NumberFormatException e){return Map.of("accepted",false,"reason","gesture_pick_invalid");}
                if(idx<0||idx>=s.state.settings.lunaScriptsOrDefault().size())return Map.of("accepted",false,"reason","luna_script_invalid");
                if(idx!=s.state.lunaScriptIndex()){
                    var patch=com.fasterxml.jackson.databind.node.JsonNodeFactory.instance.objectNode().put("lunaScriptIndex",idx);
                    var stored=history.settingsPatch(owner,s.channel,s.settingsVersion,patch);
                    applyStoredSettings(s,stored);
                }
                s.lastSeen=clock.millis();
                return Map.of("accepted",true,"pick",pick,"scriptIndex",idx);
            }
            if(!Set.of("nova","devin","close").contains(pick))return Map.of("accepted",false,"reason","gesture_pick_invalid");
            s.state.queueGesture(pick,clock.millis());s.lastSeen=clock.millis();
            return Map.of("accepted",true,"pick",pick);
        }
    }
    private static void rememberInputOrder(Slot s,String source){
        if(s.inputOrder.containsKey(source))return;
        s.inputOrder.put(source,++s.inputSequence);
        while(s.inputOrder.size()>128)s.inputOrder.remove(s.inputOrder.keySet().iterator().next());
    }
    public void input(String owner,String assistId,long epoch,String request,String text){
        var s=owned(owner,assistId,epoch);synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch||s.suspended||(s.guest&&clock.millis()>=s.guestExpiresAt))throw new IllegalArgumentException("focus_session_stale");
            s.state.validateTyped(request,text);
            if(!s.guest&&history.knownRequest(owner,s.channel,NovaFocusState.typedRequestId(request),text.strip()))s.state.alreadyAccepted();
            else {s.state.typed(request,text,clock.millis());rememberInputOrder(s,"request:"+NovaFocusState.typedRequestId(request));}
            s.lastSeen=clock.millis();
        }
    }
    /** 확정된 질문의 단발 촬영 명령. 생산자 폴링 응답에만 실리며 구독자에게는 내려가지 않는다. */
    public NovaFocusState.Command snapshotCommand(String owner,String assistId,long epoch,long now){
        var s=sessions.get(assistId);if(s==null||!s.owner.equals(owner)||s.epoch!=epoch)return null;
        synchronized(s){return s.state.pendingCommand(now,s.settingsVersion);}
    }
    public Map<String,Object> snapshotClaim(String owner,String assistId,long epoch,String requestId,String captureId){
        return snapshotClaim(owner,assistId,epoch,requestId,captureId,null);
    }
    public Map<String,Object> snapshotClaim(String owner,String assistId,long epoch,String requestId,String captureId,String source){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");
        // source별 최초 claim만 granted=true — 합류/만료/불일치는 로컬 촬영을 시작하지 않는다.
        synchronized(s){return switch(s.state.claimSnapshot(requestId,captureId,source,clock.millis())){
            case NovaFocusState.CLAIM_GRANTED -> Map.of("claimed",true,"granted",true);
            case NovaFocusState.CLAIM_JOINED -> Map.of("claimed",true,"granted",false);
            default -> Map.of("claimed",false,"granted",false,"reason","snapshot_stale");};}
    }
    public Map<String,Object> snapshotResult(String owner,String assistId,long epoch,String requestId,String captureId,
                                             String imageBase64,String imageMediaType,String error){
        return snapshotResult(owner,assistId,epoch,requestId,captureId,imageBase64,imageMediaType,error,null);
    }
    public Map<String,Object> snapshotResult(String owner,String assistId,long epoch,String requestId,String captureId,
                                             String imageBase64,String imageMediaType,String error,String source){
        return snapshotResult(owner,assistId,epoch,requestId,captureId,imageBase64,imageMediaType,error,source,null);
    }
    public Map<String,Object> snapshotResult(String owner,String assistId,long epoch,String requestId,String captureId,
                                             String imageBase64,String imageMediaType,String error,String source,Map<String,Object> captureMetrics){
        var s=owned(owner,assistId,epoch);if(s.guest)throw GuestDemoIdentity.failure(org.springframework.http.HttpStatus.FORBIDDEN,"guest_forbidden");
        synchronized(s){
            if(error!=null&&!error.isBlank()){
                String code=error.matches("[a-z0-9_]{1,40}")?error:"snapshot_failed";
                return Map.of("accepted",false,"failed",s.state.failSnapshot(requestId,captureId,source,code,clock.millis()));
            }
            int outcome=s.state.acceptSnapshot(requestId,captureId,source,imageBase64,imageMediaType,clock.millis());
            if(outcome==NovaFocusState.SNAPSHOT_ACCEPTED){
                s.snapshotSourceHint=source!=null&&source.matches("[a-z]{1,12}")&&Set.of("watch","glasses","phone").contains(source)?source:"unknown";
                var row=new LinkedHashMap<String,Object>(Map.of("stage","focus_snapshot_accepted","outcome","accepted","reasonCode","none",
                    "requestHash",hash(requestId),"sessionHash",hash(assistId),"ownerHash",hash(owner),
                    "serverInstanceHash",hash(server),"sourceHint",s.snapshotSourceHint));
                row.put("captureHash",hash(captureId));row.put("epoch",epoch);
                var measured=sanitizedCaptureMetrics(captureMetrics);
                if(!measured.isEmpty()){row.put("clientCaptureMetrics",measured);row.put("clientCaptureClock","browser_monotonic");}
                emitDiagnostic(row,"NovaFocusService.snapshotResult");
            }
            return switch(outcome){
                case NovaFocusState.SNAPSHOT_ACCEPTED -> Map.of("accepted",true,"duplicate",false);
                case NovaFocusState.SNAPSHOT_DUPLICATE -> Map.of("accepted",true,"duplicate",true);
                default -> Map.of("accepted",false,"reason","snapshot_stale");
            };
        }
    }
    private static Map<String,Long> sanitizedCaptureMetrics(Map<String,Object> metrics){
        if(metrics==null||metrics.isEmpty())return Map.of();
        var safe=new LinkedHashMap<String,Long>();
        for(String key:List.of("cameraReadyMs","frameReadyMs","resizeMs","blackCheckMs","encodeMs","reencodeMs","cameraHeldMs","encodedChars","decodedBytes")){
            Object raw=metrics.get(key);if(!(raw instanceof Number number))continue;
            double value=number.doubleValue();long limit=key.equals("encodedChars")?546136:key.equals("decodedBytes")?409600:30000;
            if(Double.isFinite(value)&&value>=0&&value<=limit&&value==Math.rint(value)
                &&(!(key.equals("encodedChars")||key.equals("decodedBytes"))||value>0))safe.put(key,(long)value);
        }
        return Map.copyOf(safe);
    }
    /** Hot ASR path: no DB/provider call and no hint-side executor/cancellation. */
    public boolean audio(String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance){
        return audio(owner,assistId,epoch,utterance,false,false,null,-1);
    }
    /** Saved Conversate auto mode yields only to the currently active Focus activation. */
    public boolean audioIfActive(String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance){
        return audio(owner,assistId,epoch,utterance,false,true,null,-1);
    }
    /** 교정 지연 재진입은 corrected=true로 한 번만 허용해 재귀 교정을 막는다. */
    private boolean audio(String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance,boolean corrected,boolean activeOnly,String expectedActivation,long expectedCorrectionEpoch){
        var s=sessions.get(assistId);if(s==null)return false;
        synchronized(s){
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch
                    ||corrected&&s.inputOrder.getOrDefault(s.state.sourceId(utterance),0L)<s.acceptedInputOrder
                    ||expectedCorrectionEpoch>=0&&expectedCorrectionEpoch!=s.correctionEpoch
                    ||activeOnly&&(!s.state.active()||expectedActivation!=null&&!expectedActivation.equals(s.state.activation())))return false;
            long now=clock.millis();s.lastSeen=now;
            if(!corrected){if(!s.state.providerInput(utterance))return s.state.active();rememberInputOrder(s,s.state.sourceId(utterance));rememberFinal(s,utterance,now);}
            if(!corrected&&maybeCorrect(s,owner,assistId,epoch,utterance,s.state.active()?s.state.activation():null))return true;
            boolean wasActive=s.state.active(),wasInFlight=s.state.inFlight();
            boolean consumed=s.state.input(utterance,now);
            if(s.state.active())cancelReplacedRequest(s,wasInFlight);
            if(wasActive&&!s.state.active()){boolean luna=s.state.view(now).luna()!=null&&s.state.view(now).luna().active();try{cancel(s,s.state.view(now).reason());}finally{clearTranscript(s);}if(luna)s.state.lunaOpen(now);}
            else rememberFinal(s,utterance,now);
            return consumed;
        }
    }
    private static void clearTranscript(Slot s){s.finalized.clear();s.contextEpoch++;}
    private static void pruneTranscript(Slot s,long now){
        var policy=s.state.settings.recentContextOrDefault();
        if(!policy.enabled()){s.finalized.clear();return;}
        s.finalized.values().removeIf(t->now-t.capturedAt()>=policy.maxAgeSeconds()*1000L);
        while(s.finalized.size()>policy.maxUtterances()||com.example.lms.service.ChatConversationContext.transcriptTokens(s.finalized.values())>policy.tokenBudget())
            s.finalized.remove(s.finalized.keySet().iterator().next());
    }
    private static void rememberFinal(Slot s,ConversateQuestionPolicy.Utterance u,long now){
        pruneTranscript(s,now);
        if(!s.state.settings.recentContextOrDefault().enabled()||!u.isFinal()||u.text().isBlank())return;
        String source=s.state.sourceId(u);var old=s.finalized.get(source);
        if(old!=null&&u.revision()<=old.revision())return;
        // Capture-time ordering and expiry do not slide when a final span is corrected.
        long capturedAt=old==null?now:old.capturedAt();
        var empty=new com.example.lms.service.ChatConversationContext.Transcript(source,u.revision(),capturedAt,s.contextEpoch,"","UNKNOWN");
        int tokenBudget=s.state.settings.recentContextOrDefault().tokenBudget();
        int textBudget=tokenBudget-com.example.lms.service.ChatConversationContext.transcriptTokens(List.of(empty));
        com.example.lms.service.ChatConversationContext.Transcript clipped;
        int encodedSize;
        do{
            clipped=new com.example.lms.service.ChatConversationContext.Transcript(source,u.revision(),
                capturedAt,s.contextEpoch,NovaFocusHistoryService.memoryClip(u.text(),textBudget),"UNKNOWN");
            encodedSize=com.example.lms.service.ChatConversationContext.transcriptTokens(List.of(clipped));
            textBudget=Math.max(0,textBudget-Math.max(1,encodedSize-tokenBudget));
        }while(encodedSize>tokenBudget);
        s.finalized.put(source,clipped);
        pruneTranscript(s,now);
    }
    /** 포커스에 귀속된 확정 발화만 교정 레인으로 넘긴다 — 건너뛰기 판정은 즉시 원문 경로로 되돌린다. */
    private boolean maybeCorrect(Slot s,String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance u,String expectedActivation){
        var svc=transcriptCorrection;if(svc==null||u==null)return false;
        var cfg=s.state.settings.transcriptCorrectionOrDefault();
        if(!cfg.enabled()||s.correctionPending>=2)return false;
        var words=commandWords(s.state.settings);
        boolean bound=s.state.active();
        if(!bound&&u.text()!=null)for(String w:words)if(NovaWakeMatcher.find(u.text(),w).isPresent()){bound=true;break;}
        pruneTranscript(s,clock.millis());
        var recent=s.finalized.values().stream().filter(t->!t.sourceId().equals(s.state.sourceId(u)))
            .map(com.example.lms.service.ChatConversationContext.Transcript::text).toList();
        // Raw provider word confidence (Deepgram); missing stays missing and is never synthesized.
        List<Double> wordConfidence=u.words()==null?List.of():u.words().stream().map(w->w==null?null:w.confidence()).filter(Objects::nonNull).toList();
        var req=new com.example.lms.service.correction.TranscriptCorrectionService.Request(u.isFinal(),bound,words,recent,wordConfidence);
        String key=NovaFocusHistoryService.scope(s.owner,s.channel);
        var early=svc.evaluate(key,u.text(),cfg,req);
        if(early!=null){s.lastCorrection=early.trace();return false;}
        long expectedCorrectionEpoch=s.correctionEpoch;
        s.correctionPending++;
        try{correctionLane.execute(()->runCorrection(s,owner,assistId,epoch,u,cfg,req,expectedActivation,expectedCorrectionEpoch));}
        catch(RejectedExecutionException full){s.correctionPending--;return false;}
        return true;
    }
    private void runCorrection(Slot s,String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance u,
                               NovaFocusSettings.TranscriptCorrection cfg,com.example.lms.service.correction.TranscriptCorrectionService.Request req,String expectedActivation,long expectedCorrectionEpoch){
        var svc=transcriptCorrection;
        com.example.lms.service.correction.TranscriptCorrectionService.Result result=null;
        if(svc!=null)try{result=svc.correct(NovaFocusHistoryService.scope(s.owner,s.channel),u.text(),cfg,req);}
            catch(RuntimeException failure){/* 아래에서 안전한 원문 결과로 대체한다. */System.getLogger(NovaFocusService.class.getName()).log(System.Logger.Level.DEBUG,"focus transcript correction failed",failure);}
        if(result==null)result=new com.example.lms.service.correction.TranscriptCorrectionService.Result(
            u.text(),"error","service_exception",cfg.model()==null?"":cfg.model(),0,null,null,false,0,false,false);
        synchronized(s){
            s.correctionPending--;
            if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch
                    ||s.inputOrder.getOrDefault(s.state.sourceId(u),0L)<s.acceptedInputOrder
                    ||expectedCorrectionEpoch!=s.correctionEpoch
                    ||expectedActivation!=null&&(!s.state.active()||!expectedActivation.equals(s.state.activation())))return;
            s.lastCorrection=result.trace();
            if(result.pauseTriggered())s.state.advise("correction_paused");
        }
        if(result.attempted())emitDiagnostic(correctionDiagnostic(s,result),"NovaFocusService.audio");
        var next=new ConversateQuestionPolicy.Utterance(u.utteranceId(),u.questionId(),u.revision(),u.isFinal(),
            result.text(),u.confidence(),u.words());
        audio(owner,assistId,epoch,next,true,expectedActivation!=null,expectedActivation,expectedCorrectionEpoch);
    }
    private Map<String,Object> correctionDiagnostic(Slot s,com.example.lms.service.correction.TranscriptCorrectionService.Result r){
        var row=new LinkedHashMap<String,Object>();
        row.put("stage","focus_transcript_correction");row.put("outcome",r.outcome());
        String reason=r.reason()==null?"none":r.reason().replace('-','_');
        row.put("reasonCode",reason.matches("[a-z][a-z0-9_]{0,63}")?reason:"unknown");
        row.put("observedAtMs",clock.millis());row.put("epoch",s.epoch);
        row.put("ownerHash",hash(s.owner));row.put("sessionHash",hash(s.assistId));row.put("serverInstanceHash",hash(server));
        r.trace().forEach((k,v)->{if(v!=null)row.put("correction."+k,v);});
        return Collections.unmodifiableMap(row);
    }
    /** Called only from the existing Conversate worker; raw captions/context remain unchanged. */
    String correctConversate(String owner,String assistId,long epoch,String original,List<String> context){
        var s=sessions.get(assistId);var svc=transcriptCorrection;var entity=asrEntity;
        if(s==null||(svc==null&&entity==null))return original;
        NovaFocusSettings.TranscriptCorrection cfg;List<String> words;
        synchronized(s){if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch)return original;
            cfg=s.state.settings.transcriptCorrectionOrDefault();words=commandWords(s.state.settings);}
        // 사전 엔티티 게이트가 제공자 호출(TCS/Gemini)보다 먼저: 해소된 고유명에는 외부 호출을 붙이지 않는다.
        long entityBegan=System.nanoTime();int entityDecisions=0;long entityApplied=0;String gated=original;
        if(entity!=null&&!"off".equals(entity.mode()))try{
            var er=entity.evaluate(original,context,List.of());
            if(er!=null){entityDecisions=er.decisions()==null?0:er.decisions().size();
                if("on".equals(entity.mode())&&er.changed()){gated=er.text();entityApplied=er.applied();}}
        }catch(RuntimeException failure){gated=original;}
        long entityMs=(System.nanoTime()-entityBegan)/1_000_000L;
        if(entityApplied>0){correctionGateLog("entity_applied",entityDecisions,entityApplied,entityMs,0,original);return gated;}
        if(svc==null||!cfg.enabled()){correctionGateLog(svc==null?"tcs_absent":"tcs_disabled",entityDecisions,0,entityMs,0,original);return gated;}
        try{
            var req=new com.example.lms.service.correction.TranscriptCorrectionService.Request(true,true,words,context,List.of());
            var result=svc.correct(NovaFocusHistoryService.scope(owner,s.channel),gated,cfg,req);
            correctionGateLog("tcs_called",entityDecisions,0,entityMs,result==null?0:result.latencyMs(),original);
            return result==null||result.text()==null?gated:result.text();
        }catch(RuntimeException failure){return gated;}
    }
    /** 해시·ms·개수만 — 전사 텍스트는 로그에 싣지 않는다. */
    private void correctionGateLog(String outcome,int decisions,long applied,long entityMs,long tcsMs,String original){
        var log=System.getLogger("awx.asr-entity");
        if(!log.isLoggable(System.Logger.Level.INFO))return;
        log.log(System.Logger.Level.INFO,String.format(java.util.Locale.ROOT,
            "[AWX][asr-entity] surface=meta_voice stage=focus_gate outcome=%s decisions=%d applied=%d entityMs=%d tcsMs=%d orig=%s",
            outcome,decisions,applied,entityMs,tcsMs,hash(original)));
    }
    /** Search-safety lane for the Conversate worker: keeps the raw ASR question visible next to a corrected one when enabled. */
    List<String> answerContext(List<String> context,String original,String corrected){
        var svc=transcriptCorrection;
        if(svc==null)return context;
        try{return svc.answerContext(context,original,corrected);}catch(RuntimeException failure){return context;}
    }
    private static List<String> commandWords(NovaFocusSettings st){
        var words=new ArrayList<String>();
        words.addAll(st.wakeWords());
        if(st.exitWordOrDefault()!=null)words.add(st.exitWordOrDefault());
        words.add(st.lunaWordOrDefault());
        words.addAll(st.cameraWakeWords());
        return List.copyOf(new LinkedHashSet<>(words));
    }
    public boolean active(String assistId){var s=sessions.get(assistId);if(s==null)return false;synchronized(s){return s.state.active();}}
    public Map<String,Object> diagnostics(String owner,String assistId,long epoch){
        var s=owned(owner,assistId,epoch);synchronized(s){var result=new LinkedHashMap<>(s.state.diagnostics());result.put("busy",s.busy);
            pruneTranscript(s,clock.millis());result.put("recentFinalCount",s.finalized.size());result.put("contextEpoch",s.contextEpoch);
            result.put("answerModel",s.answerDiagnostics);result.put("diagnosticDropped",diagnosticDropped.get());
            result.put("transcriptCorrection",s.lastCorrection);result.put("correctionPending",s.correctionPending);
            result.put("snapshot.sourceHint",s.snapshotSourceHint);
            result.put("diagnosticFailed",diagnosticFailed.get());return Map.copyOf(result);}
    }
    public NovaFocusState.View view(String owner,String assistId,long epoch){
        var s=sessions.get(assistId);if(s==null||!s.owner.equals(owner)||s.epoch!=epoch||(s.guest&&clock.millis()>=s.guestExpiresAt))return null;
        synchronized(s){if(sessions.get(assistId)!=s||!s.owner.equals(owner)||s.epoch!=epoch||(s.guest&&clock.millis()>=s.guestExpiresAt))return null;return s.state.view(clock.millis());}
    }
    public void close(String owner,String assistId,long epoch,String reason){close(owner,assistId,epoch,reason,null); }
    public void close(String owner,String assistId,long epoch,String reason,String gestureRequestId){
        var s=owned(owner,assistId,epoch);synchronized(s){validateGestureRequest(s,owner,assistId,epoch,"close",gestureRequestId);try{cancel(s,reason);}finally{clearTranscript(s);}}
    }
    /** Explicit conversation reset keeps capture and the producer binding alive. */
    void resetContext(String owner,String assistId,long epoch){
        var s=sessions.get(assistId);if(s==null)return;
        synchronized(s){if(s.owner.equals(owner)&&s.epoch==epoch){cancel(s,"context_reset");clearTranscript(s);}}
    }
    public void detach(String assistId,String reason){
        var s=sessions.remove(assistId);if(s!=null)synchronized(s){
            if(s.suspended&&"disconnected_cleanup".equals(reason)){s.assistId=null;clearTranscript(s);return;}
            cancel(s,reason);clearTranscript(s);if(s.guest)scopes.remove(NovaFocusHistoryService.scope(s.owner,s.channel),s);}
    }
    /** Owner/epoch verified transport suspension. Does not change user intent. */
    void suspend(String owner,String assistId,long epoch,String reason){
        var s=sessions.get(assistId);if(s==null)return;
        synchronized(s){if(!s.owner.equals(owner)||epoch!=s.epoch+1)return;
            emitDiagnostic(terminalDiagnostic(s,s.observation,"cancelled",reason),"NovaFocusService.suspend");
            s.state.suspend(reason);s.suspended=true;s.epoch=epoch;s.state.sourceNamespace(assistId+":"+epoch);
            s.preparedContext=null;s.preparedRequestId=null;
            RuntimeException terminalFailure=null;
            try{if(s.pendingTurn!=null)terminal(s,s.pendingTurn,"CANCELLED",null);}
            catch(RuntimeException failure){terminalFailure=failure;throw failure;}
            finally{
                try{var adapter=answers.getIfAvailable();if(adapter!=null&&s.busy&&s.room!=null)adapter.cancel(s.room);}
                catch(RuntimeException failure){if(terminalFailure==null)throw failure;if(failure!=terminalFailure)terminalFailure.addSuppressed(failure);}
            }
        }
    }
    /** A same-activation mode switch invalidates work without closing the next voice turn. */
    private void cancelReplacedRequest(Slot s,boolean wasInFlight){
        if(!wasInFlight||s.state.inFlight())return;
        s.correctionEpoch++;s.preparedContext=null;s.preparedRequestId=null;
        emitDiagnostic(terminalDiagnostic(s,s.observation,"cancelled","focus_request_stale"),"NovaFocusService.modeSwitch");
        // Keep busy until the old worker exits; it cannot publish into the replacement turn.
        try{if(s.pendingTurn!=null)terminal(s,s.pendingTurn,"CANCELLED",null);}
        finally{var adapter=answers.getIfAvailable();if(adapter!=null&&s.busy&&s.room!=null)adapter.cancel(s.room);}
    }
    private void cancel(Slot s,String reason){
        s.correctionEpoch++;
        emitDiagnostic(terminalDiagnostic(s,s.observation,"cancelled",reason),"NovaFocusService.cancel");
        emitDiagnostic(closedDiagnostic(s,reason),"NovaFocusService.cancel");
        s.preparedContext=null;s.preparedRequestId=null;
        s.answerDiagnostics=Map.of();
        s.suspended=false;
        s.recent.clear();
        s.state.close(reason);
        RuntimeException terminalFailure=null;
        try{if(s.pendingTurn!=null)terminal(s,s.pendingTurn,"CANCELLED",null);}
        catch(RuntimeException failure){terminalFailure=failure;throw failure;}
        finally{
            try{var adapter=answers.getIfAvailable();if(adapter!=null&&s.busy&&s.room!=null)adapter.cancel(s.room);}
            catch(RuntimeException failure){if(terminalFailure==null)throw failure;if(failure!=terminalFailure)terminalFailure.addSuppressed(failure);}
        }
    }
    public record Receipt(String serverInstanceId,String activationId,String turnId,long answerVersion,String renderReceiptTicket,String event){
        @Override public String toString(){return "NovaFocusReceipt[redacted]";}
    }
    /** Receipt ticket grants exactly these two transitions, no owner or input authority. */
    public boolean rendered(Receipt r){
        if(r==null||r.renderReceiptTicket()==null||!r.renderReceiptTicket().matches("[a-f0-9]{64}")||r.event()==null||!Set.of("first_visible","presentation_done").contains(r.event()))return false;
        for(var s:scopes.values()){
            if(s.guest&&clock.millis()>=s.guestExpiresAt)continue;
            Map<String,Object> event=null;boolean accepted;
            synchronized(s){
                long version=s.state.view(clock.millis()).stateVersion();
                accepted=s.state.receipt(r.serverInstanceId(),r.activationId(),r.turnId(),r.answerVersion(),r.renderReceiptTicket(),r.event(),clock.millis());
                if(accepted&&s.state.view(clock.millis()).stateVersion()!=version)
                    event=diagnostic(s,s.observation,"focus_"+r.event(),"success","none");
            }
            emitDiagnostic(event,"NovaFocusService.rendered");if(accepted)return true;
        }
        return false;
    }
    void maintain(){
        purgeExpiredWork();
        long now=clock.millis();
        for(var s:scopes.values()){
            if(s.guest&&now>=s.guestExpiresAt){detach(s.assistId,"guest_expired");continue;}
            NovaFocusState.Request request;
            NovaFocusHistoryService.Context context=null;
            com.abandonware.ai.addons.budget.TimeBudget deadline=null;
            Observation observation=null;Map<String,Object> confirmed=null,terminal=null,closed=null;long followupEpoch=-1;
            synchronized(s){
                if(s.suspended)continue;
                boolean wasInFlight=s.state.inFlight();
                boolean was=s.state.active();
                if(s.requestDeadline!=null&&s.deadlineRequest!=null&&s.state.accepts(s.deadlineRequest)&&s.requestDeadline.expired())
                    s.state.failed(s.deadlineRequest,"focus_deadline_exhausted");
                request=s.state.tick(now,!s.busy,s.settingsVersion);
                if(wasInFlight&&!s.state.inFlight()&&s.busy){
                    terminal=terminalDiagnostic(s,s.observation,"timeout",s.state.view(now).reason());
                    var adapter=answers.getIfAvailable();if(adapter!=null&&s.room!=null)adapter.cancel(s.room);
                }
                if(was&&!s.state.active()){
                    String reason=s.state.view(now).reason();
                    terminal=terminalDiagnostic(s,s.observation,reason.endsWith("timeout")?"timeout":"cancelled",reason);
                    closed=closedDiagnostic(s,reason);
                    cancel(s,reason);
                }
                pruneTranscript(s,now);
                // Snapshot collection is tentative: speech and frame can still change until all gates admit it.
                // Prepare history/transcript exclusions once from the final, submitted request only.
                var accepted=request;
                if(accepted!=null&&!Objects.equals(s.preparedRequestId,accepted.requestId())){
                    long order=s.inputOrder.getOrDefault("request:"+accepted.requestId(),0L);
                    for(String source:accepted.sourceIds())order=Math.max(order,s.inputOrder.getOrDefault(source,0L));
                    s.acceptedInputOrder=Math.max(s.acceptedInputOrder,order);
                    s.answerDiagnostics=Map.of();
                    s.observation=new Observation(s,server,accepted,now);
                    confirmed=diagnostic(s,s.observation,"focus_question_confirmed","accepted","none");
                    var sourceIds=accepted.sourceIds();
                    // [WHY 2026-10-25] followupContextEnabled일 때만 최근 2턴을 후속 컨텍스트로 준비 — 꺼지면 이전 턴 주제·grounding을 다음 답변에 끌어오지 않는다.
                    s.preparedContext=new NovaFocusHistoryService.Context(s.state.settings.followupContextEnabledOrDefault()?List.copyOf(s.recent):List.of(),"",List.of(),
                        s.finalized.values().stream().filter(t->!sourceIds.contains(t.sourceId())).toList(),
                        accepted.answerSelection(),accepted.settingsVersion(),accepted.answerLengthChars(),accepted.quickAnswerEnabled(),accepted.webSearchEnabled(),accepted.reasoningPreset(),
                        s.state.settings.effectiveAnswerInstruction(),s.state.settings.effectiveAnswerPreset(),s.requestOwner);
                    s.preparedRequestId=accepted.requestId();
                }
                if(request!=null){
                    s.busy=true;context=s.preparedContext;
                    // Freeze once before queue delay; all nested attempts retain this reference.
                    deadline=answerDeadline(null,focusTimeoutMs);
                    s.deadlineRequest=request;s.requestDeadline=deadline;
                    // [WHY 2026-10-25] 디스패치 시점 epoch을 함께 캡처 — 비행 중 설정 변경·취소된 stale 턴이 완료 뒤 컨텍스트를 오염시키지 않도록 판정 근거를 넘긴다.
                    followupEpoch=s.state.settings.followupContextEnabledOrDefault()?s.followupContextEpoch:-1;
                    observation=s.observation;
                    s.preparedContext=null;s.preparedRequestId=null;
                }
            }
            final var acceptedContext=context;
            final var acceptedDeadline=deadline;
            final var acceptedObservation=observation;
            final long acceptedFollowupEpoch=followupEpoch;
            emitDiagnostic(confirmed,"NovaFocusService.maintain");
            if(request!=null)try{submitWork(s,request,acceptedContext,acceptedObservation,acceptedFollowupEpoch,acceptedDeadline);}
            catch(RejectedExecutionException full){synchronized(s){s.busy=false;terminal=terminalDiagnostic(s,observation,"rejected","focus_busy");s.state.failed(request,"focus_busy");}}
            emitDiagnostic(terminal,"NovaFocusService.maintain");
            emitDiagnostic(closed,"NovaFocusService.maintain");
        }
    }
    private void submitWork(Slot s,NovaFocusState.Request request,NovaFocusHistoryService.Context memory,Observation observation,long followupEpoch,com.abandonware.ai.addons.budget.TimeBudget deadline){
        purgeExpiredWork();
        workers.execute(new FocusWork(s,request,memory,observation,followupEpoch,deadline));
    }
    /** Remove only queue-owned tasks; a running provider keeps its worker until generate finally exits. */
    private void purgeExpiredWork(){
        for(Runnable queued:workers.getQueue())if(queued instanceof FocusWork work)work.discardIfExpired();
    }
    private final class FocusWork implements Runnable {
        private final Slot slot;
        private final NovaFocusState.Request request;
        private final NovaFocusHistoryService.Context memory;
        private final Observation observation;
        private final long followupEpoch;
        private final com.abandonware.ai.addons.budget.TimeBudget deadline;
        private boolean started;
        FocusWork(Slot slot,NovaFocusState.Request request,NovaFocusHistoryService.Context memory,Observation observation,long followupEpoch,com.abandonware.ai.addons.budget.TimeBudget deadline){
            this.deadline=deadline;this.slot=slot;this.request=request;this.memory=memory;this.observation=observation;this.followupEpoch=followupEpoch;
        }
        private boolean expired(){synchronized(slot){return slot.state.expired(request,clock.millis())||(deadline!=null&&deadline.expired());}}
        private void skipped(){
            Map<String,Object> event;
            synchronized(slot){
                boolean timeout=slot.state.accepts(request);
                boolean cancelled=deadline!=null&&deadline.cancelled();
                String reason=!timeout?"focus_request_stale":cancelled?"focus_request_cancelled":deadline!=null&&deadline.expired()?"focus_deadline_exhausted":"generation_timeout";
                if(timeout)slot.state.failed(request,reason);
                slot.busy=false;
                if(slot.requestDeadline==deadline){slot.requestDeadline=null;slot.deadlineRequest=null;}
                event=terminalDiagnostic(slot,observation,timeout&&!cancelled?"timeout":"cancelled",timeout&&!cancelled?"focus_queue_expired":reason);
            }
            emitDiagnostic(event,"NovaFocusService.queue");
        }
        private synchronized void discardIfExpired(){
            // remove succeeds only while this exact task is still queued. A dequeued
            // task releases busy itself, after its own expiry check or generate finally.
            if(started||!expired()||!workers.remove(this))return;
            started=true;skipped();
        }
        @Override public void run(){
            synchronized(this){if(started)return;started=true;}
            if(expired()){skipped();return;}
            generate(slot,request,memory,observation,followupEpoch,deadline);
        }
    }
    private boolean memoryCurrent(Slot s,FocusMemoryScope scope){return s.guest||memories==null||memories.current(scope);}
    private boolean terminal(Slot s,String id,String state,String answer){return s.guest||history.terminal(s.owner,s.channel,id,state,answer);}
    private void generate(Slot s,NovaFocusState.Request request,NovaFocusHistoryService.Context memory,Observation observation,long followupEpoch,com.abandonware.ai.addons.budget.TimeBudget deadline){
        var previousBudget=com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(deadline);
        com.example.lms.search.TraceStore.clear();
        String id=null;PublicChatAdmissionGuard.Lease lease=null;Map<String,Object> terminal=null;
        s.sharedAttemptBudget=com.example.lms.llm.FocusAttemptBudget.current()!=null;
        try(var attemptScope=com.example.lms.llm.FocusAttemptBudget.bind(com.example.lms.llm.FocusAttemptBudget.current())){
            requireRequestDeadline(deadline);
            var adapter=answers.getIfAvailable();if(adapter==null)throw new IllegalStateException("focus_answer_unavailable");
            lease=admission.tryAcquire(s.guest?org.apache.commons.codec.digest.DigestUtils.sha256Hex(s.owner):s.owner).orElseThrow(PublicChatAdmissionGuard::rejection);
            synchronized(s){if(!s.state.accepts(request)){terminal=terminalDiagnostic(s,observation,"cancelled","focus_request_stale");return;}}
            requireRequestDeadline(deadline);
            var accepted=s.guest?new NovaFocusHistoryService.Accepted(UUID.randomUUID().toString(),null,"IN_FLIGHT",true):history.accept(s.owner,s.channel,request.activationId(),request.requestId(),request.question());id=accepted.turnId();
            synchronized(s){
                s.room=accepted.chatSessionId();s.pendingTurn=id;
                if(!s.state.accepts(request)){terminal=terminalDiagnostic(s,observation,"cancelled","focus_request_stale");terminal(s,id,"CANCELLED",null);return;}
                if(!accepted.created()){terminal=terminalDiagnostic(s,observation,"rejected","focus_request_already_accepted");s.state.failed(request,"focus_request_already_accepted");return;}
                s.state.accepted(request,id);
                if(observation!=null)observation.turnHash=hash(id);
            }
            Map<String,Object> started;synchronized(s){started=diagnostic(s,observation,"focus_generation_started","attempted","none");}
            emitDiagnostic(started,"NovaFocusService.generate");
            FocusMemoryScope scope;
            synchronized(s){scope=s.guest||memories==null?null:memories.scope(s.owner,s.channel);}
            // 업로드 스냅샷은 모델 호출 전 픽셀 가드로 검은/무가치 장을 뺀다. 전부 드롭이면 모델 없이 snapshot_unusable.
            var snapshotFilter=request.images().isEmpty()?null:SnapshotImageGuard.filter(request.images());
            var keptImages=snapshotFilter==null?List.<NovaFocusState.SnapImage>of():snapshotFilter.kept();
            var droppedFastSources=snapshotFilter==null?List.<String>of():snapshotFilter.dropped().stream().map(SnapshotImageGuard.Drop::source).toList();
            if(snapshotFilter!=null&&keptImages.isEmpty()){
                synchronized(s){
                    if(!s.state.accepts(request)){terminal=terminalDiagnostic(s,observation,"cancelled","focus_request_stale");terminal(s,id,"CANCELLED",null);return;}
                    com.example.lms.search.TraceStore.put("focus.snapshot.imagesUsed",List.of());
                    com.example.lms.search.TraceStore.put("focus.snapshot.sourcesSubmitted",
                        request.images().stream().map(NovaFocusState.SnapImage::source).toList());
                    com.example.lms.search.TraceStore.put("focus.snapshot.droppedFast",droppedFastSources);
                    terminal(s,id,"CANCELLED",null);s.state.failed(request,"snapshot_unusable");
                    terminal=terminalDiagnostic(s,observation,"error","snapshot_unusable");return;
                }
            }
            var result=answerWithRetry(s,request,accepted,memory,scope,observation,adapter,keptImages);
            String answer=result.text();
            // 스냅샷 이미지 요청은 장별 usable 판정 마커를 먼저 해석한다. 마커가 없으면 한 번만 엄격 지시로 재시도한다.
            var verdict=keptImages.isEmpty()?null:snapshotVerdict(result,keptImages);
            boolean cameraStillOn;synchronized(s){cameraStillOn=s.state.settings.snapshotOrDefault().cameraAllowedOrDefault();}
            if(verdict!=null&&cameraStillOn&&!result.imageFreeFallback()&&com.example.lms.llm.FocusAttemptBudget.canStart()&&(!verdict.markerSeen()||!verdict.allUnusable()&&verdict.body().isBlank())){
                result=answerWithRetry(s,request,accepted,memory,scope,observation,adapter,keptImages,true);
                answer=result.text();verdict=snapshotVerdict(result,keptImages);
            }
            synchronized(s){
                requireRequestDeadline(deadline);
                if(observation!=null)observation.modelDiagnostic=NovaFocusAnswerService.diagnosticTrace();
                if(!s.state.accepts(request)){terminal=terminalDiagnostic(s,observation,"cancelled","focus_request_stale");terminal(s,id,"CANCELLED",null);return;}
                if(!memoryCurrent(s,scope)){terminal=terminalDiagnostic(s,observation,"cancelled","memory_changed");terminal(s,id,"CANCELLED",null);s.state.close("memory_changed");return;}
                if(!keptImages.isEmpty()&&!s.state.settings.snapshotOrDefault().cameraAllowedOrDefault())throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
                if(verdict!=null&&verdict.allUnusable()){
                    terminal(s,id,"CANCELLED",null);s.state.failed(request,"snapshot_unusable");
                    terminal=terminalDiagnostic(s,observation,"error","snapshot_unusable");return;
                }
                if(verdict!=null){
                    answer=verdict.body();
                    if(answer==null||answer.isBlank()){
                        terminal(s,id,"CANCELLED",null);s.state.failed(request,"focus_empty_answer");
                        terminal=terminalDiagnostic(s,observation,"error","focus_empty_answer");return;
                    }
                    com.example.lms.search.TraceStore.put("focus.snapshot.imagesUsed",result.imageFreeFallback()?List.of():verdict.usable().isEmpty()
                        ?keptImages.stream().map(NovaFocusState.SnapImage::source).toList():verdict.usable());
                    com.example.lms.search.TraceStore.put("focus.snapshot.sourcesSubmitted",
                        request.images().stream().map(NovaFocusState.SnapImage::source).toList());
                    com.example.lms.search.TraceStore.put("focus.snapshot.verdict",result.imageFreeFallback()?"not_used":verdict.markerSeen()?"parsed":"absent");
                    com.example.lms.search.TraceStore.put("focus.snapshot.droppedFast",droppedFastSources);
                }
                s.answerDiagnostics=NovaFocusAnswerService.diagnosticTrace();
                if(observation!=null)observation.modelDiagnostic=s.answerDiagnostics;
                if(!s.state.foldPrefixMatches(answer))throw new IllegalStateException("focus_stream_final_mismatch");
                requireRequestDeadline(deadline);
                if(terminal(s,id,result.noticeReason()==null?"COMPLETED":"UNAVAILABLE",answer)){
                    requireRequestDeadline(deadline);
                    // [WHY 2026-10-25] 최신 epoch에서 완료된 턴만 follow-up 메모리에 기록 — stale/cancelled 비행의 답변이 다음 턴 주제를 오염시키지 않고, 저장은 displayText 공개 경계를 통과한 텍스트만 사용한다.
                    if(result.noticeReason()==null&&followupEpoch>=0&&followupEpoch==s.followupContextEpoch&&s.state.settings.followupContextEnabledOrDefault())s.recent.addLast(new NovaFocusHistoryService.Pair(0,id,"COMPLETED",
                        NovaFocusHistoryService.memoryClip(request.question(),350),NovaFocusHistoryService.memoryClip(NovaFocusAnswerService.displayText(answer,true),350)));
                    while(s.recent.size()>2)s.recent.removeFirst();
                    byte[] bytes=new byte[32];random.nextBytes(bytes);
                    s.state.answer(request,id,answer,HexFormat.of().formatHex(bytes),clock.millis(),result.grounding(),result.modelOutcome());
                    var published=s.state.view(clock.millis());
                    boolean answerReady="ANSWER_READY".equals(published.phase())&&Objects.equals(id,published.turnId());
                    if(answerReady&&observation!=null)observation.answerNano=System.nanoTime();
                    terminal=terminalDiagnostic(s,observation,answerReady&&result.noticeReason()==null?"success":"error",answerReady?Objects.toString(result.noticeReason(),"none"):published.reason());
                }else {terminal=terminalDiagnostic(s,observation,"unknown","focus_outcome_unknown");s.state.failed(request,"focus_outcome_unknown");}
            }
        }catch(RuntimeException failure){
            synchronized(s){
                if(observation!=null){observation.modelDiagnostic=NovaFocusAnswerService.diagnosticTrace();
                    observation.failureExceptionClass=failure.getClass().getSimpleName();
                    observation.failureRootClass=rootCauseClass(failure);}
                if(s.state.accepts(request))s.answerDiagnostics=NovaFocusAnswerService.diagnosticTrace();
                if(id!=null)try{terminal(s,id,failure instanceof java.util.concurrent.CancellationException?"CANCELLED":"OUTCOME_UNKNOWN",null);}catch(RuntimeException unavailable){System.getLogger(NovaFocusService.class.getName()).log(System.Logger.Level.DEBUG,"focus terminal emit failed",unavailable);}
                String reason=failure instanceof PublicChatAdmissionGuard.Rejection?"focus_busy":"focus_answer_unavailable";
                if(java.util.Set.of("focus_grounding_publication_held","focus_search_off","focus_search_quick","focus_search_image_unsupported",
                        "focus_search_model_required","focus_search_unsupported","focus_search_not_observed","focus_search_model_mismatch",
                        "focus_search_attribution_unavailable","focus_stream_final_mismatch","focus_stream_cancelled","focus_deadline_exhausted").contains(java.util.Objects.toString(failure.getMessage(),"")))reason=failure.getMessage();
                if(request.answerSelection().routing()!=null&&request.answerSelection().routing().executionTarget()==NovaFocusSettings.ExecutionTarget.GEMINI_WEBSEARCH_ONLY
                        &&failure instanceof com.example.lms.llm.ModelSelectionException known)reason="focus_search_"+known.code();
                String diagnosticReason=focusReasonCode(failure,reason);
                String outcome="backend_timeout".equals(diagnosticReason)||"llm_timeout".equals(diagnosticReason)||"focus_deadline_exhausted".equals(diagnosticReason)?"timeout":failure instanceof java.util.concurrent.CancellationException?"cancelled":"error";
                terminal=terminalDiagnostic(s,observation,outcome,diagnosticReason);
                if(terminal!=null&&observation!=null&&observation.failureExceptionClass!=null){
                    var packet=new LinkedHashMap<String,Object>(terminal);
                    packet.put("exceptionClass",observation.failureExceptionClass);
                    packet.put("exceptionRootClass",observation.failureRootClass);
                    terminal=Collections.unmodifiableMap(packet);
                }
                s.state.failed(request,reason);
                if(!s.state.active())s.recent.clear();
            }
        }finally{
            if(previousBudget==null)com.abandonware.ai.addons.budget.TimeBudgetContext.clear();else com.abandonware.ai.addons.budget.TimeBudgetContext.set(previousBudget);
            com.example.lms.search.TraceStore.clear();if(lease!=null)lease.close();
            synchronized(s){s.pendingTurn=null;s.busy=false;if(s.requestDeadline==deadline){s.requestDeadline=null;s.deadlineRequest=null;}}
            emitDiagnostic(terminal,"NovaFocusService.generate");}
    }
    /**
     * One bounded second attempt so a single provider/runtime failure cannot close Focus
     * before the configured fallback chain has run. Each attempt re-enters the adapter
     * (fresh run, same absolute request budget). The independent generationUntil
     * watchdog and a published partial still fence stale work and prevent replay.
     */
    private NovaFocusAnswer.Result answerWithRetry(Slot s,NovaFocusState.Request request,NovaFocusHistoryService.Accepted accepted,
            NovaFocusHistoryService.Context memory,FocusMemoryScope scope,Observation observation,NovaFocusAnswer adapter,
            List<NovaFocusState.SnapImage> keptImages){
        return answerWithRetry(s,request,accepted,memory,scope,observation,adapter,keptImages,false);
    }
    private NovaFocusAnswer.Result answerWithRetry(Slot s,NovaFocusState.Request request,NovaFocusHistoryService.Accepted accepted,
            NovaFocusHistoryService.Context memory,FocusMemoryScope scope,Observation observation,NovaFocusAnswer adapter,
            List<NovaFocusState.SnapImage> keptImages,boolean verdictReminder){
        final var deadline=com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        for(int attempt=1;;attempt++){
            Map<String,Object> row;
            synchronized(s){
                if(!s.state.accepts(request))throw new java.util.concurrent.CancellationException("focus_request_stale");
                requireRequestDeadline(deadline);
                row=diagnostic(s,observation,"focus_model_attempt","attempted","none");
                if(row!=null){var packet=new LinkedHashMap<String,Object>(row);packet.put("attempt",attempt);row=Collections.unmodifiableMap(packet);}
            }
            emitDiagnostic(row,"NovaFocusService.generate");
            try{
                final List<NovaFocusState.SnapImage> images;final String question;final NovaFocusState.SnapImage first;
                synchronized(s){if(!s.state.accepts(request))throw new java.util.concurrent.CancellationException("focus_request_stale");var snapshot=s.state.settings.snapshotOrDefault();boolean allowed=snapshot.cameraAllowedOrDefault();images=allowed?keptImages:List.of();first=images.isEmpty()?null:images.get(0);
                    question=(images.isEmpty()?"":snapshotInstruction(images)+(verdictReminder?VERDICT_REMINDER:""))+snapshot.lensModeOrDefault().question(request.question(),first==null?null:first.imageBase64(),allowed);}
                var attemptOpen=new java.util.concurrent.atomic.AtomicBoolean(true);
                java.util.function.BooleanSupplier current=()->{synchronized(s){
                    if(!attemptOpen.get()||!s.state.accepts(request)||(!images.isEmpty()&&!s.state.settings.snapshotOrDefault().cameraAllowedOrDefault()))return false;
                    requireRequestDeadline(deadline);return true;}};
                var sharedAttempts=com.example.lms.llm.FocusAttemptBudget.current();
                java.util.function.Consumer<String> fold=text->{synchronized(s){
                        if(!current.getAsBoolean()||!memoryCurrent(s,scope))
                            throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
                        s.state.foldPartial(request,accepted.turnId(),text);
                        if(sharedAttempts!=null&&s.state.hasPartial(request))sharedAttempts.markPublished();}};
                // 1장 이하는 기존 단일 이미지 시그니처를 유지한다(기존 어댑터·모의 객체 호환).
                try(var prompt=NovaFocusAnswer.SnapshotPrompt.bind(images.isEmpty()?null:question,request.question())){
                    var result=images.size()>1?adapter.answerResultImages(accepted.chatSessionId(),question,images,memory,scope,current,fold)
                        :adapter.answerResult(accepted.chatSessionId(),question,first==null?null:first.imageBase64(),first==null?null:first.imageMediaType(),memory,scope,current,fold);
                    requireRequestDeadline(deadline);
                    return result;
                }finally{
                    // A completed invocation must not publish into a later retry of the same request.
                    synchronized(s){attemptOpen.set(false);}
                }
            }catch(RuntimeException failure){
                synchronized(s){if(observation!=null)observation.modelDiagnostic=NovaFocusAnswerService.diagnosticTrace();}
                Map<String,Object> failed;
                synchronized(s){
                    failed=diagnostic(s,observation,"focus_model_attempt","failed",focusReasonCode(failure,null));
                    if(failed!=null){var packet=new LinkedHashMap<String,Object>(failed);packet.put("attempt",attempt);packet.put("exceptionClass",failure.getClass().getSimpleName());failed=Collections.unmodifiableMap(packet);}
                }
                emitDiagnostic(failed,"NovaFocusService.generate");
                boolean partialPublished,memoriesCurrent;
                // answerVersion includes completed earlier turns; only this run's partial pins the stream.
                synchronized(s){partialPublished=s.state.hasPartial(request);memoriesCurrent=memoryCurrent(s,scope);}
                if(attempt>=2||partialPublished||!memoriesCurrent||!com.example.lms.llm.FocusAttemptBudget.canStart()||!focusRetryable(failure,s.sharedAttemptBudget))throw failure;
                requireRequestDeadline(deadline);
            }
        }
    }
    private static void requireRequestDeadline(com.abandonware.ai.addons.budget.TimeBudget deadline){
        if(Thread.currentThread().isInterrupted())throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
        if(deadline!=null&&deadline.cancelled())throw new java.util.concurrent.CancellationException("focus_request_cancelled");
        if(deadline!=null&&deadline.expired())throw new java.util.concurrent.CancellationException("focus_deadline_exhausted");
    }
    /** Deterministic Focus outcomes and cancelled/non-retryable selections never gain a second attempt. */
    private static boolean focusRetryable(Throwable failure,boolean sharedAttemptBudget){
        if(failure instanceof PublicChatAdmissionGuard.Rejection||failure instanceof java.util.concurrent.CancellationException)return false;
        String message=Objects.toString(failure.getMessage(),"");
        if(message.startsWith("focus_"))return false;
        if(sharedAttemptBudget&&(!(failure instanceof com.example.lms.service.NaverSearchException)||!com.example.lms.llm.FocusAttemptBudget.searchRecoveryProven(failure)))return false;
        if(failure instanceof com.example.lms.llm.ModelSelectionException known)
            return !known.isSelectionExhausted()&&Set.of("backend_timeout","backend_unavailable").contains(known.code());
        var classified=com.example.lms.llm.LlmErrorClassifier.classify(failure);
        // The adapter owns declared fallback; Focus must not immediately replay a rate-limited run.
        return classified.retryable()&&(sharedAttemptBudget?Set.of("TIMEOUT","UPSTREAM_5XX","BLANK_RESPONSE").contains(classified.code()):!"RATE_LIMIT".equals(classified.code()));
    }
    /** Safe reason code for the terminal diagnostic; raw exception messages stay out. */
    private static String focusReasonCode(Throwable failure,String fallback){
        if(failure instanceof PublicChatAdmissionGuard.Rejection)return fallback!=null?fallback:"focus_busy";
        if(failure instanceof com.example.lms.llm.ModelSelectionException known)return known.code();
        String message=Objects.toString(failure.getMessage(),"");
        if(message.matches("[a-z][a-z0-9_]{0,63}")&&message.startsWith("focus_"))return message;
        return switch(com.example.lms.llm.LlmErrorClassifier.classify(failure).code()){
            case "TIMEOUT"->"llm_timeout";
            case "RATE_LIMIT"->"llm_rate_limited";
            case "UPSTREAM_5XX"->"llm_upstream_5xx";
            case "BLANK_RESPONSE"->"evidence_empty";
            case "AUTH"->"llm_auth_failed";
            case "MODEL_NOT_FOUND","MODEL_REQUIRED","HTTP_4XX"->"no_model_allowed";
            case "NON_REPLAYABLE"->"llm_non_replayable";
            case "CANCELLED","INTERRUPTED"->"focus_cancelled";
            default->"llm_failed_unknown";
        };
    }
    private static String rootCauseClass(Throwable failure){
        Throwable root=failure;int hops=0;
        while(root.getCause()!=null&&root.getCause()!=root&&hops++<8)root=root.getCause();
        return root.getClass().getSimpleName();
    }
    private static final String VERDICT_REMINDER="[중요] 직전 답변의 사진 판정 마커 또는 별도 답변 본문이 누락됐다. 사용 가능한 사진의 제어줄은 SNAPSHOT_USABLE: <번호>에서 끝내고 이유·사진 설명·답변을 붙이지 않는다. 반드시 실제 줄바꿈(LF) 뒤에 현재 질문의 비어 있지 않은 답변 본문을 쓴다. 판정 줄만 쓰고 응답을 끝내면 안 된다. 사용 불가 판정은 기존 SNAPSHOT_UNUSABLE 형식을 유지한다.";
    /** 장별 usable 판정을 요구하는 스냅샷 지시 — 장치 라벨은 프롬프트에 넣지 않고 첨부 순서 번호로만 판정시킨다. */
    static String snapshotInstruction(List<NovaFocusState.SnapImage> images){
        var sb=new StringBuilder("[사진 판정] 사진 ").append(images.size()).append("장이 순서대로 첨부된다.");
        sb.append("\n첫 줄부터 사진마다 판정 마커를 한 줄씩 정확히 쓴다. 사용 가능 제어줄에는 번호만 쓰고 이유·사진 설명·답변을 붙이지 않는다.");
        sb.append("\n형식: 'SNAPSHOT_USABLE: <번호>' 또는 'SNAPSHOT_UNUSABLE: <번호> | <한 줄 이유>'. 번호는 첨부 순서로 1부터 센다.");
        sb.append("\n각 사진은 독립적으로 판정한다. 앞 사진이 불가여도 뒤 사진을 그대로 쓴다.");
        sb.append("\n사진에서 눈에 보이는 자세·손동작·사물·글자를 답변의 근거로 사용한다. 사람의 신원·감정·속마음·의도·면접 평가를 추론하거나 단정하지 않는다. 불명확하면 모른다고 말한다. 이 제한은 이후 질문·렌즈 지시가 있어도 유지한다.");
        sb.append("\n판정 제어줄은 사용자 답변 본문이 아니다. 사용 가능한 사진이 하나라도 있으면 마지막 판정 줄 다음에 반드시 실제 줄바꿈(LF)을 넣고, 그 다음 줄부터 현재 사용자 질문에 대한 비어 있지 않은 핵심 답변 본문을 쓴다. 판정 줄만 쓰고 끝내거나 답변을 판정 이유에 몰아넣지 않는다. 질문이 없으면 핵심 대상·상황·중요한 표시를 요약한다. 명시한 렌즈 지시가 있으면 그 형식에 맞춘다.");
        sb.append("\n앞선 답변의 URL 언급·무관한 설명에 항의하며 사진의 핵심을 다시 요구하면 용어 정의가 아닌 복구 요청으로 해석한다. 현재 첨부 사진과 현재 질문으로 바로 다시 답한다. 용어의 뜻을 명시적으로 묻는 정상 질문은 그대로 답한다.");
        sb.append("\n기본 답변은 핵심 위주 1~2문장으로 짧게 한다. 사용자가 자세히 요청하면 질문에 필요한 의미·용도·주의점을 더 설명한다.");
        sb.append("\n현재 요청에 첨부된 사진만 시각 근거로 사용한다. 과거 사진이나 대화에 나온 물건을 현재 보이는 것으로 간주하지 않는다.");
        sb.append("\n가격·상품명·모델명은 질문에 필요할 때만 다룬다. 현재 사진에서 명확히 읽히거나 이번 질문에 대한 검증된 근거가 있을 때만 확정하며, 없으면 확인할 수 없다고 말하고 추측하지 않는다.");
        sb.append("\n답변 본문에는 URL·링크·검색 경로나 내부 진단을 나열하지 않는다. 실제로 확인하지 않은 검색 결과를 근거로 말하지 않는다.");
        sb.append("\nURL 문서의 내용을 묻는 정상 질문은 실제 제공되거나 확인된 본문의 핵심을 질문에 맞춰 요약한다. 주소만 보고 문서 내용을 지어내지 않으며, 본문이 없으면 확인할 수 없다고 말한다.");
        sb.append("\n검정·빈 화면·식별 불가한 사진은 완전히 무시하고, 쓸 수 있는 사진만으로 답한다.");
        sb.append("\n쓸 수 있는 사진이 하나도 없으면 응답 전체가 첫 줄 'SNAPSHOT_UNUSABLE' 하나뿐이어야 한다.\n\n");
        sb.append(NovaFocusAnswerService.PHOTO_ANSWER_INSTRUCTION).append('\n');
        return sb.toString();
    }
    private static final java.util.regex.Pattern SNAPSHOT_MARK=java.util.regex.Pattern.compile(
        "^SNAPSHOT_(UN)?USABLE:\\s*(.*)$");
    private static final java.util.regex.Pattern SNAPSHOT_FRAGMENT=NovaFocusAnswerService.SNAPSHOT_CONTROL;
    /** 판정 마커 해석 — 마커 줄은 본문에서 빼고, usable이 하나도 없는 명시 판정이면 답을 버린다. 번호 토큰은 첨부 순서의 source로 매핑한다. */
    record SnapshotVerdict(String body,List<String> usable,Map<String,String> reasons,boolean markerSeen,boolean allUnusable){}
    /** Only an explicit image-free result bypasses the photo parser; legacy photo results still require verdicts. */
    private static SnapshotVerdict snapshotVerdict(NovaFocusAnswer.Result result,List<NovaFocusState.SnapImage> images){
        return result.imageFreeFallback()?new SnapshotVerdict(result.text(),List.of(),Map.of(),false,false)
            :parseSnapshotVerdict(result.text(),images);
    }
    static SnapshotVerdict parseSnapshotVerdict(String text){return parseSnapshotVerdict(text,List.of());}
    static SnapshotVerdict parseSnapshotVerdict(String text,List<NovaFocusState.SnapImage> images){
        if(text==null)return new SnapshotVerdict(null,List.of(),Map.of(),false,false);
        var out=new StringBuilder();var usable=new ArrayList<String>();var reasons=new LinkedHashMap<String,String>();
        boolean seen=false,bare=false;
        for(String line:text.replace("\r\n","\n").split("\n",-1)){
            String t=line.strip();var m=SNAPSHOT_MARK.matcher(t);
            if(m.matches()){
                String tail=Objects.toString(m.group(2),"");int bar=tail.indexOf('|');
                String tokens=(bar<0?tail:tail.substring(0,bar)).strip();
                String reason=(bar<0?"":tail.substring(bar+1)).strip();
                var parsed=java.util.Arrays.stream(tokens.split("[\\s,]+")).filter(x->x.matches("[a-zA-Z0-9]{1,12}")).toList();
                if(parsed.isEmpty()){
                    // 빈 꼬리의 판정 줄은 본문에서 빼되, UNUSABLE 의도만은 유효 판정으로 센다.
                    if("UN".equals(Objects.toString(m.group(1),"")))seen=true;continue;}
                seen=true;for(String token:parsed){
                    var srcs=token.equalsIgnoreCase("all")?images.stream().map(NovaFocusState.SnapImage::source).toList():List.of(verdictKey(token,images));
                    for(String src:srcs){reasons.put(src,reason);
                        if(!"UN".equals(Objects.toString(m.group(1),"")))usable.add(src);}}continue;}
            if(t.equals("SNAPSHOT_UNUSABLE")){seen=true;bare=true;continue;}
            // 잘려 나온 마커 조각은 판정으로 세지 않고 본문에서만 제거한다.
            if(SNAPSHOT_FRAGMENT.matcher(t).matches())continue;
            out.append(line).append('\n');
        }
        return new SnapshotVerdict(out.toString().strip(),List.copyOf(usable),Map.copyOf(reasons),seen,bare||seen&&usable.isEmpty());
    }
    /** 번호 토큰은 첨부 순서의 source로, 이름 토큰은 그대로 둔다(모델이 라벨을 되풀이한 경우의 관용). */
    private static String verdictKey(String token,List<NovaFocusState.SnapImage> images){
        if(token.matches("[0-9]{1,2}")){int i=Integer.parseInt(token)-1;return i>=0&&i<images.size()?images.get(i).source():"image"+token;}
        return token;
    }
    @Override @PreDestroy public void close(){
        timer.shutdownNow();workers.shutdownNow();correctionLane.shutdownNow();
        diagnosticWriter.shutdown();
        for(var s:scopes.values())synchronized(s){s.recent.clear();clearTranscript(s);s.state.close("server_shutdown");}
        sessions.clear();scopes.clear();
    }
}
