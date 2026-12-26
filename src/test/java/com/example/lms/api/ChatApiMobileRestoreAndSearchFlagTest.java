package com.example.lms.api;

import com.example.lms.domain.Administrator;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.trace.TraceHtmlBuilder;
import com.example.lms.trace.TraceSnapshotStore;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.mockito.ArgumentMatchers.eq;

/**
 * Mobile contract: an SSE detach keeps the server-side run alive so the durable
 * transcript write still lands, {@code restoreProbe} restores only for the
 * session owner, and the merged {@code alwaysSearchNaverBrave} flag reaches the
 * {@link GuardContext} right after {@code mergeWithSettings}.
 */
class ChatApiMobileRestoreAndSearchFlagTest {

    // ===== alwaysSearchNaverBrave -> GuardContext propagation =====

    @Test
    void requestFlagTruePropagatesIntoGuardContext() {
        var dto = ChatRequestDto.builder()
                .message("q")
                .alwaysSearchNaverBrave(Boolean.TRUE)
                .build();
        var context = GuardContext.defaultContext();
        ChatApiController.propagateAlwaysSearchNaverBrave(dto, context);
        assertTrue(context.isAlwaysSearchNaverBrave());
    }

    @Test
    void explicitRequestOffClearsAPresetContextFlag() {
        var dto = ChatRequestDto.builder()
                .message("q")
                .alwaysSearchNaverBrave(Boolean.FALSE)
                .build();
        var context = GuardContext.defaultContext();
        context.setAlwaysSearchNaverBrave(true);
        ChatApiController.propagateAlwaysSearchNaverBrave(dto, context);
        assertFalse(context.isAlwaysSearchNaverBrave());
    }

