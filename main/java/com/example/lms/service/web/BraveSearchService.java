package com.example.lms.service.web;

import com.example.lms.search.policy.GrokPromotionDiscovery;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.config.ConfigValueGuards;
import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.search.TraceStore;
import com.example.lms.search.WebProviderTraceReasons;
import com.example.lms.search.policy.AdaptiveSearchQueryVariants;
import com.example.lms.search.provider.ReleaseFeaturePassage;
import com.example.lms.trace.LogCorrelation;
import com.example.lms.trace.SafeRedactor;
import jakarta.annotation.PostConstruct;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;
import org.springframework.http.client.ClientHttpRequestInterceptor;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.util.UriComponentsBuilder;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.ArrayList;

import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.NaverSearchService.SearchResult;
import java.time.LocalDate;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.TimeUnit;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpStatusCodeException;
import java.util.regex.Pattern;
import java.util.regex.Matcher;
import org.springframework.cache.annotation.Cacheable;
import org.springframework.cache.Cache;
import org.springframework.cache.CacheManager;
import org.springframework.beans.factory.annotation.Autowired;

/**
 * Thin synchronous Brave search client kept for backwards compatibility with
 * existing LMS controllers. For new code prefer the reactive
 * {@code com.acme.aicore.adapters.search.BraveSearchProvider}.
 *
 * <p>
 * Configuration resolution order for the API key:
 * </p>
 * <ol>
 * <li>BRAVE_API_KEY_FREE / gpt-search.brave.api-key-free (free lane)</li>
 * <li>BRAVE_API_KEY / gpt-search.brave.api-key (base lane)</li>
 * <li>Retired BRAVE_SUBSCRIPTION_TOKEN is not read</li>
 * </ol>
 */
@Service
public class BraveSearchService implements WebSearchProvider {

    // Normalize search query to avoid URI encoding issues (control chars, extra spaces, overly long queries)
    private static String sanitizeQuery(String q) {
        if (q == null) return "";
        String t = q.replaceAll("\\p{Cntrl}", " ").trim();
        t = t.replaceAll("\\s{2,}", " ");
        if (t.length() > 200) t = t.substring(0, 200);
        return t;
    }

    private static String safeHost(String value) {
        if (value == null || value.isBlank()) return "unknown";
        try {
            String host = URI.create(value.trim()).getHost();
            return host == null || host.isBlank() ? "unknown" : host;
        } catch (Exception ignore) {
            TraceStore.put("web.brave.suppressed.safeHost", true);
            TraceStore.put("web.brave.suppressed.safeHost.errorType",
                    SafeRedactor.traceLabelOrFallback(ignore.getClass().getSimpleName(), "unknown"));
            return "invalid";
        }
    }

    private static final Logger log = LoggerFactory.getLogger(BraveSearchService.class);

    /**
     * Guard to prevent calling cache.put(...) for the same key while Spring @Cacheable(sync=true)
     * is computing the value (Caffeine would throw "Recursive update").
     */
    private static final ThreadLocal<Integer> CACHEABLE_DEPTH = ThreadLocal.withInitial(() -> 0);

    private static void enterCacheableSection() {
        CACHEABLE_DEPTH.set(CACHEABLE_DEPTH.get() + 1);
    }

    private static void exitCacheableSection() {
        int d = CACHEABLE_DEPTH.get() - 1;
        if (d <= 0) {
            CACHEABLE_DEPTH.remove();
        } else {
            CACHEABLE_DEPTH.set(d);
        }
    }

    private static boolean isInCacheableSection() {
        try {
            return CACHEABLE_DEPTH.get() > 0;
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.cacheableDepth", true);
            TraceStore.put("web.brave.suppressed.cacheableDepth.errorType",
                    SafeRedactor.traceLabelOrFallback(ignore.getClass().getSimpleName(), "unknown"));
            return false;
        }
    }

    private static final com.fasterxml.jackson.databind.ObjectMapper MAPPER = new com.fasterxml.jackson.databind.ObjectMapper();

    // [Patch] Brave API 문서 기준: count 파라미터 최대값 20 (Stuff 0, 1, 2, 4 통합 의견 반영)
    private static final int BRAVE_MAX_TOPK = 20;
    private static final int MAX_SELECTED_EXTRA_PASSAGE_LENGTH = 325;
    private static final int MIN_RICHER_PASSAGE_MARGIN = 30;
    private static final Pattern DOCUMENTATION_OR_TECHNICAL_QUERY = Pattern.compile(
            "(?iu)\\b(?:api|docs?|documentation|reference|spec(?:ification)?|guide|manual|jdk|jvm|java|openjdk|jep|spring|gradle|maven|python|javascript|typescript|sql|https?|rest|json|xml|class(?:es)?|interfaces?|records?|enums?|methods?|constructors?|fields?|variables?|modules?|packages?|exceptions?|threads?|concurrency|collections?|streams?|generics?|annotations?|lambdas?|serialization|runtime|compiler|framework|library|algorithm|inheritance|overrid(?:e|ing)|overload(?:ing)?|instanceof|patterns?|switch|sealed|primitive|javadoc|bytecode)\\b"
                    + "|(?:문서|명세|사양|공식|기술|자바|클래스|인터페이스|레코드|열거|메서드|메소드|생성자|필드|변수|타입|모듈|패키지|예외|스레드|쓰레드|동시성|컬렉션|스트림|제네릭|애너테이션|어노테이션|람다|직렬화|컴파일러|런타임|프레임워크|라이브러리|알고리즘|상속|오버라이딩|오버로딩)");
    private static final Pattern QUERY_TERM_TOKEN = Pattern.compile("[\\p{L}\\p{N}]+");
    private static final java.util.Set<String> LOW_SIGNAL_QUERY_TERMS = java.util.Set.of(
            "what", "is", "are", "was", "were", "do", "does", "did", "how", "why", "when", "where",
            "which", "who", "whom", "can", "could", "should", "would", "the", "a", "an", "of", "in",
            "on", "for", "to", "from", "with", "without", "and", "or", "vs", "versus", "java", "python",
            "javascript", "typescript", "sql", "api", "doc", "docs", "documentation", "document", "reference",
            "spec", "specification", "official", "guide", "manual", "feature", "features",
            "chapter", "section", "using", "use", "used", "example", "examples", "explain", "meaning", "mean",
            "means", "tell", "show", "give", "define", "definition", "difference", "different", "between", "compare",
            "comparison", "please", "really", "actually", "say", "says", "state", "states", "describe", "describes",
            "mention", "mentions", "according", "jep", "jdk", "about", "into", "무엇", "어떻게", "왜", "언제", "어디",
            "어느", "공식", "문서", "명세", "사양", "자바", "기능", "설명", "예시", "사용", "의미", "대해",
            "관련", "차이", "비교", "알려", "보여", "정의");
    private static final java.util.Map<String, String> TECHNICAL_KOREAN_TERM_ALIASES = java.util.Map.ofEntries(
            java.util.Map.entry("클래스", "class"),
            java.util.Map.entry("인터페이스", "interface"),
            java.util.Map.entry("레코드", "record"),
            java.util.Map.entry("열거", "enum"),
            java.util.Map.entry("열거형", "enum"),
            java.util.Map.entry("타입", "type"),
            java.util.Map.entry("메서드", "method"),
            java.util.Map.entry("메소드", "method"),
            java.util.Map.entry("생성자", "constructor"),
            java.util.Map.entry("필드", "field"),
            java.util.Map.entry("변수", "variable"),
            java.util.Map.entry("모듈", "module"),
            java.util.Map.entry("패키지", "package"),
            java.util.Map.entry("예외", "exception"),
            java.util.Map.entry("스레드", "thread"),
            java.util.Map.entry("쓰레드", "thread"),
            java.util.Map.entry("동시성", "concurrency"),
            java.util.Map.entry("컬렉션", "collection"),
            java.util.Map.entry("스트림", "stream"),
            java.util.Map.entry("제네릭", "generic"),
            java.util.Map.entry("애너테이션", "annotation"),
            java.util.Map.entry("어노테이션", "annotation"),
            java.util.Map.entry("람다", "lambda"),
            java.util.Map.entry("직렬화", "serialization"),
            java.util.Map.entry("컴파일러", "compiler"),
            java.util.Map.entry("런타임", "runtime"),
            java.util.Map.entry("프레임워크", "framework"),
            java.util.Map.entry("라이브러리", "library"),
            java.util.Map.entry("알고리즘", "algorithm"),
            java.util.Map.entry("자료구조", "data structure"),
            java.util.Map.entry("규칙", "rule"),
            java.util.Map.entry("제한", "restriction"),
            java.util.Map.entry("초기화", "initialization"),
            java.util.Map.entry("선언", "declaration"),
            java.util.Map.entry("정의", "definition"),
            java.util.Map.entry("동작", "behavior"),
            java.util.Map.entry("보장", "guarantee"));
    private static final java.util.List<String> KOREAN_PARTICLE_SUFFIXES = java.util.List.of(
            "에서는", "에서", "으로는", "으로", "부터", "까지", "처럼", "이라고", "라고", "은", "는", "이", "가",
            "을", "를", "의", "에", "와", "과", "도", "만");

    @Value("${gpt-search.brave.api-key:${BRAVE_API_KEY:${GPT_SEARCH_BRAVE_API_KEY:}}}")
    private String apiKey;
    @Value("${gpt-search.brave.api-key-free:${BRAVE_API_KEY_FREE:${GPT_SEARCH_BRAVE_API_KEY_FREE:}}}")
    private String apiKeyFree;
    private boolean freeLaneConfigured;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.debug.ApiFailureRecorder apiFailureRecorder;

    @Value("${gpt-search.brave.base-url:${search.brave.base-url:https://api.search.brave.com/res/v1/web/search}}")
    private String baseUrl;

    @Value("${gpt-search.brave.enabled:${search.brave.enabled:true}}")
    private boolean configEnabled;

    @Value("${gpt-search.brave.timeout-ms:${search.brave.timeout-ms:3000}}")
    private int timeoutMs;

    private volatile long configuredRequestTimeoutMs = 3000L;

    @Value("${gpt-search.brave.adaptive.enabled:true}")
    private boolean adaptiveSearchEnabled = true;

    @Value("${gpt-search.brave.adaptive.max-queries:3}")
    private int adaptiveMaxQueries = 3;

    @Value("${gpt-search.brave.adaptive.max-overall-timeout-ms:3500}")
    private long adaptiveMaxOverallTimeoutMs = 3500L;

    @Value("${gpt-search.brave.adaptive.per-call-floor-ms:700}")
    private long adaptivePerCallFloorMs = 700L;

    // Align Brave client timeouts with the hybrid await deadline margin to avoid
    // systematic await_timeout races (Future.get vs IO/read timeout).
    @Value("${gpt-search.brave.timeout-margin-ms:${gpt-search.hybrid.await.deadline-margin-ms:120}}")
    private long timeoutMarginMs;

    private final RestTemplate restTemplate;
    private final BraveSearchProperties props;
    private final BraveQpsLimiter rateLimiter;
    private final double effectiveQpsLimit;
    private final AtomicInteger monthlyRemaining;
    private volatile LocalDate lastResetDate = LocalDate.now();
    private volatile boolean quotaExhausted = false;
    private volatile ai.abandonware.nova.orch.web.brave.BraveRateLimitState laneRateLimits =
            new ai.abandonware.nova.orch.web.brave.BraveRateLimitState();

    public void bindLaneRateLimitState(ai.abandonware.nova.orch.web.brave.BraveRateLimitState state) {
        laneRateLimits = java.util.Objects.requireNonNull(state);
    }

    public boolean hasIndependentKeyLanes() {
        return freeLaneConfigured && !ConfigValueGuards.isMissing(apiKey)
                && !java.util.Objects.equals(apiKeyFree, apiKey);
    }

    /** Identity is resolved from the token pinned before dispatch, never from current quota. */
    public String requestKeyLane(String token) {
        if (!hasIndependentKeyLanes()) return "legacy";
        if (java.util.Objects.equals(token, apiKeyFree)) return "free";
        if (java.util.Objects.equals(token, apiKey)) return "base";
        return "unknown";
    }

    private boolean baseLaneAvailable() {
        return hasIndependentKeyLanes()
                && !laneRateLimits.forLane("base").isBlocked(System.currentTimeMillis());
    }

    private boolean baseLaneQuotaAvailable() {
        return hasIndependentKeyLanes()
                && laneRateLimits.forLane("base").quotaExhaustedUntilEpochMs() <= System.currentTimeMillis();
    }

    public boolean hasUsableIndependentLane() {
        return configEnabled && hasIndependentKeyLanes() && (freeLaneActive() || baseLaneAvailable());
    }

    public String selectedKeyLane() {
        return !hasIndependentKeyLanes() ? "legacy" : freeLaneActive() ? "free" : "base";
    }

    public void recordLaneQuotaExhausted(String lane, long resetAtEpochMs) {
        laneRateLimits.forLane(lane).latchQuotaUntil(resetAtEpochMs);
        if ("free".equals(lane) || "legacy".equals(lane)) markQuotaExhausted();
        if (!configEnabled || !(freeLaneActive() || baseLaneQuotaAvailable())) {
            setOperationallyDisabled("quota_exhausted");
        }
        TraceStore.put("web.brave.providerDisabled", !isEnabled());
    }

    public void recordLaneCooldown(String lane, long untilEpochMs) {
        if (hasIndependentKeyLanes() && ("free".equals(lane) || "base".equals(lane))) {
            laneRateLimits.forLane(lane).cooldownUntilEpochMs().accumulateAndGet(untilEpochMs, Math::max);
        } else {
            cooldownUntilEpochMs.accumulateAndGet(untilEpochMs, Math::max);
        }
    }

    private long startCooldown(LaneReservation lane, long waitMs) {
        if (!hasIndependentKeyLanes()) return startCooldown(waitMs);
        long duration = Math.min(MAX_429_COOLDOWN_MS, Math.max(0L, waitMs));
        recordLaneCooldown(requestKeyLane(lane.token()), System.currentTimeMillis() + duration);
        return duration;
    }
    // Provider-evidence exhaustion (X-RateLimit-Remaining: 0 on a response, or
    // the external interceptor latch) is distinct from local reservation
    // accounting: a late slot release must not unlatch it.
    private volatile boolean providerReportedExhausted = false;

    // [Fix] 429 fail-soft + cool-down to prevent request storms.
    private static final long DEFAULT_429_COOLDOWN_MS = 2000L;
    private static final long MAX_429_COOLDOWN_MS = 30_000L;

    // Local QPS backoff cap: keep it short by default to avoid large p95 spikes.
    // Can be raised indirectly by setting gpt-search.brave.local-cooldown-ms above this cap.
    private static final long MAX_LOCAL_COOLDOWN_MS = 2_000L;
    private final java.util.concurrent.atomic.AtomicLong cooldownUntilEpochMs = new java.util.concurrent.atomic.AtomicLong(
            0L);

    // Sanity guards: avoid runaway/stuck cooldowns that can bias providers by excessive SKIPs.
    private final java.util.concurrent.atomic.AtomicLong lastCooldownUntilObserved = new java.util.concurrent.atomic.AtomicLong(0L);
    private final java.util.concurrent.atomic.AtomicLong lastCooldownCheckEpochMs = new java.util.concurrent.atomic.AtomicLong(0L);
    private final java.util.concurrent.atomic.AtomicLong lastCooldownRemainingObserved = new java.util.concurrent.atomic.AtomicLong(0L);

