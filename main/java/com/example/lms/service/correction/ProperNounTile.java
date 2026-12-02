package com.example.lms.service.correction;

import java.text.Normalizer;
import java.util.*;

/**
 * Tile-matrix proper-noun lane for final ASR text: deterministic, provider-free.
 * T2 phonetic candidate generation (Hangul jamo key / cross-script consonant skeleton) is kept separate from
 * the evidence verdict so rerank feature choices can be ablated without changing candidate recall.
 * Every score here is a raw distance in [0,1], not a calibrated probability.
 */
public final class ProperNounTile {
    /** Max phonetic distance for a dictionary/context term to count as a candidate or as a respelling. */
    public static final double CANDIDATE_MAX_DISTANCE=0.34;
    /** A newly introduced token farther than this from every original span did not come from the audio. */
    public static final double FAR_FROM_AUDIO=0.5;

    public record Candidate(String span,String term,double distance){
        @Override public String toString(){return "PhoneticCandidate[redacted]";}
    }
    public record Verdict(String reason,int introduced,int unsupported,int far){
        public boolean safe(){return reason==null;}
    }
    private ProperNounTile(){}

    private static final String[] L={"g","kk","n","d","tt","r","m","b","pp","s","ss","","j","jj","ch","k","t","p","h"};
    private static final String[] V={"a","ae","ya","yae","eo","e","yeo","ye","o","wa","wae","oe","yo","u","wo","we","wi","yu","eu","ui","i"};
    private static final String[] T={"","k","k","k","n","n","n","t","l","k","m","l","l","l","p","l","m","p","p","t","t","ng","t","t","k","t","p","t"};

    private static boolean syllable(int c){return c>=0xAC00&&c<=0xD7A3;}
    private static String norm(String s){return Normalizer.normalize(s==null?"":s,Normalizer.Form.NFC).toLowerCase(Locale.ROOT);}
    static String compact(String s){return norm(s).replaceAll("[^\\p{L}\\p{N}]+","");}
    static List<String> tokens(String s){
        var out=new ArrayList<String>();
        for(String t:norm(s).split("[^\\p{L}\\p{N}]+"))if(!t.isBlank())out.add(t);
        return out;
    }
    static boolean hangulDominant(String s){
        int h=0,o=0;
        for(int c:norm(s).codePoints().toArray()){if(syllable(c))h++;else if(Character.isLetterOrDigit(c))o++;}
        return h>0&&h>=o;
    }
    private static boolean hasLatin(String s){
        for(int c:s.codePoints().toArray())if(c<128&&Character.isLetter(c))return true;
        return false;
    }
    /** Hangul syllables decomposed to conjoining jamo; other letters/digits lower-cased. */
    static String jamo(String s){
        var b=new StringBuilder();
        for(int c:norm(s).codePoints().toArray()){
            if(syllable(c)){int i=c-0xAC00;b.append((char)(0x1100+i/588)).append((char)(0x1161+(i%588)/28));if(i%28>0)b.append((char)(0x11A7+i%28));}
            else if(Character.isLetterOrDigit(c))b.appendCodePoint(c);
        }
        return b.toString();
    }
    static String romanize(String s){
        var b=new StringBuilder();
        for(int c:norm(s).codePoints().toArray()){
            if(syllable(c)){int i=c-0xAC00;b.append(L[i/588]).append(V[(i%588)/28]).append(T[i%28]);}
            else if(Character.isLetterOrDigit(c))b.appendCodePoint(c);
        }
        return b.toString();
    }
    private static String skeleton(String s){String r=romanize(s).replaceAll("[aeiouwy]","");return r.isEmpty()?romanize(s):r;}

