package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/** Primary /chat web UI surface reusing full streaming SSE, RAG, memory, and agent tools. */
@Component
@Order(100)
public final class WebChatSurfaceAdapter implements DeviceSurfaceAdapter {
    private static final DeviceSurfaceProfile PROFILE = new DeviceSurfaceProfile(
            "web-chat",
            DeviceSurfaceKind.WEB_CHAT,
            "AbandonWare AI Web Chat (/chat)",
            "http-sse",
            "/api/chat",
            true,
            true,
            true,
            true,
            true,
            true,
            true,
            0,
            0,
            List.of("streaming-sse", "rag", "persistent-memory", "tool-calling", "web-search", "artifacts"));

    @Override
    public DeviceSurfaceProfile profile() {
        return PROFILE;
    }

    @Override
    public int priority() {
        return 100;
    }

    @Override
    public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
        if ("web-chat".equals(explicitSurfaceId) || "chat".equals(explicitSurfaceId) || "web".equals(explicitSurfaceId)) {
            return true;
        }
        if (request == null || "dabark".equalsIgnoreCase(request.getHeader(DeviceSurfaceSupport.AGENT_HEADER))) {
            return false;
        }
        String path = DeviceSurfaceSupport.servletPath(request);
        boolean isNative = Boolean.TRUE.equals(request.getAttribute(DeviceSurfaceSupport.NATIVE_ATTR));
        return !isNative && (path.startsWith("/api/chat") || "/chat".equals(path));
    }
}
