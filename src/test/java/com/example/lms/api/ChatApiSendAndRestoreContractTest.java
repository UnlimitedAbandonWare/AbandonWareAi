package com.example.lms.api;

import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatApiSendAndRestoreContractTest {

    private static final long SESSION_ID = 17L;
    private static final String OWNER_KEY = "fixture-owner";
    private static final String QUESTION = "복원할 테스트 질문입니다.";
    private static final LocalDateTime CREATED_AT = LocalDateTime.of(2026, 12, 2, 9, 0);

    private final ObjectMapper mapper = new ObjectMapper().registerModule(new JavaTimeModule());

    @Test
    void builderIncludesRunStateOnlyForTheOwner() throws Exception {
        var runState = cancelledRunState();

        assertEquals(runState, buildDetail(true, runState).latestRunState());

        var nonOwnerDetail = buildDetail(false, runState);
        assertNull(nonOwnerDetail.latestRunState());
        assertFalse(mapper.readTree(mapper.writeValueAsString(nonOwnerDetail)).has("latestRunState"));
    }

    @Test
    void ownerRestoreJsonExcludesRunCapabilitiesAndInternalIdentity() throws Exception {
        String rawRunToken = "fixture-raw-run-capability";
        String internalIdentity = "fixture-internal-identity";
        var outcome = new ChatRunRegistry.RunOutcomeView(internalIdentity, "cancelled", false,
                false, false, false, false, 0, "not_observed", false, "none", 0, "cancelled", 1, 10L);
        var runs = mock(ChatRunRegistry.class);
        when(runs.currentRunToken(SESSION_ID)).thenReturn(Optional.of(rawRunToken));
        when(runs.describeExact(SESSION_ID, rawRunToken)).thenReturn(Optional.of(
                new ChatRunRegistry.RunView(ChatRunRegistry.Status.CANCELLED, true, outcome, null)));
        var history = mock(ChatHistoryService.class);
        when(history.getSessionWithMessages(SESSION_ID)).thenReturn(userOnlySession());
        var controller = restoreController(history, runs);

        var response = controller.getSession(SESSION_ID, true, null);

        assertEquals(HttpStatus.OK, response.getStatusCode());
        var detail = assertInstanceOf(ChatApiController.SessionDetail.class, response.getBody());
        String json = mapper.writeValueAsString(detail);
        var expected = cancelledRunState();
        expected.put("finalDeliveryFailureReason", "none");
        assertEquals(mapper.valueToTree(expected), mapper.readTree(json).required("latestRunState"));
        String lowercaseJson = json.toLowerCase(Locale.ROOT);
        for (String forbidden : List.of("runToken", "clientToken", "authorization", rawRunToken, internalIdentity)) {
            assertFalse(lowercaseJson.contains(forbidden.toLowerCase(Locale.ROOT)),
                    "Session detail must omit " + forbidden);
        }
    }

    @Test
    void exactTerminalStateRestoresPersistedAnswerAndKeepsCancelledRunUnpersisted() {
        long cancelledSessionId = 18L;
        long answerId = 2L;
        String answerText = "Synthetic persisted answer";

        var completedSession = userOnlySession();
        var answer = new ChatMessage(completedSession, "assistant", answerText);
        answer.setId(answerId);
        answer.setCreatedAt(CREATED_AT.plusSeconds(1));
        completedSession.setMessages(List.of(completedSession.getMessages().get(0), answer));

        var cancelledSession = userOnlySession();
        cancelledSession.setId(cancelledSessionId);
        cancelledSession.getMessages().get(0).setId(3L);

        var history = mock(ChatHistoryService.class);
        when(history.getSessionWithMessages(SESSION_ID)).thenReturn(completedSession);
        when(history.getSessionWithMessages(cancelledSessionId)).thenReturn(cancelledSession);
        when(history.getLastAssistantMessage(SESSION_ID)).thenReturn(Optional.of("Different assistant text"));
        when(history.getLastAssistantMessage(cancelledSessionId)).thenReturn(Optional.of("Unrelated assistant text"));

        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 16);
        ReflectionTestUtils.setField(runs, "ttlSeconds", 300);
        try {
            var controller = restoreController(history, runs);
            var completed = runs.beginOrJoin(SESSION_ID).context();
            assertTrue(completed.bindPersistedUserMessage(1L));
            assertTrue(completed.markGenerationSucceeded());
            assertTrue(completed.tryBeginTranscriptCommit());
            assertTrue(completed.markPersisted(answerId, List.of()));
            assertTrue(completed.claimTerminalEvent("delivery_pending"));
            assertTrue(completed.recordFinalEmit("ok", true));
            assertTrue(runs.markDone(completed));

            var cancelled = runs.beginOrJoin(cancelledSessionId).context();
            assertTrue(runs.cancelExact(cancelledSessionId, cancelled.clientToken()));

            var completedResponse = controller.state(SESSION_ID, false, completed.clientToken(), null);
            assertEquals(HttpStatus.OK, completedResponse.getStatusCode());
            var completedState = completedResponse.getBody();
            assertNotNull(completedState);
            assertEquals("done", completedState.get("runStatus"));
            assertEquals(true, completedState.get("currentRun"));
            assertEquals(true, completedState.get("terminal"));
            assertEquals(true, completedState.get("persisted"));
            assertEquals(answerText, completedState.get("lastAssistant"));
            assertEquals(1L, completedState.get("userMessageId"));
            assertEquals(answerId, completedState.get("assistantMessageId"));
            assertEquals(false, completedState.get("attachable"));

            var cancelledResponse = controller.state(cancelledSessionId, false, cancelled.clientToken(), null);
            assertEquals(HttpStatus.OK, cancelledResponse.getStatusCode());
            var cancelledState = cancelledResponse.getBody();
            assertNotNull(cancelledState);
            assertEquals("cancelled", cancelledState.get("runStatus"));
            assertEquals(true, cancelledState.get("currentRun"));
            assertEquals(true, cancelledState.get("terminal"));
            assertEquals(false, cancelledState.get("persisted"));
            assertTrue(cancelledState.containsKey("lastAssistant"));
            assertNull(cancelledState.get("lastAssistant"));
            assertFalse(cancelledState.containsKey("userMessageId"));
            assertFalse(cancelledState.containsKey("assistantMessageId"));
            assertEquals(true, cancelledState.get("attachable"));

            var completedDetail = assertInstanceOf(ChatApiController.SessionDetail.class,
                    controller.getSession(SESSION_ID, true, null).getBody());
            assertEquals(List.of(QUESTION, answerText),
                    completedDetail.messages().stream().map(ChatApiController.MessageDto::content).toList());
            assertEquals(true, completedDetail.latestRunState().get("persisted"));

            var cancelledDetail = assertInstanceOf(ChatApiController.SessionDetail.class,
                    controller.getSession(cancelledSessionId, true, null).getBody());
            assertEquals(List.of("user"),
                    cancelledDetail.messages().stream().map(ChatApiController.MessageDto::role).toList());
            assertEquals("cancelled", cancelledDetail.latestRunState().get("runStatus"));
            assertEquals(false, cancelledDetail.latestRunState().get("persisted"));
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void firstRequestReceiptRequiresUniqueOwnerKeyAndRealSessionAccess() {
        var history = mock(ChatHistoryService.class);
        when(history.getSessionWithMessages(SESSION_ID)).thenReturn(userOnlySession());
        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 16);
        var request = new org.springframework.mock.web.MockHttpServletRequest();
        var previous = org.springframework.web.context.request.RequestContextHolder.getRequestAttributes();
        try {
            org.springframework.web.context.request.RequestContextHolder.setRequestAttributes(
                    new org.springframework.web.context.request.ServletRequestAttributes(request));
            var controller = restoreController(history, runs);
            var run = runs.beginOrJoin(SESSION_ID).context();
            String key = "c".repeat(32);
            String digest = org.apache.commons.codec.digest.DigestUtils.sha256Hex(key);
            String owner = com.example.lms.service.AttachmentOwnerIdentity.forActor("anonymousUser", OWNER_KEY).hash();
            assertTrue(runs.bindRequestReceipt(run, owner, digest));
            request.addHeader("Idempotency-Key", "d".repeat(32));
            assertNull(controller.state(null, false, null, null).getBody().get("runToken"));
            request.removeHeader("Idempotency-Key");
            request.addHeader("Idempotency-Key", key);
            var state = controller.state(null, false, null, null).getBody();
            assertEquals(SESSION_ID, state.get("sessionId"));
            assertEquals(run.clientToken(), state.get("runToken"));
            assertNull(controller.state(null, false, "mismatch", null).getBody().get("runToken"));
            when(history.getSessionWithMessages(SESSION_ID)).thenReturn(new ChatSession("other", "other-owner", "ANON"));
            assertNull(controller.state(null, false, null, null).getBody().get("runToken"));
            when(history.getSessionWithMessages(SESSION_ID)).thenAnswer(invocation -> {
                assertTrue(runs.bindRequestReceipt(runs.beginOrJoin(9001L).context(), owner, digest));
                return userOnlySession();
            }).thenReturn(userOnlySession());
            assertNull(controller.state(null, false, null, null).getBody().get("runToken"));
            assertNull(controller.state(null, false, null, null).getBody().get("runToken"));
            assertEquals(run.clientToken(), controller.state(SESSION_ID, false, null, null).getBody().get("runToken"));
        } finally {
            org.springframework.web.context.request.RequestContextHolder.setRequestAttributes(previous);
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    private ChatApiController restoreController(ChatHistoryService history, ChatRunRegistry runs) {
        var owners = mock(ClientOwnerKeyResolver.class);
        when(owners.ownerKey()).thenReturn(OWNER_KEY);
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        return new ChatApiController(history, null, null, settings, null,
                null, null, null, null, null, null, null, null, null, null, null,
                mapper, null, runs, owners);
    }

    @Test
    void sevenArgumentConstructorLeavesLatestRunStateAbsent() throws Exception {
        var messages = List.of(new ChatApiController.MessageDto(1L, "user", QUESTION, CREATED_AT));
        var detail = new ChatApiController.SessionDetail(SESSION_ID, "restore", CREATED_AT,
                messages, "fixture-model", Map.of(), List.of());

        assertEquals(SESSION_ID, detail.id());
        assertEquals(messages, detail.messages());
        assertNull(detail.latestRunState());
        assertFalse(mapper.readTree(mapper.writeValueAsString(detail)).has("latestRunState"));
    }

    @Test
    void userOnlyRestorePreservesTheCancelledRunFieldsInJson() throws Exception {
        var runState = cancelledRunState();
        var detail = buildDetail(true, runState);

        var json = mapper.readTree(mapper.writeValueAsString(detail));
        assertEquals(1, json.required("messages").size());
        var message = json.required("messages").required(0);
        assertEquals("user", message.required("role").textValue());
        assertEquals(QUESTION, message.required("content").textValue());
        var state = json.required("latestRunState");
        assertEquals(mapper.valueToTree(runState), state);
        assertTrue(state.required("finalDeliveryFailureReason").isNull());
    }

    private ChatApiController.SessionDetail buildDetail(boolean owner, Map<String, Object> runState) {
        var response = ChatSessionDetailResponseBuilder.build(userOnlySession(), null, mapper, Map.of(),
                true, owner, runState, LoggerFactory.getLogger(ChatApiSendAndRestoreContractTest.class));
        assertEquals(HttpStatus.OK, response.getStatusCode());
        return assertInstanceOf(ChatApiController.SessionDetail.class, response.getBody());
    }

    @Test
    void exactLookupNeverBorrowsAnUnrelatedLastAnswerOrAnOrphanRow() {
        for (long question : List.of(0L, 8L, 2L)) {
            var session = userOnlySession();
            var answer = new ChatMessage(session, "assistant", "prior answer");
            answer.setId(2L);
            session.setMessages(List.of(session.getMessages().get(0), answer));
            var history = mock(ChatHistoryService.class);
            when(history.getSessionWithMessages(SESSION_ID)).thenReturn(session);
            when(history.getLastAssistantMessage(SESSION_ID)).thenReturn(Optional.of("prior answer"));
            var runs = new ChatRunRegistry();
            ReflectionTestUtils.setField(runs, "ttlSeconds", 300);
            try {
                var controller = restoreController(history, runs);
                var context = runs.beginOrJoin(SESSION_ID).context();
                if (question > 0) assertTrue(context.bindPersistedUserMessage(question));
                assertTrue(context.markGenerationSucceeded());
                assertTrue(context.tryBeginTranscriptCommit());
                assertTrue(question == 0 ? context.markPersisted() : context.markPersisted(2L, List.of()));
                var state = controller.state(SESSION_ID, false, context.clientToken(), null).getBody();
                assertEquals(true, state.get("persisted"));
                assertNull(state.get("lastAssistant"));
                assertFalse(state.containsKey("assistantMessageId"));
                assertFalse(state.containsKey("userMessageId"));
                assertEquals("prior answer", controller.state(SESSION_ID, false, null, null).getBody().get("lastAssistant"));
            } finally {
                ReflectionTestUtils.invokeMethod(runs, "shutdown");
            }
        }
    }

    private static ChatSession userOnlySession() {
        var session = new ChatSession("restore", OWNER_KEY, "ANON");
        session.setId(SESSION_ID);
        session.setCreatedAt(CREATED_AT);
        var message = new ChatMessage(session, "user", QUESTION);
        message.setId(1L);
        message.setCreatedAt(CREATED_AT);
        session.setMessages(List.of(message));
        return session;
    }

    private static Map<String, Object> cancelledRunState() {
        Map<String, Object> state = new LinkedHashMap<>();
        state.put("currentRun", true);
        state.put("runStatus", "cancelled");
        state.put("running", false);
        state.put("terminal", true);
        state.put("persisted", false);
        state.put("generationOutcome", "cancelled");
        state.put("terminalReason", "cancelled");
        state.put("finalDeliveryFailureReason", null);
        return state;
    }
}
