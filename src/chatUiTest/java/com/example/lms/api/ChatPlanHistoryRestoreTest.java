package com.example.lms.api;

import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class ChatPlanHistoryRestoreTest {
    private static final String INLINE = "\u2394TRACE\u2394";
    private static final String ENCODED = "\u2394TRACE64\u2394";
    private static final String SNAPSHOT = "12345678-1234-1234-1234-123456789abc";

    @Test
    void restoresValidLegacyFormatsOnlyToUniqueAuthorizedAssistant() {
        String html = "<div>fixture-only</div>";
        String base64 = Base64.getEncoder().encodeToString(html.getBytes(StandardCharsets.UTF_8));
        List<ChatMessage> messages = List.of(
                row(1, "user", "one"), row(2, "assistant", "first"), row(3, "system", INLINE + html),
                row(4, "user", "two"), row(5, "assistant", "second"), row(6, "system", ENCODED + base64),
                row(7, "user", "three"), row(8, "assistant", "third"), row(9, "system", INLINE + html),
                row(10, "assistant", "ambiguous"),
                row(11, "user", "four"), row(12, "assistant", "fourth"), row(13, "system", ENCODED + "!"),
                row(14, "user", "five"), row(15, "assistant", "fifth"),
                row(16, "system", INLINE + html), row(17, "system", ENCODED + base64),
                row(18, "user", "six"), row(19, "assistant", "sixth"), row(20, "system", "?TRACE?" + html),
                row(21, "user", "seven"), row(22, "assistant", "seventh"), row(23, "system", "?TRACE64?" + base64),
                row(24, "user", "eight"), row(25, "assistant", "eighth"), row(26, "system", INLINE + "<" + "a".repeat(64_000)));
        var owner = detail(messages, true);
        assertEquals(List.of(2L, 5L, 19L, 22L), assistants(owner).stream().filter(m -> Boolean.TRUE.equals(m.legacyTrace()))
                .map(ChatApiController.MessageDto::turnId).toList());
        assertTrue(owner.turnTraces().isEmpty());
        assertTrue(owner.messages().stream().noneMatch(message -> message.content().contains(html)));
        assertTrue(detail(messages, false).messages().stream()
                .allMatch(message -> message.legacyTrace() == null && !"system".equals(message.role())));
    }

    @Test
    void exactDurablePointerRestoresPublicStagesWithOrWithoutDiagnostics() {
        String stages = ChatPlanSignalProjection.encodeStages(List.of(
                Map.of("stage", "analyze.selfAsk", "status", "executed", "count", 0, "durationMs", 27, "detail", "marker"),
                Map.of("stage", "expand.extremeZ", "status", "declared"),
                Map.of("stage", "retrieve.dynamicChain", "status", "failed", "detail", "not-public"),
                Map.of("stage", "unrecognizedStage", "status", "executed")));
        String payload = "storageMode=durable_fallback\nassistantMessageId=2\nreason=fixture\nmethod=POST\n"
                + "pathHash=none\npublicPlanStages=" + stages + "\n";
        String pointer = "?TRACESNAP?" + SNAPSHOT + "|v3|" + Base64.getUrlEncoder().withoutPadding()
                .encodeToString(payload.getBytes(StandardCharsets.UTF_8));
        List<ChatMessage> messages = List.of(row(1, "user", "question"), row(2, "assistant", "answer"),
                row(3, "system", "?TRACESNAP?aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"), row(4, "system", pointer),
                row(5, "system", "?TRACESNAP?ignored-fixture-pointer|v3|!"));
        var owner = detail(messages, true);
        var guest = detail(messages, false);
        var restored = assistants(owner).get(0).planStages();
        assertEquals(restored, assistants(guest).get(0).planStages());
        assertEquals(3, restored.size());
        assertEquals(0, restored.get(0).count());
        assertEquals(27L, restored.get(0).durationMs());
        assertEquals("declared", restored.get(1).status());
        assertNull(restored.get(1).count());
        assertNull(restored.get(2).count());
        assertNull(restored.get(2).reason());
        assertEquals(SNAPSHOT, owner.turnTraces().get(0).snapshotId());
        assertEquals("4", owner.turnTraces().get(0).fields().get("traceTurnId"));
        assertTrue(guest.turnTraces().isEmpty());
        assertTrue(owner.turnTraces().get(0).fields().keySet().stream().noneMatch("publicPlanStages"::equals));
        assertTrue(ChatTraceMetaMessageRestorer.parseSnapshotPointer("?TRACESNAP?ignored-fixture-pointer|v3|!", 5L)
                .isEmpty());
    }

    private static List<ChatApiController.MessageDto> assistants(ChatApiController.SessionDetail detail) {
        return detail.messages().stream().filter(message -> "assistant".equals(message.role())).toList();
    }

    private static ChatApiController.SessionDetail detail(List<ChatMessage> messages, boolean exposeTrace) {
        return ChatSessionDetailResponseBuilder.build(ChatSession.builder().id(15L).messages(messages).build(),
                null, new ObjectMapper(), Map.of(), exposeTrace,
                LoggerFactory.getLogger(ChatPlanHistoryRestoreTest.class)).getBody();
    }

    private static ChatMessage row(long id, String role, String content) {
        return ChatMessage.builder().id(id).role(role).content(content).build();
    }
}
