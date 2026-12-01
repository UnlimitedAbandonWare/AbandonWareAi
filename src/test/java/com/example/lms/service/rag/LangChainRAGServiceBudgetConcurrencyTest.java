package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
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
import static org.junit.jupiter.api.Assertions.assertEquals;

class LangChainRAGServiceBudgetConcurrencyTest {
    @AfterEach void clearTrace(){TraceStore.clear();}

    @Test void fourConcurrentBudgetedRequestsKeepAvailableStrictEvidence() throws Exception {
        CountDownLatch embeddingBarrier=new CountDownLatch(4);
        AtomicInteger embeds=new AtomicInteger();
        LangChainRAGService service=service(embeddingBarrier,embeds,false);
        ExecutorService callers=Executors.newFixedThreadPool(4);
        try {
            List<Future<List<Content>>> requests=new ArrayList<>();
            for(int i=0;i<4;i++) {
                final String sid=Integer.toString(101+i);
                requests.add(callers.submit(()->retrieve(service,sid,3000L)));
            }
            int withEvidence=0;
            for(Future<List<Content>> request:requests)if(request.get(5,TimeUnit.SECONDS).size()==1)withEvidence++;
            assertEquals(4,embeds.get(),"four normal requests must enter retrieval");
            assertEquals(4,withEvidence,"budget workers must not starve their own strict search when all four slots are occupied");
        } finally {
            callers.shutdownNow();service.shutdownVectorBudgetExecutor();
        }
    }

    @Test void singleBudgetedRequestKeepsStrictEvidence() throws Exception {
        LangChainRAGService service=service(null,new AtomicInteger(),false);
        try {assertEquals(1,retrieve(service,"101",3000L).size(),"ordinary single request still works");}
        finally {service.shutdownVectorBudgetExecutor();}
    }

    @Test void genuinelyEmptyStoreStaysEmpty() throws Exception {
        LangChainRAGService service=service(null,new AtomicInteger(),true);
        try {assertEquals(List.of(),retrieve(service,"101",3000L),"fallback must not invent evidence");}
        finally {service.shutdownVectorBudgetExecutor();}
    }

    @Test void exhaustedBudgetDoesNotStartEmbeddingOrSearch() throws Exception {
        AtomicInteger embeds=new AtomicInteger();
        LangChainRAGService service=service(null,embeds,false);
        try {
            assertEquals(List.of(),retrieve(service,"101",0L),"expired request stays empty");
            assertEquals(0,embeds.get(),"no provider work after an exhausted budget");
        } finally {service.shutdownVectorBudgetExecutor();}
    }

    private static List<Content> retrieve(LangChainRAGService service,String sid,long budget) {
        return service.asContentRetriever("test-index").retrieve(QueryUtils.buildQuery(
                "synthetic shared budget question",sid,List.of(),Map.of("vecBudgetMs",budget,"allowed_doc_types","KB")));
    }

    @SuppressWarnings("unchecked")
    private static LangChainRAGService service(CountDownLatch barrier,AtomicInteger embeds,boolean empty) throws Exception {
        EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(proxy,method,args)->{
            if(!method.getName().equals("embed"))throw new UnsupportedOperationException("focused embedding only");
            embeds.incrementAndGet();
            if(barrier!=null){barrier.countDown();if(!barrier.await(2,TimeUnit.SECONDS))throw new IllegalStateException("test embedding barrier did not fill");}
            return Response.from(Embedding.from(new float[]{1.0f,0.5f}));
        });
        TextSegment evidence=TextSegment.from("synthetic available global evidence",Metadata.from(Map.of("sid",LangChainRAGService.GLOBAL_SID,"doc_type","KB")));
        EmbeddingStore<TextSegment> store=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(proxy,method,args)->{
            if(!method.getName().equals("search"))throw new UnsupportedOperationException("focused search only");
            var req=(EmbeddingSearchRequest)args[0];
            return new EmbeddingSearchResult<>(empty||!hasDocType(req.filter())?List.of():List.of(new EmbeddingMatch<>(0.9,"available",null,evidence)));
        });
        LangChainRAGService service=new LangChainRAGService(model,store);
        set(service,"docTypeFilterEnabled",true);set(service,"docTypeAllowedCsv","KB,MEMORY,LEGACY");
        set(service,"docTypeFilterMinMatches",2);set(service,"scopeFilterEnabled",false);
        set(service,"vectorParallelEnabled",true);set(service,"vectorBudgetMs",800L);set(service,"vectorZeroDedupMs",30000L);
        return service;
    }
    private static boolean hasDocType(Filter filter) {
        if(filter instanceof IsEqualTo e)return "doc_type".equals(e.key());
        if(filter instanceof And a)return hasDocType(a.left())||hasDocType(a.right());
        if(filter instanceof Or o)return hasDocType(o.left())||hasDocType(o.right());
        return false;
    }
    private static void set(Object target,String name,Object value)throws Exception{var f=target.getClass().getDeclaredField(name);f.setAccessible(true);f.set(target,value);}
}
