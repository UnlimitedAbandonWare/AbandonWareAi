package com.example.lms.service.rag;

import ai.abandonware.nova.orch.ecosystem.EcosystemBufferPool;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.search.probe.EvidenceSignals;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import org.apache.lucene.analysis.en.EnglishAnalyzer;
import java.text.Normalizer;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;

/** Existing local BFS limit plus the request-owned query / actual HTTP envelope. */
public final class SelfAskSearchBudget {
    public static final String REQUEST_TRACE_KEY = "selfask.requestBudget.internal";
    private static final Set<String> COVERAGE_CUES = Set.of(
            "what", "who", "when", "why", "how", "which", "between", "relationship", "compare", "versus",
            "evidence", "source", "sources", "official", "recent", "current", "latest", "today",
            "관계", "구분", "근거", "출처", "공식");
    private static final Set<String> DEFINITION_CUES = Set.of(
            "define", "definition", "meaning", "explain", "describe", "principle", "concept", "works",
            "mechanism", "work", "does", "do", "are", "작동", "동작", "작동원리", "동작원리",
            "개념", "정의", "뜻", "의미", "원리", "뭐야", "뭐냐", "뭔가요", "무엇", "쉽게", "간단히",
            "설명", "설명해", "설명해줘", "설명해주세요", "알려줘", "알려주세요");
    private final AtomicInteger left;
    private final ExecutionMode requested;
    private final Set<String> queryHashes = new HashSet<>();
    private final Set<String> expansionHashes = new HashSet<>();
    private String nativeBaseHash;
    private boolean expansionObserved;
    private boolean basePrefetchFallback;
    private final Map<String, String> queryAliases = new HashMap<>();
    private int httpAttempts;
    private boolean expansionAllowed;
    private String reason = "base-retrieval";
    private EcosystemBufferPool recirculationBuffer;

    SelfAskSearchBudget(int max) { left = new AtomicInteger(Math.max(0, max)); requested = null; }
    private SelfAskSearchBudget(ExecutionMode mode) { left = new AtomicInteger(0); requested = mode; }
    boolean tryConsume() { return left.getAndUpdate(n -> Math.max(0, n - 1)) > 0; }
    int remaining() { return Math.max(0, left.get()); }

    public static SelfAskSearchBudget beginRequest(ExecutionMode mode) {
        var budget = new SelfAskSearchBudget(mode == null ? ExecutionMode.AUTO : mode);
        restore(budget);
        return budget;
    }
    public static SelfAskSearchBudget current() { return from(TraceStore.context()); }
    private static SelfAskSearchBudget from(Map<String, Object> context) {
        Object value = context == null ? null : context.get(REQUEST_TRACE_KEY);
        return value instanceof SelfAskSearchBudget budget && budget.requested != null ? budget : null;
    }
    public static void restore(SelfAskSearchBudget budget) {
        TraceStore.putInternal(REQUEST_TRACE_KEY, budget);
        budget.publish(TraceStore.context());
    }
    public ExecutionMode requested() { return requested; }
    public synchronized boolean expansionAllowed() { return expansionAllowed; }

    public synchronized EcosystemBufferPool recirculationBuffer(EcosystemBufferPool policy) {
        if (recirculationBuffer == null) recirculationBuffer = policy.newRequestBuffer();
        return recirculationBuffer;
    }

    public synchronized boolean allowExpansion(String cause) {
        if (requested == ExecutionMode.STRIKE) { reason = "user-strike"; return false; }
        if (!expansionAllowed) {
            expansionAllowed = true;
            reason = "user-self-ask".equals(cause) ? cause : "evidence-gap";
        }
        publish(TraceStore.context());
        return true;
    }
    public synchronized void skip(String cause) {
        if (!expansionAllowed) reason = switch (cause) {
            case "user-strike", "safety-gate", "search-off", "deadline-or-cancel",
                 "evidence-sufficient", "simple-query", "global-disabled", "cheap-search-mode",
                 "jev-none", "casual-or-self-contained" -> cause;
            default -> "safety-gate";
        };
        publish(TraceStore.context());
    }
    public boolean tryQuery(String query) { return admitQuery(query, TraceStore.context()); }

