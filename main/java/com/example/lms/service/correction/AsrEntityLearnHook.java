package com.example.lms.service.correction;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.*;

/**
 * User-correction memory hook (asrfix learn lane, 2026-11-12): detects a user re-speaking or
 * explicitly correcting a proper noun and records the confirmed pair via
 * {@link AsrEntityCorrectionService#learn}, which keeps it in {@code awx.asr-entity.user-aliases}.
 * Provider-free and deterministic. Two triggers:
 * <ul>
 *   <li>explicit — "&lt;wrong&gt; 아니라/아니고/말고 &lt;right&gt;" inside one utterance; accepted only
 *       when the wrong token also resolves to that same entity as a corrector candidate.</li>
 *   <li>respeak — the previous utterance carried a lexicon-miss token the corrector mapped to an
 *       entity but could not confirm, and this utterance contains that entity's canonical spelling
 *       while the misheard form is gone.</li>
 * </ul>
 * Pending candidates live exactly one turn. Logs codes and hashes only — never raw text.
 */
@Service
public class AsrEntityLearnHook {
    private static final System.Logger LOG=System.getLogger("awx.asr-entity.learn");
    /** Verdicts meaning "plausible entity, lacked confirmation" — user re-speech resolves these. */
    private static final Set<String> CONFIRMABLE=
        Set.of("rejected_no_context","rejected_nbest_consistent","rejected_low_score","rejected_ambiguous");
    /** Candidate-similarity floor for a learnable pair (user confirmation compensates the slack). */
    private static final double MIN_CANDIDATE_PHONETIC=1.0-ProperNounTile.CANDIDATE_MAX_DISTANCE;
    private static final int MAX_LEARNS_PER_TURN=4;
    private static final java.util.regex.Pattern EXPLICIT=java.util.regex.Pattern.compile(
        "([\\p{L}\\p{N}]+?)\\s*(?:이라고|라고|이랑|랑|이라|이|가|을|를|은|는)?\\s*(?:아니(?:라|고|야|예요)|말고)\\s*([\\p{L}\\p{N}]+)");
    private final AsrEntityCorrectionService svc;
    /** Last turn's unconfirmed guesses: misheard span surface -> candidate canonical. */
    private Map<String,String> pending=Map.of();
    private final Set<String> learnedThisSession=new HashSet<>();

    @Autowired
    public AsrEntityLearnHook(AsrEntityCorrectionService svc){this.svc=svc;}

    /** Feed one user utterance; returns how many aliases were learned this call. */
    public synchronized int onUserUtterance(String text){return onUserUtterance(text,List.of(),List.of());}
    public synchronized int onUserUtterance(String text,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        if(text==null||text.isBlank()){pending=Map.of();return 0;}
        int learned=explicit(text)+respeak(text);
        pending=unconfirmed(text,context,nbest);
        return learned;
    }

    private int explicit(String text){
        int learned=0;
        var m=EXPLICIT.matcher(text);
        while(m.find()&&learned<MAX_LEARNS_PER_TURN){
            String right=entityToken(m.group(2));
            if(right==null)continue;
            String wrong=wrongSpanFor(m.group(1),right);
            if(wrong!=null&&record("explicit",wrong,right))learned++;
        }
        return learned;
    }

    private int respeak(String text){
        if(pending.isEmpty())return 0;
        var said=new HashSet<String>();
        for(String t:ProperNounTile.tokens(text)){
            String e=entityToken(t);
            if(e!=null)said.add(AsrEntityCorrector.compact(e));
        }
        if(said.isEmpty())return 0;
        String now=AsrEntityCorrector.compact(text);
        int learned=0;
        for(var p:pending.entrySet()){
            if(learned>=MAX_LEARNS_PER_TURN)break;
            if(!said.contains(AsrEntityCorrector.compact(p.getValue())))continue;
            if(now.contains(AsrEntityCorrector.compact(p.getKey())))continue; // misheard form is still being said
            if(record("respeak",p.getKey(),p.getValue()))learned++;
        }
        return learned;
    }

    /** Corrector guesses from this utterance that lacked confirmation — the next turn may confirm them. */
    private Map<String,String> unconfirmed(String text,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        var out=new LinkedHashMap<String,String>();
        try{
            for(var d:svc.evaluate(text,context,nbest).decisions()){
                if(!CONFIRMABLE.contains(d.verdict())||d.phonetic()<MIN_CANDIDATE_PHONETIC)continue;
                if(d.phonetic()<0.999&&!longEnough(d.span()))continue;
                if(svc.isEntity(d.entity()))out.putIfAbsent(d.span(),d.entity());
            }
        }catch(RuntimeException ignored){/* a failing corrector must never break the turn */}
        return out;
    }

    /** Particle-stripped span of a token that is itself a lexicon entity, else null. */
    private String entityToken(String raw){
        for(String s:AsrEntityCorrector.spans(raw))if(svc.isEntity(s))return s;
        return null;
    }

    /** Shortest span of {@code raw} that is an unknown token whose corrector candidate is {@code canonical}. */
    private String wrongSpanFor(String raw,String canonical){
        String best=null;
        for(String s:AsrEntityCorrector.spans(raw)){
            if(svc.isEntity(s))continue; // a real entity spelling is not a mishearing
            if(pointsAt(s,canonical))best=s;
        }
        return best;
    }
    private boolean pointsAt(String span,String canonical){
        String cn=AsrEntityCorrector.compact(canonical);
        for(var d:svc.evaluate(span,List.of(),List.of()).decisions())
            if(AsrEntityCorrector.compact(d.entity()).equals(cn)&&d.phonetic()>=MIN_CANDIDATE_PHONETIC)return true;
        return false;
    }
    private static boolean longEnough(String s){
        return ProperNounTile.hangulDominant(s)?s.codePointCount(0,s.length())>=3:s.length()>=4;
    }

    private boolean record(String trigger,String misheard,String canonical){
        String key=AsrEntityCorrector.compact(misheard)+"\t"+AsrEntityCorrector.compact(canonical);
        if(!learnedThisSession.add(key))return false;
        boolean ok=svc.learn(misheard,canonical);
        LOG.log(System.Logger.Level.INFO,"[AWX][asr-learn] trigger={0} ok={1} mis={2} ent={3}",
            trigger,ok,AsrEntityCorrectionService.shortHash(misheard),AsrEntityCorrectionService.shortHash(canonical));
        return ok;
    }
}
