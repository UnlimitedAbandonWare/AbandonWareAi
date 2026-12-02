package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/** Smartphone companion (dabark) surface sharing /api/chat/sync while lifting tiny smart-glasses bounds. */
@Component
@Order(25)
public final class SmartphoneDabarkSurfaceAdapter implements DeviceSurfaceAdapter {
    private static final DeviceSurfaceProfile PROFILE = new DeviceSurfaceProfile(
            "smartphone-dabark",
            DeviceSurfaceKind.SMARTPHONE_DABARK,
            "Smartphone Companion (Dabark)",
            "http-sync-json",
            "/api/chat/sync",
            false,
            true,
            true,
            true,
            false,
            true,
            true,
            1600,
            32,
            List.of("rag", "persistent-memory", "web-search", "rich-text", "companion-mobile"));

    @Override
    public DeviceSurfaceProfile profile() {
        return PROFILE;
    }

    @Override
    public int priority() {
        return 25;
    }

    @Override
    public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
        if ("smartphone-dabark".equals(explicitSurfaceId) || "dabark".equals(explicitSurfaceId)
                || "smartphone".equals(explicitSurfaceId)) {
            return true;
        }
        return request != null && "dabark".equalsIgnoreCase(request.getHeader(DeviceSurfaceSupport.AGENT_HEADER));
    }
}
