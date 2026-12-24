package com.example.lms.service.chat;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.search.TraceStore;
import org.springframework.http.codec.ServerSentEvent;
import reactor.core.Disposable;
import reactor.core.publisher.Sinks;

import java.util.Objects;

/**
 * Opaque identity and cancellation/commit boundary for one chat execution.
 * The raw run identifier is intentionally not exposed outside the registry.
 */
public final class ChatRunExecutionContext {

    private static final ThreadLocal<Binding> CURRENT = new ThreadLocal<>();

    private final ChatRunRegistry registry;
    private final Long sessionId;
    private final String runId;
    private final Object commitLease;

    private record ChatOAuthPolicy(String ownerHash, String requestedRoute) {}
    private volatile ChatOAuthPolicy chatOAuthPolicy;
    private volatile boolean strictCitationsRequired;
    private volatile java.util.function.Consumer<String> codexSearchProgress;
    private volatile String codexWebSearchControl = "auto";
    private final java.util.concurrent.atomic.AtomicInteger oauthTransports = new java.util.concurrent.atomic.AtomicInteger();
    private final java.util.concurrent.atomic.AtomicInteger oauthResponses = new java.util.concurrent.atomic.AtomicInteger();
    private final java.util.concurrent.atomic.AtomicInteger rejectedTransports = new java.util.concurrent.atomic.AtomicInteger();
    private final java.util.concurrent.ConcurrentMap<String, Integer> oauthStageCounts = new java.util.concurrent.ConcurrentHashMap<>();
    private volatile Integer firstDraftRenderedEvidenceCount;

    /** Installed at the public chat ingress before search preparation. */
    public synchronized void requireChatOAuth(String ownerHash, String requestedRoute) {
        var policy = new ChatOAuthPolicy(ownerHash, requestedRoute);
        if (chatOAuthPolicy != null && !chatOAuthPolicy.equals(policy))
            throw new IllegalStateException("chat_oauth_policy_already_bound");
        chatOAuthPolicy = policy;
    }

    public static boolean requiresChatOAuth() {
        var run = current();
        return run != null && run.chatOAuthPolicy != null;
    }

    public static void requireStrictCitations() {
        var run = current();
        if (run != null) run.strictCitationsRequired = true;
    }

    public static boolean requiresStrictCitations() {
        var run = current();
        return run != null && run.strictCitationsRequired;
    }

    public static String chatOAuthOwnerHash() {
        var run = current();
        return run == null || run.chatOAuthPolicy == null ? null : run.chatOAuthPolicy.ownerHash();
    }

    /** Capture before reactive dispatch. A run without a verified owner cannot share a chat cache. */
    public static String webCachePartition() {
        var run = current();
        if (run == null) {
            Binding binding = CURRENT.get();
            return binding == null ? "" : binding.taskPartition;
        }
        var owner = chatOAuthOwnerHash();
        var principal = owner != null && owner.matches("[a-f0-9]{64}") ? "owner:" + owner : "run:" + run.runId;
        return org.apache.commons.codec.digest.DigestUtils.sha256Hex(principal + "\n" + run.sessionId);
    }

    public static String chatOAuthRequestedRoute() {
        var run = current();
        return run == null || run.chatOAuthPolicy == null ? null : run.chatOAuthPolicy.requestedRoute();
    }

    public void setCodexWebSearchControl(String control) {
        codexWebSearchControl = Objects.requireNonNull(control);
    }

    public String codexWebSearchControl() {
        return codexWebSearchControl;
    }

    /** Installed by the chat ingress when this turn is eligible for Codex search. */
    public void allowCodexSearch(java.util.function.Consumer<String> progress) {
        codexSearchProgress = Objects.requireNonNull(progress);
    }

    public boolean codexSearchAllowed() {
        return chatOAuthPolicy != null && codexSearchProgress != null
                && !"off".equals(codexWebSearchControl) && permitsEmission();
    }

    public boolean claimCodexSearch() {
        return codexSearchAllowed() && registry.claimCodexSearch(this);
    }

    public void reportCodexSearch(String code) {
        var progress = codexSearchProgress;
        if (progress != null && permitsEmission()) progress.accept(code);
    }

    public static void rejectNonOAuthInference() {
        if (!requiresChatOAuth()) return;
        current().rejectedTransports.incrementAndGet();
        throw com.example.lms.llm.ChatGptOAuthRegistration.unavailable("chat_oauth_only_transport_rejected");
    }

    /** Capture the exact run on the caller before the HTTP exchange moves onto Reactor threads. */
    public static OAuthTransportObservation observeOAuthTransport() {
        if (!requiresChatOAuth()) return null;
        String stage = PROVIDER_TEXT_STAGE.get();
        String purpose = switch (stage == null ? "" : stage) {
            case "chat_draft" -> "draft";
            case "claim_judgment", "claim_judgment_api", "claim_judgment_judge", "fact_verification",
                 "fact_verifier_api", "fact_verifier_judge", "fact_status_classifier_api",
                 "fact_status_classifier_judge", "claim_verifier", "semantic_judge", "citation_judge" -> "verification";
            case "query_transform", "query_rewrite", "query_transformer", "query_rewriting" -> "query";
            case "memory_compress", "context_compress", "context_compression", "session_summary",
                 "answer_understanding" -> "context";
            case "final_repair", "answer_repair", "corrective_repair", "verification_repair" -> "repair";
            case "answer_expansion" -> "expansion";
            default -> "other";
        };
        Object evidenceCount = "draft".equals(purpose) ? TraceStore.get("prompt.searchEvidenceRenderedCount") : null;
        return new OAuthTransportObservation(current(), purpose,
                evidenceCount instanceof Integer count && count >= 0 ? count : null);
    }

    public record OAuthTransportObservation(ChatRunExecutionContext run, String purpose, Integer renderedEvidenceCount) {
        public int started() {
            int sequence = run.oauthTransports.incrementAndGet();
            int stageCount = run.oauthStageCounts.merge(purpose, 1, Integer::sum);
            if ("draft".equals(purpose) && stageCount == 1) {
                run.firstDraftRenderedEvidenceCount = renderedEvidenceCount;
            }
            return sequence;
        }

