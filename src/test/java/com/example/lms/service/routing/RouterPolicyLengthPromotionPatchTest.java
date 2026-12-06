package com.example.lms.service.routing;

import com.example.lms.config.MoeRoutingProps;
import com.example.lms.service.rag.QueryComplexityGate;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RouterPolicyLengthPromotionPatchTest {
    private static final int TOKENS_THRESHOLD = 280;
    private static final double COMPLEXITY_THRESHOLD = 0.55;
    private static final double UNCERTAINTY_THRESHOLD = 0.35;
    private static final double WEB_EVIDENCE_THRESHOLD = 0.55;
    private static final double UPGRADE_THRESHOLD = 0.62;
    private static final double MARGIN = 0.08;

    private static final double LOW_COMPLEXITY = 0.20;
    private static final double HIGH_COMPLEXITY = 0.90;
    private static final double LOW_UNCERTAINTY = 0.10;
    private static final double HIGH_UNCERTAINTY = 0.40;
    private static final double LOW_THETA = 0.30;
    private static final double HIGH_THETA = 0.60;
    private static final int LOW_MAX_TOKENS = 100;
    private static final int HIGH_MAX_TOKENS = 300;

    @ParameterizedTest(name = "{0}")
    @MethodSource("postPatchMatrix")
    void shouldPromotePostPatchMatrix(String caseName, double complexity, double uncertainty, double theta,
            int maxTokens, boolean expected) {
        boolean actual = policy(false).shouldPromote(signal(complexity, uncertainty, theta, maxTokens));
        assertEquals(expected, actual, caseName);
    }

    @Test
    void tokenOnlyDoesNotPromoteAtExactMaxTokensThresholdByDefault() {
        assertFalse(policy(false).shouldPromote(signal(LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, TOKENS_THRESHOLD)));
    }

    @Test
    void legacyOptInRestoresTokenOnlyPromotion() {
        assertTrue(policy(true).shouldPromote(signal(LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS)));
    }

    @Test
    void tokenCapPromotesWhenComplexitySignalIsPresent() {
        assertTrue(policy(false).shouldPromote(signal(COMPLEXITY_THRESHOLD, LOW_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS)));
    }

    @Test
    void qualityPreferenceStillPromotesWithoutTokenCap() {
        RouteSignal quality = new RouteSignal(LOW_COMPLEXITY, 0.0, LOW_UNCERTAINTY, LOW_THETA,
                RouteSignal.Intent.GENERAL, RouteSignal.Verbosity.NORMAL, LOW_MAX_TOKENS,
                RouteSignal.Preference.QUALITY, "quality-control");
        assertTrue(policy(false).shouldPromote(quality));
    }

    private static Stream<Arguments> postPatchMatrix() {
        return Stream.of(
                matrixCase("noPromotion_lowComplexity_lowUncertainty_lowTheta_lowMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, false),
                matrixCase("uncertaintyOnlyPromotes_lowComplexity_highUncertainty_lowTheta_lowMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, true),
                matrixCase("thetaOnlyPromotes_lowComplexity_lowUncertainty_highTheta_lowMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("uncertaintyAndThetaPromote_lowComplexity_highUncertainty_highTheta_lowMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("tokenOnlyDoesNotPromote_lowComplexity_lowUncertainty_lowTheta_highMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS, false),
                matrixCase("tokenAndUncertaintyPromote_lowComplexity_highUncertainty_lowTheta_highMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("tokenAndThetaPromote_lowComplexity_lowUncertainty_highTheta_highMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, HIGH_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("tokenUncertaintyAndThetaPromote_lowComplexity_highUncertainty_highTheta_highMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, HIGH_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("noPromotion_highComplexity_lowUncertainty_lowTheta_lowMaxTokens",
                        HIGH_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, false),
                matrixCase("uncertaintyOnlyPromotes_highComplexity_highUncertainty_lowTheta_lowMaxTokens",
                        HIGH_COMPLEXITY, HIGH_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, true),
                matrixCase("thetaOnlyPromotes_highComplexity_lowUncertainty_highTheta_lowMaxTokens",
                        HIGH_COMPLEXITY, LOW_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("uncertaintyAndThetaPromote_highComplexity_highUncertainty_highTheta_lowMaxTokens",
                        HIGH_COMPLEXITY, HIGH_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("tokenWithComplexityPromotes_highComplexity_lowUncertainty_lowTheta_highMaxTokens",
                        HIGH_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("tokenAndUncertaintyPromote_highComplexity_highUncertainty_lowTheta_highMaxTokens",
                        HIGH_COMPLEXITY, HIGH_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("tokenAndThetaPromote_highComplexity_lowUncertainty_highTheta_highMaxTokens",
                        HIGH_COMPLEXITY, LOW_UNCERTAINTY, HIGH_THETA, HIGH_MAX_TOKENS, true),
                matrixCase("tokenUncertaintyAndThetaPromote_highComplexity_highUncertainty_highTheta_highMaxTokens",
                        HIGH_COMPLEXITY, HIGH_UNCERTAINTY, HIGH_THETA, HIGH_MAX_TOKENS, true));
    }

    private static Arguments matrixCase(String caseName, double complexity, double uncertainty, double theta,
            int maxTokens, boolean expected) {
        return Arguments.of(caseName, complexity, uncertainty, theta, maxTokens, expected);
    }

    private static RouteSignal signal(double complexity, double uncertainty, double theta, int maxTokens) {
        return new RouteSignal(complexity, 0.0, uncertainty, theta,
                RouteSignal.Intent.GENERAL, RouteSignal.Verbosity.NORMAL, maxTokens,
                RouteSignal.Preference.BALANCED, "length-promotion-patch");
    }

    private static RouterPolicy policy(boolean legacyTokenOnlyPromotion) {
        RouterPolicy policy = new RouterPolicy(new MoeRoutingProps(), new QueryComplexityGate());
        ReflectionTestUtils.setField(policy, "tokensThreshold", TOKENS_THRESHOLD);
        ReflectionTestUtils.setField(policy, "complexityThreshold", COMPLEXITY_THRESHOLD);
        ReflectionTestUtils.setField(policy, "uncertaintyThreshold", UNCERTAINTY_THRESHOLD);
        ReflectionTestUtils.setField(policy, "webEvidenceThreshold", WEB_EVIDENCE_THRESHOLD);
        ReflectionTestUtils.setField(policy, "elevateOnRigidTemp", true);
        ReflectionTestUtils.setField(policy, "upgradeThreshold", UPGRADE_THRESHOLD);
        ReflectionTestUtils.setField(policy, "margin", MARGIN);
        ReflectionTestUtils.setField(policy, "legacyTokenOnlyPromotion", legacyTokenOnlyPromotion);
        return policy;
    }
}
