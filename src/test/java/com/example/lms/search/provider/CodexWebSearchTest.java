package com.example.lms.search.provider;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.g2.agent.cli.CliProcessRunner;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.rag.SelfAskSearchBudget;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.HexFormat;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class CodexWebSearchTest {
    @org.junit.jupiter.api.Test
    void textualOptOutAppliesBeforeNativeBudgetAdmission() {
        String query = "Latest release date? No need to search the web.";
        Boolean allowed = org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                CodexWebSearchService.class, "canStartLookup", null, query);
        org.junit.jupiter.api.Assertions.assertEquals(Boolean.FALSE, allowed);
    }

    private static final String START = "{\"type\":\"turn.started\"}\n";
    private static final String END = "{\"type\":\"turn.completed\",\"usage\":{\"input_tokens\":9,"
            + "\"output_tokens\":3,\"cached_input_tokens\":2}}\n";
    private static final String NATIVE = """
            {"type":"item.completed","item":{"id":"item_1","type":"web_search","query":"public terms",
              "results":[{"type":"text_result","title":"Official docs","snippet":"Public evidence.",
              "url":"https://docs.example.com/product"}]}}
            """.replace("\n ", " ");
    private static final String MODEL = """
            {"type":"item.completed","item":{"id":"item_2","type":"agent_message","text":"https://fake.com/source"}}
            """;
    private static final String ACCOUNT = """
            {"id":2,"result":{"account":{"type":"chatgpt","email":"owner@example.com"}}}
            """;
    private static final String QUESTION = "헤비가 뭐야?";
    private static final String RESEARCH = "헤비 버튜버 뜻";
    private static final String PLAN = "{\"query\":\"" + RESEARCH + "\",\"reason\":\"missing_evidence\"}";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void keepsOnlyCompletedNativeSourcesAndReportsObservedUsage() {
        var result = CodexWebSearchEvents.parse(START + NATIVE + NATIVE + MODEL + END, 3);
        assertThat(result.outcome()).isEqualTo("ok");
        assertThat(result.completedCount()).isEqualTo(1);
        assertThat(result.snippets()).containsExactly(
                "Title: Official docs\nPublic evidence.\nURL: https://docs.example.com/product");
        assertThat(result.summary()).contains("https://fake.com/source");
        assertThat(result.queryHash()).doesNotContain("public terms");
        assertThat(result.queryLength()).isEqualTo(12);
        assertThat(result.inputTokens()).isEqualTo(9);
        assertThat(result.outputTokens()).isEqualTo(3);
        assertThat(result.cachedInputTokens()).isEqualTo(2);
    }

    @Test
    void rejectsFinalMessageUrlsAndIncompleteOrFailedSearches() {
        assertThat(CodexWebSearchEvents.parse(START + MODEL + END, 3).outcome()).isEqualTo("no_search_event");
        assertThat(CodexWebSearchEvents.parse(START + NATIVE, 3).snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE + "{\"type\":\"turn.failed\"}\n", 3).snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE + "malformed\n" + END, 3).snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE.replace("item.completed", "item.started") + END, 3)
                .completedCount()).isZero();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE.replace("web_search", "mcp_tool_call") + END, 3)
                .outcome()).isEqualTo("unexpected_tool");
    }

    @Test
    void acceptsOnlyThePinnedCliDuplicateIdAndDeduplicatesItsNativeIdentity() {
        String wire = NATIVE.replace("\"type\":\"web_search\"", "\"type\":\"web_search\",\"id\":\"native_search_a\"");
        var result = CodexWebSearchEvents.parse(START + wire + wire.replace("item_1", "item_7") + END, 3);
        assertThat(result.outcome()).isEqualTo("ok");
        assertThat(result.completedCount()).isEqualTo(1);
        assertThat(result.snippets()).hasSize(1);
        assertThat(CodexWebSearchEvents.parse(START + wire.replace("\"title\":",
                "\"title\":\"duplicate\",\"title\":") + END, 3).outcome()).isEqualTo("invalid_events");
        assertThat(CodexWebSearchEvents.parse(START + wire.replace("web_search", "agent_message") + END, 3)
                .outcome()).isEqualTo("invalid_events");
    }

    @Test
    void replacesSameUrlWithDatedUpdateWithinNativeTurnAtCapacity() {
        var result = CodexWebSearchEvents.parse(START + sameUrlNativeRows(
                nativeSource("/pricing", "Basic costs USD 15/month as of 2026-10-01."),
                nativeSource("/guide", "Public reference guide."),
                nativeSource("/overflow", "Another public reference."),
                nativeSource("/pricing?utm_source=new", "Basic costs USD 19/month as of 2026-11-15.")) + END, 2);

        assertThat(result.outcome()).isEqualTo("ok");
        assertThat(result.completedCount()).isEqualTo(1);
        assertThat(result.snippets()).containsExactly(
                "Basic costs USD 19/month as of 2026-11-15.\nURL: https://docs.example.com/pricing",
                "Public reference guide.\nURL: https://docs.example.com/guide");
    }

    @Test
    void retainsBoundedSameUrlConflictWithinNativeTurn() {
        String rows = sameUrlNativeRows(
                nativeSource("/support", "Linux CSV export is supported."),
                nativeSource("/support?fbclid=test", "Linux CSV export is unsupported."),
                nativeSource("/support", "Linux CSV export is unsupported."));

        var result = CodexWebSearchEvents.parse(START + rows + END, 3);
        assertThat(result.outcome()).isEqualTo("ok");
        assertThat(result.completedCount()).isEqualTo(1);
        assertThat(result.snippets()).containsExactly(
                "Linux CSV export is supported.\nURL: https://docs.example.com/support",
                "Linux CSV export is unsupported.\nURL: https://docs.example.com/support");
        assertThat(CodexWebSearchEvents.parse(START + rows + END, 1).snippets()).containsExactly(
                "Linux CSV export is supported.\nURL: https://docs.example.com/support");
    }

    private static String sameUrlNativeRows(String... rows) {
        return "{\"type\":\"item.completed\",\"item\":{\"id\":\"same_url\",\"type\":\"web_search\",\"results\":["
                + String.join(",", rows) + "]}}\n";
    }

    private static String nativeSource(String path, String snippet) {
        return "{\"type\":\"text_result\",\"url\":\"https://docs.example.com" + path
                + "\",\"snippet\":\"" + snippet + "\"}";
    }

    @Test
    void keepsExecutionObservationWhenSourceIsMissingOrUnsafe() {
        var result = CodexWebSearchEvents.parse(START + NATIVE.replace("docs.example.com", "server.internal") + END, 3);
        assertThat(result.outcome()).isEqualTo("no_evidence");
        assertThat(result.completedCount()).isEqualTo(1);
        assertThat(result.snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE.replace("https://docs.example.com/product",
                "https://docs.example.com/product?token=example") + END, 3).snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE.replace("/product", "/product?%74oken=placeholder")
                + END, 3).snippets()).isEmpty();
        assertThat(CodexWebSearchEvents.parse(START + NATIVE.replace("/product", "/product#private-value")
                + END, 3).snippets()).noneMatch(value -> value.contains("private-value"));
    }

    @Test
    void requiresTheConfiguredChatGptAccountBeforeSpendingSearchUsage() throws Exception {
        String hash = java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                .digest("owner@example.com".getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        String reply = "{\"id\":2,\"result\":{\"account\":{\"type\":\"chatgpt\",\"email\":\"Owner@Example.com\"}}}";
        assertThat(CodexWebSearchService.accountMatches(reply, hash)).isTrue();
        assertThat(CodexWebSearchService.accountMatches(reply.replace("Owner", "Other"), hash)).isFalse();
        assertThat(CodexWebSearchService.accountMatches(reply.replace("chatgpt", "apiKey"), hash)).isFalse();
        assertThat(CodexWebSearchService.accountMatches(reply, "")).isFalse();
        assertThat(CodexWebSearchService.accountMatches("{}", hash)).isFalse();
    }

    @Test
    void countsOnlyNativeSourcesThatSurviveTheBoundedMerge() {
        String baseline = "Older summary\nURL: https://docs.example.com/product";
        String same = "Native summary\nURL: https://docs.example.com/product";
        String additional = "More research\nURL: https://docs.example.com/guide";
        assertThat(HybridWebSearchProvider.distinctCodexAdditions(java.util.List.of(baseline),
                java.util.List.of(same, additional), 2)).containsExactly(additional);
        assertThat(HybridWebSearchProvider.distinctCodexAdditions(java.util.List.of(baseline),
                java.util.List.of(additional), 1)).isEmpty();
    }

    @Test
    void reviewsEvidenceGapsAndConflictsWithoutExpandingOrdinarySearch() {
        assertThat(CodexResearchTask.meritsReview("Codex API usage details", false, 2)).isFalse();
        assertThat(CodexResearchTask.meritsReview("Codex API usage details", false, 1)).isTrue();
        assertThat(CodexResearchTask.meritsReview("Codex API usage details", true, 2)).isTrue();
        assertThat(CodexResearchTask.meritsReview("Codex 정책 비교", false, 2)).isTrue();
        assertThat(CodexResearchTask.meritsReview("private user@sample.com", true, 0)).isFalse();
        assertThat(CodexWebSearchService.safeQuery("private user@sample.com")).isFalse();
    }

    @Test
    void acceptsOnlyOneGroundedPublicTaskAndOmitsSensitiveExcerpts() throws Exception {
        String original = "Compare Codex CLI search settings";
        String valid = "{\"query\":\"Codex CLI web search configuration\",\"reason\":\"conflicting_evidence\"}";
        assertThat(CodexResearchTask.parse(valid, original)).isEqualTo(
                new CodexResearchTask("Codex CLI web search configuration", "conflicting_evidence"));
        assertThat(CodexResearchTask.parse(valid.replace("Codex CLI web search configuration", "unrelated subject"),
                original)).isNull();
        assertThat(CodexResearchTask.parse(valid.replace("Codex CLI web search configuration", "search unrelated site:other.example"),
                original)).isNull();
        assertThat(CodexResearchTask.parse(valid.replace("configuration", "configuration site:other.example"),
                original)).isNull();
        assertThat(CodexResearchTask.parse(valid.replace("configuration", "configuration -2024"),
                original)).isNull();
        assertThat(CodexResearchTask.parse(valid.replace("Codex CLI web", "Codex CLI https://"), original)).isNull();
        assertThat(CodexResearchTask.parse(valid.replace("\"reason\":", "\"tool\":\"shell\",\"reason\":"),
                original)).isNull();
        assertThat(CodexResearchTask.parse(valid + "{}", original)).isNull();
        assertThat(CodexResearchTask.parse("{\"query\":null,\"reason\":\"sufficient\"}", original)).isNull();
        assertThat(CodexResearchTask.prompt(original, java.util.List.of(
                "Public source text\nURL: https://docs.example.com/source", "private user@sample.com"), true))
                .contains("Public source text").doesNotContain("https://docs.example.com/source", "user@sample.com");
    }

    @Test
    void usesScopedCliOptionsWithoutAddingAKeyOrServiceSpecificModelId() {
        for (var mode : CodexWebSearchService.Mode.values()) {
            var command = CodexWebSearchService.command(Path.of("codex.exe"), Path.of("scratch"), mode);
            assertThat(command).containsSubsequence("-a", "never", "exec", "--json");
            assertThat(command).contains("--ignore-user-config", "--ignore-rules", "--ephemeral", "read-only",
                    "forced_login_method=\"chatgpt\"", "cli_auth_credentials_store=\"file\"",
                    "shell_tool", "apps", "plugins", "hooks", "multi_agent_v2",
                    "web_search=\"" + mode.name().toLowerCase(java.util.Locale.ROOT) + "\"");
            assertThat(command).doesNotContain("-m", "--search", "--dangerously-bypass-approvals-and-sandbox");
            assertThat(command.get(command.size() - 1)).isEqualTo("-");
        }
    }

    @Test
    void keepsShortKoreanSubjectsAndStripsParticlesForNamedDefinitionResearch() {
        assertThat(CodexResearchTask.subjectTerms(QUESTION)).containsExactly("헤비");
        assertThat(CodexResearchTask.subjectTerms(RESEARCH)).containsExactly("헤비", "버튜버");
        assertThat(CodexResearchTask.subjectTerms("다박은 스텔라이브의 서울에서 API AI"))
                .containsExactly("다박", "스텔라이브", "서울", "api");
        assertThat(CodexResearchTask.meritsReview(QUESTION, false, 2)).isTrue();
        assertThat(CodexResearchTask.meritsReview(RESEARCH, false, 1)).isTrue();
        assertThat(CodexResearchTask.parse(PLAN, QUESTION))
                .isEqualTo(new CodexResearchTask(RESEARCH, "missing_evidence"));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void strikeAdmitsOnlyOneDirectLookupWithoutARewrite(boolean reserved, @TempDir Path directory)
            throws Exception {
        String latest = "Example SDK의 최신 릴리스 버전과 발표일은?";
        Path home = directory.toRealPath();
        var oauth = owner();
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, START + NATIVE + END, false, 1));
        })) {
            var service = service(oauth, executor, home);
            var run = registry().beginOrJoin(1L).context();
            run.requireChatOAuth("owner", "chatgpt-oauth:synthetic");
            run.allowCodexSearch(ignored -> {});
            try (var scope = ChatRunExecutionContext.bind(run)) {
                var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.STRIKE);
                if (reserved) assertThat(budget.tryQuery(latest)).isTrue();
                assertThat(budget.hasDistinctExpansionRoom()).isFalse();
                TraceStore.put("web.codex.control", "off");
                assertThat(service.deadline(latest)).isZero();
                // An implicit slow supplement regressed both latency and answer rate in STRIKE.
                TraceStore.put("web.codex.control", "auto");
                assertThat(service.deadline(QUESTION)).isZero();
                long supplied = System.nanoTime() + TimeUnit.SECONDS.toNanos(25);
                assertThat(service.search(QUESTION, List.of(), 3, supplied, false)).isNull();
                assertThat(service.search(latest, List.of("Existing passage"), 3, supplied, true)).isNull();
                assertThat(children.constructed()).isEmpty();
                long deadline = service.deadline(latest);
                assertThat(deadline).isPositive();
                var attempt = service.search(latest, List.of(), 3, deadline, true);
                assertThat(attempt).isNotNull();
                assertThat(attempt.result().completedCount()).isOne();
                assertThat(attempt.result().snippets()).hasSize(1);
                assertThat(budget.tryQuery(RESEARCH)).isFalse();
                assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(1);
                assertThat(TraceStore.get("executionMode.effective")).isEqualTo("STRIKE");
                assertThat(service.search(latest, List.of(), 3, deadline, true)).isNull();
            }
            verify(oauth, never()).chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"));
            assertThat(children.constructed()).hasSize(1);
            verify(children.constructed().get(0)).run(eq(workspace), anyList(),
                    argThat(input -> input.contains("exactly one targeted search")
                            && !input.contains("at most one follow-up")
                            && input.contains("\"researchTask\":\"" + latest + "\"")),
                    any(Duration.class), anyMap());
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void configuredLiveModeRunsLiveAndReusesVerificationWhenPlannerFallsBack(@TempDir Path directory)
            throws Exception {
        Path home = directory.toRealPath();
        var oauth = owner();
        when(oauth.chatText(anyString(), anyString(), anyLong(), eq("query_rewrite")))
                .thenReturn(PLAN, "unparseable planner response");
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, START + NATIVE + END, false, 1));
        })) {
            var service = service(oauth, executor, home);
            var registry = registry();
            assertThat(search(service, registry, 1L).mode()).isEqualTo(CodexWebSearchService.Mode.LIVE);
            verify(children.constructed().get(0)).run(eq(workspace),
                    argThat(args -> args.contains("web_search=\"live\"")),
                    argThat(input -> input != null && input.contains("Preserve explicit source and language constraints")
                            && input.contains("language of the question") && input.contains("technical terms")
                            && input.contains("\"question\":\"" + QUESTION + "\"")
                            && input.contains("\"researchTask\":\"" + RESEARCH + "\"")),
                    any(Duration.class), anyMap());
            TraceStore.put("web.codex.control", " CACHED ");
            var fallback = search(service, registry, 2L);
            assertThat(fallback.mode()).isEqualTo(CodexWebSearchService.Mode.CACHED);
            assertThat(fallback.delegationReason()).isEqualTo("missing_evidence");
            verify(children.constructed().get(1), never())
                    .runHandshake(any(), anyList(), anyList(), any(Duration.class), anyMap());
            verify(children.constructed().get(1)).run(eq(workspace),
                    argThat(args -> args.contains("web_search=\"cached\"")),
                    contains("\"researchTask\":\"" + QUESTION + "\""), any(Duration.class), anyMap());
            assertThat(TraceStore.get("web.codex.outcome")).isEqualTo("VERIFIED_OK");
            assertThat(TraceStore.get("web.codex.searchCallObserved")).isEqualTo(true);
            assertThat(TraceStore.get("web.codex.sourcesCount")).isEqualTo(1);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void allowsBuiltInSystemSkillsDirectoryWhileBlockingCustomSkills(@TempDir Path directory) throws Exception {
        Path home = directory.toRealPath();
        Files.createDirectories(home.resolve("skills").resolve(".system"));
        var oauth = owner();
        when(oauth.chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"))).thenReturn(PLAN);
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, START + NATIVE + END, false, 1));
        })) {
            var service = service(oauth, executor, home);
            var registry = registry();
            var systemOk = search(service, registry, 1L);
            assertThat(systemOk).isNotNull();
            assertThat(systemOk.result().outcome()).isEqualTo("ok");

            Files.createDirectories(home.resolve("skills").resolve("custom-skill"));
            var customBlocked = search(service, registry, 2L);
            assertThat(customBlocked).isNotNull();
            assertThat(customBlocked.result().outcome()).isEqualTo("isolation_unavailable");
            assertThat(TraceStore.get("web.codex.outcome")).isEqualTo("EXECUTION_FAILED");
        } finally {
            executor.shutdownNow();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"HTTP 429", "usage_limit"})
    void quotaFailurePublishesTerminalTraceAndNeverRetries(String diagnostic, @TempDir Path directory)
            throws Exception {
        Path home = directory.toRealPath();
        var oauth = owner();
        when(oauth.chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"))).thenReturn(PLAN);
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(124, "", true, 1, diagnostic));
        })) {
            var service = service(oauth, executor, home);
            var registry = registry();
            assertThat(search(service, registry, 1L).result().outcome()).isEqualTo("usage_limit");
            assertThat(TraceStore.get("web.codex.outcome")).isEqualTo("AUTH_OR_QUOTA_LIMITED");
            assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(true);
            assertThat(TraceStore.get("web.codex.searchCallObserved")).isEqualTo(false);
            assertThat(search(service, registry, 2L).result().outcome()).isEqualTo("usage_limit");
            assertThat(TraceStore.get("web.codex.outcome")).isEqualTo("AUTH_OR_QUOTA_LIMITED");
            assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(false);
            assertThat(children.constructed()).hasSize(1);
            verify(children.constructed().get(0)).run(any(), anyList(), anyString(), any(Duration.class), anyMap());
            verify(oauth).chatText(anyString(), anyString(), anyLong(), anyString());
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void completedSearchesKeepDistinctLogicalHashesAndTheOriginalDiagnosticHash() {
        String first = NATIVE.replace("public terms", "BASE  Topic");
        String second = NATIVE.replace("item_1", "item_2");
        var result = CodexWebSearchEvents.parse(START + first + second + END, 3);
        assertThat(result.queryHash()).isEqualTo(com.example.lms.trace.SafeRedactor.hashValue("BASE  Topic"));
        assertThat(result.lookupHashes()).containsExactlyInAnyOrder(
                SelfAskSearchBudget.queryHash("base topic"), SelfAskSearchBudget.queryHash("public terms"));
    }

    @ParameterizedTest
    @ValueSource(strings = {RESEARCH, "public terms", QUESTION, "헤비가  뭐야?", ""})
    void dispatchesThirdReservedQueryWithoutReplanningAtTheCap(String executed, @TempDir Path directory) throws Exception {
        Path home = directory.toRealPath();
        var oauth = owner();
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, START + NATIVE.replace("public terms", executed) + END, false, 1));
        })) {
            var service = service(oauth, executor, home);
            var run = registry().beginOrJoin(1L).context();
            run.requireChatOAuth("owner", "chatgpt-oauth:synthetic");
            run.allowCodexSearch(ignored -> {});
            try (var scope = ChatRunExecutionContext.bind(run)) {
                var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
                assertThat(budget.tryQuery(QUESTION)).isTrue();
                assertThat(budget.tryRelationPair("헤비 버튜버 활동", RESEARCH)).isTrue();
                assertThat(TraceStore.get("executionMode.effective")).isEqualTo("AUTO");
                assertThat(service.deadline("헤비 공식 소개")).isZero();
                long deadline = service.deadline(RESEARCH);
                assertThat(deadline).isPositive();
                var attempt = service.search(RESEARCH, List.of(), 3, deadline, true);
                assertThat(attempt).isNotNull();
                assertThat(attempt.result().completedCount()).isOne();
                boolean distinct = RESEARCH.equals(executed) || "public terms".equals(executed);
                assertThat(TraceStore.get("executionMode.effective")).isEqualTo(distinct ? "SELF_ASK" : "AUTO");
                assertThat(TraceStore.get("executionMode.expanded")).isEqualTo(distinct);
                assertThat(TraceStore.get("executionMode.queryCount")).isEqualTo(3);
                assertThat(TraceStore.get("executionMode.httpAttempts")).isEqualTo(0);
                assertThat(service.search(RESEARCH, List.of(), 3, deadline, true)).isNull();
            }
            verify(oauth, never()).chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"));
            assertThat(children.constructed()).hasSize(1);
            verify(children.constructed().get(0)).run(eq(workspace), anyList(),
                    argThat(input -> input.contains("\"researchTask\":\"" + RESEARCH + "\"")),
                    any(Duration.class), anyMap());
        } finally {
            executor.shutdownNow();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {QUESTION, RESEARCH})
    void bindsPlannedSelfAskTaskToTheFirstNativeLookup(String executed, @TempDir Path directory) throws Exception {
        Path home = directory.toRealPath();
        var oauth = owner();
        when(oauth.chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"))).thenReturn(PLAN);
        var executor = Executors.newSingleThreadExecutor();
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        try (var children = mockConstruction(CliProcessRunner.class, (child, context) -> {
            when(child.workspace()).thenReturn(workspace);
            when(child.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 1));
            when(child.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, START + NATIVE.replace("public terms", executed) + END,
                            false, 1));
        })) {
            var service = service(oauth, executor, home);
            var run = registry().beginOrJoin(1L).context();
            run.requireChatOAuth("owner", "chatgpt-oauth:synthetic");
            run.allowCodexSearch(ignored -> {});
            try (var scope = ChatRunExecutionContext.bind(run)) {
                var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
                assertThat(budget.tryQuery(QUESTION)).isTrue();
                var attempt = service.search(QUESTION, List.of(), 3, service.deadline(QUESTION), true);
                assertThat(attempt).isNotNull();
                assertThat(attempt.result().completedCount()).isOne();
                assertThat(attempt.result().lookupHashes()).containsExactly(SelfAskSearchBudget.queryHash(executed));
                assertThat(TraceStore.get("executionMode.effective"))
                        .isEqualTo(RESEARCH.equals(executed) ? "SELF_ASK" : "AUTO");
            }
            verify(children.constructed().get(0)).run(eq(workspace), anyList(),
                    argThat(input -> input.contains("Use the value of researchTask verbatim")
                            && input.contains("\"question\":\"" + QUESTION + "\"")
                            && input.contains("\"researchTask\":\"" + RESEARCH + "\"")),
                    any(Duration.class), anyMap());
        } finally {
            executor.shutdownNow();
        }
    }

    private static ChatGptOAuthRegistration owner() {
        var oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.isRegisteredOwner("owner")).thenReturn(true);
        return oauth;
    }

    private static CodexWebSearchService service(ChatGptOAuthRegistration oauth,
            java.util.concurrent.ExecutorService executor, Path home) throws Exception {
        Path executable = Files.write(home.resolve("codex.exe"), new byte[] {1, 2, 3});
        Files.writeString(home.resolve("auth.json"), "synthetic store marker");
        String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(new byte[] {1, 2, 3}));
        return new CodexWebSearchService(oauth, executor, true, executable.toString(), hash, home.toString(), "", 28_000,
                "live");
    }

    private static ChatRunRegistry registry() {
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        return registry;
    }

    private static CodexWebSearchService.Attempt search(CodexWebSearchService service, ChatRunRegistry registry,
            long session) {
        var run = registry.beginOrJoin(session).context();
        run.requireChatOAuth("owner", "chatgpt-oauth:synthetic");
        run.allowCodexSearch(ignored -> {});
        try (var scope = ChatRunExecutionContext.bind(run)) {
            return service.search(QUESTION, List.of(), 3, System.nanoTime() + TimeUnit.SECONDS.toNanos(25), false);
        }
    }
}