        public void responseReceived() { run.oauthResponses.incrementAndGet(); }
    }

    public java.util.Map<String, Object> chatOAuthTrace() {
        if (chatOAuthPolicy == null) return java.util.Map.of();
        var facts = new java.util.LinkedHashMap<String, Object>();
        facts.put("chat.llm.authOnly", true);
        facts.put("chat.llm.oauthTransports", oauthTransports.get());
        facts.put("chat.llm.oauthResponses", oauthResponses.get());
        facts.put("chat.llm.rejectedTransports", rejectedTransports.get());
        oauthStageCounts.forEach((name, count) -> facts.put("chat.llm.oauth." + name, count));
        Integer draftEvidence = firstDraftRenderedEvidenceCount;
        if (draftEvidence != null) facts.put("prompt.answer.searchEvidenceRenderedCount", draftEvidence);
        return facts;
    }

    private java.util.function.Consumer<ChatStreamEvent.StatusSignal> ragObserver;
    private volatile java.util.function.Consumer<ChatStreamEvent.ExecutionEventSignal> executionEventObserver;
    private final java.util.Set<String> emittedRagStageCodes = java.util.concurrent.ConcurrentHashMap.newKeySet();
    private static final java.util.Set<String> DEDUPED_RAG_STAGE_CODES = java.util.Set.of(
            "source_search_started", "search_expansion_started");

    public void observeRagStages(java.util.function.Consumer<ChatStreamEvent.StatusSignal> observer) {
        ragObserver = Objects.requireNonNull(observer);
    }

    public void observeExecutionEvents(java.util.function.Consumer<ChatStreamEvent.ExecutionEventSignal> observer) {
        executionEventObserver = Objects.requireNonNull(observer);
    }

    public boolean claimRagStageOnce(String stageCode) {
        return claimRagStageOnce(stageCode, "default");
    }

    public boolean claimRagStageOnce(String stageCode, String lane) {
        if (stageCode == null || stageCode.isBlank()) {
            return false;
        }
        String normLane = (lane == null || lane.isBlank()) ? "default" : lane.strip();
        return emittedRagStageCodes.add(stageCode + "|" + normLane);
    }

    public boolean hasObservedSourceSearchStart() {
        return emittedRagStageCodes.stream().anyMatch(stage -> stage.startsWith("source_search_started|"));
    }

    private static String inferRagStageLane(String code, String message) {
        if ("search_expansion_started".equals(code)) {
            return (message == null || message.isBlank()) ? "expansion" : message.strip();
        }
        if (message != null && !message.isBlank() && !"source search started".equalsIgnoreCase(message.strip())) {
            String lower = message.strip().toLowerCase(java.util.Locale.ROOT);
            if (lower.contains("vector")) return "vector";
            if (lower.contains("graph")) return "graph";
            if (lower.contains("web")) return "web";
        }
        try {
            return StackWalker.getInstance().walk(frames -> frames
                    .limit(8)
                    .map(StackWalker.StackFrame::getClassName)
                    .filter(cn -> !cn.endsWith("ChatRunExecutionContext"))
                    .map(cn -> {
                        if (cn.endsWith("ChatVectorRetrievalStep")) return "vector";
                        if (cn.endsWith("ChatInitialEvidencePipeline") || cn.endsWith("ChatWebRetrievalStep")) return "initial_web_or_rag";
                        if (cn.endsWith("ChatRelationEvidenceStep")) return "graph";
                        int dot = cn.lastIndexOf('.');
                        return dot >= 0 ? cn.substring(dot + 1) : cn;
                    })
                    .findFirst()
                    .orElse("default"));
        } catch (Throwable ignore) {
            return "default";
        }
    }

    public static void reportRagStage(String code, String message) {
        reportRagStage(code, inferRagStageLane(code, message), message);
    }

    public static void reportRagStage(String code, String lane, String message) {
        var run = current();
        if (run != null && run.ragObserver != null && run.permitsEmission()) {
            if (code != null && DEDUPED_RAG_STAGE_CODES.contains(code) && !run.claimRagStageOnce(code, lane)) {
                try {
                    com.example.lms.search.TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
                } catch (Throwable ignore) {
                    // Fail-soft if TraceStore is unbound on background status callback.
                }
                return;
            }
            run.ragObserver.accept(ChatStreamEvent.StatusSignal.of("rag_inspector", code, message, null, null, false));
        }
    }

    public void reportExecution(ChatStreamEvent.ExecutionEventSignal signal) {
        if (signal == null || !permitsEmission() || isCancellationRequested()) {
            return;
        }
        var observer = executionEventObserver;
        if (observer != null) {
            observer.accept(signal);
        } else {
            registry.recordExecutionEventOnly(this, signal, false);
        }
    }

    public static void reportExecutionEvent(ChatStreamEvent.ExecutionEventSignal signal) {
        var run = current();
        if (run != null) {
            run.reportExecution(signal);
        }
    }

    public java.util.List<java.util.Map<String, Object>> executionEventsTrace() {
        return registry.executionEventsTrace(this);
    }

    public ChatRunRegistry.ExecutionLedgerSnapshot executionLedgerSnapshot() {
        return registry.executionLedgerSnapshot(this);
    }

    public String taskIdHash() {
        return registry.taskIdHash(this);
    }

    public ServerSentEvent<ChatStreamEvent> stampStreamFrame(ServerSentEvent<ChatStreamEvent> frame, boolean allowCommitting) {
        return registry.stampStreamFrame(this, frame, allowCommitting);
    }

    /** Server-only Native delivery requirement; absent for ordinary chat runs. */
    private volatile boolean providerOriginalTextRequired;

    /** Requires optional presentation stages to preserve this exact run's provider text. */
    public void requireProviderOriginalText() {
        providerOriginalTextRequired = true;
    }

    /** Returns false outside a Native run; public request preferences cannot enable it. */
    public static boolean isProviderOriginalTextRequired() {
        var run = current();
        return run != null && run.providerOriginalTextRequired;
    }

