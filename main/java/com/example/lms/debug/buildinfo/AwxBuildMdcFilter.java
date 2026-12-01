package com.example.lms.debug.buildinfo;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.MDC;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;

/**
 * [AWX][dbgiso-A] Seeds MDC key "build" with the build tag on the startup thread
 * (construction during context refresh) and on every servlet request, so %X{build}
 * resolves as well. The key is cleared after each request to keep pooled threads clean.
 */
@Component
public class AwxBuildMdcFilter extends OncePerRequestFilter {

    public static final String MDC_KEY = "build";

    public AwxBuildMdcFilter() {
        MDC.put(MDC_KEY, AwxBuildTag.tag());
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request,
                                    HttpServletResponse response,
                                    FilterChain filterChain) throws ServletException, IOException {
        MDC.put(MDC_KEY, AwxBuildTag.tag());
        try {
            filterChain.doFilter(request, response);
        } finally {
            MDC.remove(MDC_KEY);
        }
    }
}
