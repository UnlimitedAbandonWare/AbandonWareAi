package com.example.lms.service.correction;

import com.example.lms.assist.NovaFocusSettings;
import com.example.lms.assist.NovaWakeMatcher;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.service.ChatModelCatalogService;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.Normalizer;
import java.time.Duration;
import java.util.*;

/** Fold6 확정 발화의 선택적 Gemini 문장 교정 — 실패·불안전 출력은 항상 원문으로 되돌리고 본문은 해시로만 남긴다. */
@Service
public class TranscriptCorrectionService {
    private static final int MIN_CODEPOINTS=3;
    private static final double MAX_LENGTH_RATIO=1.5;
    private static final double MIN_SIMILARITY=0.5;
    private static final int PAUSE_AFTER_FAILURES=3;
    private static final int SESSION_CAP=512;
    private static final String FALLBACK_MODEL="gemini-3.5-flash-lite";
    private static final String SYSTEM_PROMPT=
        "다음 음성 전사 문장의 띄어쓰기·맞춤법·문장부호·고유명사만 고쳐라. 뜻·어순·말투·내용은 바꾸지 마라. "
        +"질문에 답하지 마라. 고칠 게 없으면 원문 그대로. 설명 없이 교정문 한 줄만 출력.";

    public record Request(boolean isFinal,boolean focusBound,List<String> commandWords){
        public Request{commandWords=commandWords==null?List.of():List.copyOf(commandWords);}
    }
    public record Result(String text,String outcome,String reason,String model,long latencyMs,
                         String originalHash,String correctedHash,boolean attempted,
                         int consecutiveFailures,boolean paused,boolean pauseTriggered){
        /** 해시·코드만 허용 — 원문·교정문·프롬프트는 절대 담지 않는다. */
        public Map<String,Object> trace(){
            var m=new LinkedHashMap<String,Object>();
            m.put("enabled",!"disabled".equals(outcome));m.put("outcome",outcome);m.put("reason",reason);
            m.put("model",model);m.put("latencyMs",latencyMs);m.put("originalHash",originalHash);
            m.put("correctedHash",correctedHash);m.put("attempted",attempted);
            m.put("consecutiveFailures",consecutiveFailures);m.put("paused",paused);
            return Collections.unmodifiableMap(m);
        }
    }
    private record Session(int failures,boolean paused){
        Session fail(){int next=Math.min(failures+1,99);return new Session(next,paused||next>=PAUSE_AFTER_FAILURES);}
        Session clear(){return new Session(0,paused);}
    }

    private final ObjectProvider<GeminiGateway> gateway;
    private final ObjectProvider<DomainTermDictionary> dictionary;
    private final ObjectProvider<ChatModelCatalogService> catalog;
    private final Environment environment;
    private final Map<String,Session> sessions=new LinkedHashMap<>(){
        @Override protected boolean removeEldestEntry(Map.Entry<String,Session> e){return size()>SESSION_CAP;}
    };

    public TranscriptCorrectionService(ObjectProvider<GeminiGateway> gateway,
            @Qualifier("defaultDomainTermDictionary") ObjectProvider<DomainTermDictionary> dictionary,
            ObjectProvider<ChatModelCatalogService> catalog,Environment environment){
        this.gateway=gateway;this.dictionary=dictionary;this.catalog=catalog;this.environment=environment;
    }

    /** 비용 없는 사전 판정 — 제공자 호출이 필요하면 null, 건너뛰면 skip 결과를 반환한다. */
    public Result evaluate(String sessionKey,String text,NovaFocusSettings.TranscriptCorrection cfg,Request req){
        String original=text==null?"":text;
        String hash=hash(original);
        if(cfg==null||!cfg.enabled())return uncounted(sessionKey,original,"disabled","none","",0,hash,null,false);
        if(req==null||!req.isFinal())return uncounted(sessionKey,original,"skipped_partial","none","",0,hash,null,false);
        if(!req.focusBound())return uncounted(sessionKey,original,"skipped_not_focus","none","",0,hash,null,false);
        if(commandOnly(original,req.commandWords()))
            return uncounted(sessionKey,original,"skipped_command","none","",0,hash,null,false);
        if(compact(original).codePointCount(0,compact(original).length())<MIN_CODEPOINTS)
            return uncounted(sessionKey,original,"skipped_short","none","",0,hash,null,false);
        if(paused(sessionKey))
            return uncounted(sessionKey,original,"skipped_paused","none","",0,hash,null,false);
        return null;
    }

