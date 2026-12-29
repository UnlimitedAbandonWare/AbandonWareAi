package com.example.lms.api;

import com.abandonware.ai.agent.tool.AgentToolArtifactWriter;
import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceSnapshotStore;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.Mockito;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.when;

class ChatSessionArtifactControllerFocusedTest {

    @AfterEach
    void cleanup() {
        DecisiveChangeRecorder.clearForTests();
    }

    @Test
    @SuppressWarnings("unchecked")
    void listsAndDownloadsSessionOwnedArtifactsWhileRejectingSharedFallbackAndForeignOwners(@TempDir Path tempDir) {
        ChatHistoryService history = Mockito.mock(ChatHistoryService.class);
        ClientOwnerKeyResolver ownerKeyResolver = Mockito.mock(ClientOwnerKeyResolver.class);
        TraceSnapshotStore snapshotStore = Mockito.mock(TraceSnapshotStore.class);

        AgentToolArtifactWriter writer = new AgentToolArtifactWriter(
                tempDir, Clock.systemUTC(), Duration.ofHours(24), "ed8378a4ab86-test");
        String ownerScope = "101|101|" + SafeRedactor.hashValue("key:gid:owner-browser-alpha");
        Map<String, Object> written = writer.writeScoped(
                ownerScope,
                "tool-response",
                "web.search",
                Map.of("count", 5),
                new AgentToolArtifactWriter.ArtifactLifecycleMeta(
                        "web.search", "OK", "req-101", "/api/chat/sessions/101/artifacts/tool-response/", null));
        String artifactId = String.valueOf(written.get("artifactId"));
        assertEquals("/api/chat/sessions/101/artifacts/tool-response/" + artifactId,
                writer.listScopedArtifacts(ownerScope, List.of("tool-response"), 1).get(0).get("apiRef"));
        var operator = writer.writeScoped("101||", "tool-response", "web.search", Map.of("operatorOnly", 1));
        writer.writeScoped("101|101|", "tool-response", "web.search", Map.of("unbound", 1));

        // Write a foreign session artifact that must never leak into session 101
        writer.writeScoped("999||", "tool-response", "web.search", Map.of("secretForeign", 1));
        writer.writeScoped("101|999|", "tool-response", "web.search", Map.of("wrongConsent", 1));
        writer.writeScoped("101|101|other-owner", "tool-response", "web.search", Map.of("otherOwner", 1));

        String rawEnvelope = "storageMode=durable_fallback\nreason=retained\nmethod=POST\npathHash=none\n"
                + "assistantMessageId=202\ndiag.observedModel=s:gpt-6.2-sol\ndiag.routeId=s:LITE_RAG\n";
        String encodedPtr = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(rawEnvelope.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        ChatMessage sysPtr = ChatMessage.builder()
                .id(203L)
                .role("system")
                .content("?TRACESNAP?snap_101_ok|v3|" + encodedPtr)
                .createdAt(LocalDateTime.of(2026, 12, 13, 8, 30))
                .build();

        ChatMessage answer = ChatMessage.builder().id(202L).role("assistant").content("answer").build();
        ChatSession ownedSession = ChatSession.builder()
                .id(101L)
                .title("Artifact reuse test")
                .ownerKey("gid:owner-browser-alpha")
                .messages(List.of(answer, sysPtr))
                .build();
        answer.setSession(ownedSession);
        sysPtr.setSession(ownedSession);

        when(history.getSessionWithMessages(101L)).thenReturn(ownedSession);
        when(history.getSessionForRequest(101L)).thenReturn(ownedSession);

        // Simulate ring entry with mismatched sessionId hash -> must downgrade to DURABLE_PROJECTION
        TraceSnapshotStore.TraceSnapshot mismatchedRing = new TraceSnapshotStore.TraceSnapshot(
                "snap_101_ok", 1000L, "2026-12-13T08:30:00Z",
                SafeRedactor.hashValue("999"), SafeRedactor.hashValue("999"),
                "hash:111111111111", "hash:222222222222", "ok", "POST", "/api/chat/stream",
                200, null, false, 1, Map.of(), Map.of(), Map.of(), "<div>wrong</div>", false);
        when(snapshotStore.get("snap_101_ok")).thenReturn(Optional.of(mismatchedRing));

        ObjectProvider<AgentToolArtifactWriter> writerProvider = providerOf(writer);
        ObjectProvider<TraceSnapshotStore> snapProvider = providerOf(snapshotStore);

        ChatSessionArtifactController controller = new ChatSessionArtifactController(
                history, ownerKeyResolver, writerProvider, snapProvider, new ObjectMapper());

        // 1) Shared fallback owner key (ipua:*) MUST be rejected even if session somehow had matching string
        ChatSession sharedKeySession = ChatSession.builder()
                .id(102L)
                .title("Shared fallback")
                .ownerKey("ipua:deadbeef")
                .messages(List.of())
                .build();
        when(history.getSessionWithMessages(102L)).thenReturn(sharedKeySession);
        when(ownerKeyResolver.ownerKey()).thenReturn("ipua:deadbeef");
        ResponseEntity<?> rejectedShared = controller.listSessionArtifacts(102L, 25, null);
        assertEquals(HttpStatus.FORBIDDEN, rejectedShared.getStatusCode());

        // 2) Foreign browser owner key MUST be rejected with 403
        when(ownerKeyResolver.ownerKey()).thenReturn("gid:foreign-browser-beta");
        ResponseEntity<?> rejectedForeign = controller.listSessionArtifacts(101L, 25, null);
        assertEquals(HttpStatus.FORBIDDEN, rejectedForeign.getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, controller.getSessionToolArtifact(
                101L, "answer-trace", "snap_101_ok", true, null).getStatusCode());

        // 3) Exact owner receives session 101's tool artifact + trace bundle (with DURABLE_PROJECTION downgrade)
        when(ownerKeyResolver.ownerKey()).thenReturn("gid:owner-browser-alpha");
        for (boolean download : new boolean[] {false, true}) {
            assertEquals(HttpStatus.NOT_FOUND, controller.getSessionToolArtifact(101L, "tool-response",
                    operator.get("artifactId").toString(), download, null).getStatusCode());
        }
        ResponseEntity<?> okList = controller.listSessionArtifacts(101L, 25, null);
        assertEquals(HttpStatus.OK, okList.getStatusCode());
        Map<String, Object> body = (Map<String, Object>) okList.getBody();
        assertNotNull(body);
        List<Map<String, Object>> items = (List<Map<String, Object>>) body.get("items");
        assertEquals(2, items.size());
        assertEquals(2, ((Map<?, ?>) controller.listSessionArtifacts(101L, 2, null).getBody()).get("count"));
        assertEquals(artifactId, items.get(0).get("artifactId"));
        assertEquals("tool-artifact", items.get(0).get("kind"));
        assertEquals("snap_101_ok", items.get(1).get("artifactId"));
        assertEquals("DURABLE_PROJECTION", items.get(1).get("status"));
        assertTrue(String.valueOf(items.get(1).get("reuseSummary")).contains("LITE_RAG"));
        String trace = "/api/chat/sessions/101/artifacts/answer-trace/snap_101_ok";
        assertEquals(trace, items.get(1).get("viewUrl"));
        assertEquals(trace + "?download=true", items.get(1).get("exportUrl"));
        ResponseEntity<?> detail = controller.getSessionToolArtifact(101L, "answer-trace", "snap_101_ok", false, null);
        assertEquals(HttpStatus.OK, detail.getStatusCode());
        assertTrue(detail.getBody().toString().contains("LITE_RAG"));
        assertTrue(!detail.getBody().toString().contains("wrong"));
        ResponseEntity<?> zip = controller.getSessionToolArtifact(101L, "answer-trace", "snap_101_ok", true, null);
        assertEquals(HttpStatus.OK, zip.getStatusCode());
        assertEquals("no-store", zip.getHeaders().getFirst("Cache-Control"));
        assertTrue(zip.getBody() instanceof byte[] bytes && bytes.length > 2 && bytes[0] == 'P' && bytes[1] == 'K');
        for (var invalid : List.of(List.of(sysPtr), List.of(answer, sysPtr, sysPtr), List.of(answer, answer, sysPtr))) {
            ownedSession.setMessages(invalid);
            assertEquals(HttpStatus.NOT_FOUND, controller.getSessionToolArtifact(
                    101L, "answer-trace", "snap_101_ok", true, null).getStatusCode());
            assertEquals(1, ((Map<?, ?>) controller.listSessionArtifacts(101L, 25, null).getBody()).get("count"));
        }
        ownedSession.setMessages(List.of(answer, sysPtr));
        answer.setSession(sharedKeySession);
        assertEquals(HttpStatus.NOT_FOUND, controller.getSessionToolArtifact(
                101L, "answer-trace", "snap_101_ok", false, null).getStatusCode());
        answer.setSession(ownedSession);

        // 4) Download returns attachment JSON bytes with no-store & nosniff headers
        ResponseEntity<?> downloadRes = controller.getSessionToolArtifact(
                101L, "tool-response", artifactId, true, null);
        assertEquals(HttpStatus.OK, downloadRes.getStatusCode());
        assertEquals("no-store", downloadRes.getHeaders().getFirst("Cache-Control"));
        assertEquals("nosniff", downloadRes.getHeaders().getFirst("X-Content-Type-Options"));
        String disposition = downloadRes.getHeaders().getFirst("Content-Disposition");
        assertNotNull(disposition);
        assertTrue(disposition.contains(artifactId));
    }

    @SuppressWarnings("unchecked")
    private static <T> ObjectProvider<T> providerOf(T instance) {
        ObjectProvider<T> provider = Mockito.mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(instance);
        return provider;
    }
}
