package com.example.lms.toolbelt;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.config.FocusMemoryEmbeddingConfig;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.*;

/** Actual LangChain4j 1.0.1 adapter, synthetic loopback HTTP only; no GPU/provider credentials. */
class FocusEmbeddingHttpContractTest {
    private static final String VECTOR = "{\"object\":\"list\",\"data\":[{\"object\":\"embedding\","
            + "\"index\":0,\"embedding\":[1,0,0]}],\"model\":\"fixture-model\","
            + "\"usage\":{\"prompt_tokens\":1,\"total_tokens\":1}}";

    @BeforeEach @AfterEach void clearBudget() { TimeBudgetContext.clear(); }

    private FocusMemoryEmbeddingConfig.FocusCloudEmbedding adapter(ProviderFixtureTest.FakeProvider wire) {
        return new FocusMemoryEmbeddingConfig().focusCloudEmbedding(
                "synthetic-fixture-credential", wire.uri().toString(), "fixture-model", 3);
    }

    @Test void successfulHttpResponseProducesTheActualVectorOnce() throws Exception {
        try (var wire = new ProviderFixtureTest.FakeProvider(200, VECTOR, 0)) {
            assertArrayEquals(new float[]{1, 0, 0}, adapter(wire).embed("synthetic input").vector());
            assertEquals(1, wire.requests.get());
        }
    }

    @ParameterizedTest @ValueSource(ints = {401, 403, 429, 503})
    void errorStatusFailsWithoutRetryOrManufacturedVector(int status) throws Exception {
        try (var wire = new ProviderFixtureTest.FakeProvider(status,
                "{\"error\":{\"message\":\"synthetic fixture rejection\",\"type\":\"fixture\"}}", 0)) {
            assertThrows(RuntimeException.class, () -> adapter(wire).embed("synthetic input"));
            assertEquals(1, wire.requests.get(), "configured maxRetries=0 must reach the actual adapter");
        }
    }

    @Test void emptyEmbeddingDataCannotBeUsedAsAVector() throws Exception {
        try (var wire = new ProviderFixtureTest.FakeProvider(200, "{\"data\":[]}", 0)) {
            assertThrows(RuntimeException.class, () -> adapter(wire).embed("synthetic input"));
            assertEquals(1, wire.requests.get());
        }
    }

    @Test void delayedSocketHonorsRequestBudgetWithoutRetry() throws Exception {
        try (var wire = new ProviderFixtureTest.FakeProvider(200, VECTOR, 3500)) {
            TimeBudgetContext.set(new TimeBudget(1500));
            var failure = assertThrows(RuntimeException.class, () -> adapter(wire).embed("synthetic input"));
            boolean timeout = false;
            for (Throwable cause = failure; cause != null; cause = cause.getCause()) {
                timeout |= cause instanceof java.net.http.HttpTimeoutException;
            }
            assertTrue(timeout, "failure must come from a real HTTP timeout, not a parser or input error");
            assertEquals(1, wire.requests.get());
        }
    }
}
