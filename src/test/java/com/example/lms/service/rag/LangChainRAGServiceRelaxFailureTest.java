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
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Function;
import static org.junit.jupiter.api.Assertions.assertEquals;

class LangChainRAGServiceRelaxFailureTest {
    @AfterEach void clearTrace(){TraceStore.clear();}

    @Test void serialDocRelaxationFailureKeepsValidStrictEvidence() throws Exception {
        verifyRelaxationFailure(false,false);
    }
    @Test void serialScopeRelaxationFailureKeepsValidStrictEvidence() throws Exception {
        verifyRelaxationFailure(false,true);
    }
    @Test void parallelRelaxationFailuresKeepExistingRecoveryBehavior() throws Exception {
        verifyRelaxationFailure(true,false);verifyRelaxationFailure(true,true);
    }

    @Test void failedSerialRelaxationRemainsRetryable() throws Exception {
        AtomicInteger attempts=new AtomicInteger();
        LangChainRAGService service=service(false,false,req->{
            if(has(req.filter(),"doc_type"))return result("strict");
            if(attempts.incrementAndGet()==1)throw new IllegalStateException("synthetic optional provider failure");
            return result("recovered-first","recovered-second");
        });
        try {
            assertEquals(1,retrieve(service,false,null).size(),"first failure must preserve valid strict evidence");
            assertEquals(2,retrieve(service,false,null).size(),"next request must retry the failed candidate");
            assertEquals(2,attempts.get(),"failed search must not be cached as a genuine zero result");
        } finally {service.shutdownVectorBudgetExecutor();}
    }

    @Test void emptyStrictAndFailingRelaxationDoNotInventEvidence() throws Exception {
        LangChainRAGService service=service(false,false,req->{
            if(has(req.filter(),"doc_type"))return result();
            throw new IllegalStateException("synthetic optional provider failure");
        });
        try {assertEquals(List.of(),retrieve(service,false,null),"failed recovery with no valid evidence stays empty");}
        finally {service.shutdownVectorBudgetExecutor();}
    }

    @Test void strictFailureKeepsExistingFailSoftContract() throws Exception {
        AtomicInteger attempts=new AtomicInteger();
        LangChainRAGService service=service(false,false,req->{attempts.incrementAndGet();throw new IllegalStateException("synthetic strict provider failure");});
        try {
            assertEquals(List.of(),retrieve(service,false,null),"a failed initial search keeps the existing empty fail-soft contract");
            assertEquals(1,attempts.get(),"this patch must not introduce new strict-failure retries");
        } finally {service.shutdownVectorBudgetExecutor();}
    }

    @Test void expiredRequestCannotReturnPreservedEvidence() throws Exception {
        CountDownLatch enteredRelaxation=new CountDownLatch(1),release=new CountDownLatch(1);
        LangChainRAGService service=service(false,false,req->{
            if(has(req.filter(),"doc_type"))return result("strict");
            enteredRelaxation.countDown();
            try {release.await();}catch(InterruptedException interrupted){Thread.currentThread().interrupt();}
            throw new IllegalStateException("synthetic late optional failure");
        });
        ExecutorService caller=Executors.newSingleThreadExecutor();
        try {
            Future<List<Content>> future=caller.submit(()->retrieve(service,false,150L));
            assertEquals(true,enteredRelaxation.await(1,TimeUnit.SECONDS),"local test must reach the optional search");
            assertEquals(List.of(),future.get(1,TimeUnit.SECONDS),"outer deadline must discard evidence even while optional work is pending");
        } finally {release.countDown();caller.shutdownNow();service.shutdownVectorBudgetExecutor();}
    }

