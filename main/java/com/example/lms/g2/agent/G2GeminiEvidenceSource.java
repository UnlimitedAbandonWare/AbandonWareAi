package com.example.lms.g2.agent;

import com.example.lms.agent.roster.ProductAgent.AgentRequest;
import com.example.lms.agent.search.GeminiSearchAgent;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * Opt-in Gemini evidence adapter for the existing G2 pipeline.
 * <p>The thread-safe search agent owns time/spend; the existing sanitizer promotes
 * external data into bounded evidence. Missing providers return an empty list.
 */
@Component
@ConditionalOnProperty(name = "g2.agent.gemini-evidence.enabled", havingValue = "true", matchIfMissing = false)
public class G2GeminiEvidenceSource implements G2EvidenceSource {
    private final GeminiSearchAgent agent;

    public G2GeminiEvidenceSource(GeminiSearchAgent agent) { this.agent = agent; }
    @Override public String name() { return "gemini"; }

    /** Fetch sanitized evidence within the caller's positive budget; failures are empty. */
    @Override public List<G2Evidence> fetch(String query, int maxItems, Duration budget) {
        if (query == null || query.isBlank() || maxItems <= 0 || budget == null
                || budget.isNegative() || budget.isZero()) return List.of();
        try {
            var result = agent.run(new AgentRequest(query, List.of(), null, "g2", budget, Map.of()));
            if (result == null || !result.ok()) return List.of();
            var evidence = result.citations().stream().filter(citation -> citation != null)
                    .limit(8).map(citation -> new G2Evidence(citation.source(), citation.title(),
                            citation.url(), result.text(), 1.0)).toList();
            return G2EvidenceSanitizer.sanitize(evidence, Math.min(8, maxItems), 400);
        } catch (RuntimeException unavailable) {
            // fail-soft: keep the other G2 evidence sources running without raw diagnostics.
            System.getLogger(getClass().getName()).log(System.Logger.Level.WARNING,
                    "[AWX][api-spend] provider=gemini reasonCode=g2_gemini_unavailable");
            return List.of();
        }
    }
}
