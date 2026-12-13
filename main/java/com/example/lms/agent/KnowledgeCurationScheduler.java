package com.example.lms.agent;

import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.orchestration.OrchStageKeys;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.vector.VectorBackendHealthService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceContext;
import com.example.lms.uaw.orchestration.UawOrchestrationGate;
import lombok.RequiredArgsConstructor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;

@Component
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "agent.knowledge-curation", name = "enabled", havingValue = "true")
public class KnowledgeCurationScheduler {
    private static final Logger log = LoggerFactory.getLogger(KnowledgeCurationScheduler.class);

    private final CuriosityTriggerService curiosity;
    private final SynthesisService synthesis;
    private final KnowledgeBaseService knowledgeBase;

    @Autowired(required = false)
    private UawOrchestrationGate uawGate;

    @Autowired(required = false)
    private VectorBackendHealthService vectorBackendHealth;

    @Autowired(required = false)
    private com.example.lms.service.rag.HybridRetriever hybridRetriever;

    @Autowired(required = false)
    private KnowledgeGapLogger gapLogger;

    @Value("${uaw.curation.idle.cpu-threshold:0.75}")
    private double idleCpuThreshold;

    @Value("${agent.knowledge-curation.min-entity-codepoints:2}")
    private int minEntityCodepoints;

    @Value("${agent.knowledge-curation.blocked-entities:e,unknown,n/a,na,none,null}")
    private String blockedEntitiesCsv;

    @Value("${agent.knowledge-curation.require-grounded-collector:true}")
    private boolean requireGroundedCollector = true;

    @Value("${agent.knowledge-curation.web-collect-enabled:false}")
    private boolean webCollectEnabled = false;

    @Value("${agent.knowledge-curation.allow-curiosity-llm:false}")
    private boolean allowCuriosityLlm = false;

    private final java.util.Set<String> processedGapKeys = java.util.Collections.synchronizedSet(new java.util.LinkedHashSet<>());

    @Scheduled(initialDelayString = "${agent.knowledge-curation.initial-delay-ms:30000}",
            fixedDelayString = "${agent.knowledge-curation.period-ms:600000}")
    public void runCycle() {
        long startMs = System.currentTimeMillis();
        try (TraceContext ignored = TraceContext.attach("uaw-curation-" + startMs, "curation-" + startMs)) {

            // Guard: only curate knowledge when UAW gate allows (user absent + cpu idle + breakers OK).
            if (uawGate != null) {
                UawOrchestrationGate.Decision d = uawGate.decide(
                        OrchStageKeys.UAW_CURATION,
                        idleCpuThreshold,
                        NightmareKeys.CHAT_DRAFT,
                        NightmareKeys.FAST_LLM_COMPLETE
                );
                if (!d.allowed()) {
                    log.debug("[AGENT] Skip knowledge curation: reason={} cpu={}", d.reason(), d.cpuLoad());
                    return;
                }
            }

            // Fail-fast with 0 LLM calls when grounded collection or embeddings cannot proceed.
            if (requireGroundedCollector && hybridRetriever == null) {
                log.debug("[AWX2AF2][curation] skip reason=no_grounded_collector");
                return;
            }
            if (!embeddingReady()) {
                log.warn("[AWX2AF2][rag][starvation] skip curation reason=embedding_not_ready embeddingReady=false");
                return;
            }

            java.util.Optional<CuriosityTriggerService.KnowledgeGap> candidateGap = nextGapWithoutWastedLlm();
            if (candidateGap.isEmpty()) {
                // Normal idle state: no gap signal -> no LLM call, no log noise (was INFO every cycle).
                log.debug("[AGENT] knowledge curation noop reason=no_gap_signal");
                return;
            }
            log.info("[AGENT] Starting new knowledge curation cycle.");
            candidateGap.ifPresent(gap -> {
                String entity = normalizeEntity(gap.entityName());
                int entityLength = entityCodepointLength(entity);
                if (!isAllowedEntity(entity, entityLength)) {
                    log.info("[AWX2AF2][curation] skip reason=low_quality_entity entityLength={} domainHash={} domainLength={}",
                            entityLength, SafeRedactor.hashValue(gap.domain()), lengthOf(gap.domain()));
                    return;
                }

                CuriosityTriggerService.KnowledgeGap normalizedGap = new CuriosityTriggerService.KnowledgeGap(
                        gap.description(), gap.initialQuery(), gap.domain(), entity);
                String gapKey = SafeRedactor.hashValue(
                        (normalizedGap.domain() + "|" + normalizedGap.entityName() + "|" + normalizedGap.initialQuery()).toLowerCase(Locale.ROOT));
                if (processedGapKeys.contains(gapKey)) {
                    log.debug("[AWX2AF2][curation] skip reason=duplicate_gap gapHash={}", gapKey);
                    return;
                }

                log.info("[AGENT] Knowledge gap: entityHash={} entityLength={} domainHash={} domainLength={}",
                        SafeRedactor.hashValue(normalizedGap.entityName()), lengthOf(normalizedGap.entityName()),
                        SafeRedactor.hashValue(normalizedGap.domain()), lengthOf(normalizedGap.domain()));

                List<String> raw = collectGroundedSources(normalizedGap);
                if (raw.isEmpty()) {
                    if (requireGroundedCollector) {
                        // Do not mark processedGapKeys on empty/transient misses so recovery stays possible.
                        log.info("[AWX2AF2][curation] skip reason=no_grounded_sources entityLength={} domainHash={}",
                                entityLength, SafeRedactor.hashValue(gap.domain()));
                        return;
                    }
                    raw = List.of(
                            "QUERY: " + normalizedGap.initialQuery(),
                            "DESC: " + normalizedGap.description()
                    );
                }

                synthesis.synthesizeAndVerify(raw, normalizedGap).ifPresent(vk -> {
                    var status = knowledgeBase.integrateVerifiedKnowledge(
                            vk.domain(), vk.entityName(), vk.structuredDataJson(), vk.sources(), vk.confidenceScore()
                    );
                    if (status == KnowledgeBaseService.IntegrationStatus.CREATED
                            || status == KnowledgeBaseService.IntegrationStatus.UPDATED) {
                        recordProcessedGapKey(gapKey);
                    }
                    log.info("[AGENT] integration status={} entityHash={} entityLength={} conf={}",
                            status, SafeRedactor.hashValue(vk.entityName()), lengthOf(vk.entityName()), String.format("%.2f", vk.confidenceScore()));
                });
            });
        }
    }

