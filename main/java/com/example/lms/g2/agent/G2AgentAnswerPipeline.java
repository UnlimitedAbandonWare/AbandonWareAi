package com.example.lms.g2.agent;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatConversationContext;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.guard.PIISanitizer;
import com.example.lms.util.QueryTypeHeuristics;
import com.example.lms.util.TokenCounter;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.PropertySource;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Pattern;

/**
 * Bounded evidence and generation for an already admitted G2 owner request.
 * <p>NativeSyncChatRepresentation owns ingress selection; ChatService retains model routing.
 * The bounded daemon pools are shared across requests and never run controller persistence.</p>
 */
@Component
@PropertySource("classpath:config/g2-agent.properties")
public class G2AgentAnswerPipeline {
    private static final Logger log = LoggerFactory.getLogger(G2AgentAnswerPipeline.class);
    private static final int MAX_ITEMS = 8;
    private static final int MAX_SNIPPET_CHARS = 500;
    private static final Pattern RESERVED_TOKEN = Pattern.compile("\\bawxe_[A-Za-z0-9_-]{43,64}\\b");
    // The exact question sent by the public G2 connection test.
    private static final String CONNECTION_PROBE = "연결 테스트입니다. 한 줄로만 답해 주세요.";
    private static final SearchDecisionService SEARCH_DECISIONS = new SearchDecisionService();
    private static final Pattern SOURCE_REQUEST = Pattern.compile(
            "(?iu)https?://|출처|공식|근거|사용\\s*설명서|사실\\s*확인|\\b(?:sources?|citations?|official|evidence|documentation)\\b");
    private static final Pattern SEARCH_COMMAND = Pattern.compile(
            "(?iu)^\\s*(?:please\\s+)?(?:search(?:\\s+for)?|look\\s+up)\\s+(?!and\\b|or\\b|is\\b)");
    private static final Pattern SEARCH_OPT_OUT = Pattern.compile(
            "(?iu)(?:^|\\s)검색(?:은|을)?\\s*(?:없이|하지\\s*(?:마|말))"
                    + "|\\b(?:(?:do not|don't|never)\\s+(?:search|browse)|without\\s+(?:a\\s+)?(?:web\\s+)?search(?:ing)?)\\b");
    private static final Pattern FOLLOW_UP = Pattern.compile(
            "(?iu)^(?:then\\b|so\\b|and\\b|but\\b|what about\\b|그럼|그러면|그런데|그래서|그건|그것|그 둘|둘 다|그렇게|그게)"
                    + "|\\b(?:both|that|those|them|it)\\b");
    private static final Pattern SEARCH_WORD = Pattern.compile("[\\p{L}\\p{N}]{2,}");
    private static final Pattern SEARCH_CLAUSE = Pattern.compile("(?<=[.!?。])\\s+|\\R+");
    private static final TokenCounter SEARCH_TOKENS = new TokenCounter();
    private static final int SIMPLE_SEARCH_CONTEXT_TOKENS = 48;
    private static final int MATCHED_SEARCH_CONTEXT_TOKENS = 128;
    private static final int SEARCH_CONTEXT_BYTES = 768;
    private static final String ANSWER_INSTRUCTION = "안경으로 듣고 읽기 편한 자연스러운 한국어 존댓말로 답하세요. "
            + "먼저 질문에 바로 답하고, 간단한 질문은 짧은 2~5문장으로 설명하세요. "
            + "여러 부분을 물으면 짧은 항목으로 나누고, 후속 질문은 앞선 대화의 주제를 이어서 답하세요. "
            + "%d자 이내, 최대 %d개의 짧은 줄로 문장을 끝맺으세요. 자료를 그대로 나열하지 말고 뜻을 풀어 말하세요. "
            + "URL, 도메인, 마크다운, 출처 목록, 인용 번호는 쓰지 마세요. "
            + "확실하지 않은 부분은 짧게 인정하고 확인된 내용과 구분하세요.";
    private static final String RICH_SURFACE_INSTRUCTION = "스마트폰 화면에서 읽기 편한 자연스러운 한국어 존댓말로 답하세요. "
            + "먼저 질문에 바로 답하고, 앞선 대화의 맥락을 이어서 명확하게 설명하세요. "
            + "%d자 이내, 최대 %d줄 안에서 문장을 끝맺고, 필요하면 마크다운 목록·코드 블록·확인된 출처 URL을 포함하세요. "
            + "확실하지 않은 부분은 짧게 인정하고 확인된 내용과 구분하세요.";
    private final ChatService chatService;
    private final List<G2EvidenceSource> sources;
    private final Clock clock;
    private final ExecutorService workers;
    // Fast orchestration may wait for evidence/generation; it must not occupy their workers.
    private final ExecutorService fastWorkers = new ThreadPoolExecutor(8, 8, 30,
            TimeUnit.SECONDS, new SynchronousQueue<>(), task -> {
                Thread thread = new Thread(task, "g2-fast-agent");
                thread.setDaemon(true);
                return thread;
            }, new ThreadPoolExecutor.AbortPolicy());

