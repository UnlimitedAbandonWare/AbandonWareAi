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
import static org.junit.jupiter.api.Assertions.assertTrue;

class RouterPolicyPromotionMatrixTest {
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
    @MethodSource("promotionMatrix")
    void shouldPromoteBaselineMatrix(String caseName, double complexity, double uncertainty, double theta,
            int maxTokens, boolean expected) {
        boolean actual = policy().shouldPromote(signal(complexity, uncertainty, theta, maxTokens));
        assertEquals(expected, actual, caseName);
    }

    @Test
    void tokenOnlyPromotesAtExactMaxTokensThreshold() {
        assertTrue(policy().shouldPromote(signal(LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, TOKENS_THRESHOLD)));
    }

    @Test
    void uncertaintyPromotesAtExactUncertaintyThreshold() {
        assertTrue(policy().shouldPromote(signal(LOW_COMPLEXITY, UNCERTAINTY_THRESHOLD, LOW_THETA, LOW_MAX_TOKENS)));
    }

    @Test
    void thetaPromotesAtExactWebEvidenceThreshold() {
        assertTrue(policy().shouldPromote(signal(LOW_COMPLEXITY, LOW_UNCERTAINTY, WEB_EVIDENCE_THRESHOLD, LOW_MAX_TOKENS)));
    }

    @Test
    void complexityAboveThresholdDoesNotPromoteByItself() {
        boolean actual = policy().shouldPromote(signal(COMPLEXITY_THRESHOLD, LOW_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS));
        assertEquals(false, actual, "complexity is ignored by the current shouldPromote baseline");
    }

    private static Stream<Arguments> promotionMatrix() {
        return Stream.of(
                matrixCase("noPromotion_lowComplexity_lowUncertainty_lowTheta_lowMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, false),
                matrixCase("uncertaintyOnlyPromotes_lowComplexity_highUncertainty_lowTheta_lowMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, LOW_THETA, LOW_MAX_TOKENS, true),
                matrixCase("thetaOnlyPromotes_lowComplexity_lowUncertainty_highTheta_lowMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("uncertaintyAndThetaPromote_lowComplexity_highUncertainty_highTheta_lowMaxTokens",
                        LOW_COMPLEXITY, HIGH_UNCERTAINTY, HIGH_THETA, LOW_MAX_TOKENS, true),
                matrixCase("tokenOnlyPromotes_lowComplexity_lowUncertainty_lowTheta_highMaxTokens",
                        LOW_COMPLEXITY, LOW_UNCERTAINTY, LOW_THETA, HIGH_MAX_TOKENS, true),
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
                matrixCase("tokenOnlyPromotes_highComplexity_lowUncertainty_lowTheta_highMaxTokens",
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
                RouteSignal.Preference.BALANCED, "promotion-matrix");
    }

    private static RouterPolicy policy() {
        RouterPolicy policy = new RouterPolicy(new MoeRoutingProps(), new QueryComplexityGate());
        ReflectionTestUtils.setField(policy, "tokensThreshold", TOKENS_THRESHOLD);
        ReflectionTestUtils.setField(policy, "complexityThreshold", COMPLEXITY_THRESHOLD);
        ReflectionTestUtils.setField(policy, "uncertaintyThreshold", UNCERTAINTY_THRESHOLD);
        ReflectionTestUtils.setField(policy, "webEvidenceThreshold", WEB_EVIDENCE_THRESHOLD);
        ReflectionTestUtils.setField(policy, "elevateOnRigidTemp", true);
        ReflectionTestUtils.setField(policy, "upgradeThreshold", UPGRADE_THRESHOLD);
        ReflectionTestUtils.setField(policy, "margin", MARGIN);
        return policy;
    }
}