    @Test void interruptedOptionalSearchKeepsExistingAbortBehavior() throws Exception {
        AtomicBoolean interrupted=new AtomicBoolean();
        LangChainRAGService service=service(false,false,req->{
            if(has(req.filter(),"doc_type"))return result("strict");
            Thread.currentThread().interrupt();throw new IllegalStateException("synthetic interrupted optional failure");
        });
        ExecutorService caller=Executors.newSingleThreadExecutor();
        try {
            Future<List<Content>> future=caller.submit(()->{
                try {var out=retrieve(service,false,null);interrupted.set(Thread.currentThread().isInterrupted());return out;}
                finally {Thread.interrupted();}
            });
            assertEquals(List.of(),future.get(1,TimeUnit.SECONDS),"cancellation must not return preserved evidence");
            assertEquals(true,interrupted.get(),"cancellation flag must remain visible to the caller");
        } finally {caller.shutdownNow();service.shutdownVectorBudgetExecutor();}
    }

    private static void verifyRelaxationFailure(boolean parallel,boolean scope) throws Exception {
        LangChainRAGService service=service(parallel,scope,req->{
            boolean strict=scope?has(req.filter(),"scope_anchor_key"):has(req.filter(),"doc_type");
            if(strict)return result("strict");
            if(!scope||has(req.filter(),"doc_type"))throw new IllegalStateException("synthetic optional provider failure");
            return result();
        });
        try {assertEquals(1,retrieve(service,scope,null).size(),"optional provider failure must not erase valid strict evidence");}
        finally {service.shutdownVectorBudgetExecutor();}
    }

    private static List<Content> retrieve(LangChainRAGService service,boolean scope,Long budget) {
        Map<String,Object> meta=new HashMap<>(Map.of("allowed_doc_types","KB"));
        if(scope)meta.put("scope_anchor_key","alpha");
        if(budget!=null)meta.put("vecBudgetMs",budget);
        return service.asContentRetriever("test-index").retrieve(QueryUtils.buildQuery("synthetic current vector question","101",List.of(),meta));
    }

    @SuppressWarnings("unchecked")
    private static LangChainRAGService service(boolean parallel,boolean scope,Function<EmbeddingSearchRequest,EmbeddingSearchResult<TextSegment>> search) throws Exception {
        EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(proxy,method,args)->{
            if(method.getName().equals("embed"))return Response.from(Embedding.from(new float[]{1.0f,0.5f}));
            throw new UnsupportedOperationException("focused embedding only");
        });
        EmbeddingStore<TextSegment> store=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(proxy,method,args)->{
            if(method.getName().equals("search"))return search.apply((EmbeddingSearchRequest)args[0]);
            throw new UnsupportedOperationException("focused search only");
        });
        LangChainRAGService service=new LangChainRAGService(model,store);
        set(service,"docTypeFilterEnabled",true);set(service,"docTypeAllowedCsv","KB,MEMORY,LEGACY");set(service,"docTypeFilterMinMatches",2);
        set(service,"scopeFilterEnabled",scope);set(service,"scopeFilterMinMatches",2);
        set(service,"vectorParallelEnabled",parallel);set(service,"vectorBudgetMs",800L);set(service,"vectorZeroDedupMs",30000L);
        return service;
    }
    private static EmbeddingSearchResult<TextSegment> result(String... ids) {
        List<EmbeddingMatch<TextSegment>> matches=new ArrayList<>();
        for(String id:ids)matches.add(new EmbeddingMatch<>(0.9,id,null,TextSegment.from("synthetic "+id,Metadata.from(Map.of("sid","101","doc_type","KB","scope_anchor_key","alpha")))));
        return new EmbeddingSearchResult<>(matches);
    }
    private static boolean has(Filter filter,String key) {
        if(filter instanceof IsEqualTo e)return key.equals(e.key());
        if(filter instanceof And a)return has(a.left(),key)||has(a.right(),key);
        if(filter instanceof Or o)return has(o.left(),key)||has(o.right(),key);
        return false;
    }
    private static void set(Object target,String name,Object value)throws Exception{var f=target.getClass().getDeclaredField(name);f.setAccessible(true);f.set(target,value);}
}
