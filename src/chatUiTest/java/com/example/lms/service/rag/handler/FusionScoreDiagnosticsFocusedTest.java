package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.langgraph.RagGraphExecutor;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;

class FusionScoreDiagnosticsFocusedTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void reportsHowManyCandidatesContributedToEachSourceMean() {
        Map<String, Object> scorecard = new HashMap<>();
        FusionScoreDiagnostics.putScoreMeans(scorecard,
                List.of(Content.from("no score"), scored("score", Double.NaN)),
                List.of(scored("vector_score", 0), Content.from("no score")),
                List.of(scored("kg_score", 0.4), scored("kg_score", 0.8)));
        FusionScoreDiagnostics.traceScoreMeans(scorecard);

        assertThat(scorecard).containsEntry("webScoreMean", 0.0).containsEntry("webScoreObservedCount", 0)
                .containsEntry("vectorScoreMean", 0.0).containsEntry("vectorScoreObservedCount", 1)
                .containsEntry("kgScoreMean", 0.6).containsEntry("kgScoreObservedCount", 2);
        assertThat(TraceStore.get("rag.fusion.score.observedCount.web")).isEqualTo(0);
        assertThat(TraceStore.get("rag.fusion.score.observedCount.vector")).isEqualTo(1);
        assertThat(TraceStore.get("rag.fusion.score.observedCount.kg")).isEqualTo(2);
    }

    @Test
    void forwardsCountsWithMeansInLangGraphTrace() {
        Map<String, Object> scorecard = new HashMap<>();
        FusionScoreDiagnostics.putScoreMeans(scorecard,
                List.of(Content.from("no score")), List.of(scored("vector_score", 0)), List.of());
        FusionScoreDiagnostics.traceScoreMeans(scorecard);

        Map<String, Object> trace = ReflectionTestUtils.invokeMethod(RagGraphExecutor.class, "selectedTraceStore");
        assertThat(trace).containsEntry("rag.fusion.score.mean.web", 0.0)
                .containsEntry("rag.fusion.score.observedCount.web", 0)
                .containsEntry("rag.fusion.score.mean.vector", 0.0)
                .containsEntry("rag.fusion.score.observedCount.vector", 1);
    }

    private static Content scored(String key, double value) {
        return Content.from(TextSegment.from("synthetic evidence", Metadata.from(Map.of(key, value))));
    }
}
