package com.example.lms.g2.agent;

import com.example.lms.agent.roster.ProductAgent;
import com.example.lms.display.g2.G2TextLayout;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.springframework.stereotype.Component;

/**
 * Stateless roster adapter for explicit G2 proofreading requests.
 * <p>Uses the same deterministic correction and 576x288 layout as G2 answers; no provider is called.</p>
 */
@Component
public final class G2ProofreadAgent implements ProductAgent {
    /** Stable id consumed by the existing product-agent registry. */
    @Override public String id() { return "g2-proofread"; }

    /** Return corrected lens text; blank/null inputs fail softly without exposing their content. */
    @Override public AgentResult run(AgentRequest request) {
        long started = System.nanoTime();
        if (request == null || request.message().isBlank())
            return AgentResult.failed(id(), "empty_input", 0);
        try {
            String text = G2SentencePolisher.format(request.message(), "on",
                    G2CitationFormatter.DEFAULT_MAX_CHARS, G2TextLayout.Spec.g2().totalLines());
            if (text.isBlank()) return AgentResult.failed(id(), "empty_output", elapsed(started));
            return new AgentResult(id(), "OK", text, List.of(), "deterministic", "g2-rules",
                    elapsed(started), null, Map.of("externalCalls", 0));
        } catch (RuntimeException unavailable) {
            // fail-soft: formatting failure produces a reason code, never the private input.
            return AgentResult.failed(id(), "proofread_unavailable", elapsed(started));
        }
    }

    private static long elapsed(long started) {
        return TimeUnit.NANOSECONDS.toMillis(Math.max(0, System.nanoTime() - started));
    }
}