    // Local (client-side) QPS rate-limit streak tracking (RATE_LIMIT_LOCAL).
    // Used to apply exponential backoff + jitter so callers do not spin in a tight retry loop.
    private final java.util.concurrent.atomic.AtomicInteger localRateLimitStreak = new java.util.concurrent.atomic.AtomicInteger(0);
    private final java.util.concurrent.atomic.AtomicLong lastLocalRateLimitAtEpochMs = new java.util.concurrent.atomic.AtomicLong(0L);

    private boolean enabled;
    private volatile String disabledReason = "";

    public record QuotaReservation(boolean managed, boolean reserved,
            java.util.concurrent.atomic.AtomicBoolean settled) {
        public static QuotaReservation unmanaged() {
            return new QuotaReservation(false, false, new java.util.concurrent.atomic.AtomicBoolean(true));
        }

        public static QuotaReservation denied() {
            return new QuotaReservation(true, false, new java.util.concurrent.atomic.AtomicBoolean(true));
        }

        public static QuotaReservation granted() {
            return new QuotaReservation(true, true, new java.util.concurrent.atomic.AtomicBoolean(false));
        }

        public boolean allowed() {
            return !managed || reserved;
        }
    }

    /**
     * Request-scoped lane+quota pair: the wire token is pinned to the lane the
     * quota reservation was accounted under. Re-evaluating freeLaneActive()
     * after tryReserveFreeTierQuota() can flip mid-request when this call
     * consumed the last FREE slot (quotaExhausted becomes true), which
     * previously sent the BASE key - or none - for a FREE-billed request.
     */
    public record LaneReservation(String token, boolean freeLane, QuotaReservation reservation) {
        public static LaneReservation unmanaged(String token) {
            return new LaneReservation(token, false, QuotaReservation.unmanaged());
        }
    }

    // Optional: read-through cache access (cache-only escape hatch)
    @Autowired(required = false)
    private CacheManager cacheManager;

    @Autowired(required = false)
    private NightmareBreaker nightmareBreaker;

    @Autowired(required = false)
    private ProviderCredentialResolver credentialResolver;

    public BraveSearchService(BraveSearchProperties props) {
        this.props = props;
        this.restTemplate = new RestTemplate();
        // Brave free-tier commonly enforces 1 QPS. Clamp configured QPS to a safer
        // ceiling.
        double configuredQps = props.qpsLimit();
        double effectiveQps = Math.min(Math.max(0.1, configuredQps), 0.8d);
        if (configuredQps > effectiveQps) {
            log.info("[Brave] qpsLimit clamped from {} to {} to respect provider rate limits", configuredQps,
                    effectiveQps);
        }
        this.rateLimiter = new BraveQpsLimiter(effectiveQps);
        this.effectiveQpsLimit = effectiveQps;
        this.monthlyRemaining = new AtomicInteger(props.monthlyQuota());
    }

    @PostConstruct
    void init() {
        if (!configEnabled) {
            enabled = false;
            disabledReason = "disabled_by_config";
            log.info("[ProviderGuard] Brave disabled (config flag off){}", LogCorrelation.suffix());
            return;
        }

        ProviderCredentialResolver resolver = credentialResolver;
        if (resolver != null) {
            ProviderCredentialResolver.Resolution resolution = resolver.resolve(
                    ProviderCredentialResolver.Provider.BRAVE);
            apiKey = resolution.valueOrNull();
            ProviderCredentialResolver.Resolution free = resolver.resolveBraveFree();
            apiKeyFree = free.valueOrNull();
        }
        freeLaneConfigured = !ConfigValueGuards.isMissing(apiKeyFree);
        if (ConfigValueGuards.isMissing(apiKey) && !freeLaneConfigured) {
            enabled = false;
            disabledReason = "missing_brave_api_key";
            log.warn("[AWX2AF2][search][brave] provider disabled enabled=false hasKey=false sourceName=brave.api-key disabledReason={}{}",
                    disabledReason, LogCorrelation.suffix());
            log.warn("[ProviderGuard] Brave: 키 없음으로 disable (missing api key){}", LogCorrelation.suffix());
            return;
        } else {
            enabled = true;
            disabledReason = "";
            log.info("[Brave] API key loaded successfully laneFree={} laneBase={}",
                    freeLaneConfigured, !ConfigValueGuards.isMissing(apiKey));
            log.debug("[Brave] Config: baseUrlHost={} baseUrlHash={} timeout={}ms",
                    safeHost(baseUrl), SafeRedactor.hashValue(baseUrl), timeoutMs);

            // [FIX-E1] Timeout (connect/read) + fail-soft 안정화
            // - RestTemplate 기본 설정은 무기한 대기 가능 → cancel/connection leak 패턴 유발
            // - IMPORTANT: align provider I/O timeout with Hybrid await budgets to avoid
            //   systematic await_timeout(outer Future.get) when the inner call times out later.
            try {
                // Keep a small safety floor but do NOT force 4s when the system budgets 3~3.7s.
                long effectiveTimeoutMs = timeoutMs;
                if (timeoutMarginMs > 0L && timeoutMs > 0) {
                    effectiveTimeoutMs = Math.max(2500L, (long) timeoutMs - Math.max(0L, timeoutMarginMs));
                } else {
                    effectiveTimeoutMs = Math.max(2500L, (long) timeoutMs);
                }
                int t = (int) effectiveTimeoutMs;
                configuredRequestTimeoutMs = t;
                SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
                rf.setConnectTimeout(t);
                rf.setReadTimeout(t);
                this.restTemplate.setRequestFactory(rf);
                log.info(
                        "[Brave] RestTemplate timeouts set: {}ms (connect/read) [timeoutMs={}, marginMs={}]",
                        t,
                        timeoutMs,
                        timeoutMarginMs);
            } catch (Exception e) {
                log.warn("[AWX][search][brave] timeout configuration failed failureReason={} errorType={} baseUrlHost={} timeoutMs={} timeoutMarginMs={}",
                        "timeout-config-error",
                        SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"),
                        safeHost(baseUrl),
                        timeoutMs,
                        timeoutMarginMs);
            }

            this.lastResetDate = LocalDate.now();
            int quota = props.monthlyQuota();
            if (quota > 0) {
                this.monthlyRemaining.set(quota);
                log.info("[Brave] Local monthly quota initialized to {}", quota);
            } else {
                log.info("[Brave] Local monthly quota disabled (monthly-quota <= 0)");
            }
        }
    }

    @Override
    public boolean isEnabled() {
        return enabled;
    }

    /**
     * Returns the last known disable reason (best-effort).
     */
    public String disabledReason() {
        return disabledReason;
    }

    public BraveQpsLimiter rateLimiter() {
        return rateLimiter;
    }

    public java.util.concurrent.atomic.AtomicLong cooldownUntilEpochMs() {
        return cooldownUntilEpochMs;
    }

    public AtomicInteger monthlyRemaining() {
        return monthlyRemaining;
    }

    public boolean isQuotaExhausted() {
        return quotaExhausted;
    }

    public void resetQuotaForMonthRollover(LocalDate today) {
        LocalDate effectiveToday = today == null ? LocalDate.now() : today;
        if (effectiveToday.getYear() == lastResetDate.getYear()
                && effectiveToday.getMonthValue() == lastResetDate.getMonthValue()) {
            return;
        }
        monthlyRemaining.set(Math.max(0, props.monthlyQuota()));
        quotaExhausted = false;
        providerReportedExhausted = false;
        lastResetDate = effectiveToday;
        laneRateLimits.clearLaneLimits();
        clearOperationalDisableIfQuota();
    }

    public void markQuotaExhausted() {
        // External latch set on provider evidence (monthly remaining = 0
        // observed by the response interceptor) — not local accounting.
        providerReportedExhausted = true;
        markQuotaExhaustedAndDisable("quota_exhausted");
    }

    public void clearQuotaExhausted() {
        quotaExhausted = false;
        providerReportedExhausted = false;
    }

    public QuotaReservation tryReserveFreeTierQuota() {
        resetQuotaForMonthRollover(LocalDate.now());
        if (props.monthlyQuota() <= 0) {
            return QuotaReservation.unmanaged();
        }
        if (!enabled || quotaExhausted) {
            traceFreeTierQuota(monthlyRemaining.get(), quotaExhausted, disabledReason);
            return QuotaReservation.denied();
        }

        while (true) {
            int current = monthlyRemaining.get();
            if (current <= 0) {
                markQuotaExhaustedAndDisable("quota_exhausted");
                return QuotaReservation.denied();
            }

            int next = current - 1;
            if (monthlyRemaining.compareAndSet(current, next)) {
                if (next <= 0) {
                    markQuotaExhaustedAndDisable("quota_exhausted");
                } else {
                    traceFreeTierQuota(next, false, "");
                }
                return QuotaReservation.granted();
            }
        }
    }

    public void completeFreeTierQuota(QuotaReservation reservation, HttpHeaders headers, boolean successfulResponse) {
        completeFreeTierQuota(reservation, headers, successfulResponse, false);
    }

    public void completeFreeTierQuotaAfter429(QuotaReservation reservation, String errorBody) {
        if ("QUOTA_LIMITED".equals(providerErrorCode(errorBody))) {
            completeFreeTierQuota(reservation, null, false, true);
        } else {
            releaseFreeTierQuota(reservation);
        }
    }

    public void completeQuotaAfter402(LaneReservation laneReservation, String errorBody) {
        String errorCode = providerErrorCode(errorBody);
        if (!"PAYMENT_REQUIRED".equals(errorCode) && !"QUOTA_LIMITED".equals(errorCode)) {
            if (laneReservation != null) releaseFreeTierQuota(laneReservation.reservation());
            return;
        }
        String lane = laneReservation == null ? "legacy" : requestKeyLane(laneReservation.token());
        if (laneReservation != null) {
            boolean freeOrLegacy = "free".equals(lane) || "legacy".equals(lane);
            completeFreeTierQuota(laneReservation.reservation(), null, false, freeOrLegacy);
        }
        recordLaneQuotaExhausted(lane,
                ai.abandonware.nova.orch.web.brave.BraveRateLimitState.computeNextMonthStartUtcEpochMs(
                        System.currentTimeMillis()));
    }

    private static String providerErrorCode(String errorBody) {
        if (errorBody == null || errorBody.length() > 4096) return null;
        try {
            var response = MAPPER.readTree(errorBody);
            return response == null ? null : response.path("error").path("code").textValue();
        } catch (com.fasterxml.jackson.core.JsonProcessingException invalidBody) {
            return null;
        }
    }

    private void completeFreeTierQuota(QuotaReservation reservation, HttpHeaders headers, boolean successfulResponse,
                                       boolean providerReportedMonthlyExhaustion) {
        if (reservation == null || !reservation.reserved() || props.monthlyQuota() <= 0) {
            return;
        }
        if (!reservation.settled().compareAndSet(false, true)) {
            return;
        }

        Integer providerRemaining = parseMonthlyRemainingHeader(headers, "complete");
        if (providerReportedMonthlyExhaustion || (providerRemaining != null && providerRemaining <= 0)) {
            providerReportedExhausted = true;
            monthlyRemaining.set(0);
            markQuotaExhaustedAndDisable("quota_exhausted");
            return;
        }

        if (!successfulResponse) {
            refundReservedSlot();
            return;
        }

        if (providerRemaining != null) {
            reconcileProviderRemaining(providerRemaining);
        } else {
            int remaining = monthlyRemaining.get();
            if (remaining <= 0) {
                markQuotaExhaustedAndDisable("quota_exhausted");
            } else {
                traceFreeTierQuota(remaining, false, "");
            }
        }
    }

    public void releaseFreeTierQuota(QuotaReservation reservation) {
        if (reservation == null || !reservation.reserved() || props.monthlyQuota() <= 0) {
            return;
        }
        if (!reservation.settled().compareAndSet(false, true)) {
            return;
        }
        refundReservedSlot();
    }

    private void refundReservedSlot() {
        int cap = Math.max(0, props.monthlyQuota());
        while (true) {
            int current = monthlyRemaining.get();
            int next = Math.min(cap, current + 1);
            if (monthlyRemaining.compareAndSet(current, next)) {
                if (next > 0 && !providerReportedExhausted) {
                    // A refunded slot clears local-accounting exhaustion.
                    // A provider-reported latch must survive until
                    // clearQuotaExhausted() or the month rollover — the
                    // provider, not our slot count, owns that state.
                    quotaExhausted = false;
                    if (isQuotaDisabledReason(disabledReason)) {
                        clearOperationalDisableIfQuota();
                    }
                }
                traceFreeTierQuota(next, quotaExhausted, disabledReason);
                return;
            }
        }
    }

    public void reconcileProviderRemaining(long providerMonthlyRemaining) {
        if (props.monthlyQuota() <= 0) {
            return;
        }
        int bounded = (int) Math.min(Math.max(0L, providerMonthlyRemaining), (long) props.monthlyQuota());
        monthlyRemaining.updateAndGet(current -> Math.min(Math.max(0, current), bounded));
        int remaining = monthlyRemaining.get();
        if (bounded <= 0) {
            // Provider says the monthly quota is exhausted — provider evidence.
            providerReportedExhausted = true;
            markQuotaExhaustedAndDisable("quota_exhausted");
        } else {
            // Provider says quota remains: any earlier provider-reported latch
            // is superseded; a still-zero local count is local exhaustion only.
            providerReportedExhausted = false;
            if (remaining <= 0) {
                markQuotaExhaustedAndDisable("quota_exhausted");
            } else {
                quotaExhausted = false;
                clearOperationalDisableIfQuota();
                traceFreeTierQuota(remaining, false, "");
            }
        }
    }

    public void setOperationallyDisabled(String reason) {
        String current = disabledReason == null ? "" : disabledReason;
        if (current.startsWith("missing_api_key")
                || current.startsWith("missing BRAVE search token")
                || current.startsWith("disabled_by_config")) {
            return;
        }
        enabled = false;
        disabledReason = reason == null ? "disabled" : reason;
    }

    public void clearOperationalDisableIfQuota() {
        String current = disabledReason == null ? "" : disabledReason;
        if (isQuotaDisabledReason(current)) {
            enabled = true;
            disabledReason = "";
        }
    }

    public void applyRestTemplateTimeout(long timeoutMs) {
        long clamped = Math.max(200L, Math.min(60_000L, timeoutMs));
        configuredRequestTimeoutMs = clamped;
        SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
        rf.setConnectTimeout((int) clamped);
        rf.setReadTimeout((int) clamped);
        restTemplate.setRequestFactory(rf);
    }

    private static boolean isRequestBudgetExhausted() {
        TimeBudget requestBudget = TimeBudgetContext.get();
        return requestBudget != null && requestBudget.remainingMillis() <= 0L;
    }

    private RestTemplate requestScopedTemplateForCurrentBudget() {
        TimeBudget requestBudget = TimeBudgetContext.get();
        if (requestBudget == null) {
            return restTemplate;
        }

        long remainingMs = requestBudget.remainingMillis();
        if (remainingMs <= 0L) {
            return null;
        }

        long effectiveTimeoutMs = Math.max(1L, Math.min(configuredRequestTimeoutMs, remainingMs));
        SimpleClientHttpRequestFactory requestFactory = new SimpleClientHttpRequestFactory();
        requestFactory.setConnectTimeout((int) effectiveTimeoutMs);
        requestFactory.setReadTimeout((int) effectiveTimeoutMs);

        RestTemplate requestTemplate = new RestTemplate(requestFactory);
        requestTemplate.setInterceptors(new ArrayList<>(restTemplate.getInterceptors()));
        requestTemplate.setMessageConverters(new ArrayList<>(restTemplate.getMessageConverters()));
        requestTemplate.setErrorHandler(restTemplate.getErrorHandler());
        return requestTemplate;
    }

