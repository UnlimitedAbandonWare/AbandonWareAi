package com.example.lms.api.even;

import jakarta.servlet.DispatcherType;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.net.URI;
import java.util.Enumeration;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import org.apache.catalina.Engine;
import org.apache.catalina.connector.Request;
import org.apache.catalina.connector.Response;
import org.apache.catalina.valves.ValveBase;
import org.springframework.security.web.util.matcher.IpAddressMatcher;

/**
 * Optional G2-only transport evidence for the fixed, single-hop Caddy boundary.
 * NOT an authenticator, PC-owner proof, client-IP identity, or bearer validator.
 * Requires independently verified edge header replacement and trusted localhost.
 * Same-host callers that reproduce Caddy's peer/headers are indistinguishable.
 * No component annotation: registration and feature activation are explicit.
 */
public final class G2TomcatProxyTransport extends ValveBase implements G2LocalOwnerTokenController.TrustedTransport {
    private static final String ROOT = "/api/public/g2/owner-token";
    private static final String ANSWER_LENGTH = ROOT + "/answer-length";
    private static final String ATTR = G2TomcatProxyTransport.class.getName() + ".provenance";
    private static final Set<String> FORWARDED_FIELDS = Set.of("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host");
    private static final List<IpAddressMatcher> PRIVATE_PEERS = List.of(
            "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
            "100.64.0.0/10", "::1", "fc00::/7").stream().map(IpAddressMatcher::new).toList();
    private final boolean selected;
    private final String host;
    private final java.util.function.IntSupplier backendPort;

    /** Only this Valve can construct evidence, tied to its instance and Tomcat request ID. */
    private static final class Evidence {
        final G2TomcatProxyTransport issuer;
        final String requestId, method, uri;
        Evidence(G2TomcatProxyTransport issuer, Request request) {
            this.issuer = issuer;
            requestId = request.getRequestId(); method = request.getMethod(); uri = request.getRequestURI();
        }
        @Override public String toString() { return "G2TransportEvidence[redacted]"; }
    }

    public G2TomcatProxyTransport(G2LocalOwnerTokenController.Options options, int backendPort) {
        this(options,()->backendPort);
        if(backendPort<1||backendPort>65535)throw new IllegalArgumentException("Invalid fixed G2 proxy boundary");
    }

    /** Uses the actual connector port after startup, including server.port=0 test instances. */
    public G2TomcatProxyTransport(G2LocalOwnerTokenController.Options options, java.util.function.IntSupplier backendPort) {
        super(true);
        Objects.requireNonNull(options);
        URI origin = URI.create(options.serviceOrigin());
        if ((origin.getPort() != -1 && origin.getPort() != 443)) {
            throw new IllegalArgumentException("Invalid fixed G2 proxy boundary");
        }
        selected = options.enabled(); host = origin.getHost(); this.backendPort = Objects.requireNonNull(backendPort);
    }

    boolean activationSelected() { return selected; }

    @Override public void invoke(Request request, Response response) throws IOException, ServletException {
        // Never reject or rewrite the application's other routes at this Valve.
        request.removeAttribute(ATTR);
        try {
            String clientHop = single(request, "X-Forwarded-For");
            String path = request.getRequestURI();
            boolean customAgent = EvenCustomAgentV25.MODELS.equals(path) || EvenCustomAgentV25.COMPLETIONS.equals(path);
            if (selected && firstEngineValve() && eligibleTarget(request)
                    && "127.0.0.1".equals(request.getPeerAddr())
                    && request.getLocalPort() > 0 && request.getLocalPort() == backendPort.getAsInt()
                    && "https".equals(single(request, "X-Forwarded-Proto"))
                    && expectedHost(single(request, "Host"))
                    && expectedHost(single(request, "X-Forwarded-Host"))
                    && oneClientHop(clientHop) && (!customAgent || privateClientHop(clientHop))
                    && noUnknownForwarding(request)
                    && request.getRequestId() != null && !request.getRequestId().isBlank()) {
                request.setAttribute(ATTR, new Evidence(this, request));
            }
        } catch (RuntimeException unavailable) {
            // Missing/malformed provenance remains DENY. Never log request material.
            request.removeAttribute(ATTR);
        }
        getNext().invoke(request, response);
    }

