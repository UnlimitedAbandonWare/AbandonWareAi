package com.example.lms.config;

import com.example.lms.debug.buildinfo.AwxBuildTag;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.net.URI;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.autoconfigure.security.SecurityProperties;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.web.filter.OncePerRequestFilter;

@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "awx.runtime.role", havingValue = "preview")
public class PreviewOwnerFilter {

    @Bean
    FilterRegistrationBean<OncePerRequestFilter> previewOwnerGate(
            @Value("${awx.preview.origin}") URI origin,
            @Value("${awx.preview.owner:admin}") String owner) {
        if (!"http".equals(origin.getScheme()) || !"localhost".equals(origin.getHost())
                || origin.getPort() < 1024 || !origin.toString().equals("http://" + origin.getAuthority())
                || owner.isBlank()) {
            throw new IllegalArgumentException("invalid-preview-owner-boundary");
        }
        var gate = new FilterRegistrationBean<OncePerRequestFilter>(new OncePerRequestFilter() {
            @Override
            protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
                                            FilterChain chain) throws ServletException, IOException {
                authorize(request, response, chain, origin, owner);
            }
        });
        gate.setOrder(SecurityProperties.DEFAULT_FILTER_ORDER - 1);
        return gate;
    }

    private static void authorize(HttpServletRequest request, HttpServletResponse response,
                                  FilterChain chain, URI origin, String owner) throws IOException, ServletException {
        response.setHeader("Cache-Control", "no-store");
        if (request.getLocalPort() != origin.getPort()
                || !origin.getAuthority().equalsIgnoreCase(request.getHeader("Host"))
                || request.getHeader("Forwarded") != null || request.getHeader("X-Forwarded-Host") != null) {
            response.setStatus(HttpServletResponse.SC_FORBIDDEN);
            return;
        }
        String method = request.getMethod();
        boolean safe = "GET".equals(method) || "HEAD".equals(method);
        String requestOrigin = request.getHeader("Origin");
        if (!safe && (!origin.toString().equals(requestOrigin)
                || "cross-site".equals(request.getHeader("Sec-Fetch-Site")))) {
            response.setStatus(HttpServletResponse.SC_FORBIDDEN);
            return;
        }
        String path = request.getRequestURI();
        boolean login = "/login".equals(path) && (safe || "POST".equals(method));
        if (!login && !ownsSession(request, owner)) {
            if (safe && ("/".equals(path) || "/chat".equals(path) || "/preview".equals(path))) {
                response.sendRedirect("/login");
            } else {
                response.setStatus(HttpServletResponse.SC_FORBIDDEN);
            }
            return;
        }
        response.setHeader("X-AWX-Preview-Build", AwxBuildTag.buildId());
        response.setHeader("X-AWX-Preview-Commit", AwxBuildTag.get("git.commit.id.full",
                AwxBuildTag.get("git.commit.id", "unknown")));
        chain.doFilter(request, response);
    }

    private static boolean ownsSession(HttpServletRequest request, String owner) {
        var session = request.getSession(false);
        if (session == null || !(session.getAttribute(HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY)
                instanceof SecurityContext context)) {
            return false;
        }
        var authentication = context.getAuthentication();
        return authentication != null && authentication.isAuthenticated()
                && owner.equals(authentication.getName())
                && authentication.getAuthorities().stream().anyMatch(role -> "ROLE_ADMIN".equals(role.getAuthority()));
    }
}
