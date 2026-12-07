package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/** Meta Ray-Ban Display 600x600 HUD surface backed by DisplayConversateController -> ChatService. */
@Component
@Order(20)
public final class MetaRaybanDisplaySurfaceAdapter implements DeviceSurfaceAdapter {
    private static final DeviceSurfaceProfile PROFILE = new DeviceSurfaceProfile(
            "meta-rayban-display",
            DeviceSurfaceKind.META_RAYBAN_DISPLAY,
            "Meta Ray-Ban Display (600x600 HUD)",
            "http-json",
            "/api/display/conversate",
            false,
            true,
            true,
            true,
            false,
            false,
            false,
            280,
            8,
            List.of("rag", "persistent-memory", "voice-conversate", "vision", "hud-600x600", "zero-url"));

    @Override
    public DeviceSurfaceProfile profile() {
        return PROFILE;
    }

    @Override
    public int priority() {
        return 20;
    }

    @Override
    public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
        if ("meta-rayban-display".equals(explicitSurfaceId) || "mrbd".equals(explicitSurfaceId)
                || "meta-display".equals(explicitSurfaceId)) {
            return true;
        }
        String path = DeviceSurfaceSupport.servletPath(request);
        return path.startsWith("/api/display")
                || path.startsWith("/api/assist/display")
                || path.startsWith("/api/meta");
    }
}
