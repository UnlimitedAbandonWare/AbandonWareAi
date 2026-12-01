package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.text.BreakIterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Opt-in grounded web search agent for the product roster.
 * <p>SearchFallbackChain owns providers and spend; this stateless adapter limits
 * citations and G2 display text without exposing raw provider diagnostics.
 */
@Component
public class GeminiSearchAgent implements ProductAgent {
    private final SearchFallbackChain chain;
    private final Environment env;

    public GeminiSearchAgent(SearchFallbackChain chain, Environment env) {
        this.chain = chain;
        this.env = env;
    }

    @Override public String id() { return "gemini-search"; }
    @Override public boolean available() { return env.getProperty("gemini.search.enabled", Boolean.class, false); }

    /** Run one budgeted search; provider failures return structured failure, never exception text. */
    @Override public AgentResult run(AgentRequest request) {
        if (!available()) return new AgentResult(id(), "SKIPPED", "", List.of(), null, null,
                0, "gemini_search_disabled", Map.of());
        if (request == null || request.message().isBlank() || request.message().length() > 4000)
            return AgentResult.failed(id(), "invalid_query", 0);
        try {
            AgentResult result = chain.search(request);
            String text = "g2".equals(request.surface()) ? shortG2(result.text()) : result.text();
            return new AgentResult(id(), result.status(), text, result.citations().stream()
                    .filter(citation -> citation != null && SearchFallbackChain.safeUrl(citation.url()))
                    .distinct().limit(8).toList(), result.provider(), result.model(),
                    result.latencyMs(), result.reasonCode(), result.trace());
        } catch (RuntimeException unavailable) {
            // fail-soft: provider or accounting errors cannot escape the roster contract.
            return AgentResult.failed(id(), "gemini_search_unavailable", 0);
        }
    }

    private static String shortG2(String raw) {
        String text = raw.replaceAll("https?://\\S+", "").strip();
        BreakIterator sentences = BreakIterator.getSentenceInstance(Locale.KOREAN);
        sentences.setText(text);
        int end = 0;
        for (int count = 0; count < 3; count++) {
            int next = sentences.next();
            if (next == BreakIterator.DONE) break;
            end = next;
        }
        text = text.substring(0, end).strip();
        return text.codePointCount(0, text.length()) <= 400 ? text
                : text.substring(0, text.offsetByCodePoints(0, 400)).stripTrailing();
    }
}
