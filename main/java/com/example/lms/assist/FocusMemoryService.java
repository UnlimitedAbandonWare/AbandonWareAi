package com.example.lms.assist;

import com.example.lms.service.ChatConversationContext;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.embedding.OllamaEmbeddingModel;
import com.example.lms.service.rag.graph.BrainStateService;
import com.abandonware.ai.addons.budget.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import jakarta.persistence.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.nio.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.CancellationException;
import java.util.function.*;

/** One opt-in, owner-scoped memory lane. It never indexes a Focus conversation automatically. */
@Service
public class FocusMemoryService {
    public enum Status { OFF, NO_AUTHORIZED_MEMORY, OK, DEGRADED, BLOCKED_SCOPE, TIMED_OUT, CANCELLED }
    public record Result(List<MemoryEvidence> evidence,Status status,String retrievalMode,int vectorHits,int graphHits,
                         int graphHops,int evidenceBytes,long tookMs,boolean truncated,String degradationReason,int pinnedHits) {
        public Result(List<MemoryEvidence> evidence,Status status,String retrievalMode,int vectorHits,int graphHits,
                      int graphHops,int evidenceBytes,long tookMs,boolean truncated,String degradationReason){
            this(evidence,status,retrievalMode,vectorHits,graphHits,graphHops,evidenceBytes,tookMs,truncated,degradationReason,0);
        }
        static Result empty(Status status,String reason){return new Result(List.of(),status,"NONE",0,0,0,2,0,false,reason,0);}
        @Override public String toString(){return "FocusMemoryResult[status="+status+",evidenceCount="+evidence.size()+"]";}
    }
    public record Fact(String sourceId,long revision,String text,List<String> entities,String assertionType,Instant eventTime,
                       Instant recordedAt,boolean indexed,String tier) {
        @Override public String toString(){return "FocusMemoryFactView[redacted]";}
    }
    /** Body has no owner and cannot promote content to VERIFIED. */
    public record Edit(String sourceId,long expectedRevision,long consentRevision,String text,List<String> entities,
                       String assertionType,Instant eventTime,boolean confirmed,String tier) {
        public Edit { if(tier==null)tier="LOG"; }
        public Edit(String sourceId,long expectedRevision,long consentRevision,String text,List<String> entities,
                    String assertionType,Instant eventTime,boolean confirmed){
            this(sourceId,expectedRevision,consentRevision,text,entities,assertionType,eventTime,confirmed,"LOG");
        }
        @Override public String toString(){return "FocusMemoryEdit[redacted]";}
    }
    @PersistenceContext private EntityManager em;
    private final TransactionTemplate tx;
    private final ObjectMapper mapper=new ObjectMapper().findAndRegisterModules();
    private final OllamaEmbeddingModel embeddings;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    private com.example.lms.config.FocusMemoryEmbeddingConfig.FocusCloudEmbedding cloud;
    // Focus-only API preference; never changes the general RAG embedding provider.
    @org.springframework.beans.factory.annotation.Value("${focus.memory.embedding.local-enabled:${FOCUS_MEMORY_LOCAL_ENABLED:false}}")
    private boolean localEnabled;
    @org.springframework.beans.factory.annotation.Value("${focus.memory.dedupe-threshold:0.92}")
    private double dedupeThreshold=0.92;
    @org.springframework.beans.factory.annotation.Value("${focus.memory.recency-half-life-days:30}")
    private double recencyHalfLifeDays=30;
    @org.springframework.beans.factory.annotation.Value("${focus.memory.note-ttl-hours:72}")
    private long noteTtlHours=72;
    private volatile long localRetryAfterNanos;
    private record Projection(float[] vector,String fingerprint) {}
    public FocusMemoryService(PlatformTransactionManager manager,OllamaEmbeddingModel embeddings){
        tx=new TransactionTemplate(manager);tx.setPropagationBehavior(3);this.embeddings=embeddings;
    }
    private <T>T transaction(Supplier<T> action){return tx.execute(status->action.get());}
    private NovaFocusSettings settings(NovaFocusProfile p){
        try{return p==null||p.getSettingsJson()==null?NovaFocusSettings.defaults():mapper.readValue(p.getSettingsJson(),NovaFocusSettings.class);}
        catch(Exception bad){throw new IllegalStateException("focus_settings_unreadable");}
    }
    public FocusMemoryScope scope(String owner,String channel){
        String id=NovaFocusHistoryService.scope(owner,channel);
        return transaction(()->{var p=em.find(NovaFocusProfile.class,id);var s=settings(p);
            return new FocusMemoryScope(id,p==null?0:p.getSettingsVersion(),p==null?0:p.getMemoryRevision(),1,s.effectiveRecallEnabled(),s.memoryOrDefault());});
    }
    private boolean matches(FocusMemoryScope scope,NovaFocusProfile p){
        // A cosmetic settings save only increments settingsVersion; consent still
        // invalidates on recall toggle or a version regression, memory data on
        // memoryRevision.
        return p!=null&&p.getSettingsVersion()>=scope.consentRevision()&&p.getMemoryRevision()==scope.indexRevision()
            &&settings(p).effectiveRecallEnabled()==scope.recallEnabled();
    }
    public boolean current(FocusMemoryScope scope){
        return scope==null||transaction(()->matches(scope,em.find(NovaFocusProfile.class,scope.namespace())));
    }
    private List<FocusMemoryFact> rows(String scope){
        return em.createQuery("select f from FocusMemoryFact f where f.scopeId=:s and f.currentRevision=true and f.deletedAt is null order by f.recordedAt desc",FocusMemoryFact.class)
            .setParameter("s",scope).setMaxResults(257).getResultList();
    }
    private List<String> entities(FocusMemoryFact f){
        try{return List.of(mapper.readValue(f.getEntitiesJson(),String[].class));}
        catch(Exception invalid){throw new IllegalStateException("focus_memory_index_invalid");}
    }
    private static String tier(FocusMemoryFact f){return f.getMemoryTier()==null?"LOG":f.getMemoryTier();}
    private boolean active(FocusMemoryFact f,Instant now){
        if(f.getValidTo()!=null&&!now.isBefore(f.getValidTo()))return false;
        return !"NOTE".equals(tier(f))||now.isBefore(f.getRecordedAt().plusSeconds(Math.max(1,noteTtlHours)*3600));
    }
    private Fact view(FocusMemoryFact f){return new Fact(f.getSourceId(),f.getRevision(),f.getText(),entities(f),f.getAssertionType(),f.getEventTime(),f.getRecordedAt(),f.getEmbedding()!=null,tier(f));}
    public List<Fact> list(String owner,String channel){
        return transaction(()->rows(NovaFocusHistoryService.scope(owner,channel)).stream().map(this::view).toList());
    }
    private NovaFocusProfile writable(String scope,long consent,boolean remember){
        var p=em.find(NovaFocusProfile.class,scope,LockModeType.PESSIMISTIC_WRITE);
        if(p==null||p.getSettingsVersion()!=consent)throw new IllegalArgumentException("focus_memory_consent_conflict");
        if(remember&&!settings(p).effectiveRememberFactsEnabled())throw new IllegalArgumentException("focus_memory_save_disabled");
        return p;
    }
    private static String sourceId(String id){
        if(id==null||!id.matches("[a-f0-9-]{36}"))throw new IllegalArgumentException("invalid_memory_source");return id;
    }
    private FocusMemoryFact latest(String scope,String source){
        var found=em.createQuery("select f from FocusMemoryFact f where f.scopeId=:s and f.sourceId=:id and f.currentRevision=true",FocusMemoryFact.class)
            .setParameter("s",scope).setParameter("id",sourceId(source)).setMaxResults(1).getResultList();
        if(found.isEmpty())throw new IllegalArgumentException("focus_memory_source_conflict");return found.get(0);
    }
    public Fact save(String owner,String channel,Edit edit){
        String id=NovaFocusHistoryService.scope(owner,channel);
        if(edit==null||!edit.confirmed()||edit.text()==null||edit.text().isBlank()||edit.text().getBytes(java.nio.charset.StandardCharsets.UTF_8).length>1200
            ||edit.entities()==null||edit.entities().size()>8
            ||!Set.of("USER_REPORTED","HYPOTHESIS","ASSISTANT_GENERATED").contains(Objects.toString(edit.assertionType(),"")))
            throw new IllegalArgumentException("invalid_memory_confirmation");
        if(!Set.of("PINNED","LOG","NOTE").contains(edit.tier()))throw new IllegalArgumentException("invalid_memory_tier");
        var terms=new LinkedHashSet<String>();
        for(String term:edit.entities()){
            if(term==null||term.isBlank()||term.length()>48||term.codePoints().anyMatch(Character::isISOControl))throw new IllegalArgumentException("invalid_memory_entity");
            terms.add(term.strip().toLowerCase(Locale.ROOT));
        }
        var policy=transaction(()->settings(writable(id,edit.consentRevision(),true)).memoryOrDefault());
        byte[] vector=null;String fp=null;
        var previous=TimeBudgetContext.get();long allowed=ChatRunExecutionContext.capRequestWait(5000);
        TimeBudgetContext.set(new TimeBudget(allowed));
        try{var embedded=embed(edit.text(),null,policy);vector=encode(embedded.vector());fp=embedded.fingerprint();}
        catch(CancellationException cancelled){throw cancelled;}
        catch(RuntimeException unavailable){/* Fact remains authoritative; lexical/local-graph fallback is explicit. */System.getLogger(FocusMemoryService.class.getName()).log(System.Logger.Level.DEBUG,"focus memory embed fallback",unavailable);}
        finally{if(previous==null)TimeBudgetContext.clear();else TimeBudgetContext.set(previous);}
        final byte[] projection=vector;final String identity=fp;
        return transaction(()->{
            var p=writable(id,edit.consentRevision(),true);
            FocusMemoryFact old=null;
            if(edit.sourceId()!=null&&edit.expectedRevision()==0){
                // Keep the client request identity in the existing revision ID, including merged saves.
                var requests=em.createQuery("select f from FocusMemoryFact f where f.scopeId=:s and f.id like :request",FocusMemoryFact.class)
                    .setParameter("s",id).setParameter("request",id+":"+sourceId(edit.sourceId())+":%").setMaxResults(1).getResultList();
                if(!requests.isEmpty()){
                    var saved=requests.get(0);
                    if(!saved.isCurrentRevision()||saved.getDeletedAt()!=null||!saved.getText().equals(edit.text().strip())
                        ||!entities(saved).equals(List.copyOf(terms))||!saved.getAssertionType().equals(edit.assertionType())
                        ||!tier(saved).equals(edit.tier())
                        ||edit.eventTime()!=null&&!edit.eventTime().truncatedTo(java.time.temporal.ChronoUnit.MICROS).equals(saved.getEventTime()))
                        throw new IllegalArgumentException("focus_memory_revision_conflict");
                    return view(saved);
                }
            }
            if(edit.sourceId()!=null){
                var found=em.createQuery("select f from FocusMemoryFact f where f.scopeId=:s and f.sourceId=:id and f.currentRevision=true",FocusMemoryFact.class)
                    .setParameter("s",id).setParameter("id",sourceId(edit.sourceId())).setMaxResults(1).getResultList();
                if(!found.isEmpty())old=found.get(0);
                // A client-generated source ID makes an unknown HTTP outcome safe to retry.
                if(old!=null&&old.getDeletedAt()==null&&old.getRevision()==edit.expectedRevision()+1
                    &&old.getText().equals(edit.text().strip())&&entities(old).equals(List.copyOf(terms))
                    &&tier(old).equals(edit.tier())
                    &&old.getAssertionType().equals(edit.assertionType())
                    &&(edit.eventTime()==null||edit.eventTime().truncatedTo(java.time.temporal.ChronoUnit.MICROS).equals(old.getEventTime())))return view(old);
            }
            if(old==null&&edit.expectedRevision()!=0||old!=null&&(old.getRevision()!=edit.expectedRevision()||old.getDeletedAt()!=null))
                throw new IllegalArgumentException("focus_memory_revision_conflict");
            var currentRows=rows(id);Instant now=Instant.now().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
            if(old==null){
                double best=dedupeThreshold;
                for(var candidate:currentRows){
                    if(!active(candidate,now)||!candidate.getAssertionType().equals(edit.assertionType()))continue;
                    if(projection!=null){
                        if(!Objects.equals(identity,candidate.getEmbeddingFingerprint())||candidate.getEmbedding()==null
                            ||candidate.getEmbedding().length!=projection.length)continue;
                        double similarity=cosine(decode(projection),decode(candidate.getEmbedding()));
                        if(similarity>=best){best=similarity;old=candidate;}
                    }else if(normalized(candidate.getText()).equals(normalized(edit.text()))){old=candidate;break;}
                }
            }
            if(old==null&&currentRows.size()>=256)throw new IllegalStateException("focus_memory_capacity");
            final FocusMemoryFact replaced=old;
            if("PINNED".equals(edit.tier())&&currentRows.stream().filter(f->active(f,now)&&"PINNED".equals(tier(f))&&f!=replaced).count()>=8)
                throw new IllegalArgumentException("invalid_memory_tier_capacity");
            var f=new FocusMemoryFact();
            f.setSourceId(old==null?(edit.sourceId()==null?UUID.randomUUID().toString():edit.sourceId()):old.getSourceId());f.setRevision(old==null?1:old.getRevision()+1);
            f.setId(id+":"+(edit.sourceId()==null?f.getSourceId():edit.sourceId())+":"+f.getRevision());f.setScopeId(id);f.setCurrentRevision(true);f.setConsentRevision(edit.consentRevision());
            if(old!=null){old.setCurrentRevision(false);old.setValidTo(now);f.setSupersedesId(old.getId());}
            f.setText(edit.text().strip());f.setAssertionType(edit.assertionType());f.setEventTime(edit.eventTime()==null?now:edit.eventTime().truncatedTo(java.time.temporal.ChronoUnit.MICROS));f.setRecordedAt(now);
            f.setMemoryTier(edit.tier());if("NOTE".equals(edit.tier()))f.setValidTo(now.plusSeconds(Math.max(1,noteTtlHours)*3600));
            try{f.setEntitiesJson(mapper.writeValueAsString(terms));}catch(Exception impossible){throw new IllegalArgumentException("invalid_memory_entity");}
            f.setEmbedding(projection);f.setEmbeddingFingerprint(identity);em.persist(f);p.setMemoryRevision(p.getMemoryRevision()+1);
            return view(f);
        });
    }
    public void delete(String owner,String channel,String source,long revision,long consent){
        String id=NovaFocusHistoryService.scope(owner,channel);
        transaction(()->{var p=writable(id,consent,false);var latest=latest(id,source);
            if(latest.getRevision()!=revision)throw new IllegalArgumentException("focus_memory_revision_conflict");
            if(latest.getDeletedAt()!=null)return null;
            var versions=em.createQuery("select f from FocusMemoryFact f where f.scopeId=:s and f.sourceId=:id",FocusMemoryFact.class).setParameter("s",id).setParameter("id",source).getResultList();
            Instant now=Instant.now();for(var f:versions){f.setDeletedAt(now);f.setValidTo(now);f.setText(null);f.setEntitiesJson("[]");f.setEmbedding(null);f.setEmbeddingFingerprint(null);}
            p.setMemoryRevision(p.getMemoryRevision()+1);return null;});
    }
    private Projection embed(String text,Set<String> compatible,NovaFocusSettings.Memory memory){
        var prefer=memory==null?NovaFocusSettings.Memory.EmbeddingPrefer.CLOUD_THEN_LOCAL:memory.embeddingPrefer();
        ChatRunExecutionContext.throwIfCancelled();
        boolean cloudFirst=prefer==NovaFocusSettings.Memory.EmbeddingPrefer.CLOUD_THEN_LOCAL;
        if(cloudFirst&&cloud!=null&&(compatible==null||compatible.contains(cloud.fingerprint()))){
            try{return checked(cloud.embed(text),cloud.dimensions(),cloud.fingerprint());}
            catch(CancellationException cancelled){throw cancelled;}
            catch(RuntimeException unavailable){ChatRunExecutionContext.throwIfCancelled();}
        }
        if(prefer!=NovaFocusSettings.Memory.EmbeddingPrefer.CLOUD_ONLY&&localEnabled&&(localRetryAfterNanos==0||System.nanoTime()-localRetryAfterNanos>=0)
            &&(compatible==null||compatible.contains(embeddings.privateFingerprint()))){
            try{return checked(embeddings.embedPrivate(text),embeddings.privateDimensions(),embeddings.privateFingerprint());}
            catch(CancellationException cancelled){throw cancelled;}
            catch(RuntimeException unavailable){
                ChatRunExecutionContext.throwIfCancelled();
                localRetryAfterNanos=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(60);
            }
        }
        ChatRunExecutionContext.throwIfCancelled();
        if(!cloudFirst&&prefer!=NovaFocusSettings.Memory.EmbeddingPrefer.LOCAL_ONLY&&cloud!=null&&(compatible==null||compatible.contains(cloud.fingerprint())))
            return checked(cloud.embed(text),cloud.dimensions(),cloud.fingerprint());
        throw new IllegalStateException("focus_embedding_route_unavailable");
    }
    private boolean compatible(FocusMemoryFact f){
        return f.getEmbedding()!=null&&(
            localEnabled&&embeddings.privateFingerprint().equals(f.getEmbeddingFingerprint())
                &&f.getEmbedding().length==embeddings.privateDimensions()*4
            ||cloud!=null&&cloud.fingerprint().equals(f.getEmbeddingFingerprint())
                &&f.getEmbedding().length==cloud.dimensions()*4);
    }
    private static Projection checked(Embedding embedding,int dimensions,String fingerprint){
        float[] vector=embedding.vector();
        if(vector.length!=dimensions)throw new IllegalStateException("private_embedding_dimension_mismatch");
        double norm=0;for(float v:vector){if(!Float.isFinite(v))throw new IllegalStateException("private_embedding_invalid");norm+=v*v;}
        if(norm==0)throw new IllegalStateException("private_embedding_empty");return new Projection(vector,fingerprint);
    }
    private static byte[] encode(float[] values){var b=ByteBuffer.allocate(values.length*4);for(float f:values)b.putFloat(f);return b.array();}
    private static float[] decode(byte[] bytes){var b=ByteBuffer.wrap(bytes);float[] f=new float[bytes.length/4];for(int i=0;i<f.length;i++)f[i]=b.getFloat();return f;}
    private static String normalized(String text){return text.strip().toLowerCase(Locale.ROOT).replaceAll("\\s+"," ");}
    private static double cosine(float[] a,float[] b){
        double dot=0,aa=0,bb=0;for(int i=0;i<a.length;i++){dot+=(double)a[i]*b[i];aa+=(double)a[i]*a[i];bb+=(double)b[i]*b[i];}
        return aa==0||bb==0?0:dot/Math.sqrt(aa*bb);
    }
    private static final String MEMORY_ENTITY_PARTICLES=java.util.stream.Stream.of(
            "은","는","이","가","을","를","의","에","에서","에게","로","으로","와","과","도","만","부터","까지","보다","처럼")
        .map(particle->java.util.regex.Pattern.quote(java.text.Normalizer.normalize(particle,java.text.Normalizer.Form.NFD)))
        .collect(java.util.stream.Collectors.joining("|"));
    /** The caller normalizes once; literal entities retain Unicode boundaries and bounded particles. */
    private static boolean matchesEntityToken(String normalizedQuestion,String entity){
        if(entity==null||entity.isBlank())return false;
        String literal=java.text.Normalizer.normalize(entity.strip(),java.text.Normalizer.Form.NFD);
        var pattern=java.util.regex.Pattern.compile("(?<![\\p{L}\\p{N}\\p{M}_])"+java.util.regex.Pattern.quote(literal)
            +"(?:(?:"+MEMORY_ENTITY_PARTICLES+"))?(?![\\p{L}\\p{N}\\p{M}_])",
            java.util.regex.Pattern.CASE_INSENSITIVE|java.util.regex.Pattern.UNICODE_CASE);
        return pattern.matcher(normalizedQuestion).find();
    }
    private double rank(FocusMemoryFact f,double similarity,Instant now){
        var time=f.getEventTime()==null?f.getRecordedAt():f.getEventTime();
        double days=Math.max(0,java.time.Duration.between(time,now).toSeconds()/86400.0);
        return .75*similarity+.25*Math.pow(.5,days/Math.max(.01,recencyHalfLifeDays));
    }
    private static void check(BooleanSupplier current){ChatRunExecutionContext.throwIfCancelled();if(!current.getAsBoolean())throw new CancellationException("focus_memory_stale");}
    public Result retrieve(FocusMemoryScope scope,String question,BooleanSupplier current){
        if(scope==null||!scope.recallEnabled())return Result.empty(Status.OFF,"recall_off");
        check(current);long started=System.nanoTime();var prior=TimeBudgetContext.get();
        TimeBudgetContext.set(new TimeBudget(ChatRunExecutionContext.capRequestWait(5000)));
        try{
            var candidates=transaction(()->{
                if(!matches(scope,em.find(NovaFocusProfile.class,scope.namespace())))return null;
                return rows(scope.namespace());
            });
            if(candidates==null)return Result.empty(Status.BLOCKED_SCOPE,"scope_revision_changed");
            if(candidates.isEmpty())return Result.empty(Status.NO_AUTHORIZED_MEMORY,"no_saved_facts");
            if(candidates.size()>256)return Result.empty(Status.BLOCKED_SCOPE,"owner_fact_limit");
            Instant now=Instant.now();candidates=candidates.stream().filter(f->active(f,now)).toList();
            if(candidates.isEmpty())return Result.empty(Status.NO_AUTHORIZED_MEMORY,"no_current_facts");
            check(current);var selected=new LinkedHashSet<String>();int vectorHits=0;String reason="";
            var scores=new HashMap<String,Double>();
            var policy=scope.memoryOrDefault();
            try{
                // Candidate selection is isolated BEFORE ANN search. No federated/public store is touched.
                var available=candidates.stream().filter(this::compatible).toList();
                if(!available.isEmpty()){
                    var spaces=new HashSet<String>();available.forEach(f->spaces.add(f.getEmbeddingFingerprint()));
                    var query=embed(question,spaces,policy);var store=new InMemoryEmbeddingStore<String>();
                    for(var f:available)if(query.fingerprint().equals(f.getEmbeddingFingerprint()))
                        store.add(Embedding.from(decode(f.getEmbedding())),f.getSourceId());
                    var q=Embedding.from(query.vector());
                    var hits=store.search(EmbeddingSearchRequest.builder().queryEmbedding(q).maxResults(256).minScore(0.65).build()).matches();
                    for(var hit:hits){selected.add(hit.embedded());scores.put(hit.embedded(),hit.score());}vectorHits=selected.size();
                }else reason="no_compatible_embeddings";
            }catch(CancellationException cancelled){throw cancelled;}
            catch(RuntimeException unavailable){reason="embedding_unavailable_"+unavailable.getClass().getSimpleName();}
            check(current);
            if(TimeBudgetContext.get().expired())return Result.empty(Status.TIMED_OUT,"memory_budget_exhausted");
            String folded=question.toLowerCase(Locale.ROOT);
            String entityQuery=java.text.Normalizer.normalize(question,java.text.Normalizer.Form.NFD);
            for(var f:candidates)if(entities(f).stream().anyMatch(entity->matchesEntityToken(entityQuery,entity))){selected.add(f.getSourceId());scores.putIfAbsent(f.getSourceId(),0.5);}
            int before=selected.size(),hops=0;boolean graphed=false;
            boolean relation=folded.matches("(?s).*(관계|연결|함께|원인|related|connected).*");
            var graph=policy.graphMode();
            if(graph==NovaFocusSettings.Memory.GraphMode.ON
                ||graph==NovaFocusSettings.Memory.GraphMode.AUTO&&(relation||selected.size()<2)){
                var projection=candidates.stream().map(f->new BrainStateService.PrivateFact(scope.namespace(),f.getSourceId(),new LinkedHashSet<>(entities(f)))).toList();
                var expansion=BrainStateService.expandPrivate(scope.namespace(),projection,List.copyOf(selected),()->current.getAsBoolean()&&!TimeBudgetContext.get().expired());
                selected.addAll(expansion.sources());hops=expansion.hops();graphed=true;
            }
            int graphHits=selected.size()-before;var byId=new HashMap<String,FocusMemoryFact>();candidates.forEach(f->byId.put(f.getSourceId(),f));
            Comparator<FocusMemoryFact> ranking=Comparator.<FocusMemoryFact>comparingDouble(f->rank(f,scores.getOrDefault(f.getSourceId(),0.3),now)).reversed()
                .thenComparing(FocusMemoryFact::getRecordedAt,Comparator.reverseOrder()).thenComparing(FocusMemoryFact::getSourceId);
            // PINNED prioritizes relevant candidates; it does not bypass query relevance.
            var pinned=candidates.stream().filter(f->selected.contains(f.getSourceId())&&"PINNED".equals(tier(f))).sorted(ranking).toList();
            var ordered=new LinkedHashSet<String>();pinned.forEach(f->ordered.add(f.getSourceId()));
            selected.stream().map(byId::get).filter(Objects::nonNull).filter(f->!"PINNED".equals(tier(f))).sorted(ranking).forEach(f->ordered.add(f.getSourceId()));
            var evidence=new ArrayList<MemoryEvidence>();boolean truncated=false;
            int pinnedHits=0,pinnedBytes=0;
            for(String source:ordered){
                var f=byId.get(source);if(f==null)continue;
                boolean isPinned="PINNED".equals(tier(f));int bytes=f.getText().getBytes(java.nio.charset.StandardCharsets.UTF_8).length;
                if(isPinned&&(pinnedHits>=3||pinnedBytes+bytes>600)){truncated=true;continue;}
                var e=new MemoryEvidence(f.getId(),f.getSourceId(),f.getRevision(),f.getScopeId(),
                    "ASSISTANT_GENERATED".equals(f.getAssertionType())?"ASSISTANT":"USER",f.getAssertionType(),
                    f.getText(),f.getEventTime(),f.getRecordedAt(),f.getRecordedAt(),f.getValidTo(),f.getSupersedesId(),null,null,
                    entities(f),"CO_MENTIONED_WITH");
                var next=new ArrayList<>(evidence);next.add(e);
                if(next.size()>policy.maxEvidence()||ChatConversationContext.evidenceBytes(next)>3072){truncated=true;continue;}evidence.add(e);
                if(isPinned){pinnedHits++;pinnedBytes+=bytes;}
            }
            check(current);if(!valid(scope,evidence))return Result.empty(Status.BLOCKED_SCOPE,"source_revision_changed");
            if(TimeBudgetContext.get().expired())return Result.empty(Status.TIMED_OUT,"memory_budget_exhausted");
            return new Result(List.copyOf(evidence),reason.isEmpty()?Status.OK:Status.DEGRADED,
                (vectorHits>0?"SCOPED_VECTOR":"SCOPED_LEXICAL")+(graphed?"_LOCAL_GRAPH":""),vectorHits,graphHits,hops,
                ChatConversationContext.evidenceBytes(evidence),(System.nanoTime()-started)/1_000_000,truncated,reason,pinnedHits);
        }finally{if(prior==null)TimeBudgetContext.clear();else TimeBudgetContext.set(prior);}
    }
    public boolean valid(FocusMemoryScope scope,List<MemoryEvidence> evidence){
        if(scope==null)return evidence.isEmpty();
        return transaction(()->{
            if(!matches(scope,em.find(NovaFocusProfile.class,scope.namespace())))return false;
            for(var e:evidence){var f=em.find(FocusMemoryFact.class,e.evidenceId());
                if(f==null||!scope.namespace().equals(f.getScopeId())||!f.isCurrentRevision()||f.getDeletedAt()!=null||!active(f,Instant.now())||f.getRevision()!=e.sourceRevision())return false;}
            return true;
        });
    }
}
