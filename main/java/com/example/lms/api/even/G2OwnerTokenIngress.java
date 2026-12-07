package com.example.lms.api.even;

import com.example.lms.web.ClientOwnerKeyResolver;
import com.example.lms.web.OwnerKeyBootstrapFilter;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.core.Ordered;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/**
 * One explicitly constructed early/late ingress pair. No component or bean
 * registration, login authority, response completion, or transport implementation.
 * The issuer and this pair must share the SAME authoritative token-state object.
 */
public final class G2OwnerTokenIngress {
    public static final String PATH = "/api/chat/sync";
    public static final int EARLY_ORDER = Ordered.HIGHEST_PRECEDENCE;
    public static final int LATE_ORDER = Ordered.LOWEST_PRECEDENCE - 101;
    private static final String PROVENANCE = G2OwnerTokenIngress.class.getName() + ".verified";
    private static final Pattern HEADER = Pattern.compile("(?i:Bearer) (awxe_[A-Za-z0-9_-]{43})");

    private final G2LocalOwnerTokenState state;
    private final G2LocalOwnerTokenController.Options options;
    private final G2LocalOwnerTokenController.TrustedTransport transport;
    private final ClientOwnerKeyResolver owners;
    private final Filter early = this::early;
    private final Filter late = this::late;

    /** Safe unconnected transport default. */
    public G2OwnerTokenIngress(G2LocalOwnerTokenState state,
            G2LocalOwnerTokenController.Options options, ClientOwnerKeyResolver owners) {
        this(state, options, request -> false, owners);
    }

    public G2OwnerTokenIngress(G2LocalOwnerTokenState state,
            G2LocalOwnerTokenController.Options options,
            G2LocalOwnerTokenController.TrustedTransport transport,
            ClientOwnerKeyResolver owners) {
        this.state = Objects.requireNonNull(state);
        this.options = Objects.requireNonNull(options);
        this.transport = Objects.requireNonNull(transport);
        this.owners = Objects.requireNonNull(owners);
    }

    public Filter earlyFilter() { return early; }
    public Filter lateFilter() { return late; }

    /** Returns identity only from the active, admitted private proof on its original scoped wrapper. */
    public static String verifiedCredentialId(HttpServletRequest request) {
        Proof proof = admittedProof(request);
        return proof == null ? null : proof.verified.credentialId();
    }

    public static boolean verifiedCustomAgent(HttpServletRequest request) {
        Proof proof = admittedProof(request);
        return proof != null && proof.scoped.customAgent;
    }

    public static long customAgentDeadlineNanos(HttpServletRequest request) {
        Proof proof = admittedProof(request);
        return proof == null ? 0L : proof.scoped.customAgentDeadlineNanos;
    }

    private static Proof admittedProof(HttpServletRequest request) {
        if (request == null || !(request.getAttribute(PROVENANCE) instanceof Proof proof)
                || !proof.active || !proof.admissionAttempted.get()
                || !wraps(request, proof.scoped) || proof.scoped.getAttribute(PROVENANCE) != proof) return null;
        return proof;
    }

