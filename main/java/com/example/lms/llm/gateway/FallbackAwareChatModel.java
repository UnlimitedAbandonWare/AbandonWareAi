package com.example.lms.llm.gateway;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.search.TraceStore;

import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.LinkedHashSet;
import java.util.function.Function;
import java.util.function.Supplier;

public final class FallbackAwareChatModel implements com.example.lms.llm.NamedChatModel {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(FallbackAwareChatModel.class);

    private static final String ROUTE_RESOLUTION_FAILURE_REASON_KEY =
            "llm.gateway.fallbackAware.routeResolutionFailureReason";
    private static final String ROUTE_RESOLUTION_FAILURE_COUNT_KEY =
            "llm.gateway.fallbackAware.routeResolutionFailureCount";
    private static final String ROUTE_RESOLUTION_FAILURE_REASON =
            "route_supplier_runtime_exception";
    // fallback이 구성된 요청에서 primary에 배정하는 요청 예산 슬라이스 비율(60%).
    private static final long PRIMARY_SLICE_NUMERATOR = 3L;
    private static final long PRIMARY_SLICE_DENOMINATOR = 5L;
    // Small request budgets must not starve the primary below a normal API TTFT.
    private static final long PRIMARY_SLICE_FLOOR_MS = 20_000L;

    private final ChatModel primary;
    private final Supplier<ChatModel> fallbackSupplier;
    private final Function<LlmFailureClass, ResolvedFallback> fallbackResolver;
    private final LlmGatewayFailureClassifier classifier;
    private final LlmGatewayBreadcrumbPublisher breadcrumbs;
    private final String primaryKey;
    private final String fallbackKey;
    private final ModelRuntimeHealthTracker healthTracker;
    private final String requestTimelineId;
    private final ModelRuntimeHealthTracker.RequestAttemptRoute primaryRoute;
    private final Supplier<ModelRuntimeHealthTracker.RequestAttemptRoute> fallbackRouteSupplier;
    private NextFallbackResolver nextFallbackResolver;
    private int maxFallbackCalls = 1;
    private boolean apiFirstPolicy;
    private boolean oauthApiOnlyPolicy;

    /** Opt-in applies only to a known OAuth rejection, never partial/uncertain execution. */
    public FallbackAwareChatModel withOAuthApiOnlyPolicy() {
        this.oauthApiOnlyPolicy = true;
        return this;
    }
    // P1 chat_fallback: kill switch (default on), provider-order gate, 429 same-route retry.
    private java.util.function.BooleanSupplier fallbackGate = () -> true;
    private java.util.function.Function<String, String> routeProviderLookup = key -> null;
    private java.util.List<String> fallbackProviderOrder = java.util.List.of();
    private boolean rateLimitRetried;

    public FallbackAwareChatModel withFallbackGate(java.util.function.BooleanSupplier gate) {
        this.fallbackGate = gate == null ? () -> true : gate;
        return this;
    }

    public FallbackAwareChatModel withRouteProviderLookup(java.util.function.Function<String, String> lookup) {
        this.routeProviderLookup = lookup == null ? key -> null : lookup;
        return this;
    }

    public FallbackAwareChatModel withFallbackProviderOrder(java.util.List<String> order) {
        this.fallbackProviderOrder = order == null ? java.util.List.of() : java.util.List.copyOf(order);
        return this;
    }

    public FallbackAwareChatModel withApiFirstPolicy() {
        this.apiFirstPolicy = true;
        return this;
    }
    private java.util.function.BiConsumer<String, String> maskedFallbackReporter = (from, to) -> { };

    /** Optional observer: original route stays on record when a fallback serves the user. */
    public FallbackAwareChatModel withMaskedFallbackReporter(java.util.function.BiConsumer<String, String> reporter) {
        this.maskedFallbackReporter = reporter == null ? (from, to) -> { } : reporter;
        return this;
    }

    @Override
    public String resolvedModelName() {
        // 폴백 래퍼의 식별자는 현재 primary가 대표한다 — 위임 체인을 재귀 해석한다.
        return com.example.lms.llm.NamedChatModel.resolve(primary);
    }

    @FunctionalInterface
    public interface NextFallbackResolver {
        ResolvedFallback resolve(LlmFailureClass failure, Set<String> usedRoutes);
    }

    public FallbackAwareChatModel(ChatModel primary, NextFallbackResolver resolver,
            LlmGatewayFailureClassifier classifier, LlmGatewayBreadcrumbPublisher breadcrumbs,
            String primaryKey, ModelRuntimeHealthTracker healthTracker, String requestTimelineId,
            ModelRuntimeHealthTracker.RequestAttemptRoute primaryRoute, int maxFallbackCalls) {
        this(primary, (Function<LlmFailureClass, ResolvedFallback>) null, classifier, breadcrumbs,
                primaryKey, healthTracker, requestTimelineId, primaryRoute);
        this.nextFallbackResolver = Objects.requireNonNull(resolver, "resolver");
        this.maxFallbackCalls = Math.max(1, Math.min(3, maxFallbackCalls));
    }

    public FallbackAwareChatModel(
            ChatModel primary,
            Supplier<ChatModel> fallbackSupplier,
            LlmGatewayFailureClassifier classifier,
            LlmGatewayBreadcrumbPublisher breadcrumbs,
            String primaryKey,
            String fallbackKey) {
        this(primary,
                fallbackSupplier,
                classifier,
                breadcrumbs,
                primaryKey,
                fallbackKey,
                null,
                null,
                null,
                null);
    }

    public FallbackAwareChatModel(
            ChatModel primary,
            Supplier<ChatModel> fallbackSupplier,
            LlmGatewayFailureClassifier classifier,
            LlmGatewayBreadcrumbPublisher breadcrumbs,
            String primaryKey,
            String fallbackKey,
            ModelRuntimeHealthTracker healthTracker,
            String requestTimelineId,
            ModelRuntimeHealthTracker.RequestAttemptRoute primaryRoute,
            Supplier<ModelRuntimeHealthTracker.RequestAttemptRoute> fallbackRouteSupplier) {
        this.primary = Objects.requireNonNull(primary, "primary");
        this.fallbackSupplier = fallbackSupplier;
        this.fallbackResolver = null;
        this.classifier = classifier == null ? new LlmGatewayFailureClassifier() : classifier;
        this.breadcrumbs = breadcrumbs;
        this.primaryKey = primaryKey;
        this.fallbackKey = fallbackKey;
        this.healthTracker = healthTracker;
        this.requestTimelineId = requestTimelineId;
        this.primaryRoute = primaryRoute;
        this.fallbackRouteSupplier = fallbackRouteSupplier;
    }

