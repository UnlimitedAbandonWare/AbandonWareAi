package com.example.lms.assist;

import java.util.*;

/** Focus settings are independent of the ordinary caption/cue clocks. */
@com.fasterxml.jackson.annotation.JsonIgnoreProperties({"memoryDefaultsVersion","wakeListenTimeoutExplicit"})
public record NovaFocusSettings(boolean enabled,String wakeWord,int utteranceQuietMs,int followupIdleMs,
                                int wakeListenTimeoutMs,Presentation presentation,boolean recallEnabled,boolean rememberFactsEnabled,
                                Snapshot snapshot,AnswerSelection answerSelection,RecentContext recentContext,Memory memory,
                                @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictInteger.class) Integer answerLengthChars,Boolean quickAnswerEnabled,Boolean webSearchEnabled,ReasoningPreset reasoningPreset,
                                String answerInstruction,AnswerPreset answerPreset,String cameraWakeWord,String exitWord,Boolean gestureTriggerEnabled,
                                Boolean lunaEnabled,String lunaWord,List<LunaScript> lunaScripts,List<String> cameraAliases,
                                @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictInteger.class) Integer lunaScriptIndex,
                                TranscriptCorrection transcriptCorrection,Boolean waitForUtteranceEnd,Boolean followupContextEnabled,List<String> wakeAliases) {
    /** The 29-arg shape is what call sites and stored profile JSON used before
        wakeAliases existed; delegating null keeps those payloads valid. */
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web,ReasoningPreset reasoning,String instruction,AnswerPreset preset,String camera,String exit,Boolean gesture,Boolean luna,String lunaWord,List<LunaScript> scripts,List<String> aliases,Integer scriptIndex,TranscriptCorrection correction,Boolean waitEnd,Boolean followupContext){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,reasoning,instruction,preset,camera,exit,gesture,luna,lunaWord,scripts,aliases,scriptIndex,correction,waitEnd,followupContext,null);
    }
    /** Preserve all pre-continuity constructors and absent JSON flags.
        The 29-arg shape is what call sites and stored profile JSON used before
        waitForUtteranceEnd/followupContextEnabled existed; delegating null,null keeps
        those payloads valid and lets the OrDefault accessors apply the legacy ON
        semantics — passing real booleans here would change old payloads' behavior. */
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web,ReasoningPreset reasoning,String instruction,AnswerPreset preset,String camera,String exit,Boolean gesture,Boolean luna,String lunaWord,List<LunaScript> scripts,List<String> aliases,Integer scriptIndex,TranscriptCorrection correction){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,reasoning,instruction,preset,camera,exit,gesture,luna,lunaWord,scripts,aliases,scriptIndex,correction,null,null);
    }
    /** Existing single-command payloads and constructors retain their semantics. */
    public NovaFocusSettings(boolean enabled,String wakeWord,int utteranceQuietMs,int followupIdleMs,
                             int wakeListenTimeoutMs,Presentation presentation,boolean recallEnabled,boolean rememberFactsEnabled,
                             Snapshot snapshot,AnswerSelection answerSelection,RecentContext recentContext,Memory memory,
                             Integer answerLengthChars,Boolean quickAnswerEnabled,Boolean webSearchEnabled,ReasoningPreset reasoningPreset,
                             String answerInstruction,AnswerPreset answerPreset,String cameraWakeWord,String exitWord,Boolean gestureTriggerEnabled,
                             Boolean lunaEnabled,String lunaWord,List<LunaScript> lunaScripts,List<String> cameraAliases){
        this(enabled,wakeWord,utteranceQuietMs,followupIdleMs,wakeListenTimeoutMs,presentation,recallEnabled,rememberFactsEnabled,
            snapshot,answerSelection,recentContext,memory,answerLengthChars,quickAnswerEnabled,webSearchEnabled,reasoningPreset,
            answerInstruction,answerPreset,cameraWakeWord,exitWord,gestureTriggerEnabled,lunaEnabled,lunaWord,lunaScripts,cameraAliases,null,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web,ReasoningPreset reasoning,String instruction,AnswerPreset preset,String camera,String exit,Boolean gesture,Boolean luna,String lunaWord,List<LunaScript> scripts){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,reasoning,instruction,preset,camera,exit,gesture,luna,lunaWord,scripts,null);
    }
    /** Retain the former constructor and old JSON payloads. */
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web,ReasoningPreset reasoning,String instruction,AnswerPreset preset,String camera){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,reasoning,instruction,preset,camera,null,null,null,null,null);
    }
    /** Pre-luna canonical shape — the three luna fields delegate as null(기본값). */
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web,ReasoningPreset reasoning,String instruction,AnswerPreset preset,String camera,String exit,Boolean gesture){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,reasoning,instruction,preset,camera,exit,gesture,null,null,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick,Boolean web){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,web,null,null,null,null);
    }
    public enum ReasoningPreset {
        FAST("low"),STANDARD("medium"),DEEP("high");
        private final String effort;
        ReasoningPreset(String effort){this.effort=effort;}
        public String effort(){return effort;}
    }
    /** 답변 지침 프리셋. null과 GENERAL은 지침 없음(기존 동작); 입력칸을 고치면 CUSTOM. */
    public enum AnswerPreset {GENERAL,INTERVIEW,CUSTOM}
    /** INTERVIEW 프리셋 기본 지침 — 서버 상수 한 곳에만 둔다. */
    public static final String INTERVIEW_ANSWER_INSTRUCTION="너는 면접 중인 사용자를 돕는 안경 보조다. 들린 면접 질문에 대해 사용자가 그대로 말할 수 있는 1인칭 답변을 짧은 문장 2~4개로 준다. 존댓말, 핵심 먼저, 숫자·경험 예시 1개. 확실하지 않은 사실은 지어내지 않는다.";
    public static final int ANSWER_INSTRUCTION_MAX_CHARS=1200;
    public ReasoningPreset effectiveReasoningPreset(){return reasoningPreset==null?ReasoningPreset.STANDARD:reasoningPreset;}
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory,Integer length,Boolean quick){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,length,quick,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection selection,RecentContext recent,Memory memory){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,selection,recent,memory,null,null);
    }
    /** Local numeric fields reject Jackson's default float/string-to-integer coercion. */
    public static final class StrictInteger extends com.fasterxml.jackson.databind.JsonDeserializer<Integer> {
        @Override public Integer deserialize(com.fasterxml.jackson.core.JsonParser p,com.fasterxml.jackson.databind.DeserializationContext c) throws java.io.IOException {
            if(!p.hasToken(com.fasterxml.jackson.core.JsonToken.VALUE_NUMBER_INT)||!p.getNumberValue().toString().matches("-?[0-9]{1,10}"))
                throw com.fasterxml.jackson.databind.JsonMappingException.from(p,"invalid_display_integer");
            try{return Integer.valueOf(p.getNumberValue().toString());}
            catch(NumberFormatException e){throw com.fasterxml.jackson.databind.JsonMappingException.from(p,"invalid_display_integer");}
        }
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection answerSelection,RecentContext recentContext){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,answerSelection,recentContext,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,AnswerSelection answerSelection){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,answerSelection,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,(AnswerSelection)null);
    }
    /** 사진 호출어만 따로 지정하는 경로 — 나머지 선택 블록은 null(기본값) 위임. */
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember,Snapshot snapshot,String cameraWakeWord){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,snapshot,null,null,null,null,null,null,null,null,null,cameraWakeWord);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation){
        this(enabled,wakeWord,quiet,idle,listen,presentation,false,false,null);
    }
    public NovaFocusSettings(boolean enabled,String wakeWord,int quiet,int idle,int listen,Presentation presentation,boolean recall,boolean remember){
        this(enabled,wakeWord,quiet,idle,listen,presentation,recall,remember,null);
    }
    public record Presentation(boolean sequentialTextEnabled,int charIntervalMs,int maxVisibleLines,
                               boolean autoFadeEnabled,int tailHoldMs,int fadeMs) {
        public Presentation {range(charIntervalMs,50,160);range(maxVisibleLines,4,8);range(tailHoldMs,2000,15000);range(fadeMs,200,1000);}
        public static Presentation defaults(){return new Presentation(true,80,6,true,5000,400);}
    }
    /** 확정된 질문 한 건당 선택한 장치로 사진 한 장. DUAL이면 폰+워치 두 장을 한 트리거로 받는다. null은 구버전 페이로드(필드 없음)를 뜻한다. */
    public record Snapshot(boolean enabled,String source,Boolean cameraAllowed,NovaFocusLensMode lensMode) {
        public Snapshot(boolean enabled,String source,Boolean cameraAllowed){this(enabled,source,cameraAllowed,null);}
        public Snapshot(boolean enabled,String source){this(enabled,source,null);}
        public Snapshot {if(!Set.of("FOLD_REAR","META_GLASSES","DUAL").contains(source))throw new IllegalArgumentException("invalid_nova_settings");}
        /** 카메라 전체 허용 스위치 — false면 어떤 호출어로도 촬영하지 않는다. null=구버전 페이로드(허용). */
        public boolean cameraAllowedOrDefault(){return cameraAllowed==null||cameraAllowed;}
        public NovaFocusLensMode lensModeOrDefault(){return lensMode==null?NovaFocusLensMode.AUTO:lensMode;}
        public static Snapshot defaults(){return new Snapshot(false,"FOLD_REAR",null);}
    }
    /** Omitted blocks mean legacy payloads; FIXED reuses the existing exact-model request gate. */
    public record AnswerSelection(Mode mode,String modelId,Routing routing) {
        public AnswerSelection(Mode mode,String modelId){this(mode,modelId,null);}
        public enum Mode { AUTO,FIXED }
        public AnswerSelection {
            if(mode==null)throw new IllegalArgumentException("invalid_nova_settings");
            if(mode==Mode.AUTO)modelId=null;
            else if(!validModelId(modelId))
                throw new IllegalArgumentException("invalid_nova_settings");
        }
        public static AnswerSelection defaults(){return new AnswerSelection(Mode.AUTO,null);}
    }
    public enum ExecutionTarget { AUTO,API_ONLY,LOCAL_ONLY,GEMINI_WEBSEARCH_ONLY }
    /** RAM-only final input; bounds are rejected, never silently clamped. */
    public record RecentContext(boolean enabled,int maxAgeSeconds,int maxUtterances,int tokenBudget) {
        public RecentContext {range(maxAgeSeconds,30,180);range(maxUtterances,1,12);range(tokenBudget,256,2000);}
        public static RecentContext defaults(){return new RecentContext(true,180,12,2000);}
    }
    /** Optional for old clients; an explicit block constrains every primary/fallback attempt. */
    public record Routing(ExecutionTarget executionTarget,boolean fallbackAllowed,List<String> allowedFallbackIds) {
        /** Stored general-mode preference survives strict mode; this is the execution policy. */
        @com.fasterxml.jackson.annotation.JsonProperty(access=com.fasterxml.jackson.annotation.JsonProperty.Access.READ_ONLY)
        public boolean effectiveFallbackAllowed(){return fallbackAllowed&&executionTarget!=ExecutionTarget.GEMINI_WEBSEARCH_ONLY;}
        public Routing {
            if(executionTarget==null)throw new IllegalArgumentException("invalid_nova_settings");
            allowedFallbackIds=allowedFallbackIds==null?List.of():List.copyOf(allowedFallbackIds);
            if(allowedFallbackIds.size()>3||allowedFallbackIds.stream().anyMatch(id->!validModelId(id)))
                throw new IllegalArgumentException("invalid_nova_settings");
            allowedFallbackIds=allowedFallbackIds.stream()
                .filter(id->!com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(id,null,null))
                .distinct().toList();
        }
    }
    /** Opt-in Focus memory/graph policy. A null mode keeps the legacy recall/remember switches;
        OFF|RECALL|FULL override them. graphMode gates only the private co-mention expansion —
        it is opt-in and OFF by default. webOnUnknown null inherits the server policy. */
    public record Memory(Mode mode,GraphMode graphMode,Integer maxEvidence,EmbeddingPrefer embeddingPrefer,Boolean webOnUnknown) {
        public Memory {
            if(graphMode==null)graphMode=GraphMode.OFF;
            if(maxEvidence==null)maxEvidence=4;
            range(maxEvidence,1,8);
            if(embeddingPrefer==null)embeddingPrefer=EmbeddingPrefer.CLOUD_THEN_LOCAL;
        }
        public enum Mode { OFF,RECALL,FULL }
        public enum GraphMode { OFF,AUTO,ON }
        public enum EmbeddingPrefer { LOCAL_ONLY,LOCAL_THEN_CLOUD,CLOUD_ONLY,CLOUD_THEN_LOCAL }
        public static Memory defaults(){return new Memory(null,GraphMode.OFF,4,EmbeddingPrefer.CLOUD_THEN_LOCAL,null);}
    }
    /** 확정 발화의 선택적 Gemini 문장 교정. null은 구버전 페이로드(OFF와 같음); 시간 범위는 거절이 아니라 가장 가까운 값으로 보정한다. */
    public record TranscriptCorrection(boolean enabled,String model,
                                       @com.fasterxml.jackson.databind.annotation.JsonDeserialize(using=StrictInteger.class) Integer timeoutMs,Mode mode) {
        public TranscriptCorrection {
            timeoutMs=timeoutMs==null?2000:Math.max(500,Math.min(8000,timeoutMs));
            if(mode==null)mode=Mode.NORMAL;
            if(model!=null){model=model.strip();
                if(model.isEmpty())model=null;
                else if(!validModelId(model)||!model.toLowerCase(Locale.ROOT).startsWith("gemini-"))
                    throw new IllegalArgumentException("invalid_nova_settings");}
        }
        public enum Mode { FAST,NORMAL }
        public static TranscriptCorrection defaults(){return new TranscriptCorrection(false,null,2000,Mode.NORMAL);}
    }
    /** 루나 텔레프롬프터 대본 한 편 — 사용자가 저장하는 설정 자산이며 전사 본문이 아니다. 상한은 거절이지 클램프가 아니다. */
    public record LunaScript(String title,String text) {
        public LunaScript {
            if(title!=null)title=title.strip();
            if(text!=null)text=text.replace("\r\n","\n").replace('\r','\n').strip();
            if(title==null||title.isEmpty()||text==null||text.isEmpty()
                ||title.codePointCount(0,title.length())>40||text.codePointCount(0,text.length())>4000
                ||title.codePoints().anyMatch(Character::isISOControl)
                ||text.codePoints().anyMatch(c->Character.isISOControl(c)&&c!='\n'&&c!='\t'))
                throw new IllegalArgumentException("invalid_nova_luna_scripts");
        }
    }
    private static boolean validModelId(String id){return id!=null&&id.length()<=180&&id.matches("[a-zA-Z0-9][a-zA-Z0-9._/:+-]*");}
    // The continuity Booleans (waitForUtteranceEnd/followupContextEnabled) get no
    // validation here on purpose: null is a meaningful "absent payload" state that the
    // OrDefault accessors resolve, so there is nothing to range-check or normalize.
    public NovaFocusSettings {
        if(wakeWord==null||wakeWord.isBlank()||wakeWord.codePointCount(0,wakeWord.length())>16||wakeWord.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_nova_settings");
        wakeWord=wakeWord.strip();range(utteranceQuietMs,500,5000);range(followupIdleMs,5000,120000);range(wakeListenTimeoutMs,3000,30000);
        // 사진 호출어: null이면 기본값 "데빈", 빈 문자열이면 기능 끔. 규칙은 wakeWord와 같고 같은 단어는 불가.
        if(cameraWakeWord!=null){cameraWakeWord=cameraWakeWord.strip();
            if(!cameraWakeWord.isEmpty()){if(cameraWakeWord.codePointCount(0,cameraWakeWord.length())>16||cameraWakeWord.codePoints().anyMatch(Character::isISOControl)||cameraWakeWord.equals(wakeWord))throw new IllegalArgumentException("invalid_nova_settings");}}
        if(presentation==null)presentation=Presentation.defaults();
        if(exitWord!=null){exitWord=exitWord.strip();
            if(exitWord.isBlank()||exitWord.codePointCount(0,exitWord.length())>16||exitWord.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_nova_settings");}
        String effectiveExit=exitWord==null?"\uD074\uB9B0":exitWord;
        if(sameCommand(effectiveExit,wakeWord)||sameCommand(effectiveExit,cameraWakeWord==null?"\uB370\uBE48":cameraWakeWord))throw new IllegalArgumentException("invalid_nova_settings");
        // 루나 호출어: null이면 기본값 "루나". 형식은 저장 때마다 검사하고, 다른 호출어와의 충돌은 기능을 켤 때만 건다
        // (루나 필드가 없는 옛 페이로드·꺼둔 저장은 절대 깨지지 않는다 — 켜는 저장이 관문).
        if(lunaWord!=null){lunaWord=lunaWord.strip();
            if(lunaWord.isEmpty()||lunaWord.codePointCount(0,lunaWord.length())>16||lunaWord.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_nova_luna_word");}
        if(Boolean.TRUE.equals(lunaEnabled)){
            String lw=lunaWord==null?"루나":lunaWord;
            String cam=cameraWakeWord==null?"데빈":cameraWakeWord;
            if(sameCommand(lw,wakeWord)||(!cam.isEmpty()&&sameCommand(lw,cam))||sameCommand(lw,effectiveExit))throw new IllegalArgumentException("invalid_nova_luna_word");}
        if(lunaScripts!=null){
            if(lunaScripts.size()>10)throw new IllegalArgumentException("invalid_nova_luna_scripts");
            long total=0;for(var s:lunaScripts){if(s==null)throw new IllegalArgumentException("invalid_nova_luna_scripts");total+=s.title().codePointCount(0,s.title().length())+s.text().codePointCount(0,s.text().length());}
            if(total>20000)throw new IllegalArgumentException("invalid_nova_luna_scripts");
            lunaScripts=List.copyOf(lunaScripts);}
        if(cameraAliases!=null){
            if(cameraAliases.size()>8)throw new IllegalArgumentException("invalid_nova_camera_aliases");
            var normalized=new ArrayList<String>();
            for(var raw:cameraAliases){
                if(raw==null||raw.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_nova_camera_aliases");
                String alias=java.text.Normalizer.normalize(raw.strip(),java.text.Normalizer.Form.NFC);
                if(alias.isEmpty()||alias.codePointCount(0,alias.length())>16||normalized.stream().anyMatch(a->sameCommand(a,alias)))throw new IllegalArgumentException("invalid_nova_camera_aliases");
                normalized.add(alias);
            }
            cameraAliases=List.copyOf(normalized);
        }
        if(wakeAliases!=null){
            if(wakeAliases.size()>8)throw new IllegalArgumentException("invalid_nova_wake_aliases");
            var normalized=new ArrayList<String>();
            for(var raw:wakeAliases){
                if(raw==null||raw.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_nova_wake_aliases");
                String alias=java.text.Normalizer.normalize(raw.strip(),java.text.Normalizer.Form.NFC);
                if(alias.isEmpty()||graphemeCount(alias)>16||normalized.stream().anyMatch(a->sameCommand(a,alias)))throw new IllegalArgumentException("invalid_nova_wake_aliases");
                normalized.add(alias);
            }
            wakeAliases=List.copyOf(normalized);
        }
        if(lunaScriptIndex!=null)range(lunaScriptIndex,0,9);
        if(answerLengthChars!=null)range(answerLengthChars,80,800);
        answerInstruction=normalizeInstruction(answerInstruction);
    }
    public void validateCameraAliases(){if(cameraAliases!=null)for(var alias:cameraAliases){if(sameCommand(alias,wakeWord)||sameCommand(alias,exitWordOrDefault())||sameCommand(alias,lunaWordOrDefault())||sameCommand(alias,cameraWakeWordOrDefault()))throw new IllegalArgumentException("invalid_nova_camera_aliases");}}
    public void validateWakeAliases(){if(wakeAliases!=null)for(var alias:wakeAliases){if(sameCommand(alias,wakeWord)||sameCommand(alias,exitWordOrDefault())||sameCommand(alias,lunaWordOrDefault())||sameCommand(alias,cameraWakeWordOrDefault()))throw new IllegalArgumentException("invalid_nova_wake_aliases");if(cameraAliases!=null&&cameraAliases.stream().anyMatch(c->sameCommand(c,alias)))throw new IllegalArgumentException("invalid_nova_wake_aliases");}}
    private static int graphemeCount(String value){var it=java.text.BreakIterator.getCharacterInstance(Locale.ROOT);it.setText(value);int n=0;for(int from=it.first(),to=it.next();to!=java.text.BreakIterator.DONE;from=to,to=it.next())n++;return n;}
    public int effectiveAnswerLengthChars(){return answerLengthChars==null?400:answerLengthChars;}
    public String exitWordOrDefault(){return exitWord==null?"\uD074\uB9B0":exitWord;}
    static boolean sameCommand(String left,String right){return java.text.Normalizer.normalize(left.strip(),java.text.Normalizer.Form.NFC).equalsIgnoreCase(java.text.Normalizer.normalize(right.strip(),java.text.Normalizer.Form.NFC));}
    public AnswerPreset effectiveAnswerPreset(){return answerPreset==null?AnswerPreset.GENERAL:answerPreset;}
    /** 비어 있으면 프리셋 기본 문구가 적용되고 GENERAL은 빈 문자열로 기존 동작을 유지한다. */
    public String effectiveAnswerInstruction(){return answerInstruction!=null&&!answerInstruction.isBlank()?answerInstruction:effectiveAnswerPreset()==AnswerPreset.INTERVIEW?INTERVIEW_ANSWER_INSTRUCTION:"";}
    /** 줄바꿈·탭만 허용하는 자유 텍스트; 공백만 남으면 "" 로 정규화해 명시적 비우기를 구분한다. */
    private static String normalizeInstruction(String value){
        if(value==null)return null;
        String text=value.replace("\r\n","\n").replace('\r','\n').strip();
        if(text.codePointCount(0,text.length())>ANSWER_INSTRUCTION_MAX_CHARS||text.codePoints().anyMatch(c->Character.isISOControl(c)&&c!='\n'&&c!='\t'))throw new IllegalArgumentException("invalid_nova_settings");
        return text;
    }
    public List<String> cameraWakeWords(){if(cameraWakeWordOrDefault().isEmpty())return List.of();var words=new ArrayList<String>();words.add(cameraWakeWordOrDefault());if(cameraAliases!=null)words.addAll(cameraAliases);return List.copyOf(words);}
    /** 본 호출어 + 텍스트 별칭 전체 목록 — 첫 항목은 항상 wakeWord. */
    public List<String> wakeWords(){var words=new ArrayList<String>();words.add(wakeWord);if(wakeAliases!=null)words.addAll(wakeAliases);return List.copyOf(words);}
    public boolean quickAnswer(){return Boolean.TRUE.equals(quickAnswerEnabled);}
    /** null retains the existing intent-based policy; false dominates every search decision. */
    public boolean webSearchAllowed(){return !Boolean.FALSE.equals(webSearchEnabled);}
    public Presentation effectivePresentation(){var p=presentation;return !quickAnswer()?p:new Presentation(false,p.charIntervalMs(),p.maxVisibleLines(),p.autoFadeEnabled(),p.tailHoldMs(),p.fadeMs());}
    /** 사진 호출어: null=기본 "데빈", ""=기능 끔. */
    public String cameraWakeWordOrDefault(){return cameraWakeWord==null?"데빈":cameraWakeWord;}
    /** 안경 손짓 선택창: 명시 opt-in만 켠다. null(구버전 페이로드)은 꺼짐. */
    public boolean gestureTriggerEnabledOrDefault(){return Boolean.TRUE.equals(gestureTriggerEnabled);}
    /** 루나 텔레프롬프터: 명시 opt-in만 켠다. null(구버전 페이로드)은 꺼짐. */
    public boolean lunaEnabledOrDefault(){return Boolean.TRUE.equals(lunaEnabled);}
    /** 루나 호출어: null=기본 "루나". 다른 호출어와의 충돌 검사는 lunaEnabled=true일 때만 걸린다. */
    public String lunaWordOrDefault(){return lunaWord==null?"루나":lunaWord;}
    public List<LunaScript> lunaScriptsOrDefault(){return lunaScripts==null?List.of():lunaScripts;}
    public int lunaScriptIndexOrDefault(){return lunaScriptIndex==null?0:lunaScriptIndex;}
    public Snapshot snapshotOrDefault(){return snapshot==null?Snapshot.defaults():snapshot;}
    public AnswerSelection answerSelectionOrDefault(){return answerSelection==null?AnswerSelection.defaults():answerSelection;}
    public RecentContext recentContextOrDefault(){return recentContext==null?RecentContext.defaults():recentContext;}
    public Memory memoryOrDefault(){return memory==null?Memory.defaults():memory;}
    /** Missing flags retain the existing post-final wait and conversation context.
        Tri-state Boolean + !FALSE.equals is the contract: the runtime already waited out
        the utterance quiet window (NovaFocusState.speechQuietMs) and already carried
        recent turns into follow-up answers (NovaFocusService preparedContext/followupEpoch)
        before these toggles existed, so an absent flag must read ON. A primitive boolean
        would deserialize a missing field as false and silently disable continuity for
        every profile saved before 2026-10-24; explicit false still round-trips OFF. */
    public boolean waitForUtteranceEndOrDefault(){return !Boolean.FALSE.equals(waitForUtteranceEnd);}
    public boolean followupContextEnabledOrDefault(){return !Boolean.FALSE.equals(followupContextEnabled);}
    public TranscriptCorrection transcriptCorrectionOrDefault(){return transcriptCorrection==null?TranscriptCorrection.defaults():transcriptCorrection;}
    /** An explicit memory mode overrides the legacy switches; without one the booleans stay authoritative. */
    public boolean effectiveRecallEnabled(){var mode=memoryOrDefault().mode();return mode==null?recallEnabled:mode!=Memory.Mode.OFF;}
    public boolean effectiveRememberFactsEnabled(){var mode=memoryOrDefault().mode();return mode==null?rememberFactsEnabled:mode==Memory.Mode.FULL;}
    public static NovaFocusSettings defaults(){return new NovaFocusSettings(false,"노바",1200,20000,12000,Presentation.defaults(),false,true,Snapshot.defaults(),AnswerSelection.defaults(),RecentContext.defaults(),Memory.defaults(),400,false);}
    private static void range(int value,int min,int max){if(value<min||value>max)throw new IllegalArgumentException("invalid_nova_settings");}
}