    private BraveSearchResult requestBudgetExhaustedResult(String query, int requestedCount, long t0Ns) {
        return requestBudgetExhaustedResult(query, requestedCount, t0Ns, "request_budget_exhausted");
    }

    private BraveSearchResult requestBudgetExhaustedResult(String query, int requestedCount, long t0Ns, String reason) {
        long elapsedMs = Math.max(0L, (System.nanoTime() - t0Ns) / 1_000_000L);
        if ("request_budget_exhausted".equals(reason)) TraceStore.put("web.brave.requestBudgetExhausted", true);
        traceBraveFailure(query, requestedCount, -1, reason, false, false, null, elapsedMs);
        return new BraveSearchResult(
                java.util.List.of(),
                BraveSearchResult.Status.EXCEPTION,
                null,
                0L,
                reason,
                elapsedMs);
    }

    public boolean addRestTemplateInterceptorIfAbsent(ClientHttpRequestInterceptor interceptor) {
        if (interceptor == null) return false;
        List<ClientHttpRequestInterceptor> interceptors = new ArrayList<>(restTemplate.getInterceptors());
        for (ClientHttpRequestInterceptor existing : interceptors) {
            if (existing != null && existing.getClass().equals(interceptor.getClass())) {
                return false;
            }
        }
        interceptors.add(0, interceptor);
        restTemplate.setInterceptors(interceptors);
        return true;
    }

    /**
     * Expose Brave cooldown state for upstream orchestration.
     * <p>
     * When Brave is rate-limited (HTTP 429), this service enters a cooldown window
     * and will short-circuit searches to empty. Upstream components may prefer to
     * skip scheduling Brave calls entirely to reduce thread & connection churn.
     */
    public boolean isCoolingDown() {
        if (hasIndependentKeyLanes()) return cooldownRemainingMs() > 0L;
        long now = System.currentTimeMillis();
        return now < cooldownUntilEpochMs.get();
    }

    /** Remaining cooldown time (ms). Returns 0 if not cooling down. */
    public long cooldownRemainingMs() {
        if (hasIndependentKeyLanes()) {
            long now = System.currentTimeMillis();
            if (hasUsableIndependentLane()) return 0L;
            long free = quotaExhausted ? Long.MAX_VALUE
                    : Math.max(0L, laneRateLimits.forLane("free").cooldownUntilEpochMs().get() - now);
            long base = laneRateLimits.forLane("base").quotaExhaustedUntilEpochMs() > now
                    ? Long.MAX_VALUE
                    : Math.max(0L, laneRateLimits.forLane("base").cooldownUntilEpochMs().get() - now);
            long remaining = Math.min(free, base);
            return remaining == Long.MAX_VALUE ? 0L : remaining;
        }
        long now = System.currentTimeMillis();
        long until = cooldownUntilEpochMs.get();
        long remaining = Math.max(0L, until - now);

        // Hard cap: guard against a prior bug or external drift that leaves cooldown far in the future.
        // This protects operations from long SKIP streaks that bias provider selection.
        if (remaining > MAX_429_COOLDOWN_MS) {
            long clampedUntil = now + MAX_429_COOLDOWN_MS;
            cooldownUntilEpochMs.set(clampedUntil);
            TraceStore.put("web.brave.cooldown.sanity.clamped", true);
            TraceStore.put("web.brave.cooldown.sanity.prevRemainingMs", remaining);
            TraceStore.put("web.brave.cooldown.sanity.newRemainingMs", MAX_429_COOLDOWN_MS);
            remaining = MAX_429_COOLDOWN_MS;
        }

        // "Stuck" guard: if time is moving but remaining is not decreasing (and until hasn't changed),
        // reset to the conservative cap to avoid infinite cooldown.
        long prevUntil = lastCooldownUntilObserved.getAndSet(until);
        long prevNow = lastCooldownCheckEpochMs.getAndSet(now);
        long prevRemaining = lastCooldownRemainingObserved.getAndSet(remaining);
        if (prevNow > 0L && until == prevUntil && (now - prevNow) > 1500L) {
            // An inactive or expired timer stays at zero across idle polls.
            if (remaining > 0L && remaining >= prevRemaining) {
                long resetUntil = now + MAX_429_COOLDOWN_MS;
                cooldownUntilEpochMs.set(resetUntil);
                TraceStore.put("web.brave.cooldown.sanity.stuck", true);
                TraceStore.put("web.brave.cooldown.sanity.stuck.prevRemainingMs", prevRemaining);
                TraceStore.put("web.brave.cooldown.sanity.stuck.nowRemainingMs", remaining);
                remaining = MAX_429_COOLDOWN_MS;
            }
        }

        return remaining;
    }

    /**
     * Execute a Brave web search and return parsed snippets. Raw JSON is parsed
     * inside this service and should not be forwarded into LLM prompt context.
     */
    @Override
    @Cacheable(value = "webSearchCache",
            key = "T(com.example.lms.service.web.BraveSearchService).searchCacheKey(#query, #topK)", sync = true)
    public List<String> search(String query, int topK) {
        enterCacheableSection();
        try {
            return searchSnippets(query, topK);
        } finally {
            exitCacheableSection();
        }
    }


    /**
     * Cache-only escape hatch.
     *
     * <p>Reads from the same {@code webSearchCache} used by {@link #search(String, int)}
     * without invoking Brave's API. This is used by upstream fail-soft logic to avoid
     * empty-merge starvation when providers are rate-limited / breaker-open.</p>
     *
     * <p>Never triggers computation: if there is no cache entry it returns empty.</p>
     */
    public List<String> searchCacheOnly(String query, int topK) {
        try {
            if (cacheManager == null || query == null || query.isBlank() || topK <= 0) {
                return List.of();
            }
            Cache cache = cacheManager.getCache("webSearchCache");
            if (cache == null) {
                return List.of();
            }

            // Try the exact key first (must match @Cacheable key)
            List<String> hit = getCached(cache, query, topK);

            // Some callers clamp k to [5..20]; probe that too to improve hit-rate.
            int k2 = Math.min(Math.max(topK, 5), BRAVE_MAX_TOPK);
            if ((hit == null || hit.isEmpty()) && k2 != topK) {
                hit = getCached(cache, query, k2);
            }

            // Also probe the sanitized variant (cache keys are caller-provided).
            String safeQuery = sanitizeQuery(query);
            if ((hit == null || hit.isEmpty()) && safeQuery != null && !safeQuery.isBlank() && !safeQuery.equals(query)
                    && freshnessWindow(query).equals(freshnessWindow(safeQuery))) {
                hit = getCached(cache, safeQuery, topK);
                if ((hit == null || hit.isEmpty()) && k2 != topK) {
                    hit = getCached(cache, safeQuery, k2);
                }
            }

            if (hit == null || hit.isEmpty()) {
                try {
                    TraceStore.putIfAbsent("web.brave.cacheOnly.miss", true);
                } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheOnly.missTrace", true); BraveSearchTraceSuppressions.trace("cacheOnly.missTrace", ignore); }
                return List.of();
            }

            // Defensive: enforce limit and remove blanks
            java.util.LinkedHashSet<String> dedup = new java.util.LinkedHashSet<>();
            for (String s : hit) {
                if (s == null || s.isBlank()) continue;
                dedup.add(s);
                if (dedup.size() >= topK) break;
            }
            List<String> out = new java.util.ArrayList<>(dedup);

            try {
                TraceStore.put("web.brave.cacheOnly.hit", true);
                TraceStore.put("web.brave.cacheOnly.hit.count", out.size());
                TraceStore.put("web.brave.cacheOnly.hit.topK", topK);
            } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheOnly.hitTrace", true); BraveSearchTraceSuppressions.trace("cacheOnly.hitTrace", ignore); }

            return out;
        } catch (Throwable t) {
            try {
                TraceStore.putIfAbsent("web.brave.cacheOnly.error", "cache_only_failed");
            } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheOnly.errorTrace", true); BraveSearchTraceSuppressions.trace("cacheOnly.errorTrace", ignore); }
            return List.of();
        }
    }

    private static List<String> getCached(Cache cache, String query, int topK) {
        try {
            String key = searchCacheKey(query, topK);
            Cache.ValueWrapper vw = cache.get(key);
            if (vw == null) {
                return null;
            }
            Object v = vw.get();
            if (v instanceof List<?> l) {
                java.util.ArrayList<String> out = new java.util.ArrayList<>(l.size());
                for (Object o : l) {
                    if (o == null) continue;
                    out.add(String.valueOf(o));
                }
                return out;
            }
            return null;
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.cacheOnly.getCached", true);
            return null;
        }
    }

    /**
     * Seed Brave results into the same "webSearchCache" used by @Cacheable search().
     *
     * <p>Why: some orchestration paths call {@link #searchWithMeta(String, int)} directly
     * (not the @Cacheable wrapper), causing cache-only rescue to miss and produce
     * empty-merge starvation.
     *
     * <p>We only seed when we have non-empty snippets, and we never overwrite an
     * existing non-empty cache entry.
     */
    private void seedWebSearchCache(String originalQuery, String safeQuery, int topK, List<String> snippets) {
        try {
            if (cacheManager == null || topK <= 0 || snippets == null || snippets.isEmpty()) {
                return;
            }

            // Avoid recursive cache updates when @Cacheable(sync=true) is computing this key.
            if (isInCacheableSection()) {
                try {
                    TraceStore.put("web.brave.cacheSeed.suppressed", true);
                    TraceStore.inc("web.brave.cacheSeed.suppressed.count");
                } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheSeed.suppressedTrace", true); BraveSearchTraceSuppressions.trace("cacheSeed.suppressedTrace", ignore); }
                return;
            }
            Cache cache = cacheManager.getCache("webSearchCache");
            if (cache == null) {
                return;
            }

            // Clean & cap to improve stability of cached payloads.
            java.util.ArrayList<String> cleaned = new java.util.ArrayList<>();
            for (String s : snippets) {
                if (s == null || s.isBlank()) continue;
                cleaned.add(s);
                if (cleaned.size() >= topK) break;
            }
            if (cleaned.isEmpty()) {
                return;
            }

            java.util.LinkedHashSet<String> keys = new java.util.LinkedHashSet<>();
            if (originalQuery != null && !originalQuery.isBlank()) {
                keys.add(searchCacheKey(originalQuery, topK));
            }
            if (safeQuery != null && !safeQuery.isBlank()
                    && freshnessWindow(originalQuery).equals(freshnessWindow(safeQuery))) {
                keys.add(searchCacheKey(safeQuery, topK));
            }

            for (String key : keys) {
                if (key == null || key.isBlank()) continue;
                boolean hasNonEmpty = false;
                try {
                    Cache.ValueWrapper vw = cache.get(key);
                    if (vw != null) {
                        Object v = vw.get();
                        if (v instanceof List<?> l && !l.isEmpty()) {
                            hasNonEmpty = true;
                        }
                    }
                } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheSeed.cacheRead", true); BraveSearchTraceSuppressions.trace("cacheSeed.cacheRead", ignore); }
                if (hasNonEmpty) {
                    continue;
                }
                try {
                    cache.put(key, cleaned);
                } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheSeed.cacheWrite", true); BraveSearchTraceSuppressions.trace("cacheSeed.cacheWrite", ignore); }
            }

            try {
                TraceStore.put("web.brave.cacheSeeded", true);
                TraceStore.put("web.brave.cacheSeeded.count", cleaned.size());
                TraceStore.put("web.brave.cacheSeeded.topK", topK);
            } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheSeed.seededTrace", true); BraveSearchTraceSuppressions.trace("cacheSeed.seededTrace", ignore); }
        } catch (Throwable ignore) { TraceStore.put("web.brave.suppressed.cacheSeed.outer", true); BraveSearchTraceSuppressions.trace("cacheSeed.outer", ignore); }
    }


    /**
     * Brave 검색을 메타 정보와 함께 수행한다.
     * - 기존 search()는 하위 호환을 위해 snippets만 반환 (cacheable)
     * - 이 메서드는 "0건"이 "실패"인지 "정상 0건"인지 구분 가능하도록 status를 포함한다.
     */
    public BraveSearchResult searchWithMeta(String query, int limit) {
        long t0 = System.nanoTime();
        return searchWithMetaInternal(query, limit, t0);
    }

    private BraveSearchResult searchWithMetaInternal(String query, int limit, long t0Ns) {
        BraveSearchResult base = searchWithMetaSingle(query, limit, System.nanoTime());
        int requestedTopK = (limit > 0 ? limit : 5);
        int topK = Math.min(requestedTopK, BRAVE_MAX_TOPK);
        List<String> baseSnippets = base == null || base.snippets() == null ? List.of() : base.snippets();
        boolean promotionDiscovery = GrokPromotionDiscovery.matches(query);
        TraceStore.put("web.brave.promotionDiscovery.active", promotionDiscovery);
        TraceStore.put("web.brave.promotionDiscovery.reason", promotionDiscovery
                ? "base_not_eligible" : "not_applicable");

        if (!shouldRunBraveAdaptive(query, base)) {
            traceBraveAdaptiveSkipped(isBoundedHybridRoute()
                            ? "bounded-route"
                            : baseSnippets.isEmpty() ? "base-not-eligible" : "base-sufficient",
                    baseSnippets.size(), baseSnippets.size());
            return base;
        }

        String safeQuery = sanitizeQuery(query);
        AdaptiveSearchQueryVariants.Plan plan = planBraveVariants(safeQuery, List.of(safeQuery), baseSnippets.isEmpty(), false);
        List<String> plannedQueries = plan.queries();
        traceBraveAdaptive(plan, baseSnippets.size(), baseSnippets.size());

        if (plannedQueries.size() <= 1) {
            if (promotionDiscovery) TraceStore.put("web.brave.promotionDiscovery.reason", "expansion_disabled_or_budget_limited");
            return base;
        }

        if (promotionDiscovery) TraceStore.put("web.brave.promotionDiscovery.reason",
                baseSnippets.isEmpty() ? "base_empty" : "base_results_not_exhaustive");
        long deadlineNs = (promotionDiscovery ? t0Ns : System.nanoTime())
                + Math.max(1L, plan.budgetMs()) * 1_000_000L;
        java.util.LinkedHashSet<String> merged = new java.util.LinkedHashSet<>();
        for (String snippet : baseSnippets) {
            if (snippet == null || snippet.isBlank()) {
                continue;
            }
            merged.add(snippet);
            if (merged.size() >= topK) {
                break;
            }
        }

        List<List<String>> promotionLanes = new ArrayList<>();
        String baseFreshness = freshnessWindow(query);
        long lastBraveCallNs = System.nanoTime();
        for (String variant : plannedQueries.subList(1, plannedQueries.size())) {
            if (!baseFreshness.isEmpty() && !baseFreshness.equals(freshnessWindow(variant))) continue;
            if (!promotionDiscovery && merged.size() >= topK) {
                break;
            }
            long remainingMs = (deadlineNs - System.nanoTime()) / 1_000_000L;
            if (remainingMs < Math.max(1L, adaptivePerCallFloorMs)) {
                traceBraveAdaptiveSkipped("budget", merged.size(), merged.size());
                break;
            }

            if (!waitForBraveAdaptivePermitWindow(lastBraveCallNs, deadlineNs)) {
                traceBraveAdaptiveSkipped("budget", merged.size(), merged.size());
                break;
            }
            BraveSearchResult variantResult = searchWithMetaSingle(variant, topK, System.nanoTime());
            lastBraveCallNs = System.nanoTime();
            if (variantResult == null) {
                continue;
            }
            if (variantResult.status() == BraveSearchResult.Status.HTTP_429
                    || variantResult.status() == BraveSearchResult.Status.COOLDOWN
                    || variantResult.status() == BraveSearchResult.Status.RATE_LIMIT_LOCAL
                    || variantResult.status() == BraveSearchResult.Status.DISABLED) {
                traceBraveAdaptiveSkipped("provider-gated", merged.size(), merged.size());
                break;
            }
            if (variantResult.status() != BraveSearchResult.Status.OK) {
                if (promotionDiscovery) break;
                continue;
            }
            if (promotionDiscovery) {
                promotionLanes.add(variantResult.snippets());
                continue;
            }
            for (String snippet : variantResult.snippets()) {
                if (snippet == null || snippet.isBlank()) {
                    continue;
                }
                merged.add(snippet);
                if (merged.size() >= topK) {
                    break;
                }
            }
        }

        promotionLanes.add(baseSnippets);
        List<String> snippets = promotionDiscovery
                ? GrokPromotionDiscovery.mergeEvidence(promotionLanes, topK) : new ArrayList<>(merged);
        if (!snippets.isEmpty()) {
            seedWebSearchCache(query, safeQuery, topK, snippets);
        }
        long elapsedMs = Math.max(0L, (System.nanoTime() - t0Ns) / 1_000_000L);
        traceBraveAdaptive(plan, snippets.size(), snippets.size());
        return BraveSearchResult.ok(snippets, elapsedMs);
    }

