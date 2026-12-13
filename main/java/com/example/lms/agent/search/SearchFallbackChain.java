package com.example.lms.agent.search;

import ai.abandonware.nova.orch.web.brave.BraveRateLimitState;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.agent.roster.ProductAgent.*;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.util.HtmlTextUtil;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.output.FinishReason;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.net.URI;
import java.time.Clock;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/**
 * Executes one bounded Gemini -> optional quota-only Grok (auto-disabled >= 2026-12-13 KST)
 * -> secondary Gemini Flash -> Brave -> Hybrid/Naver -> optional CLI chain.
 * <p>Thread-safe provider adapters retain existing admission/credential ownership.
 * Each run carries its own trace, deadline and durable Gemini reservations.
 */
@Component
public class SearchFallbackChain {
    private final Backends backends;
    private final CliSearchBridge cli;
    private final GeminiSearchSpendGovernor governor;
    private final Environment env;
    private final GrokCliSearchBridge grok;
    private final Clock clock;
    private final GeminiFlashSearchAugmenter augmenter;

    /** Spring entry. Grok stays unwired here so public /chat cannot start it. */
    @Autowired
    public SearchFallbackChain(Backends backends, CliSearchBridge cli,
                               GeminiSearchSpendGovernor governor, Environment env) {
        this(backends, cli, governor, env, null, Clock.systemUTC());
    }

    public SearchFallbackChain(Backends backends, CliSearchBridge cli,
                               GeminiSearchSpendGovernor governor, Environment env,
                               GrokCliSearchBridge grok) {
        this(backends, cli, governor, env, grok, Clock.systemUTC());
    }

    public SearchFallbackChain(Backends backends, CliSearchBridge cli,
                               GeminiSearchSpendGovernor governor, Environment env,
                               GrokCliSearchBridge grok, Clock clock) {
        this.backends = backends;
        this.cli = cli;
        this.governor = governor;
        this.env = env;
        this.grok = grok;
        this.clock = Objects.requireNonNull(clock);
        this.augmenter = new GeminiFlashSearchAugmenter(env);
    }

    /** Provider result and accounting evidence, retained only for the current request. */
    public record Answer(AgentResult result, GeminiSearchSpendGovernor.Usage usage,
                         boolean attempted, boolean retryBlocked) {
        static Answer failed(String reason, boolean attempted, boolean blocked) {
            return new Answer(AgentResult.failed("gemini-search", reason, 0), null, attempted, blocked);
        }
    }

