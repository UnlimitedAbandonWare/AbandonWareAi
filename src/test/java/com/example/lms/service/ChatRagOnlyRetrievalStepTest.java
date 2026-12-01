package com.example.lms.service;

import com.example.lms.domain.ChatSession;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatRagOnlyRetrievalStepTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void forwardsMatchingScopeAndForcesWebOff() {
        var session = new ChatSession();
        session.setId(13L);
        session.setOwnerKey("fixture-owner-scope-proof");
        var scope = GeneralGraphScope.authorize(session, null, session.getOwnerKey()).orElseThrow();
        var source = Content.from("fixture evidence");

        var result = ChatRagOnlyRetrievalStep.run("fixture query", 0, 13L, "fixture-domain", scope, () -> {},
                (queries, limit, sessionId, metadata) -> {
                    assertEquals(List.of("fixture query"), queries);
                    assertEquals(1, limit);
                    assertEquals(13L, sessionId);
                    assertEquals("false", metadata.get("allowWeb"));
                    assertEquals("false", metadata.get("useWebSearch"));
                    assertEquals("true", metadata.get("allowRag"));
                    assertEquals("fixture-domain", metadata.get("intent.domain"));
                    assertSame(scope, metadata.get(GeneralGraphScope.METADATA_KEY));
                    return List.of(source);
                });

        assertTrue(result.completed());
        assertEquals(List.of(source), result.documents());
        assertEquals(1, TraceStore.get("retrieval.ragOnly.hybrid.count"));

        var otherSession = ChatRagOnlyRetrievalStep.run("fixture query", 1, 14L, null, scope, () -> {},
                (queries, limit, sessionId, metadata) -> List.of());
        assertFalse(otherSession.metadata().containsKey(GeneralGraphScope.METADATA_KEY));
    }

    @Test
    void preservesFailSoftResultAndFailureReason() {
        var result = ChatRagOnlyRetrievalStep.run("fixture query", 2, null, null, null, () -> {},
                (queries, limit, sessionId, metadata) -> {
                    throw new IllegalStateException("synthetic retrieval failure");
                });

        assertFalse(result.completed());
        assertEquals(List.of(), result.documents());
        assertEquals("hybrid_retrieval_failed", TraceStore.get("retrieval.ragOnly.hybrid.failureClass"));
    }

    @Test
    void cancellationSkipsTheLookupAndPropagates() {
        var cancellation = new CancellationException("fixture cancellation");

        assertSame(cancellation, assertThrows(CancellationException.class,
                () -> ChatRagOnlyRetrievalStep.run("fixture query", 2, null, null, null,
                        () -> { throw cancellation; },
                        (queries, limit, sessionId, metadata) -> fail("lookup after cancellation"))));
    }
}
