package com.example.lms.service.correction;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.Reader;
import java.text.Normalizer;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Two-stage proper-noun repair for ASR text before web search (asrfix 2026-11-12). Provider-free and deterministic.
 * <ol>
 *   <li>Candidate stage: phonetic similarity (Hangul jamo / romanized skeleton via {@link ProperNounTile#distance})
 *       or an exact misheard alias only <em>proposes</em> a lexicon entity for a transcript span.</li>
 *   <li>Confirmation stage: the entity must also be supported by context (domain keywords, entity description words,
 *       co-occurring entities of the same domain in the utterance or recent turns) and, when available, N-best
 *       hypotheses. A rejector keeps the original on missing context, an ordinary-meaning hit (e.g. 스컹크 + 냄새),
 *       ambiguity between entities, or an N-best list that consistently heard the same unregistered name.</li>
 * </ol>
 * All scores are raw heuristics in [0,1], not calibrated probabilities. Text never leaves this class except as the result.
 */
public final class AsrEntityCorrector {
    /** Distance cap for a phonetic candidate (shared with the tile lane). */
    public static final double CANDIDATE_MAX_DISTANCE=ProperNounTile.CANDIDATE_MAX_DISTANCE;
    /** Phonetic similarity a non-alias candidate needs before it can be accepted. */
    static final double MIN_PHONETIC=0.75;
    static final double MIN_SEMANTIC=0.5;
    static final double STRONG_SEMANTIC=0.99;
    static final double ACCEPT=0.62;
    static final double MARGIN=0.08;
    private static final Pattern WORD=Pattern.compile("[\\p{L}\\p{N}]+");

    public record Entity(String canonical,String domain,List<String> validAliases,List<String> misheardAliases,Set<String> keywords){
        public Entity{validAliases=List.copyOf(validAliases);misheardAliases=List.copyOf(misheardAliases);keywords=Set.copyOf(keywords);}
        List<String> names(){var out=new ArrayList<String>();out.add(canonical);out.addAll(validAliases);return out;}
    }
    /** One ASR hypothesis; rank is its list position (0 = top). */
    public record Hypothesis(String text,double confidence){}
    public record Decision(String span,String entity,double phonetic,double semantic,double nbestSupport,double score,String verdict){
        @Override public String toString(){return "AsrEntityDecision["+verdict+"]";}
    }
    public record Result(String text,boolean changed,List<Decision> decisions){
        @Override public String toString(){return "AsrEntityResult[changed="+changed+",decisions="+decisions.size()+"]";}
        public long applied(){return decisions.stream().filter(d->"applied".equals(d.verdict())).count();}
    }

    private final List<Entity> entities;
    private final Map<String,Map<String,Double>> domainKeywords;
    private final Map<String,Set<String>> senses;
    private final Map<String,String> learned;

    public AsrEntityCorrector(List<Entity> entities,Map<String,Map<String,Double>> domainKeywords,Map<String,Set<String>> senses,Map<String,String> learnedAliases){
        this.entities=List.copyOf(entities);
        var dk=new LinkedHashMap<String,Map<String,Double>>();domainKeywords.forEach((k,v)->dk.put(k,Map.copyOf(v)));this.domainKeywords=Map.copyOf(dk);
        var s=new HashMap<String,Set<String>>();senses.forEach((k,v)->s.put(compact(k),Set.copyOf(v)));this.senses=Map.copyOf(s);
        var l=new HashMap<String,String>();if(learnedAliases!=null)learnedAliases.forEach((k,v)->{if(k!=null&&v!=null&&!compact(k).isEmpty())l.put(compact(k),v.strip());});
        this.learned=Map.copyOf(l);
    }
    public AsrEntityCorrector withLearned(Map<String,String> learnedAliases){
        var merged=new HashMap<String,String>(learned);if(learnedAliases!=null)learnedAliases.forEach((k,v)->{if(k!=null&&v!=null)merged.put(compact(k),v.strip());});
        return new AsrEntityCorrector(entities,domainKeywords,senses,merged);
    }
    public int entityCount(){return entities.size();}
    public Optional<Entity> entity(String canonical){String c=compact(canonical);return entities.stream().filter(e->compact(e.canonical()).equals(c)).findFirst();}

    /** Corrects proper-noun spans of {@code text}; context = recent turns (data only), nbest = ASR alternatives incl. or excl. the top. */
    public Result correct(String text,List<String> context,List<Hypothesis> nbest){
        if(text==null||text.isBlank())return new Result(text==null?"":text,false,List.of());
        List<String> ctx=context==null?List.of():context.stream().filter(Objects::nonNull).toList();
        List<Hypothesis> hyps=nbest==null?List.of():nbest.stream().filter(h->h!=null&&h.text()!=null&&!h.text().isBlank()).limit(10).toList();
        var decisions=new ArrayList<Decision>();
        var replacements=new ArrayList<int[]>();var replacementText=new ArrayList<String>();
        var wordPos=new ArrayList<int[]>();var words=new ArrayList<String>();
        Matcher m=WORD.matcher(text);
        while(m.find()){wordPos.add(new int[]{m.start(),m.end()});words.add(m.group());}
        for(int wi=0;wi<words.size();wi++){
            int start=wordPos.get(wi)[0],end=wordPos.get(wi)[1];String token=words.get(wi);
            int merged=mergeWindow(text,wordPos,words,wi,ctx,hyps,decisions,replacements,replacementText);
            if(merged>0){wi+=merged-1;continue;}
            if(knownName(token))continue;
            Decision best=null,second=null;String bestSpan=null;
            for(String span:spans(token)){
                if(span.codePointCount(0,span.length())<2||knownName(span))continue;
                for(var cand:candidatesFor(span)){
                    Entity e=cand.getKey();double phon=cand.getValue();boolean alias=phon>=1.0;
                    String rest=removeOnce(text,start,end);
                    String restKey=compact(rest);
                    if(names(e).stream().anyMatch(n->compact(n).codePointCount(0,compact(n).length())>=2&&restKey.contains(compact(n))))continue; // already present elsewhere
                    double sem=semantic(e,rest,ctx,alias&&learned.containsKey(compact(span)));
                    double support=nbestSupport(e,hyps),keep=nbestSpanKeep(span,hyps);
                    double score=0.55*phon+0.45*sem+(hyps.isEmpty()?0:0.25*support);
                    String verdict=reject(span,e,phon,sem,support,keep,score,rest,ctx,hyps.isEmpty(),alias);
                    var d=new Decision(span,e.canonical(),round(phon),round(sem),round(support),round(score),verdict);
                    if(best==null||d.score()>best.score()){if(best!=null&&!best.entity().equals(d.entity()))second=best;best=d;bestSpan=span;}
                    else if(!best.entity().equals(d.entity())&&(second==null||d.score()>second.score()))second=d;
                }
            }
            if(best==null)continue;
            if("applied".equals(best.verdict())&&second!=null&&"applied".equals(second.verdict())&&best.score()-second.score()<MARGIN)
                best=new Decision(best.span(),best.entity(),best.phonetic(),best.semantic(),best.nbestSupport(),best.score(),"rejected_ambiguous");
            decisions.add(best);
            if("applied".equals(best.verdict())){
                int spanLen=bestSpan.length();
                replacements.add(new int[]{start,start+Math.min(spanLen,token.length())});replacementText.add(best.entity());
            }
        }
        if(replacements.isEmpty())return new Result(text,false,List.copyOf(decisions));
        var out=new StringBuilder(text);
        for(int i=replacements.size()-1;i>=0;i--){int[] r=replacements.get(i);out.replace(r[0],r[1],replacementText.get(i));}
        return new Result(out.toString(),true,List.copyOf(decisions));
    }

    private String reject(String span,Entity e,double phon,double sem,double support,double keep,double score,String rest,List<String> ctx,boolean noNbest,boolean alias){
        if(!alias&&phon<MIN_PHONETIC)return "rejected_phonetic";
        if(sem<MIN_SEMANTIC)return "rejected_no_context";
        var sense=senses.get(compact(span));
        if(sense!=null){String all=compact(rest+" "+String.join(" ",ctx));for(String k:sense)if(all.contains(compact(k)))return "rejected_common_sense";}
        // Every hypothesis heard the same span and none heard the entity: likely an unregistered name, keep it unless context is strong.
        if(!noNbest&&keep>=0.999&&support==0&&sem<STRONG_SEMANTIC)return "rejected_nbest_consistent";
        if(score<ACCEPT)return "rejected_low_score";
        return "applied";
    }

    private List<Map.Entry<Entity,Double>> candidatesFor(String span){
        var out=new ArrayList<Map.Entry<Entity,Double>>();String key=compact(span);
        String learnedTarget=learned.get(key);
        for(Entity e:entities){
            if(learnedTarget!=null&&compact(learnedTarget).equals(compact(e.canonical()))){out.add(Map.entry(e,1.0));continue;}
            if(e.misheardAliases().stream().anyMatch(a->compact(a).equals(key))){out.add(Map.entry(e,1.0));continue;}
            double bestD=1.0;
            for(String n:e.names()){
                String cn=compact(n);int ls=key.codePointCount(0,key.length()),ln=cn.codePointCount(0,cn.length());
                if(ln<2)continue;
                // Same script only: cross-script consonant skeletons are too loose (우선순 ~ Iansan); cross-script goes via misheard aliases.
                if(ProperNounTile.hangulDominant(key)!=ProperNounTile.hangulDominant(cn))continue;
                if(ls*2<ln||ln*2<ls)continue;
                bestD=Math.min(bestD,ProperNounTile.distance(key,cn));
            }
            // Phonetic-only candidates need >=3 Hangul syllables (or >=4 Latin letters): 2-syllable common words collide too often.
            boolean longEnough=ProperNounTile.hangulDominant(key)?key.codePointCount(0,key.length())>=3:key.length()>=4;
            if(longEnough&&bestD>0&&bestD<=CANDIDATE_MAX_DISTANCE)out.add(Map.entry(e,1.0-bestD));
        }
        return out;
    }

    /** Context support: domain keywords (weak = 0.5), entity description words, co-occurring same-domain entities. */
    private double semantic(Entity e,String rest,List<String> ctx,boolean learnedAlias){
        String all=compact(rest+" "+String.join(" ",ctx));double w=0;
        var dk=domainKeywords.getOrDefault(e.domain(),Map.of());
        for(var k:dk.entrySet())if(all.contains(compact(k.getKey())))w+=k.getValue();
        for(String k:e.keywords())if(k.codePointCount(0,k.length())>=2&&all.contains(compact(k)))w+=0.5;
        for(Entity other:entities)if(other!=e&&other.domain().equals(e.domain())
                &&other.names().stream().anyMatch(n->compact(n).codePointCount(0,compact(n).length())>=2&&all.contains(compact(n)))){w+=1.0;break;}
        double sem=Math.min(1.0,w/1.5);
        return learnedAlias?Math.max(sem,0.5):sem;
    }
    /** Rank-decayed share of hypotheses (weight 1/(rank+1)) that contain the entity; lower ranks count less but still count. */
    private static double nbestSupport(Entity e,List<Hypothesis> hyps){
        if(hyps.isEmpty())return 0;double hit=0,total=0;
        for(int i=0;i<hyps.size();i++){double w=1.0/(i+1);total+=w;String h=compact(hyps.get(i).text());
            if(e.names().stream().anyMatch(n->compact(n).length()>=2&&h.contains(compact(n))))hit+=w;}
        return total==0?0:hit/total;
    }
    private static double nbestSpanKeep(String span,List<Hypothesis> hyps){
        if(hyps.isEmpty())return 0;double hit=0,total=0;String s=compact(span);
        for(int i=0;i<hyps.size();i++){double w=1.0/(i+1);total+=w;if(compact(hyps.get(i).text()).contains(s))hit+=w;}
        return total==0?0:hit/total;
    }
    /** ASR may split one proper noun on a space ("클로린 드"): joins up to 3 adjacent Hangul tokens, and when the
     *  joined form is a registered name it goes through the same confirmation gates as an exact alias; a merged hit
     *  always outranks the split form (phonetic 1.0) and replaces the whole span. Returns consumed token count, 0 when nothing applies. */
    private int mergeWindow(String text,List<int[]> wordPos,List<String> words,int i,List<String> ctx,List<Hypothesis> hyps,
            List<Decision> decisions,List<int[]> replacements,List<String> replacementText){
        if(!ProperNounTile.hangulDominant(words.get(i)))return 0;
        var joined=new StringBuilder(words.get(i));
        for(int j=i+1;j<words.size()&&j<i+3;j++){
            String next=words.get(j);
            if(!ProperNounTile.hangulDominant(next))break;
            joined.append(next);
            if(joined.codePointCount(0,joined.length())<3)continue;
            Entity e=entityByName(joined.toString());
            if(e==null)continue;
            int start=wordPos.get(i)[0],end=wordPos.get(j)[1];
            String rest=removeOnce(text,start,end);
            double sem=semantic(e,rest,ctx,false),support=nbestSupport(e,hyps),keep=nbestSpanKeep(joined.toString(),hyps);
            double score=0.55+0.45*sem+(hyps.isEmpty()?0:0.25*support);
            String verdict=reject(joined.toString(),e,1.0,sem,support,keep,score,rest,ctx,hyps.isEmpty(),true);
            decisions.add(new Decision(text.substring(start,end),e.canonical(),1.0,round(sem),round(support),round(score),verdict));
            if(!"applied".equals(verdict))return 0;
            replacements.add(new int[]{start,end});replacementText.add(e.canonical());
            return j-i+1;
        }
        return 0;
    }
    private Entity entityByName(String token){
        String t=compact(token);if(t.isEmpty())return null;
        for(Entity e:entities)for(String n:e.names())if(compact(n).equals(t))return e;
        return null;
    }
    private boolean knownName(String token){return entityByName(token)!=null;}
    private static List<String> names(Entity e){return e.names();}
    /** Token itself, then the token with 1-2 trailing Hangul syllables (particles) dropped; Latin tokens as is. */
    static List<String> spans(String token){
        var out=new ArrayList<String>();out.add(token);
        int cp=token.codePointCount(0,token.length());
        if(ProperNounTile.hangulDominant(token))for(int drop=1;drop<=2&&cp-drop>=2;drop++)out.add(token.substring(0,token.offsetByCodePoints(0,cp-drop)));
        return out;
    }
    private static String removeOnce(String text,int start,int end){return text.substring(0,start)+" "+text.substring(end);}
    static String compact(String s){return Normalizer.normalize(s==null?"":s,Normalizer.Form.NFC).toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]+","");}
    private static double round(double v){return Math.round(v*1000.0)/1000.0;}

    /** Parses the tab-separated lexicon format documented in {@code asr/entity-lexicon.tsv}. */
    public static AsrEntityCorrector parse(Reader reader,Map<String,String> learnedAliases) throws IOException{
        var entities=new ArrayList<Entity>();var domains=new LinkedHashMap<String,Map<String,Double>>();var senses=new LinkedHashMap<String,Set<String>>();
        try(var in=new BufferedReader(reader)){
            String line;
            while((line=in.readLine())!=null){
                if(line.startsWith("\uFEFF"))line=line.substring(1);
                if(line.isBlank()||line.startsWith("#"))continue;
                String[] f=line.split("\t",-1);
                switch(f[0].strip()){
                    case "domain"->{if(f.length<3)continue;var kw=new LinkedHashMap<String,Double>();
                        for(String k:split(f[2])){boolean weak=k.endsWith("~");String w=weak?k.substring(0,k.length()-1):k;if(!w.isBlank())kw.put(w.strip(),weak?0.5:1.0);}
                        domains.put(f[1].strip(),kw);}
                    case "entity"->{if(f.length<3||f[2].isBlank())continue;
                        entities.add(new Entity(f[2].strip(),f[1].strip(),f.length>3?split(f[3]):List.of(),f.length>4?split(f[4]):List.of(),
                            new LinkedHashSet<>(f.length>5?split(f[5]):List.of())));}
                    case "sense"->{if(f.length<3)continue;senses.put(f[1].strip(),new LinkedHashSet<>(split(f[2])));}
                    default->{/* unknown row type ignored for forward compatibility */}
                }
            }
        }
        return new AsrEntityCorrector(entities,domains,senses,learnedAliases);
    }
    private static List<String> split(String s){
        if(s==null||s.isBlank())return List.of();
        return Arrays.stream(s.split("\\|")).map(String::strip).filter(x->!x.isEmpty()).toList();
    }
}
