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
    private static final HttpClient HTTP = HttpClient.newBuilder()
            .connectTimeout(Duration.ofMillis(1200)).followRedirects(HttpClient.Redirect.NEVER).build();

    @Value("${rerank.api.enabled:false}") private boolean apiEnabled;
    @Value("${rerank.api.key:${COHERE_API_KEY:}}") private String apiKey;
    @Value("${rerank.api.gateway-key:${AI_GATEWAY_API_KEY:}}") private String gatewayApiKey = "";
    @Value("${rerank.api.model:}") private String apiModel = "";
    @Value("${rerank.api.endpoint:https://api.cohere.com/v2/rerank}")
    private String apiEndpoint = "https://api.cohere.com/v2/rerank";
    @Value("${rerank.api.timeout-ms:1200}") private long apiTimeoutMs = 1200;
    @Autowired(required = false) private LegacyLexicalReranker lexicalReranker;
    private final AtomicInteger apiCalls = new AtomicInteger();
    private final AtomicInteger terminalApiStatus = new AtomicInteger();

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
        List<Content> apiResult = rerankApi(query, candidates, k);
        if (apiResult != null) {
            TraceStore.put("rerank.chain.backend", "api");
            return apiResult;
        }
        try {
            // Compute query embedding
            float[] qv = embeddingModel.embed(TextSegment.from(query)).content().vector();
            int n = candidates.size();
            // Snapshot and embed documents
            List<Content> snapshot = new ArrayList<>(candidates);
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
                return heuristic(query, snapshot, k);
            }
            record Scored(int idx, double score) {}
            List<Scored> scored = new ArrayList<>(n);
            for (int i = 0; i < n; i++) {
                float[] dv = docEmbeddings.get(i).vector();
                double sim = cosine(qv, dv);
                scored.add(new Scored(i, sim));
            }
            scored.sort(Comparator.comparingDouble((Scored s) -> s.score).reversed());
            List<Content> result = new ArrayList<>(k);
            for (int i = 0; i < k; i++) {
                result.add(snapshot.get(scored.get(i).idx));
            }
            TraceStore.put("rerank.chain.backend", "local");
            return result;
        } catch (CancellationException cancelled) {
            throw cancelled;
        } catch (Exception e) {
            traceSuppressed("rerank", e);
            return heuristic(query, candidates, k);
        }
    }

    private List<Content> rerankApi(String query, List<Content> candidates, int k) {
        if (!apiEnabled) return apiUnavailable("disabled");
        if (terminalApiStatus.get() != 0) return apiUnavailable("terminal_status");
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
            if (apiCalls.incrementAndGet() > 5000) return apiUnavailable("call_limit");
            TraceStore.put("rerank.api.calls", apiCalls.get());
            long started = System.nanoTime();
            HttpResponse<String> response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
            TraceStore.put("rerank.api.elapsedMs", (System.nanoTime() - started) / 1_000_000);
            int status = response.statusCode();
            TraceStore.put("rerank.api.httpStatus", status);
            if (status == 401 || status == 403 || status == 429) terminalApiStatus.compareAndSet(0, status);
            if (status != 200) return apiUnavailable("http_failure");
            var results = JSON.readTree(response.body()).path("results");
            if (!results.isArray() || results.size() != k) return apiUnavailable("invalid_response");
            List<Content> ranked = new ArrayList<>(k);
            HashSet<Integer> seen = new HashSet<>();
            for (var row : results) {
                var index = row.path("index");
                var relevance = row.path("relevance_score");
                int idx = index.asInt(-1);
                double score = relevance.asDouble(Double.NaN);
                if (!index.isIntegralNumber() || !index.canConvertToInt() || idx < 0 || idx >= candidates.size()
                        || !seen.add(idx) || !relevance.isNumber() || !Double.isFinite(score) || score < 0 || score > 1)
                    return apiUnavailable("invalid_response");
                ranked.add(candidates.get(idx));
            }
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

    private static List<Content> apiUnavailable(String reason) {
        TraceStore.put("rerank.api.disabledReason", reason);
        return null;
    }

    private List<Content> heuristic(String query, List<Content> candidates, int k) {
        if (lexicalReranker != null) {
            try {
                List<Content> ranked = lexicalReranker.rerank(query, candidates, k);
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