    /** Search once with stage reason codes and timings; no exception messages enter trace. */
    public AgentResult search(AgentRequest request) {
        long start = System.nanoTime();
        Duration budget = request.budget().compareTo(Duration.ofSeconds(45)) > 0
                ? Duration.ofSeconds(45) : request.budget();
        long deadline = start + budget.toNanos();
        List<Map<String, Object>> stages = new ArrayList<>();
        String model = env.getProperty("gemini.search.model",
                env.getProperty("gemini.gateway.models.default", ""));
        String flashFallbackModel = env.getProperty("gemini.search.flash-model", "").trim();
        GrokCliSunsetPolicy.Evaluation sunset = grok != null
                ? grok.sunsetEvaluation()
                : GrokCliSunsetPolicy.evaluate(env, clock.instant());

        Answer gemini = timed(stages, "gemini-grounded",
                () -> metered(request.message(), model, remaining(deadline), false));
        if (usable(gemini)) return finish(gemini, request.message(), model, "", sunset, false, false, stages, start);
        String firstReason = gemini.result().reasonCode();
        if (SearchHandoffPolicy.quotaOnly(firstReason)) {
            if (sunset.autoDisabled()) {
                note(stages, "grok", GrokCliSunsetPolicy.REASON_AUTO_DISABLED, Map.of(
                        "handoffFrom", "gemini", "handoffTo", "gemini_flash",
                        "groundingIsolated", false, "provider", "gemini"));
            } else {
                boolean live = grok != null && grok.enabled() && grok.usableAdapter();
                Answer handed = timed(stages, "grok",
                        () -> oneGrok(request.message(), remaining(deadline), live), handoffExtra(live));
                if (usable(handed)) return finish(handed, request.message(), model, firstReason, sunset, false, false, stages, start);
            }
            if (!flashFallbackModel.isBlank() && !flashFallbackModel.equalsIgnoreCase(model)
                    && remaining(deadline).toMillis() >= 2_000L) {
                Answer flashFallback = timed(stages, "gemini-flash-fallback",
                        () -> metered(request.message(), flashFallbackModel, remaining(deadline), false));
                if (usable(flashFallback)) {
                    return finish(flashFallback, request.message(), model, firstReason, sunset, false, false, stages, start);
                }
            }
        } else if (SearchHandoffPolicy.groundingRestricted(firstReason)) {
            note(stages, "grounding-isolated", firstReason, Map.of(
                    "handoffFrom", "gemini", "handoffTo", "independent",
                    "groundingIsolated", true, "provider", "independent"));
        }

        Answer brave = timed(stages, "brave", () -> {
            if (remaining(deadline).isZero()) return Answer.failed("request_budget", false, false);
            String skip = backends.braveSkipReason();
            return skip == null || skip.isBlank() ? backends.brave(request.message(), remaining(deadline))
                    : Answer.failed(skip, false, false);
        });
        if (usable(brave)) return finish(brave, request.message(), model, firstReason, sunset, false, false, stages, start);
        Answer hybrid = timed(stages, "hybrid-naver", () -> remaining(deadline).isZero()
                ? Answer.failed("request_budget", false, false)
                : backends.hybrid(request.message(), remaining(deadline)));
        if (usable(hybrid)) return finish(hybrid, request.message(), model, firstReason, sunset, false, false, stages, start);

        if (augmenter.shouldReexplore(request.message(), List.of(), brave.result().reasonCode(), remaining(deadline))
                && backends.braveSkipReason().isBlank()) {
            var expanded = augmenter.expandQuery(request.message(), remaining(deadline), backends.geminiGateway());
            if (expanded.expanded() && !expanded.query().equalsIgnoreCase(request.message())) {
                boolean geminiExpanded = expanded.actualModel() != null && !expanded.actualModel().isBlank();
                String reexploreStage = geminiExpanded ? "gemini-flash-reexplore" : "brave-variant-reexplore";
                Answer reexplored = timed(stages, reexploreStage, () -> remaining(deadline).isZero()
                        ? Answer.failed("request_budget", false, false)
                        : backends.brave(expanded.query(), remaining(deadline)),
                        Map.of("geminiExpanded", geminiExpanded));
                if (usable(reexplored)) {
                    return finish(reexplored, request.message(), model, firstReason, sunset, true, true, stages, start);
                }
            }
        }

        Answer cliAnswer = timed(stages, "cli", () -> {
            if (gemini.retryBlocked()) return Answer.failed("gemini_retry_blocked", false, true);
            if (!cli.enabled()) return Answer.failed("cli_disabled", false, false);
            return metered(request.message(), model, remaining(deadline), true);
        });
        if (usable(cliAnswer)) return finish(cliAnswer, request.message(), model, firstReason, sunset, false, false, stages, start);
        Map<String, Object> failTrace = new LinkedHashMap<>();
        failTrace.put("stages", List.copyOf(stages));
        failTrace.put("groundingObserved", false);
        failTrace.put("requestedModel", model);
        failTrace.put("fallbackReason", firstReason);
        failTrace.put("transitionState", sunset.reasonCode());
        return new AgentResult("gemini-search", "FAILED", "", List.of(), null, null, elapsed(start),
                firstReason, Map.copyOf(failTrace));
    }