    /** Phonetic distance in [0,1]; same-script Hangul uses jamo, cross-script uses the romanized consonant skeleton. */
    public static double distance(String a,String b){
        String ca=compact(a),cb=compact(b);
        if(ca.isEmpty()||cb.isEmpty())return 1.0;
        if(ca.equals(cb))return 0.0;
        boolean ha=hangulDominant(ca),hb=hangulDominant(cb);
        if(ha&&hb)return ratio(jamo(ca),jamo(cb));
        if(!ha&&!hb)return ratio(ca,cb);
        return ratio(skeleton(ca),skeleton(cb));
    }
    private static double ratio(String a,String b){
        int max=Math.max(a.length(),b.length());
        return max==0?0.0:Math.min(1.0,(double)osa(a,b)/max);
    }
    /** Optimal-string-alignment distance (Levenshtein + adjacent transposition). */
    private static int osa(String a,String b){
        int n=a.length(),m=b.length();int[][] d=new int[n+1][m+1];
        for(int i=0;i<=n;i++)d[i][0]=i;for(int j=0;j<=m;j++)d[0][j]=j;
        for(int i=1;i<=n;i++)for(int j=1;j<=m;j++){
            int cost=a.charAt(i-1)==b.charAt(j-1)?0:1;
            d[i][j]=Math.min(Math.min(d[i-1][j]+1,d[i][j-1]+1),d[i-1][j-1]+cost);
            if(i>1&&j>1&&a.charAt(i-1)==b.charAt(j-2)&&a.charAt(i-2)==b.charAt(j-1))d[i][j]=Math.min(d[i][j],d[i-2][j-2]+1);
        }
        return d[n][m];
    }
    /** Original spans: single tokens, adjacent pairs, and Hangul tokens with 1–2 trailing particle syllables dropped. */
    static Set<String> spans(String original){
        var toks=tokens(original);var out=new LinkedHashSet<String>();
        for(int i=0;i<toks.size();i++){
            String t=toks.get(i);out.add(t);
            if(i+1<toks.size())out.add(t+toks.get(i+1));
            int cp=t.codePointCount(0,t.length());
            if(hangulDominant(t))for(int drop=1;drop<=2&&cp-drop>=2;drop++)out.add(t.substring(0,t.offsetByCodePoints(0,cp-drop)));
        }
        return out;
    }

    /** T2: evidence terms phonetically near an original span but not already present in it, nearest first. */
    public static List<Candidate> candidates(String original,Collection<String> terms,int limit){
        if(original==null||terms==null||limit<=0)return List.of();
        String whole=compact(original);var spans=spans(original);var out=new ArrayList<Candidate>();var seen=new HashSet<String>();
        for(String term:terms){
            String key=compact(term);
            if(key.length()<2||whole.contains(key)||!seen.add(key))continue;
            String best=null;double bestD=1.0;
            for(String s:spans){
                int ls=s.codePointCount(0,s.length()),lt=key.codePointCount(0,key.length());
                if(hangulDominant(s)==hangulDominant(key)&&(ls*2<lt||lt*2<ls))continue;
                double d=distance(s,key);if(d<bestD){bestD=d;best=s;}
            }
            if(best!=null&&bestD<=CANDIDATE_MAX_DISTANCE)out.add(new Candidate(best,term.strip(),bestD));
        }
        out.sort(Comparator.comparingDouble(Candidate::distance).thenComparing(Candidate::term));
        return out.size()>limit?List.copyOf(out.subList(0,limit)):List.copyOf(out);
    }

    /**
     * Evidence-bound new-entity verdict. entity_far_from_audio: a new token is phonetically far from every original span.
     * entity_unsupported: a new Latin-script token is absent from evidence and is not a same-script near respelling.
     */
    public static Verdict check(String original,String corrected,Collection<String> evidence){
        String whole=compact(original);var spans=spans(original);
        var ev=new ArrayList<String>();if(evidence!=null)for(String e:evidence){String c=compact(e);if(!c.isEmpty())ev.add(c);}
        int introduced=0,unsupported=0,far=0;
        for(String t:tokens(corrected)){
            if(whole.contains(t))continue;
            introduced++;
            boolean supported=ev.stream().anyMatch(e->e.contains(t));
            double best=1.0;boolean sameScriptNear=false;
            for(String s:spans){double d=distance(s,t);if(d<best)best=d;
                if(d<=CANDIDATE_MAX_DISTANCE&&hangulDominant(s)==hangulDominant(t))sameScriptNear=true;}
            if(best>FAR_FROM_AUDIO)far++;
            if(hasLatin(t)&&!supported&&!sameScriptNear)unsupported++;
        }
        String reason=far>0?"entity_far_from_audio":unsupported>0?"entity_unsupported":null;
        return new Verdict(reason,introduced,unsupported,far);
    }
}
