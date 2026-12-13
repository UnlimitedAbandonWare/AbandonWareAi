package com.example.lms.llm;

import java.util.Locale;
import java.util.Objects;
import java.util.Set;

/**
 * Classifies OpenAI API model candidates, billing lanes, monthly Pro API credits,
 * and daily complimentary data-sharing token caps without conflating ChatGPT OAuth
 * or external gateways (such as Vercel AI Gateway / TypeSafe Jev).
 *
 * <p>Policy invariants (verified against OpenAI Help 20001626 &amp; 10306912):
 * <ul>
 *   <li>{@code gpt-6.2-sol} is reserved for collaboration / ChatGPT OAuth routing and is
 *       NEVER eligible for complimentary data-sharing tokens.</li>
 *   <li>Complimentary data-sharing tokens require an eligible API organization, a positive
 *       account balance ({@code > $0}), {@link DataScope#PUBLIC_OR_SYNTHETIC} input only,
 *       non-OAuth / non-external-gateway transport, and remaining daily group quota
 *       (resets at {@code 00:00 UTC}).</li>
 *   <li>Vercel AI Gateway / TypeSafe Jev requests are always {@link BillingLane#EXTERNAL_GATEWAY_PAID}
 *       and never consume or assume OpenAI credits or complimentary tokens.</li>
 *   <li>Explicit user-selected models are never silently substituted.</li>
 * </ul>
 */
public final class OpenAiBenefitPolicy {

    public static final String COLLAB_SOL_MODEL = "gpt-6.2-sol";

    public static final long BUILD_LARGE_DAILY_CAP_TOKENS = 250_000L;
    public static final long BUILD_MINI_DAILY_CAP_TOKENS = 2_500_000L;
    public static final long LAUNCH_GROW_LARGE_DAILY_CAP_TOKENS = 1_000_000L;
    public static final long LAUNCH_GROW_MINI_DAILY_CAP_TOKENS = 10_000_000L;
    public static final double PRO_MONTHLY_API_CREDIT_USD = 200.0d;

    private static final Set<String> HIGH_CAPABILITY_MODELS = Set.of(
            "gpt-6.1-sol",
            "gpt-6-astra",
            "gpt-6-sol",
            "gpt-6-luna");

    private static final Set<String> LIGHT_THROUGHPUT_MODELS = Set.of(
            "gpt-5.6-terra",
            "gpt-5.6-luna",
            "gpt-5.4-mini-2026-03-17",
            "gpt-5.4-nano-2026-03-17",
            "gpt-5.4-mini",
            "gpt-5.4-nano");

    private OpenAiBenefitPolicy() {
    }

    public enum RoleTier {
        HIGH_CAPABILITY,
        LIGHT_THROUGHPUT,
        COLLAB_OAUTH_ONLY,
        STANDARD_PAID_ONLY
    }

    public enum UsageTier {
        NONE,
        BUILD_TIER_1_2,
        LAUNCH_GROW_TIER_3_5
    }

    public enum DataScope {
        PUBLIC_OR_SYNTHETIC,
        PRIVATE_USER_CHAT,
        CONFIDENTIAL_OR_SECRET
    }

    public enum BillingLane {
        CHATGPT_OAUTH_SUBSCRIPTION,
        OPENAI_DATA_SHARING_COMPLIMENTARY,
        OPENAI_PRO_MONTHLY_CREDIT,
        OPENAI_PAID_API,
        EXTERNAL_GATEWAY_PAID,
        BLOCKED_ZERO_BALANCE_OR_INELIGIBLE
    }

    public record BenefitRequest(
            String requestedModel,
            boolean oauthRoute,
            boolean externalGateway,
            boolean toolUseOrEvalEndpoint,
            UsageTier usageTier,
            boolean orgDataSharingEligible,
            boolean positiveAccountBalance,
            double remainingMonthlyProCreditUsd,
            DataScope dataScope,
            long usedUtcDayGroupTokens,
            long estimatedInputTokens,
            long estimatedOutputTokens) {
        public long estimatedTotalTokens() {
            return Math.max(0L, estimatedInputTokens) + Math.max(0L, estimatedOutputTokens);
        }
    }

    public record BenefitDecision(
            String effectiveModel,
            boolean userModelPreserved,
            RoleTier roleTier,
            BillingLane billingLane,
            boolean dataSharingAllowed,
            boolean overCapPaidRisk,
            long dailyGroupCapTokens,
            long remainingComplimentaryTokens,
            String reason) {
    }

    public static RoleTier classifyRoleTier(String modelId) {
        String canon = canonicalLower(modelId);
        if (canon.isEmpty()) {
            return RoleTier.STANDARD_PAID_ONLY;
        }
        if (COLLAB_SOL_MODEL.equals(canon)) {
            return RoleTier.COLLAB_OAUTH_ONLY;
        }
        if (HIGH_CAPABILITY_MODELS.contains(canon)) {
            return RoleTier.HIGH_CAPABILITY;
        }
        if (LIGHT_THROUGHPUT_MODELS.contains(canon)) {
            return RoleTier.LIGHT_THROUGHPUT;
        }
        return RoleTier.STANDARD_PAID_ONLY;
    }

