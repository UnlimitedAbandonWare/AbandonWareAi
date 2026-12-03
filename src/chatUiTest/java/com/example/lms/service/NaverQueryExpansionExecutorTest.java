package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.search.RateLimitPolicy;
import com.example.lms.search.TraceStore;
import com.example.lms.transform.QueryTransformer;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.stubbing.Answer;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class NaverQueryExpansionExecutorTest {
    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void expansionLeavesTheOnlyModelWorkerAvailableAndForwardsRequestBudget(boolean enhanced) {
        var modelExecutor = Executors.newSingleThreadExecutor();
        var transformer = mock(QueryTransformer.class);
        var modelBudget = new AtomicReference<TimeBudget>();
        var transformBudget = new AtomicReference<TimeBudget>();
        var expanded = new AtomicBoolean();
        Answer<List<String>> waitForModel = invocation -> {
            transformBudget.set(TimeBudgetContext.get());
            var variants = modelExecutor.submit(ContextPropagation.wrapCallable((Callable<List<String>>) () -> {
                modelBudget.set(TimeBudgetContext.get());
                return List.of("spring bean dependency scopes");
            })).get(800, TimeUnit.MILLISECONDS);
            expanded.set(true);
            return variants;
        };
        when(transformer.transform(anyString(), anyString())).thenAnswer(waitForModel);
        when(transformer.transformEnhanced(anyString(), anyString())).thenAnswer(waitForModel);
        var ratePolicy = mock(RateLimitPolicy.class);
        when(ratePolicy.allowedExpansions()).thenReturn(1);
        var client = WebClient.builder().baseUrl("http://127.0.0.1").exchangeFunction(request ->
                Mono.just(ClientResponse.create(HttpStatus.OK)
                        .header("Content-Type", "application/json").body("{\"items\":[]}").build())).build();
        var service = new NaverSearchService(transformer, null, null, null, null, null, null,
                "", "fixture-local-ident", "fixture-local-value", 100L, 60L, null, ratePolicy, client, null, null);
        var budget = new TimeBudget(4_000L);
        try {
            ReflectionTestUtils.setField(service, "llmFastExecutor", modelExecutor);
            ReflectionTestUtils.setField(service, "queryTransformTimeoutMs", 500L);
            ReflectionTestUtils.setField(service, "apiTimeoutMs", 1_200L);
            ReflectionTestUtils.setField(service, "expandQueryCandidates", 2);
            TimeBudgetContext.set(budget);
            Mono<List<String>> search = ReflectionTestUtils.invokeMethod(service, "searchSnippetsInternal",
                    "spring bean dependency", 2, null, enhanced ? "fixture context" : null);
            search.block(Duration.ofSeconds(3));
            assertSame(budget, transformBudget.get(), "expansion keeps the caller budget");
            assertTrue(expanded.get(), "model child returns before the expansion fallback");
            assertSame(budget, modelBudget.get(), "model child runs before the expansion fallback");
        } finally {
            modelExecutor.shutdownNow();
            TimeBudgetContext.clear();
            TraceStore.clear();
        }
    }
}