    public FallbackAwareChatModel(
            ChatModel primary,
            Function<LlmFailureClass, ResolvedFallback> fallbackResolver,
            LlmGatewayFailureClassifier classifier,
            LlmGatewayBreadcrumbPublisher breadcrumbs,
            String primaryKey,
            ModelRuntimeHealthTracker healthTracker,
            String requestTimelineId,
            ModelRuntimeHealthTracker.RequestAttemptRoute primaryRoute) {
        this.primary = Objects.requireNonNull(primary, "primary");
        this.fallbackSupplier = null;
        this.fallbackResolver = fallbackResolver;
        this.classifier = classifier == null ? new LlmGatewayFailureClassifier() : classifier;
        this.breadcrumbs = breadcrumbs;
        this.primaryKey = primaryKey;
        this.fallbackKey = null;
        this.healthTracker = healthTracker;
        this.requestTimelineId = requestTimelineId;
        this.primaryRoute = primaryRoute;
        this.fallbackRouteSupplier = null;
    }

    @Override
    public ChatResponse doChat(ChatRequest request) {
        return doChat(request.messages(), request);
    }

    private ChatResponse doChat(List<ChatMessage> messages, ChatRequest request) {
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (nextFallbackResolver != null && healthTracker != null && hasMatchingTimelineContext())
            healthTracker.limitRequestInferenceAttempts(requestTimelineId, 4);
        TimeBudget initialBudget = TimeBudgetContext.get();
        if (initialBudget != null && initialBudget.remainingMillis() <= 0) {
            TraceStore.put("llm.gateway.fallback.remainingMs", 0L);
            TraceStore.put("llm.gateway.fallback.skippedReason", "request_deadline_exhausted");
            throw terminalFailure(new LlmGatewayException("Inference deadline exhausted",
                    LlmFailureClass.TIMEOUT_SOFT, "request_deadline_exhausted"));
        }
        TraceStore.put("llm.gateway.fallback.count", 0);
        TraceStore.put("llm.gateway.fallback.started", false);
        // Freeze the retrieval/prompt boundary once, including conversation order and source IDs.
        List<ChatMessage> frozen = List.copyOf(messages);
        // fallback이 구성된 요청은 primary가 요청 예산 전체를 독식하지 못하게
        // 진입 시점 잔여 예산의 일부만 primary 슬라이스로 스코프 부여한다.
        boolean fallbackConfigured = (fallbackSupplier != null || fallbackResolver != null || nextFallbackResolver != null)
                && fallbackGate.getAsBoolean();
        TimeBudget primaryBudget = null;
        long primarySliceMs = 0L;
        if (fallbackConfigured && initialBudget != null) {
            long remainingMs = Math.max(0L, initialBudget.remainingMillis());
            long sliceMs = (remainingMs * PRIMARY_SLICE_NUMERATOR) / PRIMARY_SLICE_DENOMINATOR;
            sliceMs = Math.max(sliceMs, Math.min(remainingMs, PRIMARY_SLICE_FLOOR_MS));
            if (sliceMs > 0L && sliceMs < remainingMs) {
                primarySliceMs = sliceMs;
                primaryBudget = initialBudget.cappedTo(sliceMs);
            }
        }
        TraceStore.put("llm.gateway.fallback.timeSliceAllocatedMs", primarySliceMs);
        int primaryAttemptTotalBefore = requestAttemptTotal();
        long primaryStartedNanos = System.nanoTime();
        Object primaryObservationBefore = TraceStore.get("llm.call.observation");
        try {
            ChatResponse response;
            if (primaryBudget != null) {
                TimeBudgetContext.set(primaryBudget);
                try {
                    response = invokeModel(primary, frozen, request);
                } finally {
                    // 슬라이스는 primary 호출 구간에만 적용하고 즉시 부모 예산으로 복원한다.
                    TimeBudgetContext.set(initialBudget);
                }
            } else {
                response = invokeModel(primary, frozen, request);
            }
            requireAnswer(response);
            recordAttempt(
                    "primary",
                    primaryRoute,
                    LlmFailureClass.NONE,
                    elapsedMs(primaryStartedNanos),
                    primaryAttemptTotalBefore);
            recordCompletion(response, primaryKey, 0, elapsedMs(primaryStartedNanos),
                    primaryObservationBefore);
            return response;
        } catch (RuntimeException ex) {
            if (!oauthApiOnlyPolicy || !fallbackAllowed(ex, classifyFailure(ex)))
                LlmResponseTerminalException.rethrowIfPresent(ex);
            if (hasGatewayReason(ex, "failover_exhausted")) throw ex;
            LlmFailureClass failureClass = classifyFailure(ex);
            // 자체 부여 슬라이스 만료로 발생한 TIMEOUT_SOFT만 재생 가능 목록에 추가한다(부모 소진·취소 시 제외).
            boolean parentStillAlive = initialBudget == null || (!initialBudget.cancelled() && !initialBudget.expired());
            boolean primarySliceExhausted = primaryBudget != null && primaryBudget.expired() && parentStillAlive;
            if (!parentStillAlive) {
                TraceStore.put("llm.gateway.fallback.skippedReason",
                        initialBudget.cancelled() ? "parent_budget_cancelled" : "request_deadline_exhausted");
                throw ex;
            }
            boolean sameRequestRetryAllowed = fallbackAllowed(ex, failureClass)
                    || (!oauthApiOnlyPolicy && primarySliceExhausted && failureClass == LlmFailureClass.TIMEOUT_SOFT
                            && !LlmGatewayFailureClassifier.isCancellation(ex)
                            && !LlmGatewayFailureClassifier.hasNonReplayableReason(ex));
            recordAttempt(
                    "primary",
                    primaryRoute,
                    failureClass,
                    elapsedMs(primaryStartedNanos),
                    primaryAttemptTotalBefore);
            // 429만 같은 route에서 1회 재시도(Retry-After 존중, 상한 내). 401/403/404는 0회.
            if (com.example.lms.llm.FocusAttemptBudget.current()!=null&&!com.example.lms.llm.FocusAttemptBudget.provenOutputFree(ex))throw ex;
            if (fallbackConfigured && !oauthApiOnlyPolicy && !rateLimitRetried
                    && com.example.lms.llm.FocusAttemptBudget.current()==null
                    && ChatFallbackPolicy.sameRouteRetries(failureClass) > 0
                    && !LlmGatewayFailureClassifier.isCancellation(ex)
                    && !LlmGatewayFailureClassifier.hasNonReplayableReason(ex, apiFirstPolicy)) {
                rateLimitRetried = true;
                // Keep the full server cooldown; skip this retry when the wait cannot fit the cap.
                long delayMs = ChatFallbackPolicy.retryAfterDelayMs(ex, Long.MAX_VALUE);
                TimeBudget retryBudget = TimeBudgetContext.get();
                if (delayMs <= ChatFallbackPolicy.RATE_LIMIT_BACKOFF_CAP_MS
                        && (retryBudget == null || retryBudget.remainingMillis() > delayMs)) {
                    TraceStore.put("llm.gateway.fallback.rateLimitBackoffMs", delayMs);
                    LOG.info("[AWX][fallback] purpose=chat from={} to={} httpStatus={} errorClass={} attempt=same_route_retry",
                            com.example.lms.trace.SafeRedactor.traceLabelOrFallback(primaryKey, "unknown"),
                            com.example.lms.trace.SafeRedactor.traceLabelOrFallback(primaryKey, "unknown"),
                            ChatFallbackPolicy.httpStatusOf(ex), failureClass.name());
                    try {
                        Thread.sleep(delayMs);
                        Object retryObservationBefore = TraceStore.get("llm.call.observation");
                        ChatResponse retried = invokeModel(primary, frozen, request);
                        requireAnswer(retried);
                        recordAttempt("primary", primaryRoute, LlmFailureClass.NONE,
                                elapsedMs(primaryStartedNanos), primaryAttemptTotalBefore);
                        recordCompletion(retried, primaryKey, 0, elapsedMs(primaryStartedNanos),
                                retryObservationBefore);
                        return retried;
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        throw ex;
                    } catch (RuntimeException retryFailure) {
                        TraceStore.put("llm.gateway.fallback.rateLimitRetryFailed", true);
                        ex = retryFailure;
                        failureClass = classifyFailure(retryFailure);
                        sameRequestRetryAllowed = fallbackConfigured && (fallbackAllowed(retryFailure, failureClass)
                                || (primaryBudget != null && primaryBudget.expired()
                                        && failureClass == LlmFailureClass.TIMEOUT_SOFT
                                        && !LlmGatewayFailureClassifier.isCancellation(retryFailure)
                                        && !LlmGatewayFailureClassifier.hasNonReplayableReason(retryFailure)));
                        recordAttempt("primary", primaryRoute, failureClass,
                                elapsedMs(primaryStartedNanos), primaryAttemptTotalBefore);
                        if (breadcrumbs != null) {
                            breadcrumbs.publishFailure(primaryKey, failureClass, retryFailure);
                        }
                    }
                }
            }
            TraceStore.put("llm.gateway.fallbackAware.primaryFailure", failureClass.name());
            if (failureClass == LlmFailureClass.MODEL_MISSING) {
                // 404/deprecation = provider가 모델을 제거 — 전환 성패와 무관하게 ERROR 1회.
                LOG.error("[AWX][fallback][MODEL_GONE] route={} httpStatus={}",
                        com.example.lms.trace.SafeRedactor.traceLabelOrFallback(primaryKey, "unknown"),
                        ChatFallbackPolicy.httpStatusOf(ex));
            }
            if (apiFirstPolicy) TraceStore.put("llm.gateway.fallbackReason",
                    failureClass == LlmFailureClass.AUTH_MISSING ? "provider_auth_invalid"
                    : LlmGatewayFailureClassifier.hasQuotaFailure(ex) ? "provider_quota_exhausted"
                    : failureClass.name().toLowerCase(java.util.Locale.ROOT));
            else if (failureClass == LlmFailureClass.MODEL_MISSING)
                TraceStore.put("llm.gateway.fallbackReason", "model_missing");
            TraceStore.put("llm.gateway.fallbackAware.sameRequestRetry",
                    fallbackConfigured && sameRequestRetryAllowed);
            TraceStore.put("llm.gateway.fallbackAware.primarySliceExhausted", primarySliceExhausted);
            if (breadcrumbs != null) {
                breadcrumbs.publishFailure(primaryKey, failureClass, ex);
            }
            if (!fallbackConfigured || !sameRequestRetryAllowed) {
                if (failureClass == LlmFailureClass.EMBEDDING_DIM_MISMATCH) {
                    // 차원 불일치: 같은 인덱스 혼용 금지 — route 차단만 하고 재구축하지 않는다.
                    LOG.warn("[AWX][embed-provider] fallback_blocked_dim_mismatch route={} httpStatus={}",
                            com.example.lms.trace.SafeRedactor.traceLabelOrFallback(primaryKey, "unknown"),
                            ChatFallbackPolicy.httpStatusOf(ex));
                }
                if (fallbackConfigured && !LlmGatewayFailureClassifier.isCancellation(ex)
                        && !LlmGatewayFailureClassifier.hasNonReplayableReason(ex)
                        && java.util.Set.of(LlmFailureClass.HEALTH_DOWN, LlmFailureClass.PROVIDER_ERROR,
                                LlmFailureClass.TIMEOUT_SOFT, LlmFailureClass.STREAM_ERROR,
                                LlmFailureClass.RESPONSE_MODEL_UNVERIFIED).contains(failureClass)) {
                    LlmGatewayException uncertain=new LlmGatewayException("Provider execution is unconfirmed",
                            failureClass,"provider_execution_uncertain");
                    uncertain.initCause(ex);
                    throw uncertain;
                }
                throw ex;
            }
            Set<String> usedRoutes = new LinkedHashSet<>();
            if (primaryKey != null) usedRoutes.add(primaryKey);
            String lastFailedRouteKey = primaryKey;
            // provider-order 워터마크: 미등록 provider는 체인에 자유롭게 진입하지만
            // listed 위치를 옮기지 않으므로 마지막 local hop이 항상 열린다.
            int listedWatermark = -1;
            int primaryRank = ChatFallbackPolicy.providerRank(routeProviderLookup.apply(primaryKey), fallbackProviderOrder);
            if (primaryRank != Integer.MAX_VALUE) listedWatermark = primaryRank;
            // Separate opt-in contract: a completed non-device local 500 in an API-first chain.
            String initialProvider = apiFirstPolicy ? routeProviderLookup.apply(primaryKey) : null;
            boolean apiFirstLocalReplay = apiFirstPolicy && nextFallbackResolver != null
                    && initialProvider != null && !initialProvider.isBlank()
                    && "ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(initialProvider))
                    && failureClass == LlmFailureClass.HEALTH_DOWN && ChatFallbackPolicy.httpStatusOf(ex) == 500
                    && !LlmGatewayFailureClassifier.hasNonReplayableReason(ex)
                    && !hasGatewayReason(ex, "blank_response");
            // [WHY 2026-11-02] 분류된 장비급 로컬 손실(GPU_DEVICE_LOST/VRAM_OOM)에서 시작된
            // 비-API-first 바운디드 체인도 기존 local-origin 재생 허용과 동일한 연속 홉을
            // 허용한다 — 오리진의 미실행이 분류로 증명된 체인으로 한정하고, 연속 홉 자체는
            // 확정된 미실행 실패(localOriginDefiniteContinuation)에서만 진행한다.
            boolean localOriginDeviceReplay = !apiFirstPolicy && nextFallbackResolver != null
                    && "ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(routeProviderLookup.apply(primaryKey)))
                    && (failureClass == LlmFailureClass.GPU_DEVICE_LOST || failureClass == LlmFailureClass.VRAM_OOM)
                    && !LlmGatewayFailureClassifier.hasNonReplayableReason(ex);
            for (int fallbackNumber = 0; fallbackNumber < maxFallbackCalls; fallbackNumber++) {
            if (primaryAttemptTotalBefore >= 0 && requestAttemptTotal() - primaryAttemptTotalBefore >= 4) {
                TraceStore.put("llm.gateway.fallback.skippedReason", "attempt_limit");
                break;
            }
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            TimeBudget requestBudget = TimeBudgetContext.get();
            if (requestBudget != null) {
                long remainingMs = Math.max(0L, requestBudget.remainingMillis());
                TraceStore.put("llm.gateway.fallback.remainingMs", remainingMs);
                TraceStore.put("llm.gateway.fallback.started", false);
                if (remainingMs <= 0L) {
                    TraceStore.put("llm.gateway.fallback.skippedReason", "request_deadline_exhausted");
                    throw terminalFailure(ex);
                }
            }
            ResolvedFallback resolvedFallback = nextFallbackResolver == null ? resolveFallback(failureClass)
                    : nextFallbackResolver.resolve(failureClass, Set.copyOf(usedRoutes));
            com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
            if (resolvedFallback == null || resolvedFallback.model() == null) {
                TraceStore.put("llm.gateway.fallbackAware.sameRequestRetry", false);
                TraceStore.put("llm.gateway.fallback.started", false);
                TraceStore.put("llm.gateway.fallback.skippedReason", "no_eligible_fallback");
                throw terminalFailure(ex);
            }
            if (nextFallbackResolver != null && (resolvedFallback.routeKey() == null
                    || !usedRoutes.add(resolvedFallback.routeKey()))) {
                TraceStore.put("llm.gateway.fallback.skippedReason", "route_cycle");
                throw terminalFailure(ex);
            }
            // chat_fallback.order 강제: 역행(openai<-gemini 등) 전환은 건너뛴다.
            if (nextFallbackResolver != null && !fallbackProviderOrder.isEmpty()) {
                String fromProvider = routeProviderLookup.apply(lastFailedRouteKey);
                String toProvider = routeProviderLookup.apply(resolvedFallback.routeKey());
                int fromRank = ChatFallbackPolicy.providerRank(fromProvider, fallbackProviderOrder);
                if (fromRank != Integer.MAX_VALUE) listedWatermark = Math.max(listedWatermark, fromRank);
                // A classified local rejection may use the resolver-validated first fallback.
                // Admission reasons come from this failure, never a request-wide trace value.
                // [WHY 2026-10-25] Two admission families: typed local admission refusals carried on this
                // exception (SOFT_CIRCUIT_OPEN+local_contended, RATE_LIMIT_COOLDOWN+local_backend_busy) and
                // device-class losses (GPU_DEVICE_LOST/VRAM_OOM). fallbackNumber==0 on the primary key pins
                // both to the first hop; a stale llm.localEndpoint.selectionDecision trace must NOT
                // authorize escape (LlmRouterLocalContentionTest.staleBusyTraceCannotAuthorizeLocalTailEscape).
                boolean localRejectionEscape = fallbackNumber == 0 && Objects.equals(lastFailedRouteKey, primaryKey)
                        && (failureClass == LlmFailureClass.GPU_DEVICE_LOST || failureClass == LlmFailureClass.VRAM_OOM
                            || failureClass == LlmFailureClass.SOFT_CIRCUIT_OPEN && hasGatewayReason(ex, "local_contended")
                            || failureClass == LlmFailureClass.RATE_LIMIT_COOLDOWN && hasGatewayReason(ex, "local_backend_busy"))
                        && fromProvider != null && !fromProvider.isBlank()
                        && "ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(fromProvider))
                        && toProvider != null && !toProvider.isBlank()
                        // Second disjunct is deliberately narrow: toProvider may stay ollama_3090 only when
                        // the resolver proved a different device (validatedDeviceFallback) AND the failure
                        // is device-class. Dropping either conjunct re-admits generic local->local hops on
                        // contention/busy reasons (ConversateGatewayFailoverTest.deviceEscapeKeepsOtherProviderOrderTransitionsBlocked).
                        && (!"ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(toProvider))
                            || resolvedFallback.validatedDeviceFallback()
                                && (failureClass == LlmFailureClass.GPU_DEVICE_LOST || failureClass == LlmFailureClass.VRAM_OOM));
                if (apiFirstLocalReplay && (toProvider == null || toProvider.isBlank()
                        || ChatFallbackPolicy.providerRank(toProvider, fallbackProviderOrder) == Integer.MAX_VALUE)) {
                    TraceStore.put("llm.gateway.fallback.skippedReason", "provider_order");
                    throw terminalFailure(ex);
                }
                boolean replaySafeEscape = apiFirstLocalReplay && fallbackNumber == 0
                        && toProvider != null && !toProvider.isBlank()
                        && !"ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(toProvider))
                        && ChatFallbackPolicy.providerRank(toProvider, fallbackProviderOrder) != Integer.MAX_VALUE;
                // An admitted local-to-cloud escape starts a new forward-only API segment.
                // [WHY] -1 also lets the validated device fallback re-enter ollama_3090 once; the reset must
                // stay scoped to admitted escapes or every blocked hop would silently clear its fence.
                if (localRejectionEscape || replaySafeEscape) listedWatermark = -1;
                // 모델 스코프 실패(MODEL_MISSING)는 provider 건강을 깎지 않는다 — 같은
                // provider의 다른 모델 시도는 역행이 아니므로 워터마크를 움직이지 않는다.
                boolean sameProviderModelRetry = apiFirstPolicy
                        && failureClass == LlmFailureClass.MODEL_MISSING
                        && fromProvider != null && !fromProvider.isBlank()
                        && toProvider != null
                        && Objects.equals(ChatFallbackPolicy.normalizeProvider(fromProvider),
                                ChatFallbackPolicy.normalizeProvider(toProvider));
                // [WHY] Catch-all fence: unproven local->local hops, provider reversals and any later hop
                // still stop here. fallbackNumber-- refunds the skipped candidate so a refused resolver
                // pick does not burn one of maxFallbackCalls.
                boolean localOriginChainStep = localOriginDeviceReplay
                        && toProvider != null && !toProvider.isBlank()
                        && fromProvider != null && !fromProvider.isBlank()
                        && Objects.equals(ChatFallbackPolicy.normalizeProvider(fromProvider),
                                ChatFallbackPolicy.normalizeProvider(toProvider))
                        && !"ollama_3090".equals(ChatFallbackPolicy.normalizeProvider(toProvider));
                if (!localRejectionEscape && !replaySafeEscape && !sameProviderModelRetry && !localOriginChainStep
                        && ChatFallbackPolicy.providerRank(toProvider, fallbackProviderOrder) <= listedWatermark) {
                    TraceStore.put("llm.gateway.fallback.skippedReason", "provider_order");
                    LOG.info("[AWX][fallback] skipped from={} to={} errorClass={} reason=provider_order",
                            com.example.lms.trace.SafeRedactor.traceLabelOrFallback(lastFailedRouteKey, "unknown"),
                            com.example.lms.trace.SafeRedactor.traceLabelOrFallback(resolvedFallback.routeKey(), "unknown"),
                            failureClass.name());
                    fallbackNumber--;
                    continue;
                }
            }
            if (breadcrumbs != null) {
                breadcrumbs.publishFallback(
                        primaryKey,
                        resolvedFallback.routeKey(),
                        failureClass,
                        nextFallbackResolver == null ? "same_request_retry_once" : "bounded_provider_failover");
            }
            ChatModel fallback = resolvedFallback.model();
            if (requestBudget != null) {
                long remainingMs = Math.max(0L, requestBudget.remainingMillis());
                TraceStore.put("llm.gateway.fallback.remainingMs", remainingMs);
                if (remainingMs <= 0L) {
                    TraceStore.put("llm.gateway.fallback.started", false);
                    TraceStore.put("llm.gateway.fallback.skippedReason", "request_deadline_exhausted");
                    throw terminalFailure(ex);
                }
            }
            var focusAttempts=com.example.lms.llm.FocusAttemptBudget.current();
            if(focusAttempts!=null&&!focusAttempts.tryAcquire(oauthApiOnlyPolicy?"api_fallback":"provider_fallback")){
                TraceStore.put("llm.gateway.fallback.skippedReason","focus_attempt_budget_exhausted");
                throw terminalFailure(ex);
            }
            TraceStore.put("llm.gateway.fallback.started", true);
            TraceStore.put("llm.gateway.fallback.skippedReason", "none");
            TraceStore.put("llm.gateway.fallback.count", fallbackNumber + 1);
            TraceStore.put("llm.gateway.fallback.selectedRoute",
                    com.example.lms.trace.SafeRedactor.traceLabelOrFallback(resolvedFallback.routeKey(), "unknown"));
            TraceStore.put("llm.gateway.fallback.fromRoute",
                    com.example.lms.trace.SafeRedactor.traceLabelOrFallback(lastFailedRouteKey, "unknown"));
            LOG.info("[llm-failover] route={} fallbackCount={} cause={}",
                    com.example.lms.trace.SafeRedactor.traceLabelOrFallback(resolvedFallback.routeKey(), "unknown"),
                    fallbackNumber + 1, failureClass.name());
            LOG.info("[AWX][fallback] purpose=chat from={} to={} httpStatus={} errorClass={} attempt={}",
                    com.example.lms.trace.SafeRedactor.traceLabelOrFallback(lastFailedRouteKey, "unknown"),
                    com.example.lms.trace.SafeRedactor.traceLabelOrFallback(resolvedFallback.routeKey(), "unknown"),
                    ChatFallbackPolicy.httpStatusOf(ex), failureClass.name(), fallbackNumber + 1);
            if (failureClass == LlmFailureClass.MODEL_MISSING && fallbackNumber > 0) {
                LOG.error("[AWX][fallback][MODEL_GONE] from={} to={} httpStatus={}",
                        com.example.lms.trace.SafeRedactor.traceLabelOrFallback(lastFailedRouteKey, "unknown"),
                        com.example.lms.trace.SafeRedactor.traceLabelOrFallback(resolvedFallback.routeKey(), "unknown"),
                        ChatFallbackPolicy.httpStatusOf(ex));
            }
            ModelRuntimeHealthTracker.RequestAttemptRoute fallbackRoute = resolvedFallback.route();
            int fallbackAttemptTotalBefore = requestAttemptTotal();
            long fallbackStartedNanos = System.nanoTime();
            try (var providerAttempt=com.example.lms.llm.FocusAttemptBudget.providerScope(true)) {
                com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
                Object fallbackObservationBefore = TraceStore.get("llm.call.observation");
                ChatResponse response = invokeModel(fallback, frozen, request);
                requireAnswer(response);
                recordAttempt(
                        "fallback",
                        fallbackRoute,
                        LlmFailureClass.NONE,
                        elapsedMs(fallbackStartedNanos),
                        fallbackAttemptTotalBefore);
                TraceStore.put("llm.gateway.fallback.latencyMs", elapsedMs(fallbackStartedNanos));
                recordCompletion(response, resolvedFallback.routeKey(), fallbackNumber + 1,
                        elapsedMs(primaryStartedNanos), fallbackObservationBefore);
                try { maskedFallbackReporter.accept(primaryKey, resolvedFallback.routeKey()); }
                catch (RuntimeException ignored) { TraceStore.put("llm.gateway.fallback.maskedReportFailed", true); }
                return response;
            } catch (RuntimeException fallbackFailure) {
                LlmResponseTerminalException.rethrowIfPresent(fallbackFailure);
                if (hasGatewayReason(fallbackFailure, "failover_exhausted")) throw fallbackFailure;
                if (LlmGatewayFailureClassifier.isCancellation(fallbackFailure)) throw fallbackFailure;
                if (LlmGatewayFailureClassifier.hasNonReplayableReason(fallbackFailure, apiFirstPolicy)) throw fallbackFailure;
                // This local-origin replay permission never admits auth/rate retries or generic API 5xx.
                if (apiFirstLocalReplay && (classifyFailure(fallbackFailure) != LlmFailureClass.HEALTH_DOWN
                        || ChatFallbackPolicy.httpStatusOf(fallbackFailure) != 503
                        || LlmGatewayFailureClassifier.hasNonReplayableReason(fallbackFailure)
                        || hasGatewayReason(fallbackFailure, "blank_response")))
                    throw terminalFailure(fallbackFailure, true);
                recordAttempt(
                        "fallback",
                        fallbackRoute,
                        classifyFailure(fallbackFailure),
                        elapsedMs(fallbackStartedNanos),
                        fallbackAttemptTotalBefore);
                LlmFailureClass fbClass = classifyFailure(fallbackFailure);
                // [WHY 2026-11-03] 미확정 클라우드 실패(전달된 5xx·모호한 타임아웃/스트림)는
                // 다음 홉으로 재생하지 않는다 — 실행 여부가 증명된 실패(연결단 HEALTH_DOWN,
                // 401/403 인증 거절, 확정 429)만 연속 홉을 허용한다. provider_execution_uncertain
                // 계열은 재생 불가로 남는다(LlmGatewayFailureClassifier).
                // 2026-11-03 user-ratified no-resend-after-dispatch rule:
                // docs/agents-rules/DEMO1-NO-RESEND-AFTER-DISPATCH-20261103.md
                if (nextFallbackResolver == null || !(fallbackAllowed(fallbackFailure, fbClass)
                        || oauthApiOnlyPolicy && paidRejectionBeforeOutput(fallbackFailure, fbClass)
                        || localOriginDeviceReplay && localOriginDefiniteContinuation(fallbackFailure, fbClass)))
                    throw terminalFailure(fallbackFailure, true);
                ex = fallbackFailure;
                failureClass = classifyFailure(fallbackFailure);
                lastFailedRouteKey = resolvedFallback.routeKey();
            }
            }
            throw terminalFailure(ex);
        }
    }