    // Focus capacity belongs to actual model work, including cancellation drain.
    private volatile boolean retainWorkerCapacityUntilExit;

    public void retainWorkerCapacityUntilExit() {
        retainWorkerCapacityUntilExit = true;
    }

    public boolean workerCapacityRetainedUntilExit() {
        return retainWorkerCapacityUntilExit;
    }


    private volatile com.abandonware.ai.addons.budget.TimeBudget requestDeadline;
    private final com.abandonware.ai.addons.budget.TimeBudget totalExecutionDeadline;

    /** Explicit internal deadline for this question; ordinary accepted runs retain their contract. */
    public synchronized void installRequestDeadline(com.abandonware.ai.addons.budget.TimeBudget deadline) {
        Objects.requireNonNull(deadline, "deadline");
        if (requestDeadline != null && requestDeadline != deadline)
            throw new IllegalStateException("request_deadline_already_installed");
        requestDeadline = deadline;
    }

    public static com.abandonware.ai.addons.budget.TimeBudget requestDeadline() {
        var run = current();
        if (run == null) return null;
        var question = run.requestDeadline;
        var total = run.totalExecutionDeadline;
        return question == null ? total : total == null || question.remainingMillis() <= total.remainingMillis()
                ? question : total;
    }

    /** The optional admission root; absent unless the operator explicitly enables the total policy. */
    public static com.abandonware.ai.addons.budget.TimeBudget totalExecutionDeadline() {
        var run = current();
        return run == null ? null : run.totalExecutionDeadline;
    }

    /** Ordinary total-only runs retain long per-call waits; explicit Focus/stage limits stay bounded. */
    public static boolean hasTotalExecutionDeadlineOnly() {
        var run = current();
        return run != null && run.totalExecutionDeadline != null && run.requestDeadline == null;
    }

    // Internal Focus capability on this exact run, never a public request field.
    private static final ThreadLocal<String> PROVIDER_TEXT_STAGE = new ThreadLocal<>();
    private volatile java.util.function.Consumer<String> foldTextConsumer;
    private volatile boolean foldStreamingAllowed;
    private final StringBuilder foldDeltas = new StringBuilder();
    private String foldPublished = "";
    private int foldDiagnosticStart = -1;
    private final long foldStartedNanos = System.nanoTime();
    private long foldFirstDeltaNanos, foldFirstUsefulNanos, foldFinalNanos;
    private final java.util.List<ProviderStreamObservation> foldProviderAttempts = new java.util.ArrayList<>();
    private int foldProviderAttemptCount;

    public void installFoldTextConsumer(java.util.function.Consumer<String> consumer) {
        if (foldTextConsumer != null) throw new IllegalStateException("focus_stream_already_installed");
        foldTextConsumer = Objects.requireNonNull(consumer);
    }
    public AutoCloseable permitFoldStreaming(boolean allowed) {
        boolean previous = foldStreamingAllowed;
        foldStreamingAllowed = allowed;
        return () -> foldStreamingAllowed = previous;
    }
    public static AutoCloseable bindProviderTextStage(String stage) {
        String previous = PROVIDER_TEXT_STAGE.get(); PROVIDER_TEXT_STAGE.set(stage);
        return () -> { if (previous == null) PROVIDER_TEXT_STAGE.remove(); else PROVIDER_TEXT_STAGE.set(previous); };
    }

    // Additive live token streaming state for public /api/chat/stream (isolated from Focus fold state).
    private static final java.util.regex.Pattern PUBLIC_CONTROL_PREFIX = java.util.regex.Pattern.compile(
            "(?iu)(?:^|\\r?\\n)\\s*(?:evidence_needed\\b|the\\s+answer\\s+body\\s+was\\b|\\[품질\\s*저하\\])");
    private static final java.util.regex.Pattern PUBLIC_BRACKET_OPENER = java.util.regex.Pattern.compile(
            "(?iu)^\\[(?:(?:V|W|D)\\d{1,4}\\s*:|(?:NO_EVIDENCE|TRACE|DIAG|DIAGNOSTIC|INTERNAL|DEBUG|VERIFIER|FACT_CHECK|CLAIM_CHECK)(?:\\s*:|\\]|\\s*$))");
    private static final java.util.regex.Pattern STREAM_BLOCKQUOTE_PREFIX =
            java.util.regex.Pattern.compile("^(?: {0,3}> ?)* {0,3}");
    private static final java.util.regex.Pattern PUBLIC_BRACKET_ANNOTATION = java.util.regex.Pattern.compile(
            "(?:\\[(?:V|W|D)\\d{1,4}\\s*:\\s*(?:[^\\[\\]\\r\\n]|\\[[^\\[\\]\\r\\n]{0,512}\\]){1,4000}\\]"
                    + "|\\[(?:NO_EVIDENCE|TRACE|DIAG|DIAGNOSTIC|INTERNAL|DEBUG|VERIFIER|FACT_CHECK|CLAIM_CHECK)"
                    + "(?:\\s*:\\s*(?:[^\\[\\]\\r\\n]|\\[[^\\[\\]\\r\\n]{0,512}\\]){0,4000})?\\])(?!\\()");
    private volatile java.util.function.Predicate<String> publicDeltaEmitter;
    private volatile boolean publicStreamingAllowed;
    private final StringBuilder publicRawDeltas = new StringBuilder();
    private String publicPublishedPrefix = "";
    private int publicDiagnosticStart = -1;
    private long publicFirstDeltaNanos, publicFirstEmittedNanos;
    private int publicEmittedChunkCount;
    private int publicActiveAttempt;

    public void installPublicStreamDeltaEmitter(java.util.function.Predicate<String> emitter) {
        if (publicDeltaEmitter != null) throw new IllegalStateException("public_stream_already_installed");
        publicDeltaEmitter = Objects.requireNonNull(emitter);
    }

    public void installPublicStreamDeltaConsumer(java.util.function.Consumer<String> consumer) {
        Objects.requireNonNull(consumer);
        installPublicStreamDeltaEmitter(delta -> {
            consumer.accept(delta);
            return true;
        });
    }

