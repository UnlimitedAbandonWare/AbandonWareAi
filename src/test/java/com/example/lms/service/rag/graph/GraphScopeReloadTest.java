package com.example.lms.service.rag.graph;

import com.example.lms.api.ChatApiController;
import com.example.lms.domain.Administrator;
import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.MemoryProfile;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.hibernate.LazyInitializationException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class GraphScopeReloadTest {
    private static final long SESSION_ID = 414L;
    private final ChatSessionRepository sessions = mock(ChatSessionRepository.class);
    private final GeneralGraphSourceAuthority authority =
            new GeneralGraphSourceAuthority(sessions, mock(ChatMessageRepository.class), new ObjectMapper());
    private final ChatSession stored = new ChatSession("Graph reload", new Administrator("owner", "", "Owner"));

    @BeforeEach
    void restoreStoredOwner() {
        stored.setId(SESSION_ID);
        stored.setMemoryProfile(MemoryProfile.LIGHT);
        stored.setSessionMeta("{\"generalGraphConsentEpoch\":7}");
        when(sessions.findByIdForUpdate(SESSION_ID)).thenReturn(Optional.of(stored));
    }

    @Test
    void controllerRestoresScopeWithoutDereferencingTheDetachedAdministrator() {
        var detached = mock(ChatSession.class);
        when(detached.getId()).thenReturn(SESSION_ID);
        when(detached.getAdministrator()).thenThrow(new LazyInitializationException("detached_owner"));
        var controller = mock(ChatApiController.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(controller, "generalGraphSourceAuthority", authority);
        var request = ChatRequestDto.builder().sessionId(SESSION_ID).build();

        ReflectionTestUtils.invokeMethod(controller, "bindGeneralGraphScope", request, detached, "owner", null);

        assertNotNull(request.getGeneralGraphScope());
        assertTrue(request.getGeneralGraphScope().memoryEnabled());
        assertEquals(7L, request.getGeneralGraphScope().consentEpoch());
        verify(detached, never()).getAdministrator();
    }

    @Test
    void aDifferentOwnerCannotBindOrChangeTheStoredPolicy() {
        assertTrue(authority.bindOwnedPolicy(SESSION_ID, "other", null, MemoryProfile.OFF).isEmpty());
        assertEquals(MemoryProfile.LIGHT, stored.getMemoryProfile());
        verify(sessions, never()).save(any(ChatSession.class));
    }

    @Test
    void explicitOffStillInvalidatesAnEarlierScope() {
        var scope = authority.bindOwnedPolicy(SESSION_ID, "owner", null, MemoryProfile.OFF).orElseThrow();
        assertFalse(scope.memoryEnabled());
        assertEquals(8L, scope.consentEpoch());
    }
}
