package com.example.lms.service.rag;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import java.util.ArrayList;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class TavilyRequestBudgetContractTest {
    private final AtomicInteger sends = new AtomicInteger();
    private final AtomicBoolean failExchange = new AtomicBoolean();
    private final Query query = Query.from("synthetic evidence");

    @AfterEach
    void clearRequest() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void countsOnlyAdmittedExchangesAgainstSharedRequestAllowance() {
        var retriever = retriever();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        for (int index = 0; index < 6; index++) {
            assertThat(retriever.retrieve(query)).hasSize(1);
        }

        assertThat(retriever.retrieve(query)).isEmpty();
        assertThat(sends).hasValue(6);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(6);
        assertThat(TraceStore.get("web.tavily.skipped.reason")).isEqualTo("search-budget");
        assertThat(TraceStore.get("web.tavily.providerEmpty")).isEqualTo(false);
        assertThat(TraceStore.get("web.tavily.attempt.runs")).asList().hasSize(6);
    }

    @Test
    void cancelledRequestMakesNoExchangeOrAttemptReceipt() {
        var retriever = retriever();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        var budget = new TimeBudget(10_000);
        budget.cancel();
        TimeBudgetContext.set(budget);

        assertThat(retriever.retrieve(query)).isEmpty();
        assertThat(sends).hasValue(0);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(0);
        assertThat(TraceStore.get("web.tavily.skipped.reason")).isEqualTo("deadline-or-cancel");
        assertThat(TraceStore.get("web.tavily.attempt.runs")).isNull();
    }

    @Test
    void elapsedRequestDeadlineMakesNoExchangeOrAttemptReceipt() {
        var retriever = retriever();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        TimeBudgetContext.set(TimeBudget.untilNanoDeadline(System.nanoTime() - 1));

        assertThat(retriever.retrieve(query)).isEmpty();
        assertThat(sends).hasValue(0);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(0);
        assertThat(TraceStore.get("web.tavily.skipped.reason")).isEqualTo("deadline-or-cancel");
        assertThat(TraceStore.get("web.tavily.attempt.runs")).isNull();
    }

    @Test
    void admittedHttpFailureClearsPreviousBudgetDenial() {
        var retriever = retriever();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertThat(retriever.retrieve(query)).hasSize(1);
        assertThat(retriever.retrieve(Query.from("different synthetic evidence"))).isEmpty();
        assertThat(TraceStore.get("web.tavily.skipped.reason")).isEqualTo("search-budget");

        failExchange.set(true);
        assertThat(retriever.retrieve(query)).isEmpty();
        assertThat(sends).hasValue(2);
        assertThat(TraceStore.get("web.tavily.failureReason")).isEqualTo("http-error");
        assertThat(TraceStore.get("web.tavily.skipped")).isEqualTo(false);
        assertThat(TraceStore.get("web.tavily.skipped.reason")).isNull();
    }

    @Test
    void parallelCallsShareOneAllowance() throws Exception {
        var retriever = retriever();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        var parent = TraceStore.context();
        var pool = Executors.newFixedThreadPool(8);
        var start = new CountDownLatch(1);
        try {
            var pending = new ArrayList<java.util.concurrent.Future<Integer>>();
            Callable<Integer> search = () -> {
                start.await();
                TraceStore.installContext(parent);
                try {
                    return retriever.retrieve(query).size();
                } finally {
                    TraceStore.clear();
                }
            };
            for (int index = 0; index < 8; index++) pending.add(pool.submit(search));
            start.countDown();
            int returned = 0;
            for (var task : pending) returned += task.get(10, TimeUnit.SECONDS);

            assertThat(returned).isEqualTo(6);
            assertThat(sends).hasValue(6);
            assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(6);
            assertThat(TraceStore.get("web.tavily.attempt.runs")).asList().hasSize(6);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void noChatAllowanceStillReturnsProviderMetadata() {
        var retriever = retriever();
        for (int index = 0; index < 7; index++) {
            var results = retriever.retrieve(query);
            assertThat(results).hasSize(1);
            assertThat(results.get(0).textSegment().metadata().getString("title")).isEqualTo("Fixture title");
            assertThat(results.get(0).textSegment().metadata().getString("url"))
                    .isEqualTo("https://example.invalid/article");
        }
        assertThat(sends).hasValue(7);
    }

    @Test
    void selfAskFallbackKeepsTavilyProvenanceWithDifferentPrimaryProvider() {
        var primary = mock(WebSearchProvider.class);
        when(primary.getName()).thenReturn("naver");
        var selfAsk = new SelfAskWebSearchRetriever(primary, null, null, null);
        var tavily = retriever().retrieve(query).get(0).textSegment();
        var candidates = new ArrayList<Content>();
        ReflectionTestUtils.invokeMethod(selfAsk, "appendTavilyContents", candidates, java.util.List.of(tavily),
                query.text(), 1);

        assertThat(candidates).hasSize(1);
        var source = candidates.get(0).textSegment().metadata();
        assertThat(source.getString("provider")).isEqualTo("tavily");
        assertThat(source.getString("title")).isEqualTo("Fixture title");
        assertThat(source.getString("url")).isEqualTo("https://example.invalid/article");
    }

    private TavilyWebSearchRetriever retriever() {
        var http = WebClient.builder().exchangeFunction(request -> {
            sends.incrementAndGet();
            return Mono.just(ClientResponse.create(failExchange.get() ? HttpStatus.INTERNAL_SERVER_ERROR : HttpStatus.OK)
                    .header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                    .body("""
                            {"results":[{"title":"Fixture title","url":"https://example.invalid/article",
                            "content":"Fixture evidence"}]}
                            """).build());
        });
        var retriever = new TavilyWebSearchRetriever(http);
        ReflectionTestUtils.setField(retriever, "baseUrl", "https://example.invalid/search");
        ReflectionTestUtils.setField(retriever, "apiKey", "fixture-only");
        ReflectionTestUtils.setField(retriever, "maxResults", 5);
        ReflectionTestUtils.setField(retriever, "timeoutMs", 2_000);
        return retriever;
    }
}
