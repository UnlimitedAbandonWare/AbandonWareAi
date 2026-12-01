package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.vector.*;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.*;
import dev.langchain4j.store.embedding.filter.Filter;
import dev.langchain4j.store.embedding.filter.comparison.IsEqualTo;
import dev.langchain4j.store.embedding.filter.logical.*;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Proxy;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

class LangChainRAGServiceZeroCacheIdentityTest {
    @AfterEach void clearTrace(){TraceStore.clear();}
    @Test void distinctCollidingVectorsDoNotShareSingleCandidateZero()throws Exception {distinctVectors(2,false);}
    @Test void defaultDimensionCollisionsDoNotShareFanoutZero()throws Exception {distinctVectors(1536,true);}
    private static void distinctVectors(int dimensions,boolean fanout)throws Exception {
        try(Fixture f=new Fixture(dimensions,fanout,false,false)) {
            check(!Arrays.equals(f.emptyVector,f.evidenceVector)&&Arrays.hashCode(f.emptyVector)==Arrays.hashCode(f.evidenceVector),"finite nonzero distinct embeddings reproduce a legacy 32-bit collision");
            for(float v:f.emptyVector)check(Float.isFinite(v),"finite first embedding");for(float v:f.evidenceVector)check(Float.isFinite(v),"finite second embedding");
            check(f.retrieve(false,"101").isEmpty(),"first vector is a successful zero");int issued=f.calls.get(),zeros=f.cacheSize();
            var out=f.retrieve(true,"101");System.out.println("VECTOR_ID dimensions="+dimensions+" initialCalls="+issued+" zeroEntries="+zeros+" distinctResult="+out.size()+" addedCalls="+(f.calls.get()-issued));
            check(issued==(fanout?2:1)&&zeros==issued&&out.size()==3&&f.calls.get()==issued*2,"a cached zero for one vector must not suppress a distinct colliding vector");
            f.assertEvidence(out,"101");int afterEvidence=f.calls.get();
            check(f.retrieve(false,"101").isEmpty()&&f.calls.get()==afterEvidence,"the original genuine zero remains cached");
            check(f.retrieve(true,"101").size()==3&&f.calls.get()==afterEvidence+issued,"nonempty vector evidence is not cached as zero");
            check(f.cacheSize()==zeros&&activeEntries()==0,"zero entries and request state remain isolated");
        }
    }
    @Test void equalVectorCopiesStillShareSuccessfulZeroAcrossQueryText()throws Exception {
        try(Fixture f=new Fixture(1536,false,true,false)) {
            check(f.retrieve(false,"101").isEmpty()&&f.calls.get()==1&&f.cacheSize()==1,"first genuine zero is cached");
            check(f.retrieve(true,"101").isEmpty()&&f.calls.get()==1,"equal vector values in different objects and query text retain dedup");
            check(activeEntries()==0,"cached paths keep no active request objects");
        }
    }
    @Test void equalVectorsUnderDifferentSessionFiltersDoNotShareZero()throws Exception {
        try(Fixture f=new Fixture(2,false,true,true)) {
            check(f.retrieve(false,"101").isEmpty()&&f.calls.get()==1,"first SID has no evidence");
            var out=f.retrieve(true,"202");check(out.size()==3&&f.calls.get()==2&&f.cacheSize()==1,"a different SID must still reach its store");f.assertEvidence(out,"202");
        }
    }
    @Test void concurrentSignatureConstructionIsStableAndBoundedForDefaultDimensions()throws Exception {
        float[][] pair=vectors(1536);var method=LangChainRAGService.class.getDeclaredMethod("vectorQuerySignature",EmbeddingSearchRequest.class);method.setAccessible(true);
        var first=EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(pair[0])).maxResults(5).minScore(.6).filter(new IsEqualTo("sid","101")).build();
        var second=EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(pair[1])).maxResults(5).minScore(.6).filter(new IsEqualTo("sid","101")).build();
        String a=(String)method.invoke(null,first),b=(String)method.invoke(null,second);check(!a.equals(b),"distinct colliding vectors need distinct cache identity");
        check(a.length()<512&&b.length()<512,"cache keys stay bounded rather than retaining full default-dimensional vectors");
        var pool=Executors.newFixedThreadPool(4);try {List<Future<Boolean>> results=new ArrayList<>();for(int i=0;i<64;i++)results.add(pool.submit(()->a.equals(method.invoke(null,first))&&b.equals(method.invoke(null,second))));for(var result:results)check(result.get(3,TimeUnit.SECONDS),"concurrent request signatures do not share mutable digest state");}finally{pool.shutdownNow();}
    }

    private static final class Fixture implements AutoCloseable {
        final float[] emptyVector,evidenceVector;final AtomicInteger calls=new AtomicInteger();final FederatedEmbeddingStore federation;final LangChainRAGService rag;
        @SuppressWarnings("unchecked") Fixture(int dimensions,boolean fanout,boolean sameVectors,boolean sidMode)throws Exception {
            float[][] pair=vectors(dimensions);emptyVector=pair[0];evidenceVector=sameVectors?pair[0].clone():pair[1];
            var fp=new EmbeddingFingerprint();set(fp,"provider","fixture");set(fp,"model","synthetic");set(fp,"dimensions",dimensions);set(fp,"normalization","NONE");
            EmbeddingStore<TextSegment> leaf=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(p,m,a)->{
                if(m.getDeclaringClass()==Object.class)return switch(m.getName()){case "hashCode"->System.identityHashCode(p);case "equals"->p==a[0];case "toString"->"identity-local";default->throw new AssertionError();};
                check(m.getName().equals("search"),"focused search only");calls.incrementAndGet();var req=(EmbeddingSearchRequest)a[0];String sid=hasSid(req.filter(),"202")?"202":"101";
                check(hasSid(req.filter(),sid),"the original session boundary reaches the actual child search");
                boolean empty=sidMode?sid.equals("101"):Arrays.equals(req.queryEmbedding().vector(),emptyVector);if(empty)return new EmbeddingSearchResult<TextSegment>(List.of());
                List<EmbeddingMatch<TextSegment>> found=new ArrayList<>();for(int i=0;i<Math.min(3,req.maxResults());i++)found.add(new EmbeddingMatch<>(.92-i*.05,"evidence-"+i,null,TextSegment.from("synthetic evidence row"+i,Metadata.from(Map.of("sid",sid,"doc_type","KB","source","local-evidence","url","https://example.invalid/vector/"+i,EmbeddingFingerprint.META_EMB_FP,fp.fingerprint())))));return new EmbeddingSearchResult<>(found);
            });
            var constructor=FederatedEmbeddingStore.class.getDeclaredConstructor(List.class,TopicRoutingSettings.class,long.class,int.class);constructor.setAccessible(true);federation=constructor.newInstance(List.of(new FederatedEmbeddingStore.NamedStore("local",new FingerprintAwareEmbeddingStore(leaf,fp))),new TopicRoutingSettings(Map.of(),1),5000L,2);
            EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(p,m,a)->{if(m.getName().equals("embed"))return Response.from(Embedding.from(("synthetic evidence query".equals(a[0])?evidenceVector:emptyVector).clone()));throw new UnsupportedOperationException("focused embed");});
            // Model the permitted serial arrival order of fast reads. This keeps the unrelated
            // per-store in-flight lease from turning the zero-identity fixture into a busy-store case.
            EmbeddingStore<TextSegment> reads=fanout?(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(p,m,a)->{check(m.getName().equals("search"),"fanout fixture forwards search unchanged");synchronized(federation){return federation.search((EmbeddingSearchRequest)a[0]);}}):federation;
            rag=new LangChainRAGService(model,reads);set(rag,"docTypeFilterEnabled",fanout);set(rag,"docTypeAllowedCsv","KB,MEMORY,LEGACY");set(rag,"docTypeFilterMinMatches",2);set(rag,"scopeFilterEnabled",false);set(rag,"vectorParallelEnabled",true);set(rag,"vectorBudgetMs",800L);set(rag,"vectorZeroDedupMs",30000L);
        }
        List<Content> retrieve(boolean evidence,String sid){return rag.asContentRetriever("identity-local").retrieve(QueryUtils.buildQuery(evidence?"synthetic evidence query":"synthetic empty query",sid,List.of(),Map.of("vecBudgetMs",3000)));}
        int cacheSize()throws Exception{var field=LangChainRAGService.class.getDeclaredField("vectorZeroDedup");field.setAccessible(true);return ((Map<?,?>)field.get(rag)).size();}
        void assertEvidence(List<Content> out,String sid){for(int i=0;i<out.size();i++){var seg=out.get(i).textSegment();check(seg.text().equals("synthetic evidence row"+i)&&sid.equals(seg.metadata().getString("sid"))&&"local-evidence".equals(seg.metadata().getString("source"))&&seg.metadata().getString("url").endsWith("/"+i),"score order, text, source, URL and SID remain unchanged");}}
        public void close()throws Exception{rag.shutdownVectorBudgetExecutor();var method=FederatedEmbeddingStore.class.getDeclaredMethod("shutdownPool");method.setAccessible(true);method.invoke(federation);}
    }
    private static float[][] vectors(int dimensions){float[] a=new float[dimensions],b=new float[dimensions];a[0]=1f;a[1]=2f;b[0]=2f;b[1]=Float.intBitsToFloat(Float.floatToIntBits(2f)-31*(Float.floatToIntBits(2f)-Float.floatToIntBits(1f)));return new float[][]{a,b};}
    private static boolean hasSid(Filter filter,String sid){if(filter instanceof IsEqualTo eq)return "sid".equals(eq.key())&&sid.equals(String.valueOf(eq.comparisonValue()));if(filter instanceof And f)return hasSid(f.left(),sid)||hasSid(f.right(),sid);if(filter instanceof Or f)return hasSid(f.left(),sid)||hasSid(f.right(),sid);return false;}
    private static int activeEntries()throws Exception{Object state=TraceStore.get("vector.federated.zeroCacheObservations");if(state==null)return 0;synchronized(state){int total=0;for(String name:List.of("active","aliases")){var field=state.getClass().getDeclaredField(name);field.setAccessible(true);total+=((Map<?,?>)field.get(state)).size();}return total;}}
    private static void set(Object target,String name,Object value)throws Exception{var field=target.getClass().getDeclaredField(name);field.setAccessible(true);field.set(target,value);}
    private static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
}
