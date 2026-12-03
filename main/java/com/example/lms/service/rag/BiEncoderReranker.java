package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.rag.filter.GenericDocClassifier;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RelationshipRuleScorer;
import com.example.lms.service.scoring.AdaptiveScoringService;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.Map;
import java.util.HashSet;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;




/**
 * A simple bi-encoder reranker that embeds the query and each candidate document
 * separately and scores them by cosine similarity.  This implementation does
 * not apply additional heuristics or domain-specific scoring but preserves the
 * constructor signature of the previous embedding reranker to minimise wiring
 * changes.  If topN is non-positive or larger than the number of candidates
 * the full list is returned.
 */
public class BiEncoderReranker implements CrossEncoderReranker {

    private static final Logger log = LoggerFactory.getLogger(BiEncoderReranker.class);
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final long RATE_LIMIT_COOLDOWN_NS = Duration.ofSeconds(5).toNanos();
    private static final HttpClient HTTP = HttpClient.newBuilder()
            .connectTimeout(Duration.ofMillis(1200)).followRedirects(HttpClient.Redirect.NEVER).build();

    @Value("${rerank.api.enabled:false}") private boolean apiEnabled;
    @Value("${rerank.api.key:${COHERE_API_KEY:}}") private String apiKey;
    @Value("${rerank.api.gateway-key:${AI_GATEWAY_API_KEY:}}") private String gatewayApiKey = "";
    @Value("${rerank.api.model:}") private String apiModel = "";
    @Value("${rerank.api.endpoint:https://api.cohere.com/v2/rerank}")
    private String apiEndpoint = "https://api.cohere.com/v2/rerank";
    @Value("${rerank.api.timeout-ms:1200}") private long apiTimeoutMs = 1200;
    @Value("${rerank.score-cutoff.local:0.0}") private double localScoreCutoff = 0.0;
    @Value("${rerank.score-cutoff.api:0.1}") private double apiScoreCutoff = 0.1;
    @Value("${rerank.local.min-budget-ms:30}") private long localMinBudgetMs = 30;
    @Autowired(required = false) private LegacyLexicalReranker lexicalReranker;
    @Autowired(required = false) private RetrievalQueryEmbedding retrievalQueryEmbedding;
    private final AtomicInteger apiCalls = new AtomicInteger();
    private final AtomicInteger terminalApiStatus = new AtomicInteger();
    private final AtomicLong rateLimitedUntilNs = new AtomicLong();

    private final EmbeddingModel embeddingModel;
    private final KnowledgeBaseService knowledgeBase;
    private final GameDomainDetector domainDetector;
    private final AdaptiveScoringService adaptiveScorer;
    private final RelationshipRuleScorer ruleScorer;
    private final AuthorityScorer authorityScorer;
    private final HyperparameterService hyperparameters;
    private final GenericDocClassifier genericClassifier;

    public BiEncoderReranker(EmbeddingModel embeddingModel,
                             KnowledgeBaseService knowledgeBase,
                             GameDomainDetector domainDetector,
                             AdaptiveScoringService adaptiveScorer,
                             RelationshipRuleScorer ruleScorer,
                             AuthorityScorer authorityScorer,
                             HyperparameterService hyperparameters,
                             GenericDocClassifier genericClassifier) {
        this.embeddingModel = embeddingModel;
        this.knowledgeBase = knowledgeBase;
        this.domainDetector = domainDetector;
        this.adaptiveScorer = adaptiveScorer;
        this.ruleScorer = ruleScorer;
        this.authorityScorer = authorityScorer;
        this.hyperparameters = hyperparameters;
        this.genericClassifier = genericClassifier;
    }

