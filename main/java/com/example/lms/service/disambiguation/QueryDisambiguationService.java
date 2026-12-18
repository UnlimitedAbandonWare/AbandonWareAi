package com.example.lms.service.disambiguation;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import ai.abandonware.nova.orch.failpattern.FailurePatternOrchestrator;

import com.example.lms.infra.resilience.IrregularityProfiler;
import com.example.lms.infra.resilience.FriendShieldPatternDetector;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.infra.resilience.AuxDownTracker;
import com.example.lms.infra.resilience.AuxBlockTracker;
import com.example.lms.infra.resilience.AuxBlockedReason;
import com.example.lms.infra.resilience.NoiseRoutingGate;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.debug.DebugEventStore;
import com.example.lms.debug.DebugProbeType;
import com.example.lms.debug.DebugEventLevel;

import com.example.lms.nlp.KoreanQueryNormalizer;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.llm.LlmClient;
import com.example.lms.search.NoiseClipper;
import com.example.lms.search.TraceStore;
import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.transform.QueryTransformerSubQueryFallback;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * 단일 LLM 호출로 사용자의 질의를 분석하여 {@link DisambiguationResult}로 돌려주는 서비스.
 * <p>
 * 과거 버전에서는 게임/교육 이외의 일반 질의를 {@link NonGameEntityHeuristics} 로
 * 차단하거나, {@link DomainTermDictionary} 에 등록된 용어를 발견하면 LLM을
 * 우회(bypass)하는 방식이었으나, 이제는 다음 원칙을 따른다.
 * <ul>
 *     <li>NonGameEntityHeuristics 는 "소프트 힌트"로만 사용하고, 절대 질의를 차단하지 않는다.</li>
 *     <li>DomainTermDictionary 에서 찾은 보호어는 LLM 프롬프트에 힌트(seed)로만 제공한다.</li>
 *     <li>항상 LLM을 한 번 호출해 JSON → {@link DisambiguationResult} 로 역직렬화한다.</li>
 * </ul>
 */
@Service
@RequiredArgsConstructor
public class QueryDisambiguationService {

    private static final Logger log = LoggerFactory.getLogger(QueryDisambiguationService.class);

    private final LlmClient llmClient;
    private final ObjectMapper om; // spring-boot-starter-json 기본 Bean
    private final DomainTermDictionary domainTermDictionary;
    private final DisambiguationPromptBuilder promptBuilder;
    private final NoiseClipper noiseClipper;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private NightmareBreaker nightmareBreaker;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private IrregularityProfiler irregularityProfiler;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private FailurePatternOrchestrator failurePatterns;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private DebugEventStore debugEventStore;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private LlmRouterAspect llmRouterAspect;

    @Value("${nova.orch.disambiguation.api-first.enabled:true}")
    private boolean disambigApiFirstEnabled;

    @Value("${nova.orch.disambiguation.api-first.route:chatgpt-oauth:auto}")
    private String disambigApiRoute;

    @Value("${nova.orch.disambiguation.api-first.timeout-ms:2500}")
    private int disambigApiTimeoutMs;

    @Value("${nova.orch.disambiguation.api-first.max-tokens:256}")
    private int disambigApiMaxTokens;

    @Value("${nova.orch.disambiguation.seed-short-skip.enabled:true}")
    private boolean disambigSeedShortSkipEnabled;

    @Value("${nova.orch.disambiguation.seed-short-skip.max-chars:40}")
    private int disambigSeedShortSkipMaxChars;

    @Value("${nova.orch.enabled:true}")
    private boolean novaOrchEnabled;

    @Value("${nova.orch.query-transformer.enabled:true}")
    private boolean novaOrchQueryTransformerEnabled;

    // Field initializer keeps plain-constructor unit tests on the legacy path;
    // Spring overrides this with local-llm.enabled (YAML default true).
    @Value("${local-llm.enabled:true}")
    private boolean localLlmEnabled = true;

    @Value("${llm.fast.base-url:${llm.base-url:}}")
    private String auxLocalFastBaseUrl = "";

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.config.LocalLlmProcessManager localLlmProcessManager;

    private static double boundedDoubleProperty(String key, double fallback, String stage) {
        String raw = System.getProperty(key);
        if (raw == null || raw.isBlank()) {
            return fallback;
        }
        try {
            double parsed = Double.parseDouble(raw.trim());
            return Double.isFinite(parsed) ? Math.max(0.0d, Math.min(1.0d, parsed)) : fallback;
        } catch (NumberFormatException ignore) {
            traceSuppressed(stage, ignore);
            return fallback;
        }
    }

    private static void traceSuppressed(String stage, Throwable failure) {
        String safeStage = SafeRedactor.traceLabelOrFallback(stage, "unknown");
        String errorType = failure == null ? "unknown" : failure.getClass().getSimpleName();
        try {
            TraceStore.put("disambig.suppressed." + safeStage, true);
            TraceStore.put("disambig.suppressed." + safeStage + ".errorType", errorType);
        } catch (RuntimeException traceFailure) {
            log.debug("[Disambiguation] suppressed trace failed stage={} errorType={}",
                    safeStage, traceFailure.getClass().getSimpleName());
        }
    }

    /**
     * 사용자 질의와 최근 대화 히스토리를 기반으로 질의를 해석한다.
     *
     * @param query   사용자의 원본 질의
     * @param history 포맷팅된 최근 대화 히스토리 (가장 오래된 것부터)
     * @return LLM이 생성한 {@link DisambiguationResult}, 실패 시 fallback 결과
     */
    public DisambiguationResult clarify(String query, List<String> history) {
        return preserveOriginalComparisonOperands(query, history, clarifyInternal(query, history));
    }

