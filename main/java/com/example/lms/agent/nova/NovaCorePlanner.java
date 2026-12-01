package com.example.lms.agent.nova;

import com.example.lms.agent.roster.ProductAgent;
import com.example.lms.agent.roster.ProductAgent.AgentRequest;
import com.example.lms.agent.roster.ProductAgent.AgentResult;
import com.example.lms.agent.roster.ProductAgent.Citation;
import com.example.lms.assist.NovaFocusSettings;
import com.example.lms.gptsearch.decision.SearchDecision;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.llm.LlmErrorClassifier;
import com.example.lms.search.TraceStore;
import com.example.lms.service.correction.ProperNounTile;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.correction.TranscriptCorrectionService;
import com.example.lms.service.rag.orchestrator.UnifiedRagOrchestrator;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;

/** Coordinates existing owners with request-local deadlines and lazy web-agent discovery. */
@Component
final class NovaCorePlanner {
    private static final Pattern RECENCY = Pattern.compile(
            "오늘|최신|현재|최근|속보|실시간|(?i:\\b(?:today|latest|current|recent|now)\\b)");
    private final ObjectProvider<TranscriptCorrectionService> corrections;
    private final ObjectProvider<SearchDecisionService> decisions;
    private final ObjectProvider<UnifiedRagOrchestrator> retrievers;
    private final ObjectProvider<ProductAgent> agents;
    private final ObjectProvider<ExecutorService> executors;
    private final ObjectProvider<DomainTermDictionary> dictionaries;

    NovaCorePlanner(ObjectProvider<TranscriptCorrectionService> corrections, ObjectProvider<SearchDecisionService> decisions,
                    ObjectProvider<UnifiedRagOrchestrator> retrievers, ObjectProvider<ProductAgent> agents,
                    @Qualifier("ragEndpointExecutor") ObjectProvider<ExecutorService> executors,
                    @Qualifier("defaultDomainTermDictionary") ObjectProvider<DomainTermDictionary> dictionaries) {
        this.corrections = corrections;
        this.decisions = decisions;
        this.retrievers = retrievers;
        this.agents = agents;
        this.executors = executors;
        this.dictionaries = dictionaries;
    }

    boolean available() {
        return retrievers.getIfAvailable() != null && decisions.getIfAvailable() != null && executors.getIfAvailable() != null;
    }

    Plan prepare(AgentRequest request, Budget budget, Map<String, Object> trace) {
        String query = stage("correct", budget, 10, () -> correct(request), request.message(), trace);
        trace.put("nova.core.correct.applied", !request.message().equals(query));
        var decision = stage("decide", budget, 5, () -> decide(query), null, trace);
        boolean needsWeb = (decision != null && decision.depth() == SearchDecision.Depth.DEEP)
                || RECENCY.matcher(query).find();
        trace.put("nova.core.decide.depth", decision == null ? "UNKNOWN" : decision.depth().name());
        trace.put("nova.core.decide.web", needsWeb);
        if (budget.remainingNanos() <= 0) {
            trace.put("nova.core.local.status", "TIMEOUT");
            trace.put("nova.core.web.status", "SKIPPED");
            trace.put("nova.core.retrieve.status", "TIMEOUT");
            return new Plan(query, List.of(), true);
        }
        long began = System.nanoTime();
        long deadline = budget.deadline(40);
        trace.put("nova.core.budget.retrieveMs", budget.share(40));
        var localFuture = submit(() -> local(query));
        Future<AgentResult> webFuture = !needsWeb ? null : submit(() -> {
            ProductAgent delegate = webAgent();
            if (delegate == null || deadline <= System.nanoTime()) return skippedWeb();
            return delegate.run(new AgentRequest(query, request.history(), request.ownerHash(), request.surface(),
                    Duration.ofNanos(Math.max(1, deadline - System.nanoTime())), request.options()));
        });
        var local = await("local", localFuture, deadline, List.<UnifiedRagOrchestrator.Doc>of(), trace);
        var webFailure = AgentResult.failed("gemini-search", "web_stage_failed", 0);
        var web = webFuture == null ? skippedWeb() : await("web", webFuture, deadline, webFailure, trace);
        trace.put("nova.core.web.status", web.status());
        trace.put("nova.core.local.count", local.size());
        var evidence = evidence(local, web);
        boolean partial = !"OK".equals(trace.get("nova.core.local.status")) || local.isEmpty()
                || decision == null || (needsWeb && !"OK".equals(web.status()));
        trace.put("nova.core.retrieve.status", partial ? "PARTIAL" : "OK");
        trace.put("nova.core.retrieve.elapsedMs", (System.nanoTime() - began) / 1_000_000);
        return new Plan(query, evidence, partial);
    }

