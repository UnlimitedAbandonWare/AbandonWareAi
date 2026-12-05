package com.example.lms.config;

import com.example.lms.infra.exec.ContextAwareExecutorService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.RejectedExecutionHandler;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

@Configuration
public class SearchExecutorConfig {


    @Value("${search.executor.io.core-size:4}")
    private int searchIoCoreSize;

    @Value("${search.executor.io.max-size:64}")
    private int searchIoMaxSize;

    @Value("${search.executor.io.queue-capacity:256}")
    private int searchIoQueueCapacity;

    @Value("${search.executor.io.keep-alive-seconds:60}")
    private long searchIoKeepAliveSeconds;

    @Value("${search.executor.cpu.workers:0}")
    private int searchCpuWorkers = 0;

    @Value("${search.executor.cpu.queue-capacity:128}")
    private int searchCpuQueueCapacity = 128;

    @Value("${rag.graph.executor.workers:4}")
    private int ragGraphWorkers = 4;

    @Value("${rag.graph.executor.queue-capacity:32}")
    private int ragGraphQueueCapacity = 32;

    @Value("${rag.endpoint.executor.workers:8}")
    private int ragEndpointWorkers = 8;

    @Value("${rag.endpoint.executor.queue-capacity:64}")
    private int ragEndpointQueueCapacity = 64;

    /**
     * Executor for "fast" LLM utilities (query transform, analysis, etc.).
     *
     * <p>
     * Why bounded?
     * - A fixed thread pool created via Executors.newFixedThreadPool uses an
     * unbounded queue.
     * - Under sustained timeouts/interruption, that queue can grow without bound
     * (latency + memory blowups).
     *
     * <p>
     * We prefer a bounded queue + fail-fast rejection so upstream can fall back.
     */
    @Bean(name = "llmFastExecutor", destroyMethod = "shutdown")
    public ExecutorService llmFastExecutor() {
        int nThreads = Math.max(1, Runtime.getRuntime().availableProcessors() / 2);
        int queueCap = 64;

        ExecutorService delegate = new ThreadPoolExecutor(
                nThreads,
                nThreads,
                0L,
                TimeUnit.MILLISECONDS,
                new ArrayBlockingQueue<>(queueCap),
                r -> {
                    Thread t = new Thread(r, "llm-fast-" + System.nanoTime());
                    t.setDaemon(true);
                    return t;
                },
                new ThreadPoolExecutor.AbortPolicy()) {
            @Override
            protected void beforeExecute(Thread t, Runnable r) {
                if (t.isInterrupted()) {
                    Thread.interrupted(); // clear poisoned interrupt flag
                }
                super.beforeExecute(t, r);
            }
        };

        return new ContextAwareExecutorService(delegate);
    }

    /**
     * Executor for CPU-heavy search operations.
     * Uses a bounded queue + fail-fast AbortPolicy consistent with P6 Principle 2.
     */
    @Bean(name = "searchExecutor", destroyMethod = "shutdown")
    public ExecutorService searchExecutor() {
        int workers = searchCpuWorkers > 0
                ? Math.min(64, searchCpuWorkers)
                : Math.max(2, Runtime.getRuntime().availableProcessors());
        int queueCapacity = Math.min(4096, Math.max(0, searchCpuQueueCapacity));
        java.util.concurrent.atomic.AtomicInteger counter = new java.util.concurrent.atomic.AtomicInteger();
        ThreadFactory threadFactory = r -> {
            Thread t = new Thread(r, "search-exec-" + counter.incrementAndGet());
            t.setDaemon(true);
            return t;
        };
        BlockingQueue<Runnable> queue = queueCapacity == 0
                ? new SynchronousQueue<>()
                : new ArrayBlockingQueue<>(queueCapacity);
        ExecutorService delegate = new ThreadPoolExecutor(
                workers,
                workers,
                0L,
                TimeUnit.MILLISECONDS,
                queue,
                threadFactory,
                new ThreadPoolExecutor.AbortPolicy()) {
            @Override
            protected void beforeExecute(Thread t, Runnable r) {
                if (t.isInterrupted()) {
                    Thread.interrupted();
                }
                super.beforeExecute(t, r);
            }
        };
        return new ContextAwareExecutorService(delegate);
    }

    /**
     * Dedicated bounded runtime for LangGraph work. Rejection is surfaced to
     * RagGraphExecutor so it can fail soft without running graph work inline.
     */
    @Bean(name = "ragGraphWorkerExecutor", destroyMethod = "shutdown")
    public ExecutorService ragGraphWorkerExecutor() {
        int workers = Math.min(64, Math.max(1, ragGraphWorkers));
        int queueCapacity = Math.min(4096, Math.max(0, ragGraphQueueCapacity));
        java.util.concurrent.atomic.AtomicInteger counter = new java.util.concurrent.atomic.AtomicInteger();
        ThreadFactory threadFactory = runnable -> {
            Thread thread = new Thread(runnable,
                    "awx-rag-graph-" + counter.incrementAndGet());
            thread.setDaemon(true);
            return thread;
        };
        BlockingQueue<Runnable> queue = queueCapacity == 0
                ? new SynchronousQueue<>()
                : new ArrayBlockingQueue<>(queueCapacity);
        ExecutorService delegate = new ThreadPoolExecutor(
                workers,
                workers,
                0L,
                TimeUnit.MILLISECONDS,
                queue,
                threadFactory,
                new ThreadPoolExecutor.AbortPolicy());
        return new ContextAwareExecutorService(delegate);
    }

