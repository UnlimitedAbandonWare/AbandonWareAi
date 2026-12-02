package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.NovaWebFailSoftProperties;
import ai.abandonware.nova.orch.ecosystem.EcosystemBufferPool;
import ai.abandonware.nova.orch.web.RuleBasedQueryAugmenter;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.SelfAskSearchBudget;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

class WebFailSoftRecirculationTest {
    @Test
    void publicAdaptiveRetryRecirculatesOnlyWithinItsRequest() {
        var properties = new NovaWebFailSoftProperties();
        var augmenter = new RuleBasedQueryAugmenter(properties);
        var aspect = new WebFailSoftSearchAspect(properties, augmenter, null, null, null,
                null, null, null, null, mock(ObjectProvider.class));
        var sharedPool = new EcosystemBufferPool(8, 60_000, 4);
        ReflectionTestUtils.setField(aspect, "ecosystemBufferPool", sharedPool);
        String query = "reference specification";
        var augmentation = augmenter.augment(query);
        String source = "Reference specification https://example.org/specification";

        TraceStore.clear();
        try {
            TraceStore.putInternal("web.publicAdaptive", true);
            var request = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            ReflectionTestUtils.invokeMethod(aspect, "applyStages", List.of(source), null, augmentation, 1, query);
            assertEquals(0, sharedPool.poolSize());

            // ChatWorkflow creates a fresh trace and restores this exact request budget.
            TraceStore.clear();
            TraceStore.putInternal("web.publicAdaptive", true);
            SelfAskSearchBudget.restore(request);
            List<String> sameRequest = ReflectionTestUtils.invokeMethod(aspect, "applyStages",
                    List.of(), null, augmentation, 1, query);
            assertTrue(sameRequest.stream().anyMatch(snippet -> snippet.contains(source)));

            TraceStore.clear();
            TraceStore.putInternal("web.publicAdaptive", true);
            SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            assertEquals(List.of(), ReflectionTestUtils.invokeMethod(aspect, "applyStages",
                    List.of(), null, augmentation, 1, query));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void publicAdaptiveSearchDoesNotBorrowUnscopedEvidenceFromAnotherRequest() {
        var properties = new NovaWebFailSoftProperties();
        var augmenter = new RuleBasedQueryAugmenter(properties);
        var aspect = new WebFailSoftSearchAspect(properties, augmenter, null, null, null,
                null, null, null, null, mock(ObjectProvider.class));
        var pool = new EcosystemBufferPool(8, 60_000, 4);
        ReflectionTestUtils.setField(aspect, "ecosystemBufferPool", pool);

        TraceStore.clear();
        try {
            pool.chargeRawAndTrace("company-request", List.of("Company financials https://example.org/company"));
            TraceStore.clear();
            TraceStore.putInternal("web.publicAdaptive", true);
            String query = "hardware USB port specifications";

            List<String> empty = ReflectionTestUtils.invokeMethod(aspect, "applyStages",
                    List.of(), null, augmenter.augment(query), 1, query);
            assertEquals(List.of(), empty);

            List<String> current = ReflectionTestUtils.invokeMethod(aspect, "applyStages",
                    List.of("Hardware USB port specifications https://example.net/hardware"),
                    null, augmenter.augment(query), 1, query);
            assertTrue(current.stream().anyMatch(snippet -> snippet.contains("https://example.net/hardware")));
            assertEquals(1, pool.poolSize());
        } finally {
            TraceStore.clear();
        }
    }

    @ParameterizedTest
    @CsvSource({"true,false", "false,false", "true,true", "false,true"})
    void recirculatedEvidenceDropsPreviousAuthority(boolean tagSnippetBody, boolean headerOnly) {
        var properties = new NovaWebFailSoftProperties();
        properties.setTagSnippetBody(tagSnippetBody);
        var augmenter = new RuleBasedQueryAugmenter(properties);
        var aspect = new WebFailSoftSearchAspect(properties, augmenter, null, null, null,
                null, null, null, null, mock(ObjectProvider.class));
        var pool = new EcosystemBufferPool(8, 60_000, 4);
        ReflectionTestUtils.setField(aspect, "ecosystemBufferPool", pool);
        String body = "Cached reference https://example.org/reference";
        String header = "[WEB:OFFICIAL|CRED:OFFICIAL]";
        pool.chargeRawAndTrace("fixture", List.of(headerOnly ? header : header + " " + body));

        String query = "synthetic cached reference";
        List<String> result = ReflectionTestUtils.invokeMethod(aspect, "applyStages",
                List.of(), null, augmenter.augment(query), 1, query);

        String expected = tagSnippetBody ? "[WEB:NOFILTER_SAFE|CRED:UNVERIFIED] " + body : body;
        assertEquals(headerOnly ? List.of() : List.of(expected), result);
    }
}