    private void early(ServletRequest incoming, ServletResponse outgoing, FilterChain chain)
            throws IOException, ServletException {
        if (!(incoming instanceof HttpServletRequest request)
                || !(outgoing instanceof HttpServletResponse response)) {
            chain.doFilter(incoming, outgoing);
            return;
        }
        ScopedRequest scoped;
        try {
            String token = tokenOrNull(request);
            String path = request.getRequestURI();
            boolean models = EvenCustomAgentV25.MODELS.equals(path);
            boolean customAgent = EvenCustomAgentV25.COMPLETIONS.equals(path);
            if (models || customAgent) {
                requireCustomAgent(request, token, models);
                if (models) {
                    state.verify(token, "POST", PATH);
                    response.setContentType("application/json");
                    response.setHeader("Cache-Control", "private, no-store");
                    response.getWriter().write("{\"object\":\"list\",\"data\":[{\"id\":\""
                            + EvenCustomAgentV25.MODEL + "\",\"object\":\"model\"}]}");
                    return;
                }
            }
            if (token == null) {
                scoped = null;
            } else {
                if (!customAgent) {
                    requireScope(request, "POST", PATH);
                    requireEnabledAndTransport(request);
                }
                if (request.getAttribute(PROVENANCE) != null)
                    throw denied(403, "INGRESS_PROVENANCE_INVALID");
                var verified = state.verify(token, "POST", PATH);
                String owner = OwnerKeyBootstrapFilter.usableOwnerKey(verified.owner());
                if (owner == null || !owner.equals(verified.owner()))
                    throw denied(503, "OWNER_NAMESPACE_INVALID");
                scoped = new ScopedRequest(request, verified, fingerprint(token), customAgent);
            }
        } catch (Denied failure) {
            reject(response, failure.status, failure.code, 0);
            return;
        } catch (G2LocalOwnerTokenState.Failure failure) {
            reject(response, failure.httpStatus(), failure.error().name(), failure.retryAfterSeconds());
            return;
        } catch (RuntimeException unavailable) {
            reject(response, 503, "INGRESS_UNAVAILABLE", 0);
            return;
        }
        if (scoped == null) {
            chain.doFilter(incoming, outgoing);
            return;
        }
        // Downstream failures, including state failures thrown downstream, are
        // deliberately outside the validation catches and propagate unchanged.
        try {
            if (scoped.customAgent) {
                response.setContentType("application/json");
                response.setHeader("Cache-Control", "private, no-store");
            }
            chain.doFilter(scoped, new OwnerCookieResponse(response));
        } finally {
            scoped.close();
        }
    }

    private void late(ServletRequest incoming, ServletResponse outgoing, FilterChain chain)
            throws IOException, ServletException {
        if (!(incoming instanceof HttpServletRequest request)
                || !(outgoing instanceof HttpServletResponse response)) {
            chain.doFilter(incoming, outgoing);
            return;
        }
        try {
            String token = tokenOrNull(request);
            Object value = request.getAttribute(PROVENANCE);
            if (token != null || value != null) {
                if (token == null) throw denied(401, "TOKEN_CHANGED");
                if (!(value instanceof Proof proof) || proof.issuer != this
                        || !proof.active || !wraps(request, proof.scoped))
                    throw denied(403, "INGRESS_PROVENANCE_REQUIRED");
                requireScope(request, "POST", PATH);
                if (proof.scoped.customAgent) {
                    requireCustomAgent(proof.scoped.wire, token, false);
                } else {
                    requireEnabledAndTransport(request);
                }
                if (!sameFingerprint(token, proof.fingerprint))
                    throw denied(401, "TOKEN_CHANGED");
                if (proof.admissionAttempted.get())
                    throw denied(409, "INGRESS_ALREADY_ADMITTED");

                var attributes = RequestContextHolder.getRequestAttributes();
                if (!(attributes instanceof ServletRequestAttributes servlet))
                    throw denied(503, "REQUEST_CONTEXT_REQUIRED");
                HttpServletRequest bound = servlet.getRequest();
                if (!wraps(bound, proof.scoped) || bound.getAttribute(PROVENANCE) != proof)
                    throw denied(503, "REQUEST_CONTEXT_MISMATCH");

                Authentication auth = SecurityContextHolder.getContext().getAuthentication();
                if (realUser(auth)) throw denied(403, "OWNER_PRINCIPAL_CONFLICT");

                // Hide ONLY our synthetic owner cookie during this read. This
                // prevents the resolver's cookie fallback from certifying a
                // missing bootstrap. Never name or write bootstrap's attribute.
                String authoritativeOwner;
                proof.scoped.ownerProbe = true;
                try {
                    authoritativeOwner = owners.ownerKey();
                } finally {
                    proof.scoped.ownerProbe = false;
                }
                if (!proof.verified.owner().equals(authoritativeOwner))
                    throw denied(503, "OWNER_RESOLUTION_UNAVAILABLE");
                if (!proof.admissionAttempted.compareAndSet(false, true))
                    throw denied(409, "INGRESS_ALREADY_ADMITTED");

                // Revalidates active/global identity, revocation and expiry under
                // the state's lock, then charges exactly one token request.
                var admitted = state.admit(token, "POST", PATH);
                if (!proof.verified.equals(admitted.credential()))
                    throw denied(503, "CREDENTIAL_STATE_MISMATCH");
            }
        } catch (Denied failure) {
            reject(response, failure.status, failure.code, 0);
            return;
        } catch (G2LocalOwnerTokenState.Failure failure) {
            reject(response, failure.httpStatus(), failure.error().name(), failure.retryAfterSeconds());
            return;
        } catch (RuntimeException unavailable) {
            reject(response, 503, "INGRESS_UNAVAILABLE", 0);
            return;
        }
        // Retain every intervening request/body/security wrapper.
        chain.doFilter(incoming, outgoing);
    }

