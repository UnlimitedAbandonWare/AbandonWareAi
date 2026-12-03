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
