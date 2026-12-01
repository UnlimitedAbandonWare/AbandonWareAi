package com.example.lms.gptsearch.decision;

import com.example.lms.assist.JevChoiceAdvisor.ChoiceObservation;
import com.example.lms.gptsearch.dto.SearchMode;
import org.springframework.core.env.Environment;

/** Applies a qualified observation only within the caller's existing search permission. */
public final class JevSearchNeedAdvisor {
    public record SearchPermission(boolean callerAllowsWeb, boolean scopedWebAllowed,
            boolean privacyAllowsPublicSearch, boolean priorWebDeny, boolean inferGeneralQuestions) {}
    private final Environment environment;
    public JevSearchNeedAdvisor(Environment environment) { this.environment = environment; }

    public static boolean isHeuristicDecision(SearchDecision decision) {
        return decision != null && ("Question detected triggers light search".equals(decision.reason())
                || "No search needed (heuristic)".equals(decision.reason()));
    }
    public SearchDecision apply(SearchDecision baseline, SearchMode requestedMode,
            ChoiceObservation observation, SearchPermission permission) {
        if (baseline == null || requestedMode != SearchMode.AUTO || permission == null
                || !"on".equals(new com.example.lms.assist.JevSurfacePolicy(environment).resolve("main").mode())
                || !"true".equalsIgnoreCase(environment.getProperty("demo.jev.choice.enabled","false"))
                || !"on".equals(environment.getProperty("demo.jev.seams.search-need","off"))
                || observation == null || !observation.schemaValid() || !observation.confidenceAccepted()
                || observation.probability() == null || observation.probability().isEmpty()) return baseline;
        if (!isHeuristicDecision(baseline)) return baseline;
        String choice = observation.choice();
        String suffix = switch (choice == null ? "" : choice) {
            case "NONE" -> "web-disable"; case "LIGHT" -> "web-light"; case "DEEP" -> "web-deep"; default -> null;
        };
        if (suffix == null) return baseline;
        double probability = observation.probability().getAsDouble();
        try {
            String raw = environment.getProperty("demo.jev.confidence." + suffix);
            if (raw == null) return baseline;
            double threshold = Double.parseDouble(raw);
            if (!Double.isFinite(threshold) || threshold < 0 || threshold > 1
                    || !Double.isFinite(probability) || probability < threshold || probability > 1) return baseline;
        } catch (RuntimeException malformed) { return baseline; }
        // 당면 과제 포커스 보존: 활성화 시 DEEP 잠재 확장은 더 높은 확률 바를 넘어야 한다.
        if ("DEEP".equals(choice) && focusBalanceEnabled() && probability < expandThreshold()) return baseline;
        if ("NONE".equals(choice)) {
            return new SearchDecision(false, baseline.depth(), baseline.providers(), baseline.topK(), "Jev search-need NONE");
        }
        if (!permission.callerAllowsWeb() || !permission.scopedWebAllowed() || !permission.privacyAllowsPublicSearch()
                || permission.priorWebDeny() || (!baseline.shouldSearch() && !permission.inferGeneralQuestions())) return baseline;
        return new SearchDecision(true, SearchDecision.Depth.valueOf(choice), baseline.providers(),
                baseline.topK(), "Jev search-need " + choice);
    }
    private boolean focusBalanceEnabled() {
        return "true".equalsIgnoreCase(environment.getProperty("demo.jev.focus-balance.enabled", "false"));
    }
    private double expandThreshold() {
        try {
            return Double.parseDouble(environment.getProperty("demo.jev.focus-balance.expand-threshold", "0.85"));
        } catch (RuntimeException malformed) { return 1.0; }
    }
}
