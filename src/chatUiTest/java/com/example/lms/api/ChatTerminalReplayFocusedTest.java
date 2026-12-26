package com.example.lms.api;

import com.example.lms.dto.ChatResponseDto;
import com.example.lms.dto.ChatResponseDto.AnswerPersistence;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.infra.upstash.UpstashRedisClient;
import com.example.lms.web.ClientOwnerKeyResolver;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.UUID;
import org.apache.commons.codec.digest.DigestUtils;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.FileSystemResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import reactor.core.publisher.Mono;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatTerminalReplayFocusedTest {
    @Test void onlyDurableCompletionCanReplayThroughAnotherAdmissionInstance() throws Exception {
        try (Fixture fixture = new Fixture()) {
            for (String path : List.of("/api/chat/sync", "/api/chat/stream")) {
                for (var persistence : List.of(AnswerPersistence.PERSISTED, AnswerPersistence.EPHEMERAL,
                        AnswerPersistence.FAILED)) {
                    String key = UUID.randomUUID().toString();
                    fixture.submit(path, key, receipt(path, persistence));
                    var retry = fixture.retry(path, key);
                    if (persistence == AnswerPersistence.PERSISTED) {
                        assertEquals(200, retry.getStatus());
                        assertEquals("true", retry.getHeader("X-Idempotent-Replay"));
                        assertTrue(retry.getContentAsString().contains("synthetic"));
                        assertFalse(retry.getContentAsString().contains("receiptVersion"));
                    } else {
                        assertEquals(409, retry.getStatus());
                        assertNull(retry.getHeader("X-Idempotent-Replay"));
                        assertFalse(retry.getContentAsString().contains("synthetic"));
                    }
                }
                String key = UUID.randomUUID().toString();
                fixture.submit(path, key, receipt(path, null));
                assertEquals(409, fixture.retry(path, key).getStatus());
            }
            assertEquals(2, fixture.db.queryForObject("SELECT COUNT(*) FROM awx_chat_request_results", Integer.class));
        }
    }

    @Test void fiveOverlappingSendsDispatchOnceAndAttachDoesNotReserveAnotherGeneration() throws Exception {
        try (var fixture = new Fixture()) {
            String path = "/api/chat/stream";
            String key = "overlap";
            var dispatches = new java.util.concurrent.atomic.AtomicInteger();
            var reads = new java.util.concurrent.atomic.AtomicInteger();
            var pool = java.util.concurrent.Executors.newFixedThreadPool(4);
            var first = new MockHttpServletResponse();
            try {
                fixture.initial.doFilter(fixture.request(path, key), first, (r, s) -> {
                    dispatches.incrementAndGet();
                    var pending = new java.util.ArrayList<java.util.concurrent.Future<Integer>>();
                    for (int i = 0; i < 4; i++) {
                        pending.add(pool.submit(() -> fixture.retry(path, key).getStatus()));
                    }
                    for (var result : pending) {
                        try {
                            assertEquals(409, result.get(5, java.util.concurrent.TimeUnit.SECONDS));
                        } catch (InterruptedException interrupted) {
                            Thread.currentThread().interrupt();
                            throw new AssertionError(interrupted);
                        } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException failed) {
                            throw new AssertionError(failed);
                        }
                    }
                    ChatGenerationAdmissionFilter.completion((HttpServletRequest) r)
                            .accept(receipt(path, AnswerPersistence.PERSISTED));
                });
            } finally {
                pool.shutdownNow();
            }
            assertEquals(200, first.getStatus());
            assertEquals("true", fixture.retry(path, key).getHeader("X-Idempotent-Replay"));
            var attach = fixture.request(path, key);
            attach.setParameter("attach", "true");
            assertTrue(fixture.restarted.shouldNotFilter(attach));
            fixture.restarted.doFilter(attach, new MockHttpServletResponse(), (r, s) -> reads.incrementAndGet());
            assertEquals(1, reads.get());
            assertEquals(1, dispatches.get());
            assertEquals(1, fixture.db.queryForObject("SELECT COUNT(*) FROM awx_chat_requests", Integer.class));
            fixture.restarted.doFilter(fixture.request(path, "explicit-new"), new MockHttpServletResponse(),
                    (r, s) -> dispatches.incrementAndGet());
            assertEquals(2, dispatches.get());
        }
    }

    @Test void disconnectBeforeWorkerReceiptDoesNotRedispatchOrLoseCommittedAnswer() throws Exception {
        String path = "/api/chat/stream";
        try (Fixture fixture = new Fixture()) {
            for (var persisted : List.of(AnswerPersistence.PERSISTED, AnswerPersistence.EPHEMERAL,
                    AnswerPersistence.FAILED)) {
                String key = UUID.randomUUID().toString();
                var request = Fixture.request(path, key);
                request.setAsyncSupported(true);
                initialDisconnect(fixture, request);
                assertEquals(409, fixture.retry(path, key).getStatus());
                var callback = ChatGenerationAdmissionFilter.completion(request);
                callback.accept(receipt(path, persisted));
                callback.accept(receipt(path, persisted));
                var retry = fixture.retry(path, key);
                if (persisted == AnswerPersistence.PERSISTED) {
                    assertEquals(200, retry.getStatus());
                    assertEquals("true", retry.getHeader("X-Idempotent-Replay"));
                    assertTrue(retry.getContentAsString().contains("synthetic"));
                    var mismatch = Fixture.request(path, key);
                    mismatch.setAttribute("chat.admission.bodySha256", DigestUtils.sha256Hex("other"));
                    var response = new MockHttpServletResponse();
                    fixture.restarted.doFilter(mismatch, response, (r, s) -> fail("mismatch dispatched"));
                    assertEquals(409, response.getStatus());
                    assertFalse(response.getContentAsString().contains("synthetic"));
                } else {
                    assertEquals(409, retry.getStatus());
                    assertFalse(retry.getContentAsString().contains("synthetic"));
                }
            }
            assertEquals(1, fixture.db.queryForObject("SELECT COUNT(*) FROM awx_chat_request_results", Integer.class));
        }
    }

    @Test void lateReceiptCannotCompleteAReplacedClaim() throws Exception {
        try (Fixture fixture = new Fixture()) {
            String path = "/api/chat/stream", key = UUID.randomUUID().toString();
            var request = Fixture.request(path, key);
            request.setAsyncSupported(true);
            initialDisconnect(fixture, request);
            assertEquals(1, fixture.db.update("UPDATE awx_chat_requests SET claim_token=?", UUID.randomUUID().toString()));
            ChatGenerationAdmissionFilter.completion(request).accept(receipt(path, AnswerPersistence.PERSISTED));
            assertEquals(409, fixture.retry(path, key).getStatus());
            assertEquals(0, fixture.db.queryForObject("SELECT COUNT(*) FROM awx_chat_request_results", Integer.class));
        }
    }

    private static void initialDisconnect(Fixture fixture, MockHttpServletRequest request) throws Exception {
        fixture.initial.doFilter(request, new MockHttpServletResponse(), (req, res) -> req.startAsync(req, res));
        var async = (org.springframework.mock.web.MockAsyncContext) request.getAsyncContext();
        assertFalse(async.getListeners().isEmpty());
        for (var listener : async.getListeners()) listener.onError(new jakarta.servlet.AsyncEvent(async));
    }

    @Test void preUpgradeUntypedFinalFencesGenerationWithoutReplaying() throws Exception {
        try (Fixture fixture = new Fixture()) {
            String key = UUID.randomUUID().toString();
            fixture.submit("/api/chat/stream", key, receipt("/api/chat/stream", AnswerPersistence.PERSISTED));
            assertEquals(1, fixture.db.update(
                    "UPDATE awx_chat_request_results SET result_json=?", "{\"type\":\"final\",\"data\":\"legacy\"}"));
            var retry = fixture.retry("/api/chat/stream", key);
            assertEquals(409, retry.getStatus());
            assertNull(retry.getHeader("X-Idempotent-Replay"));
            assertEquals(1, fixture.db.queryForObject("SELECT COUNT(*) FROM awx_chat_requests", Integer.class));
        }
    }

    private static Object receipt(String path, AnswerPersistence persistence) {
        if ("/api/chat/stream".equals(path)) {
            return ChatStreamEvent.doneWithAnswer("synthetic", "test-model", false, 1L,
                    null, null, null, List.of(), null).withAnswerPersistence(persistence);
        }
        return new ChatResponseDto("synthetic", 1L, "test-model", false).withAnswerPersistence(persistence);
    }

    private static final class Fixture implements AutoCloseable {
        final DriverManagerDataSource data = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=MySQL;DB_CLOSE_DELAY=-1", "sa", "");
        final JdbcTemplate db = new JdbcTemplate(data);
        final ChatGenerationAdmissionFilter initial;
        final ChatGenerationAdmissionFilter restarted;

        Fixture() {
            new ResourceDatabasePopulator(new FileSystemResource("main/resources/db/migration/V20260912_02__chat_requests.sql"),
                    new FileSystemResource("main/resources/db/migration/V20260912_04__chat_request_results.sql")).execute(data);
            var redis = mock(UpstashRedisClient.class);
            when(redis.enabled()).thenReturn(true);
            when(redis.eval(anyString(), anyList(), anyList())).thenReturn(Mono.just(List.of(1L, 0L, 0L)));
            var owners = mock(ClientOwnerKeyResolver.class);
            when(owners.ownerKey()).thenReturn("fixture-owner");
            when(owners.clientIpHash(any())).thenReturn("f".repeat(64));
            initial = new ChatGenerationAdmissionFilter(redis, data, owners);
            restarted = new ChatGenerationAdmissionFilter(redis, data, owners);
        }

        void submit(String path, String key, Object receipt) throws Exception {
            var response = new MockHttpServletResponse();
            initial.doFilter(request(path, key), response, (r, s) ->
                    ChatGenerationAdmissionFilter.completion((HttpServletRequest) r).accept(receipt));
            assertEquals(200, response.getStatus());
        }

        MockHttpServletResponse retry(String path, String key) throws Exception {
            var response = new MockHttpServletResponse();
            restarted.doFilter(request(path, key), response, (r, s) -> fail("generation ran again"));
            return response;
        }

        private static MockHttpServletRequest request(String path, String key) {
            var request = new MockHttpServletRequest("POST", path);
            request.addHeader("Idempotency-Key", key);
            request.setAttribute("chat.admission.bodySha256", DigestUtils.sha256Hex("{}"));
            return request;
        }

        @Override public void close() {
            db.execute("SHUTDOWN");
        }
    }
}
