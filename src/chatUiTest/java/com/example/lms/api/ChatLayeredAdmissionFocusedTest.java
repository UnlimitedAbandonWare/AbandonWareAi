package com.example.lms.api;

import com.example.lms.infra.upstash.UpstashRedisClient;
import com.example.lms.web.ClientOwnerKeyResolver;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.filter.ForwardedHeaderFilter;

import javax.sql.DataSource;
import org.mockito.ArgumentCaptor;
import reactor.core.publisher.Mono;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatLayeredAdmissionFocusedTest {
    @Test void twentyImmediateTurnsShareOneUserBucketAcrossChatEndpoints() throws Exception {
        var fixture = new Fixture();
        for (int turn = 0; turn < 20; turn++) {
            var path = List.of("/api/chat", "/api/chat/sync", "/api/chat/stream").get(turn % 3);
            assertEquals(200, fixture.send(path, "first", "192.0.2.1").getStatus());
        }
        var limited = fixture.send("/api/chat/stream", "first", "192.0.2.1");
        assertEquals(429, limited.getStatus());
        assertEquals("user", limited.getHeader("X-RateLimit-Scope"));
        assertEquals("30", limited.getHeader("Retry-After"));
        assertEquals(200, fixture.send("/api/chat", "second", "192.0.2.2").getStatus());
        assertEquals(200, fixture.send("/api/chat/stream?attach=true", "first", "192.0.2.1").getStatus());
        fixture.clock.addAndGet(30_000);
        assertEquals(200, fixture.send("/api/chat", "first", "192.0.2.1").getStatus());
        assertEquals(429, fixture.send("/api/chat/sync", "first", "192.0.2.1").getStatus());
        verifyNoInteractions(fixture.redis, fixture.db);
    }

    @Test void distinctUsersAndAddressesShareAnAggregateServiceBudget() throws Exception {
        var fixture = new Fixture();
        for (int turn = 1; turn <= 60; turn++) {
            assertEquals(200, fixture.send("/api/chat/sync", "user-" + turn, "192.0.2." + turn).getStatus());
        }
        var limited = fixture.send("/api/chat", "next", "192.0.2.61");
        assertEquals(429, limited.getStatus());
        assertEquals("service", limited.getHeader("X-RateLimit-Scope"));
        assertEquals("360", limited.getHeader("Retry-After"));
    }

    @Test void protectedWorkUsesAnAdditionalBudgetAndSharesTheServiceBudget() throws Exception {
        var fixture = new Fixture();
        for (int turn = 1; turn <= 8; turn++) {
            fixture.protectedWork("protected-" + turn, "192.0.2." + turn).run();
        }
        var limited = assertThrows(ResponseStatusException.class,
                fixture.protectedWork("next", "192.0.2.9")::run);
        assertEquals(429, limited.getStatusCode().value());
        assertEquals("protected", limited.getHeaders().getFirst("X-RateLimit-Scope"));
        for (int turn = 1; turn <= 52; turn++) {
            assertEquals(200, fixture.send("/api/chat", "ordinary-" + turn, "198.51.100." + turn).getStatus());
        }
        assertEquals("service",
                fixture.send("/api/chat", "extra", "198.51.100.53").getHeader("X-RateLimit-Scope"));
    }

    @Test void rotatingOwnersStillShareAnAddressBudget() throws Exception {
        var fixture = new Fixture();
        ReflectionTestUtils.setField(fixture.filter, "ipCapacity", 2);
        for (int turn = 1; turn <= 2; turn++) {
            assertEquals(200, fixture.send("/api/chat", "owner-" + turn, "192.0.2.1").getStatus());
        }
        assertEquals("ip", fixture.send("/api/chat", "new-cookie", "192.0.2.1").getHeader("X-RateLimit-Scope"));
        assertEquals(200, fixture.send("/api/chat", "new-cookie", "192.0.2.2").getStatus());
    }

    @Test void addressQuotaUsesTheWirePeerBeforeSpringForwarding() throws Exception {
        var direct = new MockHttpServletRequest("POST", "/api/chat");
        direct.setRemoteAddr("192.0.2.10");
        direct.addHeader("X-Forwarded-For", "198.51.100.1");
        var resolver = new ClientOwnerKeyResolver();
        var forwarding = new ForwardedHeaderFilter();
        forwarding.doFilter(direct, new MockHttpServletResponse(), (request, response) -> {
            var normalized = (HttpServletRequest) request;
            assertEquals("198.51.100.1", normalized.getRemoteAddr());
            assertEquals(org.apache.commons.codec.digest.DigestUtils.sha256Hex("192.0.2.10"),
                    resolver.clientIpHash(normalized));
        });

        var caddy = new MockHttpServletRequest("POST", "/api/chat");
        caddy.setRemoteAddr("127.0.0.1");
        caddy.addHeader("X-Forwarded-For", "198.51.100.2");
        forwarding.doFilter(caddy, new MockHttpServletResponse(), (request, response) ->
                assertEquals(org.apache.commons.codec.digest.DigestUtils.sha256Hex("198.51.100.2"),
                        resolver.clientIpHash((HttpServletRequest) request)));
    }

    @Test void protectedRagEndpointsShareOneBudgetBeforeDispatch() throws Exception {
        var fixture = new Fixture();
        ReflectionTestUtils.setField(fixture.filter, "protectedCapacity", 1);
        assertEquals(200, fixture.send("/api/rag/query", "first", "192.0.2.1").getStatus());
        assertEquals("protected", fixture.send("/api/rag/probe", "second", "192.0.2.2")
                .getHeader("X-RateLimit-Scope"));
    }

    @Test void developmentExemptionRequiresTheDedicatedLoopbackRuntime() throws Exception {
        var fixture = new Fixture();
        var environment = new MockEnvironment().withProperty("server.port", "18180")
                .withProperty("server.address", "127.0.0.1");
        environment.setActiveProfiles("local");
        ReflectionTestUtils.setField(fixture.filter, "environment", environment);
        ReflectionTestUtils.setField(fixture.filter, "privateDevelopment", true);
        assertThrows(IllegalStateException.class, fixture.filter::validate);
        environment.setProperty("server.port", "18190");
        environment.setProperty("server.address", "0.0.0.0");
        assertThrows(IllegalStateException.class, fixture.filter::validate);
        environment.setProperty("server.address", "127.0.0.1");
        environment.setActiveProfiles("local", "prod");
        assertThrows(IllegalStateException.class, fixture.filter::validate);
        environment.setActiveProfiles("local");
        fixture.filter.validate();
        for (int turn = 0; turn < 70; turn++) {
            assertEquals(200, fixture.send("/api/chat", "developer", "127.0.0.1").getStatus());
        }
        verifyNoInteractions(fixture.redis, fixture.db);
    }

    @Test void productionUsesTheSameBucketsAndReportsTheRedisDenial() throws Exception {
        var fixture = new Fixture();
        ReflectionTestUtils.setField(fixture.filter, "demoMode", false);
        when(fixture.redis.enabled()).thenReturn(true);
        when(fixture.redis.eval(anyString(), anyList(), anyList())).thenReturn(Mono.just(List.of(0L, 360_000L, 3L)));
        var request = fixture.request("/api/chat/stream", "public", "192.0.2.1");
        request.setAttribute("chat.admission.bodySha256", "a".repeat(64));
        var response = new MockHttpServletResponse();
        fixture.filter.doFilter(request, response, (r, s) -> fail("denied before generation"));
        assertEquals(429, response.getStatus());
        assertEquals("service", response.getHeader("X-RateLimit-Scope"));
        assertEquals("360", response.getHeader("Retry-After"));
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<String>> keys = ArgumentCaptor.forClass(List.class);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<String>> args = ArgumentCaptor.forClass(List.class);
        verify(fixture.redis).eval(anyString(), keys.capture(), args.capture());
        assertEquals("chat:{admission}:service", keys.getValue().get(3));
        assertEquals(List.of("0", "86400000", "20", "30000.0", "60", "5000.0", "60", "360000.0"),
                args.getValue().subList(2, 10));
        verifyNoInteractions(fixture.db);
    }

    private static final class Fixture {
        final AtomicLong clock = new AtomicLong(1_000_000);
        final UpstashRedisClient redis = mock(UpstashRedisClient.class);
        final DataSource db = mock(DataSource.class);
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final ChatGenerationAdmissionFilter filter = new ChatGenerationAdmissionFilter(redis, db, owners);

        Fixture() {
            when(owners.clientIpHash(any())).thenAnswer(call -> org.apache.commons.codec.digest.DigestUtils
                    .sha256Hex(call.<MockHttpServletRequest>getArgument(0).getRemoteAddr()));
            ReflectionTestUtils.setField(filter, "demoMode", true);
            ReflectionTestUtils.setField(filter, "environment", new MockEnvironment());
            ReflectionTestUtils.setField(filter, "turnClock", (java.util.function.LongSupplier) clock::get);
        }

        MockHttpServletResponse send(String path, String owner, String ip) throws Exception {
            String uri = path.split("\\?", 2)[0];
            var request = request(uri, owner, ip);
            if (path.contains("?attach=true")) request.addParameter("attach", "true");
            var response = new MockHttpServletResponse();
            filter.doFilter(request, response, (r, s) -> {});
            return response;
        }

        Runnable protectedWork(String owner, String ip) {
            return filter.costCheck(request("/v1/tasks/ask", owner, ip));
        }

        private MockHttpServletRequest request(String uri, String owner, String ip) {
            when(owners.ownerKey()).thenReturn(owner);
            var request = new MockHttpServletRequest("POST", uri);
            request.setRemoteAddr(ip);
            return request;
        }
    }
}