    /** One client-exchange attempt owns its fields; shared scalar trace values are never read back. */
    private static final class BraveAttemptObservation {
        private static final String ROWS = "web.brave.attempt.runs";
        private final java.util.Map<String, Object> parent;
        private final java.util.Map<String, Object> attemptContext;
        private final java.util.Map<String, Object> row = new java.util.LinkedHashMap<>();
        private final long startedNs = System.nanoTime();
        private final com.example.lms.debug.ApiFailureRecorder recorder;
        private String errorBody;

        private BraveAttemptObservation(String query, com.example.lms.debug.ApiFailureRecorder recorder) {
            this.recorder = recorder;
            parent = TraceStore.context();
            attemptContext = TraceStore.searchContext(parent, "providerAttemptId");
            row.putAll(TraceStore.searchCorrelation(attemptContext));
            row.put("provider", "brave");
            row.put("queryHash", SafeRedactor.hashValue(query));
            row.put("countScope", "single_response_snippet_list");
            row.put("clientAttemptObserved", true);
            row.put("clientAttemptBoundary", "resttemplate_exchange");
            row.put("providerReceiptObserved", false);
            row.put("startedAtEpochMs", System.currentTimeMillis());
            row.put("outcome", "UNKNOWN");
            TraceStore.installContext(attemptContext);
            try {
                var pending = new java.util.LinkedHashMap<>(row);
                pending.put("failureClass", "RESPONSE_NOT_OBSERVED");
                TraceStore.append(ROWS, pending);
            } catch (RuntimeException unavailableTraceSink) {
                TraceStore.put("web.brave.traceSink.unavailable", unavailableTraceSink.getClass().getSimpleName());
            }
            for (String key : java.util.List.of("httpStatus", "returnedCount", "afterFilterCount", "failureReason")) row.put(key, "unknown");
        }

        private static BraveAttemptObservation start(String query, com.example.lms.debug.ApiFailureRecorder recorder) {
            try { return new BraveAttemptObservation(query, recorder); }
            catch (RuntimeException unavailableContext) { TraceStore.put("web.brave.attemptContext.unavailable", unavailableContext.getClass().getSimpleName()); return null; }
        }

        private void received(int httpStatus) {
            row.put("httpStatus", httpStatus);
            row.put("providerReceiptObserved", true);
        }

        private void completed(BraveSearchResult result, String failureReason) {
            row.put("outcome", result.status().name());
            row.put("failureReason", failureReason);
            if (result.httpStatus() != null) {
                if ("unknown".equals(row.get("httpStatus"))) row.put("httpStatus", result.httpStatus());
                row.put("providerReceiptObserved", true);
            }
            if (result.status() == BraveSearchResult.Status.OK) {
                int count = result.snippets() == null ? 0 : result.snippets().size();
                row.put("returnedCount", count);
                row.put("afterFilterCount", count);
            }
        }

        private void close() {
            try {
                if (recorder != null) {
                    String reason = java.util.Objects.toString(row.get("failureReason"), "unknown");
                    String terminalReason = "OK".equals(row.get("outcome")) ? "NONE" : switch (reason) {
                        case "timeout" -> "TIMEOUT_OR_BUDGET";
                        case "json-parse-error", "blank-response" -> "PARSE_ERROR";
                        case "cancelled" -> "CANCELLED_NEUTRAL";
                        case "transport-error" -> "TRANSPORT_ERROR";
                        case "unknown" -> "UNKNOWN";
                        default -> "PROVIDER_ERROR";
                    };
                    var terminal = recorder.recordSearchTerminal("brave", "web",
                            java.util.Objects.toString(row.get("providerAttemptId"), null),
                            row.get("httpStatus") instanceof Number value ? value.intValue() : 0,
                            terminalReason, errorBody, true, Boolean.TRUE.equals(row.get("providerReceiptObserved")));
                    if (terminal.recoveredAt() != null) row.put("recoveredAt", terminal.recoveredAt());
                }
            } catch (RuntimeException unavailableIncidentSink) {
                log.warn("[Brave API] terminal incident recording unavailable errorType={}",
                        unavailableIncidentSink.getClass().getSimpleName());
            } finally {
                errorBody = null;
            }
            try {
                row.put("finishedAtEpochMs", System.currentTimeMillis());
                row.put("elapsedMs", Math.max(0L, (System.nanoTime() - startedNs) / 1_000_000L));
                // The captured context rejects updates after the search returns.
                var finished = java.util.Map.copyOf(row);
                attemptContext.compute(ROWS, (key, current) -> replaceAttempt(current, finished));
            } catch (RuntimeException unavailableTraceSink) {
                TraceStore.put("web.brave.traceSink.unavailable", unavailableTraceSink.getClass().getSimpleName());
                // A closed observation sink must never replace the provider outcome.
                return;
            } finally {
                TraceStore.installContext(parent);
            }
        }

        private static Object replaceAttempt(Object current, java.util.Map<String, Object> finished) {
            Object attemptId = finished.get("providerAttemptId");
            if (attemptId == null || !(current instanceof java.util.List<?> rows)) return current;
            for (int index = 0; index < rows.size(); index++) {
                if (rows.get(index) instanceof java.util.Map<?, ?> row && attemptId.equals(row.get("providerAttemptId"))) {
                    var updated = new java.util.ArrayList<Object>(rows);
                    updated.set(index, finished);
                    return java.util.List.copyOf(updated);
                }
            }
            return current;
        }
    }

    private static BraveSearchResult observeBraveResult(BraveAttemptObservation attempt, BraveSearchResult result, String failureReason) {
        if (attempt != null) attempt.completed(result, failureReason);
        return result;
    }

    private BraveSearchResult searchWithMetaSingle(String query, int limit, long t0Ns) {
        String safeQuery = sanitizeQuery(query);
        int requestedTopK = (limit > 0 ? limit : 5);
        int topK = Math.min(requestedTopK, BRAVE_MAX_TOPK);
        if (safeQuery.isBlank()) {
            // Downstream safety pin: explicit skip tag (do NOT call providers).
            logSkipOnce("SKIP_EMPTY_QUERY", "blank_query");
            traceBraveCounts(safeQuery, topK, 0, 0, false, "blank_query");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.OK, 200, 0L, "blank query",
                    elapsedMs);
        }
        if (!com.example.lms.service.rag.SelfAskSearchBudget.tryQueryAlias(query, safeQuery)) return requestBudgetExhaustedResult(safeQuery, Math.max(1, limit), t0Ns, "query_alias_denied");

        if (!enabled || (quotaExhausted && ConfigValueGuards.isMissing(apiKey))) {
            String safeDisabledReason = safeDisabledReason(disabledReason, "disabled");
            if (!enabled) {
                logSkipOnce("PROVIDER_DISABLED", safeDisabledReason);
                TraceStore.put("web.brave.providerDisabled", true);
                TraceStore.put("web.brave.disabledReason", safeDisabledReason);
            }
            traceBraveCounts(safeQuery, topK, 0, 0, true,
                    !enabled ? safeDisabledReason : "quota_exhausted");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return BraveSearchResult.disabled(elapsedMs);
        }

        // Gate -1: cool-down after 429 to avoid retry storms.
        long cooldownRemaining = cooldownRemainingMs();
        if (cooldownRemaining > 0L) {
            traceBraveCounts(safeQuery, topK, 0, 0, false, "cooldown");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return BraveSearchResult.cooldown(cooldownRemaining, elapsedMs);
        }

        // Gate 0: Brave 비활성 / 로컬 월 쿼터 소진
        if (!enabled || (quotaExhausted && ConfigValueGuards.isMissing(apiKey))) {
            String safeDisabledReason = safeDisabledReason(disabledReason, "disabled");
            if (!enabled) {
                logSkipOnce("PROVIDER_DISABLED", safeDisabledReason);
                TraceStore.put("web.brave.providerDisabled", true);
                TraceStore.put("web.brave.disabledReason", safeDisabledReason);
            }
            traceBraveCounts(safeQuery, topK, 0, 0, true,
                    !enabled ? safeDisabledReason : "quota_exhausted");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return BraveSearchResult.disabled(elapsedMs);
        }

        if (isRequestBudgetExhausted()) {
            return requestBudgetExhaustedResult(safeQuery, topK, t0Ns);
        }

        // Gate 1: 달 바뀌면 월 카운터 리셋
        resetQuotaForMonthRollover(LocalDate.now());