    /** A reserved logical query can still be dispatched after all query slots are filled. */
    public synchronized boolean hasNativeLookupRoom(String query) {
        return httpAttempts < 6 && (requested == ExecutionMode.STRIKE || hasDistinctExpansionRoom()
                || (query != null && !query.isBlank() && queryHashes.contains(logicalQueryHash(query))));
    }

    public synchronized boolean isReservedExpansion(String query) {
        return query != null && !query.isBlank() && expansionHashes.contains(logicalQueryHash(query));
    }

    public synchronized boolean isSoleBaseQuery(String query) {
        return query != null && !query.isBlank() && expansionHashes.isEmpty()
                && queryHashes.size() == 1 && queryHashes.contains(logicalQueryHash(query));
    }

    private String logicalQueryHash(String query) {
        String hash = queryHash(query);
        return queryAliases.getOrDefault(hash, hash);
    }

    public synchronized boolean hasDistinctExpansionRoom() {
        return requested != null && requested != ExecutionMode.STRIKE && httpAttempts < 6 && queryHashes.size() < 3;
    }

    /** Reserve a new logical task without inventing a provider HTTP attempt. */
    public synchronized boolean tryDistinctExpansion(String original, String query) {
        if (!hasDistinctExpansionRoom() || original == null || query == null || query.isBlank()) return false;
        String hash = queryAliases.getOrDefault(queryHash(query), queryHash(query));
        if (hash.equals(queryHash(original)) || queryHashes.contains(hash)) return false;
        if (!allowExpansion("evidence-gap")) return false;
        if (nativeBaseHash == null) nativeBaseHash = logicalQueryHash(original);
        if (!admitQuery(query, TraceStore.context())) return false;
        expansionHashes.add(hash);
        return true;
    }

