package com.example.lms.service.correction;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.io.InputStreamReader;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Search-entry gate for voice transcripts (asrfix 2026-11-12): runs {@link AsrEntityCorrector} before a web query is built.
 * Mode {@code awx.asr-entity.mode}: off | shadow (decide + log only) | on (apply). Logs carry codes, counts and hashes, never text.
 * User memory: {@code awx.asr-entity.user-aliases} (default data/asr-entity/user-aliases.tsv, "misheard TAB canonical")
 * is re-read when its mtime changes, so a fix recorded once is applied next time.
 */
@Service
public class AsrEntityCorrectionService {
    private static final System.Logger LOG=System.getLogger("awx.asr-entity");
    private static final Pattern WORD=Pattern.compile("[\\p{L}\\p{N}]+");
    private final String mode;
    private final Path userAliases;
    private final AsrEntityCorrector base;
    private volatile AsrEntityCorrector current;
    private volatile long aliasesMtime=-1L;

    @Autowired
    public AsrEntityCorrectionService(@Value("${awx.asr-entity.mode:on}") String mode,
            @Value("${awx.asr-entity.lexicon:asr/entity-lexicon.tsv}") String lexicon,
            @Value("${awx.asr-entity.user-aliases:data/asr-entity/user-aliases.tsv}") String userAliases){
        String m=mode==null?"on":mode.strip().toLowerCase(Locale.ROOT);
        this.mode="off".equals(m)||"shadow".equals(m)?m:"on";
        this.userAliases=userAliases==null||userAliases.isBlank()?null:Path.of(userAliases.strip());
        AsrEntityCorrector loaded;
        try(var in=AsrEntityCorrectionService.class.getClassLoader().getResourceAsStream(lexicon)){
            loaded=in==null?new AsrEntityCorrector(List.of(),Map.of(),Map.of(),Map.of())
                :AsrEntityCorrector.parse(new InputStreamReader(in,StandardCharsets.UTF_8),Map.of());
        }catch(IOException|RuntimeException failure){
            LOG.log(System.Logger.Level.WARNING,"[AWX][asr-entity] lexicon load failed; gate passes text through");
            loaded=new AsrEntityCorrector(List.of(),Map.of(),Map.of(),Map.of());
        }
        this.base=loaded;this.current=loaded;
    }
    /** Test/tooling constructor. */
    AsrEntityCorrectionService(String mode,AsrEntityCorrector corrector,Path userAliases){
        this.mode=mode;this.base=corrector;this.current=corrector;this.userAliases=userAliases;
    }

    public String mode(){return mode;}
    public int entityCount(){return base.entityCount();}
    /** true when {@code canonical} is a lexicon entity's canonical spelling (aliases excluded). */
    public boolean isEntity(String canonical){return canonical!=null&&base.entity(canonical).isPresent();}

    /** Returns the text the search/answer path should use; off/shadow and any failure return the original. */
    public String correctForSearch(String text,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest,String surface){
        if(text==null||text.isBlank()||"off".equals(mode))return text;
        try{
            var result=evaluate(text,context,nbest);
            log(surface,result,text);
            return "on".equals(mode)&&result.changed()?result.text():text;
        }catch(RuntimeException failure){
            LOG.log(System.Logger.Level.DEBUG,"[AWX][asr-entity] correction failed; original kept");
            return text;
        }
    }
    public AsrEntityCorrector.Result evaluate(String text,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        return guardVerbatim(text,corrector().correct(text,context,nbest),context,nbest);
    }