    /** Forward the full request; a legacy list-only delegate keeps its original entry point. */
    private static ChatResponse invokeModel(ChatModel model, List<ChatMessage> messages, ChatRequest request) {
        try(var providerAttempt=com.example.lms.llm.FocusAttemptBudget.providerScope(false)){
        if (request == null || messages == null || messages.isEmpty()) {
            return model.chat(messages);
        }
        try {
            return model.chat(frozenRequestMessages(request, messages));
        } catch (RuntimeException failure) {
            if (isMissingDoChatContract(failure)) {
                return model.chat(messages);
            }
            throw failure;
        }
        }
    }

    /** The request must carry the frozen conversation; a caller-mutated list can empty it mid-chain. */
    private static ChatRequest frozenRequestMessages(ChatRequest request, List<ChatMessage> frozen) {
        if (request.messages() == frozen) {
            return request;
        }
        ChatRequest.Builder builder = ChatRequest.builder().messages(frozen);
        if (request.parameters() != null) {
            builder.parameters(request.parameters());
        }
        return builder.build();
    }

    static boolean isMissingDoChatContract(RuntimeException failure) {
        if (failure == null
                || failure.getClass() != RuntimeException.class
                || !"Not implemented".equals(failure.getMessage())) {
            return false;
        }
        // Only the interface-default doChat produces this exact throw before any
        // transport; a provider error raised inside a real doChat must propagate.
        StackTraceElement[] frames = failure.getStackTrace();
        return frames.length > 0
                && "dev.langchain4j.model.chat.ChatModel".equals(frames[0].getClassName())
                && "doChat".equals(frames[0].getMethodName());
    }

