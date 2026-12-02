package com.example.lms.service.rag;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.web.BraveSearchProperties;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.http.client.MockClientHttpResponse;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * Budget-gate contract for BraveSearchService: blank normalization is classified
 * before the alias gate, same-logical phrasings ride the admitted logical slot,
 * and independent queries still face the 1/3 logical + 6-HTTP ceilings.
 */
class BraveRequestBudgetFocusedTest {
    private static final String FIXTURE_BODY = """
            {"type":"search","query":{"original":"fixture"},
             "web":{"results":[{"title":"Fixture title","url":"https://example.invalid/article",
             "description":"Fixture evidence"}]}}
            """;

    private final AtomicInteger sends = new AtomicInteger();

    @AfterEach
    void clearRequest() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void blankNormalizedQueryReportsBlankQueryInsteadOfAliasDenial() {
        var service = service();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);

        BraveSearchResult result = service.searchWithMeta("\u0001\u0002 \u0003", 5);

        assertThat(result.status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(result.message()).isEqualTo("blank query");
        assertThat(TraceStore.get("web.brave.skipped.reason")).isEqualTo("blank_query");
        assertThat(sends).hasValue(0);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(0);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(0);
    }

    @Test
    void translatedPhrasingRidesTheAdmittedLogicalQuerySlot() {
        var service = service();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        String logical = "Rovexa가 뭐냐?";
        String translated = "Rovexa 소개";

        assertThat(SelfAskSearchBudget.tryQueryAlias(logical, translated)).isTrue();

        BraveSearchResult viaPhrasing = service.searchWithMeta(translated, 5);
        assertThat(viaPhrasing.status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(viaPhrasing.snippets()).isNotEmpty();
        assertThat(sends).hasValue(1);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(1);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(1);

        BraveSearchResult viaLogical = service.searchWithMeta(logical, 5);
        assertThat(viaLogical.status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(sends).hasValue(2);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(1);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(2);
    }

    @Test
    void sanitizedPhrasingResolvesToTheSameLogicalRoot() {
        var service = service();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        String logical = "Rovexa가 뭐냐?";
        // Provider-side normalization of the phrasing (control chars stripped).
        String rawPhrasing = "Rovexa\u0001소개";
        String sanitizedPhrasing = "Rovexa 소개";

        assertThat(SelfAskSearchBudget.tryQueryAlias(logical, rawPhrasing)).isTrue();
        assertThat(service.searchWithMeta(rawPhrasing, 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta(sanitizedPhrasing, 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(sends).hasValue(2);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(1);
    }

    @Test
    void unbudgetedIndependentQueryStillDeniedWithinAutoLimit() {
        var service = service();
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        String logical = "Rovexa가 뭐냐?";
        String translated = "Rovexa 소개";

        assertThat(SelfAskSearchBudget.tryQueryAlias(logical, translated)).isTrue();
        assertThat(service.searchWithMeta(translated, 5).status()).isEqualTo(BraveSearchResult.Status.OK);

        BraveSearchResult denied = service.searchWithMeta("unrelated expansion query", 5);
        assertThat(denied.status()).isEqualTo(BraveSearchResult.Status.EXCEPTION);
        assertThat(denied.message()).isEqualTo("query_alias_denied");
        assertThat(sends).hasValue(1);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(1);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(1);
    }

    @Test
    void expansionAllowedAdmitsThreeLogicalQueriesThenDenies() {
        var service = service();
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        budget.allowExpansion("evidence-gap");

        assertThat(service.searchWithMeta("first logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("second logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("third logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);

        BraveSearchResult fourth = service.searchWithMeta("fourth logical query", 5);
        assertThat(fourth.status()).isEqualTo(BraveSearchResult.Status.EXCEPTION);
        assertThat(fourth.message()).isEqualTo("query_alias_denied");
        assertThat(sends).hasValue(3);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(3);
    }

    @Test
    void httpAllowanceStopsAtSixEvenWithAliasesAndExpansion() {
        var service = service();
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        budget.allowExpansion("evidence-gap");
        SelfAskSearchBudget.tryQueryAlias("first logical query", "first logical query translated");
        SelfAskSearchBudget.tryQueryAlias("second logical query", "second logical query translated");

        assertThat(service.searchWithMeta("first logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("first logical query translated", 5).status())
                .isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("second logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("second logical query translated", 5).status())
                .isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("third logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);
        assertThat(service.searchWithMeta("third logical query", 5).status()).isEqualTo(BraveSearchResult.Status.OK);

        BraveSearchResult seventh = service.searchWithMeta("first logical query", 5);
        assertThat(seventh.status()).isEqualTo(BraveSearchResult.Status.EXCEPTION);
        assertThat(seventh.message()).isEqualTo("request_budget_exhausted");
        assertThat(sends).hasValue(6);
        assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(3);
        assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(6);
    }

    private BraveSearchService service() {
        var props = new BraveSearchProperties(true, "https://fixture.invalid/search", "fixture-key",
                1.0d, 0, 10_000L, 200L, 2_000L);
        var service = new BraveSearchService(props);
        service.rateLimiter().setRate(100.0d);
        service.addRestTemplateInterceptorIfAbsent((request, body, execution) -> {
            sends.incrementAndGet();
            var response = new MockClientHttpResponse(FIXTURE_BODY.getBytes(StandardCharsets.UTF_8), HttpStatus.OK);
            response.getHeaders().setContentType(MediaType.APPLICATION_JSON);
            return response;
        });
        ReflectionTestUtils.setField(service, "enabled", true);
        ReflectionTestUtils.setField(service, "apiKey", "fixture-key");
        ReflectionTestUtils.setField(service, "baseUrl", "https://fixture.invalid/search");
        ReflectionTestUtils.setField(service, "adaptiveSearchEnabled", false);
        return service;
    }
}
