package com.example.lms.search.provider;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.guard.KeyResolver;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class OpenAiWebSearchOriginBudgetTest {
    private static final String QUERY = "What are the documented public web search prices?";
    private static final String SOURCE = "https://developers.openai.com/api/docs/pricing";
    private static final String CLAIM = "The pricing table lists a price per thousand calls.";
    private final TimeBudget requestBudget = new TimeBudget(15_000);
    private final PageContentScraper origin = mock(PageContentScraper.class);

    @AfterEach
    void clearRequestContext() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void verifiesTheOriginalWithPositiveSubsecondTimeAndRestoresTheParent() {
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false))).thenAnswer(invocation -> {
            long available = TimeBudgetContext.get().remainingMillis();
            assertTrue(available > 0 && available < 1_000, "The wire stage gets only the actual remainder");
            return new PageContentScraper.EvidencePage("Pricing. " + CLAIM, false);
        });

        var snippets = search(() -> waitForSynchronousSetup(3_650), 4_500);

        assertEquals(1, snippets.size(), "A normalized citation with a bounded original read must survive");
        assertTrue(snippets.get(0).contains(CLAIM));
        assertTrue(snippets.get(0).endsWith("\nURL: " + SOURCE));
        assertSame(requestBudget, TimeBudgetContext.scopedBudget());
    }

    @Test
    void callerCancellationPreventsAnyOriginalRead() {
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false))).thenReturn(
                new PageContentScraper.EvidencePage("Pricing. " + CLAIM, false));
        assertEquals(List.of(), search(requestBudget::cancel, 4_500));
        verifyNoInteractions(origin);
        assertSame(requestBudget, TimeBudgetContext.scopedBudget());
    }

    @Test
    void originalStillHasToContainTheCitedPassage() {
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false))).thenReturn(
                new PageContentScraper.EvidencePage("Public model pricing has a different table.", false));

        assertEquals(List.of(), search(() -> {}, 4_500));
    }

    private List<String> search(Runnable receive, long timeoutMs) {
        TimeBudgetContext.set(requestBudget);
        TraceStore.put("requestId", "openai-origin-budget-fixture");
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("test-credential");
        var allowance = mock(OpenAiWebSearchAllowance.class);
        when(allowance.reserve()).thenReturn(true);
        var client = WebClient.builder().exchangeFunction(request -> {
            receive.run();
            var body = """
                    {"status":"completed","output":[
                      {"type":"web_search_call","status":"completed","action":{"type":"search"}},
                      {"type":"message","content":[{"type":"output_text","text":"%s[1]","annotations":[
                        {"type":"url_citation","url":"%s","start_index":%d,"end_index":%d}]}]}]}
                    """.formatted(CLAIM, SOURCE, CLAIM.length(), CLAIM.length() + 3);
            return Mono.just(ClientResponse.create(HttpStatus.OK).header("Content-Type", "application/json")
                    .body(body).build());
        }).build();
        var service = new OpenAiWebSearchService(new ObjectMapper(), keys, allowance, origin, QUERY, client);
        return TraceStore.withSearchContext("searchExecutionId", () -> service.search(QUERY, 1, timeoutMs));
    }

    private static void waitForSynchronousSetup(long millis) {
        try {
            TimeUnit.MILLISECONDS.sleep(millis);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new AssertionError("The fixture was interrupted", interrupted);
        }
    }
}