    private Answer metered(String query, String model, Duration budget, boolean useCli) {
        if (budget.isZero()) return Answer.failed("request_budget", false, false);
        if (!useCli && !backends.geminiReady(model)) return Answer.failed("gemini_not_ready", false, false);
        // Includes provider/tool prompt overhead; requests exceeding this bound must be denied upstream.
        long inputUpper = Math.max(131_072L, query.length() * 4L);
        var reservation = governor.reserve(model, inputUpper, 8192);
        if (!reservation.allowed()) return Answer.failed(reservation.reasonCode(), false, false);
        Answer answer;
        try {
            answer = useCli ? cli.search(query, reservation.model(), budget)
                    : backends.gemini(query, reservation.model(), budget);
            if (answer == null) answer = Answer.failed("provider_empty", true, true);
        } catch (RuntimeException unavailable) {
            // fail-soft: unknown dispatch/usage retains the reservation and prevents same-provider retry.
            answer = Answer.failed("gemini_provider_error", true, true);
        }
        if (!answer.attempted()) governor.cancel(reservation);
        else governor.settle(reservation, answer.usage());
        System.getLogger(getClass().getName()).log(System.Logger.Level.INFO,
                "[AWX][api-spend] provider=gemini route={0} attempted={1} reasonCode={2}",
                useCli ? "cli" : "gateway", answer.attempted(), answer.result().reasonCode());
        return answer;
    }

    public boolean braveLimitActive() {
        return backends.braveLimitActive();
    }

    private Answer oneGrok(String query, Duration budget, boolean live) {
        if (budget.isZero()) return Answer.failed("request_budget", false, false);
        if (!live) return Answer.failed("grok_public_disabled", false, false);
        try {
            Answer answer = grok.search(query, budget);
            return answer == null ? Answer.failed("grok_empty", true, true) : answer;
        } catch (RuntimeException unavailable) {
            return Answer.failed("grok_provider_error", true, true);
        }
    }

    private static Map<String, Object> handoffExtra(boolean live) {
        return Map.of("handoffFrom", "gemini", "handoffTo", live ? "grok" : "independent",
                "groundingIsolated", false, "provider", live ? "grok" : "independent");
    }

    private static void note(List<Map<String, Object>> stages, String stage, String reason,
                             Map<String, Object> extra) {
        var row = new LinkedHashMap<String, Object>();
        row.put("stage", stage);
        row.putAll(extra);
        row.put("reasonCode", reason);
        row.put("latencyMs", 0L);
        row.put("attempted", false);
        stages.add(Map.copyOf(row));
    }

    private static Answer timed(List<Map<String, Object>> stages, String stage, Supplier<Answer> action) {
        return timed(stages, stage, action, Map.of());
    }

    private static Answer timed(List<Map<String, Object>> stages, String stage, Supplier<Answer> action,
                                Map<String, Object> extra) {
        long start = System.nanoTime();
        Answer answer;
        throwIfCancellationRequested();
        try {
            answer = action.get();
            if (answer == null) answer = Answer.failed("provider_empty", false, false);
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            throwIfCancellationRequested();
            answer = Answer.failed("provider_error", true, false);
        }
        throwIfCancellationRequested();
        var row = new LinkedHashMap<String, Object>();
        row.put("stage", stage);
        row.putAll(extra);
        row.put("reasonCode", answer.result().reasonCode());
        row.put("latencyMs", elapsed(start));
        row.put("attempted", answer.attempted());
        stages.add(Map.copyOf(row));
        return answer;
    }

    private static void throwIfCancellationRequested() {
        TimeBudget budget = TimeBudgetContext.get();
        if (Thread.currentThread().isInterrupted() || budget != null && budget.cancelled()) {
            throw new java.util.concurrent.CancellationException("search request cancelled");
        }
    }

    private static boolean usable(Answer answer) {
        return answer != null && answer.result().ok() && !answer.result().text().isBlank()
                && answer.result().citations().stream().anyMatch(c -> c != null && safeUrl(c.url()));
    }

