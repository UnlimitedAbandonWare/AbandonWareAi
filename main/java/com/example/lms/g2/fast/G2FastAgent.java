package com.example.lms.g2.fast;

import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.cli.BackendFailure;
import com.example.lms.g2.agent.cli.G2CliBackend;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.List;
import java.util.Objects;

/**
 * Fast G2 answer backend (registration name {@value #BACKEND_ID}).
 * <p>Pure addition: no existing receiver/registration file is touched. When
 * {@code awx.g2.agent.cli.order} includes this id, {@code G2ConversationManager}
 * picks it up through the injected {@code List<G2CliBackend>}. Latency contract:
 * cache/precomputed ≈0.1s, local small model first token ≈0.1s, large-LLM
 * fallback 1-5s; every stage fails soft.</p>
 */
@Component
public class G2FastAgent implements G2CliBackend {

    private static final Logger log = LoggerFactory.getLogger(G2FastAgent.class);
    /** Registration name consumed by {@code awx.g2.agent.cli.order}. */
    public static final String BACKEND_ID = "g2-fast-agent";
    private static final Duration DEFAULT_BUDGET = Duration.ofSeconds(8);

    @Value("${awx.g2.fast.enabled:true}")
    private boolean enabled = true;
    @Value("${awx.g2.fast.cache.enabled:true}")
    private boolean cacheEnabled = true;
    @Value("${awx.g2.fast.cache.max-entries:256}")
    private int cacheMaxEntries = 256;
    @Value("${awx.g2.fast.cache.ttl-ms:300000}")
    private long cacheTtlMs = 300000L;
    @Value("${awx.g2.fast.precomputed.enabled:true}")
    private boolean precomputedEnabled = true;
    @Value("${awx.g2.fast.local.enabled:true}")
    private boolean localEnabled = true;
    @Value("${awx.g2.fast.local.base-url:http://127.0.0.1:11434}")
    private String localBaseUrl = "http://127.0.0.1:11434";
    @Value("${awx.g2.fast.local.model:}")
    private String localModel = "";
    @Value("${awx.g2.fast.local.connect-timeout-ms:300}")
    private long localConnectTimeoutMs = 300L;
    @Value("${awx.g2.fast.local.probe-ttl-ms:30000}")
    private long localProbeTtlMs = 30000L;
    @Value("${awx.g2.fast.local.max-ms:1800}")
    private long localMaxMs = 1800L;
    @Value("${awx.g2.fast.fallback.enabled:true}")
    private boolean fallbackEnabled = true;
    @Value("${awx.g2.fast.fallback.min-budget-ms:500}")
    private long minFallbackBudgetMs = 500L;
    @Value("${awx.g2.fast.local.min-budget-ms:250}")
    private long minLocalBudgetMs = 250L;

    private volatile FastPathRouter router;
    private volatile LocalModelClient.Ollama ownedOllama;
    private final ObjectProvider<G2AgentAnswerPipeline> pipelineProvider;
    private final FastPathRouter injectedRouter;

    @Autowired
    public G2FastAgent(ObjectProvider<G2AgentAnswerPipeline> pipelineProvider) {
        this.pipelineProvider = pipelineProvider;
        this.injectedRouter = null;
    }

    /** Test seam: fully injected router; does not consult {@code @Value} fields. */
    public G2FastAgent(FastPathRouter router, boolean enabled) {
        this.pipelineProvider = null;
        this.injectedRouter = Objects.requireNonNull(router, "router");
        this.enabled = enabled;
    }

    private FastPathRouter router() {
        FastPathRouter r = injectedRouter != null ? injectedRouter : router;
        if (r == null) {
            synchronized (this) {
                if (router == null) {
                    LocalModelClient local = !localEnabled || localModel.isBlank()
                            ? LocalModelClient.disabled(localModel.isBlank()
                                    ? "no_model" : "disabled")
                            : createOllama();
                    G2AgentAnswerPipeline pipeline = pipelineProvider == null
                            ? null : pipelineProvider.getIfAvailable();
                    FallbackLlmClient fallback = !fallbackEnabled || pipeline == null
                            ? FallbackLlmClient.none()
                            : FallbackLlmClient.pipeline(pipeline);
                    router = new FastPathRouter(
                            new FastPathCache(cacheMaxEntries, Duration.ofMillis(cacheTtlMs)),
                            local, fallback, new FastPathRouter.Config(
                                    cacheEnabled, precomputedEnabled, localEnabled,
                                    fallbackEnabled, Duration.ofMillis(localMaxMs),
                                    Duration.ofMillis(minLocalBudgetMs),
                                    Duration.ofMillis(minFallbackBudgetMs)));
                }
                r = router;
            }
        }
        return r;
    }

    private LocalModelClient createOllama() {
        LocalModelClient.Ollama ollama = new LocalModelClient.Ollama(localBaseUrl, localModel,
                Duration.ofMillis(localConnectTimeoutMs), Duration.ofMillis(localProbeTtlMs));
        ownedOllama = ollama;
        return ollama;
    }

    @Override
    public String id() {
        return BACKEND_ID;
    }

    @Override
    public Health probe() {
        if (!enabled) return new Health(false, "g2_fast_disabled");
        return new Health(true, localEnabled ? "cache+precomputed+local+fallback"
                : "cache+precomputed+fallback");
    }

    /**
     * CLI-chain entry. A fully degraded fast path throws {@link BackendFailure}
     * so the manager can fail over to the next backend in {@code cli.order}.
     */
    @Override
    public Answer answer(Turn turn, Duration budget) throws BackendFailure {
        if (!enabled)
            throw new BackendFailure(BackendFailure.Kind.UNAVAILABLE, "g2_fast_disabled", null);
        if (turn == null || turn.question() == null || turn.question().isBlank())
            throw new BackendFailure(BackendFailure.Kind.BAD_OUTPUT, "empty_turn", null);
        G2FastResult result = router().route(turn.question(), null, budget);
        if (result.route() == G2FastResult.Route.DEGRADED)
            throw new BackendFailure(BackendFailure.Kind.UNAVAILABLE,
                    "g2_fast_degraded:" + result.fallbackReason(), null);
        log.info("[AWX][g2-fast] backend={} route={} ms={} firstTokenMs={} reason={}",
                BACKEND_ID, result.route(), result.elapsedMs(), result.firstTokenMs(),
                result.fallbackReason());
        return new Answer(result.content(), BACKEND_ID, result.model(), result.elapsedMs(),
                null, List.of());
    }

    /** Direct entry agreed for this task: never throws; DEGRADED on total failure. */
    public G2FastResult handle(String userInput) {
        return handle(userInput, null);
    }

    /** Same as {@link #handle(String)} plus a server-internal token stream sink. */
    public G2FastResult handle(String userInput, G2FastResult.TokenSink sink) {
        if (!enabled) return G2FastResult.degraded("g2_fast_disabled", 0L);
        try {
            return router().route(userInput, sink, DEFAULT_BUDGET);
        } catch (RuntimeException unexpected) {
            return G2FastResult.degraded("router_error", 0L);
        }
    }

    @PreDestroy
    public void close() {
        LocalModelClient.Ollama o = ownedOllama;
        if (o != null) o.close();
    }
}