    @Override
    public List<Content> rerank(String query, List<Content> candidates, int topN) {
        if (query == null || query.isBlank() || candidates == null || candidates.isEmpty()) {
            return Collections.emptyList();
        }
        int k = topN <= 0 ? candidates.size() : Math.min(topN, candidates.size());
        TraceStore.put("rerank.api.attempted", false);
        TraceStore.put("rerank.api.model", null);
        TraceStore.put("rerank.api.httpStatus", null);
        TraceStore.put("rerank.api.elapsedMs", null);
        TraceStore.put("rerank.local.elapsedMs", null);
        List<Content> apiResult = rerankApi(query, candidates, k);
        if (apiResult != null) {
            TraceStore.put("rerank.chain.backend", "cohere");
            return apiResult;
        }
        List<Content> snapshot = new ArrayList<>(candidates);
        var budget = TimeBudgetContext.get();
        if (budget != null && budget.remainingMillis() < Math.max(1, localMinBudgetMs)) {
            TraceStore.put("rerank.local.skipReason", budget.expired() ? "budget_exhausted" : "budget_low");
            TraceStore.append("rerank.skip", "local:budget");
            return heuristic(query, snapshot, k);
        }
        List<Content> localResult = rerankLocal(query, snapshot, k, budget);
        return localResult == null ? heuristic(query, snapshot, k) : localResult;
    }

    private List<Content> rerankLocal(String query, List<Content> snapshot, int k, TimeBudget budget) {
        long started = System.nanoTime();
        try {
            Embedding queryEmbedding = retrievalQueryEmbedding == null
                    ? embeddingModel.embed(TextSegment.from(query)).content()
                    : retrievalQueryEmbedding.forRerank(embeddingModel, query);
            if (budget != null && budget.remainingMillis() < Math.max(1, localMinBudgetMs)) {
                TraceStore.put("rerank.local.skipReason", "budget_low_after_query_embed");
                TraceStore.append("rerank.skip", "local:budget_post_query");
                return null;
            }
            int n = snapshot.size();
            List<TextSegment> segments = new ArrayList<>(n);
            for (Content c : snapshot) {
                if (c.textSegment() != null) {
                    segments.add(c.textSegment());
                } else {
                    segments.add(TextSegment.from(String.valueOf(c)));
                }
            }
            Response<List<Embedding>> batch = embeddingModel.embedAll(segments);
            List<Embedding> docEmbeddings = batch == null ? null : batch.content();
            if (docEmbeddings == null || docEmbeddings.size() != n) {
                return null;
            }
            record Scored(int idx, double score) {}
            List<Scored> scored = new ArrayList<>(n);
            var queryProducer = FingerprintedEmbedding.producerOf(queryEmbedding);
            float[] qv = queryEmbedding.vector();
            for (int i = 0; i < n; i++) {
                Embedding docEmbedding = docEmbeddings.get(i);
                float[] dv = docEmbedding.vector();
                var docProducer = FingerprintedEmbedding.producerOf(docEmbedding);
                boolean compatibleProducer = queryProducer == null ? docProducer == null
                        : docProducer != null && queryProducer.matches(docProducer.fingerprint());
                if (!compatibleProducer || qv.length == 0 || qv.length != dv.length) {
                    TraceStore.put("rerank.local.skipReason", "embedding_space_mismatch");
                    TraceStore.put("rerank.chain.backend", "original_order");
                    return new ArrayList<>(snapshot.subList(0, k));
                }
                double sim = cosine(qv, dv);
                scored.add(new Scored(i, sim));
            }
            scored.sort(Comparator.comparingDouble((Scored s) -> s.score).reversed());
            double cutoff = resolveCutoff("rerank.score-cutoff.local", localScoreCutoff, -1.0, 1.0);
            List<Content> result = new ArrayList<>(k);
            int dropped = 0;
            for (Scored s : scored) {
                if (result.size() >= k) break;
                if (!(s.score >= cutoff)) { dropped++; continue; }
                result.add(snapshot.get(s.idx));
            }
            if (result.isEmpty() && !scored.isEmpty()) {
                result.add(snapshot.get(scored.get(0).idx));
                TraceStore.put("rerank.cutoff.floorKept", true);
            }
            TraceStore.put("rerank.cutoff.value", cutoff);
            TraceStore.put("rerank.cutoff.dropped", dropped);
            TraceStore.put("rerank.chain.backend", "embedding_cosine");
            return result;
        } catch (CancellationException cancelled) {
            throw cancelled;
        } catch (Exception e) {
            traceSuppressed("rerank", e);
            return null;
        } finally {
            TraceStore.put("rerank.local.elapsedMs", (System.nanoTime() - started) / 1_000_000L);
        }
    }

