package com.example.lms.service.routing;

import com.example.lms.gptsearch.decision.RoutingConstraintDecision;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.CandidateTier;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Complexity;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Intent;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.OutputFormat;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ReasoningEffort;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Verbosity;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * Two-stage constraint-admissible calibrated model fitness selector (§9, §10, §14).
 *
 * <p>Stage 1 constructs the admissible candidate set {@code C_admissible(q)} by filtering out
 * unavailable, quota/cooldown-blocked ({@code 401/403/429}), or capability-incompatible models.
 * Stage 2 scores each admissible candidate across 10 calibrated empirical dimensions (never raw
 * LLM self-confidence) and decouples {@link ReasoningEffort} from output {@link Verbosity}.
 */
@Service
public class CalibratedModelFitnessSelector {

    public enum StrategyCandidate {
        C1_EXISTING_BASELINE,
        C2_RULE_CENTRIC,
        C3_LLM_CENTRIC,
        C4_RULE_PLUS_LLM_HYBRID,
        C5_MULTI_STAGE_REEVAL,
        C6_STRONG_MODEL_CENTRIC,
        C7_CALIBRATED_FITNESS_DYNAMIC
    }

    public record ModelCandidateProfile(
            String modelId,
            CandidateTier tier,
            boolean available,
            boolean cooldownBlocked,
            boolean supportsTools,
            boolean supportsStructuredSchema,
            int maxContextTokens,
            double reasoningCapability,
            double domainTechnicalFit,
            double toolReliability,
            double multiTurnRetention,
            double koreanLanguageQuality,
            double formatAdherence,
            double empiricalHallucinationRate,
            double normalizedLatencyCost,
            double normalizedTokenCost,
            double recentFailureRate,
            double plattSlope,
            double plattIntercept) {

        public static List<ModelCandidateProfile> defaultCatalog() {
            return List.of(
                    new ModelCandidateProfile(
                            "gpt-5.4-mini", CandidateTier.FAST, true, false, true, true, 128_000,
                            0.64, 0.68, 0.86, 0.76, 0.85, 0.86, 0.09, 0.16, 0.12, 0.02, 2.35, -0.55),
                    new ModelCandidateProfile(
                            "gpt-5.4", CandidateTier.BALANCED, true, false, true, true, 200_000,
                            0.86, 0.88, 0.94, 0.91, 0.93, 0.94, 0.04, 0.42, 0.45, 0.02, 2.50, -0.35),
                    new ModelCandidateProfile(
                            "gpt-6.2-sol", CandidateTier.STRONG, true, false, true, true, 256_000,
                            0.98, 0.97, 0.96, 0.97, 0.96, 0.97, 0.02, 0.74, 0.80, 0.03, 2.65, -0.20)
            );
        }
    }

    public record SelectionResult(
            StrategyCandidate strategy,
            String selectedModelId,
            CandidateTier selectedTier,
            ReasoningEffort reasoningEffort,
            String responseVerbosityHint,
            double calibratedWinProbability,
            double compositeFitnessScore,
            List<String> admissibleModelIds,
            Map<String, Double> candidateScores,
            String selectionReason) {
    }

    public SelectionResult select(RoutingConstraintDecision decision) {
        return select(decision, ModelCandidateProfile.defaultCatalog(), StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC);
    }