    public boolean publicStreamingRequested() { return publicDeltaEmitter != null; }

    public synchronized AutoCloseable permitPublicStreaming(boolean allowed) {
        boolean previous = publicStreamingAllowed;
        publicStreamingAllowed = allowed;
        if (allowed && publicPublishedPrefix.isEmpty()) {
            publicRawDeltas.setLength(0);
            publicDiagnosticStart = -1;
        }
        return () -> publicStreamingAllowed = previous;
    }

    public synchronized String publicPublishedPrefix() { return publicPublishedPrefix; }

    public synchronized boolean publicHasPublished() { return !publicPublishedPrefix.isEmpty(); }

    public synchronized java.util.Map<String, Object> publicStreamTimings() {
        var result = new java.util.LinkedHashMap<String, Object>();
        if (publicDeltaEmitter == null) return result;
        result.put("rag.stream.liveStreamed", publicEmittedChunkCount > 0);
        result.put("rag.stream.chunkCount", (long) publicEmittedChunkCount);
        if (publicFirstDeltaNanos != 0) {
            result.put("rag.stream.firstModelTokenMs", Math.max(0L, (publicFirstDeltaNanos - foldStartedNanos) / 1_000_000L));
        }
        if (publicFirstEmittedNanos != 0) {
            result.put("rag.stream.firstSseTokenSentMs", Math.max(0L, (publicFirstEmittedNanos - foldStartedNanos) / 1_000_000L));
        }
        return result;
    }

    public static java.util.function.Consumer<String> providerTextConsumer() {
        var run = current();
        if (run == null || !"chat_draft".equals(PROVIDER_TEXT_STAGE.get())) return null;
        boolean foldActive = run.foldTextConsumer != null && run.foldStreamingAllowed;
        boolean publicActive = run.publicDeltaEmitter != null && run.publicStreamingAllowed;
        if (foldActive) return run::acceptFoldDelta;
        if (publicActive) return delta -> run.acceptPublicDelta(null, delta);
        return null;
    }
    /** Captured before async transport; identity is the exact run, never thread-local MDC on callbacks. */
    public static ProviderStreamObservation providerStreamObservation() {
        if (providerTextConsumer() == null) return null;
        var run = current();
        synchronized (run) {
            var observation = new ProviderStreamObservation(run, ++run.foldProviderAttemptCount);
            if (run.foldProviderAttempts.size() < 8) run.foldProviderAttempts.add(observation);
            return observation;
        }
    }
    public static final class ProviderStreamObservation {
        private final ChatRunExecutionContext run;
        private final int attempt;
        private long firstDelta, firstPublicPrefix, completeEventReceived;
        private ProviderStreamObservation(ChatRunExecutionContext run, int attempt) { this.run = run; this.attempt = attempt; }
        public void accept(String delta) {
            if (run.foldTextConsumer != null && run.foldStreamingAllowed) {
                run.acceptFoldDelta(this, delta);
            } else if (run.publicDeltaEmitter != null && run.publicStreamingAllowed) {
                run.acceptPublicDelta(this, delta);
            }
        }
        /** A validated SSE completion received locally, not remote generation or UI completion. */
        public void completeEventReceived() {
            synchronized (run) { if (completeEventReceived == 0) completeEventReceived = System.nanoTime(); }
        }
        private java.util.Map<String,Object> snapshot() {
            var row = new java.util.LinkedHashMap<String,Object>();
            row.put("attempt", attempt);
            if (firstDelta != 0) row.put("firstDeltaNs", firstDelta - run.foldStartedNanos);
            if (firstPublicPrefix != 0) row.put("firstPublicPrefixNs", firstPublicPrefix - run.foldStartedNanos);
            if (completeEventReceived != 0) row.put("completeEventReceivedNs", completeEventReceived - run.foldStartedNanos);
            return java.util.Map.copyOf(row);
        }
    }
    private void acceptFoldDelta(String delta) { acceptFoldDelta(null, delta); }
    private synchronized void acceptFoldDelta(ProviderStreamObservation observation, String delta) {
        if (!permitsEmission()) throw new java.util.concurrent.CancellationException("focus_stream_cancelled");
        if (!foldStreamingAllowed || delta == null) return;
        if (observation != null && observation.firstDelta == 0) observation.firstDelta = System.nanoTime();
        if (foldFirstDeltaNanos == 0) foldFirstDeltaNanos = System.nanoTime();
        if (foldDeltas.isEmpty()) delta = delta.stripLeading();
        foldDeltas.append(delta);
        var sanitizer = new com.example.lms.service.postprocess.OutputSanitizer();
        int cut = sanitizer.streamingDiagnosticStart(foldDeltas.toString());
        if (cut >= 0) foldDiagnosticStart = foldDiagnosticStart < 0 ? cut : Math.min(cut, foldDiagnosticStart);
        String safe = sanitizer.streamingPrefix(foldDeltas.toString(), foldDiagnosticStart);
        if (safe.length() <= foldPublished.length()) return;
        if (!safe.startsWith(foldPublished)) throw new IllegalStateException("focus_stream_final_mismatch");
        foldTextConsumer.accept(safe);
        foldPublished = safe;
        if (observation != null && observation.firstPublicPrefix == 0) observation.firstPublicPrefix = System.nanoTime();
        if (foldFirstUsefulNanos == 0) foldFirstUsefulNanos = System.nanoTime();
    }