    /**
     * Dedicated bounded runtime for the complete public RAG endpoint call. This
     * pool must stay separate from {@code ragGraphWorkerExecutor}: PRIMARY mode
     * can submit graph work and wait for it from inside this endpoint task.
     */
    @Bean(name = "ragEndpointExecutor", destroyMethod = "shutdown")
    public ExecutorService ragEndpointExecutor() {
        int workers = Math.min(64, Math.max(1, ragEndpointWorkers));
        int queueCapacity = Math.min(4096, Math.max(0, ragEndpointQueueCapacity));
        java.util.concurrent.atomic.AtomicInteger counter = new java.util.concurrent.atomic.AtomicInteger();
        ThreadFactory threadFactory = runnable -> {
            Thread thread = new Thread(runnable,
                    "awx-rag-endpoint-" + counter.incrementAndGet());
            thread.setDaemon(true);
            return thread;
        };
        BlockingQueue<Runnable> queue = queueCapacity == 0
                ? new SynchronousQueue<>()
                : new ArrayBlockingQueue<>(queueCapacity);
        ExecutorService delegate = new ThreadPoolExecutor(
                workers,
                workers,
                0L,
                TimeUnit.MILLISECONDS,
                queue,
                threadFactory,
                new ThreadPoolExecutor.AbortPolicy());
        return new ContextAwareExecutorService(delegate);
    }

    /**
     * Executor for search I/O operations (HybridWebSearchProvider 등에서 사용).
     * Bounded workers and queue; saturation is reported to callers so request
     * threads never run blocking provider work as an overflow worker.
     */
    
    @Bean(name = "searchIoExecutor", destroyMethod = "shutdown")
    public ExecutorService searchIoExecutor() {
        java.util.concurrent.atomic.AtomicInteger counter = new java.util.concurrent.atomic.AtomicInteger(0);

        ThreadFactory tf = r -> {
            Thread t = new Thread(r, "search-io-" + counter.incrementAndGet());
            t.setDaemon(true);
            return t;
        };

        int cap = Math.max(0, searchIoQueueCapacity);
        // 큐를 사용하는 경우 core=0이면 작업이 큐에만 쌓이고 실행 스레드가 생성되지 않을 수 있다.
        int core = Math.max((cap == 0 ? 0 : 1), Math.max(0, searchIoCoreSize));
        int max = Math.max(core + 1, Math.max(core, searchIoMaxSize));
        long keepAlive = Math.max(0L, searchIoKeepAliveSeconds);

        AtomicReference<ThreadPoolExecutor> poolRef = new AtomicReference<>();
        final class EagerBoundedQueue extends ArrayBlockingQueue<Runnable> {
            EagerBoundedQueue(int capacity) {
                super(capacity);
            }

            @Override
            public boolean offer(Runnable runnable) {
                ThreadPoolExecutor pool = poolRef.get();
                // Scale workers from core -> max BEFORE buffering into the bounded queue so
                // outer orchestration tasks (Zero100, NovaAnalyze, SelfAsk, ExtremeZ) waiting on
                // nested HybridWebSearchProvider submissions on searchIoExecutor cannot deadlock.
                if (pool != null && pool.getPoolSize() < pool.getMaximumPoolSize()
                        && pool.getActiveCount() >= pool.getPoolSize()) {
                    return false;
                }
                return super.offer(runnable);
            }

            boolean offerBounded(Runnable runnable) {
                return super.offer(runnable);
            }
        }

        EagerBoundedQueue eagerQueue = (cap == 0) ? null : new EagerBoundedQueue(cap);
        BlockingQueue<Runnable> q = (cap == 0) ? new SynchronousQueue<>() : eagerQueue;
        RejectedExecutionHandler rejectionHandler = (eagerQueue == null)
                ? new ThreadPoolExecutor.AbortPolicy()
                : (runnable, executor) -> {
                    if (!executor.isShutdown() && eagerQueue.offerBounded(runnable)) {
                        if (executor.isShutdown() && eagerQueue.remove(runnable)) {
                            throw new RejectedExecutionException("Executor shut down during queue handoff");
                        }
                        return;
                    }
                    throw new RejectedExecutionException("Task " + runnable + " rejected from " + executor);
                };

        ThreadPoolExecutor ex = new ThreadPoolExecutor(
                core,
                max,
                keepAlive,
                TimeUnit.SECONDS,
                q,
                tf,
                rejectionHandler
        ) {
            @Override
            protected void beforeExecute(Thread t, Runnable r) {
                // Thread interrupt leak 방지 (취소/타임아웃 후 재사용 시)
                if (t.isInterrupted()) {
                    Thread.interrupted(); // clear poisoned interrupt
                }
                super.beforeExecute(t, r);
            }
        };
        poolRef.set(ex);

        ex.allowCoreThreadTimeOut(true);
        return new ContextAwareExecutorService(ex);
    }

}
