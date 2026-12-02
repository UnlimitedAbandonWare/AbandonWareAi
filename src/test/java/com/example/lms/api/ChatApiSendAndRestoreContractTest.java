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

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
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
        var owners = mock(ClientOwnerKeyResolver.class);
        when(owners.ownerKey()).thenReturn(OWNER_KEY);
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        var controller = new ChatApiController(history, null, null, settings, null,
                null, null, null, null, null, null, null, null, null, null, null,
                mapper, null, runs, owners);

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