    private String correct(AgentRequest request) {
        String query = correctKnownTerm(request.message());
        // The normal path uses only trusted dictionary terms. Paid correction requires an explicit request option.
        boolean enabled = Boolean.parseBoolean(request.options().getOrDefault("nova.core.correct.llm-enabled", "false"));
        if (!enabled) return query;
        var service = corrections.getIfAvailable();
        if (service == null) return query;
        String session = "nova-core-" + UUID.randomUUID();
        var history = request.history().stream().map(turn -> turn.getOrDefault("content", ""))
                .filter(java.util.Objects::nonNull).limit(6).toList();
        var config = new NovaFocusSettings.TranscriptCorrection(true, null, 1000,
                NovaFocusSettings.TranscriptCorrection.Mode.FAST);
        try {
            var corrected = service.correct(session, query, config,
                    new TranscriptCorrectionService.Request(true, true, List.of(), history));
            if (corrected == null || corrected.text() == null || corrected.text().isBlank()) return query;
            return ProperNounTile.check(request.message(), corrected.text(), history).safe()
                    ? corrected.text() : query;
        } finally {
            service.reset(session);
        }
    }

    private String correctKnownTerm(String original) {
        var dictionary = dictionaries.getIfAvailable();
        if (dictionary == null) return original;
        var candidates = ProperNounTile.candidates(original, dictionary.allTerms(), 2);
        // A conservative distance and a clear margin prevent ambiguous near-spellings from changing a valid name.
        if (candidates.isEmpty() || candidates.get(0).distance() > 0.15
                || (candidates.size() > 1 && candidates.get(1).distance() - candidates.get(0).distance() < 0.10)) return original;
        var candidate = candidates.get(0);
        String corrected = Pattern.compile(Pattern.quote(candidate.span()), Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE)
                .matcher(original).replaceFirst(java.util.regex.Matcher.quoteReplacement(candidate.term()));
        return ProperNounTile.check(original, corrected, List.of(candidate.term())).safe() ? corrected : original;
    }

    private SearchDecision decide(String query) {
        var service = decisions.getIfAvailable();
        return service == null ? null : service.decide(query, SearchMode.AUTO, List.of(), 4);
    }

    private List<UnifiedRagOrchestrator.Doc> local(String query) {
        var retriever = retrievers.getIfAvailable();
        if (retriever == null) return List.of();
        var request = new UnifiedRagOrchestrator.QueryRequest();
        request.query = query;
        request.useWeb = false;
        request.enableQueryAnalysis = false;
        request.topK = 4;
        var response = retriever.query(request);
        if (response == null || response.results == null) return List.of();
        return response.results.stream().filter(java.util.Objects::nonNull)
                .filter(doc -> doc.snippet != null && !doc.snippet.isBlank()).limit(8).toList();
    }

    private ProductAgent webAgent() {
        return agents.stream().filter(agent -> "gemini-search".equals(agent.id()))
                .filter(ProductAgent::available).findFirst().orElse(null);
    }

