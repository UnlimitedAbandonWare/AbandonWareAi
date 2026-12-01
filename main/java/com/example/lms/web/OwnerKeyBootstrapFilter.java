package com.example.lms.web;

import jakarta.servlet.*;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseCookie;
import org.springframework.stereotype.Component;
import java.io.IOException;
import java.time.Duration;
import java.util.UUID;




@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 1)
public class OwnerKeyBootstrapFilter implements Filter {
    private static final Logger log = LoggerFactory.getLogger(OwnerKeyBootstrapFilter.class);

    public static final String OWNER_KEY = "ownerKey";
    static final String OWNER_KEY_REQUEST_ATTRIBUTE =
            OwnerKeyBootstrapFilter.class.getName() + ".ownerKey";
    private static final int OWNER_TTL_SECONDS = 60 * 60 * 24 * 180; // 180 days
    private static final TrustedProxyPolicy LOCAL_ADMISSION_PROXY = new TrustedProxyPolicy("127.0.0.1,::1");

    private final TrustedProxyPolicy trustedProxyPolicy;

    public OwnerKeyBootstrapFilter() {
        this(new TrustedProxyPolicy(""));
    }

    @Autowired
    public OwnerKeyBootstrapFilter(TrustedProxyPolicy trustedProxyPolicy) {
        this.trustedProxyPolicy = trustedProxyPolicy == null
                ? new TrustedProxyPolicy("")
                : trustedProxyPolicy;
    }

    @Override
    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain)
            throws IOException, ServletException {
        if (!(request instanceof HttpServletRequest) || !(response instanceof HttpServletResponse)) {
            chain.doFilter(request, response);
            return;
        }
        HttpServletRequest req = (HttpServletRequest) request;
        HttpServletResponse res = (HttpServletResponse) response;

        String ownerKey = null;
        Cookie[] cookies = req.getCookies();
        if (cookies != null) {
            for (Cookie c : cookies) {
                String existing = OWNER_KEY.equals(c.getName()) ? usableOwnerKey(c.getValue()) : null;
                if (existing != null) {
                    ownerKey = existing;
                    break;
                }
            }
        }

        if (ownerKey == null) {
            ownerKey = UUID.randomUUID().toString();
            log.debug("Assigned new persistent ownerKey cookie");
        }

        req.setAttribute(OWNER_KEY_REQUEST_ATTRIBUTE, ownerKey);
        writeOwnerCookie(res, req, ownerKey);
        chain.doFilter(request, response);
    }

    private void writeOwnerCookie(HttpServletResponse res, HttpServletRequest req, String value) {
        ResponseCookie cookie = ResponseCookie.from(OWNER_KEY, value)
                .httpOnly(true)
                .secure(isHttpsRequest(req))
                .path("/")
                .maxAge(Duration.ofSeconds(OWNER_TTL_SECONDS))
                .sameSite("Lax")
                .build();
        res.addHeader(HttpHeaders.SET_COOKIE, cookie.toString());
    }

    private boolean isHttpsRequest(HttpServletRequest request) {
        if (request == null) {
            return false;
        }
        if (request.isSecure()) {
            return true;
        }
        // This filter runs before Spring's ForwardedHeaderFilter, so behind a
        // TLS-terminating reverse proxy isSecure() still reports the plain
        // connector scheme. Honor the forwarded proto only when the immediate
        // peer is the same-host Caddy listener or a configured trusted proxy,
        // matching the forwarded-IP admission model in ClientOwnerKeyResolver.
        return trustedImmediatePeer(request.getRemoteAddr())
                && "https".equalsIgnoreCase(forwardedProto(request));
    }

    private boolean trustedImmediatePeer(String remoteAddr) {
        return LOCAL_ADMISSION_PROXY.trusts(remoteAddr) || trustedProxyPolicy.trusts(remoteAddr);
    }

    private static String forwardedProto(HttpServletRequest request) {
        String proto = trimToNull(request.getHeader("X-Forwarded-Proto"));
        if (proto != null) {
            int comma = proto.indexOf(',');
            return comma >= 0 ? proto.substring(0, comma).trim() : proto;
        }
        String forwarded = request.getHeader("Forwarded");
        if (forwarded == null) {
            return null;
        }
        int comma = forwarded.indexOf(',');
        String firstElement = comma >= 0 ? forwarded.substring(0, comma) : forwarded;
        for (String pair : firstElement.split(";", -1)) {
            int equals = pair.indexOf('=');
            if (equals > 0 && "proto".equalsIgnoreCase(pair.substring(0, equals).trim())) {
                return pair.substring(equals + 1).trim().replace("\"", "");
            }
        }
        return null;
    }

    private static String trimToNull(String value) {
        if (value == null) {
            return null;
        }
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    public static String usableOwnerKey(String value) {
        if (value == null) {
            return null;
        }
        try {
            return UUID.fromString(value.trim()).toString();
        } catch (IllegalArgumentException ignored) {
            log.debug("Rejected malformed ownerKey cookie");
            return null;
        }
    }
}
