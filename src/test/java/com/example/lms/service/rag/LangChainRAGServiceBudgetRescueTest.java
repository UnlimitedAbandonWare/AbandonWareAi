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
import java.util.concurrent.atomic.*;
import java.util.function.Function;
import static org.junit.jupiter.api.Assertions.assertEquals;

class LangChainRAGServiceBudgetRescueTest {
    @AfterEach void clearTrace(){TraceStore.clear();}

    @Test void rejectedStrictDoesNotDelayAvailableRelaxedEvidence() throws Exception {
        AtomicInteger strictCalls=new AtomicInteger();
        LangChainRAGService s=service(req->{if(typed(req.filter())){strictCalls.incrementAndGet();return result("strict");}return result("relaxed");});
        replacePool(s,new ControlledPool(false));
        try {
            var out=retrieve(s,3000L);
            assertEquals(1,out.size(),"already available partial evidence must survive");
            assertEquals("synthetic relaxed",out.get(0).textSegment().text(),"return completed relaxed result");
            assertEquals(0,strictCalls.get(),"do not delay usable relaxed evidence for an inline strict retry");
        } finally {s.shutdownVectorBudgetExecutor();}
    }

    @Test void slowRescueHonorsOriginalEightHundredMillisDeadline() throws Exception {
        assertBlockedRescueDeadline(3000L,900L,true);
    }
    @Test void shorterOuterBudgetStillWins() throws Exception {
        assertBlockedRescueDeadline(200L,300L,false);
    }