    private synchronized void acceptPublicDelta(ProviderStreamObservation observation, String delta) {
        if (!permitsEmission() || isCancellationRequested()) {
            throw new java.util.concurrent.CancellationException("public_stream_cancelled");
        }
        if (!publicStreamingAllowed || publicDeltaEmitter == null || delta == null || delta.isEmpty()) return;
        if (observation != null) {
            if (publicActiveAttempt == 0) {
                publicActiveAttempt = observation.attempt;
            } else if (observation.attempt != publicActiveAttempt) {
                if (publicPublishedPrefix.isEmpty()) {
                    publicRawDeltas.setLength(0);
                    publicDiagnosticStart = -1;
                    publicActiveAttempt = observation.attempt;
                } else {
                    return;
                }
            }
        }
        long now = System.nanoTime();
        if (observation != null && observation.firstDelta == 0) observation.firstDelta = now;
        if (publicFirstDeltaNanos == 0) publicFirstDeltaNanos = now;
        if (publicRawDeltas.isEmpty()) {
            delta = delta.stripLeading();
            if (delta.isEmpty()) return;
        }
        publicRawDeltas.append(delta);
        String visibleCandidate = stripLeadingClosedReasoningBlock(publicRawDeltas.toString());
        if (visibleCandidate == null) return;
        if (publicPublishedPrefix.isEmpty()) {
            visibleCandidate = visibleCandidate.stripLeading();
            if (visibleCandidate.isEmpty()) return;
        }
        var sanitizer = new com.example.lms.service.postprocess.OutputSanitizer();
        int cut = sanitizer.streamingDiagnosticStart(visibleCandidate);
        if (cut >= 0) {
            publicDiagnosticStart = publicDiagnosticStart < 0 ? cut : Math.min(cut, publicDiagnosticStart);
        }
        var controlMatcher = PUBLIC_CONTROL_PREFIX.matcher(visibleCandidate);
        if (controlMatcher.find()) {
            int ctrlStart = controlMatcher.start();
            publicDiagnosticStart = publicDiagnosticStart < 0 ? ctrlStart : Math.min(ctrlStart, publicDiagnosticStart);
        }
        int lookaheadHold = 32;
        int limit = publicDiagnosticStart >= 0
                ? Math.min(visibleCandidate.length(), publicDiagnosticStart)
                : Math.max(0, visibleCandidate.length() - lookaheadHold);
        String safe = visibleCandidate.substring(0, limit);
        int depth = 0;
        int outermostOpen = -1;
        for (int idx = 0; idx < safe.length(); idx++) {
            char ch = safe.charAt(idx);
            if (ch == '\\' && idx + 1 < safe.length()) {
                idx++;
                continue;
            }
            if (ch == '[') {
                if (depth == 0) outermostOpen = idx;
                depth++;
            } else if (ch == ']' && depth > 0) {
                depth--;
                if (depth == 0) outermostOpen = -1;
            }
        }
        if (depth > 0 && outermostOpen >= publicPublishedPrefix.length()) {
            String unclosedTail = safe.substring(outermostOpen);
            boolean singleLine = unclosedTail.indexOf('\n') < 0 && unclosedTail.indexOf('\r') < 0;
            if (singleLine && (unclosedTail.length() < 24 || PUBLIC_BRACKET_OPENER.matcher(unclosedTail).find())) {
                safe = safe.substring(0, outermostOpen);
            }
        }
        safe = PUBLIC_BRACKET_ANNOTATION.matcher(safe).replaceAll("");
        if (!safe.isEmpty() && Character.isHighSurrogate(safe.charAt(safe.length() - 1))) {
            safe = safe.substring(0, safe.length() - 1);
        }
        if (safe.length() <= publicPublishedPrefix.length() || !safe.startsWith(publicPublishedPrefix)) return;
        String newDelta = safe.substring(publicPublishedPrefix.length());
        if (newDelta.isEmpty()) return;
        if (!publicDeltaEmitter.test(newDelta)) return;
        publicPublishedPrefix = safe;
        publicEmittedChunkCount++;
        if (observation != null && observation.firstPublicPrefix == 0) observation.firstPublicPrefix = now;
        if (publicFirstEmittedNanos == 0) publicFirstEmittedNanos = now;
    }

    /** Holds back consecutive/embedded or unclosed reasoning tag blocks without leaking raw thoughts. */
    private static String stripLeadingClosedReasoningBlock(String text) {
        if (text == null || text.isEmpty()) return "";
        String current = text;
        while (true) {
            String trimmed = current.stripLeading();
            if (trimmed.isEmpty()) return "";
            String lower = trimmed.toLowerCase(java.util.Locale.ROOT);
            if (trimmed.startsWith("<") && trimmed.length() < 12
                    && ("<think>".startsWith(lower) || "<reasoning>".startsWith(lower))) {
                return null;
            }
            String closeTag = matchingReasoningCloseTag(lower, 0);
            if (closeTag == null) {
                break;
            }
            int closeIdx = lower.indexOf(closeTag);
            if (closeIdx < 0) {
                return null;
            }
            current = trimmed.substring(closeIdx + closeTag.length());
        }
        StringBuilder out = new StringBuilder(current.length());
        StringBuilder proseChunk = new StringBuilder();
        char openFenceChar = 0;
        int openFenceLen = 0;
        int pos = 0;
        int len = current.length();
        while (pos < len) {
            int lineEnd = pos;
            while (lineEnd < len && current.charAt(lineEnd) != '\n' && current.charAt(lineEnd) != '\r') {
                lineEnd++;
            }
            int nextPos = lineEnd;
            if (lineEnd < len) {
                nextPos = (current.charAt(lineEnd) == '\r' && lineEnd + 1 < len && current.charAt(lineEnd + 1) == '\n')
                        ? lineEnd + 2
                        : lineEnd + 1;
            }
            String line = current.substring(pos, lineEnd);
            String lineWithEnding = current.substring(pos, nextPos);
            var bq = STREAM_BLOCKQUOTE_PREFIX.matcher(line);
            String stripped = bq.find() ? line.substring(bq.end()) : line;
            if (openFenceChar != 0) {
                out.append(lineWithEnding);
                if (isStreamClosingFence(stripped, openFenceChar, openFenceLen)) {
                    openFenceChar = 0;
                    openFenceLen = 0;
                }
            } else {
                long opening = parseStreamOpeningFence(stripped);
                if (opening != 0) {
                    if (!proseChunk.isEmpty() && appendStrippedProse(out, proseChunk.toString())) {
                        return out.toString();
                    }
                    proseChunk.setLength(0);
                    out.append(lineWithEnding);
                    openFenceChar = (char) (opening >> 16);
                    openFenceLen = (int) (opening & 0xFFFF);
                } else {
                    proseChunk.append(lineWithEnding);
                }
            }
            pos = nextPos;
        }
        if (!proseChunk.isEmpty()) {
            appendStrippedProse(out, proseChunk.toString());
        }
        return out.toString();
    }