    private AsrEntityCorrector.Result guardVerbatim(String text,AsrEntityCorrector.Result result,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        if(result==null)return new AsrEntityCorrector.Result(text==null?"":text,false,List.of());
        if(!result.changed())return result;
        if(result.decisions().isEmpty())return new AsrEntityCorrector.Result(text,false,List.of());
        var decisions=new ArrayList<AsrEntityCorrector.Decision>();
        var replacements=new ArrayList<int[]>();
        var replacementText=new ArrayList<String>();
        int cursor=0;
        for(var decision:result.decisions()){
            SourceSpan source=locate(text,decision.span(),cursor);
            if(source!=null)cursor=Math.max(cursor,source.tokenEnd());
            if(!"applied".equals(decision.verdict())){
                decisions.add(decision);
                continue;
            }
            if(source==null||verbatimRisk(text,source,decision,context,nbest)){
                decisions.add(withVerdict(decision,"rejected_verbatim_guard"));
                continue;
            }
            decisions.add(decision);
            replacements.add(new int[]{source.start(),source.end()});
            replacementText.add(decision.entity());
        }
        if(replacements.isEmpty())return new AsrEntityCorrector.Result(text,false,List.copyOf(decisions));
        var out=new StringBuilder(text);
        for(int i=replacements.size()-1;i>=0;i--){
            int[] r=replacements.get(i);
            out.replace(r[0],r[1],replacementText.get(i));
        }
        String corrected=out.toString();
        boolean changed=!corrected.equals(text);
        return new AsrEntityCorrector.Result(changed?corrected:text,changed,List.copyOf(decisions));
    }

    private static AsrEntityCorrector.Decision withVerdict(AsrEntityCorrector.Decision d,String verdict){
        return new AsrEntityCorrector.Decision(d.span(),d.entity(),d.phonetic(),d.semantic(),d.nbestSupport(),d.score(),verdict);
    }

    private record SourceSpan(int start,int end,int tokenStart,int tokenEnd,String token){}

    private static SourceSpan locate(String text,String span,int cursor){
        if(text==null||span==null||span.isEmpty())return null;
        Matcher matcher=WORD.matcher(text);
        while(matcher.find()){
            if(matcher.end()<cursor)continue;
            String token=matcher.group();
            if(token.equals(span)||token.startsWith(span)){
                int end=matcher.start()+Math.min(span.length(),token.length());
                return new SourceSpan(matcher.start(),end,matcher.start(),matcher.end(),token);
            }
        }
        int at=text.indexOf(span,Math.max(0,cursor));
        if(at<0&&cursor>0)at=text.indexOf(span);
        return at<0?null:new SourceSpan(at,at+span.length(),at,at+span.length(),span);
    }

    private static boolean verbatimRisk(String text,SourceSpan source,AsrEntityCorrector.Decision decision,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        if(decision.phonetic()>=1.0)return false;
        String token=source.token();
        if(DefaultDomainTermDictionary.isHighIntegrityIdentifier(token))return true;
        if(partOfStructuredIdentifier(text,source))return true;
        if(latinScript(token))return true;
        return stableVerbatimEvidence(decision,context,nbest);
    }

    private static boolean latinScript(String token){
        boolean latin=false;
        for(int i=0;i<token.length();i++){
            char c=token.charAt(i);
            if(Character.isLetter(c)&&!((c>=0xAC00&&c<=0xD7A3)||(c>=0x1100&&c<=0x11FF)||(c>=0x3130&&c<=0x318F)))latin=true;
        }
        return latin&&!ProperNounTile.hangulDominant(token);
    }

    private static boolean partOfStructuredIdentifier(String text,SourceSpan source){
        return joinerBefore(text,source.tokenStart())||joinerAfter(text,source.tokenEnd());
    }

    private static boolean joinerBefore(String text,int index){
        int at=index-1;
        return at>0&&isJoiner(text.charAt(at))&&Character.isLetterOrDigit(text.charAt(at-1));
    }

    private static boolean joinerAfter(String text,int index){
        return index<text.length()-1&&isJoiner(text.charAt(index))&&Character.isLetterOrDigit(text.charAt(index+1));
    }

    private static boolean isJoiner(char c){
        return c=='-'||c=='_'||c=='.'||c=='+'||c=='/'||c=='@'||c==':';
    }

