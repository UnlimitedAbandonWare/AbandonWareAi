package com.example.lms.api;

import com.example.lms.service.ChatGptOAuthRecoveryOperations;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.*;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.security.web.csrf.DefaultCsrfToken;
import jakarta.servlet.http.Cookie;

import java.lang.reflect.InvocationTargetException;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

/** All helpers are synthetic in-memory handles. No process, credential, or HTTP transport exists here. */
public class ChatGptOAuthRecoveryContractTest {
    static final Caller A = new Caller("a".repeat(64), "1".repeat(64), true);
    static final Caller B = new Caller("b".repeat(64), "2".repeat(64), true);
    static final Duration TTL = Duration.ofMinutes(5);
    static final class TestClock extends Clock {
        Instant now = Instant.parse("2026-11-02T00:00:00Z");
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return this; }
        public Instant instant() { return now; }
    }
    static final class FakeHandle implements Handle {
        Progress progress = new Progress(Phase.WAITING_FOR_USER, Reason.NONE);
        int polls, cancels;
        boolean cancelConfirmed = true, throwOnPoll;
        public Progress poll() {
            polls++;
            if (throwOnPoll) throw new IllegalStateException("synthetic-private-detail");
            return progress;
        }
        public boolean cancel() { cancels++; return cancelConfirmed; }
    }
    static final class FakeFlow implements ExistingLoginFlow {
        final AtomicInteger starts = new AtomicInteger();
        FakeHandle handle = new FakeHandle();
        boolean authorized = true;
        public boolean canManage(Caller caller) { return authorized; }
        public Handle start(Caller caller, String id) { starts.incrementAndGet(); return handle; }
    }
    static ChatGptOAuthRecoveryOperations operations(TestClock c, FakeFlow f) {
        return new ChatGptOAuthRecoveryOperations(c, TTL, f);
    }

    @Test void absentBridgeIsExplicitlyUnavailableAndNeverCreatesAnOperation() {
        var ops = new ChatGptOAuthRecoveryOperations(new TestClock(), TTL, null);
        var read = ops.read(A);
        assertEquals("unavailable", read.state()); assertFalse(read.canStart());
        assertNull(read.operationId()); assertEquals("unknown", read.catalog());
        var ex = assertThrows(Rejected.class, () -> ops.start(A));
        assertEquals(503, ex.status()); assertEquals("existing_login_bridge_unavailable", ex.reasonCode());
    }
    @Test void duplicateConcurrentStartsCreateExactlyOneHelper() throws Exception {
        var f = new FakeFlow(); var ops = operations(new TestClock(), f);
        ExecutorService executor = Executors.newFixedThreadPool(8);
        try {
            var jobs = new ArrayList<Future<String>>();
            for (int i=0;i<16;i++) jobs.add(executor.submit(() -> ops.start(A).operationId()));
            Set<String> ids = new HashSet<>();
            for (var job : jobs) ids.add(job.get(5, TimeUnit.SECONDS));
            assertEquals(1, ids.size()); assertEquals(1, f.starts.get());
        } finally { executor.shutdownNow(); }
    }
    @Test void anotherOwnerCannotReadCancelOrStartOverTheSingleCredentialFlow() {
        var f = new FakeFlow(); var ops = operations(new TestClock(), f); var started=ops.start(A);
        assertEquals(404, assertThrows(Rejected.class, () -> ops.status(B, started.operationId())).status());
        assertEquals(404, assertThrows(Rejected.class, () -> ops.cancel(B, started.operationId())).status());
        assertEquals(409, assertThrows(Rejected.class, () -> ops.start(B)).status());
        assertEquals(1, f.starts.get()); assertEquals(0, f.handle.cancels);
    }
    @Test void operationIsBoundToBothActorAndCanonicalOwnerContext() {
        var f = new FakeFlow(); var ops=operations(new TestClock(),f);var started=ops.start(A);
        Caller changedActor=new Caller(A.ownerHash(),"3".repeat(64),true);
        assertEquals(404,assertThrows(Rejected.class,()->ops.status(changedActor,started.operationId())).status());
    }
    @Test void callbackAndExchangeAreNotStorageOrCatalogSuccess() {
        var f=new FakeFlow();var ops=operations(new TestClock(),f);var started=ops.start(A);
        String previous=started.connectionRevision();
        for(Phase phase:List.of(Phase.CALLBACK_RECEIVED,Phase.EXCHANGING)) {
            f.handle.progress=new Progress(phase,Reason.NONE);var s=ops.status(A,started.operationId());
            assertEquals("pending",s.state());assertEquals("unobserved",s.credentialCompletion());
            assertEquals(previous,s.connectionRevision());assertEquals("unknown",s.catalog());
        }
        f.handle.progress=new Progress(Phase.CREDENTIALS_STORED,Reason.NONE);
        var done=ops.status(A,started.operationId());
        assertEquals("connected",done.state());assertEquals("stored",done.credentialCompletion());
        assertNotEquals(previous,done.connectionRevision());assertEquals("unknown",done.catalog());
        assertEquals("unknown",done.connectionStatus().get("readiness"));
        assertEquals("unverified",done.connectionStatus().get("generationState"));
    }
    @Test void confirmedCancelFencesLateCompletionWithoutDeletingCredentialsOrRestarting() {
        var f=new FakeFlow();var ops=operations(new TestClock(),f);var s=ops.start(A);
        assertEquals("cancelled",ops.cancel(A,s.operationId()).state());
        int polls=f.handle.polls;f.handle.progress=new Progress(Phase.CREDENTIALS_STORED,Reason.NONE);
        assertEquals("cancelled",ops.status(A,s.operationId()).state());
        assertEquals(polls,f.handle.polls);assertEquals(1,f.handle.cancels);assertEquals(1,f.starts.get());
    }
    @Test void timeoutIsTerminalAndCancellationIsAttemptedOnlyOnce() {
        var c=new TestClock();var f=new FakeFlow();var ops=operations(c,f);var s=ops.start(A);
        c.now=c.now.plus(TTL);var timedOut=ops.status(A,s.operationId());
        assertEquals("TIMED_OUT",timedOut.phase());assertEquals("failed",timedOut.state());
        ops.status(A,s.operationId());assertEquals(1,f.handle.cancels);
        f.handle.progress=new Progress(Phase.CREDENTIALS_STORED,Reason.NONE);
        assertEquals("TIMED_OUT",ops.status(A,s.operationId()).phase());
    }
    @Test void unconfirmedCancelIsUnknownAndCannotReleaseOrReviveTheCredentialFlow() {
        var f=new FakeFlow();f.handle.cancelConfirmed=false;var ops=operations(new TestClock(),f);var s=ops.start(A);
        assertEquals("CANCELLATION_UNKNOWN",ops.cancel(A,s.operationId()).phase());
        f.handle.progress=new Progress(Phase.CREDENTIALS_STORED,Reason.NONE);
        assertEquals("unknown",ops.status(A,s.operationId()).state());
        assertEquals(s.operationId(),ops.start(A).operationId());assertEquals(1,f.starts.get());
        assertEquals(409,assertThrows(Rejected.class,()->ops.start(B)).status());
    }
    @Test void statusFailureDoesNotLeakDetailsOrPermitAReplacementStart() {
        var f=new FakeFlow();var ops=operations(new TestClock(),f);var s=ops.start(A);f.handle.throwOnPoll=true;
        var unknown=ops.status(A,s.operationId());assertEquals("unknown",unknown.state());
        assertFalse(unknown.toString().contains("synthetic-private-detail"));
        assertEquals(s.operationId(),ops.start(A).operationId());assertEquals(1,f.starts.get());
    }
    @Test void deniedExistingStoreAuthorityNeverStartsOrRevealsAnOperation() {
        var f=new FakeFlow();f.authorized=false;var ops=operations(new TestClock(),f);
        assertEquals(404,assertThrows(Rejected.class,()->ops.start(A)).status());assertEquals(0,f.starts.get());
    }
    @Test void readAndCompletionMetadataCannotStartLoginOrExposeSecrets() throws Exception {
        var f=new FakeFlow();var ops=operations(new TestClock(),f);var read=ops.read(A);
        assertEquals(0,f.starts.get());assertEquals("NO_OPERATION",read.phase());
        String json=new ObjectMapper().writeValueAsString(read);
        for(String forbidden:List.of(A.ownerHash(),A.actorHash(),"access_token","refresh_token","authorizeUrl","callbackUrl","codeVerifier","clientId",".secrets"))
            assertFalse(json.contains(forbidden),forbidden);
        assertEquals("awx.chatgpt-oauth.connection-status.v1",read.connectionStatus().get("schemaVersion"));
    }

    static final class WebFixture {
        final FakeFlow flow=new FakeFlow(); final MockHttpServletRequest request=new MockHttpServletRequest();
        final Authentication auth=UsernamePasswordAuthenticationToken.authenticated("fixture-actor","unused",List.of(new SimpleGrantedAuthority("ROLE_USER")));
        final ChatGptOAuthRecoveryController controller;
        WebFixture() {
            request.setScheme("http");request.setServerName("127.0.0.1");request.setServerPort(18180);request.setRemoteAddr("127.0.0.1");
            request.setCookies(new Cookie("ownerKey","12345678-1234-4234-8234-123456789abc"));
            request.addHeader("Origin","http://127.0.0.1:18180");
            request.setAttribute(CsrfToken.class.getName(),new DefaultCsrfToken("X-CSRF-TOKEN","_csrf","synthetic-csrf"));
            request.addHeader("X-CSRF-TOKEN","synthetic-csrf");
            controller=new ChatGptOAuthRecoveryController(new ClientOwnerKeyResolver(request),operations(new TestClock(),flow));
        }
    }
    @Test void unauthenticatedAndAnonymousCallersCannotStart() {
        var f=new WebFixture();assertEquals(401,assertThrows(Rejected.class,()->f.controller.start(f.request,null,Map.of())).status());
        var anon=new AnonymousAuthenticationToken("fixture","anonymousUser",List.of(new SimpleGrantedAuthority("ROLE_ANONYMOUS")));
        assertEquals(401,assertThrows(Rejected.class,()->f.controller.start(f.request,anon,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void canonicalOwnerIsRequiredAndPublicOwnerHeadersAreNotAuthority() {
        var f=new WebFixture();f.request.setCookies();f.request.addHeader("X-Owner-Key","12345678-1234-4234-8234-123456789abc");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void csrfMustUseTheExistingRequestTokenAndHeader() {
        var f=new WebFixture();f.request.removeHeader("X-CSRF-TOKEN");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        f.request.addHeader("X-CSRF-TOKEN","wrong");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void crossOriginMutationIsRejectedWithoutAHelper() {
        var f=new WebFixture();f.request.removeHeader("Origin");f.request.addHeader("Origin","https://unrelated.example");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void publicPhoneAndProxyAreNotAssumedToBeTheServerLoopbackBrowser() {
        var f=new WebFixture();f.request.setScheme("https");f.request.setServerName("abandonwareai.kro.kr");f.request.setServerPort(443);
        f.request.removeHeader("Origin");f.request.addHeader("Origin","https://abandonwareai.kro.kr");
        assertEquals(409,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
        var proxied=new WebFixture();proxied.request.addHeader("X-Forwarded-Host","abandonwareai.kro.kr");
        assertEquals(409,assertThrows(Rejected.class,()->proxied.controller.start(proxied.request,proxied.auth,Map.of())).status());
    }
    @Test void endpointDoesNotAcceptCommandsRedirectScopeOrOwnerOverrides() {
        var f=new WebFixture();
        for(String field:List.of("command","root","scope","redirectUri","owner","code","state","authorizeUrl"))
            assertEquals(400,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of(field,"synthetic"))).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void controllerCompletionIsReadOnlyAndResponsesAreNoStore() {
        var f=new WebFixture();var started=f.controller.start(f.request,f.auth,Map.of());
        assertEquals(202,started.getStatusCode().value());assertEquals("no-store",started.getHeaders().getCacheControl());
        var id=started.getBody().operationId();var done=f.controller.completion(id,f.request,f.auth);
        assertEquals("pending",done.getBody().state());assertEquals(1,f.flow.starts.get());
        assertTrue(Arrays.stream(ChatGptOAuthRecoveryController.class.getDeclaredMethods()).filter(m->m.getName().equals("completion"))
                .allMatch(m->m.isAnnotationPresent(org.springframework.web.bind.annotation.GetMapping.class)));
    }

    /** Runs the very same @Test bodies when the workspace Gradle native runtime is unavailable. */
    public static void main(String[] args) throws Exception {
        int passed=0;
        for(var method:ChatGptOAuthRecoveryContractTest.class.getDeclaredMethods()) {
            if(!method.isAnnotationPresent(Test.class))continue;
            try { method.invoke(new ChatGptOAuthRecoveryContractTest());passed++; }
            catch(InvocationTargetException failure) {
                System.err.println(method.getName()+" FAILED "+failure.getCause().getClass().getSimpleName());
                throw new AssertionError("synthetic contract failed");
            }
        }
        System.out.println("synthetic contract bodies PASS="+passed+" FAIL=0 SKIP=0");
        System.out.println("operationsOrigin="+ChatGptOAuthRecoveryOperations.class.getProtectionDomain().getCodeSource().getLocation());
        System.out.println("controllerOrigin="+ChatGptOAuthRecoveryController.class.getProtectionDomain().getCodeSource().getLocation());
    }
}