    /** Returns true if an unclosed reasoning tag or unfinished code span forced an early cut. */
    private static boolean appendStrippedProse(StringBuilder out, String chunk) {
        String lower = chunk.toLowerCase(java.util.Locale.ROOT);
        int len = chunk.length();
        int i = 0;
        while (i < len) {
            char ch = chunk.charAt(i);
            if (ch == '\\' && i + 1 < len) {
                out.append(ch).append(chunk.charAt(i + 1));
                i += 2;
                continue;
            }
            if (ch == '`') {
                int runEnd = i;
                while (runEnd < len && chunk.charAt(runEnd) == '`') {
                    runEnd++;
                }
                int runLen = runEnd - i;
                int closeStart = findInlineBacktickClose(chunk, runEnd, runLen);
                if (closeStart >= 0 && (runLen != 2 || !chunk.substring(runEnd, closeStart).isBlank())) {
                    out.append(chunk, i, closeStart + runLen);
                    i = closeStart + runLen;
                    continue;
                }
                if (closeStart < 0 && !hasBlankParagraphBreak(chunk, runEnd)
                        && (lower.indexOf("<think", runEnd) >= 0 || lower.indexOf("<reasoning", runEnd) >= 0)) {
                    return true;
                }
                out.append(chunk, i, runEnd);
                i = runEnd;
                continue;
            }
            if (ch == '<') {
                if (len - i < 12) {
                    String rem = lower.substring(i);
                    if ("<think>".startsWith(rem) || "<reasoning>".startsWith(rem)) {
                        return true;
                    }
                }
                String closeTag = matchingReasoningCloseTag(lower, i);
                if (closeTag != null) {
                    int closeIdx = lower.indexOf(closeTag, i);
                    if (closeIdx < 0) {
                        return true;
                    }
                    i = closeIdx + closeTag.length();
                    continue;
                }
            }
            out.append(ch);
            i++;
        }
        return false;
    }

    private static int blankLineAdvance(String text, int pos) {
        int len = text.length();
        int firstEnd;
        if (text.charAt(pos) == '\r') {
            firstEnd = (pos + 1 < len && text.charAt(pos + 1) == '\n') ? pos + 2 : pos + 1;
        } else if (text.charAt(pos) == '\n') {
            firstEnd = pos + 1;
        } else {
            return 0;
        }
        int cursor = firstEnd;
        while (cursor < len && (text.charAt(cursor) == ' ' || text.charAt(cursor) == '\t')) {
            cursor++;
        }
        if (cursor < len && (text.charAt(cursor) == '\n' || text.charAt(cursor) == '\r')) {
            return cursor - pos;
        }
        return 0;
    }

    private static boolean hasBlankParagraphBreak(String text, int from) {
        int len = text.length();
        for (int i = from; i < len; i++) {
            char c = text.charAt(i);
            if ((c == '\n' || c == '\r') && blankLineAdvance(text, i) > 0) {
                return true;
            }
        }
        return false;
    }

    private static int findInlineBacktickClose(String text, int from, int runLen) {
        int i = from;
        int len = text.length();
        while (i < len) {
            char c = text.charAt(i);
            if ((c == '\n' || c == '\r') && blankLineAdvance(text, i) > 0) {
                return -1;
            }
            if (c == '`') {
                int end = i;
                while (end < len && text.charAt(end) == '`') {
                    end++;
                }
                if (end - i == runLen) {
                    return i;
                }
                i = end;
            } else {
                i++;
            }
        }
        return -1;
    }

    private static long parseStreamOpeningFence(String stripped) {
        if (stripped.length() < 3) return 0L;
        char ch = stripped.charAt(0);
        if (ch != '`' && ch != '~') return 0L;
        int run = 0;
        while (run < stripped.length() && stripped.charAt(run) == ch) run++;
        if (run < 3 || (ch == '`' && stripped.indexOf('`', run) >= 0)) return 0L;
        return (((long) ch) << 16) | (run & 0xFFFFL);
    }

    private static boolean isStreamClosingFence(String stripped, char fenceChar, int minLen) {
        if (stripped.length() < minLen || stripped.charAt(0) != fenceChar) return false;
        int run = 0;
        while (run < stripped.length() && stripped.charAt(run) == fenceChar) run++;
        if (run < minLen) return false;
        for (int i = run; i < stripped.length(); i++) {
            if (!Character.isWhitespace(stripped.charAt(i))) return false;
        }
        return true;
    }

    private static String matchingReasoningCloseTag(String lower, int idx) {
        for (String tag : new String[] { "<think", "<reasoning" }) {
            if (lower.startsWith(tag, idx)) {
                int after = idx + tag.length();
                if (after >= lower.length() || lower.charAt(after) == '>'
                        || Character.isWhitespace(lower.charAt(after))) {
                    return "<think".equals(tag) ? "</think>" : "</reasoning>";
                }
            }
        }
        return null;
    }
    public synchronized boolean foldHasPublished() { return !foldPublished.isEmpty(); }
    public boolean foldStreamingRequested() { return foldTextConsumer != null; }
    public synchronized void requireFoldPrefix(String completed) {
        if (foldTextConsumer == null) return;
        if (!foldPublished.isEmpty() && (completed == null || !completed.stripLeading().startsWith(foldPublished)))
            throw new IllegalStateException("focus_stream_final_mismatch");
        if (foldFinalNanos == 0) foldFinalNanos = System.nanoTime();
    }
    public synchronized java.util.Map<String,Object> foldTimings() {
        var result = new java.util.LinkedHashMap<String,Object>();
        if (foldTextConsumer == null) return result;
        if (foldFirstDeltaNanos != 0) result.put("focus.stream.firstProviderDeltaMs", (foldFirstDeltaNanos-foldStartedNanos)/1_000_000L);
        if (foldFirstUsefulNanos != 0) result.put("focus.stream.firstUsefulPublishedMs", (foldFirstUsefulNanos-foldStartedNanos)/1_000_000L);
        if (foldFinalNanos != 0) result.put("focus.stream.finalValidatedMs", (foldFinalNanos-foldStartedNanos)/1_000_000L);
        result.put("focus.stream.publishedChars", foldPublished.length());
        if (!foldProviderAttempts.isEmpty()) {
            result.put("focus.stream.runHash", redactedRunIdentity());
            result.put("focus.stream.providerAttempts", foldProviderAttempts.stream().map(ProviderStreamObservation::snapshot).toList());
            result.put("focus.stream.providerAttemptsOmitted", foldProviderAttemptCount - foldProviderAttempts.size());
        }
        return result;
    }