    public SelectionResult select(
            RoutingConstraintDecision decision,
            List<ModelCandidateProfile> catalog,
            StrategyCandidate strategy) {
        Objects.requireNonNull(decision, "decision");
        StrategyCandidate mode = Objects.requireNonNullElse(strategy, StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC);
        List<ModelCandidateProfile> candidates = (catalog == null || catalog.isEmpty())
                ? ModelCandidateProfile.defaultCatalog() : catalog;

        // Stage 1: Hard admissibility filter C_admissible(q)
        boolean needsStructured = decision.outputFormat() == OutputFormat.JSON
                || decision.outputFormat() == OutputFormat.TABLE;
        List<ModelCandidateProfile> admissible = new ArrayList<>();
        for (ModelCandidateProfile c : candidates) {
            if (!c.available() || c.cooldownBlocked()) {
                continue;
            }
            if (decision.toolRequired() && !c.supportsTools()) {
                continue;
            }
            if (needsStructured && !c.supportsStructuredSchema()) {
                continue;
            }
            if (decision.contextRequired() && c.maxContextTokens() < 16_000) {
                continue;
            }
            // Priority Level 3–4 quality floor: HIGH-complexity or multi-hop/verified comparisons
            // exclude FAST tier when stronger admissible models exist.
            if (mode == StrategyCandidate.C7_CALIBRATED_FITNESS_DYNAMIC
                    && decision.complexity() == Complexity.HIGH
                    && c.tier() == CandidateTier.FAST
                    && candidates.stream().anyMatch(o -> o.available() && !o.cooldownBlocked() && o.tier() != CandidateTier.FAST)) {
                continue;
            }
            admissible.add(c);
        }
        if (admissible.isEmpty()) {
            // Only relax the soft FAST-tier preference floor; NEVER relax hard capability constraints
            // (supportsTools, supportsStructuredSchema, maxContextTokens) or cooldown blocks (§15).
            for (ModelCandidateProfile c : candidates) {
                if (!c.available() || c.cooldownBlocked()) continue;
                if (decision.toolRequired() && !c.supportsTools()) continue;
                if (needsStructured && !c.supportsStructuredSchema()) continue;
                if (decision.contextRequired() && c.maxContextTokens() < 16_000) continue;
                admissible.add(c);
            }
        }
        if (admissible.isEmpty()) {
            throw new IllegalStateException("NO_CONSTRAINT_ADMISSIBLE_MODEL: no available candidate satisfies required tool/schema/context constraints");
        }

        List<String> admissibleIds = admissible.stream().map(ModelCandidateProfile::modelId).toList();
        Map<String, Double> scores = new LinkedHashMap<>();

        if (mode == StrategyCandidate.C6_STRONG_MODEL_CENTRIC) {
            ModelCandidateProfile strongest = admissible.stream()
                    .max(Comparator.comparingDouble(ModelCandidateProfile::reasoningCapability))
                    .orElse(admissible.get(0));
            for (ModelCandidateProfile c : admissible) {
                scores.put(c.modelId(), c.reasoningCapability());
            }
            return new SelectionResult(
                    mode, strongest.modelId(), strongest.tier(), ReasoningEffort.HIGH,
                    decision.verbosity().toResponseLengthHint(),
                    calibrateProbability(strongest, 0.85), 0.85,
                    admissibleIds, Map.copyOf(scores), "strong_model_centric");
        }

        if (mode == StrategyCandidate.C1_EXISTING_BASELINE) {
            ModelCandidateProfile chosen = pickByTier(admissible,
                    decision.verbosity() == Verbosity.DETAILED ? CandidateTier.STRONG : CandidateTier.BALANCED);
            ReasoningEffort coupledEffort = switch (decision.verbosity()) {
                case BRIEF -> ReasoningEffort.LOW;
                case STANDARD -> ReasoningEffort.LOW;
                case DETAILED -> ReasoningEffort.MEDIUM;
            };
            for (ModelCandidateProfile c : admissible) {
                scores.put(c.modelId(), c.modelId().equals(chosen.modelId()) ? 0.70 : 0.50);
            }
            return new SelectionResult(
                    mode, chosen.modelId(), chosen.tier(), coupledEffort,
                    decision.verbosity().toResponseLengthHint(),
                    calibrateProbability(chosen, 0.62), 0.62,
                    admissibleIds, Map.copyOf(scores), "legacy_verbosity_coupled_baseline");
        }

        // Stage 2: 10-Factor Calibrated Utility Calculation across C_admissible(q)
        ModelCandidateProfile best = null;
        double bestUtility = Double.NEGATIVE_INFINITY;
        for (ModelCandidateProfile c : admissible) {
            double u = computeTenFactorUtility(c, decision, mode);
            scores.put(c.modelId(), Math.round(u * 10000.0) / 10000.0);
            if (u > bestUtility) {
                bestUtility = u;
                best = c;
            }
        }
        Objects.requireNonNull(best);
        ReasoningEffort decoupledEffort = resolveDecoupledEffort(decision, best, mode);
        double calProb = calibrateProbability(best, bestUtility);

        return new SelectionResult(
                mode,
                best.modelId(),
                best.tier(),
                decoupledEffort,
                decision.verbosity().toResponseLengthHint(),
                Math.round(calProb * 10000.0) / 10000.0,
                Math.round(bestUtility * 10000.0) / 10000.0,
                admissibleIds,
                Map.copyOf(scores),
                "calibrated_10factor_admissible_max"
        );
    }