    private void requireEnabledAndTransport(HttpServletRequest request) {
        if (!options.enabled()) throw denied(503, "DISABLED");
        if (!transport.trustedHttps(request)) throw denied(403, "TRANSPORT_DENIED");
    }

    private void requireCustomAgent(HttpServletRequest request, String token, boolean models) {
        if (!EvenCustomAgentV25.enabled()) throw denied(404, "CUSTOM_AGENT_DISABLED");
        requireScope(request, models ? "GET" : "POST",
                models ? EvenCustomAgentV25.MODELS : EvenCustomAgentV25.COMPLETIONS);
        if (token == null) throw denied(401, "INVALID_TOKEN");
        // Even sends a connection bearer only. Browser sessions and the shared
        // chat replay-key namespace must never provide authority on the alias.
        if (request.getHeader("Cookie") != null || request.getRequestedSessionId() != null)
            throw denied(403, "OWNER_PRINCIPAL_CONFLICT");
        if (request.getHeader("Idempotency-Key") != null)
            throw denied(400, "CUSTOM_AGENT_IDEMPOTENCY_KEY_UNSUPPORTED");
        Enumeration<String> agents = request.getHeaders("X-OpenClaw-Agent-Id");
        if (agents != null && agents.hasMoreElements()) {
            if (!"main".equals(agents.nextElement()) || agents.hasMoreElements())
                throw denied(400, "CUSTOM_AGENT_ROUTE_UNSUPPORTED");
        }
        requireEnabledAndTransport(request);
    }

    private static void requireScope(HttpServletRequest request, String method, String path) {
        String servlet = request.getServletPath();
        if (!method.equals(request.getMethod()) || !path.equals(request.getRequestURI())
                || !"".equals(request.getContextPath())
                || !("".equals(servlet) || path.equals(servlet))
                || request.getPathInfo() != null
                || request.getDispatcherType() != DispatcherType.REQUEST
                || request.isAsyncStarted())
            throw denied(403, "SCOPE_DENIED");
        if (request.getQueryString() != null) throw denied(400, "QUERY_DENIED");
    }