    @Autowired(required = false)
    private G2FastAgentRegistration fastAgentRegistration;
    private final ThreadLocal<Boolean> insideFastAnswer = new ThreadLocal<>();
    /** Default true; selects only requests already verified by the G2 ingress. */
    @Value("${awx.g2.agent.grounding.enabled:true}")
    private boolean enabled = true;

    /** Product model override; blank preserves the admitted, merged-settings selection. */
    @Value("${awx.g2.agent.model:gpt-5.6-terra}")
    private String generationModel = "gpt-5.6-terra";
    /** Request-local web admission; selected lookups still use the existing bounded light lane. */
    @Value("${awx.g2.agent.search.mode:AUTO}")
    private SearchMode nativeSearchMode = SearchMode.AUTO;
    /** Maximum displayed codepoints, subject also to the physical line budget. */
    @Value("${awx.g2.agent.answer.max-chars:600}")
    private int maxChars = 600;
    @Autowired(required = false)
    private G2AnswerLengthSettings answerLengthSettings;
    /** Maximum short display lines; the formatter enforces the ten-line ceiling. */
    @Value("${awx.g2.agent.answer.max-lines:10}")
    private int maxLines = 10;
    /** Output correction mode: off/shadow/on; shadow preserves the existing formatted answer. */
    @Value("${g2.output.polish.mode:shadow}")
    private String outputPolishMode = "shadow";
    /** Most recent complete turn pairs; zero disables history in this pipeline. */
    @Value("${awx.g2.agent.memory.max-turns:12}")
    private int maxHistoryTurns = 12;
    /** Disables both generation history and contextual evidence queries when false. */
    @Value("${awx.g2.agent.memory.enabled:true}")
    private boolean memoryEnabled = true;

    /** Creates the G2-only orchestrator; no provider work occurs during construction. */
    @Autowired
    public G2AgentAnswerPipeline(ChatService chatService, List<G2EvidenceSource> sources) {
        this(chatService, sources, Clock.systemUTC(), new ThreadPoolExecutor(8, 8, 30,
                TimeUnit.SECONDS, new ArrayBlockingQueue<>(16), task -> {
                    Thread thread = new Thread(task, "g2-agent");
                    thread.setDaemon(true);
                    return thread;
                }, new ThreadPoolExecutor.AbortPolicy()));
    }

    G2AgentAnswerPipeline(ChatService chatService, List<G2EvidenceSource> sources,
            Clock clock, ExecutorService workers) {
        this.chatService = java.util.Objects.requireNonNull(chatService);
        this.sources = List.copyOf(sources);
        this.clock = java.util.Objects.requireNonNull(clock);
        this.workers = java.util.Objects.requireNonNull(workers);
    }

    /** Whether verified G2 requests should use grounding; other chat surfaces never consult this flag. */
    public boolean isEnabled() { return enabled; }

    /** asrfix-20261112: optional proper-noun gate (AsrEntityCorrectionService); absent bean or any failure keeps the request. */
    @Autowired(required = false)
    private com.example.lms.service.correction.AsrEntityCorrectionService asrEntityCorrection;