    /** Admit two new, independent directions together within the current question's envelope. */
    public synchronized boolean tryRelationPair(String support, String refute) {
        if (requested == null || requested == ExecutionMode.STRIKE || httpAttempts > 4 || queryHashes.size() > 1
                || support == null || support.isBlank() || refute == null || refute.isBlank()) {
            return false;
        }
        String first = queryAliases.getOrDefault(queryHash(support), queryHash(support));
        String second = queryAliases.getOrDefault(queryHash(refute), queryHash(refute));
        if (first.equals(second) || queryHashes.contains(first) || queryHashes.contains(second)) return false;
        expansionAllowed = true;
        if (!"user-self-ask".equals(reason)) reason = "evidence-gap";
        queryHashes.add(first);
        queryHashes.add(second);
        expansionHashes.add(first);
        expansionHashes.add(second);
        publish(TraceStore.context());
        return true;
    }
    private synchronized boolean admitQuery(String query, Map<String, Object> context) {
        if (query == null || query.isBlank()) return false;
        String hash = queryAliases.getOrDefault(queryHash(query), queryHash(query));
        if (queryHashes.contains(hash)) return true;
        int limit = expansionAllowed && requested != ExecutionMode.STRIKE ? 3 : 1;
        if (queryHashes.size() >= limit) return false;
        // Explicit branches can be planned before the first ordinary (base) lookup.
        if (queryHashes.size() > expansionHashes.size()) expansionHashes.add(hash);
        else if (nativeBaseHash == null) nativeBaseHash = hash;
        queryHashes.add(hash);
        publish(context);
        return true;
    }
    public static String queryHash(String query) {
        return SafeRedactor.hashValue(query.strip().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT));
    }
    /** Adapter normalization is a representation of one logical query, not an expansion. */
    public static boolean tryQueryAlias(String logical, String normalized) {
        var budget = current();
        if (budget == null) return true;
        synchronized (budget) {
            if (logical == null || normalized == null || normalized.isBlank()
                    || !budget.admitQuery(logical, TraceStore.context())) return false;
            String logicalHash = budget.queryAliases.getOrDefault(queryHash(logical), queryHash(logical));
            budget.queryAliases.putIfAbsent(queryHash(normalized), logicalHash);
            budget.queryAliases.putIfAbsent(
                    queryHash(KoreanQueryNormalizer.normalize(logical).normalized()), logicalHash);
            budget.queryAliases.putIfAbsent(
                    queryHash(KoreanQueryNormalizer.normalize(normalized).normalized()), logicalHash);
            return true;
        }
    }
    public static boolean tryReserveHttp(Map<String, Object> context, String query) {
        var budget = from(context);
        if (budget == null) return true; // Non-chat callers retain their existing contract.
        synchronized (budget) {
            if (Thread.currentThread().isInterrupted() || budget.httpAttempts >= 6 || !budget.admitQuery(query, context)) {
                budget.reason = Thread.currentThread().isInterrupted() ? "deadline-or-cancel" : "search-budget";
                budget.publish(context);
                return false;
            }
            budget.httpAttempts++;
            budget.observeLookup(query);
            budget.publish(context);
            return true;
        }
    }
    private void observeLookup(String query) {
        String hash = queryHash(query);
        expansionObserved |= expansionHashes.contains(queryAliases.getOrDefault(hash, hash));
    }

    /** Native search emits a completion event, not a provider HTTP reservation. */
    public synchronized void observeNativeLookup(String planned, String executedHash) {
        if (planned == null || planned.isBlank() || executedHash == null || executedHash.isBlank()) return;
        // The native tool may rewrite a task. Repeating the base query is not an expansion.
        String actual = queryAliases.getOrDefault(executedHash, executedHash);
        if (actual.equals(nativeBaseHash)
                || (queryHashes.contains(actual) && !expansionHashes.contains(actual))) return;
        observeLookup(planned);
        publish(TraceStore.context());
    }

    public synchronized void fallbackToMatchedPrefetch() {
        basePrefetchFallback = true;
        publish(TraceStore.context());
    }

    private synchronized void publish(Map<String, Object> context) {
        context.put("executionMode.requested", requested.name());
        context.put("executionMode.effective", requested == ExecutionMode.STRIKE ? "STRIKE"
                : expansionObserved && !basePrefetchFallback ? "SELF_ASK" : "AUTO");
        context.put("executionMode.reason", basePrefetchFallback ? "hybrid-failed-prefetch" : reason);
        context.put("executionMode.queryCount", queryHashes.size());
        context.put("executionMode.httpAttempts", httpAttempts);
        context.put("executionMode.expanded", expansionObserved);
        context.put("executionMode.expansionAllowed", expansionAllowed);
    }

    /** Relation intent and existing citation/conflict signals, never input length alone. */
    public static boolean needsExpansion(String query, List<Content> evidence) {
        return needsExpansion(query, evidence, null);
    }

    public static boolean needsExpansion(String query, List<Content> evidence,
            java.util.function.ToDoubleBiFunction<String, String> localConflictScore) {
        var intent = QueryIntentSignals.analyze(query);
        String text = intent.normalizedQuery().toLowerCase(Locale.ROOT);
        boolean relation = intent.comparisonCue()
                || text.matches("(?s).*(관계|역할|구분|relationship).*");
        boolean factual = relation || intent.hasRecencyCue()
                || text.matches("(?s).*(근거|출처|공식|누가|누구|언제|왜|evidence|source|official|\\bwho\\b|\\bwhen\\b|\\bwhy\\b).*");
        boolean definition = !factual && intent.hasTimelessDefinitionCue()
                && !SearchDecisionService.isExplicitAutoSearchOptOut(query)
                && !SearchDecisionService.isSelfContainedPublicTask(query);
        if (!factual && !definition) return false;
        var queryTerms = coverageTerms(text);
        if (definition) {
            // A shared request to explain something is not evidence about the subject.
            queryTerms.removeAll(DEFINITION_CUES);
            if (queryTerms.isEmpty()) return false;
        }
        if (evidence == null || evidence.isEmpty()) return true;
        if (queryTerms.isEmpty()) return true;
        var coveredTerms = new HashSet<String>();
        var relevant = new ArrayList<Content>();
        for (Content item : evidence) {
            if (item == null || item.textSegment() == null || EvidenceSignals.strongCitationKey(item).isBlank()) continue;
            var matches = coverageTerms(item.textSegment().text());
            matches.retainAll(queryTerms);
            if (!matches.isEmpty()) {
                relevant.add(item);
                coveredTerms.addAll(matches);
            }
        }
        if (coveredTerms.size() < Math.min(relation ? 2 : 1, queryTerms.size())) return true;
        var signals = EvidenceSignals.computeLane("direct", relevant, null, null, 0);
        boolean supported = signals.distinctCitationCount() >= (relation ? 2 : 1)
                && signals.strongCitationRate() >= 0.5d && signals.confidence() >= 0.5d;
        return !supported || (localConflictScore != null && hasSourceConflict(relevant, queryTerms, localConflictScore));
    }

    private record ConflictPassage(String citation, String text, Set<String> matchedTerms) {}

    private static boolean hasSourceConflict(List<Content> evidence, Set<String> queryTerms,
            java.util.function.ToDoubleBiFunction<String, String> localScore) {
        var passages = evidence.stream().limit(8).map(item -> conflictPassage(item, queryTerms)).toList();
        int compared = 0;
        boolean conflict = false;
        for (int i = 0; i < passages.size() && !conflict; i++) {
            var left = passages.get(i);
            for (int j = i + 1; j < passages.size(); j++) {
                var right = passages.get(j);
                if (left.citation().equals(right.citation())
                        || java.util.Collections.disjoint(left.matchedTerms(), right.matchedTerms())) continue;
                compared++;
                if (localScore.applyAsDouble(left.text(), right.text()) >= 0.60d) {
                    conflict = true;
                    break;
                }
            }
        }
        com.example.lms.search.TraceStore.put("selfAsk.conflict.comparedPairs", compared);
        com.example.lms.search.TraceStore.put("selfAsk.conflict.possible", conflict);
        return conflict;
    }

    private static ConflictPassage conflictPassage(Content item, Set<String> queryTerms) {
        String text = item.textSegment().text();
        // Compare a relevant bounded passage, so boilerplate cannot dominate the score.
        if (text.length() > 4_096) text = text.substring(0, 4_096);
        String selected = "";
        Set<String> selectedTerms = Set.of();
        for (String sentence : text.split("(?<=[.!?;])\\s+|\\R+")) {
            String bounded = sentence.substring(0, Math.min(480, sentence.length())).strip();
            var matched = coverageTerms(bounded);
            matched.retainAll(queryTerms);
            if (matched.size() > selectedTerms.size()) {
                selected = bounded;
                selectedTerms = matched;
            }
        }
        return new ConflictPassage(EvidenceSignals.strongCitationKey(item), selected, selectedTerms);
    }

    private static Set<String> coverageTerms(String text) {
        var terms = new HashSet<String>();
        String normalized = Normalizer.normalize(text, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT)
                .replaceAll("https?://\\S+", " ");
        for (String token : normalized.split("[^\\p{L}\\p{N}_-]+")) {
            String term = FollowUpTopicCarryoverHelper.stripTrailingParticles(token);
            if (term.length() >= 2 && !COVERAGE_CUES.contains(term)
                    && !EnglishAnalyzer.getDefaultStopSet().contains(term)) {
                terms.add(term);
            }
        }
        return terms;
    }
}
