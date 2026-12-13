package com.example.lms.service.rag.graph.reasoning;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.StrategyHint;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.DefaultContent;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Supplier;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** One optional search round from admitted public evidence, before normal citation promotion. */
@Component
public final class ChatRelationEvidenceStep {
    private static final int RESULTS_PER_DIRECTION = 2;
    private static final long MAX_ROUND_MS = 1_500;
    private static final Set<String> PATH_SECTIONS = Set.of("docs", "documentation", "guide", "guides", "reference",
            "api", "manual", "support", "learn", "index", "html", "overview", "introduction", "latest",
            "articles", "resources", "version", "release", "en", "current", "tutorial", "tutorials", "javase");

    enum Outcome { FOUND, EMPTY, UNAVAILABLE, DEADLINE }

    record Queries(String host, String support, String refute) {}

    private record Direction(Outcome outcome, List<Content> documents) {
        Direction(Outcome outcome) { this(outcome, List.of()); }
    }

    private final BraveSearchService brave;
    private final ContextAwareExecutorService executor;
    private final boolean blockWebSearch;

    public ChatRelationEvidenceStep(BraveSearchService brave,
            @Qualifier("searchIoExecutor") ExecutorService executor,
            @Value("${privacy.boundary.block-web-search:false}") boolean blockWebSearch) {
        this.brave = brave;
        // Spring decorates the shared executor. Cancellable work retains its exact queue entry.
        while (executor instanceof ai.abandonware.nova.boot.exec.ContextPropagatingExecutorService wrapper) {
            executor = wrapper.unwrap();
        }
        this.executor = executor instanceof ContextAwareExecutorService contextual
                ? contextual : new ContextAwareExecutorService(executor);
        this.blockWebSearch = blockWebSearch;
    }

    public List<Content> expand(String question, String citationQuery, List<Content> input, List<String> officialHosts,
            RagEvidenceAttributionService attribution, long availableMillis) {
        return expand(question, citationQuery, input, officialHosts, attribution, availableMillis, Optional::empty);
    }