    /**
     * asrfix-g2off: Even AI Agent Configuration already delivers Even-side transcribed text.
     * off (default) = skip the corrector on this G2 path to save latency; shadow = decide/log only; on = apply.
     * Meta Ray-Ban Display (Conversate phone_voice) uses awx.asr-entity.mode and is unchanged.
     */
    @Value("${awx.asr-entity.g2-mode:off}")
    private String g2EntityMode = "off";

    /** G2 proper-noun gate. Default off: returns the request without calling the corrector. */
    public ChatRequestDto correctAsrEntities(ChatRequestDto request) {
        String mode = g2EntityMode == null ? "off" : g2EntityMode.strip().toLowerCase(java.util.Locale.ROOT);
        if (!"on".equals(mode) && !"shadow".equals(mode)) return request; // asrfix-g2off: default off skips the service
        var svc = asrEntityCorrection;
        if (svc == null || request == null || request.getMessage() == null || request.getMessage().isBlank()) return request;
        try {
            List<String> context = new ArrayList<>();
            if (request.getHistory() != null) for (ChatRequestDto.Message message : request.getHistory())
                if (message != null && "user".equals(message.getRole()) && message.getContent() != null)
                    context.add(clippedHistory(message.getContent()));
            List<String> recent = context.subList(Math.max(0, context.size() - 6), context.size());
            if ("shadow".equals(mode)) {
                svc.evaluate(request.getMessage(), recent, List.of());
                return request;
            }
            String corrected = svc.correctForSearch(request.getMessage(), recent, List.of(), "g2");
            if (corrected == null || corrected.equals(request.getMessage())) return request;
            ChatRequestDto copy = request.toBuilder().build();
            copy.setMessage(corrected);
            return copy;
        } catch (RuntimeException failure) {
            return request;
        }
    }

    /** Answers a bounded question; history is copied as data and never used as system authority. */
    public Result answer(String userMessage, List<Map<String, String>> history) {
        var dto = new ChatRequestDto();
        dto.setMessage(userMessage);
        if (history != null) dto.setHistory(history.stream()
                .skip(Math.max(0L, history.size() - 2L * historyTurnLimit()))
                .filter(java.util.Objects::nonNull)
                .map(turn -> new ChatRequestDto.Message(turn.get("role"), turn.get("content"))).toList());
        return answer(dto);
    }

    /** Preserves the model selection and owner settings captured at the existing sync admission boundary. */
    public Result answer(ChatRequestDto admittedRequest) {
        return answer(admittedRequest, null);
    }

