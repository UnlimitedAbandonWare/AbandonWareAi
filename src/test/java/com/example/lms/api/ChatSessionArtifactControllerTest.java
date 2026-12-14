package com.example.lms.api;

import com.abandonware.ai.agent.tool.AgentToolArtifactWriter;
import com.example.lms.domain.ChatSession;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.http.HttpStatus;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatSessionArtifactControllerTest {
    private static final String FAMILY = "tool-response";
    private static final String SCOPE = "41||" + SafeRedactor.hashValue("key:fixture-a");
    private static final Clock START = Clock.fixed(Instant.EPOCH.plusSeconds(1000), ZoneOffset.UTC);
    private final ChatHistoryService history = mock(ChatHistoryService.class);
    private final ClientOwnerKeyResolver owner = mock(ClientOwnerKeyResolver.class);

    private ChatSessionArtifactController controller(AgentToolArtifactWriter writer) {
        var beans = new StaticListableBeanFactory();
        beans.addBean("writer", writer);
        return new ChatSessionArtifactController(history, owner, beans.getBeanProvider(
                AgentToolArtifactWriter.class), null, new ObjectMapper());
    }

    private void session(long id) {
        ChatSession session = mock(ChatSession.class);
        when(session.getId()).thenReturn(id);
        when(session.getOwnerKey()).thenReturn("fixture-a");
        when(history.getSessionForRequest(id)).thenReturn(session);
        when(history.getSessionWithMessages(id)).thenReturn(session);
    }

    @Test
    void sameOwnerOtherSessionAndDifferentOwnerCannotInspectOrExport(@TempDir Path dir) {
        session(41);
        session(42);
        when(owner.ownerKey()).thenReturn("fixture-a");
        var writer = new AgentToolArtifactWriter(dir, START, Duration.ofMinutes(5), "test");
        String id = (String) writer.writeScoped(SCOPE, FAMILY, "lookup", Map.of("v", 1)).get("artifactId");
        var api = controller(new AgentToolArtifactWriter(dir, START, Duration.ofMinutes(5), "test"));
        for (boolean download : new boolean[]{false, true}) {
            assertThat(api.getSessionToolArtifact(41L, FAMILY, id, download, null).getStatusCode())
                    .isEqualTo(HttpStatus.OK);
            assertThat(api.getSessionToolArtifact(42L, FAMILY, id, download, null).getStatusCode())
                    .isEqualTo(HttpStatus.NOT_FOUND);
        }
        assertThat(((Map<?, ?>) api.listSessionArtifacts(42L, 5, null).getBody()).get("count")).isEqualTo(0);
        when(owner.ownerKey()).thenReturn("fixture-b");
        assertThat(api.listSessionArtifacts(41L, 5, null).getStatusCode()).isEqualTo(HttpStatus.FORBIDDEN);
        for (boolean download : new boolean[]{false, true}) {
            assertThat(api.getSessionToolArtifact(41L, FAMILY, id, download, null).getStatusCode())
                    .isEqualTo(HttpStatus.FORBIDDEN);
        }
    }

    @Test
    void diskHydrationAfterIndexEvictionStillEnforcesExpiry(@TempDir Path dir) {
        session(41);
        when(owner.ownerKey()).thenReturn("fixture-a");
        Duration ttl = Duration.ofMinutes(3);
        var writer = new AgentToolArtifactWriter(dir, START, ttl, "test");
        String first = (String) writer.writeScoped(SCOPE, FAMILY, "seed", Map.of("v", -1)).get("artifactId");
        for (int i = 0; i < 512; i++) {
            assertThat(writer.writeScoped(SCOPE, FAMILY, "item", Map.of("v", i))).containsKey("artifactId");
        }
        var active = controller(writer);
        assertThat(active.getSessionToolArtifact(41L, FAMILY, first, false, null).getStatusCode())
                .isEqualTo(HttpStatus.OK);
        assertThat(((Map<?, ?>) active.listSessionArtifacts(41L, 500, null).getBody()).get("count"))
                .isEqualTo(50);
        var later = Clock.offset(START, ttl.plusSeconds(1));
        var expired = controller(new AgentToolArtifactWriter(dir, later, ttl, "test"));
        assertThat(expired.getSessionToolArtifact(41L, FAMILY, first, true, null).getStatusCode())
                .isEqualTo(HttpStatus.NOT_FOUND);
        assertThat(((Map<?, ?>) expired.listSessionArtifacts(41L, 5, null).getBody()).get("count"))
                .isEqualTo(0);
    }
}