    public static boolean isDataSharingComplimentaryCandidate(String modelId) {
        RoleTier tier = classifyRoleTier(modelId);
        return tier == RoleTier.HIGH_CAPABILITY || tier == RoleTier.LIGHT_THROUGHPUT;
    }

    public static long dailyComplimentaryCapTokens(RoleTier roleTier, UsageTier usageTier) {
        if (roleTier == null || usageTier == null || usageTier == UsageTier.NONE) {
            return 0L;
        }
        return switch (roleTier) {
            case HIGH_CAPABILITY -> usageTier == UsageTier.LAUNCH_GROW_TIER_3_5
                    ? LAUNCH_GROW_LARGE_DAILY_CAP_TOKENS
                    : BUILD_LARGE_DAILY_CAP_TOKENS;
            case LIGHT_THROUGHPUT -> usageTier == UsageTier.LAUNCH_GROW_TIER_3_5
                    ? LAUNCH_GROW_MINI_DAILY_CAP_TOKENS
                    : BUILD_MINI_DAILY_CAP_TOKENS;
            case COLLAB_OAUTH_ONLY, STANDARD_PAID_ONLY -> 0L;
        };
    }

    /**
     * Resolves an effective model without ever overriding an explicit user selection.
     */
    public static String resolveEffectiveModel(String userRequestedModel, RoleTier defaultAuxTier) {
        if (userRequestedModel != null && !userRequestedModel.isBlank()) {
            return userRequestedModel.trim();
        }
        if (defaultAuxTier == RoleTier.HIGH_CAPABILITY) {
            return "gpt-6.1-sol";
        }
        return "gpt-5.4-mini-2026-03-17";
    }

    public static BenefitDecision evaluate(BenefitRequest req) {
        Objects.requireNonNull(req, "req");
        boolean hasExplicitUserModel = req.requestedModel() != null && !req.requestedModel().isBlank();
        String effectiveModel = resolveEffectiveModel(req.requestedModel(), RoleTier.LIGHT_THROUGHPUT);
        RoleTier roleTier = classifyRoleTier(effectiveModel);

        if (req.externalGateway()) {
            return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                    BillingLane.EXTERNAL_GATEWAY_PAID, false, false, 0L, 0L,
                    "external_gateway_separate_billing");
        }
        if (req.oauthRoute() || effectiveModel.toLowerCase(Locale.ROOT).startsWith(ChatGptOAuthRegistration.PREFIX)) {
            return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                    BillingLane.CHATGPT_OAUTH_SUBSCRIPTION, false, false, 0L, 0L,
                    "chatgpt_oauth_route");
        }
        if (!req.positiveAccountBalance() && req.remainingMonthlyProCreditUsd() <= 0.0d) {
            return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                    BillingLane.BLOCKED_ZERO_BALANCE_OR_INELIGIBLE, false, false, 0L, 0L,
                    "zero_account_balance");
        }

        long cap = dailyComplimentaryCapTokens(roleTier, req.usageTier());
        long used = Math.max(0L, req.usedUtcDayGroupTokens());
        long remainingComp = Math.max(0L, cap - used);
        boolean scopeAllowed = req.dataScope() == DataScope.PUBLIC_OR_SYNTHETIC;
        boolean modelEligible = isDataSharingComplimentaryCandidate(effectiveModel) && !req.toolUseOrEvalEndpoint();

        if (req.orgDataSharingEligible() && req.positiveAccountBalance() && scopeAllowed && modelEligible && cap > 0L) {
            long est = req.estimatedTotalTokens();
            if (used + est <= cap) {
                return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                        BillingLane.OPENAI_DATA_SHARING_COMPLIMENTARY, true, false, cap,
                        Math.max(0L, cap - (used + est)), "complimentary_daily_tokens");
            }
            BillingLane overageLane = req.remainingMonthlyProCreditUsd() > 0.0d
                    ? BillingLane.OPENAI_PRO_MONTHLY_CREDIT
                    : BillingLane.OPENAI_PAID_API;
            return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                    overageLane, false, true, cap, remainingComp, "daily_complimentary_cap_exceeded");
        }

        String nonCompReason = roleTier == RoleTier.COLLAB_OAUTH_ONLY
                ? "collab_model_excluded_from_free_tier"
                : (!scopeAllowed ? "private_or_confidential_data_no_sharing"
                        : (req.toolUseOrEvalEndpoint() ? "tool_or_eval_excluded" : "standard_api_billing"));
        BillingLane paidLane = req.remainingMonthlyProCreditUsd() > 0.0d
                ? BillingLane.OPENAI_PRO_MONTHLY_CREDIT
                : BillingLane.OPENAI_PAID_API;
        return new BenefitDecision(effectiveModel, hasExplicitUserModel, roleTier,
                paidLane, false, false, cap, 0L, nonCompReason);
    }

    private static String canonicalLower(String modelId) {
        if (modelId == null || modelId.isBlank()) {
            return "";
        }
        String trimmed = modelId.trim();
        if (trimmed.regionMatches(true, 0, ChatGptOAuthRegistration.PREFIX, 0, ChatGptOAuthRegistration.PREFIX.length())) {
            trimmed = trimmed.substring(ChatGptOAuthRegistration.PREFIX.length()).trim();
        }
        String canon = ModelCapabilities.canonicalModelName(trimmed);
        return canon == null ? "" : canon.trim().toLowerCase(Locale.ROOT);
    }
}
