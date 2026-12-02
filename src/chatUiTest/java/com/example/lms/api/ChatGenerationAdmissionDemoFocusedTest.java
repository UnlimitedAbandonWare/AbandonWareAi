package com.example.lms.api;

import com.example.lms.infra.upstash.UpstashRedisClient;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.util.ReflectionTestUtils;
import javax.sql.DataSource;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatGenerationAdmissionDemoFocusedTest {
    @Test void explicitDemoReachesPipelineWithoutRedisJdbcOrAuthenticatedOwner() throws Exception {
        var redis = mock(UpstashRedisClient.class);
        var db = mock(DataSource.class);
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.setContentType("application/json");
        request.setContent("{\"message\":\"synthetic demo request\"}".getBytes(StandardCharsets.UTF_8));
        request.addHeader("Idempotency-Key", "demo-once");
        var filter = new ChatGenerationAdmissionFilter(redis, db, new ClientOwnerKeyResolver(request));
        ReflectionTestUtils.setField(filter, "demoMode", true);
        var response = new MockHttpServletResponse();
        var reached = new AtomicBoolean();
        var ingress = new PublicRequestBudgetGuard();
        try {
            ingress.doFilter(request, response, (bounded, output) -> filter.doFilter(bounded, output, (r, s) -> {
                reached.set(true);
                ChatGenerationAdmissionFilter.completion((jakarta.servlet.http.HttpServletRequest) r).accept(new Object());
            }));
        } finally {
            ingress.shutdownBodyReadExecutor();
        }
        assertTrue(reached.get());
        assertEquals("demo-memory-rolling", response.getHeader("X-Admission-Mode"));
        var permit = assertInstanceOf(ChatGenerationAdmissionFilter.DemoPermit.class,
                request.getAttribute("chat.admission.demoPermit"));
        assertTrue(permit.completed());
        filter.costCheckCurrentRequest().run();
        filter.purgeExpired();
        verifyNoInteractions(redis, db);
    }
    @Test void localProfileAlsoUsesMemoryAdmission() throws Exception {
        var redis = mock(UpstashRedisClient.class);
        var db = mock(DataSource.class);
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        var filter = new ChatGenerationAdmissionFilter(redis, db, new ClientOwnerKeyResolver(request));
        var environment = new MockEnvironment();
        environment.setActiveProfiles("local");
        ReflectionTestUtils.setField(filter, "environment", environment);
        var response = new MockHttpServletResponse();
        var reached = new AtomicBoolean();
        filter.doFilter(request, response, (r, s) -> reached.set(true));
        assertTrue(reached.get());
        assertEquals("demo-memory-rolling", response.getHeader("X-Admission-Mode"));
        verifyNoInteractions(redis, db);
    }
    @Test void productionStillFailsClosedWhenAdmissionIsUnavailable() throws Exception {
        var filter=new ChatGenerationAdmissionFilter(mock(UpstashRedisClient.class),mock(DataSource.class),mock(ClientOwnerKeyResolver.class));
        var environment=new MockEnvironment();environment.setActiveProfiles("prod");ReflectionTestUtils.setField(filter,"environment",environment);
        var response=new MockHttpServletResponse();var reached=new AtomicBoolean();
        filter.doFilter(new MockHttpServletRequest("POST","/api/chat/sync"),response,(r,s)->reached.set(true));
        assertFalse(reached.get());assertEquals(503,response.getStatus());assertNull(response.getHeader("X-Admission-Mode"));
    }
    @Test void demoDoesNotAcceptMalformedIdempotencyHeader() throws Exception {
        var filter=new ChatGenerationAdmissionFilter(mock(UpstashRedisClient.class),mock(DataSource.class),mock(ClientOwnerKeyResolver.class));
        ReflectionTestUtils.setField(filter,"demoMode",true);
        var request=new MockHttpServletRequest("POST","/api/chat/sync");request.addHeader("Idempotency-Key","invalid key");
        var response=new MockHttpServletResponse();filter.doFilter(request,response,(r,s)->fail("invalid request reached pipeline"));assertEquals(400,response.getStatus());
    }
}
