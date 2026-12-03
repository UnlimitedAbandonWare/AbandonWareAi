package com.example.lms.llm;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.file.Path;
import java.time.Clock;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verify;

class SolOAuthPriorityFocusedTest {
    private static final String PRIMARY = "gpt-6.2-sol";
    private static final String SECONDARY = "gpt-6.1-sol";

    @Test
    void newAccountModelRequiresAValidMatchingReceipt(@org.junit.jupiter.api.io.TempDir Path dir) throws Exception {
        String candidate = "role-fixture-next";
        var now = java.time.Instant.parse("2026-11-30T00:00:00Z");
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        Path credentials = dir.resolve("synthetic-credentials.json");
        Path catalog = dir.resolve("models.json");
        Path state = dir.resolve("model-successor.json");
        String token = "fixture-refresh-value";
        String binding = java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                .digest(token.getBytes(java.nio.charset.StandardCharsets.UTF_8))).substring(0, 12);
        mapper.writeValue(credentials.toFile(), Map.of("schemaVersion", "awx.chatgpt-oauth.v1",
                "refresh_token", token, "access_token", "fixture-access-value",
                "expires_at", now.plusSeconds(3600).getEpochSecond(), "client_id", "fixture-client",
                "scope", "chatgpt.tokens.use.direct"));
        var models = List.of(PRIMARY, candidate);
        mapper.writeValue(catalog.toFile(), Map.of("schemaVersion", "awx.chatgpt-oauth-models.v1", "status", "synced",
                "catalog_account_fingerprint", binding, "catalog_fetched_at", now.toString(), "models", models));
        var entry = new java.util.LinkedHashMap<String, Object>(Map.of("active", candidate, "generation", "a".repeat(64),
                "contractSha256", "b".repeat(64), "accountBinding", binding, "verifiedAtUtc", now.toString(),
                "runtimeSha256", ChatGptOAuthRegistration.runtimeContract()));
        var doc = Map.of("schemaVersion", "awx.model-successor.v1", "oauth", entry);
        mapper.writeValue(state.toFile(), doc);
        var registration = new ChatGptOAuthRegistration(true, credentials, catalog, 0,
                Clock.fixed(now, java.time.ZoneOffset.UTC), timeout -> false);
        assertEquals(candidate, registration.verifiedSuccessorModel(null, models, state));
        assertNull(registration.verifiedSuccessorModel(null, List.of(PRIMARY), state));
        ReflectionTestUtils.setField(registration, "mainModel", PRIMARY);
        assertNull(registration.verifiedSuccessorModel(null, models, state));
        ReflectionTestUtils.setField(registration, "mainModel", "");
        entry.put("runtimeSha256", "d".repeat(64));
        mapper.writeValue(state.toFile(), doc);
        assertNull(registration.verifiedSuccessorModel(null, models, state));
        entry.put("runtimeSha256", ChatGptOAuthRegistration.runtimeContract());
        entry.put("accountBinding", "c".repeat(12));
        mapper.writeValue(state.toFile(), doc);
        assertNull(registration.verifiedSuccessorModel(null, models, state));
    }

    @Test
    void directSolOptionsUseTheExistingResponseLengthContract() {
        var messages = List.<Map<String, Object>>of(Map.of("role", "system", "content", "fixture"));
        var standard = OpenAiEndpointCompatibility.chatGptResponsesPayload(PRIMARY, messages, "standard");
        assertEquals(Map.of("effort", "low"), standard.get("reasoning"));
        assertEquals(Map.of("verbosity", "medium"), standard.get("text"));
        assertEquals(Map.of("verbosity", "low"),
                OpenAiEndpointCompatibility.chatGptResponsesPayload(PRIMARY, messages, "brief").get("text"));
        assertEquals(Map.of("verbosity", "high"),
                OpenAiEndpointCompatibility.chatGptResponsesPayload(PRIMARY, messages, "deep").get("text"));
        assertEquals(OpenAiEndpointCompatibility.chatGptResponsesPayload(SECONDARY, messages),
                OpenAiEndpointCompatibility.chatGptResponsesPayload(SECONDARY, messages, "standard"));
    }

    @Test
    void firstPartySolClassifiesCurrentRequestWithoutChangingItsResponseLength() {
        var env = new org.springframework.mock.env.MockEnvironment();
        var factory = new DynamicChatModelFactory(env, new com.example.lms.guard.KeyResolver(env));
        var registration = mock(ChatGptOAuthRegistration.class);
        ReflectionTestUtils.setField(factory, "chatGptOAuth", registration);
        var base = mock(dev.langchain4j.model.chat.ChatModel.class);
        var elevated = mock(dev.langchain4j.model.chat.ChatModel.class);
        String route = ChatGptOAuthRegistration.route(PRIMARY);
        doReturn(elevated).when(registration).modelFor(route, 5_000, "brief", true);
        doReturn(base).when(registration).modelFor(route, 5_000, "brief", false);
        var guard = new com.example.lms.service.guard.GuardContext();
        com.example.lms.service.guard.GuardContextHolder.set(guard);
        try {
            guard.setUserQuery("원신에서 스커크가 좋냐? 베스나가 좋냐?");
            assertEquals(elevated, factory.oauthForChat(route, 5_000, "brief"));
            guard.setUserQuery("2 더하기 2는 얼마인가요?");
            assertEquals(base, factory.oauthForChat(route, 5_000, "brief"));
            verify(registration).modelFor(route, 5_000, "brief", true);
            verify(registration).modelFor(route, 5_000, "brief", false);
        } finally {
            com.example.lms.service.guard.GuardContextHolder.clear();
        }
    }

    @Test
    void persistedTraceKeepsOnlyBoundedReasoningReceipts() {
        var trace = com.example.lms.dto.AnswerExecutionTrace.capture(Map.of(
                "chatgpt.oauth.generation.effortRequested", "medium",
                "chatgpt.oauth.generation.effortSent", "none_sent",
                "chatgpt.oauth.generation.effortEchoed", false,
                "rag.dynamic.comparisonEvidenceRecovered", true,
                "factVerifier.meta.status", "CONFLICTING",
                "chatgpt.oauth.generation.privateReasoning", "fixture"), PRIMARY, true, 1);
        var restored = com.example.lms.dto.AnswerExecutionTrace.decode(trace.encode()).facts();

        assertEquals("medium", restored.get("chatgpt.oauth.generation.effortRequested"));
        assertEquals("none_sent", restored.get("chatgpt.oauth.generation.effortSent"));
        assertEquals(false, restored.get("chatgpt.oauth.generation.effortEchoed"));
        assertEquals(true, restored.get("rag.dynamic.comparisonEvidenceRecovered"));
        assertEquals("CONFLICTING", restored.get("factVerifier.meta.status"));
        assertFalse(restored.containsKey("chatgpt.oauth.generation.privateReasoning"));
    }

    @Test
    void retriesOnlyTheExplicitlyRejectedOptionBeforeAnyStreamOutput() throws Exception {
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var requests = new java.util.concurrent.CopyOnWriteArrayList<com.fasterxml.jackson.databind.JsonNode>();
        var server = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/responses", exchange -> {
            try (exchange) {
                requests.add(mapper.readTree(exchange.getRequestBody()));
                boolean rejected = requests.size() == 1;
                String body = rejected
                        ? "{\"error\":{\"code\":\"unsupported_parameter\",\"param\":\"text.verbosity\"}}"
                        : "{\"type\":\"response.completed\",\"response\":{\"id\":\"resp_fixture\",\"status\":\"completed\","
                        + "\"model\":\"gpt-6.2-sol\",\"reasoning\":{\"effort\":\"medium\"},"
                        + "\"output\":[{\"type\":\"message\",\"role\":\"assistant\",\"content\":["
                        + "{\"type\":\"output_text\",\"text\":\"fixture answer\"}]}]}}";
                if (!rejected) body = "event: response.completed\ndata: " + body + "\n\n";
                exchange.getResponseHeaders().set("Content-Type", rejected ? "application/json" : "text/event-stream");
                byte[] bytes = body.getBytes(java.nio.charset.StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(rejected ? 400 : 200, bytes.length);
                exchange.getResponseBody().write(bytes);
            }
        });
        server.start();
        try {
            var model = new ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel(
                    "http://127.0.0.1:" + server.getAddress().getPort() + "/v1", PRIMARY, 5_000,
                    () -> "synthetic-loopback-value", failure -> { }, "brief", true);
            var answer = model.chat(List.of(dev.langchain4j.data.message.UserMessage.from("fixture")));
            assertEquals("fixture answer", answer.aiMessage().text());
            assertEquals(2, requests.size());
            assertEquals("low", requests.get(0).at("/text/verbosity").asText());
            assertEquals("medium", requests.get(0).at("/reasoning/effort").asText());
            assertFalse(requests.get(1).has("text"));
            assertEquals("medium", requests.get(1).at("/reasoning/effort").asText());
            assertEquals(true, com.example.lms.search.TraceStore.get("chatgpt.oauth.options.effortEchoed"));
            assertEquals("medium", com.example.lms.search.TraceStore.get("chatgpt.oauth.generation.effortRequested"));
            assertEquals("medium", com.example.lms.search.TraceStore.get("chatgpt.oauth.generation.effortSent"));
            assertEquals(true, com.example.lms.search.TraceStore.get("chatgpt.oauth.generation.effortEchoed"));
        } finally {
            server.stop(0);
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void automaticRouteUsesOnlyTheAdmittedSolCandidatesInOrder() {
        var registration = registration();
        doReturn(List.of(SECONDARY, PRIMARY), List.of(SECONDARY), List.of("gpt-6.1-terra"))
                .when(registration).models();
        assertEquals("chatgpt-oauth:" + PRIMARY, registration.automaticMainRoute());
        assertEquals("chatgpt-oauth:" + SECONDARY, registration.automaticMainRoute());
        assertNull(registration.automaticMainRoute());
    }

    @Test
    void routingPinRemainsExactAndTheEnablementGateStillApplies() {
        var registration = registration();
        ReflectionTestUtils.setField(registration, "mainModel", SECONDARY);
        doReturn(List.of(PRIMARY)).when(registration).models();
        assertNull(registration.automaticMainRoute());
        doReturn(List.of(PRIMARY, SECONDARY)).when(registration).models();
        assertEquals("chatgpt-oauth:" + SECONDARY, registration.automaticMainRoute());
        ReflectionTestUtils.setField(registration, "mainRoutingEnabled", false);
        assertNull(registration.automaticMainRoute());
    }

    private ChatGptOAuthRegistration registration() {
        return spy(new ChatGptOAuthRegistration(false, Path.of("unused-fixture-credentials"),
                Path.of("unused-fixture-catalog"), 0, Clock.systemUTC(), timeout -> false));
    }
}