    private static void requireAnswer(ChatResponse response) {
        com.example.lms.service.chat.ChatRunExecutionContext.throwIfCancelled();
        if (response == null || response.aiMessage() == null || (!response.aiMessage().hasToolExecutionRequests()
                && (response.aiMessage().text() == null || response.aiMessage().text().isBlank())))
            throw new LlmGatewayException("Provider returned no answer", LlmFailureClass.PROVIDER_ERROR, "blank_response");
    }

    private static void recordCompletion(ChatResponse response, String route, int fallbacks, long latencyMs,
            Object observationBeforeCall) {
        // Per-call identity: only an observation stored during this exact call
        // may supply provider/routeId. Equal model names cannot prove call
        // identity, so a same-model stale observation must not leak forward.
        Object observedNow = TraceStore.get("llm.call.observation");
        var successful = observedNow instanceof com.example.lms.dto.GenerationObservation fresh
                && fresh != observationBeforeCall ? fresh : null;
        Object reason = TraceStore.get("llm.gateway.fallbackReason");
        if (reason == null && fallbacks > 0) reason = TraceStore.get("llm.gateway.fallbackAware.primaryFailure");
        com.example.lms.dto.GenerationObservation.capture(response,
                successful != null ? successful.observedProvider() : null,
                successful != null && successful.routeId() != null ? successful.routeId() : route,
                fallbacks, reason instanceof String s ? s : null).store();
        String label = com.example.lms.trace.SafeRedactor.traceLabelOrFallback(route, "unknown");
        TraceStore.put("llm.gateway.selectedRoute", label);
        TraceStore.put("llm.gateway.latencyMs", latencyMs);
        Object requestAttempts = TraceStore.get("llm.gateway.attemptCount");
        TraceStore.put("llm.gateway.attemptCount", requestAttempts instanceof Number count
                ? Math.max(count.intValue(), fallbacks + 1) : fallbacks + 1);
        TraceStore.put("llm.gateway.fallback.succeeded", fallbacks > 0);
        LOG.info("[llm-failover] route={} fallbackCount={} outcome=success latencyMs={}", label, fallbacks, latencyMs);
    }

