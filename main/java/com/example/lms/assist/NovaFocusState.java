package com.example.lms.assist;

import java.text.Normalizer;
import java.util.*;

/** Pure, clock-driven Focus state; callers serialize access per assist session. */
final class NovaFocusState {
    private static final org.slf4j.Logger log=org.slf4j.LoggerFactory.getLogger(NovaFocusState.class);
    record Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType,Set<String> sourceIds,
                   NovaFocusSettings.AnswerSelection answerSelection,long settingsVersion,int answerLengthChars,boolean quickAnswerEnabled,Boolean webSearchEnabled,NovaFocusSettings.ReasoningPreset reasoningPreset,List<SnapImage> images) {
        Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType,Set<String> sourceIds,NovaFocusSettings.AnswerSelection selection,long version,int length,boolean quick,Boolean web){
            this(activationId,requestId,question,imageBase64,imageMediaType,sourceIds,selection,version,length,quick,web,NovaFocusSettings.ReasoningPreset.STANDARD,List.of());
        }
        Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType,Set<String> sourceIds,NovaFocusSettings.AnswerSelection selection,long version,int length,boolean quick){
            this(activationId,requestId,question,imageBase64,imageMediaType,sourceIds,selection,version,length,quick,null);
        }
        Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType,Set<String> sourceIds,NovaFocusSettings.AnswerSelection selection,long version){
            this(activationId,requestId,question,imageBase64,imageMediaType,sourceIds,selection,version,400,false);
        }
        Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType){this(activationId,requestId,question,imageBase64,imageMediaType,Set.of());}
        Request(String activationId,String requestId,String question,String imageBase64,String imageMediaType,Set<String> sourceIds){
            this(activationId,requestId,question,imageBase64,imageMediaType,sourceIds,NovaFocusSettings.AnswerSelection.defaults(),0);
        }
        Request {sourceIds=Set.copyOf(sourceIds);images=images==null?List.of():List.copyOf(images);
            if(!images.isEmpty()){imageBase64=images.get(0).imageBase64();imageMediaType=images.get(0).imageMediaType();}}
    }
    /** source 키로 묶인 스냅샷 한 장 — 한 트리거가 기대하는 장치별 슬롯에 하나씩만 수락된다. */
    record SnapImage(String source,String imageBase64,String imageMediaType) {}
    /** 확정된 질문 한 건에 연결되는 단발 촬영 명령. 읽기 전용 구독자에게는 내려가지 않는다.
     *  sources가 비어 있으면 단일 장치 명령, 2개면 장치별 독립 claim이 열린다. */
    record Command(String kind,String serverInstanceId,String activationId,String requestId,String captureId,
                   String source,long expiresInMs,long settingsVersion,boolean claimed,String trigger,
                   List<String> sources,Set<String> claimedSources) {}
    static final long SNAPSHOT_TIMEOUT_MS=15000;
    /** 다중 장치 명령에서 아직 claim되지 않은 source를 기다리는 창 — 이후엔 해당 source만 생략한다. */
    static final long DUAL_CLAIM_WINDOW_MS=4000;
    static final long WAKE_PREVIEW_LIMIT_MS=60000;
    static final int SNAPSHOT_ACCEPTED=0,SNAPSHOT_DUPLICATE=1,SNAPSHOT_STALE=2;
    static final int CLAIM_REJECTED=0,CLAIM_GRANTED=1,CLAIM_JOINED=2;
    /** 제스처 선택이 Fold에 도달해 실행될 수 있는 창 — 지연 전달된 오래된 선택은 실행하지 않는다. */
    static final long GESTURE_TTL_MS=20000;
    // [WHY 2026-10-25] raw answerText·grounding·modelOutcome은 직렬화에서 제외 — canonical 원본은 내부에만 두고 공개 wire에는 displayText 프로젝션만 실어 trace/URL 누출을 차단한다.
    record View(String serverInstanceId,String activationId,String turnId,long stateVersion,long answerVersion,
                boolean active,String phase,String draftText,String questionText,@com.fasterxml.jackson.annotation.JsonIgnore String answerText,
                String renderTarget,String renderReceiptTicket,long idleRemainingMs,String reason,
                NovaFocusSettings.Presentation presentation,boolean answerTruncated,boolean hasMoreOnFold,int answerLengthChars,
                @com.fasterxml.jackson.annotation.JsonIgnore com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,boolean answerComplete,
                @com.fasterxml.jackson.annotation.JsonIgnore NovaFocusAnswer.ModelOutcome modelOutcome,Gesture gesture,Luna luna,String requestId,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) String failedQuestionText,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) Boolean failedQuestionRetryable,
                @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) Boolean cameraMode,
                @com.fasterxml.jackson.annotation.JsonIgnore LensHeadline lensHeadline) {
        private record LensHeadline(String text) {}
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,boolean complete,NovaFocusAnswer.ModelOutcome outcome,Gesture gesture,Luna luna,String requestId,String failedQuestionText,Boolean failedQuestionRetryable,Boolean cameraMode){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,grounding,complete,outcome,gesture,luna,requestId,failedQuestionText,failedQuestionRetryable,cameraMode,null);
        }
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,boolean complete,NovaFocusAnswer.ModelOutcome outcome,Gesture gesture,Luna luna,String requestId,String failedQuestionText,Boolean failedQuestionRetryable){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,grounding,complete,outcome,gesture,luna,requestId,failedQuestionText,failedQuestionRetryable,null);
        }
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,boolean complete,NovaFocusAnswer.ModelOutcome outcome,Gesture gesture,Luna luna){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,grounding,complete,outcome,gesture,luna,"",null,null);
        }
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,boolean complete){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,grounding,complete,null,null,null);
        }
        // [WHY 2026-10-25] 모델 라우팅 진단(requestedModel·effectiveRoute·fallback 등)은 내부 진단 필드 — 공개 View JSON에 싣지 않는다.
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String requestedModel(){return modelOutcome==null?null:modelOutcome.requestedModel();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String requestedSelectionMode(){return modelOutcome==null?null:modelOutcome.requestedSelectionMode();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String effectiveModel(){return modelOutcome==null?null:modelOutcome.effectiveModel();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String effectiveRoute(){return modelOutcome==null?null:modelOutcome.effectiveRoute();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public Boolean isFallback(){return modelOutcome==null?null:modelOutcome.isFallback();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String fallbackReasonCode(){return modelOutcome==null?null:modelOutcome.reasonCode();}
        @com.fasterxml.jackson.annotation.JsonIgnore
        public String originalError(){return modelOutcome==null?null:modelOutcome.originalError();}
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,grounding,true,null,null,null);
        }
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more,int length){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,length,null,true,null,null,null);
        }
        View(String server,String activation,String turn,long version,long answerVersion,boolean active,String phase,String draft,String question,String answer,String target,String ticket,long idle,String reason,NovaFocusSettings.Presentation presentation,boolean truncated,boolean more){
            this(server,activation,turn,version,answerVersion,active,phase,draft,question,answer,target,ticket,idle,reason,presentation,truncated,more,8000,null,true,null,null,null);
        }
        @Override public String toString(){return "NovaFocusView[redacted]";}
        // An internal lens value already passed displayText before the grapheme-safe cut.
        @com.fasterxml.jackson.annotation.JsonProperty("answerText")
        public String publicAnswerText(){
            return lensHeadline == null ? NovaFocusAnswerService.displayText(answerText,answerComplete) : lensHeadline.text();
        }
        @com.fasterxml.jackson.annotation.JsonProperty("answerPrefixStable")
        public boolean answerPrefixStable(){return !answerComplete;}
        // [WHY 2026-10-25] 모든 공개 target에 displayText 프로젝션 적용 — clipped는 실제 answerTruncated만 반영하고 modelOutcome·grounding은 lens/wire 모두에서 null로 둔다.
        View forTarget(String surface){
            String visible=NovaFocusAnswerService.displayText(answerText,answerComplete);
            boolean lens="lens".equals(surface);
            String headline=lens?NovaFocusAnswerService.lensHeadline(visible,answerComplete):visible;
            var projection=lens?new LensHeadline(headline):null;
            boolean lensClipped=lens&&visible!=null&&visible.codePointCount(0,visible.length())>NovaFocusAnswerService.LENS_HEADLINE_LIMIT;
            return new View(serverInstanceId,activationId,turnId,stateVersion,answerVersion,active,phase,draftText,questionText,headline,renderTarget,renderTarget.equals(surface)?renderReceiptTicket:null,idleRemainingMs,reason,presentation,answerTruncated||lensClipped,hasMoreOnFold||lensClipped,answerLengthChars,null,answerComplete,null,gesture,luna,requestId,failedQuestionText,failedQuestionRetryable,cameraMode,projection);}
    }
    /** 안경 손짓 선택 전달 단위 — pick은 TTL 안에만 노출되고 seq가 Fold의 중복 실행을 막는다. */
    record Gesture(String pick,long seq,boolean enabled){}
    /** 루나 텔레프롬프터 블록 — lunaEnabled=false면 View에 블록 자체가 없고, 비활성이면 본문·제목 목록도 싣지 않는다. */
    record Luna(boolean active,int scriptIndex,int scriptCount,long version,String title,String text,List<String> titles){}
    final String server;
    NovaFocusSettings settings;
    private final ConversateQuestionPolicy delivery=new ConversateQuestionPolicy();
    private final NovaFocusTurnAssembler draft=new NovaFocusTurnAssembler();
    private final Set<String> committed=new LinkedHashSet<>();
    // [WHY 2026-10-25] 큐잉 발화를 segment별 parts로 보관 — 늦은 final revision이 동결된 cameraShot 프레임을 덮어쓰지 않고 일반 segment만 최신 확정값으로 교체한다.
    private record PendingInput(String text,Set<String> keys,boolean cameraShot,long finalAt,Map<String,String> parts){
        PendingInput(String text,Set<String> keys,boolean cameraShot,long finalAt){this(text,keys,cameraShot,finalAt,keys.size()==1?Map.of(keys.iterator().next(),text):Map.of());}
        PendingInput{keys=Collections.unmodifiableSet(new LinkedHashSet<>(keys));parts=Collections.unmodifiableMap(new LinkedHashMap<>(parts));}
        PendingInput revised(String source,String value,long now,boolean camera){
            var next=new LinkedHashMap<>(parts);next.put(source,value);
            String text=String.join(" ",next.values().stream().filter(v->!v.isBlank()).toList()).strip();
            // A confirmed camera-only final remains a photo request, not an empty retraction.
            if(text.isBlank()&&camera)text=PHOTO_QUESTION;
            return new PendingInput(text,keys,cameraShot||camera,now,next);
        }
    }
    private final ArrayDeque<PendingInput> queued=new ArrayDeque<>();
    private View retained;
    private String phase="OFF",activation="",turn="",question="",answer="",receipt="",candidate="",target="lens",reason="";
    private String failedQuestion="",failedReason="";
    private String wakeKind="NOVA",snapshotTrigger="none",snapshotOutcome="none";
    private String activationWakeWord="";
    private boolean cameraShotPending,cameraOpenPending,draftSessionCamera;
    private Boolean cameraMode; // null preserves legacy programmatic auto-snapshot; explicit NOVA=false, CAMERA=true
    private record VoiceCameraIntent(int revision,String questionSource){}
    private final Map<String,VoiceCameraIntent> voiceCameraIntents=new LinkedHashMap<>();
    private boolean voiceCameraPending(){return voiceCameraIntents.values().stream().anyMatch(v->v.questionSource()==null);}
    private boolean draftCameraShot(){return draftSessionCamera||cameraShotPending||voiceCameraIntents.values().stream().anyMatch(v->v.questionSource()!=null&&draft.contains(v.questionSource()));}
    private boolean rememberVoiceCamera(String source,int revision,String questionSource){
        if(voiceCameraIntents.size()>=64&&!voiceCameraIntents.containsKey(source)){reason="focus_next_question_full";version++;return false;}
        voiceCameraIntents.put(source,new VoiceCameraIntent(revision,questionSource));return true;
    }
    private void clearDraftCamera(){draftSessionCamera=false;cameraShotPending=false;voiceCameraIntents.values().removeIf(v->v.questionSource()!=null);}
    private String foldPartial="";
    private boolean partialVersionReserved;
    private com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding;
    private NovaFocusAnswer.ModelOutcome modelOutcome;
    private long version,answerVersion,listenUntil,wakeDeadline,generationUntil,presentationUntil,idleUntil,answerHoldUntil;
    private boolean inFlight,firstVisible,done,answerTruncated;
    // Model completion and output completion are distinct; only a valid render receipt releases output.
    private boolean outputPending,collectingSnapshot,recapturePending,explicitTextOnly;
    private long photoOnlyAt=-1,photoReadyAt=-1,collectionQuietAt=-1;
    private final Set<String> collectingKeys=new LinkedHashSet<>();
    private static final String PHOTO_QUESTION="현재 장면의 핵심과 읽을 수 있는 표시 정보를 간단히 설명해 줘.";
    private boolean collectingInput(){return phase.equals("SNAPSHOT")&&collectingSnapshot;}
    private boolean bufferingInput(){return inFlight||outputPending||collectingInput();}
    private String visibleDraft(){return inFlight||outputPending?"":NovaFocusHistoryService.clip(draft.text(),2000);}
    private void resetCollection(){collectingSnapshot=recapturePending=explicitTextOnly=false;photoOnlyAt=photoReadyAt=collectionQuietAt=-1;collectingKeys.clear();}
    private void commitKeys(Set<String> keys){committed.addAll(keys);while(committed.size()>128)committed.remove(committed.iterator().next());}
    private void explicitPhoto(long now){photoOnlyAt=now;if(phase.equals("SNAPSHOT"))recapturePending=true;}
    // [WHY 2026-10-25] waitForUtteranceEndOrDefault가 꺼진 세션은 quiet 대기 0 — 발화-종료 대기를 요구하지 않는 설정에서 응답 지연을 만들지 않는다.
    private int speechQuietMs(){return settings.waitForUtteranceEndOrDefault()?settings.utteranceQuietMs():0;}
    private boolean inputReady(long now){return queued.isEmpty()?(draft.finalReady(now,speechQuietMs())||photoQuiet(now)):now-queued.peekFirst().finalAt()>=speechQuietMs();}
    private boolean photoQuiet(long now){return photoOnlyAt>=0&&now-photoOnlyAt>=settings.utteranceQuietMs();}
    private int runAnswerLength=400;
    private NovaFocusSettings.Presentation runPresentation;
    private String sourceNamespace="";
    private String providerStream="";
    private final Set<String> providerStreams=new LinkedHashSet<>();
    private String inFlightRequest="";
    private String snapshotImageBase64;
    private String snapshotImageMediaType;
    private Request pendingRequest;
    private String pendingCaptureId,pendingCaptureSource,claimedCaptureId;
    private final Map<String,SnapImage> snapshotImages=new LinkedHashMap<>();
    private final Map<String,String> failedSources=new LinkedHashMap<>();
    private final Set<String> claimedSources=new LinkedHashSet<>();
    private List<String> expectedSources=List.of();
    private long claimUntil;
    private long snapshotUntil,gestureSeq,gestureUntil;
    private String gesturePick;
    /** 루나 텔레프롬프터는 세션 내 휘발 상태다 — 어떤 저장 경로에도 쓰지 않는다. */
    private boolean lunaActive;
    private int lunaScriptIndex;
    private long lunaVersion;
    private boolean snapshotReady;
    private int captureAttempts,capturesCompleted,duplicatesSuppressed,captureGrants,textFallbacks;
    private final Map<String,String> acceptedSnapshots=new LinkedHashMap<>();
    void sourceNamespace(String value){
        if(!sourceNamespace.equals(value)){
            if(activeCameraMode())cameraMode=true; // 확인된 모드는 생산자 교체가 끝내지 않는다.
            // A replacement producer cannot submit an image prepared by the previous capture run.
            if(phase.equals("SNAPSHOT")){recoverRequest("capture_changed");snapshotReady=false;draftSessionCamera=Boolean.TRUE.equals(cameraMode)&&draft.hasInput();}
            if(phase.equals("WAKE_PREVIEW"))close("capture_changed");
            draft.discardUnconfirmed();draftKeys.removeIf(key->!draft.contains(key));if(!draft.hasInput()){cameraShotPending=false;draftSessionCamera=false;}cameraOpenPending=false;voiceCameraIntents.values().removeIf(v->v.questionSource()==null||!draft.contains(v.questionSource()));
            delivery.clear();committed.clear();candidate="";providerStream="";providerStreams.clear();sourceNamespace=value;version++;
        }
    }
    /** A provider handoff cannot leave an abandoned interim blocking the next confirmed question. */
    boolean providerInput(ConversateQuestionPolicy.Utterance u){
        if(u==null||u.utteranceId()==null||!u.utteranceId().matches("(?:legacy-){0,3}(?:dg|asr|sx-[a-f0-9-]{36})-[0-9]{1,10}"))return true;
        String stream=u.utteranceId().substring(0,u.utteranceId().lastIndexOf('-'));
        if(stream.equals(providerStream))return true;
        // An already-dispatched old callback can arrive after the producer's generation gate.
        // Keep its confirmed final, but never retarget or restore an abandoned interim.
        if(providerStreams.contains(stream))return u.isFinal();
        if(!providerStream.isEmpty()&&!phase.equals("WAKE_PREVIEW")&&draft.hasInput()&&!draft.finalized()){
            draft.discardUnconfirmed();draftKeys.removeIf(key->!draft.contains(key));version++;
        }
        providerStream=stream;providerStreams.add(stream);
        // Session already bounds these logical streams to five per capture.
        while(providerStreams.size()>5)providerStreams.remove(providerStreams.iterator().next());
        return true;
    }
    private String wakeTarget="fold";
    void defaultTarget(String value){if(Set.of("fold","lens").contains(value))wakeTarget=value;}
    NovaFocusState(String server,NovaFocusSettings settings){this.server=server;configure(settings,0);}
    void configure(NovaFocusSettings next){configure(next,0);}
    void configure(NovaFocusSettings next,long now){
        next.validateCameraAliases();
        next.validateWakeAliases();
        var before=settings;settings=Objects.requireNonNull(next);if(!active())phase=next.enabled()?"ARMED":"OFF";
        if(phase.equals("SNAPSHOT")&&pendingRequest!=null){
            String prevSource=before==null?null:before.snapshotOrDefault().source();
            var current=settings.snapshotOrDefault();
            // Only an explicit photo-OFF change selects text-only; device changes/failures need a new photo.
            boolean autoOff="auto".equals(snapshotTrigger)&&before.snapshotOrDefault().enabled()&&!current.enabled();
            if(autoOff||!current.cameraAllowedOrDefault()||!Objects.equals(prevSource,current.source())){
                explicitTextOnly=autoOff||!current.cameraAllowedOrDefault();
                clearCapture();snapshotImageBase64=null;snapshotImageMediaType=null;
                if(!explicitTextOnly){reason="snapshot_failed";snapshotOutcome="snapshot_failed";}
                if(!snapshotReady){snapshotReady=true;photoReadyAt=now;if(explicitTextOnly)textFallbacks++;}
            }
        }
        if(!next.gestureTriggerEnabledOrDefault())clearGesture();
        // 루나 끄기는 열린 텔레프롬프터를 즉시 닫고, 켜진 채 대본 수가 줄면 선택 인덱스를 범위 안으로 되돌린다.
        if(!next.lunaEnabledOrDefault()){if(lunaActive){lunaActive=false;lunaVersion++;}}
        else if(before!=null&&!Objects.equals(before.lunaScriptsOrDefault(),next.lunaScriptsOrDefault()))lunaVersion++;
        int count=next.lunaScriptsOrDefault().size();
        int selected=next.lunaScriptIndex()==null?lunaScriptIndex:next.lunaScriptIndex();
        int bounded=Math.max(0,Math.min(selected,Math.max(0,count-1)));
        if(lunaScriptIndex!=bounded){lunaScriptIndex=bounded;lunaVersion++;}
        version++;
    }
    boolean active(){return !Set.of("OFF","ARMED").contains(phase);}
    boolean inFlight(){return inFlight;}
    String activation(){return activation;}
    String turn(){return turn;}
    void open(long now,String renderTarget){
        if(!Set.of("lens","fold").contains(renderTarget))throw new IllegalArgumentException("invalid_focus_target");
        if(active())return;
        activation=UUID.randomUUID().toString();target=renderTarget;phase="LISTENING";draft.clear();draftKeys.clear();queued.clear();retained=null;
        foldPartial="";partialVersionReserved=false;answer=question=turn=receipt=candidate=reason="";failedQuestion=failedReason="";answerTruncated=false;idleUntil=0;listenUntil=now+settings.wakeListenTimeoutMs();wakeDeadline=now+WAKE_PREVIEW_LIMIT_MS;version++;
        grounding=null;modelOutcome=null;answerHoldUntil=0;
        pendingRequest=null;clearCapture();snapshotReady=false;snapshotImageBase64=null;snapshotImageMediaType=null;acceptedSnapshots.clear();
        outputPending=false;resetCollection();
        cameraMode=null;draftSessionCamera=false;wakeKind="NOVA";activationWakeWord=settings.wakeWord();cameraShotPending=cameraOpenPending=false;voiceCameraIntents.clear();snapshotTrigger="none";snapshotOutcome="none";
        lunaActive=false;lunaVersion++; // 노바·데빈으로의 전환은 텔레프롬프터를 닫는다(열기 쪽만 초기화하는 구간이라 별도 리셋 없이 여기서 닫는다).
    }
    /** 명시 CAMERA는 세션 동안 유지한다. NOVA는 같은 activation의 사진 작업을 무효화한다. */
    void open(long now,String renderTarget,String kind){
        if(kind!=null&&!"NOVA".equals(kind)&&!"CAMERA".equals(kind))throw new IllegalArgumentException("invalid_focus_request");
        if(active()){if("CAMERA".equals(kind)){cameraMode=true;cameraOpenPending=true;explicitPhoto(now);version++;}else switchToNova();return;}
        open(now,renderTarget);
        if("CAMERA".equals(kind)){cameraMode=true;wakeKind="CAMERA";activationWakeWord=settings.cameraWakeWordOrDefault();cameraShotPending=true;explicitPhoto(now);}
        else if("NOVA".equals(kind))cameraMode=false;
    }
    private boolean activeCameraMode(){return Boolean.TRUE.equals(cameraMode)||cameraShotPending||cameraOpenPending||!voiceCameraIntents.isEmpty();}
    private Boolean cameraModeView(){return !active()||!cameraAllowed()?Boolean.FALSE:activeCameraMode()?Boolean.TRUE:cameraMode;}
    private void switchToNova(){
        boolean wasCamera=activeCameraMode();resetCollection();cameraMode=false;cameraShotPending=cameraOpenPending=draftSessionCamera=false;voiceCameraIntents.clear();
        if(wasCamera){recoverRequest("");acceptedSnapshots.clear();draft.clear();draftKeys.clear();queued.clear();snapshotReady=false;failedQuestion=failedReason="";}
        wakeKind="NOVA";activationWakeWord=settings.wakeWord();version++;
    }
    /** 안경 손짓 선택을 큐에 둔다 — Fold는 가장 최근 seq 하나만 집행한다. */
    void queueGesture(String pick,long now){
        if(!Set.of("nova","devin","close").contains(pick))throw new IllegalArgumentException("invalid_gesture_pick");
        gestureSeq++;gesturePick=pick;gestureUntil=now+GESTURE_TTL_MS;version++;
    }
    void clearGesture(){gesturePick=null;gestureUntil=0;}
    private Gesture gesture(long now){return new Gesture(now<gestureUntil?gesturePick:null,gestureSeq,settings.gestureTriggerEnabledOrDefault());}
    /** 손짓 '루나' 선택은 띄우기 전용 — 이미 떠 있으면 그대로 둔다(닫기 의미 없음). */
    void lunaOpen(long now){if(!lunaActive){lunaActive=true;lunaVersion++;version++;}reason=settings.lunaScriptsOrDefault().isEmpty()?"luna_no_scripts":"luna_open";}
    /** 손짓 대본 선택 — 범위 밖 인덱스는 무시하고, 같은 대본은 변경도 버전 상승도 없다. */
    int lunaScriptIndex(){return lunaScriptIndex;}
    boolean lunaSelect(int index,long now){int n=settings.lunaScriptsOrDefault().size();if(index<0||index>=n)return false;if(lunaScriptIndex!=index){lunaScriptIndex=index;lunaVersion++;version++;}return true;}
    private Luna luna(long now){
        if(!settings.lunaEnabledOrDefault())return null;
        var scripts=settings.lunaScriptsOrDefault();int n=scripts.size();int idx=n==0?0:Math.min(lunaScriptIndex,n-1);
        var cur=n==0?null:scripts.get(idx);
        return new Luna(lunaActive,idx,n,lunaVersion,lunaActive&&cur!=null?cur.title():null,lunaActive&&cur!=null?cur.text():null,lunaActive?scripts.stream().map(NovaFocusSettings.LunaScript::title).toList():null);
    }
    void close(String cause){
        clearGesture();acceptedSnapshots.clear();
        log.info("[AWX][nova-focus] close reason={} phase={} version={}",cause!=null&&cause.matches("[a-z][a-z0-9_]{0,63}")?cause:"unknown",phase,version+1);
        outputPending=false;resetCollection();
        phase=settings.enabled()?"ARMED":"OFF";draft.clear();draftKeys.clear();queued.clear();retained=null;foldPartial="";partialVersionReserved=false;answer=question=receipt="";failedQuestion=failedReason="";inFlight=false;inFlightRequest="";idleUntil=0;reason=cause;
        cameraMode=false;draftSessionCamera=false;grounding=null;modelOutcome=null;answerHoldUntil=0;wakeKind="NOVA";activationWakeWord="";cameraShotPending=cameraOpenPending=false;voiceCameraIntents.clear();
        pendingRequest=null;clearCapture();snapshotReady=false;snapshotImageBase64=null;snapshotImageMediaType=null;
        if(lunaActive){lunaActive=false;lunaVersion++;}version++;}
    /** 일시 중지 같은 외부 비상태 전이 사유 — 다음 전이가 자연스럽게 덮어쓴다. */
    void advise(String code){if(!Objects.equals(reason,code)){reason=code;version++;}}
    private String key(ConversateQuestionPolicy.Utterance u){
        String source=u.questionId()+":"+u.utteranceId();
        return source.startsWith("typed-")?source:sourceNamespace+"\n"+source;
    }
    String sourceId(ConversateQuestionPolicy.Utterance u){return NovaFocusHistoryService.digest(key(u));}
    /** Delivery identity is tracked even with voice wake off, so replay cannot wake later. */
    boolean receive(ConversateQuestionPolicy.Utterance u,long now){
        var decision=delivery.acceptForCue(u);
        if(Set.of("DUPLICATE","STALE").contains(decision.kind()))return active();
        String source=key(u);if(committed.contains(source))return active();
        var exit=active()&&u.isFinal()?NovaWakeMatcher.find(u.text(),settings.exitWordOrDefault()):Optional.<NovaWakeMatcher.Match>empty();
        if(exit.isPresent()&&exit.get().question().isEmpty()&&u.text().substring(0,exit.get().start()).matches("[\\p{P}\\p{Z}\\s]*")){close("voice_exit");return true;}
        if(queued.stream().anyMatch(p->p.keys().contains(source))){
            // Delivery already fenced stale revisions; queued input is not submitted yet.
            // Preserve segment order and restart quiet only for a newer confirmed revision.
            // [WHY 2026-10-25] 아직 제출 전인 큐잉 입력의 늦은 final은 교정으로 수용하되, cameraShot 예약은 동결된 프레임과 짝을 유지해 재작성하지 않는다.
            if(u.isFinal()){
                var wake=Optional.<NovaWakeMatcher.Match>empty();
                for(var word:settings.wakeWords()){var m=NovaWakeMatcher.findCommand(u.text(),word);if(m.isPresent()&&(wake.isEmpty()||m.get().start()<wake.get().start()))wake=m;}
                boolean camera=false;
                for(var word:settings.cameraWakeWords()){
                    var match=NovaWakeMatcher.findCommand(u.text(),word);
                    if(match.isPresent()&&(wake.isEmpty()||match.get().start()<wake.get().start())){wake=match;camera=true;}
                }
                String revised=wake.map(NovaWakeMatcher.Match::question).orElse(u.text());
                var corrected=new ArrayDeque<PendingInput>();
                for(var pending:queued){
                    // A queued camera reservation has already bound its question to a photo intent.
                    // Keep that pair frozen; only ordinary queued speech accepts late finals.
                    var next=pending.keys().contains(source)&&!pending.cameraShot()?pending.revised(source,revised,now,camera):pending;
                    if(!next.text().isBlank())corrected.addLast(next);
                }
                queued.clear();queued.addAll(corrected);
            }
            reason="focus_question_already_queued";version++;return true;
        }
        if(settings.lunaEnabledOrDefault()&&u.isFinal()){
            var lm=NovaWakeMatcher.findCommand(u.text(),settings.lunaWordOrDefault());
            if(lm.isPresent()){
                String suffix=Normalizer.normalize(lm.get().question(),Normalizer.Form.NFC).replaceAll("[\\p{P}\\p{Z}\\s]+$","");
                if(suffix.isEmpty()){if(active())close("luna_switched");lunaOpen(now);reason=settings.lunaScriptsOrDefault().isEmpty()?"luna_no_scripts":"luna_open";return true;}
                if(lunaActive&&(suffix.equals("끄기")||suffix.equals("닫아"))){lunaActive=false;lunaVersion++;version++;return true;}
            }
            if(lunaActive){var em=NovaWakeMatcher.findCommand(u.text(),settings.exitWordOrDefault());if(em.isPresent()&&em.get().question().isEmpty()){lunaActive=false;lunaVersion++;version++;reason="voice_exit";return true;}}
        }
        if(!active()){
            if(!settings.enabled())return false;
            var wake=Optional.<NovaWakeMatcher.Match>empty();String novaWake=settings.wakeWord();
            for(var word:settings.wakeWords()){var m=NovaWakeMatcher.find(u.text(),word);if(m.isPresent()&&(wake.isEmpty()||m.get().start()<wake.get().start())){wake=m;novaWake=word;}}
            // 두 번째 호출어(사진 호출어)는 기존 매처 규칙을 그대로 쓰고, 둘 다 걸리면 앞쪽 위치가 우선한다.
            String cameraWake=settings.cameraWakeWordOrDefault();
            var cameraMatch=Optional.<NovaWakeMatcher.Match>empty();
            if(u.isFinal())for(var word:settings.cameraWakeWords()){var match=NovaWakeMatcher.findCommand(u.text(),word);if(match.isPresent()&&(cameraMatch.isEmpty()||match.get().start()<cameraMatch.get().start())){cameraMatch=match;cameraWake=word;}}
            if(wake.isEmpty()&&cameraMatch.isEmpty())return false;
            boolean camera=cameraMatch.isPresent()&&(wake.isEmpty()||cameraMatch.get().start()<wake.get().start());
            if(camera)wake=cameraMatch;
            open(now,wakeTarget);cameraMode=camera?null:Boolean.FALSE;wakeKind=camera?"CAMERA":"NOVA";activationWakeWord=camera?cameraWake:novaWake;if(camera)rememberVoiceCamera(source,u.revision(),wake.get().question().isBlank()?null:source);
            if(camera&&wake.get().question().isBlank())explicitPhoto(now);
            candidate=source;phase=u.isFinal()?"LISTENING":"WAKE_PREVIEW";
            draft.update(source,wake.get().question(),u.isFinal(),now);version++;return true;
        }
        if(phase.equals("WAKE_PREVIEW")){
            if(!source.equals(candidate)){
                // A provider failover can abandon a preview; only a new explicit final wake replaces it.
                if(!u.isFinal()||NovaWakeMatcher.find(u.text(),activeWakeWord()).isEmpty())return true;
                draft.clear();draftKeys.clear();candidate=source;
            }
            var wake=NovaWakeMatcher.find(u.text(),activeWakeWord());
            if(wake.isEmpty()){close("wake_retracted");return false;}
            if(draft.update(source,wake.get().question(),u.isFinal(),now))listenUntil=Math.min(now+settings.wakeListenTimeoutMs(),wakeDeadline);
            if(u.isFinal()){phase="LISTENING";listenUntil=now+settings.wakeListenTimeoutMs();}version++;return true;
        }
        // Only this accepted, uncommitted source revision may replace its voice photo intent.
        // Button reservations and other sources remain independent; queued/committed inputs returned above.
        var removedIntent=voiceCameraIntents.remove(source);
        if(removedIntent!=null&&removedIntent.questionSource()==null&&!activeCameraMode())photoOnlyAt=-1;
        String text=u.text();
        var cameraMatch=Optional.<NovaWakeMatcher.Match>empty();
        if(u.isFinal())for(var word:settings.cameraWakeWords()){var match=NovaWakeMatcher.findCommand(text,word);if(match.isPresent()&&(cameraMatch.isEmpty()||match.get().start()<cameraMatch.get().start()))cameraMatch=match;}
        var novaMatch=Optional.<NovaWakeMatcher.Match>empty();
        if(u.isFinal())for(var word:settings.wakeWords()){var m=NovaWakeMatcher.findCommand(text,word);if(m.isPresent()&&(novaMatch.isEmpty()||m.get().start()<novaMatch.get().start()))novaMatch=m;}
        if(novaMatch.isPresent()&&(cameraMatch.isEmpty()||novaMatch.get().start()<cameraMatch.get().start())){
            switchToNova();cameraMatch=Optional.empty();text=novaMatch.get().question();
        }else if(cameraMatch.isPresent())text=cameraMatch.get().question();
        else if(source.equals(candidate))text=NovaWakeMatcher.find(text,activeWakeWord()).map(NovaWakeMatcher.Match::question).orElse("");
        if(cameraMatch.isPresent()&&text.isBlank())explicitPhoto(now);
        boolean camera=cameraMatch.isPresent()||cameraOpenPending||voiceCameraPending();
        if(phase.equals("WAITING")){phase="LISTENING";idleUntil=0;listenUntil=now+settings.wakeListenTimeoutMs();}
        // 명시 사진 호출은 확정된 앞 질문의 경계다. 촬영 의도는 앞 질문에 붙이지 않는다.
        if(!collectingInput()&&!draft.contains(source)&&draft.hasInput()&&(draft.finalReady(now,speechQuietMs())||camera&&draft.finalized())){
            if(queued.size()>=2){reason="focus_next_question_full";version++;return true;}
            // [WHY 2026-10-25] draft.finalParts()를 함께 보존 — 큐에 들어간 뒤 도착하는 final revision이 segment 단위로 부분 교정될 수 있게 한다.
            queued.addLast(new PendingInput(draft.text(),draftKeys,draftCameraShot(),draft.changedAt(),draft.finalParts()));draft.clear();draftKeys.clear();clearDraftCamera();
        }
        // 다른 미확정 발화는 그대로 둔다. 사진 질문의 final만 별도 큐에 넣고 interim은 승격하지 않는다.
        if(!collectingInput()&&camera&&!draft.contains(source)&&draft.hasInput()){
            if(!u.isFinal()){reason="focus_camera_waiting_for_final";version++;return true;}
            if(text.isBlank()){if(cameraMatch.isPresent()&&!rememberVoiceCamera(source,u.revision(),null))return true;version++;return true;}
            if(queued.size()>=2){reason="focus_next_question_full";version++;return true;}
            queued.addLast(new PendingInput(text,Set.of(source),true,now));cameraOpenPending=false;voiceCameraIntents.values().removeIf(v->v.questionSource()==null);version++;return true;
        }
        if(cameraMatch.isPresent()&&text.isBlank()&&!rememberVoiceCamera(source,u.revision(),null))return true;
        if(camera&&!text.isBlank()){
            if(cameraOpenPending){cameraShotPending=true;cameraOpenPending=false;}
            voiceCameraIntents.replaceAll((key,value)->value.questionSource()==null?new VoiceCameraIntent(value.revision(),source):value);
            if(cameraMatch.isPresent()&&!rememberVoiceCamera(source,u.revision(),source))return true;
        }
        if(!draft.hasInput()&&!text.isBlank())draftSessionCamera=Boolean.TRUE.equals(cameraMode);
        // A bare camera trigger refreshes the pending frame, not the text of an existing voice segment.
        if(collectingInput()&&cameraMatch.isPresent()&&text.isBlank()){version++;return true;}
        if(draft.update(source,text,u.isFinal(),now))version++;
        return true;
    }
    void validateTyped(String request,String text){
        if(!active())throw new IllegalArgumentException("focus_not_active");
        validateManualInput(request,text);
    }
    static void validateManualInput(String request,String text){
        if(request==null||!request.matches("[A-Za-z0-9._:-]{1,128}")||text==null||text.isBlank()||text.codePointCount(0,text.length())>2000)
            throw new IllegalArgumentException("invalid_focus_question");
    }
    static String typedRequestId(String request){
        String source="typed-"+NovaFocusHistoryService.digest(request);
        return NovaFocusHistoryService.digest("typed:"+source+":"+source);
    }
    void alreadyAccepted(){reason="focus_request_already_accepted";version++;}
    void typed(String request,String text,long now){
        validateTyped(request,text);
        String source="typed-"+NovaFocusHistoryService.digest(request);
        if(draft.hasInput()&&!draft.contains(source+":"+source))
            throw new IllegalArgumentException("focus_next_question_full");
        input(new ConversateQuestionPolicy.Utterance(source,source,0,true,text),now);
    }
    Request pendingQuestion(){return pendingRequest;}
    Request tick(long now){return tick(now,true);}
    Request tick(long now,boolean capacity){
        return tick(now,capacity,0);
    }
    Request tick(long now,boolean capacity,long settingsVersion){
        if(!active())return null;
        if(draft.overLimit()){
            boolean collecting=collectingInput();draft.clear();draftKeys.clear();cameraShotPending=cameraOpenPending=false;voiceCameraIntents.clear();
            if(collecting){recoverRequest("focus_input_limit");return null;}
            reason="focus_input_limit";version++;
        }
        // Buffered input belongs to the next turn. No capture/model admission before actual output completion.
        if(!inFlight&&!outputPending&&!phase.equals("SNAPSHOT")&&!phase.equals("WAKE_PREVIEW")
                &&inputReady(now)){phase="LISTENING";version++;}
        if(done&&!inFlight&&phase.equals("PRESENTING")&&now>=answerHoldUntil){phase="WAITING";version++;}
        if(phase.equals("WAKE_PREVIEW")&&now>=listenUntil){close("wake_unconfirmed");return null;}
        if(inFlight&&now>=generationUntil){recoverRequest("generation_timeout");return null;}
        if(!done&&Set.of("ANSWER_READY","PRESENTING").contains(phase)&&now>=presentationUntil){phase="WAITING";reason="presentation_unconfirmed";receipt="";version++;}
        if(phase.equals("WAITING")&&idleUntil>0&&now>=idleUntil){idleUntil=0;reason="idle_timeout";version++;}
        if(phase.equals("LISTENING")&&!draft.hasInput()&&queued.isEmpty()&&now>=listenUntil){phase="WAITING";reason="wake_no_question";version++;}
        if(draft.hasInput()&&!draft.finalized()&&now-draft.changedAt()>60000){
            boolean collecting=collectingInput();draft.clear();draftKeys.clear();cameraShotPending=false;voiceCameraIntents.clear();
            if(collecting){recoverRequest("input_unconfirmed");return null;}
            reason="input_unconfirmed";phase=inFlight||outputPending?phase:"WAITING";version++;
        }
        if(phase.equals("SNAPSHOT")&&recapturePending){
            // Explicit replacement only: newest capture identity wins; old callbacks cannot replace its frame.
            if(!draft.hasInput())collectionQuietAt=photoOnlyAt;
            startCapture(now,pendingCaptureSource==null?"FOLD_REAR":pendingCaptureSource,true);recapturePending=false;photoOnlyAt=-1;
        }
        if(phase.equals("SNAPSHOT")&&!snapshotReady){
            if(now>=snapshotUntil)for(String src:expectedSources)if(!snapshotImages.containsKey(src))failedSources.putIfAbsent(src,"snapshot_timeout");
            resolveSnapshot(now);
        }
        if(capacity&&phase.equals("SNAPSHOT")&&snapshotReady){
            // [WHY 2026-10-25] 음성 입력 quiet는 speechQuietMs(설정 연동), 사진-only quiet는 고정 utteranceQuietMs — 발화-종료 대기 off 시 텍스트 수집을 지연시키지 않는다.
            if(collectingSnapshot){
                if(draft.changedAt()>=0&&!draft.finalized())return null;
                if(now-(draft.hasInput()?draft.changedAt():Math.max(collectionQuietAt,photoReadyAt))<(draft.hasInput()?speechQuietMs():settings.utteranceQuietMs()))return null;
            }else if(now-collectionQuietAt<speechQuietMs())return null;
            var images=expectedSources.stream().filter(snapshotImages::containsKey).map(snapshotImages::get).toList();
            String text=collectingSnapshot?(draft.hasInput()?draft.text():PHOTO_QUESTION):pendingRequest.question();
            if(collectingSnapshot)collectingKeys.addAll(draftKeys);
            if(images.isEmpty()&&(!explicitTextOnly||collectingSnapshot&&!draft.hasInput())){
                String failure=reason.isBlank()?"snapshot_unavailable":reason;
                if(collectingSnapshot){draft.clear();draftKeys.clear();clearDraftCamera();}resetCollection();recoverRequest(failure);return null;
            }
            var sources=collectingKeys.stream().map(NovaFocusHistoryService::digest).collect(java.util.stream.Collectors.toSet());
            var request=new Request(activation,pendingRequest.requestId(),text,snapshotImageBase64,snapshotImageMediaType,sources,
                pendingRequest.answerSelection(),pendingRequest.settingsVersion(),pendingRequest.answerLengthChars(),pendingRequest.quickAnswerEnabled(),pendingRequest.webSearchEnabled(),pendingRequest.reasoningPreset(),images);
            question=text;commitKeys(collectingKeys);
            if(collectingSnapshot){draft.clear();draftKeys.clear();clearDraftCamera();}
            pendingRequest=null;snapshotImageBase64=null;snapshotImageMediaType=null;clearCapture();snapshotReady=false;resetCollection();
            phase="THINKING";inFlight=true;inFlightRequest=request.requestId();generationUntil=now+90000;version++;return request;
        }
        if(capacity&&!inFlight&&!outputPending&&phase.equals("LISTENING")&&inputReady(now)){
            boolean fromDraft=queued.isEmpty();
            // An explicit photo alone is useful; a partial voice segment still waits for its final.
            if(fromDraft&&draft.changedAt()>=0&&!draft.finalized())return null;
            var next=fromDraft?new PendingInput(draft.hasInput()?draft.text():PHOTO_QUESTION,draftKeys,draftCameraShot()||photoOnlyAt>=0,draft.changedAt()):queued.removeFirst();
            if(next.text().codePointCount(0,next.text().length())>2000){reason="focus_input_limit";version++;return null;}
            if(!answer.isEmpty())retained=view(now);
            question=next.text();reason="";
            var keys=new LinkedHashSet<>(next.keys());if(keys.isEmpty())keys.add("photo-"+UUID.randomUUID());
            String source=String.join("\n",keys);
            String requestKey=NovaFocusHistoryService.digest((keys.size()==1&&source.startsWith("typed-")?"typed:":"")+source);
            var request=new Request(activation,requestKey,question,null,null,keys.stream().map(NovaFocusHistoryService::digest).collect(java.util.stream.Collectors.toSet()),
                settings.answerSelectionOrDefault(),settingsVersion,settings.effectiveAnswerLengthChars(),settings.quickAnswer(),settings.webSearchEnabled(),settings.effectiveReasoningPreset(),List.of());
            runPresentation=settings.effectivePresentation();
            foldPartial="";partialVersionReserved=false;answer=receipt="";turn="";
            grounding=null;modelOutcome=null;answerHoldUntil=0;
            boolean cameraShot=next.cameraShot();if(cameraShot)cameraMode=true;
            snapshotTrigger=cameraShot?"camera_wake":snapshotEnabled()?"auto":"none";
            if(cameraAllowed()&&(cameraShot||snapshotEnabled())){
                collectionQuietAt=fromDraft?(draft.hasInput()?draft.changedAt():photoOnlyAt):next.finalAt();
                // A manually confirmed question is already its own turn; arriving speech is the next turn.
                collectingSnapshot=fromDraft&&keys.stream().noneMatch(k->k.startsWith("typed-"));
                if(fromDraft&&!collectingSnapshot){draft.clear();draftKeys.clear();}
                collectingKeys.clear();collectingKeys.addAll(keys);
                pendingRequest=request;if(fromDraft){photoOnlyAt=-1;cameraOpenPending=false;clearDraftCamera();}
                startCapture(now,cameraShot?"FOLD_REAR":settings.snapshotOrDefault().source(),cameraShot);return null;
            }
            if(fromDraft){draft.clear();draftKeys.clear();clearDraftCamera();}photoOnlyAt=-1;
            commitKeys(keys);
            snapshotOutcome="none".equals(snapshotTrigger)?"none":"camera_disabled";
            if(PHOTO_QUESTION.equals(question)){recoverRequest("camera_disabled");return null;}
            phase="THINKING";inFlight=true;inFlightRequest=request.requestId();generationUntil=now+90000;version++;return request;
        }
        return null;
    }
    private void startCapture(long now,String source,boolean cameraShot){
        pendingCaptureId=newCaptureId();pendingCaptureSource=source;
        expectedSources=expectedSources(source,cameraShot);claimUntil=now+DUAL_CLAIM_WINDOW_MS;
        claimedSources.clear();failedSources.clear();snapshotImages.clear();claimedCaptureId=null;
        snapshotReady=false;explicitTextOnly=false;photoReadyAt=-1;snapshotImageBase64=snapshotImageMediaType=null;
        snapshotUntil=now+SNAPSHOT_TIMEOUT_MS;captureAttempts++;phase="SNAPSHOT";snapshotOutcome="pending";version++;
    }
    private boolean snapshotEnabled(){return !Boolean.FALSE.equals(cameraMode)&&settings.snapshotOrDefault().enabled();}
    private boolean cameraAllowed(){return settings.snapshotOrDefault().cameraAllowedOrDefault();}
    private String activeWakeWord(){return activationWakeWord;}
    private String newCaptureId(){return UUID.randomUUID().toString();}
    private void clearCapture(){pendingCaptureId=null;pendingCaptureSource=null;claimedCaptureId=null;expectedSources=List.of();claimedSources.clear();failedSources.clear();snapshotImages.clear();claimUntil=0;}
    private String primarySource(){return expectedSources.isEmpty()?"phone":expectedSources.get(0);}
    /** 단일 슬롯 모드는 어떤 장치 라벨이 와도 같은 슬롯으로 모은다(기존 단일 이미지 계약). */
    private String slotFor(String source){
        String raw=slotOf(source);
        if(expectedSources.size()==1)return primarySource();
        return raw==null?primarySource():raw;
    }
    private static String slotOf(String source){return source==null||source.isBlank()?null:source.trim().toLowerCase(java.util.Locale.ROOT);}
    /** 설정값 → 기대 source 슬롯. 장치 라벨은 기존 allowlist(watch|phone|glasses)를 재사용한다. */
    private static List<String> expectedSources(String configured,boolean cameraShot){
        if(cameraShot)return List.of("phone");
        return switch(Objects.toString(configured,"FOLD_REAR")){
            case "DUAL"->List.of("phone","watch");
            case "META_GLASSES"->List.of("glasses");
            default->List.of("phone");};
    }
    /** 기대한 모든 source가 수신·실패·claim 기한 초과로 해소되면 발행을 진행한다. 실패만 모이면 텍스트 폴백. */
    private void resolveSnapshot(long now){
        long window=expectedSources.size()>1?claimUntil:snapshotUntil;
        var resolved=!expectedSources.isEmpty()&&expectedSources.stream().allMatch(s->
            snapshotImages.containsKey(s)||failedSources.containsKey(s)||(!claimedSources.contains(s)&&now>=window));
        if(!resolved)return;
        if(snapshotImages.isEmpty())snapshotFailed(failedSources.values().stream().findFirst().orElse("snapshot_timeout"),now);
        else if(!snapshotReady){snapshotReady=true;photoReadyAt=now;version++;}
    }
    /** 촬영 실패는 질문과 오류를 보존하되 사진 없는 모델 요청을 자동 발행하지 않는다. */
    private void snapshotFailed(String code,long now){
        clearCapture();snapshotImageBase64=null;snapshotImageMediaType=null;
        if(pendingRequest!=null&&!snapshotReady){snapshotReady=true;photoReadyAt=now;}
        reason=code;snapshotOutcome=code;version++;
    }
    /** 생산자 폴링에 실려 나가는 단발 명령. claim되지 않은 명령만 신규 촬영을 허용한다. */
    Command pendingCommand(long now,long settingsVersion){
        if(!phase.equals("SNAPSHOT")||pendingRequest==null||pendingCaptureId==null||snapshotReady||now>=snapshotUntil)return null;
        return new Command("snapshot",server,activation,pendingRequest.requestId(),pendingCaptureId,pendingCaptureSource,
            Math.max(0,snapshotUntil-now),settingsVersion,!claimedSources.isEmpty(),snapshotTrigger,
            List.copyOf(expectedSources),Set.copyOf(claimedSources));
    }
    /** 서버 시각 기준 만료 검사를 포함한 생산자 claim. source별로 최초 claim만 촬영을 시작한다. */
    int claimSnapshot(String requestId,String captureId,long now){
        return claimSnapshot(requestId,captureId,null,now);
    }
    int claimSnapshot(String requestId,String captureId,String source,long now){
        if(!(phase.equals("SNAPSHOT")&&pendingRequest!=null&&pendingRequest.requestId().equals(requestId)
            &&pendingCaptureId!=null&&pendingCaptureId.equals(captureId)&&!snapshotReady&&now<snapshotUntil))
            return CLAIM_REJECTED;
        String slot=slotFor(source);
        if(!expectedSources.contains(slot))return CLAIM_REJECTED;
        if(claimedSources.add(slot)){if(claimedCaptureId==null)claimedCaptureId=captureId;captureGrants++;version++;return CLAIM_GRANTED;}
        return CLAIM_JOINED;
    }
    int acceptSnapshot(String requestId,String captureId,String imageBase64,String imageMediaType,long now){
        return acceptSnapshot(requestId,captureId,null,imageBase64,imageMediaType,now);
    }
    int acceptSnapshot(String requestId,String captureId,String source,String imageBase64,String imageMediaType,long now){
        if(imageBase64==null||imageBase64.isBlank())throw new IllegalArgumentException("focus_snapshot_image_required");
        if(requestId==null||requestId.length()>256||captureId==null||captureId.isBlank()||captureId.length()>128)throw new IllegalArgumentException("invalid_focus_snapshot");
        String raw=slotOf(source);String slot=slotFor(source);
        String identity=requestId+":"+slot+":"+NovaFocusHistoryService.digest(Objects.toString(imageMediaType,"")+"\n"+imageBase64);
        var prior=acceptedSnapshots.get(captureId+":"+slot);
        if(prior!=null){
            if(prior.equals(identity)){duplicatesSuppressed++;return SNAPSHOT_DUPLICATE;}
            throw new IllegalArgumentException("focus_snapshot_conflict");
        }
        // 결과는 활성 요청·활성 capture·기대 source·해당 source claim이 모두 일치할 때만 수락한다.
        if(phase.equals("SNAPSHOT")&&pendingRequest!=null&&pendingRequest.requestId().equals(requestId)
            &&pendingCaptureId!=null&&pendingCaptureId.equals(captureId)&&expectedSources.contains(slot)
            &&claimedSources.contains(slot)&&!snapshotReady&&now<snapshotUntil){
            snapshotImages.put(slot,new SnapImage(raw==null?slot:raw,imageBase64,imageMediaType));
            if(snapshotImages.size()==1){snapshotImageBase64=imageBase64;snapshotImageMediaType=imageMediaType;}
            capturesCompleted++;snapshotOutcome="captured";
            acceptedSnapshots.put(captureId+":"+slot,identity);
            while(acceptedSnapshots.size()>8)acceptedSnapshots.remove(acceptedSnapshots.keySet().iterator().next());
            resolveSnapshot(now);
            version++;return SNAPSHOT_ACCEPTED;
        }
        duplicatesSuppressed++;return SNAPSHOT_STALE;
    }
    boolean failSnapshot(String requestId,String captureId,String code,long now){
        return failSnapshot(requestId,captureId,null,code,now);
    }
    boolean failSnapshot(String requestId,String captureId,String source,String code,long now){
        if(phase.equals("SNAPSHOT")&&pendingRequest!=null&&pendingRequest.requestId().equals(requestId)
            &&pendingCaptureId!=null&&pendingCaptureId.equals(captureId)&&!snapshotReady){
            String slot=slotFor(source);
            if(!expectedSources.contains(slot)||failedSources.containsKey(slot)||snapshotImages.containsKey(slot))return false;
            failedSources.put(slot,code==null||code.isBlank()?"snapshot_failed":code);
            resolveSnapshot(now);version++;return true;
        }
        return false;
    }
    // Source keys are retained separately from content; close keeps the delivery watermark.
    private final Set<String> draftKeys=new LinkedHashSet<>();
    boolean input(ConversateQuestionPolicy.Utterance u,long now){
        boolean consumed=receive(u,now);if(consumed&&draft.contains(key(u))&&!committed.contains(key(u))&&draftKeys.size()<64)draftKeys.add(key(u));return consumed;
    }
    boolean accepts(Request request){return inFlight&&activation.equals(request.activationId())&&inFlightRequest.equals(request.requestId())&&phase.equals("THINKING");}
    /** Queue eligibility uses the original generation deadline, without advancing or consuming buffered input. */
    boolean expired(Request request,long now){return !accepts(request)||now>=generationUntil;}
    void accepted(Request request,String turnId){if(accepts(request)){turn=turnId;version++;}}
    void foldPartial(Request request,String turnId,String text){
        if(!accepts(request)||!turn.equals(turnId)||text==null||text.length()>8000
                ||text.length()<=foldPartial.length()||!text.startsWith(foldPartial))return;
        if(!partialVersionReserved){answerVersion++;partialVersionReserved=true;}
        foldPartial=text;version++;
    }
    boolean foldPrefixMatches(String text){return foldPartial.isEmpty()||text!=null&&text.startsWith(foldPartial);}
    // The public view may retain the previous answer while this request is thinking.
    boolean hasPartial(Request request){return accepts(request)&&partialVersionReserved;}
    void answer(Request request,String turnId,String text,String ticket,long now){
        answer(request,turnId,text,ticket,now,null);
    }
    void answer(Request request,String turnId,String text,String ticket,long now,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounded){
        answer(request,turnId,text,ticket,now,grounded,null);
    }
    void answer(Request request,String turnId,String text,String ticket,long now,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounded,NovaFocusAnswer.ModelOutcome outcome){
        if(!accepts(request)||!turnId.equals(turn))return;
        if(text==null||text.isBlank()){recoverRequest("focus_empty_answer");return;}
        if(grounded!=null&&(!grounded.publicationReady()||!Objects.equals(text,grounded.originalText()))){recoverRequest("focus_grounding_publication_held");return;}
        if(!foldPrefixMatches(text)){recoverRequest("focus_stream_final_mismatch");return;}
        retained=null;failedQuestion=failedReason="";
        grounding=grounded;modelOutcome=outcome;
        inFlight=false;runAnswerLength=request.answerLengthChars();answer=NovaFocusHistoryService.clip(text,8000);answerTruncated=!answer.equals(text);if(!partialVersionReserved)answerVersion++;foldPartial="";partialVersionReserved=false;receipt=ticket;phase="ANSWER_READY";reason="";
        outputPending=true;firstVisible=done=false;idleUntil=answerHoldUntil=0;
        presentationUntil=presentationDeadline(now);
        version++;
    }
    void failed(Request request,String code){if(accepts(request))recoverRequest(code);}
    /** Finish a failed request without destroying the wearer's active conversation. */
    private void recoverRequest(String code){
        // 실패한 확정 질문은 다음 질문이 덮어써도 view에 남겨 재시도 어포던스로 쓴다.
        if(inFlight&&!question.isBlank()){failedQuestion=question;failedReason=code;}
        if(retained!=null){answer=retained.answerText();question=retained.questionText();turn=retained.turnId();answerVersion=retained.answerVersion();grounding=retained.grounding();modelOutcome=retained.modelOutcome();runPresentation=retained.presentation();retained=null;}
        outputPending=false;resetCollection();
        foldPartial="";partialVersionReserved=false;inFlight=false;inFlightRequest="";pendingRequest=null;clearCapture();snapshotImageBase64=snapshotImageMediaType=null;
        receipt="";firstVisible=done=false;idleUntil=0;phase="WAITING";reason=code;version++;
    }
    void suspend(String code){if(!active())return;if(activeCameraMode())cameraMode=true;if(collectingInput()){draft.clear();draftKeys.clear();clearDraftCamera();}cameraOpenPending=false;if(!draft.hasInput()){cameraShotPending=false;draftSessionCamera=false;}voiceCameraIntents.values().removeIf(v->v.questionSource()==null||!draft.contains(v.questionSource()));recoverRequest(code);}
    void resume(String ticket,long now){if(!active())return;outputPending=!answer.isEmpty();receipt=answer.isEmpty()?"":ticket;firstVisible=done=false;phase=answer.isEmpty()?"WAITING":"ANSWER_READY";presentationUntil=presentationDeadline(now);reason="";version++;}
    private long presentationDeadline(long now){
        var presentation=runPresentation==null?settings.effectivePresentation():runPresentation;
        return now+Math.max(120000,Math.min(1500000L,answer.codePointCount(0,answer.length())*(long)presentation.charIntervalMs()+120000));
    }
    boolean receipt(String instance,String activationId,String turnId,long answerVer,String ticket,String event,long now){
        if(!server.equals(instance)||!activation.equals(activationId)||!turn.equals(turnId)||answerVersion!=answerVer||receipt.isEmpty()||!receipt.equals(ticket)||!active())return false;
        if(event.equals("first_visible")){if(!firstVisible){firstVisible=true;phase="PRESENTING";version++;}return true;}
        if(!event.equals("presentation_done")||!firstVisible)return false;
        if(!done){outputPending=false;done=true;answerHoldUntil=now+(runPresentation==null?settings.effectivePresentation():runPresentation).tailHoldMs();
            idleUntil=now+settings.followupIdleMs();listenUntil=idleUntil;version++;}return true;
    }
    private String currentRequestId(){return !active()?"":pendingRequest!=null?pendingRequest.requestId():inFlightRequest;}
    /** 실패 질문이 지금 표시 중인 질문과 다를 때만 노출 — 같으면 questionText가 이미 그 질문이다. */
    private String failedQuestionView(){return failedQuestion.isBlank()||Objects.equals(failedQuestion,question)?null:failedQuestion;}
    private Boolean failedQuestionRetryable(){return failedQuestionView()==null?null:failedReason.startsWith("focus_")||failedReason.startsWith("model_")||Set.of("backend_timeout","backend_unavailable").contains(failedReason);}
    View view(long now){
        if(retained!=null&&foldPartial.isEmpty())return new View(server,activation,retained.turnId(),version,retained.answerVersion(),active(),phase,visibleDraft(),retained.questionText(),retained.answerText(),retained.renderTarget(),null,0,reason,retained.presentation(),retained.answerTruncated(),retained.hasMoreOnFold(),retained.answerLengthChars(),retained.grounding(),true,retained.modelOutcome(),gesture(now),luna(now),currentRequestId(),failedQuestionView(),failedQuestionRetryable(),cameraModeView());
        return new View(server,activation,turn,version,answerVersion,active(),phase,
        visibleDraft(),question,inFlight&&!foldPartial.isEmpty()?foldPartial:answer,grounding==null?target:"fold",receipt,Math.max(0,idleUntil-now),reason,runPresentation==null?settings.effectivePresentation():runPresentation,answerTruncated,answerTruncated,runAnswerLength,grounding,!inFlight||foldPartial.isEmpty(),modelOutcome,gesture(now),luna(now),currentRequestId(),failedQuestionView(),failedQuestionRetryable(),cameraModeView());}
    Map<String,Object> diagnostics(){var m=new LinkedHashMap<String,Object>();
        m.put("active",active());m.put("phase",phase);m.put("stateVersion",version);m.put("answerVersion",answerVersion);
        m.put("bufferedQuestions",queued.size()+(draft.hasInput()?1:0));m.put("snapshotPending",phase.equals("SNAPSHOT")&&pendingRequest!=null);
        m.put("captureAttempts",captureAttempts);m.put("capturesCompleted",capturesCompleted);m.put("duplicateSuppressed",duplicatesSuppressed);
        m.put("captureGrants",captureGrants);m.put("textFallbacks",textFallbacks);
        m.put("wakeKind",wakeKind);m.put("snapshot.trigger",snapshotTrigger);m.put("snapshot.outcome",snapshotOutcome);
        m.put("snapshot.sources",List.copyOf(expectedSources));m.put("snapshot.claimed",List.copyOf(claimedSources));
        m.put("snapshot.accepted",List.copyOf(snapshotImages.keySet()));m.put("snapshot.failed",List.copyOf(failedSources.keySet()));return Map.copyOf(m);}
}
