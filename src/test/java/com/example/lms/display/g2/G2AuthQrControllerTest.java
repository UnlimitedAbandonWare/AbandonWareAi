package com.example.lms.display.g2;

import com.example.lms.display.g2.G2AuthQrController.AuthUrlView;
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
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

/**
 * DRAFT (devin-g2g-authurl-261103g2g): mirrors api/ChatGptOAuthRecoveryContractTest.java:145-157
 * WebFixture — synthetic in-memory fakes only. No process, credential, or HTTP transport exists here.
 */
public class G2AuthQrControllerTest {
    static final Duration TTL = Duration.ofMinutes(5);
    static final class TestClock extends Clock {
        Instant now = Instant.parse("2026-11-03T00:00:00Z");
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return this; }
        public Instant instant() { return now; }
    }
    static final class FakeHandle implements Handle {
        Progress progress = new Progress(Phase.WAITING_FOR_USER, Reason.NONE);
        public Progress poll() { return progress; }
        public boolean cancel() { return true; }
    }
    static final class FakeFlow implements ExistingLoginFlow {
        final AtomicInteger starts = new AtomicInteger();
        FakeHandle handle = new FakeHandle();
        public boolean canManage(Caller caller) { return true; }
        public Handle start(Caller caller, String id) { starts.incrementAndGet(); return handle; }
    }
    static final class Fixture {
        final FakeFlow flow = new FakeFlow(); final TestClock clock = new TestClock();
        final MockHttpServletRequest request = new MockHttpServletRequest();
        final Authentication auth = UsernamePasswordAuthenticationToken.authenticated("fixture-actor","unused",
                List.of(new SimpleGrantedAuthority("ROLE_USER")));
        final G2AuthQrController controller;
        Fixture(String base,String surface,String target) {
            request.setScheme("http");request.setServerName("127.0.0.1");request.setServerPort(18180);
            request.setRemoteAddr("127.0.0.1");
            request.setCookies(new Cookie("ownerKey","12345678-1234-4234-8234-123456789abc"));
            request.addHeader("Origin","http://127.0.0.1:18180");
            request.setAttribute(CsrfToken.class.getName(),new DefaultCsrfToken("X-CSRF-TOKEN","_csrf","synthetic-csrf"));
            request.addHeader("X-CSRF-TOKEN","synthetic-csrf");
            controller = new G2AuthQrController(new ClientOwnerKeyResolver(request),
                    new ChatGptOAuthRecoveryOperations(clock,TTL,flow),clock,base,surface,target);
        }
        Fixture() { this(null,null,null); }
    }

    @Test void readReturnsCardContractAndNeverStartsAnOperation() {
        var f = new Fixture();
        var res = f.controller.read(f.request,f.auth);
        assertEquals(200,res.getStatusCode().value());assertEquals("no-store",res.getHeaders().getCacheControl());
        AuthUrlView v = res.getBody();
        assertEquals("awx.g2.auth-url.v1",v.schemaVersion());
        assertEquals("NO_OPERATION",v.phase());assertNull(v.operationId());assertNull(v.operationUrl());
        assertEquals("https://abandonwareai.kro.kr/chat",v.surfaceUrl());
        assertEquals("https://abandonwareai.kro.kr/chat",v.qrUrl()); // no op -> surface fallback
        assertEquals(0,f.flow.starts.get());
    }
    @Test void startReturnsRecoveryOperationUrlForTheQrCard() {
        var f = new Fixture();
        var res = f.controller.start(f.request,f.auth,Map.of());
        assertEquals(202,res.getStatusCode().value());
        AuthUrlView v = res.getBody();
        assertNotNull(v.operationId());assertEquals("WAITING_FOR_USER",v.phase());
        String expected = "https://abandonwareai.kro.kr/api/chatgpt-oauth/recovery/operations/"+v.operationId();
        assertEquals(expected,v.operationUrl());assertEquals(expected,v.qrUrl());
        assertNotNull(v.expiresAt());assertNotNull(v.expiresInSec());assertTrue(v.expiresInSec()>0&&v.expiresInSec()<=300);
        assertEquals(1,f.flow.starts.get());
    }
    @Test void statusReturnsTheSameOperationUrl() {
        var f = new Fixture();
        var started = f.controller.start(f.request,f.auth,Map.of()).getBody();
        var v = f.controller.status(started.operationId(),f.request,f.auth).getBody();
        assertEquals(started.operationUrl(),v.operationUrl());assertEquals(started.qrUrl(),v.qrUrl());
    }
    @Test void qrTargetSurfacePrefersTheHumanLoginSurface() {
        var f = new Fixture("https://abandonwareai.kro.kr","/chat","surface");
        var v = f.controller.start(f.request,f.auth,Map.of()).getBody();
        assertEquals("https://abandonwareai.kro.kr/chat",v.qrUrl());
        assertTrue(v.operationUrl().endsWith("/api/chatgpt-oauth/recovery/operations/"+v.operationId()));
    }
    @Test void unauthenticatedAndAnonymousCallersGetNoUrlOrOperation() {
        var f = new Fixture();
        assertEquals(401,assertThrows(Rejected.class,()->f.controller.read(f.request,null)).status());
        var anon = new AnonymousAuthenticationToken("fixture","anonymousUser",List.of(new SimpleGrantedAuthority("ROLE_ANONYMOUS")));
        assertEquals(401,assertThrows(Rejected.class,()->f.controller.read(f.request,anon)).status());
        assertEquals(401,assertThrows(Rejected.class,()->f.controller.start(f.request,null,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void canonicalOwnerCookieIsRequiredAndPublicHeadersAreNotAuthority() {
        var f = new Fixture(); f.request.setCookies();
        f.request.addHeader("X-Owner-Key","12345678-1234-4234-8234-123456789abc");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.read(f.request,f.auth)).status());
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        assertEquals(0,f.flow.starts.get());
    }
    @Test void mutationKeepsTheExistingCsrfAndOriginContract() {
        var f = new Fixture(); f.request.removeHeader("X-CSRF-TOKEN");
        assertEquals(403,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        var g = new Fixture(); g.request.removeHeader("Origin");g.request.addHeader("Origin","https://unrelated.example");
        assertEquals(403,assertThrows(Rejected.class,()->g.controller.start(g.request,g.auth,Map.of())).status());
        var h = new Fixture();
        assertEquals(400,assertThrows(Rejected.class,()->h.controller.start(h.request,h.auth,Map.of("redirectUri","synthetic"))).status());
        assertEquals(0,f.flow.starts.get()+g.flow.starts.get()+h.flow.starts.get());
    }
    @Test void phoneAndProxyCallersReadButCannotStartLikeTheSiblingEndpoint() {
        var f = new Fixture();
        f.request.setScheme("https");f.request.setServerName("abandonwareai.kro.kr");f.request.setServerPort(443);
        f.request.removeHeader("Origin");f.request.addHeader("Origin","https://abandonwareai.kro.kr");
        assertEquals(409,assertThrows(Rejected.class,()->f.controller.start(f.request,f.auth,Map.of())).status());
        var v = f.controller.read(f.request,f.auth).getBody(); // read is allowed; no operation created
        assertEquals("https://abandonwareai.kro.kr/chat",v.qrUrl());
        var proxied = new Fixture(); proxied.request.addHeader("X-Forwarded-Host","abandonwareai.kro.kr");
        assertEquals(409,assertThrows(Rejected.class,()->proxied.controller.start(proxied.request,proxied.auth,Map.of())).status());
    }
    @Test void configuredBaseIsSanitizedAndRequestHostIsNeverTrusted() {
        var lan = new Fixture("http://182.228.190.57:18180","/chat",null);
        var v = lan.controller.read(lan.request,lan.auth).getBody();
        assertTrue(v.qrUrl().startsWith("http://182.228.190.57:18180"));
        var bad = new Fixture("ftp://evil.example/x?y=1","javascript:alert(1)",null);
        var bv = bad.controller.read(bad.request,bad.auth).getBody();
        assertTrue(bv.qrUrl().startsWith("https://abandonwareai.kro.kr"));assertEquals("/chat",bv.surfaceUrl().substring(bv.surfaceUrl().lastIndexOf('/')));
    }
    @Test void responsesCarryNoSecretsOrCallerMaterial() throws Exception {
        var f = new Fixture();
        var v = f.controller.start(f.request,f.auth,Map.of()).getBody();
        String json = new ObjectMapper().writeValueAsString(v);
        for(String forbidden : List.of("access_token","refresh_token","authorizeUrl","authorize_url",
                "codeVerifier","code_verifier","clientId","client_id",".secrets","ownerHash","actorHash","synthetic-csrf"))
            assertFalse(json.contains(forbidden),forbidden);
    }

    /** Same runner style as ChatGptOAuthRecoveryContractTest.main — Gradle unavailable fallback. */
    public static void main(String[] args) throws Exception {
        int passed=0;
        for(var method:G2AuthQrControllerTest.class.getDeclaredMethods()) {
            if(!method.isAnnotationPresent(Test.class))continue;
            try { method.invoke(new G2AuthQrControllerTest());passed++; }
            catch(InvocationTargetException failure) {
                System.err.println(method.getName()+" FAILED "+failure.getCause().getClass().getSimpleName());
                throw new AssertionError("synthetic contract failed");
            }
        }
        System.out.println("synthetic contract bodies PASS="+passed+" FAIL=0 SKIP=0");
    }
}