    private RuntimeException terminalFailure(RuntimeException failure) {
        return terminalFailure(failure, false);
    }

    private RuntimeException terminalFailure(RuntimeException failure, boolean fallbackAttempted) {
        if (nextFallbackResolver == null && !fallbackAttempted) return failure;
        LlmGatewayException exhausted = new LlmGatewayException("Bounded inference routes exhausted",
                classifyFailure(failure), "failover_exhausted");
        exhausted.initCause(failure);
        // getCause()는 원본 실패 그대로 유지한다(재생 안전성 호출자가 식별자로 검사).
        // 분류된 공개 코드만 체인 꼬리에 붙여 streamFailureCode가 도달하게 한다.
        com.example.lms.llm.ModelSelectionException classified =
                com.example.lms.llm.ModelSelectionException.failure(failure);
        if (classified != failure) {
            Throwable tail = failure;
            boolean alreadyLinked = false;
            for (int depth = 0; depth < 19 && tail.getCause() != null && tail.getCause() != tail; depth++) {
                tail = tail.getCause();
                if (tail == classified) {
                    alreadyLinked = true;
                    break;
                }
            }
            if (!alreadyLinked && tail.getCause() == null) {
                try {
                    tail.initCause(classified);
                } catch (IllegalStateException alreadyCaused) {
                    TraceStore.put("llm.gateway.fallbackAware.classifiedCauseAttached", false);
                }
            }
        }
        return exhausted;
    }