    /** Surface-aware dispatch reusing the shared bounded ChatService + search pipeline. */
    public Result answer(ChatRequestDto admittedRequest, com.example.lms.device.DeviceSurfaceProfile surface) {
        // A fast-stage miss returns to the original request for one grounded attempt.
        if (insideFastAnswer.get() != null) return null;
        long started = System.nanoTime();
        int baseMaxChars = answerLengthSettings == null ? maxChars : answerLengthSettings.current();
        boolean nonG2Surface = surface != null
                && surface.kind() != com.example.lms.device.DeviceSurfaceKind.EVEN_G2;
        int answerMaxChars = (nonG2Surface && surface.maxPreferredChars() > 0)
                ? surface.maxPreferredChars() : baseMaxChars;
        int effectiveMaxLines = (nonG2Surface && surface.maxPreferredLines() > 0)
                ? surface.maxPreferredLines() : maxLines;
        boolean richSurface = nonG2Surface && (surface.allowUrls() || surface.supportsRichMarkdown());
        G2AnswerBudget budget = G2AnswerBudget.start(clock);
        long deadline = started + Math.min(Duration.ofSeconds(24).toNanos(), budget.remaining().toNanos());
        TimeBudget callerBudget = TimeBudgetContext.get();
        if (callerBudget != null) deadline = Math.min(deadline,
                started + TimeUnit.MILLISECONDS.toNanos(callerBudget.remainingMillis()));
        ChatRequestDto admitted = admittedRequest.toBuilder().build();
        admitted.setMessage(redact(admitted.getMessage()));
        boolean connectionProbe = CONNECTION_PROBE.equals(admitted.getMessage());
        boolean search = !connectionProbe && shouldSearch(admitted);
        if (!connectionProbe && !search && !richSurface) {
            Result fast = fastAnswer(admitted, started, deadline, answerMaxChars, effectiveMaxLines);
            if (fast != null) return fast;
        }
        long evidenceStarted = System.nanoTime();
        // A caller-shortened window (e.g. ~8s left after a slow CLI) still needs generation
        // headroom: cap evidence at ~35% of the allotted window instead of the fixed 7s.
        Duration evidenceCap = budget.evidenceBudgetWithin(
                Duration.ofNanos(Math.max(0, deadline - started)));
        List<G2Evidence> evidence = !search ? List.of() : G2EvidenceSanitizer.sanitize(
                fetch(contextualQuery(admitted.getMessage(), historyTurns(admitted.getHistory())),
                        evidenceCap, deadline), MAX_ITEMS, MAX_SNIPPET_CHARS).stream()
                .map(item -> new G2Evidence(item.source(), redact(item.title()), redact(item.url()),
                        redact(item.snippet()), item.score())).toList();
        long evidenceMs = millisSince(evidenceStarted);
        long generationStarted = System.nanoTime();
        Generated generated = generate(admitted, evidence, budget, deadline,
                answerMaxChars, effectiveMaxLines, search, connectionProbe, richSurface);
        String content = formatSurfaceAnswer(generated.content(), richSurface, answerMaxChars, effectiveMaxLines);
        if (content == null || content.isBlank()) {
            generated = fallback(admitted.getMessage(), "empty_formatted_answer");
            content = G2CitationFormatter.format(redact(generated.content()), evidence,
                    answerMaxChars, effectiveMaxLines);
            if (content.isBlank()) content = G2CitationFormatter.format(
                    G2AnswerBudget.fallbackText(admitted.getMessage()), List.of(),
                    answerMaxChars, effectiveMaxLines);
        }
        int web = (int) evidence.stream().filter(item -> "web".equals(item.source())).count();
        int graph = (int) evidence.stream().filter(item -> "graph".equals(item.source())).count();
        var ids = generated.used().stream().map(G2AgentAnswerPipeline::evidenceId).toList();
        long totalMs = millisSince(started);
        log.info("[AWX][g2-agent] surface={} evidence requested={} web={} graph={} used={} ms={} fallback={}",
                surface == null ? "even-g2" : surface.surfaceId(),
                search, web, graph, ids.size(), totalMs, generated.reason());
        return new Result(content, ids, Map.of("web", web, "graph", graph),
                Map.of("evidenceMs", evidenceMs, "generationMs", millisSince(generationStarted),
                         "totalMs", totalMs), generated.reason(), generated.model(),
                "none".equals(generated.reason()) ? redact(generated.content()) : "");
    }

    private String formatSurfaceAnswer(String rawContent, boolean richSurface, int answerMaxChars, int effectiveMaxLines) {
        String redacted = redact(rawContent);
        if (richSurface) {
            if (redacted == null || redacted.isBlank()) return "";
            String stripped = redacted.replace("\r\n", "\n").replace('\r', '\n').strip();
            if (effectiveMaxLines > 0) {
                String[] lines = stripped.split("\n", -1);
                if (lines.length > effectiveMaxLines) {
                    stripped = String.join("\n", java.util.Arrays.copyOf(lines, effectiveMaxLines)).stripTrailing();
                }
            }
            if (answerMaxChars > 0 && stripped.length() > answerMaxChars) {
                return stripped.substring(0, Math.max(1, answerMaxChars - 3)).stripTrailing() + "...";
            }
            return stripped;
        }
        return G2SentencePolisher.format(redacted, outputPolishMode, answerMaxChars, effectiveMaxLines);
    }

