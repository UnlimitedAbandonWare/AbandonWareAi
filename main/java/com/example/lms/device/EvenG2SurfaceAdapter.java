package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/** Even Realities G2 compact glasses HUD surface over verified /api/chat/sync. */
@Component
@Order(30)
public final class EvenG2SurfaceAdapter implements DeviceSurfaceAdapter {
    private static final DeviceSurfaceProfile PROFILE = new DeviceSurfaceProfile(
            "even-g2",
            DeviceSurfaceKind.EVEN_G2,
            "Even Realities G2",
            "http-sync-json",
            "/api/chat/sync",
            false,
            true,
            true,
            false,
            false,
            false,
            false,
            250,
            10,
            List.of("rag", "web-search", "g2-memory", "glasses-hud", "zero-url"));

    @Override
    public DeviceSurfaceProfile profile() {
        return PROFILE;
    }

    @Override
    public int priority() {
        return 30;
    }

    @Override
    public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
        if ("even-g2".equals(explicitSurfaceId) || "g2".equals(explicitSurfaceId)) {
            return true;
        }
        if (request == null) {
            return false;
        }
        if (Boolean.TRUE.equals(request.getAttribute(DeviceSurfaceSupport.NATIVE_ATTR))) {
            return true;
        }
        return DeviceSurfaceSupport.servletPath(request).startsWith("/api/public/g2");
    }
}