    /**
     * Evaluates all 10 §9.1 factors with priority-respecting weights (Level 6 latency/cost
     * acts only within the admissible quality envelope and never overrides hard constraints).
     */
    static double computeTenFactorUtility(
            ModelCandidateProfile c,
            RoutingConstraintDecision d,
            StrategyCandidate mode) {
        double requiredReasoning = switch (d.complexity()) {
            case LOW -> 0.50;
            case MEDIUM -> 0.78;
            case HIGH -> 0.94;
        };
        // 1. Question complexity fit (penalize under-provisioning sharply; mild penalty for extreme overkill on casual chat)
        double deficit = Math.max(0.0, requiredReasoning - c.reasoningCapability());
        double surplus = Math.max(0.0, c.reasoningCapability() - requiredReasoning);
        double f1ComplexityFit = 1.0 - (2.2 * deficit) - (d.complexity() == Complexity.LOW ? 0.35 * surplus : 0.05 * surplus);

        // 2. Domain suitability
        boolean technicalDomain = d.intent() == Intent.TECHNICAL_COMPARISON
                || d.intent() == Intent.TECHNICAL_EXPLANATION
                || d.intent() == Intent.INTERNAL_SYSTEM_ARCHITECTURE
                || d.intent() == Intent.CODE_EXPLANATION_NO_MUTATION;
        double f2DomainFit = technicalDomain ? c.domainTechnicalFit() : (0.75 + 0.25 * c.koreanLanguageQuality());

        // 3. Tool / retrieval reliability
        double f3ToolFit = d.toolRequired() ? c.toolReliability() : 0.90;

        // 4. Context window & multi-turn retention
        double f4ContextFit = d.contextRequired() ? c.multiTurnRetention() : 0.88;

        // 5. Korean nuance / empathy / ASR quality
        double f5KoreanFit = c.koreanLanguageQuality();

        // 6. Structured format adherence
        boolean structuredOut = d.outputFormat() != OutputFormat.PROSE;
        double f6FormatFit = structuredOut ? c.formatAdherence() : 0.90;

        // 7. Calibrated hallucination resistance (1 - empirical rate, weighted heavily when evidence/recency risk is high)
        double riskWeight = 0.14 + (0.14 * d.estimatedFailureRisk());
        double f7GroundedSafety = 1.0 - (c.empiricalHallucinationRate() * (1.0 + d.estimatedFailureRisk()));

        // 8 & 9. Latency & Token efficiency (Priority Level 6: stronger weight on casual/low-complexity, tiny on HIGH)
        double efficiencyWeight = switch (d.complexity()) {
            case LOW -> (d.intent() == Intent.CASUAL_SOCIAL || d.intent() == Intent.TEXT_TRANSFORM) ? 0.24 : 0.15;
            case MEDIUM -> 0.09;
            case HIGH -> 0.03;
        };
        if (mode == StrategyCandidate.C2_RULE_CENTRIC) {
            efficiencyWeight *= 1.15;
        }
        double f8LatencyEfficiency = 1.0 - c.normalizedLatencyCost();
        double f9CostEfficiency = 1.0 - c.normalizedTokenCost();

        // 10. Recent runtime failure penalty
        double f10Stability = 1.0 - (2.5 * c.recentFailureRate());

        return (0.24 * f1ComplexityFit)
                + (0.12 * f2DomainFit)
                + (0.10 * f3ToolFit)
                + (0.09 * f4ContextFit)
                + (0.09 * f5KoreanFit)
                + (0.08 * f6FormatFit)
                + (riskWeight * f7GroundedSafety)
                + (efficiencyWeight * 0.60 * f8LatencyEfficiency)
                + (efficiencyWeight * 0.40 * f9CostEfficiency)
                + (0.06 * f10Stability);
    }

    private static ReasoningEffort resolveDecoupledEffort(
            RoutingConstraintDecision d,
            ModelCandidateProfile chosen,
            StrategyCandidate mode) {
        if (mode == StrategyCandidate.C5_MULTI_STAGE_REEVAL && d.webSearchConstraint() == TriConstraint.CONDITIONAL) {
            return ReasoningEffort.MEDIUM;
        }
        // Decoupled: even if Verbosity == BRIEF ("짧게 설명해 줘"), HIGH complexity preserves HIGH effort!
        if (d.complexity() == Complexity.HIGH) {
            return ReasoningEffort.HIGH;
        }
        if (d.complexity() == Complexity.MEDIUM || d.verificationRequired()) {
            return ReasoningEffort.MEDIUM;
        }
        return chosen.tier() == CandidateTier.STRONG ? ReasoningEffort.MEDIUM : d.reasoningEffort();
    }

    /** Logistic Platt calibration mapping raw utility into empirical satisfaction probability. */
    static double calibrateProbability(ModelCandidateProfile profile, double utility) {
        double z = (profile.plattSlope() * utility) + profile.plattIntercept();
        return 1.0 / (1.0 + Math.exp(-z));
    }

    private static ModelCandidateProfile pickByTier(List<ModelCandidateProfile> admissible, CandidateTier target) {
        return admissible.stream()
                .filter(c -> c.tier() == target)
                .findFirst()
                .orElse(admissible.get(0));
    }
}
