package com.example.lms.api;

import com.example.lms.api.even.G2OwnerTokenIngress;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.cli.G2ConversationMemory;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;

class NativeSurfaceIsolationFocusedTest {
    private static final String NATIVE = NativeSyncChatRepresentation.class.getName() + ".requested";

    @Test
    void admittedNativeRequestCannotFallThroughWhenItsPipelineIsUnavailable() {
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.setAttribute(NATIVE, true);
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(request)).thenReturn("fixture-credential");
            var failure = assertThrows(ResponseStatusException.class,
                    () -> NativeSyncChatRepresentation.grounded(request, new ChatRequestDto(), "anonymousUser", "fixture"));
            assertThat(failure.getStatusCode().value()).isEqualTo(503);
            assertThat(request.getAttribute("chat.admission.neverDispatched")).isEqualTo(true);
        }
    }

    @Test
    void admittedCredentialCannotFallThroughWithLegacyBody() {
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(request)).thenReturn("fixture-credential");
            var failure = assertThrows(ResponseStatusException.class,
                    () -> NativeSyncChatRepresentation.grounded(request, new ChatRequestDto(), "anonymousUser", "fixture"));
            assertThat(failure.getStatusCode().value()).isEqualTo(400);
        }
    }

    @Test
    void unverifiedLegacySyncKeepsItsExistingDispatch() {
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        assertThat(NativeSyncChatRepresentation.grounded(request, new ChatRequestDto(),
                "anonymousUser", "fixture")).isNull();
    }

    @Test
    void dabarkSelectorWithoutCredentialCannotUseTheMainPath() {
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.addHeader("X-OpenClaw-Agent-Id", "dabark");
        var failure = assertThrows(ResponseStatusException.class,
                () -> NativeSyncChatRepresentation.grounded(request, new ChatRequestDto(), "anonymousUser", "fixture"));
        assertThat(failure.getStatusCode().value()).isEqualTo(403);
        var response = new ChatApiExceptionAdvice().nativeSyncRejected(
                (NativeSyncChatRepresentation.NativeRejection) failure);
        assertThat(response.getStatusCode().value()).isEqualTo(403);
    }

    @Test
    void verifiedNativeGenerationReceivesNoCapturedWebSettings() {
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.setAttribute(NATIVE, true);
        var pipeline = mock(G2AgentAnswerPipeline.class);
        request.setAttribute(NativeSyncChatRepresentation.class.getName() + ".g2Pipeline", pipeline);
        when(pipeline.isEnabled()).thenReturn(true);
        when(pipeline.answer(any(ChatRequestDto.class))).thenReturn(
                new G2AgentAnswerPipeline.Result("fixture answer", List.of(), Map.of(), Map.of(), "none", "fixture-model"));
        var input = ChatRequestDto.builder().message("fixture question").build();
        input.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of("customInstructions", "WEB_SETTINGS_SENTINEL"), Map.of(), Map.of(), Map.of(), "owner-fixture"));

        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(request)).thenReturn("fixture-credential");
            NativeSyncChatRepresentation.grounded(request, input, "anonymousUser", "fixture");
        }

        verify(pipeline).answer(argThat(dto -> "fixture question".equals(dto.getMessage())
                && dto.getChatSettingsSnapshot() == null && dto.getVerifiedRequestOwnerHash() != null));
    }

    @Test
    void aSharedCredentialKeepsTwoSeparateHistoriesAndRevokesBoth() {
        var memory = new G2ConversationMemory(true, 12, 60);
        var g2 = G2ConversationMemory.sessionKey("fixture-credential");
        var phone = G2ConversationMemory.sessionKey("fixture-credential", true);
        assertThat(g2).isNotEqualTo(phone);
        long g2Epoch = memory.admit(g2);
        long phoneEpoch = memory.admit(phone);
        memory.commit(g2, g2Epoch, "G2 question", "G2 reply");
        memory.commit(phone, phoneEpoch, "Dabark question", "Dabark reply");
        assertThat(memory.recent(g2)).extracting(message -> message.content()).containsExactly("G2 question", "G2 reply");
        assertThat(memory.recent(phone)).extracting(message -> message.content()).containsExactly("Dabark question", "Dabark reply");

        memory.onRevoked("fixture-credential");
        memory.commit(g2, g2Epoch, "In-flight", "discard");
        memory.commit(phone, memory.admit(phone), "Raced revocation", "discard");
        assertThat(memory.recent(g2)).isEmpty();
        assertThat(memory.recent(phone)).isEmpty();
    }

    @Test
    void authenticatedScopeParticipatesInFingerprint() {
        var even = new MockHttpServletRequest("POST", "/api/chat/sync");
        var phone = new MockHttpServletRequest("POST", "/api/chat/sync");
        phone.addHeader("X-OpenClaw-Agent-Id", "dabark");
        var evenFingerprint = SemanticRequestFingerprint.request(even, "/api/chat/sync", "fixture");
        assertThat(SemanticRequestFingerprint.request(phone, "/api/chat/sync", "fixture")).isEqualTo(evenFingerprint);
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(phone)).thenReturn("fixture-credential");
            assertThat(SemanticRequestFingerprint.request(phone, "/api/chat/sync", "fixture")).isNotEqualTo(evenFingerprint);
        }
    }

    @Test
    void caseInsensitiveDabarkUsesSmartphoneProfileWhileG2BlocksRichSurfaceHeaderSpoofingAndRestoresBudget() {
        var phoneReq = new MockHttpServletRequest("POST", "/api/chat/sync");
        phoneReq.setAttribute(NATIVE, true);
        phoneReq.addHeader("X-OpenClaw-Agent-Id", "Dabark");
        var pipeline = mock(G2AgentAnswerPipeline.class);
        phoneReq.setAttribute(NativeSyncChatRepresentation.class.getName() + ".g2Pipeline", pipeline);
        when(pipeline.isEnabled()).thenReturn(true);
        when(pipeline.answer(any(ChatRequestDto.class), any())).thenReturn(
                new G2AgentAnswerPipeline.Result("phone answer https://example.com", List.of(), Map.of(), Map.of(), "none", "fixture-model"));

        var parentBudget = new com.abandonware.ai.addons.budget.TimeBudget(45_000L);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parentBudget);
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(phoneReq)).thenReturn("fixture-credential");
            NativeSyncChatRepresentation.grounded(phoneReq, ChatRequestDto.builder().message("hi").build(), "anonymousUser", "fixture");
            assertThat(com.abandonware.ai.addons.budget.TimeBudgetContext.get()).isSameAs(parentBudget);
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
        verify(pipeline).answer(any(ChatRequestDto.class),
                argThat(profile -> profile != null && profile.kind() == com.example.lms.device.DeviceSurfaceKind.SMARTPHONE_DABARK));

        // Authenticated G2 without dabark header cannot spoof X-Awx-Surface: web-chat to bypass 0-URL G2 formatting
        var spoofedG2 = new MockHttpServletRequest("POST", "/api/chat/sync");
        spoofedG2.setAttribute(NATIVE, true);
        spoofedG2.addHeader("X-Awx-Surface", "web-chat");
        var g2Pipeline = mock(G2AgentAnswerPipeline.class);
        spoofedG2.setAttribute(NativeSyncChatRepresentation.class.getName() + ".g2Pipeline", g2Pipeline);
        when(g2Pipeline.isEnabled()).thenReturn(true);
        when(g2Pipeline.answer(any(ChatRequestDto.class))).thenReturn(
                new G2AgentAnswerPipeline.Result("g2 answer", List.of(), Map.of(), Map.of(), "none", "fixture-model"));
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(spoofedG2)).thenReturn("fixture-credential");
            NativeSyncChatRepresentation.grounded(spoofedG2, ChatRequestDto.builder().message("hi").build(), "anonymousUser", "fixture");
        }
        verify(g2Pipeline).answer(any(ChatRequestDto.class));

        // Duplicate X-Awx-Surface headers fail closed with 400
        var dupSurface = new MockHttpServletRequest("POST", "/api/chat/sync");
        dupSurface.setAttribute(NATIVE, true);
        dupSurface.addHeader("X-Awx-Surface", "even-g2");
        dupSurface.addHeader("X-Awx-Surface", "web-chat");
        try (var ingress = mockStatic(G2OwnerTokenIngress.class)) {
            ingress.when(() -> G2OwnerTokenIngress.verifiedCredentialId(dupSurface)).thenReturn("fixture-credential");
            var failure = assertThrows(ResponseStatusException.class,
                    () -> NativeSyncChatRepresentation.grounded(dupSurface, new ChatRequestDto(), "anonymousUser", "fixture"));
            assertThat(failure.getStatusCode().value()).isEqualTo(400);
        }
    }
}
