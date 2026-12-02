package com.example.lms.security;

import com.example.lms.api.ChatGptOAuthRecoveryController;
import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.Rejected;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.AuthorityUtils;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.security.web.csrf.DefaultCsrfToken;

import java.time.Clock;
import java.time.Duration;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class CodexRecoveryPrincipalTest {
    @Test
    void prototypePrincipalIsNotInstalledOnRecoveryRoutes() {
        var interceptor = mock(AdminTokenGuardInterceptor.class);
        when(interceptor.isProtoOpen()).thenReturn(true);
        var filter = new AdminTokenGuardFilter(interceptor);
        assertTrue(filter.shouldNotFilter(new MockHttpServletRequest("GET", "/api/chatgpt-oauth/recovery")));
        assertTrue(filter.shouldNotFilter(new MockHttpServletRequest("POST", "/api/chatgpt-oauth/recovery/start")));
        assertFalse(filter.shouldNotFilter(new MockHttpServletRequest("GET", "/settings")));
    }

    @Test
    void onlyDirectDesktopConnectionCanStartAnAttestedRunner() throws Exception {
        var owner = mock(ClientOwnerKeyResolver.class);
        when(owner.ownerKey()).thenReturn("00000000-0000-4000-8000-000000000001");
        var flow = mock(ChatGptOAuthRecoveryOperations.ExistingLoginFlow.class);
        when(flow.canManage(org.mockito.ArgumentMatchers.any())).thenReturn(true);
        when(flow.launchReadiness(org.mockito.ArgumentMatchers.any())).thenReturn(ChatGptOAuthRecoveryOperations.Reason.NONE);
        var controller = new ChatGptOAuthRecoveryController(owner,
                new ChatGptOAuthRecoveryOperations(Clock.systemUTC(), Duration.ofMinutes(5), flow));
        var admin = UsernamePasswordAuthenticationToken.authenticated("operator-fixture", null,
                AuthorityUtils.createAuthorityList("ROLE_ADMIN"));
        var request = new MockHttpServletRequest("POST", "/api/chatgpt-oauth/recovery/start");
        request.setRemoteAddr("127.0.0.1");
        request.setLocalAddr("127.0.0.1");
        var csrf = new DefaultCsrfToken("X-Test-Csrf", "_csrf", "fixture");
        request.setAttribute(CsrfToken.class.getName(), csrf);
        request.addHeader(csrf.getHeaderName(), csrf.getToken());
        request.setScheme("https");
        request.setServerName("settings.example.invalid");
        request.setServerPort(443);
        var remote = controller.read(request, admin).getBody();
        assertFalse(remote.serverDesktop());
        assertFalse(remote.canStart());
        assertEquals(409, assertThrows(Rejected.class, () -> controller.start(request, admin, null)).status());
        org.mockito.Mockito.verify(flow, org.mockito.Mockito.never())
                .start(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyString());

        request.setScheme("http");
        request.setServerName("127.0.0.1");
        request.setServerPort(18180);
        var local = controller.read(request, admin).getBody();
        assertTrue(local.serverDesktop());
        assertTrue(local.canStart());
        when(flow.start(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyString()))
                .thenReturn(mock(ChatGptOAuthRecoveryOperations.Handle.class));
        assertEquals(202, controller.start(request, admin, null).getStatusCode().value());
    }

    @Test
    void reviewedPublicOriginCanStartTheServerRunnerWithTheRealOperatorAndCsrf() throws Exception {
        var owner = mock(ClientOwnerKeyResolver.class);
        when(owner.ownerKey()).thenReturn("00000000-0000-4000-8000-000000000001");
        var flow = mock(ChatGptOAuthRecoveryOperations.ExistingLoginFlow.class);
        var actor = com.example.lms.service.AttachmentOwnerIdentity.forAdministrator("operator-fixture");
        when(flow.canManage(org.mockito.ArgumentMatchers.any())).thenAnswer(invocation ->
                actor.hash().equals(invocation.<ChatGptOAuthRecoveryOperations.Caller>getArgument(0).actorHash()));
        when(flow.launchReadiness(org.mockito.ArgumentMatchers.any())).thenReturn(ChatGptOAuthRecoveryOperations.Reason.NONE);
        when(flow.start(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyString()))
                .thenReturn(mock(ChatGptOAuthRecoveryOperations.Handle.class));
        var controller = new ChatGptOAuthRecoveryController(owner,
                new ChatGptOAuthRecoveryOperations(Clock.systemUTC(), Duration.ofMinutes(5), flow),
                "https://settings.example.invalid");
        var authorities = AuthorityUtils.createAuthorityList("ROLE_ADMIN");
        var operator = UsernamePasswordAuthenticationToken.authenticated("operator-fixture", null, authorities);
        var differentAdmin = UsernamePasswordAuthenticationToken.authenticated("other-fixture", null, authorities);
        var request = new MockHttpServletRequest("POST", "/api/chatgpt-oauth/recovery/start");
        request.setScheme("https");
        request.setServerName("settings.example.invalid");
        request.setServerPort(443);
        request.setRemoteAddr("127.0.0.1");
        request.setLocalAddr("127.0.0.1");
        request.addHeader("X-Forwarded-Proto", "https");
        var available = controller.read(request, operator).getBody();
        assertTrue(available.canStart());
        assertFalse(available.serverDesktop());
        assertEquals(403, assertThrows(Rejected.class, () -> controller.start(request, operator, null)).status());
        request.addHeader("Origin", "https://settings.example.invalid");
        assertEquals(403, assertThrows(Rejected.class, () -> controller.start(request, operator, null)).status());
        var csrf = new DefaultCsrfToken("X-Test-Csrf", "_csrf", "fixture");
        request.setAttribute(CsrfToken.class.getName(), csrf);
        request.addHeader(csrf.getHeaderName(), csrf.getToken());
        assertEquals(404, assertThrows(Rejected.class, () -> controller.start(request, differentAdmin, null)).status());
        request.setRemoteAddr("192.0.2.1");
        assertEquals(409, assertThrows(Rejected.class, () -> controller.start(request, operator, null)).status());
        request.setRemoteAddr("127.0.0.1");
        request.addHeader("Forwarded", "proto=https;host=settings.example.invalid");
        assertEquals(409, assertThrows(Rejected.class, () -> controller.start(request, operator, null)).status());
        request.removeHeader("Forwarded");
        assertEquals(400, assertThrows(Rejected.class, () -> controller.start(request, operator,
                java.util.Map.of("url", "https://example.invalid"))).status());
        assertEquals(202, controller.start(request, operator, null).getStatusCode().value());
        assertEquals(202, controller.start(request, operator, null).getStatusCode().value());
        org.mockito.Mockito.verify(flow, org.mockito.Mockito.times(1))
                .start(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyString());
    }

    @Test
    void completedChildIsObservedEvenAfterDeadline() throws Exception {
        var now = new java.util.concurrent.atomic.AtomicReference<>(java.time.Instant.EPOCH);
        var clock = mock(Clock.class);
        when(clock.instant()).thenAnswer(invocation -> now.get());
        var flow = mock(ChatGptOAuthRecoveryOperations.ExistingLoginFlow.class);
        var handle = mock(ChatGptOAuthRecoveryOperations.Handle.class);
        var caller = new ChatGptOAuthRecoveryOperations.Caller("a".repeat(64), "b".repeat(64), true);
        when(flow.canManage(caller)).thenReturn(true);
        when(flow.launchReadiness(org.mockito.ArgumentMatchers.any())).thenReturn(ChatGptOAuthRecoveryOperations.Reason.NONE);
        when(flow.start(org.mockito.ArgumentMatchers.eq(caller), org.mockito.ArgumentMatchers.anyString())).thenReturn(handle);
        when(handle.poll()).thenReturn(new ChatGptOAuthRecoveryOperations.Progress(
                ChatGptOAuthRecoveryOperations.Phase.CREDENTIALS_STORED, ChatGptOAuthRecoveryOperations.Reason.NONE));
        var operations = new ChatGptOAuthRecoveryOperations(clock, Duration.ofMinutes(5), flow);
        var started = operations.start(caller);
        now.set(java.time.Instant.EPOCH.plus(Duration.ofMinutes(6)));
        var result = operations.status(caller, started.operationId());
        assertEquals("CREDENTIALS_STORED", result.phase());
        assertEquals("stored", result.credentialCompletion());
        org.mockito.Mockito.verify(handle, org.mockito.Mockito.never()).cancel();
    }

    @Test
    void stoppedChildCanBeReplacedAfterCancellationPublicationIsUncertain() throws Exception {
        var flow = mock(ChatGptOAuthRecoveryOperations.ExistingLoginFlow.class);
        var handle = mock(ChatGptOAuthRecoveryOperations.Handle.class);
        var caller = new ChatGptOAuthRecoveryOperations.Caller("a".repeat(64), "b".repeat(64), true);
        when(flow.canManage(caller)).thenReturn(true);
        when(flow.launchReadiness(org.mockito.ArgumentMatchers.any())).thenReturn(ChatGptOAuthRecoveryOperations.Reason.NONE);
        when(flow.start(org.mockito.ArgumentMatchers.eq(caller), org.mockito.ArgumentMatchers.anyString())).thenReturn(handle);
        when(handle.poll()).thenReturn(new ChatGptOAuthRecoveryOperations.Progress(
                ChatGptOAuthRecoveryOperations.Phase.WAITING_FOR_USER, ChatGptOAuthRecoveryOperations.Reason.NONE));
        when(handle.cancel()).thenReturn(false);
        when(handle.confirmedStopped()).thenReturn(false, true);
        var operations = new ChatGptOAuthRecoveryOperations(Clock.systemUTC(), Duration.ofMinutes(5), flow);
        var started = operations.start(caller);
        var cancelled = operations.cancel(caller, started.operationId());
        assertEquals("CANCELLATION_UNKNOWN", cancelled.phase());
        assertFalse(cancelled.canStart());
        var stopped = operations.status(caller, started.operationId());
        assertEquals("CANCELLATION_UNKNOWN", stopped.phase());
        assertTrue(stopped.canStart());
        org.mockito.Mockito.verify(flow, org.mockito.Mockito.times(1))
                .start(org.mockito.ArgumentMatchers.eq(caller), org.mockito.ArgumentMatchers.anyString());
    }

    @Test
    void recoveryRequiresAnActualOperatorPrincipal() {
        var owner = mock(ClientOwnerKeyResolver.class);
        when(owner.ownerKey()).thenReturn("00000000-0000-4000-8000-000000000001");
        var operations = new ChatGptOAuthRecoveryOperations(Clock.systemUTC(), Duration.ofMinutes(5), null);
        var controller = new ChatGptOAuthRecoveryController(owner, operations);
        var request = new MockHttpServletRequest("GET", "/api/chatgpt-oauth/recovery");
        var roles = AuthorityUtils.createAuthorityList("ROLE_ADMIN");
        for (String synthetic : List.of("proto-open", "admin-token")) {
            var principal = UsernamePasswordAuthenticationToken.authenticated(synthetic, null, roles);
            assertEquals(401, assertThrows(Rejected.class, () -> controller.read(request, principal)).status());
        }
        var operator = UsernamePasswordAuthenticationToken.authenticated("registered-operator-fixture", null, roles);
        assertEquals(200, controller.read(request, operator).getStatusCode().value());
    }
}