    private static boolean paidRejectionBeforeOutput(Throwable failure, LlmFailureClass failureClass) {
        int status = ChatFallbackPolicy.httpStatusOf(failure);
        if (failureClass == LlmFailureClass.RATE_LIMIT_COOLDOWN) {
            return status == 429 || hasGatewayReason(failure, "responses_http_429")
                    || hasGatewayReason(failure, "retry_after_cooldown");
        }
        return status < 0 && (hasGatewayReason(failure, "responses_connect_rejected")
                || LlmGatewayFailureClassifier.isProvenConnectFailure(failure));
    }

    private boolean fallbackAllowed(Throwable failure, LlmFailureClass failureClass) {
        if (oauthApiOnlyPolicy) {
            if (LlmGatewayFailureClassifier.isCancellation(failure)) return false;
            // Explicit access denials outrank coarse quota labels, including in nested causes.
            Set<String> accessDenials = Set.of("blocked_api_access",
                    "subscription_sharing_user_not_eligible", "subscription_sharing_unsupported_capability",
                    "subscription_sharing_route_not_supported", "subscription_sharing_invalid_user",
                    "subscription_sharing_user_unavailable", "chatpass_v2_scope_not_authorized",
                    "invalid_authorization_context", "chatgpt_oauth_owner_mismatch", "chatgpt_oauth_scope_missing");
            Throwable cause = failure;
            for (int depth = 0; cause != null && depth < 16; depth++) {
                if (cause instanceof LlmGatewayException gateway
                        && gateway.reasonCode() != null && accessDenials.contains(gateway.reasonCode())) return false;
                if (cause instanceof LlmResponseTerminalException response && response.providerCode() != null
                        && accessDenials.contains(response.providerCode())) return false;
                Throwable next = cause.getCause();
                if (next == cause) return false;
                cause = next;
            }
            if (cause != null) return false;
            LlmResponseTerminalException terminal = LlmResponseTerminalException.find(failure);
            return terminal != null && (terminal.partialText() == null || terminal.partialText().isBlank())
                    && "failed".equals(terminal.status()) && terminal.incompleteReason() == null
                    && (terminal.metadata().tokenUsage() == null
                            || terminal.metadata().tokenUsage().outputTokenCount() == null
                            || terminal.metadata().tokenUsage().outputTokenCount() == 0)
                    && (terminal.providerCode() == null
                            || LlmGatewayFailureClassifier.MODEL_MISSING_ERROR_CODES.contains(terminal.providerCode())
                            || Set.of("insufficient_quota", "credit_balance_exhausted", "spend_limit_exceeded",
                                    "subscription_sharing_usage_limit_exceeded",
                                    "subscription_sharing_usage_unavailable").contains(terminal.providerCode()))
                    && Set.of("chatgpt_oauth_http_401", "chatgpt_oauth_http_403", "chatgpt_oauth_http_404",
                            "chatgpt_oauth_http_429", "chatgpt_oauth_credential_unavailable",
                            "chatgpt_oauth_refresh_failed", "chatgpt_oauth_not_configured",
                            "chatgpt_oauth_not_registered", "chatgpt_oauth_usage_recheck_required",
                            "chatgpt_oauth_connect_rejected")
                            .contains(terminal.reasonCode())
                    && Set.of(LlmFailureClass.AUTH_MISSING, LlmFailureClass.RATE_LIMIT_COOLDOWN, LlmFailureClass.HEALTH_DOWN,
                            LlmFailureClass.MODEL_MISSING).contains(failureClass);
        }
        if (apiFirstPolicy) {
            if (LlmGatewayFailureClassifier.isCancellation(failure)
                    || LlmGatewayFailureClassifier.hasNonReplayableReason(failure, true)) return false;
            return java.util.Set.of(LlmFailureClass.AUTH_MISSING, LlmFailureClass.HEALTH_DOWN,
                    LlmFailureClass.TIMEOUT_SOFT, LlmFailureClass.RATE_LIMIT_COOLDOWN,
                    LlmFailureClass.SOFT_CIRCUIT_OPEN, LlmFailureClass.GPU_DEVICE_LOST,
                    LlmFailureClass.VRAM_OOM, LlmFailureClass.MODEL_MISSING).contains(failureClass);
        }
        return sameRequestFallbackAllowed(failure, failureClass);
    }