    @Test
    void settingsSnapshotUserTierResolvesWhenRequestOmitsFlag() {
        var dto = ChatRequestDto.builder().message("q").build();
        dto.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of("alwaysSearchNaverBrave", Boolean.TRUE),
                Map.of(),
                Map.of(),
                Map.of("alwaysSearchNaverBrave", Boolean.FALSE)));
        var context = GuardContext.defaultContext();
        ChatApiController.propagateAlwaysSearchNaverBrave(dto, context);
        assertTrue(context.isAlwaysSearchNaverBrave(), "user tier must win over factory off");
    }

    @Test
    void adminTierOverridesFactoryDefault() {
        var dto = ChatRequestDto.builder().message("q").build();
        dto.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(),
                Map.of("alwaysSearchNaverBrave", Boolean.FALSE),
                Map.of(),
                Map.of("alwaysSearchNaverBrave", Boolean.TRUE)));
        var context = GuardContext.defaultContext();
        ChatApiController.propagateAlwaysSearchNaverBrave(dto, context);
        assertFalse(context.isAlwaysSearchNaverBrave(), "admin off must beat factory on");
    }

    @Test
    void unresolvedFlagLeavesContextUntouched() {
        var noSnapshot = ChatRequestDto.builder().message("q").build();
        var preset = GuardContext.defaultContext();
        preset.setAlwaysSearchNaverBrave(true);
        ChatApiController.propagateAlwaysSearchNaverBrave(noSnapshot, preset);
        assertTrue(preset.isAlwaysSearchNaverBrave(), "unresolved flag must not clobber an existing binding");

        var emptyTiers = ChatRequestDto.builder().message("q").build();
        emptyTiers.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(), Map.of()));
        var fresh = GuardContext.defaultContext();
        ChatApiController.propagateAlwaysSearchNaverBrave(emptyTiers, fresh);
        assertFalse(fresh.isAlwaysSearchNaverBrave());
    }

    @Test
    void propagationToleratesNullArguments() {
        var context = GuardContext.defaultContext();
        assertDoesNotThrow(() -> ChatApiController.propagateAlwaysSearchNaverBrave(null, context));
        assertDoesNotThrow(() -> ChatApiController.propagateAlwaysSearchNaverBrave(
                ChatRequestDto.builder().message("q").build(), null));
        assertFalse(context.isAlwaysSearchNaverBrave());
    }

    // ===== mobile SSE detach: run stays alive and the durable write lands =====

    @Test
    void sseDetachPreservesRunAndAdmitsTerminalPersistence() {
        var registry = new ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(42L).context();
        var client = registry.interactiveClient();
        client.bind(run);

        client.disconnect();

        assertFalse(run.isCancellationRequested(),
                "a mobile SSE detach must not cancel the in-flight run inside the guard window");
        assertTrue(run.tryBeginTranscriptCommit(), "commit admission must still open after detach");

        var persisted = new AtomicBoolean();
        assertTrue(run.runTerminalSideEffect(() -> persisted.set(true)),
                "the durable transcript write must be admitted while detached");
        assertTrue(persisted.get());
        assertTrue(run.markPersisted(), "detached commit must still settle as persisted");
    }

    // ===== /api/chat/sessions/{id}?restoreProbe=true owner verification =====

    @Test
    void restoreProbeMissingSessionReturnsNeutralReset() {
        var history = mock(ChatHistoryService.class);
        when(history.getSessionWithMessages(7L)).thenReturn(null);
        var controller = controller(history, mock(ClientOwnerKeyResolver.class));

        ResponseEntity<?> response = controller.getSession(7L, true, null);

        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertNeutralReset(response.getBody());
    }

    @Test
    void restoreProbeForeignSessionReturnsNeutralReset() {
        var history = mock(ChatHistoryService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var session = adminOwnedSession("alice");
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        var controller = controller(history, owners);

        ResponseEntity<?> response = controller.getSession(7L, true, authenticated("bob"));

        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertNeutralReset(response.getBody());
    }

    @Test
    void restoreProbeOwnerReceivesSessionDetail() {
        var history = mock(ChatHistoryService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var session = adminOwnedSession("alice");
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        var controller = controller(history, owners);

        ResponseEntity<?> response = controller.getSession(7L, true, authenticated("alice"));

        assertEquals(HttpStatus.OK, response.getStatusCode());
        var detail = assertInstanceOf(ChatApiController.SessionDetail.class, response.getBody());
        assertEquals(7L, detail.id());
    }

    @Test
    void restoreProbeGuestOwnerKeyMatchRestores() {
        var history = mock(ChatHistoryService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var session = new ChatSession("mobile guest", "guest-key", "ANON");
        session.setId(7L);
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        when(owners.ownerKey()).thenReturn("guest-key");
        var controller = controller(history, owners);

        ResponseEntity<?> response = controller.getSession(7L, true, null);

        assertEquals(HttpStatus.OK, response.getStatusCode());
        var detail = assertInstanceOf(ChatApiController.SessionDetail.class, response.getBody());
        assertEquals(7L, detail.id());
    }

    @Test
    void restoreProbeGuestOwnerKeyMismatchIsNeutral() {
        var history = mock(ChatHistoryService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var session = new ChatSession("mobile guest", "guest-key", "ANON");
        session.setId(7L);
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        when(owners.ownerKey()).thenReturn("different-key");
        var controller = controller(history, owners);

        ResponseEntity<?> response = controller.getSession(7L, true, null);

        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertNeutralReset(response.getBody());
    }

    @Test
    void restoreProbeRealAdminReadsForeignSession() {
        var history = mock(ChatHistoryService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var session = adminOwnedSession("alice");
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        var controller = controller(history, owners);

        ResponseEntity<?> response = controller.getSession(7L, true, adminAuth("root"));

        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertInstanceOf(ChatApiController.SessionDetail.class, response.getBody());
    }

    @Test
    void traceJsonUsesTheSameOwnedAdministratorDetailBoundary() {
        var history = mock(ChatHistoryService.class);
        var session = adminOwnedSession("alice");
        String snapshotId = "12345678-1234-1234-1234-123456789abc";
        String projection = "storageMode=durable_fallback\nassistantMessageId=2\nreason=fixture\nmethod=POST\n"
                + "pathHash=none\ndiag.observedModel=s:fixture-model\n";
        String pointer = "?TRACESNAP?" + snapshotId + "|v3|" + Base64.getUrlEncoder().withoutPadding()
                .encodeToString(projection.getBytes(StandardCharsets.UTF_8));
        session.setMessages(List.of(ChatMessage.builder().id(2L).role("assistant").content("answer").build(),
                ChatMessage.builder().id(3L).role("system").content(pointer).build()));
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        var controller = controller(history, mock(ClientOwnerKeyResolver.class));

        var ordinaryOwner = authenticated("alice");
        var nonOwnerAdmin = adminAuth("root");
        var ownerAdmin = adminAuth("alice");
        assertEquals(HttpStatus.OK, controller.getSession(7L, true, ordinaryOwner).getStatusCode());
        assertEquals(HttpStatus.OK, controller.getSession(7L, true, nonOwnerAdmin).getStatusCode());
        for (String reference : List.of(snapshotId, "turn_3")) {
            assertEquals(HttpStatus.NOT_FOUND,
                    controller.getSessionTraceHtml(7L, reference, ordinaryOwner, "json").getStatusCode());
            assertEquals(HttpStatus.NOT_FOUND,
                    controller.getSessionTraceHtml(7L, reference, nonOwnerAdmin, "json").getStatusCode());
            var detail = controller.getSessionTraceHtml(7L, reference, ownerAdmin, "json");
            assertEquals(HttpStatus.OK, detail.getStatusCode());
            var result = assertInstanceOf(Map.class, detail.getBody());
            assertEquals(2L, result.get("assistantMessageId"));
            assertEquals(Map.of("observedModel", "fixture-model"), result.get("diagnostics"));
        }
    }

    @Test
    void truncatedOwnedTraceReturnsOnlyTheDurableSummary() {
        var history = mock(ChatHistoryService.class);
        var store = mock(TraceSnapshotStore.class);
        var session = adminOwnedSession("alice");
        String snapshotId = "12345678-1234-1234-1234-123456789abc";
        String projection = "storageMode=durable_fallback\nassistantMessageId=2\nreason=fixture\nmethod=POST\n"
                + "pathHash=none\ndiag.taa.version=s:v1\ndiag.taa.outcome=s:OK\ndiag.taa.outcome.risk=f:0.5\n"
                + "diag.taa.topContributor.id=s:fixture\ndiag.taa.topContributor.group=s:web\n";
        String pointer = "?TRACESNAP?" + snapshotId + "|v3|" + Base64.getUrlEncoder().withoutPadding()
                .encodeToString(projection.getBytes(StandardCharsets.UTF_8));
        session.setMessages(List.of(assistant(2L),
                ChatMessage.builder().id(3L).role("system").content(pointer).build()));
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        when(store.get(snapshotId)).thenReturn(Optional.of(new TraceSnapshotStore.TraceSnapshot(snapshotId,
                1L, null, null, "7", null, null, "fixture", "POST", null, 200, null,
                false, 0, Map.of(), Map.of(), Map.of(), "<p>incomplete fixture</p>", true)));
        var controller = controller(history, mock(ClientOwnerKeyResolver.class));
        ReflectionTestUtils.setField(controller, "traceSnapshotStore", store);
        ReflectionTestUtils.setField(controller, "traceHtmlBuilder", new TraceHtmlBuilder(null));

        var owned = controller.getSessionTraceHtml(7L, snapshotId, adminAuth("alice"), "html");
        assertEquals(HttpStatus.OK, owned.getStatusCode());
        assertEquals("durable_projection", owned.getHeaders().getFirst("X-Trace-Storage"));
        assertEquals("true", owned.getHeaders().getFirst("X-Trace-Truncated"));
        var html = assertInstanceOf(String.class, owned.getBody());
        assertTrue(html.contains("trace-ablation-saved"));
        assertTrue(html.contains("risk=0.500"));
        assertFalse(html.contains("incomplete fixture"));
        assertEquals(HttpStatus.NOT_FOUND,
                controller.getSessionTraceHtml(7L, snapshotId, adminAuth("root"), "html").getStatusCode());
    }

    private static ChatSession adminOwnedSession(String ownerName) {
        var session = new ChatSession("mobile restore", new Administrator(ownerName, "pw", ownerName));
        session.setId(7L);
        return session;
    }

    @Test
    void executionTraceUsesSameRedactedReceiptOnStreamAndOwnerHistory() throws Exception {
        var meta = new java.util.LinkedHashMap<String, Object>();
        meta.put("observedModel", "vendor/first-model");
        meta.put("inputTokens", 0);
        meta.put("guard.action", "PASS");
        meta.put("factVerifier.corrective.attempts", 2);
        meta.put("factVerifier.corrective.firstStage", "claim_verification");
        meta.put("factVerifier.corrective.firstReason", "partial_claim_coverage");
        meta.put("factVerifier.corrective.stopReason", "candidate_generated");
        meta.putAll(retrievalPhaseFacts());
        var compression = Map.of(
                "prompt.memory.compressor.activated", true,
                "prompt.memory.compressor.inputLen", 120L,
                "prompt.memory.compressor.outputLen", 50L,
                "llm.call.memoryIncluded", false,
                "rag.compress.applied", true,
                "rag.compress.beforeDocs", 8L,
                "rag.compress.afterDocs", 3L);
        meta.putAll(compression);
        meta.put("rag.compress.anchorHash", "private-sentinel");
        meta.put("authorization", "private-sentinel");
        meta.put("orch.events.v1", List.of(
                Map.of("seq", 2, "stage", "retrieve", "status", "success",
                        "input", Map.of("queryHash", "hash:0123456789ab", "rawQuery", "private-sentinel"),
                        "output", Map.of("stageMs", 7, "returnedCount", 2),
                        "control", Map.of("action", "continue", "reasonCode", "completed")),
                Map.of("seq", 1, "stage", "precheck", "status", "success")));
        meta.put("tool.invoke.receipts", List.of(Map.of("tool", "web.search", "status", "FAIL_SOFT",
                "reason", "timeout", "durationMs", 22, "arguments", "private-sentinel")));
        var first = AnswerExecutionTrace.capture(meta, "requested-model", true, 45);
        var second = AnswerExecutionTrace.capture(Map.of(), "second-model", false, 30);
        meta.put(AnswerExecutionTrace.KEY, first);
        var stream = new ObjectMapper().valueToTree(ChatStreamEvent.token("synthetic").withObservation(meta));
        var live = stream.path("executionTrace");
        assertEquals("vendor/first-model", live.path("facts").path("observedModel").asText());
        assertEquals(0, live.path("facts").path("inputTokens").asLong(-1));
        assertEquals(2, live.path("facts").path("factVerifier.corrective.attempts").asLong(-1));
        assertEquals("claim_verification", live.path("facts").path("factVerifier.corrective.firstStage").asText());
        assertEquals("partial_claim_coverage", live.path("facts").path("factVerifier.corrective.firstReason").asText());
        assertEquals("candidate_generated", live.path("facts").path("factVerifier.corrective.stopReason").asText());
        assertEquals(4, live.path("facts").path("chatApi.web.prefetch.stream.snippetCount").asLong(-1));
        assertEquals(2, live.path("facts").path("chatApi.web.prefetch.sync.snippetCount").asLong(-1));
        assertTrue(live.path("facts").path("chatApi.web.prefetch.identityMatch").asBoolean(false));
        assertFalse(live.path("facts").path("webSearch.prefetch.identityMatch").asBoolean(true));
        assertTrue(live.path("facts").path("web.evidenceSupplier.planAllowed").asBoolean(false));
        assertFalse(live.path("facts").path("web.evidenceSupplier.budgetAllowed").asBoolean(true));
        assertTrue(live.path("facts").path("webSearch.queryAliasDenied").asBoolean(false));
        assertEquals(11, live.path("facts").path("rag.pipeline.preparation.latencyMs").asLong(-1));
        assertEquals(23, live.path("facts").path("rag.pipeline.generation.latencyMs").asLong(-1));
        assertEquals(5, live.path("facts").path("rag.pipeline.post_generation.latencyMs").asLong(-1));
        assertEquals(7, live.path("facts").path("rag.pipeline.verification.latencyMs").asLong(-1));
        assertEquals(3, live.path("facts").path("rag.pipeline.finalization.latencyMs").asLong(-1));
        compression.forEach((key, value) -> assertEquals(new ObjectMapper().valueToTree(value),
                live.path("facts").path(key), key));
        assertEquals(1, live.path("stages").get(0).path("seq").asLong());
        assertEquals(7, live.path("stages").get(1).path("durationMs").asLong());
        assertEquals("continue", live.path("stages").get(1).path("failureAction").asText());
        assertFalse(live.toString().contains("private-sentinel"));
        assertFalse(second.facts().containsKey("observedModel"));
        assertFalse(second.facts().containsKey("totalTokens"));
        assertFalse(second.facts().containsKey("factVerifier.corrective.attempts"));
        assertFalse(second.facts().containsKey("factVerifier.corrective.firstStage"));
        assertFalse(second.facts().containsKey("factVerifier.corrective.firstReason"));
        assertFalse(second.facts().containsKey("factVerifier.corrective.stopReason"));
        for (String key : retrievalPhaseFacts().keySet()) {
            assertFalse(second.facts().containsKey(key), key);
        }
        assertEquals(first, AnswerExecutionTrace.decode(first.encode()));

        var lightSearch = AnswerExecutionTrace.capture(Map.of(
                "chat.search.light.requested", true,
                "chat.search.light.reason", "subject_evidence_gap",
                "chat.search.light.results", 3,
                "executionMode.queryCount", 2,
                "chat.search.subject.hash", "hash:a01234567890",
                "chat.search.subject.length", 3), "requested-model", true, 45);
        assertEquals(lightSearch, AnswerExecutionTrace.decode(lightSearch.encode()));
        assertEquals(true, lightSearch.facts().get("chat.search.light.requested"));
        assertEquals(3L, lightSearch.facts().get("chat.search.light.results"));
        assertEquals("hash:a01234567890", lightSearch.facts().get("chat.search.subject.hash"));
        assertEquals(2L, lightSearch.facts().get("executionMode.queryCount"));

        var unsafe = new java.util.LinkedHashMap<String, Object>();
        unsafe.put("chatApi.web.prefetch.stream.snippetCount", "4");
        unsafe.put("chatApi.web.prefetch.sync.snippetCount", -1);
        unsafe.put("chatApi.web.prefetch.identityMatch", "true");
        unsafe.put("webSearch.prefetch.identityMatch", 1);
        unsafe.put("web.evidenceSupplier.planAllowed", "yes");
        unsafe.put("web.evidenceSupplier.budgetAllowed", 0);
        unsafe.put("webSearch.queryAliasDenied", "query_alias_denied");
        unsafe.put("chat.search.subject.hash", "private-sentinel");
        unsafe.put("rag.pipeline.preparation.latencyMs", -5);
        unsafe.put("rag.pipeline.generation.latencyMs", "private-sentinel");
        unsafe.put("rag.pipeline.post_generation.latencyMs", 1.5d);
        unsafe.put("rag.pipeline.verification.latencyMs", List.of(7));
        unsafe.put("rag.pipeline.finalization.latencyMs", -3);
        unsafe.put("prompt.memory.compressor.activated", "true");
        unsafe.put("prompt.memory.compressor.inputLen", "120");
        unsafe.put("prompt.memory.compressor.outputLen", -1);
        unsafe.put("llm.call.memoryIncluded", "false");
        unsafe.put("rag.compress.applied", 1);
        unsafe.put("rag.compress.beforeDocs", 2.5d);
        unsafe.put("rag.compress.afterDocs", "private-sentinel");
        var sanitized = AnswerExecutionTrace.capture(unsafe, "sanitized-model", false, 19);
        assertFalse(sanitized.facts().containsKey("chat.search.subject.hash"));
        for (String key : retrievalPhaseFacts().keySet()) {
            assertFalse(sanitized.facts().containsKey(key), key);
        }
        for (String key : compression.keySet()) {
            assertFalse(sanitized.facts().containsKey(key), key);
        }

        var session = adminOwnedSession("alice");
        session.setMessages(List.of(assistant(2L), executionPointer(3L, 2L, "snapshot-first", first),
                assistant(4L), executionPointer(5L, 4L, "snapshot-second", second)));
        session.getMessages().forEach(row -> row.setSession(session));
        var history = mock(ChatHistoryService.class);
        when(history.getSessionWithMessages(7L)).thenReturn(session);
        var controller = controller(history, mock(ClientOwnerKeyResolver.class));
        var own = assertInstanceOf(ChatApiController.SessionDetail.class,
                controller.getSession(7L, true, authenticated("alice")).getBody());
        assertTrue(own.turnTraces().isEmpty());
        var mapper = new ObjectMapper().findAndRegisterModules();
        assertEquals(3L, mapper.valueToTree(own.messages().get(0)).path("traceTurnId").asLong());
        assertEquals(5L, mapper.valueToTree(own.messages().get(1)).path("traceTurnId").asLong());
        var restored = own.messages().stream().map(ChatApiController.MessageDto::executionTrace).toList();
        assertEquals(List.of(first, second), restored);
        compression.forEach((key, value) -> {
            assertEquals(value, restored.get(0).facts().get(key), key);
            assertFalse(restored.get(1).facts().containsKey(key), key);
        });
        assertEquals(2L, restored.get(0).facts().get("factVerifier.corrective.attempts"));
        assertEquals("claim_verification", restored.get(0).facts().get("factVerifier.corrective.firstStage"));
        assertEquals("partial_claim_coverage", restored.get(0).facts().get("factVerifier.corrective.firstReason"));
        assertEquals("candidate_generated", restored.get(0).facts().get("factVerifier.corrective.stopReason"));
        assertEquals(4L, restored.get(0).facts().get("chatApi.web.prefetch.stream.snippetCount"));
        assertEquals(2L, restored.get(0).facts().get("chatApi.web.prefetch.sync.snippetCount"));
        assertEquals(Boolean.TRUE, restored.get(0).facts().get("chatApi.web.prefetch.identityMatch"));
        assertEquals(Boolean.FALSE, restored.get(0).facts().get("webSearch.prefetch.identityMatch"));
        assertEquals(Boolean.TRUE, restored.get(0).facts().get("web.evidenceSupplier.planAllowed"));
        assertEquals(Boolean.FALSE, restored.get(0).facts().get("web.evidenceSupplier.budgetAllowed"));
        assertEquals(Boolean.TRUE, restored.get(0).facts().get("webSearch.queryAliasDenied"));
        assertEquals(11L, restored.get(0).facts().get("rag.pipeline.preparation.latencyMs"));
        assertEquals(23L, restored.get(0).facts().get("rag.pipeline.generation.latencyMs"));
        assertEquals(5L, restored.get(0).facts().get("rag.pipeline.post_generation.latencyMs"));
        assertEquals(7L, restored.get(0).facts().get("rag.pipeline.verification.latencyMs"));
        assertEquals(3L, restored.get(0).facts().get("rag.pipeline.finalization.latencyMs"));
        assertFalse(restored.get(1).facts().containsKey("factVerifier.corrective.attempts"));
        assertFalse(restored.get(1).facts().containsKey("factVerifier.corrective.firstStage"));
        assertFalse(restored.get(1).facts().containsKey("factVerifier.corrective.firstReason"));
        assertFalse(restored.get(1).facts().containsKey("factVerifier.corrective.stopReason"));
        var foreign = assertInstanceOf(ChatApiController.SessionDetail.class,
                controller.getSession(7L, true, adminAuth("root")).getBody());
        assertTrue(foreign.messages().stream().allMatch(message -> message.executionTrace() == null));
        assertTrue(foreign.messages().stream().noneMatch(message -> mapper.valueToTree(message).has("traceTurnId")));
        session.setMessages(List.of(assistant(2L), executionPointer(3L, 2L, "snapshot-first", first),
                executionPointer(5L, 2L, "snapshot-first", second)));
        var collision = assertInstanceOf(ChatApiController.SessionDetail.class,
                controller.getSession(7L, true, authenticated("alice")).getBody());
        assertTrue(collision.messages().stream().allMatch(message -> message.executionTrace() == null));
        for (var rows : List.of(
                List.of(assistant(2L), executionPointer(3L, 2L, "same-snapshot", first),
                        executionPointer(5L, 2L, "same-snapshot", first)),
                List.of(assistant(2L), assistant(2L), executionPointer(3L, 2L, "snapshot-first", first)),
                List.of(assistant(2L), executionPointer(3L, 2L, "same-snapshot", first),
                        assistant(4L), executionPointer(5L, 4L, "same-snapshot", second)))) {
            rows.forEach(row -> row.setSession(session));
            session.setMessages(rows);
            var ambiguous = assertInstanceOf(ChatApiController.SessionDetail.class,
                    controller.getSession(7L, true, authenticated("alice")).getBody());
            assertTrue(ambiguous.messages().stream().noneMatch(message -> mapper.valueToTree(message).has("traceTurnId")));
        }
    }

    private static java.util.LinkedHashMap<String, Object> retrievalPhaseFacts() {
        var facts = new java.util.LinkedHashMap<String, Object>();
        facts.put("chatApi.web.prefetch.stream.snippetCount", 4);
        facts.put("chatApi.web.prefetch.sync.snippetCount", 2);
        facts.put("chatApi.web.prefetch.identityMatch", true);
        facts.put("webSearch.prefetch.identityMatch", false);
        facts.put("web.evidenceSupplier.planAllowed", true);
        facts.put("web.evidenceSupplier.budgetAllowed", false);
        facts.put("webSearch.queryAliasDenied", true);
        facts.put("rag.pipeline.preparation.latencyMs", 11);
        facts.put("rag.pipeline.generation.latencyMs", 23);
        facts.put("rag.pipeline.post_generation.latencyMs", 5);
        facts.put("rag.pipeline.verification.latencyMs", 7);
        facts.put("rag.pipeline.finalization.latencyMs", 3);
        return facts;
    }

    private static ChatMessage assistant(long id) {
        return ChatMessage.builder().id(id).role("assistant").content("synthetic").build();
    }

    @Test
    void executionTraceDropsOptionalRetrievalPhaseFactsBeforeBaselineStages() {
        var baseFacts = new java.util.LinkedHashMap<String, Object>();
        baseFacts.put("requestedModel", "budget-model");
        baseFacts.put("ragUsed", true);
        baseFacts.put("serverElapsedMs", 45L);
        var optionalFacts = retrievalPhaseFacts();
        var allFacts = new java.util.LinkedHashMap<String, Object>(baseFacts);
        allFacts.putAll(optionalFacts);
        var stages = wideStages(20);
        int isolatedCount = -1;
        for (int count = 1; count <= stages.size(); count++) {
            var stageSlice = List.copyOf(stages.subList(0, count));
            var withOptional = new AnswerExecutionTrace(allFacts, stageSlice, List.of(), List.of(), List.of());
            var withoutOptional = new AnswerExecutionTrace(baseFacts, stageSlice, List.of(), List.of(), List.of());
            if (withOptional.encode() == null && withoutOptional.encode() != null) {
                isolatedCount = count;
                break;
            }
        }
        assertTrue(isolatedCount > 0, "fixture must isolate the optional retrieval fact budget");

        var meta = new java.util.LinkedHashMap<String, Object>();
        meta.putAll(optionalFacts);
        meta.put("orch.events.v1", stages.subList(0, isolatedCount));
        var receipt = AnswerExecutionTrace.capture(meta, "budget-model", true, 45);

        assertEquals(isolatedCount, receipt.stages().size());
        assertEquals("budget-model", receipt.facts().get("requestedModel"));
        assertEquals(Boolean.TRUE, receipt.facts().get("ragUsed"));
        assertEquals(45L, receipt.facts().get("serverElapsedMs"));
        for (String key : retrievalPhaseFacts().keySet()) {
            assertFalse(receipt.facts().containsKey(key), key);
        }
    }

    private static List<Map<String, Object>> wideStages(int count) {
        var rows = new java.util.ArrayList<Map<String, Object>>();
        for (int index = 1; index <= count; index++) {
            String wide = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-";
            var row = new java.util.LinkedHashMap<String, Object>();
            row.put("seq", index);
            row.put("stage", wide);
            row.put("step", wide);
            row.put("component", wide);
            row.put("status", wide);
            row.put("durationMs", 999);
            row.put("returnedCount", 99);
            row.put("queryHash", "hash:0123456789ab");
            row.put("queryLen", 8);
            row.put("failureAction", wide);
            row.put("reason", wide);
            rows.add(row);
        }
        return rows;
    }

    @Test
    void executionReceiptIsDurableWhenRingDisabled() {
        var history = mock(ChatHistoryService.class);
        var receipt = AnswerExecutionTrace.capture(Map.of(), "fixture-model", false, 17);
        var logger = org.slf4j.LoggerFactory.getLogger(getClass());
        ChatTraceSnapshotPointerPersister.persist(7L, 2L, "fixture", "SSE", "/api/chat/stream",
                Map.of(AnswerExecutionTrace.KEY, receipt), null, null, history, logger, true, List.of());
        var pointer = org.mockito.ArgumentCaptor.forClass(String.class);
        verify(history).appendMessageReturningId(eq(7L), eq("system"), pointer.capture());
        var restored = ChatTraceMetaMessageRestorer.parseSnapshotPointer(pointer.getValue(), 3L).orElseThrow();
        assertEquals(2L, restored.assistantMessageId());
        assertEquals(receipt, restored.executionTrace());
        assertEquals(List.of(), restored.evidence());
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var saved = new ChatApiController.MessageDto(2L, "assistant", "answer", null,
                null, restored.evidence(), null, null, restored.executionTrace());
        assertTrue(mapper.valueToTree(saved).path("evidence").isArray());
        assertFalse(mapper.valueToTree(new ChatApiController.MessageDto(2L, "assistant", "legacy", null))
                .has("evidence"));
    }

    private static ChatMessage executionPointer(long id, long assistant, String snapshot,
            AnswerExecutionTrace receipt) {
        String envelope = "storageMode=durable_fallback\nassistantMessageId=" + assistant
                + "\nreason=fixture\nmethod=SSE\npathHash=none\npublicExecution=" + receipt.encode() + "\n";
        String pointer = "?TRACESNAP?" + snapshot + "|v4|" + Base64.getUrlEncoder().withoutPadding()
                .encodeToString(envelope.getBytes(StandardCharsets.UTF_8));
        return ChatMessage.builder().id(id).role("system").content(pointer).build();
    }

    @SuppressWarnings("unchecked")
    private static void assertNeutralReset(Object body) {
        var map = assertInstanceOf(Map.class, body, "restoreProbe must answer a neutral reset map");
        assertEquals(Boolean.FALSE, map.get("found"));
        assertEquals("RESET_SESSION", map.get("action"));
        assertEquals("SESSION_UNAVAILABLE", map.get("error"));
    }

    private static Authentication authenticated(String name) {
        var auth = mock(Authentication.class);
        when(auth.isAuthenticated()).thenReturn(true);
        when(auth.getName()).thenReturn(name);
        when(auth.getAuthorities()).thenAnswer(invocation -> List.of());
        return auth;
    }

    private static Authentication adminAuth(String name) {
        var auth = authenticated(name);
        when(auth.getAuthorities()).thenAnswer(invocation -> List.of(new SimpleGrantedAuthority("ROLE_ADMIN")));
        return auth;
    }

    private static ChatApiController controller(ChatHistoryService history, ClientOwnerKeyResolver owners) {
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        return new ChatApiController(history, null, null, settings, null,
                null, null, null, null, null, null, null, null, null, null, null,
                new ObjectMapper(), null, null, owners);
    }
}
