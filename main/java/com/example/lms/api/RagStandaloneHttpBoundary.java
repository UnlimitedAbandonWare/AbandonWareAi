package com.example.lms.api;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Set;
import org.springframework.context.annotation.Profile;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/** Enforces the dedicated RAG process's HTTP surface before any application handler. */
@Component
@Profile("standalone-rag")
@Order(Ordered.HIGHEST_PRECEDENCE + 1)
public final class RagStandaloneHttpBoundary extends OncePerRequestFilter {
    private static final Set<String> RAG_PATHS = Set.of("/api/rag/query", "/api/rag/probe");

    public RagStandaloneHttpBoundary(Environment environment) {
        if (environment.acceptsProfiles(Profiles.of("llm-serving", "meta-display"))
                || !"127.0.0.1".equals(environment.getProperty("server.address"))) {
            throw new IllegalStateException("standalone_rag_requires_exclusive_loopback_runtime");
        }
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String method = request.getMethod();
        String path = request.getRequestURI();
        boolean health = ("GET".equals(method) || "HEAD".equals(method)) && "/actuator/health".equals(path);
        if (health || ("POST".equals(method) && RAG_PATHS.contains(path))) {
            chain.doFilter(request, response);
        } else {
            response.setStatus(HttpServletResponse.SC_NOT_FOUND);
        }
    }
}
