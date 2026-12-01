package com.example.lms.service.vector;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.vector.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.*;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.lang.reflect.Proxy;
import java.util.*;
import java.util.concurrent.atomic.*;

class UpstashVectorStoreAdapterRecoveryTest {
    @AfterEach void clearTrace(){TraceStore.clear();}
    @Test void httpErrorDoesNotPoisonSameQueryRecovery()throws Exception {recovers(Mode.HTTP_ERROR);}
    @Test void transportErrorDoesNotPoisonSameQueryRecovery()throws Exception {recovers(Mode.TRANSPORT_ERROR);}
    @Test void blankBodyDoesNotCertifyZero()throws Exception {recovers(Mode.BLANK);}
    @Test void invalidResultShapeDoesNotCertifyZero()throws Exception {recovers(Mode.BAD_SHAPE);}
    @Test void malformedJsonDoesNotCertifyZero()throws Exception {recovers(Mode.BAD_JSON);}
    private static void recovers(Mode failed)throws Exception {
        try(Fixture f=new Fixture(failed,false)) {
            check(f.retrieve().isEmpty(),"failed provider preserves public empty result");int firstCalls=f.calls.get(),firstZeros=f.cacheSize();
            String diagnostic=String.valueOf(TraceStore.get("vector.federated.diagnostics"));f.mode.set(Mode.HEALTHY);var recovered=f.retrieve();
            System.out.println("UPSTASH mode="+failed+" firstZeros="+firstZeros+" recovered="+recovered.size()+" addedCalls="+(f.calls.get()-firstCalls));
            check(firstCalls==1&&firstZeros==0&&recovered.size()==3&&f.calls.get()==firstCalls+1,"uncertified provider empty must retry identical query and recover available evidence");
            check(diagnostic.contains("upstash:error:observed_failure:")&&!diagnostic.contains("upstash:ok:"),"observed provider error stays distinct from successful zero");
            check(activeEntries()==0,"request identity roots and aliases retire after error and recovery");
        }
    }
    @Test void successfulResultZeroKeepsNormalCache()throws Exception {normalZero(Mode.EMPTY_RESULT);}
    @Test void successfulMatchesZeroKeepsNormalCache()throws Exception {normalZero(Mode.EMPTY_MATCHES);}
    private static void normalZero(Mode mode)throws Exception {
        try(Fixture f=new Fixture(mode,false)) {
            check(f.retrieve().isEmpty()&&f.calls.get()==1&&f.cacheSize()==1,"successful supported empty array certifies zero");
            check(f.retrieve().isEmpty()&&f.calls.get()==1&&activeEntries()==0,"genuine zero keeps dedup and releases request state");
            check(String.valueOf(TraceStore.get("vector.federated.diagnostics")).contains("upstash:ok:"),"normal zero remains successful");
        }
    }
    @Test void healthyResultsKeepSourceMetadataAndOrder()throws Exception {
        try(Fixture f=new Fixture(Mode.HEALTHY,false)) {
            var out=f.retrieve();check(out.size()==3&&f.calls.get()==1&&f.cacheSize()==0,"healthy provider evidence stays available");
            for(int i=0;i<3;i++){var seg=out.get(i).textSegment();check(seg.text().equals("synthetic upstream row"+i)&&"upstash".equals(seg.metadata().getString("source"))&&seg.metadata().getString("url").endsWith("/"+i)&&"101".equals(seg.metadata().getString("sid")),"score order, source, URL and SID survive actual provider conversion");}
        }
    }
    @Test void failedProviderPreservesHealthySiblingEvidence()throws Exception {
        try(Fixture f=new Fixture(Mode.HTTP_ERROR,true)) {
            var out=f.retrieve();String diag=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            check(out.size()==2&&out.stream().allMatch(c->"sibling".equals(c.textSegment().metadata().getString("source"))),"failed upstream does not discard healthy independent-store evidence");
            check(diag.contains("upstash:error:observed_failure:")&&diag.contains("sibling:ok:"),"upstream failure does not mislabel healthy sibling");
        }
    }
    @Test void missingConfigurationDoesNotInvokeExchange()throws Exception {
        try(Fixture f=new Fixture(Mode.HEALTHY,false)) {
            set(f.adapter,"apiKey","");check(!f.adapter.isConfigured(),"test-owned missing key is disabled");
            var result=f.adapter.search(EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(new float[]{1f,.5f})).maxResults(5).build());
            check(result!=null&&result.matches().isEmpty()&&f.calls.get()==0,"missing configuration preserves fail-soft result without any exchange");
        }
    }

    private enum Mode {HTTP_ERROR,TRANSPORT_ERROR,BLANK,BAD_SHAPE,BAD_JSON,EMPTY_RESULT,EMPTY_MATCHES,HEALTHY}
    private static final class Fixture implements AutoCloseable {
        final AtomicReference<Mode> mode;final AtomicInteger calls=new AtomicInteger();final UpstashVectorStoreAdapter adapter;final FederatedEmbeddingStore federation;final LangChainRAGService rag;
        @SuppressWarnings("unchecked") Fixture(Mode initial,boolean sibling)throws Exception {
            mode=new AtomicReference<>(initial);var fp=new EmbeddingFingerprint();set(fp,"provider","fixture");set(fp,"model","synthetic");set(fp,"dimensions",2);set(fp,"normalization","NONE");
            List<Map<String,Object>> rows=new ArrayList<>();for(int i=0;i<3;i++)rows.add(Map.of("id","up-"+i,"score",.95-i*.05,"data","synthetic upstream row"+i,"metadata",Map.of("sid","101","doc_type","KB","source","upstash","url","https://example.invalid/upstash/"+i,EmbeddingFingerprint.META_EMB_FP,fp.fingerprint())));
            String healthy=new ObjectMapper().writeValueAsString(Map.of("result",rows));
            WebClient client=WebClient.builder().exchangeFunction(request->{
                calls.incrementAndGet();check(request.url().getPath().equals("/query"),"fixture receives only the provider query path");
                Mode current=mode.get();if(current==Mode.TRANSPORT_ERROR)return Mono.error(new IllegalStateException("synthetic transport failure"));
                String body=switch(current){case HTTP_ERROR->"synthetic provider outage";case BLANK->"";case BAD_SHAPE->"{}";case BAD_JSON->"{";case EMPTY_RESULT->"{\"result\":[]}";case EMPTY_MATCHES->"{\"matches\":[]}";default->healthy;};
                return Mono.just(ClientResponse.create(current==Mode.HTTP_ERROR?HttpStatus.SERVICE_UNAVAILABLE:HttpStatus.OK).body(body).build());
            }).build();
            adapter=new UpstashVectorStoreAdapter(client);set(adapter,"restUrl","https://upstash.example.invalid");set(adapter,"apiKey","fixture");set(adapter,"namespace","");set(adapter,"filterEnabled",true);set(adapter,"sidKey","sid");set(adapter,"defaultSid","__PRIVATE__");check(adapter.isConfigured(),"fixture uses configured test-owned adapter");
            List<FederatedEmbeddingStore.NamedStore> stores=new ArrayList<>();stores.add(new FederatedEmbeddingStore.NamedStore("upstash",new FingerprintAwareEmbeddingStore(adapter,fp)));
            if(sibling){EmbeddingStore<TextSegment> other=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(p,m,a)->{
                if(m.getDeclaringClass()==Object.class)return switch(m.getName()){case "hashCode"->System.identityHashCode(p);case "equals"->p==a[0];case "toString"->"sibling";default->throw new AssertionError();};
                check(m.getName().equals("search"),"focused sibling search");var request=(EmbeddingSearchRequest)a[0];List<EmbeddingMatch<TextSegment>> found=new ArrayList<>();for(int i=0;i<Math.min(3,request.maxResults());i++)found.add(new EmbeddingMatch<>(.8-i*.02,"other-"+i,null,TextSegment.from("synthetic sibling row"+i,dev.langchain4j.data.document.Metadata.from(Map.of("sid","101","doc_type","KB","source","sibling","url","https://example.invalid/sibling/"+i,EmbeddingFingerprint.META_EMB_FP,fp.fingerprint())))));return new EmbeddingSearchResult<>(found);
            });stores.add(new FederatedEmbeddingStore.NamedStore("sibling",other));}
            var constructor=FederatedEmbeddingStore.class.getDeclaredConstructor(List.class,TopicRoutingSettings.class,long.class,int.class);constructor.setAccessible(true);
            federation=constructor.newInstance(stores,new TopicRoutingSettings(Map.of(),1),5000L,2);
            EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(p,m,a)->{if(m.getName().equals("embed"))return Response.from(Embedding.from(new float[]{1f,.5f}));throw new UnsupportedOperationException("focused embed");});
            rag=new LangChainRAGService(model,federation);set(rag,"docTypeFilterEnabled",false);set(rag,"scopeFilterEnabled",false);set(rag,"vectorParallelEnabled",true);set(rag,"vectorBudgetMs",800L);set(rag,"vectorZeroDedupMs",30000L);
        }
        List<Content> retrieve(){return rag.asContentRetriever("upstash-local").retrieve(QueryUtils.buildQuery("synthetic same upstream query","101",List.of(),Map.of("vecBudgetMs",3000)));}
        int cacheSize()throws Exception{var field=LangChainRAGService.class.getDeclaredField("vectorZeroDedup");field.setAccessible(true);return ((Map<?,?>)field.get(rag)).size();}
        public void close()throws Exception{var method=LangChainRAGService.class.getDeclaredMethod("shutdownVectorBudgetExecutor");method.setAccessible(true);method.invoke(rag);var shutdown=FederatedEmbeddingStore.class.getDeclaredMethod("shutdownPool");shutdown.setAccessible(true);shutdown.invoke(federation);}
    }
    private static int activeEntries()throws Exception{Object state=TraceStore.get("vector.federated.zeroCacheObservations");if(state==null)return 0;synchronized(state){int total=0;for(String name:List.of("active","aliases")){var f=state.getClass().getDeclaredField(name);f.setAccessible(true);total+=((Map<?,?>)f.get(state)).size();}return total;}}
    private static void set(Object object,String name,Object value)throws Exception{var f=object.getClass().getDeclaredField(name);f.setAccessible(true);f.set(object,value);}
    private static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
}