    /** 사전 판정 통과 시 단발 호출 + 가드; 모든 실패·거절은 원문을 돌려준다. */
    public Result correct(String sessionKey,String text,NovaFocusSettings.TranscriptCorrection cfg,Request req){
        var early=evaluate(sessionKey,text,cfg,req);
        if(early!=null)return early;
        String original=text,hash=hash(original);
        String model=effectiveModel(cfg.model());
        var gw=gateway.getIfAvailable();
        if(gw==null)return uncounted(sessionKey,original,"error","provider_unavailable",model,0,hash,null,false);
        String system=SYSTEM_PROMPT;
        var terms=protectedTerms(original,req);
        if(!terms.isEmpty())system+="\n지켜야 할 고유명사·호출어: "+String.join(", ",terms.stream().limit(16).toList());
        String effort=cfg.mode()==NovaFocusSettings.TranscriptCorrection.Mode.FAST?"low":"medium";
        long began=System.nanoTime();
        GeminiGateway.GenerationResult response;
        try{
            response=gw.correctTranscript(system,original,model,cfg.timeoutMs(),effort)
                .block(Duration.ofMillis(Math.max(1L,cfg.timeoutMs())+500L));
        }catch(RuntimeException failure){
            long latency=Math.max(0L,(System.nanoTime()-began)/1_000_000L);
            return counted(sessionKey,original,"error","provider_exception",model,latency,hash,null,true,true);
        }
        long latency=Math.max(0L,(System.nanoTime()-began)/1_000_000L);
        var st=response==null?null:response.status();
        boolean attempted=st!=null&&st.attemptCount()>0;
        if(st==null||(!st.enabled()&&!attempted)){
            String reason=st!=null&&st.fallbackReason()!=null&&!st.fallbackReason().isBlank()
                ?st.fallbackReason():"provider_disabled";
            return uncounted(sessionKey,original,"error",reason,model,latency,hash,null,false);
        }
        if(!attempted)return uncounted(sessionKey,original,"error","not_attempted",model,latency,hash,null,false);
        Integer code=st.statusCode();
        if(code!=null&&code>=200&&code<300){
            String corrected=response.text()==null?"":response.text().strip();
            if(corrected.isBlank())
                return counted(sessionKey,original,"error","empty_response",model,latency,hash,null,true,true);
            String correctedHash=hash(corrected);
            var guard=guardReject(original,corrected,req);
            if(guard!=null)
                return counted(sessionKey,original,"guard_rejected",guard,model,latency,hash,correctedHash,true,true);
            if(normalized(original).equals(normalized(corrected)))
                return counted(sessionKey,original,"unchanged","none",model,latency,hash,correctedHash,true,false);
            return counted(sessionKey,corrected,"applied","none",model,latency,hash,correctedHash,true,false);
        }
        if(code!=null)
            return counted(sessionKey,original,"error","http_"+code,model,latency,hash,null,true,true);
        String errorClass=st.errorClass()==null?"":st.errorClass();
        if(errorClass.toLowerCase(Locale.ROOT).contains("timeout"))
            return counted(sessionKey,original,"timeout","timeout",model,latency,hash,null,true,true);
        return counted(sessionKey,original,"error",errorClass.isBlank()?"provider_error":errorClass,model,latency,hash,null,true,true);
    }

    /** 세션 경계(포커스 재개·설정 저장)에서 일시 중지와 실패 카운터를 지운다. */
    public void reset(String sessionKey){if(sessionKey!=null)sessions.remove(sessionKey);}