    /** Null means an entirely non-reserved legacy request, including legacy duplicates. */
    private static String tokenOrNull(HttpServletRequest request) {
        Enumeration<String> headers = request.getHeaders("Authorization");
        String selected = null;
        int count = 0;
        while (headers != null && headers.hasMoreElements()) {
            String value = headers.nextElement();
            count++;
            if (value != null && value.toLowerCase(Locale.ROOT).contains("awxe_")) selected = value;
        }
        if (selected == null) return null;
        if (count != 1) throw denied(400, "AMBIGUOUS_AUTHORIZATION");
        Matcher match = HEADER.matcher(selected);
        if (!match.matches()) throw denied(401, "INVALID_TOKEN");
        String token = match.group(1);
        byte[] bytes = null;
        try {
            bytes = Base64.getUrlDecoder().decode(token.substring(5));
            if (bytes.length != 32 || !token.substring(5).equals(
                    Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)))
                throw denied(401, "INVALID_TOKEN");
            return token;
        } catch (IllegalArgumentException malformed) {
            throw denied(401, "INVALID_TOKEN");
        } finally {
            if (bytes != null) Arrays.fill(bytes, (byte) 0);
        }
    }

    private static boolean realUser(Authentication auth) {
        return auth != null && auth.isAuthenticated()
                && !(auth instanceof AnonymousAuthenticationToken)
                && !"proto-open".equals(auth.getName()) && !"admin-token".equals(auth.getName());
    }

    private static boolean wraps(ServletRequest request, ServletRequest target) {
        ServletRequest cursor = request;
        for (int depth = 0; depth < 64; depth++) {
            if (cursor == target) return true;
            if (!(cursor instanceof ServletRequestWrapper wrapper)) return false;
            cursor = wrapper.getRequest();
        }
        return false;
    }

    private static byte[] fingerprint(String token) {
        byte[] bytes = token.getBytes(StandardCharsets.US_ASCII);
        try {
            return MessageDigest.getInstance("SHA-256").digest(bytes);
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException("SHA-256 unavailable");
        } finally {
            Arrays.fill(bytes, (byte) 0);
        }
    }

    private static boolean sameFingerprint(String token, byte[] expected) {
        byte[] actual = fingerprint(token);
        try { return MessageDigest.isEqual(expected, actual); }
        finally { Arrays.fill(actual, (byte) 0); }
    }

    private static final class Proof {
        final G2OwnerTokenIngress issuer;
        final ScopedRequest scoped;
        final G2LocalOwnerTokenState.Verified verified;
        final byte[] fingerprint;
        final AtomicBoolean admissionAttempted = new AtomicBoolean();
        volatile boolean active = true;
        Proof(G2OwnerTokenIngress issuer, ScopedRequest scoped,
                G2LocalOwnerTokenState.Verified verified, byte[] fingerprint) {
            this.issuer = issuer; this.scoped = scoped;
            this.verified = verified; this.fingerprint = fingerprint;
        }
        @Override public String toString() { return "G2OwnerIngressProof[redacted]"; }
    }

    private final class ScopedRequest extends HttpServletRequestWrapper {
        private final Proof proof;
        private final HttpServletRequest wire;
        private final boolean customAgent;
        private final long customAgentDeadlineNanos;
        private final Cookie[] others;
        private boolean ownerProbe;
        ScopedRequest(HttpServletRequest request, G2LocalOwnerTokenState.Verified verified,
                byte[] fingerprint, boolean customAgent) {
            super(request);
            wire = request;
            this.customAgent = customAgent;
            customAgentDeadlineNanos = customAgent ? System.nanoTime()
                    + java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(EvenCustomAgentV25.ANSWER_BUDGET_MS) : 0L;
            List<Cookie> kept = new ArrayList<>();
            Cookie[] original = request.getCookies();
            if (original != null) for (Cookie cookie : original)
                if (cookie != null && !OwnerKeyBootstrapFilter.OWNER_KEY.equals(cookie.getName()))
                    kept.add((Cookie) cookie.clone());
            others = kept.toArray(Cookie[]::new);
            proof = new Proof(G2OwnerTokenIngress.this, this, verified, fingerprint);
        }
        @Override public String getRequestURI() { return customAgent ? PATH : super.getRequestURI(); }
        @Override public String getServletPath() {
            // Preserve the default servlet's mapping, including its empty servlet path when applicable.
            String servletPath = super.getServletPath();
            return customAgent && EvenCustomAgentV25.COMPLETIONS.equals(servletPath) ? PATH : servletPath;
        }
        @Override public Cookie[] getCookies() {
            if (!proof.active) return super.getCookies();
            Cookie[] result = new Cookie[others.length + (ownerProbe ? 0 : 1)];
            for (int i = 0; i < others.length; i++) result[i] = (Cookie) others[i].clone();
            if (!ownerProbe) result[others.length] =
                    new Cookie(OwnerKeyBootstrapFilter.OWNER_KEY, proof.verified.owner());
            return result;
        }
        @Override public Object getAttribute(String name) {
            if (PROVENANCE.equals(name)) return proof.active ? proof : null;
            return super.getAttribute(name);
        }
        @Override public Enumeration<String> getAttributeNames() {
            LinkedHashSet<String> names = new LinkedHashSet<>();
            Enumeration<String> existing = super.getAttributeNames();
            while (existing.hasMoreElements()) {
                String name = existing.nextElement();
                if (!PROVENANCE.equals(name)) names.add(name);
            }
            if (proof.active) names.add(PROVENANCE);
            return Collections.enumeration(names);
        }
        @Override public void setAttribute(String name, Object value) {
            if (PROVENANCE.equals(name)) throw new IllegalStateException("g2_provenance_read_only");
            super.setAttribute(name, value);
        }
        @Override public void removeAttribute(String name) {
            if (PROVENANCE.equals(name)) throw new IllegalStateException("g2_provenance_read_only");
            super.removeAttribute(name);
        }
        @Override public boolean isAsyncSupported() { return false; }
        @Override public AsyncContext startAsync() {
            throw new IllegalStateException("g2_owner_async_unsupported");
        }
        @Override public AsyncContext startAsync(ServletRequest request, ServletResponse response) {
            throw new IllegalStateException("g2_owner_async_unsupported");
        }
        void close() {
            ownerProbe = false;
            proof.active = false;
            Arrays.fill(proof.fingerprint, (byte) 0);
        }
    }

    private static final class OwnerCookieResponse extends HttpServletResponseWrapper {
        OwnerCookieResponse(HttpServletResponse response) { super(response); }
        @Override public void addCookie(Cookie cookie) {
            if (cookie != null && OwnerKeyBootstrapFilter.OWNER_KEY.equals(cookie.getName())) return;
            super.addCookie(cookie);
        }
        @Override public void addHeader(String name, String value) {
            if (!ownerCookieHeader(name, value)) super.addHeader(name, value);
        }
        @Override public void setHeader(String name, String value) {
            if (!ownerCookieHeader(name, value)) super.setHeader(name, value);
        }
        private static boolean ownerCookieHeader(String name, String value) {
            if (!"Set-Cookie".equalsIgnoreCase(name) || value == null) return false;
            int equals = value.indexOf('=');
            return equals > 0 && OwnerKeyBootstrapFilter.OWNER_KEY.equals(value.substring(0, equals).trim());
        }
    }

    private static final class Denied extends RuntimeException {
        final int status;
        final String code;
        Denied(int status, String code) { super(code); this.status = status; this.code = code; }
    }
    private static Denied denied(int status, String code) { return new Denied(status, code); }
    private static void reject(HttpServletResponse response, int status, String code, long retry)
            throws IOException {
        response.setStatus(status);
        response.setCharacterEncoding("UTF-8");
        response.setContentType("application/json");
        response.setHeader("Cache-Control", "private, no-store");
        response.setHeader("Pragma", "no-cache");
        if (status == 401) response.setHeader("WWW-Authenticate", "Bearer");
        if (retry > 0) response.setHeader("Retry-After", Long.toString(retry));
        // code is a fixed local constant or the state's Error enum name.
        response.getWriter().write("{\"error\":{\"type\":\"g2_owner_token_error\",\"code\":\""
                + code + "\",\"message\":\"" + code + "\"}}");
    }
}
