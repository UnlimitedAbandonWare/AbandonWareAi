package com.example.lms.device;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/** Extensible baseline adapter for additional AI glasses and wearable integrations via common /api/chat. */
@Component
@Order(50)
public final class GenericWearableSurfaceAdapter implements DeviceSurfaceAdapter {
    private static final DeviceSurfaceProfile PROFILE = new DeviceSurfaceProfile(
            "wearable-generic",
            DeviceSurfaceKind.WEARABLE_GENERIC,
            "AI Glasses & Wearable (Generic Adapter)",
            "http-sync-json",
            "/api/chat/sync",
            false,
            true,
            true,
            true,
            false,
            false,
            false,
            400,
            12,
            List.of("rag", "persistent-memory", "web-search", "extensible-wearable"));

    @Override
    public DeviceSurfaceProfile profile() {
        return PROFILE;
    }

    @Override
    public int priority() {
        return 50;
    }

    @Override
    public boolean matches(HttpServletRequest request, String explicitSurfaceId) {
        return "wearable-generic".equals(explicitSurfaceId)
                || "wearable".equals(explicitSurfaceId)
                || "ai-glasses".equals(explicitSurfaceId);
    }
}