    private DisambiguationResult clarifyInternal(String query, List<String> history) {
        if (query == null || query.isBlank()) {
            return fallback("", history);
        }
        final String queryHash = SafeRedactor.hashValue(query);
        final int queryLength = query.length();

        // 1) 일반 도메인(비 게임/교육) 탐지 시 더 이상 차단하지 않고, 로그만 남긴다.
        if (NonGameEntityHeuristics.containsSuspiciousPair(query)) {
            log.debug("[Disambig] NonGameEntityHeuristics hit (SOFT): queryHash={} queryLength={}",
                    queryHash, queryLength);
        }

        // 2) 보호어 기반 seed 생성 (LLM 호출을 우회하지 않는다)
        DisambiguationResult seed = null;
        Set<String> protectedTerms = Collections.emptySet();
        try {
            protectedTerms = domainTermDictionary.findKnownTerms(query);
            if (protectedTerms != null && !protectedTerms.isEmpty()) {
                seed = createSeedResult(query, protectedTerms);
                log.debug("[Disambig] seed created from protected terms: {}", protectedTerms);
            }
        } catch (Exception e) {
            log.debug("[Disambig] DomainTermDictionary lookup failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
        }

        // Cheap skip: a short query already resolved by a protected-term seed is
        // unambiguous - return the deterministic seed instead of paying an LLM hop.
        if (disambigSeedShortSkipEnabled && seed != null
                && query.trim().length() <= disambigSeedShortSkipMaxChars) {
            traceDisambiguationSkip("seed_short", query);
            return seed;
        }

        // Query hygiene: definitional/meaning questions should not pay an extra LLM round-trip.
        // This reduces blank-response fallbacks and improves latency/stability.
        if (shouldSkipLlmForDefinitionalQuery(query, history)) {
            traceDisambiguationSkip("definitional_short", query);
            return (seed != null) ? seed : fallback(query, history);
        }
        if (shouldSkipLlmForDiagnosticSmokeQuery(query, history)) {
            traceDisambiguationSkip("diagnostic_smoke", query);
            return (seed != null) ? seed : fallback(query, history);
        }

        // UAW: Request-scoped aux degradation flags should block additional disambiguation LLM calls.
        // Even if this service is invoked, we do not want to fan out to more auxiliary LLM requests.
        try {
            var gctx = GuardContextHolder.getOrDefault();
            boolean shouldBlock = gctx != null && (gctx.isAuxHardDown() || gctx.isAuxDegraded()
                    || gctx.isCheapSearchMode()
                    || gctx.isStrikeMode() || gctx.isCompressionMode() || gctx.isBypassMode());
            if (shouldBlock) {
                AuxBlockedReason reason = AuxBlockedReason.fromContext(gctx);

                // NoiseGate: COMPRESSION-only disambiguation blocks can be a false positive.
                // Allow a small escape probability so the stage can still run sometimes.
                boolean noiseEscaped = false;
                double noiseEscapeP = 0.0;
                double noiseRoll = 1.0;
                if (reason == AuxBlockedReason.COMPRESSION) {
                    try {
                        boolean stageNoiseEnabled = Boolean.parseBoolean(System.getProperty("orch.noiseGate.disambig.compression.enabled", "true"));
                        if (stageNoiseEnabled) {
                            double irr = (gctx != null) ? gctx.getIrregularityScore() : 0.0;
                            double max = boundedDoubleProperty(
                                    "orch.noiseGate.disambig.compression.escapeP.max", 0.12d,
                                    "noiseGate.max.parse");
                            double min = boundedDoubleProperty(
                                    "orch.noiseGate.disambig.compression.escapeP.min", 0.02d,
                                    "noiseGate.min.parse");
                            double t = Math.min(1.0, Math.max(0.0, (irr - 0.35) / 0.45));
                            double escapeP = max + (min - max) * t;

                            NoiseRoutingGate.GateDecision gd = NoiseRoutingGate.decideEscape("disambig.compression", escapeP, gctx);
                            noiseEscaped = gd.escape();
                            noiseEscapeP = gd.escapeP();
                            noiseRoll = gd.roll();
                        }
                    } catch (Throwable ignore) {
                        traceSuppressed("noiseGate.compression", ignore);
                        log.debug("[Disambig] fail-soft stage={}", "noiseGate.compression");
                    }
                }

                if (!noiseEscaped) {
                    try {
                        AuxBlockTracker.markStageBlocked("disambiguation", reason, "QueryDisambiguationService.clarify", NightmareKeys.DISAMBIGUATION_CLARIFY);
                        TraceStore.putIfAbsent("aux.disambiguation", "blocked:" + reason.code());
                        TraceStore.put("aux.disambiguation.skipped", true);
                        TraceStore.put("aux.disambiguation.skipReason", reason.code());
                    } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("auxBlocked.trace", ignore); log.debug("[Disambig] fail-soft stage={}", "auxBlocked.trace"); }
                    log.debug("[Disambig] blocked by request-scoped signal ({}), using deterministic path. queryHash={} queryLength={}",
                            reason.code(), queryHash, queryLength);
                    return seed != null ? seed : fallback(query, history);
                }

                // Noise escape breadcrumbs (best-effort)
                try {
                    TraceStore.put("disambiguation.noiseEscape", true);
                    TraceStore.put("disambiguation.noiseEscape.escapeP", noiseEscapeP);
                    TraceStore.put("disambiguation.noiseEscape.roll", noiseRoll);
                } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("noiseEscape.trace", ignore); log.debug("[Disambig] fail-soft stage={}", "noiseEscape.trace"); }
                try {
                    java.util.Map<String, Object> meta = new java.util.LinkedHashMap<>();
                    meta.put("reason", reason.code());
                    meta.put("escapeP", noiseEscapeP);
                    meta.put("roll", noiseRoll);
                    AuxBlockTracker.markStageNoiseOverride(
                            "disambiguation",
                            "QueryDisambiguationService.noiseEscape(" + reason.code() + ")",
                            noiseEscapeP,
                            meta);
                } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("noiseEscape.auxOverride", ignore); log.debug("[Disambig] fail-soft stage={}", "noiseEscape.auxOverride"); }
            }
        } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("auxBlockCheck.outer", ignore); log.debug("[Disambig] fail-soft stage={}", "auxBlockCheck.outer"); }

        // ✅ Aux-down 조기 공유
        // [PATCH] Disambiguation은 "선택적 보조단"이다.
        // 보조단 브레이커 open을 hard-down/highRisk로 전파하면 STRIKE/BYPASS 남발로 품질이 급락한다.
        // (ERRORS_A: aux_down_hard → STRIKE/BYPASS → rerank OFF → web 상위 1~2개 고정)
        // 따라서 breaker-open은 degraded + 작은 irregularity bump로만 기록하고, 즉시 deterministic path로 우회한다.
        if (nightmareBreaker != null && novaOrchEnabled && novaOrchQueryTransformerEnabled) {
            boolean auxDown = nightmareBreaker.isAnyOpen(
                    NightmareKeys.QUERY_TRANSFORMER_RUN_LLM,
                    NightmareKeys.DISAMBIGUATION_CLARIFY,
                    NightmareKeys.FAST_LLM_COMPLETE
            );
            if (auxDown) {
                // [PATCH] disambiguation breaker-open => degraded only (no hard-down/highRisk)
                try {
                    AuxDownTracker.markSoft("disambiguation", "breaker-open");
                } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.auxDownSoft", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.auxDownSoft"); }
                if (irregularityProfiler != null) {
                    irregularityProfiler.bump(GuardContextHolder.getOrDefault(), 0.05, "disambiguation_breaker_open");
                }
                try {
                    TraceStore.put("aux.disambiguation", "aux-down");
                    TraceStore.put("aux.disambiguation.skipped", true);
                } catch (Exception ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.trace", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.trace"); }
                                if (debugEventStore != null) {
                    String qh = "";
                    try {
                        qh = org.apache.commons.codec.digest.DigestUtils.sha1Hex(String.valueOf(query));
                    } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.queryHash", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.queryHash"); }
                    debugEventStore.emit(
                            DebugProbeType.QUERY_TRANSFORMER,
                            DebugEventLevel.WARN,
                            "disambiguation.aux_down.breaker_open",
                            "Disambiguation skipped due to aux-down (breaker open)",
                            "QueryDisambiguationService.clarify",
                            java.util.Map.of(
                                    "queryHash", qh,
                                    "hasSeed", seed != null,
                                    "breakers", java.util.List.of(
                                            NightmareKeys.QUERY_TRANSFORMER_RUN_LLM,
                                            NightmareKeys.DISAMBIGUATION_CLARIFY,
                                            NightmareKeys.FAST_LLM_COMPLETE)),
                            null);
                }
                log.warn("[Disambig] aux-down detected, returning fallback immediately. queryHash={} queryLength={}",
                        queryHash, queryLength);
                return seed != null ? seed : fallback(query, history);
            }
        }


        // ✅ Failure-pattern cooldown: when disambiguation has recently been failing (blank/timeout),
        // skip the LLM hop and fall back deterministically to keep orchestration latency stable.
        if (failurePatterns != null) {
            try {
                if (failurePatterns.isCoolingDown("disambig")) {
                    try {
                        TraceStore.put("disambig.cooldown", true);
                    } catch (Exception ignore) { DisambiguationTraceSuppressions.trace("cooldown.trace", ignore); log.debug("[Disambig] fail-soft stage={}", "cooldown.trace"); }
                    if (irregularityProfiler != null) {
                        irregularityProfiler.bump(GuardContextHolder.getOrDefault(), 0.10, "disambiguation_cooldown");
                    }
                    if (debugEventStore != null) {
                        try {
                            String qh = org.apache.commons.codec.digest.DigestUtils.sha1Hex(String.valueOf(query));
                            debugEventStore.emit(
                                    DebugProbeType.QUERY_TRANSFORMER,
                                    DebugEventLevel.INFO,
                                    "disambiguation.cooldown.skip",
                                    "Disambiguation skipped due to failure-pattern cooldown",
                                    "QueryDisambiguationService.clarify",
                                    java.util.Map.of("queryHash", qh, "hasSeed", seed != null),
                                    null);
                        } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("cooldown.debugEvent", ignore); log.debug("[Disambig] fail-soft stage={}", "cooldown.debugEvent"); }
                    }
                    return (seed != null) ? seed : fallback(query, history);
                }
            } catch (Exception ignore) {
                DisambiguationTraceSuppressions.trace("cooldown.outer", ignore);
                log.debug("[Disambig] fail-soft stage={}", "cooldown.outer");
            }
        }

        // 3) 범용 프롬프트 생성
        String queryDisambiguationPrompt = promptBuilder.buildUniversal(query, history, seed);

        // ✅ 서킷 오픈 시 즉시 우회 (보조 단계가 전체 오케스트레이션을 끌지 않게)
        NightmareBreaker.CallPermit permit = null;
        boolean permitCompleted = false;
        boolean modelResponseReceived = false;
        long modelStarted = 0L;
        if (nightmareBreaker != null) {
            try {
                permit = nightmareBreaker.acquire(NightmareKeys.DISAMBIGUATION_CLARIFY, "disambiguation");
            } catch (NightmareBreaker.OpenCircuitException oce) {
                DisambiguationTraceSuppressions.trace("breakerOpen.exception", oce);
                log.debug("[Disambig] fail-soft stage={}", "breakerOpen.exception");
                // [PATCH] 보조단 open은 degraded만.
                try {
                    AuxDownTracker.markSoft("disambiguation", "breaker-open", oce);
                } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.exceptionSoft", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.exceptionSoft"); }
                if (irregularityProfiler != null) {
                    irregularityProfiler.bump(GuardContextHolder.getOrDefault(), 0.05, "disambiguation_breaker_open");
                }
                try {
                    TraceStore.put("aux.disambiguation", "breaker-open");
                    TraceStore.put("aux.disambiguation.skipped", true);
                } catch (Exception ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.exceptionTrace", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.exceptionTrace"); }
                if (debugEventStore != null) {
                    try {
                        String qh = org.apache.commons.codec.digest.DigestUtils.sha1Hex(String.valueOf(query));
                        debugEventStore.emit(
                                DebugProbeType.QUERY_TRANSFORMER,
                                DebugEventLevel.WARN,
                                "disambiguation.breaker_open",
                                "Disambiguation bypassed because breaker is open",
                                "QueryDisambiguationService.clarify",
                                java.util.Map.of("queryHash", qh, "hasSeed", seed != null),
                                oce);
                    } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("breakerOpen.debugEvent", ignore); log.debug("[Disambig] fail-soft stage={}", "breakerOpen.debugEvent"); }
                }
                return (seed != null) ? seed : fallback(query, history);
            }
        }

        // 4) LLM 호출 및 JSON 파싱
        try {
            // 단계별 key로 breaker 상태를 공유해야 aux-down 신호가 오케스트레이션까지 전파된다.
            modelStarted = System.nanoTime();
            String raw = callDisambiguationModel(queryDisambiguationPrompt, permit, queryHash);
            modelResponseReceived = true;
            if (raw == null || raw.isBlank()) {
                if (permit != null) {
                    permit.completeBlank("disambiguation");
                    permitCompleted = true;
                }
                log.warn("[Disambig] LLM returned blank response, falling back. queryHash={} queryLength={}",
                        queryHash, queryLength);
                if (debugEventStore != null) {
                    try {
                        String qh = org.apache.commons.codec.digest.DigestUtils.sha1Hex(String.valueOf(query));
                        debugEventStore.emit(
                                DebugProbeType.QUERY_TRANSFORMER,
                                DebugEventLevel.WARN,
                                "disambiguation.blank",
                                "Disambiguation LLM returned blank; falling back",
                                "QueryDisambiguationService.clarify",
                                java.util.Map.of("queryHash", qh),
                                null);
                    } catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("blank.debugEvent", ignore); log.debug("[Disambig] fail-soft stage={}", "blank.debugEvent"); }
                }

                if (irregularityProfiler != null) {
					irregularityProfiler.bump(GuardContextHolder.getOrDefault(), 0.15, "disambiguation_blank");
                }

				// ✅ blank는 "soft 관측"으로만 남기고, 오케스트레이션 STRIKE를 유발하지 않음
				try {
					AuxDownTracker.markSoft("disambiguation", "blank");
				} catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("blank.auxDownSoft", ignore); log.debug("[Disambig] fail-soft stage={}", "blank.auxDownSoft"); }

                // If we have a deterministic seed (protected terms), prefer it over a weak fallback.
                traceQueryRewriteFallback(query, "disambiguation-blank-fallback");
                return (seed != null) ? seed : fallback(query, history);
            }

            if (FriendShieldPatternDetector.looksLikeSilentFailure(raw)) {
                if (permit != null) {
                    permit.completeSilentFailure("disambiguation", "friendshield");
                    permitCompleted = true;
                }
                AuxDownTracker.markSoft("disambiguation", "friendshield");
                traceQueryRewriteFallback(query, "disambiguation-friendshield-fallback");
                return (seed != null) ? seed : fallback(query, history);
            }

            String cleaned = sanitizeJson(raw);

            DisambiguationResult r = om.readValue(cleaned, DisambiguationResult.class);
            if (r == null || r.getTargetObject() == null || r.getTargetObject().isBlank()) {
                if (permit != null) {
                    permit.completeSilentFailure("disambiguation", r == null ? "null-result" : "missing-target");
                    permitCompleted = true;
                }
                log.warn("[Disambig] Interpretation lacks a target, falling back. queryHash={} queryLength={}",
                        queryHash, queryLength);
                return (seed != null) ? seed : fallback(query, history);
            }

            // 5) 필드 보정 및 기본값 설정
            if (r.getRewrittenQuery() == null || r.getRewrittenQuery().isBlank()) {
                r.setRewrittenQuery(query);
            }
            if (r.getConfidence() == null || r.getConfidence().isBlank()) {
                r.setConfidence("medium");
            }
            if (r.getDetectedCategory() == null || r.getDetectedCategory().isBlank()) {
                r.setDetectedCategory("UNKNOWN");
            }
            if (r.getAttributes() == null) {
                r.setAttributes(Collections.emptyMap());
            }

            if (permit != null) {
                permit.completeSuccess(Math.max(0L, (System.nanoTime() - modelStarted) / 1_000_000L));
                permitCompleted = true;
            }
            return r;
        } catch (Exception e) {
            if (permit != null && !permitCompleted) {
                NightmareBreaker.FailureKind kind = NightmareBreaker.classify(e);
                if (kind == NightmareBreaker.FailureKind.INTERRUPTED
                        || e instanceof java.util.concurrent.CancellationException) {
                    permit.completeCancelled(e, "disambiguation");
                } else if (modelResponseReceived) {
                    permit.completeSilentFailure("disambiguation", "invalid-json");
                } else {
                    permit.completeFailure(kind, e, "disambiguation");
                }
            }
            log.warn("[Disambig] LLM disambiguation failed, falling back. queryHash={} queryLength={} errorHash={} errorLength={}",
                    queryHash, queryLength, SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            if (irregularityProfiler != null) {
                // [PATCH] disambiguation 실패는 optional stage로 취급: highRisk 플래그는 올리지 않음
                irregularityProfiler.bump(GuardContextHolder.getOrDefault(), 0.05, "disambiguation_failed");
            }

			// UAW: exception is soft degrade signal for request-scoped routing.
			try {
				AuxDownTracker.markSoft("disambiguation", "exception", e);
			} catch (Throwable ignore) { DisambiguationTraceSuppressions.trace("exception.auxDownSoft", ignore); log.debug("[Disambig] fail-soft stage={}", "exception.auxDownSoft"); }

            traceQueryRewriteFallback(query, "disambiguation-exception-fallback");
            return (seed != null) ? seed : fallback(query, history);
        }
    }

    private static DisambiguationResult preserveOriginalComparisonOperands(
            String query,
            List<String> history,
            DisambiguationResult result) {
        if (result == null) {
            return null;
        }
        List<String> operands = originalComparisonOperands(query, history);
        if (operands.size() < 2) {
            return result;
        }

        Map<String, String> attributes = new LinkedHashMap<>();
        if (result.getAttributes() != null) {
            attributes.putAll(result.getAttributes());
        }
        attributes.put("comparisonOperands", String.join(" | ", operands));
        attributes.put("comparisonOperandCount", String.valueOf(operands.size()));
        for (int i = 0; i < operands.size(); i++) {
            attributes.put("comparisonOperand" + (i + 1), operands.get(i));
        }

        String rewritten = result.getRewrittenQuery() == null ? "" : result.getRewrittenQuery();
        boolean allOperandsPresent = operands.stream().allMatch(operand -> containsOperandMention(rewritten, operand));
        boolean unconfirmedSubstitution = introducesUnconfirmedOperandAlias(rewritten, query, operands);
        if (!allOperandsPresent || unconfirmedSubstitution) {
            String restored = operandPreservingQuery(query, history, operands);
            if (!restored.isBlank()) {
                result.setRewrittenQuery(restored);
                attributes.put("comparisonRewriteFallback",
                        unconfirmedSubstitution ? "unconfirmed_name_substitution" : "missing_operand");
            }
        }

        String firstOperand = operands.get(0);
        String target = result.getTargetObject();
        if (target == null || target.isBlank() || !targetMatchesAnyOperand(target, operands)) {
            result.setTargetObject(firstOperand);
        }
        result.setAttributes(attributes);
        return result;
    }

    private static List<String> originalComparisonOperands(String query, List<String> history) {
        List<String> current = comparisonOperandsFrom(query);
        if (current.size() >= 2 || !needsHistoryComparisonOperands(query) || hasExplicitTopicShift(query)) {
            return current;
        }
        if (history == null || history.isEmpty()) {
            return current;
        }
        for (int i = history.size() - 1; i >= 0; i--) {
            String userText = userHistoryText(history.get(i));
            if (userText == null || userText.isBlank()) {
                continue;
            }
            List<String> carried = comparisonOperandsFrom(userText);
            if (carried.size() >= 2) {
                return carried;
            }
        }
        return current;
    }

    private static List<String> comparisonOperandsFrom(String text) {
        if (text == null || text.isBlank()) {
            return List.of();
        }
        try {
            QueryIntentSignals.IntentSignalResult intent = QueryIntentSignals.analyze(text);
            if (intent == null || !intent.comparisonDetected() || intent.hypotheticalOrQuoted() || intent.hasSpecialInput()) {
                return List.of();
            }
            LinkedHashSet<String> operands = new LinkedHashSet<>();
            for (String operand : intent.comparisonOperands()) {
                if (operand != null && !operand.isBlank()) {
                    operands.add(operand.strip());
                }
            }
            return operands.size() < 2 ? List.of() : List.copyOf(operands);
        } catch (RuntimeException failure) {
            traceSuppressed("comparisonOperands.extract", failure);
            return List.of();
        }
    }

    private static boolean needsHistoryComparisonOperands(String query) {
        if (query == null || query.isBlank()) {
            return false;
        }
        QueryIntentSignals.IntentSignalResult intent = analyzeIntentSignals(query);
        if (intent != null && intent.hasCoreference()) {
            return true;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        return lower.contains("둘 중") || lower.contains("둘중")
                || lower.contains("두 개 중") || lower.contains("두개 중")
                || lower.contains("양쪽") || lower.contains("전자") || lower.contains("후자")
                || lower.contains("그 둘") || lower.contains("이 둘")
                || lower.contains("the former") || lower.contains("the latter")
                || lower.contains("both of them") || lower.contains("those two");
    }

    private static boolean hasExplicitTopicShift(String query) {
        if (query == null) {
            return false;
        }
        String lower = query.toLowerCase(Locale.ROOT);
        return lower.contains("다른 주제") || lower.contains("새로운 주제")
                || lower.contains("주제 바꿔") || lower.contains("주제를 바꿔")
                || lower.contains("different topic") || lower.contains("change the subject");
    }

    private static String userHistoryText(String line) {
        if (line == null) {
            return null;
        }
        String text = line.strip();
        String lower = text.toLowerCase(Locale.ROOT);
        if (lower.startsWith("assistant:") || lower.startsWith("어시스턴트:")) {
            return null;
        }
        if (lower.startsWith("user:")) {
            return text.substring(text.indexOf(':') + 1).strip();
        }
        if (text.startsWith("사용자:")) {
            return text.substring(text.indexOf(':') + 1).strip();
        }
        return lower.startsWith("assistant") ? null : text;
    }

    private static String operandPreservingQuery(String query, List<String> history, List<String> operands) {
        String base = query == null ? "" : query.strip();
        String restored = base;
        if (!hasExplicitTopicShift(base)) {
            String carriedTopic = com.example.lms.service.FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                    base, null, history, null);
            if (carriedTopic != null && !carriedTopic.isBlank()) {
                restored = com.example.lms.service.FollowUpTopicCarryoverHelper.anchorFollowUpQuery(base, carriedTopic);
            }
        }
        if (restored == null || restored.isBlank()) {
            restored = String.join(" ", operands);
        }
        List<String> missing = new ArrayList<>();
        for (String operand : operands) {
            if (!containsOperandMention(restored, operand)) {
                missing.add(operand);
            }
        }
        if (!missing.isEmpty()) {
            restored = String.join(" ", missing) + " " + restored;
        }
        return restored.strip();
    }

    private static boolean containsOperandMention(String text, String operand) {
        return containsExactName(text, operand) || approvedExistingAliasPresent(text, operand);
    }

    private static boolean approvedExistingAliasPresent(String text, String operand) {
        if (operand == null) {
            return false;
        }
        String compact = operand.replaceAll("\\s+", "").toLowerCase(Locale.ROOT);
        return "마키바".equals(compact) && containsExactName(text, "마비카");
    }

    private static boolean containsExactName(String text, String name) {
        String normalizedText = normalizeForOperandMatch(text);
        String normalizedName = normalizeForOperandMatch(name);
        if (normalizedText.isBlank() || normalizedName.isBlank()) {
            return false;
        }
        String mention = "(?iu)(?<![\\p{L}\\p{N}_])" + java.util.regex.Pattern.quote(normalizedName)
                + "(?=(?:으로|에서|에게|부터|까지|보다|처럼|이라도|이랑|랑|은|는|이|가|을|를|의|에|도|와|과|로|만)?"
                + "(?![\\p{L}\\p{N}_]))";
        return java.util.regex.Pattern.compile(mention).matcher(normalizedText).find();
    }

    private static String normalizeForOperandMatch(String text) {
        return text == null ? "" : text.strip().replaceAll("\\h+", " ");
    }

    private static boolean introducesUnconfirmedOperandAlias(String rewritten, String originalQuery, List<String> operands) {
        if (rewritten == null || rewritten.isBlank()) {
            return false;
        }
        String original = originalQuery == null ? "" : originalQuery;
        for (String operand : operands) {
            String normalizedOperand = normalizeForOperandMatch(operand);
            if (normalizedOperand.isBlank()) {
                continue;
            }
            String quoted = java.util.regex.Pattern.quote(normalizedOperand);
            String parenthetical = "(?iu)" + quoted + "\\s*[（(][^)）]{1,80}[)）]";
            String substitution = "(?iu)" + quoted
                    + "\\s*(?:라고\\s+하셨지만|대신|instead\\s+of|rather\\s+than)";
            if ((java.util.regex.Pattern.compile(parenthetical).matcher(rewritten).find()
                    && !java.util.regex.Pattern.compile(parenthetical).matcher(original).find())
                    || java.util.regex.Pattern.compile(substitution).matcher(rewritten).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean targetMatchesAnyOperand(String target, List<String> operands) {
        String compactTarget = compactOperandKey(target);
        if (compactTarget.isEmpty()) {
            return false;
        }
        for (String operand : operands) {
            String compactOperand = compactOperandKey(operand);
            if (!compactOperand.isEmpty() && compactTarget.contains(compactOperand)) {
                return true;
            }
            if ("마키바".equals(compactOperand) && compactTarget.contains("마비카")) {
                return true;
            }
        }
        return false;
    }

    private static String compactOperandKey(String text) {
        return text == null ? "" : text.replaceAll("\\s+", "").toLowerCase(Locale.ROOT);
    }

    private void traceQueryRewriteFallback(String query, String reason) {
        try {
            QueryTransformerSubQueryFallback.threeAxisFallback(query, reason, 3);
        } catch (Throwable ignore) {
            DisambiguationTraceSuppressions.trace("queryRewriteFallback.trace", ignore);
            log.debug("[Disambig] fail-soft stage={}", "queryRewriteFallback.trace");
        }
    }

    /**
     * DomainTermDictionary 에서 발견한 보호어를 기반으로 간단한 seed 결과를 생성한다.
     * 이 seed 는 프롬프트에 힌트로만 사용된다.
     */
    private DisambiguationResult createSeedResult(String query, Set<String> terms) {
        DisambiguationResult r = new DisambiguationResult();
        r.setRewrittenQuery(query);

        if (terms != null && !terms.isEmpty()) {
            String first = terms.iterator().next();
            r.setTargetObject(first);
        }

        r.setDetectedCategory("DICTIONARY_TERM");
        r.setConfidence("high");
        r.setScore(1.0);
        return r;
    }

    /**
     * LLM 호출 실패 시 사용할 안전한 기본 결과.
     */
    
    /**
     * LLM이 JSON 응답을 ```json ... ``` 형태의 코드펜스로 감싸서 반환하는
     * 경우를 대비해, 앞뒤 코드펜스를 제거하고 공백을 정리한다.
     */
    private static String sanitizeJson(String s) {
        if (s == null) {
            return "";
        }
        String t = s.strip();
        if (t.startsWith("```")) {
            // opening fence with optional language specifier
            t = t.replaceFirst("^```(?:json)?\\s*", "");
            // closing fence
            t = t.replaceFirst("\\s*```\\s*$", "");
        }
        return t.strip();
    }

    /**
     * Query hygiene shortcut:
     * For short definitional/meaning questions, the LLM disambiguation hop tends to
     * add cost/latency and sometimes returns blanks. For these, we skip the LLM and
     * go straight to a deterministic path.
     */
    private boolean shouldSkipLlmForDefinitionalQuery(String query, List<String> history) {
        if (query == null) return true;
        String q = query.trim();
        if (q.isEmpty()) return true;

        String lower = q.toLowerCase(Locale.ROOT);

        boolean definitional =
                lower.contains("뭐냐") || lower.contains("뭐야") || lower.contains("뭔데")
                        || lower.contains("누구냐") || lower.contains("누구야") || lower.contains("누군가")
                        || lower.contains("뜻") || lower.contains("의미") || lower.contains("정의")
                        || lower.contains("무슨 뜻") || lower.contains("무슨 의미")
                        || lower.startsWith("what is ") || lower.startsWith("what's ")
                        || lower.startsWith("who is ") || lower.startsWith("who's ")
                        || lower.contains(" definition") || lower.contains(" meaning")
                        // 제품/스펙/가격류(특히 한글) → disambiguation LLM이 빈 응답/타임아웃을 유발하는 케이스가 있어 skip 대상에 포함
                        || lower.contains("사양") || lower.contains("스펙") || lower.contains("spec") || lower.contains("specs")
                        || lower.contains("가격") || lower.contains("price")
                        || lower.contains("출시") || lower.contains("출시일") || lower.contains("release date")
                        || lower.contains("무게") || lower.contains("크기") || lower.contains("배터리") || lower.contains("카메라");

        if (!definitional) return false;

        // First-turn queries without anaphoric back-references carry no prior context to disambiguate;
        // skipping the 2.5s auxiliary LLM hop up to 120 chars prevents blank/timeout DISAMBIG_FALLBACK spam.
        boolean hasHistory = history != null && !history.isEmpty();
        if (!hasHistory && !containsAnaphoricReferenceHint(lower)) {
            return q.length() <= 120;
        }
        // Conservative: when conversation history or anaphora is present, only skip for short queries.
        return q.length() <= 40;
    }

    private static boolean containsAnaphoricReferenceHint(String lower) {
        if (lower == null || lower.isBlank()) {
            return false;
        }
        return lower.startsWith("그 ")
                || lower.contains(" 그 ")
                || lower.contains("이거")
                || lower.contains("저거")
                || lower.contains("해당 ")
                || lower.contains("위에서")
                || lower.contains("방금 ")
                || lower.contains("둘 중")
                || lower.contains(" this ")
                || lower.contains(" that ")
                || lower.contains(" those ");
    }

    private boolean shouldSkipLlmForDiagnosticSmokeQuery(String query, List<String> history) {
        if (query == null) return false;
        String q = query.trim();
        if (q.isEmpty()) return false;
        String lower = q.toLowerCase(Locale.ROOT);

        boolean diagnostic =
                lower.contains("스모크")
                        || lower.contains("smoke")
                        || lower.contains("heartbeat")
                        || lower.contains("헬스체크")
                        || lower.contains("health check")
                        || lower.contains("디버그")
                        || lower.contains("debug");
        boolean localUiOrRoute =
                lower.contains("ui")
                        || lower.contains("브라우저")
                        || lower.contains("browser")
                        || lower.contains("챗봇")
                        || lower.contains("chat")
                        || lower.contains("rag/auto")
                        || lower.contains("설정")
                        || lower.contains("상태")
                        || lower.contains("경로")
                        || lower.contains("route");
        if (!diagnostic || !localUiOrRoute) return false;

        // Diagnostic smoke/status prompts should stay cheap and deterministic.
        return q.length() <= 140;
    }

    private static void traceDisambiguationSkip(String reason, String query) {
        try {
            TraceStore.put("aux.disambiguation.skipped", true);
            TraceStore.put("aux.disambiguation.skipReason",
                    SafeRedactor.traceLabelOrFallback(reason, "shortcut"));
            TraceStore.put("aux.disambiguation.skipQueryHash", SafeRedactor.hashValue(query));
            TraceStore.put("aux.disambiguation.skipQueryLength", query == null ? 0 : query.length());
            if ("diagnostic_smoke".equals(reason)) {
                TraceStore.put("aux.queryTransformer.diagnosticSmokeScope", true);
                TraceStore.putIfAbsent("aux.queryTransformer.skipped", true);
                TraceStore.putIfAbsent("aux.queryTransformer.skipReason", "diagnostic_smoke");
                TraceStore.putIfAbsent("aux.queryTransformer.skipQueryHash", SafeRedactor.hashValue(query));
                TraceStore.putIfAbsent("aux.queryTransformer.skipQueryLength", query == null ? 0 : query.length());
            }
        } catch (RuntimeException ex) {
            traceSuppressed("diagnosticSkip.trace", ex);
        }
    }

    /**
     * API-first lane for the disambiguation LLM call: one bounded registered cloud
     * route via {@link LlmRouterAspect#apiAttempt} (never enters local/auto
     * fallback), then the local fast lane as the last resort. A blank API reply is
     * terminal (handled by the existing blank path); only failures degrade local.
     */
    private String callDisambiguationModel(String prompt, NightmareBreaker.CallPermit permit, String queryHash) {
        if (disambigApiFirstEnabled && llmRouterAspect != null) {
            String key = disambigApiRoute == null ? "" : disambigApiRoute.trim();
            if (key.startsWith("llmrouter.")) {
                key = key.substring("llmrouter.".length());
            }
            if (!key.isEmpty()) {
                long apiStarted = System.nanoTime();
                try {
                    ChatModel apiModel = llmRouterAspect.apiAttempt(key, disambigApiTimeoutMs, disambigApiMaxTokens);
                    var res = apiModel == null ? null : apiModel.chat(List.of(UserMessage.from(prompt)));
                    boolean incomplete = res != null && res.finishReason() != null
                            && res.finishReason() != dev.langchain4j.model.output.FinishReason.STOP;
                    String out = incomplete || res == null || res.aiMessage() == null || res.aiMessage().text() == null
                            ? "" : res.aiMessage().text();
                    try {
                        TraceStore.put("disambig.apiLane.used", true);
                        TraceStore.put("disambig.apiLane.route", SafeRedactor.traceLabelOrFallback(key, "api"));
                        TraceStore.put("disambig.apiLane.latencyMs", Math.max(0L, (System.nanoTime() - apiStarted) / 1_000_000L));
                        TraceStore.put("disambig.apiLane.blank", out.isBlank());
                        if (incomplete) TraceStore.put("disambig.apiLane.skipReason", "incomplete_response");
                    } catch (RuntimeException traceFailure) {
                        traceSuppressed("apiLane.trace", traceFailure);
                    }
                    return out;
                } catch (RuntimeException apiFailure) {
                    try {
                        TraceStore.put("disambig.apiLane.failed", true);
                        TraceStore.put("disambig.apiLane.route", SafeRedactor.traceLabelOrFallback(key, "api"));
                        TraceStore.put("disambig.apiLane.errorType", apiFailure.getClass().getSimpleName());
                        TraceStore.put("disambig.apiLane.latencyMs", Math.max(0L, (System.nanoTime() - apiStarted) / 1_000_000L));
                    } catch (RuntimeException traceFailure) {
                        traceSuppressed("apiLane.failTrace", traceFailure);
                    }
                    log.debug("[Disambig] api lane unavailable; falling back to local fast lane. queryHash={} errorType={}",
                            queryHash, apiFailure.getClass().getSimpleName());
                }
            }
        }
        if (!localAuxLaneUsable()) {
            try {
                TraceStore.put("disambig.localLane.skipped", true);
                TraceStore.put("disambig.localLane.skipReason",
                        localLlmEnabled ? "local_unavailable" : "local_disabled");
            } catch (RuntimeException traceFailure) {
                traceSuppressed("localLane.skipTrace", traceFailure);
            }
            return "";
        }
        return permit == null
                ? llmClient.complete(prompt)
                : llmClient.completeWithPermit(permit, "disambiguation", prompt);
    }

    /**
     * Local fast-lane gate: when the managed local LLM is disabled or not READY,
     * auxiliary calls fail fast to the existing heuristic fallback (blank result)
     * instead of blocking on the fastChatModel connect/read timeout (0 local calls).
     */
    private boolean localAuxLaneUsable() {
        if (!localLlmEnabled) {
            return false;
        }
        com.example.lms.config.LocalLlmProcessManager manager = localLlmProcessManager;
        if (manager == null) {
            return true;
        }
        try {
            return manager.isAvailable(auxLocalFastBaseUrl);
        } catch (RuntimeException probeFailure) {
            traceSuppressed("localLane.availability", probeFailure);
            return true;
        }
    }

	private DisambiguationResult fallback(String query) {
        // Backward-compatible alias for the all-rounder fallback.
        return fallbackAllRounder(query, List.of());
    }

    private DisambiguationResult fallback(String query, List<String> history) {
        return fallbackAllRounder(query, history);
    }

    /**
     * Fail-soft fallback used when the LLM disambiguation step returns blank or throws.
     * Goal: keep tile/domain signals and multi-turn prior topic stable across all domains.
     */
    private DisambiguationResult fallbackAllRounder(String userQuery, List<String> history) {
        String q = userQuery == null ? "" : userQuery;
        String cleaned = q;
        try {
            if (noiseClipper != null) {
                cleaned = noiseClipper.clip(q);
            }
        } catch (Exception ignored) {
            DisambiguationTraceSuppressions.trace("fallbackAllRounder.noiseClip", ignored);
            log.debug("[Disambig] fail-soft stage={}", "fallbackAllRounder.noiseClip");
            cleaned = q;
        }
        cleaned = cleaned == null ? "" : cleaned.trim();

        String carriedTopic = com.example.lms.service.FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                cleaned, null, history, null);
        String effectiveQuery = (carriedTopic != null && !carriedTopic.isBlank())
                ? com.example.lms.service.FollowUpTopicCarryoverHelper.anchorFollowUpQuery(
                        cleaned.isBlank() ? q : cleaned, carriedTopic)
                : (cleaned.isBlank() ? q : cleaned);
        if (effectiveQuery.contains("마키바") && !effectiveQuery.contains("마비카")) {
            effectiveQuery = effectiveQuery.replace("마키바", "마비카");
        }
        QueryIntentSignals.IntentSignalResult intentSignals = analyzeIntentSignals(effectiveQuery);
        String lower = analysisText(effectiveQuery, intentSignals).toLowerCase(Locale.ROOT);
        String carriedLower = carriedTopic == null ? "" : analysisText(carriedTopic, null).toLowerCase(Locale.ROOT);

        // 1) 기관/지원금/훈련 관련
        if (containsOrgKeywords(lower)) {
            String target = pickFirstPresent(effectiveQuery, List.of("메이크인", "makein", "국민취업지원제도", "국민취업지원", "국취제", "고용센터"));
            if (target.isBlank()) target = (carriedTopic != null && !carriedTopic.isBlank()) ? carriedTopic : effectiveQuery;
            DisambiguationResult r = new DisambiguationResult();
            r.setRewrittenQuery(effectiveQuery);
            r.setDetectedCategory("EDUCATION");
            r.setConfidence(effectiveQuery.isBlank() ? "low" : "medium");
            r.setScore(0.6);
            r.setTargetObject(target);
            r.setAttributes(carriedTopic != null && !carriedTopic.isBlank()
                    ? Map.of("fallback", "true", "org.hint", "true", "carriedTopic", carriedTopic)
                    : Map.of("fallback", "true", "org.hint", "true"));
            return r;
        }

        // 2) 게임/원신 관련
        if (containsGameKeywords(lower) || containsGameKeywords(carriedLower)
                || effectiveQuery.contains("베스나") || carriedLower.contains("vesna")) {
            // MERGE_HOOK:PROJ_AGENT::DISAMBIG_ALIAS_MAKIBA_V1
            // Canonicalize known alias/typo: 마키바 -> 마비카 (Genshin: Mavuika)
            String target = selectGameTarget(effectiveQuery, intentSignals);
            if (target.isBlank()) target = (carriedTopic != null && !carriedTopic.isBlank()) ? carriedTopic : effectiveQuery;
            DisambiguationResult r = new DisambiguationResult();
            r.setRewrittenQuery(effectiveQuery);
            r.setDetectedCategory("GAME");
            r.setConfidence(effectiveQuery.isBlank() ? "low" : "medium");
            r.setScore(0.6);
            r.setTargetObject(target);
            r.setAttributes(carriedTopic != null && !carriedTopic.isBlank()
                    ? Map.of("fallback", "true", "game.hint", "true", "carriedTopic", carriedTopic)
                    : Map.of("fallback", "true", "game.hint", "true"));
            return r;
        }

        // 3) 개발/프로그래밍 관련 (Spring/Java/Python 등)
        if (containsCodingKeywords(lower)) {
            String target = (carriedTopic != null && !carriedTopic.isBlank()) ? carriedTopic : effectiveQuery;
            DisambiguationResult r = new DisambiguationResult();
            r.setRewrittenQuery(effectiveQuery);
            r.setDetectedCategory("DEV_TOPIC");
            r.setConfidence(effectiveQuery.isBlank() ? "low" : "medium");
            r.setScore(0.55);
            r.setTargetObject(target);
            r.setAttributes(carriedTopic != null && !carriedTopic.isBlank()
                    ? Map.of("fallback", "true", "coding.hint", "true", "carriedTopic", carriedTopic)
                    : Map.of("fallback", "true", "coding.hint", "true"));
            return r;
        }

        // 4) 하드웨어/전자제품 관련 (RTX/GPU/CPU 등)
        if (containsElectronicsKeywords(lower)) {
            String target = (carriedTopic != null && !carriedTopic.isBlank()) ? carriedTopic : effectiveQuery;
            DisambiguationResult r = new DisambiguationResult();
            r.setRewrittenQuery(effectiveQuery);
            r.setDetectedCategory("ELECTRONICS");
            r.setConfidence(effectiveQuery.isBlank() ? "low" : "medium");
            r.setScore(0.55);
            r.setTargetObject(target);
            r.setAttributes(carriedTopic != null && !carriedTopic.isBlank()
                    ? Map.of("fallback", "true", "electronics.hint", "true", "carriedTopic", carriedTopic)
                    : Map.of("fallback", "true", "electronics.hint", "true"));
            return r;
        }

        // 5) 기본 폴백 (GENERAL, 이력 주제 인계 포함)
        String bareName = (carriedTopic == null || carriedTopic.isBlank())
                ? com.example.lms.util.QueryTypeHeuristics.unqualifiedDefinitionName(q) : null;
        DisambiguationResult r = new DisambiguationResult();
        r.setRewrittenQuery(effectiveQuery);
        r.setDetectedCategory("GENERAL");
        r.setConfidence(carriedTopic != null && !carriedTopic.isBlank() ? "medium" : "low");
        r.setScore(carriedTopic != null && !carriedTopic.isBlank() ? 0.55 : (effectiveQuery.isBlank() ? 0.0 : 0.4));
        r.setTargetObject(carriedTopic != null && !carriedTopic.isBlank()
                ? carriedTopic : (bareName != null ? bareName : effectiveQuery));
        r.setAttributes(carriedTopic != null && !carriedTopic.isBlank()
                ? Map.of("fallback", "true", "carriedTopic", carriedTopic)
                : (bareName != null
                        ? Map.of("fallback", "true", "skipReason", "definitional_short", "unresolvedIdentity", "true")
                        : Map.of("fallback", "true")));
        return r;
    }

    private static QueryIntentSignals.IntentSignalResult analyzeIntentSignals(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        try {
            return QueryIntentSignals.analyze(query);
        } catch (RuntimeException failure) {
            traceSuppressed("fallbackAllRounder.intentSignals", failure);
            return null;
        }
    }

    private static String analysisText(String query, QueryIntentSignals.IntentSignalResult signals) {
        String normalized = null;
        if (signals != null && signals.normalizedQuery() != null && !signals.normalizedQuery().isBlank()) {
            normalized = signals.normalizedQuery();
        } else if (query != null && !query.isBlank()) {
            try {
                normalized = KoreanQueryNormalizer.normalize(query).normalized();
            } catch (RuntimeException failure) {
                traceSuppressed("fallbackAllRounder.normalize", failure);
            }
        }
        if (normalized == null || normalized.isBlank()) {
            normalized = query == null ? "" : query;
        }
        StringBuilder text = new StringBuilder(normalized);
        if (signals != null) {
            appendSignal(text, signals.domain());
            for (String entity : signals.entities()) {
                appendSignal(text, entity);
            }
            for (String axis : signals.comparisonAxes()) {
                appendSignal(text, axis);
            }
        }
        return text.toString();
    }

    private static void appendSignal(StringBuilder text, String value) {
        if (value != null && !value.isBlank()) {
            text.append('\n').append(value);
        }
    }

    private static String selectGameTarget(
            String effectiveQuery,
            QueryIntentSignals.IntentSignalResult intentSignals) {
        String firstOperand = firstComparisonOperand(intentSignals);
        if (!firstOperand.isBlank()) {
            return firstOperand;
        }
        String target = pickFirstPresent(effectiveQuery, List.of(
                "베스나", "vesna", "스커크", "skirk", "마비카", "마키바", "mavuika", "원신", "genshin"));
        if (!target.isBlank()) {
            return target;
        }
        if (intentSignals != null) {
            for (String entity : intentSignals.entities()) {
                if (entity != null && containsGameKeywords(entity.toLowerCase(Locale.ROOT))) {
                    return entity;
                }
            }
        }
        return "";
    }

    private static String firstComparisonOperand(QueryIntentSignals.IntentSignalResult intentSignals) {
        if (intentSignals == null || intentSignals.entities().isEmpty()) {
            return "";
        }
        String first = intentSignals.entities().get(0);
        return first == null ? "" : first.trim();
    }

    private static boolean containsOrgKeywords(String lower) {
        if (lower == null || lower.isBlank()) return false;
        return lower.contains("취업지원")
                || lower.contains("국민취업지원")
                || lower.contains("국취")
                || lower.contains("위탁기관")
                || lower.contains("고용센터")
                || lower.contains("직업훈련")
                || lower.contains("내일배움")
                || lower.contains("청년")
                || lower.contains("ncs")
                || lower.contains("hrd")
                || lower.contains("메이크인")
                || lower.contains("makein");
    }

    private static boolean containsGameKeywords(String lower) {
        if (lower == null || lower.isBlank()) return false;
        return lower.contains("원신")
                || lower.contains("genshin")
                || lower.contains("베스나")
                || lower.contains("vesna")
                || lower.contains("스커크")
                || lower.contains("skirk")
                || lower.contains("마비카")
                || lower.contains("마키바")
                || lower.contains("mavuika")
                || lower.contains("성유물")
                || lower.contains("파티")
                || lower.contains("빌드")
                || lower.contains("공략");
    }

    private static boolean containsCodingKeywords(String lower) {
        if (lower == null || lower.isBlank()) return false;
        return lower.contains("spring")
                || lower.contains("스프링")
                || lower.contains("@transactional")
                || lower.contains("transactional")
                || lower.contains("트랜잭션")
                || lower.contains("java")
                || lower.contains("jpa")
                || lower.contains("python")
                || lower.contains("파이썬")
                || lower.contains("react")
                || lower.contains("docker")
                || lower.contains("propagation")
                || lower.contains("rollbackfor");
    }

    private static boolean containsElectronicsKeywords(String lower) {
        if (lower == null || lower.isBlank()) return false;
        return lower.contains("rtx")
                || lower.contains("gtx")
                || lower.contains("gpu")
                || lower.contains("cpu")
                || lower.contains("3090")
                || lower.contains("3080")
                || lower.contains("4090")
                || lower.contains("그래픽카드")
                || lower.contains("tdp")
                || lower.contains("vram");
    }

    private static String pickFirstPresent(String query, List<String> candidates) {
        if (query == null || candidates == null) return "";
        String lowerQuery = query.toLowerCase(Locale.ROOT);
        for (String c : candidates) {
            if (c == null || c.isBlank()) continue;
            int index = lowerQuery.indexOf(c.toLowerCase(Locale.ROOT));
            if (index >= 0) return query.substring(index, index + c.length());
        }
        return "";
    }

    // 과거 버전과의 호환성을 위해 남겨 두지만, 더 이상 사용하지 않는 우회 경로입니다.
    @SuppressWarnings("unused")
    private DisambiguationResult bypass(String query) {
        DisambiguationResult r = new DisambiguationResult();
        r.setRewrittenQuery(query);
        r.setConfidence("high");
        r.setScore(1.0);
        return r;
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }
}
