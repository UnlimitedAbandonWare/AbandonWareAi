package com.example.lms.search.provider;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.guard.KeyResolver;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.client.reactive.MockClientHttpRequest;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.ExchangeStrategies;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class OpenAiWebSearchFocusedTest {
    private static final String QUERY = "What are the documented OpenAI web search prices?";
    private static final String SOURCE = "https://developers.openai.com/api/docs/pricing";
    private static final String CLAIM = "The web tool lists a price per thousand calls. ";
    private static final String PROVIDER_REQUEST_ID = "req_fixture_search_01";
    private static final String PROVIDER_RESPONSE_ID = "resp_fixture_search_01";
    private static final String ECHOED_MODEL = "gpt-5.6-luna-2026-11-30";
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-02T12:00:00Z"), ZoneOffset.UTC);
    private static final ObjectMapper JSON = new ObjectMapper();
    @TempDir Path temp;

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void sendsOnlyApprovedTextAndProjectsObservedCitationsAndUsage() throws Exception {
        var body = new AtomicReference<String>();
        var calls = new AtomicInteger();
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var client = WebClient.builder().exchangeFunction(request -> {
            calls.incrementAndGet();
            assertEquals("https://api.openai.com/v1/responses", request.url().toString());
            var output = new MockClientHttpRequest(request.method(), request.url());
            return request.writeTo(output, ExchangeStrategies.withDefaults())
                    .then(Mono.defer(output::getBodyAsString)).map(sent -> {
                        body.set(sent);
                        return jsonResponse(response("completed", "completed", "search"));
                    });
        }).build();
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false))).thenReturn(
                new PageContentScraper.EvidencePage("Pricing details. " + CLAIM + "Check the published table.", false));
        var service = new OpenAiWebSearchService(JSON, keys, allowance("success", 50), origin, QUERY, client);
        var snippets = inSearch(() -> service.search(QUERY, 3, 2000));
        assertEquals(1, snippets.size());
        assertTrue(snippets.get(0).contains(CLAIM.trim()));
        assertTrue(snippets.get(0).contains("Check the published table."));
        assertTrue(snippets.get(0).endsWith("\nURL: " + SOURCE));
        assertFalse(snippets.get(0).contains("unverified.example"));
        var sent = JSON.readTree(body.get());
        assertEquals(QUERY, sent.path("input").asText());
        assertFalse(sent.path("store").asBoolean(true));
        assertEquals("default", sent.path("service_tier").asText());
        assertEquals(1, sent.path("max_tool_calls").asInt());
        assertEquals("web_search", sent.path("tools").path(0).path("type").asText());
        assertFalse(sent.has("previous_response_id"));
        assertEquals(List.of(), TraceStore.withSearchContext("searchExecutionId", () -> service.search(QUERY, 3, 2000)));
        assertEquals(1, calls.get());
        verify(origin, times(1)).fetchEvidencePage(eq(SOURCE), intThat(ms -> ms > 0 && ms <= 1_000), eq(false));
        var projected = AnswerExecutionTrace.capture(TraceStore.context(), "chatgpt-oauth:gpt-6.2-sol", true, 100);
        assertEquals(1, projected.searches().size());
        var row = projected.searches().get(0);
        assertEquals("openai", row.get("provider"));
        assertEquals(ECHOED_MODEL, row.get("nativeModel"));
        assertEquals(com.example.lms.trace.SafeRedactor.hashValue(PROVIDER_REQUEST_ID),
                row.get("providerRequestIdHash"));
        assertEquals(com.example.lms.trace.SafeRedactor.hashValue(PROVIDER_RESPONSE_ID),
                row.get("providerResponseIdHash"));
        assertFalse(row.toString().contains(PROVIDER_REQUEST_ID));
        assertFalse(row.toString().contains(PROVIDER_RESPONSE_ID));
        assertEquals("gpt-5.6-luna", row.get("model"));
        assertEquals(1L, row.get("nativeSearchCalls"));
        assertEquals(1L, row.get("nativeSearchRequests"));
        assertEquals(3L, row.get("rawSize"));
        assertEquals(1L, row.get("parsedCount"));
        assertEquals(93L, row.get("nativeInputTokens"));
        assertEquals(57L, row.get("nativeOutputTokens"));
        assertFalse(row.containsKey("query"));
        assertFalse(row.values().contains(QUERY));
    }

    @Test
    void skipsArbitraryInputsAndUnfundedRequestsBeforeNetwork() {
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var client = WebClient.builder().exchangeFunction(request -> {
            fail("Unexpected network attempt");
            return Mono.empty();
        }).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("blocked", 9),
                mock(PageContentScraper.class), QUERY, client);
        assertTrue(inSearch(() -> service.search(QUERY + " private@example.org", 3, 2000)).isEmpty());
        verifyNoInteractions(keys);
        assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
        assertFalse(TraceStore.context().containsKey(OpenAiWebSearchService.RECEIPTS));
    }

    @Test
    void skipsUncompletedSearchAndDoesNotSilentlyTreatUrlTextAsCitations() {
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(
                jsonResponse(response("completed", "in_progress", "search")))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("incomplete", 50),
                mock(PageContentScraper.class), QUERY, client);
        assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
        var row = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 100).searches().get(0);
        assertEquals(false, row.get("nativeSearchCompleted"));
        assertEquals(0L, row.get("resultCount"));
    }

    @Test
    void distinguishesMissingProviderAnnotationsFromRejectedNormalization() throws Exception {
        for (boolean hasInvalidAnnotation : List.of(false, true)) {
            var payload = JSON.readTree(response("completed", "completed", "search"));
            var annotations = (com.fasterxml.jackson.databind.node.ArrayNode) payload.path("output").path(1)
                    .path("content").path(0).path("annotations");
            annotations.remove(1);
            annotations.remove(0);
            if (!hasInvalidAnnotation) annotations.removeAll();

            var keys = mock(KeyResolver.class);
            when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
            var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload.toString()))).build();
            var service = new OpenAiWebSearchService(JSON, keys, allowance("normalization-" + hasInvalidAnnotation, 50),
                    mock(PageContentScraper.class), QUERY, client);
            assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
            var row = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 100).searches().get(0);
            assertEquals(hasInvalidAnnotation ? "CITATION_NORMALIZATION_REJECTED" : "NO_PROVIDER_CITATIONS",
                    row.get("outcome"));
            assertEquals(hasInvalidAnnotation ? 1L : 0L, row.get("rawSize"));
            assertEquals(0L, row.get("parsedCount"));
            assertEquals(hasInvalidAnnotation ? 1L : 0L, row.get("citationInvalidOffsetCount"));
        }
    }

    @Test
    void verifiesAnnotatedPassageWithSupplementaryCharactersAndIndependentSources() throws Exception {
        String second = "https://developers.openai.com/api/docs/guides/tools-web-search";
        String prefix = "\uD83D\uDCD8 ";
        String passage = CLAIM.strip();
        var payload = JSON.readTree(response("completed", "completed", "search"));
        var content = (com.fasterxml.jackson.databind.node.ObjectNode) payload.path("output").path(1)
                .path("content").path(0);
        content.put("text", prefix + passage + "[1]");
        var annotations = content.putArray("annotations");
        for (String url : List.of(SOURCE, second)) {
            annotations.addObject().put("type", "url_citation").put("url", url)
                    .put("start_index", 2).put("end_index", 2 + passage.length());
        }
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(anyString(), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(passage, false));
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload.toString()))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("indexed-unicode", 50), origin, QUERY, client);
        var results = inSearch(() -> service.search(QUERY, 3, 4_000));
        assertEquals(2, results.size());
        assertTrue(results.stream().allMatch(snippet -> snippet.contains(passage) && !snippet.contains(prefix.strip())));
        assertTrue(results.get(0).endsWith("\nURL: " + SOURCE));
        assertTrue(results.get(1).endsWith("\nURL: " + second));
    }

    @Test
    void triesDistinctExcerptsFromTheSameDocumentWithOneOriginFetch() throws Exception {
        String unrelated = "Another text missing from the original page.";
        String passage = CLAIM.strip();
        var payload = JSON.readTree(response("completed", "completed", "search"));
        var content = (com.fasterxml.jackson.databind.node.ObjectNode) payload.path("output").path(1)
                .path("content").path(0);
        content.put("text", unrelated + "[1]\n" + passage + "[2]");
        var annotations = content.putArray("annotations");
        int secondMarker = unrelated.length() + 4 + passage.length();
        for (int start : List.of(unrelated.length(), secondMarker)) {
            annotations.addObject().put("type", "url_citation").put("url", SOURCE)
                    .put("start_index", start).put("end_index", start + 3);
        }
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(passage, false));
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload.toString()))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("same-url-excerpts", 50), origin, QUERY, client);
        var snippets = inSearch(() -> service.search(QUERY, 3, 3_000));
        assertEquals(1, snippets.size());
        assertTrue(snippets.get(0).contains(passage));
        assertFalse(snippets.get(0).contains(unrelated));
        verify(origin, times(1)).fetchEvidencePage(eq(SOURCE), anyInt(), eq(false));
    }

    @ParameterizedTest
    @ValueSource(strings = {"HTTPS://public.example.org/unrelated",
            "https://developers.openai.com/api/docs/models", SOURCE + "?page=2"})
    void rejectsInlineLinkThatDisagreesWithTheAnnotationOrigin(String inlineUrl) throws Exception {
        String payload = inlineCitationResponse(inlineUrl);
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("mismatched-inline-link", 50), origin, QUERY, client);
        assertTrue(inSearch(() -> service.search(QUERY, 3, 3_000)).isEmpty());
        verifyNoInteractions(origin);
        var row = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 100).searches().get(0);
        assertEquals(1L, row.get("citationInvalidUrlCount"));
        assertEquals("INLINE_LINK_DIFFERENT_DOCUMENT", row.get("failureReason"));
    }

    @Test
    void reportsRejectedAnnotationUrlBeforeComparingItsInlineLink() throws Exception {
        String payload = inlineCitationResponse("https://public.example.org/unrelated")
                .replace("\"url\":\"" + SOURCE + "\"", "\"url\":\"https://localhost/private\"");
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("rejected-annotation", 50), origin,
                QUERY, client);
        assertTrue(inSearch(() -> service.search(QUERY, 3, 3_000)).isEmpty());
        verifyNoInteractions(origin);
        var row = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 100).searches().get(0);
        assertEquals(1L, row.get("citationInvalidUrlCount"));
        assertEquals("ANNOTATION_URL_REJECTED", row.get("failureReason"));
    }

    @ParameterizedTest
    @ValueSource(strings = {SOURCE + "/", "https://developers.openai.com:443/api/docs/pricing"})
    void acceptsPublisherDocumentAliasesOnlyWhenTheExactPassageIsVerified(String inlineUrl) throws Exception {
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(CLAIM.strip(), false))
                .thenReturn(new PageContentScraper.EvidencePage("An unrelated public passage.", false));
        String payload = inlineCitationResponse(inlineUrl);
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("same-document-link", 50), origin, QUERY, client);

        var matching = inSearch(() -> service.search(QUERY, 3, 3_000));
        assertEquals(1, matching.size());
        assertTrue(matching.get(0).contains(CLAIM.strip()));
        assertTrue(matching.get(0).endsWith("\nURL: " + SOURCE));
        assertTrue(inSearch(() -> service.search(QUERY, 3, 3_000)).isEmpty());
        verify(origin, times(2)).fetchEvidencePage(eq(SOURCE), anyInt(), eq(false));
        verifyNoMoreInteractions(origin);
    }

    private static String inlineCitationResponse(String inlineUrl) throws Exception {
        String passage = CLAIM.strip();
        String marker = "[Source](" + inlineUrl + ")";
        var payload = JSON.readTree(response("completed", "completed", "search"));
        var content = (com.fasterxml.jackson.databind.node.ObjectNode) payload.path("output").path(1)
                .path("content").path(0);
        content.put("text", passage + marker);
        content.putArray("annotations").addObject().put("type", "url_citation").put("url", SOURCE)
                .put("start_index", passage.length()).put("end_index", passage.length() + marker.length());
        return payload.toString();
    }

    @Test
    void currentOriginExcerptCanSupplementAnotherPassageFromTheSameSearchSource() throws Exception {
        String baseline = "Title: OpenAI web search pricing\n"
                + "Web search uses a separate service fee for the number of calls.\nURL: " + SOURCE;
        String passage = "OpenAI web search content is billed as model input tokens.";
        var payload = JSON.readTree(response("completed", "completed", "search"));
        var content = (com.fasterxml.jackson.databind.node.ObjectNode) payload.path("output").path(1)
                .path("content").path(0);
        content.put("text", "📘 " + passage + "[1]");
        content.putArray("annotations").addObject().put("type", "url_citation").put("url", SOURCE)
                .put("title", "OpenAI web search pricing").put("start_index", 2).put("end_index", 2 + passage.length());
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(passage, false));
        var exchanges = new AtomicInteger();
        var client = WebClient.builder().exchangeFunction(request -> {
            exchanges.incrementAndGet();
            return Mono.just(jsonResponse(payload.toString()));
        }).build();
        var focused = new OpenAiWebSearchService(JSON, keys, allowance("same-url-supplement", 50), origin, QUERY, client);
        var hybrid = new HybridWebSearchProvider(mock(com.example.lms.service.NaverSearchService.class), null);
        org.springframework.test.util.ReflectionTestUtils.setField(hybrid, "openAiWebSearchService", focused);
        inSearch(() -> {
            var prior = new HybridWebSearchProvider.BoundedSearchResult(List.of(baseline), 1, 0, "brave", "OK");
            var supplement = org.springframework.test.util.ReflectionTestUtils
                    .<HybridWebSearchProvider.BoundedSearchResult>invokeMethod(hybrid, "supplementWithOpenAi",
                            QUERY, 2, prior, 0L);
            assertNotNull(supplement);
            assertEquals(2, supplement.snippets().size());
            assertTrue(supplement.snippets().contains(baseline));
            var adopted = supplement.snippets().stream().filter(s -> s.contains(passage)).findFirst().orElseThrow();
            assertTrue(HybridWebSearchProvider.isAdoptedOpenAiSnippet(adopted, SOURCE));
            assertFalse(HybridWebSearchProvider.isAdoptedOpenAiSnippet(new String(adopted), SOURCE));
            assertFalse(HybridWebSearchProvider.isAdoptedOpenAiSnippet(baseline, SOURCE));
            return null;
        });
        assertEquals(1, exchanges.get());
        verify(origin, times(1)).fetchEvidencePage(eq(SOURCE), anyInt(), eq(false));
    }

    @Test
    void sameOriginAliasesDoNotAddAnIdenticalPassage() {
        String id = "0123456789abcdef0123456789abcdef";
        String body = "Title: Employment notice\nApplications close on 13 November 2026.\nURL: ";
        String canonical = body + "https://www.saramin.co.kr/zf_user/company-info/view/csn/" + id;
        String alias = body + "https://www.saramin.co.kr/zf_user/company-info/view?csn=" + id;
        assertEquals(SameUrlEvidenceReconciler.extractCanonicalUrl(canonical),
                SameUrlEvidenceReconciler.extractCanonicalUrl(alias));
        var additions = org.springframework.test.util.ReflectionTestUtils.<List<String>>invokeMethod(
                HybridWebSearchProvider.class, "complementaryOpenAiAdditions", QUERY, List.of(canonical), List.of(alias));
        assertEquals(List.of(), additions);
    }

    @Test
    void resolvesKoreanMarkdownCitationWithAnEmojiBeforeThePassage() throws Exception {
        String prefix = "📘\n";
        String passage = "웹 검색 도구 호출료와 모델 입력 토큰 요금은 별도로 계산됩니다. ";
        String marker = "[공식 문서](" + SOURCE + ")";
        String beforeMarker = prefix + passage;
        var payload = JSON.readTree(response("completed", "completed", "search"));
        var content = (com.fasterxml.jackson.databind.node.ObjectNode) payload.path("output").path(1)
                .path("content").path(0);
        content.put("text", beforeMarker + marker);
        int start = beforeMarker.codePointCount(0, beforeMarker.length());
        content.putArray("annotations").addObject().put("type", "url_citation").put("url", SOURCE)
                .put("title", "웹 검색 요금").put("start_index", start).put("end_index", start + marker.length() - 1);
        var keys = mock(KeyResolver.class);
        when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
        var origin = mock(PageContentScraper.class);
        when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false)))
                .thenReturn(new PageContentScraper.EvidencePage(passage, false));
        var client = WebClient.builder().exchangeFunction(request -> Mono.just(jsonResponse(payload.toString()))).build();
        var service = new OpenAiWebSearchService(JSON, keys, allowance("korean-inline-citation", 50), origin, QUERY, client);
        var result = inSearch(() -> service.search(QUERY, 3, 3_000));
        assertEquals(1, result.size());
        assertTrue(result.get(0).contains(passage.strip()));
        verify(origin, times(1)).fetchEvidencePage(eq(SOURCE), anyInt(), eq(false));
    }

    @Test
    void distinguishesAnUnconfirmedOriginalFromAnOriginAccessStop() {
        for (boolean blocked : List.of(false, true)) {
            var keys = mock(KeyResolver.class);
            when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
            var origin = mock(PageContentScraper.class);
            when(origin.fetchEvidencePage(eq(SOURCE), anyInt(), eq(false))).thenReturn(
                    new PageContentScraper.EvidencePage(blocked ? null : "Unrelated content for the exact URL.", blocked));
            var client = WebClient.builder().exchangeFunction(request -> Mono.just(
                    jsonResponse(response("completed", "completed", "search")))).build();
            var service = new OpenAiWebSearchService(JSON, keys, allowance("original-" + blocked, 50), origin, QUERY, client);
            assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
            var row = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 100).searches().get(0);
            assertEquals(blocked ? "CITATION_ORIGIN_ACCESS_BLOCKED" : "CITATION_ORIGIN_UNCONFIRMED", row.get("outcome"));
            assertEquals(1L, row.get("parsedCount"));
            assertEquals(0L, row.get("resultCount"));
            verify(origin, times(1)).fetchEvidencePage(eq(SOURCE), anyInt(), eq(false));
        }
    }

    @Test
    void deniesReplayAfterAccessAndRateLimitResponses() {
        for (var status : List.of(HttpStatus.UNAUTHORIZED, HttpStatus.FORBIDDEN, HttpStatus.TOO_MANY_REQUESTS)) {
            var calls = new AtomicInteger();
            var keys = mock(KeyResolver.class);
            when(keys.resolveOpenAiApiKeyStrict()).thenReturn("fixture-credential");
            var client = WebClient.builder().exchangeFunction(request -> {
                calls.incrementAndGet();
                return Mono.just(ClientResponse.create(status).build());
            }).build();
            var service = new OpenAiWebSearchService(JSON, keys, allowance(status.name(), 50),
                    mock(PageContentScraper.class), QUERY, client);
            assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
            assertTrue(inSearch(() -> service.search(QUERY, 3, 2000)).isEmpty());
            assertEquals(1, calls.get());
        }
    }

    @Test
    void reservesUntilCapAcrossInstancesAndStopsAtExpiryOrCorruption() throws Exception {
        assertTrue(allowance("ledger", 20).reserve());
        assertTrue(allowance("ledger", 20).reserve());
        assertFalse(allowance("ledger", 20).reserve());
        Files.write(temp.resolve("corrupt"), new byte[]{2});
        assertFalse(allowance("corrupt", 20).reserve());
        assertFalse(new OpenAiWebSearchAllowance(CLOCK, temp.resolve("expired").toString(),
                CLOCK.instant().toString(), 20).reserve());
        assertFalse(Files.exists(temp.resolve("expired")));
    }

    private OpenAiWebSearchAllowance allowance(String name, int cents) {
        return new OpenAiWebSearchAllowance(CLOCK, temp.resolve(name).toString(), "2026-12-14T00:00:00Z", cents);
    }

    private static <T> T inSearch(java.util.function.Supplier<T> action) {
        TraceStore.clear();
        TraceStore.put("requestId", UUID.randomUUID().toString());
        return TraceStore.withSearchContext("searchExecutionId", action);
    }

    private static ClientResponse jsonResponse(String body) {
        return ClientResponse.create(HttpStatus.OK).header("Content-Type", "application/json")
                .header("x-request-id", PROVIDER_REQUEST_ID).body(body).build();
    }

    private static String response(String status, String searchStatus, String action) {
        return """
                {"status":"%s","id":"%s","model":"%s",
                 "usage":{"input_tokens":93,"output_tokens":57,"input_tokens_details":{"cached_tokens":0}},
                 "tool_usage":{"web_search":{"num_requests":1}},
                 "output":[{"type":"web_search_call","status":"%s","action":{"type":"%s"}},
                 {"type":"message","content":[{"type":"output_text","text":"%s[1]",
                 "annotations":[
                 {"type":"url_citation","url":"%s","title":"Official pricing","start_index":%d,"end_index":%d},
                 {"type":"url_citation","url":"%s","title":"Duplicate","start_index":%d,"end_index":%d},
                 {"type":"url_citation","url":"https://unverified.example","title":"Invalid","start_index":-1,"end_index":2}
                 ]}]}]}
                """.formatted(status, PROVIDER_RESPONSE_ID, ECHOED_MODEL, searchStatus, action,
                CLAIM, SOURCE, CLAIM.length(), CLAIM.length() + 3,
                SOURCE, CLAIM.length(), CLAIM.length() + 3);
    }
}