    private java.util.Optional<CuriosityTriggerService.KnowledgeGap> nextGapWithoutWastedLlm() {
        if (gapLogger != null) {
            java.util.Optional<KnowledgeGapLogger.GapEvent> logged = gapLogger.poll();
            if (logged.isPresent()) {
                KnowledgeGapLogger.GapEvent evt = logged.get();
                if (evt.getQuery() != null && !evt.getQuery().isBlank() && evt.getSubject() != null && !evt.getSubject().isBlank()) {
                    String domain = (evt.getDomain() == null || evt.getDomain().isBlank()) ? "GENERAL" : evt.getDomain();
                    String desc = (evt.getIntent() == null || evt.getIntent().isBlank()) ? evt.getQuery() : evt.getIntent();
                    return java.util.Optional.of(new CuriosityTriggerService.KnowledgeGap(
                            desc, evt.getQuery(), domain, evt.getSubject()));
                }
            }
        }
        if (!allowCuriosityLlm || curiosity == null) {
            return java.util.Optional.empty();
        }
        return curiosity.findKnowledgeGap();
    }

    private void recordProcessedGapKey(String gapKey) {
        if (processedGapKeys.add(gapKey) && processedGapKeys.size() > 256) {
            synchronized (processedGapKeys) {
                java.util.Iterator<String> it = processedGapKeys.iterator();
                if (it.hasNext()) {
                    it.next();
                    it.remove();
                }
            }
        }
    }

    private List<String> collectGroundedSources(CuriosityTriggerService.KnowledgeGap gap) {
        if (hybridRetriever == null || gap == null || gap.initialQuery() == null || gap.initialQuery().isBlank()) {
            return List.of();
        }
        if (AutonomousExplorationService.isSensitiveOrBlockedQuery(gap.initialQuery())) {
            return List.of();
        }
        try {
            java.util.Map<String, Object> meta = new java.util.LinkedHashMap<>();
            meta.put("allowWeb", String.valueOf(webCollectEnabled));
            meta.put("useWebSearch", String.valueOf(webCollectEnabled));
            meta.put("allowRag", "true");
            meta.put("enableSelfAsk", "false");
            meta.put("enableAnalyze", "false");
            if (gap.domain() != null && !gap.domain().isBlank()) {
                meta.put("intent.domain", gap.domain());
            }
            List<dev.langchain4j.rag.content.Content> retrieved = hybridRetriever.retrieveAll(
                    List.of(gap.initialQuery()), 5, null, meta);
            if (retrieved == null || retrieved.isEmpty()) {
                return List.of();
            }
            List<String> grounded = new java.util.ArrayList<>();
            for (dev.langchain4j.rag.content.Content content : retrieved) {
                AutonomousExplorationService.toVerifiedSnippet(content)
                        .filter(snippet -> snippet.url() != null && !snippet.url().isBlank())
                        .ifPresent(snippet -> grounded.add("[SOURCE_URL] " + snippet.url()
                                + (snippet.title().isBlank() ? "" : "\n[TITLE] " + snippet.title())
                                + "\n[BODY]\n" + snippet.text()));
            }
            return grounded;
        } catch (Exception e) {
            log.debug("[AWX2AF2][curation] collector failed type={}", e.getClass().getSimpleName());
            return List.of();
        }
    }

    private boolean embeddingReady() {
        if (vectorBackendHealth == null) {
            return true;
        }
        return vectorBackendHealth.probeEmbeddingOnlyNow();
    }

    private boolean isAllowedEntity(String entity, int entityLength) {
        if (entityLength < Math.max(1, minEntityCodepoints)) {
            return false;
        }
        String lower = entity.toLowerCase(Locale.ROOT);
        return !blockedEntities().contains(lower);
    }

    private Set<String> blockedEntities() {
        return Arrays.stream((blockedEntitiesCsv == null ? "" : blockedEntitiesCsv).split(","))
                .map(String::trim)
                .filter(s -> !s.isBlank())
                .map(s -> s.toLowerCase(Locale.ROOT))
                .collect(Collectors.toSet());
    }

    private static String normalizeEntity(String entity) {
        if (entity == null) {
            return "";
        }
        return entity.replaceAll("[\\p{Cntrl}\\p{Z}]+", " ").trim();
    }

    private static int entityCodepointLength(String entity) {
        if (entity == null || entity.isBlank()) {
            return 0;
        }
        return (int) entity.codePoints()
                .filter(cp -> !Character.isWhitespace(cp))
                .count();
    }

    private static int lengthOf(String value) {
        return value == null ? 0 : value.length();
    }
}