        // Gate 2: 로컬 월 쿼터
        if (props.monthlyQuota() > 0 && monthlyRemaining.get() <= 0) {
            if (baseLaneAvailable()) {
                quotaExhausted = true;
                TraceStore.put("web.brave.keyLane", "base");
                TraceStore.put("web.brave.failoverReason", "quota_exhausted");
            } else if (baseLaneQuotaAvailable()) {
                quotaExhausted = true;
                long remainingMs = Math.max(0L,
                        laneRateLimits.forLane("base").cooldownUntilEpochMs().get() - System.currentTimeMillis());
                traceBraveCounts(safeQuery, topK, 0, 0, false, "cooldown");
                long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
                return BraveSearchResult.cooldown(remainingMs, elapsedMs);
            } else {
            markQuotaExhaustedAndDisable("quota_exhausted");

            // Treat quota exhaustion as a local "rate-limit" signal and apply a cooldown
            // to break tight retry loops (officialOnly / extraSearch can call Brave repeatedly).
            long cdMs = Math.min(MAX_429_COOLDOWN_MS, Math.max(5000L, props.cooldownMs()));
            startCooldown(cdMs);
            try {
                TraceStore.put("web.brave.quota.exhausted", true);
                TraceStore.put("web.brave.quota.cooldownMs", cdMs);
                TraceStore.put("web.brave.cooldown.reason", "quota_exhausted");
            } catch (Exception ignore) {
                TraceStore.put("web.brave.suppressed.quotaExhaustedTrace", true);
                // fail-soft
            }

            traceBraveCounts(safeQuery, topK, 0, 0, true, "quota_exhausted");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.RATE_LIMIT_LOCAL, null, cdMs,
                    "local monthly quota exhausted", elapsedMs);
            }
        }

        // Gate 3: QPS 레이트리미트
        TimeBudget admissionBudget = TimeBudgetContext.get();
        if (admissionBudget != null && admissionBudget.expired()) {
            return requestBudgetExhaustedResult(safeQuery, topK, t0Ns);
        }
        long acquireWaitMs = admissionBudget == null ? props.acquireTimeoutMs()
                : admissionBudget.capWaitMillis(props.acquireTimeoutMs());
        // Configured zero remains a nonblocking try; it is not an unlimited wait or an expired budget.
        if (!rateLimiter.tryAcquire(acquireWaitMs, TimeUnit.MILLISECONDS)) {
            if (admissionBudget != null && admissionBudget.expired()) {
                return requestBudgetExhaustedResult(safeQuery, topK, t0Ns);
            }
            // Advise this caller to back off without poisoning the singleton provider health.
            // The shared QPS limiter still paces subsequent callers; no wire was attempted here.
            long cdMs = localCooldownMsFor(effectiveQpsLimit);
            try {
                TraceStore.put("web.brave.rate_limit_local", true);
                TraceStore.inc("web.brave.rate_limit_local.count");
                TraceStore.put("web.brave.rate_limit_local.cooldownMs", cdMs);
                TraceStore.put("web.brave.rate_limit_local.qps", effectiveQpsLimit);
                TraceStore.put("web.brave.rate_limit_local.acquireTimeoutMs", props.acquireTimeoutMs());
                TraceStore.put("web.brave.cooldown.reason", "rate_limit_local");
            } catch (Exception ignore) {
                TraceStore.put("web.brave.suppressed.rateLimitLocalTrace", true);
                // fail-soft
            }

            traceBraveCounts(safeQuery, topK, 0, 0, false, "rate_limit_local");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.RATE_LIMIT_LOCAL, null, cdMs,
                    "local rate limit hit", elapsedMs);
        } else {
            // Success: reset local streak so cooldown doesn't grow unnecessarily.
            try {
                localRateLimitStreak.set(0);
            } catch (Throwable ignore) {
                TraceStore.put("web.brave.suppressed.localStreakReset", true);
                // best-effort
            }
        }

        LaneReservation laneReservation = reserveForRequest();
        QuotaReservation quotaReservation = laneReservation.reservation();
        if (!quotaReservation.allowed()) {
            long cdMs = Math.min(MAX_429_COOLDOWN_MS, Math.max(5000L, props.cooldownMs()));
            startCooldown(cdMs);
            traceBraveCounts(safeQuery, topK, 0, 0, true, "quota_exhausted");
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            return new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.RATE_LIMIT_LOCAL, null, cdMs,
                    "local monthly quota exhausted", elapsedMs);
        }

        NightmareBreaker.CallPermit permit = null;
        if (nightmareBreaker != null) {
            try {
                permit = nightmareBreaker.acquire(NightmareKeys.WEBSEARCH_BRAVE, "wire");
            } catch (NightmareBreaker.OpenCircuitException e) {
                releaseFreeTierQuota(quotaReservation);
                long remainingMs = nightmareBreaker.remainingOpenMs(NightmareKeys.WEBSEARCH_BRAVE);
                traceBraveCounts(safeQuery, topK, 0, 0, false, "breaker_open_or_half_open");
                TraceStore.put("web.brave.skipped", true);
                TraceStore.put("web.brave.skipped.reason", "breaker_open_or_half_open");
                long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
                return BraveSearchResult.cooldown(remainingMs, elapsedMs);
            }
        }

        BraveAttemptObservation attempt = null;
        boolean quotaSettled = false;
        try {
            var javaScope = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(query);
            var uriBuilder = UriComponentsBuilder.fromHttpUrl(baseUrl)
                    .queryParam("q", "{query}")
                    .queryParam("count", topK);
            String freshness = freshnessWindow(query);
            if (!freshness.isEmpty()) uriBuilder.queryParam("freshness", freshness);
            if (shouldRequestExtraSnippets(query, javaScope)) uriBuilder.queryParam("extra_snippets", true);
            // Encode the value as a URI variable so form decoders retain literal plus signs.
            URI uri = uriBuilder.encode(StandardCharsets.UTF_8)
                    .buildAndExpand(java.util.Map.of("query", safeQuery))
                    .toUri();

            HttpHeaders headers = new HttpHeaders();
            headers.set("X-Subscription-Token", laneReservation.token());
            headers.setAccept(Collections.singletonList(MediaType.APPLICATION_JSON));
            TraceStore.put("web.brave.keyLane", laneReservation.freeLane() ? "free" : "base");

            HttpEntity<Void> entity = new HttpEntity<>(headers);

            RestTemplate requestTemplate = requestScopedTemplateForCurrentBudget();
            if (requestTemplate == null) {
                releaseFreeTierQuota(quotaReservation);
                quotaSettled = true;
                if (permit != null) {
                    permit.completeAbandoned("wire", "request_budget_exhausted");
                    permit = null;
                }
                return requestBudgetExhaustedResult(safeQuery, topK, t0Ns);
            }

            if (!com.example.lms.service.rag.SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), safeQuery)) {
                releaseFreeTierQuota(quotaReservation);
                quotaSettled = true;
                if (permit != null) { permit.completeAbandoned("wire", "request_search_budget"); permit = null; }
                return requestBudgetExhaustedResult(safeQuery, topK, t0Ns);
            }
            attempt = BraveAttemptObservation.start(safeQuery, apiFailureRecorder);
            ResponseEntity<String> res = requestTemplate.exchange(uri, HttpMethod.GET, entity, String.class);
            if (attempt != null) attempt.received(res.getStatusCode().value());
            String body = res.getBody();
            if (body == null || body.isBlank()) {
                completeFreeTierQuota(quotaReservation, res.getHeaders(), true);
                quotaSettled = true;
                if (permit != null) {
                    permit.completeBlank("body");
                    permit = null;
                }
                long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
                traceBraveFailure(safeQuery, topK, 200, "blank-response", false, false, null, elapsedMs);
                return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.EXCEPTION,
                        200, 0L, "blank-response", elapsedMs), "blank-response");
            }

            BraveResponseShape responseShape = classifyBraveResponseShape(body);
            if (responseShape == BraveResponseShape.INVALID) {
                completeFreeTierQuota(quotaReservation, res.getHeaders(), true);
                quotaSettled = true;
                if (permit != null) {
                    permit.completeFailure(NightmareBreaker.FailureKind.UNKNOWN, null, "parse");
                    permit = null;
                }
                long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
                recordBraveFailureMetadata(res.getHeaders(), body);
                traceBraveFailure(safeQuery, topK, 200, "json-parse-error", false, false, null, elapsedMs);
                log.warn("[AWX][search][brave] parse failed failureReason={} bodyHash={} bodyLength={}",
                        "json-parse-error", SafeRedactor.hashValue(body), body.length());
                return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.EXCEPTION,
                        200, 0L, "json-parse-error", elapsedMs), "json-parse-error");
            }

            if (responseShape == BraveResponseShape.VALID_NO_WEB) {
                // Valid search envelope whose (nullable) web section is absent: the
                // provider answered, but there is no usable web evidence. This is not
                // a format error and must not be reported as json-parse-error.
                completeFreeTierQuota(quotaReservation, res.getHeaders(), true);
                quotaSettled = true;
                TraceStore.put("web.brave.webAbsent", true);
                TraceStore.put("web.brave.shapeClass", "no_web_section");
                traceBraveCounts(safeQuery, topK, 0, 0, false, "no_web_section");
                long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
                if (permit != null) {
                    permit.completeSuccess(elapsedMs);
                    permit = null;
                }
                return observeBraveResult(attempt, BraveSearchResult.ok(java.util.List.of(), elapsedMs), "no-web-section");
            }

            List<String> snippets = extractSnippetsFromJson(body, topK, javaScope, query);
            if (snippets == null) {
                snippets = java.util.List.of();
            }
            traceBraveCounts(safeQuery, topK, snippets.size(), snippets.size(), false, null);
            if (snippets.isEmpty()) {
                log.debug("[AWX2AF2][search][brave] zero results returnedCount=0 requestedCount={} timeoutMs={}",
                        topK, timeoutMs);
            }

            
            // Seed cache for cache-only rescue paths (searchWithMeta is not @Cacheable).
            seedWebSearchCache(query, safeQuery, topK, snippets);

            completeFreeTierQuota(quotaReservation, res.getHeaders(), true);
            quotaSettled = true;
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            if (permit != null) {
                permit.completeSuccess(elapsedMs);
                permit = null;
            }
            return observeBraveResult(attempt, BraveSearchResult.ok(snippets, elapsedMs), snippets.isEmpty() ? "true_zero" : "none");

        } catch (HttpClientErrorException.TooManyRequests e) {
            String errorBody = e.getResponseBodyAsString();
            if (attempt != null) attempt.errorBody = errorBody;
            TraceStore.put("web.brave.suppressed.http429", true);
            Long retryAfterMs = retryAfterToMs(e.getResponseHeaders());
            long rateLimitResetMs = rateLimitResetToMs(e.getResponseHeaders());
            long delayMs = retryAfterMs != null && retryAfterMs > 0L ? retryAfterMs
                    : rateLimitResetMs > 0L ? rateLimitResetMs : DEFAULT_429_COOLDOWN_MS;
            long requestedCooldownMs = Math.max(props.cooldownMs(), delayMs);
            long cooldownMs = startCooldown(laneReservation, requestedCooldownMs);
            traceRemoteCooldown("rate-limit", retryAfterMs, cooldownMs);
            completeFreeTierQuotaAfter429(quotaReservation, errorBody);
            if (permit != null) {
                permit.completeRateLimit("wire", e, "http-429", delayMs);
                permit = null;
            }

            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            traceBraveFailure(safeQuery, topK, 429, "rate-limit", true, false,
                    errorBody, elapsedMs);
            String msg = retryAfterMs != null ? "remote 429 retryAfterMs=" + retryAfterMs : "remote 429";
            return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.HTTP_429, 429, cooldownMs,
                    msg, elapsedMs), "rate-limit");
        } catch (HttpStatusCodeException e) {
            String errorBody = e.getResponseBodyAsString();
            if (attempt != null) attempt.errorBody = errorBody;
            TraceStore.put("web.brave.suppressed.httpStatus", true);
            int code = (e.getStatusCode() != null) ? e.getStatusCode().value() : -1;
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;

            // Brave may return 503 with a Retry-After hint. Treat this as transient backoff
            // (not a hard failure) so officialOnly does not collapse into starvation.
            if (code == 503) {
                // 503 is often short-lived; default to a small cooldown unless server demands longer.
                long base = Math.max(0L, props.cooldownMs());
                long defaultCd = Math.min(base, 5000L);
                Long retryAfterMs = retryAfterToMs(e.getResponseHeaders());
                long delayMs = retryAfterMs != null && retryAfterMs > 0L ? retryAfterMs : DEFAULT_429_COOLDOWN_MS;
                long requestedCooldownMs = Math.max(delayMs, defaultCd);

                long cooldownMs = requestedCooldownMs > 0 ? startCooldown(laneReservation, requestedCooldownMs) : 0L;
                traceRemoteCooldown("http-503", retryAfterMs, cooldownMs);
                completeFreeTierQuota(quotaReservation, e.getResponseHeaders(), false);
                if (permit != null) {
                    permit.completeRateLimit("wire", e, "http-503", delayMs);
                    permit = null;
                }

                traceBraveFailure(safeQuery, topK, 503, "http-503", false, false,
                        errorBody, elapsedMs);
                String msg = retryAfterMs != null ? "remote 503 retryAfterMs=" + retryAfterMs : "remote 503";
                return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.HTTP_503, 503, cooldownMs,
                        msg, elapsedMs), "http-503");
            }

            if (code == 402) {
                completeQuotaAfter402(laneReservation, errorBody);
            } else {
                // For other HTTP errors, preserve existing behavior (no local cooldown)
                completeFreeTierQuota(quotaReservation, e.getResponseHeaders(), false);
            }
            if (permit != null) {
                NightmareBreaker.FailureKind kind = code >= 500
                        ? NightmareBreaker.FailureKind.HTTP_5XX
                        : NightmareBreaker.FailureKind.HTTP_4XX;
                permit.completeFailure(kind, e, "wire");
                permit = null;
            }
            traceBraveFailure(safeQuery, topK, code, "http-error", code == 429, false,
                    errorBody, elapsedMs);
            return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.HTTP_ERROR,
                    (code > 0 ? code : null), 0L, "http-error", elapsedMs), "http-error");
        } catch (Exception e) {
            boolean resourceAccess = e instanceof ResourceAccessException;
            TraceStore.put(resourceAccess ? "web.brave.suppressed.resourceAccess"
                    : "web.brave.suppressed.exception", true);
            long elapsedMs = (System.nanoTime() - t0Ns) / 1_000_000L;
            boolean cancelled = isCancellationFailure(e);
            boolean timeout = !cancelled && isTimeoutFailure(e);
            String reason = cancelled ? "cancelled" : timeout ? "timeout"
                    : resourceAccess ? "transport-error" : "exception";
            if (permit != null) {
                if (cancelled) {
                    permit.completeCancelled(e, "wire");
                } else {
                    NightmareBreaker.FailureKind kind = timeout
                            ? NightmareBreaker.FailureKind.TIMEOUT
                            : NightmareBreaker.classify(e);
                    permit.completeFailure(kind, e, "wire");
                }
                permit = null;
            }
            // Failures that never produced a provider response refund the
            // reservation so the slot is not leaked. A timeout is different:
            // the provider may already have processed and billed the request,
            // so the slot stays consumed until provider headers or the month
            // rollover reconcile the count (same policy as BraveSearchProvider).
            if (!quotaSettled && !timeout) {
                releaseFreeTierQuota(quotaReservation);
            }
            traceBraveFailure(safeQuery, topK, -1, reason, false, timeout, null, elapsedMs);
            return observeBraveResult(attempt, new BraveSearchResult(java.util.List.of(), BraveSearchResult.Status.EXCEPTION,
                    null, 0L, reason, elapsedMs), reason);
        } finally {
            if (attempt != null) attempt.close();
            if (permit != null) {
                permit.completeAbandoned("wire", "non-terminal");
            }
        }
    }

    private boolean shouldRunBraveAdaptive(String query, BraveSearchResult base) {
        if (isBoundedHybridRoute() || !adaptiveSearchEnabled || base == null) {
            return false;
        }
        if (base.status() != BraveSearchResult.Status.OK) {
            return false;
        }
        List<String> snippets = base.snippets() == null ? List.of() : base.snippets();
        return (snippets.isEmpty() || GrokPromotionDiscovery.matches(query)) && !sanitizeQuery(query).isBlank();
    }

    private static boolean isBoundedHybridRoute() {
        Object marker = TraceStore.get("web.boundedRoute");
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.current();
        return (budget != null && !budget.expansionAllowed())
                || Boolean.TRUE.equals(marker) || "true".equalsIgnoreCase(String.valueOf(marker));
    }

    private boolean waitForBraveAdaptivePermitWindow(long lastCallNs, long deadlineNs) {
        if (effectiveQpsLimit <= 0.0d) {
            return true;
        }
        long minGapMs = (long) Math.ceil(1000.0d / effectiveQpsLimit);
        long elapsedSinceLastMs = Math.max(0L, (System.nanoTime() - lastCallNs) / 1_000_000L);
        long waitMs = Math.max(0L, minGapMs - elapsedSinceLastMs);
        if (waitMs <= 0L) {
            return true;
        }
        long remainingMs = Math.max(0L, (deadlineNs - System.nanoTime()) / 1_000_000L);
        if (remainingMs <= waitMs + Math.max(1L, adaptivePerCallFloorMs)) {
            return false;
        }
        try {
            Thread.sleep(waitMs);
            return true;
        } catch (InterruptedException e) {
            TraceStore.put("web.brave.suppressed.adaptiveInterrupt", true);
            Thread.currentThread().interrupt();
            traceBraveAdaptiveSkipped("interrupted", 0, 0);
            return false;
        }
    }

    private AdaptiveSearchQueryVariants.Plan planBraveVariants(String originalQuery,
                                                               List<String> baseQueries,
                                                               boolean providerEmpty,
                                                               boolean afterFilterStarved) {
        long maxOverallMs = Math.max(adaptivePerCallFloorMs, adaptiveMaxOverallTimeoutMs);
        return AdaptiveSearchQueryVariants.plan(
                originalQuery,
                baseQueries,
                new AdaptiveSearchQueryVariants.Options(
                        AdaptiveSearchQueryVariants.Provider.BRAVE,
                        adaptiveSearchEnabled,
                        Math.max(1, Math.min(3, adaptiveMaxQueries)),
                        maxOverallMs,
                        maxOverallMs,
                        Math.max(1L, adaptivePerCallFloorMs),
                        adaptiveRecallModeRequested(),
                        providerEmpty,
                        afterFilterStarved));
    }

    private static boolean adaptiveRecallModeRequested() {
        Object recall = TraceStore.get("chatApi.web.recallModeRequested");
        if (Boolean.TRUE.equals(recall)) {
            return true;
        }
        Object workflowRecall = TraceStore.get("web.query.rewrite.recallModeRequested");
        if (Boolean.TRUE.equals(workflowRecall)) {
            return true;
        }
        String searchMode = String.valueOf(TraceStore.get("chatApi.web.searchMode"));
        return "FORCE_DEEP".equalsIgnoreCase(searchMode)
                || "RECALL".equalsIgnoreCase(searchMode)
                || "RECALL".equalsIgnoreCase(String.valueOf(TraceStore.get("search.policy.mode")))
                || "exploratory".equalsIgnoreCase(String.valueOf(TraceStore.get("search.policy.rewriteTemperatureProfile")))
                || "exploratory".equalsIgnoreCase(String.valueOf(TraceStore.get("web.query.rewrite.requestedTemperatureProfile")));
    }

    private void traceBraveAdaptive(AdaptiveSearchQueryVariants.Plan plan, int returnedCount, int afterFilterCount) {
        try {
            if (plan == null) {
                return;
            }
            TraceStore.put("web.brave.adaptive.enabled", plan.enabled());
            TraceStore.put("web.brave.adaptive.triggerReason", SafeRedactor.traceLabelOrFallback(plan.triggerReason(), "unknown"));
            TraceStore.put("web.brave.adaptive.variantCount", Math.max(0, plan.queries().size() - 1));
            TraceStore.put("web.brave.adaptive.sliceCount", Math.max(0, plan.sliceCount()));
            TraceStore.put("web.brave.adaptive.expansionCount", Math.max(0, plan.expansionCount()));
            TraceStore.put("web.brave.adaptive.budgetMs", Math.max(0L, plan.budgetMs()));
            TraceStore.put("web.brave.adaptive.perCallMs", Math.max(0L, plan.perCallMs()));
            TraceStore.put("web.brave.adaptive.temperatureProfile",
                    SafeRedactor.traceLabelOrFallback(plan.temperatureProfile(), "unknown"));
            TraceStore.put("web.brave.adaptive.validationTemperature", plan.validationTemperature());
            TraceStore.put("web.brave.adaptive.explorationTemperature", plan.explorationTemperature());
            TraceStore.put("web.brave.adaptive.explorationRate", plan.explorationRate());
            AdaptiveSearchQueryVariants.Diagnostics diagnostics = plan.diagnostics();
            List<String> variantLaneTemperatureHints = plan.variantLaneTemperatureHints();
            TraceStore.put("web.brave.adaptive.querySeedHash12", diagnostics.querySeedHash12());
            TraceStore.put("web.brave.adaptive.variantSetHash12", diagnostics.variantSetHash12());
            TraceStore.put("web.brave.adaptive.verificationLaneCount", diagnostics.verificationLaneCount());
            TraceStore.put("web.brave.adaptive.explorationLaneCount", diagnostics.explorationLaneCount());
            TraceStore.put("web.brave.adaptive.laneLabels", diagnostics.laneLabels());
            TraceStore.put("web.brave.adaptive.variantLaneTemperatureHints", variantLaneTemperatureHints);
            TraceStore.put("web.brave.adaptive.returnedCount", Math.max(0, returnedCount));
            TraceStore.put("web.brave.adaptive.afterFilterCount", Math.max(0, afterFilterCount));
            TraceStore.put("web.query.variantCount", Math.max(0, plan.queries().size() - 1));
            TraceStore.put("web.query.rewrite.temperatureProfile",
                    SafeRedactor.traceLabelOrFallback(plan.temperatureProfile(), "unknown"));
            TraceStore.put("web.query.rewrite.validationTemperature", plan.validationTemperature());
            TraceStore.put("web.query.rewrite.explorationTemperature", plan.explorationTemperature());
            TraceStore.put("web.query.rewrite.explorationRate", plan.explorationRate());
            TraceStore.put("web.query.rewrite.querySeedHash12", diagnostics.querySeedHash12());
            TraceStore.put("web.query.rewrite.variantSetHash12", diagnostics.variantSetHash12());
            TraceStore.put("web.query.rewrite.verificationLaneCount", diagnostics.verificationLaneCount());
            TraceStore.put("web.query.rewrite.explorationLaneCount", diagnostics.explorationLaneCount());
            TraceStore.put("web.query.rewrite.laneLabels", diagnostics.laneLabels());
            TraceStore.put("web.query.rewrite.laneSummary", diagnostics.laneSummary());
            TraceStore.put("web.query.rewrite.variantLaneTemperatureHints", variantLaneTemperatureHints);
            TraceStore.put("web.rewritePlan.seedHash12", diagnostics.querySeedHash12());
            TraceStore.put("web.rewritePlan.variantHash12", diagnostics.variantSetHash12());
            TraceStore.put("web.rewritePlan.verificationCount", diagnostics.verificationLaneCount());
            TraceStore.put("web.rewritePlan.explorationCount", diagnostics.explorationLaneCount());
            TraceStore.put("web.rewritePlan.laneSummary", diagnostics.laneSummary());
            TraceStore.put("web.rewritePlan.variantLaneTemperatureHints", variantLaneTemperatureHints);
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.adaptiveTrace", true);
            // fail-soft telemetry only
        }
    }

    private void traceBraveAdaptiveSkipped(String reason, int returnedCount, int afterFilterCount) {
        try {
            TraceStore.put("web.brave.adaptive.enabled", adaptiveSearchEnabled);
            TraceStore.put("web.brave.adaptive.triggerReason", SafeRedactor.traceLabelOrFallback(reason == null || reason.isBlank() ? "skipped" : reason, "skipped"));
            TraceStore.put("web.brave.adaptive.variantCount", 0);
            TraceStore.put("web.brave.adaptive.sliceCount", 0);
            TraceStore.put("web.brave.adaptive.expansionCount", 0);
            TraceStore.put("web.brave.adaptive.budgetMs", Math.max(0L, adaptiveMaxOverallTimeoutMs));
            TraceStore.put("web.brave.adaptive.perCallMs", Math.max(0L, adaptivePerCallFloorMs));
            TraceStore.put("web.brave.adaptive.returnedCount", Math.max(0, returnedCount));
            TraceStore.put("web.brave.adaptive.afterFilterCount", Math.max(0, afterFilterCount));
            TraceStore.put("web.query.variantCount", 0);
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.adaptiveSkippedTrace", true);
            // fail-soft telemetry only
        }
    }

    private void traceBraveCounts(String query,
                                  int requestedCount,
                                  int returnedCount,
                                  int afterFilterCount,
                                  boolean providerDisabled,
                                  String disabledReason) {
        try {
            int requested = Math.max(0, requestedCount);
            int returned = Math.max(0, returnedCount);
            int after = Math.max(0, afterFilterCount);
            String skipReason = !providerDisabled && disabledReason != null && !disabledReason.isBlank()
                    ? SafeRedactor.traceLabelOrFallback(disabledReason, "unknown")
                    : "";
            TraceStore.put("web.brave.requestedCount", requested);
            TraceStore.put("web.brave.timeoutMs", Math.max(0, timeoutMs));
            TraceStore.put("web.brave.returnedCount", returned);
            TraceStore.put("web.brave.afterFilterCount", after);
            TraceStore.put("web.brave.zeroResults", returned == 0);
            TraceStore.put("web.brave.afterFilterStarved", returned > 0 && after == 0);
            TraceStore.put("web.brave.providerDisabled", providerDisabled);
            TraceStore.put("web.brave.providerEmpty", !providerDisabled && skipReason.isBlank() && returned == 0);
            resetProviderHttpFailureFlags();
            TraceStore.put("web.brave.timeout", false);
            TraceStore.put("web.brave.cancelled", false);
            if (query != null && !query.isBlank()) {
                TraceStore.put("web.brave.queryHash", SafeRedactor.hashValue(query));
            }
            TraceStore.put("web.brave.queryLength", query == null ? 0 : query.length());
            TraceStore.put("web.brave.queryTokenBucket", queryTokenBucket(query));
            if (!skipReason.isBlank()) {
                TraceStore.put("web.brave.skipped.reason", skipReason);
            }
            String failureReason = !skipReason.isBlank()
                    ? skipReason
                    : classifyBraveCountFailure(returned, after, providerDisabled);
            TraceStore.put("web.brave.failureReason", failureReason);
            traceCommonWebProviderCounts("brave", query, returned, after, providerDisabled,
                    providerDisabled ? disabledReason : null, failureReason);
            if (providerDisabled) {
                String reason = disabledReason == null || disabledReason.isBlank()
                        ? "disabled"
                        : disabledReason;
                String safeReason = SafeRedactor.traceLabelOrFallback(reason, "unknown");
                TraceStore.put("web.brave.providerDisabled", true);
                TraceStore.put("web.brave.disabledReason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
                TraceStore.put("web.brave.disabledReasonCanonical", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
                TraceStore.put("web.brave.skipped", true);
                TraceStore.put("web.brave.skipped.reason", safeReason);
                TraceStore.putIfAbsent("web.brave.skipped.stage", "provider_disabled");
            }
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.countsTrace", true);
            // fail-soft telemetry only
        }
    }

    private static void traceCommonWebProviderCounts(String provider,
                                                     String query,
                                                     int returned,
                                                     int after,
                                                     boolean providerDisabled,
                                                     String disabledReason,
                                                     String failureReason) {
        String safeProvider = SafeRedactor.traceLabelOrFallback(provider, "unknown");
        TraceStore.put("web.provider.name", safeProvider);
        TraceStore.put("web.provider.enabled", !providerDisabled);
        TraceStore.put("web.provider.resultCount", Math.max(0, returned));
        TraceStore.put("web.provider.disabledReason", providerDisabled
                ? WebProviderTraceReasons.disabledReason(disabledReason)
                : null);
        TraceStore.put("web.query.hash", query == null || query.isBlank()
                ? null
                : SafeRedactor.hashValue(query));
        TraceStore.put("web.query.length", query == null ? 0 : query.length());
        TraceStore.putIfAbsent("web.query.variantCount", 0);
        if (returned > 0 && after <= 0) {
            TraceStore.put("web.filter.starvationReason", "after-filter-starvation");
        }
        String commonReason = commonFailSoftReason(failureReason);
        if (commonReason != null) {
            TraceStore.put("web.failsoft.reason", commonReason);
        }
    }

    private static String commonFailSoftReason(String reason) {
        String safe = SafeRedactor.traceLabelOrFallback(reason, "none");
        return switch (safe) {
            case "none" -> null;
            case "provider-empty" -> "empty-provider-output";
            default -> safe;
        };
    }

    private static String classifyBraveCountFailure(int returned, int after, boolean providerDisabled) {
        if (providerDisabled) {
            return "provider-disabled";
        }
        if (returned <= 0) {
            return "provider-empty";
        }
        if (after <= 0) {
            return "after-filter-starvation";
        }
        return "none";
    }

    private void traceBraveFailure(String query,
                                   int requestedCount,
                                   int httpStatus,
                                   String failureReason,
                                   boolean rateLimited,
                                   boolean timeout,
                                   String errorBody,
                                   long tookMs) {
        try {
            traceBraveCounts(query, requestedCount, 0, 0, false, null);
            TraceStore.put("web.brave.providerEmpty", false);
            if (httpStatus > 0) {
                TraceStore.put("web.brave.httpStatus", httpStatus);
            }
            TraceStore.put("web.brave.429", httpStatus == 429);
            TraceStore.put("web.brave.rateLimited", rateLimited);
            TraceStore.put("web.brave.timeout", timeout);
            String safeFailureReason = SafeRedactor.traceLabelOrFallback(failureReason == null ? "unknown" : failureReason, "unknown");
            TraceStore.put("web.brave.failureReason", safeFailureReason);
            boolean cancelled = "cancelled".equals(safeFailureReason);
            TraceStore.put("web.brave.cancelled", cancelled);
            if (cancelled) {
                TraceStore.put("web.brave.exceptionType", "cancelled");
            }
            TraceStore.put("web.brave.tookMs", Math.max(0L, tookMs));
            if (rateLimited) {
                TraceStore.put("web.rateLimited", true);
            }
            traceErrorBody("web.brave", errorBody, query);
            log.warn("[AWX][search][brave] provider failure failureReason={} httpStatus={} queryHash={} queryLength={} bodyHash={} bodyLength={} tookMs={}",
                    safeFailureReason,
                    httpStatus > 0 ? httpStatus : "none",
                    query == null ? "" : SafeRedactor.hashValue(query),
                    query == null ? 0 : query.length(),
                    errorBody == null || errorBody.isBlank() ? "" : SafeRedactor.hashValue(errorBody),
                    errorBody == null ? 0 : errorBody.length(),
                    Math.max(0L, tookMs));
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.failureTrace", true);
            // fail-soft telemetry only
        }
    }

    private static void traceErrorBody(String prefix, String body, String query) {
        TraceStore.put(prefix + ".errorBodyLength", body == null ? 0 : body.length());
        if (body == null || body.isBlank()) {
            return;
        }
        TraceStore.put(prefix + ".errorBodyHash", SafeRedactor.hashValue(body));
    }

    private static void resetProviderHttpFailureFlags() {
        TraceStore.put("web.brave.httpStatus", null);
        TraceStore.put("web.brave.429", false);
        TraceStore.put("web.brave.rateLimited", false);
    }

    private static boolean isTimeoutFailure(Throwable t) {
        Throwable cur = t;
        while (cur != null) {
            String type = cur.getClass().getSimpleName().toLowerCase(java.util.Locale.ROOT);
            String msg = cur.getMessage() == null ? "" : cur.getMessage().toLowerCase(java.util.Locale.ROOT);
            if (type.contains("timeout") || msg.contains("timeout") || msg.contains("timed out")) {
                return true;
            }
            cur = cur.getCause();
        }
        return false;
    }

    private static boolean isCancellationFailure(Throwable t) {
        Throwable cur = t;
        while (cur != null) {
            if (cur instanceof java.util.concurrent.CancellationException) {
                return true;
            }
            String msg = cur.getMessage() == null ? "" : cur.getMessage().toLowerCase(java.util.Locale.ROOT);
            if (msg.contains("cancelled") || msg.contains("canceled")) {
                return true;
            }
            cur = cur.getCause();
        }
        return false;
    }

    private static String queryTokenBucket(String query) {
        if (query == null || query.isBlank()) {
            return "0";
        }
        int tokens = query.trim().split("\\s+").length;
        if (tokens <= 4) {
            return "1-4";
        }
        if (tokens <= 12) {
            return "5-12";
        }
        if (tokens <= 32) {
            return "13-32";
        }
        return "33+";
    }

    private static String safeDisabledReason(String reason, String fallback) {
        String value = reason == null || reason.isBlank() ? fallback : reason;
        return SafeRedactor.traceLabelOrFallback(value, fallback);
    }

    private void logSkipOnce(String tag, String reason) {
        try {
            String k = "brave." + tag;
            if (TraceStore.get(k) != null) return;
            TraceStore.put(k, "1");
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.logSkipOnce", true);
            // ignore
        }
        log.info("[{}] Brave call skipped (reason={}){}", tag, SafeRedactor.traceLabelOrFallback(reason, "unknown"), LogCorrelation.suffix());
    }

    public List<String> searchSnippets(String query, int limit) {
        BraveSearchResult r = searchWithMeta(query, limit);
        if (r == null || r.snippets() == null) {
            return Collections.emptyList();
        }
        return r.snippets();
    }

    private enum BraveResponseShape {
        VALID, VALID_NO_WEB, INVALID
    }

    /**
     * Three-way shape check. The official response schema marks the top-level
     * {@code web} section nullable, so a recognisable Brave search envelope
     * ({@code type=search} with a {@code query} object) without a web section is
     * a valid answer that carries no usable web evidence - distinct from a
     * malformed response. When {@code web} is present, a {@code results} array
     * is required; error objects, arbitrary objects, and non-JSON stay INVALID.
     */
    private static BraveResponseShape classifyBraveResponseShape(String json) {
        try {
            com.fasterxml.jackson.databind.JsonNode root = MAPPER.readTree(json);
            if (root == null || !root.isObject()) {
                return BraveResponseShape.INVALID;
            }
            com.fasterxml.jackson.databind.JsonNode web = root.path("web");
            if (web.isMissingNode() || web.isNull()) {
                boolean braveEnvelope = "search".equals(root.path("type").asText(""))
                        && root.path("query").isObject();
                return braveEnvelope ? BraveResponseShape.VALID_NO_WEB : BraveResponseShape.INVALID;
            }
            if (!web.isObject()) {
                return BraveResponseShape.INVALID;
            }
            com.fasterxml.jackson.databind.JsonNode results = web.path("results");
            if (!results.isArray()) {
                return BraveResponseShape.INVALID;
            }
            if (results.size() == 0) {
                return BraveResponseShape.VALID;
            }
            // A nonempty array must contain at least one item the existing mapper
            // can use. Title/description are trimmed; URL contributes a prefix.
            for (com.fasterxml.jackson.databind.JsonNode result : results) {
                if (result.isObject()
                        && (!result.path("title").asText("").trim().isBlank()
                                || !result.path("description").asText("").trim().isBlank()
                                || !result.path("url").asText("").isBlank())) {
                    return BraveResponseShape.VALID;
                }
            }
            return BraveResponseShape.INVALID;
        } catch (Exception ignored) {
            TraceStore.put("web.brave.responseShapeFallbackReason", "invalid_json_shape");
            TraceStore.inc("web.brave.responseShapeFallbackCount");
            return BraveResponseShape.INVALID;
        }
    }

    /**
     * Sanitised failure-path metadata: JSON parse outcome, structural field
     * presence/types, content type/encoding, and length only. Never logs body
     * content, tokens, or query text.
     */
    private static void recordBraveFailureMetadata(HttpHeaders headers, String body) {
        try {
            MediaType contentType = headers == null ? null : headers.getContentType();
            TraceStore.put("web.brave.failure.contentType",
                    contentType == null ? "absent" : contentType.toString());
            String encoding = headers == null ? null : headers.getFirst(HttpHeaders.CONTENT_ENCODING);
            TraceStore.put("web.brave.failure.contentEncoding", encoding == null ? "none" : encoding);
            String length = headers == null ? null : headers.getFirst(HttpHeaders.CONTENT_LENGTH);
            TraceStore.put("web.brave.failure.contentLengthHeader", length == null ? "absent" : length);
            TraceStore.put("web.brave.failure.bodyChars", body == null ? 0 : body.length());
            TraceStore.put("web.brave.failure.bodyUtf8Bytes",
                    body == null ? 0 : body.getBytes(StandardCharsets.UTF_8).length);
            try {
                com.fasterxml.jackson.databind.JsonNode root = MAPPER.readTree(body);
                TraceStore.put("web.brave.failure.jsonParsed", root != null);
                if (root != null && root.isObject()) {
                    com.fasterxml.jackson.databind.JsonNode web = root.path("web");
                    TraceStore.put("web.brave.failure.webField",
                            web.isMissingNode() ? "missing"
                                    : web.isNull() ? "null"
                                    : web.isObject() ? "object" : "other");
                    TraceStore.put("web.brave.failure.resultsField",
                            web.isObject()
                                    ? (web.path("results").isArray() ? "array"
                                            : web.path("results").isMissingNode() ? "missing" : "other")
                                    : "n/a");
                }
            } catch (Exception parseFailure) {
                TraceStore.put("web.brave.failure.jsonParsed", false);
            }
        } catch (Exception suppressed) {
            TraceStore.put("web.brave.suppressed.failureMetadata", true);
        }
    }

    /**
     * Parse Brave Web Search JSON and extract human-readable snippets.
     * This keeps raw JSON out of the LLM context and is resilient to minor schema
     * changes.
     */
    private java.util.List<String> extractSnippetsFromJson(String json, int topK,
            com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource javaScope, String question) {
        java.util.List<String> snippets = new java.util.ArrayList<>();

        // Primary: Jackson parsing
        try {
            com.fasterxml.jackson.databind.ObjectMapper mapper = new com.fasterxml.jackson.databind.ObjectMapper();
            com.fasterxml.jackson.databind.JsonNode root = mapper.readTree(json);
            com.fasterxml.jackson.databind.JsonNode results = root.path("web").path("results");

            if (results.isArray()) {
                for (com.fasterxml.jackson.databind.JsonNode node : results) {
                    if (snippets.size() >= topK)
                        break;

                    String title = node.path("title").asText("");
                    String desc = node.path("description").asText("");
                    String url = node.path("url").asText("");
                    boolean boundAuthority = javaScope != null && javaScope.matches(url);
                    String body = boundAuthority
                            ? selectOfficialProviderPassage(node.path("extra_snippets"), desc, question)
                            : selectQueryRelevantPassage(node.path("extra_snippets"), desc, question);
                    if (!boundAuthority && url.startsWith("https://")
                            && ReleaseFeaturePassage.requestsReleaseNotes(question)
                            && (ReleaseFeaturePassage.isReleaseDocument(title) || ReleaseFeaturePassage.isReleaseDocument(url))) {
                        body = withIndexedReleasePassage(node.path("extra_snippets"), desc, body);
                    }

                    StringBuilder sb = new StringBuilder();
                    if (!title.isBlank()) {
                        if (boundAuthority) sb.append("Title: ");
                        sb.append(boundAuthority ? com.example.lms.util.HtmlTextUtil.stripAndCollapse(title) : title.trim())
                                .append("\n");
                    }
                    if (!body.isBlank()) {
                        sb.append(body.trim()).append("\n");
                    }
                    if (!url.isBlank()) {
                        sb.append("URL: ").append(url.trim());
                    }

                    String snippet = sb.toString().trim();
                    if (!snippet.isBlank()) {
                        snippets.add(snippet);
                    }
                }
            }

            log.debug("[Brave] Parsed {} snippets from JSON", snippets.size());
            return snippets;

        } catch (Exception e) {
            TraceStore.put("web.brave.suppressed.jsonParse", true);
            log.warn("[AWX][search][brave] parse failed failureReason={} errorType={} bodyHash={} bodyLength={}",
                    "json-parse-error",
                    SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"),
                    SafeRedactor.hashValue(json),
                    json == null ? 0 : json.length());
        }

        // Fallback: Regex extraction on raw JSON
        try {
            Pattern pattern = Pattern.compile("\"description\"\\s*:\\s*\"(.*?)\"", Pattern.DOTALL);
            Matcher matcher = pattern.matcher(json);

            while (matcher.find() && snippets.size() < topK) {
                String desc = matcher.group(1)
                        .replace("\\n", " ")
                        .replace("\\\"", "\"");
                if (!desc.isBlank()) {
                    snippets.add(desc);
                }
            }

            if (!snippets.isEmpty()) {
                log.debug("[Brave] Regex fallback extracted {} snippets", snippets.size());
                return snippets;
            }
        } catch (Exception e) {
            TraceStore.put("web.brave.suppressed.regexFallback", true);
            log.error("[AWX][search][brave] regex fallback failed failureReason={} errorType={} bodyHash={} bodyLength={}",
                    "regex-fallback-error",
                    SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"),
                    SafeRedactor.hashValue(json),
                    json == null ? 0 : json.length());
        }

        // Ultimate fallback: empty list (never return raw JSON as snippet)
        return java.util.Collections.emptyList();
    }

    /**
     * Local backoff used when the in-process QPS limiter is hit (RATE_LIMIT_LOCAL).
     * <p>
     * Goal: break "skip -> immediate retry -> rate_limit_local" tight loops while keeping
     * added latency small (short cooldown by default, but operator-tunable).
     * </p>
     */
    private long localCooldownMsFor(double qps) {
        long base = 0L;
        try {
            base = Math.max(0L, props.localCooldownMs());
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.localCooldownProps", true);
            base = 0L;
        }

        double effectiveQps = qps;
        if (effectiveQps <= 0.0d || Double.isNaN(effectiveQps) || Double.isInfinite(effectiveQps)) {
            effectiveQps = 1.0d;
        }

        // Approx: use 25% of the QPS interval as a short local backoff (ex: 0.8 qps -> ~313ms),
        // but never below 50ms. This breaks retry tight loops without blocking too long.
        long intervalMs = (long) Math.ceil(1000.0d / Math.max(0.05d, effectiveQps));
        long derivedMs = (long) Math.ceil(intervalMs * 0.25d);

        long baseMs = Math.max(base, Math.max(50L, derivedMs));

        // Exponential backoff (capped) + small jitter.
        long now = System.currentTimeMillis();
        int streak = 1;
        try {
            long last = lastLocalRateLimitAtEpochMs.getAndSet(now);
            // Decay the streak after a short quiet period so we recover quickly.
            if (last > 0L && (now - last) > 5_000L) {
                localRateLimitStreak.set(0);
            }
            streak = Math.max(1, localRateLimitStreak.incrementAndGet());
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.localCooldownStreak", true);
            streak = 1;
        }

        int capped = Math.min(Math.max(1, streak), 6);
        long backoff = baseMs * (1L << (capped - 1));

        long cap = Math.max(MAX_LOCAL_COOLDOWN_MS, baseMs); // allow operator override + qps-derived raise
        if (cap > MAX_429_COOLDOWN_MS) {
            cap = MAX_429_COOLDOWN_MS;
        }

        long jitter = 0L;
        try {
            long jitterCap = Math.min(250L, Math.max(0L, baseMs / 3));
            if (jitterCap > 0L) {
                jitter = java.util.concurrent.ThreadLocalRandom.current().nextLong(0L, jitterCap + 1L);
            }
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.localCooldownJitter", true);
            jitter = 0L;
        }

        long out = Math.min(backoff + jitter, cap);
        if (out <= 0L) {
            out = Math.min(cap, Math.max(1L, baseMs));
        }

        try {
            TraceStore.put("web.brave.rate_limit_local.streak", streak);
            TraceStore.put("web.brave.rate_limit_local.baseMs", baseMs);
            TraceStore.put("web.brave.rate_limit_local.jitterMs", jitter);
            TraceStore.put("web.brave.rate_limit_local.capMs", cap);
        } catch (Exception ignore) {
            TraceStore.put("web.brave.suppressed.localCooldownTrace", true);
            // best-effort
        }
        return out;
    }


    // ---------------------------------------------------------------------
    // [Fix] Rate-limit / 429 handling helpers
    // ---------------------------------------------------------------------
    private static final ThreadLocal<Integer> FREE_LANE_RESERVE_FLOOR = new ThreadLocal<>();

    public BraveSearchResult searchWithMetaPreservingFreeReserve(String query, int limit, int freeReserveFloor) {
        Integer previous = FREE_LANE_RESERVE_FLOOR.get();
        FREE_LANE_RESERVE_FLOOR.set(Math.max(0, freeReserveFloor));
        try {
            return searchWithMeta(query, limit);
        } finally {
            if (previous == null) FREE_LANE_RESERVE_FLOOR.remove();
            else FREE_LANE_RESERVE_FLOOR.set(previous);
        }
    }

    boolean freeLaneActive() {
        Integer floorObj = FREE_LANE_RESERVE_FLOOR.get();
        int floor = (floorObj != null && floorObj > 0 && baseLaneAvailable()) ? floorObj : 0;
        return freeLaneConfigured && !quotaExhausted
                && (props.monthlyQuota() <= 0 || monthlyRemaining.get() > floor)
                && !laneRateLimits.forLane("free").isBlocked(System.currentTimeMillis())
                && !ConfigValueGuards.isMissing(apiKeyFree);
    }

    boolean shouldReserveFreeTier() {
        return !freeLaneConfigured || freeLaneActive();
    }

    /**
     * Pin the lane and reserve its quota in one consistent step: a granted
     * FREE reservation always pairs with the FREE token, and an exhausted
     * FREE lane always pairs with the BASE token and no reservation.
     */
    public LaneReservation reserveForRequest() {
        boolean freeLane = freeLaneActive();
        QuotaReservation reservation = (!freeLaneConfigured || freeLane)
                ? tryReserveFreeTierQuota()
                : QuotaReservation.unmanaged();
        if (freeLane && !reservation.allowed() && baseLaneAvailable()) {
            return new LaneReservation(apiKey, false, QuotaReservation.unmanaged());
        }
        return new LaneReservation(freeLane ? apiKeyFree : apiKey, freeLane, reservation);
    }

    public String activeSubscriptionToken() {
        return freeLaneActive() ? apiKeyFree : apiKey;
    }

    private void markQuotaExhaustedAndDisable(String reason) {
        quotaExhausted = true;
        monthlyRemaining.updateAndGet(v -> Math.max(0, v));
        boolean providerDisabled = !baseLaneQuotaAvailable();
        if (providerDisabled) {
            setOperationallyDisabled(reason == null || reason.isBlank() ? "quota_exhausted" : reason);
        }
        long cdMs = providerDisabled ? Math.min(MAX_429_COOLDOWN_MS, Math.max(5000L, props.cooldownMs())) : 0L;
        if (providerDisabled) startCooldown(cdMs);
        traceFreeTierQuota(monthlyRemaining.get(), true, disabledReason);
        try {
            String safeDisabledReason = safeDisabledReason(disabledReason, "quota_exhausted");
            TraceStore.put("web.brave.quota.exhausted", true);
            TraceStore.put("web.brave.quota.cooldownMs", cdMs);
            TraceStore.put("web.brave.cooldown.reason", "quota_exhausted");
            TraceStore.put("web.brave.providerDisabled", providerDisabled);
            TraceStore.put("web.brave.disabledReason", safeDisabledReason);
            TraceStore.put("web.brave.disabledReasonCanonical", safeDisabledReason);
        } catch (Exception ignore) {
            TraceStore.put("web.brave.suppressed.markQuotaTrace", true);
            // fail-soft telemetry only
        }
    }

    static String selectOfficialProviderPassage(com.fasterxml.jackson.databind.JsonNode excerpts, String description,
            String question) {
        if (com.example.lms.util.QueryTypeHeuristics.compactRecordConstructorQuestion(question)) {
            String best = com.example.lms.util.HtmlTextUtil.stripAndCollapse(description);
            int bestScore = compactConstructorPassageScore(best);
            if (excerpts != null) {
                for (int i = 0; i < Math.min(5, excerpts.size()); i++) {
                    var candidate = excerpts.path(i);
                    if (!candidate.isTextual()) continue;
                    String text = com.example.lms.util.HtmlTextUtil.stripAndCollapse(candidate.textValue());
                    int score = compactConstructorPassageScore(text);
                    if (!text.isBlank() && text.length() <= MAX_SELECTED_EXTRA_PASSAGE_LENGTH
                            && (best.length() > MAX_SELECTED_EXTRA_PASSAGE_LENGTH || score > bestScore)) {
                        best = text;
                        bestScore = score;
                    }
                }
            }
            return best;
        }
        return selectQueryRelevantPassage(excerpts, description, question);
    }

    static String selectQueryRelevantPassage(com.fasterxml.jackson.databind.JsonNode excerpts, String description,
            String question) {
        if (!documentationOrTechnicalQuestion(question) || excerpts == null || !excerpts.isArray()) return description;
        java.util.List<String> queryTerms = relevantQueryTerms(question);
        if (!enoughPassageSignal(queryTerms)) return description;

        int queryTermCount = queryTerms.size();
        String strippedDescription = com.example.lms.util.HtmlTextUtil.stripAndCollapse(description);
        int descriptionMatchedCount = matchedQueryTermCount(strippedDescription, queryTerms);
        double bestCoverage = queryTermCoverage(descriptionMatchedCount, queryTermCount);
        String best = description;
        boolean bestIsDescription = true;
        for (int i = 0; i < Math.min(5, excerpts.size()); i++) {
            var candidate = excerpts.path(i);
            if (!candidate.isTextual()) continue;
            String text = com.example.lms.util.HtmlTextUtil.stripAndCollapse(candidate.textValue());
            if (text.isBlank() || text.length() > MAX_SELECTED_EXTRA_PASSAGE_LENGTH) continue;
            int matchedCount = matchedQueryTermCount(text, queryTerms);
            double coverage = queryTermCoverage(matchedCount, queryTermCount);
            boolean richerSameCoverage = bestIsDescription
                    && matchedCount == descriptionMatchedCount
                    && Math.abs(coverage - bestCoverage) < 0.0001d
                    && text.length() >= strippedDescription.length() + MIN_RICHER_PASSAGE_MARGIN;
            if (sufficientQueryTermMatch(matchedCount, queryTermCount, coverage)
                    && (coverage > bestCoverage || richerSameCoverage)) {
                best = text;
                bestCoverage = coverage;
                bestIsDescription = false;
            }
        }
        return best;
    }

    static boolean shouldRequestExtraSnippets(String query,
            com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource javaScope) {
        return javaScope != null || documentationOrTechnicalQuestion(query)
                || ReleaseFeaturePassage.requestsReleaseNotes(query);
    }

    private static final java.util.regex.Pattern LAUNCH_CHRONOLOGY = java.util.regex.Pattern.compile(
            "(?iu)(?:출시|발매|복각|나온\\s*(?:신규\\s*)?(?:캐릭터|제품|모델|버전|기능|게임|앨범)|\\breruns?\\b)");
    private static final java.util.regex.Pattern ADDITIONAL_RECENCY = java.util.regex.Pattern.compile(
            "(?iu)(?:\\b(?:recent|recently|newest)\\b|지금)");
    private static final java.util.regex.Pattern EXPLICIT_HISTORY_WINDOW = java.util.regex.Pattern.compile(
            "(?iu)(?:(?<!\\d)(?:19|20)\\d{2}(?!\\d)|\\b(?:since|between|last year|past year)\\b"
                    + "|\\b(?:past|last|recent)\\s+\\d+\\s*(?:days?|weeks?|months?|years?)\\b"
                    + "|작년|지난해|역대|(?:지난|최근)\\s*\\d+\\s*(?:년|개월|달|주|일))");

    static String freshnessWindow(String query) {
        if (query == null || query.length() > 500 || EXPLICIT_HISTORY_WINDOW.matcher(query).find()) return "";
        var intent = com.example.lms.nlp.QueryIntentSignals.analyze(query);
        return (intent.hasRecencyCue() || ADDITIONAL_RECENCY.matcher(query).find())
                && !intent.hasNegationOrException() && !intent.hypotheticalOrQuoted()
                && !intent.hasCoreference() && !intent.hasSpecialInput()
                && (intent.hasReleaseAvailabilityCue() || LAUNCH_CHRONOLOGY.matcher(query).find()) ? "pm" : "";
    }

    public static String searchCacheKey(String query, int count) {
        String freshness = freshnessWindow(query);
        return query + "-" + count + (freshness.isEmpty() ? "" : "-freshness-" + freshness);
    }

    private static String withIndexedReleasePassage(com.fasterxml.jackson.databind.JsonNode excerpts,
            String description, String current) {
        if (!excerpts.isArray() || description.isBlank()) return current;
        if (!ReleaseFeaturePassage.select(
                com.example.lms.util.HtmlTextUtil.stripAndCollapse(current), null).isEmpty()) return current;
        for (int i = 0; i < Math.min(5, excerpts.size()); i++) {
            var excerpt = excerpts.path(i);
            if (!excerpt.isTextual()) continue;
            String sentence = ReleaseFeaturePassage.select(
                    com.example.lms.util.HtmlTextUtil.stripAndCollapse(excerpt.textValue()),
                    com.example.lms.util.HtmlTextUtil.stripAndCollapse(description));
            if (!sentence.isEmpty()) return description + "\n" + sentence;
        }
        return current;
    }

    private static boolean documentationOrTechnicalQuestion(String question) {
        return question != null && DOCUMENTATION_OR_TECHNICAL_QUERY.matcher(question).find();
    }

    private static boolean enoughPassageSignal(java.util.List<String> queryTerms) {
        if (queryTerms.size() >= 2) return true;
        return queryTerms.size() == 1 && queryTerms.get(0).length() >= 8;
    }

    private static java.util.List<String> relevantQueryTerms(String question) {
        if (question == null || question.isBlank()) return java.util.List.of();
        java.util.LinkedHashSet<String> terms = new java.util.LinkedHashSet<>();
        Matcher matcher = QUERY_TERM_TOKEN.matcher(normalizedTermText(question));
        while (matcher.find()) {
            String token = stripKoreanParticle(matcher.group());
            String alias = TECHNICAL_KOREAN_TERM_ALIASES.getOrDefault(token, token);
            for (String part : alias.split("\\s+")) {
                String term = canonicalPassageTerm(part);
                if (term.length() < 3 || term.matches("\\d+") || LOW_SIGNAL_QUERY_TERMS.contains(term)
                        || LOW_SIGNAL_QUERY_TERMS.contains(token)) continue;
                terms.add(term);
            }
        }
        return java.util.List.copyOf(terms);
    }

    private static String stripKoreanParticle(String token) {
        for (String suffix : KOREAN_PARTICLE_SUFFIXES) {
            if (token.length() > suffix.length() + 1 && token.endsWith(suffix)) {
                return token.substring(0, token.length() - suffix.length());
            }
        }
        return token;
    }

    private static java.util.Set<String> canonicalizedPassageTerms(String passage) {
        java.util.LinkedHashSet<String> terms = new java.util.LinkedHashSet<>();
        Matcher matcher = QUERY_TERM_TOKEN.matcher(normalizedTermText(passage));
        while (matcher.find()) {
            String term = canonicalPassageTerm(matcher.group());
            if (!term.isBlank()) terms.add(term);
        }
        return terms;
    }

    private static String normalizedTermText(String text) {
        return java.text.Normalizer.normalize(text == null ? "" : text, java.text.Normalizer.Form.NFKC)
                .toLowerCase(java.util.Locale.ROOT)
                .replace("c++", "cplusplus")
                .replace("c#", "csharp")
                .replaceAll("(?<![\\p{L}\\p{N}])\\.net(?![\\p{L}\\p{N}])", "dotnet");
    }

    private static String canonicalPassageTerm(String token) {
        String term = java.text.Normalizer.normalize(token == null ? "" : token, java.text.Normalizer.Form.NFKC)
                .toLowerCase(java.util.Locale.ROOT);
        if (term.length() > 4 && term.endsWith("ies")) return term.substring(0, term.length() - 3) + "y";
        if (term.length() > 5 && term.endsWith("es")) {
            String stem = term.substring(0, term.length() - 2);
            if (stem.endsWith("s") || stem.endsWith("x") || stem.endsWith("z")
                    || stem.endsWith("ch") || stem.endsWith("sh")) return stem;
        }
        if (term.length() > 3 && term.endsWith("s")) return term.substring(0, term.length() - 1);
        return term;
    }

    private static int matchedQueryTermCount(String passage, java.util.List<String> queryTerms) {
        if (passage == null || passage.isBlank() || queryTerms == null || queryTerms.isEmpty()) return 0;
        java.util.Set<String> passageTerms = canonicalizedPassageTerms(passage);
        int matched = 0;
        for (String queryTerm : queryTerms) {
            if (passageTermMatches(passageTerms, queryTerm)) matched++;
        }
        return matched;
    }

    private static boolean passageTermMatches(java.util.Set<String> passageTerms, String queryTerm) {
        if (passageTerms.contains(queryTerm)) return true;
        if (queryTerm.length() < 7) return false;
        for (String passageTerm : passageTerms) {
            if (passageTerm.length() >= 7 && sharedPrefixLength(queryTerm, passageTerm) >= 7) return true;
        }
        return false;
    }

    private static int sharedPrefixLength(String left, String right) {
        int length = Math.min(left.length(), right.length());
        int index = 0;
        while (index < length && left.charAt(index) == right.charAt(index)) index++;
        return index;
    }

    private static double queryTermCoverage(int matchedCount, int queryTermCount) {
        return queryTermCount <= 0 ? 0.0d : matchedCount / (double) queryTermCount;
    }

    private static boolean sufficientQueryTermMatch(int matchedCount, int queryTermCount, double coverage) {
        if (queryTermCount <= 0) return false;
        if (queryTermCount <= 2) return matchedCount == queryTermCount;
        int requiredCount = Math.max(2, (int) Math.ceil(queryTermCount * 0.5d));
        return coverage >= 0.5d && matchedCount >= Math.min(queryTermCount, requiredCount);
    }

    private static int compactConstructorPassageScore(String passage) {
        String normalized = passage.toLowerCase(java.util.Locale.ROOT);
        int score = com.example.lms.util.QueryTypeHeuristics.compactRecordConstructorQuestion(normalized) ? 3 : 0;
        for (String term : java.util.List.of("validat", "normaliz", "assign", "initializ", "component field", "at the end")) {
            if (normalized.contains(term)) score++;
        }
        return score;
    }

    private static boolean isQuotaDisabledReason(String reason) {
        return reason != null && reason.startsWith("quota_exhausted");
    }

    private void traceFreeTierQuota(int remaining, boolean exhausted, String reason) {
        try {
            TraceStore.put("web.brave.quota.monthlyQuota", Math.max(0, props.monthlyQuota()));
            TraceStore.put("web.brave.quota.remaining", Math.max(0, remaining));
            TraceStore.put("web.brave.quota.exhausted", exhausted);
            if (reason != null && !reason.isBlank()) {
                TraceStore.put("web.brave.quota.disabledReason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
            }
        } catch (Exception ignore) {
            TraceStore.put("web.brave.suppressed.freeTierQuotaTrace", true);
            // fail-soft telemetry only
        }
    }

    private Integer parseMonthlyRemainingHeader(HttpHeaders headers, String context) {
        if (headers == null) {
            return null;
        }
        String limit = headers.getFirst("X-RateLimit-Limit");
        if (limit != null) {
            String[] windows = limit.split(",");
            if (windows.length > 1 && "0".equals(windows[windows.length - 1].trim())) return null;
        }
        String remainingHeader = headers.getFirst("X-RateLimit-Remaining");
        if (remainingHeader == null || remainingHeader.isBlank()) {
            return null;
        }
        try {
            String[] parts = remainingHeader.split(",");
            String candidate = parts[parts.length - 1].trim();
            return Integer.parseInt(candidate);
        } catch (NumberFormatException e) {
            TraceStore.put("web.brave.suppressed.parseMonthlyRemaining", true);
            TraceStore.put("web.brave.suppressed.parseMonthlyRemaining.errorType", "invalid_number");
            log.warn("[Brave] Failed to parse X-RateLimit-Remaining on {} errorType={} headerHash={} headerLength={}",
                    SafeRedactor.traceLabelOrFallback(context, "unknown"),
                    "invalid_number",
                    SafeRedactor.hashValue(remainingHeader),
                    remainingHeader.length());
            return null;
        }
    }

    private long startCooldown(long waitMs) {
        long now = System.currentTimeMillis();
        long ms = waitMs <= 0 ? DEFAULT_429_COOLDOWN_MS : waitMs;
        if (ms > MAX_429_COOLDOWN_MS) {
            ms = MAX_429_COOLDOWN_MS;
        }

        long requestedUntil = now + ms;
        long hardCapUntil = now + MAX_429_COOLDOWN_MS;

        long appliedUntil = cooldownUntilEpochMs.updateAndGet(prev -> {
            // prev may already be far in the future due to repeated 429s or clock anomalies.
            // Clamp it first so we don't get stuck skipping Brave for an unbounded period.
            long prevClamped = Math.min(prev, hardCapUntil);
            long candidate = Math.max(prevClamped, requestedUntil);
            return Math.min(candidate, hardCapUntil);
        });

        long appliedMs = Math.max(0L, appliedUntil - now);

        // keep ops visibility without spamming structured logs
        try {
            TraceStore.put("web.brave.cooldownMs", appliedMs);
            if (appliedUntil != requestedUntil) {
                TraceStore.put("web.brave.cooldown.adjusted", true);
            }
        } catch (Exception ignore) {
            TraceStore.put("web.brave.suppressed.startCooldownTrace", true);
            // ignore
        }
        return appliedMs;
    }

    private static void traceRemoteCooldown(String reason, Long retryAfterMs, long cooldownMs) {
        try {
            TraceStore.put("web.brave.cooldown.reason",
                    SafeRedactor.traceLabelOrFallback(reason == null || reason.isBlank() ? "remote" : reason, "remote"));
            TraceStore.put("web.brave.retryAfterMs", retryAfterMs);
            TraceStore.put("web.brave.cooldown.hintMs", Math.max(0L, cooldownMs));
        } catch (Throwable ignore) {
            TraceStore.put("web.brave.suppressed.remoteCooldownTrace", true);
            // fail-soft telemetry only
        }
    }

    private static long rateLimitResetToMs(HttpHeaders headers) {
        if (headers == null || org.springframework.util.StringUtils.hasText(headers.getFirst("Retry-After"))) {
            return 0L;
        }
        String reset = headers.getFirst("X-RateLimit-Reset");
        String remaining = headers.getFirst("X-RateLimit-Remaining");
        if (reset == null || remaining == null) return 0L;
        String[] resets = reset.split(",", -1);
        String[] quotas = remaining.split(",", -1);
        if (resets.length != quotas.length) return 0L;
        String limit = headers.getFirst("X-RateLimit-Limit");
        String[] limits = limit == null ? new String[0] : limit.split(",", -1);
        long waitMs = 0L;
        for (int i = 0; i < resets.length; i++) {
            try {
                // Reset is a duration in seconds, aligned with Remaining, not an epoch timestamp.
                // A positive monthly quota must not make a depleted burst window wait a month.
                if (Long.parseLong(quotas[i].trim()) != 0L) continue;
                if (limits.length == resets.length && Long.parseLong(limits[i].trim()) == 0L) continue;
                long seconds = Long.parseLong(resets[i].trim());
                if (seconds > 0) {
                    waitMs = Math.max(waitMs, Math.min(seconds, MAX_429_COOLDOWN_MS / 1000L) * 1000L);
                }
            } catch (NumberFormatException ignored) {
                // Malformed optional hints retain the existing conservative fallback.
            System.getLogger(BraveSearchService.class.getName()).log(System.Logger.Level.DEBUG,"brave rate-limit hint unparsable",ignored);}
        }
        return waitMs;
    }

    private static Long retryAfterToMs(HttpHeaders headers) {
        if (headers == null) {
            return null;
        }
        String retryAfter = headers.getFirst("Retry-After");
        if (retryAfter == null || retryAfter.isBlank()) {
            return null;
        }
        String v = retryAfter.trim();

        // Retry-After can be either delay-seconds or an HTTP-date.
        // 1) delay-seconds
        try {
            long sec = Long.parseLong(v);
            return sec < 0L ? null : Math.min(sec, MAX_429_COOLDOWN_MS / 1000L) * 1000L;
        } catch (NumberFormatException ignore) {
            TraceStore.put("web.brave.suppressed.retryAfterSecondsParse", true);
            TraceStore.put("web.brave.suppressed.retryAfterSecondsParse.errorType", "invalid_number");
            // fallthrough to HTTP-date
        }

        // 2) HTTP-date (RFC_1123_DATE_TIME)
        try {
            ZonedDateTime dt = ZonedDateTime.parse(v, DateTimeFormatter.RFC_1123_DATE_TIME);
            long deltaMs = dt.toInstant().toEpochMilli() - System.currentTimeMillis();
            return Math.max(0L, Math.min(deltaMs, MAX_429_COOLDOWN_MS));
        } catch (java.time.DateTimeException ignore) {
            TraceStore.put("web.brave.suppressed.retryAfterDateParse", true);
            TraceStore.put("web.brave.suppressed.retryAfterDateParse.errorType", "invalid_date");
            return null;
        }
    }

    /**
     * On error responses (e.g. 429) Brave might still include rate-limit headers.
     * We update the local quota tracker only when the header is present.
     * (Unlike the success-path, we do NOT decrement when missing.)
     */
    private void updateQuotaFromHeadersOnError(HttpHeaders headers) {
        Integer providerRemaining = parseMonthlyRemainingHeader(headers, "error");
        if (providerRemaining != null) {
            reconcileProviderRemaining(providerRemaining);
        }
    }

    private void updateQuotaFromHeaders(HttpHeaders headers) {
        Integer providerRemaining = parseMonthlyRemainingHeader(headers, "success");
        if (providerRemaining != null) {
            reconcileProviderRemaining(providerRemaining);
            return;
        }

        // 헤더에 남은 쿼터 정보가 없으면 보수적으로 1 감소
    }

    @Override
    public SearchResult searchWithTrace(String query, int topK) {
        List<String> snippets = search(query, topK);
        return new SearchResult(snippets, null);
    }

    @Override
    public String getName() {
        return "Brave";
    }

    @Override
    public boolean supportsSiteOrSyntax() {
        // Brave Search typically supports boolean OR and site: filters.
        return true;
    }

    @Override
    public boolean isAvailable() {
        return isEnabled();
    }

    @Override
    public int getPriority() {
        return 20;
    }
}