    private static void assertBlockedRescueDeadline(long budget,long maximumWait,boolean candidateLimit) throws Exception {
        CountDownLatch release=new CountDownLatch(1),exited=new CountDownLatch(1);
        AtomicInteger searches=new AtomicInteger();AtomicBoolean backendInterrupted=new AtomicBoolean();
        LangChainRAGService s=service(req->{
            searches.incrementAndGet();
            try {release.await();}catch(InterruptedException e){backendInterrupted.set(true);Thread.currentThread().interrupt();}
            finally {exited.countDown();}
            return result("late");
        });
        replacePool(s,new ControlledPool(true));ExecutorService caller=Executors.newSingleThreadExecutor();
        try {
            long began=System.nanoTime();Future<List<Content>> future=caller.submit(com.example.lms.infra.exec.ContextPropagation.wrapCallable(()->retrieve(s,budget)));
            assertEquals(List.of(),future.get(maximumWait,TimeUnit.MILLISECONDS),"deadline must discard pending inline evidence");
            long elapsed=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-began);
            assertEquals(true,elapsed<=maximumWait,"the original limit plus scheduling tolerance bounds the caller");
            assertEquals(1,searches.get(),"control must actually exercise the blocked rescue");
            assertEquals("deadline_exhausted",TraceStore.get("vector.budget.reason"),"expiry must not be reported as completion");
            if(candidateLimit)assertEquals(true,TraceStore.get("vector.budget.exceeded"),"candidate expiry stays identifiable");
        } finally {
            release.countDown();exited.await(1,TimeUnit.SECONDS);caller.shutdownNow();s.shutdownVectorBudgetExecutor();
        }
        assertEquals(false,backendInterrupted.get(),"cancel(false) must not interrupt in-flight backend work");
    }

    @Test void callerInterruptionReturnsAndPreservesInterruptWithoutInterruptingStore() throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1),exited=new CountDownLatch(1);
        AtomicBoolean backendInterrupted=new AtomicBoolean(),callerInterrupted=new AtomicBoolean();
        AtomicReference<List<Content>> output=new AtomicReference<>();
        LangChainRAGService s=service(req->{
            entered.countDown();
            try {release.await();}catch(InterruptedException e){backendInterrupted.set(true);Thread.currentThread().interrupt();}
            finally {exited.countDown();}
            return result("late");
        });
        replacePool(s,new ControlledPool(true));
        Thread caller=new Thread(()->{output.set(retrieve(s,3000L));callerInterrupted.set(Thread.currentThread().isInterrupted());},"budget-rescue-caller");
        try {
            caller.start();assertEquals(true,entered.await(1,TimeUnit.SECONDS),"control must enter rescue before interruption");
            caller.interrupt();caller.join(500);
            assertEquals(false,caller.isAlive(),"interrupted caller must return promptly");
            assertEquals(List.of(),output.get(),"interrupted request cannot return evidence");
            assertEquals(true,callerInterrupted.get(),"caller interruption flag is restored");
            assertEquals(false,backendInterrupted.get(),"backend remains un-interrupted before test release");
        } finally {release.countDown();exited.await(1,TimeUnit.SECONDS);caller.interrupt();caller.join(500);s.shutdownVectorBudgetExecutor();}
    }

    @Test void normalFanoutStillReturnsCompletedPartialEvidenceAtDeadline() throws Exception {
        CountDownLatch release=new CountDownLatch(1),exited=new CountDownLatch(1);
        LangChainRAGService s=service(req->{
            if(!typed(req.filter()))return result("relaxed");
            try {release.await();}catch(InterruptedException e){Thread.currentThread().interrupt();}
            finally {exited.countDown();}
            return result("late-strict");
        });
        ExecutorService caller=Executors.newSingleThreadExecutor();
        try {
            var out=caller.submit(()->retrieve(s,3000L)).get(900,TimeUnit.MILLISECONDS);
            assertEquals(1,out.size(),"completed candidate remains usable when another times out");
            assertEquals("synthetic relaxed",out.get(0).textSegment().text(),"normal partial result order stays unchanged");
        } finally {release.countDown();exited.await(1,TimeUnit.SECONDS);caller.shutdownNow();s.shutdownVectorBudgetExecutor();}
    }

    @Test void rescueFailureIsNotCachedAndNextRequestCanRecover() throws Exception {
        AtomicInteger attempts=new AtomicInteger();
        LangChainRAGService s=service(req->{if(attempts.incrementAndGet()==1)throw new IllegalStateException("synthetic backend failure");return result("recovered");});
        replacePool(s,new ControlledPool(true));
        try {
            assertEquals(List.of(),retrieve(s,3000L),"failed rescue remains fail-soft");
            assertEquals(1,retrieve(s,3000L).size(),"next identical request must retry a failure");
            assertEquals(2,attempts.get(),"failure is not a genuine zero-cache entry");
        } finally {s.shutdownVectorBudgetExecutor();}
    }

    @Test void genuineEmptyRescueUsesExistingZeroResultDedup() throws Exception {
        AtomicInteger attempts=new AtomicInteger();
        LangChainRAGService s=service(req->{attempts.incrementAndGet();return result();});
        replacePool(s,new ControlledPool(true));
        try {
            assertEquals(List.of(),retrieve(s,3000L),"empty rescue stays empty");
            assertEquals(List.of(),retrieve(s,3000L),"same empty request stays empty");
            assertEquals(1,attempts.get(),"only genuine zero result enters existing dedup");
        } finally {s.shutdownVectorBudgetExecutor();}
    }

    @Test void shutdownDoesNotRunProviderInline() throws Exception {
        AtomicInteger searches=new AtomicInteger();LangChainRAGService s=service(req->{searches.incrementAndGet();return result("unexpected");});
        s.shutdownVectorBudgetExecutor();
        assertEquals(List.of(),retrieve(s,3000L),"shutdown stays fail-soft");
        assertEquals(0,searches.get(),"shutdown cannot start a provider rescue");
        assertEquals("executor_shutdown",TraceStore.get("vector.budget.reason"),"shutdown diagnostic stays distinct");
    }

    @Test void workerFailureSignalsCallerWithoutWaitingWholeBudget() throws Exception {
        LangChainRAGService s=service(req->result());
        var f=LangChainRAGService.class.getDeclaredField("embeddingModel");f.setAccessible(true);
        EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(proxy,method,args)->{throw new AssertionError("synthetic model error");});
        f.set(s,model);ExecutorService caller=Executors.newSingleThreadExecutor();
        try {
            Future<List<Content>> future=caller.submit(()->retrieve(s,3000L));boolean observed=false;
            try {future.get(500,TimeUnit.MILLISECONDS);}catch(ExecutionException failure){observed=failure.getCause() instanceof AssertionError;}
            assertEquals(true,observed,"worker failure wakes the caller and keeps existing fatal-error contract");
        } finally {caller.shutdownNow();s.shutdownVectorBudgetExecutor();}
    }

    @Test void defaultExecutorCapacityAndUnqueuedPolicyRemainBounded() throws Exception {
        LangChainRAGService s=service(req->result());
        try {
            var f=LangChainRAGService.class.getDeclaredField("vectorBudgetExecutor");f.setAccessible(true);var pool=(ThreadPoolExecutor)f.get(s);
            assertEquals(4,pool.getMaximumPoolSize(),"global worker maximum remains four");
            assertEquals(true,pool.getQueue() instanceof SynchronousQueue<?>,"no new work queue");
            assertEquals(true,pool.getRejectedExecutionHandler() instanceof ThreadPoolExecutor.AbortPolicy,"rejection policy stays bounded");
        } finally {s.shutdownVectorBudgetExecutor();}
    }

    private static List<Content> retrieve(LangChainRAGService s,long budget){return s.asContentRetriever("test-index").retrieve(QueryUtils.buildQuery("synthetic rescue question","101",List.of(),Map.of("vecBudgetMs",budget,"allowed_doc_types","KB")));}
    @SuppressWarnings("unchecked")
    private static LangChainRAGService service(Function<EmbeddingSearchRequest,EmbeddingSearchResult<TextSegment>> search)throws Exception {
        EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(proxy,method,args)->{
            if(method.getName().equals("embed"))return Response.from(Embedding.from(new float[]{1.0f,0.5f}));throw new UnsupportedOperationException("focused model only");});
        EmbeddingStore<TextSegment> store=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(proxy,method,args)->{
            if(method.getName().equals("search"))return search.apply((EmbeddingSearchRequest)args[0]);throw new UnsupportedOperationException("focused search only");});
        LangChainRAGService s=new LangChainRAGService(model,store);
        set(s,"docTypeFilterEnabled",true);set(s,"docTypeAllowedCsv","KB,MEMORY,LEGACY");set(s,"docTypeFilterMinMatches",2);set(s,"scopeFilterEnabled",false);
        set(s,"vectorParallelEnabled",true);set(s,"vectorBudgetMs",800L);set(s,"vectorZeroDedupMs",30000L);return s;
    }
    private static EmbeddingSearchResult<TextSegment> result(String... ids){List<EmbeddingMatch<TextSegment>> out=new ArrayList<>();for(String id:ids)out.add(new EmbeddingMatch<>(0.9,id,null,TextSegment.from("synthetic "+id,Metadata.from(Map.of("sid","101","doc_type","KB")))));return new EmbeddingSearchResult<>(out);}
    private static boolean typed(Filter f){if(f instanceof IsEqualTo e)return "doc_type".equals(e.key());if(f instanceof And a)return typed(a.left())||typed(a.right());if(f instanceof Or o)return typed(o.left())||typed(o.right());return false;}
    private static void set(Object o,String name,Object value)throws Exception{var f=o.getClass().getDeclaredField(name);f.setAccessible(true);f.set(o,value);}
    private static void replacePool(LangChainRAGService s,ThreadPoolExecutor replacement)throws Exception{var f=s.getClass().getDeclaredField("vectorBudgetExecutor");f.setAccessible(true);var original=(ThreadPoolExecutor)f.get(s);f.set(s,replacement);original.shutdownNow();}
    /** Rejection is deterministic in local tests; the production pool stays unchanged. */
    private static final class ControlledPool extends ThreadPoolExecutor {
        private final boolean all;private final AtomicBoolean first=new AtomicBoolean(true);
        ControlledPool(boolean all){super(0,4,30,TimeUnit.SECONDS,new SynchronousQueue<>(),r->{Thread t=new Thread(r,"budget-rescue-control");t.setDaemon(true);return t;},new AbortPolicy());this.all=all;}
        @Override public void execute(Runnable task){if(Thread.currentThread().getName().equals("budget-rescue-control")&&(all||first.getAndSet(false)))throw new RejectedExecutionException("synthetic candidate rejection");super.execute(task);}
    }
}
