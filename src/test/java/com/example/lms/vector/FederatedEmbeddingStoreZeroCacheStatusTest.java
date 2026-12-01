package com.example.lms.vector;

import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.*;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.lang.reflect.Proxy;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

class FederatedEmbeddingStoreZeroCacheStatusTest {
    private static final String RECEIPT_PREFIX="vector.federated.zeroCacheObservations";
    @AfterEach void clearTrace(){TraceStore.clear();}

    @Test void sameOrdinaryQueryRecoversAfterTransientFailure()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL),true,false,5000)) {
            check(f.retrieve("synthetic recovery question").isEmpty(),"first outage stays fail-soft");
            int before=f.calls();f.modes.get(0).set(Mode.HEALTHY);
            var out=f.retrieve("synthetic recovery question");
            check(out.size()==3&&f.calls()>before,"same query must retrieve now-available evidence instead of caching outage as genuine zero");
            check(!Thread.currentThread().isInterrupted(),"failure must not interrupt caller");
        }
    }
    @Test void genuineSuccessfulZeroRemainsDeduplicated()throws Exception {
        // One candidate guarantees this control observes a successful leaf zero,
        // rather than confusing concurrent admission denial with a genuine zero.
        try(Fixture f=new Fixture(List.of(Mode.EMPTY),false,false,5000)) {
            check(f.retrieve("synthetic zero question").isEmpty(),"real zero");
            int before=f.calls();
            check(before==1&&f.retrieve("synthetic zero question").isEmpty()&&f.calls()==before,"confirmed successful zero retains existing dedup without a second store call");
        }
    }
    @Test void mixedFailedAndSuccessfullyEmptyStoresDoNotPoisonCache()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL,Mode.EMPTY),true,false,5000)) {
            check(f.retrieve("synthetic mixed question").isEmpty(),"mixed outage and zero");
            int before=f.calls();f.modes.get(0).set(Mode.HEALTHY);
            check(f.retrieve("synthetic mixed question").size()==3&&f.calls()>before,"partial failure cannot certify the entire empty federation");
        }
    }
    @Test void differentEmbeddingStillRecovers()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL),true,false,5000)) {
            check(f.retrieve("synthetic recovery question").isEmpty(),"outage");
            f.modes.get(0).set(Mode.HEALTHY);
            check(f.retrieve("synthetic different question").size()==3,"different embedding recovery remains valid");
        }
    }
    @Test void partialEvidenceAndMetadataSurviveOtherStoreFailure()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY,Mode.FAIL),true,false,5000)) {
            var out=f.retrieve("synthetic partial question");
            check(out.size()==3&&out.stream().allMatch(c->c.textSegment().metadata().toMap().containsKey("url")),"partial successful evidence and citation metadata survive");
        }
    }
    @Test void publicFailureStillReturnsEmptyWithoutInterruptButUsesErrorDiagnostic()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL),false,false,5000)) {
            var out=f.federation.search(request());
            check(out!=null&&out.matches().isEmpty()&&!Thread.currentThread().isInterrupted(),"existing public failure-empty and caller interrupt contract");
            String diagnostics=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            check(diagnostics.contains(":error:worker_failed")&&!diagnostics.contains(":ok:"),"failed leaf must not be reported as successful zero");
            check(!diagnostics.contains("synthetic-transient-store"),"failure diagnostic stays redacted");
        }
    }
    @Test void actualFingerprintWrapperPreservesFailureObservation()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL),false,true,5000)) {
            check(f.retrieve("synthetic wrapper question").isEmpty(),"wrapped outage stays public empty");
            int before=f.calls();f.modes.get(0).set(Mode.HEALTHY);
            check(f.retrieve("synthetic wrapper question").size()==3&&f.calls()>before,"unchanged real fingerprint wrapper preserves invocation status and matching metadata");
        }
    }
    @Test void concurrentFailureAndZeroUseIsolatedHiddenCleanedObservations()throws Exception {
        Map<String,Object> parent=new ConcurrentHashMap<>();parent.put("searchExecutionId","hash:111111111111");TraceStore.installContext(parent);
        CountDownLatch entered=new CountDownLatch(2),release=new CountDownLatch(1),failedReturned=new CountDownLatch(1);
        ExecutorService callers=Executors.newFixedThreadPool(2);
        try(Fixture bad=new Fixture(List.of(Mode.FAIL),false,true,5000);Fixture zero=new Fixture(List.of(Mode.EMPTY),false,true,5000)) {
            bad.hook=(i,r)->{entered.countDown();check(entered.await(2,TimeUnit.SECONDS),"both leaf invocations enter");check(release.await(2,TimeUnit.SECONDS),"release failure");};
            zero.hook=(i,r)->{entered.countDown();check(entered.await(2,TimeUnit.SECONDS),"both leaf invocations enter");check(failedReturned.await(2,TimeUnit.SECONDS),"failure is recorded before zero completes");};
            Future<List<Content>> failed=callers.submit(ContextPropagation.wrapCallable(()->{try{return bad.retrieve("synthetic concurrent question");}finally{failedReturned.countDown();}}));
            Future<List<Content>> empty=callers.submit(ContextPropagation.wrapCallable(()->zero.retrieve("synthetic concurrent question")));
            try {
                check(entered.await(2,TimeUnit.SECONDS),"concurrent searches must overlap");
                check(observationEntries(parent).size()==2,"separate invocation receipts even with the same parent trace map");
                check(TraceStore.getAll().keySet().stream().noneMatch(k->k.startsWith(RECEIPT_PREFIX))&&TraceStore.getByPrefix(RECEIPT_PREFIX).isEmpty(),"behavior receipts remain hidden in both public snapshots");
                check("hash:111111111111".equals(parent.get("searchExecutionId")),"immutable invocation binding never overwrites parent ID");
                release.countDown();
                check(failed.get(2,TimeUnit.SECONDS).isEmpty()&&empty.get(2,TimeUnit.SECONDS).isEmpty(),"both first results remain public empty");
                check(observationEntries(parent).isEmpty(),"active request entries cleaned after both searches");
                bad.hook=(i,r)->{};zero.hook=(i,r)->{};bad.modes.get(0).set(Mode.HEALTHY);
                int badBefore=bad.calls(),zeroBefore=zero.calls();
                check(bad.retrieve("synthetic concurrent question").size()==3&&bad.calls()>badBefore,"failed invocation retries independently");
                check(zero.retrieve("synthetic concurrent question").isEmpty()&&zero.calls()==zeroBefore,"concurrent failed invocation cannot disable genuine-zero cache");
                check("hash:111111111111".equals(TraceStore.get("searchExecutionId")),"caller context restored");
            } finally {release.countDown();failedReturned.countDown();}
        } finally {callers.shutdownNow();check(callers.awaitTermination(2,TimeUnit.SECONDS),"owned caller threads finish");}
    }
    @Test void admissionBlockedEmptyDoesNotPreventSameQueryRecovery()throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        ExecutorService owner=Executors.newSingleThreadExecutor();
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY),true,false,5000)) {
            f.hook=(i,r)->{entered.countDown();check(release.await(2,TimeUnit.SECONDS),"release owned backend");};
            Future<?> existing=owner.submit(()->f.federation.search(request()));
            try {
                check(entered.await(2,TimeUnit.SECONDS),"owned worker acquired store admission");
                check(f.retrieve("synthetic busy question").isEmpty(),"current admission denial stays public empty");
                int before=f.calls();release.countDown();existing.get(2,TimeUnit.SECONDS);f.hook=(i,r)->{};
                check(f.retrieve("synthetic busy question").size()==3&&f.calls()>before,"unavailable store admission is not genuine zero");
            } finally {release.countDown();}
        } finally {owner.shutdownNow();check(owner.awaitTermination(2,TimeUnit.SECONDS),"owned worker finishes");}
    }
    @Test void deadlineEmptyAndLateCompletionDoNotPoisonOrRecreateReceipts()throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY),false,false,100)) {
            f.hook=(i,r)->{entered.countDown();check(release.await(2,TimeUnit.SECONDS),"release late backend");};
            try {
                long began=System.nanoTime();var out=f.retrieve("synthetic deadline question");long elapsed=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-began);
                check(entered.getCount()==0&&out.isEmpty()&&elapsed<600,"existing federation100ms deadline returns while backend is pending");
                check(observationEntries(TraceStore.context()).isEmpty(),"deadline call cleans its active request entry");
                int before=f.calls();release.countDown();f.awaitIdle();f.hook=(i,r)->{};
                check(observationEntries(TraceStore.context()).isEmpty(),"late descendant never recreates removed entry");
                check(f.retrieve("synthetic deadline question").size()==3&&f.calls()>before,"deadline empty does not prevent later same-query evidence");
            } finally {release.countDown();}
        }
    }
    @Test void rejectedExecutorEmptyIsNotRecordedAsGenuineZero()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY),false,false,5000)) {
            f.federation.shutdownPool();
            check(f.retrieve("synthetic rejection question").isEmpty()&&f.calls()==0,"rejected dispatch remains public empty without leaf calls");
            var field=LangChainRAGService.class.getDeclaredField("vectorZeroDedup");field.setAccessible(true);
            check(((Map<?,?>)field.get(f.rag)).isEmpty(),"selected-but-rejected store must not certify a zero result");
        }
    }
    @Test void rejectedTracePublicationDoesNotCertifyZero()throws Exception {
        // Existing bounded request contexts may reject late diagnostic writes.
        TraceStore.installContext(new ConcurrentHashMap<String,Object>() {
            @Override public Object putIfAbsent(String key,Object value){return RECEIPT_PREFIX.equals(key)?null:super.putIfAbsent(key,value);}
            @Override public Object put(String key,Object value){return RECEIPT_PREFIX.equals(key)?null:super.put(key,value);}
        });
        try(Fixture f=new Fixture(List.of(Mode.FAIL),false,false,5000)) {
            check(f.retrieve("synthetic trace cutoff question").isEmpty(),"failed publication stays public empty");
            int before=f.calls();f.modes.get(0).set(Mode.HEALTHY);
            check(f.retrieve("synthetic trace cutoff question").size()==3&&f.calls()>before,"unpublished observation cannot certify a genuine zero");
        }
    }

    @Test void completedAndFailedObservationsCloseBeforeRequestReuse()throws Exception {
        List<AtomicBoolean> holders=new CopyOnWriteArrayList<>();
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY),false,true,5000)) {
            Map<String,Object> context=TraceStore.context();
            f.hook=(i,r)->holders.add(onlyHolder(context));
            check(f.retrieve("synthetic lifecycle question").size()==3&&activeCount(context)==0,"completed invocation removes its request entry");
            f.modes.get(0).set(Mode.FAIL);
            check(f.retrieve("synthetic different lifecycle question").isEmpty()&&activeCount(context)==0,"failed invocation removes its request entry");
            f.modes.get(0).set(Mode.HEALTHY);
            check(f.retrieve("synthetic different lifecycle question").size()==3&&activeCount(context)==0,"next same-query invocation starts independently");
            check(holders.size()==3&&holders.get(0)!=holders.get(1)&&holders.get(1)!=holders.get(2)&&holders.get(0)!=holders.get(2),"each invocation owns a fresh holder");
            check(holders.get(0).get()&&!holders.get(1).get()&&holders.get(2).get(),"failure state neither mutates previous nor future successful observations");
        }
    }
    @Test void cancelledCallerCannotCommitLateSuccessfulZero()throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        AtomicBoolean interruptedCaller=new AtomicBoolean(),interruptedBackend=new AtomicBoolean();
        AtomicReference<List<Content>> returned=new AtomicReference<>();
        try(Fixture f=new Fixture(List.of(Mode.EMPTY),false,false,5000)) {
            Map<String,Object> context=TraceStore.context();
            f.hook=(i,r)->{entered.countDown();try{check(release.await(3,TimeUnit.SECONDS),"release cancelled helper");}catch(InterruptedException e){interruptedBackend.set(true);throw e;}};
            Thread caller=new Thread(ContextPropagation.wrap(()->{returned.set(budgeted(f,"synthetic cancelled question",3000));interruptedCaller.set(Thread.currentThread().isInterrupted());}),"owned-cancel-caller");
            try {
                caller.start();check(entered.await(2,TimeUnit.SECONDS),"backend enters before cancellation");caller.interrupt();caller.join(500);
                check(!caller.isAlive()&&returned.get()!=null&&returned.get().isEmpty()&&interruptedCaller.get(),"cancelled public caller returns empty and restores its interrupt");
                check(activeCount(context)==1&&!interruptedBackend.get(),"pending owned helper retains exactly its active request without backend interruption");
                check(f.retrieve("synthetic different pending question").isEmpty()&&activeCount(context)==1,"another request closes its own admission-denied state without consuming pending state");
                release.countDown();awaitRagIdle(f,context);int lateZeros=zeroCacheSize(f);
                check(activeCount(context)==0&&!interruptedBackend.get(),"finished cancelled helper releases its request entry without interrupting backend");
                f.hook=(i,r)->{};f.modes.get(0).set(Mode.HEALTHY);int before=f.calls();var recovered=budgeted(f,"synthetic cancelled question",3000);
                System.out.println("LIFECYCLE cancelled lateZeros="+lateZeros+" recoveryHits="+recovered.size()+" recoveryCalls="+(f.calls()-before));
                check(lateZeros==0&&recovered.size()==3&&f.calls()>before,"cancelled late successful zero must not enter shared cache or suppress recovered evidence");
            } finally {release.countDown();caller.join(2000);check(!caller.isAlive(),"owned cancelled caller finishes");}
        }
    }
    @Test void expiredCallerCannotCommitLateSuccessfulZero()throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        AtomicBoolean interruptedBackend=new AtomicBoolean();
        try(Fixture f=new Fixture(List.of(Mode.EMPTY),false,false,5000)) {
            Map<String,Object> context=TraceStore.context();
            f.hook=(i,r)->{entered.countDown();try{check(release.await(3,TimeUnit.SECONDS),"release expired helper");}catch(InterruptedException e){interruptedBackend.set(true);throw e;}};
            try {
                long began=System.nanoTime();var expired=budgeted(f,"synthetic expired question",200);long elapsed=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-began);
                check(entered.getCount()==0&&expired.isEmpty()&&elapsed<650&&"deadline_exhausted".equals(TraceStore.get("vector.budget.reason")),"public request expires within existing bounded deadline while backend is pending");
                check(activeCount(context)==1&&!interruptedBackend.get(),"expired pending helper owns one active request entry");
                release.countDown();awaitRagIdle(f,context);int lateZeros=zeroCacheSize(f);
                check(activeCount(context)==0&&!interruptedBackend.get(),"late expired helper removes request entry without backend interruption");
                f.hook=(i,r)->{};f.modes.get(0).set(Mode.HEALTHY);int before=f.calls();var recovered=budgeted(f,"synthetic expired question",200);
                System.out.println("LIFECYCLE expired lateZeros="+lateZeros+" recoveryHits="+recovered.size()+" recoveryCalls="+(f.calls()-before)+" elapsedMs="+elapsed);
                check(lateZeros==0&&recovered.size()==3&&f.calls()>before,"expired late successful zero must not enter shared cache or suppress recovered evidence");
            } finally {release.countDown();}
        }
    }
    @Test void actualRebuiltSubRequestAndFingerprintLeafPreserveOuterObservation()throws Exception {
        AtomicInteger rebuilt=new AtomicInteger();
        try(Fixture f=new Fixture(List.of(Mode.FAIL),false,false,true,5000)) {
            Map<String,Object> context=TraceStore.context();
            f.hook=(i,r)->{Object state=context.get(RECEIPT_PREFIX);check(state!=null,"outer invocation registry exists");synchronized(state){var entries=observationEntries(context);check(entries.size()==1,"one outer invocation");var original=(EmbeddingSearchRequest)entries.keySet().iterator().next();check(original!=r&&original.queryEmbedding()==r.queryEmbedding()&&original.filter()==r.filter(),"actual federation rebuilds request while preserving embedding and filter identity");rebuilt.incrementAndGet();}};
            check(f.retrieve("synthetic rebuilt wrapper question").isEmpty()&&activeCount(context)==0,"failed rebuilt path removes outer request entry");
            f.modes.get(0).set(Mode.HEALTHY);int before=f.calls();
            check(f.retrieve("synthetic rebuilt wrapper question").size()==3&&f.calls()>before&&rebuilt.get()==2&&activeCount(context)==0,"captured outer holder preserves failure/recovery through real rebuilt subrequest and fingerprint wrapper");
        }
    }

    private static List<Content> budgeted(Fixture f,String query,long ms){return f.rag.asContentRetriever("local-fixture").retrieve(QueryUtils.buildQuery(query,"101",List.of(),Map.of("vecBudgetMs",ms)));}
    private static int activeCount(Map<String,Object> context)throws Exception{Object state=context.get(RECEIPT_PREFIX);if(state==null)return 0;synchronized(state){return observationEntries(context).size();}}
    private static AtomicBoolean onlyHolder(Map<String,Object> context)throws Exception{Object state=context.get(RECEIPT_PREFIX);check(state!=null,"published invocation state");synchronized(state){var entries=observationEntries(context);check(entries.size()==1,"one holder at leaf entry");return (AtomicBoolean)entries.values().iterator().next();}}
    private static int zeroCacheSize(Fixture f)throws Exception{var field=LangChainRAGService.class.getDeclaredField("vectorZeroDedup");field.setAccessible(true);return ((Map<?,?>)field.get(f.rag)).size();}
    private static void awaitRagIdle(Fixture f,Map<String,Object> context)throws Exception{var field=LangChainRAGService.class.getDeclaredField("vectorBudgetExecutor");field.setAccessible(true);ThreadPoolExecutor pool=(ThreadPoolExecutor)field.get(f.rag);long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(2);while(pool.getActiveCount()!=0||activeCount(context)!=0){check(System.nanoTime()<until,"owned helper closes invocation state and finishes");java.util.concurrent.locks.LockSupport.parkNanos(TimeUnit.MILLISECONDS.toNanos(1));}}

    @Test void factoryComposedNestedFailureRecoversWithoutCertifyingZero()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.FAIL),false,true,false,true,5000)) {
            check(f.retrieve("synthetic nested recovery question").isEmpty(),"nested failure remains public empty");int before=f.calls(),zeros=zeroCacheSize(f);
            f.modes.get(0).set(Mode.HEALTHY);var recovered=f.retrieve("synthetic nested recovery question");
            System.out.println("COMPOSED nested failureZeros="+zeros+" recovered="+recovered.size()+" addedCalls="+(f.calls()-before));
            check(zeros==0&&recovered.size()==3&&f.calls()>before,"actual factory-composed distinct Federations must preserve inner failed status through rebuilt requests");
            check(activeCount(TraceStore.context())==0&&aliasCount(TraceStore.context())==0,"completed nested searches release root and child request identities");
        }
    }
    @Test void factoryComposedNestedSuccessfulZeroRemainsCached()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.EMPTY),false,true,false,true,5000)) {
            check(f.retrieve("synthetic nested zero question").isEmpty(),"nested real zero");int before=f.calls();
            check(before==1&&zeroCacheSize(f)==1&&f.retrieve("synthetic nested zero question").isEmpty()&&f.calls()==before,"normal nested zero keeps dedup and provider call count");
            check(activeCount(TraceStore.context())==0&&aliasCount(TraceStore.context())==0,"nested genuine zero releases all request identities");
        }
    }
    @Test void factoryComposedNestedConcurrentEquivalentRequestsRemainIsolated()throws Exception {
        Map<String,Object> context=new ConcurrentHashMap<>();context.put("searchExecutionId","hash:111111111111");TraceStore.installContext(context);
        CountDownLatch entered=new CountDownLatch(2),release=new CountDownLatch(1),failedReturned=new CountDownLatch(1);ExecutorService callers=Executors.newFixedThreadPool(2);
        try(Fixture bad=new Fixture(List.of(Mode.FAIL),false,true,false,true,5000);Fixture zero=new Fixture(List.of(Mode.EMPTY),false,true,false,true,5000)) {
            bad.hook=(i,r)->{entered.countDown();check(release.await(3,TimeUnit.SECONDS),"release nested failure");};
            zero.hook=(i,r)->{entered.countDown();check(failedReturned.await(3,TimeUnit.SECONDS),"failure completes before nested zero");};
            var failed=callers.submit(ContextPropagation.wrapCallable(()->{try{return bad.retrieve("synthetic same nested query");}finally{failedReturned.countDown();}}));
            var empty=callers.submit(ContextPropagation.wrapCallable(()->zero.retrieve("synthetic same nested query")));
            try {
                check(entered.await(2,TimeUnit.SECONDS)&&activeCount(context)==2,"equivalent roots remain separate in one shared trace");
                check(TraceStore.getAll().keySet().stream().noneMatch(k->k.startsWith(RECEIPT_PREFIX))&&TraceStore.getByPrefix(RECEIPT_PREFIX).isEmpty(),"root and child observations stay internal");
                release.countDown();check(failed.get(2,TimeUnit.SECONDS).isEmpty()&&empty.get(2,TimeUnit.SECONDS).isEmpty(),"both first public results remain empty");
                int failedZeros=zeroCacheSize(bad),goodZeros=zeroCacheSize(zero);bad.hook=(i,r)->{};zero.hook=(i,r)->{};bad.modes.get(0).set(Mode.HEALTHY);int badBefore=bad.calls(),zeroBefore=zero.calls();
                var recovered=bad.retrieve("synthetic same nested query");check(zero.retrieve("synthetic same nested query").isEmpty()&&zero.calls()==zeroBefore,"successful nested zero retains its own dedup");
                System.out.println("COMPOSED concurrent failedZeros="+failedZeros+" goodZeros="+goodZeros+" recovered="+recovered.size());
                check(failedZeros==0&&goodZeros==1&&recovered.size()==3&&bad.calls()>badBefore,"nested failed status cannot contaminate equivalent concurrent zero or suppress recovery");
                check(activeCount(context)==0&&aliasCount(context)==0&&"hash:111111111111".equals(context.get("searchExecutionId")),"all identities released and parent binding unchanged");
            } finally {release.countDown();failedReturned.countDown();}
        } finally {callers.shutdownNow();check(callers.awaitTermination(2,TimeUnit.SECONDS),"owned nested callers finish");}
    }
    @Test void factoryComposedNestedExpiredHelperReleasesAllAliasesAndCannotCacheLateZero()throws Exception {nestedLateZero(false);}
    @Test void factoryComposedNestedCancelledHelperReleasesAllAliasesAndCannotCacheLateZero()throws Exception {nestedLateZero(true);}
    private static void nestedLateZero(boolean cancel)throws Exception {
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);AtomicBoolean backendInterrupted=new AtomicBoolean(),callerInterrupted=new AtomicBoolean();AtomicReference<List<Content>> returned=new AtomicReference<>();
        try(Fixture f=new Fixture(List.of(Mode.EMPTY),false,true,false,true,5000)) {
            Map<String,Object> context=TraceStore.context();f.hook=(i,r)->{entered.countDown();try{check(release.await(3,TimeUnit.SECONDS),"release pending nested helper");}catch(InterruptedException e){backendInterrupted.set(true);throw e;}};
            Thread caller=new Thread(ContextPropagation.wrap(()->{returned.set(budgeted(f,"synthetic nested late question",cancel?3000:200));callerInterrupted.set(Thread.currentThread().isInterrupted());}),"owned-nested-caller");
            try {
                caller.start();check(entered.await(2,TimeUnit.SECONDS),"nested leaf entered");if(cancel)caller.interrupt();caller.join(650);
                check(!caller.isAlive()&&returned.get()!=null&&returned.get().isEmpty()&&callerInterrupted.get()==cancel&&!backendInterrupted.get(),"existing caller deadline/cancel contract and no backend interrupt");
                check(activeCount(context)==1,"pending owned nested helper still owns its root");
                release.countDown();awaitRagIdle(f,context);awaitNoAliases(context);f.awaitIdle();
                check(activeCount(context)==0&&aliasCount(context)==0&&zeroCacheSize(f)==0&&!backendInterrupted.get(),"retired nested helper leaves no root/child identities or late zero");
                f.hook=(i,r)->{};f.modes.get(0).set(Mode.HEALTHY);int before=f.calls();check(budgeted(f,"synthetic nested late question",3000).size()==3&&f.calls()>before,"nested evidence recovers after retired deadline/cancel");
            } finally {release.countDown();caller.join(2000);check(!caller.isAlive(),"owned nested caller closes");}
        }
    }
    private static int aliasCount(Map<String,Object> context)throws Exception {Object state=context.get(RECEIPT_PREFIX);if(state==null)return 0;synchronized(state){try{var field=state.getClass().getDeclaredField("aliases");field.setAccessible(true);return ((Map<?,?>)field.get(state)).size();}catch(NoSuchFieldException baselineHasNoChildLinks){return 0;}}}
    private static void awaitNoAliases(Map<String,Object> context)throws Exception {long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(2);while(aliasCount(context)!=0){check(System.nanoTime()<until,"child request links retire with owned workers");java.util.concurrent.locks.LockSupport.parkNanos(TimeUnit.MILLISECONDS.toNanos(1));}}
    @SuppressWarnings("unchecked") private static org.springframework.beans.factory.ObjectProvider<EmbeddingStore<TextSegment>> provider(EmbeddingStore<TextSegment> value){return (org.springframework.beans.factory.ObjectProvider<EmbeddingStore<TextSegment>>)Proxy.newProxyInstance(org.springframework.beans.factory.ObjectProvider.class.getClassLoader(),new Class<?>[]{org.springframework.beans.factory.ObjectProvider.class},(p,m,a)->{if(m.getName().equals("getIfAvailable"))return value;if(m.getDeclaringClass()==Object.class)return switch(m.getName()){case "hashCode"->System.identityHashCode(p);case "equals"->p==a[0];case "toString"->"fixture-provider";default->throw new AssertionError();};throw new UnsupportedOperationException("focused named factory");});}

    @Test void observedFailureDiagnosticDoesNotMislabelGenuineZeroSibling()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.EMPTY,Mode.EMPTY),false,false,5000)) {
            f.hook=(i,r)->{if(i==0)FederatedEmbeddingStore.markSearchFailure(r);};
            check(f.retrieve("synthetic diagnostic empty question").isEmpty()&&zeroCacheSize(f)==0,"observed failure remains empty without certifying zero");
            String diagnostics=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            System.out.println("DIAGNOSTIC failed0="+diagnostics.contains("store0:error:observed_failure:")+" zero1ok="+diagnostics.contains("store1:ok:"));
            check(diagnostics.contains("store0:error:observed_failure:")&&!diagnostics.contains("store0:ok:")&&diagnostics.contains("store1:ok:")&&!diagnostics.contains("store1:observed_failure:"),"fail-soft store is an observed error while genuine-zero sibling is independently ok");
        }
    }
    @Test void observedFailureDiagnosticPreservesSuccessfulSiblingEvidence()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY,Mode.EMPTY),false,false,5000)) {
            f.hook=(i,r)->{if(i==1)FederatedEmbeddingStore.markSearchFailure(r);};
            var out=f.retrieve("synthetic diagnostic partial question");String diagnostics=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            check(out.size()==3&&out.stream().allMatch(c->"store0".equals(c.textSegment().metadata().getString("source"))),"usable sibling rows and their source metadata survive");
            check(diagnostics.contains("store0:ok:")&&!diagnostics.contains("store0:degraded:")&&diagnostics.contains("store1:error:observed_failure:")&&!diagnostics.contains("store1:ok:"),"one branch failure must not contaminate the successful sibling diagnostic");
        }
    }
    @Test void observedFailureWithFallbackRowsIsDegradedAndKeepsEvidence()throws Exception {
        try(Fixture f=new Fixture(List.of(Mode.HEALTHY),false,false,5000)) {
            f.hook=(i,r)->FederatedEmbeddingStore.markSearchFailure(r);
            var out=f.retrieve("synthetic diagnostic fallback question");String diagnostics=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            check(out.size()==3&&out.stream().allMatch(c->c.textSegment().metadata().getString("url").startsWith("https://example.invalid/")),"fallback evidence and citation metadata survive observed failure");
            check(diagnostics.contains("store0:degraded:observed_failure:")&&!diagnostics.contains("store0:ok:"),"observed failure with returned rows is degraded rather than pure success");
        }
    }
    @Test void genuineEmptyAndSuccessfulStoreDiagnosticsRemainOk()throws Exception {
        for(Mode mode:List.of(Mode.EMPTY,Mode.HEALTHY))try(Fixture f=new Fixture(List.of(mode),false,false,5000)) {
            var out=f.retrieve("synthetic diagnostic normal question");String diagnostics=String.valueOf(TraceStore.get("vector.federated.diagnostics"));
            check(out.size()==(mode==Mode.EMPTY?0:3)&&diagnostics.contains("store0:ok:")&&!diagnostics.contains("observed_failure"),"normal zero and unfailed evidence keep their original success diagnostic");
            if(mode==Mode.EMPTY){int before=f.calls();check(zeroCacheSize(f)==1&&f.retrieve("synthetic diagnostic normal question").isEmpty()&&f.calls()==before,"normal zero cache remains enabled");}
        }
    }

    private enum Mode {FAIL,EMPTY,HEALTHY}
    private interface Hook {void before(int index,EmbeddingSearchRequest req)throws Exception;}
    private static final class Fixture implements AutoCloseable {
        final List<AtomicReference<Mode>> modes=new ArrayList<>();final List<AtomicInteger> counts=new ArrayList<>();
        final EmbeddingFingerprint fingerprint=new EmbeddingFingerprint();final FederatedEmbeddingStore federation,nestedInner;final LangChainRAGService rag;
        volatile Hook hook=(i,r)->{};
        Fixture(List<Mode> initial,boolean parallel,boolean wrapped,long timeout)throws Exception {this(initial,parallel,wrapped,false,timeout);}
        Fixture(List<Mode> initial,boolean parallel,boolean wrapped,boolean wrapLeaves,long timeout)throws Exception {this(initial,parallel,wrapped,wrapLeaves,false,timeout);}
        @SuppressWarnings("unchecked") Fixture(List<Mode> initial,boolean parallel,boolean wrapped,boolean wrapLeaves,boolean nested,long timeout)throws Exception {
            set(fingerprint,"provider","fixture");set(fingerprint,"model","synthetic");set(fingerprint,"dimensions",2);set(fingerprint,"normalization","NONE");
            List<FederatedEmbeddingStore.NamedStore> named=new ArrayList<>();
            for(int i=0;i<initial.size();i++) {
                int index=i;String id="store"+i;modes.add(new AtomicReference<>(initial.get(i)));counts.add(new AtomicInteger());
                EmbeddingStore<TextSegment> leaf=(EmbeddingStore<TextSegment>)Proxy.newProxyInstance(EmbeddingStore.class.getClassLoader(),new Class<?>[]{EmbeddingStore.class},(p,m,a)->{
                    if(m.getDeclaringClass()==Object.class)return switch(m.getName()){case "hashCode"->System.identityHashCode(p);case "equals"->p==a[0];case "toString"->id;default->throw new AssertionError();};
                    if(!m.getName().equals("search"))throw new UnsupportedOperationException("focused search");
                    var req=(EmbeddingSearchRequest)a[0];counts.get(index).incrementAndGet();hook.before(index,req);
                    Mode mode=modes.get(index).get();if(mode==Mode.FAIL)throw new IllegalStateException("synthetic-transient-store");
                    List<EmbeddingMatch<TextSegment>> rows=new ArrayList<>();
                    if(mode==Mode.HEALTHY)for(int j=0;j<Math.min(3,req.maxResults());j++)rows.add(new EmbeddingMatch<>(.9,id+"-"+j,null,TextSegment.from("synthetic "+id+" row"+j,Metadata.from(Map.of("sid","101","doc_type","KB","source",id,"url","https://example.invalid/"+id+"/"+j,EmbeddingFingerprint.META_EMB_FP,fingerprint.fingerprint())))));
                    return new EmbeddingSearchResult<>(rows);
                });
                named.add(new FederatedEmbeddingStore.NamedStore(id,wrapLeaves?new FingerprintAwareEmbeddingStore(leaf,fingerprint):leaf));
            }
            if(nested) {
                nestedInner=new FederatedEmbeddingStore(named,new TopicRoutingSettings(Map.of(),1),timeout,2);
                named=new com.example.lms.vector.config.FederatedVectorStorePatchConfig().federatedEmbeddingStores(provider(nestedInner),provider(null),provider(null));
                check(named.size()==1&&"composite".equals(named.get(0).id())&&named.get(0).store()==nestedInner,"actual named-store factory preserves the supplied distinct composite store");
            } else nestedInner=null;
            federation=new FederatedEmbeddingStore(named,new TopicRoutingSettings(Map.of(),1),timeout,2);
            EmbeddingModel model=(EmbeddingModel)Proxy.newProxyInstance(EmbeddingModel.class.getClassLoader(),new Class<?>[]{EmbeddingModel.class},(p,m,a)->{
                if(m.getName().equals("embed"))return Response.from(Embedding.from(new float[]{String.valueOf(a[0]).contains("different")?2f:1f,.5f}));throw new UnsupportedOperationException("focused embed");});
            rag=new LangChainRAGService(model,wrapped?new FingerprintAwareEmbeddingStore(federation,fingerprint):federation);
            set(rag,"docTypeFilterEnabled",parallel);set(rag,"docTypeAllowedCsv","KB,MEMORY,LEGACY");set(rag,"docTypeFilterMinMatches",2);set(rag,"scopeFilterEnabled",false);
            set(rag,"vectorParallelEnabled",true);set(rag,"vectorBudgetMs",800L);set(rag,"vectorZeroDedupMs",30000L);
        }
        List<Content> retrieve(String query){return rag.asContentRetriever("local-fixture").retrieve(QueryUtils.buildQuery(query,"101",List.of()));}
        int calls(){return counts.stream().mapToInt(AtomicInteger::get).sum();}
        void awaitIdle()throws Exception{var f=FederatedEmbeddingStore.class.getDeclaredField("storeAdmissions");f.setAccessible(true);for(Object s:((Map<?,?>)f.get(federation)).values()){Semaphore semaphore=(Semaphore)s;check(semaphore.tryAcquire(2,TimeUnit.SECONDS),"owned store worker finishes before retry");semaphore.release();}}
        public void close()throws Exception{var m=LangChainRAGService.class.getDeclaredMethod("shutdownVectorBudgetExecutor");m.setAccessible(true);m.invoke(rag);federation.shutdownPool();if(nestedInner!=null)nestedInner.shutdownPool();}
    }
    private static Map<?,?> observationEntries(Map<String,Object> context)throws Exception{Object state=context.get(RECEIPT_PREFIX);if(state==null)return Map.of();var f=state.getClass().getDeclaredField("active");f.setAccessible(true);return (Map<?,?>)f.get(state);}
    private static EmbeddingSearchRequest request(){return EmbeddingSearchRequest.builder().queryEmbedding(Embedding.from(new float[]{1f,.5f})).maxResults(5).minScore(.6).build();}
    private static void set(Object o,String name,Object value)throws Exception{var f=o.getClass().getDeclaredField(name);f.setAccessible(true);f.set(o,value);}
    private static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
}