    private static boolean stableVerbatimEvidence(AsrEntityCorrector.Decision decision,List<String> context,List<AsrEntityCorrector.Hypothesis> nbest){
        String span=AsrEntityCorrector.compact(decision.span()),entity=AsrEntityCorrector.compact(decision.entity());
        if(span.isEmpty())return false;
        if(nbest!=null&&!nbest.isEmpty()){
            boolean any=false,allKeep=true,entitySeen=false;
            for(var hypothesis:nbest){
                if(hypothesis==null||hypothesis.text()==null||hypothesis.text().isBlank())continue;
                any=true;
                String compact=AsrEntityCorrector.compact(hypothesis.text());
                if(!compact.contains(span))allKeep=false;
                if(!entity.isEmpty()&&compact.contains(entity))entitySeen=true;
            }
            if(any&&allKeep&&!entitySeen)return true;
        }
        if(context!=null)for(String turn:context){
            if(turn==null)continue;
            String compact=AsrEntityCorrector.compact(turn);
            if(compact.contains(span)&&(entity.isEmpty()||!compact.contains(entity)))return true;
        }
        return false;
    }

    /** Records a user-confirmed misrecognition (memory). Only known lexicon entities are accepted. */
    public synchronized boolean learn(String misheard,String canonical){
        if(userAliases==null||misheard==null||canonical==null)return false;
        String mh=misheard.strip(),cn=canonical.strip();
        if(mh.isEmpty()||mh.contains("\t")||mh.contains("\n")||cn.contains("\t")||cn.contains("\n")||mh.codePointCount(0,mh.length())>40)return false;
        if(base.entity(cn).isEmpty())return false;
        try{
            var parent=userAliases.toAbsolutePath().getParent();if(parent!=null)Files.createDirectories(parent);
            try(Writer w=Files.newBufferedWriter(userAliases,StandardCharsets.UTF_8,StandardOpenOption.CREATE,StandardOpenOption.APPEND)){
                w.write(mh+"\t"+cn+"\n");
            }
            aliasesMtime=-1L;return true;
        }catch(IOException failure){return false;}
    }

    private AsrEntityCorrector corrector(){
        if(userAliases==null)return current;
        try{
            long mt=Files.exists(userAliases)?Files.getLastModifiedTime(userAliases).toMillis():0L;
            if(mt!=aliasesMtime){
                synchronized(this){
                    if(mt!=aliasesMtime){
                        var map=new LinkedHashMap<String,String>();
                        if(mt>0)for(String line:Files.readAllLines(userAliases,StandardCharsets.UTF_8)){
                            if(line.isBlank()||line.startsWith("#"))continue;String[] f=line.split("\t",-1);
                            if(f.length>=2&&!f[0].isBlank()&&base.entity(f[1]).isPresent())map.put(f[0].strip(),f[1].strip());
                        }
                        current=base.withLearned(map);aliasesMtime=mt;
                    }
                }
            }
        }catch(IOException|RuntimeException failure){/* memory file unreadable: keep the last good corrector */}
        return current;
    }
    private void log(String surface,AsrEntityCorrector.Result r,String original){
        if(!LOG.isLoggable(System.Logger.Level.INFO)||r.decisions().isEmpty())return;
        var verdicts=new TreeMap<String,Integer>();for(var d:r.decisions())verdicts.merge(d.verdict(),1,Integer::sum);
        LOG.log(System.Logger.Level.INFO,String.format(Locale.ROOT,"[AWX][asr-entity] surface=%s mode=%s changed=%s applied=%d verdicts=%s orig=%s",
            surface==null?"na":surface.replaceAll("[^a-z0-9_]","_"),mode,r.changed(),r.applied(),verdicts,shortHash(original)));
    }
    static String shortHash(String text){
        try{var d=MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
            var b=new StringBuilder();for(int i=0;i<6;i++)b.append(String.format("%02x",d[i]));return b.toString();}
        catch(java.security.GeneralSecurityException e){return "";}
    }
}