    private LlmFailureClass classifyFailure(Throwable failure) {
        if (failure instanceof LlmGatewayException gatewayFailure) {
            return gatewayFailure.failureClass();
        }
        return classifier.classify(failure);
    }

    private ModelRuntimeHealthTracker.RequestAttemptRoute fallbackRoute() {
        if (fallbackRouteSupplier == null) {
            return null;
        }
        try {
            return fallbackRouteSupplier.get();
        } catch (RuntimeException ignored) {
            TraceStore.put(
                    ROUTE_RESOLUTION_FAILURE_REASON_KEY,
                    ROUTE_RESOLUTION_FAILURE_REASON);
            incrementRouteResolutionFailureCount();
            return null;
        }
    }

    private ResolvedFallback resolveFallback(LlmFailureClass failureClass) {
        if (fallbackResolver != null) {
            return fallbackResolver.apply(failureClass);
        }
        if (fallbackSupplier == null) {
            return null;
        }
        ChatModel fallback = fallbackSupplier.get();
        return fallback == null
                ? null
                : new ResolvedFallback(fallback, fallbackKey, fallbackRoute());
    }

    private static void incrementRouteResolutionFailureCount() {
        TraceStore.context().compute(ROUTE_RESOLUTION_FAILURE_COUNT_KEY, (key, current) -> {
            long prior = current instanceof Number number
                    ? Math.max(0L, number.longValue())
                    : 0L;
            return prior == Long.MAX_VALUE ? Long.MAX_VALUE : prior + 1L;
        });
    }

