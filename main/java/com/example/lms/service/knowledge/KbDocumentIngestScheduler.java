package com.example.lms.service.knowledge;

import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.service.vector.VectorBackendHealthService;
import com.example.lms.uaw.orchestration.UawOrchestrationGate;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.nio.file.Files;
import java.nio.file.Path;

/**
 * Idle-gated trigger for {@link KbDocumentIngestService}.
 *
 * <p>Order of cheap checks: operator pause file, input change detector (NOOP when nothing changed),
 * shared UAW gate (user absent by HTTP quiet time, CPU, breakers, stage policy), and embedding
 * backend health. Only then does a sync embed anything, so an unchanged corpus costs zero
 * provider calls and the live chat path keeps priority.</p>
 */
@Component
@ConditionalOnProperty(prefix = "agent.kb-doc-ingest", name = "enabled", havingValue = "true")
public class KbDocumentIngestScheduler {

    private static final Logger log = LoggerFactory.getLogger(KbDocumentIngestScheduler.class);
    static final String STAGE_KEY = "UAW_KB_DOC_INGEST";

    private final KbDocumentIngestService service;

    @Autowired(required = false)
    private UawOrchestrationGate uawGate;

    @Autowired(required = false)
    private VectorBackendHealthService vectorBackendHealth;

    @Value("${agent.kb-doc-ingest.pause-file:var/rag-kb/PAUSE}")
    String pauseFile = "var/rag-kb/PAUSE";

    @Value("${agent.kb-doc-ingest.require-idle:true}")
    boolean requireIdle = true;

    @Value("${agent.kb-doc-ingest.cpu-threshold:0.80}")
    double cpuThreshold = 0.80;

    private volatile String lastSkipReason = "";

    public KbDocumentIngestScheduler(KbDocumentIngestService service) {
        this.service = service;
    }

    @Scheduled(initialDelayString = "${agent.kb-doc-ingest.initial-delay-ms:90000}",
            fixedDelayString = "${agent.kb-doc-ingest.period-ms:300000}")
    public void tick() {
        String skip = skipReason();
        if (!skip.isEmpty()) {
            if (!skip.equals(lastSkipReason)) {
                log.info("[KB-DOC] skip reason={}", skip);
            }
            lastSkipReason = skip;
            return;
        }
        lastSkipReason = "";
        service.syncOnce("scheduled", this::yieldReason);
    }

    String skipReason() {
        String reason = yieldReason();
        if (!reason.isEmpty()) return reason;
        if (!service.hasWork()) return "no_change";
        if (vectorBackendHealth != null && !vectorBackendHealth.probeEmbeddingOnlyNow()) {
            return "embedding_not_ready";
        }
        return "";
    }

    String yieldReason() {
        if (pauseFile != null && !pauseFile.isBlank() && Files.exists(Path.of(pauseFile))) {
            return "operator_pause";
        }
        if (requireIdle && uawGate == null) return "uaw_missing";
        if (requireIdle && uawGate != null) {
            UawOrchestrationGate.Decision d = uawGate.decide(STAGE_KEY, cpuThreshold,
                    NightmareKeys.CHAT_DRAFT, NightmareKeys.FAST_LLM_COMPLETE);
            if (!d.allowed()) {
                return "uaw_" + d.reason();
            }
        }
        return "";
    }
}