    ChatRunExecutionContext(ChatRunRegistry registry, Long sessionId, String runId, Object commitLease) {
        this(registry, sessionId, runId, commitLease, null);
    }

    ChatRunExecutionContext(ChatRunRegistry registry, Long sessionId, String runId, Object commitLease,
            com.abandonware.ai.addons.budget.TimeBudget totalExecutionDeadline) {
        this.totalExecutionDeadline = totalExecutionDeadline;
        this.registry = Objects.requireNonNull(registry, "registry");
        this.sessionId = Objects.requireNonNull(sessionId, "sessionId");
        this.runId = Objects.requireNonNull(runId, "runId");
        this.commitLease = commitLease;
    }

    public boolean claimContextPreparation(String taskId, String version) {
        return registry.claimContextPreparation(this, taskId, version);
    }

    public boolean adoptContextPreparation(String taskId, String version) {
        return registry.adoptContextPreparation(this, taskId, version);
    }

    public boolean mayRunContextPreparation(String taskId, String version) {
        return registry.mayRunContextPreparation(this, taskId, version);
    }

    /** The optional child may dispatch only while its exact parent's cancel hook is installed. */
    public Runnable watchContextPreparationCancellation(String taskId, Runnable cancel) {
        java.util.function.LongConsumer observer = ignored -> cancel.run();
        if (!registry.registerCancellationObserver(this, taskId, observer)) return null;
        return () -> registry.removeCancellationObserver(this, taskId, observer);
    }

    public boolean isCancellationRequested() {
        return registry.isCancellationRequested(this);
    }

    /** Allows the committed answer's queued attachment capture to finish after normal stream completion. */
    public boolean permitsFinalizedAttachmentCapture(long assistantMessageId) {
        return registry.permitsFinalizedAttachmentCapture(this, assistantMessageId);
    }

    public com.example.lms.routing.RunRoutingSnapshot routingSnapshot() {
        return registry.routingSnapshot(this);
    }

    public java.util.Optional<com.example.lms.routing.RoutingInvocation> routingInvocation(com.example.lms.routing.RoutingProfile.Role role) {
        return registry.routingInvocation(this,role);
    }

    public boolean bindPersistedUserMessage(Long id) { return registry.bindPersistedUserMessage(this, id); }
    public Long persistedUserMessageId() { return registry.persistedUserMessageId(this); }
    public java.util.List<dev.langchain4j.rag.content.Content> priorWebEvidence(String verifiedOwnerHash) {
        return registry.priorWebEvidence(this, verifiedOwnerHash);
    }
    public ChatRunRegistry.PriorWebEvidence priorWebEvidenceSnapshot(String verifiedOwnerHash) {
        return registry.priorWebEvidenceSnapshot(this, verifiedOwnerHash);
    }
    public boolean rememberUnderstandingIntent(com.example.lms.service.understanding.UnderstandingCommitService.Intent intent) {
        return registry.rememberUnderstandingIntent(this, intent);
    }
    public java.util.Optional<com.example.lms.service.understanding.UnderstandingCommitService.Intent> understandingIntent() {
        return registry.understandingIntent(this);
    }

    /** Only short, nonblocking admission/observation callbacks may run under the run gate. */
    public boolean admitCall(Runnable onAdmitted) {
        return registry.admitCall(this, onAdmitted);
    }

    public void observeCancellation(String observationId, java.util.function.LongConsumer observer) {
        registry.observeCancellation(this, observationId, observer);
    }

    public String redactedRunIdentity() {
        return com.example.lms.trace.SafeRedactor.hashValue(runId);
    }

    public static void throwIfCancelled() {
        ChatRunExecutionContext run = current();
        if (Thread.currentThread().isInterrupted() || (run != null && run.isCancellationRequested())) {
            throw new java.util.concurrent.CancellationException("exact chat run cancelled");
        }
        var deadline = requestDeadline();
        if (deadline != null && deadline.cancelled())
            throw new java.util.concurrent.CancellationException("focus_request_cancelled");
        if (deadline != null && deadline.expired())
            throw new java.util.concurrent.CancellationException("focus_deadline_exhausted");
    }

    /** Accepted runs waive ingress deadlines; an explicitly installed question deadline still caps waits. */
    public static long capRequestWait(long configuredMillis) {
        throwIfCancelled();
        if (isAcceptedExecution() && requestDeadline() == null) {
            if (configuredMillis <= 0) throw new IllegalArgumentException("positive transport wait required");
            return configuredMillis;
        }
        var root = requestDeadline();
        var child = com.abandonware.ai.addons.budget.TimeBudgetContext.get();
        long remaining = root == null ? configuredMillis : root.capWaitMillis(configuredMillis);
        if (child != null) remaining = child.capWaitMillis(remaining);
        if (remaining <= 0) {
            throw new com.example.lms.llm.gateway.LlmGatewayException("request budget exhausted",
                    com.example.lms.llm.gateway.LlmFailureClass.TIMEOUT_SOFT, "request_budget_exhausted");
        }
        return remaining;
    }

    /** Scope must be opened on the blocking caller, never on a shared I/O event loop. */
    public static BlockingCall interruptibleCall(String transport) {
        throwIfCancelled();
        if (!isAcceptedExecution()) {
            var budget = com.abandonware.ai.addons.budget.TimeBudgetContext.get();
            if (budget != null && budget.expired()) {
                throw new com.example.lms.llm.gateway.LlmGatewayException("request budget exhausted",
                        com.example.lms.llm.gateway.LlmFailureClass.TIMEOUT_SOFT, "request_budget_exhausted");
            }
        }
        return new BlockingCall(current(), Thread.currentThread(), transport);
    }

