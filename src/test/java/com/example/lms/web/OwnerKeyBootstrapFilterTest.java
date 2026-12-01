package com.example.lms.web;

import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import java.util.Collection;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class OwnerKeyBootstrapFilterTest {

    private final OwnerKeyBootstrapFilter filter =
            new OwnerKeyBootstrapFilter(new TrustedProxyPolicy(""));

    @Test
    void marksCookieSecureBehindSameHostTlsTermination() throws Exception {
        var request = httpRequestFromPeer("127.0.0.1");
        request.addHeader("X-Forwarded-Proto", "https");
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        assertEquals(1, response.getHeaders("Set-Cookie").size(),
                "exactly one Set-Cookie header must be emitted");
        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie, "ownerKey Set-Cookie must be emitted");
        assertTrue(setCookie.contains("Secure"),
                "ownerKey cookie must carry Secure behind trusted TLS termination: " + setCookie);
        assertTrue(setCookie.contains("HttpOnly"));
        assertTrue(setCookie.contains("SameSite=Lax"));
    }

    @Test
    void marksCookieSecureForRfc7239ForwardedProto() throws Exception {
        var request = httpRequestFromPeer("::1");
        request.addHeader("Forwarded", "for=\"203.0.113.9\";proto=https");
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains("Secure"), setCookie);
    }

    @Test
    void ignoresForwardedProtoFromUntrustedPeer() throws Exception {
        var request = httpRequestFromPeer("203.0.113.9");
        request.addHeader("X-Forwarded-Proto", "https");
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertFalse(setCookie.contains("Secure"),
                "spoofed X-Forwarded-Proto from an untrusted peer must not mark the cookie: " + setCookie);
    }

    @Test
    void honorsConfiguredTrustedProxyList() throws Exception {
        var proxyAware = new OwnerKeyBootstrapFilter(new TrustedProxyPolicy("203.0.113.0/24"));
        var request = httpRequestFromPeer("203.0.113.9");
        request.addHeader("X-Forwarded-Proto", "https");
        var response = new MockHttpServletResponse();

        proxyAware.doFilter(request, response, (req, res) -> { });

        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains("Secure"), setCookie);
    }

    @Test
    void keepsCookiePlainWhenProxyDeclaresHttp() throws Exception {
        var request = httpRequestFromPeer("127.0.0.1");
        request.addHeader("X-Forwarded-Proto", "http");
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertFalse(setCookie.contains("Secure"), setCookie);
    }

    @Test
    void keepsSecureFlagOnDirectSecureRequest() throws Exception {
        var request = httpRequestFromPeer("203.0.113.9");
        request.setSecure(true);
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains("Secure"), setCookie);
    }

    @Test
    void reusesValidOwnerCookieAcrossRequests() throws Exception {
        String existing = UUID.randomUUID().toString();
        var request = httpRequestFromPeer("127.0.0.1");
        request.addHeader("X-Forwarded-Proto", "https");
        request.setCookies(new Cookie(OwnerKeyBootstrapFilter.OWNER_KEY, existing));
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        assertEquals(existing,
                request.getAttribute(OwnerKeyBootstrapFilter.OWNER_KEY_REQUEST_ATTRIBUTE));
        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains(OwnerKeyBootstrapFilter.OWNER_KEY + "=" + existing),
                "existing owner identity must be re-emitted unchanged: " + setCookie);
    }

    @Test
    void replacesMalformedOwnerCookie() throws Exception {
        var request = httpRequestFromPeer("127.0.0.1");
        request.setCookies(new Cookie(OwnerKeyBootstrapFilter.OWNER_KEY, "not-a-uuid"));
        var response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> { });

        Object assigned = request.getAttribute(OwnerKeyBootstrapFilter.OWNER_KEY_REQUEST_ATTRIBUTE);
        assertNotNull(assigned);
        assertNotNull(UUID.fromString(assigned.toString()));
        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains(OwnerKeyBootstrapFilter.OWNER_KEY + "=" + assigned),
                "renewed ownerKey must match the request attribute: " + setCookie);
    }

    @Test
    void resolverReadsSameIdentityTheFilterPersists() throws Exception {
        var request = httpRequestFromPeer("127.0.0.1");
        request.addHeader("X-Forwarded-Proto", "https");
        var response = new MockHttpServletResponse();
        var resolvedInsideChain = new AtomicReference<String>();

        filter.doFilter(request, response, (req, res) ->
                resolvedInsideChain.set(
                        new ClientOwnerKeyResolver((HttpServletRequest) req).ownerKey()));

        Object attribute = request.getAttribute(OwnerKeyBootstrapFilter.OWNER_KEY_REQUEST_ATTRIBUTE);
        assertNotNull(attribute);
        assertEquals(attribute, resolvedInsideChain.get(),
                "downstream owner resolution must equal the identity written to the cookie");
        String setCookie = ownerCookieHeader(response);
        assertNotNull(setCookie);
        assertTrue(setCookie.contains(OwnerKeyBootstrapFilter.OWNER_KEY + "=" + attribute),
                "persisted cookie must carry the same ownerKey: " + setCookie);
    }

    private static MockHttpServletRequest httpRequestFromPeer(String remoteAddr) {
        var request = new MockHttpServletRequest("GET", "/chat");
        request.setScheme("http");
        request.setSecure(false);
        request.setServerName("localhost");
        request.setServerPort(18180);
        request.setRemoteAddr(remoteAddr);
        return request;
    }

    private static String ownerCookieHeader(MockHttpServletResponse response) {
        Collection<String> headers = response.getHeaders("Set-Cookie");
        for (String header : headers) {
            if (header != null && header.startsWith(OwnerKeyBootstrapFilter.OWNER_KEY + "=")) {
                return header;
            }
        }
        return null;
    }
}
