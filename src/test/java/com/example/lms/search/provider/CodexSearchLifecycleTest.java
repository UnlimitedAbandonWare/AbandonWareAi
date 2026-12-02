package com.example.lms.search.provider;

import com.example.lms.g2.agent.cli.CliProcessRunner;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.mockito.MockedConstruction;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class CodexSearchLifecycleTest {
    private static final String QUESTION = "Compare Codex CLI web search settings";
    private static final String TASK = "Codex CLI web search configuration official documentation";
    private static final String PLAN = "{\"query\":\"" + TASK + "\",\"reason\":\"conflicting_evidence\"}";
    private static final String ACCOUNT = """
            {"id":2,"result":{"account":{"type":"chatgpt","email":"owner@example.com"}}}
            """;
    private static final String COMPLETED = """
            {"type":"turn.started"}
            {"type":"item.completed","item":{"type":"web_search","id":"native1","query":"public query","results":[{"type":"text_result","url":"https://docs.example.com/site","snippet":"Codex CLI official documentation."}]}}
            {"type":"turn.completed","usage":{"input_tokens":2}}
            """;

    @TempDir Path home;
    private CodexWebSearchService service;
    private ChatGptOAuthRegistration oauth;
    private ChatRunRegistry registry;
    private List<String> phases;
    private ExecutorService executor;

    @BeforeEach
    void prepare() throws Exception {
        home = home.toRealPath();
        Path executable = home.resolve("codex.exe");
        Files.writeString(executable, "synthetic executable");
        Files.writeString(home.resolve("auth.json"), "synthetic store marker");
        oauth = mock(ChatGptOAuthRegistration.class);
        when(oauth.isRegisteredOwner("owner")).thenReturn(true);
        when(oauth.chatText(anyString(), anyString(), anyLong(), eq("query_rewrite"))).thenReturn(PLAN);
        executor = Executors.newSingleThreadExecutor();
        service = new CodexWebSearchService(oauth, executor, true, executable.toString(),
                hash("synthetic executable"), home.toString(), hash("owner@example.com"), 28_000);
        registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        phases = new ArrayList<>();
    }

    @AfterEach
    void stopPlanner() {
        executor.shutdownNow();
        com.example.lms.search.TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(ints = {401, 403, 429})
    void terminalProcessFailureLatchesEvenWhenTheCaptureWasTruncated(int status) throws Exception {
        var result = new CliProcessRunner.Result(124, "", true, 16, "HTTP " + status);
        try (var construction = runner(result)) {
            var first = run(1L);
            assertThat(first.result().outcome()).isEqualTo(status == 429 ? "usage_limit" : "auth_unavailable");
            assertThat(run(1L)).isNull();
            assertThat(run(2L).result().outcome()).isEqualTo(first.result().outcome());
            assertThat(construction.constructed()).hasSize(1);
            verify(construction.constructed().get(0), times(1)).run(any(), anyList(), anyString(), any(), anyMap());
            verify(oauth, times(1)).chatText(anyString(), anyString(), anyLong(), anyString());
        }
    }

    @Test
    void runsTheValidatedTaskOnceAndPublishesOnlyObservedPhases() throws Exception {
        try (var construction = runner(new CliProcessRunner.Result(0, COMPLETED, false, 13))) {
            var owner = contextFor(1L);
            var receipt = search(owner);
            assertThat(receipt.mode()).isEqualTo(CodexWebSearchService.Mode.CACHED);
            assertThat(receipt.delegationReason()).isEqualTo("conflicting_evidence");
            assertThat(receipt.researchTaskHash()).doesNotContain(TASK).startsWith("hash:");
            assertThat(receipt.result().snippets()).hasSize(1);
            assertThat(search(owner)).isNull();
            assertThat(run(1L)).isNull();
            var prompt = ArgumentCaptor.forClass(String.class);
            var child = construction.constructed().get(0);
            verify(child).run(any(), anyList(), prompt.capture(), any(), anyMap());
            assertThat(prompt.getValue()).contains(QUESTION, TASK);
            assertThat(phases).containsExactly("codex_search_delegated", "codex_search_preparing", "codex_search_completed");
        }
    }

    @Test
    void planDeclineStopsBeforeAnySearchLaunch() throws Exception {
        when(oauth.chatText(anyString(), anyString(), anyLong(), anyString()))
                .thenReturn("{\"query\":null,\"reason\":\"sufficient\"}");
        try (var construction = runner(new CliProcessRunner.Result(0, COMPLETED, false, 13))) {
            assertThat(run(1L)).isNull();
            verify(construction.constructed().get(0), never()).run(any(), anyList(), anyString(), any(), anyMap());
            assertThat(phases).isEmpty();
        }
    }

    @Test
    void changedCredentialStoreBetweenAccountCheckAndExecFailsClosed() throws Exception {
        when(oauth.chatText(anyString(), anyString(), anyLong(), anyString())).thenAnswer(call -> {
            Files.writeString(home.resolve("auth.json"), "changed synthetic marker");
            return PLAN;
        });
        try (var construction = runner(new CliProcessRunner.Result(0, COMPLETED, false, 13))) {
            assertThat(run(1L).result().outcome()).isEqualTo("auth_store_changed");
            assertThat(run(2L).result().outcome()).isEqualTo("auth_store_changed");
            assertThat(construction.constructed()).hasSize(1);
            verify(construction.constructed().get(0), never()).run(any(), anyList(), anyString(), any(), anyMap());
            assertThat(phases).isEmpty();
        }
    }

    @Test
    void strikeStopsBeforePlannerOrCli() {
        com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(com.example.lms.domain.enums.ExecutionMode.STRIKE);
        assertThat(run(1L)).isNull();
        verify(oauth, never()).isRegisteredOwner(anyString());
    }

    @Test
    void plannerDenialClosesTheOptionalLaneWithoutStartingNativeSearch() throws Exception {
        var failure = new com.example.lms.llm.gateway.LlmGatewayException("denied",
                com.example.lms.llm.gateway.LlmFailureClass.AUTH_MISSING, "oauth_denied");
        when(oauth.chatText(anyString(), anyString(), anyLong(), anyString())).thenThrow(failure);
        try (var construction = runner(new CliProcessRunner.Result(0, COMPLETED, false, 13))) {
            assertThat(run(1L)).isNull();
            assertThat(run(2L).result().outcome()).isEqualTo("auth_unavailable");
            assertThat(construction.constructed()).hasSize(1);
            verify(construction.constructed().get(0), never()).run(any(), anyList(), anyString(), any(), anyMap());
            verify(oauth, times(1)).chatText(anyString(), anyString(), anyLong(), anyString());
        }
    }

    private CodexWebSearchService.Attempt run(long session) {
        return search(contextFor(session));
    }

    private ChatRunExecutionContext contextFor(long session) {
        var context = registry.beginOrJoin(session).context();
        context.requireChatOAuth("owner", "chatgpt-oauth:synthetic");
        context.allowCodexSearch(phases::add);
        return context;
    }

    private CodexWebSearchService.Attempt search(ChatRunExecutionContext context) {
        try (var scope = ChatRunExecutionContext.bind(context)) {
            return service.search(QUESTION, List.of("A public excerpt"), 3,
                    System.nanoTime() + TimeUnit.SECONDS.toNanos(25), false);
        }
    }

    private MockedConstruction<CliProcessRunner> runner(CliProcessRunner.Result result) throws Exception {
        var workspace = mock(CliProcessRunner.Workspace.class);
        when(workspace.path()).thenReturn(home);
        return mockConstruction(CliProcessRunner.class, (mock, context) -> {
            when(mock.workspace()).thenReturn(workspace);
            when(mock.runHandshake(eq(workspace), anyList(), anyList(), any(Duration.class), anyMap()))
                    .thenReturn(new CliProcessRunner.Result(0, ACCOUNT, false, 14));
            when(mock.run(eq(workspace), anyList(), anyString(), any(Duration.class), anyMap())).thenReturn(result);
        });
    }

    private static String hash(String value) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(value.getBytes(StandardCharsets.UTF_8)));
    }
}
