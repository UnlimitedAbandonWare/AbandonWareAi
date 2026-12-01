package com.example.lms.trace;

import com.example.lms.search.TraceStore;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class AblationPenaltyContractTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void actualDropStopsAtTheScoreFloor() {
        TraceStore.put("ablation.score.current", 0.02d);
        AblationContributionTracker.recordPenalty("fixture", "fixture", 1.4d, "");

        @SuppressWarnings("unchecked")
        var row = (Map<String, Object>) TraceStore.get("ablation.scoreDelta.latest");
        assertThat(row).containsEntry("rawScoreDelta", 1.0d)
                .containsEntry("scoreBefore", 0.02d)
                .containsEntry("scoreAfter", 0.0d)
                .containsEntry("appliedScoreDrop", 0.02d);
        assertThat((double) row.get("scoreDelta")).isGreaterThan(0.02d);
    }
}