    private AgentResult finish(
            Answer answer,
            String query,
            String requestedModel,
            String fallbackReason,
            GrokCliSunsetPolicy.Evaluation sunset,
            boolean queryExpanded,
            boolean reexplored,
            List<Map<String, Object>> stages,
            long start) {
        var result = answer.result();
        var checked = augmenter.deduplicateAndCrossCheck(
                result.citations(), List.of(), List.of(result.text()), query);
        String actualModel = result.model() == null || result.model().isBlank() ? null : result.model();
        String effFallbackReason = (fallbackReason == null || fallbackReason.isBlank())
                ? result.reasonCode() : fallbackReason;
        var augTrace = new GeminiFlashSearchAugmenter.AugmentationTrace(
                requestedModel, actualModel, result.provider(), effFallbackReason,
                sunset.reasonCode(), queryExpanded, checked.dedupedCount(),
                checked.crossCheckedCount(), checked.conflictDetected(),
                checked.freshnessChecked(), reexplored);
        GeminiFlashSearchAugmenter.emitToTraceStore(augTrace);

        Map<String, Object> trace = new LinkedHashMap<>();
        trace.put("stages", List.copyOf(stages));
        trace.put("groundingObserved", Boolean.TRUE.equals(result.trace().get("groundingObserved")));
        if (requestedModel != null && !requestedModel.isBlank()) trace.put("requestedModel", requestedModel);
        if (actualModel != null) trace.put("observedModel", actualModel);
        if (effFallbackReason != null && !effFallbackReason.isBlank()) trace.put("fallbackReason", effFallbackReason);
        trace.put("transitionState", sunset.reasonCode());
        trace.put("dedupedCount", checked.dedupedCount());
        trace.put("crossCheckedCount", checked.crossCheckedCount());
        trace.put("conflictDetected", checked.conflictDetected());
        trace.put("freshnessChecked", checked.freshnessChecked());
        trace.put("freshnessState", checked.freshnessState());
        trace.put("reexplored", reexplored);

        return new AgentResult("gemini-search", "gemini".equals(result.provider()) ? "OK" : "PARTIAL",
                result.text(), checked.citations(), result.provider(), actualModel, elapsed(start),
                result.reasonCode(), Map.copyOf(trace));
    }