    private boolean shouldSearch(ChatRequestDto request) {
        String question = request.getMessage();
        if (question == null || question.isBlank() || nativeSearchMode == SearchMode.OFF
                || request.getSearchMode() == SearchMode.OFF || Boolean.FALSE.equals(request.getUseWebSearch())
                || SEARCH_OPT_OUT.matcher(question).find()
                || SearchDecisionService.isExplicitAutoSearchOptOut(question)) return false;
        return nativeSearchMode == SearchMode.FORCE_LIGHT || nativeSearchMode == SearchMode.FORCE_DEEP
                || request.getSearchMode() == SearchMode.FORCE_LIGHT || request.getSearchMode() == SearchMode.FORCE_DEEP
                || SOURCE_REQUEST.matcher(question).find() || SEARCH_COMMAND.matcher(question).find()
                || SEARCH_DECISIONS.decide(question, SearchMode.AUTO, null, MAX_ITEMS, false).shouldSearch();
    }

    /** The fast contract is stateless; keep conversation turns on the existing history-aware path. */
    private Result fastAnswer(ChatRequestDto admitted, long started, long deadline, int answerMaxChars, int effectiveMaxLines) {
        if (fastAgentRegistration == null || !fastAgentRegistration.isAvailable()
                || (admitted.getHistory() != null && !admitted.getHistory().isEmpty())
                || Thread.currentThread().isInterrupted()) return null;
        long remaining = deadline - System.nanoTime();
        if (remaining <= 0) return null;
        long fastDeadline = Math.min(deadline, System.nanoTime() + Duration.ofSeconds(5).toNanos());
        Future<Result> task = null;
        try {
            task = fastWorkers.submit(ContextPropagation.wrapCallable(
                    () -> invokeFast(admitted, started, fastDeadline, answerMaxChars, effectiveMaxLines)));
            return task.get(Math.max(1, fastDeadline - System.nanoTime()), TimeUnit.NANOSECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return null;
        } catch (ExecutionException | TimeoutException | RejectedExecutionException unavailable) {
            log.debug("[AWX][g2-fast-agent] fallback reason={}", unavailable.getClass().getSimpleName());
            return null;
        } finally {
            if (task != null) task.cancel(true);
        }
    }

    private Result invokeFast(ChatRequestDto admitted, long started, long deadline, int answerMaxChars, int effectiveMaxLines)
            throws ReflectiveOperationException {
        TimeBudget previous = TimeBudgetContext.scopedBudget();
        insideFastAnswer.set(Boolean.TRUE);
        TimeBudgetContext.set(TimeBudget.untilNanoDeadline(deadline));
        try {
            G2FastAgentRegistration.Answer answer = fastAgentRegistration.answer(admitted.getMessage());
            if (answer == null) return null;
            String content = G2SentencePolisher.format(redact(answer.content()),
                    outputPolishMode, answerMaxChars, effectiveMaxLines);
            if (content == null || content.isBlank()) return null;
            long elapsed = millisSince(started);
            return new Result(content, List.of(), Map.of("web", 0, "graph", 0),
                    Map.of("evidenceMs", 0L, "generationMs", elapsed, "totalMs", elapsed),
                    "none", answer.model(), redact(answer.content()));
        } finally {
            insideFastAnswer.remove();
            if (previous == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previous);
        }
    }

    private List<G2Evidence> fetch(String query, Duration evidenceCap, long deadline) {
        long end = Math.min(deadline, System.nanoTime() + evidenceCap.toNanos());
        var completed = new ExecutorCompletionService<List<G2Evidence>>(workers);
        var pending = new ArrayList<Future<List<G2Evidence>>>();
        var evidence = new ArrayList<G2Evidence>();
        try {
            for (G2EvidenceSource source : sources) {
                try {
                    pending.add(completed.submit(ContextPropagation.wrapCallable(() -> {
                        long remaining = end - System.nanoTime();
                        if (remaining <= 0) return List.of();
                        // fail-soft: a provider exception contributes no evidence.
                        try {
                            int perSource = Math.max(1, MAX_ITEMS / Math.max(1, sources.size()));
                            List<G2Evidence> items = source.fetch(query, perSource, Duration.ofNanos(remaining));
                            return items == null ? List.of() : items.stream().limit(perSource).toList();
                        } catch (RuntimeException unavailable) { return List.of(); }
                    })));
                } catch (RejectedExecutionException full) { /* fail-soft: bounded pool saturation skips this source. */ }
            }
            int waiting = pending.size();
            while (waiting-- > 0) {
                long remaining = Math.max(0, end - System.nanoTime());
                Future<List<G2Evidence>> done = completed.poll(remaining, TimeUnit.NANOSECONDS);
                if (done == null) break;
                try { evidence.addAll(done.get()); }
                catch (java.util.concurrent.ExecutionException failed) { /* fail-soft: retain other providers. */ }
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } finally {
            // Interrupting H2 FileChannel I/O can close the shared database channel.
            pending.forEach(task -> task.cancel(false));
        }
        return evidence;
    }

    private Generated generate(ChatRequestDto admitted, List<G2Evidence> evidence,
            G2AnswerBudget budget, long deadline, int answerMaxChars, int effectiveMaxLines,
            boolean search, boolean connectionProbe, boolean richSurface) {
        long end = Math.min(deadline, System.nanoTime() + budget.generationBudget().toNanos());
        if (budget.expired() || Thread.currentThread().isInterrupted() || end <= System.nanoTime())
            return fallback(admitted.getMessage(), "budget_exhausted");
        TimeBudget generationBudget = TimeBudget.untilNanoDeadline(end);
        Future<ChatResult> task = null;
        try {
            ChatRequestDto dto = generationRequest(admitted, search, connectionProbe);
            AtomicBoolean evidenceDelivered = new AtomicBoolean();
            ChatWorkflow.WebEvidenceSupplier supplied = query -> {
                evidenceDelivered.set(true);
                return evidence.stream().map(G2AgentAnswerPipeline::promptEvidence).toList();
            };
            String template = richSurface ? RICH_SURFACE_INSTRUCTION : ANSWER_INSTRUCTION;
            String answerInstruction = template.formatted(
                    answerMaxChars > 0 ? answerMaxChars : G2CitationFormatter.DEFAULT_MAX_CHARS,
                    Math.max(1, richSurface ? effectiveMaxLines
                            : Math.min(effectiveMaxLines, Math.max(G2CitationFormatter.MAX_LINES, effectiveMaxLines))));
            ChatConversationContext history = ChatConversationContext.forG2(
                    historyTurns(admitted.getHistory()), historyTurnLimit(), answerInstruction);
            task = workers.submit(ContextPropagation.wrapCallable(() -> {
                TimeBudget previous = TimeBudgetContext.scopedBudget();
                TimeBudgetContext.set(generationBudget);
                try {
                    return chatService.continueChat(dto, supplied, history);
                }
                finally {
                    if (previous == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previous);
                }
            }));
            ChatResult result = task.get(Math.max(1, end - System.nanoTime()), TimeUnit.NANOSECONDS);
            if (result == null || result.content() == null || result.content().isBlank())
                return fallback(admitted.getMessage(), "empty_generation");
            var receipt = result.providerCompletion();
            if (receipt != null && receipt.finishReason() == dev.langchain4j.model.output.FinishReason.CONTENT_FILTER)
                return fallback(admitted.getMessage(), "generation_blocked");
            String model = receipt == null || receipt.observedModel() == null
                    || receipt.observedModel().isBlank() ? "unknown" : receipt.observedModel();
            boolean consumed = evidence.isEmpty() || evidenceDelivered.get();
            List<G2Evidence> used = consumed ? evidence : List.of();
            // Receipt absence is not proof that useful text failed. Never promote it to confirmed completion.
            if (receipt != null && receipt.finishReason() == dev.langchain4j.model.output.FinishReason.LENGTH)
                return new Generated(result.content(), "generation_incomplete", model, used);
            if (receipt == null || receipt.finishReason() != dev.langchain4j.model.output.FinishReason.STOP
                    || "unknown".equalsIgnoreCase(model))
                return new Generated(result.content(),
                        "generation_unconfirmed", model, used);
            if (!consumed) return new Generated(result.content(),
                    "evidence_not_consumed", model, List.of());
            return new Generated(result.content(), "none", model, used);
        } catch (java.util.concurrent.TimeoutException timeout) {
            return fallback(admitted.getMessage(), "generation_timeout");
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return fallback(admitted.getMessage(), "interrupted");
        } catch (java.util.concurrent.ExecutionException | RejectedExecutionException unavailable) {
            return fallback(admitted.getMessage(), "generation_unavailable");
        } finally {
            generationBudget.cancel();
            // Cooperate instead: interrupting H2 I/O can close the shared database channel.
            if (task != null) task.cancel(false);
        }
    }

    private ChatRequestDto generationRequest(ChatRequestDto admitted, boolean search, boolean connectionProbe) {
        var request = admitted.toBuilder()
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(search, false));
        if (connectionProbe) request.useVerification(false);
        ChatRequestDto dto = request.build();
        if (generationModel != null && !generationModel.isBlank()) {
            dto.setModel(generationModel.strip());
            // Existing strict route builds this exact model with the existing credential resolver.
            dto.setStrictModelSelection(true);
        }
        dto.setUseWebSearch(search);
        dto.setSearchMode(search ? SearchMode.FORCE_LIGHT : SearchMode.OFF);
        dto.setUseRag(false); // Evidence sources own graph retrieval; do not repeat it in the workflow.
        dto.setPolish(false);
        dto.setGoogleSearchRescueEnabled(false);
        dto.setResponseLanguage("ko");
        dto.setResponseLength("standard");
        dto.setHistory(List.of()); // The bounded, data-only ChatConversationContext owns history delivery.
        return dto;
    }

    private static Content promptEvidence(G2Evidence item) {
        // Keep graph and web identities separate so one URL never certifies every document.
        var metadata = new Metadata();
        metadata.put("source", item.url());
        metadata.put("url", item.url());
        metadata.put("sourceType", item.source());
        metadata.put("title", item.title());
        metadata.put("id", evidenceId(item));
        return Content.from(TextSegment.from(G2EvidenceSanitizer.toPromptBlock(List.of(item)), metadata));
    }

    private static Generated fallback(String question, String reason) {
        return new Generated(G2AnswerBudget.fallbackText(question), reason, "g2-fallback", List.of());
    }

    private List<ChatConversationContext.Turn> historyTurns(List<ChatRequestDto.Message> history) {
        if (history == null || history.isEmpty() || historyTurnLimit() == 0) return List.of();
        var turns = new ArrayList<ChatConversationContext.Turn>();
        String question = null;
        for (ChatRequestDto.Message message : history) {
            if (message == null) continue;
            if ("user".equals(message.getRole())) question = clippedHistory(message.getContent());
            else if ("assistant".equals(message.getRole()) && question != null) {
                String answer = clippedHistory(message.getContent());
                if (!question.isBlank() && !answer.isBlank())
                    turns.add(new ChatConversationContext.Turn(question, answer));
                question = null;
            }
        }
        return List.copyOf(turns.subList(Math.max(0, turns.size() - historyTurnLimit()), turns.size()));
    }

    private int historyTurnLimit() { return memoryEnabled ? Math.max(0, Math.min(12, maxHistoryTurns)) : 0; }

    // Deterministic topic carryover consumes none of the seven-second evidence budget on another model call.
    private static String contextualQuery(String query, List<ChatConversationContext.Turn> history) {
        if (history.isEmpty() || !FOLLOW_UP.matcher(query).find()
                || FollowUpTopicCarryoverHelper.startsNewTopic(query)
                || QueryTypeHeuristics.explicitSubjectCorrection(query) != null) return query;
        Set<String> references = searchWords(query);
        var context = new LinkedHashSet<String>();
        String latestTopic = null;
        boolean matchedHistory = false;
        for (int i = history.size() - 1; i >= 0; i--) {
            String previous = history.get(i).question();
            Set<String> covered = searchWords(previous);
            boolean exportable = !PIISanitizer.containsPrivateData(previous) && !SEARCH_OPT_OUT.matcher(previous).find();
            if (exportable) {
                if (latestTopic == null && !FOLLOW_UP.matcher(previous).find()) latestTopic = previous;
                addMatchingSearchClauses(context, previous, references);
            }
            if (references.removeAll(covered)) matchedHistory = true;
        }
        if (context.isEmpty() && !matchedHistory && latestTopic != null) {
            var clauses = SEARCH_CLAUSE.split(latestTopic);
            addSearchClause(context, clauses[clauses.length - 1].strip(), SIMPLE_SEARCH_CONTEXT_TOKENS);
            if (clauses.length > 1) {
                addSearchClause(context, clauses[0].strip(), SIMPLE_SEARCH_CONTEXT_TOKENS);
            }
        }
        return context.isEmpty() ? query : String.join(" ", context) + " " + query;
    }

    private static void addMatchingSearchClauses(Set<String> context, String previous, Set<String> references) {
        if (!references.isEmpty()) {
            for (String sentence : SEARCH_CLAUSE.split(previous)) {
                String clause = sentence.strip();
                if (!java.util.Collections.disjoint(references, searchWords(clause))) {
                    addSearchClause(context, clause, MATCHED_SEARCH_CONTEXT_TOKENS);
                }
            }
        }
    }

    private static Set<String> searchWords(String text) {
        return SEARCH_WORD.matcher(text.toLowerCase(Locale.ROOT)).results()
                .map(match -> FollowUpTopicCarryoverHelper.stripTrailingParticles(match.group()))
                .filter(word -> !FollowUpTopicCarryoverHelper.isNonTopicToken(word))
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    private static void addSearchClause(Set<String> context, String clause, int tokenBudget) {
        if (clause.isBlank() || context.contains(clause) || context.size() >= 4) return;
        String candidate = context.isEmpty() ? clause : String.join(" ", context) + " " + clause;
        if (candidate.getBytes(StandardCharsets.UTF_8).length <= SEARCH_CONTEXT_BYTES
                && SEARCH_TOKENS.count(candidate) <= tokenBudget) {
            context.add(clause);
        }
    }

    private static String clippedHistory(String value) {
        String text = redact(value == null ? "" : value).strip();
        return text.codePointCount(0, text.length()) <= 600 ? text
                : text.substring(0, text.offsetByCodePoints(0, 600));
    }

    private static String redact(String value) {
        return value == null ? "" : RESERVED_TOKEN.matcher(value).replaceAll("[인증정보 생략]");
    }

    private static String evidenceId(G2Evidence item) {
        try {
            byte[] bytes = (item.source() + "\n" + item.url() + "\n" + item.snippet())
                    .getBytes(StandardCharsets.UTF_8);
            return item.source() + ":" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(bytes), 0, 8);
        } catch (NoSuchAlgorithmException impossible) { throw new IllegalStateException("SHA-256 unavailable"); }
    }

    private static long millisSince(long started) {
        return TimeUnit.NANOSECONDS.toMillis(Math.max(0, System.nanoTime() - started));
    }

    /** Stops only this component's pools when its application context closes. */
    @PreDestroy
    public void close() {
        fastWorkers.shutdownNow();
        workers.shutdownNow();
    }

    private record Generated(String content, String reason, String model, List<G2Evidence> used) {}

    /** Internal counts/opaque identities accompany the separate glasses-only content. */
    public record Result(String content, List<String> usedEvidenceIds, Map<String, Integer> evidenceCounts,
            Map<String, Long> timings, String fallbackReason, String modelUsed,
            @com.fasterxml.jackson.annotation.JsonIgnore String recallContent) {
        public Result(String content, List<String> usedEvidenceIds, Map<String, Integer> evidenceCounts,
                Map<String, Long> timings, String fallbackReason, String modelUsed) {
            this(content, usedEvidenceIds, evidenceCounts, timings, fallbackReason, modelUsed, content);
        }

        public Result {
            usedEvidenceIds = List.copyOf(usedEvidenceIds);
            evidenceCounts = Map.copyOf(evidenceCounts);
            timings = Map.copyOf(timings);
        }
        @Override public String toString() { return "G2AgentResult[redacted]"; }
    }
}