    public static final class BlockingCall implements AutoCloseable {
        private final ChatRunExecutionContext run;
        private final String id = java.util.UUID.randomUUID().toString();
        private final java.util.function.LongConsumer observer;

        private BlockingCall(ChatRunExecutionContext run, Thread caller, String transport) {
            this.run = run;
            String kind = java.util.Set.of("jdk_http", "ollama_native", "ollama_embedding", "codex_cli").contains(transport)
                    ? transport : "http";
            observer = at -> {
                caller.interrupt();
                org.slf4j.LoggerFactory.getLogger("com.example.lms.llm.ModelRuntimeHealthTracker.requestProof")
                        .info("[LLM_TRANSPORT_CANCEL] runHash={} transport={} forwarding=caller_interrupt providerCompletion=not_observed",
                                run.redactedRunIdentity(), kind);
            };
            if (run != null && !run.registry.registerCancellationObserver(run, id, observer)) {
                throw new java.util.concurrent.CancellationException("exact run transport admission unavailable");
            }
            try { throwIfCancelled(); }
            catch (RuntimeException cancelled) { close(); throw cancelled; }
        }

        @Override public void close() {
            // Removal shares the cancellation gate; no callback can interrupt this thread after close returns.
            if (run != null) run.registry.removeCancellationObserver(run, id, observer);
        }
    }

    public boolean tryBeginCommit() {
        return registry.tryBeginCommit(this);
    }

    public boolean tryBeginTranscriptCommit() {
        return registry.tryBeginTranscriptCommit(this);
    }

    public boolean markGenerationSucceeded() {
        return registry.markGenerationSucceeded(this);
    }

    public boolean markPersisted() {
        return registry.markPersisted(this, null);
    }

    public boolean markPersisted(Long assistantMessageId, java.util.List<ChatStreamEvent.PlanStageSnapshot> planStages) {
        if (assistantMessageId == null || assistantMessageId <= 0L) return false;
        return registry.markPersisted(this, new ChatRunRegistry.PersistedAnswerReceipt(assistantMessageId, planStages));
    }

    public boolean claimTerminalEvent(String reason) {
        return registry.claimTerminalEvent(this, reason);
    }

    public boolean recordFinalEmit(String emitResult, boolean clientDetached) {
        return registry.recordFinalEmit(this, emitResult, clientDetached);
    }

    public boolean recordTerminalWithoutFinal(String reason) {
        return registry.recordTerminalWithoutFinal(this, reason);
    }

    public boolean runTerminalSideEffect(Runnable action) {
        return registry.runTerminalSideEffect(this, action);
    }

    public boolean permitsEmission() {
        return registry.permitsEmission(this);
    }

    public boolean sameRun(ChatRunExecutionContext other) {
        return other != null
                && registry == other.registry
                && sessionId.equals(other.sessionId)
                && runId.equals(other.runId);
    }

    /** Opaque capability sent only to an authorized client for exact cancel/attach. */
    public String clientToken() {
        return runId;
    }

    public boolean belongsToSession(Long expectedSessionId) {
        return expectedSessionId != null && sessionId.equals(expectedSessionId);
    }

    public boolean registerCancellationHandle(Disposable handle) {
        return registry.registerCancellationHandle(this, handle);
    }

    public boolean awaitClientAcknowledgement(long timeoutMillis) {
        return registry.awaitClientAcknowledgement(this, timeoutMillis);
    }

    boolean registerProducerSink(Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink) {
        return registry.registerProducerSink(this, sink);
    }

    boolean unregisterProducerSink(Sinks.Many<ServerSentEvent<ChatStreamEvent>> expectedSink) {
        return registry.unregisterProducerSink(this, expectedSink);
    }

    boolean emitToProducer(ServerSentEvent<ChatStreamEvent> event) {
        return registry.emitToProducer(this, event);
    }

    Long sessionId() {
        return sessionId;
    }

    String runId() {
        return runId;
    }

    Object commitLease() {
        return commitLease;
    }

    boolean belongsTo(ChatRunRegistry expectedRegistry) {
        return registry == expectedRegistry;
    }

    public static ChatRunExecutionContext current() {
        Binding binding = CURRENT.get();
        return binding == null ? null : binding.context;
    }

    public static Scope bind(ChatRunExecutionContext context) {
        Objects.requireNonNull(context, "context");
        Binding binding = new Binding(context, CURRENT.get());
        CURRENT.set(binding);
        return new Scope(binding, Thread.currentThread());
    }

    /** The durable job worker owns task cancellation through its thread and commit fence. */
    public static Scope bindAcceptedTask() {
        Binding binding = new Binding(null, CURRENT.get());
        CURRENT.set(binding);
        return new Scope(binding, Thread.currentThread());
    }

    public static boolean isAcceptedExecution() {
        return CURRENT.get() != null;
    }

    private static final class Binding {
        private final ChatRunExecutionContext context;
        private final Binding previous;
        private final String taskPartition;

        private Binding(ChatRunExecutionContext context, Binding previous) {
            this.context = context;
            this.previous = previous;
            this.taskPartition = context == null ? "task:" + java.util.UUID.randomUUID() : "";
        }
    }

    public static final class Scope implements AutoCloseable {
        private final Binding binding;
        private final Thread ownerThread;
        private boolean closed;

        private Scope(Binding binding, Thread ownerThread) {
            this.binding = binding;
            this.ownerThread = ownerThread;
        }

        @Override
        public void close() {
            if (closed) {
                return;
            }
            if (Thread.currentThread() != ownerThread) {
                throw new IllegalStateException("chat run scope closed on a different thread");
            }
            if (CURRENT.get() != binding) {
                throw new IllegalStateException("chat run scopes must close in LIFO order");
            }
            if (binding.previous == null) {
                CURRENT.remove();
            } else {
                CURRENT.set(binding.previous);
            }
            closed = true;
        }
    }
}