    public List<Content> expand(String question, String citationQuery, List<Content> input, List<String> officialHosts,
            RagEvidenceAttributionService attribution, long availableMillis,
            Supplier<Optional<StrategyHint>> hintSupplier) {
        var guard = GuardContextHolder.get();
        if (blockWebSearch || guard != null && (guard.isSensitiveTopic() || guard.isWebRateLimited()
                || guard.planBool("privacy.boundary.block-web-search", false))) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "privacy_or_rate_limited");
            return input;
        }
        if (input == null || input.size() < 2) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "insufficient_input");
            return input;
        }
        if (availableMillis < 400 || attribution == null || Thread.currentThread().isInterrupted()) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "insufficient_budget");
            return input;
        }
        if (com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "terminal_provider_receipt");
            return input;
        }
        if (!brave.isEnabled() || brave.isQuotaExhausted() || brave.isCoolingDown()) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "brave_unavailable");
            return input;
        }
        var budget = SelfAskSearchBudget.current();
        if (budget == null) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "missing_search_budget");
            return input;
        }

        var citations = attribution.priorTurnCitableEvidence(citationQuery, input);
        var lanes = attribution.relationPassages(citations, input, List.of(), List.of());
        var graph = ChatRelationReasoning.build(question, List.of(), lanes);
        if (graph == null || !graph.hasPublicEvidenceGap()) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "no_public_evidence_gap");
            return input;
        }
        List<String> allowedHosts = officialHosts == null || officialHosts.isEmpty()
                ? admittedHosts(citations, input) : officialHosts;
        Optional<StrategyHint> activeHint = hintSupplier == null ? Optional.empty() : hintSupplier.get();
        Queries queries = queries(citations, allowedHosts, activeHint);
        if (queries == null || !budget.tryRelationPair(queries.support(), queries.refute())) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "no_query_or_pair_budget");
            return input;
        }

        long started = System.nanoTime();
        long roundMillis = Math.min(availableMillis, MAX_ROUND_MS);
        var parentDeadline = TimeBudgetContext.get();
        TimeBudget deadline = parentDeadline == null ? new TimeBudget(roundMillis) : parentDeadline.cappedTo(roundMillis);
        Future<Direction> support = null;
        Future<Direction> refute = null;
        try {
            support = submit(queries.support(), queries.host(), "SUPPORT", deadline);
            refute = submit(queries.refute(), queries.host(), "REFUTE", deadline);
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "none");
            com.example.lms.service.chat.ChatRunExecutionContext.reportExecutionEvent(
                    new com.example.lms.dto.ChatStreamEvent.ExecutionEventSignal(
                            "SEARCH_STARTED", "STARTED", "retrieval:graph_rag", null, null, null,
                            System.currentTimeMillis(), null, null, "relation_evidence_expand", null, null,
                            "확보된 단서 사이의 관계 그래프 후속 근거를 탐색하고 있습니다."));
            Direction positive = await(support, deadline);
            Direction negative = await(refute, deadline);
            String trace = ChatRelationReasoning.TRACE;
            TraceStore.put(trace + "supportSearch", positive.outcome().name());
            TraceStore.put(trace + "refuteSearch", negative.outcome().name());
            return merge(input, positive.documents(), negative.documents());
        } catch (java.util.concurrent.RejectedExecutionException rex) {
            TraceStore.put(ChatRelationReasoning.TRACE + "expandSkipReason", "executor_rejected");
            return input;
        } finally {
            deadline.cancel();
            if (support != null && !support.isDone()) support.cancel(true);
            if (refute != null && !refute.isDone()) refute.cancel(true);
            SelfAskSearchBudget.restore(budget);
            TraceStore.put(ChatRelationReasoning.TRACE + "searchMillis",
                    TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started));
        }
    }

    static Queries queries(List<RagEvidenceMetadata> evidence, List<String> officialHosts) {
        return queries(evidence, officialHosts, Optional.empty());
    }

    static Queries queries(List<RagEvidenceMetadata> evidence, List<String> officialHosts, Optional<StrategyHint> hint) {
        if (evidence == null || officialHosts == null || officialHosts.isEmpty()) return null;
        record AnchorCandidate(String host, String topic, int hostOrder, int firstIndex) {}
        List<AnchorCandidate> ordered = new ArrayList<>();
        Map<String, Set<String>> distinctLocatorsByAnchor = new LinkedHashMap<>();
        Map<String, AnchorCandidate> firstByAnchor = new LinkedHashMap<>();
        for (int idx = 0; idx < evidence.size(); idx++) {
            var citation = evidence.get(idx);
            if (citation == null) continue;
            URI source = publicUri(citation.source());
            if (source == null || !"WEB".equals(citation.kind())) continue;
            String host = source.getHost().toLowerCase(Locale.ROOT);
            int hostOrder = -1;
            for (int h = 0; h < officialHosts.size(); h++) {
                String allowed = officialHosts.get(h);
                if (allowed != null && host.equalsIgnoreCase(allowed.strip())) {
                    hostOrder = h;
                    break;
                }
            }
            if (hostOrder < 0) continue;
            String topic = Arrays.stream(source.getRawPath().toLowerCase(Locale.ROOT).split("/"))
                    .map(part -> part.replaceFirst("\\.(?:html?|md|aspx?)$", ""))
                    .filter(part -> part.matches("[a-z]{2,18}(?:-[a-z]{2,18}){0,2}"))
                    .filter(part -> part.length() <= 32 && !PATH_SECTIONS.contains(part)
                            && !part.matches("(?:private|internal|secret|token|account|user)(?:-.*)?"))
                    .findFirst().orElse(null);
            if (topic == null) continue;
            String anchorKey = host + "|" + topic;
            String normalizedLocator = host + source.getRawPath().replaceAll("/+$", "").toLowerCase(Locale.ROOT);
            distinctLocatorsByAnchor.computeIfAbsent(anchorKey, ignored -> new LinkedHashSet<>()).add(normalizedLocator);
            if (!firstByAnchor.containsKey(anchorKey)) {
                AnchorCandidate candidate = new AnchorCandidate(host, topic, hostOrder, idx);
                firstByAnchor.put(anchorKey, candidate);
                ordered.add(candidate);
            }
        }
        if (ordered.isEmpty()) return null;
        AnchorCandidate defaultFirst = ordered.get(0);
        AnchorCandidate chosen = defaultFirst;
        if (hint != null && hint.orElse(null) == StrategyHint.PREFER_CORROBORATED_RELATION_ANCHOR && ordered.size() > 1) {
            chosen = ordered.stream().max((a, b) -> {
                int countA = distinctLocatorsByAnchor.getOrDefault(a.host() + "|" + a.topic(), Set.of()).size();
                int countB = distinctLocatorsByAnchor.getOrDefault(b.host() + "|" + b.topic(), Set.of()).size();
                if (countA != countB) return Integer.compare(countA, countB);
                if (a.hostOrder() != b.hostOrder()) return Integer.compare(b.hostOrder(), a.hostOrder());
                return Integer.compare(b.firstIndex(), a.firstIndex());
            }).orElse(defaultFirst);
            boolean changedOrder = !(chosen.host().equals(defaultFirst.host()) && chosen.topic().equals(defaultFirst.topic()));
            TraceStore.put("uaw.experience.applied", changedOrder);
        }
        String scope = "site:" + chosen.host() + " " + chosen.topic();
        return new Queries(chosen.host(), scope + " design rationale requirements",
                scope + " limitations exceptions known issues");
    }

    private static List<String> admittedHosts(List<RagEvidenceMetadata> citations, List<Content> input) {
        Set<String> declaredSources = new HashSet<>();
        for (Content doc : input) {
            if (doc == null || doc.textSegment() == null) continue;
            Map<String, Object> metadata = doc.textSegment().metadata().toMap();
            for (String key : List.of("url", "source")) {
                if (!(metadata.get(key) instanceof String link)) continue;
                String source = RagEvidenceAttributionService.sanitizePublicUrl(link);
                if (source != null) declaredSources.add(source);
            }
        }
        return citations.stream().filter(citation -> "WEB".equals(citation.kind()) && declaredSources.contains(citation.source()))
                .map(citation -> publicUri(citation.source())).filter(java.util.Objects::nonNull)
                .map(URI::getHost).distinct().limit(4).toList();
    }

    private Future<Direction> submit(String query, String host, String direction, TimeBudget deadline) {
        var parent = TraceStore.context();
        var child = new ConcurrentHashMap<String, Object>();
        child.put(SelfAskSearchBudget.REQUEST_TRACE_KEY, SelfAskSearchBudget.current());
        child.put("web.boundedRoute", true);
        try {
            TraceStore.installContext(child);
            return executor.submitCancellable(() -> search(query, host, direction, deadline), null);
        } catch (RejectedExecutionException busy) {
            return null;
        } finally {
            TraceStore.installContext(parent);
        }
    }

    private Direction search(String query, String host, String direction, TimeBudget deadline) {
        if (deadline.expired() || Thread.currentThread().isInterrupted()) return new Direction(Outcome.DEADLINE);
        var previous = TimeBudgetContext.scopedBudget();
        try {
            TimeBudgetContext.set(deadline);
            BraveSearchResult result = brave.searchWithMeta(query, RESULTS_PER_DIRECTION);
            if (result == null || result.status() != BraveSearchResult.Status.OK) {
                return new Direction(deadline.expired() ? Outcome.DEADLINE : Outcome.UNAVAILABLE);
            }
            List<Content> docs = result.snippets() == null ? List.of() : result.snippets().stream()
                    .map(snippet -> asContent(snippet, host, direction)).filter(java.util.Objects::nonNull)
                    .limit(RESULTS_PER_DIRECTION).toList();
            return new Direction(docs.isEmpty() ? Outcome.EMPTY : Outcome.FOUND, docs);
        } finally {
            if (previous == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previous);
        }
    }

    private static Direction await(Future<Direction> future, TimeBudget deadline) {
        if (future == null) return new Direction(Outcome.UNAVAILABLE);
        try {
            return future.get(deadline.remainingMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return new Direction(Outcome.DEADLINE);
        } catch (TimeoutException expired) {
            return new Direction(Outcome.DEADLINE);
        } catch (ExecutionException failure) {
            return new Direction(Outcome.UNAVAILABLE);
        }
    }

    static Content asContent(String raw, String host) {
        return asContent(raw, host, "SUPPORT");
    }

    static Content asContent(String raw, String host, String direction) {
        if (raw == null) return null;
        int locator = raw.lastIndexOf("\nURL: ");
        if (locator < 0) return null;
        URI link = publicUri(raw.substring(locator + 6).strip());
        if (link == null || !host.equalsIgnoreCase(link.getHost())
                || link.getRawQuery() != null || link.getRawFragment() != null) return null;
        String text = raw.substring(0, locator).strip();
        if (text.length() < 40) return null;
        String url = link.toASCIIString();
        String normDir = "REFUTE".equalsIgnoreCase(direction) ? "REFUTE" : "SUPPORT";
        return new RelationPassage(TextSegment.from(text.substring(0, Math.min(text.length(), 700)),
                Metadata.from(Map.of(
                        "url", url,
                        "source", url,
                        "provider", "brave",
                        "relation_graph", "true",
                        "relation_direction", normDir,
                        "graphPath", "relation_graph:" + normDir.toLowerCase(Locale.ROOT),
                        "retrieval_source", "relation_graph"))), PassageStage.RETRIEVED, normDir);
    }

    public static Content citableRelationCopy(Content original, TextSegment segment) {
        if (original instanceof RelationPassage passage && passage.stage == PassageStage.RETRIEVED
                && passage.matches(segment)) {
            return new RelationPassage(segment, PassageStage.CITABLE, passage.direction);
        }
        return Content.from(segment);
    }

    public static Content retainedRelationCopy(Content original, TextSegment segment) {
        if (original instanceof RelationPassage passage && passage.stage != PassageStage.RETRIEVED
                && passage.matches(segment)) {
            return new RelationPassage(segment, PassageStage.RETAINED, passage.direction);
        }
        return Content.from(segment);
    }

    public static boolean isRetainedRelationPassage(Content document) {
        return document instanceof RelationPassage passage && passage.stage == PassageStage.RETAINED;
    }

    private enum PassageStage { RETRIEVED, CITABLE, RETAINED }

    // The verified origin travels in process. Only current retrieval exposes graph execution metadata.
    private static final class RelationPassage extends DefaultContent {
        private final PassageStage stage;
        private final String direction;
        private final String url;

        private RelationPassage(TextSegment segment, PassageStage stage, String direction) {
            super(segment);
            this.stage = stage;
            this.direction = direction;
            this.url = segment.metadata().getString("url");
        }

        private boolean matches(TextSegment segment) {
            return url.equals(segment.metadata().getString("url")) && textSegment().text().equals(segment.text());
        }
    }

    @SafeVarargs
    static List<Content> merge(List<Content> originals, List<Content>... branches) {
        var seen = new HashSet<String>();
        record PassageText(String text, boolean refute) {}
        var texts = new HashSet<PassageText>();
        var merged = new ArrayList<>(originals);
        for (Content doc : originals) {
            String baseLocator = contentIdentity(doc);
            seen.add(baseLocator + (isRefuteDirection(doc) ? "#REFUTE" : "#BASE"));
            texts.add(new PassageText(doc.textSegment().text().strip(), isRefuteDirection(doc)));
        }
        for (List<Content> branch : branches) {
            for (Content doc : branch) {
                String locator = contentIdentity(doc);
                String slotKey = locator + (isRefuteDirection(doc) ? "#REFUTE" : "#BASE");
                var text = new PassageText(doc.textSegment().text().strip(), isRefuteDirection(doc));
                if (!locator.isEmpty() && !seen.contains(slotKey) && !texts.contains(text)) {
                    seen.add(slotKey);
                    texts.add(text);
                    merged.add(doc);
                }
            }
        }
        return merged.size() == originals.size() ? originals : List.copyOf(merged);
    }

    private static boolean isRefuteDirection(Content doc) {
        if (doc == null || doc.textSegment() == null || doc.textSegment().metadata() == null) {
            return false;
        }
        Object dir = doc.textSegment().metadata().toMap().get("relation_direction");
        return dir != null && "REFUTE".equalsIgnoreCase(String.valueOf(dir).strip());
    }

    public static boolean validSearchOutcome(Object value) {
        return value instanceof String label && Arrays.stream(Outcome.values()).anyMatch(outcome -> outcome.name().equals(label));
    }

    private static String contentIdentity(Content doc) {
        var metadata = doc.textSegment().metadata();
        for (String key : List.of("url", "source")) {
            if (!metadata.containsKey(key)) continue;
            URI uri = publicUri(String.valueOf(metadata.toMap().get(key)));
            if (uri != null) return identity(uri);
        }
        return "";
    }

    private static URI publicUri(String locator) {
        if (locator == null || locator.length() > 1_024) return null;
        try {
            URI uri = URI.create(locator).normalize();
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getHost() != null
                    && uri.getUserInfo() == null && uri.getPort() == -1
                    && RagEvidenceAttributionService.sanitizePublicUrl("https://" + uri.getHost()) != null ? uri : null;
        } catch (IllegalArgumentException malformed) {
            return null;
        }
    }

    private static String identity(URI uri) {
        return "https://" + uri.getHost().toLowerCase(Locale.ROOT) + uri.getRawPath().replaceFirst("/+$", "");
    }
}