    private void recordAttempt(
            String role,
            ModelRuntimeHealthTracker.RequestAttemptRoute route,
            LlmFailureClass failureClass,
            long elapsedMs,
            int attemptTotalBefore) {
        if (healthTracker == null || route == null || !hasMatchingTimelineContext()) {
            return;
        }
        if (attemptTotalBefore >= 0
                && healthTracker.currentThreadRequestAttemptTotal(requestTimelineId) > attemptTotalBefore) {
            return;
        }
        LlmFailureClass failure = failureClass == null ? LlmFailureClass.UNKNOWN : failureClass;
        String outcome = failure == LlmFailureClass.NONE
                ? "success"
                : failure == LlmFailureClass.CANCELLED_NEUTRAL ? "cancelled" : "failed";
        healthTracker.recordRequestAttempt(
                requestTimelineId,
                role,
                route,
                outcome,
                failure.name().toLowerCase(java.util.Locale.ROOT),
                attemptTerminalClass(failure),
                elapsedMs);
    }

    private int requestAttemptTotal() {
        if (healthTracker == null || !hasMatchingTimelineContext()) {
            return -1;
        }
        return healthTracker.currentThreadRequestAttemptTotal(requestTimelineId);
    }

    private boolean hasMatchingTimelineContext() {
        if (requestTimelineId == null || requestTimelineId.isBlank()) {
            return false;
        }
        Object current = TraceStore.get(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY);
        return current != null && requestTimelineId.equals(String.valueOf(current));
    }

    private static String attemptTerminalClass(LlmFailureClass failureClass) {
        return switch (failureClass) {
            case NONE -> "success";
            case MODEL_MISSING -> "model_unavailable";
            case TIMEOUT_SOFT -> "timeout";
            case CANCELLED_NEUTRAL -> "cancelled";
            case AUTH_MISSING, BAD_REQUEST, CONTEXT_TOO_SMALL, EMBEDDING_DIM_MISMATCH,
                    LOCAL_UNSUPPORTED_MANAGED_RAG, DISABLED -> "configuration_error";
            default -> "error";
        };
    }

    private static long elapsedMs(long startedNanos) {
        return Math.max(0L, (System.nanoTime() - startedNanos) / 1_000_000L);
    }

    private static boolean sameRequestFallbackAllowed(Throwable failure, LlmFailureClass failureClass) {
        if (LlmGatewayFailureClassifier.isCancellation(failure)
                || LlmGatewayFailureClassifier.hasNonReplayableReason(failure)) return false;
        // Classified device rejection means the runner could not start generation.
        // Generic HTTP errors, timeouts and zero tokens still do not prove non-execution.
        return failureClass == LlmFailureClass.GPU_DEVICE_LOST || failureClass == LlmFailureClass.VRAM_OOM
                || failureClass == LlmFailureClass.MODEL_MISSING
                || failureClass == LlmFailureClass.RATE_LIMIT_COOLDOWN && hasGatewayReason(failure,"local_backend_busy");
    }

    // [WHY 2026-11-03] 장비급 로컬-기원 체인의 연속 홉은 실행 미발생이 증명된 실패로
    // 한정한다: HTTP 응답이 없는 연결단 HEALTH_DOWN(미전송), 401/403 인증 거절(게이트
    // 거절), 확정 429(레이트 거절). 전달된 5xx·타임아웃·스트림 계열은 미확정이므로 제외.
    // 2026-11-03 user-ratified no-resend-after-dispatch rule:
    // docs/agents-rules/DEMO1-NO-RESEND-AFTER-DISPATCH-20261103.md
    private static boolean localOriginDefiniteContinuation(Throwable failure, LlmFailureClass failureClass) {
        if (LlmGatewayFailureClassifier.hasNonReplayableReason(failure)) {
            return false;
        }
        int httpStatus = ChatFallbackPolicy.httpStatusOf(failure);
        return failureClass == LlmFailureClass.HEALTH_DOWN && httpStatus < 0
                || failureClass == LlmFailureClass.AUTH_MISSING && (httpStatus == 401 || httpStatus == 403)
                || failureClass == LlmFailureClass.RATE_LIMIT_COOLDOWN && httpStatus == 429;
    }

    private static boolean hasGatewayReason(Throwable failure, String expectedReason) {
        Throwable current = failure;
        int depth = 0;
        while (current != null && depth++ < 20) {
            if (current instanceof LlmGatewayException gatewayFailure
                    && expectedReason.equals(gatewayFailure.reasonCode())) {
                return true;
            }
            Throwable next = current.getCause();
            if (next == current) {
                break;
            }
            current = next;
        }
        return false;
    }

    // [WHY 2026-10-25] validatedDeviceFallback is LlmRouterAspect's explicit proof that this fallback is a
    // different validated local device on the same provider; the only thing that licenses a same-provider
    // escape on GPU_DEVICE_LOST/VRAM_OOM. The 3-arg overload defaults it false so existing resolver sites
    // can never claim proof they did not compute; a TraceStore-ambient flag would reopen stale-trace
    // authorization (staleBusyTraceCannotAuthorizeLocalTailEscape).
    public record ResolvedFallback(
            ChatModel model,
            String routeKey,
            ModelRuntimeHealthTracker.RequestAttemptRoute route,
            boolean validatedDeviceFallback) {
        public ResolvedFallback(ChatModel model, String routeKey,
                ModelRuntimeHealthTracker.RequestAttemptRoute route) {
            this(model, routeKey, route, false);
        }
    }
}
