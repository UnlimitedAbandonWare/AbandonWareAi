package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import jakarta.servlet.http.Cookie;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.*;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;
import static org.junit.jupiter.api.Assertions.*;

class NovaGuestIdentityTest {
    static GuestDemoIdentity enabled(Time time) {
        // These tests own signed identity/count semantics; money refusal/ledger has a separate real test.
        var budgets=org.mockito.Mockito.spy(new PublicRequestBudgetGuard());
        org.mockito.Mockito.doNothing().when(budgets).validateGuestMoney(org.mockito.ArgumentMatchers.anyString());
        var ids = new GuestDemoIdentity(budgets, time);
        ReflectionTestUtils.setField(ids, "enabled", true); return ids;
    }
    static class Time extends Clock {
        long now = 1_700_000_000_000L;
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId z) { return this; }
        public Instant instant() { return Instant.ofEpochMilli(now); }
    }
    @Test void demoIsOffByDefaultWithoutExplicitConfiguration() {
        var ids = new GuestDemoIdentity(new PublicRequestBudgetGuard(), new Time());
        assertFalse(ids.enabled());
        assertEquals(404, assertThrows(ResponseStatusException.class, ids::issue).getStatusCode().value());
    }
    @Test void signedGuestsAreDistinctFromEachOtherAndAuthenticatedOwner() {
        var ids = enabled(new Time());
        var a = ids.issue(); var b = ids.issue();
        assertTrue(a.owner().startsWith("guest:")); assertNotEquals(a.owner(), b.owner());
        assertNotEquals(a.owner(), NovaFocusHistoryService.digest("user:admin"));
        assertSame(a, ids.resolve(ids.signedToken(a))); assertNotEquals(a.assistId, b.assistId);
    }
    @Test void guestCookieIsHttpOnlySameSiteStrictSecureAndBoundedToTwoHours() {
        var ids = enabled(new Time());
        String cookie = ids.cookie(ids.issue(), true);
        for (String attribute : List.of("HttpOnly", "Secure", "SameSite=Strict", "Max-Age=7200", "Path=/"))
            assertTrue(cookie.contains(attribute), attribute);
    }
    @Test void tamperedExpiredAndOtherProcessSignaturesNeverResolve() {
        var time = new Time(); var ids = enabled(time);
        var a = ids.issue(); String token = ids.signedToken(a);
        assertThrows(ResponseStatusException.class, () -> ids.resolve(token.substring(0, token.length()-1) + (token.endsWith("0") ? "1" : "0")));
        var other = enabled(time);
        assertThrows(ResponseStatusException.class, () -> other.resolve(token));
        time.now += GuestDemoIdentity.TTL_MS;
        assertEquals(401, assertThrows(ResponseStatusException.class, () -> ids.resolve(token)).getStatusCode().value());
        assertNotEquals(a.owner(), ids.issue().owner());
    }
    @Test void concurrentAdmissionCapsFiveAndExpiryFreesAllSlots() throws Exception {
        var time = new Time(); var ids = enabled(time);
        var accepted = new AtomicInteger(); var executor = Executors.newFixedThreadPool(10);
        try {
            var tasks = new ArrayList<Callable<Void>>();
            for (int i=0; i<10; i++) tasks.add(() -> { try { ids.issue(); accepted.incrementAndGet(); }
                catch (ResponseStatusException e) { assertEquals("guest_capacity", e.getReason()); assertEquals(429, e.getStatusCode().value()); } return null; });
            for (var result : executor.invokeAll(tasks)) result.get();
            assertEquals(5, accepted.get()); time.now += GuestDemoIdentity.TTL_MS; assertNotNull(ids.issue());
        } finally { executor.shutdownNow(); }
    }
    @Test void tenQuestionsAllowedDuplicateDoesNotSpendAndEleventhIs429GuestQuota() {
        var ids = enabled(new Time()); var a = ids.issue(); var b = ids.issue();
        for (int i=0; i<10; i++) assertTrue(ids.question(a, "q-"+i, "question"));
        assertFalse(ids.question(a, "q-0", "question")); assertEquals(10, ids.used(a));
        var error = assertThrows(ResponseStatusException.class, () -> ids.question(a, "q-10", "question"));
        assertEquals(429, error.getStatusCode().value()); assertEquals("guest_quota", error.getReason());
        assertTrue(ids.question(b, "q-0", "question")); assertEquals(1, ids.used(b));
    }
    @Test void concurrentQuestionsCannotExceedTenReservations() throws Exception {
        var ids = enabled(new Time()); var a = ids.issue();
        var executor = Executors.newFixedThreadPool(12); var accepted = new AtomicInteger();
        try {
            var tasks = new ArrayList<Callable<Void>>();
            for (int i=0; i<20; i++) { final int index=i; tasks.add(() -> { try { ids.question(a,"request-"+index,"question"); accepted.incrementAndGet(); }
                catch (ResponseStatusException e) { assertEquals("guest_quota",e.getReason()); } return null; }); }
            for (var result : executor.invokeAll(tasks)) result.get(); assertEquals(10, accepted.get());
        } finally { executor.shutdownNow(); }
    }
    @Test void sameRequestIdWithDifferentQuestionIsConflictWithoutNewReservation() {
        var ids=enabled(new Time());var a=ids.issue();
        assertTrue(ids.question(a,"same-request","first"));
        var error=assertThrows(ResponseStatusException.class,()->ids.question(a,"same-request","different"));
        assertEquals(409,error.getStatusCode().value());assertEquals("guest_request_conflict",error.getReason());
        assertEquals(1,ids.used(a));
    }
    @Test void guestCannotReachAdminHistoryMemoryPhotoOrProducerEvenWithAuthenticatedSession() throws Exception {
        var ids = enabled(new Time()); var a = ids.issue();
        for (String path : List.of("/admin", "/api/admin/graph", "/api/chat/sync", "/api/chat/conversations/export",
                "/api/assist/display/focus/memory/read", "/api/assist/display/focus/snapshot/result", "/api/assist/display/phone-test",
                "/admin;fake", "/%61dmin", "/demo/nova/../admin")) {
            var request = new MockHttpServletRequest("POST", path); request.setCookies(new Cookie(GuestDemoIdentity.COOKIE_NAME, ids.signedToken(a)));
            request.setUserPrincipal(() -> "admin"); var response = new MockHttpServletResponse();
            new GuestDemoFilter(ids).doFilter(request,response,(r,s) -> fail("guest reached " + path));
            assertEquals(403,response.getStatus(),path); assertTrue(response.getContentAsString().contains("guest_forbidden"));
        }
    }
    @Test void unsafeDemoRequestsRequirePerGuestCsrfAndCannotUseAnotherGuestToken() throws Exception {
        var ids = enabled(new Time()); var a = ids.issue(); var b = ids.issue();
        for (String csrf : List.of("", b.csrf, a.csrf)) {
            var request = new MockHttpServletRequest("POST","/demo/nova/question");
            request.setCookies(new Cookie(GuestDemoIdentity.COOKIE_NAME,ids.signedToken(a))); request.addHeader(GuestDemoIdentity.CSRF_HEADER,csrf);
            var response = new MockHttpServletResponse(); new GuestDemoFilter(ids).doFilter(request,response,(r,s) -> ((jakarta.servlet.http.HttpServletResponse)s).setStatus(202));
            assertEquals(csrf.equals(a.csrf)?202:403,response.getStatus());
        }
    }
    @Test void disabledFlag404sEveryDemoRouteIncludingStaticFilesAndIdentityIssuance() throws Exception {
        var ids = enabled(new Time()); ReflectionTestUtils.setField(ids,"enabled",false);
        assertEquals(404,assertThrows(ResponseStatusException.class,ids::issue).getStatusCode().value());
        for (String path : List.of("/demo/nova","/demo/nova/config","/demo/nova/question","/demo/nova/index.html","/demo/nova/app.js","/demo/nova/banner.js")) {
            var response = new MockHttpServletResponse(); new GuestDemoFilter(ids).doFilter(new MockHttpServletRequest("GET",path),response,(r,s)->fail(path));
            assertEquals(404,response.getStatus(),path);
        }
    }
    @Test void requestsWithoutGuestCookiePreserveExistingAdminPolicy() throws Exception {
        var ids = enabled(new Time()); var response = new MockHttpServletResponse();
        new GuestDemoFilter(ids).doFilter(new MockHttpServletRequest("GET","/admin"),response,(r,s)->((jakarta.servlet.http.HttpServletResponse)s).setStatus(202));
        assertEquals(202,response.getStatus());
    }
    @Test void deletedCookieOnGuestIngressRegistersNewGuestAndNeverInheritsNormalOwner() throws Exception {
        var ids=enabled(new Time());var old=ids.issue();for(int i=0;i<10;i++)ids.question(old,"old-"+i,"synthetic");
        var request=new MockHttpServletRequest("GET","/demo/nova/state");request.setCookies(new Cookie("ownerKey","synthetic-owner"));request.setUserPrincipal(()->"synthetic-admin");
        var response=new MockHttpServletResponse();
        new GuestDemoFilter(ids).doFilter(request,response,(r,s)->{
            var selected=assertInstanceOf(GuestDemoIdentity.Session.class,r.getAttribute(GuestDemoIdentity.class.getName()+".session"));
            assertNotEquals(old.owner(),selected.owner());assertTrue(selected.owner().startsWith("guest:"));assertEquals(0,ids.used(selected));
        });
        assertNotNull(response.getHeader("Set-Cookie"));assertEquals(10,ids.used(old));
    }
    @Test void revocationAndDuplicateCookieCannotAuthorizeGuest() {
        var ids = enabled(new Time()); var a = ids.issue();
        var request = new MockHttpServletRequest(); request.setCookies(new Cookie(GuestDemoIdentity.COOKIE_NAME,ids.signedToken(a)),new Cookie(GuestDemoIdentity.COOKIE_NAME,ids.signedToken(a)));
        assertThrows(ResponseStatusException.class,()->ids.require(request)); ids.revoke(a);
        assertThrows(ResponseStatusException.class,()->ids.resolve(ids.signedToken(a)));
    }
}