    private static Duration remaining(long deadline) {
        return Duration.ofNanos(Math.max(0, deadline - System.nanoTime()));
    }
    private static long elapsed(long start) { return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start); }

    static boolean safeUrl(String value) {
        if (value == null || value.length() > 500) return false;
        try {
            URI uri = URI.create(value);
            return uri.getHost() != null && uri.getRawUserInfo() == null
                    && ("https".equalsIgnoreCase(uri.getScheme()) || "http".equalsIgnoreCase(uri.getScheme()));
        } catch (IllegalArgumentException invalid) { return false; }
    }

    /**
     * Existing provider entry points; no new HTTP client or credential resolver.
     * <p>Stateless apart from provider-owned quota/cooldown state, safe for concurrent runs.
     */
    @Component
    public static class Backends {
        private final GeminiGateway gateway;
        private final BraveSearchService brave;
        private final NaverSearchService naver;
        private final BraveRateLimitState lanes;
        private final Environment env;

        public Backends(org.springframework.beans.factory.ObjectProvider<GeminiGateway> gateway,
                        org.springframework.beans.factory.ObjectProvider<BraveSearchService> brave,
                        org.springframework.beans.factory.ObjectProvider<NaverSearchService> naver,
                        org.springframework.beans.factory.ObjectProvider<BraveRateLimitState> lanes, Environment env) {
            this.gateway = gateway.getIfAvailable();
            this.brave = brave.getIfAvailable();
            this.naver = naver.getIfAvailable();
            this.lanes = lanes.getIfAvailable();
            this.env = env;
        }

        GeminiGateway geminiGateway() {
            return gateway;
        }

        private GeminiGateway.RouterSpec spec(String model, Duration budget) {
            return new GeminiGateway.RouterSpec(env.getProperty("gemini.gateway.openai-compatible-base-url",
                    "https://generativelanguage.googleapis.com/v1beta/openai"), model, budget,
                    0, null, null, null, null, 8192, "low");
        }

        boolean geminiReady(String model) {
            return gateway != null && model != null && !model.isBlank()
                    && gateway.focusSearchReadiness(spec(model, Duration.ofSeconds(1))).ready();
        }

        Answer gemini(String query, String model, Duration budget) {
            if (!geminiReady(model)) return Answer.failed("gemini_not_ready", false, false);
            try {
                var response = gateway.buildOpenAiCompatibleChatModel(spec(model, budget), false, null, true, true)
                        .chat(List.of(UserMessage.from(query)));
                var tokens = response.metadata().tokenUsage();
                GeminiSearchSpendGovernor.Usage usage = tokens == null || tokens.inputTokenCount() == null
                        || tokens.outputTokenCount() == null || tokens.totalTokenCount() == null ? null
                        : new GeminiSearchSpendGovernor.Usage(tokens.inputTokenCount(), tokens.outputTokenCount(),
                            Math.max(0L, (long) tokens.totalTokenCount() - tokens.inputTokenCount() - tokens.outputTokenCount()));
                if (!(response.metadata() instanceof GeminiGateway.GroundedChatMetadata metadata)
                        || response.metadata().finishReason() != FinishReason.STOP
                        || !metadata.grounding().exclusivePublicationReady())
                    return new Answer(AgentResult.failed("gemini-search", "gemini_grounding_missing", 0), usage, true, false);
                var citations = metadata.grounding().metadata().groundingChunks().stream()
                        .filter(chunk -> chunk != null && chunk.web() != null && safeUrl(chunk.web().uri()))
                        .map(chunk -> new Citation(chunk.web().title(), chunk.web().uri(), "gemini"))
                        .distinct().limit(8).toList();
                return new Answer(new AgentResult("gemini-search", "OK", response.aiMessage().text(), citations,
                        "gemini", response.metadata().modelName(), 0, "gemini_grounded",
                        Map.of("groundingObserved", metadata.grounding().searchObserved())), usage, true, false);
            } catch (ModelSelectionException unavailable) {
                String reason = unavailable.code();
                return Answer.failed(reason, true, java.util.Set.of("provider_unauthorized", "quota_exceeded",
                        "rate_limited", "provider_not_configured").contains(reason));
            }
        }

        String braveSkipReason() {
            if (brave == null) return "brave_disabled";
            if (!brave.hasIndependentKeyLanes() && brave.isQuotaExhausted()) return "brave_quota_exhausted";
            if (!brave.isEnabled()) return "brave_disabled";
            if (brave.isCoolingDown()) return "brave_cooldown";
            if (lanes == null) return "brave_lane_state_unavailable";
            return selectedBraveLaneBlocked() ? "brave_lane_blocked" : "";
        }

        boolean braveLimitActive() {
            if (brave == null) return false;
            boolean singleLaneQuotaExhausted = !brave.hasIndependentKeyLanes() && brave.isQuotaExhausted();
            return singleLaneQuotaExhausted || brave.isCoolingDown()
                    || (lanes != null && selectedBraveLaneBlocked());
        }

        private boolean selectedBraveLaneBlocked() {
            BraveRateLimitState lane = brave.hasIndependentKeyLanes() ? lanes.forLane(brave.selectedKeyLane()) : lanes;
            return lane.isBlocked(System.currentTimeMillis());
        }

        Answer brave(String query, Duration budget) {
            String skip = braveSkipReason();
            if (!skip.isBlank()) return Answer.failed(skip, false, false);
            var previousBudget = TimeBudgetContext.scopedBudget();
            Object previousRoute = TraceStore.get("web.boundedRoute");
            try {
                TimeBudgetContext.set(new TimeBudget(Math.max(1, budget.toMillis())));
                TraceStore.put("web.boundedRoute", true);
                BraveSearchResult result = brave.searchWithMeta(query, 8);
                if (result == null || result.status() != BraveSearchResult.Status.OK)
                    return Answer.failed(result == null ? "brave_empty" : "brave_" + result.status().name().toLowerCase(java.util.Locale.ROOT),
                            true, result != null && Integer.valueOf(429).equals(result.httpStatus()));
                return snippets(result.snippets(), "brave");
            } finally {
                TraceStore.put("web.boundedRoute", previousRoute);
                if (previousBudget == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previousBudget);
            }
        }

        Answer hybrid(String query, Duration budget) {
            // Hybrid's public search starts another Brave/Gemini cycle. Reuse its Naver
            // provider directly here so exhausted quota, auth errors and the spend cap cannot be bypassed.
            if (naver == null) return Answer.failed("naver_disabled", false, false);
            var result = naver.searchWithTraceSync(query, 8, budget);
            Answer answer = snippets(result == null ? List.of() : result.snippets(), "naver");
            String outcome = result == null || result.trace() == null ? null : result.trace().outcomeClass;
            if (!answer.result().ok() && outcome != null && java.util.Set.of("AUTH_OR_CONFIG", "RATE_LIMIT",
                    "TIMEOUT_OR_BUDGET", "TRUE_ZERO", "FILTER_ZERO").contains(outcome)) {
                return Answer.failed(outcome, answer.attempted(), answer.retryBlocked());
            }
            return answer;
        }

        private static Answer snippets(List<String> snippets, String provider) {
            List<Citation> citations = new ArrayList<>();
            List<String> text = new ArrayList<>();
            if (snippets != null) for (String raw : snippets.stream().filter(java.util.Objects::nonNull).limit(8).toList()) {
                ParsedSnippet parsed = parseSnippet(raw);
                if (parsed != null) {
                    text.add(parsed.body());
                    citations.add(new Citation(parsed.title(), parsed.url(), provider));
                }
            }
            if (citations.isEmpty()) return Answer.failed(provider + "_empty", true, false);
            return new Answer(new AgentResult("gemini-search", "PARTIAL", String.join("\n", text), citations,
                    provider, null, 0, "fallback_" + provider, Map.of("groundingObserved", false)), null, true, false);
        }

        private static ParsedSnippet parseSnippet(String raw) {
            String source = raw.strip();
            String url = HtmlTextUtil.extractSearchSourceUrl(source);
            String body;
            if (url != null) {
                int marker = source.lastIndexOf("\nURL: ");
                if (marker < 0) return null;
                body = source.substring(0, marker).strip();
            } else if (source.startsWith("- <a href=\"")) {
                String declared = HtmlTextUtil.extractFirstHref(source);
                if (declared == null || declared.isBlank()) return null;
                url = HtmlTextUtil.normalizeUrl(HtmlTextUtil.decodeEntities(declared).strip());
                String title = HtmlTextUtil.extractSearchSourceTitle(source);
                String detail = HtmlTextUtil.stripAndCollapse(HtmlTextUtil.afterAnchor(source));
                body = title == null || title.isBlank() ? detail
                        : detail.isBlank() ? title.strip() : title.strip() + "\n" + detail;
            } else {
                return null;
            }
            if (body.isBlank() || url == null || !safeUrl(url)) return null;
            return new ParsedSnippet(body, citationTitle(source, body), url);
        }

        private static String citationTitle(String source, String body) {
            String title = HtmlTextUtil.extractSearchSourceTitle(source);
            if (title == null || title.isBlank()) {
                String first = body.lines().findFirst().orElse("");
                title = first.startsWith("Title: ") ? first.substring(7) : first;
            }
            title = HtmlTextUtil.stripAndCollapse(title);
            return title.substring(0, Math.min(140, title.length()));
        }

        private record ParsedSnippet(String body, String title, String url) {}
    }
}