    private List<Content> rerankApi(String query, List<Content> candidates, int k) {
        if (!apiEnabled) return apiUnavailable("disabled");
        String blockedReason = apiBlockReason();
        if (blockedReason != null) return apiUnavailable(blockedReason);
        if (candidates.size() > 1000) return apiUnavailable("candidate_limit");
        try {
            URI endpoint = URI.create(apiEndpoint);
            boolean gateway = "ai-gateway.vercel.sh".equals(endpoint.getHost());
            boolean official = "https".equals(endpoint.getScheme())
                    && ("api.cohere.com".equals(endpoint.getHost()) || gateway)
                    && (endpoint.getPort() == -1 || endpoint.getPort() == 443);
            boolean synthetic = "http".equals(endpoint.getScheme()) && "127.0.0.1".equals(endpoint.getHost());
            if ((!official && !synthetic) || endpoint.getUserInfo() != null || endpoint.getQuery() != null
                    || endpoint.getFragment() != null || !"/v2/rerank".equals(endpoint.getPath()))
                return apiUnavailable("invalid_endpoint");
            // Gateway and direct-provider credentials never substitute for one another.
            String configuredKey = gateway ? gatewayApiKey : apiKey;
            String key = configuredKey == null ? "" : configuredKey.trim();
            if (key.isBlank() || key.matches("(?i).*(dummy|changeme|placeholder|your[_-]?key).*")
                    || apiModel == null || apiModel.isBlank()) return apiUnavailable("missing_configuration");
            long timeoutMs = Math.max(1, Math.min(5000, apiTimeoutMs));
            var budget = TimeBudgetContext.get();
            if (budget != null) timeoutMs = Math.min(timeoutMs, budget.remainingMillis());
            if (timeoutMs < 1) return apiUnavailable("budget_exhausted");
            List<String> documents = new ArrayList<>(candidates.size());
            for (Content content : candidates) {
                if (content == null || content.textSegment() == null || content.textSegment().text() == null)
                    return apiUnavailable("invalid_candidate");
                documents.add(content.textSegment().text());
            }
            String body = JSON.writeValueAsString(Map.of("model", apiModel, "query", query,
                    "documents", documents, "top_n", k));
            HttpRequest request = HttpRequest.newBuilder(endpoint).timeout(Duration.ofMillis(timeoutMs))
                    .header("Authorization", "Bearer " + key).header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(body)).build();
            blockedReason = apiBlockReason();
            if (blockedReason != null) return apiUnavailable(blockedReason);
            if (apiCalls.incrementAndGet() > 5000) return apiUnavailable("call_limit");
            TraceStore.put("rerank.api.calls", apiCalls.get());
            TraceStore.put("rerank.api.attempted", true);
            TraceStore.put("rerank.api.model", SafeRedactor.traceLabelOrFallback(apiModel, "unknown"));
            long started = System.nanoTime();
            HttpResponse<String> response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
            TraceStore.put("rerank.api.elapsedMs", (System.nanoTime() - started) / 1_000_000);
            int status = response.statusCode();
            TraceStore.put("rerank.api.httpStatus", status);
            if (status == 401 || status == 403) {
                terminalApiStatus.compareAndSet(0, status);
                return apiUnavailable("auth_latched");
            }
            if (status == 429) {
                rateLimitedUntilNs.set(System.nanoTime() + RATE_LIMIT_COOLDOWN_NS);
                return apiUnavailable("rate_limit_cooldown");
            }
            if (status != 200) return apiUnavailable("http_failure");
            var results = JSON.readTree(response.body()).path("results");
            if (!results.isArray() || results.isEmpty() || results.size() > k) {
                return apiUnavailable("invalid_response");
            }
            double cutoff = resolveCutoff("rerank.score-cutoff.api", apiScoreCutoff, 0.0, 1.0);
            List<Content> ranked = new ArrayList<>(k);
            HashSet<Integer> seen = new HashSet<>();
            int dropped = 0;
            int floorIdx = -1;
            for (var row : results) {
                var index = row.path("index");
                var relevance = row.path("relevance_score");
                int idx = index.asInt(-1);
                double score = relevance.asDouble(Double.NaN);
                if (!index.isIntegralNumber() || !index.canConvertToInt() || idx < 0 || idx >= candidates.size()
                        || !seen.add(idx) || !relevance.isNumber() || !Double.isFinite(score) || score < 0 || score > 1)
                    return apiUnavailable("invalid_response");
                if (floorIdx < 0) floorIdx = idx;
                if (score < cutoff) { dropped++; continue; }
                ranked.add(candidates.get(idx));
            }
            if (ranked.isEmpty() && floorIdx >= 0) {
                ranked.add(candidates.get(floorIdx));
                TraceStore.put("rerank.cutoff.floorKept", true);
            }
            TraceStore.put("rerank.cutoff.value", cutoff);
            TraceStore.put("rerank.cutoff.dropped", dropped);
            TraceStore.put("rerank.api.disabledReason", "none");
            return ranked;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new CancellationException("rerank interrupted");
        } catch (HttpTimeoutException timeout) {
            return apiUnavailable("timeout");
        } catch (Exception failure) {
            return apiUnavailable("provider_failure");
        }
    }

    private String apiBlockReason() {
        if (terminalApiStatus.get() != 0) return "auth_latched";
        long retryAt = rateLimitedUntilNs.get();
        return retryAt != 0 && retryAt - System.nanoTime() > 0 ? "rate_limit_cooldown" : null;
    }

    private static List<Content> apiUnavailable(String reason) {
        TraceStore.put("rerank.api.disabledReason", reason);
        return null;
    }

    /**
     * Resolves an effective score cutoff. A DB-tunable hyperparameter value
     * overrides the configured property default; non-finite or missing values
     * fall back to the default, clamped to [lo, hi]. The lowest admissible
     * value disables filtering for that backend's score range.
     */
    private double resolveCutoff(String hyperKey, double configuredDefault, double lo, double hi) {
        double v = configuredDefault;
        try {
            if (hyperparameters != null) {
                double db = hyperparameters.getDouble(hyperKey, Double.NaN);
                if (Double.isFinite(db)) v = db;
            }
        } catch (RuntimeException resolveFailure) {
            traceSuppressed("cutoff.resolve", resolveFailure);
        }
        if (!Double.isFinite(v)) v = lo;
        return Math.max(lo, Math.min(hi, v));
    }

    private List<Content> heuristic(String query, List<Content> candidates, int k) {
        if (lexicalReranker != null) {
            try {
                List<Content> ranked = lexicalReranker.rerankFallback(candidates, k);
                if (ranked != null && ranked.size() == k) {
                    TraceStore.put("rerank.chain.backend", "heuristic");
                    return ranked;
                }
            } catch (RuntimeException failure) { traceSuppressed("heuristic", failure); }
        }
        TraceStore.put("rerank.chain.backend", "original_order");
        return new ArrayList<>(candidates.subList(0, k));
    }

    private static void traceSuppressed(String stage, Exception ex) {
        String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
        String errorType = ex == null
                ? "unknown"
                : SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown");
        TraceStore.put("rag.biEncoderReranker.suppressed." + safeStage, true);
        TraceStore.put("rag.biEncoderReranker." + safeStage + ".errorType", errorType);
        log.debug("[BiEncoderReranker] fail-soft stage={} errorType={}", safeStage, errorType);
    }

    private static double cosine(float[] a, float[] b) {
        if (a == null || b == null || a.length == 0 || b.length == 0 || a.length != b.length) {
            return -1.0;
        }
        double dot = 0.0;
        double n1 = 0.0;
        double n2 = 0.0;
        for (int i = 0; i < a.length; i++) {
            dot += a[i] * b[i];
            n1 += a[i] * a[i];
            n2 += b[i] * b[i];
        }
        double denom = Math.sqrt(n1) * Math.sqrt(n2);
        return denom == 0.0 ? -1.0 : dot / denom;
    }
}
