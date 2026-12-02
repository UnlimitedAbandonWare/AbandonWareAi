package com.example.lms.assist;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.util.Set;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.server.ResponseStatusException;

/** A guest cookie grants only the demo routes; existing user security chains stay intact. */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 5)
public class GuestDemoFilter extends OncePerRequestFilter {
    private static final Set<String> READ = Set.of("/demo/nova", "/demo/nova/", "/demo/nova/config",
        "/demo/nova/session", "/demo/nova/state", "/demo/nova/index.html", "/demo/nova/app.js", "/demo/nova/banner.js",
        "/assets/display/display-focus.js", "/assets/display/display-focus-flow.js");
    private static final Set<String> POST = Set.of("/demo/nova/question", "/demo/nova/settings", "/demo/nova/rendered");
    private static final Set<String> API = Set.of("/demo/nova/session", "/demo/nova/state", "/demo/nova/question", "/demo/nova/settings", "/demo/nova/rendered");
    private final GuestDemoIdentity identities;
    @org.springframework.beans.factory.annotation.Value("${security.force-https:false}") private boolean forceHttps;
    public GuestDemoFilter(GuestDemoIdentity identities) { this.identities = identities; }
    @Override protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String path = request.getRequestURI().substring(request.getContextPath().length());
        try {
            if (path.startsWith("/demo/nova") && !identities.enabled()) { deny(response, 404, "guest_demo_disabled"); return; }
            // Let the existing channel policy redirect before issuing a cookie on HTTP.
            if(path.startsWith("/demo/nova")&&forceHttps&&!request.isSecure()){chain.doFilter(request,response);return;}
            if (path.startsWith("/demo/nova") && request.getParameterMap().containsKey("owner")) {
                deny(response, 403, "guest_forbidden"); return;
            }
            String guestCredential;
            try { guestCredential = GuestDemoIdentity.token(request); }
            catch (ResponseStatusException malformed) { if (!API.contains(path)) throw malformed; guestCredential = null; }
            if (API.contains(path)) {
                GuestDemoIdentity.Session selected;boolean renewed=false;
                try { selected=identities.resolve(guestCredential); }
                catch (ResponseStatusException invalid) {
                    if(invalid.getStatusCode().value()!=401)throw invalid;
                    selected=identities.issue();renewed=true;
                    response.addHeader("Set-Cookie",identities.cookie(selected,request.isSecure()));
                }
                request.setAttribute(GuestDemoIdentity.REQUEST_SESSION,selected);
                if(renewed&&!"GET".equals(request.getMethod())) {
                    // A separate bootstrap is required; never replay a mutation after minting an identity.
                    deny(response,409,"guest_session_renewed");return;
                }
                if(POST.contains(path)&&"POST".equals(request.getMethod())||"DELETE".equals(request.getMethod()))
                    identities.csrf(selected,request.getHeader(GuestDemoIdentity.CSRF_HEADER));
                guestCredential=identities.signedToken(selected);
            }
            if (guestCredential != null) {
                boolean read = "GET".equals(request.getMethod()) && READ.contains(path);
                boolean landing = "GET".equals(request.getMethod()) && (path.equals("/chat") || path.startsWith("/css/") || path.startsWith("/js/"));
                boolean write = "POST".equals(request.getMethod()) && POST.contains(path)
                    || "DELETE".equals(request.getMethod()) && path.equals("/demo/nova/session");
                if (path.indexOf('%') >= 0 || path.indexOf(';') >= 0 || !(read || landing || write)) {
                    deny(response, 403, "guest_forbidden"); return;
                }
                // Landing remains usable after expiry; no guest authority passes through it.
                if (!landing && !path.equals("/demo/nova") && !path.equals("/demo/nova/")
                        && !path.equals("/demo/nova/config") && !path.endsWith(".js") && !path.endsWith(".html")) {
                    var session = identities.require(request);
                    if (write) identities.csrf(session, request.getHeader(GuestDemoIdentity.CSRF_HEADER));
                }
            }
            if (guestCredential != null || path.startsWith("/demo/nova")) response.setHeader("Referrer-Policy", "no-referrer");
            chain.doFilter(request, response);
        } catch (ResponseStatusException rejected) {
            deny(response, rejected.getStatusCode().value(), rejected.getReason());
        }
    }
    private static void deny(HttpServletResponse response, int status, String code) throws IOException {
        response.setStatus(status); response.setContentType("application/json"); response.setCharacterEncoding("UTF-8");
        response.setHeader("Cache-Control", "no-store");
        response.getWriter().write("{\"reasonCode\":\"" + code + "\"}");
    }
}