    @Override public boolean trustedHttps(HttpServletRequest request) {
        if (!selected || request == null) return false;
        try {
            Object value = request.getAttribute(ATTR);
            return value instanceof Evidence e && e.issuer == this && eligibleTarget(request)
                    && e.requestId.equals(request.getRequestId())
                    && e.method.equals(request.getMethod()) && e.uri.equals(request.getRequestURI());
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    private boolean firstEngineValve() {
        return getContainer() instanceof Engine engine && engine.getPipeline().getFirst() == this;
    }

    private boolean expectedHost(String authority) {
        return authority != null && (host.equalsIgnoreCase(authority) || (host + ":443").equalsIgnoreCase(authority));
    }

    private static boolean eligibleTarget(HttpServletRequest request) {
        if (request.getDispatcherType() != DispatcherType.REQUEST || !"".equals(request.getContextPath())
                || request.getQueryString() != null) return false;
        String method = request.getMethod(), path = request.getRequestURI();
        if ("GET".equals(method)) {
            if (EvenCustomAgentV25.MODELS.equals(path)) return EvenCustomAgentV25.enabled();
            return ANSWER_LENGTH.equals(path) || (ROOT + "/status").equals(path)
                    || (path != null && path.matches(ROOT + "/challenges/by-code/[A-Z0-9]{8,32}"));
        }
        if (!"POST".equals(method)) return false;
        if (ANSWER_LENGTH.equals(path)) return true;
        if (Set.of(ROOT + "/challenges", ROOT + "/approvals", ROOT + "/issue", ROOT + "/owner-session/issue", ROOT + "/revoke").contains(path)) return true;
        boolean customAgent = EvenCustomAgentV25.COMPLETIONS.equals(path) && EvenCustomAgentV25.enabled();
        if (!G2OwnerTokenIngress.PATH.equals(path) && !customAgent) return false;
        // Classification only. Actual token verification/admission remains mandatory downstream.
        String authorization = single(request, "Authorization");
        return authorization != null && authorization.matches(
                customAgent ? "(?i:Bearer) awxe_[A-Za-z0-9_-]{43}" : "Bearer awxe_[A-Za-z0-9_-]{1,256}");
    }

    private static String single(HttpServletRequest request, String name) {
        Enumeration<String> values = request.getHeaders(name);
        if (values == null || !values.hasMoreElements()) return null;
        String value = values.nextElement();
        return values.hasMoreElements() ? null : value;
    }

    private static boolean oneClientHop(String value) {
        // This is a bounded one-hop shape check, NOT a client identity or IP allowlist.
        return value != null && !value.isBlank() && value.length() <= 64
                && value.indexOf(',') < 0 && value.chars().noneMatch(c -> Character.isWhitespace(c) || Character.isISOControl(c));
    }

    /** Called only after the fixed proxy boundary verifies a single forwarded hop. */
    private static boolean privateClientHop(String value) {
        if (!(value.matches("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}")
                || (value.contains(":") && value.matches("[0-9a-fA-F:]{2,39}")))) return false;
        return PRIVATE_PEERS.stream().anyMatch(peer -> peer.matches(value));
    }

    private static boolean noUnknownForwarding(HttpServletRequest request) {
        Enumeration<String> names = request.getHeaderNames();
        if (names == null) return false;
        while (names.hasMoreElements()) {
            String name = names.nextElement().toLowerCase(Locale.ROOT);
            if (name.equals("forwarded") || (name.startsWith("x-forwarded-") && !FORWARDED_FIELDS.contains(name))) return false;
        }
        return true;
    }
}
