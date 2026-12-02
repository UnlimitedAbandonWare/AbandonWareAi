package com.example.lms.search.provider;

import com.example.lms.guard.GuardProfile;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.graph.reasoning.ChatRelationReasoning;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class IsolatedDevinWebSearchTest {
    private static final Set<String> HOSTS = Set.of("docs.python.org");
    private static final String SUBPROCESS = "https://docs.python.org/3/library/subprocess.html";
    private static final String EXCEPTIONS = "https://docs.python.org/3/tutorial/errors.html";
    private static final String QUERY = "Explain the causal relationship between Python subprocess timeout and TimeoutExpired.";
    private static final String NATIVE_QUERY = "Python subprocess.run timeout TimeoutExpired";
    private static final String PASSAGE = "When the subprocess timeout expires, subprocess.run raises TimeoutExpired.";
    private static final String PROMPT = "Research a public Python standard library fact. First call the built-in web_search"
            + " to discover the official Python documentation for subprocess.run timeout and TimeoutExpired. Then use built-in"
            + " webfetch to open the matching page at docs.python.org. Use no other tool, do not access files or run commands,"
            + " and stop if the two named tools are unavailable. Keep the answer to one line.";
    private static final String EXPORT = """
            {"schema_version":"ATIF-v1.7","session_id":"fixture",
             "steps":[{"step_id":1,"source":"user","message":"%s"},
             {"step_id":2,"source":"agent","tool_calls":[{"tool_call_id":"s","function_name":"web_search","arguments":{"query":"Python"}}],
              "observation":{"results":[{"source_call_id":"s","content":"# Web Search Results for Python\\n\\n## Subprocess\\nURL: %s\\n\\nPython subprocess timeout behavior.\\n## Errors\\nURL: %s\\n\\nPython exception handling after subprocess timeout."}]}},
             {"step_id":3,"source":"agent","tool_calls":[{"tool_call_id":"f","function_name":"webfetch","arguments":{"url":"%s"}}],
              "observation":{"results":[{"source_call_id":"f","content":"# Web Content from %s\\n\\n%s"}]}},
             {"step_id":4,"source":"agent","message":"https://docs.python.org/fabricated"}],
             "final_metrics":{"total_steps":4}}
            """.formatted(PROMPT, SUBPROCESS, EXCEPTIONS, SUBPROCESS, SUBPROCESS, PASSAGE);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void completedNativeSearchAndExactFetchAreDistinctFromAnswerLinks() throws Exception {
        var evidence = parse(EXPORT);
        assertThat(evidence.searchObservations()).isOne();
        assertThat(evidence.fetchedLocators()).containsExactly(SUBPROCESS);
        assertThat(evidence.snippets()).hasSize(2).allMatch(s -> !s.contains("fabricated"));
        var withoutFetch = parse(EXPORT.replace("# Web Content from " + SUBPROCESS,
                "# Web Content from " + EXCEPTIONS));
        assertThat(withoutFetch.fetchedLocators()).isEmpty();
        assertThat(withoutFetch.snippets()).hasSize(2);
        var answerOnly = parse(EXPORT.replace("# Web Search Results for Python", "Search unavailable"));
        assertThat(answerOnly.snippets()).isEmpty();
        assertThat(answerOnly.fetchedLocators()).isEmpty();
    }

    @Test
    void rejectsWrongBindingIncompleteExportAndUnmatchedOrUnexpectedTools() {
        assertThatThrownBy(() -> IsolatedDevinWebSearchProvider.parse(bytes(EXPORT), "other", PROMPT, HOSTS))
                .isInstanceOf(IOException.class);
        assertThatThrownBy(() -> IsolatedDevinWebSearchProvider.parse(bytes(EXPORT), "fixture", "other", HOSTS))
                .isInstanceOf(IOException.class);
        for (String broken : List.of(EXPORT.replace("total_steps\":4", "total_steps\":3"),
                EXPORT.replace("source_call_id\":\"s", "source_call_id\":\"wrong"),
                EXPORT.replace("query\":\"Python", "query\":\""),
                EXPORT.replace("function_name\":\"web_search", "function_name\":\"exec"))) {
            assertThatThrownBy(() -> parse(broken)).isInstanceOf(IOException.class);
        }
    }

    @Test
    void refusesPrivateOrUnapprovedLocatorsEvenInNativeResults() throws Exception {
        for (String unapproved : List.of("http://127.0.0.1/a", "https://docs.python.org.evil.example/a",
                SUBPROCESS + "?token=fixture", SUBPROCESS + "#unapproved")) {
            var evidence = parse(EXPORT.replace(SUBPROCESS, unapproved));
            assertThat(evidence.snippets()).hasSize(1).noneMatch(s -> s.contains(unapproved));
            assertThat(evidence.fetchedLocators()).isEmpty();
        }
    }

    @Test
    void reusesRetrievalEvidencePromotionGraphAndPromptWithinOneRun() throws Exception {
        var registry = registry();
        var owner = registry.beginOrJoin(1L).context();
        var other = registry.beginOrJoin(2L).context();
        var provider = new IsolatedDevinWebSearchProvider(owner, QUERY, parse(EXPORT));
        var scraper = mock(PageContentScraper.class);
        when(scraper.fetchText(eq(SUBPROCESS), anyInt())).thenReturn(
                "The Python documentation explains the causal relationship between a time limit and its exception: " + PASSAGE);
        when(scraper.fetchText(eq(EXCEPTIONS), anyInt()))
                .thenReturn("Python exception handling lets callers catch TimeoutExpired from a subprocess timeout.");
        var retriever = retriever(provider, scraper);
        assertThat(provider.search(QUERY, 3)).isEmpty();
        try (var ignored = ChatRunExecutionContext.bind(other)) {
            assertThat(provider.search(QUERY, 3)).isEmpty();
        }
        try (var ignored = ChatRunExecutionContext.bind(owner)) {
            assertThat(provider.search(QUERY + " changed", 3)).isEmpty();
            var documents = retriever.retrieve(Query.from(QUERY));
            verify(scraper).fetchText(eq(SUBPROCESS), anyInt());
            assertThat(documents).hasSize(2).allSatisfy(doc ->
                    assertThat(doc.textSegment().metadata().getString("provider")).isEqualTo("devin-isolated"));
            assertThat(documents).anySatisfy(doc -> assertThat(doc.textSegment().text()).contains(PASSAGE));

            var service = attribution();
            var citations = service.promoteForPrompt(QUERY, documents, List.of(), List.of(), QueryDomain.GENERAL, false);
            var primary = citations.stream().filter(c -> SUBPROCESS.equals(c.source())).findFirst().orElseThrow();
            var relation = ChatRelationReasoning.build(QUERY, List.of(),
                    service.relationPassages(citations, documents, List.of(), List.of()));
            assertThat(relation).isNotNull();
            var context = PromptContext.builder().userQuery(QUERY).web(documents).evidence(citations)
                    .ragEnabled(true).relationReasoning(relation).build();
            String prompt = new StandardPromptBuilder().build(List.of(context), QUERY);
            assertThat(prompt).contains(PASSAGE, "[" + primary.marker() + "]", "RELATION MAP");
            String draft = PASSAGE + " [" + primary.marker() + "]";
            assertThat(service.appendFinalEvidenceAppendix(draft, citations)).startsWith(draft).contains(SUBPROCESS)
                    .doesNotContain(EXCEPTIONS);
        }
    }

    @Test
    void importsBoundNativeExportWhenOperatorSuppliesItsFingerprint() throws Exception {
        String input = System.getenv("AWX_ISOLATED_DEVIN_WEB_EXPORT");
        String expectedSha = System.getenv("AWX_ISOLATED_DEVIN_WEB_SHA256");
        String expectedSessionSha = System.getenv("AWX_ISOLATED_DEVIN_WEB_SESSION_SHA256");
        assumeTrue(input != null, "Native export was not supplied");
        Path export = Path.of(input).toRealPath();
        Path temp = Path.of(System.getProperty("java.io.tmpdir")).toRealPath();
        assertThat(export.getParent().getParent()).isEqualTo(temp);
        assertThat(export.getParent().getFileName().toString()).startsWith("awx-devin-native-web-");
        assertThat(export.getFileName().toString()).isEqualTo("turn.json");
        assertThat(Files.size(export)).isLessThanOrEqualTo(512_000);
        byte[] raw = Files.readAllBytes(export);
        var sha256 = MessageDigest.getInstance("SHA-256").digest(raw);
        assertThat(HexFormat.of().formatHex(sha256)).isEqualToIgnoringCase(expectedSha);
        String sessionId = new ObjectMapper().readTree(raw).path("session_id").asText();
        assertThat(HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes(sessionId))))
                .isEqualToIgnoringCase(expectedSessionSha);
        var evidence = IsolatedDevinWebSearchProvider.parse(raw, sessionId, PROMPT, HOSTS);
        assertThat(evidence.searchObservations()).isOne();
        assertThat(evidence.snippets()).anySatisfy(s -> assertThat(s).endsWith("URL: " + SUBPROCESS));
        assertThat(evidence.fetchedLocators()).containsExactly(SUBPROCESS);

        var registry = registry();
        var owner = registry.beginOrJoin(3L).context();
        String claim = "The TimeoutExpired exception will be re-raised after the child process has terminated.";
        List<String> officialSnippets = evidence.snippets().stream()
                .filter(s -> s.endsWith("URL: " + SUBPROCESS)).toList();
        assertThat(officialSnippets).hasSize(1).allSatisfy(s -> assertThat(s).doesNotContain(claim));
        var exact = new IsolatedDevinWebSearchProvider.Evidence(
                officialSnippets, evidence.fetchedLocators(), evidence.searchObservations());
        var provider = new IsolatedDevinWebSearchProvider(owner, NATIVE_QUERY, exact);
        var scraper = spy(new PageContentScraper());
        var retriever = retriever(provider, scraper);
        var other = registry.beginOrJoin(4L).context();
        try (var ignored = ChatRunExecutionContext.bind(other)) {
            assertThat(provider.search(NATIVE_QUERY, 1)).isEmpty();
        }
        try (var ignored = ChatRunExecutionContext.bind(owner)) {
            var documents = retriever.retrieve(Query.from(NATIVE_QUERY));
            verify(scraper).fetchReferencePage(eq(SUBPROCESS), anyInt(), eq(NATIVE_QUERY), eq("subprocess.run"));
            var retrieved = documents.stream().filter(doc -> SUBPROCESS.equals(
                    doc.textSegment().metadata().getString("url"))).findFirst().orElseThrow();
            assertThat(retrieved.textSegment().text()).contains(claim,
                    "If the timeout expires, the child process will be killed and waited for.");
            var service = attribution();
            var promotion = service.promoteForPromptDetailed(NATIVE_QUERY, documents,
                    List.of(), List.of(), QueryDomain.GENERAL, false);
            assertThat(promotion.status()).as("Evidence admission %s", promotion.reason()).isEqualTo(
                    RagEvidenceAttributionService.PromotionStatus.PROMOTED);
            var citations = promotion.evidence();
            var primary = citations.stream().filter(c -> SUBPROCESS.equals(c.source())).findFirst().orElseThrow();
            String question = "Assume that a child process started by subprocess.run is still running when its timeout expires. "
                    + "Explain the causal relationship between that timeout and TimeoutExpired in Python.";
            var graph = ChatRelationReasoning.build(question, List.of(),
                    service.relationPassages(citations, documents, List.of(), List.of()));
            assertThat(graph).isNotNull();
            graph.publish(citations);
            assertThat(TraceStore.getString("relationReasoning.connection1"))
                    .isEqualTo("RELATED:U1:" + primary.marker());
            var context = PromptContext.builder().userQuery(question).web(documents)
                    .evidence(citations).ragEnabled(true).relationReasoning(graph).build();
            assertThat(new StandardPromptBuilder().build(List.of(context), question))
                    .contains(claim, "[" + primary.marker() + "]", SUBPROCESS, "RELATION MAP");
            String draft = PASSAGE + " [" + primary.marker() + "]";
            assertThat(service.appendFinalEvidenceAppendix(draft, citations)).startsWith(draft).contains(SUBPROCESS);
        }
    }

    private static ChatRunRegistry registry() {
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        return registry;
    }

    private static WebSearchRetriever retriever(WebSearchProvider provider, PageContentScraper scraper) {
        var scorer = new AuthorityScorer("", "", "", "", "", "docs.python.org", "", "", "",
                1.0, 0.85, 0.80, 0.70, 0.55, 0.25);
        return new WebSearchRetriever(provider, null, scraper, scorer, null, null, null);
    }

    private static RagEvidenceAttributionService attribution() {
        var profile = new GuardProfileProps();
        profile.setProfile(GuardProfile.PROFILE_MEMORY.name());
        var gate = new EvidenceGate(0.20, 0.02, 0.60, 0.80, false);
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        return new RagEvidenceAttributionService(gate, new CitationGate(false), null);
    }

    private static IsolatedDevinWebSearchProvider.Evidence parse(String export) throws IOException {
        return IsolatedDevinWebSearchProvider.parse(bytes(export), "fixture", PROMPT, HOSTS);
    }

    private static byte[] bytes(String export) {
        return export.getBytes(StandardCharsets.UTF_8);
    }
}