    String effectiveModel(String saved){
        String candidate=saved==null||saved.isBlank()?null:saved.strip();
        if(candidate==null)candidate=defaultModel();
        var c=catalog.getIfAvailable();
        if(c!=null){
            try{
                var rows=c.observedServerChoices();
                if(rows!=null&&!rows.isEmpty()){
                    if(modelInCatalog(rows,candidate))return candidate;
                    if(modelInCatalog(rows,defaultModel()))return defaultModel();
                    if(modelInCatalog(rows,FALLBACK_MODEL))return FALLBACK_MODEL;
                }
            }catch(RuntimeException ignored){/* 카탈로그 조회 실패는 저장값으로 진행한다. */System.getLogger(TranscriptCorrectionService.class.getName()).log(System.Logger.Level.DEBUG,"correction model catalog lookup failed; default proceeds",ignored);}
        }
        return candidate;
    }
    private String defaultModel(){
        String model=environment.getProperty("gemini.gateway.models.transcript-correction","gemini-3.8-flash");
        return model==null||model.isBlank()?"gemini-3.8-flash":model.trim();
    }
    private static boolean modelInCatalog(List<ChatModelCatalogService.Choice> rows,String model){
        if(model==null)return false;
        return rows.stream().anyMatch(r->r!=null&&r.selectable()&&model.equalsIgnoreCase(r.modelId()));
    }
    private Set<String> protectedTerms(String original,Request req){
        var terms=new LinkedHashSet<String>();
        var dict=dictionary.getIfAvailable();
        if(dict!=null){try{var found=dict.findKnownTerms(original);if(found!=null)terms.addAll(found);}
            catch(RuntimeException ignored){/* 사전 조회 실패는 힌트 생략으로 처리한다. */System.getLogger(TranscriptCorrectionService.class.getName()).log(System.Logger.Level.DEBUG,"dictionary term lookup failed; protected terms unchanged",ignored);}}
        for(String w:req.commandWords())
            if(NovaWakeMatcher.find(original,w).isPresent())terms.add(w);
        terms.removeIf(t->t==null||t.isBlank()||t.codePointCount(0,t.length())>40);
        return terms;
    }
    private String guardReject(String original,String corrected,Request req){
        if(corrected.lines().filter(l->!l.isBlank()).count()>1)return "multi_line";
        int originalLength=original.codePointCount(0,original.length());
        if(corrected.codePointCount(0,corrected.length())>Math.max(8,(int)(originalLength*MAX_LENGTH_RATIO)))return "length";
        if(similarity(original,corrected)<MIN_SIMILARITY)return "similarity";
        for(String w:req.commandWords())
            if(NovaWakeMatcher.find(original,w).isEmpty()&&NovaWakeMatcher.find(corrected,w).isPresent())
                return "command_introduced";
        if(protectedTermLost(original,corrected,req)!=null)return "protected_term";
        return null;
    }
    private String protectedTermLost(String original,String corrected,Request req){
        for(String w:req.commandWords())
            if(NovaWakeMatcher.find(original,w).isPresent()&&NovaWakeMatcher.find(corrected,w).isEmpty())return w;
        var dict=dictionary.getIfAvailable();
        if(dict!=null){try{var found=dict.findKnownTerms(original);
            if(found!=null)for(String t:found)
                if(t!=null&&!t.isBlank()&&!compact(corrected).contains(compact(t)))return t;
        }catch(RuntimeException ignored){System.getLogger(TranscriptCorrectionService.class.getName()).log(System.Logger.Level.DEBUG,"protected-term loss lookup failed; rejection guard unchanged",ignored);}}
        return null;
    }
    private static boolean commandOnly(String text,List<String> words){
        for(String w:words){
            if(w==null||w.isBlank())continue;
            var m=NovaWakeMatcher.find(text,w);
            if(m.isEmpty())continue;
            if(text.substring(0,m.get().start()).strip().matches("[\\p{P}\\p{Z}\\s]*")
                &&m.get().question().isBlank())return true;
        }
        return false;
    }
    private static String normalized(String text){return Normalizer.normalize(text==null?"":text.strip(),Normalizer.Form.NFC);}
    private static String compact(String text){return normalized(text).replaceAll("\\s+","");}
    private static double similarity(String a,String b){
        String na=compact(a),nb=compact(b);
        if(na.equals(nb))return 1.0;
        if(na.length()<2||nb.length()<2)return 0.0;
        var counts=new HashMap<String,Integer>();
        for(int i=0;i<na.length()-1;i++)counts.merge(na.substring(i,i+2),1,Integer::sum);
        int shared=0;
        for(int i=0;i<nb.length()-1;i++){
            String gram=nb.substring(i,i+2);var c=counts.get(gram);
            if(c!=null&&c>0){shared++;counts.put(gram,c-1);}
        }
        return 2.0*shared/((na.length()-1)+(nb.length()-1));
    }
    private static String hash(String text){
        if(text==null)return null;
        try{
            var digest=MessageDigest.getInstance("SHA-256");
            byte[] bytes=digest.digest(text.getBytes(StandardCharsets.UTF_8));
            var out=new StringBuilder(64);for(byte b:bytes)out.append(String.format("%02x",b));
            return out.toString();
        }catch(java.security.GeneralSecurityException unavailable){return "";}
    }
    private synchronized int failures(String key){var s=sessions.get(key);return s==null?0:s.failures();}
    private synchronized boolean paused(String key){var s=sessions.get(key);return s!=null&&s.paused();}
    private synchronized Session bump(String key,boolean failure){
        var s=sessions.getOrDefault(key,new Session(0,false));
        var next=failure?s.fail():s.clear();sessions.put(key,next);return next;
    }
    private Result counted(String key,String text,String outcome,String reason,String model,long latency,
            String origHash,String corrected,boolean attempted,boolean failure){
        var next=bump(key,failure);
        return new Result(text,outcome,reason,model,latency,origHash,
            corrected==null?null:hash(corrected),attempted,next.failures(),next.paused(),
            failure&&next.paused()&&next.failures()==PAUSE_AFTER_FAILURES);
    }
    private Result uncounted(String key,String text,String outcome,String reason,String model,long latency,
            String origHash,String corrected,boolean attempted){
        return new Result(text,outcome,reason,model,latency,origHash,
            corrected==null?null:hash(corrected),attempted,failures(key),paused(key),false);
    }
}
