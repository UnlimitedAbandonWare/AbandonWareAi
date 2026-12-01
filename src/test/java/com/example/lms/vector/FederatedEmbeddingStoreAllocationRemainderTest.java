package com.example.lms.vector;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.store.embedding.*;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.lang.reflect.Proxy;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.assertEquals;

class FederatedEmbeddingStoreAllocationRemainderTest {
    @AfterEach void clearTrace(){TraceStore.clear();}
    @Test void fiveRequestedAcrossTwoDefaultStoresReturnsFiveAvailableHits() {
        try(Fixture f=new Fixture(new int[]{3,2},Map.of(),1)) {
            var out=f.store.search(request(5));
            assertEquals(5,out.matches().size(),"topK5 cannot be truncated to2+2 when five valid hits are available");
            assertEquals(Map.of("store0",3,"store1",2),f.requested,"default remainder belongs to the first store");
            assertEquals(2,f.calls.get(),"one call per store, no duplicate network request");
        }
    }
    @Test void fiveRequestedAcrossThreeDefaultStoresUsesTheRemainder() {
        try(Fixture f=new Fixture(new int[]{2,2,1},Map.of(),1)) {
            assertEquals(5,f.store.search(request(5)).matches().size(),"three stores must not silently reduce topK5 to3");
            assertEquals(Map.of("store0",2,"store1",2,"store2",1),f.requested,"balanced stable-order remainder");
        }
    }
    @Test void actualRagRetrieverKeepsTheFifthAvailableEvidence()throws Exception {
        try(Fixture f=new Fixture(new int[]{3,2},Map.of(),1)) {
            EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(proxy,method,args)->{
                if(method.getName().equals("embed"))return Response.from(Embedding.from(new float[]{1.0f,0.5f}));throw new UnsupportedOperationException("focused embedding only");});
            LangChainRAGService rag=new LangChainRAGService(model,f.store);
            set(rag,"docTypeFilterEnabled",true);set(rag,"docTypeAllowedCsv","KB,MEMORY,LEGACY");set(rag,"docTypeFilterMinMatches",2);
            set(rag,"scopeFilterEnabled",false);set(rag,"vectorParallelEnabled",false);set(rag,"vectorBudgetMs",800L);set(rag,"vectorZeroDedupMs",30000L);
            try {
                var out=rag.asContentRetriever("local-fixture").retrieve(QueryUtils.buildQuery("synthetic five evidence question","101",List.of()));
                assertEquals(5,out.size(),"public RAG topK5 must retain the fifth valid federated snippet");
                assertEquals(true,out.stream().anyMatch(c->"synthetic store0 evidence2".equals(c.textSegment().text())),"the missing third primary-store hit must reach content");
                assertEquals(true,out.stream().allMatch(c->c.textSegment().metadata().toMap().containsKey("url")),"citation metadata survives");
                assertEquals(2,f.calls.get(),"only one strict pass; enough evidence prevents relaxation");
            } finally {var shutdown=LangChainRAGService.class.getDeclaredMethod("shutdownVectorBudgetExecutor");shutdown.setAccessible(true);shutdown.invoke(rag);}
        }
    }
    @Test void divisibleDefaultBudgetKeepsExistingSplit() {
        try(Fixture f=new Fixture(new int[]{2,2,2},Map.of(),1)) {
            assertEquals(6,f.store.search(request(6)).matches().size(),"divisible budget remains unchanged");
            assertEquals(Map.of("store0",2,"store1",2,"store2",2),f.requested,"same even allocation");
        }
    }
    @Test void configuredWeightedSplitStaysUnchanged() {
        try(Fixture f=new Fixture(new int[]{3,2},Map.of("store0",3.0,"store1",2.0),1)) {
            assertEquals(5,f.store.search(request(5)).matches().size(),"weighted path stays intact");
            assertEquals(Map.of("store0",3,"store1",2),f.requested,"same configured weighted allocation");
        }
    }
    @Test void configuredDiversityFloorIsPreservedWhenKIsSmallerThanStoreCount() {
        try(Fixture f=new Fixture(new int[]{1,1},Map.of(),1)) {
            assertEquals(1,f.store.search(request(1)).matches().size(),"final output still respects callerK");
            assertEquals(Map.of("store0",1,"store1",1),f.requested,"existing explicit minimum diversity floor remains");
        }
    }
    @Test void zeroMinimumStillAllocatesTheRequestedHitToOneStore() {
        try(Fixture f=new Fixture(new int[]{1,1},Map.of(),0)) {
            assertEquals(1,f.store.search(request(1)).matches().size(),"zero minimum must not erase an ordinary topK1 request");
            assertEquals(Map.of("store0",1),f.requested,"only a positive allocated share starts a provider call");
            assertEquals(1,f.calls.get(),"one requested hit needs one selected store, without a duplicate call");
        }
    }
    @Test void emptyAndAbsentStoresNeverInventEvidence() {
        for(int[] counts:List.of(new int[]{0,0},new int[]{}))try(Fixture f=new Fixture(counts,Map.of(),1)) {
            assertEquals(List.of(),f.store.search(request(5)).matches(),"real empty corpus remains empty");
            assertEquals(counts.length,f.calls.get(),"no added provider retries");
        }
    }
    private static EmbeddingSearchRequest request(int k){return EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(new float[]{1.0f,0.5f})).maxResults(k).minScore(0.6).build();}
    private static void set(Object o,String name,Object value)throws Exception{var f=o.getClass().getDeclaredField(name);f.setAccessible(true);f.set(o,value);}
    private static final class Fixture implements AutoCloseable {
        final Map<String,Integer> requested=new ConcurrentHashMap<>();final AtomicInteger calls=new AtomicInteger();final FederatedEmbeddingStore store;
        @SuppressWarnings("unchecked") Fixture(int[] counts,Map<String,Double> weights,int minimum) {
            List<FederatedEmbeddingStore.NamedStore> stores=new ArrayList<>();
            for(int i=0;i<counts.length;i++) {
                String id="store"+i;int available=counts[i];
                EmbeddingStore<TextSegment> backend=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(proxy,method,args)->{
                    if(method.getDeclaringClass()==Object.class)return switch(method.getName()){case "hashCode"->System.identityHashCode(proxy);case "equals"->proxy==args[0];case "toString"->id;default->throw new UnsupportedOperationException(method.getName());};
                    if(!method.getName().equals("search"))throw new UnsupportedOperationException("focused search only");
                    EmbeddingSearchRequest req=(EmbeddingSearchRequest)args[0];calls.incrementAndGet();requested.put(id,req.maxResults());
                    List<EmbeddingMatch<TextSegment>> hits=new ArrayList<>();
                    for(int j=0;j<Math.min(available,req.maxResults());j++)if(0.9>=req.minScore())hits.add(new EmbeddingMatch<>(0.9,id+"-"+j,null,TextSegment.from("synthetic "+id+" evidence"+j,Metadata.from(Map.of("sid","101","doc_type","KB","source",id,"url","https://example.invalid/"+id+"/"+j)))));
                    return new EmbeddingSearchResult<>(hits);
                });
                stores.add(new FederatedEmbeddingStore.NamedStore(id,backend));
            }
            store=new FederatedEmbeddingStore(stores,new TopicRoutingSettings(weights.isEmpty()?Map.of():Map.of("default",weights),minimum),5000L,2);
        }
        public void close(){store.shutdownPool();}
    }
}