    <T> T stage(String name, Budget budget, int percent, Callable<T> action, T fallback, Map<String, Object> trace) {
        trace.put("nova.core.budget." + name + "Ms", budget.share(percent));
        if (budget.remainingNanos() <= 0) {
            trace.put("nova.core." + name + ".status", "TIMEOUT");
            return fallback;
        }
        return await(name, submit(action), budget.deadline(percent), fallback, trace);
    }

    private <T> Future<T> submit(Callable<T> action) {
        var executor = executors.getIfAvailable();
        if (executor == null) return CompletableFuture.failedFuture(new IllegalStateException("executor_unavailable"));
        var wrapped = ContextPropagation.wrapCallable(() -> {
            var previous = TraceStore.context();
            // Isolate per-agent exact model selection and late diagnostics while retaining security/context bindings.
            TraceStore.installContext(new ConcurrentHashMap<>(previous));
            try { return action.call(); }
            finally { TraceStore.installContext(previous); }
        });
        try { return executor.submit(wrapped); }
        catch (RuntimeException rejected) { return CompletableFuture.failedFuture(rejected); }
    }

    private <T> T await(String name, Future<T> future, long deadline, T fallback, Map<String, Object> trace) {
        long began = System.nanoTime();
        try {
            T value = future.get(Math.max(1, deadline - began), TimeUnit.NANOSECONDS);
            trace.put("nova.core." + name + ".status", "OK");
            return value == null ? fallback : value;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            trace.put("nova.core." + name + ".status", "INTERRUPTED");
            return fallback;
        } catch (Exception failure) {
            // fail-soft: cancellation, timeout, rejection and provider failures become stage codes without raw messages.
            trace.put("nova.core." + name + ".status", failure instanceof java.util.concurrent.TimeoutException ? "TIMEOUT" : "FAILED");
            Throwable cause = failure.getCause() == null ? failure : failure.getCause();
            trace.put("nova.core." + name + ".failureType", cause.getClass().getSimpleName());
            var classified = LlmErrorClassifier.classify(failure);
            trace.put("nova.core." + name + ".failureCode", classified.code());
            trace.put("nova.core." + name + ".httpStatus", classified.statusCode());
            return fallback;
        } finally {
            future.cancel(true);
            trace.put("nova.core." + name + ".elapsedMs", (System.nanoTime() - began) / 1_000_000);
        }
    }

    private static List<Evidence> evidence(List<UnifiedRagOrchestrator.Doc> local, AgentResult web) {
        var evidence = new ArrayList<Evidence>();
        for (var doc : local) {
            Object url = doc.meta == null ? null : doc.meta.get("url");
            if (url == null) url = doc.source;
            String publicUrl = url instanceof String value && value.matches("https?://[^\\s]+") ? value : null;
            evidence.add(new Evidence(doc.snippet, new Citation(doc.title, publicUrl, "local-rag")));
        }
        if (web.ok() && !web.text().isBlank()) {
            web.citations().stream().limit(8).forEach(citation -> evidence.add(new Evidence(web.text(), citation)));
        }
        return List.copyOf(evidence);
    }

    private static AgentResult skippedWeb() {
        return new AgentResult("gemini-search", "SKIPPED", "", List.of(), null, null, 0, "web_agent_unavailable", Map.of());
    }

    record Plan(String query, List<Evidence> evidence, boolean partial) { }
    record Evidence(String text, Citation citation) { }

    /** Total budget uses monotonic time and the roster's 45-second maximum. */
    static final class Budget {
        private final long totalMs;
        private final long deadline;

        Budget(Duration requested) {
            totalMs = Math.max(1, requested.compareTo(Duration.ofSeconds(45)) > 0 ? 45_000 : requested.toMillis());
            deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(totalMs);
        }

        long totalMs() { return totalMs; }
        long share(int percent) { return Math.max(1, totalMs * percent / 100); }
        long remainingNanos() { return deadline - System.nanoTime(); }
        long deadline(int percent) { return Math.min(deadline, System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(share(percent))); }
    }
}
